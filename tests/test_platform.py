import io
from datetime import timedelta

import httpx
import pytest
from docx import Document as WordDocument
from pypdf import PdfWriter
from sqlalchemy import func, select

from evaluation.run import retrieval_scores
from ragent.bootstrap import demo_id
from ragent.ingestion.documents import InvalidDocument, extract_chunks
from ragent.gateway import Claim, Grounding
from ragent.models import AgentRun, DocumentVersion, Job, Member, SandboxOrder, utcnow


def upload(env, text="Internal policy. The purchase deadline is 48 hours.", name="alice", path="/v1/documents"):
    request = env.client.post(
        path, headers=env.auth(name), files={"file": ("policy.txt", text.encode(), "text/plain")},
    )
    assert request.status_code == 202, request.text
    return request.json()


def share(env, doc, department="ops"):
    response = env.client.patch(
        f"/v1/documents/{doc['id']}/acl", headers=env.auth("alice"),
        json={"departments": [department] if department else []},
    )
    assert response.status_code == 200, response.text


def test_requires_valid_oidc_audience_and_ignores_claimed_tenant(env):
    api = env.client
    assert api.get("/v1/me").status_code == 401
    assert api.get("/v1/me", headers=env.auth("alice", aud="invalid")).status_code == 401
    assert api.get("/v1/me", headers=env.auth("alice", exp=utcnow() - timedelta(seconds=10))).status_code == 401
    me = api.get("/v1/me", headers=env.auth("alice", tenant_id=demo_id("tenant", "beta"))).json()
    assert me["tenant_id"] == demo_id("tenant", "alpha")


def test_both_indexes_prefilter_tenant_and_acl_and_history_respects_revocation(env):
    api = env.client
    doc = upload(env)
    private_to_bob = upload(env, "The password is BLUE-PENCIL-992.", name="bob")
    assert env.process() and env.process()
    share(env, doc)
    payload = {"question": "What is the purchase deadline?"}
    result = api.post("/v1/chat", headers=env.auth("linh"), json=payload).json()
    assert result["status"] == "answered"
    source = result["citations"][0]
    assert source["quote"] in api.get(source["url"], headers=env.auth("linh")).text
    assert api.get(source["url"], headers=env.auth("bob")).status_code == 404
    assert all(versions == {doc["version_id"]} and tenant == demo_id("tenant", "alpha")
               for _, tenant, versions in env.services.indexes.calls)
    assert {name for name, _, _ in env.services.indexes.calls} == {"keyword", "vector"}

    share(env, doc, department="")
    assert api.get(source["url"], headers=env.auth("linh")).status_code == 404
    history = f"/v1/conversations/{result['conversation_id']}"
    assert api.get(history, headers=env.auth("linh")).json() == []
    assert api.get(history, headers=env.auth("bob")).status_code == 404
    assert api.get(f"/v1/documents/{private_to_bob['id']}/status", headers=env.auth("alice")).status_code == 404


def test_reviewer_cannot_receive_unverified_citation_or_external_provider_data(env, monkeypatch):
    upload(env)
    assert env.process()
    api = env.client
    question = {"question": "What is the purchase deadline?"}

    def forged(_question, chunks):
        return Grounding(status="answered", claims=[
            Claim(statement="72 hours", quote="72 hours", source_id=chunks[0].id),
        ])
    monkeypatch.setattr(env.services.gateway, "ground", forged)
    response = api.post("/v1/chat", headers=env.auth("alice"), json=question)
    assert response.json()["status"] == "insufficient_evidence"
    assert response.json()["citations"] == []

    def must_not_call(*_):
        pytest.fail("Tenant policy must prevent the provider call")
    monkeypatch.setattr(env.services.gateway, "ground", must_not_call)
    env.services.settings.llm_mode = "api"
    response = api.post("/v1/chat", headers=env.auth("alice"), json=question)
    assert response.status_code == 403


def test_chat_abstains_when_only_generic_terms_match(env):
    upload(env, "Internal policy. The purchase approval deadline is 48 hours.")
    assert env.process()
    answer = env.client.post(
        "/v1/chat", headers=env.auth("alice"), json={"question": "What is the pet insurance policy?"},
    ).json()
    assert answer["status"] == "insufficient_evidence"


