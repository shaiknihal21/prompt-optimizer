"""Streamlit UI for the Prompt Optimizer.

Run:
    pip install -r requirements.txt
    streamlit run app.py
"""

from __future__ import annotations

import difflib
import os
import sys
from datetime import datetime

import streamlit as st
from dotenv import load_dotenv

if sys.version_info < (3, 10):
    sys.exit("Python 3.10 or newer is required.")

from optimizer.history import (
    append_history,
    clear_history,
    get_history,
)
from optimizer.llm_client import (
    InvalidAPIKeyError,
    OptimizationResult,
    OptimizerError,
    ProviderUnavailableError,
    RateLimitError,
    SchemaViolationError,
    optimize,
)
from optimizer.output_schema import OptimizerOutput, SubScores
from optimizer.pricing import (
    PRICING,
    estimate_cost_usd,
    format_cost,
)
from optimizer.sample_prompts import SAMPLES
from optimizer.settings import load_settings, save_settings
from optimizer.templates import (
    delete_template,
    get_templates,
    save_template,
)

load_dotenv()

# ---------------------------------------------------------------------------
# Page setup
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Prompt Optimizer",
    page_icon=":sparkles:",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ---------------------------------------------------------------------------
# Provider / model catalog
# ---------------------------------------------------------------------------

PROVIDER_LABELS = {
    "gemini": "Google Gemini  -  free tier (default)",
    "anthropic": "Anthropic Claude  -  paid (premium)",
}

MODELS_BY_PROVIDER: dict[str, list[str]] = {
    "gemini": [
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
        "gemini-2.5-pro",
    ],
    "anthropic": ["claude-opus-4-7", "claude-sonnet-4-6"],
}

API_KEY_HELP = {
    "gemini": "Get a free key at https://aistudio.google.com/apikey",
    "anthropic": "Get a key at https://console.anthropic.com",
}

