"""Typed Pydantic models for AranPay's operational SQLite store."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.security.models import MaskedDeviceLog, MaskedTransaction


class StoredTransaction(MaskedTransaction):
    currency: str = "INR"


class StoredDeviceLog(MaskedDeviceLog):
    pass


class StoredChargeback(BaseModel):
    dispute_id: str
    txn_id: str
    network: str
    card_token: str = ""
    bin: str = ""
    last4: str = ""
    cardholder_token: str = ""
    reason_code: str
    reason_desc: str
    amount_inr: float
    currency: str = "INR"
    received_at: str
    due_at: str
    status: str = "open"
    outcome: Literal["", "won", "lost"] = ""
    evidence_refs: list[str] = Field(default_factory=list)


class MerchantProfile(BaseModel):
    merchant_id: str
    display_name: str
    category: str
    risk_tier: Literal["low", "medium", "high"]
    chargeback_rate_pct: float = 0.0
    payout_hold_active: bool = False
    notes: str = ""
    updated_at: str


class CaseRecord(BaseModel):
    case_id: str
    title: str
    case_type: Literal["fraud_ring", "chargeback", "mixed"]
    ring_id: str = ""
    primary_txn_id: str = ""
    dispute_id: str = ""
    status: str = "open"
    risk_score: float | None = None
    summary: str = ""
    restricted: bool = False
    origin: Literal["operational", "ground_truth_seed"] = "operational"
    created_at: str
    updated_at: str


class CaseTransactionLink(BaseModel):
    case_id: str
    txn_id: str
    role_in_case: str = "ring_member"


class CaseEntity(BaseModel):
    case_id: str
    entity_type: Literal[
        "customer",
        "card",
        "upi",
        "wallet",
        "device",
        "ip",
        "subnet",
        "merchant",
        "dispute",
    ]
    entity_id: str
    label: str = ""
    risk_flag: bool = False


class CaseRelationship(BaseModel):
    case_id: str
    src_type: str
    src_id: str
    relation: str
    dst_type: str
    dst_id: str
    weight: float = 1.0
    evidence: str = ""


class DocumentRecord(BaseModel):
    doc_id: str
    doc_type: Literal["evidence", "complaint", "policy", "internal_note", "case_summary"]
    title: str = ""
    source_path: str
    extraction_method: Literal["pdf_text", "ocr", "eml", "text", "system"]
    text: str
    merchant_id: str = ""
    reason_code: str = ""
    payment_method: str = ""
    doc_date: str = ""
    case_id: str = ""
    untrusted_data: bool = True
    restricted: bool = False
    metadata: dict[str, str] = Field(default_factory=dict)


class SearchHit(BaseModel):
    doc_id: str
    doc_type: str
    title: str
    snippet: str
    text: str
    bm25_score: float
    merchant_id: str = ""
    reason_code: str = ""
    payment_method: str = ""
    doc_date: str = ""
    case_id: str = ""
    untrusted_data: bool = True
    restricted: bool = False


class CaseDetail(BaseModel):
    case: CaseRecord
    transactions: list[StoredTransaction] = Field(default_factory=list)
    entities: list[CaseEntity] = Field(default_factory=list)
    relationships: list[CaseRelationship] = Field(default_factory=list)
    chargebacks: list[StoredChargeback] = Field(default_factory=list)
    documents: list[DocumentRecord] = Field(default_factory=list)


class ApprovalRecord(BaseModel):
    approval_id: str
    action_id: str = ""
    case_id: str = ""
    dispute_id: str = ""
    target: str = ""
    action_type: str
    amount: Decimal = Decimal("0.00")
    amount_inr: float = 0.0
    currency: str = "INR"
    reason: str = ""
    evidence: str = ""
    expected_impact: str = ""
    rollback_plan: str = ""
    payload: dict[str, object] = Field(default_factory=dict)
    status: Literal[
        "proposed",
        "approved",
        "rejected",
        "executed",
        "verified",
        "reversed",
        "failed",
    ]
    approval_stage: Literal[
        "awaiting_fraud_signoff",
        "awaiting_approval",
        "awaiting_second_approval",
        "approved",
        "rejected",
        "executed",
        "verified",
        "reversed",
        "failed",
    ] = "awaiting_approval"
    requires_fraud_signoff: bool = False
    requires_second_approver: bool = False
    requested_by: str
    requested_role: str
    requested_at: str
    fraud_signoff_by: str = ""
    fraud_signoff_role: str = ""
    fraud_signoff_at: str = ""
    approved_by: str = ""
    approved_role: str = ""
    approved_at: str = ""
    second_approver_by: str = ""
    second_approver_role: str = ""
    second_approver_at: str = ""
    rejected_by: str = ""
    rejected_role: str = ""
    rejected_at: str = ""
    rejection_reason: str = ""
    idempotency_key: str | None = None
    executed_at: str = ""
    execution_result: dict[str, object] = Field(default_factory=dict)
    verified_by: str = ""
    verified_role: str = ""
    verified_at: str = ""
    verification_result: dict[str, object] = Field(default_factory=dict)
    reversed_by: str = ""
    reversed_role: str = ""
    reversed_at: str = ""
    reversal_reason: str = ""
    reversal_result: dict[str, object] = Field(default_factory=dict)
    created_at: str
    updated_at: str

    @model_validator(mode="after")
    def _sync_fields(self) -> "ApprovalRecord":
        if not self.action_id:
            self.action_id = self.approval_id
        if self.amount == Decimal("0.00") and self.amount_inr != 0.0:
            self.amount = Decimal(str(self.amount_inr)).quantize(Decimal("0.01"))
        else:
            self.amount = Decimal(str(self.amount)).quantize(Decimal("0.01"))
            self.amount_inr = float(self.amount)
        return self


class AuditLogRecord(BaseModel):
    event_id: str
    ts_utc: str
    actor_id: str = "system"
    actor_role: str = "system"
    event_type: str
    severity: Literal["HIGH", "MEDIUM", "LOW", "INFO"] = "INFO"
    source: str
    target_id: str = ""
    detail: str
    metadata: dict[str, object] = Field(default_factory=dict)


class CopilotSessionRecord(BaseModel):
    session_id: str
    case_id: str = ""
    actor_id: str = ""
    actor_role: str = ""
    messages: list[dict[str, object]] = Field(default_factory=list)
    created_at: str
    updated_at: str


class TransactionScoreHistoryRecord(BaseModel):
    id: int | None = None
    txn_id: str
    score_version: int
    fraud_score: float
    rule_score: float
    ml_baseline_score: float
    ml_calibrated: bool = False
    model_version: str
    reason_codes: list[str] = Field(default_factory=list)
    rescore_reason: str = "initial_scoring"
    is_current: bool = True
    scored_at: str


class RingRegistryRecord(BaseModel):
    case_id: str
    ring_id: str
    ring_fingerprint: str
    fingerprint_version: int = 1
    anchor_txn_id: str
    canonical_case_id: str
    lifecycle_status: Literal["active", "merged", "split", "ambiguous_review"] = "active"
    member_txns: list[str] = Field(default_factory=list)
    shared_hubs: list[str] = Field(default_factory=list)
    created_at: str
    updated_at: str


class CaseLifecycleEventRecord(BaseModel):
    event_id: str
    case_id: str
    event_type: Literal["created", "growth", "merged", "split", "ambiguous_reconciliation"]
    ring_fingerprint: str = ""
    fingerprint_version: int = 1
    related_case_ids: list[str] = Field(default_factory=list)
    member_txns: list[str] = Field(default_factory=list)
    detail: str = ""
    ts_utc: str


class AiUsageRecord(BaseModel):
    usage_id: str
    invocation_id: str
    run_id: str = ""
    ts_utc: str
    request_type: Literal["chat", "embedding"]
    model: str
    case_id: str = ""
    session_id: str = ""
    actor_id: str = "system"
    actor_role: str = "system"
    status: Literal["reserved", "ok", "fallback", "blocked", "budget_blocked", "error"]
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    reserved_cost_usd: float = 0.0
    cost_usd: float = 0.0
    pricing_known: bool = True
    latency_ms: int = 0
    error_category: str = ""
    updated_at: str


class AiUsageSummary(BaseModel):
    total_calls: int = 0
    successful_calls: int = 0
    reserved_calls: int = 0
    blocked_calls: int = 0
    error_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    reserved_cost_usd: float = 0.0
    by_model: dict[str, dict[str, float | int]] = Field(default_factory=dict)
    by_request_type: dict[str, dict[str, float | int]] = Field(default_factory=dict)
