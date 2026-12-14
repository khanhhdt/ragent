import json
from datetime import timedelta

import httpx
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select

from ragent.config import Settings
from ragent.db import sessions
from ragent.gateway import APIGateway
from ragent.models import AgentRun, Approval, Job, SandboxOrder, ToolExecution, utcnow


def test_idempotency_key_prevents_duplicate_runs_and_exposes_timestamps_and_audit(env):
    headers = {**env.auth("alice"), "Idempotency-Key": "order-req-001"}
    payload = {"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}}
    first = env.client.post("/v1/agent/runs", headers=headers, json=payload).raise_for_status().json()
    second = env.client.post("/v1/agent/runs", headers=headers, json=payload).raise_for_status().json()
    assert first["id"] == second["id"]

    with env.db() as db:
        assert db.scalar(select(func.count()).select_from(AgentRun)) == 1
        assert db.scalar(select(func.count()).select_from(Job)) == 1

    assert env.process()
    view = env.client.get(f"/v1/agent/runs/{first['id']}", headers=env.auth("alice")).raise_for_status().json()
    assert view["status"] == "pending_approval"
    assert view["created_at"] and view["updated_at"]
    assert view["requester"]["display_name"] == "alice"
    assert view["requester"]["department"] == "ops"
    actions = [event["action"] for event in view["audit_events"]]
    assert actions == ["run_created", "approval_requested"]


def test_expired_approvals_auto_transition_and_are_excluded_from_queue(env):
    created = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}},
    ).raise_for_status().json()
    assert env.process()

    pending = env.client.get("/v1/approvals", headers=env.auth("linh")).raise_for_status().json()
    assert len(pending) == 1
    approval_id = pending[0]["approval"]["id"]

    with env.db.begin() as db:
        db.get(Approval, approval_id).expires_at = utcnow() - timedelta(seconds=5)

    assert env.client.get("/v1/approvals", headers=env.auth("linh")).raise_for_status().json() == []
    view = env.client.get(f"/v1/agent/runs/{created['id']}", headers=env.auth("alice")).raise_for_status().json()
    assert view["status"] == "expired"
    assert any(event["action"] == "approval_expired" for event in view["audit_events"])


def test_requester_can_cancel_queued_and_pending_runs_but_not_succeeded(env):
    # 1. Cancel queued run before worker processes it.
    queued_run = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "it-ticket", "input": {"request": "Printer jam on floor 2"}},
    ).raise_for_status().json()
    assert env.client.post(f"/v1/agent/runs/{queued_run['id']}/cancel", headers=env.auth("linh")).status_code == 404
    cancelled = env.client.post(
        f"/v1/agent/runs/{queued_run['id']}/cancel", headers=env.auth("alice"),
    ).raise_for_status().json()
    assert cancelled["status"] == "cancelled"
    assert env.process()
    after_worker = env.client.get(
        f"/v1/agent/runs/{queued_run['id']}", headers=env.auth("alice"),
    ).raise_for_status().json()
    assert after_worker["status"] == "cancelled"

    # 2. Cancel pending_approval run removes it from manager's approval queue.
    pending_run = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy KEY-300"}},
    ).raise_for_status().json()
    assert env.process()
    assert len(env.client.get("/v1/approvals", headers=env.auth("linh")).raise_for_status().json()) == 1
    cancelled2 = env.client.post(
        f"/v1/agent/runs/{pending_run['id']}/cancel", headers=env.auth("alice"),
    ).raise_for_status().json()
    assert cancelled2["status"] == "cancelled"
    assert env.client.get("/v1/approvals", headers=env.auth("linh")).raise_for_status().json() == []

    # 3. Cannot cancel succeeded run.
    done_run = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy KEY-300"}},
    ).raise_for_status().json()
    assert env.process()
    view = env.client.get(f"/v1/agent/runs/{done_run['id']}", headers=env.auth("alice")).raise_for_status().json()
    env.client.post(
        f"/v1/approvals/{view['approval']['id']}/decision",
        headers=env.auth("linh"),
        json={"decision": "approve", "proposal_hash": view["approval"]["proposal_hash"]},
    ).raise_for_status()
    assert env.process()
    assert env.client.post(f"/v1/agent/runs/{done_run['id']}/cancel", headers=env.auth("alice")).status_code == 409


