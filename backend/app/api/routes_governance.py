"""FastAPI routes for privileged approvals, audited unmasking, audit logs, and gateway usage."""

from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, Request, status

from app.api.auth import VerifiedPrincipalDep
from app.api.models import (
    ApiCommentRequest,
    ApiProposeApprovalRequest,
    ApiRejectRequest,
    ApiReverseRequest,
    ApiUnmaskRequest,
    ApiVerifyRequest,
)
from app.api.routes_ops import _require_internal_ops
from app.approvals import (
    ApprovalConflictError,
    ApprovalNotFoundError,
    ApprovalPermissionError,
    ApprovalPolicyError,
    ApprovalService,
    ApproveActionRequest,
    CreateApprovalRequest,
    ExecuteApprovalRequest,
    FraudSignoffRequest,
    RejectApprovalRequest,
    ReverseActionRequest,
    UnmaskTokenRequest,
    UnmaskTokenResponse,
    VerifyActionRequest,
)
from app.gateway import AIGateway
from app.store.models import AiUsageRecord, AiUsageSummary, ApprovalRecord, AuditLogRecord
from app.store.repository import AccessDeniedError, OperationalRepository, can_access_restricted

router = APIRouter(prefix="/api")


def _translate_approval_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ApprovalPermissionError | AccessDeniedError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, ApprovalNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ApprovalConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ApprovalPolicyError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.get("/approvals", response_model=list[ApprovalRecord], tags=["approvals"])
def list_approvals(
    request: Request,
    principal: VerifiedPrincipalDep,
    case_id: Annotated[str | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> list[ApprovalRecord]:
    repo: OperationalRepository = request.app.state.repo
    _require_internal_ops(principal, repo=repo, source="api.list_approvals", target_id=case_id or "approvals")
    svc: ApprovalService = request.app.state.approval_service
    records = svc.list_approvals(case_id=case_id, status=status_filter)
    if not can_access_restricted(principal.role):
        visible_case_ids = {c.case_id for c in repo.list_cases(actor_role=principal.role)}
        records = [r for r in records if not r.case_id or r.case_id in visible_case_ids]
    return records


@router.post("/approvals", response_model=ApprovalRecord, tags=["approvals"])
def propose_approval(
    body: ApiProposeApprovalRequest,
    request: Request,
    principal: VerifiedPrincipalDep,
    idempotency_key_hdr: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ApprovalRecord:
    if (
        idempotency_key_hdr
        and body.idempotency_key
        and idempotency_key_hdr.strip() != body.idempotency_key.strip()
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Conflicting Idempotency-Key header and body idempotency_key.",
        )
    effective_key = (
        idempotency_key_hdr.strip()
        if idempotency_key_hdr and idempotency_key_hdr.strip()
        else body.idempotency_key
    )
    svc: ApprovalService = request.app.state.approval_service
    req = CreateApprovalRequest(
        action_type=body.action_type,
        actor_id=principal.principal_id,
        actor_role=principal.role,
        case_id=body.case_id,
        dispute_id=body.dispute_id,
        merchant_id=body.merchant_id,
        target=body.target,
        amount=body.amount,
        amount_inr=body.amount_inr,
        currency=body.currency,
        reason=body.reason,
        expected_impact=body.expected_impact,
        rollback_plan=body.rollback_plan,
        cited_evidence_ids=body.cited_evidence_ids,
        evidence_verification=body.evidence_verification,
        payload=body.payload,
        idempotency_key=effective_key,
    )
    try:
        return svc.request_action(req)
    except Exception as exc:
        raise _translate_approval_error(exc) from exc


@router.post("/approvals/{approval_id}/fraud-signoff", response_model=ApprovalRecord, tags=["approvals"])
def grant_fraud_signoff(
    approval_id: str,
    body: ApiCommentRequest,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> ApprovalRecord:
    svc: ApprovalService = request.app.state.approval_service
    try:
        return svc.grant_fraud_signoff(
            approval_id,
            FraudSignoffRequest(
                actor_id=principal.principal_id,
                actor_role=principal.role,
                comment=body.comment,
            ),
        )
    except Exception as exc:
        raise _translate_approval_error(exc) from exc


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalRecord, tags=["approvals"])
def approve_action(
    approval_id: str,
    body: ApiCommentRequest,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> ApprovalRecord:
    svc: ApprovalService = request.app.state.approval_service
    try:
        return svc.approve_action(
            approval_id,
            ApproveActionRequest(
                actor_id=principal.principal_id,
                actor_role=principal.role,
                comment=body.comment,
            ),
        )
    except Exception as exc:
        raise _translate_approval_error(exc) from exc


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalRecord, tags=["approvals"])
def reject_action(
    approval_id: str,
    body: ApiRejectRequest,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> ApprovalRecord:
    svc: ApprovalService = request.app.state.approval_service
    try:
        return svc.reject_action(
            approval_id,
            RejectApprovalRequest(
                actor_id=principal.principal_id,
                actor_role=principal.role,
                rejection_reason=body.rejection_reason,
            ),
        )
    except Exception as exc:
        raise _translate_approval_error(exc) from exc


@router.post("/approvals/{approval_id}/execute", response_model=ApprovalRecord, tags=["approvals"])
def execute_approval(
    approval_id: str,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> ApprovalRecord:
    svc: ApprovalService = request.app.state.approval_service
    try:
        return svc.execute_approval(
            approval_id,
            ExecuteApprovalRequest(
                actor_id=principal.principal_id,
                actor_role=principal.role,
            ),
        )
    except Exception as exc:
        raise _translate_approval_error(exc) from exc


@router.post("/approvals/{approval_id}/verify", response_model=ApprovalRecord, tags=["approvals"])
def verify_approval(
    approval_id: str,
    body: ApiVerifyRequest,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> ApprovalRecord:
    svc: ApprovalService = request.app.state.approval_service
    try:
        return svc.verify_execution(
            approval_id,
            VerifyActionRequest(
                actor_id=principal.principal_id,
                actor_role=principal.role,
                notes=body.notes,
            ),
        )
    except Exception as exc:
        raise _translate_approval_error(exc) from exc


@router.post("/approvals/{approval_id}/reverse", response_model=ApprovalRecord, tags=["approvals"])
def reverse_approval(
    approval_id: str,
    body: ApiReverseRequest,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> ApprovalRecord:
    svc: ApprovalService = request.app.state.approval_service
    try:
        return svc.reverse_action(
            approval_id,
            ReverseActionRequest(
                actor_id=principal.principal_id,
                actor_role=principal.role,
                reversal_reason=body.reversal_reason,
            ),
        )
    except Exception as exc:
        raise _translate_approval_error(exc) from exc


@router.post("/unmask", response_model=UnmaskTokenResponse, tags=["security"])
def unmask_token(
    body: ApiUnmaskRequest,
    request: Request,
    principal: VerifiedPrincipalDep,
) -> UnmaskTokenResponse:
    svc: ApprovalService = request.app.state.approval_service
    try:
        return svc.unmask_token(
            UnmaskTokenRequest(
                token=body.token,
                actor_id=principal.principal_id,
                actor_role=principal.role,
                reason=body.reason,
                case_id=body.case_id,
                dispute_id=body.dispute_id,
            )
        )
    except Exception as exc:
        raise _translate_approval_error(exc) from exc


@router.get("/audit-logs", response_model=list[AuditLogRecord], tags=["security"])
def list_audit_logs(
    request: Request,
    principal: VerifiedPrincipalDep,
    event_type: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditLogRecord]:
    repo: OperationalRepository = request.app.state.repo
    _require_internal_ops(principal, repo=repo, source="api.list_audit_logs", target_id="audit_logs")
    return repo.list_audit_logs(event_type=event_type, limit=limit)


@router.get("/gateway/usage", response_model=AiUsageSummary, tags=["gateway"])
def get_gateway_usage_summary(
    request: Request,
    principal: VerifiedPrincipalDep,
    case_id: Annotated[str | None, Query()] = None,
    session_id: Annotated[str | None, Query()] = None,
) -> AiUsageSummary:
    gateway: AIGateway = request.app.state.gateway
    try:
        return gateway.get_usage_summary(
            actor_role=principal.role,
            actor_id=principal.principal_id,
            case_id=case_id,
            session_id=session_id,
        )
    except AccessDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("/gateway/usage/logs", response_model=list[AiUsageRecord], tags=["gateway"])
def list_gateway_usage_logs(
    request: Request,
    principal: VerifiedPrincipalDep,
    case_id: Annotated[str | None, Query()] = None,
    session_id: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AiUsageRecord]:
    gateway: AIGateway = request.app.state.gateway
    try:
        return gateway.list_usage_logs(
            actor_role=principal.role,
            actor_id=principal.principal_id,
            case_id=case_id,
            session_id=session_id,
            limit=limit,
        )
    except AccessDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
