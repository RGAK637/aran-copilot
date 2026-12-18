"""Server-authoritative HMAC token authentication, principal registry, and IDOR checks."""

import base64
import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.copilot.models import VerifiedCallerContext
from app.store.repository import KNOWN_ROLES, OperationalRepository

_BEARER_SCHEME = HTTPBearer(auto_error=False)


class PrincipalRecord(BaseModel):
    """Server-authoritative principal identity and current entitlement."""

    principal_id: str
    display_name: str
    role: str
    merchant_scope: str = ""
    active: bool = True


def default_demo_principals() -> dict[str, PrincipalRecord]:
    """Seeded operational personas for the Analyst Console and negative security tests."""
    records = [
        PrincipalRecord(
            principal_id="analyst-fraud-1",
            display_name="Maya (Fraud Analyst)",
            role="fraud_analyst",
        ),
        PrincipalRecord(
            principal_id="lead-fraud-1",
            display_name="Arjun (Fraud Lead)",
            role="fraud_lead",
        ),
        PrincipalRecord(
            principal_id="analyst-dispute-1",
            display_name="Priya (Dispute Analyst)",
            role="dispute_analyst",
        ),
        PrincipalRecord(
            principal_id="officer-compliance-1",
            display_name="Kavita (Compliance Officer)",
            role="compliance_officer",
        ),
        PrincipalRecord(
            principal_id="viewer-1",
            display_name="Audit Viewer (Read-Only)",
            role="readonly_viewer",
        ),
        PrincipalRecord(
            principal_id="merchant-20431",
            display_name="Merchant Portal (M-20431)",
            role="merchant_user",
            merchant_scope="M-20431",
        ),
    ]
    return {rec.principal_id: rec for rec in records}


class AuthService:
    """Issues and verifies HMAC-signed session tokens against a server principal registry."""

    def __init__(
        self,
        *,
        signing_secret: str,
        principals: dict[str, PrincipalRecord] | None = None,
    ) -> None:
        self._secret = signing_secret.encode("utf-8")
        self._principals: dict[str, PrincipalRecord] = (
            dict(principals) if principals is not None else default_demo_principals()
        )

    def list_principals(self) -> list[PrincipalRecord]:
        return [rec for rec in self._principals.values() if rec.active]

    def get_principal(self, principal_id: str) -> PrincipalRecord | None:
        return self._principals.get(principal_id.strip())

    def set_principal_role(self, principal_id: str, *, role: str, active: bool = True) -> PrincipalRecord:
        """Update a principal's authoritative role/status on the server (e.g., revocation)."""
        rec = self._principals.get(principal_id.strip())
        if rec is None:
            raise KeyError(f"Principal '{principal_id}' not found.")
        normalized_role = role.strip().lower()
        if normalized_role not in KNOWN_ROLES:
            raise ValueError(f"Unknown role '{role}'.")
        updated = rec.model_copy(update={"role": normalized_role, "active": active})
        self._principals[rec.principal_id] = updated
        return updated

    def _sign(self, payload_b64: str) -> str:
        return hmac.new(self._secret, payload_b64.encode("ascii"), hashlib.sha256).hexdigest()

    def issue_token(self, principal_id: str) -> tuple[str, PrincipalRecord]:
        rec = self.get_principal(principal_id)
        if rec is None or not rec.active:
            raise PermissionError(f"Principal '{principal_id}' is missing or inactive.")
        payload = {
            "sub": rec.principal_id,
            "iat": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "jti": uuid.uuid4().hex[:12],
        }
        raw_json = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        payload_b64 = base64.urlsafe_b64encode(raw_json).decode("ascii").rstrip("=")
        sig = self._sign(payload_b64)
        return f"{payload_b64}.{sig}", rec

    def verify_token(self, token: str) -> PrincipalRecord:
        cleaned = token.strip()
        if "." not in cleaned:
            raise PermissionError("Malformed bearer token.")
        payload_b64, sig = cleaned.rsplit(".", 1)
        expected_sig = self._sign(payload_b64)
        if not hmac.compare_digest(sig, expected_sig):
            raise PermissionError("Invalid token signature.")

        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        try:
            decoded = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        except Exception as exc:
            raise PermissionError("Invalid token payload.") from exc

        sub = str(decoded.get("sub", "")).strip()
        rec = self.get_principal(sub)
        if rec is None or not rec.active:
            raise PermissionError("Principal is inactive or revoked.")
        if rec.role.strip().lower() not in KNOWN_ROLES:
            raise PermissionError("Principal role is invalid.")
        return rec


def get_verified_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_BEARER_SCHEME)] = None,
) -> PrincipalRecord:
    """FastAPI dependency resolving server-authoritative identity from Bearer token."""
    auth_service: AuthService = request.app.state.auth_service
    repo: OperationalRepository = request.app.state.repo

    if credentials is None or credentials.scheme.lower() != "bearer":
        repo.append_audit_log(
            actor_id="anonymous",
            actor_role="anonymous",
            event_type="ACCESS_DENIED",
            severity="MEDIUM",
            source="api.auth",
            target_id=request.url.path,
            detail="Missing bearer token for protected endpoint.",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    try:
        return auth_service.verify_token(credentials.credentials)
    except PermissionError as exc:
        repo.append_audit_log(
            actor_id="unverified",
            actor_role="unknown",
            event_type="ACCESS_DENIED",
            severity="MEDIUM",
            source="api.auth",
            target_id=request.url.path,
            detail=f"Rejected bearer token: {exc}",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc


VerifiedPrincipalDep = Annotated[PrincipalRecord, Depends(get_verified_principal)]


def to_caller_context(principal: PrincipalRecord) -> VerifiedCallerContext:
    """Convert a verified PrincipalRecord to Copilot's server-authoritative caller context."""
    return VerifiedCallerContext(actor_id=principal.principal_id, actor_role=principal.role)


def enforce_merchant_scope(
    principal: PrincipalRecord,
    *,
    target_merchant_id: str,
    repo: OperationalRepository,
    source: str,
    target_id: str,
) -> None:
    """Prevent IDOR by blocking merchant_user access to another merchant's records."""
    if principal.role != "merchant_user":
        return
    if not principal.merchant_scope or target_merchant_id != principal.merchant_scope:
        repo.append_audit_log(
            actor_id=principal.principal_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            severity="HIGH",
            source=source,
            target_id=target_id or target_merchant_id,
            detail=(
                f"IDOR blocked: merchant_user '{principal.principal_id}' "
                f"(scope={principal.merchant_scope}) attempted access to '{target_merchant_id}'."
            ),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied for requested merchant resource.",
        )
