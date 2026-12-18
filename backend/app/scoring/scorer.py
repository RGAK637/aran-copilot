"""Deterministic rule engine and isolated diagnostic LogisticRegression baseline.

100% independent of LLMs and ground-truth labels (gt_fraud, gt_ring_id).
"""

from typing import Literal

import numpy as np

from app.scoring.features import extract_all_causal_features, extract_causal_features
from app.scoring.models import FeatureConfig, TransactionFeatures, TransactionScoreResult
from app.store.models import StoredDeviceLog, StoredTransaction

try:
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    _SKLEARN_AVAILABLE = True
except ImportError:
    LogisticRegression = None
    Pipeline = None
    StandardScaler = None
    _SKLEARN_AVAILABLE = False

MODEL_VERSION = "rules-v1+logreg-uncalibrated-baseline-v1"
NUMPY_FALLBACK_MODEL_VERSION = "rules-v1+numpy-logreg-uncalibrated-baseline-v1"

RULE_WEIGHTS: dict[str, float] = {
    "SHARED_DEVICE": 0.32,
    "SHARED_SUBNET": 0.18,
    "VELOCITY": 0.22,
    "NEW_DEVICE": 0.16,
    "BIN_CLUSTER": 0.15,
    "CROSS_MERCHANT_DEVICE": 0.12,
    "UPI_PAYEE_ADD": 0.10,
}


def _features_to_vector(f: TransactionFeatures) -> list[float]:
    return [
        float(f.log_amount),
        float(f.shared_device_accounts),
        float(f.shared_subnet_accounts),
        float(f.device_velocity_1h),
        float(f.subnet_velocity_1h),
        float(int(f.is_new_device)),
        float(f.bin_cluster_count),
        float(int(f.cross_merchant_device)),
        float(int(f.has_upi_payee_add)),
    ]


def _build_synthetic_baseline_dataset() -> tuple[np.ndarray, np.ndarray]:
    """Generate a deterministic synthetic feature matrix for the uncalibrated ML baseline."""
    rng = np.random.default_rng(42)
    n_per_class = 150

    # Class 0: benign baseline patterns (isolated device/subnet, low velocity)
    benign = np.column_stack(
        [
            rng.uniform(5.5, 10.6, size=n_per_class),  # log_amount (contextual)
            rng.choice([1, 2], size=n_per_class, p=[0.92, 0.08]),  # shared_device_accounts
            rng.choice([1, 2], size=n_per_class, p=[0.90, 0.10]),  # shared_subnet_accounts
            rng.choice([1, 2], size=n_per_class, p=[0.88, 0.12]),  # device_velocity_1h
            rng.choice([1, 2], size=n_per_class, p=[0.88, 0.12]),  # subnet_velocity_1h
            rng.choice([0, 1], size=n_per_class, p=[0.80, 0.20]),  # is_new_device
            rng.choice([0, 1], size=n_per_class, p=[0.50, 0.50]),  # bin_cluster_count
            np.zeros(n_per_class),  # cross_merchant_device
            np.zeros(n_per_class),  # has_upi_payee_add
        ]
    )

    # Class 1: coordinated fraud-ring / takeover patterns
    fraud = np.column_stack(
        [
            rng.uniform(7.0, 10.8, size=n_per_class),  # log_amount (contextual)
            rng.integers(2, 7, size=n_per_class),  # shared_device_accounts
            rng.integers(2, 7, size=n_per_class),  # shared_subnet_accounts
            rng.integers(2, 8, size=n_per_class),  # device_velocity_1h
            rng.integers(2, 8, size=n_per_class),  # subnet_velocity_1h
            rng.choice([0, 1], size=n_per_class, p=[0.15, 0.85]),  # is_new_device
            rng.integers(1, 5, size=n_per_class),  # bin_cluster_count
            rng.choice([0, 1], size=n_per_class, p=[0.20, 0.80]),  # cross_merchant_device
            rng.choice([0, 1], size=n_per_class, p=[0.75, 0.25]),  # has_upi_payee_add
        ]
    )

    x = np.vstack([benign, fraud])
    y = np.concatenate([np.zeros(n_per_class, dtype=int), np.ones(n_per_class, dtype=int)])
    return x, y


def evaluate_rules(features: TransactionFeatures) -> tuple[float, list[str]]:
    """Evaluate authoritative deterministic rules; amount has zero fraud penalty."""
    triggered: list[str] = []
    if features.shared_device_accounts >= 2:
        triggered.append("SHARED_DEVICE")
    if features.shared_subnet_accounts >= 2:
        triggered.append("SHARED_SUBNET")
    if features.device_velocity_1h >= 3 or features.subnet_velocity_1h >= 3:
        triggered.append("VELOCITY")
    if features.is_new_device:
        triggered.append("NEW_DEVICE")
    if features.bin_cluster_count >= 2:
        triggered.append("BIN_CLUSTER")
    if features.cross_merchant_device:
        triggered.append("CROSS_MERCHANT_DEVICE")
    if features.has_upi_payee_add:
        triggered.append("UPI_PAYEE_ADD")

    total = sum(RULE_WEIGHTS[code] for code in triggered)
    score = min(1.0, round(total, 4))
    return score, triggered


