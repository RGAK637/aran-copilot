"""LangChain/LangGraph callback handler for deduplicated usage & leakage enforcement."""

import json
import threading
import time
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import BaseMessage
from langchain_core.outputs import LLMResult

from app.config import Settings, get_settings
from app.gateway.models import GatewayCallContext, TokenUsage
from app.gateway.pricing import calculate_cost_usd, get_model_pricing
from app.security.leakage import SensitiveDataLeakError, assert_no_leaks
from app.store.repository import OperationalRepository


class GatewayError(RuntimeError):
    """Base error for AI Gateway failures with a sanitized error category."""

    def __init__(self, message: str, *, reason_code: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


class GatewayUnavailableError(GatewayError):
    """Raised when the AI provider is unconfigured, disabled, or unreachable."""

    def __init__(self, message: str, *, reason_code: str = "ai_unavailable") -> None:
        super().__init__(message, reason_code=reason_code)


class GatewayBudgetExceededError(GatewayError):
    """Raised when daily, session, or unknown-model budget guardrails block a call."""

    def __init__(self, message: str, *, reason_code: str = "budget_exceeded") -> None:
        super().__init__(message, reason_code=reason_code)


def resolve_reservation_usd(
    model: str,
    *,
    settings: Settings,
    estimated_cost_usd: float | None = None,
) -> tuple[float, bool]:
    """Determine pre-flight budget reservation USD and whether model pricing is known."""
    pricing = get_model_pricing(model, settings=settings)
    budget_active = (settings.ai_daily_budget_usd > 0.0) or (
        settings.ai_session_budget_usd > 0.0
    )

    if pricing is None:
        if budget_active:
            if (
                settings.ai_block_unknown_pricing_under_budget
                or settings.ai_unknown_model_reserve_usd <= 0.0
            ):
                raise GatewayBudgetExceededError(
                    "Model pricing is unknown under an active AI budget cap.",
                    reason_code="unknown_model_pricing_blocked",
                )
            return float(settings.ai_unknown_model_reserve_usd), False
        return 0.0, False

    reserve = (
        float(estimated_cost_usd)
        if estimated_cost_usd is not None
        else float(settings.ai_estimated_call_reserve_usd)
    )
    return max(0.0, reserve), True


def extract_token_usage_from_llm_result(response: LLMResult) -> tuple[TokenUsage, str]:
    """Extract normalized TokenUsage and model name from a LangChain LLMResult."""
    llm_output = response.llm_output if isinstance(response.llm_output, dict) else {}
    model_name = str(llm_output.get("model_name") or llm_output.get("model") or "")
    token_usage = llm_output.get("token_usage") or llm_output.get("usage")

    if isinstance(token_usage, dict) and token_usage:
        prompt_details = token_usage.get("prompt_tokens_details") or {}
        input_tokens = int(
            token_usage.get("prompt_tokens") or token_usage.get("input_tokens") or 0
        )
        output_tokens = int(
            token_usage.get("completion_tokens") or token_usage.get("output_tokens") or 0
        )
        cached_tokens = int(
            (prompt_details.get("cached_tokens") if isinstance(prompt_details, dict) else 0)
            or token_usage.get("cached_tokens")
            or 0
        )
        total_tokens = int(token_usage.get("total_tokens") or (input_tokens + output_tokens))
        return (
            TokenUsage(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_tokens=cached_tokens,
                total_tokens=total_tokens,
            ),
            model_name,
        )

    input_sum = 0
    output_sum = 0
    cached_sum = 0
    total_sum = 0
    for gen_list in response.generations:
        for gen in gen_list:
            msg = getattr(gen, "message", None)
            if msg is None:
                continue
            resp_meta = getattr(msg, "response_metadata", None) or {}
            if not model_name and isinstance(resp_meta, dict):
                model_name = str(resp_meta.get("model_name") or resp_meta.get("model") or "")
            usage_meta = getattr(msg, "usage_metadata", None)
            if isinstance(usage_meta, dict):
                inp = int(usage_meta.get("input_tokens") or 0)
                out = int(usage_meta.get("output_tokens") or 0)
                tot = int(usage_meta.get("total_tokens") or (inp + out))
                details = usage_meta.get("input_token_details") or {}
                cached = int(details.get("cache_read") or 0) if isinstance(details, dict) else 0
                input_sum += inp
                output_sum += out
                cached_sum += cached
                total_sum += tot

    return (
        TokenUsage(
            input_tokens=input_sum,
            output_tokens=output_sum,
            cached_tokens=cached_sum,
            total_tokens=total_sum or (input_sum + output_sum),
        ),
        model_name,
    )


def extract_message_leak_payloads(msg: object) -> list[str]:
    """Extract all text, tool-call, and structured payloads from a message for leak checks."""
    texts: list[str] = []
    content = getattr(msg, "content", "")
    if isinstance(content, str) and content:
        texts.append(content)
    elif isinstance(content, list):
        for part in content:
            if isinstance(part, dict):
                if part.get("text"):
                    texts.append(str(part["text"]))
                else:
                    texts.append(json.dumps(part, sort_keys=True, default=str))
            elif isinstance(part, str) and part:
                texts.append(part)
    elif content:
        texts.append(str(content))

    tool_calls = getattr(msg, "tool_calls", None)
    if isinstance(tool_calls, list) and tool_calls:
        texts.append(json.dumps(tool_calls, sort_keys=True, default=str))

    invalid_tool_calls = getattr(msg, "invalid_tool_calls", None)
    if isinstance(invalid_tool_calls, list) and invalid_tool_calls:
        texts.append(json.dumps(invalid_tool_calls, sort_keys=True, default=str))

    additional = getattr(msg, "additional_kwargs", None)
    if isinstance(additional, dict):
        for key in ("tool_calls", "function_call", "parsed", "refusal"):
            val = additional.get(key)
            if val:
                texts.append(
                    val if isinstance(val, str) else json.dumps(val, sort_keys=True, default=str)
                )
    return texts


def _extract_response_texts(response: LLMResult) -> list[str]:
    texts: list[str] = []
    for gen_list in response.generations:
        for gen in gen_list:
            text = getattr(gen, "text", "")
            if text:
                texts.append(str(text))
            msg = getattr(gen, "message", None)
            if msg is not None:
                texts.extend(extract_message_leak_payloads(msg))
    return texts


def _extract_message_texts(messages: list[list[BaseMessage]]) -> list[str]:
    texts: list[str] = []
    for batch in messages:
        for msg in batch:
            texts.extend(extract_message_leak_payloads(msg))
    return texts


class GatewayUsageCallbackHandler(BaseCallbackHandler):
    """Enforces pre/post leakage checks, budget reservations, and invocation-deduped usage."""

    raise_error = True

    def __init__(
        self,
        *,
        repo: OperationalRepository | None = None,
        settings: Settings | None = None,
        context: GatewayCallContext | None = None,
        default_model: str = "",
        forbidden_values: tuple[str, ...] = (),
        auto_reserve: bool = True,
        invocation_id_override: str = "",
    ) -> None:
        super().__init__()
        self._repo = repo
        self._settings = settings or get_settings()
        self._context = context or GatewayCallContext()
        self._default_model = default_model or self._settings.openai_model
        self._forbidden_values = forbidden_values
        self._auto_reserve = auto_reserve
        self._invocation_id_override = invocation_id_override
        self._lock = threading.Lock()
        self._starts: dict[str, tuple[int, str, str, float, bool]] = {}
        self._finalized: set[str] = set()
        self.last_usage: TokenUsage | None = None
        self.last_model: str = ""

    def _resolve_invocation_id(self, run_id: UUID) -> str:
        if self._invocation_id_override:
            return self._invocation_id_override
        return f"lc:{run_id}"

    def _resolve_model(self, serialized: dict[str, Any], kwargs: dict[str, Any]) -> str:
        invocation_params = kwargs.get("invocation_params") or {}
        if isinstance(invocation_params, dict):
            model = invocation_params.get("model") or invocation_params.get("model_name")
            if model:
                return str(model)
        ser_kwargs = serialized.get("kwargs") if isinstance(serialized, dict) else None
        if isinstance(ser_kwargs, dict):
            model = ser_kwargs.get("model") or ser_kwargs.get("model_name")
            if model:
                return str(model)
        return self._default_model

    def _handle_start(
        self,
        texts: list[str],
        *,
        serialized: dict[str, Any],
        run_id: UUID,
        parent_run_id: UUID | None,
        kwargs: dict[str, Any],
    ) -> None:
        run_key = str(run_id)
        with self._lock:
            if run_key in self._starts:
                return

        model = self._resolve_model(serialized, kwargs)
        inv_id = self._resolve_invocation_id(run_id)
        run_id_str = self._context.run_id or str(parent_run_id or run_id)

        try:
            assert_no_leaks(texts, forbidden_values=self._forbidden_values)
        except SensitiveDataLeakError:
            if self._repo is not None:
                self._repo.record_or_finalize_ai_usage(
                    invocation_id=inv_id,
                    status="blocked",
                    request_type="chat",
                    model=model,
                    error_category="leakage_blocked",
                    run_id=run_id_str,
                    case_id=self._context.case_id,
                    session_id=self._context.session_id,
                    actor_id=self._context.actor_id,
                    actor_role=self._context.actor_role,
                )
            raise

        reserved_usd = 0.0
        pricing_known = get_model_pricing(model, settings=self._settings) is not None
        if self._repo is not None and self._auto_reserve:
            reserved_usd, pricing_known = resolve_reservation_usd(model, settings=self._settings)
            allowed, _rec, reason = self._repo.reserve_ai_budget(
                invocation_id=inv_id,
                request_type="chat",
                model=model,
                reserve_cost_usd=reserved_usd,
                daily_budget_usd=self._settings.ai_daily_budget_usd,
                session_budget_usd=self._settings.ai_session_budget_usd,
                pricing_known=pricing_known,
                run_id=run_id_str,
                case_id=self._context.case_id,
                session_id=self._context.session_id,
                actor_id=self._context.actor_id,
                actor_role=self._context.actor_role,
            )
            if not allowed:
                raise GatewayBudgetExceededError(
                    "AI budget cap reached; request blocked.",
                    reason_code=reason or "budget_exceeded",
                )

        with self._lock:
            self._starts[run_key] = (
                time.monotonic_ns(),
                model,
                inv_id,
                reserved_usd,
                pricing_known,
            )

    def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[BaseMessage]],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        **kwargs: Any,
    ) -> None:
        self._handle_start(
            _extract_message_texts(messages),
            serialized=serialized,
            run_id=run_id,
            parent_run_id=parent_run_id,
            kwargs=kwargs,
        )

    def on_llm_start(
        self,
        serialized: dict[str, Any],
        prompts: list[str],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        **kwargs: Any,
    ) -> None:
        self._handle_start(
            prompts,
            serialized=serialized,
            run_id=run_id,
            parent_run_id=parent_run_id,
            kwargs=kwargs,
        )

    def on_llm_end(
        self,
        response: LLMResult,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        **kwargs: Any,
    ) -> None:
        run_key = str(run_id)
        with self._lock:
            started = self._starts.pop(run_key, None)
            inv_id = started[2] if started else self._resolve_invocation_id(run_id)
            if inv_id in self._finalized:
                return
            self._finalized.add(inv_id)

        start_ns, started_model, _inv, reserved_usd, _pk = (
            started if started else (time.monotonic_ns(), self._default_model, inv_id, 0.0, True)
        )
        latency_ms = max(0, (time.monotonic_ns() - start_ns) // 1_000_000)

        usage, response_model = extract_token_usage_from_llm_result(response)
        effective_model = response_model or started_model or self._default_model
        with self._lock:
            self.last_usage = usage
            self.last_model = effective_model
        cost = calculate_cost_usd(effective_model, usage, settings=self._settings)
        effective_cost = (
            cost.total_cost_usd
            if cost.pricing_known
            else max(cost.total_cost_usd, reserved_usd)
        )

        try:
            assert_no_leaks(
                _extract_response_texts(response),
                forbidden_values=self._forbidden_values,
            )
        except SensitiveDataLeakError:
            if self._repo is not None:
                self._repo.record_or_finalize_ai_usage(
                    invocation_id=inv_id,
                    status="blocked",
                    request_type="chat",
                    model=effective_model,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cached_tokens=usage.cached_tokens,
                    total_tokens=usage.total_tokens,
                    cost_usd=effective_cost,
                    pricing_known=cost.pricing_known,
                    latency_ms=latency_ms,
                    error_category="post_llm_leakage_blocked",
                    run_id=self._context.run_id or str(parent_run_id or run_id),
                    case_id=self._context.case_id,
                    session_id=self._context.session_id,
                    actor_id=self._context.actor_id,
                    actor_role=self._context.actor_role,
                )
            raise

        if self._repo is not None:
            self._repo.record_or_finalize_ai_usage(
                invocation_id=inv_id,
                status="ok",
                request_type="chat",
                model=effective_model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cached_tokens=usage.cached_tokens,
                total_tokens=usage.total_tokens,
                cost_usd=effective_cost,
                pricing_known=cost.pricing_known,
                latency_ms=latency_ms,
                run_id=self._context.run_id or str(parent_run_id or run_id),
                case_id=self._context.case_id,
                session_id=self._context.session_id,
                actor_id=self._context.actor_id,
                actor_role=self._context.actor_role,
            )

    def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        **kwargs: Any,
    ) -> None:
        run_key = str(run_id)
        with self._lock:
            started = self._starts.pop(run_key, None)
            inv_id = started[2] if started else self._resolve_invocation_id(run_id)
            if inv_id in self._finalized:
                return
            self._finalized.add(inv_id)

        start_ns, started_model, _inv, _reserved, _pk = (
            started if started else (time.monotonic_ns(), self._default_model, inv_id, 0.0, True)
        )
        latency_ms = max(0, (time.monotonic_ns() - start_ns) // 1_000_000)

        if self._repo is not None:
            reason_code = getattr(error, "reason_code", None)
            error_cat = (
                str(reason_code)
                if isinstance(reason_code, str) and reason_code
                else "chat_provider_error"
            )
            self._repo.record_or_finalize_ai_usage(
                invocation_id=inv_id,
                status="error",
                request_type="chat",
                model=started_model,
                latency_ms=latency_ms,
                error_category=error_cat,
                run_id=self._context.run_id or str(parent_run_id or run_id),
                case_id=self._context.case_id,
                session_id=self._context.session_id,
                actor_id=self._context.actor_id,
                actor_role=self._context.actor_role,
            )
