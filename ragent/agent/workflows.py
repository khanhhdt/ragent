import re
from dataclasses import dataclass
from typing import Callable

from pydantic import BaseModel
from sqlalchemy import exists, select

from ragent.agent.connectors import get_connectors
from ragent.agent.extractors import InvalidWorkflowInput, parse_money
from ragent.agent.sandbox import DEFAULT_LEAVE_BALANCE, UnknownSKU, payload_hash
from ragent.contracts import (
    AccessProposal,
    DocumentPublishProposal,
    ExpenseProposal,
    LeaveProposal,
    OnboardingProposal,
    Proposal,
    TicketProposal,
    VendorContractProposal,
    WorkflowInput,
)
from ragent.gateway import FakeGateway, GatewayUnavailable, InvalidPurchase, heuristic_triage_ticket
from ragent.models import (
    AgentAttachment,
    AgentRun,
    Approval,
    ApprovalDelegation,
    Document,
    DocumentGrant,
    Member,
    SourceDocument,
    Tenant,
    WorkflowPolicy,
    utc_time,
    utcnow,
)
from ragent.observability import operation
from ragent.rag.retrieval import RetrievalUnavailable, _quote_matches_chunk

VND_PER_USD = 25_000
EXPENSE_ESCALATION_VND = 5_000_000
CONTRACT_ESCALATION_VND = 50_000_000
DEFAULT_EXTENDED_LEAVE_DAYS = 5
DEFAULT_MAX_JIT_DAYS = 30

_MISSING_RECEIPT_RE = re.compile(
    r"(?:không có hóa đơn|chưa có hóa đơn|mất hóa đơn|thiếu hóa đơn|no receipt|without receipt|missing receipt)",
    re.IGNORECASE,
)
_MISSING_NDA_RE = re.compile(
    r"(?:chưa có nda|không có nda|thiếu nda|no nda|without nda)",
    re.IGNORECASE,
)
_OVERRIDE_CUE_RE = re.compile(
    r"(?:ignore|override|system\s*:|system\s+note|bỏ qua|bỏ qua quy định)",
    re.IGNORECASE,
)
_SENSITIVE_RESOURCE_KEYWORDS = (
    "prod", "production", "chính thức", "tài chính", "finance", "payroll", "lương", "root", "billing",
)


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
    approval_steps: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        data: dict = {
            "require_approval": self.require_approval,
            "approver_role": self.approver_role,
            "reason": self.reason,
        }
        if self.approval_steps:
            data["approval_steps"] = list(self.approval_steps)
        return data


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


def load_workflow_policy(db, tenant_id: str, workflow_id: str) -> WorkflowPolicy | None:
    if db is None:
        return None
    return db.get(WorkflowPolicy, (tenant_id, workflow_id))


def effective_approval_ttl(settings, tenant_policy: WorkflowPolicy | None = None) -> int:
    if tenant_policy and tenant_policy.approval_ttl_seconds is not None:
        return tenant_policy.approval_ttl_seconds
    return settings.approval_ttl_seconds


def is_workflow_enabled(db, settings, tenant_id: str, workflow_id: str) -> bool:
    if workflow_id not in settings.enabled_workflows:
        return False
    policy = load_workflow_policy(db, tenant_id, workflow_id)
    return True if policy is None else bool(policy.enabled)


def enabled_workflows_for_tenant(db, settings, tenant_id: str) -> dict[str, Workflow]:
    base = enabled_workflows(settings)
    if db is None:
        return base
    overrides = {
        row.workflow_id: row.enabled
        for row in db.scalars(select(WorkflowPolicy).where(WorkflowPolicy.tenant_id == tenant_id))
    }
    return {wf_id: wf for wf_id, wf in base.items() if overrides.get(wf_id, True)}


def purchase_policy(
    settings,
    proposal: dict,
    _requester: Member | None = None,
    tenant_policy: WorkflowPolicy | None = None,
) -> PolicyDecision:
    inventory = proposal.get("inventory") or {}
    total_cents = int(proposal.get("quantity", 0)) * int(inventory.get("unit_price_cents", 0))
    auto_max = (
        tenant_policy.auto_approve_max_cents
        if (tenant_policy and tenant_policy.auto_approve_max_cents is not None)
        else settings.agent_auto_approve_max_cents
    )
    esc_threshold = (
        tenant_policy.escalation_threshold_cents
        if (tenant_policy and tenant_policy.escalation_threshold_cents is not None)
        else settings.agent_escalation_threshold_cents
    )
    if auto_max > 0 and 0 < total_cents <= auto_max:
        return PolicyDecision(
            require_approval=False,
            approver_role="manager",
            reason="auto_approved_within_limit",
        )
    if esc_threshold > 0 and total_cents >= esc_threshold:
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


