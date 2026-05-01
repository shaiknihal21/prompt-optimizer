"""Provider abstraction over Gemini (default, free) and Anthropic (premium).

Both providers are constrained to emit JSON matching OPTIMIZER_OUTPUT_SCHEMA
via their native structured-output features. The same OptimizerOutput
Pydantic model validates both responses, so the rest of the app is
provider-agnostic.

Public surface:
    optimize(input_prompt, *, provider, model, api_key, strict_mode) -> OptimizationResult
    count_tokens(text, *, provider, model, api_key) -> int
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from optimizer.output_schema import (
    OPTIMIZER_OUTPUT_SCHEMA,
    OPTIMIZER_VERSION,
    OptimizerOutput,
    display_score_from_sub_scores,
)
from optimizer.pricing import estimate_cost_usd

Provider = Literal["gemini", "anthropic"]

SPEC_PATH = Path(__file__).parent / "spec_v2.md"
SYSTEM_PROMPT = SPEC_PATH.read_text(encoding="utf-8")

STRICT_MODE_SUFFIX = (
    "\n\n<strict_mode>\n"
    "Be unforgiving. Treat the prompt as if it will ship to production "
    "immediately. Only excellence earns a 4 or 5 in any sub-score. "
    "Average first-draft prompts deserve 1-2.\n"
    "</strict_mode>"
)


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------


@dataclass
class OptimizationResult:
    """Validated optimizer output enriched with runtime-computed metrics."""

    output: OptimizerOutput
    display_score: float
    optimized_display_score: float | None
    original_token_count: int
    optimized_token_count: int | None
    cost_usd: float
    grader_label: str | None = None  # e.g. "claude-sonnet-4-6" if cross-graded; None if self


class OptimizerError(Exception):
    """Base class for friendly, user-facing errors from the client."""


class InvalidAPIKeyError(OptimizerError):
    pass


class RateLimitError(OptimizerError):
    pass


class SchemaViolationError(OptimizerError):
    pass


class ProviderUnavailableError(OptimizerError):
    pass


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


def optimize(
    input_prompt: str,
    *,
    provider: Provider,
    model: str,
    api_key: str,
    strict_mode: bool = False,
    grader_provider: Provider | None = None,
    grader_model: str | None = None,
    grader_api_key: str | None = None,
) -> OptimizationResult:
    """Run the optimizer end-to-end and return a validated, enriched result."""
    if not input_prompt.strip():
        raise OptimizerError("Please enter a prompt to optimize.")
    if not api_key:
        raise InvalidAPIKeyError(
            "No API key provided. Add one in the sidebar."
        )

    system_prompt = SYSTEM_PROMPT
    if strict_mode:
        system_prompt = system_prompt + STRICT_MODE_SUFFIX

    wrapped_user = (
        f"<user_prompt_to_analyze>\n{input_prompt}\n</user_prompt_to_analyze>"
    )

    if provider == "gemini":
        raw = _call_gemini(
            system_prompt=system_prompt,
            user_message=wrapped_user,
            model=model,
            api_key=api_key,
        )
    elif provider == "anthropic":
        raw = _call_anthropic(
            system_prompt=system_prompt,
            user_message=wrapped_user,
            model=model,
            api_key=api_key,
        )
    else:
        raise OptimizerError(f"Unknown provider: {provider}")

    try:
        output = OptimizerOutput.model_validate(raw)
    except ValidationError as e:
        raise SchemaViolationError(
            "The model returned a response that did not match the expected "
            f"schema. Try again or switch models. Details: {e.errors()[:3]}"
        ) from e

    if output.optimizer_version != OPTIMIZER_VERSION:
        raise SchemaViolationError(
            f"Unexpected optimizer_version: {output.optimizer_version!r}"
        )

    original_tokens = count_tokens(
        input_prompt, provider=provider, model=model, api_key=api_key
    )
    optimized_tokens: int | None = None
    if output.optimized_prompt is not None:
        optimized_tokens = count_tokens(
            output.optimized_prompt,
            provider=provider,
            model=model,
            api_key=api_key,
        )

    cost = estimate_cost_usd(
        model=model,
        input_tokens=original_tokens,
        output_tokens=None,  # actual API output tokens not exposed uniformly; estimate
    )

    grader_label: str | None = None
    if (
        output.verdict == "OPTIMIZED"
        and output.optimized_prompt is not None
        and grader_provider is not None
        and grader_model is not None
        and grader_api_key
    ):
        try:
            cross_scores = _cross_grade(
                original=input_prompt,
                optimized=output.optimized_prompt,
                provider=grader_provider,
                model=grader_model,
                api_key=grader_api_key,
            )
            output.optimized_sub_scores = cross_scores
            grader_label = f"{grader_provider}:{grader_model}"
            cost += estimate_cost_usd(
                model=grader_model,
                input_tokens=original_tokens
                + (optimized_tokens or 0)
                + 200,  # rubric tokens
                output_tokens=120,  # small JSON
            )
        except OptimizerError:
            # Cross-grading is best-effort. If it fails, fall back to self-grade.
            grader_label = None

    optimized_display = (
        display_score_from_sub_scores(output.optimized_sub_scores)
        if output.optimized_sub_scores is not None
        else None
    )

    return OptimizationResult(
        output=output,
        display_score=display_score_from_sub_scores(output.sub_scores),
        optimized_display_score=optimized_display,
        original_token_count=original_tokens,
        optimized_token_count=optimized_tokens,
        cost_usd=cost,
        grader_label=grader_label,
    )


# ---------------------------------------------------------------------------
# Cross-model grading (kills self-grading bias)
# ---------------------------------------------------------------------------


GRADER_SYSTEM_PROMPT = """\
You are an independent prompt-quality grader. Your only job is to score two prompts using a strict rubric.