def risk_level_for_score(score: float) -> Literal["low", "medium", "high", "critical"]:
    """Map authoritative rule score to discrete operational risk tier."""
    if score >= 0.85:
        return "critical"
    if score >= 0.65:
        return "high"
    if score >= 0.35:
        return "medium"
    return "low"


class _NumpyLogisticBaseline:
    """Deterministic pure-NumPy L2 logistic regression fallback when sklearn DLLs are blocked."""

    def __init__(self, *, lr: float = 0.25, reg: float = 1.0, max_iter: int = 800) -> None:
        self._lr = lr
        self._reg = reg
        self._max_iter = max_iter
        self._mean = np.zeros(1, dtype=float)
        self._std = np.ones(1, dtype=float)
        self._weights = np.zeros(1, dtype=float)
        self._bias = 0.0

    @staticmethod
    def _sigmoid(z: np.ndarray) -> np.ndarray:
        clipped = np.clip(z, -30.0, 30.0)
        return 1.0 / (1.0 + np.exp(-clipped))

    def fit(self, x: np.ndarray, y: np.ndarray) -> "_NumpyLogisticBaseline":
        n_samples, n_features = x.shape
        self._mean = x.mean(axis=0)
        std = x.std(axis=0)
        self._std = np.where(std == 0.0, 1.0, std)
        x_norm = (x - self._mean) / self._std

        w = np.zeros(n_features, dtype=float)
        b = 0.0
        y_float = y.astype(float)
        for _ in range(self._max_iter):
            preds = self._sigmoid(x_norm @ w + b)
            err = preds - y_float
            grad_w = (x_norm.T @ err) / n_samples + (self._reg / n_samples) * w
            grad_b = float(err.mean())
            w -= self._lr * grad_w
            b -= self._lr * grad_b

        self._weights = w
        self._bias = b
        return self

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        x_norm = (x - self._mean) / self._std
        p1 = self._sigmoid(x_norm @ self._weights + self._bias)
        return np.column_stack([1.0 - p1, p1])


class FraudScorer:
    """Authoritative rule scorer paired with an isolated uncalibrated ML baseline."""

    def __init__(
        self,
        *,
        feature_config: FeatureConfig | None = None,
        use_sklearn: bool = True,
    ) -> None:
        self.feature_config = feature_config or FeatureConfig()
        if use_sklearn and _SKLEARN_AVAILABLE:
            assert Pipeline is not None and StandardScaler is not None and LogisticRegression is not None
            self.model: object = Pipeline(
                [
                    ("scaler", StandardScaler()),
                    ("clf", LogisticRegression(random_state=42, max_iter=1000)),
                ]
            )
            self.model_version = MODEL_VERSION
        else:
            self.model = _NumpyLogisticBaseline()
            self.model_version = NUMPY_FALLBACK_MODEL_VERSION

        x_train, y_train = _build_synthetic_baseline_dataset()
        self.model.fit(x_train, y_train)  # type: ignore[attr-defined]

    def predict_ml_baseline(self, features: TransactionFeatures) -> float:
        """Return uncalibrated LogisticRegression baseline probability (informational only)."""
        vec = np.asarray([_features_to_vector(features)], dtype=float)
        prob = float(self.model.predict_proba(vec)[0, 1])  # type: ignore[attr-defined]
        return min(1.0, max(0.0, round(prob, 4)))

    def score_from_features(self, features: TransactionFeatures) -> TransactionScoreResult:
        """Produce authoritative operational score from rules and isolated ML baseline."""
        rule_score, reason_codes = evaluate_rules(features)
        ml_baseline_score = self.predict_ml_baseline(features)

        # Rules are strictly authoritative; uncalibrated ML baseline does not alter fraud_score.
        operational_score = rule_score
        return TransactionScoreResult(
            txn_id=features.txn_id,
            fraud_score=operational_score,
            rule_score=rule_score,
            ml_baseline_score=ml_baseline_score,
            ml_calibrated=False,
            model_version=self.model_version,
            risk_level=risk_level_for_score(operational_score),
            reason_codes=reason_codes,
            features=features,
        )

    def score_transaction(
        self,
        target_txn: StoredTransaction,
        *,
        transactions: list[StoredTransaction],
        device_logs: list[StoredDeviceLog],
    ) -> TransactionScoreResult:
        """Score a single transaction using strictly causal past-only features."""
        features = extract_causal_features(
            target_txn,
            transactions=transactions,
            device_logs=device_logs,
            config=self.feature_config,
        )
        return self.score_from_features(features)

    def score_all(
        self,
        transactions: list[StoredTransaction],
        device_logs: list[StoredDeviceLog],
    ) -> list[TransactionScoreResult]:
        """Score all transactions causally in chronological order."""
        feature_list = extract_all_causal_features(
            transactions,
            device_logs,
            config=self.feature_config,
        )
        return [self.score_from_features(f) for f in feature_list]
