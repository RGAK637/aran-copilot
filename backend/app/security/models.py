"""Masked operational models and security event records.

Instances of these models contain only tokenised/pseudonymised identifiers
and are safe for persistence in aranpay.db, hybrid search, and LLM tools.
"""

from typing import Literal

from pydantic import BaseModel, Field


class MaskedTransaction(BaseModel):
    txn_id: str
    timestamp_utc: str
    amount_inr: float
    payment_method: Literal["card", "upi", "wallet", "netbanking"]
    card_token: str = ""
    bin: str = ""
    last4: str = ""
    payment_token: str = ""
    customer_id: str
    customer_token: str
    merchant_id: str
    device_id: str = ""
    ip_token: str = ""
    subnet_token: str = ""
    fraud_score: float | None = None
    reason_codes: list[str] = Field(default_factory=list)
    gt_fraud: bool = True
    gt_ring_id: str = ""


class MaskedDeviceLog(BaseModel):
    ts: str
    device_id: str
    fingerprint: str = ""
    ip_token: str
    subnet_token: str
    event: str
    customer_id: str
    txn_id: str = ""


class MaskedChargeback(BaseModel):
    dispute_id: str
    txn_id: str
    network: str
    card_token: str = ""
    bin: str = ""
    last4: str = ""
    cardholder_token: str = ""
    reason_code: str
    reason_desc: str
    amount_inr: float
    received_at: str
    due_at: str
    status: str
    evidence_refs: list[str] = Field(default_factory=list)


class MaskedDocument(BaseModel):
    doc_id: str
    doc_type: Literal["evidence", "complaint", "policy"]
    source_path: str
    extraction_method: Literal["pdf_text", "ocr", "eml", "text"]
    text: str
    metadata: dict[str, str] = Field(default_factory=dict)
    untrusted_data: bool = True
    secrets_redacted_count: int = 0


class SecurityEvent(BaseModel):
    event_id: str
    ts_utc: str
    event_type: Literal[
        "SECRET_DETECTED",
        "ACCESS_DENIED",
        "UNMASK_APPROVED",
        "UNMASK_DENIED",
        "LEAKAGE_BLOCKED",
        "PROMPT_INJECTION_FLAGGED",
    ]
    severity: Literal["HIGH", "MEDIUM", "LOW"]
    source: str
    detail: str


class MaskedIngestionBundle(BaseModel):
    transactions: list[MaskedTransaction] = Field(default_factory=list)
    device_logs: list[MaskedDeviceLog] = Field(default_factory=list)
    chargebacks: list[MaskedChargeback] = Field(default_factory=list)
    documents: list[MaskedDocument] = Field(default_factory=list)
    security_events: list[SecurityEvent] = Field(default_factory=list)
