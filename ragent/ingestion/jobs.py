import logging

from sqlalchemy import select

from ragent.ingestion.documents import chunks_cache_key, extract_chunks, load_or_extract_chunks
from ragent.models import Document, DocumentVersion, Job, utcnow
from ragent.notifications import notify_document_status
from ragent.observability import operation

logger = logging.getLogger("ragent")


def _cleanup_index_best_effort(services, tenant_id: str, version_id: str):
    try:
        services.indexes.delete(tenant_id, [version_id])
    except Exception as error:
        logger.warning(
            "index_cleanup_failed tenant_id=%s version_id=%s error=%s",
            tenant_id, version_id, type(error).__name__,
        )


def ingest_detached(services, job_id: str, tenant_id: str, target_id: str, attempts: int):
    # Step 1: Short transaction to read metadata and verify version is still eligible.
    with services.sessions.begin() as db:
        version = db.get(DocumentVersion, target_id)
        job = db.get(Job, job_id)
        if not version:
            if job:
                job.status = "succeeded"
                job.locked_until = None
            return
        scope = select(Document).where(Document.id == version.document_id, Document.tenant_id == tenant_id)
        doc = db.scalar(scope)
        if not doc or doc.deleted or version.status == "ready":
            if job:
                job.status = "succeeded"
                job.locked_until = None
            return
        if version.id != doc.latest_version_id:
            version.status = "superseded"
            if job:
                job.status = "succeeded"
                job.locked_until = None
            return
        doc_id = doc.id
        object_key = version.object_key
        filename = version.filename

    # Step 2: Heavy I/O and CPU work (read S3, Docling parse/OCR, chunk) outside any DB transaction.
    with operation("parse_document"):
        chunks = load_or_extract_chunks(
            services.storage, object_key, filename, tenant_id, target_id,
            services.settings, use_cache=True, extractor=extract_chunks,
        )

    # Step 3: Short check before expensive embedding & Qdrant indexing.
    with services.sessions.begin() as db:
        doc = db.scalar(select(Document).where(Document.id == doc_id, Document.tenant_id == tenant_id))
        version = db.get(DocumentVersion, target_id)
        job = db.get(Job, job_id)
        if not doc or doc.deleted:
            if job:
                job.status = "succeeded"
                job.locked_until = None
            return
        if target_id != doc.latest_version_id:
            if version:
                version.status = "superseded"
            if job:
                job.status = "succeeded"
                job.locked_until = None
            return

    # Step 4: Clean up any partial points from prior failed attempts, then embed & index outside DB tx.
    if attempts > 1:
        _cleanup_index_best_effort(services, tenant_id, target_id)
    batch_size = services.settings.index_write_batch_size
    try:
        for offset in range(0, len(chunks), batch_size):
            batch = chunks[offset:offset + batch_size]
            is_last = offset + batch_size >= len(chunks)
            with operation("embed_document"):
                vectors = services.embedder.passages([chunk.text for chunk in batch])
            with operation("index_document"):
                services.indexes.write(batch, vectors, wait=is_last)
    except Exception:
        _cleanup_index_best_effort(services, tenant_id, target_id)
        raise

    # Step 5: Short locked transaction to atomically publish active_version_id and complete job.
    cleanup_written = False
    superseded_active_id = None
    with services.sessions.begin() as db:
        job = db.scalar(select(Job).where(Job.id == job_id).with_for_update())
        if not job or job.status != "running" or job.attempts != attempts:
            logger.warning(
                "ingest_fence_lost job_id=%s target_id=%s expected_attempt=%s actual_status=%s actual_attempt=%s",
                job_id, target_id, attempts, getattr(job, "status", None), getattr(job, "attempts", None),
            )
            return
        doc = db.scalar(
            select(Document)
            .where(Document.id == doc_id, Document.tenant_id == tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        version = db.get(DocumentVersion, target_id)
        if not doc or doc.deleted:
            cleanup_written = True
        elif target_id != doc.latest_version_id:
            if version:
                version.status = "superseded"
            cleanup_written = True
        else:
            previous_active_id = doc.active_version_id
            if previous_active_id and previous_active_id != target_id:
                previous = db.get(DocumentVersion, previous_active_id)
                if previous and previous.status == "ready":
                    previous.status = "archived"
                superseded_active_id = previous_active_id
            if version:
                version.status = "ready"
            doc.active_version_id = target_id
            notify_document_status(db, doc, ready=True)
        job.status = "succeeded"
        job.locked_until = None
        job.error = None
        job.updated_at = utcnow()

    if cleanup_written:
        _cleanup_index_best_effort(services, tenant_id, target_id)
    if superseded_active_id:
        _cleanup_index_best_effort(services, tenant_id, superseded_active_id)


def ingest(db, services, job: Job):
    """Backward-compatible wrapper when called directly inside an existing session."""
    version = db.get(DocumentVersion, job.target_id)
    if not version:
        return
    scope = select(Document).where(Document.id == version.document_id, Document.tenant_id == job.tenant_id)
    doc = db.scalar(scope)
    if not doc or doc.deleted or version.status == "ready":
        return
    with operation("parse_document"):
        with operation("read_document"):
            content = services.storage.read(version.object_key)
        chunks = extract_chunks(content, version.filename, job.tenant_id, version.id, services.settings)
    doc = db.scalar(scope.with_for_update().execution_options(populate_existing=True))
    if not doc or doc.deleted:
        return
    if version.id != doc.latest_version_id:
        version.status = "superseded"
        return
    for offset in range(0, len(chunks), 64):
        batch = chunks[offset:offset + 64]
        with operation("embed_document"):
            vectors = services.embedder.passages([chunk.text for chunk in batch])
        with operation("index_document"):
            services.indexes.write(batch, vectors)
    version.status = "ready"
    doc.active_version_id = version.id
    notify_document_status(db, doc, ready=True)


def delete_document(db, services, job: Job):
    doc = db.scalar(select(Document).where(
        Document.id == job.target_id, Document.tenant_id == job.tenant_id,
    ).with_for_update())
    if not doc or not doc.deleted:
        return
    versions = list(db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == doc.id)))
    for offset in range(0, len(versions), 500):
        batch = versions[offset:offset + 500]
        services.indexes.delete(doc.tenant_id, [version.id for version in batch])
        for version in batch:
            services.storage.delete(version.object_key)
            try:
                services.storage.delete(chunks_cache_key(version.object_key))
            except Exception:
                pass
            version.status = "deleted"


def mark_ingest_failed(db, job: Job):
    version = db.get(DocumentVersion, job.target_id)
    if version and version.status not in {"ready", "deleted", "superseded"}:
        version.status = "failed"
        doc = db.get(Document, version.document_id)
        if doc and not doc.deleted:
            notify_document_status(db, doc, ready=False, error=job.error)
