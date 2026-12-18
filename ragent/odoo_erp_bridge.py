"""Odoo Community ERP Connector Bridge for Ragent `purchase`, `expense-claim`, and `vendor-contract` workflows.

Implements the idempotent Ragent `HTTPConnectorAdapter` ERP REST contract:
  - GET  /inventory                               (catalog backed by Odoo product.product)
  - GET  /inventory/{sku}                         (SKU availability & unit price)
  - GET  /orders/{tenant_id}/{execution_key}      (idempotency & reconciliation lookup)
  - PUT  /orders/{tenant_id}/{execution_key}      (create & confirm real purchase.order in Odoo)
  - GET  /expenses/{tenant_id}/{execution_key}    (idempotency & reconciliation lookup)
  - PUT  /expenses/{tenant_id}/{execution_key}    (create real hr.expense in Odoo)
  - GET  /contracts/{tenant_id}/{execution_key}   (idempotency & reconciliation lookup)
  - PUT  /contracts/{tenant_id}/{execution_key}   (create vendor res.partner + purchase.order in Odoo)
  - GET  /health[?verify=1]                       (liveness + optional live Odoo XML-RPC check)
"""

from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ragent.agent.sandbox import CATALOG_NAMES, INVENTORY, payload_hash
from ragent.contracts import (
    CatalogItem,
    ExpenseProposal,
    Inventory,
    Proposal,
    VendorContractProposal,
)
from ragent.db import sessions
from ragent.models import AgentRun, Member, SandboxOrder
from ragent.odoo_hrm_bridge import (
    OdooHRMConfig,
    OdooRPCClient,
    OdooRPCError,
    _ensure_department,
    _slug_email,
)

logger = logging.getLogger("ragent.odoo_erp_bridge")

EXPENSE_CATEGORY_PRODUCTS: dict[str, str] = {
    "travel": "Công tác / Di chuyển (Ragent)",
    "meal": "Ăn uống (Ragent)",
    "client_entertainment": "Tiếp khách / Đối tác (Ragent)",
    "office_supplies": "Văn phòng phẩm (Ragent)",
    "software": "Phần mềm / SaaS (Ragent)",
    "other": "Chi phí khác (Ragent)",
}


@dataclass(frozen=True)
class OdooERPConfig:
    connector_token: str
    database_url: str
    odoo_url: str
    odoo_db: str
    odoo_user: str
    odoo_password: str
    default_vendor_name: str = "Ragent IT Hardware Vendor"
    web_url: str = "http://localhost:3000"

    @property
    def odoo_configured(self) -> bool:
        return bool(self.odoo_url and self.odoo_db and self.odoo_user and self.odoo_password)

    def to_hrm_config(self) -> OdooHRMConfig:
        return OdooHRMConfig(
            connector_token=self.connector_token,
            database_url=self.database_url,
            odoo_url=self.odoo_url,
            odoo_db=self.odoo_db,
            odoo_user=self.odoo_user,
            odoo_password=self.odoo_password,
            web_url=self.web_url,
        )

    @classmethod
    def from_env(cls) -> OdooERPConfig:
        return cls(
            connector_token=os.environ.get("ERP_CONNECTOR_TOKEN", "").strip(),
            database_url=os.environ.get("DATABASE_URL", "").strip(),
            odoo_url=os.environ.get("ODOO_URL", "http://odoo:8069").strip().rstrip("/"),
            odoo_db=os.environ.get("ODOO_DB", "odoo").strip() or "odoo",
            odoo_user=os.environ.get("ODOO_USER", "admin").strip() or "admin",
            odoo_password=os.environ.get("ODOO_PASSWORD", "admin").strip(),
            default_vendor_name=os.environ.get("ODOO_DEFAULT_VENDOR", "Ragent IT Hardware Vendor").strip()
            or "Ragent IT Hardware Vendor",
            web_url=os.environ.get("NOTIFY_WEB_URL", "http://localhost:3000").strip().rstrip("/"),
        )


