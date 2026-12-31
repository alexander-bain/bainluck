"""The one place a backend LLM model id, its request shape and its price live (#11042).

OpenAI retires ``gpt-4o-mini`` on 2027-01-14 (official deprecation page, checked
2026-10-14; replacement ``gpt-6-luna``). Before this module every call site
hard-coded the old id, so a model change was a 24-site string substitution, and
the CU v2 cost cap multiplied by the old prices inline.

Three rules, each enforced by ``tests/test_llm_model_registry_11042.py``:

1. **Every production completion call builds its arguments here**
   (``chat_request_kwargs``). No call site passes ``model=``, ``max_tokens=`` or
   ``temperature=`` itself, and no model id appears as a string literal anywhere
   else in ``backend/app`` or ``backend/scripts`` Python sources.
2. **Selection is task-scoped and attended.** ``LLM_MODEL_<TASK>`` overrides one
   task, ``LLM_MODEL`` overrides all, and with neither set a task asks its
   registered default. Since 2026-12-30 (Decision 922 C) that default is the
   replacement for every task without an entry in ``_TASK_DEFAULT_MODEL``; five
   tasks are held there on the old model until their checks are done. Until the
   old model's shutdown date, ``LLM_MODEL_<TASK>`` or ``LLM_MODEL`` set to the old
   id puts a task, or all of them, back on it, and ``heroku config:unset`` undoes
   that.
3. **Unknown fails closed.** A configured model with no recorded request shape or
   price raises ``UnsupportedModelError`` — every call site already turns an
   exception into its existing deterministic/no-copy fallback — and a response
   with no usage has an UNKNOWN cost (``None``), never a zero one.

The January fallback is rule 2's date check: once a model's shutdown date has
passed, ``resolve_model`` stops asking for it and uses its recorded replacement,
so a forgotten config var cannot turn every LLM feature into an error on
2027-01-14. The owner selects each task's model after comparing saved inputs
(Decision 799 A). The date check remains a fallback.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)


class UnsupportedModelError(RuntimeError):
    """A configured model has no recorded request shape or price."""


@dataclass(frozen=True)
class ImageModelSpec:
    model: str
    text_input_per_m: int
    image_input_per_m: int
    image_output_per_m: int
    price_url: str


_FACTORY_IMAGE = ImageModelSpec(
    model="gpt-image-2.6-flare",
    text_input_per_m=5,
    image_input_per_m=8,
    image_output_per_m=30,
    price_url="https://developers.openai.com/api/docs/models/gpt-image-2.6-flare",
)


def image_model_for_task(task: str) -> ImageModelSpec:
    # The global chat-model override does not apply to the Images API.
    if task != "factory_picture":
        raise UnsupportedModelError("No image model is configured for that task")
    choice = os.getenv("LLM_MODEL_FACTORY_PICTURE", _FACTORY_IMAGE.model).strip()
    if choice != _FACTORY_IMAGE.model:
        raise UnsupportedModelError("No Factory image rate is recorded for that model")
    return _FACTORY_IMAGE


@dataclass(frozen=True)
class ModelSpec:
    """What the request layer must know about a model before it may call it.

    ``reasoning`` models take ``max_completion_tokens`` and an explicit
    ``reasoning_effort``; legacy chat models take ``max_tokens``. Prices are USD
    per million tokens at the standard (non-batch) tier. No cached-input rate is
    recorded, so cached prompt tokens are charged at the full input rate — an
    upper bound, never an undercount.
    """

    model: str
    reasoning: bool
    input_per_m: float
    output_per_m: float
    #: Reasoning models only. ``"none"`` preserves today's non-reasoning
    #: behaviour; the replacement otherwise defaults to ``medium`` and would bill
    #: hidden reasoning tokens the old model never spent.
    reasoning_effort: Optional[str] = None
    #: After this date the provider no longer serves the model.
    shutdown: Optional[date] = None
    replacement: Optional[str] = None
    #: Provider family: ``"openai"`` (Chat Completions), ``"anthropic"`` (Messages) or
    #: ``"google"`` (Chat Completions, sent to Google's own address by the caller's client).
    provider: str = "openai"
    #: Anthropic adaptive-thinking effort level (``output_config.effort``):
    #: ``"low" | "medium" | "high" | "xhigh" | "max"``.
    effort: Optional[str] = None
    #: Whether the model accepts sampling kwargs (``temperature``, ``top_p``, ``top_k``).
    supports_sampling: bool = True
    #: A second list rate for long prompts: above ``long_prompt_over`` prompt tokens the
    #: whole request is billed at ``long_input_per_m`` / ``long_output_per_m``. The
    #: provider page does not say which prompt tokens count toward the line, so every
    #: prompt-side token does (cache writes and reads too): a bound, never an undercount.
    long_prompt_over: Optional[int] = None
    long_input_per_m: Optional[float] = None
    long_output_per_m: Optional[float] = None

    def rates_for_prompt(self, prompt_tokens: int) -> tuple[float, float]:
        """``(input, output)`` USD per million tokens for a prompt of this size."""
        if self.long_prompt_over is not None and prompt_tokens > self.long_prompt_over:
            if self.long_input_per_m is None or self.long_output_per_m is None:
                raise UnsupportedModelError(f"no recorded long-prompt rate for model {self.model!r}")
            return self.long_input_per_m, self.long_output_per_m
        return self.input_per_m, self.output_per_m


LEGACY_MODEL = "gpt-4o-mini"
REPLACEMENT_MODEL = "gpt-6-luna"
#: Nightly fun scout Claude set-writing models (#13102, Ruling 276: B).
#: List prices read Nov 19, 2026: Sonnet $2/$10, Opus $4/$20 per million tokens.
CLAUDE_SONNET_MODEL = "claude-sonnet-5-5"
CLAUDE_OPUS_MODEL = "claude-opus-5-5"
#: The small Claude model, registered so an offline eval or ``LLM_MODEL_<TASK>`` can
#: select it (#11042). No task defaults to it. Anthropic's model and pricing pages,
#: read 2026-12-30: $0.10 / $0.50 per MTok for prompts up to 100,000 tokens and
#: $0.50 / $2.50 above; effort is supported and defaults to medium, so none is sent
#: unless a task asks; the page says to omit temperature, top_p and top_k.
CLAUDE_HAIKU_MODEL = "claude-haiku-5-5"
#: Strongest model for Daily card writing & judge (684: A, PR #15015).
#: Anthropic Claude Fable 5.2 list prices read 2026-12-07: $8.00 / $40.00 per MTok;
#: adaptive thinking always on, billed as output, counts toward max_tokens;
#: effort via output_config.effort ("max"); temperature/top_p/top_k & forced tool_choice unsupported.
STRONGEST_MODEL = "claude-fable-5-2"
#: The two others who play the Daily beside it (#15273). List prices read Dec 30, 2026:
#: Astra $8/$40 (developers.openai.com), Gemini Carbon $4/$20 (Google's pricing page).
ASTRA_MODEL = "gpt-6.3-astra"
GEMINI_MODEL = "gemini-4-carbon"

#: Rates from the provider model pages as recorded in #11042 (2026-10-14) and
#: #13102 (2026-11-19). Re-check them at the canary: a lower listed rate does
#: not prove a lower task cost, and an unrecorded rate is a refusal, not a guess.
MODELS: dict[str, ModelSpec] = {
    LEGACY_MODEL: ModelSpec(
        model=LEGACY_MODEL,
        reasoning=False,
        input_per_m=0.15,
        output_per_m=0.60,
        shutdown=date(2027, 1, 14),
        replacement=REPLACEMENT_MODEL,
        provider="openai",
    ),
    REPLACEMENT_MODEL: ModelSpec(
        model=REPLACEMENT_MODEL,
        reasoning=True,
        input_per_m=0.10,
        output_per_m=0.50,
        reasoning_effort="none",
        provider="openai",
    ),
    CLAUDE_SONNET_MODEL: ModelSpec(
        model=CLAUDE_SONNET_MODEL,
        reasoning=False,
        input_per_m=2.00,
        output_per_m=10.00,
        provider="anthropic",
    ),
    CLAUDE_OPUS_MODEL: ModelSpec(
        model=CLAUDE_OPUS_MODEL,
        reasoning=False,
        input_per_m=4.00,
        output_per_m=20.00,
        provider="anthropic",
    ),
    CLAUDE_HAIKU_MODEL: ModelSpec(
        model=CLAUDE_HAIKU_MODEL,
        reasoning=False,
        input_per_m=0.10,
        output_per_m=0.50,
        provider="anthropic",
        supports_sampling=False,
        long_prompt_over=100_000,
        long_input_per_m=0.50,
        long_output_per_m=2.50,
    ),
    STRONGEST_MODEL: ModelSpec(
        model=STRONGEST_MODEL,
        reasoning=False,
        input_per_m=8.00,
        output_per_m=40.00,
        provider="anthropic",
        effort="max",
        supports_sampling=False,
    ),
    ASTRA_MODEL: ModelSpec(
        model=ASTRA_MODEL,
        reasoning=True,
        input_per_m=8.00,
        output_per_m=40.00,
        reasoning_effort="low",
        provider="openai",
    ),
    GEMINI_MODEL: ModelSpec(
        model=GEMINI_MODEL,
        reasoning=True,
        input_per_m=4.00,
        output_per_m=20.00,
        reasoning_effort="low",
        provider="google",
    ),
}

#: The active-call inventory (#11042 slice 1): task -> the reader it feeds.
#: A task name is also its override suffix (``LLM_MODEL_HOOKS``). Adding a call
#: site means adding a row; the guard test refuses an unregistered task.
TASKS: dict[str, str] = {
    # services/llm.py
    "classify": "sport/category classification for events and futures",
    "classify_open_ended": "futures category when the closed list declines",
    "generate_tags": "futures market tags",
    "match_team_names": "admin provider team-name match",
    "normalize_team_name": "team identity normalisation",
    "classify_player_team": "player-to-team linking",
    "line_movement_explanation": "dormant: no caller in backend/app",
    "golf_live_commentary": "live golf commentary box",
    "market_disagreement_explanation": "event page source-disagreement note",
    "oscars_category_preview": "Oscars category previews",
    "oscars_movers_summary": "Oscars movers summary",
    "related_futures_summary": "dormant: no caller in backend/app",
    "audit_match": "matching audit verdicts",
    "event_taxonomy": "event taxonomy tags",
    "market_taxonomy": "futures market taxonomy tags",
    # tasks/enrich_markets.py
    "hooks": "Discover card hooks",
    "discover_metadata": "Discover LLM metadata (schema v1)",
    "cu_v2": "Content Understanding v2 profiles",
    "comparison_candidates": "Discover comparison pairs",
    "discover_eval": "Discover LLM review",
    "snippet_rephrase": "snippet angle rephrasing",
    # other
    "admin_diagnosis": "admin ops diagnosis panel",
    "bug_fixed_email": "bug-fixed notification email body",
    "radar_scout_report": "Probability Radar scout report, once per edition (#16662)",
    "factory_notes": "Factory floor and station captions",
    "testflight_screenshot_summary": "TestFlight bug-report screenshot description (249-A)",
    # utils/discover_fun_scout.py (#13102, Ruling 276: B)
    "fun_scout_tag": "Nightly fun scout tagging pass over open non-sports titles",
    "fun_scout_sets": "Nightly fun scout set-writing pass (Claude)",
    # utils/guess_daily_writer.py (#14482, Ruling 574: A; #14495 second look)
    "guess_daily_writer": "Nightly /guess daily card writing pass (#14482)",
    "guess_daily_second_look": "Nightly /guess second-look prompt-vs-outcome grounding check (#14495)",
    # utils/guess_rodeo_bank.py (#14919, Decision 671: A)
    "guess_rodeo_writer": "Stage 2 Rodeo single-card statement writer (#14919)",
    # tasks/guess_bots.py (#15273)
    "guess_bot_play": "An AI bot's own game on the day's fifteen /guess cards, once a night (#15273)",
    # utils/card_lines_writer.py (Call 383 Part 2, #15876)
    "discover_card_lines": "Discover card two-line name and second-line writer (#15876)",
    # Offline and scheduled ground-truth extraction scripts.
    "social_ground_truth": "extract structured claims from saved social posts",
    "enrich_ground_truth": "enrich saved ground-truth records for matching review",
}

#: Tasks whose default model is not ``REPLACEMENT_MODEL``: the Anthropic tasks, and the
#: five the owner holds on ``LEGACY_MODEL`` (Decision 922 C, ruled 2026-12-30). Every
#: other task asks the replacement by default from that day, ahead of the old model's
#: 2027-01-14 shutdown. The old model stays in ``MODELS`` so ``LLM_MODEL_<TASK>`` can
#: put one task back on it until that date.
#:
#: The five held tasks keep the old model until their targeted checks are done (due
#: 2027-01-07): the Dec 14 saved-input comparison found the replacement changing what
#: a number or a verdict means on the first four, and ``radar_scout_report`` was
#: registered after that comparison and has none. Releasing one is deleting its line
#: here, or ``LLM_MODEL_<TASK>`` set to the replacement. Nothing holds past the
#: shutdown date: ``resolve_model`` moves all five to the replacement on that day.
_TASK_DEFAULT_MODEL: dict[str, str] = {
    "fun_scout_sets": CLAUDE_SONNET_MODEL,
    "guess_daily_writer": STRONGEST_MODEL,
    "guess_daily_second_look": STRONGEST_MODEL,
    "guess_rodeo_writer": STRONGEST_MODEL,
    "discover_card_lines": STRONGEST_MODEL,
    "guess_bot_play": STRONGEST_MODEL,
    "cu_v2": LEGACY_MODEL,
    "audit_match": LEGACY_MODEL,
    "oscars_category_preview": LEGACY_MODEL,
    "oscars_movers_summary": LEGACY_MODEL,
    "radar_scout_report": LEGACY_MODEL,
}


def default_model_for_task(task: str) -> str:
    """Return the default model registered for ``task``."""
    if task not in TASKS:
        raise UnsupportedModelError(f"unregistered LLM task {task!r}")
    return _TASK_DEFAULT_MODEL.get(task, REPLACEMENT_MODEL)

#: Pre-registry per-family override, still honoured so an existing deployment
#: setting keeps its meaning. Neither production app sets it (2026-10-14 read).
_LEGACY_ENV: dict[str, str] = {
    task: "DISCOVER_LLM_MODEL"
    for task in ("discover_metadata", "cu_v2", "comparison_candidates", "discover_eval")
}


def _today_utc() -> date:
    return datetime.now(timezone.utc).date()


def live_model(model: str, *, today: Optional[date] = None) -> str:
    """``model``, or its recorded replacement once its shutdown date has come."""
    spec = MODELS.get(model)
    if spec is None:
        raise UnsupportedModelError(f"no recorded request shape/price for model {model!r}")
    if spec.shutdown is None or (today or _today_utc()) < spec.shutdown:
        return model
    if spec.replacement not in MODELS:
        raise UnsupportedModelError(f"{spec.model} is shut down and has no recorded replacement")
    return spec.replacement


def resolve_model(
    task: str,
    *,
    today: Optional[date] = None,
    model_override: Optional[str] = None,
) -> str:
    """The model ``task`` should call now.

    Order when ``model_override`` is ``None``: ``LLM_MODEL_<TASK>``, the task's
    pre-registry variable, ``LLM_MODEL`` (for tasks sharing the same provider
    family as ``LLM_MODEL``), then the task's registered default. Raises
    ``UnsupportedModelError`` for an unregistered task or an unrecorded model.
    """
    if task not in TASKS:
        raise UnsupportedModelError(f"unregistered LLM task {task!r}")
    if model_override is not None:
        model = str(model_override).strip()
        if not model:
            raise UnsupportedModelError(f"no recorded request shape/price for model {model_override!r}")
    else:
        default_model = default_model_for_task(task)
        default_provider = MODELS[default_model].provider
        global_override = (os.getenv("LLM_MODEL") or "").strip() or None
        if (
            global_override is not None
            and global_override in MODELS
            and MODELS[global_override].provider != default_provider
        ):
            # Never let a global OpenAI migration override (e.g. LLM_MODEL=gpt-6-luna)
            # silently redirect an Anthropic task onto OpenAI (or vice versa).
            global_override = None
        candidates = (
            os.getenv(f"LLM_MODEL_{task.upper()}"),
            os.getenv(_LEGACY_ENV[task]) if task in _LEGACY_ENV else None,
            global_override,
        )
        model = next((c.strip() for c in candidates if c and c.strip()), default_model)
    live = live_model(model, today=today)
    if live != model:
        logger.warning(
            "LLM task %s configured for %s, shut down %s; using %s",
            task, model, MODELS[model].shutdown, live,
        )
    return live


_UNSET: Any = object()
VALID_ANTHROPIC_EFFORTS: frozenset[str] = frozenset({"low", "medium", "high", "xhigh", "max"})

#: Tasks that ask an Anthropic model for an effort other than the model's own
#: (``ModelSpec.effort``). Recorded here and not in the caller, so the effort a task
#: runs at is read in one place and ``LLM_EFFORT_<TASK>`` governs it.
_TASK_DEFAULT_EFFORT: dict[str, str] = {
    # Call 187: "high second look". The Daily's two verification calls (the grounding
    # check and the day-overlap check) share this task and this effort.
    "guess_daily_second_look": "high",
    # One short game a night, held under $1 for all three bots (#15273).
    "guess_bot_play": "low",
}


def default_effort_for_task(task: str) -> Optional[str]:
    """The effort registered for ``task`` itself, or ``None`` when it uses its model's."""
    if task not in TASKS:
        raise UnsupportedModelError(f"unregistered LLM task {task!r}")
    return _TASK_DEFAULT_EFFORT.get(task)