ENV_VAR = {
    "gemini": "GEMINI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}


# ---------------------------------------------------------------------------
# Session state defaults
# ---------------------------------------------------------------------------


def _init_state() -> None:
    # Built-in defaults if no settings file and no env override.
    defaults = {
        "provider": "gemini",
        "model": "gemini-2.5-flash",
        "api_key_gemini": os.getenv("GEMINI_API_KEY", ""),
        "api_key_anthropic": os.getenv("ANTHROPIC_API_KEY", ""),
        "strict_mode": True,
        "cross_grade_enabled": True,
        "cross_grade_choice": "gemini-2.5-flash (free, lighter bias kill)",
        "session_cost_usd": 0.0,
        "last_input": "",
        "last_result": None,  # OptimizationResult | None
        "last_error": None,
    }
    # Persisted user preferences win over built-in defaults but never
    # override env-provided API keys (which load_settings refuses to store).
    persisted = load_settings()
    defaults.update(persisted)
    # Defensive: dropped/invalid model from prior version -> fall back.
    if defaults["model"] not in MODELS_BY_PROVIDER.get(defaults["provider"], []):
        defaults["model"] = MODELS_BY_PROVIDER[defaults["provider"]][0]
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def _provider_index(provider: str) -> int:
    keys = list(PROVIDER_LABELS.keys())
    return keys.index(provider) if provider in keys else 0


_init_state()


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------


def _render_sidebar() -> None:
    with st.sidebar:
        st.title("Settings")

        st.subheader("Provider")
        provider = st.radio(
            "Choose provider",
            options=list(PROVIDER_LABELS.keys()),
            format_func=lambda p: PROVIDER_LABELS[p],
            index=_provider_index(st.session_state.provider),
            key="provider_radio",
            label_visibility="collapsed",
        )
        if provider != st.session_state.provider:
            st.session_state.provider = provider
            # Reset model to a valid choice for the new provider.
            st.session_state.model = MODELS_BY_PROVIDER[provider][0]

        st.subheader("Model")
        models = MODELS_BY_PROVIDER[st.session_state.provider]
        model = st.selectbox(
            "Model",
            options=models,
            index=models.index(st.session_state.model)
            if st.session_state.model in models
            else 0,
            label_visibility="collapsed",
        )
        st.session_state.model = model

        pricing = PRICING.get(model)
        if pricing and pricing.free_tier_note:
            st.caption(pricing.free_tier_note)
        elif pricing:
            st.caption(
                f"~${pricing.input_per_mtok_usd:.2f} input / "
                f"${pricing.output_per_mtok_usd:.2f} output per 1M tokens"
            )

        st.subheader("API key")
        key_field = (
            "api_key_gemini"
            if st.session_state.provider == "gemini"
            else "api_key_anthropic"
        )
        api_key = st.text_input(
            f"{PROVIDER_LABELS[st.session_state.provider].split(' - ')[0]} API key",
            value=st.session_state[key_field],
            type="password",
            label_visibility="collapsed",
            placeholder="paste your key here",
            help=API_KEY_HELP[st.session_state.provider],
        )
        st.session_state[key_field] = api_key
        env_var = ENV_VAR[st.session_state.provider]
        st.caption(
            f"Stored only in this browser session. Tip: set {env_var} in a "
            ".env file to pre-fill."
        )

        st.divider()

        st.subheader("Strict mode")
        st.session_state.strict_mode = st.toggle(
            "Be unforgiving when scoring",
            value=st.session_state.strict_mode,
            help=(
                "When on, the optimizer treats every prompt as if it ships "
                "to production immediately. Average prompts get 1-2 instead "
                "of 2-3."
            ),
        )

        st.divider()

        st.subheader("Cross-grade rewrite")
        st.session_state.cross_grade_enabled = st.toggle(
            "Use a separate grader (kills self-grading bias)",
            value=st.session_state.cross_grade_enabled,
            help=(
                "When on, your rewrite is scored by a SECOND, independent LLM "
                "call that doesn't see the rewrite reasoning. Reduces the "
                "self-flattery bias of one model grading its own output."
            ),
        )
        if st.session_state.cross_grade_enabled:
            grader_choices = [
                "gemini-2.5-flash (free, lighter bias kill)",
                "gemini-2.5-flash-lite (free, separate quota bucket)",
                "gemini-2.0-flash (free, separate quota bucket)",
                "gemini-2.5-pro (free quota tight, stronger bias kill)",
            ]
            if st.session_state.api_key_anthropic:
                grader_choices.append(
                    "claude-sonnet-4-6 (paid, strongest bias kill)"
                )
            current = st.session_state.cross_grade_choice
            if current not in grader_choices:
                current = grader_choices[0]
                st.session_state.cross_grade_choice = current
            st.session_state.cross_grade_choice = st.selectbox(
                "Grader model",
                options=grader_choices,
                index=grader_choices.index(current),
                help=(
                    "The grader is a separate LLM call. Free options stay "
                    "within Gemini's free quota; Claude requires an Anthropic "
                    "key."
                ),
            )

        st.divider()

        st.subheader("Session cost")
        st.metric(
            label="Spent this session",
            value=format_cost(st.session_state.session_cost_usd),
        )

        st.divider()

        history = get_history()
        st.subheader(f"History  ({len(history)})")
        if st.button("Clear history", use_container_width=True):
            clear_history()
            st.rerun()


_render_sidebar()


# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------

st.title("Prompt Optimizer")
st.caption(
    "Paste a prompt. Get a strict score, evidence-grounded issues, and a "
    "token-efficient rewrite that preserves your original intent."
)

# ---------------------------------------------------------------------------
# Input area
# ---------------------------------------------------------------------------

with st.expander("Need an example to try? (optional)", expanded=False):
    st.caption(
        "Demo prompts. Pick one to auto-fill the input box below, then click "
        "Optimize. Useful for seeing what the tool does without writing "
        "anything yourself."
    )
    sample_label = st.selectbox(
        "Sample",
        options=list(SAMPLES.keys()),
        index=0,
        label_visibility="collapsed",
    )
    sample_text = SAMPLES[sample_label]
    if sample_text and sample_text != st.session_state.last_input:
        st.session_state.last_input = sample_text


def _render_template_picker() -> None:
    """Expander to load a saved template into the prompt box."""
    saved = get_templates()
    if not saved:
        return
    with st.expander(
        f"Use a saved template ({len(saved)} available)", expanded=False
    ):
        names = [t.name for t in saved]
        chosen_name = st.selectbox(
            "Pick a template",
            options=names,
            index=0,
            key="template_picker_choice",
        )
        chosen = next((t for t in saved if t.name == chosen_name), None)
        if chosen is None:
            return

        vars_needed = chosen.variables()
        values: dict[str, str] = {}
        if vars_needed:
            st.caption("Fill in the variables:")
            cols = st.columns(min(3, len(vars_needed)) or 1)
            for idx, var in enumerate(vars_needed):
                with cols[idx % len(cols)]:
                    values[var] = st.text_input(
                        var,
                        key=f"tplvar_{chosen.name}_{var}",
                        placeholder=f"value for {{{{ {var} }}}}",
                    )
        else:
            st.caption("This template has no variables.")

        rendered = chosen.render(values)
        with st.popover("Preview rendered prompt"):
            st.text(rendered)

        col_insert, col_delete = st.columns([3, 1])
        with col_insert:
            if st.button(
                "Insert into prompt",
                use_container_width=True,
                type="primary",
                key="tpl_insert_btn",
            ):
                st.session_state.last_input = rendered
                st.rerun()
        with col_delete:
            if st.button(
                "Delete",
                use_container_width=True,
                type="secondary",
                key="tpl_delete_btn",
            ):
                delete_template(chosen.name)
                st.toast(f"Deleted template '{chosen.name}'")
                st.rerun()


_render_template_picker()

with st.form("optimize_form", clear_on_submit=False, border=False):
    prompt = st.text_area(
        "Your prompt",
        value=st.session_state.last_input,
        height=240,
        placeholder=(
            "Paste a prompt you want to score and optimize. "
            "Example: 'write a blog post about AI'"
        ),
        key="prompt_input",
    )

    char_count = len(prompt or "")
    st.caption(
        f"{char_count:,} characters  .  Tip: press Ctrl+Enter while in the "
        "box above to run Optimize without reaching for the mouse."
    )

    # Pre-flight cost estimate (rough, uses approximate input token count).
    approx_input_tokens = max(1, char_count // 4)
    preflight_cost = estimate_cost_usd(
        model=st.session_state.model, input_tokens=approx_input_tokens
    )

    provider = st.session_state.provider
    key_field = (
        "api_key_gemini" if provider == "gemini" else "api_key_anthropic"
    )
    has_key = bool(st.session_state[key_field])

    col_a, col_b = st.columns([1, 3])
    with col_a:
        # NOTE: Inside a st.form, widget values don't trigger reruns. So we
        # CANNOT bind `disabled` to `prompt.strip()` - the form would render
        # the button disabled (since last_input is empty on first render) and
        # never re-enable it after the user pastes text. We bind only to
        # `has_key` (which is set in the sidebar, outside the form, and DOES
        # cause a rerun). Empty-prompt validation runs inside _run_optimize.
        optimize_clicked = st.form_submit_button(
            "Optimize",
            type="primary",
            use_container_width=True,
            disabled=not has_key,
        )
    with col_b:
        if not has_key:
            st.warning(
                f"Add your {PROVIDER_LABELS[provider].split(' - ')[0]} API "
                "key in the sidebar to enable Optimize."
            )
        else:
            st.caption(
                f"Estimated cost for this run: {format_cost(preflight_cost)} "
                f". Model: {st.session_state.model} . "
                f"Strict mode: "
                f"{'on' if st.session_state.strict_mode else 'off'}"
            )

with st.expander("Save current prompt as a template", expanded=False):
    st.caption(
        "Use {{variable_name}} placeholders for parts you want to fill in "
        "later (e.g., 'Email to {{recipient}} about {{topic}}'). Saved "
        "templates appear in the 'Use a saved template' picker above."
    )
    save_col1, save_col2 = st.columns([3, 1])
    with save_col1:
        new_template_name = st.text_input(
            "Template name",
            key="new_template_name",
            placeholder="e.g., 'professional email request'",
            label_visibility="collapsed",
        )
    with save_col2:
        save_disabled = (
            not new_template_name.strip() or not (prompt or "").strip()
        )
        if st.button(
            "Save",
            disabled=save_disabled,
            use_container_width=True,
            help=(
                "Disabled until both a template name and a non-empty prompt "
                "are present."
            ),
        ):
            try:
                save_template(new_template_name.strip(), prompt)
                st.toast(f"Saved template '{new_template_name.strip()}'")
                st.rerun()
            except ValueError as e:
                st.error(str(e))

# ---------------------------------------------------------------------------
# Run optimization
# ---------------------------------------------------------------------------


def _run_optimize() -> None:
    if not prompt or not prompt.strip():
        st.session_state.last_error = (
            "Empty prompt",
            "Type or paste a prompt in the box above before clicking Optimize.",
        )
        st.session_state.last_result = None
        return
    st.session_state.last_input = prompt
    st.session_state.last_error = None
    st.session_state.last_result = None
    spinner_text = {
        "gemini": "Gemini is analyzing your prompt...",
        "anthropic": "Claude is analyzing your prompt with adaptive reasoning...",
    }[provider]
    api_key_value = st.session_state[key_field]

    grader_provider = None
    grader_model = None
    grader_api_key = None
    if st.session_state.cross_grade_enabled:
        choice = st.session_state.cross_grade_choice
        # Order matters: longer/more-specific names first so 'gemini-2.5-flash-lite'
        # is matched before the shorter 'gemini-2.5-flash' prefix.
        grader_map = [
            ("gemini-2.5-flash-lite", "gemini", "api_key_gemini"),
            ("gemini-2.5-flash", "gemini", "api_key_gemini"),
            ("gemini-2.0-flash", "gemini", "api_key_gemini"),
            ("gemini-2.5-pro", "gemini", "api_key_gemini"),
            ("claude-sonnet-4-6", "anthropic", "api_key_anthropic"),
        ]
        for model_name, prov, key_attr in grader_map:
            if choice.startswith(model_name):
                grader_provider = prov
                grader_model = model_name
                grader_api_key = st.session_state[key_attr]
                break

    try:
        with st.spinner(spinner_text):
            result = optimize(
                prompt,
                provider=provider,
                model=st.session_state.model,
                api_key=api_key_value,
                strict_mode=st.session_state.strict_mode,
                grader_provider=grader_provider,
                grader_model=grader_model,
                grader_api_key=grader_api_key,
            )
        st.session_state.last_result = result
        st.session_state.session_cost_usd += result.cost_usd
        try:
            append_history(
                input_prompt=prompt,
                output=result.output,
                provider=provider,
                model=st.session_state.model,
                original_token_count=result.original_token_count,
                optimized_token_count=result.optimized_token_count,
                cost_usd=result.cost_usd,
            )
        except OSError as e:
            st.warning(f"Could not save to history: {e}")
    except InvalidAPIKeyError as e:
        st.session_state.last_error = ("Invalid API key", str(e))
    except RateLimitError as e:
        st.session_state.last_error = ("Rate limit", str(e))
    except SchemaViolationError as e:
        st.session_state.last_error = ("Schema violation", str(e))
    except ProviderUnavailableError as e:
        st.session_state.last_error = ("Provider unavailable", str(e))
    except OptimizerError as e:
        st.session_state.last_error = ("Optimizer error", str(e))
    except Exception as e:  # noqa: BLE001
        st.session_state.last_error = ("Unexpected error", repr(e))


if optimize_clicked:
    _run_optimize()


# ---------------------------------------------------------------------------
# Result rendering (verdict-branched)
# ---------------------------------------------------------------------------


def _verdict_status(verdict: str):
    """Return (streamlit-status-fn, label) for the verdict."""
    return {
        "OPTIMIZED": (st.success, "Optimized"),
        "OPTIMAL_NO_CHANGES": (st.info, "Already strong - no changes needed"),
        "CANNOT_OPTIMIZE_INTENT_UNCLEAR": (
            st.warning,
            "Intent unclear - cannot optimize without guessing",
        ),
        "REFUSED_NOT_A_PROMPT": (st.error, "Refused - not a prompt"),
        "REFUSED_MALICIOUS_INPUT": (
            st.error,
            "Refused - injection attempt detected",
        ),
    }.get(verdict, (st.warning, verdict))


def _copy_button(text: str, *, key: str, label: str = "Copy to clipboard") -> None:
    """Inline button that copies `text` to the user's clipboard.

    Uses st.html so the button renders inline (no iframe), and the browser's
    native Clipboard API for the actual copy. On success the label flips to
    a check-confirmation and resets after 1.5 seconds.

    Note: we ALSO leave Streamlit's built-in copy icon on st.code in place;
    this just makes copy-to-clipboard more discoverable.
    """
    import json as _json

    safe_text = _json.dumps(text)
    safe_label = _json.dumps(label)
    st.html(
        f"""
        <button
            id="copybtn-{key}"
            onclick="navigator.clipboard.writeText({safe_text}).then(() => {{
                const b = document.getElementById('copybtn-{key}');
                b.innerText = 'Copied!';
                b.style.background = '#137333';
                setTimeout(() => {{
                    b.innerText = {safe_label};
                    b.style.background = '#1a73e8';
                }}, 1500);
            }});"
            style="
                margin-top: 6px;
                padding: 6px 14px;
                background: #1a73e8;
                color: white;
                border: none;
                border-radius: 6px;
                cursor: pointer;
                font-weight: 500;
                font-size: 13px;
                font-family: inherit;
            ">{label}</button>
        """
    )


def _render_score(
    sub_scores: SubScores,
    display_score: float,
    optimized_sub_scores: SubScores | None = None,
    optimized_display_score: float | None = None,
) -> None:
    """Render scores. If optimized_* are provided, render side-by-side."""
    show_after = (
        optimized_sub_scores is not None and optimized_display_score is not None
    )

    st.subheader("Score")

    if show_after:
        before_col, after_col = st.columns(2)
        with before_col:
            st.markdown("**Original prompt**")
            delta = round(optimized_display_score - display_score, 1)
            st.metric(
                label="Score",
                value=f"{display_score}/10",
            )
            st.progress(min(1.0, max(0.0, display_score / 10)))
        with after_col:
            st.markdown("**Optimized prompt**")
            st.metric(
                label="Score",
                value=f"{optimized_display_score}/10",
                delta=f"{delta:+.1f}" if delta != 0 else "no change",
                delta_color="normal",
            )
            st.progress(min(1.0, max(0.0, optimized_display_score / 10)))
    else:
        score_col, bar_col = st.columns([1, 5])
        with score_col:
            st.metric(label="Score", value=f"{display_score}/10")
        with bar_col:
            st.progress(min(1.0, max(0.0, display_score / 10)))

    st.markdown("**Sub-scores** (1-5 each, strict anchors)")
    sub_labels = [
        ("clarity", "clarity"),
        ("specificity", "specificity"),
        ("completeness", "completeness"),
        ("concision", "concision"),
        ("reliability", "estimated_reliability"),
    ]
    cols = st.columns(5)
    for col, (label, attr) in zip(cols, sub_labels):
        before = getattr(sub_scores, attr)
        with col:
            if show_after:
                after = getattr(optimized_sub_scores, attr)
                delta = after - before
                st.metric(
                    label=label,
                    value=f"{after}/5",
                    delta=f"{delta:+d}" if delta != 0 else None,
                    help=f"Original: {before}/5  →  Optimized: {after}/5",
                )
            else:
                st.metric(label=label, value=f"{before}/5")


def _render_issues(output: OptimizerOutput) -> None:
    if not output.issues:
        st.caption("No issues identified.")
        return
    severity_order = {"high": 0, "medium": 1, "low": 2}
    severity_emoji = {"high": ":red_circle:", "medium": ":large_orange_diamond:", "low": ":small_blue_diamond:"}
    sorted_issues = sorted(
        output.issues, key=lambda i: severity_order.get(i.severity, 3)
    )
    st.subheader(f"Issues  ({len(sorted_issues)})")
    for idx, issue in enumerate(sorted_issues, start=1):
        emoji = severity_emoji.get(issue.severity, "")
        title = f"{emoji}  [{issue.severity.upper()}]  {issue.text[:90]}"
        with st.expander(title):
            st.markdown(issue.text)
            if issue.quoted_source:
                st.caption("Quoted from your prompt:")
                st.code(issue.quoted_source, language="text")
            else:
                st.caption("(stylistic - no specific span)")
            st.caption(f"Confidence: {issue.confidence}")


def _render_optimized(result: OptimizationResult) -> None:
    output = result.output
    if output.optimized_prompt is None:
        return
    st.subheader("Optimized prompt")
    st.code(output.optimized_prompt, language="text")

    _copy_button(output.optimized_prompt, key="copy_optimized")

    with st.popover("Save this rewrite as a template"):
        st.caption(
            "Saves the optimized version above (not the original). Use "
            "{{variable_name}} placeholders if you want to parameterize "
            "parts later."
        )
        save_name = st.text_input(
            "Template name",
            key="rewrite_save_name",
            placeholder="e.g., 'leave request email'",
        )
        if st.button(
            "Save",
            type="primary",
            disabled=not save_name.strip(),
            key="rewrite_save_btn",
            use_container_width=True,
        ):
            try:
                save_template(
                    save_name.strip(), output.optimized_prompt
                )
                st.toast(f"Saved template '{save_name.strip()}'")
                st.rerun()
            except ValueError as e:
                st.error(str(e))
    if (
        result.optimized_token_count is not None
        and result.original_token_count > 0
    ):
        delta = result.optimized_token_count - result.original_token_count
        pct = (delta / result.original_token_count) * 100
        if delta < 0:
            label = "Token reduction"
            delta_str = f"{pct:+.1f}%  (saved {abs(delta)} tokens)"
            delta_color = "inverse"  # negative is good -> green
            caption = (
                "Fewer tokens, same intent. Cheaper to run, same output quality."
            )
        elif delta > 0:
            label = "Tokens added for specificity"
            delta_str = f"+{delta} tokens  ({pct:+.1f}%)"
            delta_color = "off"  # neutral grey - growth is intentional, not bad
            caption = (
                "Your input was missing context (audience, format, tone, "
                "scope). The optimizer added what was needed to make the "
                "prompt actually executable. Larger prompt = sharper output."
            )
        else:
            label = "Tokens unchanged"
            delta_str = "0 tokens"
            delta_color = "off"
            caption = "Same length, sharper wording."

        st.metric(
            label=label,
            value=f"{result.original_token_count} -> {result.optimized_token_count}",
            delta=delta_str,
            delta_color=delta_color,
        )
        st.caption(caption)


def _render_rationale(output: OptimizerOutput) -> None:
    if not output.optimization_rationale:
        return
    st.subheader("What changed and why")
    for entry in output.optimization_rationale:
        st.markdown(f"- **{entry.change}**  -  {entry.reason}")


def _render_suggestions(output: OptimizerOutput) -> None:
    if not output.suggestions:
        return
    st.subheader("Further suggestions")
    for s in output.suggestions:
        st.markdown(f"- {s.text}  _(confidence: {s.confidence})_")


def _render_gaps(output: OptimizerOutput) -> None:
    if not output.gaps:
        return
    st.subheader("Information needed before this can be optimized")
    for gap in output.gaps:
        st.markdown(f"- {gap}")


def _render_diff(input_text: str, output: OptimizerOutput) -> None:
    if not output.optimized_prompt:
        return
    with st.expander("Side-by-side diff (original vs optimized)"):
        diff = difflib.HtmlDiff(wrapcolumn=70).make_table(
            input_text.splitlines() or [""],
            output.optimized_prompt.splitlines() or [""],
            fromdesc="Original",
            todesc="Optimized",
            context=False,
        )
        st.markdown(
            "<style>"
            "table.diff{font-family:Consolas,Monaco,monospace;font-size:12px;}"
            "table.diff td{padding:2px 6px;}"
            "table.diff .diff_header{background-color:#1f2937;color:#e5e7eb;}"
            "table.diff .diff_next{background-color:#1f2937;}"
            "table.diff .diff_add{background-color:#064e3b;color:#d1fae5;}"
            "table.diff .diff_chg{background-color:#78350f;color:#fef3c7;}"
            "table.diff .diff_sub{background-color:#7f1d1d;color:#fee2e2;}"
            "</style>",
            unsafe_allow_html=True,
        )
        st.markdown(diff, unsafe_allow_html=True)


def _render_result(result: OptimizationResult) -> None:
    output = result.output
    status_fn, label = _verdict_status(output.verdict)
    status_fn(f"**Verdict**: {label}")

    _render_score(
        output.sub_scores,
        result.display_score,
        optimized_sub_scores=output.optimized_sub_scores,
        optimized_display_score=result.optimized_display_score,
    )
    if result.grader_label:
        st.caption(
            f"Optimized score graded by an INDEPENDENT model: "
            f"`{result.grader_label}` (cross-graded, lower self-bias)"
        )
    elif output.optimized_sub_scores is not None:
        st.caption(
            "Optimized score self-graded by the rewriter. "
            "Enable 'Cross-grade rewrite' in the sidebar for an independent "
            "second opinion."
        )

    if output.verdict == "OPTIMIZED":
        _render_optimized(result)
        _render_issues(output)
        _render_rationale(output)
        _render_suggestions(output)
        _render_diff(st.session_state.last_input, output)
    elif output.verdict == "OPTIMAL_NO_CHANGES":
        st.info(
            "The optimizer judged your prompt as already production-ready. "
            "No rewrite was made (no fabricated changes)."
        )
        _render_issues(output)
        _render_suggestions(output)
    elif output.verdict == "CANNOT_OPTIMIZE_INTENT_UNCLEAR":
        st.warning(
            "Intent could not be inferred safely. Fill in the gaps below "
            "and re-run."
        )
        _render_gaps(output)
        _render_issues(output)
        _render_suggestions(output)
    else:
        # REFUSED_*
        st.error(
            "The optimizer refused to process this input. See issues for "
            "details."
        )
        _render_issues(output)

    if output.notes:
        with st.expander("Notes"):
            st.write(output.notes)


# ---------------------------------------------------------------------------
# Render the latest result or error
# ---------------------------------------------------------------------------

st.divider()

if st.session_state.last_error is not None:
    title, body = st.session_state.last_error
    st.error(f"**{title}**\n\n{body}")
elif st.session_state.last_result is not None:
    _render_result(st.session_state.last_result)
else:
    st.caption("Results will appear here after you click Optimize.")


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

st.divider()

history = get_history()
with st.expander(f"History  ({len(history)} runs)", expanded=False):
    if not history:
        st.caption("No past runs yet. Optimize a prompt to see it here.")
    for idx, entry in enumerate(history):
        try:
            ts = datetime.fromisoformat(entry["timestamp"])
            ts_label = ts.strftime("%Y-%m-%d %H:%M:%S")
        except (KeyError, ValueError):
            ts_label = str(entry.get("timestamp", "?"))
        verdict = entry.get("output", {}).get("verdict", "?")
        sub = entry.get("output", {}).get("sub_scores")
        score_str = "?"
        if isinstance(sub, dict):
            try:
                total = sum(int(sub[k]) for k in (
                    "clarity",
                    "specificity",
                    "completeness",
                    "concision",
                    "estimated_reliability",
                ))
                score_str = f"{round(total * 10 / 25, 1)}/10"
            except (KeyError, TypeError, ValueError):
                pass
        cols = st.columns([3, 2, 2, 2])
        cols[0].caption(ts_label)
        cols[1].caption(verdict)
        cols[2].caption(score_str)
        if cols[3].button("Restore", key=f"restore_{idx}"):
            st.session_state.last_input = entry.get("input_prompt", "")
            try:
                restored_output = OptimizerOutput.model_validate(
                    entry["output"]
                )
                from optimizer.output_schema import display_score_from_sub_scores

                restored_optimized_score = (
                    display_score_from_sub_scores(
                        restored_output.optimized_sub_scores
                    )
                    if restored_output.optimized_sub_scores is not None
                    else None
                )
                st.session_state.last_result = OptimizationResult(
                    output=restored_output,
                    display_score=display_score_from_sub_scores(
                        restored_output.sub_scores
                    ),
                    optimized_display_score=restored_optimized_score,
                    original_token_count=entry.get("original_token_count", 0),
                    optimized_token_count=entry.get("optimized_token_count"),
                    cost_usd=entry.get("cost_usd", 0.0),
                )
                st.session_state.last_error = None
                st.rerun()
            except Exception as e:  # noqa: BLE001
                st.error(f"Could not restore entry: {e}")


st.caption(
    "Built for honest grading. Self-verification has known bias - eyeball "
    "the diff for high-stakes prompts."
)


# ---------------------------------------------------------------------------
# Persist preferences to disk on every script run.
#
# Cheap (single small JSON file write) and ensures the user's choices survive
# a reload, restart, or browser refresh. API keys are NOT persisted - the
# settings module silently drops them.
# ---------------------------------------------------------------------------
save_settings(dict(st.session_state))

