"""Per-model pricing constants and cost estimation.

Prices are USD per 1 million tokens (input / output). Sourced from each
provider's public pricing page; treat as approximate. The session-total
counter in the UI uses ACTUAL post-run token counts as the source of truth -
these constants are only for the pre-flight estimate.

Gemini 2.5 Flash: free tier exists. We mark cost as 0 in the free tier
column; the FREE_TIER_NOTE explains the caveat.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelPricing:
    provider: str
    model: str
    input_per_mtok_usd: float
    output_per_mtok_usd: float
    free_tier_note: str | None = None


# Approximate; refresh against provider pricing pages periodically.
PRICING: dict[str, ModelPricing] = {
    "gemini-2.5-flash": ModelPricing(
        provider="gemini",
        model="gemini-2.5-flash",
        input_per_mtok_usd=0.0,
        output_per_mtok_usd=0.0,
        free_tier_note="Free tier: tight daily cap (~20-50 req/day). Hit limit -> try Flash-Lite or 2.0 Flash.",
    ),
    "gemini-2.5-flash-lite": ModelPricing(
        provider="gemini",
        model="gemini-2.5-flash-lite",
        input_per_mtok_usd=0.0,
        output_per_mtok_usd=0.0,
        free_tier_note="Free tier: more generous daily cap than 2.5 Flash. Slightly lower quality.",
    ),
    "gemini-2.0-flash": ModelPricing(
        provider="gemini",
        model="gemini-2.0-flash",
        input_per_mtok_usd=0.0,
        output_per_mtok_usd=0.0,
        free_tier_note="Free tier: separate quota bucket from 2.5 Flash. Older but reliable.",
    ),
    "gemini-2.5-pro": ModelPricing(
        provider="gemini",
        model="gemini-2.5-pro",
        input_per_mtok_usd=1.25,
        output_per_mtok_usd=10.0,
        free_tier_note="Limited free tier; check Google AI Studio for current quotas.",
    ),
    "claude-opus-4-7": ModelPricing(
        provider="anthropic",
        model="claude-opus-4-7",
        input_per_mtok_usd=15.0,
        output_per_mtok_usd=75.0,
    ),
    "claude-sonnet-4-6": ModelPricing(
        provider="anthropic",
        model="claude-sonnet-4-6",
        input_per_mtok_usd=3.0,
        output_per_mtok_usd=15.0,
    ),
}

# Heuristic: a single optimization typically produces 1500-3000 output tokens
# (sub_scores + 3-6 issues + optimized_prompt + rationale + suggestions).
# Used for pre-flight estimate when actual output is not yet known.
# Adaptive thinking can push this 1.5-3x higher on hard prompts.
ESTIMATED_OUTPUT_TOKENS = 2000


def estimate_cost_usd(
    *,
    model: str,
    input_tokens: int,
    output_tokens: int | None = None,
) -> float:
    """Cost in USD. If output_tokens is None, use ESTIMATED_OUTPUT_TOKENS."""
    pricing = PRICING.get(model)
    if pricing is None:
        return 0.0
    out = output_tokens if output_tokens is not None else ESTIMATED_OUTPUT_TOKENS
    return (
        input_tokens * pricing.input_per_mtok_usd / 1_000_000
        + out * pricing.output_per_mtok_usd / 1_000_000
    )


def format_cost(usd: float) -> str:
    """Human-friendly USD string. Free shows '$0.00 (free quota)'."""
    if usd == 0.0:
        return "$0.00 (free quota)"
    if usd < 0.01:
        return f"${usd:.4f}"
    return f"${usd:.3f}"