def test_reconciliation_recovers_lost_receipt_and_marks_not_found_cleanly(env, monkeypatch):
    # Scenario A: sandbox received the order, worker timed out on every retry -> needs_reconciliation -> reconcile succeeds.
    run1 = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}},
    ).raise_for_status().json()["id"]
    assert env.process()
    approval1 = env.client.get(f"/v1/agent/runs/{run1}", headers=env.auth("alice")).json()["approval"]
    env.client.post(
        f"/v1/approvals/{approval1['id']}/decision",
        headers=env.auth("linh"),
        json={"decision": "approve", "proposal_hash": approval1["proposal_hash"]},
    ).raise_for_status()

    real_order = env.services.sandbox.order

    def always_timeout_after_write(*args):
        real_order(*args)
        raise httpx.ReadTimeout("simulated persistent timeout")

    monkeypatch.setattr(env.services.sandbox, "order", always_timeout_after_write)
    for _ in range(4):
        assert env.process()
        with env.db.begin() as db:
            job = db.scalar(select(Job).where(Job.target_id == run1, Job.status == "queued"))
            if job:
                job.available_at = utcnow()
    monkeypatch.setattr(env.services.sandbox, "order", real_order)

    assert env.client.get(f"/v1/agent/runs/{run1}", headers=env.auth("alice")).json()["status"] == "needs_reconciliation"
    assert env.client.post(f"/v1/agent/runs/{run1}/reconcile", headers=env.auth("alice")).status_code == 403
    recon_list = env.client.get(
        "/v1/agent/runs?scope=reconciliation", headers=env.auth("admin"),
    ).raise_for_status().json()
    assert [item["id"] for item in recon_list] == [run1]

    reconciled = env.client.post(
        f"/v1/agent/runs/{run1}/reconcile", headers=env.auth("admin"),
    ).raise_for_status().json()
    assert reconciled["status"] == "succeeded"
    assert reconciled["result"]["order_id"]
    assert reconciled["tool_execution"]["status"] == "succeeded"
    with env.db() as db:
        tex = db.get(ToolExecution, (run1, "order"))
        assert tex.status == "succeeded" and tex.receipt["order_id"] == reconciled["result"]["order_id"]
    with env.business() as db:
        assert db.scalar(select(func.count()).select_from(SandboxOrder)) == 1

    # Scenario B: sandbox NEVER received the order -> reconcile marks failed cleanly.
    run2 = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy MON-200"}},
    ).raise_for_status().json()["id"]
    assert env.process()
    approval2 = env.client.get(f"/v1/agent/runs/{run2}", headers=env.auth("alice")).json()["approval"]
    env.client.post(
        f"/v1/approvals/{approval2['id']}/decision",
        headers=env.auth("linh"),
        json={"decision": "approve", "proposal_hash": approval2["proposal_hash"]},
    ).raise_for_status()

    def always_timeout_before_write(*_args):
        raise httpx.ConnectError("sandbox unreachable")

    monkeypatch.setattr(env.services.sandbox, "order", always_timeout_before_write)
    for _ in range(4):
        assert env.process()
        with env.db.begin() as db:
            job = db.scalar(select(Job).where(Job.target_id == run2, Job.status == "queued"))
            if job:
                job.available_at = utcnow()
    monkeypatch.setattr(env.services.sandbox, "order", real_order)

    reconciled2 = env.client.post(
        f"/v1/agent/runs/{run2}/reconcile", headers=env.auth("operator"),
    ).raise_for_status().json()
    assert reconciled2["status"] == "failed"
    assert reconciled2["result"]["code"] == "reconciled_not_found"


