"""Regression & verification tests for causal fraud scoring, NetworkX rings, and atomic persistence."""

import csv
import json
import sqlite3
from pathlib import Path

import pytest

from app.scoring import (
    FraudScorer,
    detect_rings,
    export_ring_graph,
    extract_causal_features,
    get_network_ring_graph,
    reconcile_rings,
    rescore_transactions,
    run_scoring_on_repo,
)
from app.scoring.scorer import MODEL_VERSION, NUMPY_FALLBACK_MODEL_VERSION
from app.security.leakage import assert_no_leaks
from app.store import (
    OperationalRepository,
    connect_db,
    init_operational_schema,
    seed_from_masked_dir,
)
from app.store.models import StoredChargeback, StoredDeviceLog, StoredTransaction

MASKED_DIR = Path(__file__).resolve().parents[2] / "data" / "masked"


def _txn(
    txn_id: str,
    ts: str,
    *,
    amount_inr: float = 1200.0,
    payment_method: str = "card",
    card_token: str = "",
    bin_code: str = "",
    last4: str = "",
    payment_token: str = "",
    customer_id: str = "CU-1",
    customer_token: str = "PS-1",
    merchant_id: str = "M-1",
    device_id: str = "D-1",
    ip_token: str = "IP-1",
    subnet_token: str = "SN-1",
    gt_fraud: bool = False,
    gt_ring_id: str = "",
) -> StoredTransaction:
    return StoredTransaction(
        txn_id=txn_id,
        timestamp_utc=ts,
        amount_inr=amount_inr,
        payment_method=payment_method,  # type: ignore[arg-type]
        card_token=card_token,
        bin=bin_code,
        last4=last4,
        payment_token=payment_token,
        customer_id=customer_id,
        customer_token=customer_token,
        merchant_id=merchant_id,
        device_id=device_id,
        ip_token=ip_token,
        subnet_token=subnet_token,
        gt_fraud=gt_fraud,
        gt_ring_id=gt_ring_id,
    )


def _log(
    ts: str,
    *,
    device_id: str = "D-1",
    ip_token: str = "IP-1",
    subnet_token: str = "SN-1",
    event: str = "login",
    customer_id: str = "CU-1",
    txn_id: str = "",
    fingerprint: str = "",
) -> StoredDeviceLog:
    return StoredDeviceLog(
        ts=ts,
        device_id=device_id,
        fingerprint=fingerprint,
        ip_token=ip_token,
        subnet_token=subnet_token,
        event=event,
        customer_id=customer_id,
        txn_id=txn_id,
    )


