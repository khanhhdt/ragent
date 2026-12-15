import hmac
import json
from datetime import timedelta

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select

from ragent.agent.connectors import HTTPConnectorAdapter, build_connectors
from ragent.agent.housekeeping import emit_sla_warnings
from ragent.agent.notifications import dispatch_notifications, sign_webhook_payload
from ragent.agent.redaction import redact_dict, redact_text
from ragent.agent.sandbox import TerminalSandboxError, payload_hash
from ragent.config import Settings
from ragent.contracts import Proposal
from ragent.models import Approval, utcnow


def _drain(env, limit=20):
    for _ in range(limit):
        if not env.process():
            break


def test_migration_0010_roundtrip(tmp_path, monkeypatch):
    db_file = tmp_path / "mig10.db"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "0009")
    command.upgrade(cfg, "0010")
    command.downgrade(cfg, "0009")
    command.upgrade(cfg, "head")
    command.check(cfg)


def test_attachment_upload_acl_and_receipt_verification_on_resubmit(env):
    emp_headers = env.auth("alice")
    mgr_headers = env.auth("linh")
    admin_headers = env.auth("admin")
    outsider_headers = env.auth("minh")

    # Submit expense claim missing receipt -> escalates to admin
    r = env.client.post(
        "/v1/agent/runs",
        json={"workflow_id": "expense-claim", "input": {"request": "Hoàn ứng 1,2 triệu tiếp khách tại ABC (không có hóa đơn)"}},
        headers=emp_headers,
    )
    assert r.status_code == 202
    run_id = r.json()["id"]
    _drain(env)

    run = env.client.get(f"/v1/agent/runs/{run_id}", headers=emp_headers).json()
    assert run["status"] == "pending_approval"
    assert run["proposal"]["has_receipt"] is False
    assert run["approval"]["required_role"] == "admin"

    # Admin requests changes (asks requester to upload receipt)
    r_chg = env.client.post(
        f"/v1/approvals/{run['approval']['id']}/decision",
        json={
            "decision": "request_changes",
            "proposal_hash": run["approval"]["proposal_hash"],
            "comment": "Vui lòng đính kèm file hóa đơn",
        },
        headers=admin_headers,
    )
    assert r_chg.status_code == 202
    assert r_chg.json()["status"] == "changes_requested"

    # Reject unsupported file extension
    r_bad = env.client.post(
        f"/v1/agent/runs/{run_id}/attachments",
        data={"kind": "receipt"},
        files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
        headers=emp_headers,
    )
    assert r_bad.status_code == 415

    # Upload real PDF receipt attachment
    r_att = env.client.post(
        f"/v1/agent/runs/{run_id}/attachments",
        data={"kind": "receipt"},
        files={"file": ("receipt-abc.pdf", b"%PDF-1.4 fake receipt bytes", "application/pdf")},
        headers=emp_headers,
    )
    assert r_att.status_code == 201
    att = r_att.json()
    assert att["kind"] == "receipt"
    assert att["filename"] == "receipt-abc.pdf"

    # ACL check on attachment download: requester & admin OK, outsider 404
    dl_emp = env.client.get(att["url"], headers=emp_headers)
    assert dl_emp.status_code == 200
    assert dl_emp.content == b"%PDF-1.4 fake receipt bytes"
    assert env.client.get(att["url"], headers=admin_headers).status_code == 200
    assert env.client.get(att["url"], headers=outsider_headers).status_code == 404

    # Resubmit -> uploaded receipt attachment satisfies has_receipt=True -> standard manager approval!
    r_resub = env.client.post(
        f"/v1/agent/runs/{run_id}/resubmit",
        json={"request": "Hoàn ứng 1,2 triệu tiếp khách tại ABC, đã bổ sung hóa đơn"},
        headers=emp_headers,
    )
    assert r_resub.status_code == 200
    assert r_resub.json()["status"] == "queued"
    _drain(env)

    run2 = env.client.get(f"/v1/agent/runs/{run_id}", headers=emp_headers).json()
    assert run2["status"] == "pending_approval"
    assert run2["proposal"]["has_receipt"] is True
    assert run2["approval"]["required_role"] == "manager"
    assert run2["approval"]["step_order"] == 2
    assert len(run2["attachments"]) == 1

    # Manager approves and executes
    r_app = env.client.post(
        f"/v1/approvals/{run2['approval']['id']}/decision",
        json={"decision": "approve", "proposal_hash": run2["approval"]["proposal_hash"]},
        headers=mgr_headers,
    )
    assert r_app.status_code == 202
    assert r_app.json()["status"] == "approved"
    _drain(env)

    final = env.client.get(f"/v1/agent/runs/{run_id}", headers=emp_headers).json()
    assert final["status"] == "succeeded"
    assert final["result"]["expense_id"]