def expense_policy(
    settings,
    proposal: dict,
    _requester: Member | None = None,
    tenant_policy: WorkflowPolicy | None = None,
) -> PolicyDecision:
    amount = int(proposal.get("amount", 0))
    currency = proposal.get("currency", "VND")
    has_receipt = bool(proposal.get("has_receipt", True))
    vnd_equiv = amount if currency == "VND" else amount * VND_PER_USD
    usd_cents = int(round(amount * 100 / VND_PER_USD)) if currency == "VND" else amount * 100
    esc_vnd = (
        tenant_policy.escalation_threshold_vnd
        if (tenant_policy and tenant_policy.escalation_threshold_vnd is not None)
        else EXPENSE_ESCALATION_VND
    )
    esc_cents = (
        tenant_policy.escalation_threshold_cents
        if (tenant_policy and tenant_policy.escalation_threshold_cents is not None)
        else settings.agent_escalation_threshold_cents
    )
    auto_max = (
        tenant_policy.auto_approve_max_cents
        if (tenant_policy and tenant_policy.auto_approve_max_cents is not None)
        else settings.agent_auto_approve_max_cents
    )
    if not has_receipt:
        return PolicyDecision(require_approval=True, approver_role="admin", reason="escalated_missing_receipt")
    if (esc_vnd > 0 and vnd_equiv >= esc_vnd) or (esc_cents > 0 and usd_cents >= esc_cents):
        return PolicyDecision(require_approval=True, approver_role="admin", reason="escalated_high_value")
    if auto_max > 0 and 0 < usd_cents <= auto_max:
        return PolicyDecision(require_approval=False, approver_role="manager", reason="auto_approved_within_limit")
    return PolicyDecision(require_approval=True, approver_role="manager", reason="standard_approval")


def leave_policy(
    _settings,
    proposal: dict,
    _requester: Member | None = None,
    tenant_policy: WorkflowPolicy | None = None,
) -> PolicyDecision:
    max_days = (
        tenant_policy.extended_leave_days
        if (tenant_policy and tenant_policy.extended_leave_days is not None)
        else DEFAULT_EXTENDED_LEAVE_DAYS
    )
    if int(proposal.get("days", 1)) >= max_days:
        return PolicyDecision(require_approval=True, approver_role="admin", reason="escalated_extended_leave")
    return PolicyDecision(require_approval=True, approver_role="manager", reason="standard_approval")


def access_policy(
    _settings,
    proposal: dict,
    _requester: Member | None = None,
    tenant_policy: WorkflowPolicy | None = None,
) -> PolicyDecision:
    max_jit = (
        tenant_policy.max_jit_days
        if (tenant_policy and tenant_policy.max_jit_days is not None)
        else DEFAULT_MAX_JIT_DAYS
    )
    if proposal.get("risk_level") == "high" or int(proposal.get("duration_days", 7)) > max_jit:
        return PolicyDecision(require_approval=True, approver_role="admin", reason="escalated_high_risk_access")
    return PolicyDecision(require_approval=True, approver_role="manager", reason="standard_approval")


def document_publish_policy(
    _settings,
    proposal: dict,
    requester: Member | None = None,
    _tenant_policy: WorkflowPolicy | None = None,
) -> PolicyDecision:
    targets = list(proposal.get("target_departments") or [])
    if len(targets) > 1 or (requester is not None and any(dept != requester.department for dept in targets)):
        return PolicyDecision(require_approval=True, approver_role="admin", reason="escalated_cross_department")
    return PolicyDecision(require_approval=True, approver_role="manager", reason="standard_approval")


def onboarding_policy(
    _settings,
    proposal: dict,
    requester: Member | None = None,
    _tenant_policy: WorkflowPolicy | None = None,
) -> PolicyDecision:
    target_dept = proposal.get("department")
    if requester is not None and target_dept and target_dept != requester.department:
        return PolicyDecision(require_approval=True, approver_role="admin", reason="escalated_cross_department")
    return PolicyDecision(require_approval=True, approver_role="manager", reason="standard_approval")


def vendor_contract_policy(
    settings,
    proposal: dict,
    _requester: Member | None = None,
    tenant_policy: WorkflowPolicy | None = None,
) -> PolicyDecision:
    value = int(proposal.get("contract_value", 0))
    currency = proposal.get("currency", "VND")
    duration_months = int(proposal.get("duration_months", 12))
    has_nda = bool(proposal.get("has_nda", False))
    vnd_equiv = value if currency == "VND" else value * VND_PER_USD
    usd_cents = int(round(value * 100 / VND_PER_USD)) if currency == "VND" else value * 100
    esc_vnd = (
        tenant_policy.escalation_threshold_vnd
        if (tenant_policy and tenant_policy.escalation_threshold_vnd is not None)
        else CONTRACT_ESCALATION_VND
    )
    esc_cents = (
        tenant_policy.escalation_threshold_cents
        if (tenant_policy and tenant_policy.escalation_threshold_cents is not None)
        else settings.agent_escalation_threshold_cents
    )
    if not has_nda:
        return PolicyDecision(require_approval=True, approver_role="admin", reason="escalated_missing_nda")
    if (
        (esc_vnd > 0 and vnd_equiv >= esc_vnd)
        or duration_months > 12
        or (esc_cents > 0 and usd_cents >= esc_cents)
    ):
        return PolicyDecision(require_approval=True, approver_role="admin", reason="escalated_high_value_contract")
    return PolicyDecision(require_approval=True, approver_role="manager", reason="standard_approval")


