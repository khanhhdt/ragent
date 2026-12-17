from collections.abc import Iterable
from datetime import date, datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing_extensions import Annotated

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Department = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Category = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
SourceId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
MediaType = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
SKU = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9-]{1,32}$")]


def normalize_category(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().casefold()
    return cleaned or None


def normalize_tags(values: Iterable[str] | None) -> list[str]:
    if not values:
        return []
    return sorted({value.strip().casefold() for value in values if value and value.strip()})


class MetadataFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_ids: list[UUID] | None = Field(default=None, max_length=100)
    source_ids: list[SourceId] | None = Field(default=None, max_length=50)
    media_types: list[MediaType] | None = Field(default=None, max_length=20)
    departments: list[Department] | None = Field(default=None, max_length=50)
    categories: list[Category] | None = Field(default=None, max_length=50)
    tags: list[Tag] | None = Field(default=None, max_length=50)
    tags_match: Literal["any", "all"] = "any"
    effective_from: date | None = None
    effective_to: date | None = None

    @model_validator(mode="after")
    def validate_dates(self):
        if self.effective_from and self.effective_to and self.effective_from > self.effective_to:
            raise ValueError("effective_from must be on or before effective_to")
        return self

    def has_conditions(self) -> bool:
        return any(
            value is not None
            for value in (
                self.document_ids,
                self.source_ids,
                self.media_types,
                self.departments,
                self.categories,
                self.tags,
                self.effective_from,
                self.effective_to,
            )
        )


class DocumentMetadataRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title | None = None
    category: Category | None = None
    tags: list[Tag] = Field(default_factory=list, max_length=50)
    effective_date: date | None = None


class SearchRequest(BaseModel):
    query: Text
    limit: int = Field(10, ge=1, le=20)
    document_ids: list[UUID] | None = Field(default=None, max_length=100)
    filters: MetadataFilter | None = None


class ChatRequest(BaseModel):
    question: Text
    conversation_id: UUID | None = None
    document_ids: list[UUID] | None = Field(default=None, max_length=100)
    filters: MetadataFilter | None = None


class Citation(BaseModel):
    document_id: str
    version_id: str
    chunk_id: str
    title: str
    page: int | None
    page_end: int | None = None
    headings: list[str] = Field(default_factory=list)
    quote: str
    url: str


class SearchHit(BaseModel):
    document_id: str
    version_id: str
    chunk_id: str
    title: str
    page: int | None
    page_end: int | None = None
    headings: list[str] = Field(default_factory=list)
    score: float | None = None
    text: str


class ChatResult(BaseModel):
    status: Literal["answered", "insufficient_evidence", "chitchat"]
    answer: str
    citations: list[Citation] = Field(default_factory=list)


class ChatResponse(ChatResult):
    conversation_id: str
    message_id: str | None = None
    model: str


FeedbackRating = Literal["up", "down"]
FeedbackReason = Literal["wrong_answer", "missing_info", "bad_citation", "incomplete", "other"]


class FeedbackRequest(BaseModel):
    rating: FeedbackRating
    reason: FeedbackReason | None = None
    comment: str | None = Field(default=None, max_length=500)


class FeedbackResponse(BaseModel):
    message_id: str
    rating: FeedbackRating
    reason: FeedbackReason | None = None
    comment: str | None = None
    updated_at: str


class ACLRequest(BaseModel):
    members: list[UUID] = Field(default_factory=list, max_length=100)
    departments: list[Department] = Field(default_factory=list, max_length=100)


class AgentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workflow_id: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{0,63}$")
    input: dict | None = None
    request: Text | None = None

    @model_validator(mode="after")
    def validate_shape(self):
        if self.request is not None and self.workflow_id is None and self.input is None:
            return self
        if self.workflow_id is not None and self.input is not None and self.request is None:
            return self
        raise ValueError("Send workflow_id with input, or a legacy request")


class WorkflowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: Text


class TicketProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: Text


class PurchaseSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: SKU
    quantity: int = Field(ge=1, le=100, strict=True)


class Inventory(BaseModel):
    on_hand: int = Field(ge=0)
    unit_price_cents: int = Field(gt=0)
    currency: Literal["USD"]


class Proposal(PurchaseSpec):
    inventory: Inventory

    @property
    def total_cents(self):
        return self.quantity * self.inventory.unit_price_cents


class ApprovalRequest(BaseModel):
    decision: Literal["approve", "reject", "request_changes"]
    proposal_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    comment: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def clean_comment(self):
        if self.comment is not None:
            cleaned = self.comment.strip()
            self.comment = cleaned or None
        return self


class ResubmitRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: Text


class DelegationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    delegate_id: UUID
    workflow_id: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{0,63}$")
    duration_hours: int = Field(default=72, ge=1, le=720)
    starts_at: datetime | None = None
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def validate_window(self):
        if self.starts_at is not None and self.starts_at.tzinfo is None:
            self.starts_at = self.starts_at.replace(tzinfo=timezone.utc)
        if self.expires_at is not None and self.expires_at.tzinfo is None:
            self.expires_at = self.expires_at.replace(tzinfo=timezone.utc)
        if self.starts_at is not None and self.expires_at is not None:
            delta = (self.expires_at - self.starts_at).total_seconds()
            if delta <= 0:
                raise ValueError("expires_at must be after starts_at")
            if delta > 720 * 3600:
                raise ValueError("Delegation duration cannot exceed 30 days")
        return self


AttachmentKind = Literal["receipt", "nda", "quote", "supporting"]


class AgentRouteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: Text


class CatalogItem(BaseModel):
    sku: SKU
    name: str
    on_hand: int = Field(ge=0)
    unit_price_cents: int = Field(gt=0)
    currency: Literal["USD"]


TicketCategory = Literal["network", "hardware", "software", "access", "other"]
TicketPriority = Literal["low", "medium", "high", "urgent"]
ExpenseCategory = Literal["travel", "meal", "client_entertainment", "office_supplies", "software", "other"]
LeaveType = Literal["annual", "sick", "business_trip", "unpaid", "personal"]
AccessLevel = Literal["read", "write", "admin"]
RiskLevel = Literal["low", "medium", "high"]
CurrencyCode = Literal["VND", "USD"]


class ExpenseSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: ExpenseCategory = "other"
    amount: int = Field(ge=1, le=500_000_000)
    currency: CurrencyCode = "VND"
    expense_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    merchant: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=500)
    has_receipt: bool = True


