import io
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from docx import Document as WordDocument
from pypdf import PdfWriter
from pypdf.errors import LimitReachedError
from sqlalchemy import func, select

from evaluation.run import retrieval_scores
from ragent.bootstrap import demo_id
from ragent.ingestion.documents import CHUNK_MAX_TOKENS, InvalidDocument, docling_chunker, extract_chunks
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
    assert len(env.services.indexes.by_vector) == len(env.services.indexes.by_keyword) == 1
    assert {c.version_id for c in env.services.indexes.by_vector.values()} == {replacement["version_id"]}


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


def test_docling_preserves_text_and_table_rows_in_docx(env):
    docx = WordDocument()
    docx.add_paragraph("Chính sách mua hàng")
    table = docx.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Thời hạn"
    table.rows[0].cells[1].text = "48 giờ"
    output = io.BytesIO()
    docx.save(output)
    chunks = extract_chunks(output.getvalue(), "test.docx", "tenant", "test", env.services.settings)
    assert any("Chính sách mua hàng" in chunk.text for chunk in chunks)
    assert any("Thời hạn" in chunk.text and "48 giờ" in chunk.text for chunk in chunks)


def test_docling_hybrid_chunking_preserves_heading_and_token_budget(env):
    paragraph = " ".join(["coverage"] * 700 + ["expires"])
    markup = f"<h1>Warranty guide</h1><p>{paragraph}</p>".encode()
    settings = env.services.settings
    chunks = extract_chunks(markup, "warranty.html", "tenant", "test", settings)
    tokenizer = docling_chunker(settings.embedding_model_path).tokenizer
    body_chunks = [chunk.text for chunk in chunks if "coverage" in chunk.text]
    assert len(body_chunks) >= 3
    assert any("expires" in chunk for chunk in body_chunks)
    assert all("Warranty guide" in chunk and tokenizer.count_tokens(chunk) <= CHUNK_MAX_TOKENS for chunk in body_chunks)


def test_blank_pdf_has_no_searchable_chunks(env, monkeypatch):
    from docling.datamodel.base_models import ConversionStatus
    from docling_core.types.doc import DoclingDocument

    result = SimpleNamespace(status=ConversionStatus.SUCCESS, document=DoclingDocument(name="blank"), timings={})
    converter = SimpleNamespace(convert=lambda *_args, **_kwargs: result)
    monkeypatch.setattr("ragent.ingestion.documents.docling_converter", lambda *_args, **_kwargs: converter)
    pdf = PdfWriter()
    pdf.add_blank_page(width=595, height=842)
    output = io.BytesIO()
    pdf.write(output)
    with pytest.raises(InvalidDocument, match="empty_document"):
        extract_chunks(output.getvalue(), "test.pdf", "tenant", "test", env.services.settings)


def test_ingestion_does_not_publish_a_partially_converted_pdf(env, monkeypatch):
    from docling.datamodel.base_models import ConversionStatus, FailureCategory

    result = SimpleNamespace(
        status=ConversionStatus.PARTIAL_SUCCESS,
        errors=[SimpleNamespace(category=FailureCategory.TIMEOUT)],
    )
    converter = SimpleNamespace(convert=lambda *_args, **_kwargs: result)
    monkeypatch.setattr("ragent.ingestion.documents.docling_converter", lambda *_args, **_kwargs: converter)
    pdf = PdfWriter()
    pdf.add_blank_page(width=595, height=842)
    output = io.BytesIO()
    pdf.write(output)

    headers = env.auth("alice")
    upload = env.client.post(
        "/v1/documents", headers=headers, files={"file": ("partial.pdf", output.getvalue(), "application/pdf")},
    ).raise_for_status().json()
    assert env.process()
    status = env.client.get(f"/v1/documents/{upload['id']}/status", headers=headers).raise_for_status().json()
    assert (status["status"], status["error"], status["active_version_id"]) == ("failed", "docling_timeout", None)


