from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ragent.agent.execution import audit
from ragent.agent.workflows import REGISTRY, enabled_workflows, may_review
from ragent.contracts import AgentRequest, ApprovalRequest, JobAccepted
from ragent.jobs import enqueue
from ragent.models import AgentRun, Approval, AuditEvent, Document, DocumentVersion, Member, utc_time, utcnow
from ragent.security import permitted_versions


def create_router(settings, DB, Actor, throttle) -> APIRouter:
    router = APIRouter()

    def run_view(db: Session, run: AgentRun, member: Member):
        definition = REGISTRY.get((run.workflow_id, run.workflow_version))
        approval = db.scalar(select(Approval).where(
            Approval.run_id == run.id, Approval.action_key == definition.tool.key,
        )) if definition else None
        knowledge = []
        if run.requester_id == member.id and settings.rag_enabled and run.knowledge_versions:
            allowed = permitted_versions(db, member, run.knowledge_versions, active_only=True)
            rows = db.execute(
                select(DocumentVersion.id, Document.id, Document.title)
                .join(Document, Document.id == DocumentVersion.document_id)
                .where(DocumentVersion.id.in_(allowed))
            )
            knowledge = [
                {"title": title, "url": f"/v1/documents/{doc}/versions/{version}/content"}
                for version, doc, title in rows
            ]
        return {
            "id": run.id, "status": run.status, "request": run.request, "workflow_id": run.workflow_id,
            "workflow_version": run.workflow_version, "proposal": run.proposal, "result": run.result,
            "knowledge": knowledge,
            "approval": {"id": approval.id, "proposal_hash": approval.proposal_hash,
                         "action_key": approval.action_key, "expires_at": utc_time(approval.expires_at),
                         "decision": approval.decision} if approval else None,
        }

    @router.get("/v1/agent/workflows")
    def workflow_list(_member: Actor):
        return [{"id": item.id, "version": item.version, "title": item.title,
                 "input_schema": item.input_schema.model_json_schema()}
                for item in enabled_workflows(settings).values()]

    @router.post("/v1/agent/runs", status_code=202, response_model=JobAccepted)
    def create_run(payload: AgentRequest, db: DB, member: Actor):
        throttle(member, "agent", 10)
        workflow = enabled_workflows(settings).get(payload.workflow_id or "purchase")
        if not workflow:
            raise HTTPException(404, "Workflow is unavailable")
        try:
            inputs = workflow.input_schema.model_validate(
                payload.input if payload.input is not None else {"request": payload.request}
            )
        except ValidationError as error:
            raise HTTPException(422, error.errors(include_input=False, include_context=False)) from None
        run = AgentRun(
            tenant_id=member.tenant_id, requester_id=member.id, department=member.department,
            request=inputs.request, workflow_id=workflow.id, workflow_version=workflow.version,
            workflow_input=inputs.model_dump(mode="json"),
        )
        db.add(run)
        db.flush()
        audit(db, run, "run_created", member.id)
        enqueue(db, member.tenant_id, "workflow", run.id)
        db.commit()
        return JobAccepted(id=run.id, status=run.status)

    @router.get("/v1/agent/runs")
    def list_runs(db: DB, member: Actor, status: str | None = None, limit: int = 50):
        page_limit = min(100, max(1, limit))
        created = (
            select(
                AuditEvent.run_id.label("run_id"),
                func.min(AuditEvent.created_at).label("created_at"),
            )
            .where(AuditEvent.tenant_id == member.tenant_id)
            .group_by(AuditEvent.run_id)
            .subquery()
        )
        stmt = (
            select(AgentRun)
            .outerjoin(created, created.c.run_id == AgentRun.id)
            .where(AgentRun.tenant_id == member.tenant_id, AgentRun.requester_id == member.id)
        )
        if status:
            stmt = stmt.where(AgentRun.status == status)
        runs = list(db.scalars(
            stmt.order_by(created.c.created_at.desc(), AgentRun.id.desc()).limit(page_limit)
        ))
        return [run_view(db, run, member) for run in runs]

    @router.get("/v1/agent/runs/{run_id}")
    def get_run(run_id: UUID, db: DB, member: Actor):
        run = db.get(AgentRun, str(run_id))
        if not run or run.tenant_id != member.tenant_id or (
            run.requester_id != member.id and not may_review(member, run)
        ):
            raise HTTPException(404, "Run not found")
        return run_view(db, run, member)

    @router.get("/v1/approvals")
    def approvals(db: DB, member: Actor):
        if member.role not in {item.approver_role for item in REGISTRY.values()}:
            raise HTTPException(403, "Approver role required")
        runs = db.scalars(select(AgentRun).where(
            AgentRun.tenant_id == member.tenant_id, AgentRun.department == member.department,
            AgentRun.requester_id != member.id, AgentRun.status == "pending_approval",
        ).order_by(AgentRun.id).limit(50))
        return [run_view(db, run, member) for run in runs if may_review(member, run)]

    @router.post("/v1/approvals/{approval_id}/decision", status_code=202, response_model=JobAccepted)
    def decide(approval_id: UUID, payload: ApprovalRequest, db: DB, member: Actor):
        if member.role not in {item.approver_role for item in REGISTRY.values()}:
            raise HTTPException(403, "Approver role required")
        run = db.scalar(select(AgentRun).join(Approval, Approval.run_id == AgentRun.id).where(
            Approval.id == str(approval_id), AgentRun.tenant_id == member.tenant_id,
            AgentRun.department == member.department, AgentRun.requester_id != member.id,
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
        if utc_time(approval.expires_at) <= utcnow():
            raise HTTPException(409, "Approval expired")
        if run.status != "pending_approval":
            raise HTTPException(409, "Run is not awaiting approval")
        approval.decision = payload.decision
        approval.decided_by = member.id
        approval.decided_at = utcnow()
        run.status = "approved" if payload.decision == "approve" else "rejected_pending"
        audit(db, run, f"decision_{payload.decision}", member.id)
        enqueue(db, member.tenant_id, "workflow", run.id)
        db.commit()
        return JobAccepted(id=run.id, status=run.status)

    return router