def test_terminal_sandbox_409_does_not_retry_four_times(env, monkeypatch):
    from ragent.agent.sandbox import TerminalSandboxError

    run_id = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}},
    ).raise_for_status().json()["id"]
    assert env.process()
    approval = env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("alice")).json()["approval"]
    env.client.post(
        f"/v1/approvals/{approval['id']}/decision",
        headers=env.auth("linh"),
        json={"decision": "approve", "proposal_hash": approval["proposal_hash"]},
    ).raise_for_status()

    def reject_409(*_args):
        raise TerminalSandboxError("Proposal exceeds the sandbox inventory policy")

    monkeypatch.setattr(env.services.sandbox, "order", reject_409)
    assert env.process()
    view = env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("alice")).json()
    assert view["status"] == "failed"
    assert view["result"]["code"] == "connector_rejected"
    with env.db() as db:
        jobs = list(db.scalars(select(Job).where(Job.target_id == run_id)))
        failed_jobs = [job for job in jobs if job.status == "failed"]
        assert len(failed_jobs) == 1 and failed_jobs[0].attempts == 1


def test_approval_comment_and_decided_history_tab(env):
    run_id = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Mua 2 máy MON-200"}},
    ).raise_for_status().json()["id"]
    assert env.process()
    approval = env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("alice")).json()["approval"]

    env.client.post(
        f"/v1/approvals/{approval['id']}/decision",
        headers=env.auth("linh"),
        json={
            "decision": "reject",
            "proposal_hash": approval["proposal_hash"],
            "comment": "Vượt ngân sách quý 4",
        },
    ).raise_for_status()
    assert env.process()

    view = env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("alice")).raise_for_status().json()
    assert view["status"] == "rejected"
    assert view["approval"]["comment"] == "Vượt ngân sách quý 4"
    assert view["approval"]["decided_by_name"] == "linh"
    assert view["approval"]["decided_at"] is not None

    assert env.client.get("/v1/approvals?status=pending", headers=env.auth("linh")).json() == []
    decided = env.client.get("/v1/approvals?status=decided", headers=env.auth("linh")).raise_for_status().json()
    assert [item["id"] for item in decided] == [run_id]


def test_purchase_extraction_catalog_rich_errors_and_rag_policy(env):
    # Catalog endpoint returns all SKUs.
    catalog = env.client.get("/v1/agent/catalog", headers=env.auth("alice")).raise_for_status().json()
    assert {item["sku"] for item in catalog} == {"LAP-100", "MON-200", "KEY-300"}

    # Upload a procurement policy doc for alice.
    doc = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("procurement.txt", b"Chinh sach mua hang LAP-100: moi don can phe duyet.", "text/plain")},
    ).raise_for_status().json()
    assert env.process()

    # FakeGateway handles unrelated number > 100 before the actual quantity.
    run1 = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Phòng 301 cần mua 2 máy LAP-100"}},
    ).raise_for_status().json()["id"]
    assert env.process()
    view1 = env.client.get(f"/v1/agent/runs/{run1}", headers=env.auth("alice")).raise_for_status().json()
    assert view1["status"] == "pending_approval"
    assert view1["proposal"]["sku"] == "LAP-100" and view1["proposal"]["quantity"] == 2
    assert view1["knowledge"] and view1["knowledge"][0]["title"] == "procurement.txt"
    assert view1["analysis"]["policy_references"]
    # Manager without ACL on alice's private policy doc must NOT see policy_references!
    linh_view = env.client.get(f"/v1/agent/runs/{run1}", headers=env.auth("linh")).raise_for_status().json()
    assert "policy_references" not in (linh_view["analysis"] or {})

    # Insufficient inventory returns rich detail and metadata.
    run2 = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Mua 99 máy LAP-100"}},
    ).raise_for_status().json()["id"]
    assert env.process()
    view2 = env.client.get(f"/v1/agent/runs/{run2}", headers=env.auth("alice")).raise_for_status().json()
    assert view2["status"] == "failed"
    assert view2["result"]["code"] == "insufficient_inventory"
    assert "5" in view2["result"]["detail"] and "99" in view2["result"]["detail"]
    assert view2["result"]["meta"]["on_hand"] == 5

    # APIGateway.purchase normalizes lowercase SKU and string quantity.
    gateway = APIGateway(Settings(llm_mode="api", llm_model="model-under-test"))

    def respond(_request: httpx.Request):
        body = json.dumps({"sku": "lap-100", "quantity": "3"})
        sse = f"data: {json.dumps({'choices': [{'delta': {'content': body}}]})}\n\ndata: [DONE]\n\n"
        return httpx.Response(200, content=sse)

    gateway.client = httpx.Client(base_url="https://model.example/v1/", transport=httpx.MockTransport(respond))
    spec = gateway.purchase("Mua 3 máy lap-100", catalog=catalog)
    assert spec.sku == "LAP-100" and spec.quantity == 3
    assert doc["id"]


