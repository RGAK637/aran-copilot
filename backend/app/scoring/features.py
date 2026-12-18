"""Strictly causal (past-only) feature extraction over masked operational records.

Never reads ground-truth fields (gt_fraud, gt_ring_id) or raw/vault data.
"""

import math
from datetime import UTC, datetime, timedelta

from app.scoring.models import FeatureConfig, TransactionFeatures
from app.store.models import StoredDeviceLog, StoredTransaction


def parse_utc_timestamp(raw_ts: str) -> datetime:
    """Parse an ISO-8601 timestamp into an aware UTC datetime."""
    dt = datetime.fromisoformat(raw_ts)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _matches_upi_payee_add(log: StoredDeviceLog, txn: StoredTransaction) -> bool:
    """Verify explicit customer + payee/transaction match for upi_payee_add events."""
    if log.event != "upi_payee_add" or log.customer_id != txn.customer_id:
        return False
    if log.txn_id:
        return log.txn_id == txn.txn_id
    marker = log.fingerprint.strip()
    if not marker:
        return False
    normalized = marker.removeprefix("payee:").strip()
    valid_targets = {t for t in (txn.payment_token, txn.merchant_id) if t}
    return normalized in valid_targets


def extract_causal_features(
    target_txn: StoredTransaction,
    *,
    transactions: list[StoredTransaction],
    device_logs: list[StoredDeviceLog],
    config: FeatureConfig | None = None,
) -> TransactionFeatures:
    """Compute strictly past-only features for target_txn at its timestamp_utc."""
    cfg = config or FeatureConfig()
    txn_ts = parse_utc_timestamp(target_txn.timestamp_utc)

    velocity_start = txn_ts - timedelta(minutes=cfg.velocity_window_minutes)
    shared_start = txn_ts - timedelta(hours=cfg.shared_window_hours)
    lookback_start = txn_ts - timedelta(days=cfg.new_device_lookback_days)
    session_excl_end = txn_ts - timedelta(minutes=cfg.new_device_session_exclusion_minutes)
    upi_lookback_start = txn_ts - timedelta(minutes=cfg.upi_payee_add_lookback_minutes)

    # Strictly causal transaction slice: exclude any future transactions (> txn_ts).
    causal_txns: list[tuple[datetime, StoredTransaction]] = []
    for other in transactions:
        other_ts = parse_utc_timestamp(other.timestamp_utc)
        if other_ts <= txn_ts:
            causal_txns.append((other_ts, other))

    # Strictly causal device-log slice: exclude any future logs (> txn_ts).
    causal_logs: list[tuple[datetime, StoredDeviceLog]] = []
    for log in device_logs:
        log_ts = parse_utc_timestamp(log.ts)
        if log_ts <= txn_ts:
            causal_logs.append((log_ts, log))

    device_velocity_1h = 0
    subnet_velocity_1h = 0
    device_accounts: set[str] = set()
    subnet_accounts: set[str] = set()
    device_merchants: set[str] = set()
    bin_cards: set[str] = set()

    for other_ts, other in causal_txns:
        if target_txn.device_id and other.device_id == target_txn.device_id:
            if velocity_start <= other_ts <= txn_ts:
                device_velocity_1h += 1
            if shared_start <= other_ts <= txn_ts:
                device_accounts.add(other.customer_id)
                if other.merchant_id:
                    device_merchants.add(other.merchant_id)

        if target_txn.subnet_token and other.subnet_token == target_txn.subnet_token:
            if velocity_start <= other_ts <= txn_ts:
                subnet_velocity_1h += 1
            if shared_start <= other_ts <= txn_ts:
                subnet_accounts.add(other.customer_id)

        if target_txn.bin and other.bin == target_txn.bin and shared_start <= other_ts <= txn_ts:
            card_key = other.card_token or f"cust:{other.customer_id}"
            bin_cards.add(card_key)

    for log_ts, log in causal_logs:
        if shared_start <= log_ts <= txn_ts:
            if target_txn.device_id and log.device_id == target_txn.device_id:
                device_accounts.add(log.customer_id)
            if target_txn.subnet_token and log.subnet_token == target_txn.subnet_token:
                subnet_accounts.add(log.customer_id)

    # NEW_DEVICE: true iff (customer_id, device_id) has NO activity in [txn_ts - 90d, txn_ts - 15m).
    is_new_device = False
    if target_txn.device_id:
        has_prior_device_history = any(
            (
                other.txn_id != target_txn.txn_id
                and other.customer_id == target_txn.customer_id
                and other.device_id == target_txn.device_id
                and lookback_start <= other_ts < session_excl_end
            )
            for other_ts, other in causal_txns
        ) or any(
            (
                log.customer_id == target_txn.customer_id
                and log.device_id == target_txn.device_id
                and lookback_start <= log_ts < session_excl_end
            )
            for log_ts, log in causal_logs
        )
        is_new_device = not has_prior_device_history

    # UPI_PAYEE_ADD: triggers only for UPI txns with matching explicit payee-add log before txn.
    has_upi_payee_add = False
    if target_txn.payment_method == "upi":
        has_upi_payee_add = any(
            upi_lookback_start <= log_ts <= txn_ts and _matches_upi_payee_add(log, target_txn)
            for log_ts, log in causal_logs
        )

    return TransactionFeatures(
        txn_id=target_txn.txn_id,
        amount_inr=target_txn.amount_inr,
        log_amount=round(math.log1p(max(target_txn.amount_inr, 0.0)), 6),
        shared_device_accounts=len(device_accounts),
        shared_subnet_accounts=len(subnet_accounts),
        device_velocity_1h=device_velocity_1h,
        subnet_velocity_1h=subnet_velocity_1h,
        is_new_device=is_new_device,
        bin_cluster_count=len(bin_cards),
        cross_merchant_device=len(device_merchants) >= 2,
        has_upi_payee_add=has_upi_payee_add,
    )


def extract_all_causal_features(
    transactions: list[StoredTransaction],
    device_logs: list[StoredDeviceLog],
    *,
    config: FeatureConfig | None = None,
) -> list[TransactionFeatures]:
    """Extract causal features for all transactions ordered deterministically by time."""
    ordered = sorted(
        transactions,
        key=lambda t: (parse_utc_timestamp(t.timestamp_utc), t.txn_id),
    )
    return [
        extract_causal_features(
            txn,
            transactions=ordered,
            device_logs=device_logs,
            config=config,
        )
        for txn in ordered
    ]