You will receive an ORIGINAL prompt and an OPTIMIZED prompt (its rewrite). Score the OPTIMIZED one only. You do NOT know who wrote the rewrite, what their reasoning was, or what changes they made. Be unbiased and strict.

<rubric>
Score each sub-criterion 1-5. Be unforgiving. Average prompts deserve 2-3, not 4. A 5 means production-ready and rare.

clarity:
1: Severely flawed - the goal is unintelligible or contradictory.
2: Multiple sentences are ambiguous; the model would frequently misinterpret.
3: One or two ambiguous phrases; model would mostly understand.
4: One minor wording refinement remains.
5: Every instruction unambiguous; no rewording would help.

specificity:
1: No concrete details, format, examples, or constraints.
2: Vague verbs ("improve", "make better") with no measurable criteria.
3: Some concrete details, but key parameters left to the model's guess.
4: Most decisions pinned down; only minor specifics could be added.
5: Every relevant detail (format, length, style, audience) is explicit.

completeness:
1: Critical context missing; model could not produce usable response.
2: Significant context gaps the model would have to invent around.
3: Main context present; one or two helpful pieces missing.
4: Context comprehensive; only edge cases underspecified.
5: Every piece of context the model needs is included.

concision:
1: Extremely verbose; >50% of tokens are filler or repetition.
2: 30-50% filler/redundancy.
3: 15-30% filler.
4: Tight; under 15% removable content.
5: Every token earns its place.

estimated_reliability:
Forecast of how consistently this prompt would produce intended output.
1: Output would vary wildly run-to-run.
2: Frequent off-target outputs.
3: Mostly correct but with regular drift.
4: Consistent; occasional minor drift.
5: Highly deterministic; output reliably matches intent.
</rubric>

