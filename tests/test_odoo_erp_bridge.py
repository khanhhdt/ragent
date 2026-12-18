from fastapi.testclient import TestClient

from ragent.agent.connectors import ConnectorBundle, HTTPConnectorAdapter
from ragent.db import sessions
from ragent.models import Base
from ragent.odoo_erp_bridge import OdooERPConfig, create_app


class FakeOdooERPRPC:
    """In-memory Odoo XML-RPC double simulating purchase.order, hr.expense, res.partner, product.product, res.currency."""

    def __init__(self):
        self.seq = 1
        self.po_seq = 1
        self.records: dict[str, dict[int, dict]] = {
            "res.partner": {},
            "product.product": {},
            "res.currency": {
                1: {"id": 1, "name": "USD", "active": True},
                2: {"id": 2, "name": "VND", "active": False},
            },
            "hr.department": {},
            "hr.employee": {},
            "purchase.order": {},
            "hr.expense": {},
            "ir.module.module": {
                1: {"id": 1, "name": "purchase", "state": "installed"},
                2: {"id": 2, "name": "hr_expense", "state": "installed"},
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
            return [
                ({f: rec.get(f) for f in fields} if fields else dict(rec))
                for rec in table.values()
                if self._matches(rec, domain)
            ]
        if method == "read":
            ids = args[0] if args else []
            fields = kwargs.get("fields")
            return [
                ({f: table[rid].get(f) for f in fields} if fields else dict(table[rid]))
                for rid in ids if rid in table
            ]
        if method == "write":
            ids, vals = args[0], args[1]
            for rid in ids:
                if rid in table:
                    table[rid].update(vals)
            return True
        if method == "create":
            vals = dict(args[0])
            rid = self.seq
            self.seq += 1
            vals["id"] = rid
            if model == "purchase.order":
                vals["name"] = f"P{self.po_seq:05d}"
                self.po_seq += 1
                vals["state"] = "draft"
            table[rid] = vals
            return rid
        if method == "button_confirm":
            for rid in args[0]:
                if rid in table:
                    table[rid]["state"] = "purchase"
            return True
        raise AssertionError(f"Unsupported FakeOdooERPRPC call: {model}.{method}")


def _make_config(**overrides) -> OdooERPConfig:
    base = dict(
        connector_token="erp-bridge-secret",
        database_url="",
        odoo_url="http://odoo.test:8069",
        odoo_db="odoo",
        odoo_user="admin",
        odoo_password="admin",
    )
    base.update(overrides)
    return OdooERPConfig(**base)


def test_odoo_erp_bridge_health_auth_inventory_and_idempotency(tmp_path):
    rpc = FakeOdooERPRPC()
    sf = sessions(f"sqlite:///{tmp_path / 'erp_bridge.db'}")
    Base.metadata.create_all(sf.kw["bind"])
    client = TestClient(create_app(_make_config(), session_factory=sf, rpc_client=rpc))

    # Health verify
    h = client.get("/health?verify=1")
    assert h.status_code == 200
    assert h.json()["odoo_verified"] is True
    assert h.json()["installed_modules"] == ["hr_expense", "purchase"]

    headers = {"Authorization": "Bearer erp-bridge-secret"}
    assert client.get("/inventory").status_code == 403
    inv = client.get("/inventory", headers=headers)
    assert inv.status_code == 200
    assert any(item["sku"] == "LAP-100" for item in inv.json())

    tenant_id = "11111111-1111-1111-1111-111111111111"
    run_id = "22222222-2222-2222-2222-222222222222"
    po_payload = {
        "sku": "LAP-100",
        "quantity": 2,
        "inventory": {"on_hand": 5, "unit_price_cents": 96000, "currency": "USD"},
    }
    r1 = client.put(f"/orders/{tenant_id}/{run_id}", json=po_payload, headers=headers)
    assert r1.status_code == 200
    assert r1.json()["order_id"] == "ODOO-P00001"
    assert next(iter(rpc.records["purchase.order"].values()))["state"] == "purchase"

    # Idempotent replay
    r2 = client.put(f"/orders/{tenant_id}/{run_id}", json=po_payload, headers=headers)
    assert r2.status_code == 200 and r2.json()["order_id"] == "ODOO-P00001"
    assert len(rpc.records["purchase.order"]) == 1

    # Conflicting payload -> 409
    assert client.put(
        f"/orders/{tenant_id}/{run_id}",
        json={**po_payload, "quantity": 3},
        headers=headers,
    ).status_code == 409


def test_end_to_end_erp_three_workflows_with_two_step_approval(env):
    rpc = FakeOdooERPRPC()
    bridge_app = create_app(_make_config(), session_factory=env.db, rpc_client=rpc)

    erp_adapter = HTTPConnectorAdapter("http://odoo-erp-bridge.test", "erp-bridge-secret")
    erp_adapter.http = TestClient(bridge_app, headers={"Authorization": "Bearer erp-bridge-secret"})
    env.services.connectors = ConnectorBundle(
        erp=erp_adapter,
        itsm=env.services.sandbox,
        hrm=env.services.sandbox,
        iam=env.services.sandbox,
    )

    # Enable require_two_step_approval=True (Manager -> Admin) on all 3 ERP workflows!
    for wf_id in ("purchase", "expense-claim", "vendor-contract"):
        r_pol = env.client.put(
            f"/v1/agent/policies/{wf_id}",
            json={"enabled": True, "require_two_step_approval": True},
            headers=env.auth("admin"),
        )
        assert r_pol.status_code == 200
        assert r_pol.json()["require_two_step_approval"] is True

    def _run_two_step(workflow_id: str, request_text: str):
        run_id = env.client.post(
            "/v1/agent/runs",
            json={"workflow_id": workflow_id, "input": {"request": request_text}},
            headers=env.auth("alice"),
        ).json()["id"]
        for _ in range(10):
            if not env.process():
                break
        r1 = env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("alice")).json()
        assert r1["status"] == "pending_approval"
        assert r1["approval"]["required_role"] == "manager"

        # Step 1: Manager (linh) approves -> escalates to Admin (NOT executed yet!)
        s1 = env.client.post(
            f"/v1/approvals/{r1['approval']['id']}/decision",
            json={"decision": "approve", "proposal_hash": r1["approval"]["proposal_hash"]},
            headers=env.auth("linh"),
        )
        assert s1.status_code == 202 and s1.json()["status"] == "pending_approval"

        r2 = env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("admin")).json()
        assert r2["approval"]["required_role"] == "admin"

        # Step 2: Admin approves -> executes against Odoo ERP Bridge!
        s2 = env.client.post(
            f"/v1/approvals/{r2['approval']['id']}/decision",
            json={"decision": "approve", "proposal_hash": r2["approval"]["proposal_hash"]},
            headers=env.auth("admin"),
        )
        assert s2.status_code == 202 and s2.json()["status"] == "approved"
        for _ in range(10):
            if not env.process():
                break
        return env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("alice")).json()

    # 1. Purchase -> confirmed PO in Odoo
    po_res = _run_two_step("purchase", "Mua 2 máy LAP-100 cho nhóm vận hành")
    assert po_res["status"] == "succeeded"
    assert po_res["result"]["order_id"].startswith("ODOO-P")

    # 2. Expense claim -> hr.expense in Odoo (also auto-activates VND currency!)
    exp_res = _run_two_step("expense-claim", "Hoàn ứng 1,2 triệu tiếp khách tại nhà hàng ABC ngày 12/12")
    assert exp_res["status"] == "succeeded"
    assert exp_res["result"]["expense_id"].startswith("ODOO-EXP-")
    assert rpc.records["res.currency"][2]["active"] is True
    assert len(rpc.records["hr.expense"]) == 1

    # 3. Vendor contract -> res.partner + confirmed purchase.order in Odoo
    vc_res = _run_two_step(
        "vendor-contract",
        "Duyệt hợp đồng nhà cung cấp CloudVN dịch vụ giám sát giá trị 30 triệu trong 12 tháng, đã có NDA",
    )
    assert vc_res["status"] == "succeeded"
    assert vc_res["result"]["contract_id"].startswith("ODOO-VC-P")
    assert any(p["name"] == "CloudVN" for p in rpc.records["res.partner"].values())
