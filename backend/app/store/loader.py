"""Idempotent, data-driven loader populating aranpay.db strictly from data/masked/."""

import csv
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path

from app.config import get_settings
from app.security.leakage import assert_no_leaks
from app.store.db import connect_db
from app.store.repository import utc_now_iso
from app.store.schema import init_operational_schema

_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


@dataclass(frozen=True)
class StoreSeedSummary:
    db_path: Path
    masked_dir: Path
    transactions: int
    device_logs: int
    chargebacks: int
    documents: int
    cases: int
    merchant_profiles: int
    audit_logs: int


def _split_pipe(val: str) -> list[str]:
    return [part.strip() for part in val.split("|") if part.strip()] if val else []


def _load_transactions(path: Path) -> list[dict[str, object]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    result: list[dict[str, object]] = []
    for row in rows:
        score_raw = (row.get("fraud_score") or "").strip()
        result.append(
            {
                "txn_id": row["txn_id"].strip(),
                "timestamp_utc": row["timestamp_utc"].strip(),
                "amount_inr": float(row["amount_inr"]),
                "currency": (row.get("currency") or "INR").strip(),
                "payment_method": row["payment_method"].strip(),
                "card_token": (row.get("card_token") or "").strip(),
                "bin": (row.get("bin") or "").strip(),
                "last4": (row.get("last4") or "").strip(),
                "payment_token": (row.get("payment_token") or "").strip(),
                "customer_id": row["customer_id"].strip(),
                "customer_token": row["customer_token"].strip(),
                "merchant_id": row["merchant_id"].strip(),
                "device_id": (row.get("device_id") or "").strip(),
                "ip_token": (row.get("ip_token") or "").strip(),
                "subnet_token": (row.get("subnet_token") or "").strip(),
                "fraud_score": float(score_raw) if score_raw else None,
                "reason_codes": _split_pipe(row.get("reason_codes", "")),
                "gt_fraud": int(row.get("gt_fraud") or 0),
                "gt_ring_id": (row.get("gt_ring_id") or "").strip(),
            }
        )
    return result


def _load_jsonl(path: Path) -> list[dict[str, object]]:
    if not path.is_file():
        return []
    items: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        cleaned = line.strip()
        if cleaned:
            items.append(json.loads(cleaned))
    return items


def _load_chargebacks(path: Path) -> list[dict[str, object]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    result: list[dict[str, object]] = []
    for row in rows:
        result.append(
            {
                "dispute_id": row["dispute_id"].strip(),
                "txn_id": row["txn_id"].strip(),
                "network": row["network"].strip(),
                "card_token": (row.get("card_token") or "").strip(),
                "bin": (row.get("bin") or "").strip(),
                "last4": (row.get("last4") or "").strip(),
                "cardholder_token": (row.get("cardholder_token") or "").strip(),
                "reason_code": row["reason_code"].strip(),
                "reason_desc": row["reason_desc"].strip(),
                "amount_inr": float(row["amount_inr"]),
                "currency": (row.get("currency") or "INR").strip(),
                "received_at": row["received_at"].strip(),
                "due_at": row["due_at"].strip(),
                "status": (row.get("status") or "open").strip(),
                "outcome": (row.get("outcome") or "").strip(),
                "evidence_refs": _split_pipe(row.get("evidence_refs", "")),
            }
        )
    return result


def _extract_doc_date(text: str, metadata: dict[str, str]) -> str:
    raw_date = metadata.get("date", "").strip()
    if raw_date:
        try:
            return parsedate_to_datetime(raw_date).date().isoformat()
        except (TypeError, ValueError):
            pass
    match = _ISO_DATE_RE.search(text)
    return match.group(1) if match else ""


def _derive_title(doc_id: str, text: str, metadata: dict[str, str]) -> str:
    subject = metadata.get("subject", "").strip()
    if subject:
        return f"{doc_id}: {subject}"
    for line in text.splitlines():
        cleaned = line.strip()
        if cleaned:
            return cleaned[:100]
    return doc_id


def _load_masked_documents_raw(masked_dir: Path) -> list[dict[str, object]]:
    """Read masked documents from documents.jsonl (or folder fallback) plus notes/."""
    manifest_path = masked_dir / "documents.jsonl"
    raw_docs: list[dict[str, object]] = []

    if manifest_path.is_file():
        for entry in _load_jsonl(manifest_path):
            raw_docs.append(
                {
                    "doc_id": str(entry["doc_id"]),
                    "doc_type": str(entry["doc_type"]),
                    "source_path": str(entry.get("source_path", "")),
                    "extraction_method": str(entry.get("extraction_method", "text")),
                    "text": str(entry["text"]).strip(),
                    "untrusted_data": int(bool(entry.get("untrusted_data", True))),
                    "restricted": int(bool(entry.get("restricted", False))),
                    "metadata": dict(entry.get("metadata") or {}),
                }
            )
    else:
        folder_specs = (
            ("evidence", "*.txt", "evidence", "text", 1),
            ("complaints", "*.eml", "complaint", "eml", 1),
            ("policies", "*.txt", "policy", "pdf_text", 0),
        )
        for folder_name, pattern, doc_type, method, untrusted in folder_specs:
            folder = masked_dir / folder_name
            if not folder.is_dir():
                continue
            for path in sorted(folder.glob(pattern)):
                raw_docs.append(
                    {
                        "doc_id": path.stem,
                        "doc_type": doc_type,
                        "source_path": str(path.relative_to(masked_dir)).replace("\\", "/"),
                        "extraction_method": method,
                        "text": path.read_text(encoding="utf-8").strip(),
                        "untrusted_data": untrusted,
                        "restricted": 0,
                        "metadata": {},
                    }
                )

    notes_dir = masked_dir / "notes"
    if notes_dir.is_dir():
        for path in sorted(notes_dir.glob("*.txt")):
            raw_docs.append(
                {
                    "doc_id": path.stem,
                    "doc_type": "internal_note",
                    "source_path": str(path.relative_to(masked_dir)).replace("\\", "/"),
                    "extraction_method": "text",
                    "text": path.read_text(encoding="utf-8").strip(),
                    "untrusted_data": 0,
                    "restricted": 1,
                    "metadata": {"classification": "restricted"},
                }
            )

    return raw_docs


def _enrich_documents(
    raw_docs: list[dict[str, object]],
    *,
    txns_by_id: dict[str, dict[str, object]],
    chargebacks: list[dict[str, object]],
    txn_to_case: dict[str, str],
    ring_to_case: dict[str, str],
) -> list[dict[str, object]]:
    """Derive case, merchant, reason_code, payment_method, and date from masked data."""
    cb_by_id: dict[str, dict[str, object]] = {str(cb["dispute_id"]): cb for cb in chargebacks}
    cb_by_evidence: dict[str, dict[str, object]] = {}
    for cb in chargebacks:
        for ref in cb["evidence_refs"]:  # type: ignore[attr-defined]
            cb_by_evidence[str(ref)] = cb

    enriched: list[dict[str, object]] = []
    for doc in raw_docs:
        doc_id = str(doc["doc_id"])
        text = str(doc["text"])
        meta: dict[str, str] = {str(k): str(v) for k, v in dict(doc["metadata"]).items()}

        linked_cb = cb_by_evidence.get(doc_id)
        if not linked_cb and meta.get("dispute_id"):
            linked_cb = cb_by_id.get(meta["dispute_id"])
        if not linked_cb:
            for dispute_id, cb in cb_by_id.items():
                if dispute_id in doc_id or dispute_id in text:
                    linked_cb = cb
                    break

        linked_txn: dict[str, object] | None = None
        if linked_cb:
            linked_txn = txns_by_id.get(str(linked_cb["txn_id"]))
        else:
            for txn_id, txn in txns_by_id.items():
                if re.search(rf"\b{re.escape(txn_id)}\b", text):
                    linked_txn = txn
                    break

        case_id = ""
        if linked_txn:
            case_id = txn_to_case.get(str(linked_txn["txn_id"]), "")
        if not case_id:
            for ring_id, cid in ring_to_case.items():
                if ring_id in text or cid in text or ring_id in doc_id:
                    case_id = cid
                    break

        merchant_id = str(linked_txn["merchant_id"]) if linked_txn else ""
        payment_method = str(linked_txn["payment_method"]) if linked_txn else ""
        reason_code = str(linked_cb["reason_code"]) if linked_cb else ""

        if linked_txn:
            meta.setdefault("linked_txn", str(linked_txn["txn_id"]))
        if linked_cb:
            meta.setdefault("linked_dispute", str(linked_cb["dispute_id"]))

        enriched.append(
            {
                "doc_id": doc_id,
                "doc_type": doc["doc_type"],
                "title": _derive_title(doc_id, text, meta),
                "source_path": doc["source_path"],
                "extraction_method": doc["extraction_method"],
                "text": text,
                "merchant_id": merchant_id,
                "reason_code": reason_code,
                "payment_method": payment_method,
                "doc_date": _extract_doc_date(text, meta),
                "case_id": case_id,
                "untrusted_data": doc["untrusted_data"],
                "restricted": doc["restricted"],
                "metadata": meta,
            }
        )

    return enriched


def _build_cases_and_summaries(
    *,
    transactions: list[dict[str, object]],
    chargebacks: list[dict[str, object]],
) -> tuple[list[dict[str, object]], dict[str, str], dict[str, str], list[dict[str, object]]]:
    """Group masked transactions & chargebacks dynamically into normalized cases and summaries."""
    txns_by_ring: dict[str, list[dict[str, object]]] = defaultdict(list)
    txns_by_id: dict[str, dict[str, object]] = {}
    for txn in transactions:
        txns_by_id[str(txn["txn_id"])] = txn
        ring_id = str(txn["gt_ring_id"])
        if ring_id:
            txns_by_ring[ring_id].append(txn)

    cbs_by_txn: dict[str, list[dict[str, object]]] = defaultdict(list)
    for cb in chargebacks:
        cbs_by_txn[str(cb["txn_id"])].append(cb)

    cases: list[dict[str, object]] = []
    txn_to_case: dict[str, str] = {}
    ring_to_case: dict[str, str] = {}
    summary_docs: list[dict[str, object]] = []

    for ring_id, ring_txns in sorted(txns_by_ring.items()):
        ring_slug = ring_id.replace("-", "")
        case_id = f"CASE-{ring_slug}"
        ring_to_case[ring_id] = case_id
        ring_cbs = [
            cb for txn in ring_txns for cb in cbs_by_txn.get(str(txn["txn_id"]), [])
        ]
        primary_cb = ring_cbs[0] if ring_cbs else None
        primary_txn = (
            txns_by_id[str(primary_cb["txn_id"])] if primary_cb else ring_txns[0]
        )

        merchants = sorted({str(t["merchant_id"]) for t in ring_txns if t["merchant_id"]})
        devices = sorted({str(t["device_id"]) for t in ring_txns if t["device_id"]})
        subnets = sorted({str(t["subnet_token"]) for t in ring_txns if t["subnet_token"]})
        txn_ids = [str(t["txn_id"]) for t in ring_txns]

        for tid in txn_ids:
            txn_to_case[tid] = case_id

        summary_text = (
            f"{case_id} links {len(ring_txns)} transactions ({', '.join(txn_ids)}) "
            f"across merchants {', '.join(merchants)} "
            f"sharing device(s) {', '.join(devices)} and subnet(s) {', '.join(subnets)}."
        )
        if primary_cb:
            summary_text += (
                f" Linked dispute {primary_cb['dispute_id']} "
                f"({primary_cb['reason_code']}, {primary_cb['amount_inr']} {primary_cb['currency']}) "
                f"targets {primary_cb['txn_id']} (card {primary_cb['card_token']}, "
                f"customer {primary_cb['cardholder_token']})."
            )

        title = f"Ring {ring_id}"
        if primary_cb:
            title += f" & Dispute {primary_cb['dispute_id']}"
        if devices or subnets:
            title += f" ({' / '.join(devices + subnets)})"

        cases.append(
            {
                "case_id": case_id,
                "title": title,
                "case_type": "mixed" if primary_cb else "fraud_ring",
                "ring_id": ring_id,
                "primary_txn_id": str(primary_txn["txn_id"]),
                "dispute_id": str(primary_cb["dispute_id"]) if primary_cb else "",
                "txns": ring_txns,
                "chargebacks": ring_cbs,
                "summary": summary_text,
                "origin": "ground_truth_seed",
            }
        )

        summary_docs.append(
            {
                "doc_id": f"DOC-SUM-{ring_slug}",
                "doc_type": "case_summary",
                "title": f"{case_id} Entity-Graph Ring Summary",
                "source_path": f"system/generated/{case_id}-summary",
                "extraction_method": "system",
                "text": summary_text,
                "merchant_id": str(primary_txn["merchant_id"]),
                "reason_code": str(primary_cb["reason_code"]) if primary_cb else "",
                "payment_method": str(primary_txn["payment_method"]),
                "doc_date": str(primary_cb["received_at"])[:10]
                if primary_cb
                else str(primary_txn["timestamp_utc"])[:10],
                "case_id": case_id,
                "untrusted_data": 0,
                "restricted": 0,
                "metadata": {"ring_id": ring_id},
            }
        )

    # Also create standalone chargeback cases for any unringed disputed transaction.
    for cb in chargebacks:
        tid = str(cb["txn_id"])
        if tid in txn_to_case:
            continue
        txn = txns_by_id.get(tid)
        if not txn:
            continue
        case_id = f"CASE-{cb['dispute_id']}"
        txn_to_case[tid] = case_id
        cases.append(
            {
                "case_id": case_id,
                "title": f"Dispute {cb['dispute_id']} ({cb['reason_code']})",
                "case_type": "chargeback",
                "ring_id": "",
                "primary_txn_id": tid,
                "dispute_id": str(cb["dispute_id"]),
                "txns": [txn],
                "chargebacks": [cb],
                "summary": (
                    f"Chargeback {cb['dispute_id']} ({cb['reason_code']}, "
                    f"{cb['amount_inr']} {cb['currency']}) on {tid}."
                ),
                "origin": "operational",
            }
        )

    return cases, txn_to_case, ring_to_case, summary_docs


def seed_from_masked_dir(
    db_path: Path | str,
    masked_dir: Path,
    *,
    reset: bool = False,
) -> StoreSeedSummary:
    """Populate aranpay.db strictly from data/masked/ and verify zero sensitive leaks."""
    if not masked_dir.is_dir():
        raise FileNotFoundError(f"Masked data directory not found: {masked_dir}")

    transactions = _load_transactions(masked_dir / "transactions.csv")
    device_logs = _load_jsonl(masked_dir / "device_ip_logs.jsonl")
    chargebacks = _load_chargebacks(masked_dir / "chargebacks.csv")
    security_events = _load_jsonl(masked_dir / "security_events.jsonl")
    raw_docs = _load_masked_documents_raw(masked_dir)

    txns_by_id = {str(t["txn_id"]): t for t in transactions}
    cases, txn_to_case, ring_to_case, summary_docs = _build_cases_and_summaries(
        transactions=transactions,
        chargebacks=chargebacks,
    )
    documents = _enrich_documents(
        raw_docs,
        txns_by_id=txns_by_id,
        chargebacks=chargebacks,
        txn_to_case=txn_to_case,
        ring_to_case=ring_to_case,
    ) + summary_docs

    # Mandatory zero-leakage gate before writing anything into aranpay.db.
    leak_payloads = [str(doc["text"]) for doc in documents] + [
        json.dumps(transactions),
        json.dumps(device_logs),
        json.dumps(chargebacks),
        json.dumps(security_events),
    ]
    assert_no_leaks(leak_payloads)

    conn = connect_db(db_path)
    try:
        init_operational_schema(conn)
        now = utc_now_iso()

        if reset:
            conn.execute("DELETE FROM case_lifecycle_events")
            conn.execute("DELETE FROM ring_registry")
            conn.execute("DELETE FROM transaction_score_history")
            conn.execute("DELETE FROM case_relationships")
            conn.execute("DELETE FROM case_entities")
            conn.execute("DELETE FROM case_transactions")
            conn.execute("DELETE FROM cases")
            conn.execute("DELETE FROM documents")
            conn.execute("DELETE FROM chargebacks")
            conn.execute("DELETE FROM device_logs")
            conn.execute("DELETE FROM transactions")
            conn.execute("DELETE FROM merchant_profiles")

        for txn in transactions:
            conn.execute(
                """
                INSERT INTO transactions (
                    txn_id, timestamp_utc, amount_inr, currency, payment_method,
                    card_token, bin, last4, payment_token, customer_id, customer_token,
                    merchant_id, device_id, ip_token, subnet_token, fraud_score,
                    reason_codes_json, gt_fraud, gt_ring_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(txn_id) DO UPDATE SET
                    timestamp_utc = excluded.timestamp_utc,
                    amount_inr = excluded.amount_inr,
                    currency = excluded.currency,
                    payment_method = excluded.payment_method,
                    card_token = excluded.card_token,
                    bin = excluded.bin,
                    last4 = excluded.last4,
                    payment_token = excluded.payment_token,
                    customer_id = excluded.customer_id,
                    customer_token = excluded.customer_token,
                    merchant_id = excluded.merchant_id,
                    device_id = excluded.device_id,
                    ip_token = excluded.ip_token,
                    subnet_token = excluded.subnet_token,
                    gt_fraud = excluded.gt_fraud,
                    gt_ring_id = excluded.gt_ring_id
                """,
                (
                    txn["txn_id"],
                    txn["timestamp_utc"],
                    txn["amount_inr"],
                    txn["currency"],
                    txn["payment_method"],
                    txn["card_token"],
                    txn["bin"],
                    txn["last4"],
                    txn["payment_token"],
                    txn["customer_id"],
                    txn["customer_token"],
                    txn["merchant_id"],
                    txn["device_id"],
                    txn["ip_token"],
                    txn["subnet_token"],
                    txn["fraud_score"],
                    json.dumps(txn["reason_codes"]),
                    txn["gt_fraud"],
                    txn["gt_ring_id"],
                ),
            )

        for log in device_logs:
            conn.execute(
                """
                INSERT OR IGNORE INTO device_logs (
                    ts, device_id, fingerprint, ip_token, subnet_token,
                    event, customer_id, txn_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log["ts"],
                    log["device_id"],
                    log.get("fingerprint", ""),
                    log["ip_token"],
                    log["subnet_token"],
                    log["event"],
                    log["customer_id"],
                    log.get("txn_id", ""),
                ),
            )

        for cb in chargebacks:
            conn.execute(
                """
                INSERT INTO chargebacks (
                    dispute_id, txn_id, network, card_token, bin, last4,
                    cardholder_token, reason_code, reason_desc, amount_inr,
                    currency, received_at, due_at, status, outcome, evidence_refs_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dispute_id) DO UPDATE SET
                    txn_id = excluded.txn_id,
                    network = excluded.network,
                    card_token = excluded.card_token,
                    bin = excluded.bin,
                    last4 = excluded.last4,
                    cardholder_token = excluded.cardholder_token,
                    reason_code = excluded.reason_code,
                    reason_desc = excluded.reason_desc,
                    amount_inr = excluded.amount_inr,
                    currency = excluded.currency,
                    received_at = excluded.received_at,
                    due_at = excluded.due_at,
                    evidence_refs_json = excluded.evidence_refs_json
                """,
                (
                    cb["dispute_id"],
                    cb["txn_id"],
                    cb["network"],
                    cb["card_token"],
                    cb["bin"],
                    cb["last4"],
                    cb["cardholder_token"],
                    cb["reason_code"],
                    cb["reason_desc"],
                    cb["amount_inr"],
                    cb["currency"],
                    cb["received_at"],
                    cb["due_at"],
                    cb["status"],
                    cb["outcome"],
                    json.dumps(cb["evidence_refs"]),
                ),
            )

        # Derive merchant profiles dynamically from loaded transactions & chargebacks.
        txns_by_merchant: dict[str, list[dict[str, object]]] = defaultdict(list)
        for txn in transactions:
            txns_by_merchant[str(txn["merchant_id"])].append(txn)
        disputed_txn_ids = {str(cb["txn_id"]) for cb in chargebacks}

        for merchant_id, m_txns in sorted(txns_by_merchant.items()):
            ring_ids = sorted({str(t["gt_ring_id"]) for t in m_txns if t["gt_ring_id"]})
            disputed_count = sum(1 for t in m_txns if str(t["txn_id"]) in disputed_txn_ids)
            cb_rate = round((disputed_count / len(m_txns)) * 100.0, 2) if m_txns else 0.0
            has_risk = bool(ring_ids or disputed_count)
            risk_tier = "high" if has_risk else "low"
            notes = (
                f"Linked to ring(s) {', '.join(ring_ids)}"
                if ring_ids
                else "No ring linkage detected."
            )
            conn.execute(
                """
                INSERT INTO merchant_profiles (
                    merchant_id, display_name, category, risk_tier,
                    chargeback_rate_pct, payout_hold_active, notes, updated_at
                ) VALUES (?, ?, 'Merchant', ?, ?, 0, ?, ?)
                ON CONFLICT(merchant_id) DO UPDATE SET
                    risk_tier = excluded.risk_tier,
                    chargeback_rate_pct = excluded.chargeback_rate_pct,
                    notes = excluded.notes
                """,
                (
                    merchant_id,
                    f"Merchant {merchant_id}",
                    risk_tier,
                    cb_rate,
                    notes,
                    now,
                ),
            )

        # Persist dynamically derived cases and normalized entity/relationship tables.
        for case_spec in cases:
            case_id = str(case_spec["case_id"])
            conn.execute(
                """
                INSERT INTO cases (
                    case_id, title, case_type, ring_id, primary_txn_id, dispute_id,
                    status, risk_score, summary, restricted, origin, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'open', NULL, ?, 0, ?, ?, ?)
                ON CONFLICT(case_id) DO UPDATE SET
                    title = excluded.title,
                    primary_txn_id = excluded.primary_txn_id,
                    dispute_id = excluded.dispute_id,
                    summary = excluded.summary,
                    origin = excluded.origin
                """,
                (
                    case_id,
                    case_spec["title"],
                    case_spec["case_type"],
                    case_spec["ring_id"],
                    case_spec["primary_txn_id"],
                    case_spec["dispute_id"],
                    case_spec["summary"],
                    case_spec.get("origin", "operational"),
                    now,
                    now,
                ),
            )

            disputed_for_case = {
                str(cb["txn_id"]) for cb in case_spec["chargebacks"]  # type: ignore[attr-defined]
            }
            for txn in case_spec["txns"]:  # type: ignore[attr-defined]
                txn_id = str(txn["txn_id"])
                role_in_case = "disputed_txn" if txn_id in disputed_for_case else "ring_member"
                conn.execute(
                    """
                    INSERT OR IGNORE INTO case_transactions (case_id, txn_id, role_in_case)
                    VALUES (?, ?, ?)
                    """,
                    (case_id, txn_id, role_in_case),
                )

                customer_id = str(txn["customer_id"])
                merchant_id = str(txn["merchant_id"])
                device_id = str(txn["device_id"])
                ip_token = str(txn["ip_token"])
                subnet_token = str(txn["subnet_token"])
                card_token = str(txn["card_token"])
                payment_token = str(txn["payment_token"])
                payment_method = str(txn["payment_method"])
                risk_flag = int(bool(txn["gt_fraud"]))

                entities: list[tuple[str, str, str, int]] = [
                    ("customer", customer_id, str(txn["customer_token"]), risk_flag),
                    ("merchant", merchant_id, merchant_id, risk_flag),
                    ("device", device_id, device_id, risk_flag),
                    ("ip", ip_token, ip_token, risk_flag),
                    ("subnet", subnet_token, subnet_token, risk_flag),
                ]
                if card_token:
                    entities.append(
                        ("card", card_token, f"BIN {txn['bin']}..{txn['last4']}", risk_flag)
                    )
                elif payment_token and payment_method in {"upi", "wallet"}:
                    entities.append((payment_method, payment_token, payment_token, risk_flag))

                for ent_type, ent_id, label, flag in entities:
                    if ent_id:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO case_entities (
                                case_id, entity_type, entity_id, label, risk_flag
                            ) VALUES (?, ?, ?, ?, ?)
                            """,
                            (case_id, ent_type, ent_id, label, flag),
                        )

                rels = [
                    ("customer", customer_id, "USED_DEVICE", "device", device_id, txn_id),
                    ("device", device_id, "CONNECTED_FROM", "ip", ip_token, txn_id),
                    ("ip", ip_token, "IN_SUBNET", "subnet", subnet_token, txn_id),
                    ("customer", customer_id, "PAID_MERCHANT", "merchant", merchant_id, txn_id),
                ]
                if card_token:
                    rels.append(("customer", customer_id, "USED_CARD", "card", card_token, txn_id))
                elif payment_token and payment_method in {"upi", "wallet"}:
                    rels.append(
                        (
                            "customer",
                            customer_id,
                            "USED_PAYMENT",
                            payment_method,
                            payment_token,
                            txn_id,
                        )
                    )

                for src_type, src_id, relation, dst_type, dst_id, ev in rels:
                    if src_id and dst_id:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO case_relationships (
                                case_id, src_type, src_id, relation, dst_type, dst_id,
                                weight, evidence
                            ) VALUES (?, ?, ?, ?, ?, ?, 1.0, ?)
                            """,
                            (case_id, src_type, src_id, relation, dst_type, dst_id, ev),
                        )

            for cb in case_spec["chargebacks"]:  # type: ignore[attr-defined]
                dispute_id = str(cb["dispute_id"])
                conn.execute(
                    """
                    INSERT OR IGNORE INTO case_entities (
                        case_id, entity_type, entity_id, label, risk_flag
                    ) VALUES (?, 'dispute', ?, ?, 1)
                    """,
                    (case_id, dispute_id, f"{cb['reason_code']} ({cb['amount_inr']} INR)"),
                )
                if cb["card_token"]:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO case_relationships (
                            case_id, src_type, src_id, relation, dst_type, dst_id,
                            weight, evidence
                        ) VALUES (?, 'dispute', ?, 'DISPUTES_CARD', 'card', ?, 1.0, ?)
                        """,
                        (case_id, dispute_id, cb["card_token"], cb["txn_id"]),
                    )

        for doc in documents:
            conn.execute(
                """
                INSERT INTO documents (
                    doc_id, doc_type, title, source_path, extraction_method, text,
                    merchant_id, reason_code, payment_method, doc_date, case_id,
                    untrusted_data, restricted, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(doc_id) DO UPDATE SET
                    doc_type = excluded.doc_type,
                    title = excluded.title,
                    source_path = excluded.source_path,
                    extraction_method = excluded.extraction_method,
                    text = excluded.text,
                    merchant_id = excluded.merchant_id,
                    reason_code = excluded.reason_code,
                    payment_method = excluded.payment_method,
                    doc_date = excluded.doc_date,
                    case_id = excluded.case_id,
                    untrusted_data = excluded.untrusted_data,
                    restricted = excluded.restricted,
                    metadata_json = excluded.metadata_json
                """,
                (
                    doc["doc_id"],
                    doc["doc_type"],
                    doc["title"],
                    doc["source_path"],
                    doc["extraction_method"],
                    doc["text"],
                    doc["merchant_id"],
                    doc["reason_code"],
                    doc["payment_method"],
                    doc["doc_date"],
                    doc["case_id"],
                    doc["untrusted_data"],
                    doc["restricted"],
                    json.dumps(doc["metadata"]),
                ),
            )

        for ev in security_events:
            conn.execute(
                """
                INSERT OR IGNORE INTO audit_logs (
                    event_id, ts_utc, actor_id, actor_role, event_type,
                    severity, source, target_id, detail, metadata_json
                ) VALUES (?, ?, 'ingestion_pipeline', 'system', ?, ?, ?, ?, ?, '{}')
                """,
                (
                    ev["event_id"],
                    ev["ts_utc"],
                    ev["event_type"],
                    ev["severity"],
                    ev["source"],
                    ev["source"],
                    ev["detail"],
                ),
            )

        conn.commit()

        doc_count = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        case_count = conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
        merchant_count = conn.execute("SELECT COUNT(*) FROM merchant_profiles").fetchone()[0]
        audit_count = conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]

        return StoreSeedSummary(
            db_path=Path(db_path),
            masked_dir=masked_dir,
            transactions=len(transactions),
            device_logs=len(device_logs),
            chargebacks=len(chargebacks),
            documents=int(doc_count),
            cases=int(case_count),
            merchant_profiles=int(merchant_count),
            audit_logs=int(audit_count),
        )
    finally:
        conn.close()


def main() -> None:
    settings = get_settings()
    masked_dir = settings.db_path.parent / "masked"
    summary = seed_from_masked_dir(settings.db_path, masked_dir)
    print(
        f"Seeded {summary.db_path}: {summary.transactions} transactions, "
        f"{summary.device_logs} device logs, {summary.chargebacks} chargebacks, "
        f"{summary.documents} documents, {summary.cases} cases, "
        f"{summary.merchant_profiles} merchants, {summary.audit_logs} audit logs."
    )


if __name__ == "__main__":
    main()