Emit ONLY a JSON object with this exact shape (no other text):
{
  "clarity": <1-5>,
  "specificity": <1-5>,
  "completeness": <1-5>,
  "concision": <1-5>,
  "estimated_reliability": <1-5>
}
"""


_GRADER_OUTPUT_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "clarity",
        "specificity",
        "completeness",
        "concision",
        "estimated_reliability",
    ],
    "properties": {
        "clarity": {"type": "integer", "minimum": 1, "maximum": 5},
        "specificity": {"type": "integer", "minimum": 1, "maximum": 5},
        "completeness": {"type": "integer", "minimum": 1, "maximum": 5},
        "concision": {"type": "integer", "minimum": 1, "maximum": 5},
        "estimated_reliability": {"type": "integer", "minimum": 1, "maximum": 5},
    },
}


def _cross_grade(
    *,
    original: str,
    optimized: str,
    provider: Provider,
    model: str,
    api_key: str,
):
    """Independent second-opinion grading of the optimized prompt.

    Returns a SubScores instance. Raises OptimizerError on failure - caller
    decides whether to fall back to self-grading.
    """
    from optimizer.output_schema import SubScores

    user_msg = (
        "<original_prompt>\n"
        f"{original}\n"
        "</original_prompt>\n\n"
        "<optimized_prompt>\n"
        f"{optimized}\n"
        "</optimized_prompt>\n\n"
        "Score the OPTIMIZED prompt only, using the rubric. JSON only."
    )

    if provider == "gemini":
        try:
            from google import genai
            from google.genai import types
        except ImportError as e:
            raise ProviderUnavailableError(
                "google-genai SDK not installed."
            ) from e
        try:
            client = genai.Client(api_key=api_key)
            config = types.GenerateContentConfig(
                system_instruction=GRADER_SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=_gemini_schema(_GRADER_OUTPUT_SCHEMA),
                temperature=0.1,
            )
            response = client.models.generate_content(
                model=model,
                contents=user_msg,
                config=config,
            )
        except Exception as e:
            _raise_friendly(e)
            raise
        text = (response.text or "").strip()
    elif provider == "anthropic":
        try:
            import anthropic
        except ImportError as e:
            raise ProviderUnavailableError(
                "anthropic SDK not installed."
            ) from e
        try:
            client = anthropic.Anthropic(api_key=api_key)
            message = client.messages.create(
                model=model,
                max_tokens=512,
                system=GRADER_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_msg}],
            )
            text = ""
            for block in message.content:
                if getattr(block, "type", None) == "text":
                    text = block.text
                    break
        except Exception as e:
            _raise_friendly(e)
            raise
    else:
        raise OptimizerError(f"Unknown grader provider: {provider}")

    try:
        scores_dict = json.loads(text)
    except json.JSONDecodeError as e:
        raise SchemaViolationError(
            f"Grader returned non-JSON. First 200 chars: {text[:200]!r}"
        ) from e
    try:
        return SubScores.model_validate(scores_dict)
    except ValidationError as e:
        raise SchemaViolationError(
            f"Grader output failed validation: {e.errors()[:2]}"
        ) from e


def count_tokens(
    text: str, *, provider: Provider, model: str, api_key: str
) -> int:
    """Count tokens for `text` using the provider's native tokenizer."""
    if not text:
        return 0
    if provider == "gemini":
        return _count_tokens_gemini(text, model=model, api_key=api_key)
    if provider == "anthropic":
        return _count_tokens_anthropic(text, model=model, api_key=api_key)
    raise OptimizerError(f"Unknown provider: {provider}")


# ---------------------------------------------------------------------------
# Gemini implementation
# ---------------------------------------------------------------------------


_GEMINI_UNSUPPORTED_KEYS = frozenset({"additionalProperties", "$schema", "$id"})


def _gemini_schema(schema: dict) -> dict:
    """Convert our JSON Schema to Gemini-compatible form.

    Gemini's responseSchema uses OpenAPI 3.0-flavor JSON Schema, which:
      - does not accept type arrays like ["string", "null"]; use nullable: true
      - rejects additionalProperties as an unknown field (must strip)
      - rejects $schema / $id metadata
    """
    if isinstance(schema, dict):
        out: dict[str, Any] = {}
        for k, v in schema.items():
            if k in _GEMINI_UNSUPPORTED_KEYS:
                continue
            if k == "type" and isinstance(v, list):
                non_null = [t for t in v if t != "null"]
                out["type"] = non_null[0] if non_null else "string"
                if "null" in v:
                    out["nullable"] = True
            else:
                out[k] = _gemini_schema(v)
        return out
    if isinstance(schema, list):
        return [_gemini_schema(item) for item in schema]
    return schema


def _call_gemini(
    *, system_prompt: str, user_message: str, model: str, api_key: str
) -> dict:
    try:
        from google import genai
        from google.genai import types
    except ImportError as e:
        raise ProviderUnavailableError(
            "google-genai SDK not installed. Run: pip install google-genai"
        ) from e

    try:
        client = genai.Client(api_key=api_key)
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_schema=_gemini_schema(OPTIMIZER_OUTPUT_SCHEMA),
            temperature=0.2,  # low temp for grading consistency
        )
        response = client.models.generate_content(
            model=model,
            contents=user_message,
            config=config,
        )
    except Exception as e:
        _raise_friendly(e)
        raise  # unreachable; satisfies type checker

    text = (response.text or "").strip()
    if not text:
        raise SchemaViolationError(
            "Gemini returned empty content. Try again or switch models."
        )
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise SchemaViolationError(
            f"Gemini returned non-JSON content. First 200 chars: {text[:200]!r}"
        ) from e


