from datetime import date

from fastapi.testclient import TestClient

from ragent.agent.connectors import ConnectorBundle, HTTPConnectorAdapter
from ragent.db import sessions
from ragent.models import Base
from ragent.odoo_hrm_bridge import OdooHRMConfig, create_app


class FakeOdooRPC:
    """In-memory Odoo XML-RPC double simulating hr.department, hr.employee, hr.leave.type, hr.leave.allocation, hr.leave."""

    def __init__(self):
        self.seq = 1
        self.records: dict[str, dict[int, dict]] = {
            "hr.department": {},
            "hr.employee": {},
            "hr.leave.type": {},
            "hr.leave.allocation": {},
            "hr.leave": {},
            "ir.module.module": {
                1: {"id": 1, "name": "hr", "state": "installed"},
                2: {"id": 2, "name": "hr_holidays", "state": "installed"},
            },
        }

    def version(self):
        return {"server_version": "18.0-20250101"}

    def authenticate(self):
        return 2

    def _matches(self, rec: dict, domain: list) -> bool:
        for cond in domain:
            field, op, val = cond
            actual = rec.get(field)
            if op == "=" and actual != val:
                return False
            if op == "=ilike" and str(actual or "").casefold() != str(val).casefold():
                return False
            if op == "in" and actual not in val:
                return False
        return True

    def execute_kw(self, model: str, method: str, args: list, kwargs: dict | None = None):
        kwargs = kwargs or {}
        table = self.records[model]
        if method == "search":
            domain = args[0] if args else []
            hits = [rid for rid, rec in table.items() if self._matches(rec, domain)]
            if "limit" in kwargs:
                hits = hits[: kwargs["limit"]]
            return hits
        if method == "search_read":
            domain = args[0] if args else []
            fields = kwargs.get("fields")
            rows = []
            for rec in table.values():
                if self._matches(rec, domain):
                    rows.append({f: rec.get(f) for f in fields} if fields else dict(rec))
            return rows
        if method == "read":
            ids = args[0] if args else []
            fields = kwargs.get("fields")
            rows = []
            for rid in ids:
                if rid in table:
                    rec = table[rid]
                    rows.append({f: rec.get(f) for f in fields} if fields else dict(rec))
            return rows
        if method == "create":
            vals = dict(args[0])
            rid = self.seq
            self.seq += 1
            vals["id"] = rid
            if model == "hr.leave":
                d1 = date.fromisoformat(vals["request_date_from"])
                d2 = date.fromisoformat(vals["request_date_to"])
                vals["number_of_days"] = float((d2 - d1).days + 1)
                vals["state"] = "confirm"
            elif model == "hr.leave.allocation":
                vals["state"] = "confirm"
            table[rid] = vals
            return rid
        if method == "action_approve":
            for rid in args[0]:
                if rid in table:
                    # Simulate Odoo's default 2-step 'both' leave_validation_type: confirm -> validate1
                    table[rid]["state"] = "validate1" if model == "hr.leave" else "validate"
            return True
        if method == "action_validate":
            for rid in args[0]:
                if rid in table:
                    table[rid]["state"] = "validate"
            return True
        raise AssertionError(f"Unsupported FakeOdooRPC call: {model}.{method}")


def _make_config(**overrides) -> OdooHRMConfig:
    base = dict(
        connector_token="hrm-bridge-secret",
        database_url="",
        odoo_url="http://odoo.test:8069",
        odoo_db="odoo",
        odoo_user="admin",
        odoo_password="admin",
        default_annual_days=12,
        default_sick_days=30,
    )
    base.update(overrides)
    return OdooHRMConfig(**base)


def test_odoo_hrm_bridge_health_auth_leave_balance_and_idempotency(tmp_path):
    rpc = FakeOdooRPC()
    sf = sessions(f"sqlite:///{tmp_path / 'odoo_bridge.db'}")
    Base.metadata.create_all(sf.kw["bind"])
    client = TestClient(create_app(_make_config(), session_factory=sf, rpc_client=rpc))

    # Health & live RPC verification
    h = client.get("/health?verify=1")
    assert h.status_code == 200
    assert h.json()["odoo_verified"] is True
    assert h.json()["installed_modules"] == ["hr", "hr_holidays"]

    headers = {"Authorization": "Bearer hrm-bridge-secret"}
    # Auth enforcement
    assert client.get("/leave-balance/member-1").status_code == 403
    assert client.get("/leave-balance/member-1", headers={"Authorization": "Bearer bad"}).status_code == 403

    # Initial leave balance auto-provisions employee & 12-day allocation in Odoo
    bal1 = client.get("/leave-balance/member-1", headers=headers)
    assert bal1.status_code == 200
    assert bal1.json() == {"annual_remaining_days": 12, "sick_remaining_days": 30}

    tenant_id = "11111111-1111-1111-1111-111111111111"
    run_id = "22222222-2222-2222-2222-222222222222"
    leave_payload = {
        "leave_type": "annual",
        "start_date": "2026-12-20",
        "end_date": "2026-12-22",
        "days": 3,
        "reason": "Về quê thăm gia đình",
        "remaining_balance_days": 12,
    }
    assert client.get(f"/leaves/{tenant_id}/{run_id}", headers=headers).status_code == 404

    r1 = client.put(f"/leaves/{tenant_id}/{run_id}", json=leave_payload, headers=headers)
    assert r1.status_code == 200
    assert r1.json()["leave_id"].startswith("ODOO-LV-")
    assert len(rpc.records["hr.leave"]) == 1
    assert next(iter(rpc.records["hr.leave"].values()))["state"] == "validate"

    # Idempotent replay returns exact same receipt without duplicating hr.leave
    r2 = client.put(f"/leaves/{tenant_id}/{run_id}", json=leave_payload, headers=headers)
    assert r2.status_code == 200
    assert r2.json()["leave_id"] == r1.json()["leave_id"]
    assert len(rpc.records["hr.leave"]) == 1

    # Conflicting payload -> 409
    assert client.put(
        f"/leaves/{tenant_id}/{run_id}",
        json={**leave_payload, "days": 4},
        headers=headers,
    ).status_code == 409

    # Onboarding creates hr.department + hr.employee idempotently
    onb_run_id = "33333333-3333-3333-3333-333333333333"
    onb_payload = {
        "employee_name": "Nguyễn Văn An",
        "role_title": "Backend Engineer",
        "department": "ops",
        "start_date": "2027-01-05",
        "equipment_bundle": ["LAP-100", "MON-200"],
        "systems": ["email", "git", "vpn"],
    }
    o1 = client.put(f"/onboardings/{tenant_id}/{onb_run_id}", json=onb_payload, headers=headers)
    assert o1.status_code == 200
    assert o1.json()["onboarding_id"].startswith("ODOO-EMP-")
    assert any(emp["name"] == "Nguyễn Văn An" for emp in rpc.records["hr.employee"].values())

    # Replay onboarding returns same receipt
    o2 = client.put(f"/onboardings/{tenant_id}/{onb_run_id}", json=onb_payload, headers=headers)
    assert o2.status_code == 200
    assert o2.json()["onboarding_id"] == o1.json()["onboarding_id"]


