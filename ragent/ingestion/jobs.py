from sqlalchemy import select

from ragent.ingestion.documents import extract_chunks
from ragent.models import Document, DocumentVersion, Job
from ragent.observability import operation


def ingest(db, services, job: Job):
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
    # Parsing and OCR can take time. Lock only before publishing to Qdrant.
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
            version.status = "deleted"


def mark_ingest_failed(db, job: Job):
    version = db.get(DocumentVersion, job.target_id)
    if version and version.status not in {"ready", "deleted", "superseded"}:
        version.status = "failed"
