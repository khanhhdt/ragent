from dataclasses import dataclass
from typing import Callable

from pydantic import BaseModel

from ragent.contracts import Proposal, TicketProposal, WorkflowInput
from ragent.gateway import InvalidPurchase
from ragent.models import AgentRun, Member, Tenant
from ragent.observability import operation
from ragent.agent.sandbox import UnknownSKU


@dataclass(frozen=True)
class Tool:
    key: str
    version: int
    schema: type[BaseModel]
    receipt_field: str
    execute: Callable


@dataclass(frozen=True)
class Workflow:
    id: str
    version: int
    title: str
    input_schema: type[BaseModel]
    prepare: Callable
    tool: Tool
    approver_role: str = "manager"


def prepare_purchase(db, services, run: AgentRun, _requester: Member, data: WorkflowInput):
    tenant = db.get(Tenant, run.tenant_id, populate_existing=True)
    if services.settings.uses_external_llm and not tenant.allow_external_llm:
        return {"error": "tenant_provider_policy"}
    try:
        spec = services.gateway.purchase(data.request)
        with operation("tool_inventory"):
            inventory = services.sandbox.inventory(spec.sku)
    except (InvalidPurchase, UnknownSKU):
        return {"error": "invalid_purchase"}
    if spec.quantity > inventory.on_hand:
        return {"error": "insufficient_inventory"}
    return {"proposal": Proposal(**spec.model_dump(), inventory=inventory).model_dump()}


def prepare_ticket(db, services, _run, requester: Member, data: WorkflowInput):
    references = []
    if services.rag:
        chunks = services.rag.retrieve(db, requester, data.request, limit=3)
        references = list(dict.fromkeys(hit.version_id for hit in services.rag.hits(db, requester, chunks)))
    return {
        "proposal": TicketProposal(summary=data.request).model_dump(),
        "knowledge_versions": references,
    }


def create_order(services, tenant_id, execution_key, proposal):
    return services.sandbox.order(tenant_id, execution_key, proposal)


def create_ticket(services, tenant_id, execution_key, proposal):
    return services.sandbox.ticket(tenant_id, execution_key, proposal)


DEFINITIONS = (
    Workflow("purchase", 1, "Mua hàng", WorkflowInput, prepare_purchase,
             Tool("order", 1, Proposal, "order_id", create_order)),
    Workflow("it-ticket", 1, "Tạo ticket IT", WorkflowInput, prepare_ticket,
             Tool("ticket", 1, TicketProposal, "ticket_id", create_ticket)),
)
REGISTRY = {(item.id, item.version): item for item in DEFINITIONS}


def may_review(member: Member, run: AgentRun) -> bool:
    definition = REGISTRY.get((run.workflow_id, run.workflow_version))
    return bool(
        definition and member.active and member.role == definition.approver_role
        and member.tenant_id == run.tenant_id and member.department == run.department
        and member.id != run.requester_id
    )


def enabled_workflows(settings):
    # Pick the latest enabled version for new runs. In-flight runs resume their pinned version.
    return {
        item.id: item for item in sorted(DEFINITIONS, key=lambda entry: entry.version)
        if item.id in settings.enabled_workflows
    }