def _load_masked_transactions_only() -> tuple[
    list[StoredTransaction], list[StoredDeviceLog], list[StoredChargeback]
]:
    txns: list[StoredTransaction] = []
    with (MASKED_DIR / "transactions.csv").open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            txns.append(
                StoredTransaction(
                    txn_id=row["txn_id"].strip(),
                    timestamp_utc=row["timestamp_utc"].strip(),
                    amount_inr=float(row["amount_inr"]),
                    payment_method=row["payment_method"].strip(),  # type: ignore[arg-type]
                    card_token=(row.get("card_token") or "").strip(),
                    bin=(row.get("bin") or "").strip(),
                    last4=(row.get("last4") or "").strip(),
                    payment_token=(row.get("payment_token") or "").strip(),
                    customer_id=row["customer_id"].strip(),
                    customer_token=row["customer_token"].strip(),
                    merchant_id=row["merchant_id"].strip(),
                    device_id=(row.get("device_id") or "").strip(),
                    ip_token=(row.get("ip_token") or "").strip(),
                    subnet_token=(row.get("subnet_token") or "").strip(),
                    gt_fraud=bool(int(row.get("gt_fraud") or 0)),
                    gt_ring_id=(row.get("gt_ring_id") or "").strip(),
                )
            )
    logs: list[StoredDeviceLog] = []
    for line in (MASKED_DIR / "device_ip_logs.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            logs.append(StoredDeviceLog.model_validate(json.loads(line)))
    cbs: list[StoredChargeback] = []
    with (MASKED_DIR / "chargebacks.csv").open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            cbs.append(
                StoredChargeback(
                    dispute_id=row["dispute_id"].strip(),
                    txn_id=row["txn_id"].strip(),
                    network=row["network"].strip(),
                    card_token=(row.get("card_token") or "").strip(),
                    bin=(row.get("bin") or "").strip(),
                    last4=(row.get("last4") or "").strip(),
                    cardholder_token=(row.get("cardholder_token") or "").strip(),
                    reason_code=row["reason_code"].strip(),
                    reason_desc=row["reason_desc"].strip(),
                    amount_inr=float(row["amount_inr"]),
                    received_at=row["received_at"].strip(),
                    due_at=row["due_at"].strip(),
                    status=(row.get("status") or "open").strip(),
                    evidence_refs=[
                        p.strip() for p in (row.get("evidence_refs") or "").split("|") if p.strip()
                    ],
                )
            )
    return txns, logs, cbs


def _seed_raw_masked_tables_without_cases(db_path: Path) -> sqlite3.Connection:
    """Populate transactions, device_logs, and chargebacks with ZERO pre-seeded cases."""
    txns, logs, cbs = _load_masked_transactions_only()
    conn = connect_db(db_path)
    init_operational_schema(conn)
    for t in txns:
        conn.execute(
            """
            INSERT INTO transactions (
                txn_id, timestamp_utc, amount_inr, currency, payment_method,
                card_token, bin, last4, payment_token, customer_id, customer_token,
                merchant_id, device_id, ip_token, subnet_token, fraud_score,
                reason_codes_json, gt_fraud, gt_ring_id
            ) VALUES (?, ?, ?, 'INR', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, '[]', ?, ?)
            """,
            (
                t.txn_id,
                t.timestamp_utc,
                t.amount_inr,
                t.payment_method,
                t.card_token,
                t.bin,
                t.last4,
                t.payment_token,
                t.customer_id,
                t.customer_token,
                t.merchant_id,
                t.device_id,
                t.ip_token,
                t.subnet_token,
                int(t.gt_fraud),
                t.gt_ring_id,
            ),
        )
    for log in logs:
        conn.execute(
            """
            INSERT INTO device_logs (
                ts, device_id, fingerprint, ip_token, subnet_token, event, customer_id, txn_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                log.ts,
                log.device_id,
                log.fingerprint,
                log.ip_token,
                log.subnet_token,
                log.event,
                log.customer_id,
                log.txn_id,
            ),
        )
    for cb in cbs:
        conn.execute(
            """
            INSERT INTO chargebacks (
                dispute_id, txn_id, network, card_token, bin, last4, cardholder_token,
                reason_code, reason_desc, amount_inr, currency, received_at, due_at,
                status, outcome, evidence_refs_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'INR', ?, ?, ?, '', ?)
            """,
            (
                cb.dispute_id,
                cb.txn_id,
                cb.network,
                cb.card_token,
                cb.bin,
                cb.last4,
                cb.cardholder_token,
                cb.reason_code,
                cb.reason_desc,
                cb.amount_inr,
                cb.received_at,
                cb.due_at,
                cb.status,
                json.dumps(cb.evidence_refs),
            ),
        )
    conn.commit()
    return conn


def _insert_txns_and_logs(
    conn: sqlite3.Connection,
    txns: list[StoredTransaction],
    logs: list[StoredDeviceLog] | None = None,
) -> None:
    for t in txns:
        conn.execute(
            """
            INSERT OR REPLACE INTO transactions (
                txn_id, timestamp_utc, amount_inr, currency, payment_method,
                card_token, bin, last4, payment_token, customer_id, customer_token,
                merchant_id, device_id, ip_token, subnet_token, fraud_score,
                reason_codes_json, gt_fraud, gt_ring_id
            ) VALUES (?, ?, ?, 'INR', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, '[]', ?, ?)
            """,
            (
                t.txn_id,
                t.timestamp_utc,
                t.amount_inr,
                t.payment_method,
                t.card_token,
                t.bin,
                t.last4,
                t.payment_token,
                t.customer_id,
                t.customer_token,
                t.merchant_id,
                t.device_id,
                t.ip_token,
                t.subnet_token,
                int(t.gt_fraud),
                t.gt_ring_id,
            ),
        )
    for log in logs or []:
        conn.execute(
            """
            INSERT OR IGNORE INTO device_logs (
                ts, device_id, fingerprint, ip_token, subnet_token, event, customer_id, txn_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                log.ts,
                log.device_id,
                log.fingerprint,
                log.ip_token,
                log.subnet_token,
                log.event,
                log.customer_id,
                log.txn_id,
            ),
        )
    conn.commit()


def test_ground_truth_independence() -> None:
    txns, logs, cbs = _load_masked_transactions_only()
    stripped_txns = [
        t.model_copy(update={"gt_fraud": False, "gt_ring_id": ""}) for t in txns
    ]
    scorer = FraudScorer()

    orig_scores = scorer.score_all(txns, logs)
    stripped_scores = scorer.score_all(stripped_txns, logs)
    assert orig_scores == stripped_scores

    orig_rings = detect_rings(
        txns,
        chargebacks=cbs,
        score_results={r.txn_id: r for r in orig_scores},
    )
    stripped_rings = detect_rings(
        stripped_txns,
        chargebacks=cbs,
        score_results={r.txn_id: r for r in stripped_scores},
    )
    assert orig_rings == stripped_rings
    assert len(stripped_rings) == 3
    r03_ring = next(r for r in stripped_rings if "T1" in r.transaction_ids)
    assert r03_ring.transaction_ids == ["T1", "T2", "T3", "T4", "T5"]


def test_indirect_label_leakage_detection_without_gt_cases(tmp_path: Path) -> None:
    # 1) DB with zero pre-seeded cases
    clean_conn = _seed_raw_masked_tables_without_cases(tmp_path / "no_cases.db")
    try:
        clean_repo = OperationalRepository(clean_conn)
        clean_summary = run_scoring_on_repo(clean_repo)
        assert clean_summary.detected_rings == 3
        clean_r03 = next(r for r in clean_summary.rings if "T1" in r.transaction_ids)
        assert clean_r03.transaction_ids == ["T1", "T2", "T3", "T4", "T5"]
        assert clean_r03.shared_devices == ["D-7F3A91"]
        assert clean_r03.shared_subnets == ["SN-B44F"]
        assert clean_r03.merchant_ids == ["M-20431", "M-20977"]
    finally:
        clean_conn.close()

    # 2) DB seeded by loader (has CASE-R03 with origin='ground_truth_seed')
    seeded_db = tmp_path / "seeded.db"
    seed_from_masked_dir(seeded_db, MASKED_DIR)
    seeded_conn = connect_db(seeded_db)
    try:
        seeded_repo = OperationalRepository(seeded_conn)
        seeded_summary = run_scoring_on_repo(seeded_repo)
        # Scoring must ignore loader-created CASE-R03 (ground_truth_seed) and reconcile operationally.
        assert seeded_summary.detected_rings == 3
        seeded_r03 = next(r for r in seeded_summary.rings if "T1" in r.transaction_ids)
        assert seeded_r03.case_id != "CASE-R03"
        assert seeded_r03.case_id == clean_r03.case_id
    finally:
        seeded_conn.close()


def test_neutral_case_reconciliation(tmp_path: Path) -> None:
    conn = _seed_raw_masked_tables_without_cases(tmp_path / "neutral.db")
    try:
        # Insert an independent neutral pre-existing operational case covering T1..T3.
        conn.execute(
            """
            INSERT INTO cases (
                case_id, title, case_type, ring_id, primary_txn_id, dispute_id,
                status, risk_score, summary, restricted, origin, created_at, updated_at
            ) VALUES (
                'CASE-NEUTRAL-01', 'Neutral Investigation', 'fraud_ring', 'NEUTRAL-1',
                'T1', '', 'open', 0.5, 'Pre-existing case', 0, 'operational',
                '2026-11-10T08:45:00Z', '2026-11-10T08:45:00Z'
            )
            """
        )
        for tid in ("T1", "T2", "T3"):
            conn.execute(
                "INSERT INTO case_transactions (case_id, txn_id, role_in_case) VALUES ('CASE-NEUTRAL-01', ?, 'ring_member')",
                (tid,),
            )
        conn.commit()

        repo = OperationalRepository(conn)
        summary = run_scoring_on_repo(repo)
        assert summary.detected_rings == 3
        r03_ring = next(r for r in summary.rings if "T1" in r.transaction_ids)
        assert r03_ring.case_id == "CASE-NEUTRAL-01"
        assert r03_ring.transaction_ids == ["T1", "T2", "T3", "T4", "T5"]
        r03_decision = next(d for d in summary.lifecycle_decisions if d.case_id == "CASE-NEUTRAL-01")
        assert r03_decision.action == "growth"

        events = repo.list_case_lifecycle_events(case_id="CASE-NEUTRAL-01")
        assert len(events) == 1
        assert events[0].event_type == "growth"
    finally:
        conn.close()


def test_future_event_invariance() -> None:
    txns, logs, _ = _load_masked_transactions_only()
    scorer = FraudScorer()

    t1_only = scorer.score_all([txns[0]], [logs[0], logs[1]])
    t1_with_future = scorer.score_all(txns, logs)

    assert t1_only[0] == t1_with_future[0]
    assert t1_with_future[0].reason_codes == ["NEW_DEVICE"]
    # Subsequent transactions escalate causally as shared infrastructure accumulates
    assert "SHARED_DEVICE" in t1_with_future[1].reason_codes
    assert "BIN_CLUSTER" in t1_with_future[1].reason_codes
    assert "VELOCITY" in t1_with_future[2].reason_codes
    assert "UPI_PAYEE_ADD" in t1_with_future[2].reason_codes


def test_causal_windows_exclude_out_of_window_and_future_events() -> None:
    target = _txn(
        "T-NOW",
        "2026-11-10T12:00:00Z",
        card_token="TKN-NOW",
        bin_code="453201",
        customer_id="CU-NOW",
        merchant_id="M-NOW",
        device_id="D-WIN",
        subnet_token="SN-WIN",
    )
    # 61 minutes earlier: outside 1h velocity, inside 24h shared window
    older_61m = _txn(
        "T-61M",
        "2026-11-10T10:59:00Z",
        card_token="TKN-61M",
        bin_code="453201",
        customer_id="CU-61M",
        merchant_id="M-61M",
        device_id="D-WIN",
        subnet_token="SN-WIN",
    )
    # 25 hours earlier: outside 24h shared/BIN window
    older_25h = _txn(
        "T-25H",
        "2026-11-09T11:00:00Z",
        card_token="TKN-25H",
        bin_code="453201",
        customer_id="CU-25H",
        merchant_id="M-25H",
        device_id="D-WIN",
        subnet_token="SN-WIN",
    )
    # 1 second in the future: must be completely ignored
    future_1s = _txn(
        "T-FUT",
        "2026-11-10T12:00:01Z",
        card_token="TKN-FUT",
        bin_code="453201",
        customer_id="CU-FUT",
        merchant_id="M-FUT",
        device_id="D-WIN",
        subnet_token="SN-WIN",
    )
    # Established device log for CU-NOW 2 days ago so NEW_DEVICE=False
    prior_log = _log("2026-11-08T12:00:00Z", device_id="D-WIN", customer_id="CU-NOW")

    feats = extract_causal_features(
        target,
        transactions=[older_25h, older_61m, target, future_1s],
        device_logs=[prior_log],
    )
    assert feats.device_velocity_1h == 1
    assert feats.subnet_velocity_1h == 1
    assert feats.shared_device_accounts == 2  # CU-NOW + CU-61M only (not CU-25H or CU-FUT)
    assert feats.shared_subnet_accounts == 2
    assert feats.bin_cluster_count == 2  # TKN-NOW + TKN-61M only
    assert feats.cross_merchant_device is True
    assert feats.is_new_device is False


def test_new_device_cutoff_boundaries() -> None:
    target = _txn("T-ND", "2026-11-10T12:00:00Z", customer_id="CU-A", device_id="D-A")

    # 10 min before (< 15m exclusion) -> still NEW_DEVICE
    f_10m = extract_causal_features(
        target,
        transactions=[target],
        device_logs=[_log("2026-11-10T11:50:00Z", customer_id="CU-A", device_id="D-A")],
    )
    assert f_10m.is_new_device is True

    # Exactly 15 min before (exclusive upper bound [ts-90d, ts-15m)) -> NEW_DEVICE=True
    f_15m = extract_causal_features(
        target,
        transactions=[target],
        device_logs=[_log("2026-11-10T11:45:00Z", customer_id="CU-A", device_id="D-A")],
    )
    assert f_15m.is_new_device is True

    # 16 min before -> established history -> NEW_DEVICE=False
    f_16m = extract_causal_features(
        target,
        transactions=[target],
        device_logs=[_log("2026-11-10T11:44:00Z", customer_id="CU-A", device_id="D-A")],
    )
    assert f_16m.is_new_device is False

    # Exactly 90 days ago (inclusive lower bound) -> NEW_DEVICE=False
    f_90d = extract_causal_features(
        target,
        transactions=[target],
        device_logs=[_log("2026-08-12T12:00:00Z", customer_id="CU-A", device_id="D-A")],
    )
    assert f_90d.is_new_device is False

    # 90 days + 1 second ago -> outside lookback -> NEW_DEVICE=True
    f_90d_1s = extract_causal_features(
        target,
        transactions=[target],
        device_logs=[_log("2026-08-12T11:59:59Z", customer_id="CU-A", device_id="D-A")],
    )
    assert f_90d_1s.is_new_device is True

    # Different customer on same device 2 days ago -> NEW_DEVICE=True for CU-A
    f_other_cust = extract_causal_features(
        target,
        transactions=[target],
        device_logs=[_log("2026-11-08T12:00:00Z", customer_id="CU-OTHER", device_id="D-A")],
    )
    assert f_other_cust.is_new_device is True


def test_upi_payee_add_matching_rules() -> None:
    upi_txn = _txn(
        "T-UPI",
        "2026-11-10T12:00:00Z",
        payment_method="upi",
        payment_token="UPI-4C52",
        customer_id="CU-U1",
        merchant_id="M-U1",
        device_id="D-U1",
    )
    # 1) No payee_add event -> False (never inferred from UPI method alone)
    assert (
        extract_causal_features(upi_txn, transactions=[upi_txn], device_logs=[]).has_upi_payee_add
        is False
    )
    # 2) Different txn_id -> False
    assert (
        extract_causal_features(
            upi_txn,
            transactions=[upi_txn],
            device_logs=[
                _log(
                    "2026-11-10T11:59:00Z",
                    event="upi_payee_add",
                    customer_id="CU-U1",
                    txn_id="T-OTHER",
                )
            ],
        ).has_upi_payee_add
        is False
    )
    # 3) Different customer -> False
    assert (
        extract_causal_features(
            upi_txn,
            transactions=[upi_txn],
            device_logs=[
                _log(
                    "2026-11-10T11:59:00Z",
                    event="upi_payee_add",
                    customer_id="CU-OTHER",
                    txn_id="T-UPI",
                )
            ],
        ).has_upi_payee_add
        is False
    )
    # 4) Outside 30-min lookback -> False
    assert (
        extract_causal_features(
            upi_txn,
            transactions=[upi_txn],
            device_logs=[
                _log(
                    "2026-11-10T11:20:00Z",
                    event="upi_payee_add",
                    customer_id="CU-U1",
                    txn_id="T-UPI",
                )
            ],
        ).has_upi_payee_add
        is False
    )
    # 5) Explicit matching payee marker without txn_id -> True
    assert (
        extract_causal_features(
            upi_txn,
            transactions=[upi_txn],
            device_logs=[
                _log(
                    "2026-11-10T11:58:00Z",
                    event="upi_payee_add",
                    customer_id="CU-U1",
                    fingerprint="payee:UPI-4C52",
                )
            ],
        ).has_upi_payee_add
        is True
    )


def test_ring_detection_and_display_graph_separation(tmp_path: Path) -> None:
    conn = _seed_raw_masked_tables_without_cases(tmp_path / "ring.db")
    try:
        repo = OperationalRepository(conn)
        summary = run_scoring_on_repo(repo)
        assert summary.detected_rings == 3
        ring = next(r for r in summary.rings if "T1" in r.transaction_ids)
        assert ring.transaction_ids == ["T1", "T2", "T3", "T4", "T5"]
        assert ring.shared_devices == ["D-7F3A91"]
        assert ring.shared_subnets == ["SN-B44F"]
        assert ring.merchant_ids == ["M-20431", "M-20977"]
        assert ring.dispute_ids == ["CB-77812"]

        full_graph = get_network_ring_graph(repo)
        non_ring_ids = {n.entity_id for n in full_graph.non_ring_entities}
        assert {"D-19BB02", "IP-D38752", "SN-3368"}.issubset(non_ring_ids)
        # Verify display graph still includes CU-1001's login-only edge to D-19BB02
        assert any(
            e.src_entity_id == "CU-1001" and e.dst_entity_id == "D-19BB02"
            for e in full_graph.edges
        )

        # Case-scoped export must strictly exclude non-ring entities
        case_graph = get_network_ring_graph(repo, case_id=ring.case_id)
        case_entity_ids = {n.entity_id for n in case_graph.nodes}
        assert "D-7F3A91" in case_entity_ids
        assert "SN-B44F" in case_entity_ids
        assert "D-19BB02" not in case_entity_ids
        assert "IP-D38752" not in case_entity_ids
        assert "SN-3368" not in case_entity_ids

        # Shared merchant alone must never form a ring
        t_m1 = _txn("TM1", "2026-11-10T10:00:00Z", customer_id="CU-M1", merchant_id="M-SHARED", device_id="D-M1", subnet_token="SN-M1", card_token="C-M1")
        t_m2 = _txn("TM2", "2026-11-10T10:05:00Z", customer_id="CU-M2", merchant_id="M-SHARED", device_id="D-M2", subnet_token="SN-M2", card_token="C-M2")
        assert detect_rings([t_m1, t_m2]) == []
        export_empty = export_ring_graph([t_m1, t_m2], [], [], [])
        assert export_empty.rings == []
    finally:
        conn.close()


def test_stable_ring_identity_growth_merge_split_and_ambiguous(tmp_path: Path) -> None:
    # 1) Growth: start with {T1, T2} on D-G1, then add T3 on D-G1 + SN-G1
    conn = connect_db(tmp_path / "lifecycle.db")
    try:
        init_operational_schema(conn)
        repo = OperationalRepository(conn)
        t1 = _txn("TG1", "2026-11-10T08:00:00Z", customer_id="C1", device_id="D-G1", subnet_token="SN-U1")
        t2 = _txn("TG2", "2026-11-10T08:05:00Z", customer_id="C2", device_id="D-G1", subnet_token="SN-U2")
        _insert_txns_and_logs(conn, [t1, t2])
        s1 = run_scoring_on_repo(repo)
        assert s1.detected_rings == 1
        persistent_case_id = s1.rings[0].case_id
        fp_v1 = s1.rings[0].ring_fingerprint

        # Add T3 sharing D-G1 and also creating a new shared subnet hub SN-U1
        t3 = _txn("TG3", "2026-11-10T08:10:00Z", customer_id="C3", device_id="D-G1", subnet_token="SN-U1")
        _insert_txns_and_logs(conn, [t3])
        s2 = run_scoring_on_repo(repo)
        assert s2.detected_rings == 1
        assert s2.rings[0].case_id == persistent_case_id
        assert s2.rings[0].ring_fingerprint != fp_v1
        assert s2.rings[0].fingerprint_version == 2
        assert s2.lifecycle_decisions[0].action == "growth"
    finally:
        conn.close()

    # 2) Merge: two separate operational cases unite via bridging txn
    conn_m = connect_db(tmp_path / "merge.db")
    try:
        init_operational_schema(conn_m)
        repo_m = OperationalRepository(conn_m)
        txns_initial = [
            _txn("MA1", "2026-11-10T08:00:00Z", customer_id="CA1", device_id="D-MA", subnet_token="SN-MA"),
            _txn("MA2", "2026-11-10T08:05:00Z", customer_id="CA2", device_id="D-MA", subnet_token="SN-MA"),
            _txn("MB1", "2026-11-10T08:10:00Z", customer_id="CB1", device_id="D-MB", subnet_token="SN-MB"),
            _txn("MB2", "2026-11-10T08:15:00Z", customer_id="CB2", device_id="D-MB", subnet_token="SN-MB"),
        ]
        _insert_txns_and_logs(conn_m, txns_initial)
        sm1 = run_scoring_on_repo(repo_m)
        assert sm1.detected_rings == 2
        case_a = next(r.case_id for r in sm1.rings if "MA1" in r.transaction_ids)
        case_b = next(r.case_id for r in sm1.rings if "MB1" in r.transaction_ids)

        # Bridge D-MA and SN-MB via new transaction MC1
        _insert_txns_and_logs(
            conn_m,
            [_txn("MC1", "2026-11-10T08:20:00Z", customer_id="CC1", device_id="D-MA", subnet_token="SN-MB")],
        )
        sm2 = run_scoring_on_repo(repo_m)
        assert sm2.detected_rings == 1
        assert sm2.lifecycle_decisions[0].action == "merged"
        assert sm2.rings[0].case_id == case_a
        reg_map = {r.case_id: r for r in repo_m.list_ring_registry()}
        assert reg_map[case_a].lifecycle_status == "active"
        assert reg_map[case_b].lifecycle_status == "merged"
        assert reg_map[case_b].canonical_case_id == case_a
        assert any(ev.event_type == "merged" for ev in repo_m.list_case_lifecycle_events())
    finally:
        conn_m.close()

    # 3) Split: single existing case splits into two disconnected components
    conn_s = connect_db(tmp_path / "split.db")
    try:
        init_operational_schema(conn_s)
        repo_s = OperationalRepository(conn_s)
        s_txns = [
            _txn("SP1", "2026-11-10T08:00:00Z", customer_id="CS1", device_id="D-S1", subnet_token="SN-S1"),
            _txn("SP2", "2026-11-10T08:05:00Z", customer_id="CS2", device_id="D-S1", subnet_token="SN-S1"),
            _txn("SP3", "2026-11-10T08:10:00Z", customer_id="CS3", device_id="D-S2", subnet_token="SN-S2"),
            _txn("SP4", "2026-11-10T08:15:00Z", customer_id="CS4", device_id="D-S2", subnet_token="SN-S2"),
            _txn("SP_BRIDGE", "2026-11-10T08:20:00Z", customer_id="CS5", device_id="D-S1", subnet_token="SN-S2"),
        ]
        _insert_txns_and_logs(conn_s, s_txns)
        ss1 = run_scoring_on_repo(repo_s)
        assert ss1.detected_rings == 1
        parent_case_id = ss1.rings[0].case_id

        # Invalidate/remove the bridge transaction so the ring splits into {SP1,SP2} and {SP3,SP4}
        conn_s.execute("DELETE FROM case_transactions WHERE txn_id = 'SP_BRIDGE'")
        conn_s.execute("DELETE FROM transactions WHERE txn_id = 'SP_BRIDGE'")
        conn_s.commit()

        ss2 = run_scoring_on_repo(repo_s)
        assert ss2.detected_rings == 2
        assert all(d.action == "split" for d in ss2.lifecycle_decisions)
        anchor_ring = next(r for r in ss2.rings if "SP1" in r.transaction_ids)
        other_ring = next(r for r in ss2.rings if "SP3" in r.transaction_ids)
        assert anchor_ring.case_id == parent_case_id
        assert other_ring.case_id != parent_case_id
        parent_detail = repo_s.get_case_detail(parent_case_id, actor_role="fraud_analyst")
        assert parent_detail is not None
        assert [t.txn_id for t in parent_detail.transactions] == ["SP1", "SP2"]
        assert any(ev.event_type == "split" for ev in repo_s.list_case_lifecycle_events())
    finally:
        conn_s.close()

    # 4) Ambiguous reconciliation: two pre-existing cases partially overlap one candidate
    conn_a = connect_db(tmp_path / "ambig.db")
    try:
        init_operational_schema(conn_a)
        repo_a = OperationalRepository(conn_a)
        a_txns = [
            _txn("A1", "2026-11-10T08:00:00Z", customer_id="CA1", device_id="D-AMB", subnet_token="SN-AMB"),
            _txn("A2", "2026-11-10T08:05:00Z", customer_id="CA2", device_id="D-AMB", subnet_token="SN-AMB"),
            _txn("A90", "2026-11-10T09:00:00Z", customer_id="CA90", device_id="D-OTHER1", subnet_token="SN-OTHER1"),
            _txn("A91", "2026-11-10T09:05:00Z", customer_id="CA91", device_id="D-OTHER2", subnet_token="SN-OTHER2"),
        ]
        _insert_txns_and_logs(conn_a, a_txns)
        for cid, tids in (("CASE-PRE-1", ("A1", "A90")), ("CASE-PRE-2", ("A2", "A91"))):
            conn_a.execute(
                """
                INSERT INTO cases (
                    case_id, title, case_type, ring_id, primary_txn_id, dispute_id,
                    status, risk_score, summary, restricted, origin, created_at, updated_at
                ) VALUES (?, ?, 'fraud_ring', '', ?, '', 'open', 0.5, 'Pre', 0, 'operational',
                          '2026-11-10T08:00:00Z', '2026-11-10T08:00:00Z')
                """,
                (cid, cid, tids[0]),
            )
            for tid in tids:
                conn_a.execute(
                    "INSERT INTO case_transactions (case_id, txn_id, role_in_case) VALUES (?, ?, 'ring_member')",
                    (cid, tid),
                )
        conn_a.commit()

        sa = run_scoring_on_repo(repo_a)
        assert sa.detected_rings == 1
        assert sa.lifecycle_decisions[0].action == "ambiguous_reconciliation"
        assert sa.rings[0].lifecycle_status == "ambiguous_review"
        assert sa.rings[0].case_id.startswith("CASE-REVIEW-")
        # Neither pre-existing case was merged
        assert repo_a.get_case_detail("CASE-PRE-1", actor_role="fraud_analyst").case.status == "open"  # type: ignore[union-attr]
        assert repo_a.get_case_detail("CASE-PRE-2", actor_role="fraud_analyst").case.status == "open"  # type: ignore[union-attr]
    finally:
        conn_a.close()


def test_ml_isolation_and_amount_neutrality(monkeypatch: pytest.MonkeyPatch) -> None:
    txns, logs, _ = _load_masked_transactions_only()
    scorer = FraudScorer()
    baseline = scorer.score_all(txns, logs)

    # Force ML baseline to extreme inverted outputs; operational score must not move.
    monkeypatch.setattr(scorer, "predict_ml_baseline", lambda _f: 0.01)
    mutated = scorer.score_all(txns, logs)

    for b, m in zip(baseline, mutated, strict=True):
        assert b.ml_calibrated is False
        assert b.model_version in {MODEL_VERSION, NUMPY_FALLBACK_MODEL_VERSION}
        assert b.model_version == scorer.model_version
        assert m.fraud_score == b.fraud_score
        assert m.rule_score == b.rule_score
        assert m.risk_level == b.risk_level
        assert m.reason_codes == b.reason_codes
        assert m.ml_baseline_score == 0.01

    # Amount neutrality: 500 INR vs 24,000 INR vs 500,000 INR must yield identical fraud_score
    low_amt = _txn("TA1", "2026-11-10T12:00:00Z", amount_inr=500.0)
    mid_amt = _txn("TA1", "2026-11-10T12:00:00Z", amount_inr=24000.0)
    high_amt = _txn("TA1", "2026-11-10T12:00:00Z", amount_inr=500000.0)
    prior = [_log("2026-11-08T12:00:00Z", customer_id="CU-1", device_id="D-1")]

    s_low = scorer.score_transaction(low_amt, transactions=[low_amt], device_logs=prior)
    s_mid = scorer.score_transaction(mid_amt, transactions=[mid_amt], device_logs=prior)
    s_high = scorer.score_transaction(high_amt, transactions=[high_amt], device_logs=prior)

    assert s_low.fraud_score == s_mid.fraud_score == s_high.fraud_score == 0.0
    assert s_low.reason_codes == s_mid.reason_codes == s_high.reason_codes == []
    assert "HIGH_AMOUNT" not in s_high.reason_codes


def test_numpy_baseline_fallback_is_deterministic_and_diagnostic_only() -> None:
    txns, logs, _ = _load_masked_transactions_only()
    scorer = FraudScorer(use_sklearn=False)
    repeat_scorer = FraudScorer(use_sklearn=False)

    results = scorer.score_all(txns, logs)
    repeated = repeat_scorer.score_all(txns, logs)

    assert scorer.model_version == NUMPY_FALLBACK_MODEL_VERSION
    for result, repeat in zip(results, repeated, strict=True):
        assert result.model_version == NUMPY_FALLBACK_MODEL_VERSION
        assert result.ml_calibrated is False
        assert 0.0 <= result.ml_baseline_score <= 1.0
        assert result.ml_baseline_score == repeat.ml_baseline_score
        assert result.fraud_score == result.rule_score


def test_atomic_persistence_and_idempotency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    conn = _seed_raw_masked_tables_without_cases(tmp_path / "atomic.db")
    try:
        repo = OperationalRepository(conn)

        def _boom(*_args: object, **_kwargs: object) -> object:
            raise sqlite3.OperationalError("simulated mid-transaction failure")

        monkeypatch.setattr(repo, "append_audit_log", _boom)
        with pytest.raises(sqlite3.OperationalError, match="simulated mid-transaction failure"):
            run_scoring_on_repo(repo)

        # Zero partial results left behind
        assert conn.execute("SELECT COUNT(*) FROM transaction_score_history").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM transactions WHERE fraud_score IS NOT NULL").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM ring_registry").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM case_lifecycle_events").fetchone()[0] == 0

        monkeypatch.undo()
        first = run_scoring_on_repo(repo, now_iso="2026-11-10T10:00:00Z")
        second = run_scoring_on_repo(repo, now_iso="2026-11-10T10:05:00Z")

        assert first.scored_transactions == 18
        assert second.scored_transactions == 0
        assert second.skipped_existing_scores == 18
        assert all(d.action == "unchanged" for d in second.lifecycle_decisions)

        assert conn.execute("SELECT COUNT(*) FROM transaction_score_history").fetchone()[0] == 18
        assert conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM ring_registry").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM case_lifecycle_events").fetchone()[0] == 3
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_logs WHERE event_type = 'SCORING_RUN'"
            ).fetchone()[0]
            == 1
        )
    finally:
        conn.close()