class ExpenseProposal(ExpenseSpec):
    pass


class LeaveBalance(BaseModel):
    annual_remaining_days: int = Field(ge=0)
    sick_remaining_days: int = Field(ge=0)


class LeaveSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    leave_type: LeaveType = "annual"
    start_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    days: int = Field(ge=1, le=30)
    reason: str = Field(min_length=1, max_length=500)


class LeaveProposal(LeaveSpec):
    remaining_balance_days: int = Field(ge=0)


class AccessSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource: str = Field(min_length=2, max_length=120)
    access_level: AccessLevel = "read"
    duration_days: int = Field(default=7, ge=1, le=90)
    justification: str = Field(min_length=1, max_length=500)


class AccessProposal(AccessSpec):
    risk_level: RiskLevel = "low"


class DocumentPublishProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(min_length=1, max_length=64)
    document_title: str = Field(min_length=1, max_length=255)
    target_departments: list[Department] = Field(min_length=1, max_length=50)
    category: Category | None = None
    summary: str = Field(min_length=1, max_length=500)


class OnboardingSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    employee_name: str = Field(min_length=2, max_length=120)
    role_title: str = Field(min_length=2, max_length=120)
    department: Department
    start_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    equipment_bundle: list[str] = Field(default_factory=list, max_length=10)
    systems: list[str] = Field(default_factory=list, max_length=10)


class OnboardingProposal(OnboardingSpec):
    pass


class VendorContractSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vendor_name: str = Field(min_length=2, max_length=120)
    service_scope: str = Field(min_length=2, max_length=300)
    contract_value: int = Field(ge=1, le=50_000_000_000)
    currency: CurrencyCode = "VND"
    duration_months: int = Field(default=12, ge=1, le=60)
    has_nda: bool = False


class VendorContractProposal(VendorContractSpec):
    pass


class WorkflowPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    approval_ttl_seconds: int | None = Field(default=None, ge=60, le=2_592_000)
    auto_approve_max_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    escalation_threshold_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    escalation_threshold_vnd: int | None = Field(default=None, ge=0, le=50_000_000_000)
    extended_leave_days: int | None = Field(default=None, ge=1, le=30)
    max_jit_days: int | None = Field(default=None, ge=1, le=90)
    require_two_step_approval: bool = False


class EvaluationRequest(BaseModel):
    dataset: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")


class JobAccepted(BaseModel):
    id: str
    status: str


class DocumentAccepted(JobAccepted):
    version_id: str


MemberRole = Literal["employee", "manager", "admin", "operator"]
Username = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[a-zA-Z0-9._-]{3,64}$")]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]


class MemberCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Username
    email: str | None = Field(default=None, max_length=255)
    display_name: DisplayName
    department: Department
    role: MemberRole = "employee"
    password: Password
    temporary_password: bool = True

    @model_validator(mode="after")
    def validate_email_and_department(self):
        if self.email is not None:
            cleaned = self.email.strip()
            if not cleaned:
                self.email = None
            elif "@" not in cleaned or "." not in cleaned.split("@", 1)[-1] or " " in cleaned:
                raise ValueError("Email không hợp lệ.")
            else:
                self.email = cleaned.lower()
        self.department = self.department.strip().lower()
        return self


class MemberUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: DisplayName | None = None
    department: Department | None = None
    role: MemberRole | None = None
    active: bool | None = None

    @model_validator(mode="after")
    def normalize(self):
        if self.department is not None:
            self.department = self.department.strip().lower()
        return self


class MemberResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: Password
    temporary: bool = True


class ProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: DisplayName | None = None
    job_title: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def normalize_job_title(self):
        if self.job_title is not None:
            cleaned = self.job_title.strip()
            self.job_title = cleaned or None
        return self


class ConversationUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, max_length=160)
    pinned: bool | None = None

    @model_validator(mode="after")
    def normalize_title(self):
        if self.title is not None:
            cleaned = " ".join(self.title.split())
            self.title = cleaned or None
        return self


SupportFeedbackKind = Literal["bug", "suggestion", "question"]


class SupportFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: SupportFeedbackKind = "suggestion"
    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=4000)]
    page_path: str | None = Field(default=None, max_length=255)


SupportFeedbackStatus = Literal["open", "in_progress", "resolved"]


class SupportFeedbackStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: SupportFeedbackStatus


class WorkspaceSettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    brand_name: str | None = Field(default=None, max_length=120)
    brand_tagline: str | None = Field(default=None, max_length=200)
    maintenance_notice: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def normalize(self):
        for field_name in ("brand_name", "brand_tagline", "maintenance_notice"):
            val = getattr(self, field_name)
            if val is not None:
                cleaned = " ".join(val.split())
                setattr(self, field_name, cleaned or None)
        return self