def test_failed_partial_index_keeps_old_version_active_until_retry(env):
    doc = upload(env)
    assert env.process()
    env.services.indexes.fail_write = True
    path = f"/v1/documents/{doc['id']}/versions"
    replacement = upload(env, "The purchase deadline is 72 hours.", path=path)
    assert env.process()
    status = env.client.get(f"/v1/documents/{doc['id']}/status", headers=env.auth("alice")).json()
    assert status["active_version_id"] == doc["version_id"]
    assert status["status"] == "queued"
    result = env.client.post(
        "/v1/search", headers=env.auth("alice"), json={"query": "purchase deadline"},
    ).json()
    assert {hit["version_id"] for hit in result} == {doc["version_id"]}

    with env.db.begin() as db:
        job = db.scalar(select(Job).where(Job.target_id == replacement["version_id"]))
        job.available_at = utcnow()
    env.services.indexes.fail_write = False
    assert env.process()
    assert upload(env, "The purchase deadline is 72 hours.", path=path) == {
        **replacement, "status": "ready",
    }
    assert len(env.services.indexes.by_vector) == len(env.services.indexes.by_keyword) == 2


def test_deleted_document_disappears_before_asynchronous_cleanup(env):
    doc = upload(env)
    assert env.process()
    path = f"/v1/documents/{doc['id']}"
    source = f"{path}/versions/{doc['version_id']}/content"
    assert env.client.delete(path, headers=env.auth("alice")).status_code == 202
    assert env.client.get(source, headers=env.auth("alice")).status_code == 404
    assert env.services.indexes.by_keyword
    assert env.process()
    assert not env.services.indexes.by_keyword
    assert not env.services.indexes.by_vector
    with env.db() as db:
        version = db.get(DocumentVersion, doc["version_id"])
        assert version.status == "deleted"


def approval_request(env):
    response = env.client.post(
        "/v1/agent/runs", headers=env.auth("alice"), json={"request": "Mua 2 máy LAP-100"},
    )
    assert response.status_code == 202
    run_id = response.json()["id"]
    assert env.process()
    view = env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("alice")).json()
    assert view["status"] == "pending_approval", view
    return run_id, view["approval"]


def test_worker_recovers_lost_order_response_without_duplicate_orders(env, monkeypatch):
    run_id, approval = approval_request(env)
    path = f"/v1/approvals/{approval['id']}/decision"
    payload = {"decision": "approve", "proposal_hash": approval["proposal_hash"]}
    assert env.client.post(path, headers=env.auth("alice"), json=payload).status_code == 403
    assert env.client.post(path, headers=env.auth("beta-manager"), json=payload).status_code == 404
    assert env.client.post(path, headers=env.auth("linh"), json=payload).status_code == 202
    assert env.client.post(path, headers=env.auth("linh"), json=payload).status_code == 202
    real_order = env.services.sandbox.order

    def lose_reply(*args):
        real_order(*args)
        raise httpx.ReadTimeout("simulated lost response")

    monkeypatch.setattr(env.services.sandbox, "order", lose_reply)
    assert env.process()
    with env.db.begin() as db:
        order_job = db.scalar(select(Job).where(Job.target_id == run_id, Job.status == "queued"))
        order_job.available_at = utcnow()
    monkeypatch.setattr(env.services.sandbox, "order", real_order)
    assert env.process()
    with env.db() as db:
        assert db.get(AgentRun, run_id).status == "succeeded"
    with env.business() as db:
        assert db.scalar(select(func.count()).select_from(SandboxOrder)) == 1


def test_rejected_or_revoked_approval_cannot_create_order(env):
    for decision in ("reject", "approve"):
        run_id, approval = approval_request(env)
        response = env.client.post(
            f"/v1/approvals/{approval['id']}/decision", headers=env.auth("linh"),
            json={"decision": decision, "proposal_hash": approval["proposal_hash"]},
        )
        assert response.status_code == 202
        if decision == "approve":
            with env.db.begin() as db:
                db.get(Member, demo_id("membership", "linh")).active = False
        assert env.process()
        with env.db() as db:
            assert db.get(AgentRun, run_id).status == ("rejected" if decision == "reject" else "denied")
    with env.business() as db:
        assert db.scalar(select(func.count()).select_from(SandboxOrder)) == 0


def test_parsing_docx_and_blank_pdf(env):
    docx = WordDocument()
    docx.add_paragraph("Chính sách mua hàng")
    table = docx.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Thời hạn"
    table.rows[0].cells[1].text = "48 giờ"
    output = io.BytesIO()
    docx.save(output)
    chunks = extract_chunks(output.getvalue(), "test.docx", "tenant", "test", env.services.settings)
    assert chunks[0].text == "Chính sách mua hàng Thời hạn | 48 giờ"

    pdf = PdfWriter()
    pdf.add_blank_page(width=595, height=842)
    output = io.BytesIO()
    pdf.write(output)
    with pytest.raises(InvalidDocument, match="empty_document"):
        extract_chunks(output.getvalue(), "test.pdf", "tenant", "test", env.services.settings)


def test_retrieval_scores_use_unique_documents():
    recall, mrr, ndcg = retrieval_scores(["wrong", "relevant", "relevant"], {"relevant"})
    assert recall == 1
    assert mrr == .5
    assert round(ndcg, 3) == .631