def test_it_ticket_ai_triage_grounded_hints_and_acl_isolation(env):
    doc = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={
            "file": (
                "vpn-runbook.txt",
                b"VPN client connection fails frequently. Restart the VPN client and flush DNS cache.",
                "text/plain",
            )
        },
    ).raise_for_status().json()
    assert env.process()

    run_id = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "it-ticket", "input": {"request": "VPN client connection fails"}},
    ).raise_for_status().json()["id"]
    assert env.process()

    alice_view = env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("alice")).raise_for_status().json()
    assert alice_view["proposal"] == {"summary": "VPN client connection fails"}
    assert alice_view["analysis"]["category"] == "network"
    assert alice_view["analysis"]["priority"] == "high"
    assert alice_view["analysis"]["suggested_steps"]
    assert alice_view["analysis"]["grounded_hints"][0]["title"] == "vpn-runbook.txt"

    # Manager without ACL on private doc must see category/priority but NEVER private doc hints/steps.
    linh_view = env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("linh")).raise_for_status().json()
    assert linh_view["analysis"]["category"] == "network"
    assert linh_view["analysis"]["priority"] == "high"
    assert "grounded_hints" not in linh_view["analysis"]
    assert "suggested_steps" not in linh_view["analysis"]
    assert linh_view["knowledge"] == []

    # After sharing with ops department, manager CAN see grounded_hints while knowledge stays requester-only.
    env.client.patch(
        f"/v1/documents/{doc['id']}/acl",
        headers=env.auth("alice"),
        json={"departments": ["ops"]},
    ).raise_for_status()
    linh_shared = env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("linh")).raise_for_status().json()
    assert linh_shared["analysis"]["grounded_hints"]
    assert linh_shared["analysis"]["suggested_steps"]


def test_policy_engine_auto_approve_and_admin_escalation(env):
    # 1. Auto-approve small order within threshold ($49 KEY-300 <= $100 limit).
    env.services.settings.agent_auto_approve_max_cents = 10_000
    auto_run = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 bàn phím KEY-300"}},
    ).raise_for_status().json()["id"]
    assert env.process()
    auto_view = env.client.get(f"/v1/agent/runs/{auto_run}", headers=env.auth("alice")).raise_for_status().json()
    assert auto_view["status"] == "succeeded"
    assert auto_view["result"]["order_id"]
    assert auto_view["approval"] is None
    assert auto_view["analysis"]["policy"]["reason"] == "auto_approved_within_limit"
    assert "approval_auto_approved" in [e["action"] for e in auto_view["audit_events"]]

    # 2. High-value order escalated to admin ($1920 >= $1500 threshold).
    env.services.settings.agent_auto_approve_max_cents = 0
    env.services.settings.agent_escalation_threshold_cents = 150_000
    high_run = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Mua 2 máy LAP-100"}},
    ).raise_for_status().json()["id"]
    assert env.process()
    high_view = env.client.get(f"/v1/agent/runs/{high_run}", headers=env.auth("alice")).raise_for_status().json()
    assert high_view["status"] == "pending_approval"
    assert high_view["analysis"]["policy"]["approver_role"] == "admin"

    # Regular manager (linh) cannot see or approve escalated run.
    assert env.client.get("/v1/approvals", headers=env.auth("linh")).raise_for_status().json() == []
    assert env.client.post(
        f"/v1/approvals/{high_view['approval']['id']}/decision",
        headers=env.auth("linh"),
        json={"decision": "approve", "proposal_hash": high_view["approval"]["proposal_hash"]},
    ).status_code == 404

    # Tenant admin sees and approves escalated run!
    me_admin = env.client.get("/v1/me", headers=env.auth("admin")).raise_for_status().json()
    assert me_admin["can_approve"] is True
    admin_queue = env.client.get("/v1/approvals", headers=env.auth("admin")).raise_for_status().json()
    assert [item["id"] for item in admin_queue] == [high_run]
    env.client.post(
        f"/v1/approvals/{high_view['approval']['id']}/decision",
        headers=env.auth("admin"),
        json={"decision": "approve", "proposal_hash": high_view["approval"]["proposal_hash"]},
    ).raise_for_status()
    assert env.process()
    assert env.client.get(f"/v1/agent/runs/{high_run}", headers=env.auth("alice")).json()["status"] == "succeeded"


