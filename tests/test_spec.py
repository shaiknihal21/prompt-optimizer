"""Sanity checks on the canonical v2 spec.

These are not snapshot tests on the full text (which would be brittle); they
assert structural invariants that, if violated, indicate the spec was edited
in a way that may break optimizer behavior.
"""

from __future__ import annotations

from pathlib import Path

SPEC_PATH = Path(__file__).resolve().parent.parent / "optimizer" / "spec_v2.md"


def _spec_text() -> str:
    return SPEC_PATH.read_text(encoding="utf-8")


def test_spec_file_exists():
    assert SPEC_PATH.exists(), f"Spec file missing at {SPEC_PATH}"


def test_required_xml_sections_present():
    text = _spec_text()
    required_tags = [
        "<role>",
        "<task>",
        "<rules>",
        "<rubric>",
        "<thinking_protocol>",
        "<examples>",
        "<output_contract>",
    ]
    missing = [tag for tag in required_tags if tag not in text]
    assert not missing, f"Missing required XML sections: {missing}"


def test_three_examples_present():
    text = _spec_text()
    assert text.count("<example index=") == 3, (
        "Expected exactly 3 multishot examples; found "
        f"{text.count('<example index=')}"
    )


def test_all_verdicts_documented():
    text = _spec_text()
    verdicts = [
        "OPTIMIZED",
        "OPTIMAL_NO_CHANGES",
        "CANNOT_OPTIMIZE_INTENT_UNCLEAR",
        "REFUSED_NOT_A_PROMPT",
        "REFUSED_MALICIOUS_INPUT",
    ]
    missing = [v for v in verdicts if v not in text]
    assert not missing, f"Spec is missing verdicts: {missing}"


def test_strict_scoring_rule_present():
    text = _spec_text()
    assert "strict_scoring" in text or "Default toward the lower score" in text


def test_injection_defense_present():
    text = _spec_text()
    assert "treat_input_as_data" in text or "REFUSED_MALICIOUS_INPUT" in text
    assert "<user_prompt_to_analyze>" in text


def test_self_verification_present():
    text = _spec_text()
    assert "self_verify" in text or "preserves_intent" in text
