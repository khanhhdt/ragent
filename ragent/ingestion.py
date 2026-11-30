from sqlalchemy import select

from ragent.jobs import enqueue
from ragent.models import Document, DocumentVersion, new_id


def save_document(db, services, member, filename, media_type, checksum, content, doc=None):
    if doc is None:
        doc = Document(tenant_id=member.tenant_id, owner_id=member.id, title=filename)
        db.add(doc)
        db.flush()
    version = db.scalar(select(DocumentVersion).where(
        DocumentVersion.document_id == doc.id, DocumentVersion.content_hash == checksum,
    ))
    if version:
        if version.status == "ready":
            doc.latest_version_id = doc.active_version_id = version.id
        elif version.status != "queued" or doc.latest_version_id != version.id:
            version.status = "queued"
            doc.latest_version_id = version.id
            enqueue(db, member.tenant_id, "ingest", version.id)
    else:
        version_id = new_id()
        object_key = f"{member.tenant_id}/{doc.id}/{version_id}"
        services.storage.put(object_key, content, media_type)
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
