from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import delete, desc, func, or_, select, update
from sqlalchemy.orm import Session

from ragent.agent.workflows import approver_roles, has_active_delegation, may_review
from ragent.contracts import SupportFeedbackRequest
from ragent.models import (
    AgentRun,
    Approval,
    ApprovalDelegation,
    Conversation,
    Document,
    DocumentBookmark,
    DocumentVersion,
    EvaluationRun,
    Job,
    Member,
    Message,
    SupportFeedback,
    UserNotification,
    utc_time,
    utcnow,
)
from ragent.notifications import WORKFLOW_LABELS, create_user_notification
from ragent.security import readable_documents


def _truncate(text: str | None, limit: int = 110) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _job_stage_label(kind: str, status: str, version_status: str | None = None) -> str:
    if status == "queued":
        return "Đang xếp hàng"
    if status == "running":
        if kind == "ingest":
            return "Đang trích xuất & lập chỉ mục" if version_status == "processing" else "Đang xử lý tài liệu"
        if kind == "delete":
            return "Đang dọn dẹp dữ liệu"
        if kind in {"workflow", "purchase"}:
            return "Đang chạy quy trình"
        if kind == "evaluate":
            return "Đang chạy đánh giá"
        return "Đang xử lý"
    if status == "succeeded":
        return "Hoàn tất"
    if status == "failed":
        return "Thất bại"
    return status


def _serialize_notification(row: UserNotification) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "title": row.title,
        "body": row.body,
        "link_path": row.link_path,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "read": row.read_at is not None,
        "read_at": utc_time(row.read_at) if row.read_at else None,
        "created_at": utc_time(row.created_at),
    }


def _collect_user_jobs(db: Session, member: Member, *, limit: int = 20) -> tuple[int, list[dict]]:
    now = utcnow()
    cutoff = now - timedelta(hours=24)

    stmt = (
        select(Job)
        .where(
            Job.tenant_id == member.tenant_id,
            or_(
                Job.status.in_(("queued", "running")),
                Job.updated_at >= cutoff,
                Job.available_at >= cutoff,
            ),
        )
        .order_by(desc(func.coalesce(Job.updated_at, Job.created_at, Job.available_at)), desc(Job.id))
        .limit(120)
    )
    raw_jobs = list(db.scalars(stmt))
    if not raw_jobs:
        return 0, []

    version_ids = [j.target_id for j in raw_jobs if j.kind == "ingest"]
    delete_doc_ids = [j.target_id for j in raw_jobs if j.kind == "delete"]
    run_ids = [j.target_id for j in raw_jobs if j.kind in {"workflow", "purchase"}]
    eval_ids = [j.target_id for j in raw_jobs if j.kind == "evaluate"]

    versions = {
        v.id: v for v in db.scalars(select(DocumentVersion).where(DocumentVersion.id.in_(version_ids)))
    } if version_ids else {}

    doc_ids = set(delete_doc_ids) | {v.document_id for v in versions.values()}
    docs = {
        d.id: d for d in db.scalars(
            select(Document).where(Document.tenant_id == member.tenant_id, Document.id.in_(doc_ids))
        )
    } if doc_ids else {}

    runs = {
        r.id: r for r in db.scalars(
            select(AgentRun).where(AgentRun.tenant_id == member.tenant_id, AgentRun.id.in_(run_ids))
        )
    } if run_ids else {}

    evals = {
        e.id: e for e in db.scalars(
            select(EvaluationRun).where(EvaluationRun.tenant_id == member.tenant_id, EvaluationRun.id.in_(eval_ids))
        )
    } if eval_ids else {}

    is_admin = member.role == "admin"
    items: list[dict] = []
    active_count = 0

    for job in raw_jobs:
        title = ""
        subtitle = ""
        link_path: str | None = None
        can_retry = False
        version_status: str | None = None

        if job.kind == "ingest":
            version = versions.get(job.target_id)
            doc = docs.get(version.document_id) if version else None
            if not doc:
                continue
            if not is_admin and doc.owner_id != member.id:
                continue
            version_status = version.status if version else None
            title = doc.title or (version.filename if version else "Tài liệu")
            subtitle = f"Lập chỉ mục · {version.filename}" if version else "Lập chỉ mục tài liệu"
            link_path = "/docs"
            can_retry = (
                job.status == "failed"
                and not doc.deleted
                and version is not None
                and doc.latest_version_id == version.id
            )
        elif job.kind == "delete":
            doc = docs.get(job.target_id)
            if not doc:
                continue
            if not is_admin and doc.owner_id != member.id:
                continue
            title = doc.title or "Tài liệu"
            subtitle = "Xóa & dọn chỉ mục"
            link_path = "/docs"
        elif job.kind in {"workflow", "purchase"}:
            run = runs.get(job.target_id)
            if not run:
                continue
            if not is_admin and run.requester_id != member.id:
                continue
            wf_label = WORKFLOW_LABELS.get(run.workflow_id, run.workflow_id)
            title = f"{wf_label}: {_truncate(run.request, 72)}"
            subtitle = "Quy trình tự động"
            link_path = f"/requests/{run.id}"
        elif job.kind == "evaluate":
            if member.role not in {"admin", "operator"}:
                continue
            ev = evals.get(job.target_id)
            title = f"Đánh giá bộ dữ liệu {ev.dataset}" if ev else "Đánh giá hệ thống"
            subtitle = "Kiểm chuẩn RAG"
            link_path = "/eval"
        else:
            continue

        if job.status in {"queued", "running"}:
            active_count += 1

        if len(items) < limit:
            ts = job.updated_at or job.created_at or job.available_at
            items.append({
                "id": job.id,
                "kind": job.kind,
                "target_id": job.target_id,
                "status": job.status,
                "stage": _job_stage_label(job.kind, job.status, version_status),
                "title": title,
                "subtitle": subtitle,
                "error": job.error,
                "attempts": job.attempts,
                "can_retry": can_retry,
                "link_path": link_path,
                "created_at": utc_time(job.created_at or job.available_at),
                "updated_at": utc_time(ts),
            })

    return active_count, items


