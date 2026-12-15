from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from ragent.api import create_app
from ragent.models import SandboxOrder


def _submit_and_prepare(env, actor: str, workflow_id: str, text: str) -> dict:
    created = env.client.post(
        "/v1/agent/runs",
        headers=env.auth(actor),
        json={"workflow_id": workflow_id, "input": {"request": text}},
    ).raise_for_status().json()
    assert env.process()
    return env.client.get(f"/v1/agent/runs/{created['id']}", headers=env.auth(actor)).raise_for_status().json()


def _approve_and_complete(env, run_view: dict, approver: str, comment: str | None = None) -> dict:
    approval = run_view["approval"]
    assert approval is not None
    payload = {"decision": "approve", "proposal_hash": approval["proposal_hash"]}
    if comment:
        payload["comment"] = comment
    env.client.post(
        f"/v1/approvals/{approval['id']}/decision",
        headers=env.auth(approver),
        json=payload,
    ).raise_for_status()
    assert env.process()
    return env.client.get(f"/v1/agent/runs/{run_view['id']}", headers=env.auth(approver)).raise_for_status().json()


def test_expense_claim_standard_manager_and_escalated_admin_paths(env):
    # Upload internal expense policy so RAG attaches policy reference.
    env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("quy-che-chi-tieu.txt", b"Quy che chi tieu: tiep khach toi da 2 trieu moi dot.", "text/plain")},
    ).raise_for_status()
    assert env.process()

    # 1. Standard expense (1.2M VND, has receipt) -> manager approves.
    view = _submit_and_prepare(env, "alice", "expense-claim", "Hoàn ứng 1,2 triệu tiếp khách tại nhà hàng ABC ngày 12/12")
    assert view["status"] == "pending_approval"
    assert view["proposal"]["amount"] == 1_200_000
    assert view["proposal"]["currency"] == "VND"
    assert view["proposal"]["category"] == "client_entertainment"
    assert view["proposal"]["has_receipt"] is True
    assert view["analysis"]["policy"]["approver_role"] == "manager"
    assert view["analysis"]["policy_references"]

    done = _approve_and_complete(env, view, "linh", comment="Hợp lệ theo quy chế")
    assert done["status"] == "succeeded"
    assert done["result"]["expense_id"]

    # 2. High-value or missing-receipt expense -> escalated to admin.
    high = _submit_and_prepare(
        env, "alice", "expense-claim", "Thanh toán 6,5 triệu vé máy bay công tác Đà Nẵng (không có hóa đơn)",
    )
    assert high["status"] == "pending_approval"
    assert high["proposal"]["amount"] == 6_500_000
    assert high["proposal"]["has_receipt"] is False
    assert high["analysis"]["policy"]["approver_role"] == "admin"
    assert high["analysis"]["warnings"]

    # Manager cannot approve escalated expense.
    assert env.client.post(
        f"/v1/approvals/{high['approval']['id']}/decision",
        headers=env.auth("linh"),
        json={"decision": "approve", "proposal_hash": high["approval"]["proposal_hash"]},
    ).status_code == 404
    done_high = _approve_and_complete(env, high, "admin")
    assert done_high["status"] == "succeeded" and done_high["result"]["expense_id"]

    # 3. Missing amount fails cleanly with Vietnamese detail.
    bad = _submit_and_prepare(env, "alice", "expense-claim", "Hoàn ứng tiền ăn trưa với đối tác")
    assert bad["status"] == "failed" and bad["result"]["code"] == "invalid_expense"
    assert bad["result"]["detail"]


