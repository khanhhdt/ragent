import io
from datetime import timedelta

from docx import Document as WordDocument
from sqlalchemy import select

from ragent.gateway import Claim, Grounding
from ragent.ingestion import jobs as ingestion_jobs
from ragent.models import DocumentVersion, Job, utcnow


def test_citation_verification_matches_multiline_markdown_table_quote(env, monkeypatch):
    docx = WordDocument()
    docx.add_heading("Pricing", level=1)
    table = docx.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "SKU"
    table.rows[0].cells[1].text = "Price"
    table.rows[1].cells[0].text = "LAP-100"
    table.rows[1].cells[1].text = "$1200"
    buf = io.BytesIO()
    docx.save(buf)

    upload = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("pricing.docx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert upload.status_code == 202
    assert env.process()

    table_chunks = [c for c in env.services.indexes.by_vector.values() if "\n" in c.text and "LAP-100" in c.text]
    assert table_chunks, "Expected multiline Markdown table chunk"
    target = table_chunks[0]
    lines = target.text.splitlines()
    multiline_quote = f"{lines[-2]} {lines[-1]}"
    assert multiline_quote not in target.text

    monkeypatch.setattr(
        env.services.gateway,
        "ground",
        lambda _q, _chunks: Grounding(
            status="answered",
            claims=[Claim(statement="LAP-100 costs $1200.", quote=multiline_quote, source_id=target.id)],
        ),
    )
    response = env.client.post("/v1/chat", headers=env.auth("alice"), json={"question": "How much is LAP-100?"})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "answered"
    assert len(body["citations"]) == 1
    assert body["citations"][0]["chunk_id"] == target.id


def test_ingest_releases_db_transaction_and_exposes_processing_status_during_parse(env, monkeypatch):
    upload = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("notes.txt", b"Policy details for detached ingestion.", "text/plain")},
    ).raise_for_status().json()

    observed = {}
    real_extract = ingestion_jobs.extract_chunks

    def spy_extract(*args, **kwargs):
        status = env.client.get(
            f"/v1/documents/{upload['id']}/status", headers=env.auth("alice"),
        ).raise_for_status().json()
        with env.db() as db:
            job = db.scalar(select(Job).where(Job.target_id == upload["version_id"]))
            observed["doc_status"] = status["status"]
            observed["job_status"] = job.status
            observed["has_lease"] = job.locked_until is not None
        return real_extract(*args, **kwargs)

    monkeypatch.setattr(ingestion_jobs, "extract_chunks", spy_extract)
    assert env.process()
    assert observed == {"doc_status": "processing", "job_status": "running", "has_lease": True}

    final = env.client.get(
        f"/v1/documents/{upload['id']}/status", headers=env.auth("alice"),
    ).raise_for_status().json()
    assert final["status"] == "ready"
    with env.db() as db:
        job = db.scalar(select(Job).where(Job.target_id == upload["version_id"]))
        assert job.status == "succeeded" and job.locked_until is None


def test_expired_running_ingest_lease_is_reclaimed(env):
    upload = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("stuck.txt", b"Recovered after worker crash.", "text/plain")},
    ).raise_for_status().json()

    with env.db.begin() as db:
        job = db.scalar(select(Job).where(Job.target_id == upload["version_id"]))
        job.status = "running"
        job.locked_until = utcnow() - timedelta(seconds=5)
        version = db.get(DocumentVersion, upload["version_id"])
        version.status = "processing"

    assert env.process()
    final = env.client.get(
        f"/v1/documents/{upload['id']}/status", headers=env.auth("alice"),
    ).raise_for_status().json()
    assert final["status"] == "ready"


def test_failed_partial_index_write_cleans_orphan_points(env):
    env.services.indexes.fail_write = True
    upload = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("orphan.txt", b"This write fails after partial upsert.", "text/plain")},
    ).raise_for_status().json()

    assert env.process()
    assert not any(c.version_id == upload["version_id"] for c in env.services.indexes.by_vector.values())
    assert not any(c.version_id == upload["version_id"] for c in env.services.indexes.by_keyword.values())


