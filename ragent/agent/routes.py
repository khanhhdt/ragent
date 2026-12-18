import csv
import hashlib
import io
import json
import re
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, File, Form, Header, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ragent.agent.connectors import get_connectors
from ragent.agent.execution import (
    _record_run_metric,
    approval_chain_position,
    audit,
    latest_approval,
    reconcile_run,
)
from ragent.agent.housekeeping import run_housekeeping
from ragent.agent.notifications import enqueue_notification
from ragent.notifications import notify_delegation_created
from ragent.agent.redaction import redact_dict, redact_text
from ragent.agent.sandbox import TerminalSandboxError
from ragent.agent.workflows import (
    CONTRACT_ESCALATION_VND,
    DEFAULT_EXTENDED_LEAVE_DAYS,
    DEFAULT_MAX_JIT_DAYS,
    EXPENSE_ESCALATION_VND,
    REGISTRY,
    TerminalWorkflowError,
    approver_roles,
    effective_approval_ttl,
    enabled_workflows,
    enabled_workflows_for_tenant,
    has_active_delegation,
    load_workflow_policy,
    may_review,
    run_approval_steps,
)
from ragent.contracts import (
    AgentRequest,
    AgentRouteRequest,
    ApprovalRequest,
    AttachmentKind,
    DelegationCreateRequest,
    JobAccepted,
    ResubmitRunRequest,
    WorkflowPolicyUpdate,
)
from ragent.gateway import heuristic_classify_workflow
from ragent.jobs import enqueue
from ragent.models import (
    AgentAttachment,
    AgentRun,
    Approval,
    ApprovalDelegation,
    AuditEvent,
    Document,
    DocumentVersion,
    Member,
    NotificationOutbox,
    Tenant,
    ToolExecution,
    WorkflowPolicy,
    new_id,
    utc_time,
    utcnow,
)
from ragent.observability import AGENT_APPROVAL_WAIT
from ragent.security import permitted_versions

ALLOWED_ATTACHMENT_EXTS = {
    ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".txt", ".md", ".docx", ".csv", ".xlsx",
}
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _sanitize_filename(filename: str) -> str:
    base = Path(filename or "attachment").name
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    return (cleaned or "attachment")[:120]


