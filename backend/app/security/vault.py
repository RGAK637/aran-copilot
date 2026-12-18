"""Isolated SQLite Token Vault for deterministic tokenisation and audited unmasking.

This module sits on the sensitive side of Trust Boundary 1. Neither LangGraph
tools, hybrid search indexes, nor application logs may read from the Token Vault
directly; only entitled human roles in the UI may request an audited unmask.
"""

import hashlib
import hmac
import ipaddress
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

ENTITLED_UNMASK_ROLES = frozenset({"fraud_lead", "compliance_officer"})
VAULTABLE_TYPES = frozenset(
    {"PAN", "PERSON", "EMAIL", "PHONE", "ADDRESS", "IP", "SUBNET", "UPI", "WALLET", "DEVICE_FP"}
)
FORBIDDEN_TYPES = frozenset({"CVV", "EXPIRY", "SECRET"})

_PREFIX_BY_TYPE = {
    "PAN": ("TKN", 4),
    "PERSON": ("PS", 4),
    "EMAIL": ("EM", 4),
    "PHONE": ("PH", 4),
    "ADDRESS": ("ADDR", 4),
    "IP": ("IP", 6),
    "SUBNET": ("SN", 4),
    "UPI": ("UPI", 4),
    "WALLET": ("WLT", 4),
    "DEVICE_FP": ("FP", 4),
}


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def normalize_pan(pan: str) -> str:
    return re.sub(r"[\s-]+", "", pan.strip())


def normalize_phone(phone: str) -> str:
    cleaned = re.sub(r"[\s()-]+", "", phone.strip())
    return cleaned