def test_s3_upload_is_cleaned_up_when_db_transaction_rolls_back(env):
    from ragent.bootstrap import demo_id
    from ragent.ingestion.documents import upload_metadata
    from ragent.ingestion.persistence import save_document
    from ragent.models import Member

    content = b"Rollback test payload."
    filename, media_type, checksum = upload_metadata("rollback.txt", content, env.services.settings.max_upload_bytes)
    uploaded_key = None
    try:
        with env.db.begin() as db:
            alice = db.get(Member, demo_id("membership", "alice"))
            _doc, version = save_document(db, env.services, alice, filename, media_type, checksum, content)
            uploaded_key = version.object_key
            assert (env.services.storage.path / uploaded_key).exists()
            raise RuntimeError("simulated db commit failure")
    except RuntimeError:
        pass

    assert uploaded_key is not None
    assert not (env.services.storage.path / uploaded_key).exists()


def test_replacing_version_prunes_old_vectors_archives_version_and_supports_reupload(env):
    headers = env.auth("alice")
    v1_bytes = b"Version one content: alpha."
    v2_bytes = b"Version two content: beta."

    v1 = env.client.post(
        "/v1/documents", headers=headers, files={"file": ("doc.txt", v1_bytes, "text/plain")},
    ).raise_for_status().json()
    assert env.process()

    v2 = env.client.post(
        f"/v1/documents/{v1['id']}/versions", headers=headers, files={"file": ("doc.txt", v2_bytes, "text/plain")},
    ).raise_for_status().json()
    assert env.process()

    # Old version vectors are pruned from the index while new version stays indexed.
    assert {c.version_id for c in env.services.indexes.by_vector.values()} == {v2["version_id"]}
    with env.db() as db:
        assert db.get(DocumentVersion, v1["version_id"]).status == "archived"
        assert db.get(DocumentVersion, v2["version_id"]).status == "ready"

    # Historical content download still works for archived v1.
    download = env.client.get(f"/v1/documents/{v1['id']}/versions/{v1['version_id']}/content", headers=headers)
    assert download.status_code == 200 and download.content == v1_bytes

    # Re-uploading v1 re-enqueues and restores v1 in the index, archiving v2.
    re_v1 = env.client.post(
        f"/v1/documents/{v1['id']}/versions", headers=headers, files={"file": ("doc.txt", v1_bytes, "text/plain")},
    ).raise_for_status().json()
    assert re_v1["version_id"] == v1["version_id"] and re_v1["status"] == "queued"
    assert env.process()
    assert {c.version_id for c in env.services.indexes.by_vector.values()} == {v1["version_id"]}


def test_txt_encoding_fallbacks_and_binary_rejection(env):
    from ragent.ingestion.documents import InvalidDocument, extract_chunks
    import pytest

    utf16_bytes = "Quy trình phê duyệt mua sắm".encode("utf-16")
    chunks_utf16 = extract_chunks(utf16_bytes, "policy.txt", "tenant", "v-utf16", env.services.settings)
    assert any("Quy trình phê duyệt mua sắm" in c.text for c in chunks_utf16)

    cp1258_bytes = "Chinh sach bao hanh 12 thang - \u0110ieu khoan".encode("cp1258")
    chunks_cp1258 = extract_chunks(cp1258_bytes, "legacy.txt", "tenant", "v-cp1258", env.services.settings)
    assert any("\u0110ieu khoan" in c.text for c in chunks_cp1258)

    with pytest.raises(InvalidDocument, match="invalid_encoding"):
        extract_chunks(b"\x89PNG\r\n\x1a\n\x00\x00binary", "fake.txt", "tenant", "v-bin", env.services.settings)


def test_job_error_retains_detailed_message_and_docling_logs_errors(env, monkeypatch, caplog):
    from types import SimpleNamespace
    from docling.datamodel.base_models import ConversionStatus, FailureCategory

    result = SimpleNamespace(
        status=ConversionStatus.FAILURE,
        errors=[SimpleNamespace(category=FailureCategory.INFERENCE_FAILURE, error_message="OOM in layout model")],
    )
    monkeypatch.setattr(
        "ragent.ingestion.documents.docling_converter",
        lambda *_a, **_kw: SimpleNamespace(convert=lambda *_a, **_kw: result),
    )
    monkeypatch.setattr(
        "ragent.ingestion.documents.inspect_pdf",
        lambda *_a, **_kw: [False],
    )
    upload = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("broken.pdf", b"%PDF-1.7\n", "application/pdf")},
    ).raise_for_status().json()

    with caplog.at_level("WARNING", logger="ragent"):
        assert env.process()

    assert any("docling_convert_failed" in rec.message and "OOM in layout model" in rec.message for rec in caplog.records)
    with env.db() as db:
        job = db.scalar(select(Job).where(Job.target_id == upload["version_id"]))
        assert job.error and "RuntimeError:" in job.error and "OOM in layout model" in job.error