def test_workflow_routing_endpoint_and_workflows_metadata(env):
    workflows = env.client.get("/v1/agent/workflows", headers=env.auth("alice")).raise_for_status().json()
    by_id = {item["id"]: item for item in workflows}
    assert by_id["purchase"]["description"] and by_id["purchase"]["placeholder"]
    assert by_id["it-ticket"]["description"] and by_id["it-ticket"]["approver_role"] == "manager"

    r_purchase = env.client.post(
        "/v1/agent/route",
        headers=env.auth("alice"),
        json={"request": "Cần mua 3 màn hình MON-200"},
    ).raise_for_status().json()
    assert r_purchase["workflow_id"] == "purchase" and r_purchase["confidence"] >= 0.9

    r_ticket = env.client.post(
        "/v1/agent/route",
        headers=env.auth("alice"),
        json={"request": "Máy tính không kết nối được VPN nội bộ"},
    ).raise_for_status().json()
    assert r_ticket["workflow_id"] == "it-ticket"


def test_detached_workflow_marks_run_running_during_execution(env, monkeypatch):
    observed = {}
    real_inventory = env.services.sandbox.inventory

    def spy_inventory(sku: str):
        with env.db() as db:
            run = db.scalar(select(AgentRun))
            job = db.scalar(select(Job))
            observed["run_status"] = run.status
            observed["job_status"] = job.status
            observed["job_locked_until"] = job.locked_until
        return real_inventory(sku)

    monkeypatch.setattr(env.services.sandbox, "inventory", spy_inventory)
    env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}},
    ).raise_for_status()
    assert env.process()
    assert observed["run_status"] == "running"
    assert observed["job_status"] == "running"
    assert observed["job_locked_until"] is not None


def test_migration_0008_upgrade_and_downgrade(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'agent-upgrade.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config("alembic.ini")
    command.upgrade(config, "0007")
    db = sessions(url)
    with db.begin() as session:
        session.execute(sa.text("INSERT INTO tenants VALUES ('t1','Tenant',0)"))
        session.execute(sa.text(
            "INSERT INTO members (id,tenant_id,issuer,subject,department,role,active) "
            "VALUES ('m1','t1','https://idp.test','sub1','ops','employee',1)"
        ))
        session.execute(sa.text(
            "INSERT INTO agent_runs (id,tenant_id,requester_id,department,request,workflow_id,workflow_version,knowledge_versions,status) "
            "VALUES ('r1','t1','m1','ops','Mua 1 LAP-100','purchase',1,'[]','queued')"
        ))
    command.upgrade(config, "head")
    with db() as session:
        run = session.get(AgentRun, "r1")
        assert run.created_at is not None and run.updated_at is not None
        assert run.analysis is None and run.idempotency_key is None
    command.downgrade(config, "0007")
    command.upgrade(config, "head")
    command.check(config)