def create_router(settings, services, DB, Actor, throttle) -> APIRouter:
    router = APIRouter()

    def expire_stale_approvals(db: Session, tenant_id: str) -> int:
        now = utcnow()
        stale_runs = list(db.scalars(
            select(AgentRun)
            .join(Approval, Approval.run_id == AgentRun.id)
            .where(
                AgentRun.tenant_id == tenant_id,
                AgentRun.status == "pending_approval",
                Approval.decision.is_(None),
                Approval.expires_at <= now,
            )
            .with_for_update(of=AgentRun)
        ))
        if not stale_runs:
            return 0
        for run in stale_runs:
            run.status = "expired"
            run.updated_at = now
            audit(db, run, "approval_expired")
            _record_run_metric(run.workflow_id, "expired")
        db.commit()
        return len(stale_runs)

    def _collect_analysis_version_ids(analysis: dict | None) -> list[str]:
        if not isinstance(analysis, dict):
            return []
        ids: list[str] = []
        for field in ("grounded_hints", "policy_references"):
            items = analysis.get(field)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and isinstance(item.get("version_id"), str):
                        ids.append(item["version_id"])
        return ids

    def _filter_analysis_for_viewer(analysis: dict | None, allowed_versions: set[str]) -> dict | None:
        if not isinstance(analysis, dict):
            return None
        filtered = deepcopy(analysis)
        if "grounded_hints" in filtered:
            if settings.rag_enabled:
                hints = [
                    hint for hint in (filtered.get("grounded_hints") or [])
                    if isinstance(hint, dict) and hint.get("version_id") in allowed_versions
                ]
            else:
                hints = []
            if hints:
                filtered["grounded_hints"] = hints
            else:
                filtered.pop("grounded_hints", None)
                filtered.pop("suggested_steps", None)
        if "policy_references" in filtered:
            if settings.rag_enabled:
                refs = [
                    ref for ref in (filtered.get("policy_references") or [])
                    if isinstance(ref, dict) and ref.get("version_id") in allowed_versions
                ]
            else:
                refs = []
            if refs:
                filtered["policy_references"] = refs
            else:
                filtered.pop("policy_references", None)
        return filtered

    def run_views(db: Session, runs: list[AgentRun], member: Member) -> list[dict]:
        if not runs:
            return []
        run_ids = [run.id for run in runs]

        approvals_by_key: dict[tuple[str, str], Approval] = {}
        approval_history_by_key: dict[tuple[str, str], list[Approval]] = {}
        for item in db.scalars(
            select(Approval)
            .where(Approval.run_id.in_(run_ids))
            .order_by(Approval.step_order.asc(), Approval.id.asc())
        ):
            key = (item.run_id, item.action_key)
            approval_history_by_key.setdefault(key, []).append(item)
            approvals_by_key[key] = item

        executions_by_key: dict[tuple[str, str], ToolExecution] = {
            (item.run_id, item.action_key): item
            for item in db.scalars(select(ToolExecution).where(ToolExecution.run_id.in_(run_ids)))
        }
        attachments_by_run: dict[str, list[AgentAttachment]] = {run_id: [] for run_id in run_ids}
        for attachment in db.scalars(
            select(AgentAttachment)
            .where(AgentAttachment.run_id.in_(run_ids))
            .order_by(AgentAttachment.created_at.asc(), AgentAttachment.id.asc())
        ):
            attachments_by_run[attachment.run_id].append(attachment)

        audits_by_run: dict[str, list[AuditEvent]] = {run_id: [] for run_id in run_ids}
        member_ids: set[str] = {run.requester_id for run in runs}
        for history in approval_history_by_key.values():
            for app_row in history:
                if app_row.decided_by:
                    member_ids.add(app_row.decided_by)
        for event in db.scalars(
            select(AuditEvent)
            .where(AuditEvent.run_id.in_(run_ids))
            .order_by(AuditEvent.created_at.asc(), AuditEvent.id.asc())
        ):
            audits_by_run[event.run_id].append(event)
            if event.actor_id:
                member_ids.add(event.actor_id)

        members_by_id: dict[str, Member] = {
            item.id: item
            for item in db.scalars(select(Member).where(Member.id.in_(member_ids)))
        } if member_ids else {}

        candidate_versions: set[str] = set()
        if settings.rag_enabled:
            for run in runs:
                if run.requester_id == member.id and run.knowledge_versions:
                    candidate_versions.update(run.knowledge_versions)
                candidate_versions.update(_collect_analysis_version_ids(run.analysis))

        allowed_versions = (
            permitted_versions(db, member, list(candidate_versions), active_only=True)
            if candidate_versions else set()
        )
        doc_info_by_version: dict[str, tuple[str, str]] = {}
        if allowed_versions:
            rows = db.execute(
                select(DocumentVersion.id, Document.id, Document.title)
                .join(Document, Document.id == DocumentVersion.document_id)
                .where(DocumentVersion.id.in_(allowed_versions))
            )
            doc_info_by_version = {version_id: (doc_id, title) for version_id, doc_id, title in rows}

        def _member_label(member_id: str | None) -> str | None:
            if not member_id:
                return None
            actor = members_by_id.get(member_id)
            if not actor:
                return None
            return actor.display_name or actor.subject

        def _serialize_approval(item: Approval) -> dict:
            return {
                "id": item.id,
                "proposal_hash": item.proposal_hash,
                "action_key": item.action_key,
                "step_order": item.step_order,
                "required_role": item.required_role,
                "expires_at": utc_time(item.expires_at),
                "decision": item.decision,
                "decided_by": item.decided_by,
                "decided_by_name": _member_label(item.decided_by),
                "decided_at": utc_time(item.decided_at) if item.decided_at else None,
                "comment": item.comment,
            }

        views: list[dict] = []
        for run in runs:
            definition = REGISTRY.get((run.workflow_id, run.workflow_version))
            action_key = definition.tool.key if definition else None
            approval = approvals_by_key.get((run.id, action_key)) if action_key else None
            approval_history = approval_history_by_key.get((run.id, action_key), []) if action_key else []
            execution = executions_by_key.get((run.id, action_key)) if action_key else None

            knowledge = []
            if run.requester_id == member.id and settings.rag_enabled and run.knowledge_versions:
                for version_id in run.knowledge_versions:
                    if version_id in doc_info_by_version:
                        doc_id, title = doc_info_by_version[version_id]
                        knowledge.append({
                            "title": title,
                            "url": f"/v1/documents/{doc_id}/versions/{version_id}/content",
                        })

            requester = members_by_id.get(run.requester_id)
            views.append({
                "id": run.id,
                "status": run.status,
                "request": run.request,
                "workflow_id": run.workflow_id,
                "workflow_version": run.workflow_version,
                "proposal": run.proposal,
                "result": run.result,
                "analysis": _filter_analysis_for_viewer(run.analysis, allowed_versions),
                "knowledge": knowledge,
                "created_at": utc_time(run.created_at),
                "updated_at": utc_time(run.updated_at),
                "requester": {
                    "id": run.requester_id,
                    "display_name": (requester.display_name or requester.subject) if requester else None,
                    "department": run.department,
                },
                "approval": _serialize_approval(approval) if approval else None,
                "approval_history": [_serialize_approval(item) for item in approval_history],
                "attachments": [
                    {
                        "id": att.id,
                        "kind": att.kind,
                        "filename": att.filename,
                        "media_type": att.media_type,
                        "size_bytes": att.size_bytes,
                        "url": f"/v1/agent/runs/{run.id}/attachments/{att.id}/content",
                        "created_at": utc_time(att.created_at),
                    }
                    for att in attachments_by_run.get(run.id, [])
                ],
                "tool_execution": {
                    "action_key": execution.action_key,
                    "status": execution.status,
                    "execution_key": execution.execution_key,
                    "created_at": utc_time(execution.created_at),
                } if execution else None,
                "audit_events": [
                    {
                        "action": event.action,
                        "actor_id": event.actor_id,
                        "actor_name": _member_label(event.actor_id),
                        "details": event.details,
                        "created_at": utc_time(event.created_at),
                    }
                    for event in audits_by_run.get(run.id, [])
                ],
            })
        return views

    def run_view(db: Session, run: AgentRun, member: Member) -> dict:
        return run_views(db, [run], member)[0]

    @router.get("/v1/agent/workflows")
    def workflow_list(db: DB, member: Actor):
        return [
            {
                "id": item.id,
                "version": item.version,
                "title": item.title,
                "description": item.description,
                "approver_role": item.approver_role,
                "placeholder": item.placeholder,
                "input_schema": item.input_schema.model_json_schema(),
            }
            for item in enabled_workflows_for_tenant(db, settings, member.tenant_id).values()
        ]

    @router.get("/v1/agent/catalog")
    def catalog(_member: Actor):
        erp = get_connectors(services).erp
        if not erp or not hasattr(erp, "catalog"):
            return []
        return [item.model_dump() for item in erp.catalog()]

    @router.post("/v1/agent/route")
    def route_request(payload: AgentRouteRequest, db: DB, member: Actor):
        throttle(member, "agent_route", settings.agent_limit_per_minute)
        workflows = [
            {"id": item.id, "title": item.title, "description": item.description}
            for item in enabled_workflows_for_tenant(db, settings, member.tenant_id).values()
        ]
        if not workflows:
            raise HTTPException(404, "No workflows are enabled")
        tenant = db.get(Tenant, member.tenant_id, populate_existing=True)
        external_blocked = settings.uses_external_llm and (not tenant or not tenant.allow_external_llm)
        if external_blocked or not hasattr(services.gateway, "classify_workflow"):
            route = heuristic_classify_workflow(payload.request, workflows)
        else:
            route = services.gateway.classify_workflow(payload.request, workflows)
        return route.model_dump()

    @router.post("/v1/agent/runs", status_code=202, response_model=JobAccepted)
    def create_run(
        payload: AgentRequest,
        db: DB,
        member: Actor,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    ):
        throttle(member, "agent", settings.agent_limit_per_minute)
        workflow = enabled_workflows_for_tenant(db, settings, member.tenant_id).get(payload.workflow_id or "purchase")
        if not workflow:
            raise HTTPException(404, "Workflow is unavailable")
        try:
            inputs = workflow.input_schema.model_validate(
                payload.input if payload.input is not None else {"request": payload.request}
            )
        except ValidationError as error:
            raise HTTPException(422, error.errors(include_input=False, include_context=False)) from None

        clean_key = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
        if clean_key:
            existing = db.scalar(select(AgentRun).where(
                AgentRun.tenant_id == member.tenant_id,
                AgentRun.requester_id == member.id,
                AgentRun.idempotency_key == clean_key,
            ))
            if existing:
                return JobAccepted(id=existing.id, status=existing.status)

        now = utcnow()
        run = AgentRun(
            tenant_id=member.tenant_id,
            requester_id=member.id,
            department=member.department,
            request=inputs.request,
            workflow_id=workflow.id,
            workflow_version=workflow.version,
            workflow_input=inputs.model_dump(mode="json"),
            idempotency_key=clean_key,
            created_at=now,
            updated_at=now,
        )
        try:
            db.add(run)
            db.flush()
            audit(db, run, "run_created", member.id)
            enqueue(db, member.tenant_id, "workflow", run.id)
            db.commit()
        except IntegrityError:
            db.rollback()
            if clean_key:
                existing = db.scalar(select(AgentRun).where(
                    AgentRun.tenant_id == member.tenant_id,
                    AgentRun.requester_id == member.id,
                    AgentRun.idempotency_key == clean_key,
                ))
                if existing:
                    return JobAccepted(id=existing.id, status=existing.status)
            raise
        return JobAccepted(id=run.id, status=run.status)

    @router.get("/v1/agent/runs")
    def list_runs(
        db: DB,
        member: Actor,
        status: str | None = None,
        scope: Literal["mine", "reconciliation"] = "mine",
        limit: int = 50,
    ):
        expire_stale_approvals(db, member.tenant_id)
        page_limit = min(100, max(1, limit))
        if scope == "reconciliation":
            if member.role not in {"admin", "operator"}:
                raise HTTPException(403, "Admin or operator role required")
            stmt = select(AgentRun).where(
                AgentRun.tenant_id == member.tenant_id,
                AgentRun.status == "needs_reconciliation",
            )
        else:
            stmt = select(AgentRun).where(
                AgentRun.tenant_id == member.tenant_id,
                AgentRun.requester_id == member.id,
            )
            if status:
                stmt = stmt.where(AgentRun.status == status)
        runs = list(db.scalars(
            stmt.order_by(AgentRun.created_at.desc(), AgentRun.id.desc()).limit(page_limit)
        ))
        return run_views(db, runs, member)

    def _can_view_run(db: Session, member: Member, run: AgentRun) -> bool:
        if run.tenant_id != member.tenant_id:
            return False
        if run.requester_id == member.id or member.role in {"admin", "operator"}:
            return True
        definition = REGISTRY.get((run.workflow_id, run.workflow_version))
        latest = latest_approval(db, run.id, definition.tool.key) if definition else None
        if may_review(member, run, db=db, approval=latest):
            return True
        # Also allow previous reviewers who already decided a step on this run.
        decided = db.scalar(select(Approval.id).where(
            Approval.run_id == run.id, Approval.decided_by == member.id,
        ).limit(1))
        return decided is not None

    @router.get("/v1/agent/runs/{run_id}")
    def get_run(run_id: UUID, db: DB, member: Actor):
        expire_stale_approvals(db, member.tenant_id)
        run = db.get(AgentRun, str(run_id))
        if not run or not _can_view_run(db, member, run):
            raise HTTPException(404, "Run not found")
        return run_view(db, run, member)

    @router.post("/v1/agent/runs/{run_id}/cancel")
    def cancel_run(run_id: UUID, db: DB, member: Actor):
        run = db.scalar(select(AgentRun).where(
            AgentRun.id == str(run_id),
            AgentRun.tenant_id == member.tenant_id,
            AgentRun.requester_id == member.id,
        ).with_for_update())
        if not run:
            raise HTTPException(404, "Run not found")
        definition = REGISTRY.get((run.workflow_id, run.workflow_version))
        if run.status == "pending_approval" and definition:
            approval = latest_approval(db, run.id, definition.tool.key)
            if approval and not approval.decision and utc_time(approval.expires_at) <= utcnow():
                run.status = "expired"
                run.updated_at = utcnow()
                audit(db, run, "approval_expired")
                _record_run_metric(run.workflow_id, "expired")
                db.commit()
                raise HTTPException(409, "Approval already expired")
        if run.status not in {"queued", "pending_approval", "changes_requested"}:
            raise HTTPException(409, "Only queued, pending approval, or changes_requested runs can be cancelled")
        run.status = "cancelled"
        run.updated_at = utcnow()
        audit(db, run, "workflow_cancelled", member.id)
        _record_run_metric(run.workflow_id, "cancelled")
        db.commit()
        return run_view(db, run, member)

    @router.post("/v1/agent/runs/{run_id}/resubmit")
    def resubmit_run(run_id: UUID, payload: ResubmitRunRequest, db: DB, member: Actor):
        throttle(member, "agent", settings.agent_limit_per_minute)
        run = db.scalar(select(AgentRun).where(
            AgentRun.id == str(run_id),
            AgentRun.tenant_id == member.tenant_id,
            AgentRun.requester_id == member.id,
        ).with_for_update())
        if not run:
            raise HTTPException(404, "Run not found")
        if run.status != "changes_requested":
            raise HTTPException(409, "Only runs awaiting requested changes can be resubmitted")
        now = utcnow()
        current_input = dict(run.workflow_input or {})
        next_revision = int(current_input.get("_revision") or 0) + 1
        updated_request = payload.request.strip()
        run.request = updated_request
        run.workflow_input = {**current_input, "request": updated_request, "_revision": next_revision}
        run.status = "queued"
        run.result = None
        run.updated_at = now
        audit(db, run, "run_resubmitted", member.id, details={"revision": next_revision})
        enqueue(db, member.tenant_id, "workflow", run.id)
        db.commit()
        return run_view(db, run, member)

    @router.post("/v1/agent/runs/{run_id}/attachments", status_code=201)
    async def upload_attachment(
        run_id: UUID,
        db: DB,
        member: Actor,
        file: UploadFile = File(...),
        kind: AttachmentKind = Form(default="supporting"),
    ):
        if services.storage is None:
            raise HTTPException(503, "Object storage is not configured")
        run = db.get(AgentRun, str(run_id))
        if not run or run.tenant_id != member.tenant_id or (
            run.requester_id != member.id and member.role not in {"admin", "operator"}
        ):
            raise HTTPException(404, "Run not found")
        if run.status not in {"queued", "pending_approval", "changes_requested"}:
            raise HTTPException(409, "Attachments can only be added while the request is active")

        safe_name = _sanitize_filename(file.filename or "attachment")
        ext = Path(safe_name).suffix.lower()
        if ext not in ALLOWED_ATTACHMENT_EXTS:
            raise HTTPException(415, f"Unsupported attachment file type: {ext or 'unknown'}")
        content = await file.read(MAX_ATTACHMENT_BYTES + 1)
        if not content:
            raise HTTPException(400, "Attachment file is empty")
        if len(content) > MAX_ATTACHMENT_BYTES:
            raise HTTPException(413, "Attachment exceeds 10 MB limit")

        attachment_id = new_id()
        media_type = (file.content_type or "application/octet-stream")[:120]
        object_key = f"tenants/{member.tenant_id}/agent-attachments/{run.id}/{attachment_id}/{safe_name}"
        content_hash = hashlib.sha256(content).hexdigest()
        services.storage.put(object_key, content, media_type)

        attachment = AgentAttachment(
            id=attachment_id,
            tenant_id=member.tenant_id,
            run_id=run.id,
            uploader_id=member.id,
            kind=kind,
            filename=safe_name,
            media_type=media_type,
            size_bytes=len(content),
            content_hash=content_hash,
            object_key=object_key,
        )
        db.add(attachment)
        audit(
            db,
            run,
            "attachment_uploaded",
            member.id,
            details={"attachment_id": attachment_id, "kind": kind, "filename": safe_name, "size_bytes": len(content)},
        )
        db.commit()
        return {
            "id": attachment.id,
            "kind": attachment.kind,
            "filename": attachment.filename,
            "media_type": attachment.media_type,
            "size_bytes": attachment.size_bytes,
            "url": f"/v1/agent/runs/{run.id}/attachments/{attachment.id}/content",
            "created_at": utc_time(attachment.created_at),
        }

    @router.get("/v1/agent/runs/{run_id}/attachments/{attachment_id}/content")
    def download_attachment(run_id: UUID, attachment_id: UUID, db: DB, member: Actor):
        if services.storage is None:
            raise HTTPException(503, "Object storage is not configured")
        run = db.get(AgentRun, str(run_id))
        if not run or not _can_view_run(db, member, run):
            raise HTTPException(404, "Attachment not found")
        attachment = db.scalar(select(AgentAttachment).where(
            AgentAttachment.id == str(attachment_id),
            AgentAttachment.run_id == run.id,
            AgentAttachment.tenant_id == member.tenant_id,
        ))
        if not attachment:
            raise HTTPException(404, "Attachment not found")
        return StreamingResponse(
            services.storage.stream(attachment.object_key),
            media_type=attachment.media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{attachment.filename}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.post("/v1/agent/runs/{run_id}/reconcile")
    def reconcile(run_id: UUID, db: DB, member: Actor):
        if member.role not in {"admin", "operator"}:
            raise HTTPException(403, "Admin or operator role required")
        run = db.scalar(select(AgentRun).where(
            AgentRun.id == str(run_id),
            AgentRun.tenant_id == member.tenant_id,
        ).with_for_update())
        if not run:
            raise HTTPException(404, "Run not found")
        if run.status != "needs_reconciliation":
            raise HTTPException(409, "Run does not require reconciliation")
        try:
            reconcile_run(db, run, services, member.id)
            db.commit()
        except (TerminalSandboxError, TerminalWorkflowError) as error:
            db.rollback()
            raise HTTPException(409, str(error)) from None
        return run_view(db, run, member)

    @router.post("/v1/agent/runs/{run_id}/revoke")
    def revoke_jit_access(run_id: UUID, db: DB, member: Actor):
        if member.role not in {"admin", "operator"}:
            raise HTTPException(403, "Admin or operator role required")
        run = db.scalar(select(AgentRun).where(
            AgentRun.id == str(run_id),
            AgentRun.tenant_id == member.tenant_id,
        ).with_for_update())
        if not run:
            raise HTTPException(404, "Run not found")
        if run.workflow_id != "access-request" or run.status != "succeeded":
            raise HTTPException(409, "Only succeeded access-request runs can be revoked")
        result = dict(run.result or {})
        if result.get("access_revoked_at"):
            return run_view(db, run, member)

        iam = get_connectors(services).iam
        revoke_info: dict = {}
        if iam is not None and hasattr(iam, "revoke_access_grant"):
            try:
                revoke_info = iam.revoke_access_grant(run.tenant_id, run.id) or {}
            except TerminalSandboxError as error:
                raise HTTPException(409, str(error)) from None
        now = utcnow()
        result["access_revoked_at"] = now.isoformat()
        if revoke_info.get("keycloak_role"):
            result["revoked_role"] = revoke_info["keycloak_role"]
        run.result = result
        run.updated_at = now
        audit(
            db,
            run,
            "access_revoked",
            member.id,
            details={
                "grant_id": result.get("grant_id"),
                "reason": "manual_revoke",
                **({"keycloak_role": revoke_info["keycloak_role"]} if revoke_info.get("keycloak_role") else {}),
            },
        )
        enqueue_notification(
            db,
            run,
            "access_revoked",
            {"grant_id": result.get("grant_id"), "reason": "manual_revoke"},
            recipient_id=run.requester_id,
            settings=settings,
        )
        db.commit()
        return run_view(db, run, member)

    @router.get("/v1/approvals")
    def approvals(
        db: DB,
        member: Actor,
        status: Literal["pending", "decided", "all"] = "pending",
    ):
        if member.role not in approver_roles(settings) and not has_active_delegation(db, member):
            raise HTTPException(403, "Approver role required")
        expire_stale_approvals(db, member.tenant_id)
        now = utcnow()
        stmt = (
            select(AgentRun, Approval)
            .join(Approval, Approval.run_id == AgentRun.id)
            .where(
                AgentRun.tenant_id == member.tenant_id,
                AgentRun.requester_id != member.id,
            )
        )
        if status == "pending":
            stmt = stmt.where(
                AgentRun.status == "pending_approval",
                Approval.decision.is_(None),
                Approval.expires_at > now,
            ).order_by(Approval.expires_at.asc(), AgentRun.id.asc())
        elif status == "decided":
            stmt = stmt.where(
                Approval.decision.is_not(None),
            ).order_by(Approval.decided_at.desc(), AgentRun.id.desc())
        else:
            stmt = stmt.where(
                (
                    (AgentRun.status == "pending_approval")
                    & Approval.decision.is_(None)
                    & (Approval.expires_at > now)
                ) | Approval.decision.is_not(None)
            ).order_by(AgentRun.updated_at.desc(), AgentRun.id.desc())

        rows = list(db.execute(stmt.limit(200)))
        visible: list[AgentRun] = []
        seen_runs: set[str] = set()
        for run, approval in rows:
            if run.id in seen_runs:
                continue
            if status == "pending":
                if may_review(member, run, db=db, approval=approval):
                    seen_runs.add(run.id)
                    visible.append(run)
            else:
                if approval.decided_by == member.id or may_review(member, run, db=db, approval=approval):
                    seen_runs.add(run.id)
                    visible.append(run)
            if len(visible) >= 50:
                break
        return run_views(db, visible, member)

    @router.post("/v1/approvals/{approval_id}/decision", status_code=202, response_model=JobAccepted)
    def decide(approval_id: UUID, payload: ApprovalRequest, db: DB, member: Actor):
        if member.role not in approver_roles(settings) and not has_active_delegation(db, member):
            raise HTTPException(403, "Approver role required")
        run = db.scalar(select(AgentRun).join(Approval, Approval.run_id == AgentRun.id).where(
            Approval.id == str(approval_id),
            AgentRun.tenant_id == member.tenant_id,
            AgentRun.requester_id != member.id,
        ).with_for_update(of=AgentRun))
        if not run:
            raise HTTPException(404, "Approval not found")
        approval = db.get(Approval, str(approval_id))
        definition = REGISTRY[(run.workflow_id, run.workflow_version)]
        if not approval or approval.action_key != definition.tool.key:
            raise HTTPException(404, "Approval not found")
        if not may_review(member, run, db=db, approval=approval):
            raise HTTPException(404, "Approval not found")
        if approval.proposal_hash != payload.proposal_hash:
            raise HTTPException(409, "Proposal changed")
        stored_decision = "changes_requested" if payload.decision == "request_changes" else payload.decision
        if approval.decision:
            if approval.decision != stored_decision:
                raise HTTPException(409, "A decision already exists")
            return JobAccepted(id=run.id, status=run.status)
        latest = latest_approval(db, run.id, definition.tool.key)
        if latest and latest.id != approval.id:
            raise HTTPException(409, "Approval step has been superseded")
        now = utcnow()
        if utc_time(approval.expires_at) <= now:
            if run.status == "pending_approval":
                run.status = "expired"
                run.updated_at = now
                audit(db, run, "approval_expired")
                _record_run_metric(run.workflow_id, "expired")
                db.commit()
            raise HTTPException(409, "Approval expired")
        if run.status != "pending_approval":
            raise HTTPException(409, "Run is not awaiting approval")

        approval.decision = stored_decision
        approval.decided_by = member.id
        approval.decided_at = now
        approval.comment = payload.comment
        run.updated_at = now

        if payload.decision == "request_changes":
            run.status = "changes_requested"
            audit(
                db,
                run,
                "changes_requested",
                member.id,
                details={"step_order": approval.step_order, "comment": payload.comment},
            )
            enqueue_notification(
                db,
                run,
                "changes_requested",
                {"step_order": approval.step_order, "comment": payload.comment},
                recipient_id=run.requester_id,
                settings=settings,
            )
        elif payload.decision == "approve":
            steps = run_approval_steps(run)
            chain_pos = approval_chain_position(db, run.id, definition.tool.key, approval.step_order)
            if chain_pos < len(steps):
                next_role = steps[chain_pos]
                tenant_policy = load_workflow_policy(db, run.tenant_id, run.workflow_id)
                ttl = effective_approval_ttl(settings, tenant_policy)
                next_step = approval.step_order + 1
                db.add(Approval(
                    run_id=run.id,
                    action_key=definition.tool.key,
                    step_order=next_step,
                    required_role=next_role,
                    proposal_hash=approval.proposal_hash,
                    expires_at=now + timedelta(seconds=ttl),
                ))
                run.status = "pending_approval"
                audit(
                    db,
                    run,
                    f"step_{chain_pos}_approved",
                    member.id,
                    details={"step_order": approval.step_order, "next_role": next_role, "comment": payload.comment},
                )
                enqueue_notification(
                    db,
                    run,
                    "approval_escalated",
                    {"step_order": next_step, "required_role": next_role, "total_steps": len(steps)},
                    recipient_role=next_role,
                    settings=settings,
                )
            else:
                run.status = "approved"
                audit(
                    db,
                    run,
                    "decision_approve",
                    member.id,
                    details={"step_order": approval.step_order, "comment": payload.comment},
                )
                enqueue_notification(
                    db,
                    run,
                    "decision_approve",
                    {"step_order": approval.step_order, "comment": payload.comment},
                    recipient_id=run.requester_id,
                    settings=settings,
                )
                enqueue(db, member.tenant_id, "workflow", run.id)
        else:
            run.status = "rejected_pending"
            audit(
                db,
                run,
                "decision_reject",
                member.id,
                details={"step_order": approval.step_order, "comment": payload.comment},
            )
            enqueue_notification(
                db,
                run,
                "decision_reject",
                {"step_order": approval.step_order, "comment": payload.comment},
                recipient_id=run.requester_id,
                settings=settings,
            )
            enqueue(db, member.tenant_id, "workflow", run.id)

        db.commit()
        AGENT_APPROVAL_WAIT.labels(run.workflow_id, payload.decision).observe(
            max(0.0, (now - utc_time(run.created_at)).total_seconds())
        )
        return JobAccepted(id=run.id, status=run.status)

    @router.get("/v1/agent/evaluations/rejections")
    def rejection_flywheel(db: DB, member: Actor, workflow_id: str | None = None, limit: int = 50):
        if member.role not in {"admin", "operator"}:
            raise HTTPException(403, "Admin or operator role required")
        page_limit = min(100, max(1, limit))

        total_runs = db.scalar(select(func.count()).select_from(AgentRun).where(
            AgentRun.tenant_id == member.tenant_id,
        )) or 0
        reconciliation_count = db.scalar(select(func.count()).select_from(AgentRun).where(
            AgentRun.tenant_id == member.tenant_id,
            AgentRun.status == "needs_reconciliation",
        )) or 0

        rejected_stmt = (
            select(AgentRun, Approval)
            .join(Approval, Approval.run_id == AgentRun.id)
            .where(
                AgentRun.tenant_id == member.tenant_id,
                Approval.decision == "reject",
            )
        )
        if workflow_id:
            rejected_stmt = rejected_stmt.where(AgentRun.workflow_id == workflow_id)
        rows = list(db.execute(
            rejected_stmt.order_by(Approval.decided_at.desc(), AgentRun.id.desc()).limit(page_limit)
        ))

        by_workflow: dict[str, int] = {}
        for wf, count in db.execute(
            select(AgentRun.workflow_id, func.count())
            .join(Approval, Approval.run_id == AgentRun.id)
            .where(AgentRun.tenant_id == member.tenant_id, Approval.decision == "reject")
            .group_by(AgentRun.workflow_id)
        ):
            by_workflow[wf] = count
        total_rejected = sum(by_workflow.values())

        actor_ids = {
            uid for run, approval in rows
            for uid in (run.requester_id, approval.decided_by) if uid
        }
        members_by_id = {
            m.id: (m.display_name or m.subject)
            for m in db.scalars(select(Member).where(Member.id.in_(actor_ids)))
        } if actor_ids else {}

        items = []
        for run, approval in rows:
            items.append({
                "run_id": run.id,
                "workflow_id": run.workflow_id,
                "request": run.request,
                "status": run.status,
                "proposal": run.proposal,
                "requester_name": members_by_id.get(run.requester_id),
                "decided_by_name": members_by_id.get(approval.decided_by) if approval.decided_by else None,
                "decided_at": utc_time(approval.decided_at).isoformat() if approval.decided_at else None,
                "comment": approval.comment,
                "golden_template": {
                    "id": f"flywheel-{run.id[:8]}",
                    "workflow_id": run.workflow_id,
                    "category": "flywheel_rejection",
                    "request": run.request,
                    "expected_status": "pending_approval",
                    "notes": approval.comment or "Review extracted proposal fields from production rejection",
                },
            })

        return {
            "summary": {
                "total_runs": total_runs,
                "rejected_count": total_rejected,
                "rejection_rate": round(total_rejected / total_runs, 4) if total_runs else None,
                "needs_reconciliation_count": reconciliation_count,
                "by_workflow": by_workflow,
            },
            "items": items,
        }

    def _policy_view(workflow_id: str, policy: WorkflowPolicy | None) -> dict:
        default_vnd = (
            EXPENSE_ESCALATION_VND if workflow_id == "expense-claim"
            else (CONTRACT_ESCALATION_VND if workflow_id == "vendor-contract" else None)
        )
        return {
            "workflow_id": workflow_id,
            "enabled": True if policy is None else bool(policy.enabled),
            "approval_ttl_seconds": effective_approval_ttl(settings, policy),
            "auto_approve_max_cents": (
                policy.auto_approve_max_cents
                if (policy and policy.auto_approve_max_cents is not None)
                else settings.agent_auto_approve_max_cents
            ),
            "escalation_threshold_cents": (
                policy.escalation_threshold_cents
                if (policy and policy.escalation_threshold_cents is not None)
                else settings.agent_escalation_threshold_cents
            ),
            "escalation_threshold_vnd": (
                policy.escalation_threshold_vnd
                if (policy and policy.escalation_threshold_vnd is not None)
                else default_vnd
            ),
            "extended_leave_days": (
                policy.extended_leave_days
                if (policy and policy.extended_leave_days is not None)
                else (DEFAULT_EXTENDED_LEAVE_DAYS if workflow_id == "leave-request" else None)
            ),
            "max_jit_days": (
                policy.max_jit_days
                if (policy and policy.max_jit_days is not None)
                else (DEFAULT_MAX_JIT_DAYS if workflow_id == "access-request" else None)
            ),
            "require_two_step_approval": bool(policy.require_two_step_approval) if policy else False,
            "updated_at": utc_time(policy.updated_at).isoformat() if policy else None,
        }

    @router.get("/v1/agent/policies")
    def list_policies(db: DB, member: Actor):
        if member.role not in {"admin", "operator"}:
            raise HTTPException(403, "Admin or operator role required")
        stored = {
            row.workflow_id: row
            for row in db.scalars(select(WorkflowPolicy).where(WorkflowPolicy.tenant_id == member.tenant_id))
        }
        return [
            _policy_view(wf_id, stored.get(wf_id))
            for wf_id in enabled_workflows(settings)
        ]

    @router.put("/v1/agent/policies/{workflow_id}")
    def upsert_policy(workflow_id: str, payload: WorkflowPolicyUpdate, db: DB, member: Actor):
        if member.role != "admin":
            raise HTTPException(403, "Tenant admin required")
        if workflow_id not in enabled_workflows(settings):
            raise HTTPException(404, "Workflow not found")
        row = db.get(WorkflowPolicy, (member.tenant_id, workflow_id))
        now = utcnow()
        if row is None:
            row = WorkflowPolicy(
                tenant_id=member.tenant_id,
                workflow_id=workflow_id,
                updated_by=member.id,
                updated_at=now,
            )
            db.add(row)
        row.enabled = payload.enabled
        row.approval_ttl_seconds = payload.approval_ttl_seconds
        row.auto_approve_max_cents = payload.auto_approve_max_cents
        row.escalation_threshold_cents = payload.escalation_threshold_cents
        row.escalation_threshold_vnd = payload.escalation_threshold_vnd
        row.extended_leave_days = payload.extended_leave_days
        row.max_jit_days = payload.max_jit_days
        row.require_two_step_approval = payload.require_two_step_approval
        row.updated_by = member.id
        row.updated_at = now
        db.commit()
        return _policy_view(workflow_id, row)

    @router.get("/v1/agent/delegations")
    def list_delegations(db: DB, member: Actor):
        stmt = select(ApprovalDelegation).where(ApprovalDelegation.tenant_id == member.tenant_id)
        if member.role != "admin":
            stmt = stmt.where(
                (ApprovalDelegation.delegator_id == member.id)
                | (ApprovalDelegation.delegate_id == member.id)
            )
        rows = list(db.scalars(stmt.order_by(ApprovalDelegation.created_at.desc()).limit(100)))
        member_ids = {uid for r in rows for uid in (r.delegator_id, r.delegate_id)}
        names = {
            m.id: (m.display_name or m.subject)
            for m in db.scalars(select(Member).where(Member.id.in_(member_ids)))
        } if member_ids else {}
        return [
            {
                "id": row.id,
                "delegator_id": row.delegator_id,
                "delegator_name": names.get(row.delegator_id),
                "delegate_id": row.delegate_id,
                "delegate_name": names.get(row.delegate_id),
                "workflow_id": row.workflow_id,
                "starts_at": utc_time(row.starts_at),
                "expires_at": utc_time(row.expires_at),
                "active": row.active,
                "created_at": utc_time(row.created_at),
            }
            for row in rows
        ]

    @router.post("/v1/agent/delegations", status_code=201)
    def create_delegation(payload: DelegationCreateRequest, db: DB, member: Actor):
        if member.role not in approver_roles(settings):
            raise HTTPException(403, "Only approvers can delegate approval authority")
        delegate_id = str(payload.delegate_id)
        if delegate_id == member.id:
            raise HTTPException(400, "Cannot delegate to yourself")
        delegate = db.get(Member, delegate_id)
        if not delegate or not delegate.active or delegate.tenant_id != member.tenant_id:
            raise HTTPException(404, "Delegate member not found")
        if payload.workflow_id and payload.workflow_id not in enabled_workflows(settings):
            raise HTTPException(404, "Workflow not found")
        now = utcnow()
        starts_at = payload.starts_at or now
        expires_at = payload.expires_at or (starts_at + timedelta(hours=payload.duration_hours))
        if expires_at <= starts_at:
            raise HTTPException(422, "Thời gian kết thúc phải sau thời gian bắt đầu")
        if expires_at <= now:
            raise HTTPException(422, "Thời gian kết thúc phải ở trong tương lai")
        row = ApprovalDelegation(
            tenant_id=member.tenant_id,
            delegator_id=member.id,
            delegate_id=delegate.id,
            workflow_id=payload.workflow_id,
            starts_at=starts_at,
            expires_at=expires_at,
            active=True,
        )
        db.add(row)
        db.flush()
        delegator_name = member.display_name or member.subject
        notify_delegation_created(db, row, delegator_name)
        db.commit()
        return {
            "id": row.id,
            "delegator_id": row.delegator_id,
            "delegator_name": delegator_name,
            "delegate_id": row.delegate_id,
            "delegate_name": delegate.display_name or delegate.subject,
            "workflow_id": row.workflow_id,
            "starts_at": utc_time(row.starts_at),
            "expires_at": utc_time(row.expires_at),
            "active": row.active,
            "created_at": utc_time(row.created_at),
        }

    @router.delete("/v1/agent/delegations/{delegation_id}")
    def revoke_delegation(delegation_id: UUID, db: DB, member: Actor):
        row = db.get(ApprovalDelegation, str(delegation_id))
        if not row or row.tenant_id != member.tenant_id or (
            row.delegator_id != member.id and member.role != "admin"
        ):
            raise HTTPException(404, "Delegation not found")
        row.active = False
        db.commit()
        return {"id": row.id, "active": False}

    @router.get("/v1/agent/notifications")
    def list_notifications(db: DB, member: Actor, status: str | None = None, limit: int = 50):
        if member.role not in {"admin", "operator"}:
            raise HTTPException(403, "Admin or operator role required")
        page_limit = min(200, max(1, limit))
        stmt = select(NotificationOutbox).where(NotificationOutbox.tenant_id == member.tenant_id)
        if status:
            stmt = stmt.where(NotificationOutbox.status == status)
        rows = list(db.scalars(
            stmt.order_by(NotificationOutbox.created_at.desc(), NotificationOutbox.id.desc()).limit(page_limit)
        ))
        return [
            {
                "id": row.id,
                "run_id": row.run_id,
                "event_type": row.event_type,
                "recipient_role": row.recipient_role,
                "recipient_id": row.recipient_id,
                "channel": row.channel,
                "status": row.status,
                "attempts": row.attempts,
                "last_error": row.last_error,
                "payload": row.payload,
                "created_at": utc_time(row.created_at),
                "sent_at": utc_time(row.sent_at) if row.sent_at else None,
            }
            for row in rows
        ]

    @router.get("/v1/agent/audit/export")
    def export_audit(
        db: DB,
        member: Actor,
        format: Literal["json", "csv"] = "json",
        workflow_id: str | None = None,
        limit: int = 500,
    ):
        if member.role not in {"admin", "operator"}:
            raise HTTPException(403, "Admin or operator role required")
        page_limit = min(2000, max(1, limit))
        stmt = (
            select(AuditEvent, AgentRun)
            .join(AgentRun, AgentRun.id == AuditEvent.run_id)
            .where(AuditEvent.tenant_id == member.tenant_id)
        )
        if workflow_id:
            stmt = stmt.where(AgentRun.workflow_id == workflow_id)
        rows = list(db.execute(
            stmt.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(page_limit)
        ))
        actor_ids = {event.actor_id for event, _ in rows if event.actor_id}
        names = {
            m.id: (m.display_name or m.subject)
            for m in db.scalars(select(Member).where(Member.id.in_(actor_ids)))
        } if actor_ids else {}

        records = [
            {
                "event_id": event.id,
                "created_at": utc_time(event.created_at).isoformat(),
                "run_id": run.id,
                "workflow_id": run.workflow_id,
                "run_status": run.status,
                "department": run.department,
                "action": event.action,
                "actor_id": event.actor_id,
                "actor_name": names.get(event.actor_id) if event.actor_id else None,
                "request_redacted": redact_text(run.request),
                "details": redact_dict(event.details),
            }
            for event, run in rows
        ]

        if format == "csv":
            buffer = io.StringIO()
            fieldnames = [
                "event_id", "created_at", "run_id", "workflow_id", "run_status",
                "department", "action", "actor_id", "actor_name", "request_redacted", "details",
            ]
            writer = csv.DictWriter(buffer, fieldnames=fieldnames)
            writer.writeheader()
            for rec in records:
                writer.writerow({
                    **rec,
                    "details": json.dumps(rec["details"], ensure_ascii=False) if rec["details"] else "",
                })
            return Response(
                content=buffer.getvalue(),
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": 'attachment; filename="agent-audit-export.csv"'},
            )
        return {"count": len(records), "items": records}

    @router.post("/v1/agent/housekeeping/run")
    def trigger_housekeeping(member: Actor):
        if member.role not in {"admin", "operator"}:
            raise HTTPException(403, "Admin or operator role required")
        return run_housekeeping(services)

    return router
