"""Atomic scoring, ring reconciliation, historical rescoring, and graph query service."""

import hashlib
import json
from pathlib import Path

from app.config import get_settings
from app.scoring.models import (
    DetectedRing,
    RingGraphExport,
    ScoringRunSummary,
    TransactionScoreResult,
)
from app.scoring.ring_graph import (
    build_case_graph_records,
    detect_rings,
    export_ring_graph,
    reconcile_rings,
)
from app.scoring.scorer import FraudScorer
from app.store.db import connect_db
from app.store.models import CaseLifecycleEventRecord, RingRegistryRecord
from app.store.repository import OperationalRepository, utc_now_iso
from app.store.schema import init_operational_schema


def _canonical_digest(payload: object) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:12].upper()


def _ring_hubs(ring: DetectedRing) -> list[str]:
    return sorted(
        set(
            [f"device:{d}" for d in ring.shared_devices]
            + [f"subnet:{s}" for s in ring.shared_subnets]
            + list(ring.shared_instruments)
        )
    )


def run_scoring_on_repo(
    repo: OperationalRepository,
    *,
    scorer: FraudScorer | None = None,
    now_iso: str | None = None,
) -> ScoringRunSummary:
    """Run causal transaction scoring + structural ring detection atomically and idempotently.

    - Never reads gt_fraud, gt_ring_id, or ground-truth-seeded cases.
    - Never silently overwrites existing transaction_score_history versions.
    """
    now = now_iso or utc_now_iso()
    active_scorer = scorer or FraudScorer()

    transactions = repo.list_transactions()
    device_logs = repo.list_device_logs()
    chargebacks = repo.list_chargebacks()

    computed_scores = active_scorer.score_all(transactions, device_logs)
    score_entries: list[dict[str, object]] = []
    effective_scores_by_txn: dict[str, TransactionScoreResult] = {}
    skipped_existing = 0

    for res in computed_scores:
        existing_hist = repo.get_current_score_history(res.txn_id)
        if existing_hist is not None:
            skipped_existing += 1
            # Preserve the original/current operational score instead of silently overwriting.
            effective_scores_by_txn[res.txn_id] = res.model_copy(
                update={
                    "fraud_score": existing_hist.fraud_score,
                    "rule_score": existing_hist.rule_score,
                    "ml_baseline_score": existing_hist.ml_baseline_score,
                    "ml_calibrated": existing_hist.ml_calibrated,
                    "model_version": existing_hist.model_version,
                    "reason_codes": existing_hist.reason_codes,
                }
            )
            continue

        effective_scores_by_txn[res.txn_id] = res
        score_entries.append(
            {
                "txn_id": res.txn_id,
                "fraud_score": res.fraud_score,
                "rule_score": res.rule_score,
                "ml_baseline_score": res.ml_baseline_score,
                "ml_calibrated": res.ml_calibrated,
                "model_version": res.model_version,
                "reason_codes": res.reason_codes,
                "rescore_reason": "initial_scoring",
                "scored_at": now,
            }
        )

    candidates = detect_rings(
        transactions,
        chargebacks=chargebacks,
        score_results=effective_scores_by_txn,
    )
    existing_cases = repo.list_operational_ring_cases(include_merged=False)
    existing_by_case = {c.case_id: c for c in existing_cases}
    reconciled_rings, decisions = reconcile_rings(
        candidates,
        existing_cases,
        now_iso=now,
    )

    ring_upserts: list[dict[str, object]] = []
    merged_cases: list[tuple[str, str, str]] = []
    lifecycle_events: list[CaseLifecycleEventRecord] = []

    for dec in decisions:
        if dec.action == "unchanged":
            # Ensure neutral pre-existing cases get an initial ring_registry anchor if missing,
            # without emitting duplicate lifecycle events or changing case identity.
            ex = existing_by_case.get(dec.case_id)
            if ex is not None:
                has_reg = any(r.case_id == dec.case_id for r in repo.list_ring_registry())
                if has_reg:
                    continue
        ring = dec.ring
        txns_with_roles, entities, relationships = build_case_graph_records(
            ring,
            transactions=transactions,
            chargebacks=chargebacks,
        )
        hubs = _ring_hubs(ring)
        ex = existing_by_case.get(dec.case_id)
        created_at = ex.created_at if ex else now
        case_status = "ambiguous_review" if ring.lifecycle_status == "ambiguous_review" else "open"
        case_type = "mixed" if ring.dispute_ids else "fraud_ring"
        title_prefix = (
            f"Ambiguous Ring Review {ring.ring_fingerprint}"
            if ring.lifecycle_status == "ambiguous_review"
            else f"Ring {ring.ring_id}"
        )
        if ring.dispute_ids:
            title_prefix += f" & Dispute {', '.join(ring.dispute_ids)}"
        hub_label = " / ".join(ring.shared_devices + ring.shared_subnets)
        title = f"{title_prefix} ({hub_label})" if hub_label else title_prefix

        registry = RingRegistryRecord(
            case_id=ring.case_id,
            ring_id=ring.ring_id,
            ring_fingerprint=ring.ring_fingerprint,
            fingerprint_version=ring.fingerprint_version,
            anchor_txn_id=ring.anchor_txn_id,
            canonical_case_id=ring.case_id,
            lifecycle_status=ring.lifecycle_status,
            member_txns=ring.transaction_ids,
            shared_hubs=hubs,
            created_at=created_at,
            updated_at=now,
        )
        ring_upserts.append(
            {
                "case_id": ring.case_id,
                "title": title,
                "case_type": case_type,
                "ring_id": ring.ring_id,
                "primary_txn_id": ring.anchor_txn_id,
                "dispute_id": ring.dispute_ids[0] if ring.dispute_ids else "",
                "status": case_status,
                "risk_score": ring.ring_risk_score,
                "summary": ring.summary,
                "transactions_with_roles": txns_with_roles,
                "entities": entities,
                "relationships": relationships,
                "registry": registry,
                "sync_transactions": dec.action in {"split", "merged", "growth"},
            }
        )

        for merged_id in dec.merged_from_case_ids:
            merged_cases.append((merged_id, ring.case_id, now))

        if dec.action != "unchanged":
            ev_digest = _canonical_digest(
                {
                    "case_id": dec.case_id,
                    "action": dec.action,
                    "ring_fingerprint": ring.ring_fingerprint,
                    "fingerprint_version": ring.fingerprint_version,
                    "member_txns": ring.transaction_ids,
                    "related_case_ids": dec.related_case_ids,
                }
            )
            lifecycle_events.append(
                CaseLifecycleEventRecord(
                    event_id=f"LCE-{ev_digest}",
                    case_id=dec.case_id,
                    event_type=dec.action,
                    ring_fingerprint=ring.ring_fingerprint,
                    fingerprint_version=ring.fingerprint_version,
                    related_case_ids=dec.related_case_ids,
                    member_txns=ring.transaction_ids,
                    detail=dec.detail,
                    ts_utc=now,
                )
            )

    audit_events: list[dict[str, object]] = []
    if score_entries or lifecycle_events or ring_upserts:
        run_digest = _canonical_digest(
            {
                "scores": [
                    {
                        "txn_id": e["txn_id"],
                        "fraud_score": e["fraud_score"],
                        "reason_codes": e["reason_codes"],
                    }
                    for e in score_entries
                ],
                "rings": [
                    {
                        "case_id": r.case_id,
                        "ring_fingerprint": r.ring_fingerprint,
                        "fingerprint_version": r.fingerprint_version,
                        "txns": r.transaction_ids,
                        "status": r.lifecycle_status,
                    }
                    for r in reconciled_rings
                ],
                "lifecycle": [ev.event_id for ev in lifecycle_events],
            }
        )
        audit_events.append(
            {
                "event_id": f"AUD-SCORE-{run_digest}",
                "ts_utc": now,
                "actor_id": "scoring_service",
                "actor_role": "system",
                "event_type": "SCORING_RUN",
                "severity": "INFO",
                "source": "scoring.service",
                "target_id": ",".join(r.case_id for r in reconciled_rings) or "transactions",
                "detail": (
                    f"Scored {len(score_entries)} new transaction(s) "
                    f"(preserved {skipped_existing} existing), detected {len(reconciled_rings)} ring(s)."
                ),
                "metadata": {
                    "scored_count": len(score_entries),
                    "skipped_existing": skipped_existing,
                    "ring_count": len(reconciled_rings),
                },
            }
        )

    repo.persist_scoring_run(
        score_entries=score_entries,
        ring_upserts=ring_upserts,
        merged_cases=merged_cases,
        lifecycle_events=lifecycle_events,
        audit_events=audit_events,
    )

    ordered_results = [effective_scores_by_txn[r.txn_id] for r in computed_scores]
    return ScoringRunSummary(
        scored_transactions=len(score_entries),
        skipped_existing_scores=skipped_existing,
        detected_rings=len(reconciled_rings),
        reconciled_cases=len(ring_upserts),
        transaction_scores=ordered_results,
        rings=reconciled_rings,
        lifecycle_decisions=decisions,
    )


