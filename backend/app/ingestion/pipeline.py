"""End-to-end pipeline: extract data/raw -> mask via TokenVault -> write data/masked."""

import csv
import json
from dataclasses import dataclass
from pathlib import Path

from app.config import get_settings
from app.ingestion.extractors import load_raw_bundle
from app.security.leakage import assert_no_leaks, collect_known_sensitive_values
from app.security.masking import mask_raw_bundle
from app.security.models import MaskedIngestionBundle
from app.security.vault import TokenVault


@dataclass(frozen=True)
class PipelineSummary:
    transactions: int
    device_logs: int
    chargebacks: int
    documents: int
    security_events: int
    masked_dir: Path
    vault_db_path: Path


def _write_transactions_csv(path: Path, bundle: MaskedIngestionBundle) -> None:
    fieldnames = [
        "txn_id",
        "timestamp_utc",
        "amount_inr",
        "payment_method",
        "card_token",
        "bin",
        "last4",
        "payment_token",
        "customer_id",
        "customer_token",
        "merchant_id",
        "device_id",
        "ip_token",
        "subnet_token",
        "fraud_score",
        "reason_codes",
        "gt_fraud",
        "gt_ring_id",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for txn in bundle.transactions:
            writer.writerow(
                {
                    "txn_id": txn.txn_id,
                    "timestamp_utc": txn.timestamp_utc,
                    "amount_inr": int(txn.amount_inr)
                    if txn.amount_inr.is_integer()
                    else txn.amount_inr,
                    "payment_method": txn.payment_method,
                    "card_token": txn.card_token,
                    "bin": txn.bin,
                    "last4": txn.last4,
                    "payment_token": txn.payment_token,
                    "customer_id": txn.customer_id,
                    "customer_token": txn.customer_token,
                    "merchant_id": txn.merchant_id,
                    "device_id": txn.device_id,
                    "ip_token": txn.ip_token,
                    "subnet_token": txn.subnet_token,
                    "fraud_score": txn.fraud_score if txn.fraud_score is not None else "",
                    "reason_codes": "|".join(txn.reason_codes),
                    "gt_fraud": int(txn.gt_fraud),
                    "gt_ring_id": txn.gt_ring_id,
                }
            )


def _write_chargebacks_csv(path: Path, bundle: MaskedIngestionBundle) -> None:
    fieldnames = [
        "dispute_id",
        "txn_id",
        "network",
        "card_token",
        "bin",
        "last4",
        "cardholder_token",
        "reason_code",
        "reason_desc",
        "amount_inr",
        "received_at",
        "due_at",
        "status",
        "evidence_refs",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for cb in bundle.chargebacks:
            writer.writerow(
                {
                    "dispute_id": cb.dispute_id,
                    "txn_id": cb.txn_id,
                    "network": cb.network,
                    "card_token": cb.card_token,
                    "bin": cb.bin,
                    "last4": cb.last4,
                    "cardholder_token": cb.cardholder_token,
                    "reason_code": cb.reason_code,
                    "reason_desc": cb.reason_desc,
                    "amount_inr": int(cb.amount_inr)
                    if cb.amount_inr.is_integer()
                    else cb.amount_inr,
                    "received_at": cb.received_at,
                    "due_at": cb.due_at,
                    "status": cb.status,
                    "evidence_refs": "|".join(cb.evidence_refs),
                }
            )


def _write_jsonl(path: Path, items: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for item in items:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")


def run_masking_pipeline(
    raw_dir: Path,
    masked_dir: Path,
    vault_db_path: Path,
) -> PipelineSummary:
    """Run local extraction, masking/tokenisation, vault persistence, and leakage checks."""
    raw_bundle = load_raw_bundle(raw_dir)
    vault = TokenVault(vault_db_path)
    try:
        masked = mask_raw_bundle(raw_bundle, vault)
    finally:
        vault.close()

    masked_dir.mkdir(parents=True, exist_ok=True)
    (masked_dir / "evidence").mkdir(parents=True, exist_ok=True)
    (masked_dir / "complaints").mkdir(parents=True, exist_ok=True)
    (masked_dir / "policies").mkdir(parents=True, exist_ok=True)

    _write_transactions_csv(masked_dir / "transactions.csv", masked)
    _write_chargebacks_csv(masked_dir / "chargebacks.csv", masked)
    _write_jsonl(
        masked_dir / "device_ip_logs.jsonl",
        [log.model_dump() for log in masked.device_logs],
    )
    _write_jsonl(
        masked_dir / "security_events.jsonl",
        [ev.model_dump() for ev in masked.security_events],
    )

    written_files: list[Path] = [
        masked_dir / "transactions.csv",
        masked_dir / "chargebacks.csv",
        masked_dir / "device_ip_logs.jsonl",
        masked_dir / "security_events.jsonl",
    ]

    doc_records: list[dict[str, object]] = []
    for doc in masked.documents:
        if doc.doc_type == "evidence":
            rel_path = Path("evidence") / f"{doc.doc_id}.txt"
        elif doc.doc_type == "complaint":
            rel_path = Path("complaints") / f"{doc.doc_id}.eml"
        else:
            rel_path = Path("policies") / f"{doc.doc_id}.txt"
        out_path = masked_dir / rel_path
        out_path.write_text(doc.text + "\n", encoding="utf-8")
        written_files.append(out_path)

        record = doc.model_dump()
        record["source_path"] = str(rel_path).replace("\\", "/")
        doc_records.append(record)

    docs_manifest_path = masked_dir / "documents.jsonl"
    _write_jsonl(docs_manifest_path, doc_records)
    written_files.append(docs_manifest_path)

    # Mandatory zero-leakage gate on all written masked files.
    forbidden = collect_known_sensitive_values(raw_bundle) + [
        "Rohan Kapoor",
        "14 MG Road",
        "411001",
        "+91 98220 77310",
        "sk_live_" + "51HxQp7Zr3Kd9mVw2Lb8TyN4",
        "Varun Malhotra",
        "48 Park Street",
        "700016",
        "+91 98310 55442",
        "22 Indiranagar Rd",
        "560038",
        "72 Jubilee Hills",
        "500033",
        "sk_test_" + "99LmPq4Wx2Rt8Yz1Vb7Nc3",
    ]
    payloads = [path.read_text(encoding="utf-8") for path in written_files]
    assert_no_leaks(payloads, forbidden_values=forbidden)

    return PipelineSummary(
        transactions=len(masked.transactions),
        device_logs=len(masked.device_logs),
        chargebacks=len(masked.chargebacks),
        documents=len(masked.documents),
        security_events=len(masked.security_events),
        masked_dir=masked_dir,
        vault_db_path=vault_db_path,
    )


def main() -> None:
    settings = get_settings()
    data_dir = settings.db_path.parent
    summary = run_masking_pipeline(
        raw_dir=data_dir / "raw",
        masked_dir=data_dir / "masked",
        vault_db_path=settings.vault_db_path,
    )
    print(
        f"Masked {summary.transactions} transactions, {summary.device_logs} device logs, "
        f"{summary.chargebacks} chargebacks, {summary.documents} documents, "
        f"{summary.security_events} security events -> {summary.masked_dir} "
        f"(vault: {summary.vault_db_path})"
    )


if __name__ == "__main__":
    main()