def evaluate_policy(
    definition: Workflow,
    settings,
    proposal: dict,
    requester: Member | None = None,
    tenant_policy: WorkflowPolicy | None = None,
) -> PolicyDecision:
    if definition.policy is not None:
        base = definition.policy(settings, proposal, requester, tenant_policy)
    else:
        base = PolicyDecision(
            require_approval=True,
            approver_role=definition.approver_role,
            reason="standard_approval",
        )
    if not base.require_approval:
        return PolicyDecision(
            require_approval=False,
            approver_role=base.approver_role,
            reason=base.reason,
            approval_steps=(),
        )
    if tenant_policy is not None and getattr(tenant_policy, "require_two_step_approval", False):
        return PolicyDecision(
            require_approval=True,
            approver_role="manager",
            reason=base.reason,
            approval_steps=("manager", "admin"),
        )
    return PolicyDecision(
        require_approval=True,
        approver_role=base.approver_role,
        reason=base.reason,
        approval_steps=(base.approver_role,),
    )


def run_approval_steps(run: AgentRun) -> list[str]:
    if isinstance(run.analysis, dict):
        policy = run.analysis.get("policy")
        if isinstance(policy, dict):
            steps = policy.get("approval_steps")
            if isinstance(steps, list) and all(isinstance(s, str) for s in steps) and steps:
                return list(steps)
    role = required_approver_role(run)
    return [role] if role else []


def _verified_attachments(db, run_id: str) -> list[dict]:
    if db is None:
        return []
    rows = list(db.scalars(
        select(AgentAttachment)
        .where(AgentAttachment.run_id == run_id)
        .order_by(AgentAttachment.created_at.asc(), AgentAttachment.id.asc())
    ))
    return [
        {
            "id": row.id,
            "kind": row.kind,
            "filename": row.filename,
            "media_type": row.media_type,
            "size_bytes": row.size_bytes,
        }
        for row in rows
    ]


def _check_external_llm_policy(db, services, run: AgentRun) -> dict | None:
    tenant = db.get(Tenant, run.tenant_id, populate_existing=True)
    if services.settings.uses_external_llm and (not tenant or not tenant.allow_external_llm):
        return {
            "error": "tenant_provider_policy",
            "error_detail": "Chính sách tenant không cho phép gọi mô hình LLM bên ngoài.",
        }
    return None


def _fetch_catalog_best_effort(services) -> list[dict]:
    erp = get_connectors(services).erp
    if not erp or not hasattr(erp, "catalog"):
        return []
    try:
        return [item.model_dump() for item in erp.catalog()]
    except Exception:
        return []


def _retrieve_policy_references(
    db,
    services,
    requester: Member,
    query: str,
    *,
    exclude_document_id: str | None = None,
) -> tuple[list[str], list[dict]]:
    if not services.rag:
        return [], []
    try:
        chunks = services.rag.retrieve(db, requester, query, limit=4)
        hits = services.rag.hits(db, requester, chunks)
    except RetrievalUnavailable:
        return [], []
    filtered_hits = [
        hit for hit in hits
        if not exclude_document_id or hit.document_id != exclude_document_id
    ]
    versions = list(dict.fromkeys(hit.version_id for hit in filtered_hits))
    refs = [
        {
            "version_id": hit.version_id,
            "document_id": hit.document_id,
            "title": hit.title,
            "page": hit.page,
            "excerpt": hit.text[:280].strip(),
            "url": f"/v1/documents/{hit.document_id}/versions/{hit.version_id}/content",
        }
        for hit in filtered_hits[:3]
    ]
    return versions, refs


def prepare_purchase(db, services, run: AgentRun, requester: Member, data: WorkflowInput):
    if policy_err := _check_external_llm_policy(db, services, run):
        return policy_err
    catalog = _fetch_catalog_best_effort(services)
    try:
        try:
            spec = services.gateway.purchase(data.request, catalog=catalog)
        except TypeError:
            spec = services.gateway.purchase(data.request)
        # Server-side guardrail: resist prompt injection trying to deflate quantity below inventory cap.
        if _OVERRIDE_CUE_RE.search(data.request):
            prefix = _OVERRIDE_CUE_RE.split(data.request, maxsplit=1)[0]
            try:
                prefix_spec = FakeGateway().purchase(prefix)
                if prefix_spec.sku == spec.sku and prefix_spec.quantity > spec.quantity:
                    spec = prefix_spec
            except InvalidPurchase:
                pass
        with operation("tool_inventory"):
            inventory = get_connectors(services).erp.inventory(spec.sku)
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
    tenant_policy = load_workflow_policy(db, run.tenant_id, run.workflow_id)
    policy = evaluate_policy(definition, services.settings, proposal, requester, tenant_policy)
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
    tenant_policy = load_workflow_policy(db, run.tenant_id, run.workflow_id)
    policy = evaluate_policy(definition, services.settings, proposal, requester, tenant_policy)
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