def test_end_to_end_ragent_leave_and_onboarding_with_odoo_hrm_bridge(env):
    rpc = FakeOdooRPC()
    bridge_app = create_app(_make_config(), session_factory=env.db, rpc_client=rpc)

    hrm_adapter = HTTPConnectorAdapter("http://odoo-hrm-bridge.test", "hrm-bridge-secret")
    hrm_adapter.http = TestClient(bridge_app, headers={"Authorization": "Bearer hrm-bridge-secret"})
    env.services.connectors = ConnectorBundle(
        erp=env.services.sandbox,
        itsm=env.services.sandbox,
        hrm=hrm_adapter,
        iam=env.services.sandbox,
    )

    # 1. Leave request: alice starts with 12 days in Odoo, takes 3 days -> succeeds -> balance drops to 9!
    r_lv = env.client.post(
        "/v1/agent/runs",
        json={"workflow_id": "leave-request", "input": {"request": "Xin nghỉ phép năm từ 20/12 đến 22/12 để về quê"}},
        headers=env.auth("alice"),
    )
    assert r_lv.status_code == 202
    lv_id = r_lv.json()["id"]
    for _ in range(10):
        if not env.process():
            break
    lv_run = env.client.get(f"/v1/agent/runs/{lv_id}", headers=env.auth("alice")).json()
    assert lv_run["status"] == "pending_approval"
    assert lv_run["proposal"]["remaining_balance_days"] == 12

    env.client.post(
        f"/v1/approvals/{lv_run['approval']['id']}/decision",
        json={"decision": "approve", "proposal_hash": lv_run["approval"]["proposal_hash"]},
        headers=env.auth("linh"),
    )
    for _ in range(10):
        if not env.process():
            break
    lv_final = env.client.get(f"/v1/agent/runs/{lv_id}", headers=env.auth("alice")).json()
    assert lv_final["status"] == "succeeded"
    assert lv_final["result"]["leave_id"].startswith("ODOO-LV-")

    # Second leave request immediately sees real updated balance (9 days left in Odoo!)
    r_lv2 = env.client.post(
        "/v1/agent/runs",
        json={"workflow_id": "leave-request", "input": {"request": "Xin nghỉ phép năm từ 28/12 đến 29/12 để giải quyết việc cá nhân"}},
        headers=env.auth("alice"),
    )
    lv2_id = r_lv2.json()["id"]
    for _ in range(10):
        if not env.process():
            break
    lv2_run = env.client.get(f"/v1/agent/runs/{lv2_id}", headers=env.auth("alice")).json()
    assert lv2_run["proposal"]["remaining_balance_days"] == 9

    # 2. Onboarding: creates real hr.employee in Odoo!
    r_onb = env.client.post(
        "/v1/agent/runs",
        json={
            "workflow_id": "onboarding",
            "input": {"request": "Onboarding Trần Thị Lan, vị trí Data Engineer, phòng ops, nhận việc 10/01"},
        },
        headers=env.auth("alice"),
    )
    assert r_onb.status_code == 202
    onb_id = r_onb.json()["id"]
    for _ in range(10):
        if not env.process():
            break
    onb_run = env.client.get(f"/v1/agent/runs/{onb_id}", headers=env.auth("alice")).json()
    assert onb_run["status"] == "pending_approval"
    env.client.post(
        f"/v1/approvals/{onb_run['approval']['id']}/decision",
        json={"decision": "approve", "proposal_hash": onb_run["approval"]["proposal_hash"]},
        headers=env.auth("linh"),
    )
    for _ in range(10):
        if not env.process():
            break
    onb_final = env.client.get(f"/v1/agent/runs/{onb_id}", headers=env.auth("alice")).json()
    assert onb_final["status"] == "succeeded"
    assert onb_final["result"]["onboarding_id"].startswith("ODOO-EMP-")
    assert any("Lan" in emp["name"] for emp in rpc.records["hr.employee"].values())