def _ensure_partner(rpc: Any, vendor_name: str) -> int:
    clean = (vendor_name or "Ragent Vendor").strip()
    ids = rpc.execute_kw("res.partner", "search", [[("name", "=ilike", clean)]], {"limit": 1})
    if ids:
        return int(ids[0])
    vals: dict[str, Any] = {
        "name": clean,
        "is_company": True,
        "supplier_rank": 1,
    }
    try:
        return int(rpc.execute_kw("res.partner", "create", [vals]))
    except OdooRPCError:
        vals.pop("supplier_rank", None)
        return int(rpc.execute_kw("res.partner", "create", [vals]))


def _ensure_currency_id(rpc: Any, currency_code: str) -> int | None:
    code = (currency_code or "USD").strip().upper()
    ids = rpc.execute_kw(
        "res.currency",
        "search",
        [[("name", "=", code)]],
        {"limit": 1, "context": {"active_test": False}},
    )
    if not ids:
        return None
    cid = int(ids[0])
    try:
        rows = rpc.execute_kw("res.currency", "read", [[cid]], {"fields": ["active"]})
        if rows and not rows[0].get("active", True):
            rpc.execute_kw("res.currency", "write", [[cid], {"active": True}])
    except OdooRPCError:
        pass
    return cid


def _ensure_purchase_product(rpc: Any, sku: str, name: str, price_unit: float) -> int:
    ids = rpc.execute_kw("product.product", "search", [[("default_code", "=", sku)]], {"limit": 1})
    if ids:
        return int(ids[0])
    vals: dict[str, Any] = {
        "name": name,
        "default_code": sku,
        "type": "consu",
        "purchase_ok": True,
        "sale_ok": False,
        "standard_price": price_unit,
        "list_price": price_unit,
    }
    return int(rpc.execute_kw("product.product", "create", [vals]))


def _ensure_service_product(rpc: Any, code: str, name: str, *, can_be_expensed: bool = False) -> int:
    ids = rpc.execute_kw("product.product", "search", [[("default_code", "=", code)]], {"limit": 1})
    if ids:
        return int(ids[0])
    vals: dict[str, Any] = {
        "name": name,
        "default_code": code,
        "type": "service",
        "purchase_ok": True,
        "sale_ok": False,
        "can_be_expensed": can_be_expensed,
    }
    try:
        return int(rpc.execute_kw("product.product", "create", [vals]))
    except OdooRPCError:
        vals.pop("can_be_expensed", None)
        return int(rpc.execute_kw("product.product", "create", [vals]))


def _ensure_erp_employee(rpc: Any, name: str, department: str) -> int:
    ids = rpc.execute_kw("hr.employee", "search", [[("name", "=", name)]], {"limit": 1})
    if ids:
        return int(ids[0])
    dept_id = _ensure_department(rpc, department)
    return int(rpc.execute_kw(
        "hr.employee",
        "create",
        [{
            "name": name,
            "department_id": dept_id,
            "work_email": _slug_email(name),
        }],
    ))