def test_pdf_ocr_isolates_scanned_pages_and_handles_sparse_header_text(env, monkeypatch):
    from types import SimpleNamespace
    from docling.datamodel.base_models import ConversionStatus
    from docling_core.types.doc import DocItemLabel, DoclingDocument
    from ragent.ingestion.documents import extract_chunks

    calls = []

    def fake_converter(ocr_enabled, table_mode="fast"):
        def convert(_stream, **kwargs):
            calls.append((ocr_enabled, kwargs.get("page_range")))
            doc = DoclingDocument(name="run")
            doc.add_text(label=DocItemLabel.PARAGRAPH, text=f"Run {len(calls)}")
            return SimpleNamespace(status=ConversionStatus.SUCCESS, document=doc, timings={})
        return SimpleNamespace(convert=convert)

    rich_text = "This is a digital page with plenty of searchable body text and an embedded figure."
    pages = [
        SimpleNamespace(extract_text=lambda: "Page 1", images=[object()]),  # Scanned cover with tiny header -> OCR!
        *[SimpleNamespace(extract_text=lambda: rich_text, images=[object()]) for _ in range(9)],  # Digital + figure -> NO OCR!
    ]
    monkeypatch.setattr("ragent.ingestion.documents.PdfReader", lambda _b: SimpleNamespace(is_encrypted=False, pages=pages))
    monkeypatch.setattr("ragent.ingestion.documents.docling_converter", fake_converter)

    settings = env.services.settings.model_copy(update={"ocr_enabled": True, "pdf_page_batch_size": 30, "pdf_ocr_min_chars": 30})
    chunks = extract_chunks(b"%PDF-1.7\n", "cover-scan.pdf", "tenant", "v-ocr", settings)

    assert calls == [
        (True, (1, 1)),
        (False, (2, 10)),
    ]
    assert len(chunks) == 2


def test_worker_kinds_isolates_fast_jobs_from_heavy_ingest_jobs(env):
    from dataclasses import replace
    import pytest
    from pydantic import ValidationError
    from ragent.config import Settings
    from ragent.jobs import process_one

    with pytest.raises(ValidationError, match="Unknown WORKER_KINDS"):
        Settings(worker_kinds=["nonexistent"])

    headers = env.auth("alice")
    doc = env.client.post(
        "/v1/documents", headers=headers, files={"file": ("heavy.txt", b"Heavy ingest document.", "text/plain")},
    ).raise_for_status().json()
    run = env.client.post(
        "/v1/agent/runs", headers=headers, json={"request": "Mua 2 máy LAP-100"},
    ).raise_for_status().json()

    fast_services = replace(
        env.services,
        settings=env.services.settings.model_copy(update={"worker_kinds": ["delete", "workflow", "purchase"]}),
    )
    ingest_services = replace(
        env.services,
        settings=env.services.settings.model_copy(update={"worker_kinds": ["ingest", "evaluate"]}),
    )

    # Fast worker processes workflow immediately while skipping queued ingest.
    assert process_one(fast_services)
    assert not process_one(fast_services)
    assert env.client.get(f"/v1/agent/runs/{run['id']}", headers=headers).json()["status"] == "pending_approval"
    assert env.client.get(f"/v1/documents/{doc['id']}/status", headers=headers).json()["status"] == "queued"

    # Dedicated ingest worker picks up the ingest job.
    assert process_one(ingest_services)
    assert env.client.get(f"/v1/documents/{doc['id']}/status", headers=headers).json()["status"] == "ready"