def test_two_step_sequential_approval_manager_then_admin(env):
    emp_headers = env.auth("alice")
    mgr_headers = env.auth("linh")
    admin_headers = env.auth("admin")

    # Enable two-step approval on purchase
    pol = env.client.put(
        "/v1/agent/policies/purchase",
        json={"enabled": True, "require_two_step_approval": True},
        headers=admin_headers,
    )
    assert pol.status_code == 200
    assert pol.json()["require_two_step_approval"] is True

    run_id = env.client.post(
        "/v1/agent/runs",
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}},
        headers=emp_headers,
    ).json()["id"]
    _drain(env)

    run1 = env.client.get(f"/v1/agent/runs/{run_id}", headers=emp_headers).json()
    assert run1["status"] == "pending_approval"
    assert run1["analysis"]["policy"]["approval_steps"] == ["manager", "admin"]
    assert run1["approval"]["step_order"] == 1
    assert run1["approval"]["required_role"] == "manager"

    # Admin cannot skip Step 1 (manager must approve first)
    skip = env.client.post(
        f"/v1/approvals/{run1['approval']['id']}/decision",
        json={"decision": "approve", "proposal_hash": run1["approval"]["proposal_hash"]},
        headers=admin_headers,
    )
    assert skip.status_code == 404

    # Manager approves Step 1 -> escalates to Step 2 (admin), still pending_approval (NOT executed!)
    step1 = env.client.post(
        f"/v1/approvals/{run1['approval']['id']}/decision",
        json={"decision": "approve", "proposal_hash": run1["approval"]["proposal_hash"], "comment": "Step 1 OK"},
        headers=mgr_headers,
    )
    assert step1.status_code == 202
    assert step1.json()["status"] == "pending_approval"
    _drain(env)

    run2 = env.client.get(f"/v1/agent/runs/{run_id}", headers=admin_headers).json()
    assert run2["status"] == "pending_approval"
    assert run2["approval"]["step_order"] == 2
    assert run2["approval"]["required_role"] == "admin"
    assert len(run2["approval_history"]) == 2
    assert run2["result"] is None

    # Manager cannot approve Step 2
    bad_s2 = env.client.post(
        f"/v1/approvals/{run2['approval']['id']}/decision",
        json={"decision": "approve", "proposal_hash": run2["approval"]["proposal_hash"]},
        headers=mgr_headers,
    )
    assert bad_s2.status_code == 404

    # Admin approves Step 2 -> executes and succeeds
    step2 = env.client.post(
        f"/v1/approvals/{run2['approval']['id']}/decision",
        json={"decision": "approve", "proposal_hash": run2["approval"]["proposal_hash"], "comment": "Step 2 OK"},
        headers=admin_headers,
    )
    assert step2.status_code == 202
    assert step2.json()["status"] == "approved"
    _drain(env)

    final = env.client.get(f"/v1/agent/runs/{run_id}", headers=emp_headers).json()
    assert final["status"] == "succeeded"
    assert final["result"]["order_id"]


