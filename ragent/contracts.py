from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from typing_extensions import Annotated

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Department = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
SKU = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9-]{1,32}$")]


class SearchRequest(BaseModel):
    query: Text
    limit: int = Field(10, ge=1, le=20)
    document_ids: list[UUID] | None = Field(default=None, max_length=100)


class ChatRequest(BaseModel):
    question: Text
    conversation_id: UUID | None = None
    document_ids: list[UUID] | None = Field(default=None, max_length=100)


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
    status: Literal["answered", "insufficient_evidence"]
    answer: str
    citations: list[Citation] = Field(default_factory=list)


class ChatResponse(ChatResult):
    conversation_id: str
    model: str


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


class EvaluationRequest(BaseModel):
    dataset: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")


class JobAccepted(BaseModel):
    id: str
    status: str


class DocumentAccepted(JobAccepted):
    version_id: str