def effort_for_task(task: str, model: str) -> Optional[str]:
    """The Anthropic effort ``task`` asks ``model`` for, or ``None`` when none is sent.

    Order: ``LLM_EFFORT_<TASK>``, the task's registered default, the model's own.
    The variable fails closed: a value outside ``VALID_ANTHROPIC_EFFORTS``, or any
    value while the task's model is not an Anthropic one, raises
    ``UnsupportedModelError`` and the call site takes its existing fallback. A call
    site that passes its own effort (the Daily writer's high-then-medium ladder) is
    not governed by the variable: an explicit argument is that call's own choice.
    """
    if task not in TASKS:
        raise UnsupportedModelError(f"unregistered LLM task {task!r}")
    spec = MODELS.get(model)
    if spec is None:
        raise UnsupportedModelError(f"no recorded request shape/price for model {model!r}")
    configured = (os.getenv(f"LLM_EFFORT_{task.upper()}") or "").strip()
    if configured:
        return validate_effort_override(model, configured)
    if spec.provider != "anthropic":
        return None
    return _TASK_DEFAULT_EFFORT.get(task, spec.effort)


def validate_effort_override(model: str, effort_override: Any) -> Optional[str]:
    """Validate an explicit Anthropic effort override against ``VALID_ANTHROPIC_EFFORTS``."""
    if effort_override is None:
        return None
    if not isinstance(effort_override, str):
        raise UnsupportedModelError(f"invalid effort override {effort_override!r} for model {model!r}")
    stripped = effort_override.strip()
    if not stripped:
        return None
    spec = MODELS.get(model)
    if spec is None:
        raise UnsupportedModelError(f"no recorded request shape/price for model {model!r}")
    if spec.provider != "anthropic":
        raise UnsupportedModelError(f"effort override {stripped!r} is only supported for Anthropic models, not {model!r}")
    if stripped not in VALID_ANTHROPIC_EFFORTS:
        raise UnsupportedModelError(
            f"unsupported Anthropic effort {stripped!r} for model {model!r}; expected one of {sorted(VALID_ANTHROPIC_EFFORTS)}"
        )
    return stripped