def test_approval_delegation_ooo_and_separation_of_duties(env):
    emp_headers = env.auth("alice")
    colleague_headers = env.auth("minh")
    mgr_headers = env.auth("linh")

    # minh is an employee in alpha/finance -> cannot approve initially
    colleague_me = env.client.get("/v1/me", headers=colleague_headers).json()
    assert colleague_me["can_approve"] is False
    assert env.client.get("/v1/approvals", headers=colleague_headers).status_code == 403

    # Manager linh (ops) delegates approval authority for 'purchase' to minh
    r_del = env.client.post(
        "/v1/agent/delegations",
        json={"delegate_id": colleague_me["id"], "workflow_id": "purchase", "duration_hours": 12},
        headers=mgr_headers,
    )
    assert r_del.status_code == 201
    delegation_id = r_del.json()["id"]

    # minh now has can_approve=True
    assert env.client.get("/v1/me", headers=colleague_headers).json()["can_approve"] is True

    # alice (ops) creates purchase run -> minh sees it and approves on manager linh's behalf!
    run_id = env.client.post(
        "/v1/agent/runs",
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}},
        headers=emp_headers,
    ).json()["id"]
    _drain(env)

    queue = env.client.get("/v1/approvals?status=pending", headers=colleague_headers).json()
    assert any(item["id"] == run_id for item in queue)
    target = next(item for item in queue if item["id"] == run_id)

    dec = env.client.post(
        f"/v1/approvals/{target['approval']['id']}/decision",
        json={"decision": "approve", "proposal_hash": target["approval"]["proposal_hash"]},
        headers=colleague_headers,
    )
    assert dec.status_code == 202
    _drain(env)
    assert env.client.get(f"/v1/agent/runs/{run_id}", headers=emp_headers).json()["status"] == "succeeded"

    # Separation of duties: even if admin delegates to minh, minh STILL cannot approve minh's OWN run!
    admin_del = env.client.post(
        "/v1/agent/delegations",
        json={"delegate_id": colleague_me["id"], "duration_hours": 12},
        headers=env.auth("admin"),
    )
    assert admin_del.status_code == 201
    own_id = env.client.post(
        "/v1/agent/runs",
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 KEY-300"}},
        headers=colleague_headers,
    ).json()["id"]
    _drain(env)
    own_run = env.client.get(f"/v1/agent/runs/{own_id}", headers=colleague_headers).json()
    self_app = env.client.post(
        f"/v1/approvals/{own_run['approval']['id']}/decision",
        json={"decision": "approve", "proposal_hash": own_run["approval"]["proposal_hash"]},
        headers=colleague_headers,
    )
    assert self_app.status_code == 404

    # Revoke both delegations -> minh loses access again
    assert env.client.delete(f"/v1/agent/delegations/{delegation_id}", headers=mgr_headers).status_code == 200
    assert env.client.delete(f"/v1/agent/delegations/{admin_del.json()['id']}", headers=env.auth("admin")).status_code == 200
    assert env.client.get("/v1/me", headers=colleague_headers).json()["can_approve"] is False
    assert env.client.get("/v1/approvals", headers=colleague_headers).status_code == 403


def test_notification_outbox_hmac_webhook_and_sla_warning(env):
    emp_headers = env.auth("alice")
    admin_headers = env.auth("admin")

    secret = "test-webhook-secret-key"
    env.services.settings.agent_webhook_url = "https://hooks.internal.test/agent"
    env.services.settings.agent_webhook_secret = type(env.services.settings.agent_webhook_secret)(secret)
    env.services.settings.agent_sla_warning_seconds = 3600

    run_id = env.client.post(
        "/v1/agent/runs",
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}},
        headers=emp_headers,
    ).json()["id"]
    _drain(env)

    # Backdate approval expiry to 10 minutes from now so SLA warning triggers
    with env.services.sessions.begin() as db:
        app_row = db.scalar(select(Approval).where(Approval.run_id == run_id))
        app_row.expires_at = utcnow() + timedelta(minutes=10)

    assert emit_sla_warnings(env.services) == 1
    # Running again must NOT duplicate SLA warnings
    assert emit_sla_warnings(env.services) == 0

    received = []

    def handler(request: httpx.Request) -> httpx.Response:
        sig = request.headers.get("X-Ragent-Signature", "")
        expected = sign_webhook_payload(secret, request.content)
        received.append({
            "event": request.headers.get("X-Ragent-Event"),
            "valid_sig": hmac.compare_digest(sig, expected),
            "payload": json.loads(request.content.decode("utf-8")),
        })
        return httpx.Response(200, json={"ok": True})

    mock_http = httpx.Client(transport=httpx.MockTransport(handler))
    res = dispatch_notifications(env.services, http_client=mock_http)
    assert res["sent"] >= 2
    assert res["failed"] == 0
    assert all(item["valid_sig"] for item in received)
    events = {item["event"] for item in received}
    assert "approval_requested" in events
    assert "approval_sla_warning" in events

    # Admin can inspect notification outbox via API
    notif_resp = env.client.get("/v1/agent/notifications", headers=admin_headers)
    assert notif_resp.status_code == 200
    assert all(row["status"] == "sent" for row in notif_resp.json())


