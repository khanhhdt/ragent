import logging

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ragent.models import AgentRun, ApprovalDelegation, Document, Member, UserNotification, utcnow

logger = logging.getLogger("ragent.notifications")

WORKFLOW_LABELS = {
    "purchase": "Đề xuất mua hàng",
    "it-ticket": "Hỗ trợ IT",
    "expense-claim": "Hoàn ứng / Chi phí",
    "leave-request": "Đơn nghỉ phép",
    "access-request": "Cấp quyền truy cập",
    "document-publish": "Ban hành tài liệu",
    "onboarding": "Onboarding nhân sự",
    "vendor-contract": "Hợp đồng nhà cung cấp",
}


def _truncate(text: str | None, limit: int = 120) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _workflow_label(workflow_id: str | None) -> str:
    if not workflow_id:
        return "Yêu cầu nghiệp vụ"
    return WORKFLOW_LABELS.get(workflow_id, workflow_id)


def create_user_notification(
    db: Session,
    *,
    tenant_id: str,
    member_id: str,
    kind: str,
    title: str,
    body: str,
    link_path: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
) -> UserNotification:
    row = UserNotification(
        tenant_id=tenant_id,
        member_id=member_id,
        kind=kind[:40],
        title=title[:200],
        body=body[:500],
        link_path=link_path[:255] if link_path else None,
        entity_type=entity_type[:32] if entity_type else None,
        entity_id=entity_id[:36] if entity_id else None,
    )
    db.add(row)
    return row


def _resolve_role_recipients(
    db: Session,
    run: AgentRun,
    role: str,
) -> list[str]:
    """Return active member IDs eligible to review a run for `role`, including active delegates."""
    stmt = select(Member.id).where(
        Member.tenant_id == run.tenant_id,
        Member.active.is_(True),
        Member.role == role,
    )
    if role != "admin":
        stmt = stmt.where(Member.department == run.department)
    direct_ids = [mid for mid in db.scalars(stmt) if mid != run.requester_id]

    now = utcnow()
    delegated_ids: list[str] = []
    if direct_ids:
        del_stmt = (
            select(ApprovalDelegation.delegate_id)
            .join(Member, Member.id == ApprovalDelegation.delegate_id)
            .where(
                ApprovalDelegation.tenant_id == run.tenant_id,
                ApprovalDelegation.delegator_id.in_(direct_ids),
                ApprovalDelegation.active.is_(True),
                ApprovalDelegation.starts_at <= now,
                ApprovalDelegation.expires_at > now,
                Member.active.is_(True),
                or_(
                    ApprovalDelegation.workflow_id.is_(None),
                    ApprovalDelegation.workflow_id == run.workflow_id,
                ),
            )
        )
        delegated_ids = [mid for mid in db.scalars(del_stmt) if mid != run.requester_id]

    # Deduplicate preserving order
    seen: set[str] = set()
    result: list[str] = []
    for mid in direct_ids + delegated_ids:
        if mid not in seen:
            seen.add(mid)
            result.append(mid)
    return result


