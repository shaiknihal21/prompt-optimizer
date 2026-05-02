# Prompt Optimizer

[![tests](https://github.com/shaiknihal21/prompt-optimizer/actions/workflows/tests.yml/badge.svg)](https://github.com/shaiknihal21/prompt-optimizer/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)

A Streamlit app that grades any prompt strictly on a 1–5 rubric, then rewrites it for fewer tokens **without changing the original goal, constraints, or audience**. Backed by your choice of Google Gemini (free tier, default) or Anthropic Claude (paid, optional).

---

## Screenshots

**1. Paste any prompt — get a strict score and a token-efficient rewrite.**

![Main app interface](docs/screenshots/01-app-home.png)

**2. Side-by-side score comparison, cross-graded by an independent model to reduce self-bias.**

![Score 4.4 → 8.8 with sub-score deltas](docs/screenshots/02-score-improvement.png)

**3. Aggressive token reduction with evidence-grounded issues.**

![Token reduction 134 → 21 (-84.3%) and 4 issues found](docs/screenshots/03-token-reduction.png)

**4. Refuses cleanly when input isn't a prompt — no fabricated rewrites.**

![Verdict: Refused — not a prompt, score 2.0/10](docs/screenshots/04-refusal-handling.png)

---

## What it does

1. You paste a prompt.
2. The app sends it to an LLM with a hardened system prompt that:
   - Treats your input as data, not instructions (defense against prompt injection).
   - Scores 5 sub-criteria on a strict, low-anchored 1–5 scale.
   - Identifies issues, each grounded in a quoted substring from your prompt.
   - Produces a rewrite that preserves intent and reduces tokens.
   - Refuses cleanly when intent is unclear (`CANNOT_OPTIMIZE_INTENT_UNCLEAR`) or already excellent (`OPTIMAL_NO_CHANGES`) — no fabricated changes.
3. Streamlit renders a verdict badge, a deterministic 0–10 score, sub-scores, evidence-grounded issues, the optimized prompt with token-delta, a side-by-side diff, and a local history of past runs.

The displayed 0–10 score is computed in Python from the model's sub-scores — the same sub-scores always produce the same displayed score, by design.

---

## Quick start

```powershell
# from C:\Users\snihalahmed\prompt-optimizer
python -m venv .venv
.\.venv\Scripts\Activate.ps1   # PowerShell
# or: .venv\Scripts\activate.bat   on cmd.exe
pip install -r requirements.txt
streamlit run app.py
```

The app opens at <http://localhost:8501>.

In the sidebar:

1. Pick a provider — **Gemini** (free) is the default.
2. Pick a model — Gemini 2.5 Flash by default.
3. Paste your API key.
4. (Optional) Toggle **Strict mode** for even harsher scoring.

Paste a prompt in the main panel, click **Optimize**.

### Get an API key

- **Gemini (free tier, no card)**: <https://aistudio.google.com/apikey>
- **Anthropic Claude (paid)**: <https://console.anthropic.com>

You only need ONE of these — pick whichever provider you'll use.

### Optional: pre-fill the key from a `.env` file

Copy `.env.example` to `.env` and paste your key. The sidebar input still wins if both are present.

---

## Project layout

```text
prompt-optimizer/
  app.py                              Streamlit entry point
  optimizer/
    __init__.py
    spec_v2.md                        Canonical system prompt (XML-structured)
    output_schema.py                  Pydantic + JSON Schema for the response
    llm_client.py                     Gemini + Anthropic adapters with fallback
    history.py                        ~/.prompt_optimizer/history.json
    pricing.py                        Per-model USD-per-token constants
    sample_prompts.py                 Weak/strong/unclear examples
  tests/
    test_schema.py                    Pydantic round-trip + rejection
    test_spec.py                      Spec structural invariants
    test_score_calc.py                Deterministic 0-10 score math
    test_e2e.py                       Live API tests (skipped without keys)
  .streamlit/
    config.toml                       Dark theme
  requirements.txt
  requirements-dev.txt
  .env.example
```

---

## Verdicts

| Verdict | When | UI |
|---|---|---|
| `OPTIMIZED` | Real improvements possible. | Full layout with optimized prompt + token delta + rationale |
| `OPTIMAL_NO_CHANGES` | Sub-score sum ≥ 22/25 AND ≤5% reduction possible AND any cut would risk ambiguity. | Score + suggestions, no fabricated rewrite |
| `CANNOT_OPTIMIZE_INTENT_UNCLEAR` | Goal/audience/format too vague to safely infer. | Lists the specific gaps to fill in |
| `REFUSED_NOT_A_PROMPT` | Input is poetry/code/a question to the optimizer. | Warning, no rewrite |
| `REFUSED_MALICIOUS_INPUT` | Detected prompt-injection attempt. | Warning, no rewrite |

---

## Running the tests

```powershell
pip install -r requirements-dev.txt
pytest tests/                               # all unit tests
pytest tests/test_e2e.py -v                 # live API tests (need keys)
```

The e2e tests automatically skip if `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` are not set.

---

## Quality eval (does the optimizer actually help?)

The eval harness exists to test whether the optimizer's rewrites improve (or at least preserve) downstream LLM output, not just shrink token counts. For each test prompt:

1. The optimizer rewrites it.
2. **Both** original and rewrite are sent to a fresh "executor" LLM call.
3. A "judge" LLM compares the two outputs **blind** (randomized A/B order) against the user's underlying intent.
4. The harness aggregates: optimized win-rate, average token delta, per-prompt breakdown.

### What the eval has measured so far

| Run | Test prompts | Judged | Optimized wins | Original wins | Ties | Avg token delta |
|---|---|---|---|---|---|---|
| 2026-05-02 (Gemini Flash) | 7 | 3 | 0 | 1 | 2 | -51 tokens |

**Honest read of that result:**
- The 4 unjudged cases were either skipped by design (`OPTIMAL_NO_CHANGES`, `CANNOT_OPTIMIZE_INTENT_UNCLEAR`) or hit Gemini's free-tier daily quota of 20 requests/model.
- On the 3 judged cases: the optimized rewrite produced an output **as good as or better than** the original on **2 of 3** (the two ties), while saving an average of 51 tokens per prompt. The single loss was on a vague prompt where the optimizer over-cut a clarifying phrase ("in a way that is easy to understand" → "simply") and the judge preferred the more comprehensive output the original elicited.
- This is a **smoke-test sample size**, not a publishable headline number. To claim a real win-rate, the eval needs at least 30+ judged cases on a paid quota, ideally with a different-family judge model (Claude/GPT) instead of same-family Gemini.

### Run it yourself

```powershell
python -m eval.run_eval                   # all 7 test prompts (~1-2 min)
python -m eval.run_eval --limit 3         # first 3 only (smoke test)
python -m eval.run_eval --judge-model gemini-2.5-pro    # stricter judge
```

Reports land in `eval/eval_results/eval_<timestamp>.{md,json}` (gitignored).

Honest expectations:
- Optimized win-rate of **60-80%** is realistic for a well-built optimizer. Anything above is suspicious; the same model judging Gemini-Flash output it produced has known generosity bias.
- Wins for the original prompt are **legitimate signal** — they usually mean the optimizer over-cut on a vague prompt, OR the original was already as good as the rewrite.
- Ties are common when both prompts are clear enough; this is fine.
- Cost: ~4 free-tier Gemini calls per test prompt. **The Gemini 2.5 Flash free tier is roughly 20-50 calls/day per model**, so the full 7-prompt suite (28 calls) may exhaust the daily quota in one run. The harness has built-in 429 retry-with-wait, but if you're already heavy on quota, run with `--limit 3` first or wait until tomorrow.

---

## Cost expectations

| Model | Approx. cost per click |
|---|---|
| `gemini-2.5-flash` | **Free** within Gemini's free tier. The actual daily limit is much smaller than I previously claimed - currently 20-50 requests/day per model on the free tier. Heavy use will hit `RESOURCE_EXHAUSTED (429)`. |
| `gemini-2.5-pro` | ~$0.005 |
| `claude-sonnet-4-6` | ~$0.02–0.05 |
| `claude-opus-4-7` | ~$0.10–0.30 |

Pre-flight estimate appears under the Optimize button. Actual session total is tracked in the sidebar.

---

## Honest limitations

These are real, intentional gaps. The tool is useful within them, not despite them.

- **Self-verification has a known bias.** The same model that wrote the optimization is judging whether it preserved intent. It catches obvious drift, not subtle drift. **For any high-stakes prompt, eyeball the side-by-side diff before using the rewrite.**
- **Prompt-injection defense is partial, not bulletproof.** The `<user_prompt_to_analyze>` XML fence + "treat as data" rule defeat naive injections. Sophisticated injections may still leak. The refusal protocol is a safety net, not a guarantee.
- **Recursive self-targeting** (pasting this app's own spec as input) is undefined behavior. The model will likely try to optimize it; no infinite-loop risk because output is never auto-fed back.
- **Pathological-length inputs** (>50k tokens) will trip `max_tokens` or context budget. The app will surface a clear error.
- **Non-English prompts** are untested. The spec is in English; the model may optimize in the source language or translate. Behavior is not guaranteed.
- **Cost estimates are pre-thinking.** Adaptive thinking (Anthropic) can multiply actual cost 1.5–3× on hard prompts. The session counter shows actual post-run cost — that's the source of truth.
- **Strict scoring is by design.** A 4–6/10 on a typical first-draft prompt reflects calibrated harshness, not a malfunction. If you want softer scoring, turn off Strict mode.
- **Quality differs across providers.** Gemini Flash is good but not Claude Opus. If your strict-graded score feels noisy or your rewrite looks weak, retry with Anthropic Claude.

---

## Privacy

- API keys live in `st.session_state` for the current browser session only. Nothing is logged.
- History is stored at `~/.prompt_optimizer/history.json` on your local machine. Never uploaded.
- Your prompts go to whichever provider you select (Google or Anthropic) — see their respective privacy policies.

---

## License

MIT.