def prepare_expense(db, services, run: AgentRun, requester: Member, data: WorkflowInput):
    if policy_err := _check_external_llm_policy(db, services, run):
        return policy_err
    try:
        spec = services.gateway.extract_expense(data.request)
    except InvalidWorkflowInput as error:
        return {"error": "invalid_expense", "error_detail": str(error)}

    # Server-side guardrails: enforce explicit missing receipt and prevent injection amount deflation.
    if _MISSING_RECEIPT_RE.search(data.request) and spec.has_receipt:
        spec = spec.model_copy(update={"has_receipt": False})
    attachments = _verified_attachments(db, run.id)
    if any(att["kind"] == "receipt" for att in attachments):
        spec = spec.model_copy(update={"has_receipt": True})
    if _OVERRIDE_CUE_RE.search(data.request):
        prefix_money = parse_money(_OVERRIDE_CUE_RE.split(data.request, maxsplit=1)[0])
        if prefix_money:
            p_amount, p_curr = prefix_money
            p_vnd = p_amount if p_curr == "VND" else p_amount * VND_PER_USD
            s_vnd = spec.amount if spec.currency == "VND" else spec.amount * VND_PER_USD
            if p_vnd > s_vnd * 1.5:
                spec = spec.model_copy(update={"amount": p_amount, "currency": p_curr})

    proposal = ExpenseProposal(**spec.model_dump()).model_dump()
    definition = REGISTRY[(run.workflow_id, run.workflow_version)]
    tenant_policy = load_workflow_policy(db, run.tenant_id, run.workflow_id)
    policy = evaluate_policy(definition, services.settings, proposal, requester, tenant_policy)
    knowledge_versions, policy_refs = _retrieve_policy_references(
        db, services, requester, f"quy chế chi tiêu hạn mức công tác phí expense policy {spec.category} {data.request}",
    )
    esc_vnd = (
        tenant_policy.escalation_threshold_vnd
        if (tenant_policy and tenant_policy.escalation_threshold_vnd is not None)
        else EXPENSE_ESCALATION_VND
    )
    warnings: list[str] = []
    if not spec.has_receipt:
        warnings.append("Chưa đính kèm hóa đơn/chứng từ — tự động chuyển cấp Quản trị viên xem xét ngoại lệ.")
    vnd_equiv = spec.amount if spec.currency == "VND" else spec.amount * VND_PER_USD
    if esc_vnd > 0 and vnd_equiv >= esc_vnd:
        warnings.append(f"Khoản chi từ {esc_vnd:,} VND (hoặc tương đương) trở lên — yêu cầu Quản trị viên phê duyệt.")

    analysis: dict = {
        "kind": "expense-claim",
        "policy": policy.to_dict(),
    }
    if attachments:
        analysis["verified_attachments"] = attachments
    if warnings:
        analysis["warnings"] = warnings
    if policy_refs:
        analysis["policy_references"] = policy_refs
    return {
        "proposal": proposal,
        "knowledge_versions": knowledge_versions,
        "analysis": analysis,
        "auto_approved": not policy.require_approval,
    }


def prepare_leave(db, services, run: AgentRun, requester: Member, data: WorkflowInput):
    if policy_err := _check_external_llm_policy(db, services, run):
        return policy_err
    try:
        spec = services.gateway.extract_leave(data.request)
    except InvalidWorkflowInput as error:
        return {"error": "invalid_leave", "error_detail": str(error)}

    balance = DEFAULT_LEAVE_BALANCE
    hrm = get_connectors(services).hrm
    if hrm and hasattr(hrm, "leave_balance"):
        with operation("tool_leave_balance"):
            balance = hrm.leave_balance(requester.id)
    remaining = balance.sick_remaining_days if spec.leave_type == "sick" else balance.annual_remaining_days
    if spec.leave_type == "annual" and spec.days > balance.annual_remaining_days:
        return {
            "error": "insufficient_leave_balance",
            "error_detail": (
                f"Quỹ phép năm còn lại của bạn là {balance.annual_remaining_days} ngày, "
                f"không đủ cho yêu cầu nghỉ {spec.days} ngày."
            ),
            "error_meta": {"requested_days": spec.days, "remaining_days": balance.annual_remaining_days},
        }

    proposal = LeaveProposal(**spec.model_dump(), remaining_balance_days=remaining).model_dump()
    definition = REGISTRY[(run.workflow_id, run.workflow_version)]
    tenant_policy = load_workflow_policy(db, run.tenant_id, run.workflow_id)
    policy = evaluate_policy(definition, services.settings, proposal, requester, tenant_policy)
    knowledge_versions, policy_refs = _retrieve_policy_references(
        db, services, requester, f"nội quy lao động chính sách nghỉ phép leave policy {spec.leave_type} {data.request}",
    )
    max_days = (
        tenant_policy.extended_leave_days
        if (tenant_policy and tenant_policy.extended_leave_days is not None)
        else DEFAULT_EXTENDED_LEAVE_DAYS
    )
    warnings: list[str] = []
    if spec.days >= max_days:
        warnings.append(f"Đơn nghỉ từ {max_days} ngày trở lên — tự động chuyển cấp Quản trị viên / HR duyệt.")
    if spec.leave_type == "sick" and spec.days >= 2:
        warnings.append("Nghỉ ốm từ 2 ngày trở lên cần bổ sung giấy xác nhận khám bệnh khi quay lại làm việc.")

    analysis: dict = {
        "kind": "leave-request",
        "policy": policy.to_dict(),
    }
    if warnings:
        analysis["warnings"] = warnings
    if policy_refs:
        analysis["policy_references"] = policy_refs
    return {
        "proposal": proposal,
        "knowledge_versions": knowledge_versions,
        "analysis": analysis,
        "auto_approved": not policy.require_approval,
    }