def test_audit_redaction_and_json_csv_export(env):
    assert "[REDACTED_EMAIL]" in redact_text("Contact bob.smith@company.vn")
    assert "[REDACTED_PHONE]" in redact_text("Call 0987654321 now")
    assert "[REDACTED_ID]" in redact_text("CCCD 012345678912")
    assert "[REDACTED]" in redact_text("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9")
    assert redact_dict({"api_key": "secret-123", "note": "email a@b.com"}) == {
        "api_key": "[REDACTED]",
        "note": "email [REDACTED_EMAIL]",
    }

    emp_headers = env.auth("alice")
    admin_headers = env.auth("admin")

    run_id = env.client.post(
        "/v1/agent/runs",
        json={
            "workflow_id": "it-ticket",
            "input": {"request": "Lỗi VPN của user.a@corp.vn, SĐT 0912345678, CCCD 079090001234, token=secret_xyz999"},
        },
        headers=emp_headers,
    ).json()["id"]
    _drain(env)

    # Employee cannot export audit logs
    assert env.client.get("/v1/agent/audit/export", headers=emp_headers).status_code == 403

    # JSON export redacts PII
    json_export = env.client.get("/v1/agent/audit/export?format=json", headers=admin_headers)
    assert json_export.status_code == 200
    body_str = json_export.text
    assert run_id in body_str
    assert "user.a@corp.vn" not in body_str
    assert "0912345678" not in body_str
    assert "079090001234" not in body_str
    assert "secret_xyz999" not in body_str
    assert "[REDACTED_EMAIL]" in body_str

    # CSV export redacts PII and returns text/csv
    csv_export = env.client.get("/v1/agent/audit/export?format=csv", headers=admin_headers)
    assert csv_export.status_code == 200
    assert "text/csv" in csv_export.headers["content-type"]
    assert "event_id,created_at,run_id" in csv_export.text
    assert "user.a@corp.vn" not in csv_export.text


def test_http_connector_adapter_auth_idempotency_and_reconciliation():
    store: dict[str, dict] = {}

    def mock_erp(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == "Bearer erp-prod-token"
        path = request.url.path
        if request.method == "GET":
            if path not in store:
                return httpx.Response(404, json={"detail": "Not found"})
            return httpx.Response(200, json=store[path])
        if request.method == "PUT":
            assert request.headers.get("idempotency-key")
            payload = json.loads(request.content.decode("utf-8"))
            if payload.get("quantity", 0) > 5:
                return httpx.Response(409, json={"detail": "Exceeds ERP cap"})
            receipt = {"order_id": "ERP-PO-001", "payload_hash": payload_hash(payload)}
            store[path] = receipt
            return httpx.Response(200, json=receipt)
        return httpx.Response(405)

    adapter = HTTPConnectorAdapter(
        "https://erp.internal.test",
        "erp-prod-token",
        transport=httpx.MockTransport(mock_erp),
    )
    prop = Proposal(sku="LAP-100", quantity=2, inventory={"on_hand": 5, "unit_price_cents": 96000, "currency": "USD"})
    receipt = adapter.order("t-1", "run-1", prop)
    assert receipt["order_id"] == "ERP-PO-001"

    # Lookup receipt returns the exact receipt
    found = adapter.lookup_receipt("order", "t-1", "run-1", receipt["payload_hash"])
    assert found and found["order_id"] == "ERP-PO-001"
    assert adapter.lookup_receipt("order", "t-1", "run-missing", receipt["payload_hash"]) is None

    # 409 conflict maps to TerminalSandboxError
    bad_prop = Proposal(sku="LAP-100", quantity=10, inventory={"on_hand": 5, "unit_price_cents": 96000, "currency": "USD"})
    with pytest.raises(TerminalSandboxError, match="Exceeds ERP cap"):
        adapter.order("t-1", "run-2", bad_prop)

    # Domain routing in build_connectors
    settings = Settings(
        _env_file=None,
        erp_connector_url="https://erp.internal.test",
        erp_connector_token="erp-tok",
        itsm_connector_url="https://itsm.internal.test",
        itsm_connector_token="itsm-tok",
    )
    sentinel_sandbox = object()
    bundle = build_connectors(settings, sentinel_sandbox)
    assert isinstance(bundle.for_action("order"), HTTPConnectorAdapter)
    assert isinstance(bundle.for_action("expense"), HTTPConnectorAdapter)
    assert isinstance(bundle.for_action("ticket"), HTTPConnectorAdapter)
    assert bundle.for_action("leave") is sentinel_sandbox
    assert bundle.for_action("access") is sentinel_sandbox