def create_app(
    config: OdooERPConfig | None = None,
    session_factory=None,
    rpc_client: Any = None,
) -> FastAPI:
    cfg = config or OdooERPConfig.from_env()
    sf = session_factory or (sessions(cfg.database_url) if cfg.database_url else None)
    rpc = rpc_client or OdooRPCClient(cfg.to_hrm_config())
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

    def _resolve_requester_profile(run_id: str) -> tuple[str, str]:
        if sf is not None:
            with sf() as db:
                run = db.get(AgentRun, run_id)
                if run:
                    member = db.get(Member, run.requester_id)
                    if member:
                        return member.display_name or member.subject, member.department or "ops"
        return f"Employee {run_id[:8]}", "ops"

    def authorized(authorization: str = Header(default="")):
        if not cfg.connector_token:
            return
        expected = f"Bearer {cfg.connector_token}".encode("utf-8")
        if not secrets.compare_digest(authorization.encode("utf-8"), expected):
            raise HTTPException(403, "Invalid ERP connector token")

    app = FastAPI(title="Ragent Odoo ERP Bridge", version="0.1.0")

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
                raise HTTPException(503, "Odoo ERP is not configured")
            try:
                ver = rpc.version()
                uid = rpc.authenticate()
                mods = rpc.execute_kw(
                    "ir.module.module",
                    "search_read",
                    [[("name", "in", ["purchase", "hr_expense"]), ("state", "=", "installed")]],
                    {"fields": ["name", "state"]},
                )
                installed = sorted(m["name"] for m in mods)
                if "purchase" not in installed or "hr_expense" not in installed:
                    raise HTTPException(
                        502,
                        f"Missing Odoo ERP modules (installed={installed}, need purchase & hr_expense)",
                    )
                info["odoo_verified"] = True
                info["odoo_server_version"] = ver.get("server_version")
                info["odoo_uid"] = uid
                info["installed_modules"] = installed
            except HTTPException:
                raise
            except OdooRPCError as error:
                raise HTTPException(502, f"Odoo ERP verification failed: {error}") from None
        return info

    @app.get("/inventory", response_model=list[CatalogItem], dependencies=[Depends(authorized)])
    def list_inventory():
        return [
            CatalogItem(
                sku=sku,
                name=CATALOG_NAMES.get(sku, sku),
                on_hand=item.on_hand,
                unit_price_cents=item.unit_price_cents,
                currency=item.currency,
            )
            for sku, item in INVENTORY.items()
        ]

    @app.get("/inventory/{sku}", response_model=Inventory, dependencies=[Depends(authorized)])
    def get_inventory(sku: str):
        if sku not in INVENTORY:
            raise HTTPException(404, "Unknown SKU")
        return INVENTORY[sku]

    @app.get("/orders/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def get_order(tenant_id: UUID, execution_key: UUID):
        stored = _get_stored("odoo_order", str(tenant_id), str(execution_key))
        if stored is None:
            raise HTTPException(404, "Order receipt not found")
        order_id, stored_hash = stored
        return {"order_id": order_id, "payload_hash": stored_hash}

    @app.put("/orders/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def create_order(tenant_id: UUID, execution_key: UUID, proposal: Proposal):
        t_id, e_key = str(tenant_id), str(execution_key)
        checksum = payload_hash(proposal.model_dump())

        existing = _get_stored("odoo_order", t_id, e_key)
        if existing is not None:
            order_id, stored_hash = existing
            if stored_hash != checksum:
                raise HTTPException(409, "Idempotency key is already bound to a different proposal")
            return {"order_id": order_id, "payload_hash": stored_hash}

        if (
            proposal.sku not in INVENTORY
            or proposal.inventory != INVENTORY[proposal.sku]
            or proposal.quantity > proposal.inventory.on_hand
        ):
            raise HTTPException(409, "Proposal exceeds the ERP inventory policy")
        if not cfg.odoo_configured:
            raise HTTPException(503, "Odoo ERP is not configured")

        try:
            partner_id = _ensure_partner(rpc, cfg.default_vendor_name)
            unit_price = proposal.inventory.unit_price_cents / 100.0
            product_name = CATALOG_NAMES.get(proposal.sku, proposal.sku)
            product_id = _ensure_purchase_product(rpc, proposal.sku, product_name, unit_price)
            currency_id = _ensure_currency_id(rpc, proposal.inventory.currency)
            planned = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

            po_vals: dict[str, Any] = {
                "partner_id": partner_id,
                "origin": f"RAGENT-PO-{e_key[:8]}",
                "order_line": [
                    (
                        0,
                        0,
                        {
                            "name": f"[{proposal.sku}] {product_name}",
                            "product_id": product_id,
                            "product_qty": float(proposal.quantity),
                            "price_unit": unit_price,
                            "date_planned": planned,
                        },
                    )
                ],
            }
            if currency_id:
                po_vals["currency_id"] = currency_id

            po_id = int(rpc.execute_kw("purchase.order", "create", [po_vals]))
            try:
                rpc.execute_kw("purchase.order", "button_confirm", [[po_id]])
            except OdooRPCError:
                pass
            rows = rpc.execute_kw("purchase.order", "read", [[po_id]], {"fields": ["name"]})
            po_name = str(rows[0].get("name")) if rows and rows[0].get("name") else f"PO-{po_id}"
        except OdooRPCError as error:
            err_msg = str(error)[:300]
            logger.warning("odoo_create_order_failed run_id=%s error=%s", e_key, err_msg)
            raise HTTPException(502, f"Odoo create purchase order failed: {err_msg}") from None

        receipt_id = f"ODOO-{po_name}"
        saved_id, saved_hash = _save_stored("odoo_order", t_id, e_key, receipt_id, checksum)
        if saved_hash != checksum:
            raise HTTPException(409, "Idempotency key is already bound to a different proposal")
        logger.info("odoo_order_created run_id=%s order_id=%s sku=%s qty=%s", e_key, saved_id, proposal.sku, proposal.quantity)
        return {"order_id": saved_id, "payload_hash": saved_hash, "odoo_id": po_id}

    @app.get("/expenses/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def get_expense(tenant_id: UUID, execution_key: UUID):
        stored = _get_stored("odoo_expense", str(tenant_id), str(execution_key))
        if stored is None:
            raise HTTPException(404, "Expense receipt not found")
        expense_id, stored_hash = stored
        return {"expense_id": expense_id, "payload_hash": stored_hash}

    @app.put("/expenses/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def create_expense(tenant_id: UUID, execution_key: UUID, proposal: ExpenseProposal):
        t_id, e_key = str(tenant_id), str(execution_key)
        checksum = payload_hash(proposal.model_dump())

        existing = _get_stored("odoo_expense", t_id, e_key)
        if existing is not None:
            expense_id, stored_hash = existing
            if stored_hash != checksum:
                raise HTTPException(409, "Idempotency key is already bound to a different proposal")
            return {"expense_id": expense_id, "payload_hash": stored_hash}

        if not cfg.odoo_configured:
            raise HTTPException(503, "Odoo ERP is not configured")

        name, dept = _resolve_requester_profile(e_key)
        try:
            emp_id = _ensure_erp_employee(rpc, name, dept)
            cat_label = EXPENSE_CATEGORY_PRODUCTS.get(proposal.category, EXPENSE_CATEGORY_PRODUCTS["other"])
            product_id = _ensure_service_product(
                rpc,
                f"EXP-{proposal.category.upper()}",
                cat_label,
                can_be_expensed=True,
            )
            currency_id = _ensure_currency_id(rpc, proposal.currency)
            exp_title = f"[Ragent #{e_key[:8]}] {proposal.merchant} - {proposal.description[:120]}"
            exp_vals: dict[str, Any] = {
                "name": exp_title,
                "employee_id": emp_id,
                "product_id": product_id,
                "total_amount_currency": float(proposal.amount),
                "date": proposal.expense_date,
                "payment_mode": "own_account",
                "description": (
                    f"Merchant: {proposal.merchant} | Category: {proposal.category} | "
                    f"Has receipt: {proposal.has_receipt} | Ragent Run: {e_key}"
                ),
            }
            if currency_id:
                exp_vals["currency_id"] = currency_id

            try:
                exp_id = int(rpc.execute_kw("hr.expense", "create", [exp_vals]))
            except OdooRPCError:
                # Fallback for Odoo versions expecting `total_amount` instead of `total_amount_currency`.
                exp_vals["total_amount"] = exp_vals.pop("total_amount_currency")
                exp_id = int(rpc.execute_kw("hr.expense", "create", [exp_vals]))
        except OdooRPCError as error:
            err_msg = str(error)[:300]
            logger.warning("odoo_create_expense_failed run_id=%s error=%s", e_key, err_msg)
            raise HTTPException(502, f"Odoo create expense failed: {err_msg}") from None

        receipt_id = f"ODOO-EXP-{exp_id}"
        saved_id, saved_hash = _save_stored("odoo_expense", t_id, e_key, receipt_id, checksum)
        if saved_hash != checksum:
            raise HTTPException(409, "Idempotency key is already bound to a different proposal")
        logger.info("odoo_expense_created run_id=%s expense_id=%s amount=%s %s", e_key, saved_id, proposal.amount, proposal.currency)
        return {"expense_id": saved_id, "payload_hash": saved_hash, "odoo_id": exp_id}

    @app.get("/contracts/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def get_contract(tenant_id: UUID, execution_key: UUID):
        stored = _get_stored("odoo_contract", str(tenant_id), str(execution_key))
        if stored is None:
            raise HTTPException(404, "Contract receipt not found")
        contract_id, stored_hash = stored
        return {"contract_id": contract_id, "payload_hash": stored_hash}

    @app.put("/contracts/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def create_contract(tenant_id: UUID, execution_key: UUID, proposal: VendorContractProposal):
        t_id, e_key = str(tenant_id), str(execution_key)
        checksum = payload_hash(proposal.model_dump())

        existing = _get_stored("odoo_contract", t_id, e_key)
        if existing is not None:
            contract_id, stored_hash = existing
            if stored_hash != checksum:
                raise HTTPException(409, "Idempotency key is already bound to a different proposal")
            return {"contract_id": contract_id, "payload_hash": stored_hash}

        if not cfg.odoo_configured:
            raise HTTPException(503, "Odoo ERP is not configured")

        try:
            partner_id = _ensure_partner(rpc, proposal.vendor_name)
            product_id = _ensure_service_product(
                rpc,
                "SVC-CONTRACT",
                "Dịch vụ / Hợp đồng nhà cung cấp (Ragent)",
                can_be_expensed=False,
            )
            currency_id = _ensure_currency_id(rpc, proposal.currency)
            planned = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            po_vals: dict[str, Any] = {
                "partner_id": partner_id,
                "origin": f"RAGENT-VC-{e_key[:8]}",
                "notes": (
                    f"Vendor Contract via Ragent #{e_key[:8]} | "
                    f"Scope: {proposal.service_scope} | "
                    f"Duration: {proposal.duration_months} months | "
                    f"NDA signed: {proposal.has_nda}"
                ),
                "order_line": [
                    (
                        0,
                        0,
                        {
                            "name": f"[Hợp đồng {proposal.duration_months}T] {proposal.service_scope[:160]}",
                            "product_id": product_id,
                            "product_qty": 1.0,
                            "price_unit": float(proposal.contract_value),
                            "date_planned": planned,
                        },
                    )
                ],
            }
            if currency_id:
                po_vals["currency_id"] = currency_id

            po_id = int(rpc.execute_kw("purchase.order", "create", [po_vals]))
            try:
                rpc.execute_kw("purchase.order", "button_confirm", [[po_id]])
            except OdooRPCError:
                pass
            rows = rpc.execute_kw("purchase.order", "read", [[po_id]], {"fields": ["name"]})
            po_name = str(rows[0].get("name")) if rows and rows[0].get("name") else f"VC-{po_id}"
        except OdooRPCError as error:
            err_msg = str(error)[:300]
            logger.warning("odoo_create_contract_failed run_id=%s error=%s", e_key, err_msg)
            raise HTTPException(502, f"Odoo create vendor contract failed: {err_msg}") from None

        receipt_id = f"ODOO-VC-{po_name}"
        saved_id, saved_hash = _save_stored("odoo_contract", t_id, e_key, receipt_id, checksum)
        if saved_hash != checksum:
            raise HTTPException(409, "Idempotency key is already bound to a different proposal")
        logger.info("odoo_contract_created run_id=%s contract_id=%s vendor=%s", e_key, saved_id, proposal.vendor_name)
        return {"contract_id": saved_id, "payload_hash": saved_hash, "odoo_id": po_id}

    return app