def create_router(settings, services, DB, Actor) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/notifications")
    def list_notifications(db: DB, member: Actor, limit: int = 30, unread_only: bool = False):
        page_limit = min(100, max(1, limit))
        unread_count = (
            db.scalar(
                select(func.count())
                .select_from(UserNotification)
                .where(
                    UserNotification.tenant_id == member.tenant_id,
                    UserNotification.member_id == member.id,
                    UserNotification.read_at.is_(None),
                )
            )
            or 0
        )
        stmt = select(UserNotification).where(
            UserNotification.tenant_id == member.tenant_id,
            UserNotification.member_id == member.id,
        )
        if unread_only:
            stmt = stmt.where(UserNotification.read_at.is_(None))
        rows = list(
            db.scalars(
                stmt.order_by(UserNotification.created_at.desc(), UserNotification.id.desc()).limit(page_limit)
            )
        )
        return {
            "unread_count": int(unread_count),
            "items": [_serialize_notification(row) for row in rows],
        }

    @router.post("/v1/notifications/{notification_id}/read")
    def mark_notification_read(notification_id: UUID, db: DB, member: Actor):
        row = db.scalar(
            select(UserNotification).where(
                UserNotification.id == str(notification_id),
                UserNotification.tenant_id == member.tenant_id,
                UserNotification.member_id == member.id,
            )
        )
        if not row:
            raise HTTPException(404, "Notification not found")
        if row.read_at is None:
            row.read_at = utcnow()
            db.commit()
        return _serialize_notification(row)

    @router.post("/v1/notifications/read-all")
    def mark_all_notifications_read(db: DB, member: Actor):
        now = utcnow()
        result = db.execute(
            update(UserNotification)
            .where(
                UserNotification.tenant_id == member.tenant_id,
                UserNotification.member_id == member.id,
                UserNotification.read_at.is_(None),
            )
            .values(read_at=now)
        )
        db.commit()
        return {"marked": int(result.rowcount or 0)}

    @router.get("/v1/jobs")
    def list_jobs(db: DB, member: Actor, limit: int = 20):
        page_limit = min(50, max(1, limit))
        active_count, items = _collect_user_jobs(db, member, limit=page_limit)
        return {"active_count": active_count, "items": items}

    @router.post("/v1/jobs/{job_id}/retry")
    def retry_job(job_id: UUID, db: DB, member: Actor):
        job = db.scalar(
            select(Job)
            .where(Job.id == str(job_id), Job.tenant_id == member.tenant_id)
            .with_for_update()
        )
        if not job or job.kind != "ingest":
            raise HTTPException(404, "Job not found")
        version = db.get(DocumentVersion, job.target_id)
        doc = (
            db.scalar(
                select(Document).where(
                    Document.id == version.document_id,
                    Document.tenant_id == member.tenant_id,
                )
            )
            if version
            else None
        )
        if not doc or doc.deleted or not version:
            raise HTTPException(404, "Document not found")
        if member.role != "admin" and doc.owner_id != member.id:
            raise HTTPException(403, "Not permitted to retry this job")
        if job.status != "failed":
            raise HTTPException(409, "Only failed jobs can be retried")
        if doc.latest_version_id != version.id:
            raise HTTPException(409, "Document already has a newer version")

        now = utcnow()
        version.status = "queued"
        job.status = "queued"
        job.attempts = 0
        job.error = None
        job.locked_until = None
        job.available_at = now
        job.updated_at = now
        db.commit()
        return {
            "id": job.id,
            "status": job.status,
            "stage": _job_stage_label(job.kind, job.status, version.status),
        }

    @router.get("/v1/home/summary")
    def home_summary(db: DB, member: Actor):
        now = utcnow()
        can_approve = bool(
            settings.agent_enabled
            and (member.role in approver_roles(settings) or has_active_delegation(db, member))
        )

        # 1. Pending approvals reviewable by current user (direct + delegated)
        pending_approvals_items: list[dict] = []
        pending_approvals_count = 0
        if can_approve:
            pending_rows = list(
                db.execute(
                    select(Approval, AgentRun)
                    .join(AgentRun, AgentRun.id == Approval.run_id)
                    .where(
                        AgentRun.tenant_id == member.tenant_id,
                        AgentRun.status == "pending_approval",
                        Approval.decision.is_(None),
                    )
                    .order_by(Approval.expires_at.asc(), AgentRun.created_at.desc())
                    .limit(100)
                )
            )
            eligible: list[tuple[Approval, AgentRun]] = []
            for approval, run in pending_rows:
                if may_review(member, run, approval.required_role, db=db):
                    eligible.append((approval, run))
            pending_approvals_count = len(eligible)
            requester_ids = {run.requester_id for _, run in eligible[:5]}
            requester_names = (
                {
                    m.id: (m.display_name or m.subject)
                    for m in db.scalars(select(Member).where(Member.id.in_(requester_ids)))
                }
                if requester_ids
                else {}
            )
            for approval, run in eligible[:5]:
                pending_approvals_items.append({
                    "approval_id": approval.id,
                    "run_id": run.id,
                    "workflow_id": run.workflow_id,
                    "request": _truncate(run.request, 120),
                    "requester_name": requester_names.get(run.requester_id) or "Nhân viên",
                    "department": run.department,
                    "expires_at": utc_time(approval.expires_at),
                    "created_at": utc_time(run.created_at),
                })

        # 2. Current user's recent & active agent runs
        my_active_runs = 0
        my_recent_runs: list[dict] = []
        if settings.agent_enabled:
            my_active_runs = (
                db.scalar(
                    select(func.count())
                    .select_from(AgentRun)
                    .where(
                        AgentRun.tenant_id == member.tenant_id,
                        AgentRun.requester_id == member.id,
                        AgentRun.status.in_(("queued", "running", "pending_approval", "changes_requested")),
                    )
                )
                or 0
            )
            recent_runs = list(
                db.scalars(
                    select(AgentRun)
                    .where(
                        AgentRun.tenant_id == member.tenant_id,
                        AgentRun.requester_id == member.id,
                    )
                    .order_by(AgentRun.updated_at.desc(), AgentRun.created_at.desc())
                    .limit(5)
                )
            )
            my_recent_runs = [
                {
                    "id": r.id,
                    "workflow_id": r.workflow_id,
                    "status": r.status,
                    "request": _truncate(r.request, 120),
                    "created_at": utc_time(r.created_at),
                    "updated_at": utc_time(r.updated_at),
                }
                for r in recent_runs
            ]

        # 3. Recent readable documents
        total_documents = 0
        recent_documents: list[dict] = []
        if settings.rag_enabled:
            doc_filters = readable_documents(member)
            total_documents = (
                db.scalar(select(func.count()).select_from(Document).where(*doc_filters)) or 0
            )
            docs = list(
                db.scalars(
                    select(Document)
                    .where(*doc_filters)
                    .order_by(Document.updated_at.desc(), Document.created_at.desc())
                    .limit(5)
                )
            )
            latest_ids = [d.latest_version_id for d in docs if d.latest_version_id]
            version_status_map = (
                {
                    v.id: v.status
                    for v in db.scalars(select(DocumentVersion).where(DocumentVersion.id.in_(latest_ids)))
                }
                if latest_ids
                else {}
            )
            owner_ids = {d.owner_id for d in docs}
            owner_names = (
                {
                    m.id: (m.display_name or m.subject)
                    for m in db.scalars(select(Member).where(Member.id.in_(owner_ids)))
                }
                if owner_ids
                else {}
            )
            for doc in docs:
                status = (
                    version_status_map.get(doc.latest_version_id, "ready")
                    if doc.latest_version_id
                    else "queued"
                )
                recent_documents.append({
                    "id": doc.id,
                    "title": doc.title,
                    "category": doc.category,
                    "status": status,
                    "owner_name": owner_names.get(doc.owner_id) or "Nhân viên",
                    "updated_at": utc_time(doc.updated_at),
                })

        # 4. Recent conversations
        recent_conversations: list[dict] = []
        if settings.rag_enabled:
            convo_stats = (
                select(
                    Message.conversation_id.label("conversation_id"),
                    func.max(Message.created_at).label("last_at"),
                    func.count(Message.id).label("msg_count"),
                )
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(
                    Conversation.tenant_id == member.tenant_id,
                    Conversation.member_id == member.id,
                )
                .group_by(Message.conversation_id)
                .order_by(desc(func.max(Message.created_at)))
                .limit(5)
            )
            stat_rows = list(db.execute(convo_stats))
            convo_ids = [cid for cid, _, _ in stat_rows]
            convo_map = (
                {
                    c.id: c
                    for c in db.scalars(select(Conversation).where(Conversation.id.in_(convo_ids)))
                }
                if convo_ids
                else {}
            )
            for cid, last_at, msg_count in stat_rows:
                conv = convo_map.get(cid)
                first_msg = db.scalar(
                    select(Message)
                    .where(Message.conversation_id == cid)
                    .order_by(Message.created_at.asc(), Message.id.asc())
                    .limit(1)
                )
                custom_title = conv.title.strip() if conv and conv.title else None
                recent_conversations.append({
                    "id": cid,
                    "title": custom_title or _truncate(first_msg.question if first_msg else "Hội thoại", 95),
                    "pinned": bool(conv.pinned) if conv else False,
                    "message_count": int(msg_count or 0),
                    "updated_at": utc_time(last_at),
                })

        # 5. Active delegations (outgoing & incoming)
        active_delegations_out = 0
        active_delegations_in = 0
        delegation_items: list[dict] = []
        if settings.agent_enabled:
            del_rows = list(
                db.scalars(
                    select(ApprovalDelegation)
                    .where(
                        ApprovalDelegation.tenant_id == member.tenant_id,
                        ApprovalDelegation.active.is_(True),
                        ApprovalDelegation.expires_at > now,
                        or_(
                            ApprovalDelegation.delegator_id == member.id,
                            ApprovalDelegation.delegate_id == member.id,
                        ),
                    )
                    .order_by(ApprovalDelegation.expires_at.asc())
                    .limit(10)
                )
            )
            del_member_ids = {uid for row in del_rows for uid in (row.delegator_id, row.delegate_id)}
            del_names = (
                {
                    m.id: (m.display_name or m.subject)
                    for m in db.scalars(select(Member).where(Member.id.in_(del_member_ids)))
                }
                if del_member_ids
                else {}
            )
            for row in del_rows:
                direction = "outgoing" if row.delegator_id == member.id else "incoming"
                if direction == "outgoing":
                    active_delegations_out += 1
                else:
                    active_delegations_in += 1
                delegation_items.append({
                    "id": row.id,
                    "direction": direction,
                    "delegator_name": del_names.get(row.delegator_id) or "Quản lý",
                    "delegate_name": del_names.get(row.delegate_id) or "Nhân viên",
                    "workflow_id": row.workflow_id,
                    "starts_at": utc_time(row.starts_at),
                    "expires_at": utc_time(row.expires_at),
                })

        # 6. Unread notifications & active background jobs
        unread_notifications = (
            db.scalar(
                select(func.count())
                .select_from(UserNotification)
                .where(
                    UserNotification.tenant_id == member.tenant_id,
                    UserNotification.member_id == member.id,
                    UserNotification.read_at.is_(None),
                )
            )
            or 0
        )
        active_jobs, _ = _collect_user_jobs(db, member, limit=1)

        return {
            "counts": {
                "pending_approvals": pending_approvals_count,
                "my_active_runs": int(my_active_runs),
                "total_documents": int(total_documents),
                "active_jobs": active_jobs,
                "unread_notifications": int(unread_notifications),
                "active_delegations_out": active_delegations_out,
                "active_delegations_in": active_delegations_in,
            },
            "pending_approvals": pending_approvals_items,
            "my_recent_runs": my_recent_runs,
            "recent_documents": recent_documents,
            "recent_conversations": recent_conversations,
            "active_delegations": delegation_items,
        }

    @router.post("/v1/documents/{doc_id}/bookmark")
    def add_document_bookmark(doc_id: UUID, db: DB, member: Actor):
        doc = db.scalar(select(Document).where(Document.id == str(doc_id), *readable_documents(member)))
        if not doc:
            raise HTTPException(404, "Document not found")
        existing = db.scalar(
            select(DocumentBookmark).where(
                DocumentBookmark.member_id == member.id,
                DocumentBookmark.document_id == doc.id,
            )
        )
        if not existing:
            db.add(
                DocumentBookmark(
                    tenant_id=member.tenant_id,
                    member_id=member.id,
                    document_id=doc.id,
                )
            )
            db.commit()
        return {"document_id": doc.id, "bookmarked": True}

    @router.delete("/v1/documents/{doc_id}/bookmark")
    def remove_document_bookmark(doc_id: UUID, db: DB, member: Actor):
        db.execute(
            delete(DocumentBookmark).where(
                DocumentBookmark.tenant_id == member.tenant_id,
                DocumentBookmark.member_id == member.id,
                DocumentBookmark.document_id == str(doc_id),
            )
        )
        db.commit()
        return {"document_id": str(doc_id), "bookmarked": False}

    @router.post("/v1/support/feedback", status_code=201)
    def submit_support_feedback(
        payload: SupportFeedbackRequest,
        request: Request,
        db: DB,
        member: Actor,
    ):
        user_agent = (request.headers.get("user-agent") or "")[:300] or None
        row = SupportFeedback(
            tenant_id=member.tenant_id,
            member_id=member.id,
            kind=payload.kind,
            subject=payload.subject,
            description=payload.description,
            page_path=payload.page_path.strip()[:255] if payload.page_path and payload.page_path.strip() else None,
            user_agent=user_agent,
            status="open",
        )
        db.add(row)
        db.flush()

        # Notify tenant admins (excluding submitter)
        admin_ids = list(
            db.scalars(
                select(Member.id).where(
                    Member.tenant_id == member.tenant_id,
                    Member.active.is_(True),
                    Member.role == "admin",
                    Member.id != member.id,
                )
            )
        )
        kind_label = {"bug": "Báo lỗi", "suggestion": "Góp ý", "question": "Hỗ trợ"}.get(
            payload.kind, "Phản hồi"
        )
        sender_name = member.display_name or member.subject
        for admin_id in admin_ids:
            create_user_notification(
                db,
                tenant_id=member.tenant_id,
                member_id=admin_id,
                kind="support_feedback",
                title=f"[{kind_label}] {_truncate(payload.subject, 120)}",
                body=f"{sender_name}: {_truncate(payload.description, 160)}",
                link_path="/home",
                entity_type="support_feedback",
                entity_id=row.id,
            )

        db.commit()
        return {
            "id": row.id,
            "kind": row.kind,
            "subject": row.subject,
            "status": row.status,
            "created_at": utc_time(row.created_at),
        }

    @router.get("/v1/support/feedback")
    def list_support_feedback(db: DB, member: Actor, limit: int = 30):
        page_limit = min(100, max(1, limit))
        stmt = select(SupportFeedback).where(SupportFeedback.tenant_id == member.tenant_id)
        if member.role != "admin":
            stmt = stmt.where(SupportFeedback.member_id == member.id)
        rows = list(
            db.scalars(stmt.order_by(SupportFeedback.created_at.desc()).limit(page_limit))
        )
        return [
            {
                "id": r.id,
                "kind": r.kind,
                "subject": r.subject,
                "description": r.description,
                "page_path": r.page_path,
                "status": r.status,
                "created_at": utc_time(r.created_at),
            }
            for r in rows
        ]

    return router
