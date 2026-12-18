"""FastAPI request and response contracts (caller identity never accepted from body)."""

from decimal import Decimal

from pydantic import BaseModel, Field

from app.approvals.models import ActionType, EvidenceVerification
from app.search.models import SearchFilters


class LoginRequest(BaseModel):
    principal_id: str = Field(min_length=1)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    principal_id: str
    display_name: str
    role: str
    merchant_scope: str = ""


class PrincipalView(BaseModel):
    principal_id: str
    display_name: str
    role: str
    merchant_scope: str = ""


class DisputeQueueItem(BaseModel):
    dispute_id: str
    txn_id: str
    merchant_id: str = ""
    network: str
    bin: str = ""
    last4: str = ""
    reason_code: str
    reason_desc: str
    amount_inr: float
    currency: str
    received_at: str
    due_at: str
    hours_remaining: float | None = None
    within_48h: bool = False
    status: str
    outcome: str = ""
    evidence_refs: list[str] = Field(default_factory=list)


class SearchRequestBody(BaseModel):
    query: str = Field(min_length=1)
    filters: SearchFilters = Field(default_factory=SearchFilters)
    limit: int = Field(default=10, ge=1, le=50)


class ApiProposeApprovalRequest(BaseModel):
    action_type: ActionType
    case_id: str = ""
    dispute_id: str = ""
    merchant_id: str = ""
    target: str = ""
    amount: Decimal | None = Field(default=None, ge=Decimal(0))
    amount_inr: float | None = Field(default=None, ge=0.0)
    currency: str = "INR"
    reason: str = ""
    expected_impact: str = ""
    rollback_plan: str = ""
    cited_evidence_ids: list[str] = Field(default_factory=list)
    evidence_verification: EvidenceVerification | None = None
    payload: dict[str, object] = Field(default_factory=dict)
    idempotency_key: str | None = None


class ApiCommentRequest(BaseModel):
    comment: str = ""


class ApiRejectRequest(BaseModel):
    rejection_reason: str = Field(min_length=1)


class ApiVerifyRequest(BaseModel):
    notes: str = ""


class ApiReverseRequest(BaseModel):
    reversal_reason: str = Field(min_length=1)


class ApiUnmaskRequest(BaseModel):
    token: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    case_id: str = ""
    dispute_id: str = ""
