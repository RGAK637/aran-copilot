"""Typed Pydantic models for causal fraud scoring and NetworkX ring detection."""

from typing import Literal

from pydantic import BaseModel, Field


class FeatureConfig(BaseModel):
    """Configurable causal window heuristics for transaction feature extraction."""

    new_device_lookback_days: int = 90
    new_device_session_exclusion_minutes: int = 15
    velocity_window_minutes: int = 60
    shared_window_hours: int = 24
    upi_payee_add_lookback_minutes: int = 30


class TransactionFeatures(BaseModel):
    """Strictly causal behavioural and network features at transaction event time."""

    txn_id: str
    amount_inr: float
    log_amount: float
    shared_device_accounts: int = 0
    shared_subnet_accounts: int = 0
    device_velocity_1h: int = 0
    subnet_velocity_1h: int = 0
    is_new_device: bool = False
    bin_cluster_count: int = 0
    cross_merchant_device: bool = False
    has_upi_payee_add: bool = False


class TransactionScoreResult(BaseModel):
    """Authoritative rule-based fraud score plus isolated diagnostic ML baseline."""

    txn_id: str
    fraud_score: float = Field(ge=0.0, le=1.0)
    rule_score: float = Field(ge=0.0, le=1.0)
    ml_baseline_score: float = Field(ge=0.0, le=1.0)
    ml_calibrated: bool = False
    model_version: str = "rules-v1+logreg-uncalibrated-baseline-v1"
    risk_level: Literal["low", "medium", "high", "critical"]
    reason_codes: list[str] = Field(default_factory=list)
    features: TransactionFeatures


class GraphNode(BaseModel):
    """Node in the NetworkX display / ring entity graph."""

    node_id: str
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
    ring_id: str = ""
    case_id: str = ""
    degree: int = 0
    metadata: dict[str, object] = Field(default_factory=dict)


class GraphEdge(BaseModel):
    """Edge in the NetworkX display / ring entity graph."""

    src_id: str
    dst_id: str
    src_type: str
    src_entity_id: str
    relation: str
    dst_type: str
    dst_entity_id: str
    weight: float = 1.0
    evidence: str = ""
    ring_id: str = ""


class DetectedRing(BaseModel):
    """Structural fraud ring cluster detected via NetworkX over shared hubs."""

    ring_id: str
    ring_fingerprint: str
    fingerprint_version: int = 1
    case_id: str = ""
    anchor_txn_id: str
    lifecycle_status: Literal["active", "merged", "split", "ambiguous_review"] = "active"
    transaction_ids: list[str] = Field(default_factory=list)
    customer_ids: list[str] = Field(default_factory=list)
    merchant_ids: list[str] = Field(default_factory=list)
    shared_devices: list[str] = Field(default_factory=list)
    shared_subnets: list[str] = Field(default_factory=list)
    shared_instruments: list[str] = Field(default_factory=list)
    shared_bins: list[str] = Field(default_factory=list)
    dispute_ids: list[str] = Field(default_factory=list)
    ring_risk_score: float = Field(ge=0.0, le=1.0)
    reason_codes: list[str] = Field(default_factory=list)
    summary: str = ""


class RingGraphExport(BaseModel):
    """Serializable entity-graph snapshot separating ring members from non-ring entities."""

    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    rings: list[DetectedRing] = Field(default_factory=list)
    non_ring_entities: list[GraphNode] = Field(default_factory=list)


class ReconciliationDecision(BaseModel):
    """Lifecycle reconciliation outcome for a detected ring candidate."""

    action: Literal[
        "created",
        "unchanged",
        "growth",
        "merged",
        "split",
        "ambiguous_reconciliation",
    ]
    case_id: str
    ring: DetectedRing
    related_case_ids: list[str] = Field(default_factory=list)
    merged_from_case_ids: list[str] = Field(default_factory=list)
    detail: str = ""


class ScoringRunSummary(BaseModel):
    """Summary returned after atomic scoring, ring detection, and persistence."""

    scored_transactions: int
    skipped_existing_scores: int = 0
    detected_rings: int
    reconciled_cases: int
    transaction_scores: list[TransactionScoreResult] = Field(default_factory=list)
    rings: list[DetectedRing] = Field(default_factory=list)
    lifecycle_decisions: list[ReconciliationDecision] = Field(default_factory=list)
