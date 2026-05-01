"""Unit tests for the eval harness (no live LLM calls)."""

from __future__ import annotations

from eval.eval_prompts import EVAL_PROMPTS
from eval.run_eval import CaseResult, _render_markdown, _summarize


def _case(
    id_: str,
    winner: str = "optimized",
    *,
    tokens_orig: int = 100,
    tokens_opt: int | None = 50,
    error: str | None = None,
) -> CaseResult:
    return CaseResult(
        id=id_,
        category="vague",
        intent_summary="test intent",
        original_prompt="orig",
        optimized_prompt="opt" if tokens_opt is not None else None,
        verdict="OPTIMIZED" if tokens_opt is not None else "OPTIMAL_NO_CHANGES",
        tokens_original=tokens_orig,
        tokens_optimized=tokens_opt,
        output_original="A",
        output_optimized="B",
        winner=winner,  # type: ignore[arg-type]
        judge_confidence="high",
        judge_reasoning="test",
        error=error,
        elapsed_seconds=1.0,
    )


def test_eval_prompts_have_required_fields():
    for p in EVAL_PROMPTS:
        assert p.id and isinstance(p.id, str)
        assert p.category in {"vague", "bloated", "specific", "edge", "code"}
        assert p.intent_summary and len(p.intent_summary) > 10
        assert p.prompt and isinstance(p.prompt, str)


def test_eval_prompt_ids_unique():
    ids = [p.id for p in EVAL_PROMPTS]
    assert len(ids) == len(set(ids)), "duplicate eval prompt ids"


def test_summarize_basic_counts():
    results = [
        _case("a", "optimized"),
        _case("b", "optimized"),
        _case("c", "original"),
        _case("d", "tie"),
        _case("e", "skipped", tokens_opt=None),
    ]
    s = _summarize(results)
    assert s["total"] == 5
    assert s["judged"] == 4  # skipped excluded
    assert s["wins_optimized"] == 2
    assert s["wins_original"] == 1
    assert s["ties"] == 1
    assert s["skipped"] == 1
    assert abs(s["win_rate_optimized"] - 0.5) < 1e-9


def test_summarize_avg_token_delta():
    # Three cases with deltas of -50, -30, +10 → avg = -23.33
    results = [
        _case("a", "optimized", tokens_orig=100, tokens_opt=50),
        _case("b", "optimized", tokens_orig=100, tokens_opt=70),
        _case("c", "original", tokens_orig=100, tokens_opt=110),
    ]
    s = _summarize(results)
    assert abs(s["avg_token_delta"] - (-50 + -30 + 10) / 3) < 1e-9


def test_summarize_empty_inputs_are_safe():
    s = _summarize([])
    assert s == {
        "total": 0,
        "judged": 0,
        "wins_optimized": 0,
        "wins_original": 0,
        "ties": 0,
        "skipped": 0,
        "win_rate_optimized": 0.0,
        "avg_token_delta": 0.0,
    }


def test_render_markdown_includes_summary_and_cases():
    results = [_case("foo", "optimized"), _case("bar", "tie")]
    summary = _summarize(results)

    class FakeArgs:
        model = "gemini-2.5-flash"
        executor_model = "gemini-2.5-flash"
        judge_model = "gemini-2.5-flash"

    md = _render_markdown(results, summary, FakeArgs())
    assert "# Prompt Optimizer Eval Report" in md
    assert "## Summary" in md
    assert "Optimized win-rate" in md
    assert "`foo`" in md
    assert "`bar`" in md
    assert "winner: **optimized**" in md
    assert "winner: **tie**" in md