@pytest.mark.parametrize(("prefix", "expected_status"), [(b"\n", 202), (b"not a PDF\n", 422)])
def test_pdf_upload_allows_only_whitespace_before_the_header(env, prefix, expected_status):
    response = env.client.post(
        "/v1/documents", headers=env.auth("alice"),
        files={"file": ("guide.pdf", prefix + b"%PDF-1.5\n", "application/pdf")},
    )
    assert response.status_code == expected_status


def test_pdf_parse_limit_is_a_terminal_document_error(env, monkeypatch):
    def limited_pdf(_source):
        raise LimitReachedError("Reached maximum number of tokens per stream.")

    monkeypatch.setattr("ragent.ingestion.documents.PdfReader", limited_pdf)
    uploaded = env.client.post(
        "/v1/documents", headers=env.auth("alice"),
        files={"file": ("limited.pdf", b"%PDF-1.7\n", "application/pdf")},
    ).raise_for_status().json()
    assert env.process()
    status = env.client.get(
        f"/v1/documents/{uploaded['id']}/status", headers=env.auth("alice"),
    ).raise_for_status().json()
    assert (status["status"], status["error"]) == ("failed", "pdf_parse_limit_exceeded")
    with env.db() as db:
        job = db.scalar(select(Job).where(Job.target_id == uploaded["version_id"]))
        assert (job.attempts, job.status) == (1, "failed")


def test_htm_upload_is_rejected(env):
    response = env.client.post(
        "/v1/documents", headers=env.auth("alice"),
        files={"file": ("warranty.HTM", b"<p>Warranty</p>", "text/html")},
    )
    assert (response.status_code, response.json()["detail"]) == (422, "unsupported_format")


def test_html_upload_indexes_body_text_and_downloads_original(env):
    original = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<html><head><title>Browser title</title></head><body>"
        "<nav>Navigation</nav><div hidden><main>"
        "<h1>Chính sách bảo hành</h1><p>Thiết bị <strong>ZX</strong>-204.</p>"
        "<script>scriptPayload()</script><style>stylePayload</style><p hidden>Hidden text</p>"
        "<table><tr><th>Thời hạn</th><td>48 tháng</td></tr></table></main></div></body></html>"
    ).encode()
    headers = env.auth("alice")
    uploaded = env.client.post(
        "/v1/documents", headers=headers, files={"file": ("warranty.HTML", original, "text/html")},
    ).raise_for_status().json()
    assert env.process()
    path = f"/v1/documents/{uploaded['id']}"
    status = env.client.get(f"{path}/status", headers=headers).raise_for_status().json()
    assert status["status"] == "ready"
    hits = env.client.post(
        "/v1/search", headers=headers, json={"query": "bảo hành ZX-204"},
    ).raise_for_status().json()
    texts = [hit["text"] for hit in hits]
    assert any("Chính sách bảo hành" in text and "Thiết bị ZX-204." in text for text in texts)
    assert any("Thời hạn" in text and "48 tháng" in text for text in texts)
    assert all(hidden not in text for text in texts for hidden in ("Navigation", "scriptPayload", "stylePayload", "Hidden text"))
    response = env.client.get(f"{path}/versions/{uploaded['version_id']}/content", headers=headers)
    assert response.raise_for_status().content == original
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment;")


def test_html_with_only_script_has_no_searchable_text(env):
    with pytest.raises(InvalidDocument, match="empty_document"):
        extract_chunks(
            b"<html><body><script>scriptPayload()</script></body></html>",
            "empty.html", "tenant", "test", env.services.settings,
        )


