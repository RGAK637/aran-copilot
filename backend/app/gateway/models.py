"""Typed Pydantic models for AranPay's centralized AI Gateway."""

from typing import Literal

from pydantic import BaseModel, Field


class ModelPricing(BaseModel):
    """Per-1M-token USD pricing for a chat or embedding model."""

    model: str
    input_per_1m_usd: float = Field(ge=0.0)
    output_per_1m_usd: float = Field(default=0.0, ge=0.0)
    cached_input_per_1m_usd: float | None = Field(default=None, ge=0.0)


class TokenUsage(BaseModel):
    """Normalized token counts extracted from OpenAI or LangChain responses."""

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cached_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class CostBreakdown(BaseModel):
    """Deterministic USD cost breakdown for an AI provider call."""

    model: str
    input_cost_usd: float = 0.0
    output_cost_usd: float = 0.0
    total_cost_usd: float = 0.0
    pricing_known: bool = True


class GatewayCallContext(BaseModel):
    """Execution metadata attached to an AI Gateway request for tracing, RBAC, and budgets."""

    invocation_id: str = ""
    run_id: str = ""
    case_id: str = ""
    session_id: str = ""
    actor_id: str = "system"
    actor_role: str = "system"
    sensitive: bool = False


class GatewayEmbeddingResult(BaseModel):
    """Embedding vectors paired with normalized token usage and USD cost."""

    model: str
    dimensions: int
    vectors: list[list[float]]
    usage: TokenUsage
    cost: CostBreakdown
    invocation_id: str


class GatewayToolCall(BaseModel):
    """Normalized tool invocation requested by a chat model."""

    id: str = ""
    name: str
    args: dict[str, object] = Field(default_factory=dict)


class GatewayChatResult(BaseModel):
    """Chat completion text, tool calls, and structured output paired with usage and cost."""

    model: str
    content: str
    tool_calls: list[GatewayToolCall] = Field(default_factory=list)
    structured_output: dict[str, object] | None = None
    response_metadata: dict[str, object] = Field(default_factory=dict)
    usage: TokenUsage
    cost: CostBreakdown
    invocation_id: str


class GatewayConfigView(BaseModel):
    """Non-secret runtime view of AI Gateway settings for health/admin inspection."""

    llm_model: str
    embedding_model: str
    embedding_dimensions: int
    openai_configured: bool
    langsmith_configured: bool
    base_url_configured: bool
    timeout_seconds: float
    max_retries: int
    daily_budget_usd: float
    session_budget_usd: float
    block_unknown_pricing_under_budget: bool
    known_priced_models: list[str] = Field(default_factory=list)
    request_types_supported: tuple[Literal["chat", "embedding"], ...] = ("chat", "embedding")
