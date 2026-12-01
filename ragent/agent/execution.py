from datetime import timedelta
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select

from ragent.models import AgentRun, Approval, AuditEvent, Member, ToolExecution, utc_time, utcnow
from ragent.observability import operation
from ragent.agent.sandbox import payload_hash
from ragent.agent.workflows import REGISTRY, may_review


class WorkflowState(TypedDict, total=False):
    request: str
    proposal: dict
    approved: bool
    knowledge_versions: list
    result: dict
    error: str


def audit(db, run: AgentRun, action: str, actor_id: str | None = None):
    db.add(AuditEvent(tenant_id=run.tenant_id, run_id=run.id, action=action, actor_id=actor_id))


def advance_workflow(db, run: AgentRun, services):
    definition = REGISTRY.get((run.workflow_id, run.workflow_version))
    if not definition or run.workflow_id not in services.settings.enabled_workflows:
        run.status = "denied"
        run.result = {"code": "workflow_unavailable"}
        audit(db, run, "workflow_unavailable")
        return
    tool = definition.tool
    requester = db.get(Member, run.requester_id, populate_existing=True)
    if (
        not requester or not requester.active
        or requester.tenant_id != run.tenant_id or requester.department != run.department
    ):
        run.status = "denied"
        audit(db, run, "requester_access_revoked")
        return
    approval = db.scalar(select(Approval).where(
        Approval.run_id == run.id, Approval.action_key == tool.key,
    ))

    def prepare(state: WorkflowState):
        payload = definition.input_schema.model_validate(run.workflow_input or {"request": state["request"]})
        return definition.prepare(db, services, run, requester, payload)

    def approval_gate(state: WorkflowState):
        return {"approved": interrupt({"proposal_hash": payload_hash(state["proposal"])}) == "approve"}

    def execute(state: WorkflowState):
        db.refresh(requester)
        reviewer = db.get(Member, approval.decided_by, populate_existing=True) if approval else None
        if (
            not approval or approval.decision != "approve"
            or utc_time(approval.expires_at) <= utcnow()
            or payload_hash(state["proposal"]) != approval.proposal_hash
            or not requester.active or requester.tenant_id != run.tenant_id
            or requester.department != run.department
            or not reviewer or not may_review(reviewer, run)
        ):
            return {"error": "approval_invalid"}
        existing = db.get(ToolExecution, (run.id, tool.key))
        if existing and existing.status == "succeeded":
            if existing.payload_hash != approval.proposal_hash or existing.tool_version != tool.version:
                raise RuntimeError("Stored receipt does not match approved action")
            return {"result": existing.receipt}
        with operation(f"tool_{tool.key}"):
            receipt = tool.execute(
                services, run.tenant_id, run.id, tool.schema.model_validate(state["proposal"]),
            )
        if receipt.get("payload_hash") != approval.proposal_hash or not receipt.get(tool.receipt_field):
            raise RuntimeError("Invalid connector receipt")
        return {"result": {tool.receipt_field: receipt[tool.receipt_field]}}

    workflow = StateGraph(WorkflowState)
    workflow.add_node("prepare", prepare)
    workflow.add_node("approval", approval_gate)
    # The purchase node retains its name so deployed v1 checkpoints are resumable.
    workflow.add_node(tool.key, execute)
    workflow.add_edge(START, "prepare")
    workflow.add_conditional_edges("prepare", lambda state: END if state.get("error") else "approval")
    workflow.add_conditional_edges("approval", lambda state: tool.key if state["approved"] else END)
    workflow.add_edge(tool.key, END)
    graph = workflow.compile(checkpointer=services.checkpointer)
    config = {"configurable": {"thread_id": f"{run.tenant_id}:{run.id}"}, "recursion_limit": 8}
    snapshot = graph.get_state(config)
    suspended = any(task.interrupts for task in snapshot.tasks)
    if not snapshot.values:
        state = graph.invoke({"request": run.request}, config, durability="sync")
    elif suspended and approval and approval.decision:
        state = graph.invoke(Command(resume=approval.decision), config, durability="sync")
    elif snapshot.next and not suspended:
        state = graph.invoke(None, config, durability="sync")
    else:
        state = snapshot.values

    run.knowledge_versions = state.get("knowledge_versions", [])
    if error := state.get("error"):
        run.status = "denied" if error in {"approval_invalid", "tenant_provider_policy"} else "failed"
        run.result = {"code": error}
        audit(db, run, error)
    elif state.get("result"):
        run.status = "succeeded"
        run.result = state["result"]
        if not db.get(ToolExecution, (run.id, tool.key)):
            db.add(ToolExecution(
                run_id=run.id, action_key=tool.key, tool_version=tool.version, execution_key=run.id,
                payload_hash=approval.proposal_hash, status="succeeded", receipt=state["result"],
            ))
        audit(db, run, f"{tool.key}_created")
    elif state.get("approved") is False:
        run.status = "rejected"
        audit(db, run, "workflow_rejected")
    elif proposal := state.get("proposal"):
        run.proposal = proposal
        run.status = "pending_approval"
        if approval is None:
            db.add(Approval(
                run_id=run.id, action_key=tool.key, proposal_hash=payload_hash(proposal),
                expires_at=utcnow() + timedelta(seconds=services.settings.approval_ttl_seconds),
            ))
            audit(db, run, "approval_requested")
    else:
        raise RuntimeError("Workflow finished without a result or an approval checkpoint")