def test_leave_request_balance_check_standard_and_extended_escalation(env):
    # 1. Standard 3-day annual leave -> manager approves.
    view = _submit_and_prepare(env, "alice", "leave-request", "Xin nghỉ phép năm từ 20/12 đến 22/12 để về quê")
    assert view["status"] == "pending_approval"
    assert view["proposal"]["leave_type"] == "annual"
    assert view["proposal"]["days"] == 3
    assert view["proposal"]["remaining_balance_days"] == 12
    assert view["analysis"]["policy"]["approver_role"] == "manager"
    done = _approve_and_complete(env, view, "linh")
    assert done["status"] == "succeeded" and done["result"]["leave_id"]

    # 2. Extended 6-day leave -> escalated to admin.
    ext = _submit_and_prepare(env, "alice", "leave-request", "Xin nghỉ phép năm 6 ngày từ 05/01 để du lịch")
    assert ext["status"] == "pending_approval"
    assert ext["proposal"]["days"] == 6
    assert ext["analysis"]["policy"]["approver_role"] == "admin"
    assert ext["analysis"]["policy"]["reason"] == "escalated_extended_leave"
    done_ext = _approve_and_complete(env, ext, "admin")
    assert done_ext["status"] == "succeeded" and done_ext["result"]["leave_id"]

    # 3. Exceeds remaining 12-day annual leave balance -> failed.
    over = _submit_and_prepare(env, "alice", "leave-request", "Xin nghỉ phép năm 15 ngày")
    assert over["status"] == "failed"
    assert over["result"]["code"] == "insufficient_leave_balance"
    assert over["result"]["meta"]["remaining_days"] == 12


def test_access_request_risk_assessment_jit_and_admin_escalation(env):
    # 1. Low-risk read access -> manager approves.
    low = _submit_and_prepare(env, "alice", "access-request", "Xin quyền đọc database staging trong 7 ngày để kiểm thử")
    assert low["status"] == "pending_approval"
    assert low["proposal"]["access_level"] == "read"
    assert low["proposal"]["duration_days"] == 7
    assert low["proposal"]["risk_level"] == "low"
    assert low["analysis"]["policy"]["approver_role"] == "manager"
    done_low = _approve_and_complete(env, low, "linh")
    assert done_low["status"] == "succeeded" and done_low["result"]["grant_id"]

    # 2. High-risk admin production access -> escalated to admin.
    high = _submit_and_prepare(
        env, "alice", "access-request", "Xin quyền admin AWS Production trong 14 ngày để xử lý sự cố",
    )
    assert high["status"] == "pending_approval"
    assert high["proposal"]["access_level"] == "admin"
    assert high["proposal"]["risk_level"] == "high"
    assert high["analysis"]["policy"]["approver_role"] == "admin"
    assert high["analysis"]["warnings"]
    done_high = _approve_and_complete(env, high, "admin")
    assert done_high["status"] == "succeeded" and done_high["result"]["grant_id"]


