import logging
from collections.abc import Iterable
from datetime import date

from sqlalchemy import event, select

from ragent.contracts import normalize_category, normalize_tags
from ragent.jobs import enqueue
from ragent.models import Document, DocumentTag, DocumentVersion, new_id

logger = logging.getLogger("ragent")


class IdempotencyConflict(ValueError):
    pass


def _register_s3_rollback_cleanup(db, storage, object_key: str):
    pending = db.info.setdefault("pending_s3_uploads", [])
    pending.append((storage, object_key))
    if db.info.get("pending_s3_cleanup_registered"):
        return
    db.info["pending_s3_cleanup_registered"] = True

    def _on_commit(session):
        session.info.get("pending_s3_uploads", []).clear()

    def _on_rollback(session):
        uploads = list(session.info.get("pending_s3_uploads", []))
        session.info.get("pending_s3_uploads", []).clear()
        for target_storage, key in uploads:
            try:
                target_storage.delete(key)
            except Exception as error:
                logger.warning("s3_rollback_cleanup_failed key=%s error=%s", key, type(error).__name__)

    event.listen(db, "after_commit", _on_commit)
    event.listen(db, "after_rollback", _on_rollback)


def set_document_metadata(
    db,
    doc: Document,
    *,
    category: str | None = None,
    tags: Iterable[str] | None = None,
    effective_date: date | None = None,
):
    doc.category = normalize_category(category)
    doc.effective_date = effective_date
    target_tags = set(normalize_tags(tags))
    current = {
        item.tag: item for item in db.scalars(select(DocumentTag).where(DocumentTag.document_id == doc.id))
    }
    for stale in current.keys() - target_tags:
        db.delete(current[stale])
    for tag in sorted(target_tags - current.keys()):
        db.add(DocumentTag(document_id=doc.id, tag=tag))


def save_document(
    db,
    services,
    member,
    filename,
    media_type,
    checksum,
    content,
    doc=None,
    *,
    idempotency_key: str | None = None,
    category: str | None = None,
    tags: Iterable[str] | None = None,
    effective_date: date | None = None,
):
    if doc is None and idempotency_key:
        existing = db.scalar(select(Document).where(
            Document.tenant_id == member.tenant_id,
            Document.owner_id == member.id,
            Document.idempotency_key == idempotency_key,
        ).with_for_update())
        if existing is not None:
            if existing.deleted:
                raise IdempotencyConflict("Idempotency-Key belongs to a deleted document")
            matched = db.scalar(select(DocumentVersion).where(
                DocumentVersion.document_id == existing.id, DocumentVersion.content_hash == checksum,
            ))
            if not matched:
                raise IdempotencyConflict("Idempotency-Key already used with different content")
            return existing, matched
    if doc is None:
        doc = Document(
            tenant_id=member.tenant_id,
            owner_id=member.id,
            title=filename,
            category=normalize_category(category),
            effective_date=effective_date,
            idempotency_key=idempotency_key,
        )
        db.add(doc)
        db.flush()
        for tag in normalize_tags(tags):
            db.add(DocumentTag(document_id=doc.id, tag=tag))
    version = db.scalar(select(DocumentVersion).where(
        DocumentVersion.document_id == doc.id, DocumentVersion.content_hash == checksum,
    ))
    if version:
        if version.status == "ready":
            doc.latest_version_id = doc.active_version_id = version.id
        elif version.status not in {"queued", "processing"} or doc.latest_version_id != version.id:
            version.status = "queued"
            doc.latest_version_id = version.id
            enqueue(db, member.tenant_id, "ingest", version.id)
    else:
        version_id = new_id()
        object_key = f"{member.tenant_id}/{doc.id}/{version_id}"
        services.storage.put(object_key, content, media_type)
        _register_s3_rollback_cleanup(db, services.storage, object_key)
        version = DocumentVersion(
            id=version_id, document_id=doc.id, filename=filename, content_hash=checksum,
            media_type=media_type, object_key=object_key, status="queued",
        )
        db.add(version)
        doc.latest_version_id = version.id
        enqueue(db, member.tenant_id, "ingest", version.id)
    return doc, version


def retire_document(db, doc):
    if not doc.deleted:
        doc.deleted = True
        doc.active_version_id = None
        enqueue(db, doc.tenant_id, "delete", doc.id)
