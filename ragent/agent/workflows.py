from dataclasses import dataclass
from typing import Callable

from pydantic import BaseModel

from ragent.agent.sandbox import UnknownSKU
from ragent.contracts import Proposal, TicketProposal, WorkflowInput
from ragent.gateway import GatewayUnavailable, InvalidPurchase, heuristic_triage_ticket
from ragent.models import AgentRun, Member, Tenant
from ragent.observability import operation
from ragent.rag.retrieval import RetrievalUnavailable, _quote_matches_chunk


class TerminalWorkflowError(RuntimeError):
    """Non-retryable workflow error that should not be retried by the job worker."""

    def __init__(self, message: str, *, code: str = "workflow_terminal_error", needs_reconciliation: bool = False):
        super().__init__(message)
        self.code = code
        self.needs_reconciliation = needs_reconciliation


@dataclass(frozen=True)
class PolicyDecision:
    require_approval: bool
    approver_role: str
    reason: str

    def to_dict(self) -> dict:
        return {
            "require_approval": self.require_approval,
            "approver_role": self.approver_role,
            "reason": self.reason,
        }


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
    description: str = ""
    placeholder: str = ""
    policy: Callable | None = None


def purchase_policy(settings, proposal: dict) -> PolicyDecision:
    inventory = proposal.get("inventory") or {}
    total_cents = int(proposal.get("quantity", 0)) * int(inventory.get("unit_price_cents", 0))
    if settings.agent_auto_approve_max_cents > 0 and 0 < total_cents <= settings.agent_auto_approve_max_cents:
        return PolicyDecision(
            require_approval=False,
            approver_role="manager",
            reason="auto_approved_within_limit",
        )
    if settings.agent_escalation_threshold_cents > 0 and total_cents >= settings.agent_escalation_threshold_cents:
        return PolicyDecision(
            require_approval=True,
            approver_role="admin",
            reason="escalated_high_value",
        )
    return PolicyDecision(
        require_approval=True,
        approver_role="manager",
        reason="standard_approval",
    )


def evaluate_policy(definition: Workflow, settings, proposal: dict) -> PolicyDecision:
    if definition.policy is not None:
        return definition.policy(settings, proposal)
    return PolicyDecision(
        require_approval=True,
        approver_role=definition.approver_role,
        reason="standard_approval",
    )


def _fetch_catalog_best_effort(services) -> list[dict]:
    if not services.sandbox or not hasattr(services.sandbox, "catalog"):
        return []
    try:
        return [item.model_dump() for item in services.sandbox.catalog()]
    except Exception:
        return []


def _retrieve_policy_references(db, services, requester: Member, query: str) -> tuple[list[str], list[dict]]:
    if not services.rag:
        return [], []
    try:
        chunks = services.rag.retrieve(db, requester, query, limit=3)
        hits = services.rag.hits(db, requester, chunks)
    except RetrievalUnavailable:
        return [], []
    versions = list(dict.fromkeys(hit.version_id for hit in hits))
    refs = [
        {
            "version_id": hit.version_id,
            "document_id": hit.document_id,
            "title": hit.title,
            "page": hit.page,
            "excerpt": hit.text[:280].strip(),
            "url": f"/v1/documents/{hit.document_id}/versions/{hit.version_id}/content",
        }
        for hit in hits[:3]
    ]
    return versions, refs


def prepare_purchase(db, services, run: AgentRun, requester: Member, data: WorkflowInput):
    tenant = db.get(Tenant, run.tenant_id, populate_existing=True)
    if services.settings.uses_external_llm and (not tenant or not tenant.allow_external_llm):
        return {
            "error": "tenant_provider_policy",
            "error_detail": "Chính sách tenant không cho phép gọi mô hình LLM bên ngoài.",
        }
    catalog = _fetch_catalog_best_effort(services)
    try:
        try:
            spec = services.gateway.purchase(data.request, catalog=catalog)
        except TypeError:
            spec = services.gateway.purchase(data.request)
        with operation("tool_inventory"):
            inventory = services.sandbox.inventory(spec.sku)
    except InvalidPurchase:
        available = ", ".join(item["sku"] for item in catalog) if catalog else "LAP-100, MON-200, KEY-300"
        return {
            "error": "invalid_purchase",
            "error_detail": f"Chưa xác định được mã sản phẩm (SKU) hoặc số lượng (1–100). Các SKU hiện có: {available}.",
        }
    except UnknownSKU:
        available = ", ".join(item["sku"] for item in catalog) if catalog else "LAP-100, MON-200, KEY-300"
        return {
            "error": "invalid_purchase",
            "error_detail": f"Mã sản phẩm '{spec.sku}' không tồn tại trong kho. Các SKU hiện có: {available}.",
        }
    if spec.quantity > inventory.on_hand:
        return {
            "error": "insufficient_inventory",
            "error_detail": (
                f"Tồn kho hiện chỉ còn {inventory.on_hand} sản phẩm {spec.sku}, "
                f"không đủ cho số lượng yêu cầu ({spec.quantity})."
            ),
            "error_meta": {
                "sku": spec.sku,
                "requested": spec.quantity,
                "on_hand": inventory.on_hand,
            },
        }
    proposal = Proposal(**spec.model_dump(), inventory=inventory).model_dump()
    definition = REGISTRY[(run.workflow_id, run.workflow_version)]
    policy = evaluate_policy(definition, services.settings, proposal)
    knowledge_versions, policy_refs = _retrieve_policy_references(
        db, services, requester, f"chính sách mua hàng purchase policy {spec.sku} {data.request}",
    )
    analysis: dict = {
        "kind": "purchase",
        "policy": policy.to_dict(),
        "total_cents": spec.quantity * inventory.unit_price_cents,
        "currency": inventory.currency,
    }
    if policy_refs:
        analysis["policy_references"] = policy_refs
    return {
        "proposal": proposal,
        "knowledge_versions": knowledge_versions,
        "analysis": analysis,
        "auto_approved": not policy.require_approval,
    }