def chat_request_kwargs(
    task: str,
    *,
    max_output_tokens: int,
    temperature: float,
    today: Optional[date] = None,
    model_override: Optional[str] = None,
    effort_override: Any = _UNSET,
) -> dict[str, Any]:
    """Chat Completions arguments for ``task``: model, token limit, sampling.

    The caller adds ``messages`` and, where it already uses one,
    ``response_format``. ``max_output_tokens`` is the visible-output budget the
    call site has always had; with ``reasoning_effort="none"`` no hidden
    reasoning tokens compete for it.
    """
    model = resolve_model(task, today=today, model_override=model_override)
    return model_request_kwargs(
        model,
        max_output_tokens=max_output_tokens,
        temperature=temperature,
        effort_override=(
            effort_for_task(task, model) if effort_override is _UNSET else effort_override
        ),
    )


def model_request_kwargs(
    model: str, *, max_output_tokens: int, temperature: float, effort_override: Any = _UNSET,
) -> dict[str, Any]:
    """The request shape one recorded model takes. Features ask by task instead."""
    spec = MODELS[model]
    if spec.reasoning:
        kwargs: dict[str, Any] = {
            "model": model,
            "max_completion_tokens": max_output_tokens,
            "reasoning_effort": spec.reasoning_effort,
        }
        # Sampling parameters are accepted only without reasoning; with any
        # other effort they are dropped rather than sent to be refused.
        if spec.reasoning_effort == "none":
            kwargs["temperature"] = temperature
        return kwargs
    kwargs_out: dict[str, Any] = {"model": model, "max_tokens": max_output_tokens}
    if spec.supports_sampling:
        kwargs_out["temperature"] = temperature
    effective_effort = (
        spec.effort
        if effort_override is _UNSET
        else validate_effort_override(model, effort_override)
    )
    if effective_effort is not None:
        kwargs_out["output_config"] = {"effort": effective_effort}
    return kwargs_out


