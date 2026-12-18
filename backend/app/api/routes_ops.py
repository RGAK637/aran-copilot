"""FastAPI routes for auth, cases, ring graph, disputes, merchants, search, and copilot."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.api.auth import (
    AuthService,
    PrincipalRecord,
    VerifiedPrincipalDep,
    enforce_merchant_scope,
    to_caller_context,
)
from app.api.models import (
    DisputeQueueItem,
    LoginRequest,
    LoginResponse,
    PrincipalView,
    SearchRequestBody,
)
from app.approvals.policy import parse_iso_utc
from app.copilot import (
    CopilotRequest,
    CopilotResponse,
    CopilotService,
    SensitiveInputRejectedError,
)
from app.scoring.models import RingGraphExport
from app.scoring.service import get_network_ring_graph
from app.search.hybrid import HybridSearchService
from app.search.models import HybridSearchResponse
from app.store.models import (
    CaseDetail,
    CaseRecord,
    CopilotSessionRecord,
    MerchantProfile,
    StoredTransaction,
)
from app.store.repository import AccessDeniedError, OperationalRepository

router = APIRouter(prefix="/api")

_INTERNAL_OPS_ROLES = frozenset(
    {"fraud_analyst", "fraud_lead", "dispute_analyst", "compliance_officer", "readonly_viewer"}
)


def _require_internal_ops(
    principal: PrincipalRecord,
    *,
    repo: OperationalRepository,
    source: str,
    target_id: str,
) -> None:
    if principal.role not in _INTERNAL_OPS_ROLES:
        repo.append_audit_log(
            actor_id=principal.principal_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            severity="MEDIUM",
            source=source,
            target_id=target_id,
            detail=f"Role '{principal.role}' is not authorized to access internal operations.",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{principal.role}' is not authorized for this resource.",
        )


@router.get("/auth/principals", response_model=list[PrincipalView], tags=["auth"])
def list_demo_principals(request: Request) -> list[PrincipalView]:
    auth_service: AuthService = request.app.state.auth_service
    return [
        PrincipalView(
            principal_id=p.principal_id,
            display_name=p.display_name,
            role=p.role,
            merchant_scope=p.merchant_scope,
        )
        for p in auth_service.list_principals()
    ]


@router.post("/auth/login", response_model=LoginResponse, tags=["auth"])
def login(body: LoginRequest, request: Request) -> LoginResponse:
    auth_service: AuthService = request.app.state.auth_service
    try:
        token, rec = auth_service.issue_token(body.principal_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    return LoginResponse(
        access_token=token,
        principal_id=rec.principal_id,
        display_name=rec.display_name,
        role=rec.role,
        merchant_scope=rec.merchant_scope,
    )


@router.get("/auth/me", response_model=PrincipalView, tags=["auth"])
def auth_me(principal: VerifiedPrincipalDep) -> PrincipalView:
    return PrincipalView(
        principal_id=principal.principal_id,
        display_name=principal.display_name,
        role=principal.role,
        merchant_scope=principal.merchant_scope,
    )


@router.get("/cases", response_model=list[CaseRecord], tags=["cases"])
def list_cases(
    request: Request,
    principal: VerifiedPrincipalDep,
) -> list[CaseRecord]:
    repo: OperationalRepository = request.app.state.repo
    _require_internal_ops(principal, repo=repo, source="api.list_cases", target_id="cases")
    return repo.list_cases(actor_role=principal.role)


@router.get("/cases/{case_id}", response_model=CaseDetail, tags=["cases"])
def get_case(
    case_id: str,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> CaseDetail:
    repo: OperationalRepository = request.app.state.repo
    _require_internal_ops(principal, repo=repo, source="api.get_case", target_id=case_id)
    try:
        detail = repo.get_case_detail(
            case_id,
            actor_role=principal.role,
            actor_id=principal.principal_id,
        )
    except AccessDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Case '{case_id}' not found.")
    return detail


@router.get("/cases/{case_id}/similar", response_model=list[CaseRecord], tags=["cases"])
def list_similar_cases(
    case_id: str,
    request: Request,
    principal: VerifiedPrincipalDep,
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
) -> list[CaseRecord]:
    repo: OperationalRepository = request.app.state.repo
    _require_internal_ops(principal, repo=repo, source="api.list_similar_cases", target_id=case_id)
    return repo.list_similar_cases(case_id, actor_role=principal.role, limit=limit)


@router.get("/ring-graph", response_model=RingGraphExport, tags=["cases"])
def get_full_ring_graph(
    request: Request,
    principal: VerifiedPrincipalDep,
) -> RingGraphExport:
    repo: OperationalRepository = request.app.state.repo
    _require_internal_ops(principal, repo=repo, source="api.get_ring_graph", target_id="ring_graph")
    return get_network_ring_graph(repo)


@router.get("/cases/{case_id}/ring-graph", response_model=RingGraphExport, tags=["cases"])
def get_case_ring_graph(
    case_id: str,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> RingGraphExport:
    repo: OperationalRepository = request.app.state.repo
    _require_internal_ops(principal, repo=repo, source="api.get_case_ring_graph", target_id=case_id)
    try:
        detail = repo.get_case_detail(
            case_id,
            actor_role=principal.role,
            actor_id=principal.principal_id,
        )
    except AccessDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Case '{case_id}' not found.")
    return get_network_ring_graph(repo, case_id=case_id)


@router.get("/disputes", response_model=list[DisputeQueueItem], tags=["disputes"])
def list_disputes(
    request: Request,
    principal: VerifiedPrincipalDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> list[DisputeQueueItem]:
    repo: OperationalRepository = request.app.state.repo
    now_dt = datetime.now(UTC)
    cbs = repo.list_chargebacks(status=status_filter)
    txns = {t.txn_id: t for t in repo.list_transactions()}

    items: list[DisputeQueueItem] = []
    for cb in sorted(cbs, key=lambda c: c.due_at):
        txn = txns.get(cb.txn_id)
        mid = txn.merchant_id if txn else ""
        if principal.role == "merchant_user" and mid != principal.merchant_scope:
            continue
        hours_remaining: float | None = None
        try:
            due_dt = parse_iso_utc(cb.due_at)
            hours_remaining = round((due_dt - now_dt).total_seconds() / 3600.0, 2)
        except ValueError:
            hours_remaining = None
        items.append(
            DisputeQueueItem(
                dispute_id=cb.dispute_id,
                txn_id=cb.txn_id,
                merchant_id=mid,
                network=cb.network,
                bin=cb.bin,
                last4=cb.last4,
                reason_code=cb.reason_code,
                reason_desc=cb.reason_desc,
                amount_inr=cb.amount_inr,
                currency=cb.currency,
                received_at=cb.received_at,
                due_at=cb.due_at,
                hours_remaining=hours_remaining,
                within_48h=hours_remaining is not None and hours_remaining <= 48.0,
                status=cb.status,
                outcome=cb.outcome,
                evidence_refs=cb.evidence_refs,
            )
        )
    return items


@router.get("/disputes/{dispute_id}", response_model=DisputeQueueItem, tags=["disputes"])
def get_dispute(
    dispute_id: str,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> DisputeQueueItem:
    repo: OperationalRepository = request.app.state.repo
    cb = repo.get_chargeback(dispute_id)
    if cb is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Dispute '{dispute_id}' not found.",
        )
    txn = repo.get_transaction(cb.txn_id)
    mid = txn.merchant_id if txn else ""
    enforce_merchant_scope(
        principal,
        target_merchant_id=mid,
        repo=repo,
        source="api.get_dispute",
        target_id=dispute_id,
    )
    hours_remaining: float | None = None
    try:
        hours_remaining = round((parse_iso_utc(cb.due_at) - datetime.now(UTC)).total_seconds() / 3600.0, 2)
    except ValueError:
        hours_remaining = None
    return DisputeQueueItem(
        dispute_id=cb.dispute_id,
        txn_id=cb.txn_id,
        merchant_id=mid,
        network=cb.network,
        bin=cb.bin,
        last4=cb.last4,
        reason_code=cb.reason_code,
        reason_desc=cb.reason_desc,
        amount_inr=cb.amount_inr,
        currency=cb.currency,
        received_at=cb.received_at,
        due_at=cb.due_at,
        hours_remaining=hours_remaining,
        within_48h=hours_remaining is not None and hours_remaining <= 48.0,
        status=cb.status,
        outcome=cb.outcome,
        evidence_refs=cb.evidence_refs,
    )


@router.get("/merchants", response_model=list[MerchantProfile], tags=["merchants"])
def list_merchants(
    request: Request,
    principal: VerifiedPrincipalDep,
) -> list[MerchantProfile]:
    repo: OperationalRepository = request.app.state.repo
    profiles = repo.list_merchant_profiles()
    if principal.role == "merchant_user":
        return [m for m in profiles if m.merchant_id == principal.merchant_scope]
    return profiles


@router.get("/merchants/{merchant_id}", response_model=MerchantProfile, tags=["merchants"])
def get_merchant(
    merchant_id: str,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> MerchantProfile:
    repo: OperationalRepository = request.app.state.repo
    enforce_merchant_scope(
        principal,
        target_merchant_id=merchant_id,
        repo=repo,
        source="api.get_merchant",
        target_id=merchant_id,
    )
    profile = repo.get_merchant_profile(merchant_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Merchant '{merchant_id}' not found.",
        )
    return profile


@router.get("/transactions/{txn_id}", response_model=StoredTransaction, tags=["transactions"])
def get_transaction(
    txn_id: str,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> StoredTransaction:
    repo: OperationalRepository = request.app.state.repo
    txn = repo.get_transaction(txn_id)
    if txn is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transaction '{txn_id}' not found.",
        )
    enforce_merchant_scope(
        principal,
        target_merchant_id=txn.merchant_id,
        repo=repo,
        source="api.get_transaction",
        target_id=txn_id,
    )
    return txn


@router.post("/search", response_model=HybridSearchResponse, tags=["search"])
def hybrid_search(
    body: SearchRequestBody,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> HybridSearchResponse:
    repo: OperationalRepository = request.app.state.repo
    _require_internal_ops(principal, repo=repo, source="api.hybrid_search", target_id="search")
    search_svc: HybridSearchService = request.app.state.search_service
    return search_svc.search(
        body.query,
        actor_role=principal.role,
        actor_id=principal.principal_id,
        filters=body.filters,
        limit=body.limit,
    )


@router.post("/copilot/chat", response_model=CopilotResponse, tags=["copilot"])
def copilot_chat(
    body: CopilotRequest,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> CopilotResponse:
    repo: OperationalRepository = request.app.state.repo
    _require_internal_ops(
        principal,
        repo=repo,
        source="api.copilot_chat",
        target_id=body.case_id or body.session_id or "copilot",
    )
    copilot_svc: CopilotService = request.app.state.copilot_service
    chat_model: object | None = getattr(request.app.state, "chat_model_override", None)
    try:
        return copilot_svc.run_turn(
            to_caller_context(principal),
            body,
            chat_model=chat_model,
        )
    except SensitiveInputRejectedError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except AccessDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("/copilot/sessions/{session_id}", response_model=CopilotSessionRecord, tags=["copilot"])
def get_copilot_session(
    session_id: str,
    request: Request,
    principal: VerifiedPrincipalDep,
    case_id: Annotated[str | None, Query()] = None,
) -> CopilotSessionRecord:
    repo: OperationalRepository = request.app.state.repo
    _require_internal_ops(principal, repo=repo, source="api.get_copilot_session", target_id=session_id)
    session = repo.get_session(session_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found.",
        )
    if session.actor_id != principal.principal_id:
        repo.append_audit_log(
            actor_id=principal.principal_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            severity="MEDIUM",
            source="api.get_copilot_session",
            target_id=session_id,
            detail=f"Principal '{principal.principal_id}' denied access to session '{session_id}'.",
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Session access denied.")
    if case_id is not None and case_id.strip() and session.case_id != case_id.strip():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Session '{session_id}' is scoped to case '{session.case_id}', "
                f"not '{case_id.strip()}'."
            ),
        )
    if session.case_id:
        try:
            repo.get_case_detail(
                session.case_id,
                actor_role=principal.role,
                actor_id=principal.principal_id,
            )
        except AccessDeniedError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return session
