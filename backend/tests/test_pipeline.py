"""End-to-end tests for the raw -> masked + vault.db export pipeline."""

from pathlib import Path

import pytest

from app.ingestion.extractors import TesseractNotInstalledError, configure_tesseract
from app.ingestion.pipeline import run_masking_pipeline
from app.security.vault import TokenVault

RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "raw"

_EV_0412_SAMPLE_OCR = (
    "FASTLINK LOGISTICS - DELIVERY PROOF\n"
    "Courier: FastLink Logistics   AWB: DL-55018822\n"
    "Created: 2026-11-11 10:15   Status: DELIVERED 2026-11-12 13:48\n"
    "Delivered to: Rohan Kapoor, 14 MG Road, Pune 411001, +91 98220 77310\n"
    "Signature captured: IMG-0412-SIG"
)


def test_run_masking_pipeline_writes_masked_files_and_vault(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    try:
        configure_tesseract()
    except TesseractNotInstalledError:
        monkeypatch.setattr("app.ingestion.extractors.configure_tesseract", lambda: "tesseract")
        monkeypatch.setattr(
            "app.ingestion.extractors.pytesseract.image_to_string",
            lambda _img: _EV_0412_SAMPLE_OCR,
        )

    masked_dir = tmp_path / "masked"
    vault_db = tmp_path / "vault.db"

    summary = run_masking_pipeline(
        raw_dir=RAW_DIR,
        masked_dir=masked_dir,
        vault_db_path=vault_db,
    )

    assert summary.transactions == 18
    assert summary.device_logs == 24
    assert summary.chargebacks == 4
    assert summary.documents == 15
    assert summary.security_events >= 4

    assert (masked_dir / "transactions.csv").is_file()
    assert (masked_dir / "chargebacks.csv").is_file()
    assert (masked_dir / "device_ip_logs.jsonl").is_file()
    assert (masked_dir / "security_events.jsonl").is_file()
    assert (masked_dir / "documents.jsonl").is_file()
    assert (masked_dir / "evidence" / "EV-0412.txt").is_file()
    assert (masked_dir / "evidence" / "EV-0413.txt").is_file()
    assert (masked_dir / "evidence" / "EV-0414.txt").is_file()
    assert (masked_dir / "evidence" / "EV-0502.txt").is_file()
    assert (masked_dir / "complaints" / "complaint_CB-77812.eml").is_file()
    assert (masked_dir / "complaints" / "complaint_CB-88104.eml").is_file()
    assert (masked_dir / "policies" / "POL-07.txt").is_file()
    assert (masked_dir / "policies" / "POL-12.txt").is_file()
    assert vault_db.is_file()

    # Verify vault resolves consistent tokens for entitled roles only.
    vault = TokenVault(vault_db)
    try:
        rohan_tok = vault.tokenise_person("Rohan Kapoor")
        assert vault.unmask(rohan_tok, role="fraud_lead") == "rohan kapoor"
        ev412_text = (masked_dir / "evidence" / "EV-0412.txt").read_text(encoding="utf-8")
        ev413_text = (masked_dir / "evidence" / "EV-0413.txt").read_text(encoding="utf-8")
        assert rohan_tok in ev412_text
        assert rohan_tok in ev413_text
    finally:
        vault.close()