#: Chat Completions frames each message with a few special tokens and primes
#: the reply with a few more (3-4 each today). Both are over-provisioned: the
#: bound below is a reservation, and a low bound would undercount.
_MESSAGE_FRAME_TOKENS = 8
_REPLY_PRIMER_TOKENS = 8


def prompt_tokens_upper_bound(messages: Any) -> int:
    """An upper bound on the prompt tokens ``messages`` will be billed for.

    Byte-level BPE tokens each cover at least one byte, so a message's UTF-8
    byte count bounds its token count without loading a tokenizer. Non-string
    fields are counted as their JSON text, which is longer than what is sent.
    """
    import json

    total = _REPLY_PRIMER_TOKENS
    for message in messages:
        total += _MESSAGE_FRAME_TOKENS
        for value in message.values():
            text = value if isinstance(value, str) else json.dumps(value, default=str)
            total += len(text.encode("utf-8"))
    return total


def cost_upper_bound_usd(model: str, messages: Any, max_output_tokens: int) -> float:
    """The most one request can be billed: the prompt bound plus a full answer.

    With ``max_completion_tokens`` the output limit caps reasoning and visible
    tokens together, so it bounds both. Raises ``UnsupportedModelError`` for an
    unrecorded model — an unpriced call cannot be reserved.
    """
    spec = MODELS.get(model)
    if spec is None:
        raise UnsupportedModelError(f"no recorded price for model {model!r}")
    prompt = prompt_tokens_upper_bound(messages)
    input_per_m, output_per_m = spec.rates_for_prompt(prompt)
    return (prompt * input_per_m + max_output_tokens * output_per_m) / 1_000_000