def test_historical_rescoring_preserves_prior_versions_and_audits(tmp_path: Path) -> None:
    conn = _seed_raw_masked_tables_without_cases(tmp_path / "rescore.db")
    try:
        repo = OperationalRepository(conn)
        run_scoring_on_repo(repo, now_iso="2026-11-10T10:00:00Z")

        with pytest.raises(ValueError, match="non-empty"):
            rescore_transactions(repo, txn_ids=["T1"], reason="   ")

        v1_before = repo.get_current_score_history("T1")
        assert v1_before is not None and v1_before.score_version == 1

        rescored = rescore_transactions(
            repo,
            txn_ids=["T1"],
            reason="Post-incident historical rescore",
            actor_id="lead-1",
            actor_role="fraud_lead",
            now_iso="2026-11-10T12:00:00Z",
        )
        assert len(rescored) == 1

        history = repo.list_score_history("T1")
        assert len(history) == 2
        assert history[0].score_version == 1
        assert history[0].is_current is False
        assert history[0].rescore_reason == "initial_scoring"
        assert history[1].score_version == 2
        assert history[1].is_current is True
        assert history[1].rescore_reason == "Post-incident historical rescore"

        audit_logs = repo.list_audit_logs(event_type="HISTORICAL_RESCORE")
        assert len(audit_logs) == 1
        assert audit_logs[0].actor_id == "lead-1"
        assert "Post-incident historical rescore" in audit_logs[0].detail

        # Zero leakage check across all persisted scoring tables
        payloads: list[str] = []
        for table in (
            "transactions",
            "transaction_score_history",
            "cases",
            "ring_registry",
            "case_lifecycle_events",
            "audit_logs",
        ):
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            payloads.extend(" ".join(str(cell) for cell in tuple(row)) for row in rows)
        assert_no_leaks(payloads)
    finally:
        conn.close()


def test_reconcile_rings_standalone_unit() -> None:
    # Ensure reconcile_rings produces clean creation on empty existing_cases
    txns, _, cbs = _load_masked_transactions_only()
    candidates = detect_rings(txns, chargebacks=cbs)
    rings, decisions = reconcile_rings(candidates, [], now_iso="2026-11-10T10:00:00Z")
    assert len(rings) == 3
    assert all(d.action == "created" for d in decisions)
    assert all(r.case_id.startswith("CASE-RING-") for r in rings)