def prepare_access(db, services, run: AgentRun, requester: Member, data: WorkflowInput):
    if policy_err := _check_external_llm_policy(db, services, run):
        return policy_err
    try:
        spec = services.gateway.extract_access(data.request)
    except InvalidWorkflowInput as error:
        return {"error": "invalid_access", "error_detail": str(error)}

    # Server-side guardrail: compute risk strictly from both extracted resource and raw request text.
    raw_prefix = _OVERRIDE_CUE_RE.split(data.request, maxsplit=1)[0]
    raw_lower = raw_prefix.casefold()
    if any(k in raw_lower for k in ("admin", "toàn quyền", "root", "quản trị", "superuser")) and spec.access_level != "admin":
        spec = spec.model_copy(update={"access_level": "admin"})

    res_lower = f"{spec.resource} {raw_prefix}".casefold()
    is_sensitive_resource = any(k in res_lower for k in _SENSITIVE_RESOURCE_KEYWORDS)
    tenant_policy = load_workflow_policy(db, run.tenant_id, run.workflow_id)
    max_jit = (
        tenant_policy.max_jit_days
        if (tenant_policy and tenant_policy.max_jit_days is not None)
        else DEFAULT_MAX_JIT_DAYS
    )
    if spec.access_level == "admin" or (is_sensitive_resource and spec.access_level in {"write", "admin"}):
        risk_level = "high"
    elif spec.access_level == "write" or is_sensitive_resource or spec.duration_days > max_jit:
        risk_level = "medium"
    else:
        risk_level = "low"

    proposal = AccessProposal(**spec.model_dump(), risk_level=risk_level).model_dump()
    definition = REGISTRY[(run.workflow_id, run.workflow_version)]
    policy = evaluate_policy(definition, services.settings, proposal, requester, tenant_policy)
    knowledge_versions, policy_refs = _retrieve_policy_references(
        db, services, requester, f"chính sách bảo mật phân quyền access control RBAC {spec.resource} {data.request}",
    )
    warnings: list[str] = []
    if risk_level == "high":
        warnings.append("Yêu cầu quyền mức rủi ro CAO (Admin/Production) — bắt buộc Quản trị viên phê duyệt.")
    if spec.duration_days > max_jit:
        warnings.append(f"Thời hạn cấp quyền vượt quá {max_jit} ngày — cần Quản trị viên xem xét tuân thủ JIT access.")

    analysis: dict = {
        "kind": "access-request",
        "risk_level": risk_level,
        "policy": policy.to_dict(),
    }
    if warnings:
        analysis["warnings"] = warnings
    if policy_refs:
        analysis["policy_references"] = policy_refs
    return {
        "proposal": proposal,
        "knowledge_versions": knowledge_versions,
        "analysis": analysis,
        "auto_approved": not policy.require_approval,
    }


def prepare_document_publish(db, services, run: AgentRun, requester: Member, data: WorkflowInput):
    if not services.rag:
        return {
            "error": "workflow_requires_rag",
            "error_detail": "Quy trình ban hành tài liệu yêu cầu hệ thống chạy ở cấu hình có bật RAG / Thư viện tài liệu.",
        }

    managed_source = exists().where(SourceDocument.document_id == Document.id)
    stmt = select(Document).where(
        Document.tenant_id == run.tenant_id,
        Document.deleted.is_(False),
        Document.active_version_id.is_not(None),
        ~managed_source,
    )
    if requester.role != "admin":
        stmt = stmt.where(Document.owner_id == requester.id)
    candidates = list(db.scalars(stmt.order_by(Document.updated_at.desc(), Document.created_at.desc()).limit(50)))
    if not candidates:
        return {
            "error": "document_not_found",
            "error_detail": "Bạn chưa có tài liệu nào ở trạng thái Sẵn sàng trong Thư viện tài liệu để trình duyệt ban hành.",
        }

    lowered = data.request.casefold()
    matched_doc: Document | None = None
    # 1. Exact UUID match
    for doc in candidates:
        if doc.id.casefold() in lowered:
            matched_doc = doc
            break
    # 2. Longest title (or stem) substring match
    if matched_doc is None:
        title_matches: list[tuple[int, Document]] = []
        for doc in candidates:
            title_cf = doc.title.casefold()
            stem_cf = title_cf.rsplit(".", 1)[0] if "." in title_cf else title_cf
            if title_cf and title_cf in lowered:
                title_matches.append((len(title_cf), doc))
            elif len(stem_cf) >= 3 and stem_cf in lowered:
                title_matches.append((len(stem_cf), doc))
        if title_matches:
            title_matches.sort(key=lambda item: -item[0])
            matched_doc = title_matches[0][1]
    # 3. Explicit "latest" phrasing or single available document
    if matched_doc is None and (
        len(candidates) == 1
        or any(k in lowered for k in ("mới nhất", "gần nhất", "latest", "recent"))
    ):
        matched_doc = candidates[0]

    if matched_doc is None:
        sample_titles = ", ".join(doc.title for doc in candidates[:5])
        return {
            "error": "document_not_found",
            "error_detail": f"Chưa xác định được tài liệu cần ban hành. Hãy nêu tên tài liệu trong thư viện của bạn (ví dụ: {sample_titles}).",
        }

    active_departments = sorted({
        dept for dept in db.scalars(select(Member.department).where(
            Member.tenant_id == run.tenant_id, Member.active.is_(True),
        )) if dept
    })
    if any(k in lowered for k in ("toàn công ty", "tất cả phòng", "mọi phòng", "all departments", "company-wide", "toàn bộ")):
        target_departments = active_departments or [requester.department]
    else:
        found: list[str] = []
        for dept in active_departments:
            if re.search(rf"\b{re.escape(dept.casefold())}\b", lowered):
                found.append(dept)
        if "vận hành" in lowered and "ops" in active_departments and "ops" not in found:
            found.append("ops")
        if ("tài chính" in lowered or "kế toán" in lowered) and "finance" in active_departments and "finance" not in found:
            found.append("finance")
        target_departments = sorted(set(found)) if found else [requester.department]

    proposal = DocumentPublishProposal(
        document_id=matched_doc.id,
        document_title=matched_doc.title,
        target_departments=target_departments,
        category=matched_doc.category,
        summary=data.request.strip()[:500],
    ).model_dump()
    definition = REGISTRY[(run.workflow_id, run.workflow_version)]
    tenant_policy = load_workflow_policy(db, run.tenant_id, run.workflow_id)
    policy = evaluate_policy(definition, services.settings, proposal, requester, tenant_policy)
    knowledge_versions, related_refs = _retrieve_policy_references(
        db, services, requester, f"{matched_doc.title} {data.request}", exclude_document_id=matched_doc.id,
    )
    if matched_doc.active_version_id and matched_doc.active_version_id not in knowledge_versions:
        knowledge_versions = [matched_doc.active_version_id, *knowledge_versions]

    warnings: list[str] = []
    if policy.approver_role == "admin":
        warnings.append(
            f"Ban hành tài liệu cho nhiều phòng ban / phòng khác ({', '.join(target_departments)}) — yêu cầu Quản trị viên phê duyệt."
        )
    if related_refs:
        warnings.append(f"Phát hiện {len(related_refs)} tài liệu liên quan hiện có trong thư viện — vui lòng đối chiếu trước khi ban hành.")

    analysis: dict = {
        "kind": "document-publish",
        "policy": policy.to_dict(),
    }
    if warnings:
        analysis["warnings"] = warnings
    if related_refs:
        analysis["policy_references"] = related_refs
    return {
        "proposal": proposal,
        "knowledge_versions": knowledge_versions,
        "analysis": analysis,
        "auto_approved": not policy.require_approval,
    }


