"""Unit, concurrency, deduplication, privacy, RBAC, and integration tests for app.gateway."""

import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langchain_core.tracers.context import _tracing_v2_is_enabled
from langsmith.run_helpers import get_tracing_context

from app.config import Settings, is_api_key_configured
from app.gateway import (
    AIGateway,
    GatewayBudgetExceededError,
    GatewayCallContext,
    GatewayUsageCallbackHandler,
    TokenUsage,
    calculate_cost_usd,
)
from app.search import HybridSearchService, OpenAIEmbeddingProvider, sync_vector_index
from app.security.leakage import SensitiveDataLeakError
from app.store import (
    AccessDeniedError,
    OperationalRepository,
    connect_db,
    init_operational_schema,
    seed_from_masked_dir,
)

MASKED_DIR = Path(__file__).resolve().parents[2] / "data" / "masked"


class _FakeEmbeddingsAPI:
    def __init__(self, *, dims: int = 4, delay_s: float = 0.0) -> None:
        self.dims = dims
        self.delay_s = delay_s
        self.calls: list[list[str]] = []

    def create(self, **kwargs: object) -> object:
        if self.delay_s > 0:
            time.sleep(self.delay_s)
        inputs = list(kwargs["input"])  # type: ignore[arg-type]
        self.calls.append(inputs)
        data = [
            SimpleNamespace(index=idx, embedding=[1.0 if i == 0 else 0.0 for i in range(self.dims)])
            for idx, _text in enumerate(inputs)
        ]
        prompt_tokens = sum(max(1, len(t.split())) for t in inputs)
        usage = SimpleNamespace(prompt_tokens=prompt_tokens, total_tokens=prompt_tokens)
        return SimpleNamespace(data=data, usage=usage)


class _FakeOpenAIClient:
    def __init__(self, *, dims: int = 4, delay_s: float = 0.0) -> None:
        self.embeddings = _FakeEmbeddingsAPI(dims=dims, delay_s=delay_s)


class _FakeChatModel:
    def __init__(self, response_text: str = "Masked case summary.", *, model: str = "gpt-6-luna") -> None:
        self.response_text = response_text
        self.model = model
        self.invocations = 0

    def invoke(self, messages: list[object], config: dict[str, object] | None = None) -> AIMessage:
        self.invocations += 1
        return AIMessage(
            content=self.response_text,
            response_metadata={"model_name": self.model},
            usage_metadata={
                "input_tokens": 120,
                "output_tokens": 45,
                "total_tokens": 165,
                "input_token_details": {"cache_read": 20},
            },
        )


def _make_settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "openai_api_key": "sk-test-valid-key-1234567890",
        "openai_model": "gpt-6-luna",
        "openai_embedding_model": "text-embedding-3-small",
        "openai_embedding_dimensions": 4,
        "langsmith_tracing": False,
        "langsmith_api_key": "",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def test_placeholder_key_validation_and_public_config() -> None:
    assert is_api_key_configured("") is False
    assert is_api_key_configured("your_openai_api_key_here") is False
    assert is_api_key_configured("sk-test-valid-key") is True

    placeholder_settings = _make_settings(openai_api_key="your_openai_api_key_here")
    assert placeholder_settings.openai_configured is False
    gateway = AIGateway(settings=placeholder_settings)
    pub = gateway.get_public_config()
    assert pub.openai_configured is False
    assert pub.llm_model == "gpt-6-luna"
    assert "your_openai_api_key_here" not in pub.model_dump_json()


def test_decimal_pricing_overrides_and_unknown_model() -> None:
    settings = _make_settings(
        ai_pricing_json=json.dumps(
            {
                "custom-luna-pro": {
                    "input_per_1m_usd": 4.0,
                    "output_per_1m_usd": 12.0,
                    "cached_input_per_1m_usd": 1.0,
                }
            }
        )
    )

    # gpt-6-luna: 800 uncached @ $0.10/1M + 200 cached @ $0.01/1M + 500 output @ $0.50/1M
    luna_cost = calculate_cost_usd(
        "gpt-6-luna",
        TokenUsage(input_tokens=1000, cached_tokens=200, output_tokens=500, total_tokens=1500),
        settings=settings,
    )
    assert luna_cost.pricing_known is True
    assert luna_cost.input_cost_usd == pytest.approx(0.000082, rel=1e-9)
    assert luna_cost.output_cost_usd == pytest.approx(0.00025, rel=1e-9)
    assert luna_cost.total_cost_usd == pytest.approx(0.000332, rel=1e-9)

    custom_cost = calculate_cost_usd(
        "custom-luna-pro",
        TokenUsage(input_tokens=1000, cached_tokens=500, output_tokens=1000, total_tokens=2000),
        settings=settings,
    )
    assert custom_cost.pricing_known is True
    assert custom_cost.total_cost_usd == pytest.approx(0.0145, rel=1e-9)

    unknown = calculate_cost_usd("mystery-model-x", TokenUsage(input_tokens=500), settings=settings)
    assert unknown.pricing_known is False
    assert unknown.total_cost_usd == 0.0