def prepare_ticket(db, services, run: AgentRun, requester: Member, data: WorkflowInput):
    chunks = []
    hits = []
    references: list[str] = []
    if services.rag:
        try:
            chunks = services.rag.retrieve(db, requester, data.request, limit=3)
            hits = services.rag.hits(db, requester, chunks)
            references = list(dict.fromkeys(hit.version_id for hit in hits))
        except RetrievalUnavailable:
            chunks = []
            hits = []
            references = []

    tenant = db.get(Tenant, run.tenant_id, populate_existing=True)
    external_blocked = services.settings.uses_external_llm and (not tenant or not tenant.allow_external_llm)
    if external_blocked or not hasattr(services.gateway, "triage_ticket"):
        triage = heuristic_triage_ticket(data.request, chunks)
    else:
        try:
            triage = services.gateway.triage_ticket(data.request, chunks)
        except GatewayUnavailable:
            triage = heuristic_triage_ticket(data.request, chunks)

    chunk_by_id = {chunk.id: chunk for chunk in chunks}
    hit_by_chunk_id = {hit.chunk_id: hit for hit in hits}
    grounded_hints: list[dict] = []
    seen_quotes: set[str] = set()
    for citation in triage.citations:
        chunk = chunk_by_id.get(citation.source_id)
        hit = hit_by_chunk_id.get(citation.source_id)
        if not chunk or not hit:
            continue
        if not _quote_matches_chunk(citation.quote, chunk.text):
            continue
        norm_key = citation.quote.strip().casefold()
        if norm_key in seen_quotes:
            continue
        seen_quotes.add(norm_key)
        grounded_hints.append({
            "version_id": hit.version_id,
            "document_id": hit.document_id,
            "title": hit.title,
            "page": hit.page,
            "quote": citation.quote.strip(),
            "url": f"/v1/documents/{hit.document_id}/versions/{hit.version_id}/content",
        })

    definition = REGISTRY[(run.workflow_id, run.workflow_version)]
    proposal = TicketProposal(summary=data.request).model_dump()
    policy = evaluate_policy(definition, services.settings, proposal)
    analysis: dict = {
        "kind": "it-ticket",
        "category": triage.category,
        "priority": triage.priority,
        "policy": policy.to_dict(),
    }
    if grounded_hints:
        # Only expose suggested troubleshooting steps when backed by verified verbatim RAG citations.
        analysis["suggested_steps"] = [step.strip() for step in triage.suggested_steps if step.strip()][:4]
        analysis["grounded_hints"] = grounded_hints

    return {
        "proposal": proposal,
        "knowledge_versions": references,
        "analysis": analysis,
        "auto_approved": not policy.require_approval,
    }


def create_order(services, tenant_id, execution_key, proposal):
    return services.sandbox.order(tenant_id, execution_key, proposal)


def create_ticket(services, tenant_id, execution_key, proposal):
    return services.sandbox.ticket(tenant_id, execution_key, proposal)


DEFINITIONS = (
    Workflow(
        id="purchase",
        version=1,
        title="Mua hàng",
        input_schema=WorkflowInput,
        prepare=prepare_purchase,
        tool=Tool("order", 1, Proposal, "order_id", create_order),
        approver_role="manager",
        description="Trích xuất SKU/số lượng, kiểm tra tồn kho & chính sách mua sắm, gửi duyệt và tạo đơn.",
        placeholder="Ví dụ: Mua 2 máy LAP-100 cho nhóm vận hành",
        policy=purchase_policy,
    ),
    Workflow(
        id="it-ticket",
        version=1,
        title="Tạo ticket IT",
        input_schema=WorkflowInput,
        prepare=prepare_ticket,
        tool=Tool("ticket", 1, TicketProposal, "ticket_id", create_ticket),
        approver_role="manager",
        description="Phân loại sự cố, gợi ý tự xử lý từ tài liệu IT nội bộ theo quyền ACL và mở ticket có duyệt.",
        placeholder="Ví dụ: Máy tính không kết nối được VPN nội bộ",
    ),
)
REGISTRY = {(item.id, item.version): item for item in DEFINITIONS}


def required_approver_role(run: AgentRun) -> str | None:
    definition = REGISTRY.get((run.workflow_id, run.workflow_version))
    if not definition:
        return None
    if isinstance(run.analysis, dict):
        policy = run.analysis.get("policy")
        if isinstance(policy, dict) and isinstance(policy.get("approver_role"), str):
            return policy["approver_role"]
    return definition.approver_role


def approver_roles(settings=None) -> set[str]:
    roles = {item.approver_role for item in REGISTRY.values()}
    if settings is not None and getattr(settings, "agent_escalation_threshold_cents", 0) > 0:
        roles.add("admin")
    else:
        # Escalated runs may already exist in DB even if threshold changed later.
        roles.add("admin")
    return roles


def may_review(member: Member, run: AgentRun) -> bool:
    role = required_approver_role(run)
    if not role or not member.active or member.tenant_id != run.tenant_id or member.id == run.requester_id:
        return False
    if member.role != role:
        return False
    # Escalated admin approvals span departments within the tenant; manager approvals stay in-department.
    if role != "admin" and member.department != run.department:
        return False
    return True


def enabled_workflows(settings):
    # Pick the latest enabled version for new runs. In-flight runs resume their pinned version.
    return {
        item.id: item for item in sorted(DEFINITIONS, key=lambda entry: entry.version)
        if item.id in settings.enabled_workflows
    }
