"""Centralized AI Gateway package for settings, privacy guards, budgets, and cost."""

from app.gateway.callbacks import (
    GatewayBudgetExceededError,
    GatewayError,
    GatewayUnavailableError,
    GatewayUsageCallbackHandler,
    extract_token_usage_from_llm_result,
    resolve_reservation_usd,
)
from app.gateway.client import AIGateway
from app.gateway.models import (
    CostBreakdown,
    GatewayCallContext,
    GatewayChatResult,
    GatewayConfigView,
    GatewayEmbeddingResult,
    GatewayToolCall,
    ModelPricing,
    TokenUsage,
)
from app.gateway.pricing import (
    DEFAULT_MODEL_PRICING,
    calculate_cost_usd,
    get_model_pricing,
    load_pricing_catalog,
)

__all__ = [
    "DEFAULT_MODEL_PRICING",
    "AIGateway",
    "CostBreakdown",
    "GatewayBudgetExceededError",
    "GatewayCallContext",
    "GatewayChatResult",
    "GatewayConfigView",
    "GatewayEmbeddingResult",
    "GatewayError",
    "GatewayToolCall",
    "GatewayUnavailableError",
    "GatewayUsageCallbackHandler",
    "ModelPricing",
    "TokenUsage",
    "calculate_cost_usd",
    "extract_token_usage_from_llm_result",
    "get_model_pricing",
    "load_pricing_catalog",
    "resolve_reservation_usd",
]