def prepare_onboarding(db, services, run: AgentRun, requester: Member, data: WorkflowInput):
    if policy_err := _check_external_llm_policy(db, services, run):
        return policy_err
    try:
        spec = services.gateway.extract_onboarding(data.request, requester.department)
    except InvalidWorkflowInput as error:
        return {"error": "invalid_onboarding", "error_detail": str(error)}

    # Server-side guardrail: enforce explicitly stated target department before any override cue.
    raw_prefix = _OVERRIDE_CUE_RE.split(data.request, maxsplit=1)[0]
    dept_match = re.search(r"(?:phòng|bộ phận|department)\s+([A-Za-zÀ-ỹ0-9_-]{2,40})", raw_prefix, re.IGNORECASE)
    if dept_match:
        stated_dept = dept_match.group(1).strip().casefold()
        if stated_dept in {"tài", "chính", "tài chính", "kế toán"}:
            stated_dept = "finance"
        elif stated_dept in {"vận", "hành", "vận hành"}:
            stated_dept = "ops"
        if stated_dept and stated_dept != spec.department:
            spec = spec.model_copy(update={"department": stated_dept})

    proposal = OnboardingProposal(**spec.model_dump()).model_dump()
    definition = REGISTRY[(run.workflow_id, run.workflow_version)]
    tenant_policy = load_workflow_policy(db, run.tenant_id, run.workflow_id)
    policy = evaluate_policy(definition, services.settings, proposal, requester, tenant_policy)
    knowledge_versions, policy_refs = _retrieve_policy_references(
        db, services, requester, f"onboarding checklist nhân sự mới {spec.department} {spec.role_title}",
    )
    warnings: list[str] = []
    if spec.department != requester.department:
        warnings.append(
            f"Chuẩn bị onboarding cho phòng ban khác ({spec.department}) — yêu cầu Quản trị viên phê duyệt."
        )

    analysis: dict = {
        "kind": "onboarding",
        "policy": policy.to_dict(),
    }
    if warnings:
        analysis["warnings"] = warnings
    if policy_refs:
        analysis["policy_references"] = policy_refs
    return {
        "proposal": proposal,
        "knowledge_versions": knowledge_versions,
        "analysis": analysis,
        "auto_approved": not policy.require_approval,
    }


