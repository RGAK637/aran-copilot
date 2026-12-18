"""Centralized AI Gateway client for OpenAI embeddings, LangChain chat, budgets, and privacy."""

import json
import time
import uuid
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from typing import TypeVar

from langchain_core.messages import BaseMessage
from langchain_core.tracers.context import tracing_v2_callback_var, tracing_v2_enabled
from langsmith import Client as LangSmithClient
from langsmith import tracing_context
from pydantic import BaseModel

from app.config import Settings, get_settings
from app.gateway.callbacks import (
    GatewayBudgetExceededError,
    GatewayUnavailableError,
    GatewayUsageCallbackHandler,
    extract_message_leak_payloads,
    resolve_reservation_usd,
)
from app.gateway.models import (
    CostBreakdown,
    GatewayCallContext,
    GatewayChatResult,
    GatewayConfigView,
    GatewayEmbeddingResult,
    GatewayToolCall,
    TokenUsage,
)
from app.gateway.pricing import calculate_cost_usd, load_pricing_catalog
from app.security.leakage import SensitiveDataLeakError, assert_no_leaks
from app.store.models import AiUsageRecord, AiUsageSummary
from app.store.repository import OperationalRepository

_TModel = TypeVar("_TModel", bound=BaseModel)


def _stringify_message_content(raw_content: object) -> str:
    if isinstance(raw_content, str):
        return raw_content
    if isinstance(raw_content, list):
        parts: list[str] = []
        for item in raw_content:
            if isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
            elif isinstance(item, str):
                parts.append(item)
            else:
                parts.append(json.dumps(item, sort_keys=True, default=str))
        return "\n".join(parts)
    if raw_content is None:
        return ""
    return str(raw_content)


def _coerce_tool_args(raw_args: object) -> dict[str, object]:
    if isinstance(raw_args, dict):
        return dict(raw_args)
    if isinstance(raw_args, str) and raw_args.strip():
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                return parsed
            return {"raw_args": parsed}
        except json.JSONDecodeError:
            return {"raw_args": raw_args}
    return {}


def _extract_tool_calls(ai_message: object | None) -> list[GatewayToolCall]:
    if ai_message is None:
        return []
    calls: list[GatewayToolCall] = []
    raw_tool_calls = getattr(ai_message, "tool_calls", None)
    if isinstance(raw_tool_calls, list) and raw_tool_calls:
        for item in raw_tool_calls:
            if isinstance(item, dict):
                name = str(item.get("name") or "")
                call_id = str(item.get("id") or "")
                args = _coerce_tool_args(item.get("args"))
            else:
                name = str(getattr(item, "name", "") or "")
                call_id = str(getattr(item, "id", "") or "")
                args = _coerce_tool_args(getattr(item, "args", None))
            if name:
                calls.append(GatewayToolCall(id=call_id, name=name, args=args))
        return calls

    additional = getattr(ai_message, "additional_kwargs", None)
    if isinstance(additional, dict):
        legacy_calls = additional.get("tool_calls")
        if isinstance(legacy_calls, list):
            for item in legacy_calls:
                if not isinstance(item, dict):
                    continue
                fn = item.get("function") if isinstance(item.get("function"), dict) else {}
                name = str(fn.get("name") or item.get("name") or "")
                call_id = str(item.get("id") or "")
                args = _coerce_tool_args(fn.get("arguments") or item.get("args"))
                if name:
                    calls.append(GatewayToolCall(id=call_id, name=name, args=args))
    return calls


def _coerce_structured_dict(value: object) -> dict[str, object] | None:
    if value is None:
        return None
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return dict(value)
    return {"value": value}


