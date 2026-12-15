"""Stage 4 Load Test & Chaos Engineering Drill Runner for Ragent Agent Workflows.

Usage:
    python -m benchmarks.agent_load_chaos --output artifacts/eval-agent-load-chaos.json
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import statistics
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from sqlalchemy import func, select

from ragent.agent.connectors import HTTPConnectorAdapter, build_connectors
from ragent.agent.notifications import dispatch_notifications, sign_webhook_payload
from ragent.agent.sandbox import SandboxClient, create_app as create_sandbox_app
from ragent.api import create_app
from ragent.config import Settings
from ragent.db import sessions
from ragent.gateway import APIGateway, FakeGateway, GatewayUnavailable
from ragent.jobs import MAX_ATTEMPTS, process_one
from ragent.models import (
    AgentRun,
    Approval,
    Base,
    Member,
    NotificationOutbox,
    SandboxOrder,
    Tenant,
    new_id,
)
from ragent.services import Services
from ragent.storage import LocalStorage

SAMPLE_REQUESTS = [
    ("purchase", "Mua 1 máy LAP-100 cho nhóm vận hành"),
    ("it-ticket", "Máy tính không kết nối được VPN nội bộ từ sáng"),
    ("expense-claim", "Hoàn ứng 1,2 triệu tiếp khách tại nhà hàng ABC ngày 12/12, có hóa đơn"),
    ("leave-request", "Xin nghỉ phép năm từ 20/12 đến 22/12 để về quê"),
    ("access-request", "Xin quyền đọc database staging trong 7 ngày để kiểm thử"),
    ("onboarding", "Onboarding Nguyễn Văn A, vị trí Backend Engineer, phòng ops, nhận việc 01/01"),
    ("vendor-contract", "Duyệt hợp đồng nhà cung cấp CloudVN dịch vụ giám sát giá trị 30 triệu trong 12 tháng, đã có NDA"),
]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(math.ceil((pct / 100.0) * len(ordered))) - 1))
    return round(ordered[idx], 2)


def _setup_env(tmp_dir: Path, *, webhook_url: str = "", webhook_secret: str = ""):
    db_path = tmp_dir / "chaos.db"
    db_url = f"sqlite:///{db_path}"
    session_factory = sessions(db_url)
    Base.metadata.create_all(session_factory.kw["bind"])

    settings = Settings(
        _env_file=None,
        database_url=db_url,
        rag_enabled=False,
        feature_profile="agent",
        llm_mode="fake",
        rate_limit_backend="memory",
        agent_limit_per_minute=5000,
        sandbox_token="chaos-sandbox-token",
        oidc_issuer="https://idp.example.test/realms/ragent",
        oidc_audience="ragent-api",
        agent_webhook_url=webhook_url,
        agent_webhook_secret=webhook_secret,
    )

    sandbox_app = create_sandbox_app(settings, session_factory)
    sandbox = SandboxClient(settings)
    sandbox.http = TestClient(
        sandbox_app,
        headers={"X-Sandbox-Token": "chaos-sandbox-token"},
    )
    connectors = build_connectors(settings, sandbox)
    storage = LocalStorage(tmp_dir / "s3")

    services = Services(
        settings=settings,
        sessions=session_factory,
        storage=storage,
        indexes=None,
        embedder=None,
        gateway=FakeGateway(),
        rag=None,
        sandbox=sandbox,
        checkpointer=MemorySaver(),
        connectors=connectors,
    )

    with session_factory.begin() as db:
        tenant = Tenant(id=new_id(), name="chaos-co", allow_external_llm=True)
        db.add(tenant)
        db.flush()
        issuer = settings.oidc_issuer
        members = {
            "emp": Member(id=new_id(), tenant_id=tenant.id, issuer=issuer, subject="emp", display_name="Employee", department="ops", role="employee"),
            "colleague": Member(id=new_id(), tenant_id=tenant.id, issuer=issuer, subject="colleague", display_name="Colleague", department="ops", role="employee"),
            "mgr": Member(id=new_id(), tenant_id=tenant.id, issuer=issuer, subject="mgr", display_name="Manager", department="ops", role="manager"),
            "admin": Member(id=new_id(), tenant_id=tenant.id, issuer=issuer, subject="admin", display_name="Admin", department="ops", role="admin"),
        }
        db.add_all(members.values())
        db.flush()
        member_ids = {k: m.id for k, m in members.items()}
        tenant_id = tenant.id

    # Patch authenticate to map bearer token == member subject cleanly for local benchmark.
    import ragent.api as api_mod
    orig_auth = api_mod.authenticate

    def fake_auth(db, token: str, _settings):
        member = db.scalar(select(Member).where(Member.subject == token, Member.tenant_id == tenant_id))
        if not member:
            raise AssertionError(f"Unknown test token {token}")
        return member

    api_mod.authenticate = fake_auth
    app = create_app(settings, services)
    return SimpleNamespace(
        app=app,
        services=services,
        settings=settings,
        session_factory=session_factory,
        tenant_id=tenant_id,
        member_ids=member_ids,
        sandbox_app=sandbox_app,
        restore=lambda: setattr(api_mod, "authenticate", orig_auth),
    )


def _drain_jobs(services, max_steps: int = 500) -> int:
    processed = 0
    while processed < max_steps and process_one(services):
        processed += 1
    return processed


def run_load_benchmark(concurrency_levels: list[int]) -> list[dict]:
    results = []
    for level in concurrency_levels:
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(Path(tmp))
            try:
                client = TestClient(env.app)
                latencies_ms: list[float] = []
                errors: list[str] = []
                run_ids: list[str] = []
                lock = threading.Lock()

                def submit_one(idx: int):
                    wf_id, req = SAMPLE_REQUESTS[idx % len(SAMPLE_REQUESTS)]
                    t0 = time.perf_counter()
                    resp = client.post(
                        "/v1/agent/runs",
                        json={"workflow_id": wf_id, "input": {"request": f"{req} (#{idx})"}},
                        headers={"Authorization": "Bearer emp", "Idempotency-Key": f"load-{level}-{idx}"},
                    )
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    with lock:
                        latencies_ms.append(dt_ms)
                        if resp.status_code != 202:
                            errors.append(f"submit {idx}: HTTP {resp.status_code}")
                        else:
                            run_ids.append(resp.json()["id"])

                t_start = time.perf_counter()
                with ThreadPoolExecutor(max_workers=min(level, 16)) as pool:
                    futs = [pool.submit(submit_one, i) for i in range(level)]
                    for fut in as_completed(futs):
                        fut.result()

                _drain_jobs(env.services, max_steps=level * 4)

                # Approve all pending runs concurrently.
                pending = client.get("/v1/approvals?status=pending", headers={"Authorization": "Bearer mgr"}).json()
                for item in pending:
                    app_info = item.get("approval")
                    if not app_info:
                        continue
                    r = client.post(
                        f"/v1/approvals/{app_info['id']}/decision",
                        json={"decision": "approve", "proposal_hash": app_info["proposal_hash"]},
                        headers={"Authorization": "Bearer mgr"},
                    )
                    if r.status_code != 202:
                        errors.append(f"approve {item['id']}: HTTP {r.status_code}")

                _drain_jobs(env.services, max_steps=level * 4)

                total_elapsed = max(0.001, time.perf_counter() - t_start)

                with env.session_factory() as db:
                    succeeded = db.scalar(
                        select(func.count()).select_from(AgentRun).where(AgentRun.status == "succeeded")
                    ) or 0
                    order_count = db.scalar(select(func.count()).select_from(SandboxOrder)) or 0

                results.append({
                    "concurrency": level,
                    "submitted": len(run_ids),
                    "succeeded": int(succeeded),
                    "sandbox_receipts": int(order_count),
                    "duplicate_side_effects": max(0, int(order_count) - int(succeeded)),
                    "error_count": len(errors),
                    "error_rate": round(len(errors) / max(1, level), 4),
                    "throughput_runs_per_sec": round(int(succeeded) / total_elapsed, 2),
                    "total_elapsed_sec": round(total_elapsed, 3),
                    "submit_latency_ms": {
                        "p50": _percentile(latencies_ms, 50),
                        "p95": _percentile(latencies_ms, 95),
                        "p99": _percentile(latencies_ms, 99),
                        "mean": round(statistics.mean(latencies_ms), 2) if latencies_ms else 0.0,
                    },
                })
            finally:
                env.restore()
    return results


def drill_1_lost_connector_reply_idempotency() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        env = _setup_env(Path(tmp))
        try:
            client = TestClient(env.app)
            run_id = client.post(
                "/v1/agent/runs",
                json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}},
                headers={"Authorization": "Bearer emp"},
            ).json()["id"]
            _drain_jobs(env.services)
            run = client.get(f"/v1/agent/runs/{run_id}", headers={"Authorization": "Bearer emp"}).json()
            client.post(
                f"/v1/approvals/{run['approval']['id']}/decision",
                json={"decision": "approve", "proposal_hash": run["approval"]["proposal_hash"]},
                headers={"Authorization": "Bearer mgr"},
            )

            # Inject transport failure AFTER sandbox persists the order on first PUT.
            orig_put = env.services.sandbox.http.put
            dropped = {"once": False}

            def flaky_put(url, *args, **kwargs):
                resp = orig_put(url, *args, **kwargs)
                if not dropped["once"]:
                    dropped["once"] = True
                    raise httpx.ReadError("Simulated TCP reset after target commit")
                return resp

            env.services.sandbox.http.put = flaky_put
            _drain_jobs(env.services)

            final = client.get(f"/v1/agent/runs/{run_id}", headers={"Authorization": "Bearer emp"}).json()
            with env.session_factory() as db:
                orders = db.scalar(select(func.count()).select_from(SandboxOrder)) or 0
            passed = final["status"] == "succeeded" and bool(final["result"].get("order_id")) and orders == 1
            return {
                "name": "drill_1_lost_connector_reply_idempotency",
                "passed": passed,
                "final_status": final["status"],
                "sandbox_orders": int(orders),
            }
        finally:
            env.restore()


def drill_2_exhausted_retries_and_reconciliation() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        env = _setup_env(Path(tmp))
        try:
            client = TestClient(env.app)
            run_id = client.post(
                "/v1/agent/runs",
                json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}},
                headers={"Authorization": "Bearer emp"},
            ).json()["id"]
            _drain_jobs(env.services)
            run = client.get(f"/v1/agent/runs/{run_id}", headers={"Authorization": "Bearer emp"}).json()
            client.post(
                f"/v1/approvals/{run['approval']['id']}/decision",
                json={"decision": "approve", "proposal_hash": run["approval"]["proposal_hash"]},
                headers={"Authorization": "Bearer mgr"},
            )

            orig_get = env.services.sandbox.http.get
            orig_put = env.services.sandbox.http.put

            def outage(*_args, **_kwargs):
                raise httpx.ConnectError("Simulated connector outage")

            env.services.sandbox.http.get = outage
            env.services.sandbox.http.put = outage

            # Exhaust all MAX_ATTEMPTS immediately by resetting available_at between retries.
            from ragent.models import Job, utcnow
            for _ in range(MAX_ATTEMPTS):
                with env.session_factory.begin() as db:
                    for j in db.scalars(select(Job).where(Job.status == "queued")):
                        j.available_at = utcnow()
                process_one(env.services)

            stuck = client.get(f"/v1/agent/runs/{run_id}", headers={"Authorization": "Bearer admin"}).json()

            # Restore connector and trigger admin reconciliation (should resolve cleanly to failed/reconciled_not_found).
            env.services.sandbox.http.get = orig_get
            env.services.sandbox.http.put = orig_put
            rec = client.post(
                f"/v1/agent/runs/{run_id}/reconcile",
                headers={"Authorization": "Bearer admin"},
            ).json()

            passed = (
                stuck["status"] == "needs_reconciliation"
                and rec["status"] == "failed"
                and rec["result"]["code"] == "reconciled_not_found"
            )
            return {
                "name": "drill_2_exhausted_retries_and_reconciliation",
                "passed": passed,
                "pre_reconcile_status": stuck["status"],
                "post_reconcile_status": rec["status"],
                "post_reconcile_code": rec["result"].get("code"),
            }
        finally:
            env.restore()


def drill_3_llm_outage_circuit_breaker() -> dict:
    calls = {"count": 0, "healthy": False}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if not calls["healthy"]:
            return httpx.Response(503, json={"error": "vLLM overloaded"})
        chunk = json.dumps({"choices": [{"delta": {"content": json.dumps({"sku": "LAP-100", "quantity": 1})}}]})
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=f"data: {chunk}\n\ndata: [DONE]\n\n".encode("utf-8"),
        )

    settings = Settings(
        _env_file=None,
        llm_mode="api",
        llm_boundary="internal",
        llm_base_url="http://vllm.test/v1",
        llm_model="Qwen3.5-9B",
        llm_timeout_seconds=2.0,
    )
    gw = APIGateway(settings)
    gw.client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://vllm.test/v1")

    failures = 0
    for _ in range(5):
        try:
            gw.purchase("Mua 1 LAP-100")
        except GatewayUnavailable:
            failures += 1

    calls_before_open = calls["count"]
    # Circuit should now be OPEN: next call fails fast without hitting HTTP transport!
    fast_failed = False
    try:
        gw.purchase("Mua 1 LAP-100")
    except GatewayUnavailable:
        fast_failed = True
    calls_after_open = calls["count"]

    # Force cooldown elapsed and verify recovery when LLM returns 200.
    calls["healthy"] = True
    gw.open_until = 0.0
    recovered = gw.purchase("Mua 1 LAP-100")
    passed = (
        failures == 5
        and fast_failed
        and calls_after_open == calls_before_open
        and recovered.sku == "LAP-100"
        and recovered.quantity == 1
    )
    return {
        "name": "drill_3_llm_outage_circuit_breaker",
        "passed": passed,
        "http_calls_during_outage": calls_before_open,
        "http_calls_while_circuit_open": calls_after_open - calls_before_open,
        "recovered_sku": recovered.sku,
    }


def drill_4_concurrent_double_approve_race() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        env = _setup_env(Path(tmp))
        try:
            client = TestClient(env.app)
            run_id = client.post(
                "/v1/agent/runs",
                json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}},
                headers={"Authorization": "Bearer emp"},
            ).json()["id"]
            _drain_jobs(env.services)
            run = client.get(f"/v1/agent/runs/{run_id}", headers={"Authorization": "Bearer emp"}).json()
            app_id = run["approval"]["id"]
            prop_hash = run["approval"]["proposal_hash"]

            statuses: list[int] = []
            lock = threading.Lock()

            def fire_approve():
                local_client = TestClient(env.app)
                r = local_client.post(
                    f"/v1/approvals/{app_id}/decision",
                    json={"decision": "approve", "proposal_hash": prop_hash},
                    headers={"Authorization": "Bearer mgr"},
                )
                with lock:
                    statuses.append(r.status_code)

            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda _: fire_approve(), range(8)))

            _drain_jobs(env.services)
            final = client.get(f"/v1/agent/runs/{run_id}", headers={"Authorization": "Bearer emp"}).json()
            with env.session_factory() as db:
                orders = db.scalar(select(func.count()).select_from(SandboxOrder)) or 0
            passed = (
                all(code == 202 for code in statuses)
                and final["status"] == "succeeded"
                and orders == 1
            )
            return {
                "name": "drill_4_concurrent_double_approve_race",
                "passed": passed,
                "concurrent_threads": 8,
                "status_codes": statuses,
                "sandbox_orders": int(orders),
            }
        finally:
            env.restore()


def drill_5_enterprise_governance_e2e() -> dict:
    delivered_webhooks: list[dict] = []
    secret = "drill-webhook-secret"

    def webhook_handler(request: httpx.Request) -> httpx.Response:
        sig = request.headers.get("X-Ragent-Signature", "")
        expected = sign_webhook_payload(secret, request.content)
        delivered_webhooks.append({
            "event": request.headers.get("X-Ragent-Event"),
            "signature_valid": hmac.compare_digest(sig, expected),
            "body": json.loads(request.content.decode("utf-8")),
        })
        return httpx.Response(200, json={"ok": True})

    with tempfile.TemporaryDirectory() as tmp:
        env = _setup_env(Path(tmp), webhook_url="https://hooks.example.test/ragent", webhook_secret=secret)
        try:
            client = TestClient(env.app)

            # 1. Enable 2-step approval on expense-claim
            r_pol = client.put(
                "/v1/agent/policies/expense-claim",
                json={"enabled": True, "require_two_step_approval": True},
                headers={"Authorization": "Bearer admin"},
            )
            assert r_pol.status_code == 200 and r_pol.json()["require_two_step_approval"] is True

            # 2. Submit expense containing PII (email + phone + CCCD) without receipt
            r_run = client.post(
                "/v1/agent/runs",
                json={
                    "workflow_id": "expense-claim",
                    "input": {"request": "Hoàn ứng 1,5 triệu tiếp khách (không có hóa đơn), liên hệ an.nguyen@corp.vn 0912345678 CCCD 012345678901"},
                },
                headers={"Authorization": "Bearer emp"},
            )
            run_id = r_run.json()["id"]
            _drain_jobs(env.services)

            # 3. Manager requests changes (ask for receipt)
            run1 = client.get(f"/v1/agent/runs/{run_id}", headers={"Authorization": "Bearer mgr"}).json()
            r_chg = client.post(
                f"/v1/approvals/{run1['approval']['id']}/decision",
                json={
                    "decision": "request_changes",
                    "proposal_hash": run1["approval"]["proposal_hash"],
                    "comment": "Vui lòng đính kèm hóa đơn đỏ",
                },
                headers={"Authorization": "Bearer mgr"},
            )
            assert r_chg.status_code == 202 and r_chg.json()["status"] == "changes_requested"

            # 4. Requester uploads real S3 receipt attachment + resubmits
            r_att = client.post(
                f"/v1/agent/runs/{run_id}/attachments",
                data={"kind": "receipt"},
                files={"file": ("hoa-don-123.pdf", b"%PDF-1.4 receipt content", "application/pdf")},
                headers={"Authorization": "Bearer emp"},
            )
            assert r_att.status_code == 201
            r_resub = client.post(
                f"/v1/agent/runs/{run_id}/resubmit",
                json={"request": "Hoàn ứng 1,5 triệu tiếp khách tại nhà hàng ABC, đã đính kèm hóa đơn (an.nguyen@corp.vn)"},
                headers={"Authorization": "Bearer emp"},
            )
            assert r_resub.status_code == 200
            _drain_jobs(env.services)

            run2 = client.get(f"/v1/agent/runs/{run_id}", headers={"Authorization": "Bearer emp"}).json()
            assert run2["proposal"]["has_receipt"] is True

            # 5. Manager delegates OOO to colleague -> colleague approves Step 1
            r_del = client.post(
                "/v1/agent/delegations",
                json={"delegate_id": env.member_ids["colleague"], "workflow_id": "expense-claim", "duration_hours": 24},
                headers={"Authorization": "Bearer mgr"},
            )
            assert r_del.status_code == 201
            r_s1 = client.post(
                f"/v1/approvals/{run2['approval']['id']}/decision",
                json={"decision": "approve", "proposal_hash": run2["approval"]["proposal_hash"], "comment": "Step 1 OK via OOO delegate"},
                headers={"Authorization": "Bearer colleague"},
            )
            assert r_s1.status_code == 202 and r_s1.json()["status"] == "pending_approval"

            # 6. Admin approves Step 2 -> executes & succeeds
            run3 = client.get(f"/v1/agent/runs/{run_id}", headers={"Authorization": "Bearer admin"}).json()
            assert run3["approval"]["required_role"] == "admin"
            r_s2 = client.post(
                f"/v1/approvals/{run3['approval']['id']}/decision",
                json={"decision": "approve", "proposal_hash": run3["approval"]["proposal_hash"], "comment": "Step 2 Admin OK"},
                headers={"Authorization": "Bearer admin"},
            )
            assert r_s2.status_code == 202 and r_s2.json()["status"] == "approved"
            _drain_jobs(env.services)

            final = client.get(f"/v1/agent/runs/{run_id}", headers={"Authorization": "Bearer emp"}).json()

            # 7. Dispatch webhook notifications and check HMAC signatures
            mock_client = httpx.Client(transport=httpx.MockTransport(webhook_handler))
            dispatched = dispatch_notifications(env.services, http_client=mock_client)

            # 8. Export CSV audit and verify zero PII leaks
            csv_resp = client.get("/v1/agent/audit/export?format=csv", headers={"Authorization": "Bearer admin"})
            csv_text = csv_resp.text
            pii_clean = (
                "an.nguyen@corp.vn" not in csv_text
                and "0912345678" not in csv_text
                and "012345678901" not in csv_text
                and "[REDACTED_EMAIL]" in csv_text
            )

            passed = (
                final["status"] == "succeeded"
                and bool(final["result"].get("expense_id"))
                and dispatched["sent"] >= 4
                and dispatched["failed"] == 0
                and all(w["signature_valid"] for w in delivered_webhooks)
                and pii_clean
            )
            return {
                "name": "drill_5_enterprise_governance_e2e",
                "passed": passed,
                "final_status": final["status"],
                "webhooks_delivered": len(delivered_webhooks),
                "all_hmac_valid": all(w["signature_valid"] for w in delivered_webhooks),
                "pii_redaction_clean": pii_clean,
            }
        finally:
            env.restore()


def main():
    parser = argparse.ArgumentParser(description="Ragent Agent Load Test & Chaos Engineering Runner")
    parser.add_argument("--concurrency", default="10,25,50", help="Comma-separated concurrency levels")
    parser.add_argument("--output", default="", help="Optional JSON report path")
    args = parser.parse_args()

    levels = [int(x.strip()) for x in args.concurrency.split(",") if x.strip()]
    load_results = run_load_benchmark(levels)
    drills = [
        drill_1_lost_connector_reply_idempotency(),
        drill_2_exhausted_retries_and_reconciliation(),
        drill_3_llm_outage_circuit_breaker(),
        drill_4_concurrent_double_approve_race(),
        drill_5_enterprise_governance_e2e(),
    ]

    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "load_benchmark": load_results,
        "chaos_drills": drills,
        "summary": {
            "total_drills": len(drills),
            "passed_drills": sum(1 for d in drills if d["passed"]),
            "all_drills_passed": all(d["passed"] for d in drills),
            "zero_duplicate_side_effects": all(r["duplicate_side_effects"] == 0 for r in load_results),
            "zero_load_errors": all(r["error_count"] == 0 for r in load_results),
        },
    }

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report["summary"]["all_drills_passed"] or not report["summary"]["zero_duplicate_side_effects"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
