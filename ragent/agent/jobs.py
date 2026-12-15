import logging

from sqlalchemy import select

from ragent.agent.execution import (
    _build_and_invoke_graph,
    _record_run_metric,
    _upsert_tool_execution,
    advance_workflow,
    apply_workflow_state,
    audit,
    latest_approval,
)
from ragent.agent.notifications import enqueue_notification
from ragent.agent.workflows import REGISTRY, TerminalWorkflowError, is_workflow_enabled
from ragent.models import AgentRun, Approval, Job, Member, utc_time, utcnow

logger = logging.getLogger("ragent")
ACTIVE_WORKFLOW_STATUSES = {"queued", "running", "pending_approval", "approved", "rejected_pending"}


def workflow(db, services, job: Job):
    run = db.scalar(select(AgentRun).where(
        AgentRun.id == job.target_id, AgentRun.tenant_id == job.tenant_id,
    ).with_for_update())
    if run and run.status in ACTIVE_WORKFLOW_STATUSES:
        advance_workflow(db, run, services)


def workflow_detached(services, job_id: str, tenant_id: str, target_id: str, attempts: int):
    # Step 1: Short transaction to inspect eligibility, pre-checks, and snapshot immutable fields.
    run_snapshot = None
    approval_decision = None
    with services.sessions.begin() as db:
        job = db.scalar(select(Job).where(Job.id == job_id).with_for_update())
        if not job or job.status != "running" or job.attempts != attempts:
            return
        run = db.scalar(select(AgentRun).where(
            AgentRun.id == target_id, AgentRun.tenant_id == tenant_id,
        ).with_for_update())
        if not run or run.status not in ACTIVE_WORKFLOW_STATUSES:
            job.status = "succeeded"
            job.locked_until = None
            return

        definition = REGISTRY.get((run.workflow_id, run.workflow_version))
        if not definition or not is_workflow_enabled(db, services.settings, run.tenant_id, run.workflow_id):
            run.status = "denied"
            run.result = {"code": "workflow_unavailable", "detail": "Quy trình này hiện không được bật."}
            run.updated_at = utcnow()
            audit(db, run, "workflow_unavailable")
            _record_run_metric(run.workflow_id, "denied")
            job.status = "succeeded"
            job.locked_until = None
            return

        requester = db.get(Member, run.requester_id, populate_existing=True)
        if (
            not requester or not requester.active
            or requester.tenant_id != run.tenant_id or requester.department != run.department
        ):
            run.status = "denied"
            run.result = {"code": "requester_access_revoked", "detail": "Quyền truy cập của người yêu cầu đã bị thu hồi."}
            run.updated_at = utcnow()
            audit(db, run, "requester_access_revoked")
            _record_run_metric(run.workflow_id, "denied")
            job.status = "succeeded"
            job.locked_until = None
            return

        approval = latest_approval(db, run.id, definition.tool.key)
        if (
            run.status == "pending_approval"
            and approval is not None
            and not approval.decision
            and utc_time(approval.expires_at) <= utcnow()
        ):
            run.status = "expired"
            run.updated_at = utcnow()
            audit(db, run, "approval_expired")
            _record_run_metric(run.workflow_id, "expired")
            job.status = "succeeded"
            job.locked_until = None
            return

        approval_decision = (
            approval.decision if (approval and approval.decision in {"approve", "reject"}) else None
        )
        run_snapshot = {
            "id": run.id,
            "tenant_id": run.tenant_id,
            "requester_id": run.requester_id,
            "department": run.department,
            "request": run.request,
            "workflow_id": run.workflow_id,
            "workflow_version": run.workflow_version,
            "workflow_input": run.workflow_input,
        }

    # Step 2: Run LangGraph (LLM / RAG / Sandbox HTTP I/O) outside any write lock or long DB transaction.
    state = _build_and_invoke_graph(services, run_snapshot, approval_decision)

    # Step 3: Short fenced transaction to commit state transition, approval/receipt, audit, and job completion.
    with services.sessions.begin() as db:
        job = db.scalar(select(Job).where(Job.id == job_id).with_for_update())
        if not job or job.status != "running" or job.attempts != attempts:
            logger.warning(
                "workflow_fence_lost job_id=%s target_id=%s expected_attempt=%s actual_status=%s actual_attempt=%s",
                job_id, target_id, attempts, getattr(job, "status", None), getattr(job, "attempts", None),
            )
            return
        run = db.scalar(select(AgentRun).where(
            AgentRun.id == target_id, AgentRun.tenant_id == tenant_id,
        ).with_for_update())
        if not run:
            job.status = "succeeded"
            job.locked_until = None
            return
        # Respect a concurrent requester cancellation if no external tool execution occurred.
        if run.status == "cancelled" and not state.get("result"):
            job.status = "succeeded"
            job.locked_until = None
            return
        apply_workflow_state(db, run, services, state)
        job.status = "succeeded"
        job.locked_until = None


def mark_workflow_failed(db, job: Job, error: Exception | None = None, *, settings=None):
    run = db.scalar(select(AgentRun).where(
        AgentRun.id == job.target_id, AgentRun.tenant_id == job.tenant_id,
    ).with_for_update())
    if not run:
        return
    now = utcnow()
    if isinstance(error, TerminalWorkflowError):
        needs_recon = error.needs_reconciliation
        run.status = "needs_reconciliation" if needs_recon else "failed"
        run.result = {"code": error.code, "detail": str(error)[:400]}
    else:
        run.status = "needs_reconciliation" if run.status == "approved" else "failed"
        run.result = {
            "code": "workflow_retries_exhausted",
            "detail": (
                "Không nhận được xác nhận sau nhiều lần thử lại; cần quản trị viên đối soát với hệ thống đích."
                if run.status == "needs_reconciliation"
                else "Quy trình thất bại sau khi hết số lần thử lại."
            ),
        }
    run.updated_at = now
    if run.status == "needs_reconciliation":
        definition = REGISTRY.get((run.workflow_id, run.workflow_version))
        if definition:
            approval = latest_approval(db, run.id, definition.tool.key)
            if approval:
                _upsert_tool_execution(
                    db,
                    run.id,
                    definition.tool.key,
                    definition.tool.version,
                    approval.proposal_hash,
                    run.status,
                    receipt=None,
                )
        enqueue_notification(
            db,
            run,
            "needs_reconciliation",
            {"result": run.result},
            recipient_role="admin",
            settings=settings,
        )
    audit(db, run, run.status, details={"code": (run.result or {}).get("code")})
    _record_run_metric(run.workflow_id, run.status)
