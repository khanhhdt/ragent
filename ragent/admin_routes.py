import csv
from datetime import date, datetime, timedelta, timezone
from io import StringIO
import json
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import desc, func, or_, select, text

from ragent.contracts import SupportFeedbackStatusUpdateRequest, WorkspaceSettingsUpdateRequest
from ragent.models import (
    AgentRun,
    AuditEvent,
    Conversation,
    Document,
    DocumentVersion,
    Job,
    Member,
    Message,
    MessageFeedback,
    SupportFeedback,
    Tenant,
    utc_time,
    utcnow,
)


def _require_admin_or_operator(member: Member):
    if member.role not in {"admin", "operator"}:
        raise HTTPException(403, "Yêu cầu quyền quản trị viên hoặc vận hành.")


def _require_admin(member: Member):
    if member.role != "admin":
        raise HTTPException(403, "Chỉ quản trị viên mới có quyền thực hiện thao tác này.")


def _parse_iso_date(raw: str | None, *, end_of_day: bool = False) -> datetime | None:
    if not raw or not raw.strip():
        return None
    try:
        parsed = date.fromisoformat(raw.strip())
    except ValueError:
        raise HTTPException(422, f"Định dạng ngày không hợp lệ (YYYY-MM-DD): {raw}") from None
    dt = datetime(parsed.year, parsed.month, parsed.day, tzinfo=timezone.utc)
    if end_of_day:
        dt = dt + timedelta(days=1) - timedelta(microseconds=1)
    return dt