def rescore_transactions(
    repo: OperationalRepository,
    *,
    txn_ids: list[str],
    reason: str,
    actor_id: str = "system",
    actor_role: str = "system",
    scorer: FraudScorer | None = None,
    now_iso: str | None = None,
) -> list[TransactionScoreResult]:
    """Explicit historical rescoring: preserves all previous versions and writes audit log."""
    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise ValueError("Rescoring requires a non-empty rescore reason.")
    target_set = set(txn_ids)
    if not target_set:
        return []

    now = now_iso or utc_now_iso()
    active_scorer = scorer or FraudScorer()
    transactions = repo.list_transactions()
    device_logs = repo.list_device_logs()
    all_results = active_scorer.score_all(transactions, device_logs)
    selected = [res for res in all_results if res.txn_id in target_set]
    if not selected:
        return []

    score_entries = [
        {
            "txn_id": res.txn_id,
            "fraud_score": res.fraud_score,
            "rule_score": res.rule_score,
            "ml_baseline_score": res.ml_baseline_score,
            "ml_calibrated": res.ml_calibrated,
            "model_version": res.model_version,
            "reason_codes": res.reason_codes,
            "rescore_reason": cleaned_reason,
            "scored_at": now,
        }
        for res in selected
    ]
    audit_events = [
        {
            "ts_utc": now,
            "actor_id": actor_id,
            "actor_role": actor_role,
            "event_type": "HISTORICAL_RESCORE",
            "severity": "INFO",
            "source": "scoring.service.rescore_transactions",
            "target_id": ",".join(res.txn_id for res in selected),
            "detail": f"Explicitly rescored {len(selected)} transaction(s): {cleaned_reason}",
            "metadata": {
                "txn_ids": [res.txn_id for res in selected],
                "reason": cleaned_reason,
            },
        }
    ]
    repo.persist_scoring_run(
        score_entries=score_entries,
        ring_upserts=[],
        merged_cases=[],
        lifecycle_events=[],
        audit_events=audit_events,
    )
    return selected