def notify_agent_event(
    db: Session,
    run: AgentRun,
    event_type: str,
    payload: dict,
    *,
    recipient_role: str | None = None,
    recipient_id: str | None = None,
) -> list[UserNotification]:
    """Mirror an agent workflow event into per-user in-app notifications."""
    wf = _workflow_label(run.workflow_id)
    snippet = _truncate(run.request, 140)
    comment = _truncate(payload.get("comment"), 140) if isinstance(payload, dict) else ""

    kind = event_type
    title = f"Cập nhật {wf}"
    body = snippet or "Có cập nhật mới cho yêu cầu nghiệp vụ."
    link_path = f"/requests/{run.id}"

    if event_type == "approval_requested":
        kind = "approval_pending"
        title = f"Cần phê duyệt: {wf}"
        body = snippet or "Một yêu cầu mới đang chờ bạn xem xét và phê duyệt."
        link_path = "/approvals"
    elif event_type == "approval_escalated":
        kind = "approval_pending"
        title = f"Chuyển cấp phê duyệt: {wf}"
        body = snippet or "Yêu cầu đã được chuyển lên cấp phê duyệt tiếp theo."
        link_path = "/approvals"
    elif event_type == "approval_sla_warning":
        kind = "sla_warning"
        title = f"Sắp quá hạn phê duyệt: {wf}"
        body = snippet or "Yêu cầu phê duyệt sắp chạm hạn SLA, vui lòng xử lý sớm."
        link_path = "/approvals"
    elif event_type == "decision_approve":
        kind = "approval_decided"
        title = f"Đã phê duyệt: {wf}"
        body = f"Nhận xét: {comment}" if comment else (snippet or "Yêu cầu của bạn đã được phê duyệt.")
    elif event_type == "decision_reject":
        kind = "approval_decided"
        title = f"Đã từ chối: {wf}"
        body = f"Lý do: {comment}" if comment else (snippet or "Yêu cầu của bạn không được phê duyệt.")
    elif event_type == "changes_requested":
        kind = "approval_decided"
        title = f"Cần bổ sung thông tin: {wf}"
        body = f"Ghi chú: {comment}" if comment else (snippet or "Người phê duyệt yêu cầu bổ sung thông tin.")
    elif event_type == "run_succeeded":
        kind = "run_completed"
        title = f"Hoàn tất quy trình: {wf}"
        body = snippet or "Yêu cầu của bạn đã thực thi thành công."
    elif event_type == "needs_reconciliation":
        kind = "run_failed"
        title = f"Cần đối soát thủ công: {wf}"
        body = snippet or "Quy trình gặp lỗi ngoài ý muốn và cần quản trị viên kiểm tra."

    recipients: list[str] = []
    if recipient_id:
        recipients.append(recipient_id)
    elif recipient_role:
        recipients.extend(_resolve_role_recipients(db, run, recipient_role))

    created: list[UserNotification] = []
    for member_id in recipients:
        created.append(
            create_user_notification(
                db,
                tenant_id=run.tenant_id,
                member_id=member_id,
                kind=kind,
                title=title,
                body=body,
                link_path=link_path,
                entity_type="agent_run",
                entity_id=run.id,
            )
        )
    return created


def notify_delegation_created(
    db: Session,
    delegation: ApprovalDelegation,
    delegator_name: str,
) -> UserNotification:
    scope = (
        f"cho quy trình {_workflow_label(delegation.workflow_id)}"
        if delegation.workflow_id
        else "cho tất cả quy trình"
    )
    return create_user_notification(
        db,
        tenant_id=delegation.tenant_id,
        member_id=delegation.delegate_id,
        kind="delegation_granted",
        title="Bạn nhận được ủy quyền phê duyệt",
        body=f"{delegator_name} đã ủy quyền phê duyệt {scope} cho bạn.",
        link_path="/approvals",
        entity_type="delegation",
        entity_id=delegation.id,
    )


def notify_document_status(
    db: Session,
    doc: Document,
    *,
    ready: bool,
    error: str | None = None,
) -> UserNotification | None:
    if not doc or not doc.owner_id:
        return None
    if ready:
        return create_user_notification(
            db,
            tenant_id=doc.tenant_id,
            member_id=doc.owner_id,
            kind="document_ready",
            title="Tài liệu đã sẵn sàng tra cứu",
            body=f"“{_truncate(doc.title, 120)}” đã lập chỉ mục thành công và có thể hỏi đáp ngay.",
            link_path="/docs",
            entity_type="document",
            entity_id=doc.id,
        )
    detail = _truncate(error, 160) if error else "Không thể trích xuất hoặc lập chỉ mục tài liệu."
    return create_user_notification(
        db,
        tenant_id=doc.tenant_id,
        member_id=doc.owner_id,
        kind="document_failed",
        title="Xử lý tài liệu thất bại",
        body=f"“{_truncate(doc.title, 100)}” gặp lỗi: {detail}",
        link_path="/docs",
        entity_type="document",
        entity_id=doc.id,
    )


def notify_document_shared(
    db: Session,
    doc: Document,
    sharer_id: str,
    sharer_name: str,
    *,
    added_member_ids: set[str],
    added_departments: set[str],
) -> list[UserNotification]:
    target_ids: set[str] = set(added_member_ids)
    if added_departments:
        dept_members = db.scalars(
            select(Member.id).where(
                Member.tenant_id == doc.tenant_id,
                Member.active.is_(True),
                Member.department.in_(added_departments),
            )
        )
        target_ids.update(dept_members)
    target_ids.discard(sharer_id)
    target_ids.discard(doc.owner_id)

    created: list[UserNotification] = []
    for member_id in sorted(target_ids):
        created.append(
            create_user_notification(
                db,
                tenant_id=doc.tenant_id,
                member_id=member_id,
                kind="document_shared",
                title="Tài liệu mới được chia sẻ với bạn",
                body=f"{sharer_name} đã cấp quyền đọc tài liệu “{_truncate(doc.title, 120)}”.",
                link_path="/docs",
                entity_type="document",
                entity_id=doc.id,
            )
        )
    return created
