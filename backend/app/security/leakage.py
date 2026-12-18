"""Sink leakage validator for prompts, queries, embeddings, masked files, and logs."""

import ipaddress
import re
from collections.abc import Iterable

from app.ingestion.models import RawIngestionBundle

_PAN_PATTERN = re.compile(r"\b(?:\d{4}[\s-]?){3}\d{4}\b")
_CVV_LABEL_PATTERN = re.compile(r"\bcvv\s*[:=#-]?\s*\d{3,4}\b", re.IGNORECASE)
_CVV_FIELD_PATTERN = re.compile(
    r"""["'](?:cvv|cvc)["']\s*:\s*["']?\d{3,4}\b""",
    re.IGNORECASE,
)
_SECRET_LEAK_PATTERNS = (
    re.compile(r"\bsk_live_[A-Za-z0-9]{10,}\b"),
    re.compile(r"\bsk_test_[A-Za-z0-9]{10,}\b"),
    re.compile(r"\bsk-proj-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\blsv2_pt_[A-Za-z0-9_]{16,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{16,}\b", re.IGNORECASE),
)
_EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_UPI_ID_PATTERN = re.compile(r"\b[A-Za-z0-9._-]{2,}@[A-Za-z][A-Za-z0-9]{1,20}(?![A-Za-z0-9.-])")
_PHONE_PATTERNS = (
    re.compile(r"\+\d{1,3}[\s.-]?(?:\(?\d{2,5}\)?[\s.-]?){2,4}\d{2,6}\b"),
    re.compile(r"\b[6-9]\d{4}[\s-]?\d{5}\b"),
    re.compile(r"\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b"),
)
_IPV4_PATTERN = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV6_CANDIDATE_PATTERN = re.compile(r"(?<![A-Za-z0-9:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![A-Za-z0-9:])")
_SAFE_MASKED_MERCHANT_EMAIL_RE = re.compile(r"^support@merchant-[a-z0-9-]+\.example$")


class SensitiveDataLeakError(AssertionError):
    """Raised when clear sensitive data is detected at a protected sink."""


def _is_masked_email(email_addr: str) -> bool:
    lowered = email_addr.lower()
    return lowered.endswith("@pseudonym.invalid") or bool(
        _SAFE_MASKED_MERCHANT_EMAIL_RE.match(lowered)
    )


def collect_known_sensitive_values(bundle: RawIngestionBundle) -> list[str]:
    """Collect all seeded clear sensitive values from a raw bundle for leakage testing."""
    values: set[str] = set()

    for txn in bundle.transactions:
        for item in (
            txn.pan,
            txn.pan.replace(" ", ""),
            txn.cvv,
            txn.upi_id,
            txn.wallet_id,
            txn.customer_name,
            txn.customer_phone,
            txn.customer_email,
            txn.ip_address,
        ):
            if item and item.strip():
                values.add(item.strip())

    for log in bundle.device_logs:
        for item in (log.fingerprint, log.ip_address):
            if item and item.strip():
                values.add(item.strip())

    for cb in bundle.chargebacks:
        for item in (cb.pan, cb.pan.replace(" ", ""), cb.cardholder_name):
            if item and item.strip():
                values.add(item.strip())

    return sorted(values)


def find_leaks(
    payloads: Iterable[str],
    forbidden_values: Iterable[str] = (),
) -> list[str]:
    """Return descriptions of any sensitive values or patterns found in sink payloads."""
    findings: list[str] = []
    forbidden = [val for val in forbidden_values if val and len(val) >= 3]

    for idx, text in enumerate(payloads):
        lowered = text.lower()
        for val in forbidden:
            normalized = val.strip()
            if normalized.isdigit() and len(normalized) <= 4:
                continue
            if normalized.lower() in lowered:
                findings.append(f"payload[{idx}] matched seeded sensitive value")

        if _PAN_PATTERN.search(text):
            findings.append(f"payload[{idx}] matched raw PAN pattern")

        if _CVV_LABEL_PATTERN.search(text) or _CVV_FIELD_PATTERN.search(text):
            findings.append(f"payload[{idx}] matched raw CVV pattern")

        for pat in _SECRET_LEAK_PATTERNS:
            if pat.search(text):
                findings.append(f"payload[{idx}] matched secret pattern {pat.pattern}")

        for match in _EMAIL_PATTERN.finditer(text):
            if not _is_masked_email(match.group(0)):
                findings.append(f"payload[{idx}] matched raw email pattern")
                break

        for match in _UPI_ID_PATTERN.finditer(text):
            handle = match.group(0).lower()
            if not handle.endswith("@pseudonym") and not handle.endswith("@example"):
                findings.append(f"payload[{idx}] matched raw UPI ID pattern")
                break

        for pat in _PHONE_PATTERNS:
            if pat.search(text):
                findings.append(f"payload[{idx}] matched raw phone pattern")
                break

        for match in _IPV4_PATTERN.finditer(text):
            try:
                ipaddress.IPv4Address(match.group(0))
            except ValueError:
                continue
            findings.append(f"payload[{idx}] matched raw IPv4 pattern")
            break

        for match in _IPV6_CANDIDATE_PATTERN.finditer(text):
            candidate = match.group(0)
            if "::" not in candidate and candidate.count(":") < 3:
                continue
            try:
                ipaddress.IPv6Address(candidate)
            except ValueError:
                continue
            findings.append(f"payload[{idx}] matched raw IPv6 pattern")
            break

    return findings


def assert_no_leaks(
    payloads: Iterable[str],
    forbidden_values: Iterable[str] = (),
) -> None:
    """Assert zero clear sensitive values appear in the given sink payloads."""
    findings = find_leaks(payloads, forbidden_values=forbidden_values)
    if findings:
        raise SensitiveDataLeakError("; ".join(findings))