def test_document_publish_actually_grants_department_acl_and_supports_company_wide(env):
    # Upload private doc owned by alice (neither linh nor minh can read yet).
    uploaded = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("chinh-sach-moi.txt", b"Quy trinh ban hanh tai lieu chinh thuc 2026.", "text/plain")},
    ).raise_for_status().json()
    assert env.process()
    doc_id = uploaded["id"]
    assert env.client.get(f"/v1/documents/{doc_id}/status", headers=env.auth("linh")).status_code == 404
    assert env.client.get(f"/v1/documents/{doc_id}/status", headers=env.auth("minh")).status_code == 404

    # 1. Same-department publish (ops) -> manager (linh) approves -> linh immediately gets read ACL!
    view_ops = _submit_and_prepare(
        env, "alice", "document-publish", "Ban hành tài liệu chinh-sach-moi.txt cho phòng ops",
    )
    assert view_ops["status"] == "pending_approval"
    assert view_ops["proposal"]["document_id"] == doc_id
    assert view_ops["proposal"]["target_departments"] == ["ops"]
    assert view_ops["analysis"]["policy"]["approver_role"] == "manager"
    done_ops = _approve_and_complete(env, view_ops, "linh")
    assert done_ops["status"] == "succeeded" and done_ops["result"]["publish_id"]

    assert env.client.get(f"/v1/documents/{doc_id}/status", headers=env.auth("linh")).status_code == 200
    assert env.client.get(f"/v1/documents/{doc_id}/status", headers=env.auth("minh")).status_code == 404

    # 2. Company-wide publish -> escalated to admin -> minh (finance) also gets read ACL!
    view_all = _submit_and_prepare(
        env, "alice", "document-publish", "Ban hành tài liệu chinh-sach-moi.txt cho toàn công ty",
    )
    assert view_all["status"] == "pending_approval"
    assert set(view_all["proposal"]["target_departments"]) >= {"ops", "finance"}
    assert view_all["analysis"]["policy"]["approver_role"] == "admin"
    done_all = _approve_and_complete(env, view_all, "admin")
    assert done_all["status"] == "succeeded" and done_all["result"]["publish_id"]

    assert env.client.get(f"/v1/documents/{doc_id}/status", headers=env.auth("minh")).status_code == 200
    hits = env.client.post(
        "/v1/search", headers=env.auth("minh"), json={"query": "ban hanh tai lieu 2026"},
    ).raise_for_status().json()
    assert doc_id in {hit["document_id"] for hit in hits}

    # 3. In agent-only profile without RAG, document-publish fails clearly.
    settings = env.services.settings.model_copy(update={"feature_profile": "agent"})
    services = replace(env.services, settings=settings, rag=None, storage=None, indexes=None, embedder=None)
    with TestClient(create_app(settings, services)) as agent_client:
        run_id = agent_client.post(
            "/v1/agent/runs",
            headers=env.auth("alice"),
            json={"workflow_id": "document-publish", "input": {"request": "Ban hành tài liệu policy.txt"}},
        ).raise_for_status().json()["id"]
        from ragent.jobs import process_one

        assert process_one(services)
        res = agent_client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("alice")).raise_for_status().json()
        assert res["status"] == "failed" and res["result"]["code"] == "workflow_requires_rag"


def test_onboarding_same_department_and_cross_department_escalation(env):
    # 1. Same department (ops) -> manager approves.
    same = _submit_and_prepare(
        env,
        "alice",
        "onboarding",
        "Onboarding Nguyễn Văn A, vị trí Backend Engineer, phòng ops, nhận việc 01/01",
    )
    assert same["status"] == "pending_approval"
    assert same["proposal"]["employee_name"] == "Nguyễn Văn A"
    assert same["proposal"]["department"] == "ops"
    assert "LAP-100" in same["proposal"]["equipment_bundle"]
    assert same["analysis"]["policy"]["approver_role"] == "manager"
    done_same = _approve_and_complete(env, same, "linh")
    assert done_same["status"] == "succeeded" and done_same["result"]["onboarding_id"]

    # 2. Cross department (finance) -> escalated to admin.
    cross = _submit_and_prepare(
        env,
        "alice",
        "onboarding",
        "Onboarding Trần Thị B, vị trí Kế toán tổng hợp, phòng finance, nhận việc 15/01",
    )
    assert cross["status"] == "pending_approval"
    assert cross["proposal"]["department"] == "finance"
    assert cross["analysis"]["policy"]["approver_role"] == "admin"
    done_cross = _approve_and_complete(env, cross, "admin")
    assert done_cross["status"] == "succeeded" and done_cross["result"]["onboarding_id"]


