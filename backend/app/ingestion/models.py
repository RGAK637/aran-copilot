"""Transient pre-masking Pydantic models for raw ingested sources.

IMPORTANT: Instances of these models hold clear-text sensitive data and must
never be logged, persisted outside the isolated vault, embedded, or passed
to any LLM.
"""

from typing import Literal

from pydantic import BaseModel, Field


class RawTransaction(BaseModel):
    txn_id: str
    timestamp_utc: str
    amount_inr: float
    payment_method: Literal["card", "upi", "wallet", "netbanking"]
    pan: str = ""
    cvv: str = ""
    expiry: str = ""
    upi_id: str = ""
    wallet_id: str = ""
    customer_id: str
    customer_name: str = ""
    customer_phone: str = ""
    customer_email: str = ""
    merchant_id: str
    device_id: str = ""
    ip_address: str = ""
    fraud_score: float | None = None
    gt_ring_id: str = ""


class RawDeviceLog(BaseModel):
    ts: str
    device_id: str
    fingerprint: str = ""
    ip_address: str
    event: str
    customer_id: str
    txn_id: str = ""


class RawChargeback(BaseModel):
    dispute_id: str
    txn_id: str
    network: str
    pan: str = ""
    cardholder_name: str = ""
    reason_code: str
    reason_desc: str
    amount_inr: float
    received_at: str
    due_at: str
    status: str
    evidence_refs: list[str] = Field(default_factory=list)


class RawDocument(BaseModel):
    doc_id: str
    doc_type: Literal["evidence", "complaint", "policy"]
    source_path: str
    extraction_method: Literal["pdf_text", "ocr", "eml", "text"]
    text: str
    metadata: dict[str, str] = Field(default_factory=dict)
    untrusted_data: bool = True


class RawIngestionBundle(BaseModel):
    transactions: list[RawTransaction] = Field(default_factory=list)
    device_logs: list[RawDeviceLog] = Field(default_factory=list)
    chargebacks: list[RawChargeback] = Field(default_factory=list)
    documents: list[RawDocument] = Field(default_factory=list)
