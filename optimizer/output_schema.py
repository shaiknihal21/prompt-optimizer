"""OptimizerOutput contract.

This is the single source of truth for the optimizer's response shape.
Both providers (Gemini, Anthropic) are constrained to emit JSON matching
OPTIMIZER_OUTPUT_SCHEMA, and the response is validated by OptimizerOutput
(Pydantic) before reaching the UI.

The displayed 0-10 score is computed in Python from sub_scores, NOT emitted
by the model. This guarantees identical sub_scores produce identical scores
across runs.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, conint

OPTIMIZER_VERSION = "2.0.0"


Severity = Literal["high", "medium", "low"]
Confidence = Literal["high", "medium", "low"]
Verdict = Literal[
    "OPTIMIZED",
    "OPTIMAL_NO_CHANGES",
    "CANNOT_OPTIMIZE_INTENT_UNCLEAR",
    "REFUSED_NOT_A_PROMPT",
    "REFUSED_MALICIOUS_INPUT",
]
ScoreInt = Annotated[int, Field(ge=1, le=5)]


class SubScores(BaseModel):
    model_config = {"extra": "forbid"}

    clarity: ScoreInt
    specificity: ScoreInt
    completeness: ScoreInt
    concision: ScoreInt
    estimated_reliability: ScoreInt

    def sum(self) -> int:
        return (
            self.clarity
            + self.specificity
            + self.completeness
            + self.concision
            + self.estimated_reliability
        )


class Issue(BaseModel):
    model_config = {"extra": "forbid"}

    text: str
    quoted_source: str | None
    severity: Severity
    confidence: Confidence


class RationaleEntry(BaseModel):
    model_config = {"extra": "forbid"}

    change: str
    reason: str
    preserves_intent: Literal[True]


class Suggestion(BaseModel):
    model_config = {"extra": "forbid"}

    text: str
    confidence: Confidence


class OptimizerOutput(BaseModel):
    """The validated, typed response from the optimizer LLM call."""

    model_config = {"extra": "forbid"}

    optimizer_version: Literal["2.0.0"]
    verdict: Verdict
    sub_scores: SubScores
    optimized_sub_scores: SubScores | None
    issues: list[Issue]
    gaps: list[str]
    optimized_prompt: str | None
    optimization_rationale: list[RationaleEntry]
    suggestions: list[Suggestion]
    notes: str

    @property
    def display_score(self) -> float:
        """Deterministic 0-10 score computed from sub_scores."""
        return display_score_from_sub_scores(self.sub_scores)

    @property
    def optimized_display_score(self) -> float | None:
        """Deterministic 0-10 score for the optimized prompt, if scored."""
        if self.optimized_sub_scores is None:
            return None
        return display_score_from_sub_scores(self.optimized_sub_scores)


def display_score_from_sub_scores(sub_scores: SubScores) -> float:
    """Map sub-score sum (5-25) to a 0-10 display value, rounded to 1dp.

    Pure function exposed separately so tests can verify the math without
    constructing a full OptimizerOutput.
    """
    return round(sub_scores.sum() * 10 / 25, 1)


# JSON Schema dict suitable for both Gemini's responseSchema and Anthropic's
# output_config.format. Hand-written rather than auto-generated so we can keep
# it minimal and avoid Pydantic's discriminator/$defs noise that some
# providers' constrained-decoders reject.
_SUB_SCORES_SCHEMA: dict = {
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

OPTIMIZER_OUTPUT_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "optimizer_version",
        "verdict",
        "sub_scores",
        "optimized_sub_scores",
        "issues",
        "gaps",
        "optimized_prompt",
        "optimization_rationale",
        "suggestions",
        "notes",
    ],
    "properties": {
        "optimizer_version": {"type": "string", "enum": ["2.0.0"]},
        "verdict": {
            "type": "string",
            "enum": [
                "OPTIMIZED",
                "OPTIMAL_NO_CHANGES",
                "CANNOT_OPTIMIZE_INTENT_UNCLEAR",
                "REFUSED_NOT_A_PROMPT",
                "REFUSED_MALICIOUS_INPUT",
            ],
        },
        "sub_scores": _SUB_SCORES_SCHEMA,
        "optimized_sub_scores": {
            **_SUB_SCORES_SCHEMA,
            "type": ["object", "null"],
        },
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "quoted_source", "severity", "confidence"],
                "properties": {
                    "text": {"type": "string"},
                    "quoted_source": {"type": ["string", "null"]},
                    "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                },
            },
        },
        "gaps": {"type": "array", "items": {"type": "string"}},
        "optimized_prompt": {"type": ["string", "null"]},
        "optimization_rationale": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["change", "reason", "preserves_intent"],
                "properties": {
                    "change": {"type": "string"},
                    "reason": {"type": "string"},
                    "preserves_intent": {"type": "boolean"},
                },
            },
        },
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "confidence"],
                "properties": {
                    "text": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                },
            },
        },
        "notes": {"type": "string"},
    },
}
