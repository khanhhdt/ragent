from sqlalchemy import select

from ragent.agent.execution import advance_workflow, audit
from ragent.agent.workflows import REGISTRY
from ragent.models import AgentRun, Approval, Job, ToolExecution


def workflow(db, services, job: Job):
    run = db.scalar(select(AgentRun).where(
        AgentRun.id == job.target_id, AgentRun.tenant_id == job.tenant_id,
    ).with_for_update())
    if run and run.status in {"queued", "pending_approval", "approved", "rejected_pending"}:
        advance_workflow(db, run, services)


def mark_workflow_failed(db, job: Job):
    run = db.get(AgentRun, job.target_id)
    if run:
        run.status = "needs_reconciliation" if run.status == "approved" else "failed"
        run.result = {"code": "workflow_retries_exhausted"}
        if run.status == "needs_reconciliation":
            definition = REGISTRY.get((run.workflow_id, run.workflow_version))
            if definition and not db.get(ToolExecution, (run.id, definition.tool.key)):
                approval = db.scalar(select(Approval).where(
                    Approval.run_id == run.id, Approval.action_key == definition.tool.key,
                ))
                if approval:
                    db.add(ToolExecution(
                        run_id=run.id, action_key=definition.tool.key,
                        tool_version=definition.tool.version, execution_key=run.id,
                        payload_hash=approval.proposal_hash, status=run.status,
                    ))
        audit(db, run, run.status)