def _count_tokens_gemini(text: str, *, model: str, api_key: str) -> int:
    try:
        from google import genai
    except ImportError:
        return _approx_token_count(text)
    try:
        client = genai.Client(api_key=api_key)
        response = client.models.count_tokens(model=model, contents=text)
        return int(response.total_tokens or 0)
    except Exception:
        return _approx_token_count(text)


# ---------------------------------------------------------------------------
# Anthropic implementation
# ---------------------------------------------------------------------------


def _call_anthropic(
    *, system_prompt: str, user_message: str, model: str, api_key: str
) -> dict:
    try:
        import anthropic
    except ImportError as e:
        raise ProviderUnavailableError(
            "anthropic SDK not installed. Run: pip install anthropic"
        ) from e

    client = anthropic.Anthropic(api_key=api_key)

    # Primary path: structured outputs via output_config.format.
    try:
        message = client.messages.create(
            model=model,
            max_tokens=8192,
            system=system_prompt,
            messages=[{"role": "user", "content": user_message}],
            extra_body={
                "output_config": {
                    "format": {
                        "type": "json_schema",
                        "schema": OPTIMIZER_OUTPUT_SCHEMA,
                    }
                }
            },
        )
        for block in message.content:
            if getattr(block, "type", None) == "text":
                return json.loads(block.text)
        raise SchemaViolationError(
            "Anthropic returned no text content."
        )
    except anthropic.APIStatusError as e:
        # If output_config is not supported by this account/model/SDK, fall
        # back to forced tool use with the same schema.
        if e.status_code in (400, 404, 422):
            return _call_anthropic_tool_fallback(
                client=client,
                system_prompt=system_prompt,
                user_message=user_message,
                model=model,
            )
        _raise_friendly(e)
        raise
    except Exception as e:
        _raise_friendly(e)
        raise


def _call_anthropic_tool_fallback(
    *,
    client: Any,
    system_prompt: str,
    user_message: str,
    model: str,
) -> dict:
    """Forced tool use with input_schema = OPTIMIZER_OUTPUT_SCHEMA.

    This is the documented Anthropic pattern for guaranteed JSON when
    output_config is not available.
    """
    import anthropic

    tool = {
        "name": "submit_optimization",
        "description": (
            "Submit the prompt-optimizer analysis. The input must conform "
            "exactly to the OptimizerOutput schema."
        ),
        "input_schema": OPTIMIZER_OUTPUT_SCHEMA,
    }
    try:
        message = client.messages.create(
            model=model,
            max_tokens=8192,
            system=system_prompt,
            tools=[tool],
            tool_choice={"type": "tool", "name": "submit_optimization"},
            messages=[{"role": "user", "content": user_message}],
        )
    except anthropic.APIStatusError as e:
        _raise_friendly(e)
        raise

    for block in message.content:
        if getattr(block, "type", None) == "tool_use":
            return dict(block.input)
    raise SchemaViolationError(
        "Anthropic tool-use fallback did not return a tool_use block."
    )


def _count_tokens_anthropic(text: str, *, model: str, api_key: str) -> int:
    try:
        import anthropic
    except ImportError:
        return _approx_token_count(text)
    try:
        client = anthropic.Anthropic(api_key=api_key)
        result = client.messages.count_tokens(
            model=model,
            messages=[{"role": "user", "content": text}],
        )
        return int(result.input_tokens)
    except Exception:
        return _approx_token_count(text)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _raise_friendly(e: Exception) -> None:
    """Translate provider exceptions into user-facing OptimizerError subclasses."""
    msg = str(e)
    status = getattr(e, "status_code", None) or getattr(e, "code", None)
    lower = msg.lower()

    if status == 401 or "unauthorized" in lower or "api key" in lower or "api_key" in lower:
        raise InvalidAPIKeyError(
            "Invalid API key. Check the key in the sidebar and try again."
        ) from e
    if status == 429 or "rate limit" in lower or "quota" in lower or "resource_exhausted" in lower:
        raise RateLimitError(
            "Rate limit hit. Wait a few seconds and retry, or switch models."
        ) from e
    if status == 400 or "invalid" in lower:
        raise SchemaViolationError(
            f"Provider rejected the request: {msg}"
        ) from e
    raise OptimizerError(f"Provider error: {msg}") from e


def _approx_token_count(text: str) -> int:
    """Rough fallback when the tokenizer call fails. ~4 chars per token."""
    return max(1, len(text) // 4)
