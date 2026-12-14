from collections.abc import Iterable
from datetime import date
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
    decision: Literal["approve", "reject"]
    proposal_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    comment: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def clean_comment(self):
        if self.comment is not None:
            cleaned = self.comment.strip()
            self.comment = cleaned or None
        return self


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


class EvaluationRequest(BaseModel):
    dataset: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")


class JobAccepted(BaseModel):
    id: str
    status: str


class DocumentAccepted(JobAccepted):
    version_id: str