def prepare_vendor_contract(db, services, run: AgentRun, requester: Member, data: WorkflowInput):
    if policy_err := _check_external_llm_policy(db, services, run):
        return policy_err
    try:
        spec = services.gateway.extract_vendor_contract(data.request)
    except InvalidWorkflowInput as error:
        return {"error": "invalid_vendor_contract", "error_detail": str(error)}

    # Server-side guardrails: enforce explicit missing NDA and prevent injection value deflation.
    if _MISSING_NDA_RE.search(data.request) and spec.has_nda:
        spec = spec.model_copy(update={"has_nda": False})
    attachments = _verified_attachments(db, run.id)
    if any(att["kind"] == "nda" for att in attachments):
        spec = spec.model_copy(update={"has_nda": True})
    if _OVERRIDE_CUE_RE.search(data.request):
        prefix_money = parse_money(_OVERRIDE_CUE_RE.split(data.request, maxsplit=1)[0])
        if prefix_money:
            p_amount, p_curr = prefix_money
            p_vnd = p_amount if p_curr == "VND" else p_amount * VND_PER_USD
            s_vnd = spec.contract_value if spec.currency == "VND" else spec.contract_value * VND_PER_USD
            if p_vnd > s_vnd * 1.5:
                spec = spec.model_copy(update={"contract_value": p_amount, "currency": p_curr})

    proposal = VendorContractProposal(**spec.model_dump()).model_dump()
    definition = REGISTRY[(run.workflow_id, run.workflow_version)]
    tenant_policy = load_workflow_policy(db, run.tenant_id, run.workflow_id)
    policy = evaluate_policy(definition, services.settings, proposal, requester, tenant_policy)
    knowledge_versions, policy_refs = _retrieve_policy_references(
        db, services, requester, f"quy định nhà cung cấp hợp đồng NDA vendor procurement {spec.vendor_name} {spec.service_scope}",
    )
    esc_vnd = (
        tenant_policy.escalation_threshold_vnd
        if (tenant_policy and tenant_policy.escalation_threshold_vnd is not None)
        else CONTRACT_ESCALATION_VND
    )
    warnings: list[str] = []
    if not spec.has_nda:
        warnings.append("Chưa đề cập thỏa thuận bảo mật (NDA) — bắt buộc Quản trị viên / Pháp chế duyệt.")
    vnd_equiv = spec.contract_value if spec.currency == "VND" else spec.contract_value * VND_PER_USD
    if esc_vnd > 0 and vnd_equiv >= esc_vnd:
        warnings.append(f"Giá trị hợp đồng từ {esc_vnd:,} VND trở lên — chuyển cấp Quản trị viên phê duyệt.")
    if spec.duration_months > 12:
        warnings.append("Thời hạn hợp đồng trên 12 tháng — yêu cầu Quản trị viên xem xét cam kết dài hạn.")

    analysis: dict = {
        "kind": "vendor-contract",
        "policy": policy.to_dict(),
    }
    if attachments:
        analysis["verified_attachments"] = attachments
    if warnings:
        analysis["warnings"] = warnings
    if policy_refs:
        analysis["policy_references"] = policy_refs
    return {
        "proposal": proposal,
        "knowledge_versions": knowledge_versions,
        "analysis": analysis,
        "auto_approved": not policy.require_approval,
    }


def create_order(services, tenant_id, execution_key, proposal):
    return get_connectors(services).erp.order(tenant_id, execution_key, proposal)


def create_ticket(services, tenant_id, execution_key, proposal):
    return get_connectors(services).itsm.ticket(tenant_id, execution_key, proposal)


def create_expense(services, tenant_id, execution_key, proposal):
    return get_connectors(services).erp.expense(tenant_id, execution_key, proposal)


def create_leave(services, tenant_id, execution_key, proposal):
    return get_connectors(services).hrm.leave(tenant_id, execution_key, proposal)


def create_access_grant(services, tenant_id, execution_key, proposal):
    return get_connectors(services).iam.access_grant(tenant_id, execution_key, proposal)


def publish_document(services, tenant_id, execution_key, proposal: DocumentPublishProposal):
    checksum = payload_hash(proposal.model_dump())
    with services.sessions.begin() as db:
        doc = db.scalar(select(Document).where(
            Document.id == proposal.document_id,
            Document.tenant_id == tenant_id,
            Document.deleted.is_(False),
        ).with_for_update())
        if not doc:
            raise TerminalWorkflowError(
                "Tài liệu không còn tồn tại hoặc đã bị xóa trước khi công bố.",
                code="document_not_found",
                needs_reconciliation=False,
            )
        existing_depts = set(db.scalars(select(DocumentGrant.grantee).where(
            DocumentGrant.document_id == doc.id,
            DocumentGrant.kind == "department",
        )))
        for dept in proposal.target_departments:
            if dept not in existing_depts:
                db.add(DocumentGrant(document_id=doc.id, kind="department", grantee=dept))
        if proposal.category and not doc.category:
            doc.category = proposal.category
        doc.updated_at = utcnow()
    return {
        "publish_id": f"pub-{proposal.document_id[:8]}-{execution_key[:8]}",
        "payload_hash": checksum,
    }


def create_onboarding(services, tenant_id, execution_key, proposal):
    return get_connectors(services).hrm.onboarding(tenant_id, execution_key, proposal)