def _normalize_chat_output(
    raw_result: object,
) -> tuple[
    object | None,
    str,
    list[GatewayToolCall],
    dict[str, object] | None,
    object | None,
    list[str],
]:
    """Normalize AIMessage, include_raw dict, BaseModel, or dict into GatewayChatResult parts."""
    ai_message: object | None = None
    structured_output: dict[str, object] | None = None
    parsing_error: object | None = None

    if isinstance(raw_result, dict) and ("raw" in raw_result or "parsed" in raw_result):
        ai_message = raw_result.get("raw")
        structured_output = _coerce_structured_dict(raw_result.get("parsed"))
        parsing_error = raw_result.get("parsing_error")
        content = _stringify_message_content(getattr(ai_message, "content", ""))
        if not content and structured_output is not None:
            content = json.dumps(structured_output, sort_keys=True, default=str)
        tool_calls = _extract_tool_calls(ai_message)
    elif isinstance(raw_result, BaseMessage) or (
        not isinstance(raw_result, dict) and hasattr(raw_result, "content")
    ):
        ai_message = raw_result
        content = _stringify_message_content(getattr(raw_result, "content", ""))
        tool_calls = _extract_tool_calls(raw_result)
    elif isinstance(raw_result, BaseModel):
        structured_output = raw_result.model_dump(mode="json")
        content = json.dumps(structured_output, sort_keys=True, default=str)
        tool_calls = []
    elif isinstance(raw_result, dict):
        structured_output = dict(raw_result)
        content = json.dumps(structured_output, sort_keys=True, default=str)
        tool_calls = []
    elif isinstance(raw_result, str):
        content = raw_result
        tool_calls = []
    else:
        content = str(raw_result)
        tool_calls = []

    leak_payloads: list[str] = []
    if ai_message is not None:
        leak_payloads.extend(extract_message_leak_payloads(ai_message))
    if content:
        leak_payloads.append(content)
    if tool_calls:
        leak_payloads.append(
            json.dumps([tc.model_dump(mode="json") for tc in tool_calls], sort_keys=True)
        )
    if structured_output is not None:
        leak_payloads.append(json.dumps(structured_output, sort_keys=True, default=str))

    return ai_message, content, tool_calls, structured_output, parsing_error, leak_payloads


