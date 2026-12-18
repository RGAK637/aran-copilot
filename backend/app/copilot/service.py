"""Case-scoped CopilotService enforcing RBAC, session isolation, privacy gates, and fallback."""

import uuid
from collections.abc import Iterable

from app.approvals.service import ApprovalService
from app.copilot.agents import CopilotRuntime
from app.copilot.fallback import run_degraded_fallback
from app.copilot.graph import build_copilot_graph
from app.copilot.models import (
    CaseDisputeSyncEvent,
    Citation,
    CopilotRequest,
    CopilotResponse,
    CopilotState,
    DisputeFindings,
    FraudAssessment,
    MerchantRiskFindings,
    ProposedActionSummary,
    RingFindings,
    VerifiedCallerContext,
)
from app.copilot.privacy import (
    SensitiveInputRejectedError,
    has_explicit_action_intent,
    sanitize_chat_history,
    sanitize_ingress_text,
)
from app.copilot.tools import CopilotToolSuite
from app.gateway.callbacks import GatewayBudgetExceededError, GatewayUnavailableError
from app.gateway.client import AIGateway
from app.search.hybrid import HybridSearchService
from app.security.leakage import assert_no_leaks
from app.security.vault import TokenVault
from app.store.models import CopilotSessionRecord
from app.store.repository import (
    KNOWN_ROLES,
    AccessDeniedError,
    OperationalRepository,
    can_access_restricted,
    utc_now_iso,
)


