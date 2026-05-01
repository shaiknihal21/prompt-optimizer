"""Pydantic round-trip and rejection tests for OptimizerOutput."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from optimizer.output_schema import (
    OPTIMIZER_OUTPUT_SCHEMA,
    OPTIMIZER_VERSION,
    OptimizerOutput,
    SubScores,
)


def _valid_optimized_payload() -> dict:
    return {
        "optimizer_version": "2.0.0",
        "verdict": "OPTIMIZED",
        "sub_scores": {
            "clarity": 2,
            "specificity": 1,
            "completeness": 1,
            "concision": 4,
            "estimated_reliability": 1,
        },
        "optimized_sub_scores": {
            "clarity": 2,
            "specificity": 1,
            "completeness": 1,
            "concision": 5,
            "estimated_reliability": 1,
        },
        "issues": [
            {
                "text": "No audience specified.",
                "quoted_source": "write a blog post about AI",
                "severity": "high",
                "confidence": "high",
            }
        ],
        "gaps": [],
        "optimized_prompt": "Write a 700-word blog post for...",
        "optimization_rationale": [
            {
                "change": "Added explicit audience.",
                "reason": "Removes ambiguity.",
                "preserves_intent": True,
            }
        ],
        "suggestions": [
            {"text": "Add a tone example.", "confidence": "high"}
        ],
        "notes": "",
    }


def test_round_trip_optimized() -> None:
    payload = _valid_optimized_payload()
    out = OptimizerOutput.model_validate(payload)
    assert out.verdict == "OPTIMIZED"
    assert out.optimizer_version == OPTIMIZER_VERSION
    assert out.optimized_prompt is not None
    # round-trip dump should be JSON-serializable
    json.dumps(out.model_dump())


def test_optimal_no_changes_allows_null_optimized_prompt() -> None:
    payload = _valid_optimized_payload()
    payload["verdict"] = "OPTIMAL_NO_CHANGES"
    payload["optimized_prompt"] = None
    payload["optimized_sub_scores"] = None
    payload["optimization_rationale"] = []
    out = OptimizerOutput.model_validate(payload)
    assert out.optimized_prompt is None
    assert out.optimized_sub_scores is None
    assert out.optimized_display_score is None


def test_optimized_sub_scores_round_trip() -> None:
    payload = _valid_optimized_payload()
    out = OptimizerOutput.model_validate(payload)
    assert out.optimized_sub_scores is not None
    assert out.optimized_sub_scores.concision == 5
    assert out.optimized_display_score is not None
    assert out.optimized_display_score >= out.display_score


def test_sub_score_out_of_range_rejected() -> None:
    payload = _valid_optimized_payload()
    payload["sub_scores"]["clarity"] = 6
    with pytest.raises(ValidationError):
        OptimizerOutput.model_validate(payload)


def test_unknown_verdict_rejected() -> None:
    payload = _valid_optimized_payload()
    payload["verdict"] = "GOOD_ENOUGH"
    with pytest.raises(ValidationError):
        OptimizerOutput.model_validate(payload)


def test_extra_field_rejected() -> None:
    payload = _valid_optimized_payload()
    payload["surprise"] = "extra"
    with pytest.raises(ValidationError):
        OptimizerOutput.model_validate(payload)


def test_preserves_intent_must_be_true() -> None:
    payload = _valid_optimized_payload()
    payload["optimization_rationale"][0]["preserves_intent"] = False
    with pytest.raises(ValidationError):
        OptimizerOutput.model_validate(payload)


def test_quoted_source_can_be_null() -> None:
    payload = _valid_optimized_payload()
    payload["issues"][0]["quoted_source"] = None
    out = OptimizerOutput.model_validate(payload)
    assert out.issues[0].quoted_source is None


def test_json_schema_matches_pydantic_required_fields() -> None:
    """Sanity: the hand-written JSON Schema keeps the same required fields."""
    schema_required = set(OPTIMIZER_OUTPUT_SCHEMA["required"])
    pydantic_fields = set(OptimizerOutput.model_fields.keys())
    assert schema_required == pydantic_fields


def test_sub_scores_sum() -> None:
    s = SubScores(
        clarity=3,
        specificity=3,
        completeness=3,
        concision=3,
        estimated_reliability=3,
    )
    assert s.sum() == 15
