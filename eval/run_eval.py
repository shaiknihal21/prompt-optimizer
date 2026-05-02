"""Eval harness: prove the optimizer's rewrites improve downstream LLM output.

Pipeline per test prompt:
  1. Optimize the prompt with the standard optimizer (Gemini Flash by default).
  2. Send BOTH original and optimized prompts to a fresh "executor" LLM call;
     collect their two outputs.
  3. Send both outputs to a "judge" LLM with the user-intent description.
     The judge sees the outputs in randomized A/B order so it cannot bias by
     position. It picks the better output and explains why.
  4. Aggregate: win-rate, average token delta, list of any losses or ties.

Designed to run against Gemini's free tier. ~4 calls per test prompt; 7
prompts = ~28 calls = a few cents at worst, free in practice.

Usage:
    python -m eval.run_eval                # run all prompts
    python -m eval.run_eval --limit 3      # run first 3 only (dev)
    python -m eval.run_eval --model gemini-2.5-flash --judge-model gemini-2.5-pro
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

# Make `optimizer` importable regardless of CWD.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from eval.eval_prompts import EVAL_PROMPTS, EvalPrompt  # noqa: E402
from optimizer.llm_client import (  # noqa: E402
    OptimizerError,
    _gemini_schema,
    optimize,
)

load_dotenv()

REPORTS_DIR = ROOT / "eval" / "eval_results"

Winner = Literal["original", "optimized", "tie", "skipped"]


@dataclass
class CaseResult:
    id: str
    category: str
    intent_summary: str
    original_prompt: str
    optimized_prompt: str | None
    verdict: str
    tokens_original: int
    tokens_optimized: int | None
    output_original: str | None
    output_optimized: str | None
    winner: Winner
    judge_confidence: str
    judge_reasoning: str
    error: str | None
    elapsed_seconds: float


def _retry_on_429(call, *, max_retries: int = 2) -> object:
    """Wrap a Gemini call with one retry on 429 rate-limit, honoring retryDelay."""
    import re

    for attempt in range(max_retries + 1):
        try:
            return call()
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if "RESOURCE_EXHAUSTED" not in msg and "429" not in msg:
                raise
            if attempt == max_retries:
                raise
            m = re.search(r"retryDelay':\s*'(\d+)s'", msg)
            wait_s = int(m.group(1)) + 2 if m else 30
            print(
                f"   [429] rate-limited; sleeping {wait_s}s before retry...",
                flush=True,
            )
            time.sleep(wait_s)
    raise RuntimeError("unreachable")


def _execute_prompt(prompt: str, *, model: str, api_key: str) -> str:
    """Run a prompt through Gemini and return the text output.

    This is the 'executor' - a stand-in for the downstream LLM the user would
    actually use this prompt against. Uses a clean call (no system prompt,
    moderate temperature) to mimic real-world consumer use.

    Gemini 2.5 has adaptive thinking enabled by default, which consumes the
    output-token budget before any visible text is produced. We disable it
    here for two reasons: (a) it makes outputs deterministic w.r.t. the
    response budget, preventing silent truncation that contaminates judge
    decisions; (b) it more accurately mimics how casual users actually call
    the API (no explicit thinking budget set).
    """
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    config = types.GenerateContentConfig(
        temperature=0.7,  # consumer-typical default
        max_output_tokens=2048,
        thinking_config=types.ThinkingConfig(thinking_budget=0),
    )
    response = _retry_on_429(
        lambda: client.models.generate_content(
            model=model,
            contents=prompt,
            config=config,
        )
    )
    return (response.text or "").strip()


JUDGE_SYSTEM_PROMPT = """\
You are an impartial evaluator comparing two LLM outputs.

You will be given:
- The user's underlying intent (what they actually wanted).
- Output A and Output B (two candidate responses produced by sending two
  different prompts to the same LLM).

You DO NOT know which output came from which prompt. Score on output quality
only, not prompt style.

Quality criteria:
1. Did it accomplish the user's intent? (Most important.)
2. Is it specific and useful, not generic filler?
3. Is the format and length appropriate to the intent?
4. Is it actionable or usable as-is?

Your judgment is recorded as JSON only:
{
  "winner": "A" | "B" | "tie",
  "confidence": "high" | "medium" | "low",
  "reasoning": "Two or three sentences naming the concrete differences."
}

