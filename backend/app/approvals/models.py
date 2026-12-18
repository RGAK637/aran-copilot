"""Typed Pydantic contracts and domain exceptions for privileged actions & approvals."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

ActionType = Literal[
    "submit_representment",
    "accept_chargeback",
    "hold_merchant_payout",
    "release_merchant_payout",
]

ApprovalStatus = Literal[
    "proposed",
    "approved",
    "rejected",
    "executed",
    "verified",
    "reversed",
    "failed",
]

ApprovalStage = Literal[
    "awaiting_fraud_signoff",
    "awaiting_approval",
    "awaiting_second_approval",
    "approved",
    "rejected",
    "executed",
    "verified",
    "reversed",
    "failed",
]

SECOND_APPROVER_THRESHOLD_INR = Decimal("20000.00")


class ApprovalError(Exception):
    """Base error for privileged action approval workflows."""


class ApprovalNotFoundError(ApprovalError):
    """Raised when an approval, dispute, case, or merchant record does not exist."""


class ApprovalPolicyError(ApprovalError):
    """Raised when a privileged action violates POL-07 or gate preconditions."""


class ApprovalConflictError(ApprovalError):
    """Raised on idempotency payload mismatch or concurrent status conflict."""


class SelfApprovalError(ApprovalPolicyError):
    """Raised when an actor attempts to approve or sign off on their own prior step."""


class ApprovalPermissionError(PermissionError, ApprovalError):
    """Raised when an actor role is not authorized for the requested action or gate."""


class EvidenceVerification(BaseModel):
    """Explicit human or trusted verification of recipient-signed delivery proof."""

    doc_id: str
    verified_recipient_signed: bool = False
    verified_by: str = ""
    verified_role: str = ""
    verified_at: str = ""
    notes: str = ""


class PolicyEvaluation(BaseModel):
    """Deterministic POL-07 and privileged-action policy evaluation result."""

    action_type: ActionType
    requires_fraud_signoff: bool = False
    requires_second_approver: bool = False
    ring_linked: bool = False
    ring_case_ids: list[str] = Field(default_factory=list)
    ring_signals: list[str] = Field(default_factory=list)
    due_date_ok: bool = True
    due_at: str = ""
    delivery_proof_ok: bool = True
    cited_evidence_ids: list[str] = Field(default_factory=list)
    initial_status: ApprovalStatus = "proposed"
    initial_stage: ApprovalStage = "awaiting_approval"
    violations: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class CreateApprovalRequest(BaseModel):
    """Request to propose (or idempotently retrieve) a privileged action."""

    action_type: ActionType
    actor_id: str
    actor_role: str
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


class FraudSignoffRequest(BaseModel):
    """Request for fraud_lead sign-off on a ring-linked representment."""

    actor_id: str
    actor_role: str
    comment: str = ""


class ApproveActionRequest(BaseModel):
    """Request to grant primary or second human approval."""

    actor_id: str
    actor_role: str
    comment: str = ""


class RejectApprovalRequest(BaseModel):
    """Request to reject a proposed or unexecuted approved action with a mandatory reason."""

    actor_id: str
    actor_role: str
    rejection_reason: str


class ExecuteApprovalRequest(BaseModel):
    """Request to execute an already-approved action via the simulator."""

    actor_id: str
    actor_role: str


class VerifyActionRequest(BaseModel):
    """Request to verify post-execution state and update the linked operational case."""

    actor_id: str
    actor_role: str
    notes: str = ""


class ReverseActionRequest(BaseModel):
    """Request to execute a compensating reversal for an executed or verified action."""

    actor_id: str
    actor_role: str
    reversal_reason: str


class UnmaskTokenRequest(BaseModel):
    """Request for audited TokenVault unmasking in the analyst UI."""

    token: str
    actor_id: str
    actor_role: str
    reason: str
    case_id: str = ""
    dispute_id: str = ""


class UnmaskTokenResponse(BaseModel):
    """Audited unmask response returned only to entitled roles."""

    token: str
    clear_value: str
    audit_event_id: str
    case_id: str = ""
    dispute_id: str = ""
