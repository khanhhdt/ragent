from copy import deepcopy
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ragent.agent.execution import _record_run_metric, audit, reconcile_run
from ragent.agent.housekeeping import run_housekeeping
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
    may_review,
)
from ragent.contracts import AgentRequest, AgentRouteRequest, ApprovalRequest, JobAccepted, WorkflowPolicyUpdate
from ragent.gateway import heuristic_classify_workflow
from ragent.jobs import enqueue
from ragent.models import (
    AgentRun,
    Approval,
    AuditEvent,
    Document,
    DocumentVersion,
    Member,
    Tenant,
    ToolExecution,
    WorkflowPolicy,
    utc_time,
    utcnow,
)
from ragent.observability import AGENT_APPROVAL_WAIT
from ragent.security import permitted_versions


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

        approvals_by_key: dict[tuple[str, str], Approval] = {
            (item.run_id, item.action_key): item
            for item in db.scalars(select(Approval).where(Approval.run_id.in_(run_ids)))
        }
        executions_by_key: dict[tuple[str, str], ToolExecution] = {
            (item.run_id, item.action_key): item
            for item in db.scalars(select(ToolExecution).where(ToolExecution.run_id.in_(run_ids)))
        }
        audits_by_run: dict[str, list[AuditEvent]] = {run_id: [] for run_id in run_ids}
        member_ids: set[str] = {run.requester_id for run in runs}
        for approval in approvals_by_key.values():
            if approval.decided_by:
                member_ids.add(approval.decided_by)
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

        views: list[dict] = []
        for run in runs:
            definition = REGISTRY.get((run.workflow_id, run.workflow_version))
            action_key = definition.tool.key if definition else None
            approval = approvals_by_key.get((run.id, action_key)) if action_key else None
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
                "approval": {
                    "id": approval.id,
                    "proposal_hash": approval.proposal_hash,
                    "action_key": approval.action_key,
                    "expires_at": utc_time(approval.expires_at),
                    "decision": approval.decision,
                    "decided_by": approval.decided_by,
                    "decided_by_name": _member_label(approval.decided_by),
                    "decided_at": utc_time(approval.decided_at) if approval.decided_at else None,
                    "comment": approval.comment,
                } if approval else None,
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
        if not services.sandbox or not hasattr(services.sandbox, "catalog"):
            return []
        return [item.model_dump() for item in services.sandbox.catalog()]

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

    @router.get("/v1/agent/runs/{run_id}")
    def get_run(run_id: UUID, db: DB, member: Actor):
        expire_stale_approvals(db, member.tenant_id)
        run = db.get(AgentRun, str(run_id))
        if not run or run.tenant_id != member.tenant_id or (
            run.requester_id != member.id
            and not may_review(member, run)
            and member.role not in {"admin", "operator"}
        ):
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
            approval = db.scalar(select(Approval).where(
                Approval.run_id == run.id, Approval.action_key == definition.tool.key,
            ))
            if approval and not approval.decision and utc_time(approval.expires_at) <= utcnow():
                run.status = "expired"
                run.updated_at = utcnow()
                audit(db, run, "approval_expired")
                _record_run_metric(run.workflow_id, "expired")
                db.commit()
                raise HTTPException(409, "Approval already expired")
        if run.status not in {"queued", "pending_approval"}:
            raise HTTPException(409, "Only queued or pending approval runs can be cancelled")
        run.status = "cancelled"
        run.updated_at = utcnow()
        audit(db, run, "workflow_cancelled", member.id)
        _record_run_metric(run.workflow_id, "cancelled")
        db.commit()
        return run_view(db, run, member)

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

    @router.get("/v1/approvals")
    def approvals(
        db: DB,
        member: Actor,
        status: Literal["pending", "decided", "all"] = "pending",
    ):
        if member.role not in approver_roles(settings):
            raise HTTPException(403, "Approver role required")
        expire_stale_approvals(db, member.tenant_id)
        now = utcnow()
        stmt = (
            select(AgentRun)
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

        candidates = list(db.scalars(stmt.limit(100)))
        if status == "pending":
            visible = [run for run in candidates if may_review(member, run)][:50]
        else:
            decided_by_me = set(db.scalars(
                select(Approval.run_id).where(
                    Approval.run_id.in_([run.id for run in candidates]),
                    Approval.decided_by == member.id,
                )
            )) if candidates else set()
            visible = [
                run for run in candidates
                if may_review(member, run) or run.id in decided_by_me
            ][:50]
        return run_views(db, visible, member)

    @router.post("/v1/approvals/{approval_id}/decision", status_code=202, response_model=JobAccepted)
    def decide(approval_id: UUID, payload: ApprovalRequest, db: DB, member: Actor):
        if member.role not in approver_roles(settings):
            raise HTTPException(403, "Approver role required")
        run = db.scalar(select(AgentRun).join(Approval, Approval.run_id == AgentRun.id).where(
            Approval.id == str(approval_id),
            AgentRun.tenant_id == member.tenant_id,
            AgentRun.requester_id != member.id,
        ).with_for_update(of=AgentRun))
        if not run or not may_review(member, run):
            raise HTTPException(404, "Approval not found")
        approval = db.get(Approval, str(approval_id))
        if approval.action_key != REGISTRY[(run.workflow_id, run.workflow_version)].tool.key:
            raise HTTPException(404, "Approval not found")
        if approval.proposal_hash != payload.proposal_hash:
            raise HTTPException(409, "Proposal changed")
        if approval.decision:
            if approval.decision != payload.decision:
                raise HTTPException(409, "A decision already exists")
            return JobAccepted(id=run.id, status=run.status)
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
        approval.decision = payload.decision
        approval.decided_by = member.id
        approval.decided_at = now
        approval.comment = payload.comment
        run.status = "approved" if payload.decision == "approve" else "rejected_pending"
        run.updated_at = now
        audit(db, run, f"decision_{payload.decision}", member.id)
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
        row.updated_by = member.id
        row.updated_at = now
        db.commit()
        return _policy_view(workflow_id, row)

    @router.post("/v1/agent/housekeeping/run")
    def trigger_housekeeping(member: Actor):
        if member.role not in {"admin", "operator"}:
            raise HTTPException(403, "Admin or operator role required")
        return run_housekeeping(services)

    return router