def test_qdrant_write_waits_only_on_final_batch_and_uses_configured_timeout(env):
    import httpx
    from ragent.config import Settings
    from ragent.indexes import Chunk, SearchIndexes

    indexes = SearchIndexes(Settings(qdrant_timeout_seconds=45.0), 2)
    assert indexes.vectors.timeout.read == 45.0

    seen_waits = []

    def respond(request):
        seen_waits.append(request.url.params.get("wait"))
        return httpx.Response(200, json={"result": {"status": "completed"}})

    with httpx.Client(base_url="http://qdrant", transport=httpx.MockTransport(respond)) as client:
        indexes.vectors = client
        chunk = Chunk("p1", "t", "v", "hello", None)
        indexes.write([chunk], [[1.0, 0.0]], wait=False)
        indexes.write([chunk], [[1.0, 0.0]], wait=True)
    assert seen_waits == ["false", "true"]

    # End-to-end ingest with multiple batches sends wait=False on intermediate batches and wait=True on final batch.
    env.services.settings.index_write_batch_size = 1
    long_text = "\n\n".join(f"Paragraph {i}: " + " ".join(["policy"] * 120) for i in range(6))
    env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("multi-batch.txt", long_text.encode(), "text/plain")},
    ).raise_for_status()
    assert env.process()
    assert len(env.services.indexes.write_waits) >= 3
    assert env.services.indexes.write_waits[:-1] == [False] * (len(env.services.indexes.write_waits) - 1)
    assert env.services.indexes.write_waits[-1] is True


def test_parsed_chunks_cache_skips_reparse_on_reindex_and_cleans_up_on_delete(env, monkeypatch):
    import pytest
    from ragent.ingestion import documents as ingestion_documents
    from ragent.ingestion.documents import chunks_cache_key
    from ragent.ingestion.reindex import rebuild

    headers = env.auth("alice")
    doc = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("cached.txt", b"Cached parsed chunks avoid re-running Docling.", "text/plain")},
    ).raise_for_status().json()
    assert env.process()

    with env.db() as db:
        object_key = db.get(DocumentVersion, doc["version_id"]).object_key
    cache_path = env.services.storage.path / chunks_cache_key(object_key)
    assert cache_path.exists()

    # Reindex with unchanged parser settings must use cached chunks without calling extract_chunks.
    env.services.indexes.by_vector.clear()
    env.services.indexes.by_keyword.clear()
    real_extract = ingestion_documents.extract_chunks
    monkeypatch.setattr(ingestion_documents, "extract_chunks", lambda *_a, **_kw: pytest.fail("cache miss unexpected"))
    assert rebuild(env.services) == 1
    assert any("Cached parsed chunks" in c.text for c in env.services.indexes.by_vector.values())

    # Changing parser settings invalidates cache and triggers re-parse.
    calls = []

    def spy_extract(*args, **kwargs):
        calls.append(args[1])
        return real_extract(*args, **kwargs)

    monkeypatch.setattr(ingestion_documents, "extract_chunks", spy_extract)
    env.services.settings.table_mode = "accurate"
    assert rebuild(env.services) == 1
    assert calls == ["cached.txt"]

    # Deleting document removes both raw object and cached chunks JSON from storage.
    assert env.client.delete(f"/v1/documents/{doc['id']}", headers=headers).status_code == 202
    assert env.process()
    assert not (env.services.storage.path / object_key).exists()
    assert not cache_path.exists()


def test_configurable_chunk_max_tokens_rich_metadata_and_markdown_upload(env):
    import json
    import httpx
    from ragent.config import Settings
    from ragent.indexes import Chunk, SearchIndexes
    from ragent.ingestion.documents import extract_chunks

    # 1. Configurable chunk_max_tokens changes chunk granularity.
    body = " ".join(["policy"] * 400)
    markup = f"<h1>Procurement Guide</h1><p>{body}</p>".encode()
    small = extract_chunks(
        markup, "guide.html", "tenant", "v1",
        env.services.settings.model_copy(update={"chunk_max_tokens": 128}),
    )
    large = extract_chunks(
        markup, "guide.html", "tenant", "v1",
        env.services.settings.model_copy(update={"chunk_max_tokens": 512}),
    )
    assert len(small) > len(large) >= 1
    assert [c.chunk_index for c in small] == list(range(len(small)))
    assert all(c.title == "guide.html" and "Procurement Guide" in c.headings for c in small)

    # 2. Backward compatibility with legacy 5-field Qdrant payload & BM25 title inclusion.
    legacy = Chunk.from_payload({"id": "c1", "tenant_id": "t", "version_id": "v", "text": "body", "page": 2})
    assert (legacy.id, legacy.page, legacy.chunk_index, legacy.headings, legacy.title) == ("c1", 2, 0, [], None)

    bm25_texts = []

    def respond(request):
        payload = json.loads(request.content)
        bm25_texts.append(payload["points"][0]["vector"]["bm25"]["text"])
        return httpx.Response(200, json={"result": {"status": "completed"}})

    indexes = SearchIndexes(Settings(), 2)
    with httpx.Client(base_url="http://qdrant", transport=httpx.MockTransport(respond)) as client:
        indexes.vectors = client
        indexes.write(
            [Chunk("p1", "t", "v", "Approval takes 48 hours.", None, title="SOP-2026.md")],
            [[1.0, 0.0]],
        )
    assert bm25_texts == ["SOP-2026.md\nApproval takes 48 hours."]

    # 3. Markdown (.md) upload end-to-end preserves headings and is searchable.
    md = b"# Onboarding\n\n## VPN Access\n\nRequest IT approval before enabling VPN.\n"
    headers = env.auth("alice")
    uploaded = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("onboarding.md", md, "text/markdown")},
    ).raise_for_status().json()
    assert env.process()
    md_chunks = [c for c in env.services.indexes.by_vector.values() if c.version_id == uploaded["version_id"]]
    assert md_chunks
    assert any("VPN Access" in c.headings and "Request IT approval" in c.text and c.title == "onboarding.md" for c in md_chunks)