def test_unknown_model_pricing_blocked_or_reserved_under_budget(tmp_path: Path) -> None:
    db_path = tmp_path / "unknown_pricing.db"
    conn = connect_db(db_path)
    try:
        init_operational_schema(conn)
        repo = OperationalRepository(conn)

        # 1. Default: unknown model pricing is blocked when a budget is active.
        blocked_settings = _make_settings(
            openai_embedding_model="unknown-embed-v9",
            ai_daily_budget_usd=1.00,
            ai_block_unknown_pricing_under_budget=True,
        )
        fake_client = _FakeOpenAIClient()
        gw_block = AIGateway(settings=blocked_settings, repo=repo, openai_client=fake_client)
        with pytest.raises(GatewayBudgetExceededError) as exc_info:
            gw_block.embed_texts(["hello"])
        assert exc_info.value.reason_code == "unknown_model_pricing_blocked"
        assert fake_client.embeddings.calls == []

        # 2. Configured max reserve: reserves $0.05 and retains $0.05 floor so cap isn't bypassed.
        reserve_settings = _make_settings(
            openai_embedding_model="unknown-embed-v9",
            ai_daily_budget_usd=0.06,
            ai_block_unknown_pricing_under_budget=False,
            ai_unknown_model_reserve_usd=0.05,
        )
        gw_reserve = AIGateway(settings=reserve_settings, repo=repo, openai_client=fake_client)
        res = gw_reserve.embed_texts(["hello"])
        assert res.cost.pricing_known is False
        assert res.cost.total_cost_usd == pytest.approx(0.05)

        # Second call cannot squeeze under the $0.06 daily cap because $0.05 was retained.
        with pytest.raises(GatewayBudgetExceededError) as exc_second:
            gw_reserve.embed_texts(["world"])
        assert exc_second.value.reason_code == "daily_budget_exceeded"
    finally:
        conn.close()


def test_concurrent_budget_reservation_prevents_overspend_and_releases_on_error(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "concurrent_budget.db"
    init_conn = connect_db(db_path)
    init_operational_schema(init_conn)
    init_conn.close()

    # Cap at $0.03 with $0.02 reserve per call -> at most 1 concurrent call may succeed.
    settings = _make_settings(
        ai_daily_budget_usd=0.03,
        ai_estimated_call_reserve_usd=0.02,
    )
    fake_client = _FakeOpenAIClient(delay_s=0.08)
    barrier = threading.Barrier(2)

    def _worker(idx: int) -> str:
        conn = connect_db(db_path)
        try:
            repo = OperationalRepository(conn)
            gw = AIGateway(settings=settings, repo=repo, openai_client=fake_client)
            barrier.wait(timeout=5.0)
            gw.embed_texts([f"masked text {idx}"])
            return "ok"
        except GatewayBudgetExceededError as exc:
            return exc.reason_code
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_worker, [1, 2]))

    assert sorted(outcomes) == ["daily_budget_exceeded", "ok"]
    assert len(fake_client.embeddings.calls) == 1

    # Verify failed call releases its reservation back to $0.00.
    class _FailingClient:
        class embeddings:
            @staticmethod
            def create(**kwargs: object) -> object:
                raise RuntimeError("transient outage")

    conn = connect_db(db_path)
    try:
        repo = OperationalRepository(conn)
        failing_gw = AIGateway(settings=settings, repo=repo, openai_client=_FailingClient())
        with pytest.raises(Exception, match="Embedding request failed"):
            failing_gw.embed_texts(["will fail"])
        summary = failing_gw.get_usage_summary(actor_role="fraud_lead", actor_id="lead-1")
        assert summary.reserved_cost_usd == 0.0
        assert summary.error_calls == 1
        assert summary.blocked_calls == 1
    finally:
        conn.close()