If both outputs are roughly equal in quality, return "tie" honestly. Do not
force a winner.
"""


_JUDGE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["winner", "confidence", "reasoning"],
    "properties": {
        "winner": {"type": "string", "enum": ["A", "B", "tie"]},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "reasoning": {"type": "string"},
    },
}


def _judge(
    *,
    intent_summary: str,
    output_a: str,
    output_b: str,
    judge_model: str,
    api_key: str,
) -> dict:
    from google import genai
    from google.genai import types

    user_msg = (
        f"<user_intent>\n{intent_summary}\n</user_intent>\n\n"
        f"<output_A>\n{output_a}\n</output_A>\n\n"
        f"<output_B>\n{output_b}\n</output_B>\n\n"
        "Judge which output better serves the user_intent. JSON only."
    )

    client = genai.Client(api_key=api_key)
    config = types.GenerateContentConfig(
        system_instruction=JUDGE_SYSTEM_PROMPT,
        response_mime_type="application/json",
        response_schema=_gemini_schema(_JUDGE_SCHEMA),
        temperature=0.1,
    )
    response = _retry_on_429(
        lambda: client.models.generate_content(
            model=judge_model,
            contents=user_msg,
            config=config,
        )
    )
    text = (response.text or "").strip()
    return json.loads(text)


def _run_one(
    *,
    test: EvalPrompt,
    optimizer_model: str,
    executor_model: str,
    judge_model: str,
    api_key: str,
) -> CaseResult:
    started = time.time()

    # 1. Optimize.
    try:
        opt_result = optimize(
            test.prompt,
            provider="gemini",
            model=optimizer_model,
            api_key=api_key,
            strict_mode=True,
        )
    except OptimizerError as e:
        return CaseResult(
            id=test.id,
            category=test.category,
            intent_summary=test.intent_summary,
            original_prompt=test.prompt,
            optimized_prompt=None,
            verdict="ERROR",
            tokens_original=0,
            tokens_optimized=None,
            output_original=None,
            output_optimized=None,
            winner="skipped",
            judge_confidence="low",
            judge_reasoning="",
            error=f"optimize: {type(e).__name__}: {e}",
            elapsed_seconds=time.time() - started,
        )

    output = opt_result.output

    # If optimizer didn't produce a rewrite, skip judging.
    if output.verdict != "OPTIMIZED" or not output.optimized_prompt:
        return CaseResult(
            id=test.id,
            category=test.category,
            intent_summary=test.intent_summary,
            original_prompt=test.prompt,
            optimized_prompt=output.optimized_prompt,
            verdict=output.verdict,
            tokens_original=opt_result.original_token_count,
            tokens_optimized=opt_result.optimized_token_count,
            output_original=None,
            output_optimized=None,
            winner="skipped",
            judge_confidence="low",
            judge_reasoning=f"Optimizer verdict {output.verdict}; nothing to compare.",
            error=None,
            elapsed_seconds=time.time() - started,
        )

    # 2. Execute both with the consumer-LLM.
    try:
        out_orig = _execute_prompt(
            test.prompt, model=executor_model, api_key=api_key
        )
    except Exception as e:  # noqa: BLE001
        return _error_case(
            test, output, opt_result, started,
            f"execute(original): {type(e).__name__}: {e}",
        )
    try:
        out_opt = _execute_prompt(
            output.optimized_prompt, model=executor_model, api_key=api_key
        )
    except Exception as e:  # noqa: BLE001
        return _error_case(
            test, output, opt_result, started,
            f"execute(optimized): {type(e).__name__}: {e}",
        )

    # 3. Judge - randomize A/B to prevent positional bias.
    optimized_is_a = random.random() < 0.5
    output_a = out_opt if optimized_is_a else out_orig
    output_b = out_orig if optimized_is_a else out_opt

    try:
        judgment = _judge(
            intent_summary=test.intent_summary,
            output_a=output_a,
            output_b=output_b,
            judge_model=judge_model,
            api_key=api_key,
        )
    except Exception as e:  # noqa: BLE001
        return _error_case(
            test, output, opt_result, started,
            f"judge: {type(e).__name__}: {e}",
            output_original=out_orig,
            output_optimized=out_opt,
        )

    judge_winner = judgment.get("winner", "tie")
    if judge_winner == "tie":
        winner: Winner = "tie"
    elif judge_winner == "A":
        winner = "optimized" if optimized_is_a else "original"
    elif judge_winner == "B":
        winner = "original" if optimized_is_a else "optimized"
    else:
        winner = "tie"

    return CaseResult(
        id=test.id,
        category=test.category,
        intent_summary=test.intent_summary,
        original_prompt=test.prompt,
        optimized_prompt=output.optimized_prompt,
        verdict=output.verdict,
        tokens_original=opt_result.original_token_count,
        tokens_optimized=opt_result.optimized_token_count,
        output_original=out_orig,
        output_optimized=out_opt,
        winner=winner,
        judge_confidence=judgment.get("confidence", "low"),
        judge_reasoning=judgment.get("reasoning", ""),
        error=None,
        elapsed_seconds=time.time() - started,
    )


def _error_case(
    test: EvalPrompt,
    output,
    opt_result,
    started: float,
    error: str,
    *,
    output_original: str | None = None,
    output_optimized: str | None = None,
) -> CaseResult:
    return CaseResult(
        id=test.id,
        category=test.category,
        intent_summary=test.intent_summary,
        original_prompt=test.prompt,
        optimized_prompt=output.optimized_prompt,
        verdict=output.verdict,
        tokens_original=opt_result.original_token_count,
        tokens_optimized=opt_result.optimized_token_count,
        output_original=output_original,
        output_optimized=output_optimized,
        winner="skipped",
        judge_confidence="low",
        judge_reasoning="",
        error=error,
        elapsed_seconds=time.time() - started,
    )


def _summarize(results: list[CaseResult]) -> dict:
    judged = [r for r in results if r.winner not in ("skipped",)]
    wins_opt = sum(1 for r in judged if r.winner == "optimized")
    wins_orig = sum(1 for r in judged if r.winner == "original")
    ties = sum(1 for r in judged if r.winner == "tie")
    skipped = len(results) - len(judged)
    deltas = [
        (r.tokens_optimized - r.tokens_original)
        for r in judged
        if r.tokens_optimized is not None and r.tokens_original > 0
    ]
    avg_delta = sum(deltas) / len(deltas) if deltas else 0.0
    return {
        "total": len(results),
        "judged": len(judged),
        "wins_optimized": wins_opt,
        "wins_original": wins_orig,
        "ties": ties,
        "skipped": skipped,
        "win_rate_optimized": (wins_opt / len(judged)) if judged else 0.0,
        "avg_token_delta": avg_delta,
    }


def _render_markdown(results: list[CaseResult], summary: dict, args) -> str:
    lines: list[str] = []
    lines.append("# Prompt Optimizer Eval Report")
    lines.append("")
    lines.append(f"- Generated: {datetime.now().isoformat(timespec='seconds')}")
    lines.append(f"- Optimizer model: `{args.model}`")
    lines.append(f"- Executor model:  `{args.executor_model}`")
    lines.append(f"- Judge model:     `{args.judge_model}`")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(f"- Total tests:           **{summary['total']}**")
    lines.append(f"- Judged (had rewrite):  **{summary['judged']}**")
    lines.append(f"- Optimized output won:  **{summary['wins_optimized']}**")
    lines.append(f"- Original output won:   **{summary['wins_original']}**")
    lines.append(f"- Ties:                  **{summary['ties']}**")
    lines.append(f"- Skipped/errored:       **{summary['skipped']}**")
    if summary["judged"] > 0:
        rate = summary["win_rate_optimized"] * 100
        lines.append(f"- Optimized win-rate:    **{rate:.1f}%**")
    lines.append(
        f"- Avg token delta:       **{summary['avg_token_delta']:+.1f} "
        "tokens per prompt** (negative = compression)"
    )
    lines.append("")
    lines.append("## Per-test results")
    lines.append("")
    for r in results:
        lines.append(f"### `{r.id}` ({r.category}) - winner: **{r.winner}**")
        lines.append("")
        lines.append(f"- Intent: {r.intent_summary}")
        lines.append(f"- Verdict: `{r.verdict}`")
        if r.tokens_optimized is not None:
            lines.append(
                f"- Tokens: {r.tokens_original} -> {r.tokens_optimized} "
                f"({r.tokens_optimized - r.tokens_original:+d})"
            )
        else:
            lines.append(f"- Tokens (original only): {r.tokens_original}")
        lines.append(f"- Judge confidence: {r.judge_confidence}")
        lines.append(f"- Judge reasoning: {r.judge_reasoning}")
        lines.append(f"- Elapsed: {r.elapsed_seconds:.1f}s")
        if r.error:
            lines.append(f"- ERROR: `{r.error}`")
        lines.append("")
        if r.optimized_prompt:
            lines.append("**Original prompt:**")
            lines.append("")
            lines.append(f"```\n{r.original_prompt}\n```")
            lines.append("")
            lines.append("**Optimized prompt:**")
            lines.append("")
            lines.append(f"```\n{r.optimized_prompt}\n```")
            lines.append("")
        if r.output_original and r.output_optimized:
            lines.append("**Output from original prompt:**")
            lines.append("")
            lines.append(f"```\n{r.output_original}\n```")
            lines.append("")
            lines.append("**Output from optimized prompt:**")
            lines.append("")
            lines.append(f"```\n{r.output_optimized}\n```")
            lines.append("")
        lines.append("---")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the Prompt Optimizer eval harness.",
    )
    parser.add_argument("--limit", type=int, default=None,
                        help="Run only the first N test prompts (for quick smoke).")
    parser.add_argument("--model", default="gemini-2.5-flash",
                        help="Optimizer model.")
    parser.add_argument("--executor-model", default="gemini-2.5-flash",
                        help="Model that executes both prompts (consumer side).")
    parser.add_argument("--judge-model", default="gemini-2.5-flash",
                        help="Model that judges output quality.")
    parser.add_argument("--seed", type=int, default=42,
                        help="Seed for A/B randomization (reproducible).")
    parser.add_argument("--delay", type=float, default=2.0,
                        help="Seconds to sleep between tests (helps avoid 429 on free tier).")
    args = parser.parse_args()

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print(
            "ERROR: GEMINI_API_KEY not set. Add it to .env or export it in "
            "this shell.",
            file=sys.stderr,
        )
        return 1

    random.seed(args.seed)

    tests = EVAL_PROMPTS[: args.limit] if args.limit else EVAL_PROMPTS

    print(f"Running {len(tests)} test prompt(s) against {args.model}...")
    print()

    results: list[CaseResult] = []
    for i, test in enumerate(tests, start=1):
        print(f"[{i}/{len(tests)}] {test.id} ({test.category})... ", end="", flush=True)
        result = _run_one(
            test=test,
            optimizer_model=args.model,
            executor_model=args.executor_model,
            judge_model=args.judge_model,
            api_key=api_key,
        )
        results.append(result)
        if result.error:
            print(f"ERROR ({result.elapsed_seconds:.1f}s)")
            print(f"   -> {result.error}")
        elif result.winner == "skipped":
            print(f"SKIPPED [{result.verdict}] ({result.elapsed_seconds:.1f}s)")
        else:
            print(
                f"winner={result.winner} (conf={result.judge_confidence}, "
                f"{result.elapsed_seconds:.1f}s)"
            )
        if i < len(tests) and args.delay > 0:
            time.sleep(args.delay)

    summary = _summarize(results)
    print()
    print("=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print(f"Tests run:                  {summary['total']}")
    print(f"Judged (had rewrite):       {summary['judged']}")
    print(f"Optimized output won:       {summary['wins_optimized']}")
    print(f"Original output won:        {summary['wins_original']}")
    print(f"Ties:                       {summary['ties']}")
    print(f"Skipped/errored:            {summary['skipped']}")
    if summary["judged"] > 0:
        print(
            f"Optimized win-rate:         "
            f"{summary['win_rate_optimized'] * 100:.1f}%"
        )
    print(f"Avg token delta per prompt: {summary['avg_token_delta']:+.1f}")
    print()

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    md_path = REPORTS_DIR / f"eval_{timestamp}.md"
    json_path = REPORTS_DIR / f"eval_{timestamp}.json"

    md_path.write_text(_render_markdown(results, summary, args), encoding="utf-8")
    json_path.write_text(
        json.dumps(
            {"summary": summary, "results": [asdict(r) for r in results]},
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"Markdown report: {md_path}")
    print(f"JSON dump:       {json_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