def test_lease_heartbeat_extends_locked_until_during_long_ingest(env, monkeypatch):
    import time
    from ragent.models import utc_time

    env.services.settings.job_lease_seconds = 60
    env.services.settings.job_heartbeat_seconds = 0.05
    upload = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("heartbeat.txt", b"Long parse heartbeat verification.", "text/plain")},
    ).raise_for_status().json()

    leases = []
    real_extract = ingestion_jobs.extract_chunks

    def slow_extract(*args, **kwargs):
        with env.db() as db:
            job = db.scalar(select(Job).where(Job.target_id == upload["version_id"]))
            leases.append(utc_time(job.locked_until))
        time.sleep(0.18)
        with env.db() as db:
            job = db.scalar(select(Job).where(Job.target_id == upload["version_id"]))
            leases.append(utc_time(job.locked_until))
        return real_extract(*args, **kwargs)

    monkeypatch.setattr(ingestion_jobs, "extract_chunks", slow_extract)
    assert env.process()
    assert len(leases) == 2 and leases[1] > leases[0]


def test_stale_worker_fencing_prevents_overwriting_newer_attempt(env, monkeypatch):
    upload = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("fenced.txt", b"Fencing check content.", "text/plain")},
    ).raise_for_status().json()

    real_extract = ingestion_jobs.extract_chunks

    def steal_lease_mid_parse(*args, **kwargs):
        with env.db.begin() as db:
            job = db.scalar(select(Job).where(Job.target_id == upload["version_id"]))
            job.attempts += 1  # Simulate another worker reclaiming the lease.
        return real_extract(*args, **kwargs)

    monkeypatch.setattr(ingestion_jobs, "extract_chunks", steal_lease_mid_parse)
    assert env.process()

    # Stale worker must NOT have published the version or marked the newer attempt succeeded.
    with env.db() as db:
        job = db.scalar(select(Job).where(Job.target_id == upload["version_id"]))
        version = db.get(DocumentVersion, upload["version_id"])
        assert job.status == "running" and job.attempts == 2
        assert version.status == "processing"


def test_worker_http_app_serves_health_and_metrics_and_503_on_stop():
    from threading import Event
    from ragent.worker import create_worker_http_app

    stop = Event()
    app = create_worker_http_app(stop)

    def call(path: str):
        captured = {}

        def start_response(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)

        body = b"".join(app({"PATH_INFO": path, "REQUEST_METHOD": "GET", "QUERY_STRING": ""}, start_response))
        return captured["status"], body

    status, body = call("/health")
    assert status.startswith("200") and b'"ok"' in body

    status, body = call("/metrics")
    assert status.startswith("200") and b"# HELP" in body

    stop.set()
    status, body = call("/health")
    assert status.startswith("503") and b'"stopping"' in body


