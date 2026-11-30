from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select

from ragent.contracts import Proposal
from ragent.gateway import InvalidPurchase
from ragent.models import AgentRun, Approval, AuditEvent, Member, Tenant
from ragent.observability import operation
from ragent.sandbox import UnknownSKU, payload_hash


class PurchaseState(TypedDict, total=False):
    request: str
    proposal: dict
    approved: bool
    result: dict
    error: str


def audit(db, run: AgentRun, action: str, actor_id: str | None = None):
    db.add(AuditEvent(tenant_id=run.tenant_id, run_id=run.id, action=action, actor_id=actor_id))


def advance_purchase(db, run: AgentRun, services):
    requester = db.get(Member, run.requester_id, populate_existing=True)
    if not requester or not requester.active or requester.department != run.department:
        run.status = "denied"
        audit(db, run, "requester_access_revoked")
        return
    approval = db.scalar(select(Approval).where(Approval.run_id == run.id))

    def prepare(state: PurchaseState):
        tenant = db.get(Tenant, run.tenant_id, populate_existing=True)
        if services.settings.llm_mode == "api" and not tenant.allow_external_llm:
            return {"error": "tenant_provider_policy"}
        try:
            spec = services.gateway.purchase(state["request"])
            with operation("tool_inventory"):
                inventory = services.sandbox.inventory(spec.sku)
        except (InvalidPurchase, UnknownSKU):
            return {"error": "invalid_purchase"}
        if spec.quantity > inventory.on_hand:
            return {"error": "insufficient_inventory"}
        return {"proposal": Proposal(**spec.model_dump(), inventory=inventory).model_dump()}

    def approval_gate(state: PurchaseState):
        return {"approved": interrupt({"proposal_hash": payload_hash(state["proposal"])}) == "approve"}

    def create_order(state: PurchaseState):
        reviewer = db.get(Member, approval.decided_by, populate_existing=True) if approval else None
        if (
            not approval or approval.decision != "approve"
            or payload_hash(state["proposal"]) != approval.proposal_hash
            or not reviewer or not reviewer.active or reviewer.role != "manager"
            or reviewer.tenant_id != run.tenant_id or reviewer.department != run.department
            or reviewer.id == run.requester_id
        ):
            return {"error": "approval_invalid"}
        with operation("tool_create_order"):
            receipt = services.sandbox.order(
                run.tenant_id, run.id, Proposal.model_validate(state["proposal"]),
            )
        if receipt.get("payload_hash") != approval.proposal_hash or not receipt.get("order_id"):
            raise RuntimeError("Invalid sandbox receipt")
        return {"result": {"order_id": receipt["order_id"]}}

    workflow = StateGraph(PurchaseState)
    workflow.add_node("prepare", prepare)
    workflow.add_node("approval", approval_gate)
    workflow.add_node("order", create_order)
    workflow.add_edge(START, "prepare")
    workflow.add_conditional_edges("prepare", lambda state: END if state.get("error") else "approval")
    workflow.add_conditional_edges("approval", lambda state: "order" if state["approved"] else END)
    workflow.add_edge("order", END)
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

    if error := state.get("error"):
        run.status = "denied" if error in {"approval_invalid", "tenant_provider_policy"} else "failed"
        run.result = {"code": error}
        audit(db, run, error)
    elif state.get("result"):
        run.status = "succeeded"
        run.result = state["result"]
        audit(db, run, "order_created")
    elif state.get("approved") is False:
        run.status = "rejected"
        audit(db, run, "workflow_rejected")
    elif proposal := state.get("proposal"):
        run.proposal = proposal
        run.status = "pending_approval"
        if approval is None:
            db.add(Approval(run_id=run.id, proposal_hash=payload_hash(proposal)))
            audit(db, run, "approval_requested")
    else:
        raise RuntimeError("Workflow finished without a result or an approval checkpoint")