def test_invocation_deduplication_and_langgraph_callback_aggregation(tmp_path: Path) -> None:
    db_path = tmp_path / "dedup_callbacks.db"
    conn = connect_db(db_path)
    try:
        init_operational_schema(conn)
        repo = OperationalRepository(conn)
        settings = _make_settings()

        handler = GatewayUsageCallbackHandler(
            repo=repo,
            settings=settings,
            context=GatewayCallContext(
                run_id="graph-run-1",
                case_id="CASE-R03",
                session_id="SESS-1",
                actor_id="analyst-1",
                actor_role="fraud_analyst",
            ),
            auto_reserve=True,
        )

        child_run_id = uuid.uuid4()
        parent_run_id = uuid.uuid4()
        llm_result = LLMResult(
            generations=[
                [
                    ChatGeneration(
                        message=AIMessage(
                            content="Use POL-07 dual approval.",
                            response_metadata={"model_name": "gpt-6-luna"},
                            usage_metadata={"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
                        )
                    )
                ]
            ],
            llm_output={"model_name": "gpt-6-luna"},
        )

        # Simulate duplicate on_chat_model_start + duplicate on_llm_end callbacks for same run_id.
        handler.on_chat_model_start(
            {"kwargs": {"model": "gpt-6-luna"}},
            [[HumanMessage(content="Summarize CASE-R03")]],
            run_id=child_run_id,
            parent_run_id=parent_run_id,
        )
        handler.on_llm_end(llm_result, run_id=child_run_id, parent_run_id=parent_run_id)
        handler.on_llm_end(llm_result, run_id=child_run_id, parent_run_id=parent_run_id)

        # Also attempt direct duplicate record_or_finalize_ai_usage on the same invocation_id.
        _, applied = repo.record_or_finalize_ai_usage(
            invocation_id=f"lc:{child_run_id}",
            status="ok",
            request_type="chat",
            model="gpt-6-luna",
            input_tokens=999,
            output_tokens=999,
            total_tokens=1998,
            cost_usd=9.99,
        )
        assert applied is False

        summary = repo.get_ai_usage_summary(
            actor_role="compliance_officer",
            actor_id="comp-1",
            session_id="SESS-1",
        )
        assert summary.total_calls == 1
        assert summary.input_tokens == 100
        assert summary.output_tokens == 50
        assert summary.total_tokens == 150
    finally:
        conn.close()


def test_tracing_guard_disables_langsmith_for_sensitive_calls() -> None:
    settings = _make_settings(
        langsmith_tracing=True,
        langsmith_api_key="lsv2_pt_test_1234567890123456",
    )
    gw = AIGateway(settings=settings)

    with gw.tracing_guard(sensitive=False):
        assert get_tracing_context().get("enabled") is True
        assert _tracing_v2_is_enabled() is True

    with gw.tracing_guard(sensitive=True):
        assert get_tracing_context().get("enabled") is False
        assert _tracing_v2_is_enabled() is False


def test_chat_leakage_gate_and_usage_rbac(tmp_path: Path) -> None:
    db_path = tmp_path / "rbac_leak.db"
    conn = connect_db(db_path)
    try:
        init_operational_schema(conn)
        repo = OperationalRepository(conn)
        settings = _make_settings()
        gw = AIGateway(settings=settings, repo=repo, forbidden_values=("Rahul Kumar",))
        fake_chat = _FakeChatModel()

        # Pre-call leak is blocked before invoking chat model.
        with pytest.raises(SensitiveDataLeakError):
            gw.invoke_chat(
                [HumanMessage(content="Lookup Rahul Kumar card")],
                chat_model=fake_chat,
                context=GatewayCallContext(case_id="CASE-R03", session_id="S-1"),
            )
        assert fake_chat.invocations == 0

        # Post-call leak is blocked before returning completion.
        leaky_chat = _FakeChatModel(response_text="Customer email is rahul.k@mailbox.example")
        with pytest.raises(SensitiveDataLeakError):
            gw.invoke_chat(
                [HumanMessage(content="Summarize CASE-R03")],
                chat_model=leaky_chat,
                context=GatewayCallContext(case_id="CASE-R03", session_id="S-1"),
            )

        # Clean call succeeds and records exact cost.
        ok_res = gw.invoke_chat(
            [HumanMessage(content="Summarize CASE-R03")],
            chat_model=fake_chat,
            context=GatewayCallContext(case_id="CASE-R03", session_id="S-1"),
        )
        assert ok_res.content == "Masked case summary."
        assert ok_res.usage.total_tokens == 165
        assert ok_res.cost.total_cost_usd > 0

        # Unentitled roles are blocked from reading usage metrics/logs.
        for role in ("fraud_analyst", "dispute_analyst", "readonly_viewer", "service_copilot"):
            with pytest.raises(AccessDeniedError):
                gw.get_usage_summary(actor_role=role, actor_id="user-1")
            with pytest.raises(AccessDeniedError):
                gw.list_usage_logs(actor_role=role, actor_id="user-1")

        denied_events = repo.list_audit_logs(event_type="ACCESS_DENIED")
        assert len(denied_events) >= 4

        # Entitled roles can read aggregated usage.
        lead_summary = gw.get_usage_summary(actor_role="fraud_lead", actor_id="lead-1")
        assert lead_summary.successful_calls == 1
        assert lead_summary.blocked_calls >= 1
    finally:
        conn.close()


def test_search_embedding_provider_routes_through_gateway_and_respects_budget(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "search_gateway.db"
    seed_from_masked_dir(db_path, MASKED_DIR)
    conn = connect_db(db_path, load_vec=True)
    try:
        repo = OperationalRepository(conn, vector_enabled=True)
        # Allow index sync (1 batch call, $0.02 reserve), then exhaust $0.025 cap on search.
        settings = _make_settings(
            ai_daily_budget_usd=0.025,
            ai_estimated_call_reserve_usd=0.02,
        )
        fake_client = _FakeOpenAIClient(dims=4)
        gw = AIGateway(settings=settings, repo=repo, openai_client=fake_client)
        provider = OpenAIEmbeddingProvider(gateway=gw)

        sync_summary = sync_vector_index(repo, provider)
        assert sync_summary.indexed == 19
        assert len(fake_client.embeddings.calls) == 1

        # First search fits in remaining budget (actual sync cost was < $0.001 + $0.02 reserve < $0.025).
        search_svc = HybridSearchService(repo, embedding_provider=provider)
        resp1 = search_svc.search("delivery proof", actor_role="dispute_analyst")
        assert resp1.mode == "hybrid"

        # Force session cap exhaustion so HybridSearchService falls back cleanly to BM25.
        exhausted_settings = _make_settings(
            ai_daily_budget_usd=0.000001,
            ai_estimated_call_reserve_usd=0.01,
        )
        exhausted_gw = AIGateway(settings=exhausted_settings, repo=repo, openai_client=fake_client)
        exhausted_svc = HybridSearchService(
            repo,
            embedding_provider=OpenAIEmbeddingProvider(gateway=exhausted_gw),
        )
        resp2 = exhausted_svc.search("delivery proof", actor_role="dispute_analyst")
        assert resp2.mode == "bm25_fallback"
        assert resp2.fallback_used is True
        assert resp2.warning == "Daily AI budget cap reached; using SQLite FTS5 BM25 fallback."
    finally:
        conn.close()


def test_gateway_preserves_tool_calls_and_blocks_tool_arg_leaks(tmp_path: Path) -> None:
    from pydantic import BaseModel

    class _StructuredSummary(BaseModel):
        case_id: str
        verdict: str

    class _FakeToolAndStructuredChat:
        def __init__(self, *, mode: str, leak: bool = False) -> None:
            self.mode = mode
            self.leak = leak
            self.bound_tools: list[object] = []

        def bind_tools(self, tools: list[object], **kwargs: object) -> "_FakeToolAndStructuredChat":
            self.bound_tools = list(tools)
            return self

        def with_structured_output(
            self, schema: type[BaseModel], *, include_raw: bool = True
        ) -> "_FakeToolAndStructuredChat":
            return self

        def invoke(self, messages: list[object], config: dict[str, object] | None = None) -> object:
            if self.mode == "tool_call":
                args = (
                    {"query": "Rahul Kumar 4111 1111 1111 1111"}
                    if self.leak
                    else {"query": "POL-07 delivery proof"}
                )
                return AIMessage(
                    content="",
                    tool_calls=[{"id": "call_1", "name": "search_evidence", "args": args}],
                    response_metadata={"model_name": "gpt-6-luna"},
                    usage_metadata={"input_tokens": 50, "output_tokens": 20, "total_tokens": 70},
                )
            if self.mode == "legacy_tool_call":
                return AIMessage(
                    content="",
                    additional_kwargs={
                        "tool_calls": [
                            {
                                "id": "call_legacy",
                                "type": "function",
                                "function": {
                                    "name": "hold_payout",
                                    "arguments": json.dumps({"merchant_id": "M-20431"}),
                                },
                            }
                        ]
                    },
                    response_metadata={"model_name": "gpt-6-luna"},
                    usage_metadata={"input_tokens": 40, "output_tokens": 15, "total_tokens": 55},
                )
            if self.mode == "structured_include_raw":
                parsed = _StructuredSummary(
                    case_id="CASE-R03",
                    verdict="Email rahul.k@mailbox.example" if self.leak else "suspected_fraud",
                )
                raw_msg = AIMessage(
                    content="",
                    response_metadata={"model_name": "gpt-6-luna"},
                    usage_metadata={"input_tokens": 80, "output_tokens": 25, "total_tokens": 105},
                )
                return {"raw": raw_msg, "parsed": parsed, "parsing_error": None}
            return _StructuredSummary(
                case_id="CASE-R03",
                verdict=("sk_live_" + "51HxQp7Zr3Kd9mVw2Lb8TyN4") if self.leak else "low_risk",
            )

    db_path = tmp_path / "structured_gateway.db"
    conn = connect_db(db_path)
    try:
        init_operational_schema(conn)
        repo = OperationalRepository(conn)
        settings = _make_settings(ai_daily_budget_usd=1.0, ai_estimated_call_reserve_usd=0.02)
        gw = AIGateway(settings=settings, repo=repo, forbidden_values=("Rahul Kumar",))

        # 1. Tool calls preserved even when content is empty.
        tc_res = gw.invoke_chat(
            [HumanMessage(content="Search POL-07")],
            chat_model=_FakeToolAndStructuredChat(mode="tool_call"),
            tools=[{"type": "function", "function": {"name": "search_evidence"}}],
            context=GatewayCallContext(case_id="CASE-R03", session_id="S-TOOL"),
        )
        assert tc_res.content == ""
        assert len(tc_res.tool_calls) == 1
        assert tc_res.tool_calls[0].name == "search_evidence"
        assert tc_res.tool_calls[0].args == {"query": "POL-07 delivery proof"}
        assert tc_res.usage.total_tokens == 70

        # 2. Legacy additional_kwargs tool_calls also extracted.
        legacy_res = gw.invoke_chat(
            [HumanMessage(content="Hold M-20431")],
            chat_model=_FakeToolAndStructuredChat(mode="legacy_tool_call"),
            context=GatewayCallContext(case_id="CASE-R03", session_id="S-TOOL"),
        )
        assert len(legacy_res.tool_calls) == 1
        assert legacy_res.tool_calls[0].name == "hold_payout"
        assert legacy_res.tool_calls[0].args == {"merchant_id": "M-20431"}

        # 3. Leak inside tool_calls args is blocked post-call and finalizes as blocked (0 stuck reserve).
        with pytest.raises(SensitiveDataLeakError):
            gw.invoke_chat(
                [HumanMessage(content="Search case")],
                chat_model=_FakeToolAndStructuredChat(mode="tool_call", leak=True),
                context=GatewayCallContext(case_id="CASE-R03", session_id="S-TOOL"),
            )

        # 4. Structured output preserved via invoke_structured (include_raw=True).
        s_res, s_model = gw.invoke_structured(
            [HumanMessage(content="Assess CASE-R03")],
            _StructuredSummary,
            chat_model=_FakeToolAndStructuredChat(mode="structured_include_raw"),
            context=GatewayCallContext(case_id="CASE-R03", session_id="S-TOOL"),
        )
        assert s_model.case_id == "CASE-R03"
        assert s_model.verdict == "suspected_fraud"
        assert s_res.structured_output == {"case_id": "CASE-R03", "verdict": "suspected_fraud"}
        assert s_res.usage.total_tokens == 105

        # 5. Leak inside structured output (both include_raw and direct BaseModel) is blocked.
        with pytest.raises(SensitiveDataLeakError):
            gw.invoke_structured(
                [HumanMessage(content="Assess CASE-R03")],
                _StructuredSummary,
                chat_model=_FakeToolAndStructuredChat(mode="structured_include_raw", leak=True),
                context=GatewayCallContext(case_id="CASE-R03", session_id="S-TOOL"),
            )
        with pytest.raises(SensitiveDataLeakError):
            gw.invoke_structured(
                [HumanMessage(content="Assess CASE-R03")],
                _StructuredSummary,
                chat_model=_FakeToolAndStructuredChat(mode="direct_basemodel", leak=True),
                context=GatewayCallContext(case_id="CASE-R03", session_id="S-TOOL"),
            )

        summary = gw.get_usage_summary(actor_role="fraud_lead", actor_id="lead-1")
        assert summary.reserved_calls == 0
        assert summary.reserved_cost_usd == 0.0
        assert summary.blocked_calls == 3
    finally:
        conn.close()
