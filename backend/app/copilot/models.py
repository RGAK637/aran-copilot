"""Typed contracts, structured agent schemas, and LangGraph state for AranPay Copilot."""

from typing import Literal, TypedDict

from pydantic import BaseModel, Field

ExcludeSensitiveIntent = Literal[
    "triage_and_ring",
    "dispute_representment",
    "merchant_risk",
    "deadline_queue",
    "action_proposal",
    "full_case_review",
    "policy_lookup",
]

CopilotIntent = Literal[
    "triage_and_ring",
    "dispute_representment",
    "merchant_risk",
    "deadline_queue",
    "action_proposal",
    "full_case_review",
    "policy_lookup",
    "refused_sensitive",
]

AgentNodeName = Literal[
    "fraud_triage",
    "ring_investigation",
    "fraud_to_dispute_sync",
    "dispute",
    "merchant_risk",
    "synthesize",
]

SpecialistAgentName = Literal[
    "fraud_triage",
    "ring_investigation",
    "dispute",
    "merchant_risk",
]


class VerifiedCallerContext(BaseModel):
    """Server-authoritative caller identity resolved outside the LLM and request body."""

    actor_id: str
    actor_role: str


class CopilotRequest(BaseModel):
    """Case-scoped analyst query sent to the copilot service."""

    user_query: str = Field(min_length=1)
    case_id: str = ""
    dispute_id: str = ""
    merchant_id: str = ""
    session_id: str = ""


class Citation(BaseModel):
    """Grounded citation verified against RBAC-filtered retrieved tool outputs."""

    source_id: str
    source_type: Literal[
        "document",
        "transaction",
        "chargeback",
        "case",
        "merchant",
        "policy",
        "ring",
    ]
    title: str = ""
    detail: str = ""


class ProposedActionSummary(BaseModel):
    """Summary of an approval-gated privileged action created via ApprovalService."""

    approval_id: str
    action_id: str
    action_type: str
    target: str
    status: str
    approval_stage: str
    requires_fraud_signoff: bool = False
    requires_second_approver: bool = False
    reason: str = ""


class RoutingDecision(BaseModel):
    """Supervisor routing decision for the next specialist or final synthesis."""

    intent: ExcludeSensitiveIntent = "full_case_review"
    next_agent: Literal[
        "fraud_triage",
        "ring_investigation",
        "dispute",
        "merchant_risk",
        "synthesize",
    ]
    rationale: str = ""


class FraudAssessment(BaseModel):
    """Advisory fraud triage output; confirmation is strictly derived from operational state."""

    assessment: Literal["suspected_fraud", "low_risk", "insufficient_evidence"] = (
        "insufficient_evidence"
    )
    authoritative_confirmed: bool = False
    max_fraud_score: float | None = None
    reason_codes: list[str] = Field(default_factory=list)
    key_txn_ids: list[str] = Field(default_factory=list)
    summary: str = ""
    cited_source_ids: list[str] = Field(default_factory=list)


class RingFindings(BaseModel):
    """Entity-relationship and ring-investigation summary."""

    ring_detected: bool = False
    ring_id: str = ""
    shared_hubs: list[str] = Field(default_factory=list)
    linked_merchants: list[str] = Field(default_factory=list)
    linked_customers: list[str] = Field(default_factory=list)
    similar_case_ids: list[str] = Field(default_factory=list)
    summary: str = ""
    cited_source_ids: list[str] = Field(default_factory=list)


class CaseDisputeSyncEvent(BaseModel):
    """Deterministic fraud-to-dispute handoff event enforcing conservative POL-07 gating."""

    triggered: bool = False
    trigger_basis: Literal[
        "authoritative_confirmed_fraud",
        "suspected_fraud_with_ring_signals",
        "none",
    ] = "none"
    affected_dispute_ids: list[str] = Field(default_factory=list)
    pol07_fraud_signoff_required: bool = False
    audit_event_id: str = ""
    detail: str = ""


class DisputeFindings(BaseModel):
    """Dispute evidence assembly, POL-07 readiness, and representment draft."""

    dispute_ids: list[str] = Field(default_factory=list)
    due_at: str = ""
    pol07_ready: bool = False
    requires_fraud_signoff: bool = False
    requires_second_approver: bool = False
    draft_representment: str = ""
    missing_evidence: list[str] = Field(default_factory=list)
    summary: str = ""
    cited_source_ids: list[str] = Field(default_factory=list)


class MerchantRiskFindings(BaseModel):
    """Merchant-level risk ratio and operational anomaly assessment."""

    merchant_id: str = ""
    risk_tier: str = ""
    chargeback_rate_pct: float | None = None
    payout_hold_active: bool = False
    diagnosis: Literal[
        "fraud_ring_exposure",
        "operational_issue",
        "merchant_abuse",
        "insufficient_evidence",
    ] = "insufficient_evidence"
    summary: str = ""
    cited_source_ids: list[str] = Field(default_factory=list)


class SynthesisOutput(BaseModel):
    """Final synthesized copilot response before citation validation."""

    answer: str
    abstained: bool = False
    missing_evidence: list[str] = Field(default_factory=list)
    cited_source_ids: list[str] = Field(default_factory=list)


class CopilotResponse(BaseModel):
    """Verified, grounded response returned by CopilotService."""

    session_id: str
    run_id: str
    case_id: str = ""
    answer: str
    abstained: bool = False
    refused: bool = False
    degraded_mode: bool = False
    citations: list[Citation] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    proposed_actions: list[ProposedActionSummary] = Field(default_factory=list)
    fraud_assessment: FraudAssessment | None = None
    ring_findings: RingFindings | None = None
    dispute_sync_event: CaseDisputeSyncEvent | None = None
    dispute_findings: DisputeFindings | None = None
    merchant_risk_findings: MerchantRiskFindings | None = None
    agents_executed: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CopilotState(TypedDict, total=False):
    """Shared, masked, case-scoped LangGraph orchestration state."""

    run_id: str
    session_id: str
    case_id: str
    dispute_id: str
    merchant_id: str
    actor_id: str
    actor_role: str
    sensitive_context: bool

    user_query: str
    chat_history: list[dict[str, str]]
    intent: str
    next_agent: str
    visited_agents: list[str]
    step_count: int
    max_steps: int

    fraud_assessment: dict[str, object]
    ring_findings: dict[str, object]
    dispute_sync_event: dict[str, object]
    dispute_findings: dict[str, object]
    merchant_risk_findings: dict[str, object]

    retrieved_sources: dict[str, dict[str, str]]
    evidence_blocks: list[dict[str, object]]
    proposed_actions: list[dict[str, object]]
    missing_evidence: list[str]
    warnings: list[str]

    refused: bool
    abstained: bool
    degraded_mode: bool
    draft_answer: str
    draft_cited_ids: list[str]
    citations: list[dict[str, str]]
    final_response: str