def test_list_documents_avoids_n_plus_one_queries_and_returns_pagination_headers(env):
    from sqlalchemy import event

    headers = env.auth("alice")
    uploaded = []
    for idx in range(15):
        uploaded.append(env.client.post(
            "/v1/documents",
            headers=headers,
            files={"file": (f"doc-{idx:02d}.txt", f"Document body {idx}".encode(), "text/plain")},
        ).raise_for_status().json())
    # Mark newest uploaded doc (guaranteed on page 1) failed to ensure batch error query stays O(1).
    with env.db.begin() as db:
        first_job = db.scalar(select(Job).where(Job.kind == "ingest", Job.target_id == uploaded[-1]["version_id"]))
        first_job.status = "failed"
        first_job.error = "simulated_error"
        db.get(DocumentVersion, first_job.target_id).status = "failed"

    engine = env.db.kw["bind"]
    queries = []

    def count_sql(_conn, _cursor, statement, *_args):
        queries.append(statement)

    event.listen(engine, "before_cursor_execute", count_sql)
    try:
        response = env.client.get("/v1/documents?offset=0&limit=10", headers=headers)
    finally:
        event.remove(engine, "before_cursor_execute", count_sql)

    assert response.status_code == 200
    assert response.headers["X-Total-Count"] == "15"
    assert response.headers["X-Next-Offset"] == "10"
    rows = response.json()
    assert len(rows) == 10
    # 1 auth + 1 count + 1 docs + 1 versions + 1 grants + 1 failed job errors = 6 queries (vs ~35+ with N+1).
    assert len(queries) <= 8, f"Expected constant query count, got {len(queries)}"
    assert any(row.get("error") == "simulated_error" for row in rows)

    page2 = env.client.get("/v1/documents?offset=10&limit=10", headers=headers)
    assert page2.status_code == 200
    assert len(page2.json()) == 5
    assert "X-Next-Offset" not in page2.headers


def test_metrics_exports_running_jobs_and_expired_leases(env):
    doc = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("metrics.txt", b"Metrics export verification.", "text/plain")},
    ).raise_for_status().json()

    with env.db.begin() as db:
        job = db.scalar(select(Job).where(Job.target_id == doc["version_id"]))
        job.status = "running"
        job.locked_until = utcnow() + timedelta(seconds=60)

    healthy_metrics = env.client.get("/metrics").raise_for_status().text
    assert 'ragent_jobs{kind="ingest",status="running"} 1' in healthy_metrics
    assert "ragent_jobs_expired_leases 0" in healthy_metrics

    with env.db.begin() as db:
        job = db.scalar(select(Job).where(Job.target_id == doc["version_id"]))
        job.locked_until = utcnow() - timedelta(seconds=10)

    stuck_metrics = env.client.get("/metrics").raise_for_status().text
    assert 'ragent_jobs{kind="ingest",status="running"} 1' in stuck_metrics
    assert "ragent_jobs_expired_leases 1" in stuck_metrics


def test_upload_idempotency_key_deduplicates_and_rejects_mismatched_content(env):
    from sqlalchemy import func
    from ragent.models import Document

    headers = {**env.auth("alice"), "Idempotency-Key": "upload-req-001"}
    payload = b"Idempotent policy document body."

    first = env.client.post(
        "/v1/documents", headers=headers, files={"file": ("idem.txt", payload, "text/plain")},
    ).raise_for_status().json()
    second = env.client.post(
        "/v1/documents", headers=headers, files={"file": ("idem.txt", payload, "text/plain")},
    ).raise_for_status().json()
    assert second == first

    with env.db() as db:
        assert db.scalar(select(func.count()).select_from(Document)) == 1

    conflict = env.client.post(
        "/v1/documents", headers=headers, files={"file": ("idem.txt", b"Different content!", "text/plain")},
    )
    assert conflict.status_code == 409


def test_bounded_upload_rejects_oversized_and_download_streams_content(env, monkeypatch):
    env.services.settings.max_upload_bytes = 1024
    headers = env.auth("alice")
    oversized = env.client.post(
        "/v1/documents", headers=headers, files={"file": ("big.txt", b"x" * 2048, "text/plain")},
    )
    assert oversized.status_code == 413

    env.services.settings.max_upload_bytes = 20 * 1024 * 1024
    content = b"Streaming download content check. " * 200
    uploaded = env.client.post(
        "/v1/documents", headers=headers, files={"file": ("stream.txt", content, "text/plain")},
    ).raise_for_status().json()
    assert env.process()

    streamed = []
    real_stream = env.services.storage.stream

    def spy_stream(key, chunk_size=262_144):
        streamed.append(key)
        return real_stream(key, chunk_size=128)

    monkeypatch.setattr(env.services.storage, "stream", spy_stream)
    response = env.client.get(
        f"/v1/documents/{uploaded['id']}/versions/{uploaded['version_id']}/content", headers=headers,
    )
    assert response.status_code == 200
    assert response.content == content
    assert len(streamed) == 1


