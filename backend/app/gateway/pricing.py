"""Decimal-exact model pricing registry and budget-reservation math."""

import json
from decimal import ROUND_HALF_UP, Decimal

from app.config import Settings, get_settings
from app.gateway.models import CostBreakdown, ModelPricing, TokenUsage

_ONE_MILLION = Decimal(1_000_000)
_COST_QUANT = Decimal("0.00000001")

# Default reference USD pricing per 1M tokens; override or extend via AI_PRICING_JSON in .env.
DEFAULT_MODEL_PRICING: dict[str, ModelPricing] = {
    "gpt-6-luna": ModelPricing(
        model="gpt-6-luna",
        input_per_1m_usd=0.10,
        output_per_1m_usd=0.50,
        cached_input_per_1m_usd=0.01,
    ),
    "gpt-4o": ModelPricing(
        model="gpt-4o",
        input_per_1m_usd=2.50,
        output_per_1m_usd=10.00,
        cached_input_per_1m_usd=1.25,
    ),
    "gpt-4o-mini": ModelPricing(
        model="gpt-4o-mini",
        input_per_1m_usd=0.15,
        output_per_1m_usd=0.60,
        cached_input_per_1m_usd=0.075,
    ),
    "text-embedding-3-small": ModelPricing(
        model="text-embedding-3-small",
        input_per_1m_usd=0.02,
        output_per_1m_usd=0.0,
    ),
    "text-embedding-3-large": ModelPricing(
        model="text-embedding-3-large",
        input_per_1m_usd=0.13,
        output_per_1m_usd=0.0,
    ),
}


def load_pricing_catalog(settings: Settings | None = None) -> dict[str, ModelPricing]:
    """Return built-in pricing merged with any AI_PRICING_JSON overrides from .env."""
    resolved = settings or get_settings()
    catalog = dict(DEFAULT_MODEL_PRICING)

    raw_json = resolved.ai_pricing_json.strip()
    if not raw_json:
        return catalog

    parsed = json.loads(raw_json)
    if not isinstance(parsed, dict):
        raise TypeError("AI_PRICING_JSON must be a JSON object mapping model names to rates.")

    for model_name, entry in parsed.items():
        if not isinstance(entry, dict):
            raise TypeError(f"Invalid pricing entry for model '{model_name}'.")
        catalog[str(model_name)] = ModelPricing(
            model=str(model_name),
            input_per_1m_usd=float(entry["input_per_1m_usd"]),
            output_per_1m_usd=float(entry.get("output_per_1m_usd", 0.0)),
            cached_input_per_1m_usd=(
                float(entry["cached_input_per_1m_usd"])
                if entry.get("cached_input_per_1m_usd") is not None
                else None
            ),
        )
    return catalog


def get_model_pricing(
    model: str,
    *,
    settings: Settings | None = None,
) -> ModelPricing | None:
    """Look up pricing for a model (exact match first, then dated-snapshot prefix match)."""
    catalog = load_pricing_catalog(settings)
    cleaned = model.strip()
    if cleaned in catalog:
        return catalog[cleaned]
    for known_name in sorted(catalog.keys(), key=len, reverse=True):
        if cleaned.startswith(f"{known_name}-"):
            return catalog[known_name]
    return None


def _quantize_usd(val: Decimal) -> float:
    return float(val.quantize(_COST_QUANT, rounding=ROUND_HALF_UP))


def calculate_cost_usd(
    model: str,
    usage: TokenUsage,
    *,
    settings: Settings | None = None,
) -> CostBreakdown:
    """Calculate USD cost using Decimal arithmetic. Unknown models return pricing_known=False."""
    pricing = get_model_pricing(model, settings=settings)
    if pricing is None:
        return CostBreakdown(
            model=model,
            input_cost_usd=0.0,
            output_cost_usd=0.0,
            total_cost_usd=0.0,
            pricing_known=False,
        )

    cached = min(max(0, usage.cached_tokens), max(0, usage.input_tokens))
    uncached = max(0, usage.input_tokens - cached)

    input_rate = Decimal(str(pricing.input_per_1m_usd))
    cached_rate = (
        Decimal(str(pricing.cached_input_per_1m_usd))
        if pricing.cached_input_per_1m_usd is not None
        else input_rate
    )
    output_rate = Decimal(str(pricing.output_per_1m_usd))

    input_cost = (
        (Decimal(uncached) * input_rate) + (Decimal(cached) * cached_rate)
    ) / _ONE_MILLION
    output_cost = (Decimal(max(0, usage.output_tokens)) * output_rate) / _ONE_MILLION
    total_cost = input_cost + output_cost

    return CostBreakdown(
        model=model,
        input_cost_usd=_quantize_usd(input_cost),
        output_cost_usd=_quantize_usd(output_cost),
        total_cost_usd=_quantize_usd(total_cost),
        pricing_known=True,
    )