def get_network_ring_graph(
    repo: OperationalRepository,
    *,
    case_id: str | None = None,
    scorer: FraudScorer | None = None,
) -> RingGraphExport:
    """Compute structural rings and return display graph / non-ring separation."""
    transactions = repo.list_transactions()
    device_logs = repo.list_device_logs()
    chargebacks = repo.list_chargebacks()
    active_scorer = scorer or FraudScorer()

    score_map: dict[str, TransactionScoreResult] = {}
    for res in active_scorer.score_all(transactions, device_logs):
        hist = repo.get_current_score_history(res.txn_id)
        if hist is not None:
            score_map[res.txn_id] = res.model_copy(
                update={
                    "fraud_score": hist.fraud_score,
                    "rule_score": hist.rule_score,
                    "reason_codes": hist.reason_codes,
                }
            )
        else:
            score_map[res.txn_id] = res

    candidates = detect_rings(transactions, chargebacks=chargebacks, score_results=score_map)
    existing = repo.list_operational_ring_cases(include_merged=False)
    reconciled, _ = reconcile_rings(candidates, existing, now_iso=utc_now_iso())
    return export_ring_graph(
        transactions,
        device_logs,
        chargebacks,
        reconciled,
        case_id=case_id,
    )


def run_scoring_on_db(db_path: Path | str | None = None) -> ScoringRunSummary:
    """Open aranpay.db, run scoring & ring detection atomically, and close cleanly."""
    target_db = db_path or get_settings().db_path
    conn = connect_db(target_db)
    try:
        init_operational_schema(conn)
        repo = OperationalRepository(conn)
        return run_scoring_on_repo(repo)
    finally:
        conn.close()