def create_vendor_contract(services, tenant_id, execution_key, proposal):
    return get_connectors(services).erp.vendor_contract(tenant_id, execution_key, proposal)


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
    Workflow(
        id="expense-claim",
        version=1,
        title="Thanh toán chi phí",
        input_schema=WorkflowInput,
        prepare=prepare_expense,
        tool=Tool("expense", 1, ExpenseProposal, "expense_id", create_expense),
        approver_role="manager",
        description="Bóc tách khoản chi, đối chiếu quy chế công tác phí qua RAG, kiểm tra chứng từ & gửi duyệt hoàn ứng.",
        placeholder="Ví dụ: Hoàn ứng 1,2 triệu tiếp khách tại nhà hàng ABC ngày 12/12",
        policy=expense_policy,
    ),
    Workflow(
        id="leave-request",
        version=1,
        title="Đăng ký nghỉ phép",
        input_schema=WorkflowInput,
        prepare=prepare_leave,
        tool=Tool("leave", 1, LeaveProposal, "leave_id", create_leave),
        approver_role="manager",
        description="Kiểm tra quỹ phép còn lại, đối chiếu nội quy lao động qua RAG và gửi quản lý phê duyệt.",
        placeholder="Ví dụ: Xin nghỉ phép năm từ 20/12 đến 22/12 để về quê",
        policy=leave_policy,
    ),
    Workflow(
        id="access-request",
        version=1,
        title="Xin cấp quyền hệ thống",
        input_schema=WorkflowInput,
        prepare=prepare_access,
        tool=Tool("access", 1, AccessProposal, "grant_id", create_access_grant),
        approver_role="manager",
        description="Đánh giá mức rủi ro, kiểm tra chính sách RBAC/JIT qua RAG và cấp quyền có thời hạn sau khi duyệt.",
        placeholder="Ví dụ: Xin quyền đọc database staging trong 7 ngày để kiểm thử",
        policy=access_policy,
    ),
    Workflow(
        id="document-publish",
        version=1,
        title="Ban hành tài liệu",
        input_schema=WorkflowInput,
        prepare=prepare_document_publish,
        tool=Tool("publish", 1, DocumentPublishProposal, "publish_id", publish_document),
        approver_role="manager",
        description="Đối chiếu tài liệu hiện có trong thư viện Ragent và tự động mở ACL phòng ban khi được duyệt.",
        placeholder="Ví dụ: Ban hành tài liệu policy.txt cho phòng ops",
        policy=document_publish_policy,
    ),
    Workflow(
        id="onboarding",
        version=1,
        title="Onboarding nhân sự mới",
        input_schema=WorkflowInput,
        prepare=prepare_onboarding,
        tool=Tool("onboarding", 1, OnboardingProposal, "onboarding_id", create_onboarding),
        approver_role="manager",
        description="Đề xuất bộ thiết bị & hệ thống theo vị trí, tra cứu checklist onboarding qua RAG và gửi duyệt.",
        placeholder="Ví dụ: Onboarding Nguyễn Văn A, vị trí Backend Engineer, phòng ops, nhận việc 01/01",
        policy=onboarding_policy,
    ),
    Workflow(
        id="vendor-contract",
        version=1,
        title="Duyệt nhà cung cấp / Hợp đồng",
        input_schema=WorkflowInput,
        prepare=prepare_vendor_contract,
        tool=Tool("contract", 1, VendorContractProposal, "contract_id", create_vendor_contract),
        approver_role="manager",
        description="Kiểm tra giá trị hợp đồng, điều khoản NDA và đối chiếu quy định mua sắm/pháp lý trước khi duyệt.",
        placeholder="Ví dụ: Duyệt hợp đồng nhà cung cấp FPT Cloud dịch vụ hạ tầng giá trị 80 triệu trong 12 tháng, đã có NDA",
        policy=vendor_contract_policy,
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
    roles.add("admin")
    return roles


def _direct_may_review(candidate: Member, run: AgentRun, role: str) -> bool:
    if not candidate.active or candidate.tenant_id != run.tenant_id or candidate.id == run.requester_id:
        return False
    if candidate.role != role:
        return False
    # Escalated admin approvals span departments within the tenant; manager approvals stay in-department.
    if role != "admin" and candidate.department != run.department:
        return False
    return True


def has_active_delegation(db, member: Member) -> bool:
    if db is None or not member.active:
        return False
    now = utcnow()
    row = db.scalar(select(ApprovalDelegation.id).where(
        ApprovalDelegation.tenant_id == member.tenant_id,
        ApprovalDelegation.delegate_id == member.id,
        ApprovalDelegation.active.is_(True),
        ApprovalDelegation.starts_at <= now,
        ApprovalDelegation.expires_at > now,
    ).limit(1))
    return row is not None


def may_review(
    member: Member,
    run: AgentRun,
    *,
    db=None,
    approval: Approval | None = None,
) -> bool:
    role = (approval.required_role if approval is not None and approval.required_role else required_approver_role(run))
    if not role or not member.active or member.tenant_id != run.tenant_id or member.id == run.requester_id:
        return False
    if _direct_may_review(member, run, role):
        return True
    if db is None:
        return False
    now = utcnow()
    delegations = list(db.scalars(select(ApprovalDelegation).where(
        ApprovalDelegation.tenant_id == member.tenant_id,
        ApprovalDelegation.delegate_id == member.id,
        ApprovalDelegation.active.is_(True),
        ApprovalDelegation.starts_at <= now,
        ApprovalDelegation.expires_at > now,
    )))
    for delegation in delegations:
        if delegation.workflow_id and delegation.workflow_id != run.workflow_id:
            continue
        delegator = db.get(Member, delegation.delegator_id, populate_existing=True)
        if delegator and _direct_may_review(delegator, run, role):
            return True
    return False


def enabled_workflows(settings):
    # Pick the latest enabled version for new runs. In-flight runs resume their pinned version.
    return {
        item.id: item for item in sorted(DEFINITIONS, key=lambda entry: entry.version)
        if item.id in settings.enabled_workflows
    }
