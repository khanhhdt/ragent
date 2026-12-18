"""Odoo Community HRM Connector Bridge for Ragent `leave-request` and `onboarding` workflows.

Implements the idempotent Ragent `HTTPConnectorAdapter` HRM REST contract:
  - GET  /leave-balance/{member_id}                (real remaining leave days from Odoo hr.leave.allocation / hr.leave)
  - GET  /leaves/{tenant_id}/{execution_key}       (idempotency & reconciliation lookup)
  - PUT  /leaves/{tenant_id}/{execution_key}       (create real hr.leave in Odoo once)
  - GET  /onboardings/{tenant_id}/{execution_key}  (idempotency & reconciliation lookup)
  - PUT  /onboardings/{tenant_id}/{execution_key}  (create real hr.employee in Odoo once)
  - GET  /health[?verify=1]                        (liveness + optional live Odoo XML-RPC check)
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import xmlrpc.client
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ragent.agent.sandbox import payload_hash
from ragent.contracts import LeaveBalance, LeaveProposal, OnboardingProposal
from ragent.db import sessions
from ragent.models import AgentRun, Member, SandboxOrder

logger = logging.getLogger("ragent.odoo_hrm_bridge")

LEAVE_TYPE_META: dict[str, dict[str, Any]] = {
    "annual": {
        "name": "Annual Leave (Ragent)",
        "search_names": ("Annual Leave (Ragent)", "Paid Time Off", "Annual Leave"),
        "requires_allocation": "yes",
    },
    "sick": {
        "name": "Sick Leave (Ragent)",
        "search_names": ("Sick Leave (Ragent)", "Sick Time Off", "Sick Leave"),
        "requires_allocation": "no",
    },
    "business_trip": {
        "name": "Business Trip (Ragent)",
        "search_names": ("Business Trip (Ragent)", "Business Trip"),
        "requires_allocation": "no",
    },
    "unpaid": {
        "name": "Unpaid Leave (Ragent)",
        "search_names": ("Unpaid Leave (Ragent)", "Unpaid", "Unpaid Leave"),
        "requires_allocation": "no",
    },
    "personal": {
        "name": "Personal Leave (Ragent)",
        "search_names": ("Personal Leave (Ragent)", "Personal Leave"),
        "requires_allocation": "no",
    },
}


class OdooRPCError(RuntimeError):
    """Error raised when communicating with Odoo XML-RPC."""


@dataclass(frozen=True)
class OdooHRMConfig:
    connector_token: str
    database_url: str
    odoo_url: str
    odoo_db: str
    odoo_user: str
    odoo_password: str
    default_annual_days: int = 12
    default_sick_days: int = 30
    web_url: str = "http://localhost:3000"

    @property
    def odoo_configured(self) -> bool:
        return bool(self.odoo_url and self.odoo_db and self.odoo_user and self.odoo_password)

    @classmethod
    def from_env(cls) -> OdooHRMConfig:
        return cls(
            connector_token=os.environ.get("HRM_CONNECTOR_TOKEN", "").strip(),
            database_url=os.environ.get("DATABASE_URL", "").strip(),
            odoo_url=os.environ.get("ODOO_URL", "http://odoo:8069").strip().rstrip("/"),
            odoo_db=os.environ.get("ODOO_DB", "odoo").strip() or "odoo",
            odoo_user=os.environ.get("ODOO_USER", "admin").strip() or "admin",
            odoo_password=os.environ.get("ODOO_PASSWORD", "admin").strip(),
            default_annual_days=int(os.environ.get("ODOO_ANNUAL_ALLOCATION_DAYS", "12")),
            default_sick_days=int(os.environ.get("ODOO_SICK_DAYS", "30")),
            web_url=os.environ.get("NOTIFY_WEB_URL", "http://localhost:3000").strip().rstrip("/"),
        )


class OdooRPCClient:
    """Thin XML-RPC client for Odoo Community 17/18."""

    def __init__(self, cfg: OdooHRMConfig):
        self.cfg = cfg
        self._uid: int | None = None

    def version(self) -> dict[str, Any]:
        try:
            common = xmlrpc.client.ServerProxy(f"{self.cfg.odoo_url}/xmlrpc/2/common", allow_none=True)
            return dict(common.version())
        except Exception as error:
            raise OdooRPCError(f"Cannot reach Odoo at {self.cfg.odoo_url}: {error}") from error

    def authenticate(self) -> int:
        if self._uid is not None:
            return self._uid
        try:
            common = xmlrpc.client.ServerProxy(f"{self.cfg.odoo_url}/xmlrpc/2/common", allow_none=True)
            uid = common.authenticate(self.cfg.odoo_db, self.cfg.odoo_user, self.cfg.odoo_password, {})
        except Exception as error:
            raise OdooRPCError(f"Odoo authentication transport error: {error}") from error
        if not uid:
            raise OdooRPCError("Odoo authentication failed (check ODOO_DB, ODOO_USER, ODOO_PASSWORD)")
        self._uid = int(uid)
        return self._uid

    def execute_kw(
        self,
        model: str,
        method: str,
        args: list[Any],
        kwargs: dict[str, Any] | None = None,
    ) -> Any:
        uid = self.authenticate()
        try:
            models = xmlrpc.client.ServerProxy(f"{self.cfg.odoo_url}/xmlrpc/2/object", allow_none=True)
            return models.execute_kw(
                self.cfg.odoo_db,
                uid,
                self.cfg.odoo_password,
                model,
                method,
                args,
                kwargs or {},
            )
        except xmlrpc.client.Fault as fault:
            raise OdooRPCError(fault.faultString) from fault
        except Exception as error:
            raise OdooRPCError(str(error)) from error


def _slug_email(name: str, fallback: str = "employee") -> str:
    ascii_only = re.sub(r"[^a-z0-9]+", ".", name.casefold()).strip(".")
    return f"{ascii_only or fallback}@ragent.local"


def _ensure_department(rpc: Any, department_name: str) -> int:
    clean = (department_name or "ops").strip()
    ids = rpc.execute_kw("hr.department", "search", [[("name", "=ilike", clean)]], {"limit": 1})
    if ids:
        return int(ids[0])
    return int(rpc.execute_kw("hr.department", "create", [{"name": clean}]))


def _ensure_leave_type(rpc: Any, leave_type: str) -> int:
    meta = LEAVE_TYPE_META.get(leave_type, LEAVE_TYPE_META["personal"])
    for candidate in meta["search_names"]:
        ids = rpc.execute_kw("hr.leave.type", "search", [[("name", "=", candidate)]], {"limit": 1})
        if ids:
            return int(ids[0])
    vals = {
        "name": meta["name"],
        "requires_allocation": meta["requires_allocation"],
        "leave_validation_type": "no_validation",
        "request_unit": "day",
    }
    return int(rpc.execute_kw("hr.leave.type", "create", [vals]))


def _ensure_annual_allocation(rpc: Any, employee_id: int, leave_type_id: int, default_days: int) -> None:
    existing = rpc.execute_kw(
        "hr.leave.allocation",
        "search",
        [[
            ("employee_id", "=", employee_id),
            ("holiday_status_id", "=", leave_type_id),
            ("state", "=", "validate"),
        ]],
        {"limit": 1},
    )
    if existing:
        return
    alloc_id = int(rpc.execute_kw(
        "hr.leave.allocation",
        "create",
        [{
            "name": f"Quỹ phép năm mặc định ({default_days} ngày)",
            "employee_id": employee_id,
            "holiday_status_id": leave_type_id,
            "number_of_days": float(default_days),
        }],
    ))
    try:
        rpc.execute_kw("hr.leave.allocation", "action_validate", [[alloc_id]])
    except OdooRPCError:
        try:
            rpc.execute_kw("hr.leave.allocation", "action_approve", [[alloc_id]])
        except OdooRPCError:
            pass


def _ensure_employee(
    rpc: Any,
    cfg: OdooHRMConfig,
    *,
    name: str,
    department: str,
    work_email: str | None = None,
    job_title: str | None = None,
) -> int:
    ids = rpc.execute_kw("hr.employee", "search", [[("name", "=", name)]], {"limit": 1})
    if ids:
        emp_id = int(ids[0])
    else:
        dept_id = _ensure_department(rpc, department)
        vals: dict[str, Any] = {
            "name": name,
            "department_id": dept_id,
            "work_email": work_email or _slug_email(name),
        }
        if job_title:
            vals["job_title"] = job_title
        emp_id = int(rpc.execute_kw("hr.employee", "create", [vals]))
    annual_type_id = _ensure_leave_type(rpc, "annual")
    _ensure_annual_allocation(rpc, emp_id, annual_type_id, cfg.default_annual_days)
    return emp_id


def _compute_annual_balance(rpc: Any, employee_id: int, annual_type_id: int, default_days: int) -> int:
    allocs = rpc.execute_kw(
        "hr.leave.allocation",
        "search_read",
        [[
            ("employee_id", "=", employee_id),
            ("holiday_status_id", "=", annual_type_id),
            ("state", "=", "validate"),
        ]],
        {"fields": ["number_of_days"]},
    )
    total_allocated = sum(float(row.get("number_of_days") or 0.0) for row in allocs)
    if total_allocated <= 0:
        total_allocated = float(default_days)

    taken_rows = rpc.execute_kw(
        "hr.leave",
        "search_read",
        [[
            ("employee_id", "=", employee_id),
            ("holiday_status_id", "=", annual_type_id),
            ("state", "in", ["confirm", "validate1", "validate"]),
        ]],
        {"fields": ["number_of_days"]},
    )
    total_taken = sum(float(row.get("number_of_days") or 0.0) for row in taken_rows)
    return max(0, int(round(total_allocated - total_taken)))


def create_app(
    config: OdooHRMConfig | None = None,
    session_factory=None,
    rpc_client: Any = None,
) -> FastAPI:
    cfg = config or OdooHRMConfig.from_env()
    sf = session_factory or (sessions(cfg.database_url) if cfg.database_url else None)
    rpc = rpc_client or OdooRPCClient(cfg)
    memory_store: dict[tuple[str, str, str], tuple[str, str]] = {}

    def _get_stored(kind: str, tenant_id: str, execution_key: str) -> tuple[str, str] | None:
        if sf is not None:
            with sf() as db:
                row = db.get(SandboxOrder, (tenant_id, execution_key))
                if not row or row.kind != kind:
                    return None
                return row.order_id, row.payload_hash
        return memory_store.get((kind, tenant_id, execution_key))

    def _save_stored(kind: str, tenant_id: str, execution_key: str, receipt_id: str, checksum: str) -> tuple[str, str]:
        if sf is not None:
            with sf.begin() as db:
                insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
                db.execute(insert(SandboxOrder).values(
                    tenant_id=tenant_id,
                    execution_key=execution_key,
                    payload_hash=checksum,
                    order_id=receipt_id,
                    kind=kind,
                ).on_conflict_do_nothing(index_elements=["tenant_id", "execution_key"]))
                row = db.get(SandboxOrder, (tenant_id, execution_key))
                return row.order_id, row.payload_hash
        key = (kind, tenant_id, execution_key)
        if key not in memory_store:
            memory_store[key] = (receipt_id, checksum)
        return memory_store[key]

    def _resolve_member_profile(member_id: str | None = None, run_id: str | None = None) -> tuple[str, str]:
        if sf is not None:
            with sf() as db:
                target_member_id = member_id
                if not target_member_id and run_id:
                    run = db.get(AgentRun, run_id)
                    if run:
                        target_member_id = run.requester_id
                if target_member_id:
                    member = db.get(Member, target_member_id)
                    if member:
                        label = member.display_name or member.subject
                        return label, member.department or "ops"
        fallback = f"Employee {(member_id or run_id or 'default')[:8]}"
        return fallback, "ops"

    def authorized(authorization: str = Header(default="")):
        if not cfg.connector_token:
            return
        expected = f"Bearer {cfg.connector_token}".encode("utf-8")
        if not secrets.compare_digest(authorization.encode("utf-8"), expected):
            raise HTTPException(403, "Invalid HRM connector token")

    app = FastAPI(title="Ragent Odoo HRM Bridge", version="0.1.0")

    @app.get("/health")
    def health(verify: bool = False):
        info: dict[str, Any] = {
            "status": "ok",
            "odoo_configured": cfg.odoo_configured,
            "odoo_url": cfg.odoo_url,
            "odoo_db": cfg.odoo_db,
        }
        if verify:
            if not cfg.odoo_configured:
                raise HTTPException(503, "Odoo HRM is not configured")
            try:
                ver = rpc.version()
                uid = rpc.authenticate()
                mods = rpc.execute_kw(
                    "ir.module.module",
                    "search_read",
                    [[("name", "in", ["hr", "hr_holidays"]), ("state", "=", "installed")]],
                    {"fields": ["name", "state"]},
                )
                installed = sorted(m["name"] for m in mods)
                if "hr" not in installed or "hr_holidays" not in installed:
                    raise HTTPException(502, f"Missing Odoo HRM modules (installed={installed}, need hr & hr_holidays)")
                info["odoo_verified"] = True
                info["odoo_server_version"] = ver.get("server_version")
                info["odoo_uid"] = uid
                info["installed_modules"] = installed
            except HTTPException:
                raise
            except OdooRPCError as error:
                raise HTTPException(502, f"Odoo verification failed: {error}") from None
        return info

    @app.get("/leave-balance/{member_id}", response_model=LeaveBalance, dependencies=[Depends(authorized)])
    def get_leave_balance(member_id: str):
        if not cfg.odoo_configured:
            raise HTTPException(503, "Odoo HRM is not configured")
        name, dept = _resolve_member_profile(member_id=member_id)
        try:
            emp_id = _ensure_employee(rpc, cfg, name=name, department=dept)
            annual_type_id = _ensure_leave_type(rpc, "annual")
            annual_remaining = _compute_annual_balance(rpc, emp_id, annual_type_id, cfg.default_annual_days)
            return LeaveBalance(
                annual_remaining_days=annual_remaining,
                sick_remaining_days=cfg.default_sick_days,
            )
        except OdooRPCError as error:
            logger.warning("odoo_leave_balance_error member=%s error=%s", member_id, error)
            raise HTTPException(502, f"Odoo leave balance error: {error}") from None

    @app.get("/leaves/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def get_leave(tenant_id: UUID, execution_key: UUID):
        stored = _get_stored("odoo_leave", str(tenant_id), str(execution_key))
        if stored is None:
            raise HTTPException(404, "Leave receipt not found")
        leave_id, stored_hash = stored
        return {"leave_id": leave_id, "payload_hash": stored_hash}

    @app.put("/leaves/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def create_leave(tenant_id: UUID, execution_key: UUID, proposal: LeaveProposal):
        t_id, e_key = str(tenant_id), str(execution_key)
        checksum = payload_hash(proposal.model_dump())

        existing = _get_stored("odoo_leave", t_id, e_key)
        if existing is not None:
            leave_id, stored_hash = existing
            if stored_hash != checksum:
                raise HTTPException(409, "Idempotency key is already bound to a different proposal")
            return {"leave_id": leave_id, "payload_hash": stored_hash}

        if proposal.leave_type == "annual" and proposal.days > proposal.remaining_balance_days:
            raise HTTPException(409, "Requested annual leave exceeds remaining balance")
        if not cfg.odoo_configured:
            raise HTTPException(503, "Odoo HRM is not configured")

        name, dept = _resolve_member_profile(run_id=e_key)
        try:
            emp_id = _ensure_employee(rpc, cfg, name=name, department=dept)
            leave_type_id = _ensure_leave_type(rpc, proposal.leave_type)
            leave_vals = {
                "name": f"[Ragent #{e_key[:8]}] {proposal.reason[:180]}",
                "employee_id": emp_id,
                "holiday_status_id": leave_type_id,
                "request_date_from": proposal.start_date,
                "request_date_to": proposal.end_date,
            }
            odoo_leave_id = int(rpc.execute_kw("hr.leave", "create", [leave_vals]))
            # Ragent has already completed manager/admin approval; approve + validate in Odoo
            # (handles both 1-step and Odoo's default 2-step 'both' validation_type -> state='validate').
            try:
                rpc.execute_kw("hr.leave", "action_approve", [[odoo_leave_id]])
            except OdooRPCError:
                pass
            try:
                rows = rpc.execute_kw(
                    "hr.leave",
                    "read",
                    [[odoo_leave_id]],
                    {"fields": ["state"]},
                )
                if rows and rows[0].get("state") == "validate1":
                    rpc.execute_kw("hr.leave", "action_validate", [[odoo_leave_id]])
            except OdooRPCError:
                pass
        except OdooRPCError as error:
            err_msg = str(error)[:300]
            if any(k in err_msg.casefold() for k in ("overlap", "not enough", "insufficient", "validation")):
                raise HTTPException(409, f"Odoo rejected leave request: {err_msg}") from None
            logger.warning("odoo_create_leave_failed run_id=%s error=%s", e_key, err_msg)
            raise HTTPException(502, f"Odoo create leave failed: {err_msg}") from None

        receipt_id = f"ODOO-LV-{odoo_leave_id}"
        saved_id, saved_hash = _save_stored("odoo_leave", t_id, e_key, receipt_id, checksum)
        if saved_hash != checksum:
            raise HTTPException(409, "Idempotency key is already bound to a different proposal")
        logger.info("odoo_leave_created run_id=%s leave_id=%s employee=%s", e_key, saved_id, name)
        return {"leave_id": saved_id, "payload_hash": saved_hash, "odoo_id": odoo_leave_id}

    @app.get("/onboardings/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def get_onboarding(tenant_id: UUID, execution_key: UUID):
        stored = _get_stored("odoo_onboarding", str(tenant_id), str(execution_key))
        if stored is None:
            raise HTTPException(404, "Onboarding receipt not found")
        onboarding_id, stored_hash = stored
        return {"onboarding_id": onboarding_id, "payload_hash": stored_hash}

    @app.put("/onboardings/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def create_onboarding(tenant_id: UUID, execution_key: UUID, proposal: OnboardingProposal):
        t_id, e_key = str(tenant_id), str(execution_key)
        checksum = payload_hash(proposal.model_dump())

        existing = _get_stored("odoo_onboarding", t_id, e_key)
        if existing is not None:
            onboarding_id, stored_hash = existing
            if stored_hash != checksum:
                raise HTTPException(409, "Idempotency key is already bound to a different proposal")
            return {"onboarding_id": onboarding_id, "payload_hash": stored_hash}

        if not cfg.odoo_configured:
            raise HTTPException(503, "Odoo HRM is not configured")

        try:
            dept_id = _ensure_department(rpc, proposal.department)
            summary_note = (
                f"Ragent Onboarding #{e_key[:8]} | Start: {proposal.start_date} | "
                f"Equipment: {', '.join(proposal.equipment_bundle)} | "
                f"Systems: {', '.join(proposal.systems)}"
            )
            emp_vals: dict[str, Any] = {
                "name": proposal.employee_name,
                "job_title": proposal.role_title,
                "department_id": dept_id,
                "work_email": _slug_email(proposal.employee_name, fallback=f"emp-{e_key[:6]}"),
                "additional_note": summary_note,
            }
            try:
                odoo_emp_id = int(rpc.execute_kw("hr.employee", "create", [emp_vals]))
            except OdooRPCError:
                # Fallback if Odoo edition/module lacks additional_note field.
                emp_vals.pop("additional_note", None)
                odoo_emp_id = int(rpc.execute_kw("hr.employee", "create", [emp_vals]))
            annual_type_id = _ensure_leave_type(rpc, "annual")
            _ensure_annual_allocation(rpc, odoo_emp_id, annual_type_id, cfg.default_annual_days)
        except OdooRPCError as error:
            err_msg = str(error)[:300]
            logger.warning("odoo_create_onboarding_failed run_id=%s error=%s", e_key, err_msg)
            raise HTTPException(502, f"Odoo create onboarding failed: {err_msg}") from None

        receipt_id = f"ODOO-EMP-{odoo_emp_id}"
        saved_id, saved_hash = _save_stored("odoo_onboarding", t_id, e_key, receipt_id, checksum)
        if saved_hash != checksum:
            raise HTTPException(409, "Idempotency key is already bound to a different proposal")
        logger.info("odoo_onboarding_created run_id=%s onboarding_id=%s name=%s", e_key, saved_id, proposal.employee_name)
        return {"onboarding_id": saved_id, "payload_hash": saved_hash, "odoo_id": odoo_emp_id}

    return app
