"""Tests for Anthropic CI & backend spend controls (#11042)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from app.services import llm_request
from app.services.llm_models import (
    CLAUDE_SONNET_MODEL,
    STRONGEST_MODEL,
    estimate_cost_usd,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DAY = date(2025, 6, 15)


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    from datetime import datetime, timezone

    monkeypatch.setattr(llm_request, "_utc_now", lambda: datetime(2025, 6, 15, 12, 0, tzinfo=timezone.utc))


def test_bug_report_triage_uses_haiku_with_turn_and_dollar_caps():
    wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "bug-report-triage.yml").read_text())
    args = wf["jobs"]["triage"]["steps"][1]["with"]["claude_args"]
    assert "--model claude-haiku-5-5" in args
    assert "--model claude-sonnet-5-5" not in args
    assert "--max-turns 12" in args
    assert "--max-budget-usd 0.25" in args
    assert "--json-schema" in args


def test_tier_b_review_caps_ordinary_prs_and_rechecks_before_launch():
    wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "tier-b-review.yml").read_text())
    steps = wf["jobs"]["review"]["steps"]
    by_id = {s.get("id"): s for s in steps if s.get("id")}
    assert "still_needed" in by_id
    assert by_id["still_needed"]["if"] == "steps.ci.outputs.ready == 'true'"
    assert by_id["review_started"]["if"] == "steps.ci.outputs.ready == 'true' && steps.still_needed.outputs.proceed == 'true'"

    claude_step = next(s for s in steps if s.get("uses") == "anthropics/claude-code-action@v1")
    assert claude_step["if"] == "steps.ci.outputs.ready == 'true' && steps.still_needed.outputs.proceed == 'true'"
    args = claude_step["with"]["claude_args"]
    assert "codex/eval-reviewer-" in args
    assert "--max-turns 60" in args
    assert "--max-turns 25" in args
    assert "--max-budget-usd 0.40" in args
    assert "--max-budget-usd 1.50" in args


@pytest.mark.parametrize(
    "configured, sent",
    [(None, "high"), ("medium", "medium"), ("low", "low"), ("max", "max")],
)
def test_the_second_look_sends_the_registrys_effort_through_the_request_layer(monkeypatch, configured, sent):
    """The Daily's verification calls pass no effort of their own (#11042). What goes out
    is the registry's "high" (Call 187) until LLM_EFFORT_GUESS_DAILY_SECOND_LOOK says otherwise."""
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_MODEL_GUESS_DAILY_SECOND_LOOK", raising=False)
    if configured is None:
        monkeypatch.delenv("LLM_EFFORT_GUESS_DAILY_SECOND_LOOK", raising=False)
    else:
        monkeypatch.setenv("LLM_EFFORT_GUESS_DAILY_SECOND_LOOK", configured)
    llm_request.set_ledger(llm_request.MemoryBudgetLedger())
    received: list[dict] = []

    class _Client:
        class _Messages:
            def create(self, **kwargs):
                received.append(dict(kwargs))
                return SimpleNamespace(usage=SimpleNamespace(input_tokens=10, output_tokens=5))

        messages = _Messages()

    result = llm_request.complete_chat_detailed(
        "guess_daily_second_look",
        _Client(),
        messages=[{"role": "user", "content": "Check these cards."}],
        max_output_tokens=200,
        temperature=0.0,
        today=DAY,
    )
    assert result.model == STRONGEST_MODEL
    assert [call["output_config"] for call in received] == [{"effort": sent}]
    assert "temperature" not in received[0]