class CopilotService:
    """Orchestrates LangGraph + GPT-6 Luna copilot runs behind security and approval boundaries."""

    def __init__(
        self,
        *,
        repo: OperationalRepository,
        gateway: AIGateway,
        search_service: HybridSearchService,
        approval_service: ApprovalService | None = None,
        vault: TokenVault | None = None,
        forbidden_values: Iterable[str] = (),
        max_steps: int = 8,
    ) -> None:
        self._repo = repo
        self._gateway = gateway
        self._search_service = search_service
        self._approval_service = approval_service or ApprovalService(repo, vault=vault)
        self._vault = vault
        self._forbidden_values = tuple(forbidden_values)
        self._max_steps = max_steps

    def _deny(self, *, caller: VerifiedCallerContext, target_id: str, detail: str) -> AccessDeniedError:
        self._repo.append_audit_log(
            actor_id=caller.actor_id or "unknown",
            actor_role=caller.actor_role or "unknown",
            event_type="ACCESS_DENIED",
            severity="MEDIUM",
            source="copilot.service",
            target_id=target_id,
            detail=detail,
        )
        return AccessDeniedError(detail)

    def run_turn(
        self,
        caller: VerifiedCallerContext,
        req: CopilotRequest,
        *,
        chat_model: object | None = None,
        now_iso: str | None = None,
    ) -> CopilotResponse:
        """Execute a single case-scoped copilot turn for a server-verified caller."""
        actor_id = caller.actor_id.strip()
        actor_role = caller.actor_role.strip().lower()
        verified_caller = VerifiedCallerContext(actor_id=actor_id, actor_role=actor_role)

        if not actor_id:
            raise self._deny(
                caller=verified_caller,
                target_id=req.case_id or "copilot",
                detail="Verified caller actor_id must not be empty.",
            )
        if actor_role not in KNOWN_ROLES:
            raise self._deny(
                caller=verified_caller,
                target_id=req.case_id or "copilot",
                detail=f"Role '{actor_role}' is not authorized to access AranPay Copilot.",
            )

        case_id = req.case_id.strip()
        dispute_id = req.dispute_id.strip()
        merchant_id = req.merchant_id.strip()
        session_id = req.session_id.strip() or f"SESS-{uuid.uuid4().hex[:12].upper()}"
        run_id = f"RUN-{uuid.uuid4().hex[:12].upper()}"

        # 1. Verify session binding & case access on every turn (handles role revocation).
        existing_session = self._repo.get_session(session_id)
        if existing_session is not None:
            if existing_session.actor_id != actor_id:
                raise self._deny(
                    caller=verified_caller,
                    target_id=session_id,
                    detail=f"Session '{session_id}' belongs to another actor.",
                )
            if existing_session.case_id and case_id and existing_session.case_id != case_id:
                raise self._deny(
                    caller=verified_caller,
                    target_id=session_id,
                    detail=(
                        f"Session '{session_id}' is scoped to case '{existing_session.case_id}', "
                        f"not '{case_id}'."
                    ),
                )
            if not case_id and existing_session.case_id:
                case_id = existing_session.case_id

        case_detail = None
        if case_id:
            case_detail = self._repo.get_case_detail(
                case_id,
                actor_role=actor_role,
                actor_id=actor_id,
            )

        # 2. Ingress sanitization before persisting session or building LLM state.
        try:
            sanitized_query, redacted_types = sanitize_ingress_text(
                req.user_query,
                vault=self._vault,
                forbidden_values=self._forbidden_values,
            )
        except SensitiveInputRejectedError:
            self._repo.append_audit_log(
                actor_id=actor_id,
                actor_role=actor_role,
                event_type="INPUT_LEAK_BLOCKED",
                severity="HIGH",
                source="copilot.ingress",
                target_id=case_id or session_id,
                detail="Blocked copilot query containing clear sensitive payment, secret, or personal data.",
            )
            raise

        if redacted_types:
            self._repo.append_audit_log(
                actor_id=actor_id,
                actor_role=actor_role,
                event_type="INPUT_PII_MASKED",
                severity="INFO",
                source="copilot.ingress",
                target_id=case_id or session_id,
                detail=f"Masked vaulted clear field(s) ({', '.join(redacted_types)}) at copilot ingress.",
            )

        # Drop cached history if caller's role was downgraded and no longer clears restricted docs.
        history_messages: list[dict[str, str]] = []
        if existing_session is not None:
            role_downgraded = (
                existing_session.actor_role != actor_role
                and not can_access_restricted(actor_role)
            )
            if not role_downgraded:
                history_messages = sanitize_chat_history(
                    existing_session.messages,
                    vault=self._vault,
                    forbidden_values=self._forbidden_values,
                )

        # 3. Suppress tracing for the entire graph run if restricted context may be accessed.
        sensitive_run = bool(
            (case_detail is not None and case_detail.case.restricted)
            or can_access_restricted(actor_role)
        )

        tools = CopilotToolSuite(
            repo=self._repo,
            search_service=self._search_service,
            approval_service=self._approval_service,
            caller=verified_caller,
            default_case_id=case_id,
            default_dispute_id=dispute_id,
            default_merchant_id=merchant_id,
            explicit_action_intent=has_explicit_action_intent(sanitized_query),
            session_id=session_id,
            run_id=run_id,
            forbidden_values=self._forbidden_values,
            now_iso=now_iso,
        )
        runtime = CopilotRuntime(
            gateway=self._gateway,
            repo=self._repo,
            tools=tools,
            caller=verified_caller,
            chat_model=chat_model,
            forbidden_values=self._forbidden_values,
        )
        compiled_graph = build_copilot_graph(runtime)

        initial_state: CopilotState = {
            "run_id": run_id,
            "session_id": session_id,
            "case_id": case_id,
            "dispute_id": dispute_id,
            "merchant_id": merchant_id,
            "actor_id": actor_id,
            "actor_role": actor_role,
            "sensitive_context": sensitive_run,
            "user_query": sanitized_query,
            "chat_history": history_messages,
            "visited_agents": [],
            "step_count": 0,
            "max_steps": self._max_steps,
            "retrieved_sources": {},
            "proposed_actions": [],
            "missing_evidence": [],
            "warnings": [],
            "refused": False,
            "abstained": False,
            "degraded_mode": False,
        }

        try:
            with self._gateway.tracing_guard(sensitive=sensitive_run):
                final_state: CopilotState = compiled_graph.invoke(initial_state)  # type: ignore[assignment]
            response = self._state_to_response(
                final_state,
                session_id=session_id,
                run_id=run_id,
                case_id=case_id,
            )
        except (GatewayUnavailableError, GatewayBudgetExceededError) as exc:
            self._repo.append_audit_log(
                actor_id=actor_id,
                actor_role=actor_role,
                event_type="COPILOT_DEGRADED_FALLBACK",
                severity="LOW",
                source="copilot.service",
                target_id=case_id or session_id,
                detail=f"Copilot fell back to deterministic mode ({exc.reason_code}).",
            )
            response = run_degraded_fallback(
                tools=tools,
                session_id=session_id,
                run_id=run_id,
                case_id=case_id,
                dispute_id=dispute_id,
                merchant_id=merchant_id,
                user_query=sanitized_query,
                reason_code=exc.reason_code,
                forbidden_values=self._forbidden_values,
            )

        assert_no_leaks([response.answer], forbidden_values=self._forbidden_values)
        self._persist_session(
            existing_session=existing_session,
            session_id=session_id,
            case_id=case_id,
            caller=verified_caller,
            sanitized_query=sanitized_query,
            response_answer=response.answer,
            now_iso=now_iso,
        )
        return response

    def _state_to_response(
        self,
        state: CopilotState,
        *,
        session_id: str,
        run_id: str,
        case_id: str,
    ) -> CopilotResponse:
        fa = state.get("fraud_assessment")
        rf = state.get("ring_findings")
        sync_ev = state.get("dispute_sync_event")
        df = state.get("dispute_findings")
        mf = state.get("merchant_risk_findings")

        return CopilotResponse(
            session_id=session_id,
            run_id=run_id,
            case_id=case_id,
            answer=str(state.get("final_response", "")),
            abstained=bool(state.get("abstained", False)),
            refused=bool(state.get("refused", False)),
            degraded_mode=bool(state.get("degraded_mode", False)),
            citations=[Citation(**c) for c in (state.get("citations") or [])],  # type: ignore[arg-type]
            missing_evidence=list(state.get("missing_evidence") or []),
            proposed_actions=[
                ProposedActionSummary(**p)  # type: ignore[arg-type]
                for p in (state.get("proposed_actions") or [])
            ],
            fraud_assessment=FraudAssessment(**fa) if isinstance(fa, dict) else None,
            ring_findings=RingFindings(**rf) if isinstance(rf, dict) else None,
            dispute_sync_event=CaseDisputeSyncEvent(**sync_ev) if isinstance(sync_ev, dict) else None,
            dispute_findings=DisputeFindings(**df) if isinstance(df, dict) else None,
            merchant_risk_findings=MerchantRiskFindings(**mf) if isinstance(mf, dict) else None,
            agents_executed=list(state.get("visited_agents") or []),
            warnings=list(state.get("warnings") or []),
        )

    def _persist_session(
        self,
        *,
        existing_session: CopilotSessionRecord | None,
        session_id: str,
        case_id: str,
        caller: VerifiedCallerContext,
        sanitized_query: str,
        response_answer: str,
        now_iso: str | None,
    ) -> None:
        now = now_iso or utc_now_iso()
        messages: list[dict[str, object]] = (
            list(existing_session.messages) if existing_session is not None else []
        )
        messages.append({"role": "user", "content": sanitized_query, "ts_utc": now})
        messages.append({"role": "assistant", "content": response_answer, "ts_utc": now})
        # Bound persisted conversation window to last 20 messages.
        messages = messages[-20:]
        record = CopilotSessionRecord(
            session_id=session_id,
            case_id=case_id,
            actor_id=caller.actor_id,
            actor_role=caller.actor_role,
            messages=messages,
            created_at=existing_session.created_at if existing_session is not None else now,
            updated_at=now,
        )
        self._repo.upsert_session(record)