@pytest.mark.parametrize("filename", ["saved.html", "saved.htm"])
def test_saved_html_extracts_streamed_main_content_from_its_loading_boundary(env, filename):
    markup = (
        b"<body><main><template id='B:1'></template><p>Loading...</p></main>"
        b"<div hidden id='S:0'><h1>Unrelated header</h1></div>"
        b"<div hidden id='S:1'><h1>Warranty guide</h1><p>Coverage lasts 48 months.</p></div></body>"
    )
    chunks = extract_chunks(markup, filename, "tenant", "test", env.services.settings)
    assert [chunk.text for chunk in chunks] == ["Warranty guide Coverage lasts 48 months."]


def test_retrieval_scores_use_unique_documents():
    recall, mrr, ndcg = retrieval_scores(["wrong", "relevant", "relevant"], {"relevant"})
    assert recall == 1
    assert mrr == .5
    assert round(ndcg, 3) == .631


def test_docling_preserves_markdown_table_and_repeats_header_on_large_table(env):
    docx = WordDocument()
    docx.add_heading("Equipment Catalog", level=1)
    table = docx.add_table(rows=40, cols=3)
    for col, header in enumerate(("Code", "Description", "Price")):
        table.rows[0].cells[col].text = header
    for row in range(1, 40):
        table.rows[row].cells[0].text = f"ITEM-{row:03d}"
        table.rows[row].cells[1].text = f"Enterprise hardware component number {row} with warranty"
        table.rows[row].cells[2].text = f"${row * 100}"
    output = io.BytesIO()
    docx.save(output)

    settings = env.services.settings
    chunks = extract_chunks(output.getvalue(), "catalog.docx", "tenant", "test", settings)
    tokenizer = docling_chunker(settings.embedding_model_path).tokenizer
    table_chunks = [chunk.text for chunk in chunks if "| Code" in chunk.text]
    assert len(table_chunks) >= 3
    assert all("Equipment Catalog" in text and "|---" in text for text in table_chunks)
    assert all(tokenizer.count_tokens(text) <= CHUNK_MAX_TOKENS for text in table_chunks)
    assert any("ITEM-001" in text for text in table_chunks)
    assert any("ITEM-039" in text for text in table_chunks)


def test_pdf_fast_path_skips_ocr_for_text_pdfs_and_batches_large_pdfs(env, monkeypatch):
    from docling.datamodel.base_models import ConversionStatus
    from docling_core.types.doc import DocItemLabel, DoclingDocument

    calls = []

    def fake_converter(ocr_enabled, table_mode="fast"):
        def convert(_stream, **kwargs):
            calls.append((ocr_enabled, table_mode, kwargs.get("page_range")))
            doc = DoclingDocument(name="batch")
            doc.add_text(label=DocItemLabel.PARAGRAPH, text=f"Batch content {len(calls)}")
            return SimpleNamespace(status=ConversionStatus.SUCCESS, document=doc, timings={})
        return SimpleNamespace(convert=convert)

    pages = [
        SimpleNamespace(extract_text=lambda: "Page 1 text", images=[]),
        SimpleNamespace(extract_text=lambda: "Page 2 text", images=[]),
        SimpleNamespace(extract_text=lambda: "", images=[object()]),
        SimpleNamespace(extract_text=lambda: "Page 4 text", images=[]),
        SimpleNamespace(extract_text=lambda: "Page 5 text", images=[]),
    ]
    monkeypatch.setattr("ragent.ingestion.documents.PdfReader", lambda _buf: SimpleNamespace(is_encrypted=False, pages=pages))
    monkeypatch.setattr("ragent.ingestion.documents.docling_converter", fake_converter)

    settings = env.services.settings.model_copy(update={"ocr_enabled": True, "pdf_page_batch_size": 2, "table_mode": "accurate"})
    chunks = extract_chunks(b"%PDF-1.7\n", "report.pdf", "tenant", "v1", settings)

    assert calls == [
        (False, "accurate", (1, 2)),
        (True, "accurate", (3, 3)),
        (False, "accurate", (4, 5)),
    ]
    assert len(chunks) == 3
    assert len({chunk.id for chunk in chunks}) == 3