def test_an_unknown_second_look_effort_refuses_before_any_request(monkeypatch):
    from app.services.llm_models import UnsupportedModelError

    monkeypatch.setenv("LLM_EFFORT_GUESS_DAILY_SECOND_LOOK", "ultra")
    llm_request.set_ledger(llm_request.MemoryBudgetLedger())
    received: list[dict] = []

    class _Client:
        class _Messages:
            def create(self, **kwargs):
                received.append(dict(kwargs))

        messages = _Messages()

    with pytest.raises(UnsupportedModelError):
        llm_request.complete_chat_detailed(
            "guess_daily_second_look",
            _Client(),
            messages=[{"role": "user", "content": "Check these cards."}],
            max_output_tokens=200,
            temperature=0.0,
            today=DAY,
        )
    assert received == []


def test_anthropic_prompt_caching_attached_only_when_large_and_supported():
    ledger = llm_request.MemoryBudgetLedger()
    llm_request.set_ledger(ledger)

    long_messages = [
        {"role": "system", "content": "R" * 5000},
        {"role": "user", "content": "Write cards."},
    ]
    short_messages = [
        {"role": "system", "content": "Short."},
        {"role": "user", "content": "Hi."},
    ]

    received: list[dict] = []

    class _CachingClient:
        class _Messages:
            def create(self, **kwargs):
                received.append(dict(kwargs))
                return SimpleNamespace(
                    usage=SimpleNamespace(
                        input_tokens=100,
                        cache_creation_input_tokens=1200,
                        cache_read_input_tokens=0,
                        output_tokens=200,
                    )
                )

        messages = _Messages()

    # Large prompt gets automatic ephemeral cache_control.
    res_long = llm_request.complete_chat_detailed(
        "fun_scout_sets",
        _CachingClient(),
        messages=long_messages,
        max_output_tokens=500,
        temperature=0.2,
        today=DAY,
    )
    assert received[-1]["cache_control"] == {"type": "ephemeral"}
    # Sonnet 5.5: $2/$10 per MTok; cache write = 1.25 * $2 = $2.50/MTok.
    expected_write_cost = (100 * 2.0 + 1200 * 2.5 + 200 * 10.0) / 1_000_000
    assert res_long.cost_usd == pytest.approx(expected_write_cost)

    # Short prompt does NOT send cache_control.
    llm_request.complete_chat_detailed(
        "fun_scout_sets",
        _CachingClient(),
        messages=short_messages,
        max_output_tokens=500,
        temperature=0.2,
        today=DAY,
    )
    assert "cache_control" not in received[-1]

    # Strict stub without cache_control kwarg does NOT crash even on a large prompt.
    strict_received: list[dict] = []

    class _StrictClient:
        class _Messages:
            def create(self, *, max_tokens, messages, model, system=None):
                strict_received.append({"model": model, "max_tokens": max_tokens})
                return SimpleNamespace(usage=SimpleNamespace(input_tokens=50, output_tokens=10))

        messages = _Messages()

    llm_request.complete_chat_detailed(
        "fun_scout_sets",
        _StrictClient(),
        messages=long_messages,
        max_output_tokens=500,
        temperature=0.2,
        today=DAY,
    )
    assert strict_received == [{"model": CLAUDE_SONNET_MODEL, "max_tokens": 500}]


def test_estimate_cost_usd_prices_anthropic_cache_reads_and_fails_closed():
    # Fable 5.2: $8/$40 per MTok. Cache read = 0.10 * $8 = $0.80/MTok.
    cached_usage = SimpleNamespace(
        input_tokens=200,
        cache_creation_input_tokens=0,
        cache_read_input_tokens=10_000,
        output_tokens=500,
    )
    expected = (200 * 8.0 + 10_000 * 0.8 + 500 * 40.0) / 1_000_000
    assert estimate_cost_usd(STRONGEST_MODEL, cached_usage) == pytest.approx(expected)

    # Malformed cache token counts fail closed to None rather than counting as free.
    for bad in (-1, "100", True):
        bad_usage = SimpleNamespace(
            input_tokens=100,
            cache_read_input_tokens=bad,
            output_tokens=50,
        )
        assert estimate_cost_usd(STRONGEST_MODEL, bad_usage) is None
