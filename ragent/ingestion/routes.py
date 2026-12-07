from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ragent.contracts import ACLRequest, DocumentAccepted, JobAccepted
from ragent.ingestion.documents import InvalidDocument, upload_metadata
from ragent.ingestion.persistence import retire_document, save_document
from ragent.jobs import enqueue
from ragent.models import Document, DocumentGrant, DocumentVersion, Job, Member, SourceDocument
from ragent.security import permitted_versions, readable_documents


def create_router(settings, services, DB, Actor, throttle) -> APIRouter:
    router = APIRouter()

    def visible_document(db: Session, member: Member, doc_id: UUID):
        doc = db.scalar(select(Document).where(Document.id == str(doc_id), *readable_documents(member)))
        if not doc:
            raise HTTPException(404, "Document not found")
        return doc

    def mutable_document(db: Session, member: Member, doc_id: UUID, *, include_deleted=False, allow_managed=False):
        statement = select(Document).where(Document.id == str(doc_id), Document.tenant_id == member.tenant_id)
        if not include_deleted:
            statement = statement.where(Document.deleted.is_(False))
        if member.role != "admin":
            statement = statement.where(Document.owner_id == member.id)
        doc = db.scalar(statement.with_for_update())
        if not doc:
            raise HTTPException(404, "Document not found")
        if not allow_managed and db.scalar(select(SourceDocument.document_id).where(
            SourceDocument.document_id == doc.id
        )):
            raise HTTPException(409, "Document is managed by its source connector")
        return doc

    def save_upload(db: Session, member: Member, upload: UploadFile, doc: Document | None):
        throttle(member, "upload", settings.upload_limit_per_minute)
        content = upload.file.read(settings.max_upload_bytes + 1)
        if len(content) > settings.max_upload_bytes:
            raise HTTPException(413, "Upload exceeds the configured size limit")
        try:
            filename, media_type, checksum = upload_metadata(
                upload.filename or "", content, settings.max_upload_bytes,
            )
        except InvalidDocument as error:
            raise HTTPException(422, str(error)) from None

        doc, version = save_document(db, services, member, filename, media_type, checksum, content, doc)
        db.commit()
        return DocumentAccepted(id=doc.id, version_id=version.id, status=version.status)

    @router.post("/v1/documents", status_code=202, response_model=DocumentAccepted)
    def upload_document(db: DB, member: Actor, file: Annotated[UploadFile, File()]):
        return save_upload(db, member, file, None)

    @router.post("/v1/documents/{doc_id}/versions", status_code=202, response_model=DocumentAccepted)
    def upload_version(doc_id: UUID, db: DB, member: Actor, file: Annotated[UploadFile, File()]):
        return save_upload(db, member, file, mutable_document(db, member, doc_id))

    def document_status(db: Session, doc: Document, member: Member):
        latest = db.get(DocumentVersion, doc.latest_version_id) if doc.latest_version_id else None
        can_manage = member.role == "admin" or member.id == doc.owner_id
        result = {
            "id": doc.id, "title": doc.title, "active_version_id": doc.active_version_id,
            "latest_version_id": doc.latest_version_id, "status": latest.status if latest else "queued",
            "can_manage": can_manage,
        }
        if can_manage:
            if latest and latest.status == "failed":
                result["error"] = db.scalar(select(Job.error).where(
                    Job.tenant_id == member.tenant_id, Job.kind == "ingest", Job.target_id == latest.id,
                    Job.status == "failed",
                ).order_by(Job.available_at.desc()).limit(1))
            grants = list(db.scalars(select(DocumentGrant).where(DocumentGrant.document_id == doc.id)))
            result["acl"] = {
                "members": [grant.grantee for grant in grants if grant.kind == "member"],
                "departments": [grant.grantee for grant in grants if grant.kind == "department"],
            }
        return result

    @router.get("/v1/documents")
    def list_documents(db: DB, member: Actor, offset: int = 0):
        documents = db.scalars(select(Document).where(*readable_documents(member)).order_by(
            Document.title, Document.id
        ).offset(max(0, offset)).limit(100))
        return [document_status(db, doc, member) for doc in documents]

    @router.get("/v1/documents/{doc_id}/status")
    def status_document(doc_id: UUID, db: DB, member: Actor):
        return document_status(db, visible_document(db, member, doc_id), member)

    @router.patch("/v1/documents/{doc_id}/acl")
    def update_acl(doc_id: UUID, payload: ACLRequest, db: DB, member: Actor):
        doc = mutable_document(db, member, doc_id)
        member_ids = {str(value) for value in payload.members}
        valid_members = set(db.scalars(select(Member.id).where(
            Member.tenant_id == member.tenant_id, Member.id.in_(member_ids), Member.active.is_(True),
        )))
        departments = set(payload.departments)
        valid_departments = set(db.scalars(select(Member.department).where(
            Member.tenant_id == member.tenant_id, Member.department.in_(departments),
        )))
        if member_ids != valid_members or departments != valid_departments:
            raise HTTPException(422, "ACL grants must belong to the same tenant")
        target = {(kind, value) for kind, values in (
            ("member", member_ids), ("department", departments),
        ) for value in values}
        current = {
            (grant.kind, grant.grantee): grant for grant in db.scalars(
                select(DocumentGrant).where(DocumentGrant.document_id == doc.id)
            )
        }
        for pair in current.keys() - target:
            db.delete(current[pair])
        for kind, grantee in target - current.keys():
            db.add(DocumentGrant(document_id=doc.id, kind=kind, grantee=grantee))
        db.commit()
        return document_status(db, doc, member)

    @router.get("/v1/documents/{doc_id}/versions/{version_id}/content")
    def source(doc_id: UUID, version_id: UUID, db: DB, member: Actor):
        doc = visible_document(db, member, doc_id)
        version = db.get(DocumentVersion, str(version_id))
        if not version or version.document_id != doc.id or version.status not in {"ready", "archived"}:
            raise HTTPException(404, "Version not found")
        content = services.storage.read(version.object_key)
        if not permitted_versions(db, member, [version.id]):
            raise HTTPException(404, "Version not found")
        filename = quote(version.filename, safe="")
        media_type = "application/octet-stream" if version.media_type == "text/html" else version.media_type
        return Response(content, media_type=media_type, headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
        })

    @router.delete("/v1/documents/{doc_id}", status_code=202, response_model=JobAccepted)
    def delete_document(doc_id: UUID, db: DB, member: Actor):
        doc = mutable_document(db, member, doc_id, include_deleted=True)
        retire_document(db, doc)
        db.commit()
        return JobAccepted(id=doc.id, status="deleted")

    @router.post("/v1/documents/{doc_id}/retry", status_code=202, response_model=JobAccepted)
    def retry_document(doc_id: UUID, db: DB, member: Actor):
        doc = mutable_document(db, member, doc_id, include_deleted=True, allow_managed=True)
        version = db.get(DocumentVersion, doc.latest_version_id) if doc.latest_version_id else None
        if doc.deleted:
            job = db.scalar(select(Job).where(
                Job.kind == "delete", Job.target_id == doc.id,
            ).order_by(Job.available_at.desc()).limit(1))
            if not job or job.status != "failed":
                raise HTTPException(409, "No failed deletion to retry")
            enqueue(db, member.tenant_id, "delete", doc.id)
        elif version and version.status == "failed":
            version.status = "queued"
            enqueue(db, member.tenant_id, "ingest", version.id)
        else:
            raise HTTPException(409, "No failed ingestion to retry")
        db.commit()
        return JobAccepted(id=doc.id, status="queued")

    return router