class TokenVault:
    """Deterministic tokeniser backed by an isolated SQLite vault database."""

    def __init__(self, db_path: Path | str, hmac_key: str = "aranpay-dev-vault-key") -> None:
        self._hmac_key = hmac_key.encode("utf-8")
        if str(db_path) != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS token_vault (
                token TEXT PRIMARY KEY,
                token_type TEXT NOT NULL,
                clear_value TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_vault_type_clear "
            "ON token_vault(token_type, clear_value)"
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def _derive_token(self, token_type: str, normalized_value: str) -> str:
        prefix, hex_len = _PREFIX_BY_TYPE[token_type]
        digest = hmac.new(
            self._hmac_key,
            f"{token_type}:{normalized_value}".encode(),
            hashlib.sha256,
        ).hexdigest()[:hex_len].upper()
        return f"{prefix}-{digest}"

    def get_or_create_token(
        self,
        token_type: str,
        clear_value: str,
        normalized_value: str | None = None,
    ) -> str:
        """Persist and return a deterministic token for an allowed sensitive class."""
        if token_type in FORBIDDEN_TYPES or token_type not in VAULTABLE_TYPES:
            raise ValueError(f"Token type '{token_type}' is not allowed in TokenVault.")

        raw_trimmed = clear_value.strip()
        if not raw_trimmed:
            return ""

        norm = (normalized_value if normalized_value is not None else raw_trimmed).strip()
        row = self._conn.execute(
            "SELECT token FROM token_vault WHERE token_type = ? AND clear_value = ?",
            (token_type, norm),
        ).fetchone()
        if row:
            return str(row["token"])

        token = self._derive_token(token_type, norm)
        # Handle hypothetical truncated-hash collision safely.
        existing = self._conn.execute(
            "SELECT clear_value FROM token_vault WHERE token = ?",
            (token,),
        ).fetchone()
        if existing and existing["clear_value"] != norm:
            suffix = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:4].upper()
            token = f"{token}{suffix}"

        self._conn.execute(
            """
            INSERT INTO token_vault (token, token_type, clear_value, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (token, token_type, norm, _utc_now_iso()),
        )
        self._conn.commit()
        return token

    def tokenise_pan(self, pan: str) -> tuple[str, str, str]:
        """Return (card_token, bin, last4) for a PAN, storing only PAN->token in vault."""
        digits = normalize_pan(pan)
        if not digits:
            return "", "", ""
        if len(digits) < 10 or not digits.isdigit():
            raise ValueError("Invalid PAN format for tokenisation.")
        token = self.get_or_create_token("PAN", digits, normalized_value=digits)
        return token, digits[:6], digits[-4:]

    def tokenise_ip(self, ip_str: str) -> tuple[str, str]:
        """Return (ip_token, subnet_token) preserving /24 subnet linkability."""
        cleaned = ip_str.strip()
        if not cleaned:
            return "", ""
        addr = ipaddress.ip_address(cleaned)
        prefix_len = 24 if addr.version == 4 else 64
        subnet = str(ipaddress.ip_network(f"{addr}/{prefix_len}", strict=False))
        ip_token = self.get_or_create_token("IP", str(addr), normalized_value=str(addr))
        subnet_token = self.get_or_create_token("SUBNET", subnet, normalized_value=subnet)
        return ip_token, subnet_token

    def tokenise_person(self, name: str) -> str:
        cleaned = " ".join(name.strip().split())
        if not cleaned:
            return ""
        return self.get_or_create_token("PERSON", cleaned, normalized_value=cleaned.lower())

    def tokenise_phone(self, phone: str) -> str:
        norm = normalize_phone(phone)
        if not norm:
            return ""
        return self.get_or_create_token("PHONE", norm, normalized_value=norm)

    def tokenise_email(self, email_addr: str, person_token: str | None = None) -> str:
        cleaned = email_addr.strip().lower()
        if not cleaned:
            return ""
        if person_token:
            return f"{person_token}@pseudonym.invalid"
        token = self.get_or_create_token("EMAIL", cleaned, normalized_value=cleaned)
        return f"{token}@pseudonym.invalid"

    def tokenise_address(self, address: str) -> str:
        cleaned = " ".join(address.strip().split())
        if not cleaned:
            return ""
        return self.get_or_create_token("ADDRESS", cleaned, normalized_value=cleaned.lower())

    def tokenise_upi(self, upi_id: str) -> str:
        cleaned = upi_id.strip().lower()
        if not cleaned:
            return ""
        return self.get_or_create_token("UPI", cleaned, normalized_value=cleaned)

    def tokenise_wallet(self, wallet_id: str) -> str:
        cleaned = wallet_id.strip()
        if not cleaned:
            return ""
        return self.get_or_create_token("WALLET", cleaned, normalized_value=cleaned.upper())

    def mask_fingerprint(self, fingerprint: str) -> str:
        cleaned = fingerprint.strip()
        if not cleaned:
            return ""
        self.get_or_create_token("DEVICE_FP", cleaned, normalized_value=cleaned)
        prefix = cleaned.split("-")[0] if "-" in cleaned else "fp"
        short_hash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:4]
        return f"{prefix}-{short_hash}-masked"

    def redact_known_values(self, text: str) -> tuple[str, list[str]]:
        """Replace vaulted PERSON/ADDRESS clear values in ingress text without exposing clear data.

        Returns (redacted_text, sorted_matched_token_types). Never returns clear values.
        """
        if not text:
            return text, []
        rows = self._conn.execute(
            """
            SELECT token, token_type, clear_value
            FROM token_vault
            WHERE token_type IN ('PERSON', 'ADDRESS')
            ORDER BY LENGTH(clear_value) DESC
            """
        ).fetchall()
        redacted = text
        matched_types: set[str] = set()
        for row in rows:
            clear_val = str(row["clear_value"] or "").strip()
            if len(clear_val) < 4:
                continue
            pattern = re.compile(rf"(?<!\w){re.escape(clear_val)}(?!\w)", re.IGNORECASE)
            if pattern.search(redacted):
                redacted = pattern.sub(str(row["token"]), redacted)
                matched_types.add(str(row["token_type"]))
        return redacted, sorted(matched_types)

    def unmask(self, token: str, role: str) -> str:
        """Return clear value only when role is explicitly entitled to unmask."""
        if role not in ENTITLED_UNMASK_ROLES:
            raise PermissionError(f"Role '{role}' is not entitled to unmask tokens.")
        row = self._conn.execute(
            "SELECT clear_value FROM token_vault WHERE token = ?",
            (token.strip(),),
        ).fetchone()
        if not row:
            raise KeyError(f"Token '{token}' not found in vault.")
        return str(row["clear_value"])