def extract_advisor_iteration_tokens(usage: Any) -> tuple[int, int]:
    """Sum `(input_tokens, output_tokens)` across `usage.iterations[]` `advisor_message` entries (Call 188)."""
    if usage is None:
        return 0, 0
    iterations = usage.get("iterations") if isinstance(usage, dict) else getattr(usage, "iterations", None)
    if not iterations:
        return 0, 0
    adv_in = 0
    adv_out = 0
    for item in iterations:
        itype = item.get("type") if isinstance(item, dict) else getattr(item, "type", None)
        if itype != "advisor_message":
            continue
        it_in = item.get("input_tokens") if isinstance(item, dict) else getattr(item, "input_tokens", 0)
        it_out = item.get("output_tokens") if isinstance(item, dict) else getattr(item, "output_tokens", 0)
        if isinstance(it_in, int) and it_in > 0:
            adv_in += it_in
        if isinstance(it_out, int) and it_out > 0:
            adv_out += it_out
    return adv_in, adv_out


def _usage_field(usage: Any, name: str) -> Any:
    if isinstance(usage, dict):
        return usage.get(name)
    return getattr(usage, name, None)


def _optional_nonneg_int(usage: Any, name: str) -> tuple[bool, int]:
    raw = _usage_field(usage, name)
    if raw is None:
        return True, 0
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return False, 0
    return True, raw