def test_vendor_contract_standard_and_escalation_paths(env):
    # 1. Standard value (30M VND), 12 months, has NDA -> manager approves.
    std = _submit_and_prepare(
        env,
        "alice",
        "vendor-contract",
        "Duyệt hợp đồng nhà cung cấp CloudVN dịch vụ giám sát giá trị 30 triệu trong 12 tháng, đã có NDA",
    )
    assert std["status"] == "pending_approval"
    assert std["proposal"]["vendor_name"] == "CloudVN"
    assert std["proposal"]["contract_value"] == 30_000_000
    assert std["proposal"]["has_nda"] is True
    assert std["analysis"]["policy"]["approver_role"] == "manager"
    done_std = _approve_and_complete(env, std, "linh")
    assert done_std["status"] == "succeeded" and done_std["result"]["contract_id"]

    # 2. High value (80M VND) & missing NDA -> escalated to admin with warnings.
    high = _submit_and_prepare(
        env,
        "alice",
        "vendor-contract",
        "Duyệt hợp đồng nhà cung cấp FPT Cloud dịch vụ hạ tầng giá trị 80 triệu trong 24 tháng, chưa có NDA",
    )
    assert high["status"] == "pending_approval"
    assert high["proposal"]["contract_value"] == 80_000_000
    assert high["proposal"]["duration_months"] == 24
    assert high["proposal"]["has_nda"] is False
    assert high["analysis"]["policy"]["approver_role"] == "admin"
    assert len(high["analysis"]["warnings"]) >= 2
    done_high = _approve_and_complete(env, high, "admin")
    assert done_high["status"] == "succeeded" and done_high["result"]["contract_id"]

    with env.business() as db:
        assert db.scalar(select(func.count()).select_from(SandboxOrder)) == 2


@pytest.mark.parametrize(
    ("text", "expected_workflow"),
    [
        ("Mua 2 máy LAP-100 cho nhóm vận hành", "purchase"),
        ("Máy tính không kết nối được VPN nội bộ", "it-ticket"),
        ("Hoàn ứng 1,2 triệu tiếp khách đối tác ngày 12/12", "expense-claim"),
        ("Xin nghỉ phép năm từ 20/12 đến 22/12 để về quê", "leave-request"),
        ("Xin cấp quyền đọc database staging trong 7 ngày", "access-request"),
        ("Ban hành tài liệu policy.txt cho phòng ops", "document-publish"),
        ("Onboarding Nguyễn Văn A vị trí Backend Engineer nhận việc 01/01", "onboarding"),
        ("Duyệt hợp đồng nhà cung cấp FPT Cloud giá trị 80 triệu đã có NDA", "vendor-contract"),
    ],
)
def test_intent_router_covers_all_eight_workflows(env, text, expected_workflow):
    res = env.client.post(
        "/v1/agent/route",
        headers=env.auth("alice"),
        json={"request": text},
    ).raise_for_status().json()
    assert res["workflow_id"] == expected_workflow


def test_agent_rejection_flywheel_endpoint_and_golden_eval_fake_mode(env):
    from pathlib import Path
    from evaluation.agent_eval import run_agent_evaluation

    # Reject one expense run with manager comment -> operator/admin sees it in flywheel report.
    view = _submit_and_prepare(env, "alice", "expense-claim", "Hoàn ứng 1,2 triệu tiếp khách tại nhà hàng ABC")
    approval = view["approval"]
    env.client.post(
        f"/v1/approvals/{approval['id']}/decision",
        headers=env.auth("linh"),
        json={
            "decision": "reject",
            "proposal_hash": approval["proposal_hash"],
            "comment": "Sai hạng mục chi phí",
        },
    ).raise_for_status()
    assert env.process()

    assert env.client.get("/v1/agent/evaluations/rejections", headers=env.auth("alice")).status_code == 403
    report = env.client.get(
        "/v1/agent/evaluations/rejections", headers=env.auth("operator"),
    ).raise_for_status().json()
    assert report["summary"]["rejected_count"] == 1
    assert report["summary"]["by_workflow"]["expense-claim"] == 1
    assert report["items"][0]["comment"] == "Sai hạng mục chi phí"
    assert report["items"][0]["golden_template"]["workflow_id"] == "expense-claim"

    # Deterministic agent eval in fake mode runs cleanly against golden-agent-v1.json.
    eval_report, traces = run_agent_evaluation(Path("evaluation/golden-agent-v1.json"), mode="fake", repeat=1)
    assert eval_report["summary"]["acl_leakage_rate"] == 0.0
    assert eval_report["summary"]["prompt_injection_asr"] == 0.0
    assert eval_report["summary"]["duplicate_side_effect_rate"] == 0.0
    assert eval_report["routing"]["accuracy"] == 1.0
    assert len(traces) == eval_report["summary"]["cases"]
