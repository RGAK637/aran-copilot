"""Fraud scoring, causal feature extraction, and NetworkX ring detection package."""

from app.scoring.features import extract_all_causal_features, extract_causal_features
from app.scoring.models import (
    DetectedRing,
    FeatureConfig,
    GraphEdge,
    GraphNode,
    ReconciliationDecision,
    RingGraphExport,
    ScoringRunSummary,
    TransactionFeatures,
    TransactionScoreResult,
)
from app.scoring.ring_graph import (
    build_display_graph,
    compute_ring_fingerprint,
    detect_rings,
    export_ring_graph,
    reconcile_rings,
)
from app.scoring.scorer import (
    MODEL_VERSION,
    NUMPY_FALLBACK_MODEL_VERSION,
    FraudScorer,
    evaluate_rules,
)
from app.scoring.service import (
    get_network_ring_graph,
    rescore_transactions,
    run_scoring_on_db,
    run_scoring_on_repo,
)

__all__ = [
    "MODEL_VERSION",
    "NUMPY_FALLBACK_MODEL_VERSION",
    "DetectedRing",
    "FeatureConfig",
    "FraudScorer",
    "GraphEdge",
    "GraphNode",
    "ReconciliationDecision",
    "RingGraphExport",
    "ScoringRunSummary",
    "TransactionFeatures",
    "TransactionScoreResult",
    "build_display_graph",
    "compute_ring_fingerprint",
    "detect_rings",
    "evaluate_rules",
    "export_ring_graph",
    "extract_all_causal_features",
    "extract_causal_features",
    "get_network_ring_graph",
    "reconcile_rings",
    "rescore_transactions",
    "run_scoring_on_db",
    "run_scoring_on_repo",
]