#: Anthropic 5-minute ephemeral prompt-cache multipliers relative to base input price.
ANTHROPIC_CACHE_WRITE_MULTIPLIER = 1.25
ANTHROPIC_CACHE_READ_MULTIPLIER = 0.10


def estimate_cost_usd(
    model: str,
    usage: Any,
    *,
    advisor_model: Optional[str] = None,
) -> Optional[float]:
    """USD for one response's ``usage``, or ``None`` when it cannot be known.

    ``None`` for an unrecorded model or a response with no usable token counts.
    Supports both OpenAI (``prompt_tokens`` / ``completion_tokens``) and
    Anthropic (``input_tokens`` / ``output_tokens`` plus optional
    ``cache_creation_input_tokens`` at 1.25x, ``cache_read_input_tokens`` at
    0.10x, and ``usage.iterations[]`` ``advisor_message`` tokens billed at
    ``advisor_model``'s rate per Call 188).
    """
    spec = MODELS.get(model)
    if spec is None or usage is None:
        return None
    prompt = getattr(usage, "prompt_tokens", None)
    completion = getattr(usage, "completion_tokens", None)
    is_anthropic_usage = False
    if prompt is None and completion is None:
        is_anthropic_usage = True
        prompt = getattr(usage, "input_tokens", None)
        completion = getattr(usage, "output_tokens", None)
    if isinstance(prompt, bool) or isinstance(completion, bool):
        return None
    if not isinstance(prompt, int) or not isinstance(completion, int):
        return None
    if prompt < 0 or completion < 0:
        return None
    if spec.provider == "google":
        # Google bills thinking as output. Where it is in the total and not in the completion
        # count, the difference is still charged.
        total_tokens = getattr(usage, "total_tokens", None)
        if isinstance(total_tokens, int) and not isinstance(total_tokens, bool):
            completion = max(completion, total_tokens - prompt)
    cache_write_tok = 0
    cache_read_tok = 0
    if is_anthropic_usage or spec.provider == "anthropic":
        ok_w, cache_write_tok = _optional_nonneg_int(usage, "cache_creation_input_tokens")
        ok_r, cache_read_tok = _optional_nonneg_int(usage, "cache_read_input_tokens")
        if not ok_w or not ok_r:
            return None
    input_per_m, output_per_m = spec.rates_for_prompt(prompt + cache_write_tok + cache_read_tok)
    input_cost_per_m = (
        prompt
        + cache_write_tok * ANTHROPIC_CACHE_WRITE_MULTIPLIER
        + cache_read_tok * ANTHROPIC_CACHE_READ_MULTIPLIER
    ) * input_per_m
    total = (input_cost_per_m + completion * output_per_m) / 1_000_000
    adv_in, adv_out = extract_advisor_iteration_tokens(usage)
    if adv_in or adv_out:
        adv_spec = MODELS.get(advisor_model or STRONGEST_MODEL)
        if adv_spec is None:
            return None
        total += (adv_in * adv_spec.input_per_m + adv_out * adv_spec.output_per_m) / 1_000_000
    return total