def test_gc_reconcile_prunes_stale_jobs_and_orphans_while_protecting_live_data(env):
    import os
    import time
    import httpx
    from ragent.bootstrap import demo_id
    from ragent.config import Settings
    from ragent.indexes import Chunk, SearchIndexes
    from ragent.ingestion.documents import chunks_cache_key
    from ragent.ingestion.gc import reconcile_and_prune

    # 1. Verify SearchIndexes.list_versions scrolls across pages.
    scroll_pages = [
        {"result": {"points": [{"payload": {"tenant_id": "t1", "version_id": "v1"}}], "next_page_offset": "p2"}},
        {"result": {"points": [{"payload": {"tenant_id": "t1", "version_id": "v2"}}], "next_page_offset": None}},
    ]
    indexes = SearchIndexes(Settings(), 2)
    with httpx.Client(
        base_url="http://qdrant",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, json=scroll_pages.pop(0))),
    ) as client:
        indexes.vectors = client
        assert indexes.list_versions() == {("t1", "v1"), ("t1", "v2")}

    # 2. Create one live document (must be preserved completely).
    live = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("live.txt", b"Active document kept by GC.", "text/plain")},
    ).raise_for_status().json()
    assert env.process()

    with env.db() as db:
        live_key = db.get(DocumentVersion, live["version_id"]).object_key

    # 3. Seed: one old terminal job (>30d), one stale orphan S3 file (>24h), one fresh orphan S3 file (<24h),
    #    and one orphan Qdrant chunk belonging to a vanished version.
    tenant_id = demo_id("tenant", "alpha")
    with env.db.begin() as db:
        db.add(Job(
            tenant_id=tenant_id, kind="ingest", target_id="old-version-id",
            status="succeeded", available_at=utcnow() - timedelta(days=45),
        ))

    stale_orphan = env.services.storage.path / f"{tenant_id}/orphan/old-file"
    stale_orphan.parent.mkdir(parents=True, exist_ok=True)
    stale_orphan.write_bytes(b"stale orphan")
    old_mtime = time.time() - 48 * 3600
    os.utime(stale_orphan, (old_mtime, old_mtime))

    fresh_orphan = env.services.storage.path / f"{tenant_id}/orphan/fresh-file"
    fresh_orphan.write_bytes(b"in-flight upload within grace period")

    orphan_chunk = Chunk("orphan-pt", tenant_id, "vanished-version", "stale vector", None)
    env.services.indexes.write([orphan_chunk], [[0.1] * 32])

    # 4. Dry-run reports counts without deleting anything.
    dry = reconcile_and_prune(env.services, dry_run=True, job_retention_days=30, orphan_grace_hours=24)
    assert (dry.pruned_jobs, dry.pruned_s3_objects, dry.pruned_qdrant_versions, dry.dry_run) == (1, 1, 1, True)
    assert stale_orphan.exists() and "orphan-pt" in env.services.indexes.by_vector

    # 5. Real run deletes only stale/orphaned records and preserves live & fresh data.
    applied = reconcile_and_prune(env.services, dry_run=False, job_retention_days=30, orphan_grace_hours=24)
    assert (applied.pruned_jobs, applied.pruned_s3_objects, applied.pruned_qdrant_versions, applied.dry_run) == (1, 1, 1, False)
    assert not stale_orphan.exists()
    assert fresh_orphan.exists()
    assert (env.services.storage.path / live_key).exists()
    assert (env.services.storage.path / chunks_cache_key(live_key)).exists()
    assert "orphan-pt" not in env.services.indexes.by_vector
    assert any(c.version_id == live["version_id"] for c in env.services.indexes.by_vector.values())
    with env.db() as db:
        remaining_jobs = list(db.scalars(select(Job)))
        assert all(j.target_id != "old-version-id" for j in remaining_jobs)
        assert any(j.target_id == live["version_id"] for j in remaining_jobs)