def create_router(settings, services, DB, Actor) -> APIRouter:
    router = APIRouter()

    def _query_audit_rows(
        db,
        member: Member,
        *,
        q: str | None,
        workflow_id: str | None,
        action: str | None,
        actor_id: str | None,
        from_date: str | None,
        to_date: str | None,
        offset: int,
        limit: int,
    ):
        criteria = [AuditEvent.tenant_id == member.tenant_id]
        if workflow_id and workflow_id.strip():
            criteria.append(AgentRun.workflow_id == workflow_id.strip())
        if action and action.strip():
            criteria.append(AuditEvent.action == action.strip())
        if actor_id and actor_id.strip():
            criteria.append(AuditEvent.actor_id == actor_id.strip())
        start_dt = _parse_iso_date(from_date, end_of_day=False)
        end_dt = _parse_iso_date(to_date, end_of_day=True)
        if start_dt:
            criteria.append(AuditEvent.created_at >= start_dt)
        if end_dt:
            criteria.append(AuditEvent.created_at <= end_dt)
        if q and q.strip():
            needle = q.strip().casefold()
            escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            matched_actors = list(
                db.scalars(
                    select(Member.id).where(
                        Member.tenant_id == member.tenant_id,
                        or_(
                            func.lower(func.coalesce(Member.display_name, "")).like(pattern, escape="\\"),
                            func.lower(Member.subject).like(pattern, escape="\\"),
                        ),
                    )
                )
            )
            search_clauses = [
                func.lower(AuditEvent.action).like(pattern, escape="\\"),
                func.lower(AgentRun.request).like(pattern, escape="\\"),
                func.lower(AgentRun.workflow_id).like(pattern, escape="\\"),
                func.lower(AuditEvent.run_id).like(pattern, escape="\\"),
            ]
            if matched_actors:
                search_clauses.append(AuditEvent.actor_id.in_(matched_actors))
            criteria.append(or_(*search_clauses))

        total = (
            db.scalar(
                select(func.count(AuditEvent.id))
                .join(AgentRun, AgentRun.id == AuditEvent.run_id)
                .where(*criteria)
            )
            or 0
        )

        rows = list(
            db.execute(
                select(AuditEvent, AgentRun)
                .join(AgentRun, AgentRun.id == AuditEvent.run_id)
                .where(*criteria)
                .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
                .offset(max(0, offset))
                .limit(limit)
            )
        )
        actor_ids = {event.actor_id for event, _ in rows if event.actor_id}
        names = (
            {
                m.id: (m.display_name or m.subject)
                for m in db.scalars(select(Member).where(Member.id.in_(actor_ids)))
            }
            if actor_ids
            else {}
        )
        items = [
            {
                "id": event.id,
                "run_id": event.run_id,
                "workflow_id": run.workflow_id,
                "request_snippet": " ".join((run.request or "").split())[:140],
                "department": run.department,
                "action": event.action,
                "actor_id": event.actor_id,
                "actor_name": names.get(event.actor_id) if event.actor_id else "Hệ thống",
                "details": event.details,
                "created_at": utc_time(event.created_at).isoformat(),
            }
            for event, run in rows
        ]
        return int(total), items

    @router.get("/v1/admin/audit")
    def list_audit_events(
        db: DB,
        member: Actor,
        q: str | None = None,
        workflow_id: str | None = None,
        action: str | None = None,
        actor_id: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ):
        _require_admin_or_operator(member)
        page_limit = min(200, max(1, limit))
        total, items = _query_audit_rows(
            db,
            member,
            q=q,
            workflow_id=workflow_id,
            action=action,
            actor_id=actor_id,
            from_date=from_date,
            to_date=to_date,
            offset=offset,
            limit=page_limit,
        )
        distinct_actions = sorted(
            db.scalars(
                select(AuditEvent.action)
                .where(AuditEvent.tenant_id == member.tenant_id)
                .distinct()
            )
        )
        return {
            "total": total,
            "actions": distinct_actions,
            "items": items,
        }

    @router.get("/v1/admin/audit/export")
    def export_audit_csv(
        db: DB,
        member: Actor,
        q: str | None = None,
        workflow_id: str | None = None,
        action: str | None = None,
        actor_id: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        limit: int = 2000,
    ):
        _require_admin_or_operator(member)
        page_limit = min(5000, max(1, limit))
        _, items = _query_audit_rows(
            db,
            member,
            q=q,
            workflow_id=workflow_id,
            action=action,
            actor_id=actor_id,
            from_date=from_date,
            to_date=to_date,
            offset=0,
            limit=page_limit,
        )
        buf = StringIO()
        # UTF-8 BOM so Microsoft Excel renders Vietnamese diacritics properly
        buf.write("\ufeff")
        writer = csv.writer(buf)
        writer.writerow([
            "Thời gian (UTC)",
            "Người thực hiện",
            "Hành động",
            "Quy trình",
            "Phòng ban",
            "Mã yêu cầu",
            "Tóm tắt yêu cầu",
            "Chi tiết JSON",
        ])
        for row in items:
            writer.writerow([
                row["created_at"],
                row["actor_name"],
                row["action"],
                row["workflow_id"],
                row["department"],
                row["run_id"],
                row["request_snippet"],
                json.dumps(row["details"], ensure_ascii=False) if row["details"] else "",
            ])
        return Response(
            content=buf.getvalue().encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="ragent-audit-log.csv"',
            },
        )

    @router.get("/v1/admin/analytics")
    def admin_analytics(db: DB, member: Actor):
        _require_admin_or_operator(member)
        now = utcnow()
        last_7d = now - timedelta(days=7)
        last_30d = now - timedelta(days=30)
        tid = member.tenant_id

        # 1. Members
        total_members = db.scalar(select(func.count(Member.id)).where(Member.tenant_id == tid)) or 0
        active_members = (
            db.scalar(
                select(func.count(Member.id)).where(Member.tenant_id == tid, Member.active.is_(True))
            )
            or 0
        )

        # 2. Conversations & Messages
        total_conversations = (
            db.scalar(select(func.count(Conversation.id)).where(Conversation.tenant_id == tid)) or 0
        )
        messages_7d = (
            db.scalar(
                select(func.count(Message.id))
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(Conversation.tenant_id == tid, Message.created_at >= last_7d)
            )
            or 0
        )
        messages_30d = (
            db.scalar(
                select(func.count(Message.id))
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(Conversation.tenant_id == tid, Message.created_at >= last_30d)
            )
            or 0
        )

        # 3. Feedback satisfaction
        fb_rows = db.execute(
            select(MessageFeedback.rating, func.count(MessageFeedback.id))
            .where(MessageFeedback.tenant_id == tid)
            .group_by(MessageFeedback.rating)
        )
        fb_counts = {rating: int(cnt) for rating, cnt in fb_rows}
        fb_up = fb_counts.get("up", 0)
        fb_down = fb_counts.get("down", 0)
        fb_total = fb_up + fb_down
        satisfaction_pct = round((fb_up / fb_total) * 100, 1) if fb_total > 0 else None

        # 4. Documents
        total_docs = (
            db.scalar(
                select(func.count(Document.id)).where(
                    Document.tenant_id == tid, Document.deleted.is_(False)
                )
            )
            or 0
        )
        ready_docs = (
            db.scalar(
                select(func.count(Document.id)).where(
                    Document.tenant_id == tid,
                    Document.deleted.is_(False),
                    Document.active_version_id.is_not(None),
                )
            )
            or 0
        )
        failed_docs = (
            db.scalar(
                select(func.count(Document.id))
                .join(DocumentVersion, DocumentVersion.id == Document.latest_version_id)
                .where(
                    Document.tenant_id == tid,
                    Document.deleted.is_(False),
                    DocumentVersion.status == "failed",
                )
            )
            or 0
        )

        # 5. Agent runs
        run_status_rows = db.execute(
            select(AgentRun.status, func.count(AgentRun.id))
            .where(AgentRun.tenant_id == tid)
            .group_by(AgentRun.status)
        )
        run_by_status = {status: int(cnt) for status, cnt in run_status_rows}
        total_runs = sum(run_by_status.values())
        succeeded_runs = run_by_status.get("succeeded", 0)
        pending_runs = run_by_status.get("pending_approval", 0)

        # 6. Department breakdown
        dept_members = {
            dept: int(cnt)
            for dept, cnt in db.execute(
                select(Member.department, func.count(Member.id))
                .where(Member.tenant_id == tid, Member.active.is_(True))
                .group_by(Member.department)
            )
        }
        dept_docs = {
            dept: int(cnt)
            for dept, cnt in db.execute(
                select(Member.department, func.count(Document.id))
                .join(Member, Member.id == Document.owner_id)
                .where(Document.tenant_id == tid, Document.deleted.is_(False))
                .group_by(Member.department)
            )
        }
        dept_runs = {
            dept: int(cnt)
            for dept, cnt in db.execute(
                select(AgentRun.department, func.count(AgentRun.id))
                .where(AgentRun.tenant_id == tid)
                .group_by(AgentRun.department)
            )
        }
        all_depts = sorted(set(dept_members) | set(dept_docs) | set(dept_runs))
        by_department = [
            {
                "department": dept,
                "members": dept_members.get(dept, 0),
                "documents": dept_docs.get(dept, 0),
                "runs": dept_runs.get(dept, 0),
            }
            for dept in all_depts
        ]

        # 7. Workflow breakdown
        wf_rows = db.execute(
            select(AgentRun.workflow_id, AgentRun.status, func.count(AgentRun.id))
            .where(AgentRun.tenant_id == tid)
            .group_by(AgentRun.workflow_id, AgentRun.status)
        )
        wf_map: dict[str, dict[str, int]] = {}
        for wf_id, status, cnt in wf_rows:
            entry = wf_map.setdefault(wf_id, {"total": 0, "succeeded": 0, "pending": 0, "failed": 0})
            entry["total"] += int(cnt)
            if status == "succeeded":
                entry["succeeded"] += int(cnt)
            elif status == "pending_approval":
                entry["pending"] += int(cnt)
            elif status in {"failed", "needs_reconciliation", "rejected"}:
                entry["failed"] += int(cnt)
        by_workflow = [
            {"workflow_id": wf_id, **stats}
            for wf_id, stats in sorted(wf_map.items(), key=lambda pair: pair[1]["total"], reverse=True)
        ]

        # 8. Support feedback inbox
        open_support_count = (
            db.scalar(
                select(func.count(SupportFeedback.id)).where(
                    SupportFeedback.tenant_id == tid,
                    SupportFeedback.status != "resolved",
                )
            )
            or 0
        )
        support_rows = list(
            db.scalars(
                select(SupportFeedback)
                .where(SupportFeedback.tenant_id == tid)
                .order_by(desc(SupportFeedback.created_at))
                .limit(20)
            )
        )
        submitter_ids = {r.member_id for r in support_rows}
        submitter_names = (
            {
                m.id: (m.display_name or m.subject)
                for m in db.scalars(select(Member).where(Member.id.in_(submitter_ids)))
            }
            if submitter_ids
            else {}
        )
        support_items = [
            {
                "id": r.id,
                "kind": r.kind,
                "subject": r.subject,
                "description": r.description,
                "page_path": r.page_path,
                "status": r.status,
                "member_name": submitter_names.get(r.member_id) or "Nhân viên",
                "created_at": utc_time(r.created_at).isoformat(),
            }
            for r in support_rows
        ]

        # 9. Service Health & Worker Queue
        db_ok = True
        try:
            db.execute(text("SELECT 1"))
        except Exception:
            db_ok = False

        job_counts_rows = db.execute(
            select(Job.status, func.count(Job.id))
            .where(Job.tenant_id == tid)
            .group_by(Job.status)
        )
        job_counts = {st: int(c) for st, c in job_counts_rows}
        idp = getattr(services, "identity_provider", None)
        idp_ok = bool(idp and idp.enabled)

        services_health = [
            {"name": "PostgreSQL", "status": "ok" if db_ok else "error", "detail": "Cơ sở dữ liệu chính"},
            {
                "name": "Vector Index",
                "status": "ok" if services.indexes is not None else "warn",
                "detail": "Qdrant Hybrid" if getattr(settings, "qdrant_url", "") else type(services.indexes).__name__,
            },
            {
                "name": "Object Storage",
                "status": "ok" if services.storage is not None else "warn",
                "detail": "S3 / SeaweedFS" if getattr(settings, "s3_endpoint", "") else type(services.storage).__name__,
            },
            {
                "name": "Keycloak SSO Admin",
                "status": "ok" if idp_ok else "warn",
                "detail": "Đã kết nối" if idp_ok else "Chưa cấu hình Admin API",
            },
            {
                "name": "Worker Queue",
                "status": "warn" if job_counts.get("failed", 0) > 0 else "ok",
                "detail": (
                    f"{job_counts.get('queued', 0)} chờ · "
                    f"{job_counts.get('running', 0)} đang chạy · "
                    f"{job_counts.get('failed', 0)} lỗi"
                ),
            },
        ]

        return {
            "kpis": {
                "total_members": int(total_members),
                "active_members": int(active_members),
                "total_conversations": int(total_conversations),
                "messages_7d": int(messages_7d),
                "messages_30d": int(messages_30d),
                "feedback_up": fb_up,
                "feedback_down": fb_down,
                "satisfaction_pct": satisfaction_pct,
                "total_documents": int(total_docs),
                "ready_documents": int(ready_docs),
                "failed_documents": int(failed_docs),
                "total_runs": total_runs,
                "succeeded_runs": succeeded_runs,
                "pending_runs": pending_runs,
                "open_support_feedback": int(open_support_count),
            },
            "by_department": by_department,
            "by_workflow": by_workflow,
            "support_feedback": support_items,
            "services_health": services_health,
        }

    @router.patch("/v1/admin/support/feedback/{feedback_id}")
    def update_support_feedback_status(
        feedback_id: UUID,
        payload: SupportFeedbackStatusUpdateRequest,
        db: DB,
        member: Actor,
    ):
        _require_admin(member)
        row = db.scalar(
            select(SupportFeedback).where(
                SupportFeedback.id == str(feedback_id),
                SupportFeedback.tenant_id == member.tenant_id,
            )
        )
        if not row:
            raise HTTPException(404, "Không tìm thấy phản hồi.")
        row.status = payload.status
        db.commit()
        return {"id": row.id, "status": row.status}

    @router.get("/v1/admin/settings")
    def get_workspace_settings(db: DB, member: Actor):
        _require_admin_or_operator(member)
        tenant = db.get(Tenant, member.tenant_id)
        if not tenant:
            raise HTTPException(404, "Tenant not found")
        return {
            "tenant_id": tenant.id,
            "name": tenant.name,
            "brand_name": tenant.brand_name,
            "brand_tagline": tenant.brand_tagline,
            "maintenance_notice": tenant.maintenance_notice,
            "allow_external_llm": bool(tenant.allow_external_llm),
        }

    @router.patch("/v1/admin/settings")
    def update_workspace_settings(
        payload: WorkspaceSettingsUpdateRequest,
        db: DB,
        member: Actor,
    ):
        _require_admin(member)
        tenant = db.get(Tenant, member.tenant_id)
        if not tenant:
            raise HTTPException(404, "Tenant not found")
        if "brand_name" in payload.model_fields_set:
            tenant.brand_name = payload.brand_name
        if "brand_tagline" in payload.model_fields_set:
            tenant.brand_tagline = payload.brand_tagline
        if "maintenance_notice" in payload.model_fields_set:
            tenant.maintenance_notice = payload.maintenance_notice
        db.commit()
        return {
            "tenant_id": tenant.id,
            "name": tenant.name,
            "brand_name": tenant.brand_name,
            "brand_tagline": tenant.brand_tagline,
            "maintenance_notice": tenant.maintenance_notice,
            "allow_external_llm": bool(tenant.allow_external_llm),
        }

    return router