class AIGateway:
    """Single choke point for AI settings, leak checks, tracing control, budgets, and cost."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        repo: OperationalRepository | None = None,
        forbidden_values: Iterable[str] = (),
        openai_client: object | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._repo = repo
        self._forbidden_values = tuple(forbidden_values)
        self._openai_client = openai_client
        self._langsmith_client: LangSmithClient | None = None

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def repo(self) -> OperationalRepository | None:
        return self._repo

    def get_public_config(self) -> GatewayConfigView:
        """Return non-secret runtime settings and supported priced models."""
        catalog = load_pricing_catalog(self._settings)
        return GatewayConfigView(
            llm_model=self._settings.openai_model,
            embedding_model=self._settings.openai_embedding_model,
            embedding_dimensions=self._settings.openai_embedding_dimensions,
            openai_configured=self._settings.openai_configured,
            langsmith_configured=self._settings.langsmith_configured,
            base_url_configured=bool(self._settings.openai_base_url.strip()),
            timeout_seconds=self._settings.openai_timeout_seconds,
            max_retries=self._settings.openai_max_retries,
            daily_budget_usd=self._settings.ai_daily_budget_usd,
            session_budget_usd=self._settings.ai_session_budget_usd,
            block_unknown_pricing_under_budget=self._settings.ai_block_unknown_pricing_under_budget,
            known_priced_models=sorted(catalog.keys()),
        )

    def _get_langsmith_client(self) -> LangSmithClient:
        if self._langsmith_client is None:
            self._langsmith_client = LangSmithClient(
                api_key=self._settings.langsmith_api_key.get_secret_value().strip(),
                api_url=self._settings.langsmith_endpoint.strip() or None,
            )
        return self._langsmith_client

    @contextmanager
    def tracing_guard(self, *, sensitive: bool = False) -> Iterator[None]:
        """Suppress LangSmith tracing for sensitive/restricted calls or when unconfigured."""
        trace_active = (not sensitive) and self._settings.langsmith_configured
        if trace_active:
            ls_client = self._get_langsmith_client()
            with (
                tracing_context(
                    enabled=True,
                    project_name=self._settings.langsmith_project,
                    client=ls_client,
                ),
                tracing_v2_enabled(
                    project_name=self._settings.langsmith_project,
                    client=ls_client,
                ),
            ):
                yield
            return

        token = tracing_v2_callback_var.set(None)
        try:
            with tracing_context(enabled=False):
                yield
        finally:
            tracing_v2_callback_var.reset(token)

    def _get_openai_client(self) -> object:
        if not self._settings.openai_configured:
            raise GatewayUnavailableError(
                "OpenAI API key is not configured.",
                reason_code="embedding_unconfigured",
            )
        if self._openai_client is None:
            try:
                from openai import OpenAI
            except ImportError as exc:
                raise GatewayUnavailableError(
                    "openai package is not installed.",
                    reason_code="embedding_unconfigured",
                ) from exc
            kwargs: dict[str, object] = {
                "api_key": self._settings.openai_api_key.get_secret_value().strip(),
                "timeout": self._settings.openai_timeout_seconds,
                "max_retries": self._settings.openai_max_retries,
            }
            if self._settings.openai_base_url.strip():
                kwargs["base_url"] = self._settings.openai_base_url.strip()
            self._openai_client = OpenAI(**kwargs)  # type: ignore[arg-type]
        return self._openai_client

    def _combine_forbidden(self, extra: Iterable[str] = ()) -> tuple[str, ...]:
        if not extra:
            return self._forbidden_values
        return self._forbidden_values + tuple(extra)

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        model: str | None = None,
        dimensions: int | None = None,
        context: GatewayCallContext | None = None,
        forbidden_values: Iterable[str] = (),
    ) -> GatewayEmbeddingResult:
        """Generate embeddings via OpenAI with pre-call leak gate, budget reservation, and cost log."""
        items = list(texts)
        active_model = (model or self._settings.openai_embedding_model).strip()
        active_dim = dimensions if dimensions is not None else self._settings.openai_embedding_dimensions
        ctx = context or GatewayCallContext()
        invocation_id = ctx.invocation_id or f"emb:{uuid.uuid4().hex[:16]}"
        run_id = ctx.run_id or invocation_id

        if not items:
            return GatewayEmbeddingResult(
                model=active_model,
                dimensions=active_dim,
                vectors=[],
                usage=TokenUsage(),
                cost=CostBreakdown(model=active_model, pricing_known=True),
                invocation_id=invocation_id,
            )

        forbidden = self._combine_forbidden(forbidden_values)
        try:
            assert_no_leaks(items, forbidden_values=forbidden)
        except SensitiveDataLeakError:
            if self._repo is not None:
                self._repo.record_or_finalize_ai_usage(
                    invocation_id=invocation_id,
                    status="blocked",
                    request_type="embedding",
                    model=active_model,
                    error_category="leakage_blocked",
                    run_id=run_id,
                    case_id=ctx.case_id,
                    session_id=ctx.session_id,
                    actor_id=ctx.actor_id,
                    actor_role=ctx.actor_role,
                )
            raise

        client = self._get_openai_client()

        reserved_usd = 0.0
        if self._repo is not None:
            reserved_usd, pricing_known = resolve_reservation_usd(
                active_model,
                settings=self._settings,
            )
            allowed, _rec, reason = self._repo.reserve_ai_budget(
                invocation_id=invocation_id,
                request_type="embedding",
                model=active_model,
                reserve_cost_usd=reserved_usd,
                daily_budget_usd=self._settings.ai_daily_budget_usd,
                session_budget_usd=self._settings.ai_session_budget_usd,
                pricing_known=pricing_known,
                run_id=run_id,
                case_id=ctx.case_id,
                session_id=ctx.session_id,
                actor_id=ctx.actor_id,
                actor_role=ctx.actor_role,
            )
            if not allowed:
                raise GatewayBudgetExceededError(
                    "AI budget cap reached; embedding call blocked.",
                    reason_code=reason or "budget_exceeded",
                )

        start_ns = time.monotonic_ns()
        try:
            kwargs: dict[str, object] = {"model": active_model, "input": items}
            if active_model.startswith("text-embedding-3"):
                kwargs["dimensions"] = active_dim
            with self.tracing_guard(sensitive=ctx.sensitive):
                response = client.embeddings.create(**kwargs)  # type: ignore[attr-defined]
        except Exception as exc:
            latency_ms = max(0, (time.monotonic_ns() - start_ns) // 1_000_000)
            if self._repo is not None:
                self._repo.record_or_finalize_ai_usage(
                    invocation_id=invocation_id,
                    status="error",
                    request_type="embedding",
                    model=active_model,
                    latency_ms=latency_ms,
                    error_category="embedding_unavailable",
                    run_id=run_id,
                    case_id=ctx.case_id,
                    session_id=ctx.session_id,
                    actor_id=ctx.actor_id,
                    actor_role=ctx.actor_role,
                )
            raise GatewayUnavailableError(
                f"Embedding request failed ({type(exc).__name__}).",
                reason_code="embedding_unavailable",
            ) from exc

        latency_ms = max(0, (time.monotonic_ns() - start_ns) // 1_000_000)
        ordered = sorted(response.data, key=lambda item: item.index)
        vectors = [list(map(float, item.embedding)) for item in ordered]
        if len(vectors) != len(items):
            if self._repo is not None:
                self._repo.record_or_finalize_ai_usage(
                    invocation_id=invocation_id,
                    status="error",
                    request_type="embedding",
                    model=active_model,
                    latency_ms=latency_ms,
                    error_category="embedding_unavailable",
                    run_id=run_id,
                    case_id=ctx.case_id,
                    session_id=ctx.session_id,
                    actor_id=ctx.actor_id,
                    actor_role=ctx.actor_role,
                )
            raise GatewayUnavailableError(
                f"Expected {len(items)} embeddings, received {len(vectors)}.",
                reason_code="embedding_unavailable",
            )

        raw_usage = getattr(response, "usage", None)
        prompt_tokens = int(getattr(raw_usage, "prompt_tokens", 0) or 0)
        total_tokens = int(getattr(raw_usage, "total_tokens", 0) or prompt_tokens)
        usage = TokenUsage(
            input_tokens=prompt_tokens,
            output_tokens=0,
            cached_tokens=0,
            total_tokens=total_tokens,
        )
        cost = calculate_cost_usd(active_model, usage, settings=self._settings)
        effective_cost = (
            cost.total_cost_usd
            if cost.pricing_known
            else max(cost.total_cost_usd, reserved_usd)
        )
        if not cost.pricing_known and effective_cost > 0:
            cost = cost.model_copy(update={"total_cost_usd": effective_cost})

        if self._repo is not None:
            self._repo.record_or_finalize_ai_usage(
                invocation_id=invocation_id,
                status="ok",
                request_type="embedding",
                model=active_model,
                input_tokens=usage.input_tokens,
                output_tokens=0,
                cached_tokens=0,
                total_tokens=usage.total_tokens,
                cost_usd=effective_cost,
                pricing_known=cost.pricing_known,
                latency_ms=latency_ms,
                run_id=run_id,
                case_id=ctx.case_id,
                session_id=ctx.session_id,
                actor_id=ctx.actor_id,
                actor_role=ctx.actor_role,
            )

        return GatewayEmbeddingResult(
            model=active_model,
            dimensions=active_dim,
            vectors=vectors,
            usage=usage,
            cost=cost,
            invocation_id=invocation_id,
        )

    def _build_chat_model_and_callback(
        self,
        *,
        model: str | None = None,
        temperature: float = 1.0,
        context: GatewayCallContext | None = None,
        forbidden_values: Iterable[str] = (),
        auto_reserve: bool = True,
        invocation_id_override: str = "",
    ) -> tuple[object, GatewayUsageCallbackHandler]:
        if not self._settings.openai_configured:
            raise GatewayUnavailableError(
                "OpenAI API key is not configured.",
                reason_code="ai_unconfigured",
            )

        from langchain_openai import ChatOpenAI

        active_model = (model or self._settings.openai_model).strip()
        callback = GatewayUsageCallbackHandler(
            repo=self._repo,
            settings=self._settings,
            context=context,
            default_model=active_model,
            forbidden_values=self._combine_forbidden(forbidden_values),
            auto_reserve=auto_reserve,
            invocation_id_override=invocation_id_override,
        )
        kwargs: dict[str, object] = {
            "model": active_model,
            "api_key": self._settings.openai_api_key.get_secret_value().strip(),
            "temperature": temperature,
            "timeout": self._settings.openai_timeout_seconds,
            "max_retries": self._settings.openai_max_retries,
            "callbacks": [callback],
        }
        if self._settings.openai_base_url.strip():
            kwargs["base_url"] = self._settings.openai_base_url.strip()
        return ChatOpenAI(**kwargs), callback  # type: ignore[arg-type]

    def get_chat_model(
        self,
        *,
        model: str | None = None,
        temperature: float = 1.0,
        context: GatewayCallContext | None = None,
        forbidden_values: Iterable[str] = (),
        auto_reserve: bool = True,
        invocation_id_override: str = "",
    ) -> object:
        """Create a Settings-configured ChatOpenAI wired with usage & leakage callbacks."""
        llm, _callback = self._build_chat_model_and_callback(
            model=model,
            temperature=temperature,
            context=context,
            forbidden_values=forbidden_values,
            auto_reserve=auto_reserve,
            invocation_id_override=invocation_id_override,
        )
        return llm

    def _bind_chat_capabilities(
        self,
        llm: object,
        *,
        tools: Sequence[object] | None,
        tool_choice: str | dict[str, object] | None,
        structured_schema: type[BaseModel] | dict[str, object] | None,
    ) -> object:
        if tools is not None and structured_schema is not None:
            raise ValueError("tools and structured_schema cannot both be set on the same call.")

        if structured_schema is not None:
            with_structured = getattr(llm, "with_structured_output", None)
            if not callable(with_structured):
                raise GatewayUnavailableError(
                    "Chat model does not support structured output.",
                    reason_code="structured_output_unsupported",
                )
            try:
                return with_structured(structured_schema, include_raw=True)
            except TypeError:
                return with_structured(structured_schema)

        if tools is not None:
            tool_list = list(tools)
            if not tool_list:
                return llm
            bind_tools = getattr(llm, "bind_tools", None)
            if not callable(bind_tools):
                raise GatewayUnavailableError(
                    "Chat model does not support tool binding.",
                    reason_code="tool_binding_unsupported",
                )
            if tool_choice is not None:
                return bind_tools(tool_list, tool_choice=tool_choice)
            return bind_tools(tool_list)

        return llm

    def invoke_chat(
        self,
        messages: Sequence[BaseMessage],
        *,
        model: str | None = None,
        temperature: float = 1.0,
        context: GatewayCallContext | None = None,
        forbidden_values: Iterable[str] = (),
        chat_model: object | None = None,
        tools: Sequence[object] | None = None,
        tool_choice: str | dict[str, object] | None = None,
        structured_schema: type[BaseModel] | dict[str, object] | None = None,
    ) -> GatewayChatResult:
        """Invoke a chat model through the gateway preserving tool calls and structured output."""
        if tools is not None and structured_schema is not None:
            raise ValueError("tools and structured_schema cannot both be set on the same call.")

        ctx = context or GatewayCallContext()
        active_model = (model or self._settings.openai_model).strip()
        invocation_id = ctx.invocation_id or f"chat:{uuid.uuid4().hex[:16]}"
        run_id = ctx.run_id or invocation_id
        forbidden = self._combine_forbidden(forbidden_values)

        msg_texts = [
            payload
            for msg in messages
            for payload in extract_message_leak_payloads(msg)
        ]
        try:
            assert_no_leaks(msg_texts, forbidden_values=forbidden)
        except SensitiveDataLeakError:
            if self._repo is not None:
                self._repo.record_or_finalize_ai_usage(
                    invocation_id=invocation_id,
                    status="blocked",
                    request_type="chat",
                    model=active_model,
                    error_category="leakage_blocked",
                    run_id=run_id,
                    case_id=ctx.case_id,
                    session_id=ctx.session_id,
                    actor_id=ctx.actor_id,
                    actor_role=ctx.actor_role,
                )
            raise

        reserved_usd = 0.0
        if self._repo is not None:
            reserved_usd, pricing_known = resolve_reservation_usd(
                active_model,
                settings=self._settings,
            )
            allowed, _rec, reason = self._repo.reserve_ai_budget(
                invocation_id=invocation_id,
                request_type="chat",
                model=active_model,
                reserve_cost_usd=reserved_usd,
                daily_budget_usd=self._settings.ai_daily_budget_usd,
                session_budget_usd=self._settings.ai_session_budget_usd,
                pricing_known=pricing_known,
                run_id=run_id,
                case_id=ctx.case_id,
                session_id=ctx.session_id,
                actor_id=ctx.actor_id,
                actor_role=ctx.actor_role,
            )
            if not allowed:
                raise GatewayBudgetExceededError(
                    "AI budget cap reached; chat call blocked.",
                    reason_code=reason or "budget_exceeded",
                )

        if chat_model is None:
            base_llm, callback = self._build_chat_model_and_callback(
                model=active_model,
                temperature=temperature,
                context=ctx.model_copy(update={"invocation_id": invocation_id, "run_id": run_id}),
                forbidden_values=forbidden_values,
                auto_reserve=False,
                invocation_id_override=invocation_id,
            )
            callback_config: dict[str, object] = {}
        else:
            base_llm = chat_model
            callback = GatewayUsageCallbackHandler(
                repo=self._repo,
                settings=self._settings,
                context=ctx.model_copy(update={"invocation_id": invocation_id, "run_id": run_id}),
                default_model=active_model,
                forbidden_values=forbidden,
                auto_reserve=False,
                invocation_id_override=invocation_id,
            )
            callback_config = {"callbacks": [callback]}

        llm = self._bind_chat_capabilities(
            base_llm,
            tools=tools,
            tool_choice=tool_choice,
            structured_schema=structured_schema,
        )

        start_ns = time.monotonic_ns()
        try:
            with self.tracing_guard(sensitive=ctx.sensitive):
                raw_result = llm.invoke(list(messages), config=callback_config)  # type: ignore[attr-defined]
        except SensitiveDataLeakError:
            raise
        except Exception as exc:
            latency_ms = max(0, (time.monotonic_ns() - start_ns) // 1_000_000)
            if self._repo is not None:
                self._repo.record_or_finalize_ai_usage(
                    invocation_id=invocation_id,
                    status="error",
                    request_type="chat",
                    model=active_model,
                    latency_ms=latency_ms,
                    error_category="chat_provider_error",
                    run_id=run_id,
                    case_id=ctx.case_id,
                    session_id=ctx.session_id,
                    actor_id=ctx.actor_id,
                    actor_role=ctx.actor_role,
                )
            raise GatewayUnavailableError(
                f"Chat completion failed ({type(exc).__name__}).",
                reason_code="chat_provider_error",
            ) from exc

        latency_ms = max(0, (time.monotonic_ns() - start_ns) // 1_000_000)
        ai_message, content, tool_calls, structured_output, parsing_error, leak_payloads = (
            _normalize_chat_output(raw_result)
        )

        usage_meta = getattr(ai_message, "usage_metadata", None) or {}
        resp_meta = getattr(ai_message, "response_metadata", None) or {}
        token_usage = resp_meta.get("token_usage") if isinstance(resp_meta, dict) else {}

        if isinstance(usage_meta, dict) and usage_meta:
            inp = int(usage_meta.get("input_tokens") or 0)
            out = int(usage_meta.get("output_tokens") or 0)
            tot = int(usage_meta.get("total_tokens") or (inp + out))
            details = usage_meta.get("input_token_details") or {}
            cached = int(details.get("cache_read") or 0) if isinstance(details, dict) else 0
        elif isinstance(token_usage, dict) and token_usage:
            inp = int(token_usage.get("prompt_tokens") or 0)
            out = int(token_usage.get("completion_tokens") or 0)
            tot = int(token_usage.get("total_tokens") or (inp + out))
            pdetails = token_usage.get("prompt_tokens_details") or {}
            cached = int(pdetails.get("cached_tokens") or 0) if isinstance(pdetails, dict) else 0
        elif callback.last_usage is not None:
            inp = callback.last_usage.input_tokens
            out = callback.last_usage.output_tokens
            cached = callback.last_usage.cached_tokens
            tot = callback.last_usage.total_tokens
        else:
            inp, out, cached, tot = 0, 0, 0, 0

        resp_model = (
            str(resp_meta.get("model_name") or resp_meta.get("model") or "")
            if isinstance(resp_meta, dict)
            else ""
        ) or callback.last_model or active_model
        usage = TokenUsage(
            input_tokens=inp,
            output_tokens=out,
            cached_tokens=cached,
            total_tokens=tot,
        )
        cost = calculate_cost_usd(resp_model, usage, settings=self._settings)
        effective_cost = (
            cost.total_cost_usd
            if cost.pricing_known
            else max(cost.total_cost_usd, reserved_usd)
        )
        if not cost.pricing_known and effective_cost > 0:
            cost = cost.model_copy(update={"total_cost_usd": effective_cost})

        try:
            assert_no_leaks(leak_payloads, forbidden_values=forbidden)
        except SensitiveDataLeakError:
            if self._repo is not None:
                self._repo.record_or_finalize_ai_usage(
                    invocation_id=invocation_id,
                    status="blocked",
                    request_type="chat",
                    model=resp_model,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cached_tokens=usage.cached_tokens,
                    total_tokens=usage.total_tokens,
                    cost_usd=effective_cost,
                    pricing_known=cost.pricing_known,
                    latency_ms=latency_ms,
                    error_category="post_llm_leakage_blocked",
                    run_id=run_id,
                    case_id=ctx.case_id,
                    session_id=ctx.session_id,
                    actor_id=ctx.actor_id,
                    actor_role=ctx.actor_role,
                )
            raise

        if parsing_error is not None and structured_output is None:
            if self._repo is not None:
                self._repo.record_or_finalize_ai_usage(
                    invocation_id=invocation_id,
                    status="error",
                    request_type="chat",
                    model=resp_model,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cached_tokens=usage.cached_tokens,
                    total_tokens=usage.total_tokens,
                    cost_usd=effective_cost,
                    pricing_known=cost.pricing_known,
                    latency_ms=latency_ms,
                    error_category="structured_output_parse_error",
                    run_id=run_id,
                    case_id=ctx.case_id,
                    session_id=ctx.session_id,
                    actor_id=ctx.actor_id,
                    actor_role=ctx.actor_role,
                )
            raise GatewayUnavailableError(
                f"Structured output parsing failed ({type(parsing_error).__name__}).",
                reason_code="structured_output_parse_error",
            )

        if self._repo is not None:
            # Deduplicated by invocation_id if callback already finalized this exact call.
            self._repo.record_or_finalize_ai_usage(
                invocation_id=invocation_id,
                status="ok",
                request_type="chat",
                model=resp_model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cached_tokens=usage.cached_tokens,
                total_tokens=usage.total_tokens,
                cost_usd=effective_cost,
                pricing_known=cost.pricing_known,
                latency_ms=latency_ms,
                run_id=run_id,
                case_id=ctx.case_id,
                session_id=ctx.session_id,
                actor_id=ctx.actor_id,
                actor_role=ctx.actor_role,
            )

        return GatewayChatResult(
            model=resp_model,
            content=content,
            tool_calls=tool_calls,
            structured_output=structured_output,
            response_metadata=dict(resp_meta) if isinstance(resp_meta, dict) else {},
            usage=usage,
            cost=cost,
            invocation_id=invocation_id,
        )

    def invoke_structured(
        self,
        messages: Sequence[BaseMessage],
        schema: type[_TModel],
        *,
        model: str | None = None,
        temperature: float = 1.0,
        context: GatewayCallContext | None = None,
        forbidden_values: Iterable[str] = (),
        chat_model: object | None = None,
    ) -> tuple[GatewayChatResult, _TModel]:
        """Invoke a chat model with a Pydantic schema and return both gateway result and model."""
        result = self.invoke_chat(
            messages,
            model=model,
            temperature=temperature,
            context=context,
            forbidden_values=forbidden_values,
            chat_model=chat_model,
            structured_schema=schema,
        )
        if result.structured_output is None:
            raise GatewayUnavailableError(
                "Structured output was empty.",
                reason_code="structured_output_parse_error",
            )
        parsed = schema.model_validate(result.structured_output)
        return result, parsed

    def get_usage_summary(
        self,
        *,
        actor_role: str,
        actor_id: str = "unknown",
        case_id: str | None = None,
        session_id: str | None = None,
        since_utc: str | None = None,
    ) -> AiUsageSummary:
        """Return RBAC-protected token & cost summary from ai_usage_logs."""
        if self._repo is None:
            raise GatewayUnavailableError(
                "Repository is not attached to AIGateway.",
                reason_code="gateway_store_unavailable",
            )
        return self._repo.get_ai_usage_summary(
            actor_role=actor_role,
            actor_id=actor_id,
            case_id=case_id,
            session_id=session_id,
            since_utc=since_utc,
        )

    def list_usage_logs(
        self,
        *,
        actor_role: str,
        actor_id: str = "unknown",
        case_id: str | None = None,
        session_id: str | None = None,
        run_id: str | None = None,
        limit: int = 100,
    ) -> list[AiUsageRecord]:
        """Return RBAC-protected AI usage log rows."""
        if self._repo is None:
            raise GatewayUnavailableError(
                "Repository is not attached to AIGateway.",
                reason_code="gateway_store_unavailable",
            )
        return self._repo.list_ai_usage_logs(
            actor_role=actor_role,
            actor_id=actor_id,
            case_id=case_id,
            session_id=session_id,
            run_id=run_id,
            limit=limit,
        )
