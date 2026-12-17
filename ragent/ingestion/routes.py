import json
from datetime import date
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, File, Form, Header, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from sqlalchemy import exists, func, literal, or_, select, union_all
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ragent.contracts import ACLRequest, DocumentAccepted, DocumentMetadataRequest, JobAccepted
from ragent.ingestion.documents import InvalidDocument, upload_metadata
from ragent.ingestion.persistence import (
    IdempotencyConflict,
    retire_document,
    save_document,
    set_document_metadata,
    unique_document_title,
)
from ragent.jobs import enqueue
from ragent.models import (
    Document,
    DocumentBookmark,
    DocumentGrant,
    DocumentTag,
    DocumentVersion,
    Job,
    Member,
    SourceDocument,
    utc_time,
)
from ragent.notifications import notify_document_shared
from ragent.security import permitted_versions, readable_documents


def _parse_upload_metadata(
    category: str | None,
    tags: str | None,
    effective_date: str | None,
) -> DocumentMetadataRequest:
    parsed_category = category.strip() if category and category.strip() else None
    parsed_tags: list[str] = []
    if tags and tags.strip():
        raw = tags.strip()
        if raw.startswith("["):
            try:
                loaded = json.loads(raw)
            except json.JSONDecodeError as error:
                raise HTTPException(422, "Invalid tags format") from error
            if not isinstance(loaded, list) or not all(isinstance(item, str) for item in loaded):
                raise HTTPException(422, "Invalid tags format")
            parsed_tags = [item.strip() for item in loaded if item.strip()]
        else:
            parsed_tags = [item.strip() for item in raw.split(",") if item.strip()]
    parsed_date: date | None = None
    if effective_date and effective_date.strip():
        try:
            parsed_date = date.fromisoformat(effective_date.strip())
        except ValueError as error:
            raise HTTPException(422, "Invalid effective_date format (expected YYYY-MM-DD)") from error
    try:
        return DocumentMetadataRequest(
            category=parsed_category,
            tags=parsed_tags,
            effective_date=parsed_date,
        )
    except ValidationError as error:
        raise HTTPException(422, "Invalid document metadata") from error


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

    def read_bounded_upload(upload: UploadFile, maximum: int, chunk_size: int = 262_144) -> bytes:
        buffer = bytearray()
        while chunk := upload.file.read(chunk_size):
            if len(buffer) + len(chunk) > maximum:
                raise HTTPException(413, "Upload exceeds the configured size limit")
            buffer.extend(chunk)
        return bytes(buffer)

    def save_upload(
        db: Session,
        member: Member,
        upload: UploadFile,
        doc: Document | None,
        *,
        idempotency_key: str | None = None,
        metadata: DocumentMetadataRequest | None = None,
    ):
        throttle(member, "upload", settings.upload_limit_per_minute)
        normalized_key = idempotency_key.strip() if idempotency_key else None
        if normalized_key == "":
            normalized_key = None
        if normalized_key and len(normalized_key) > 128:
            raise HTTPException(422, "Idempotency-Key exceeds maximum length")
        content = read_bounded_upload(upload, settings.max_upload_bytes)
        try:
            filename, media_type, checksum = upload_metadata(
                upload.filename or "", content, settings.max_upload_bytes,
            )
        except InvalidDocument as error:
            raise HTTPException(422, str(error)) from None

        try:
            doc, version = save_document(
                db, services, member, filename, media_type, checksum, content, doc,
                idempotency_key=normalized_key,
                category=metadata.category if metadata else None,
                tags=metadata.tags if metadata else None,
                effective_date=metadata.effective_date if metadata else None,
            )
            db.commit()
        except IdempotencyConflict as error:
            db.rollback()
            raise HTTPException(409, str(error)) from None
        except IntegrityError:
            db.rollback()
            if doc is None and normalized_key:
                existing = db.scalar(select(Document).where(
                    Document.tenant_id == member.tenant_id,
                    Document.owner_id == member.id,
                    Document.idempotency_key == normalized_key,
                ))
                if existing and not existing.deleted:
                    matched = db.scalar(select(DocumentVersion).where(
                        DocumentVersion.document_id == existing.id, DocumentVersion.content_hash == checksum,
                    ))
                    if matched:
                        return DocumentAccepted(id=existing.id, version_id=matched.id, status=matched.status)
                raise HTTPException(409, "Idempotency-Key already used with different content") from None
            raise
        return DocumentAccepted(id=doc.id, version_id=version.id, status=version.status)

    @router.post("/v1/documents", status_code=202, response_model=DocumentAccepted)
    def upload_document(
        db: DB,
        member: Actor,
        file: Annotated[UploadFile, File()],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
        category: Annotated[str | None, Form()] = None,
        tags: Annotated[str | None, Form()] = None,
        effective_date: Annotated[str | None, Form()] = None,
    ):
        parsed_metadata = _parse_upload_metadata(category, tags, effective_date)
        return save_upload(
            db, member, file, None, idempotency_key=idempotency_key, metadata=parsed_metadata,
        )

    @router.post("/v1/documents/{doc_id}/versions", status_code=202, response_model=DocumentAccepted)
    def upload_version(doc_id: UUID, db: DB, member: Actor, file: Annotated[UploadFile, File()]):
        return save_upload(db, member, file, mutable_document(db, member, doc_id))

    def document_statuses(db: Session, docs: list[Document], member: Member):
        if not docs:
            return []
        doc_ids = [doc.id for doc in docs]
        version_ids = list({
            vid for doc in docs for vid in (doc.latest_version_id, doc.active_version_id) if vid
        })
        versions = {
            version.id: version
            for version in db.scalars(select(DocumentVersion).where(DocumentVersion.id.in_(version_ids)))
        } if version_ids else {}

        tags_by_doc: dict[str, list[str]] = {doc_id: [] for doc_id in doc_ids}
        sources_by_doc: dict[str, str] = {}
        meta_query = union_all(
            select(
                literal("tag").label("kind"),
                DocumentTag.document_id.label("document_id"),
                DocumentTag.tag.label("value"),
            ).where(DocumentTag.document_id.in_(doc_ids)),
            select(
                literal("source").label("kind"),
                SourceDocument.document_id.label("document_id"),
                SourceDocument.source_id.label("value"),
            ).where(SourceDocument.tenant_id == member.tenant_id, SourceDocument.document_id.in_(doc_ids)),
        )
        for kind, doc_id, value in db.execute(meta_query):
            if kind == "tag":
                tags_by_doc[doc_id].append(value)
            else:
                sources_by_doc[doc_id] = value

        manageable_ids = [doc.id for doc in docs if member.role == "admin" or member.id == doc.owner_id]
        grants_by_doc: dict[str, list[DocumentGrant]] = {doc_id: [] for doc_id in manageable_ids}
        if manageable_ids:
            for grant in db.scalars(select(DocumentGrant).where(DocumentGrant.document_id.in_(manageable_ids))):
                grants_by_doc[grant.document_id].append(grant)

        failed_version_ids = [
            doc.latest_version_id
            for doc in docs
            if (member.role == "admin" or member.id == doc.owner_id)
            and doc.latest_version_id
            and (version := versions.get(doc.latest_version_id)) is not None
            and version.status == "failed"
        ]
        errors_by_version: dict[str, str | None] = {}
        if failed_version_ids:
            rows = db.execute(
                select(Job.target_id, Job.error)
                .where(
                    Job.tenant_id == member.tenant_id,
                    Job.kind == "ingest",
                    Job.target_id.in_(failed_version_ids),
                    Job.status == "failed",
                )
                .order_by(Job.available_at.desc())
            )
            for target_id, error in rows:
                errors_by_version.setdefault(target_id, error)

        bookmarked_ids = set(
            db.scalars(
                select(DocumentBookmark.document_id).where(
                    DocumentBookmark.tenant_id == member.tenant_id,
                    DocumentBookmark.member_id == member.id,
                    DocumentBookmark.document_id.in_([doc.id for doc in docs]),
                )
            )
        ) if docs else set()

        results = []
        for doc in docs:
            latest = versions.get(doc.latest_version_id) if doc.latest_version_id else None
            active = versions.get(doc.active_version_id) if doc.active_version_id else None
            display_version = active or latest
            can_manage = member.role == "admin" or member.id == doc.owner_id
            item = {
                "id": doc.id, "owner_id": doc.owner_id, "title": doc.title,
                "active_version_id": doc.active_version_id,
                "latest_version_id": doc.latest_version_id, "status": latest.status if latest else "queued",
                "can_manage": can_manage,
                "bookmarked": doc.id in bookmarked_ids,
                "media_type": display_version.media_type if display_version else None,
                "source_id": sources_by_doc.get(doc.id),
                "category": doc.category,
                "tags": sorted(tags_by_doc.get(doc.id, ())),
                "effective_date": doc.effective_date.isoformat() if doc.effective_date else None,
                "created_at": utc_time(doc.created_at).isoformat() if doc.created_at else None,
                "updated_at": utc_time(doc.updated_at).isoformat() if doc.updated_at else None,
            }
            if can_manage:
                if latest and latest.status == "failed":
                    item["error"] = errors_by_version.get(latest.id)
                grants = grants_by_doc.get(doc.id, [])
                item["acl"] = {
                    "members": [grant.grantee for grant in grants if grant.kind == "member"],
                    "departments": [grant.grantee for grant in grants if grant.kind == "department"],
                }
            results.append(item)
        return results

    def document_status(db: Session, doc: Document, member: Member):
        return document_statuses(db, [doc], member)[0]

    @router.get("/v1/documents/facets")
    def document_facets(db: DB, member: Actor):
        readable = (
            select(Document.id, Document.active_version_id, Document.category)
            .where(*readable_documents(member), Document.active_version_id.is_not(None))
            .subquery()
        )
        categories = sorted(db.scalars(
            select(readable.c.category).where(readable.c.category.is_not(None)).distinct()
        ))
        tags = sorted(db.scalars(
            select(DocumentTag.tag)
            .join(readable, readable.c.id == DocumentTag.document_id)
            .distinct()
        ))
        departments = sorted(db.scalars(
            select(DocumentGrant.grantee)
            .join(readable, readable.c.id == DocumentGrant.document_id)
            .where(DocumentGrant.kind == "department")
            .distinct()
        ))
        source_ids = sorted(db.scalars(
            select(SourceDocument.source_id)
            .join(readable, readable.c.id == SourceDocument.document_id)
            .where(SourceDocument.tenant_id == member.tenant_id)
            .distinct()
        ))
        media_types = sorted(db.scalars(
            select(DocumentVersion.media_type)
            .join(readable, readable.c.active_version_id == DocumentVersion.id)
            .distinct()
        ))
        return {
            "categories": categories,
            "tags": tags,
            "departments": departments,
            "source_ids": source_ids,
            "media_types": media_types,
        }

    @router.get("/v1/documents/summary")
    def document_summary(db: DB, member: Actor):
        criteria = readable_documents(member)
        rows = db.execute(
            select(
                Document.active_version_id.is_not(None),
                DocumentVersion.status,
                func.count(Document.id),
            )
            .select_from(Document)
            .outerjoin(DocumentVersion, Document.latest_version_id == DocumentVersion.id)
            .where(*criteria)
            .group_by(Document.active_version_id.is_not(None), DocumentVersion.status)
        )
        counts = {"total": 0, "ready": 0, "processing": 0, "queued": 0, "failed": 0, "bookmarked": 0}
        for has_active, latest_status, amount in rows:
            counts["total"] += amount
            if has_active:
                counts["ready"] += amount
            bucket = latest_status or "queued"
            if bucket in {"processing", "queued", "failed"}:
                counts[bucket] += amount
        counts["bookmarked"] = int(
            db.scalar(
                select(func.count(Document.id))
                .join(
                    DocumentBookmark,
                    (DocumentBookmark.document_id == Document.id)
                    & (DocumentBookmark.member_id == member.id)
                    & (DocumentBookmark.tenant_id == member.tenant_id),
                )
                .where(*criteria)
            )
            or 0
        )
        return counts

    @router.get("/v1/documents")
    def list_documents(
        db: DB,
        member: Actor,
        response: Response,
        offset: int = 0,
        limit: int = 100,
        q: str | None = None,
        status: str | None = None,
        bookmarked: bool = False,
    ):
        page_offset = max(0, offset)
        page_limit = min(200, max(1, limit))
        criteria = list(readable_documents(member))
        if bookmarked:
            criteria.append(
                exists().where(
                    DocumentBookmark.document_id == Document.id,
                    DocumentBookmark.member_id == member.id,
                    DocumentBookmark.tenant_id == member.tenant_id,
                )
            )
        search = q.strip().casefold() if q and q.strip() else None
        if search:
            escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            criteria.append(or_(
                func.lower(Document.title).like(pattern, escape="\\"),
                func.lower(Document.category).like(pattern, escape="\\"),
                exists().where(
                    DocumentTag.document_id == Document.id,
                    func.lower(DocumentTag.tag).like(pattern, escape="\\"),
                ),
                exists().where(
                    SourceDocument.document_id == Document.id,
                    SourceDocument.tenant_id == member.tenant_id,
                    func.lower(SourceDocument.source_id).like(pattern, escape="\\"),
                ),
            ))

        status_filter = status.strip().lower() if status and status.strip() else None
        if status_filter and status_filter != "all":
            if status_filter == "ready":
                criteria.append(Document.active_version_id.is_not(None))
            elif status_filter == "queued":
                criteria.append(or_(
                    Document.latest_version_id.is_(None),
                    exists().where(
                        DocumentVersion.id == Document.latest_version_id,
                        DocumentVersion.status == "queued",
                    ),
                ))
            else:
                criteria.append(exists().where(
                    DocumentVersion.id == Document.latest_version_id,
                    DocumentVersion.status == status_filter,
                ))

        total = db.scalar(select(func.count()).select_from(Document).where(*criteria)) or 0
        documents = list(db.scalars(select(Document).where(*criteria).order_by(
            Document.updated_at.desc(), Document.created_at.desc(), Document.id.desc()
        ).offset(page_offset).limit(page_limit)))
        response.headers["X-Total-Count"] = str(total)
        if page_offset + len(documents) < total:
            response.headers["X-Next-Offset"] = str(page_offset + len(documents))
        return document_statuses(db, documents, member)

    @router.get("/v1/documents/{doc_id}/status")
    def status_document(doc_id: UUID, db: DB, member: Actor):
        return document_status(db, visible_document(db, member, doc_id), member)

    @router.get("/v1/documents/{doc_id}/versions")
    def list_versions(doc_id: UUID, db: DB, member: Actor):
        doc = visible_document(db, member, doc_id)
        rows = list(db.scalars(
            select(DocumentVersion).where(
                DocumentVersion.document_id == doc.id,
                DocumentVersion.status != "deleted",
            )
        ))
        order_rank = {"ready": 0, "processing": 1, "queued": 2, "archived": 3, "superseded": 4, "failed": 5}
        rows.sort(
            key=lambda v: (
                0 if v.id == doc.active_version_id else 1,
                0 if v.id == doc.latest_version_id else 1,
                order_rank.get(v.status, 9),
                v.id,
            )
        )
        return [
            {
                "id": v.id,
                "filename": v.filename,
                "media_type": v.media_type,
                "status": v.status,
                "is_active": v.id == doc.active_version_id,
                "is_latest": v.id == doc.latest_version_id,
                "content_hash": v.content_hash[:12],
                "url": f"/v1/documents/{doc.id}/versions/{v.id}/content" if v.status in {"ready", "archived"} else None,
            }
            for v in rows
        ]

    @router.patch("/v1/documents/{doc_id}/metadata")
    def update_metadata(doc_id: UUID, payload: DocumentMetadataRequest, db: DB, member: Actor):
        doc = mutable_document(db, member, doc_id)
        if payload.title is not None and payload.title != doc.title:
            doc.title = unique_document_title(db, member.tenant_id, payload.title, exclude_doc_id=doc.id)
        set_document_metadata(
            db, doc, category=payload.category, tags=payload.tags, effective_date=payload.effective_date,
        )
        db.commit()
        return document_status(db, doc, member)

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
        effective_members = member_ids - {doc.owner_id}
        target = {(kind, value) for kind, values in (
            ("member", effective_members), ("department", departments),
        ) for value in values}
        current = {
            (grant.kind, grant.grantee): grant for grant in db.scalars(
                select(DocumentGrant).where(DocumentGrant.document_id == doc.id)
            )
        }
        for pair in current.keys() - target:
            db.delete(current[pair])
        added_pairs = target - current.keys()
        for kind, grantee in added_pairs:
            db.add(DocumentGrant(document_id=doc.id, kind=kind, grantee=grantee))
        added_members = {grantee for kind, grantee in added_pairs if kind == "member"}
        added_depts = {grantee for kind, grantee in added_pairs if kind == "department"}
        if added_members or added_depts:
            notify_document_shared(
                db,
                doc,
                member.id,
                member.display_name or member.subject,
                added_member_ids=added_members,
                added_departments=added_depts,
            )
        db.commit()
        return document_status(db, doc, member)

    @router.get("/v1/documents/{doc_id}/versions/{version_id}/content")
    def source(doc_id: UUID, version_id: UUID, db: DB, member: Actor):
        doc = visible_document(db, member, doc_id)
        version = db.get(DocumentVersion, str(version_id))
        if not version or version.document_id != doc.id or version.status not in {"ready", "archived"}:
            raise HTTPException(404, "Version not found")
        if not permitted_versions(db, member, [version.id]):
            raise HTTPException(404, "Version not found")
        filename = quote(version.filename, safe="")
        media_type = "application/octet-stream" if version.media_type == "text/html" else version.media_type
        return StreamingResponse(services.storage.stream(version.object_key), media_type=media_type, headers={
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
