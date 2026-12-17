"""Tests for Decision 683: A — nightly writer Opus upgrade, examples, statement gate, judge checks, context log, retry subjects."""

from __future__ import annotations

import copy
import json
import re
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles

from app.services.llm_models import MODELS, STRONGEST_MODEL, chat_request_kwargs, default_model_for_task, resolve_model
from app.services.llm_request import MemoryBudgetLedger, _anthropic_payload, set_ledger
from app.utils.guess_daily import load_daily_schedule
from app.utils.guess_daily_writer import (
    MAX_WRITER_CALLS_PER_NIGHT,
    MAX_WRITER_COST_USD_PER_NIGHT,
    MAX_WRITER_TOKENS_PER_NIGHT,
    SECOND_LOOK_MAX_OUTPUT_TOKENS,
    WRITER_CUTOFF_RETRY_MAX_OUTPUT_TOKENS,
    WRITER_MAX_OUTPUT_TOKENS,
    WRITER_STEP_MAX_OUTPUT_TOKENS,
    _build_writer_messages,
    _card_subject_keys,
    _log_writer_card,
    _prompt_is_question,
    _select_schedule_examples,
    filter_candidate_pool_for_day,
    validate_written_card,
    write_guess_daily_day,
)
from tests.test_guess_daily_writer_14482 import _detail_for, _fake_openai_client, _plan_from_cards, _sample_written_cards


def _past_now() -> datetime:
    return datetime(2025, 6, 15, 3, 0, tzinfo=timezone.utc)


def _past_details(base_mid: int = 900000) -> dict[int, dict]:
    now = _past_now()
    stamp = (now - timedelta(hours=1)).isoformat()
    future_iso = (now + timedelta(days=90)).isoformat()
    may_iso = datetime(2026, 5, 15, 0, 0, tzinfo=timezone.utc).isoformat()
    july_iso = datetime(2025, 7, 15, 0, 0, tzinfo=timezone.utc).isoformat()
    august_iso = datetime(2025, 8, 15, 0, 0, tzinfo=timezone.utc).isoformat()
    details: dict[int, dict] = {
        base_mid + 1: dict(
            _detail_for(base_mid + 1, [("Yes", 0.72), ("No", 0.28)], stamp=stamp, name="Will Boston finish top two in the East?"),
            description="Two wins separate the top three teams in the East.",
        ),
        base_mid + 2: _detail_for(base_mid + 2, [("Yes", 0.68), ("No", 0.32)], stamp=stamp, name="Will Dune win Best Sound?"),
        base_mid + 3: _detail_for(base_mid + 3, [("Yes", 0.44), ("No", 0.56)], stamp=stamp, name="Will Severance win Best Drama Series?"),
        base_mid + 4: _detail_for(base_mid + 4, [("Yes", 0.31), ("No", 0.69)], stamp=stamp, name="Will Starship complete orbital refuel test by May?", resolution_date=may_iso),
        base_mid + 5: dict(
            _detail_for(base_mid + 5, [("Yes", 0.64), ("No", 0.36)], stamp=stamp, name="Will Edmonton reach the Western Conference Final?"),
            description="Clubs sit near the top of their divisions.",
        ),
        base_mid + 6: dict(
            _detail_for(base_mid + 6, [("Yes", 0.46), ("No", 0.54)], stamp=stamp, name="Will Florida win the Eastern Conference again?"),
            description="Clubs sit near the top of their divisions.",
        ),
        base_mid + 7: _detail_for(base_mid + 7, [("Yes", 0.61), ("No", 0.39)], stamp=stamp, name="Will Taylor Swift announce a fall stadium residency?"),
        base_mid + 11: _detail_for(base_mid + 11, [("Yes", 0.42), ("No", 0.58)], stamp=stamp, name="Will nuclear fusion startup sign a utility deal by July?", resolution_date=july_iso),
        base_mid + 12: _detail_for(base_mid + 12, [("Yes", 0.74), ("No", 0.26)], stamp=stamp, name="Will Denver finish with twelve regular wins?"),
        base_mid + 13: _detail_for(base_mid + 13, [("Yes", 0.55), ("No", 0.45)], stamp=stamp, name="Will Wicked finish top two at the weekend box office?"),
        base_mid + 20: _detail_for(base_mid + 20, [("AlphaCell", 0.42), ("BetaVolt", 0.28), ("GammaGrid", 0.18), ("DeltaIon", 0.12)], stamp=stamp, name="Who leads next quarter's battery cost race?"),
        base_mid + 21: _detail_for(base_mid + 21, [("FilmOne", 0.40), ("FilmTwo", 0.30), ("FilmThree", 0.18), ("FilmFour", 0.12)], stamp=stamp, name="Who leads best picture frontrunners this week?"),
    }
    for offset, (name, res_iso) in enumerate(
        [
            ("Will Portland finish above Seattle in the division standings?", future_iso),
            ("Will The Bear win another best comedy acting trophy?", future_iso),
            ("Will robotaxi permits clear Austin city council vote by August?", august_iso),
            ("Will Kansas claim a top-four tournament seed on Selection Sunday?", future_iso),
            ("Will high-speed rail clear Nevada environmental review in spring?", future_iso),
        ],
        start=31,
    ):
        details[base_mid + offset] = _detail_for(base_mid + offset, [("Yes", 0.61), ("No", 0.39)], stamp=stamp, name=name, resolution_date=res_iso)
    return details


def test_writer_and_second_look_default_to_strongest_and_budget_683a():
    assert STRONGEST_MODEL == "claude-fable-5-2"
    assert default_model_for_task("guess_daily_writer") == STRONGEST_MODEL
    assert default_model_for_task("guess_daily_second_look") == STRONGEST_MODEL
    assert resolve_model("guess_daily_writer", today=date(2025, 6, 15)) == STRONGEST_MODEL
    assert resolve_model("guess_daily_second_look", today=date(2025, 6, 15)) == STRONGEST_MODEL
    spec = MODELS[STRONGEST_MODEL]
    assert spec.provider == "anthropic"
    assert spec.input_per_m == 8.00
    assert spec.output_per_m == 40.00
    assert spec.effort == "max"
    assert spec.supports_sampling is False
    assert MAX_WRITER_TOKENS_PER_NIGHT == 400_000
    assert MAX_WRITER_CALLS_PER_NIGHT == 8
    assert MAX_WRITER_COST_USD_PER_NIGHT == 12.00
    assert WRITER_MAX_OUTPUT_TOKENS == 24_000
    assert WRITER_STEP_MAX_OUTPUT_TOKENS == {"easy": 24_000, "medium": 28_000, "hard": 24_000}
    assert WRITER_CUTOFF_RETRY_MAX_OUTPUT_TOKENS == 32_000
    assert SECOND_LOOK_MAX_OUTPUT_TOKENS == 16_000

    for task_name in ("guess_daily_writer", "guess_daily_second_look"):
        req = chat_request_kwargs(task_name, max_output_tokens=24_000, temperature=0.4, today=date(2025, 6, 15))
        assert req == {
            "model": STRONGEST_MODEL,
            "max_tokens": 24_000,
            "output_config": {"effort": "max"},
        }
        assert "temperature" not in req


def test_anthropic_payload_strips_unsupported_params_and_forwards_output_config_684a():
    req = chat_request_kwargs("guess_daily_writer", max_output_tokens=24_000, temperature=0.4, today=date(2025, 6, 15))
    payload = _anthropic_payload(
        req,
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}],
        {
            "response_format": {"type": "json_object"},
            "temperature": 0.4,
            "top_p": 0.9,
            "top_k": 40,
            "thinking": {"type": "disabled"},
            "tool_choice": {"type": "any"},
        },
    )
    assert payload["model"] == STRONGEST_MODEL
    assert payload["max_tokens"] == 24_000
    assert payload["output_config"] == {"effort": "max"}
    assert payload["system"] == "sys"
    for forbidden in ("temperature", "top_p", "top_k", "response_format", "thinking", "tool_choice"):
        assert forbidden not in payload


@pytest.mark.asyncio
async def test_writer_and_second_look_share_single_night_budget_cap_683a():
    set_ledger(MemoryBudgetLedger())
    now = _past_now()
    details = _past_details()
    cards = _sample_written_cards()
    writer_client = _fake_openai_client([cards[0]], p_tok=500, c_tok=32_000)

    sl_called = {"count": 0}

    def _sl_create(**kwargs):
        sl_called["count"] += 1
        return SimpleNamespace(
            content=[
                SimpleNamespace(
                    type="text",
                    text=json.dumps({"verdicts": [{"idx": 0, "ok": True, "context_leans": False, "casual_fan_knows": True, "reason": "ok"}]}),
                )
            ],
            usage=SimpleNamespace(input_tokens=200, output_tokens=50),
        )

    sl_client = SimpleNamespace(messages=SimpleNamespace(create=_sl_create))

    # Tight budget lets writer reserve, then blocks second look sharing the same JobBudget.
    day_entry, metrics = await write_guess_daily_day(
        target_day=date(2025, 6, 16),
        candidates=[{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}],
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=writer_client,
        second_look_client=sl_client,
        max_calls=1,
        max_cost_usd=3.00,
        today=date(2025, 6, 15),
    )
    assert day_entry is None
    assert sl_called["count"] == 0
    assert metrics["second_look_errors"] == 1
    assert metrics["rejections"].get("second_look_unverified") == 1


def test_select_schedule_examples_returns_four_older_cards_for_form_only_683a(monkeypatch):
    # Real daily_schedule.json gives 4 cards of the step's kinds when target_day is >=7 days after earliest day.
    schedule = load_daily_schedule()
    earliest_day = date.fromisoformat(min(schedule["days"].keys()))
    qualified_target = earliest_day + timedelta(days=10)

    easy_ex = _select_schedule_examples(qualified_target, "easy")
    medium_ex = _select_schedule_examples(qualified_target, "medium")
    hard_ex = _select_schedule_examples(qualified_target, "hard")

    assert len(easy_ex) == 4
    assert [c["kind"] for c in easy_ex].count("side") == 2
    assert [c["kind"] for c in easy_ex].count("versus") == 2
    assert len(medium_ex) == 4
    assert [c["kind"] for c in medium_ex].count("four") == 2
    assert [c["kind"] for c in medium_ex].count("leader") == 2
    assert len(hard_ex) == 4
    assert all(c["kind"] == "chance" for c in hard_ex)

    for card in easy_ex + medium_ex + hard_ex:
        assert "id" not in card
        assert "source" not in card
        assert "market_id" not in card
        for opt in card.get("options") or ():
            assert "market_id" not in opt

    # Cutoff boundary: a schedule day 6 days old must NOT leak; 7 days old IS eligible.
    fake_schedule = {
        "days": {
            "2025-06-08": {
                "step_cards": {
                    "hard": [
                        {
                            "id": "old1",
                            "kind": "chance",
                            "topic": "Sports",
                            "emoji": "🏀",
                            "extras": ["🔥", "🏆"],
                            "prompt": f"Old team {i} wins championship",
                            "short": f"Old team {i}",
                            "context": "Neutral context line.",
                            "roastHigh": "{n} said {g}% on Old.",
                            "roastLow": "{n} said {g}% on Old.",
                            "source": {"market_id": i, "outcome_name": "Yes"},
                        }
                        for i in range(1, 6)
                    ]
                }
            },
            "2025-06-09": {
                "step_cards": {
                    "hard": [
                        {
                            "id": "too_recent",
                            "kind": "chance",
                            "topic": "Stars",
                            "emoji": "🎬",
                            "extras": ["🎥", "⭐"],
                            "prompt": "Too recent movie breaks record",
                            "short": "Too recent movie",
                            "context": "Should not appear on 2025-06-15.",
                            "roastHigh": "{n} said {g}% on Too.",
                            "roastLow": "{n} said {g}% on Too.",
                            "source": {"market_id": 99, "outcome_name": "Yes"},
                        }
                    ]
                }
            },
        }
    }
    monkeypatch.setattr("app.utils.guess_daily_writer.load_daily_schedule", lambda: fake_schedule)

    picked = _select_schedule_examples(date(2025, 6, 15), "hard")
    assert len(picked) == 4
    assert all("Old team" in c["prompt"] for c in picked)
    assert not any("Too recent" in c["prompt"] for c in picked)

    msgs = _build_writer_messages(
        target_day=date(2025, 6, 15),
        target_step="hard",
        needed_count=7,
        candidates=[{"id": 1, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 70]]}],
    )
    sys_prompt = msgs[0]["content"]
    user_payload = json.loads(msgs[1]["content"])
    assert "FORM EXAMPLES ONLY" in sys_prompt
    assert "NEVER copy, paraphrase, or reuse" in sys_prompt
    assert len(user_payload["form_examples_do_not_reuse"]) == 4


def test_statement_not_question_gate_for_side_four_and_chance_683a():
    now = _past_now()
    details = _past_details()
    cards = _sample_written_cards()
    side_card = next(c for c in cards if c["kind"] == "side")
    four_card = next(c for c in cards if c["kind"] == "four")
    chance_card = next(c for c in cards if c["kind"] == "chance")
    versus_card = next(c for c in cards if c["kind"] == "versus")
    leader_card = next(c for c in cards if c["kind"] == "leader")

    question_prompts = [
        "Will Boston finish top two in the East?",
        "Will Boston finish top two in the East",
        "How likely is Boston to finish top two?",
        "What are the odds Boston finishes top two",
        "Do the Celtics reach the Finals this season",
    ]
    for q_prompt in question_prompts:
        for step_key, base in (("easy", side_card), ("medium", four_card), ("hard", chance_card)):
            reasons: list[str] = []
            bad = dict(base, prompt=q_prompt)
            assert not validate_written_card(
                bad,
                expected_step=step_key,
                market_details=details,
                reference_time=now,
                day_seed="2025-06-16",
                played_fps=set(),
                reasons_out=reasons,
            )
            assert reasons == ["statement_is_a_question"]

    # Versus and leader prompts MUST keep working as questions.
    assert validate_written_card(
        versus_card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-06-16",
        played_fps=set(),
    )
    assert validate_written_card(
        leader_card,
        expected_step="medium",
        market_details=details,
        reference_time=now,
        day_seed="2025-06-16",
        played_fps=set(),
    )

    # Proper name "Will Smith..." is a statement, not a question.
    assert not _prompt_is_question("Will Smith wins another trophy this season")

    # Every hand-written side, four, and chance prompt in daily_schedule.json must pass.
    schedule = load_daily_schedule()
    for day_key, day_entry in schedule["days"].items():
        for step_key in ("easy", "medium", "hard"):
            for card in day_entry["step_cards"][step_key]:
                if card["kind"] in ("side", "four", "chance"):
                    assert not _prompt_is_question(card["prompt"]), (
                        f"{day_key} {step_key} {card['id']} falsely flagged: {card['prompt']!r}"
                    )


@pytest.mark.asyncio
async def test_second_look_judge_checks_context_leans_and_casual_fan_and_logs_context_683a(caplog):
    set_ledger(MemoryBudgetLedger())
    now = _past_now()
    details = _past_details()
    cards = _sample_written_cards()

    easy_cards = [c for c in cards if c["kind"] in ("side", "versus")]
    sl_messages_seen: list[dict] = []

    def _sl_judge(**kwargs):
        sl_messages_seen.append(kwargs)
        payload = {
            "verdicts": [
                {"idx": 0, "ok": True, "context_leans": False, "casual_fan_knows": True, "reason": "ok"},
                {"idx": 1, "ok": True, "context_leans": True, "casual_fan_knows": True, "reason": "hint gives away favorite"},
                {"idx": 2, "ok": True, "context_leans": False, "casual_fan_knows": False, "reason": "niche subject"},
                {"idx": 3, "ok": False, "context_leans": False, "casual_fan_knows": True, "reason": "inverted outcome"},
                {"idx": 4, "ok": True, "context_leans": False, "casual_fan_knows": True, "reason": "ok"},
            ]
        }
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(payload))],
            usage=SimpleNamespace(input_tokens=300, output_tokens=90),
        )

    writer_client = _fake_openai_client(easy_cards, p_tok=400, c_tok=600)
    sl_client = SimpleNamespace(messages=SimpleNamespace(create=_sl_judge))

    with caplog.at_level("INFO", logger="app.utils.guess_daily_writer"):
        _entry, metrics = await write_guess_daily_day(
            target_day=date(2025, 6, 16),
            candidates=[{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}],
            market_details=details,
            played_fps=set(),
            reference_time=now,
            client=writer_client,
            second_look_client=sl_client,
            max_calls=1,
            today=date(2025, 6, 15),
        )

    assert len(sl_messages_seen) == 1
    judge_sys = sl_messages_seen[0]["system"]
    judge_user = json.loads(sl_messages_seen[0]["messages"][0]["content"])
    assert "context_leans" in judge_sys
    assert "casual_fan_knows" in judge_sys
    assert judge_user["cards"][0]["context"] == easy_cards[0]["context"]
    assert "%" not in json.dumps(judge_user)

    assert metrics["second_look_checked"] == 5
    assert metrics["second_look_refused"] == 3
    assert metrics["rejections"]["second_look_context_leans"] == 1
    assert metrics["rejections"]["second_look_obscure_subject"] == 1
    assert metrics["rejections"]["second_look_mismatch"] == 1
    assert metrics["cards_written"] == 2

    card_logs = [rec.getMessage() for rec in caplog.records if "guess_daily_writer_card" in rec.getMessage()]
    assert len(card_logs) >= 5
    for line in card_logs:
        assert "context=" in line
        assert "%" not in line
    assert any("status=accepted" in line and "Two wins currently separate" in line for line in card_logs)
    assert any("reason=second_look_context_leans" in line for line in card_logs)
    assert any("reason=second_look_obscure_subject" in line for line in card_logs)

    # Direct _log_writer_card check preserves existing fields + emits sanitized context.
    caplog.clear()
    with caplog.at_level("INFO", logger="app.utils.guess_daily_writer"):
        _log_writer_card(
            date(2025, 6, 16),
            status="refused",
            step="easy",
            card=dict(cards[0], context="Top team holds a 65% record."),
            reason="custom_reason",
        )
    logged = [rec.getMessage() for rec in caplog.records if "guess_daily_writer_card" in rec.getMessage()][0]
    assert "context='Top team holds a 65pct record.'" in logged
    assert "%" not in logged
    assert re.search(r"market_id=900001\b", logged)


@pytest.mark.asyncio
async def test_retry_calls_receive_already_accepted_subjects_683a():
    set_ledger(MemoryBudgetLedger())
    now = _past_now()
    details = _past_details()
    cards = _sample_written_cards()
    cards[6] = dict(
        cards[6],
        prompt="Denver Nuggets finish with twelve regular wins",
        short="Denver Nuggets 12 wins",
    )
    details = dict(details)
    details[900012] = dict(details[900012], name="Will Denver Nuggets finish with twelve regular wins?")
    payloads_seen: list[dict] = []

    def _step_writer(**kwargs):
        payload = json.loads(kwargs["messages"][0]["content"])
        if payload.get("stage") == "choose":
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text=json.dumps({"plan": _plan_from_cards(cards, payload.get("candidates") or ())}))],
                usage=SimpleNamespace(input_tokens=500, output_tokens=400),
            )
        payloads_seen.append(payload)
        step = payload["step"]
        batch = (
            cards[0:5]
            if step == "easy"
            else (cards[5:10] if step == "medium" else cards[10:15])
        )
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps({"cards": batch}))],
            usage=SimpleNamespace(input_tokens=500, output_tokens=700),
        )

    writer_client = SimpleNamespace(messages=SimpleNamespace(create=_step_writer))
    cands = [
        {
            "id": mid,
            "t": "Sports",
            "q": d["name"],
            "end": None,
            "o": [[o["name"], int(o["rendered_percent"])] for o in d["outcomes"]],
        }
        for mid, d in sorted(details.items())
    ]

    await write_guess_daily_day(
        target_day=date(2025, 6, 16),
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=writer_client,
        second_look_enabled=False,
        max_calls=3,
        today=date(2025, 6, 15),
    )

    assert len(payloads_seen) == 3
    assert "already_accepted_subjects" not in payloads_seen[0]
    expected_from_easy = sorted(
        subj for card in cards[0:5] for subj in _card_subject_keys(card, details)
    )
    assert payloads_seen[1]["already_accepted_subjects"] == expected_from_easy
    assert len(payloads_seen[2]["already_accepted_subjects"]) > len(expected_from_easy)


def test_count_ladder_middle_bracket_rejected_but_threshold_allowed_683a():
    now = _past_now()
    target_day = date(2025, 6, 16)
    stamp = (now - timedelta(hours=1)).isoformat()
    end_iso = datetime(2025, 12, 31, 0, 0, tzinfo=timezone.utc).isoformat()

    ladder_details = {
        970001: _detail_for(
            970001,
            [("<320", 0.10), ("320-339", 0.20), ("340-359", 0.38), ("360-379", 0.18), ("380+", 0.14)],
            stamp=stamp,
            name="Elon Musk posts this week",
            resolution_date=end_iso,
        ),
        970002: _detail_for(
            970002,
            [("Yes", 0.24), ("No", 0.76)],
            stamp=stamp,
            name="Will Elon Musk post 340-359 times this week?",
            resolution_date=end_iso,
        ),
        970003: _detail_for(
            970003,
            [("100-119", 0.12), ("120-139", 0.20), ("More than 140", 0.68)],
            stamp=stamp,
            name="SpaceX orbital launches in 2025",
            resolution_date=end_iso,
        ),
        970004: _detail_for(
            970004,
            [("Boston Celtics", 0.62), ("New York Knicks", 0.38)],
            stamp=stamp,
            name="2025-2026 Eastern Conference champion",
            resolution_date=end_iso,
        ),
    }
    ladder_details[970001]["description"] = "Counts track public posts across a seven-day window."
    ladder_details[970003]["description"] = "Launches include Falcon 9 and Falcon Heavy missions in calendar 2025."

    # 1. Single middle bracket on side, four, and chance is refused with ladder_slice.
    for step_key, kind, extra in (
        ("easy", "side", {}),
        ("medium", "four", {}),
        ("hard", "chance", {"roastHigh": "{n} picked 340-359 posts at {g}%.", "roastLow": "{n} doubted 340-359 posts at {g}%."}),
    ):
        reasons: list[str] = []
        slice_card = {
            "kind": kind,
            "topic": "Odd stuff",
            "emoji": "📱",
            "extras": ["📊", "💬"],
            "prompt": "Elon Musk posts 340-359 times this week",
            "short": "Elon posts 340-359",
            "context": "Weekly post counts run from Friday noon through the next Friday.",
            "source": {"market_id": 970001, "outcome_name": "340-359"},
            **extra,
        }
        assert not validate_written_card(
            slice_card,
            expected_step=step_key,
            market_details=ladder_details,
            reference_time=now,
            day_seed=target_day.isoformat(),
            played_fps=set(),
            reasons_out=reasons,
        )
        assert reasons == ["ladder_slice"]

    # 2. Binary Yes/No market carved out of a single middle bracket is also dropped before & at the door.
    pool = filter_candidate_pool_for_day(
        [
            {"id": 970002, "t": "Odd stuff", "q": "Will Elon Musk post 340-359 times this week?", "o": [["Yes", 24]]},
            {"id": 970003, "t": "Odd stuff", "q": "SpaceX orbital launches in 2025", "o": [["More than 140", 68]]},
            {"id": 970004, "t": "Sports", "q": "2025-2026 Eastern Conference champion", "o": [["Boston Celtics", 62]]},
        ],
        market_details=ladder_details,
        target_day=target_day,
        reference_time=now,
    )
    assert [c["id"] for c in pool] == [970003, 970004]

    r_binary: list[str] = []
    assert not validate_written_card(
        {
            "kind": "side",
            "topic": "Odd stuff",
            "emoji": "📱",
            "extras": ["📊", "💬"],
            "prompt": "Elon Musk posts 340-359 times this week",
            "short": "Elon posts 340-359",
            "context": "Weekly post counts run from Friday noon through the next Friday.",
            "source": {"market_id": 970002, "outcome_name": "Yes"},
        },
        expected_step="easy",
        market_details=ladder_details,
        reference_time=now,
        day_seed=target_day.isoformat(),
        played_fps=set(),
        reasons_out=r_binary,
    )
    assert r_binary == ["ladder_slice"]

    # 3. Threshold ("More than 140") on a ladder AND a 4-option leader comparison across brackets pass cleanly.
    threshold_card = {
        "kind": "side",
        "topic": "Odd stuff",
        "emoji": "🚀",
        "extras": ["🛰️", "🌍"],
        "prompt": "SpaceX launches more than 140 orbital missions in 2025",
        "short": "SpaceX passes 140 launches",
        "context": "Launches include Falcon 9 and Falcon Heavy missions in calendar 2025.",
        "source": {"market_id": 970003, "outcome_name": "More than 140"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    assert validate_written_card(
        threshold_card,
        expected_step="easy",
        market_details=ladder_details,
        reference_time=now,
        day_seed=target_day.isoformat(),
        played_fps=set(),
    )

    leader_ladder_card = {
        "kind": "leader",
        "topic": "Odd stuff",
        "emoji": "📱",
        "prompt": "Which bracket is most likely for Elon Musk posts this week?",
        "short": "Elon post bracket",
        "context": "Counts track public posts across a seven-day window.",
        "market_id": 970001,
        "options": [
            {"outcome_name": "320-339", "label": "320 to 339 posts", "short": "320-339", "emoji": "1️⃣"},
            {"outcome_name": "340-359", "label": "340 to 359 posts", "short": "340-359", "emoji": "2️⃣"},
            {"outcome_name": "360-379", "label": "360 to 379 posts", "short": "360-379", "emoji": "3️⃣"},
            {"outcome_name": "380+", "label": "380 or more posts", "short": "380+", "emoji": "4️⃣"},
        ],
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    assert validate_written_card(
        leader_ladder_card,
        expected_step="medium",
        market_details=ladder_details,
        reference_time=now,
        day_seed=target_day.isoformat(),
        played_fps=set(),
    )

    # Season span "2025-2026" is not a count ladder slice.
    from app.utils.guess_daily_writer import _is_ladder_slice_claim, _is_numeric_middle_bracket

    assert not _is_numeric_middle_bracket("2025-2026 Eastern Conference champion")
    assert not _is_ladder_slice_claim(ladder_details[970004], "Boston Celtics")
    season_card = {
        "kind": "side",
        "topic": "Sports",
        "emoji": "🏀",
        "extras": ["🏆", "🔥"],
        "prompt": "Boston Celtics win the Eastern Conference this season",
        "short": "Celtics win East",
        "context": "The conference finals determine who reaches the NBA Finals.",
        "source": {"market_id": 970004, "outcome_name": "Boston Celtics"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    assert validate_written_card(
        season_card,
        expected_step="easy",
        market_details=ladder_details,
        reference_time=now,
        day_seed=target_day.isoformat(),
        played_fps=set(),
    )


def test_esports_and_talent_show_contestant_placement_rejected_683a():
    now = _past_now()
    target_day = date(2025, 6, 16)
    stamp = (now - timedelta(hours=1)).isoformat()

    esports_detail = _detail_for(
        980001,
        [("Team Vitality", 0.58), ("Natus Vincere", 0.42)],
        stamp=stamp,
        name="Who wins the IEM Cologne semifinals?",
    )
    esports_detail["llm_sport_category"] = "esports"

    place_detail_a = _detail_for(
        980002,
        [("3rd place", 0.25), ("2nd place", 0.35)],
        stamp=stamp,
        name="What place will Jane Doe finish on The Voice?",
    )
    place_detail_b = _detail_for(
        980003,
        [("Yes", 0.22), ("No", 0.78)],
        stamp=stamp,
        name="Will Jane Doe finish 3rd place on American Idol?",
    )
    voice_winner_detail = _detail_for(
        980004,
        [("Joe Henley", 0.34), ("Other", 0.66)],
        stamp=stamp,
        name="Who wins this season of The Voice?",
    )
    nba_standings_detail = dict(
        _detail_for(
            980005,
            [("Yes", 0.72), ("No", 0.28)],
            stamp=stamp,
            name="Will Boston finish top two in the East?",
        ),
        description="Two wins separate the top teams in the conference.",
    )

    details = {
        980001: esports_detail,
        980002: place_detail_a,
        980003: place_detail_b,
        980004: voice_winner_detail,
        980005: nba_standings_detail,
    }

    survived = filter_candidate_pool_for_day(
        [
            {"id": 980001, "t": "Sports", "q": esports_detail["name"], "o": [["Team Vitality", 58]]},
            {"id": 980002, "t": "Stars", "q": place_detail_a["name"], "o": [["3rd place", 25]]},
            {"id": 980003, "t": "Stars", "q": place_detail_b["name"], "o": [["Yes", 22]]},
            {"id": 980004, "t": "Stars", "q": voice_winner_detail["name"], "o": [["Joe Henley", 34]]},
            {"id": 980005, "t": "Sports", "q": nba_standings_detail["name"], "o": [["Yes", 72]]},
        ],
        market_details=details,
        target_day=target_day,
        reference_time=now,
    )
    assert [c["id"] for c in survived] == [980004, 980005]

    for bad_card in (
        {
            "kind": "side",
            "topic": "Sports",
            "emoji": "🎮",
            "extras": ["🏆", "⚡"],
            "prompt": "Team Vitality defeats Natus Vincere in Cologne",
            "short": "Vitality beats NaVi",
            "context": "Best-of-three series decides who advances to Sunday.",
            "source": {"market_id": 980001, "outcome_name": "Team Vitality"},
        },
        {
            "kind": "four",
            "topic": "Stars",
            "emoji": "🎤",
            "extras": ["🎵", "📺"],
            "prompt": "Jane Doe finishes 3rd place on The Voice",
            "short": "Jane Doe 3rd place",
            "context": "Viewers vote following the finale performances.",
            "source": {"market_id": 980002, "outcome_name": "3rd place"},
        },
        {
            "kind": "side",
            "topic": "Stars",
            "emoji": "🎤",
            "extras": ["🎵", "📺"],
            "prompt": "Jane Doe finishes 3rd place on American Idol",
            "short": "Jane Doe 3rd place",
            "context": "Audience voting wraps after Monday night's live show.",
            "source": {"market_id": 980003, "outcome_name": "Yes"},
        },
    ):
        reasons: list[str] = []
        assert not validate_written_card(
            bad_card,
            expected_step="medium" if bad_card["kind"] == "four" else "easy",
            market_details=details,
            reference_time=now,
            day_seed=target_day.isoformat(),
            played_fps=set(),
            reasons_out=reasons,
        )
        assert reasons == ["disallowed_subject"]

    # Outright talent-show winner and sports standings pass cleanly.
    assert validate_written_card(
        {
            "kind": "four",
            "topic": "Stars",
            "emoji": "🎤",
            "extras": ["🎵", "🏆"],
            "prompt": "Joe Henley wins this season of The Voice",
            "short": "Joe Henley wins The Voice",
            "context": "Coaches narrow the finalists ahead of viewer voting.",
            "source": {"market_id": 980004, "outcome_name": "Joe Henley"},
            "payout_shape": "binary",
            "count_basis": "total",
            "date_basis": "publication",
        },
        expected_step="medium",
        market_details=details,
        reference_time=now,
        day_seed=target_day.isoformat(),
        played_fps=set(),
    )
    assert validate_written_card(
        {
            "kind": "side",
            "topic": "Sports",
            "emoji": "🏀",
            "extras": ["🏆", "🔥"],
            "prompt": "Boston finishes top two in the East this season",
            "short": "Boston top two in the East",
            "context": "Two wins separate the top teams in the conference.",
            "source": {"market_id": 980005, "outcome_name": "Yes"},
            "payout_shape": "binary",
            "count_basis": "total",
            "date_basis": "publication",
        },
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=target_day.isoformat(),
        played_fps=set(),
    )

    # Confirm no hand-written schedule prompt trips the new esports / contestant-placement rules.
    from app.utils.guess_daily_writer import _DISALLOWED_CONTESTANT_PLACE_RE, _DISALLOWED_ESPORTS_RE

    schedule = load_daily_schedule()
    for day_key, day_entry in schedule["days"].items():
        for step_key in ("easy", "medium", "hard"):
            for card in day_entry["step_cards"][step_key]:
                combined = f"{card['prompt']} {card['short']} {card['context']}"
                assert not _DISALLOWED_ESPORTS_RE.search(combined), (
                    f"{day_key} {step_key} {card['id']} falsely flagged esports: {card['prompt']!r}"
                )
                assert not _DISALLOWED_CONTESTANT_PLACE_RE.search(combined), (
                    f"{day_key} {step_key} {card['id']} falsely flagged placement: {card['prompt']!r}"
                )


@pytest.mark.asyncio
async def test_provider_refusal_logs_redacted_error_once_and_returns_failed_reason_684a(caplog, monkeypatch):
    from unittest.mock import AsyncMock

    from app.tasks import guess_daily as guess_tasks

    set_ledger(MemoryBudgetLedger())
    now = _past_now()
    details = _past_details()

    class _MemDb:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    stage_failure = AsyncMock()
    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: _MemDb())
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", AsyncMock(return_value=set()))
    monkeypatch.setattr(
        guess_tasks,
        "load_candidate_markets_for_writer",
        AsyncMock(return_value=([{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}], details)),
    )
    monkeypatch.setattr(guess_tasks, "stage_written_daily_failure", stage_failure)

    def _refuse(**kwargs):
        raise ValueError("400 Bad Request: temperature is not supported with sk-ant-api03-TOPSECRET999")

    refusing_client = SimpleNamespace(messages=SimpleNamespace(create=_refuse))
    sl_client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: None))

    with caplog.at_level("ERROR", logger="app.utils.guess_daily_writer"):
        res = await guess_tasks.run_write_guess_daily_cards(
            now_utc=now,
            target_day=date(2025, 6, 16),
            client=refusing_client,
            second_look_client=sl_client,
        )

    assert res["terminal"] == "failed"
    assert "temperature is not supported" in res["reason"]
    assert "[REDACTED]" in res["reason"]
    assert "sk-ant-api03-TOPSECRET999" not in res["reason"]
    refusal_logs = [
        rec.getMessage()
        for rec in caplog.records
        if rec.levelname == "ERROR" and "guess_daily_writer_refused" in rec.getMessage()
    ]
    assert len(refusal_logs) == 1
    assert "temperature is not supported" in refusal_logs[0]
    assert "[REDACTED]" in refusal_logs[0]
    assert "sk-ant-api03-TOPSECRET999" not in refusal_logs[0]


def test_date_rule_allows_market_word_edition_684a():
    now = _past_now()
    details = _past_details()
    details[900001] = dict(
        _detail_for(
            900001,
            [("Yes", 0.38), ("No", 0.62)],
            stamp=(now - timedelta(hours=1)).isoformat(),
            name="Will Brooks Koepka win a major in 2025?",
            resolution_date="2026-01-14T00:00:00+00:00",
        ),
        description="Four men's golf majors are played each year.",
    )
    card = {
        "kind": "side",
        "topic": "Sports",
        "prompt": "Brooks Koepka wins a major in 2025",
        "short": "Koepka wins a 2025 major",
        "context": "Four men's golf majors are played each year.",
        "emoji": "⛳",
        "extras": ["🏆", "⛳"],
        "source": {"market_id": 900001, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    reasons: list[str] = []
    assert validate_written_card(
        card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-06-16",
        played_fps=set(),
        reasons_out=reasons,
    ), f"unexpected rejection: {reasons}"


def test_date_rule_allows_market_word_month_over_jan1_resolution_684a():
    now = _past_now()
    details = _past_details()
    details[900001] = _detail_for(
        900001,
        [("Yes", 0.34), ("No", 0.66)],
        stamp=(now - timedelta(hours=1)).isoformat(),
        name="Chicago gets more than four inches of snow",
        resolution_date="2026-01-01T06:00:00+00:00",
    )
    details[900001]["rules"] = (
        "Measures official O'Hare Airport snowfall during December 2025; "
        "snowfall stood at 2 inches on December 10, 2025."
    )
    card = {
        "kind": "side",
        "topic": "Odd stuff",
        "prompt": "Chicago gets over four inches of snow in December",
        "short": "Chicago December snow",
        "context": "O'Hare Airport snowfall stood at 2 inches on December 10, 2025.",
        "emoji": "❄️",
        "extras": ["🌨️", "❄️"],
        "source": {"market_id": 900001, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    reasons: list[str] = []
    assert validate_written_card(
        card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-06-16",
        played_fps=set(),
        reasons_out=reasons,
    ), f"unexpected rejection: {reasons}"


def test_date_rule_allows_day_before_resolution_date_684a():
    now = _past_now()
    details = _past_details()
    details[900001] = _detail_for(
        900001,
        [("Yes", 0.41), ("No", 0.59)],
        stamp=(now - timedelta(hours=1)).isoformat(),
        name="SpaceX shares start public trading",
        resolution_date="2025-07-01T00:00:00+00:00",
    )
    card = {
        "kind": "side",
        "topic": "Odd stuff",
        "prompt": "SpaceX shares start trading by June 30, 2025",
        "short": "SpaceX trades by June 30, 2025",
        "context": "Shares must list on a major exchange before the deadline.",
        "emoji": "🚀",
        "extras": ["📈", "🚀"],
        "source": {"market_id": 900001, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    reasons: list[str] = []
    assert validate_written_card(
        card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-06-16",
        played_fps=set(),
        reasons_out=reasons,
    ), f"unexpected rejection: {reasons}"


def test_date_rule_refuses_wrong_year_on_2027_market_684a():
    now = _past_now()
    details = _past_details()
    details[900001] = _detail_for(
        900001,
        [("Yes", 0.38), ("No", 0.62)],
        stamp=(now - timedelta(hours=1)).isoformat(),
        name="Will Brooks Koepka win a major in 2025?",
        resolution_date="2025-06-30T23:59:00+00:00",
    )
    card = {
        "kind": "side",
        "topic": "Sports",
        "prompt": "Brooks Koepka wins a major in 2024",
        "short": "Koepka wins a 2024 major",
        "context": "Four men's golf majors are played each year.",
        "emoji": "⛳",
        "extras": ["🏆", "⛳"],
        "source": {"market_id": 900001, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    reasons: list[str] = []
    assert not validate_written_card(
        card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-06-16",
        played_fps=set(),
        reasons_out=reasons,
    )
    assert reasons == ["deadline_mismatch_end_date"]


def test_date_rule_refuses_wrong_month_on_july_market_684a():
    now = _past_now()
    details = _past_details()
    details[900001] = _detail_for(
        900001,
        [("Yes", 0.41), ("No", 0.59)],
        stamp=(now - timedelta(hours=1)).isoformat(),
        name="Will commercial fusion power reach the grid?",
        resolution_date="2025-07-15T00:00:00+00:00",
    )
    card = {
        "kind": "side",
        "topic": "Odd stuff",
        "prompt": "Commercial fusion power reaches the grid by March 2025",
        "short": "Fusion by March 2025",
        "context": "Covers commercial electricity delivery to a regional grid.",
        "emoji": "⚡",
        "extras": ["🔌", "⚡"],
        "source": {"market_id": 900001, "outcome_name": "Yes"},
    }
    reasons: list[str] = []
    assert not validate_written_card(
        card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-06-16",
        played_fps=set(),
        reasons_out=reasons,
    )
    assert reasons == ["deadline_mismatch_end_date"]


def test_writer_brief_loaded_from_markdown_file_684a():
    from app.utils.guess_daily_writer import WRITER_BRIEF_PATH

    assert WRITER_BRIEF_PATH.is_file()
    brief_text = WRITER_BRIEF_PATH.read_text(encoding="utf-8").strip()
    assert brief_text.startswith("# The Daily's writer: the brief (v1)")
    msgs = _build_writer_messages(
        target_day=date(2025, 6, 16),
        target_step="easy",
        needed_count=7,
        candidates=[],
    )
    sys_prompt = msgs[0]["content"]
    assert sys_prompt.startswith(brief_text)
    assert "## Step JSON shape (code-enforced)" in sys_prompt


def test_candidate_pool_carries_category_desc_rules_and_60_per_topic_684a():
    from app.utils.guess_daily_writer import MAX_CANDIDATES_PER_TOPIC

    assert MAX_CANDIDATES_PER_TOPIC == 60
    now = _past_now()
    details = _past_details()
    details[900001]["llm_sport_category"] = "NBA"
    details[900001]["description"] = "A" * 400
    details[900001]["market_metadata"] = {"rules_primary": "R" * 400}
    filtered = filter_candidate_pool_for_day(
        [{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}],
        market_details=details,
        target_day=date(2025, 6, 16),
        reference_time=now,
        played_fps=set(),
    )
    assert len(filtered) == 1
    cand = filtered[0]
    assert cand["cat"] == "NBA"
    assert len(cand["desc"]) == 300
    assert len(cand["rules"]) == 300


def test_second_look_receives_desc_rules_and_enforces_edition_rule_684a():
    from app.utils.guess_daily_writer import _build_second_look_messages

    details = _past_details()
    details[900001]["description"] = "Settles 50% on official box office receipts through 2025."
    details[900001]["market_metadata"] = {"rules_primary": "Applies only to the 2025 Oscars ceremony 100%."}
    cards = _sample_written_cards()[:1]
    msgs = _build_second_look_messages(cards, details)
    sys_prompt = msgs[0]["content"]
    user_json = msgs[1]["content"]
    payload = json.loads(user_json)
    target = payload["cards"][0]["target"]
    assert "edition" in sys_prompt.lower()
    assert "rules" in sys_prompt.lower()
    assert "description" in sys_prompt.lower()
    assert "%" not in user_json
    assert "description" in target and "official box office" in target["description"]
    assert "rules" in target and "2025 Oscars ceremony" in target["rules"]


def _anthropic_sse_bytes(text_payload: str = '{"cards":[]}') -> bytes:
    events = [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": "msg_test_stream",
                    "type": "message",
                    "role": "assistant",
                    "model": STRONGEST_MODEL,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {"input_tokens": 500, "output_tokens": 0},
                },
            },
        ),
        (
            "content_block_start",
            {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
        ),
        (
            "content_block_delta",
            {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Checking pool."}},
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "content_block_start",
            {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
        ),
        (
            "content_block_delta",
            {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": text_payload}},
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 1}),
        (
            "message_delta",
            {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 120}},
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
    return "".join(f"event: {ev}\ndata: {json.dumps(data)}\n\n" for ev, data in events).encode("utf-8")


def test_writer_streams_with_real_anthropic_sdk_at_all_sizes_684a():
    import anthropic
    from app.services.llm_request import complete_chat_detailed
    from app.utils.guess_daily_writer import _anthropic_http_lib, _extract_response_text

    http_lib = _anthropic_http_lib()
    set_ledger(MemoryBudgetLedger())
    recorded_bodies: list[dict] = []

    def _handler(request):
        recorded_bodies.append(json.loads(request.content.decode("utf-8")))
        return http_lib.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            content=_anthropic_sse_bytes('{"cards":[{"kind":"side","topic":"Sports"}]}'),
        )

    # Real SDK with NO timeout override (default timeout would reject >21,333 tokens unless streamed).
    client = anthropic.Anthropic(
        api_key="test-key",
        http_client=http_lib.Client(transport=http_lib.MockTransport(_handler)),
    )
    for max_out in (24_000, 28_000, 32_000):
        res = complete_chat_detailed(
            "guess_daily_writer",
            client,
            messages=[
                {"role": "system", "content": "Writer brief"},
                {"role": "user", "content": "Write cards"},
            ],
            max_output_tokens=max_out,
            temperature=0.4,
            max_retries=0,
            today=date(2025, 6, 15),
            stream=True,
            response_format={"type": "json_object"},
        )
        assert _extract_response_text(res.response) == '{"cards":[{"kind":"side","topic":"Sports"}]}'
        assert res.cost_usd is not None and res.cost_usd > 0

    assert len(recorded_bodies) == 3
    for expected_max, body in zip((24_000, 28_000, 32_000), recorded_bodies, strict=True):
        assert body["stream"] is True
        assert body["model"] == STRONGEST_MODEL
        assert body["max_tokens"] == expected_max
        assert body["output_config"] == {"effort": "max"}
        for forbidden in ("temperature", "top_p", "top_k", "response_format", "thinking"):
            assert forbidden not in body


@pytest.mark.asyncio
async def test_writer_stream_read_timeout_ends_run_failed_in_one_line_684a(caplog, monkeypatch):
    from unittest.mock import AsyncMock
    import anthropic
    from app.tasks import guess_daily as guess_tasks
    from app.utils.guess_daily_writer import _anthropic_http_lib

    http_lib = _anthropic_http_lib()
    set_ledger(MemoryBudgetLedger())
    now = _past_now()
    details = _past_details()

    class _MemDb:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: _MemDb())
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", AsyncMock(return_value=set()))
    monkeypatch.setattr(
        guess_tasks,
        "load_candidate_markets_for_writer",
        AsyncMock(return_value=([{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}], details)),
    )
    monkeypatch.setattr(guess_tasks, "stage_written_daily_failure", AsyncMock())

    def _timeout_handler(request):
        raise http_lib.ReadTimeout("timed out reading stream", request=request)

    timeout_client = anthropic.Anthropic(
        api_key="test-key",
        http_client=http_lib.Client(transport=http_lib.MockTransport(_timeout_handler)),
        max_retries=0,
    )
    sl_client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: None))

    with caplog.at_level("ERROR", logger="app.utils.guess_daily_writer"):
        res = await guess_tasks.run_write_guess_daily_cards(
            now_utc=now,
            target_day=date(2025, 6, 16),
            client=timeout_client,
            second_look_client=sl_client,
        )

    assert res["terminal"] == "failed"
    assert "\n" not in res["reason"]
    assert "timeout" in res["reason"].lower() or "timed out" in res["reason"].lower()
    refusal_logs = [
        rec.getMessage()
        for rec in caplog.records
        if rec.levelname == "ERROR" and "guess_daily_writer_refused" in rec.getMessage()
    ]
    assert len(refusal_logs) == 1
    assert "\n" not in refusal_logs[0]


@pytest.mark.asyncio
async def test_writer_mid_stream_disconnect_ends_run_failed_in_one_line_684a(caplog, monkeypatch):
    from unittest.mock import AsyncMock
    import anthropic
    from app.tasks import guess_daily as guess_tasks
    from app.utils.guess_daily_writer import _anthropic_http_lib

    http_lib = _anthropic_http_lib()
    set_ledger(MemoryBudgetLedger())
    now = _past_now()
    details = _past_details()

    class _MemDb:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: _MemDb())
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", AsyncMock(return_value=set()))
    monkeypatch.setattr(
        guess_tasks,
        "load_candidate_markets_for_writer",
        AsyncMock(return_value=([{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}], details)),
    )
    monkeypatch.setattr(guess_tasks, "stage_written_daily_failure", AsyncMock())

    class _MidDropStream(http_lib.SyncByteStream):
        def __iter__(self):
            yield b'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_drop","type":"message","role":"assistant","model":"claude-fable-5-2","content":[],"stop_reason":null,"stop_sequence":null,"usage":{"input_tokens":500,"output_tokens":0}}}\n\n'
            raise http_lib.ReadError("connection reset mid-stream")

    def _mid_drop_handler(request):
        return http_lib.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            stream=_MidDropStream(),
        )

    drop_client = anthropic.Anthropic(
        api_key="test-key",
        http_client=http_lib.Client(transport=http_lib.MockTransport(_mid_drop_handler)),
        max_retries=0,
    )
    sl_client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: None))

    with caplog.at_level("ERROR", logger="app.utils.guess_daily_writer"):
        res = await guess_tasks.run_write_guess_daily_cards(
            now_utc=now,
            target_day=date(2025, 6, 16),
            client=drop_client,
            second_look_client=sl_client,
        )

    assert res["terminal"] == "failed"
    assert "\n" not in res["reason"]
    assert "mid-stream" in res["reason"] or "readerror" in res["reason"].lower()


@pytest.mark.asyncio
async def test_soft_time_limit_exceeded_stages_failure_row_684a(monkeypatch):
    from unittest.mock import AsyncMock
    from app.tasks import guess_daily as guess_tasks

    now = _past_now()

    class _MemDb:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    stage_failure = AsyncMock()
    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: _MemDb())
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", AsyncMock(return_value=set()))
    monkeypatch.setattr(
        guess_tasks,
        "load_candidate_markets_for_writer",
        AsyncMock(return_value=([{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}], _past_details())),
    )
    monkeypatch.setattr(guess_tasks, "stage_written_daily_failure", stage_failure)

    async def _raise_soft_limit(**kwargs):
        raise guess_tasks.SoftTimeLimitExceeded("soft time limit")

    monkeypatch.setattr(guess_tasks, "write_guess_daily_day", _raise_soft_limit)
    res = await guess_tasks.run_write_guess_daily_cards(
        now_utc=now,
        target_day=date(2025, 6, 16),
        client=object(),
        second_look_client=object(),
    )
    assert res["terminal"] == "failed"
    assert res["reason"] == "soft_time_limit_exceeded"
    assert stage_failure.await_count == 1
    assert stage_failure.await_args.kwargs["reason"] == "soft_time_limit_exceeded"


def test_write_guess_daily_cards_time_limits_and_client_timeout_684a(monkeypatch):
    from app.tasks import write_guess_daily_cards
    from app.utils.discover_fun_scout import SCOUT_ANTHROPIC_API_KEY_ENV
    from app.utils.guess_daily_writer import (
        WRITER_ANTHROPIC_READ_TIMEOUT_SECONDS,
        WRITER_ANTHROPIC_TOTAL_TIMEOUT_SECONDS,
        _anthropic_http_lib,
        build_writer_anthropic_client,
    )

    http_lib = _anthropic_http_lib()
    assert write_guess_daily_cards.soft_time_limit == 3600
    assert write_guess_daily_cards.time_limit == 3660

    monkeypatch.setenv(SCOUT_ANTHROPIC_API_KEY_ENV, "sk-ant-test-key-123")
    client = build_writer_anthropic_client()
    assert isinstance(client.timeout, http_lib.Timeout)
    assert client.timeout.read == WRITER_ANTHROPIC_READ_TIMEOUT_SECONDS
    assert client.timeout.connect == 30.0
    assert WRITER_ANTHROPIC_TOTAL_TIMEOUT_SECONDS >= 600.0
    assert client.max_retries == 0


def test_three_league_champions_pass_and_same_person_refused_684a():
    now = _past_now()
    details = _past_details()
    stamp = (now - timedelta(hours=1)).isoformat()
    details[910001] = dict(_detail_for(910001, [("Yes", 0.34), ("No", 0.66)], stamp=stamp, name="Will Boston Celtics win the NBA Finals championship?"), description="Five-game finals series decides the NBA crown.")
    details[910002] = dict(_detail_for(910002, [("Yes", 0.31), ("No", 0.69)], stamp=stamp, name="Will Edmonton Oilers win the Stanley Cup championship?"), description="Best-of-seven series decides hockey's top trophy.")
    details[910003] = _detail_for(910003, [("Yes", 0.28), ("No", 0.72)], stamp=stamp, name="Will Kansas City win the Super Bowl championship?")
    details[910004] = dict(_detail_for(910004, [("Yes", 0.42), ("No", 0.58)], stamp=stamp, name="Will Taylor Swift win Album of the Year?"), description="Recording Academy members vote across four general fields.")
    details[910005] = _detail_for(910005, [("Yes", 0.38), ("No", 0.62)], stamp=stamp, name="Will Taylor Swift headline halftime?")

    c1 = {"kind": "side", "topic": "Sports", "prompt": "Boston Celtics win the NBA championship", "short": "Celtics NBA champion", "context": "Five-game finals series decides the NBA crown.", "emoji": "🏀", "extras": ["🏆", "🏀"], "source": {"market_id": 910001, "outcome_name": "Yes"}, "payout_shape": "binary", "count_basis": "total", "date_basis": "publication"}
    c2 = {"kind": "side", "topic": "Sports", "prompt": "Edmonton Oilers win the Stanley Cup champion trophy", "short": "Oilers Stanley Cup champion", "context": "Best-of-seven series decides hockey's top trophy.", "emoji": "🏒", "extras": ["🏆", "🏒"], "source": {"market_id": 910002, "outcome_name": "Yes"}, "payout_shape": "binary", "count_basis": "total", "date_basis": "publication"}
    c3 = {"kind": "side", "topic": "Sports", "prompt": "Kansas City wins the Super Bowl championship", "short": "Kansas City football champion", "context": "Single elimination playoffs decide the pro football champion.", "emoji": "🏈", "extras": ["🏆", "🏈"], "source": {"market_id": 910003, "outcome_name": "Yes"}, "payout_shape": "binary", "count_basis": "total", "date_basis": "publication"}

    used_keys: set[str] = set()
    used_mids: set[int] = set()
    for mid, card in ((910001, c1), (910002, c2), (910003, c3)):
        r: list[str] = []
        assert validate_written_card(card, expected_step="easy", market_details=details, reference_time=now, day_seed="2025-06-16", played_fps=set(), used_market_ids=used_mids, used_subject_keys=used_keys, reasons_out=r), r
        used_mids.add(mid)
        used_keys.update(_card_subject_keys(card, details))

    p1 = {"kind": "side", "topic": "Stars", "prompt": "Taylor Swift wins Album of the Year", "short": "Swift wins Album", "context": "Recording Academy members vote across four general fields.", "emoji": "🎤", "extras": ["🎵", "🏆"], "source": {"market_id": 910004, "outcome_name": "Yes"}, "payout_shape": "binary", "count_basis": "total", "date_basis": "publication"}
    p2 = {"kind": "side", "topic": "Stars", "prompt": "Taylor Swift headlines halftime", "short": "Swift headlines show", "context": "Performer announcement typically arrives before autumn.", "emoji": "🎤", "extras": ["🎵", "🏟️"], "source": {"market_id": 910005, "outcome_name": "Yes"}, "payout_shape": "binary", "count_basis": "total", "date_basis": "publication"}
    r_p1: list[str] = []
    assert validate_written_card(p1, expected_step="easy", market_details=details, reference_time=now, day_seed="2025-06-16", played_fps=set(), used_market_ids=used_mids, used_subject_keys=used_keys, reasons_out=r_p1), r_p1
    used_keys.update(_card_subject_keys(p1, details))
    used_mids.add(910004)
    r_p2: list[str] = []
    assert not validate_written_card(p2, expected_step="easy", market_details=details, reference_time=now, day_seed="2025-06-16", played_fps=set(), used_market_ids=used_mids, used_subject_keys=used_keys, reasons_out=r_p2)
    assert r_p2 == ["duplicate_day_subject"]


def test_versus_date_check_uses_per_option_market_and_union_for_shared_copy_684a():
    now = _past_now()
    details = _past_details()
    stamp = (now - timedelta(hours=1)).isoformat()
    details[920001] = _detail_for(
        920001,
        [("Yes", 0.68), ("No", 0.32)],
        stamp=stamp,
        name="Alpha mission launches before the 2026 season?",
        resolution_date="2026-04-15T00:00:00+00:00",
    )
    details[920002] = _detail_for(
        920002,
        [("Yes", 0.34), ("No", 0.66)],
        stamp=stamp,
        name="Beta film tops box office by July 2026?",
        resolution_date="2026-07-31T00:00:00+00:00",
    )
    valid_versus = {
        "kind": "versus",
        "topic": "Odd stuff",
        "prompt": "Which is more likely?",
        "short": "Alpha before 2026 vs Beta by July 2026",
        "context": "Alpha launches in spring while Beta opens in summer.",
        "emoji": "🚀",
        "options": [
            {"market_id": 920001, "outcome_name": "Yes", "label": "Alpha launches before the 2026 season", "short": "Alpha before 2026", "emoji": "🚀"},
            {"market_id": 920002, "outcome_name": "Yes", "label": "Beta film tops box office by July 2026", "short": "Beta July 2026", "emoji": "🎬"},
        ],
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    r_ok: list[str] = []
    assert validate_written_card(
        valid_versus, expected_step="easy", market_details=details, reference_time=now, day_seed="2025-06-16", played_fps=set(), reasons_out=r_ok
    ), r_ok

    # Choice 1 itself claiming choice 2's July date must still be refused.
    bad_choice = copy.deepcopy(valid_versus)
    bad_choice["options"][0]["short"] = "Alpha by July 2026"
    r_bad: list[str] = []
    assert not validate_written_card(
        bad_choice, expected_step="easy", market_details=details, reference_time=now, day_seed="2025-06-16", played_fps=set(), reasons_out=r_bad
    )
    assert r_bad == ["deadline_mismatch_end_date"]


@pytest.mark.asyncio
async def test_roast_without_keyword_passes_door_and_second_look_catches_generic_roast_684a():
    set_ledger(MemoryBudgetLedger())
    now = _past_now()
    details = _past_details()
    cards = _sample_written_cards()
    hard_card = dict(
        next(c for c in cards if c["kind"] == "chance"),
        roastHigh="{n} said {g}%. {n} already engraved the trophy.",
        roastLow="{n} said {g}%. Cold reception in the booth.",
    )
    r_door: list[str] = []
    assert validate_written_card(
        hard_card, expected_step="hard", market_details=details, reference_time=now, day_seed="2025-06-16", played_fps=set(), reasons_out=r_door
    ), r_door

    writer_client = _fake_openai_client([hard_card])

    def _sl_create(**kwargs):
        return SimpleNamespace(
            content=[
                SimpleNamespace(
                    type="text",
                    text=json.dumps({"verdicts": [{"idx": 0, "ok": True, "context_leans": False, "casual_fan_knows": True, "roast_specific": False, "reason": "roast fits any award card"}]}),
                )
            ],
            usage=SimpleNamespace(input_tokens=200, output_tokens=50),
        )

    day_entry, metrics = await write_guess_daily_day(
        target_day=date(2025, 6, 16),
        candidates=[{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}],
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=writer_client,
        second_look_client=SimpleNamespace(messages=SimpleNamespace(create=_sl_create)),
        max_calls=1,
        today=date(2025, 6, 15),
    )
    assert day_entry is None
    assert metrics["rejections"].get("second_look_roast_too_general") == 1


@pytest.mark.asyncio
async def test_second_look_cutoff_salvages_complete_verdicts_and_refuses_unread_684a():
    set_ledger(MemoryBudgetLedger())
    now = _past_now()
    details = _past_details()
    cards = [c for c in _sample_written_cards() if c["kind"] in ("side", "versus")][:3]
    writer_client = _fake_openai_client(cards)

    # Cut off mid-3rd verdict: verdicts 0 and 1 complete, verdict 2 truncated -> unread card refused, 0 & 1 kept.
    truncated_sl_text = (
        '{"verdicts":[{"idx":0,"ok":true,"context_leans":false,"casual_fan_knows":true,"roast_specific":true,"reason":"ok"},'
        '{"idx":1,"ok":true,"context_leans":false,"casual_fan_knows":true,"roast_specific":true,"reason":"ok"},'
        '{"idx":2,"ok":true,"context_'
    )
    sl_client = SimpleNamespace(
        messages=SimpleNamespace(
            create=lambda **kwargs: SimpleNamespace(
                stop_reason="max_tokens",
                content=[SimpleNamespace(type="text", text=truncated_sl_text)],
                usage=SimpleNamespace(input_tokens=300, output_tokens=16_000),
            )
        )
    )
    day_entry, metrics = await write_guess_daily_day(
        target_day=date(2025, 6, 16),
        candidates=[{"id": mid, "t": "Sports", "q": d["name"], "end": None, "o": [["Yes", 70], ["No", 30]]} for mid, d in details.items()],
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=writer_client,
        second_look_client=sl_client,
        max_calls=1,
        today=date(2025, 6, 15),
    )
    assert day_entry is None
    assert metrics["cards_written"] == 2
    assert metrics["rejections"].get("second_look_unverified") == 1


@pytest.mark.asyncio
async def test_retry_payload_includes_per_card_refused_market_ids_and_reasons_684a():
    set_ledger(MemoryBudgetLedger())
    now = _past_now()
    details = _past_details()
    cards = _sample_written_cards()
    # Make a bad card on market 900001 (question prompt -> statement_is_a_question), then fix on retry.
    bad_card = dict(cards[0], prompt="Will Boston finish top two?")
    recorded_user_payloads: list[dict] = []

    def _create(**kwargs):
        up = json.loads(kwargs["messages"][-1]["content"])
        if up.get("stage") == "choose":
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text=json.dumps({"plan": _plan_from_cards([bad_card], up.get("candidates") or ())}))],
                usage=SimpleNamespace(input_tokens=200, output_tokens=200),
            )
        recorded_user_payloads.append(up)
        if len(recorded_user_payloads) == 1:
            batch = [bad_card]
        else:
            batch = []
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps({"cards": batch}))],
            usage=SimpleNamespace(input_tokens=200, output_tokens=200),
        )

    await write_guess_daily_day(
        target_day=date(2025, 6, 16),
        candidates=[{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72]]}],
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=SimpleNamespace(messages=SimpleNamespace(create=_create)),
        second_look_enabled=False,
        max_calls=2,
        today=date(2025, 6, 15),
    )
    assert len(recorded_user_payloads) == 2
    refused_fb = recorded_user_payloads[1]["previous_refused_cards"]
    assert {"step": "easy", "market_ids": [900001], "reason": "statement_is_a_question"} in refused_fb


@pytest.mark.asyncio
async def test_candidate_pool_pulls_by_kind_and_prefers_awards_over_high_volume_games_684a(caplog, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.models.models import Base, FuturesMarket, FuturesOutcome
    from app.utils.guess_daily_writer import load_candidate_markets_for_writer
    from tests.test_guess_daily_writer_14482 import _SyncAsyncSession

    @compiles(JSONB, "sqlite")
    def _compile_jsonb_sqlite(_type, _compiler, **_kw):
        return "JSON"

    @compiles(ARRAY, "sqlite")
    def _compile_array_sqlite(_type, _compiler, **_kw):
        return "TEXT"

    now = _past_now()
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[FuturesMarket.__table__, FuturesOutcome.__table__])
    sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(sess)
    future_res = now + timedelta(days=90)

    # Seed 150 high-volume single-game rows + 150 high-volume politics rows + 30 low-volume award/title rows.
    for i in range(150):
        sess.add(
            FuturesMarket(
                id=800000 + i,
                external_id=f"game-{i}",
                name=f"Will TeamA{i} score over 25 points vs TeamB{i}?",
                source="kalshi",
                status="open",
                category="sports",
                llm_sport_category="basketball_nba",
                market_type="game_prop",
                volume_24h=100_000.0 - i,
                resolution_date=future_res,
            )
        )
        sess.add(FuturesOutcome(market_id=800000 + i, external_id=f"g-yes-{i}", name="Yes", current_probability=0.55, last_updated=now))
    for i in range(150):
        sess.add(
            FuturesMarket(
                id=810000 + i,
                external_id=f"pol-{i}",
                name=f"Will Candidate{i} win the Senate primary election?",
                source="kalshi",
                status="open",
                category="politics",
                llm_sport_category="politics",
                market_type="binary",
                volume_24h=90_000.0 - i,
                resolution_date=future_res,
            )
        )
        sess.add(FuturesOutcome(market_id=810000 + i, external_id=f"p-yes-{i}", name="Yes", current_probability=0.52, last_updated=now))
    for i in range(30):
        cat = "championship" if i < 20 else "entertainment"
        kind = "nba" if i < 10 else ("nhl" if i < 20 else "oscars")
        sess.add(
            FuturesMarket(
                id=820000 + i,
                external_id=f"award-{i}",
                name=f"Will StarClub{i} win the {kind.upper()} Award?",
                source="kalshi",
                status="open",
                category=cat,
                llm_sport_category=kind,
                market_type="multi_outcome",
                volume_24h=200.0 - i,
                resolution_date=future_res,
            )
        )
        sess.add(FuturesOutcome(market_id=820000 + i, external_id=f"a-yes-{i}", name="Yes", current_probability=0.35, last_updated=now))
    sess.commit()

    async def _fake_load_site_details(_db, mids):
        out = {}
        for mid in mids:
            row = sess.query(FuturesMarket).filter(FuturesMarket.id == mid).one()
            d = _detail_for(
                mid,
                [("Yes", 0.35), ("No", 0.65)],
                stamp=now.isoformat(),
                name=row.name,
                resolution_date=future_res.isoformat(),
            )
            d["category"] = row.category
            d["llm_sport_category"] = row.llm_sport_category
            d["market_type"] = row.market_type
            out[mid] = d
        return out

    monkeypatch.setattr("app.utils.guess_daily.load_site_market_details", _fake_load_site_details)
    with caplog.at_level("INFO", logger="app.utils.guess_daily_writer"):
        cands, _ = await load_candidate_markets_for_writer(async_db, reference_time=now, target_day=now.date() + timedelta(days=1))

    returned_ids = {int(c["id"]) for c in cands}
    award_ids = {820000 + i for i in range(30)}
    assert award_ids <= returned_ids
    pool_logs = [r.getMessage() for r in caplog.records if "guess_daily_writer_pool" in r.getMessage()]
    assert len(pool_logs) == 1
    assert "pulled_by_kind=" in pool_logs[0] and "final_by_kind=" in pool_logs[0]


@pytest.mark.asyncio
async def test_hand_written_day_completes_through_real_evening_task_with_recording_transport_684a(monkeypatch):
    from unittest.mock import AsyncMock
    import anthropic
    from app.tasks import guess_daily as guess_tasks
    from app.utils.guess_daily_writer import _anthropic_http_lib

    http_lib = _anthropic_http_lib()
    set_ledger(MemoryBudgetLedger())
    now = _past_now()
    details = _past_details()
    stamp = (now - timedelta(hours=1)).isoformat()
    # Add 3 distinct league champions + 1 spare set on real market IDs so 21 cards (7 per step) cleanly resolve.
    details[930001] = dict(_detail_for(930001, [("Yes", 0.66), ("No", 0.34)], stamp=stamp, name="Will Boston Celtics win the NBA championship?"), description="Seven-game series decides the league crown in June.")
    details[930002] = dict(_detail_for(930002, [("Yes", 0.31), ("No", 0.69)], stamp=stamp, name="Will Edmonton Oilers win the Stanley Cup championship?"), description="Playoff hockey runs four best-of-seven rounds.")
    details[930003] = _detail_for(930003, [("Yes", 0.28), ("No", 0.72)], stamp=stamp, name="Will Kansas City win the Super Bowl championship?")
    details[930003]["description"] = "Kansas City enters playoffs."
    details[930004] = _detail_for(930004, [("Yes", 0.68), ("No", 0.32)], stamp=stamp, name="Will Dune win Best Sound at the 2025 Oscars?")
    details[930004]["description"] = "Sound branch members vote on nominees and winners."
    details[930005] = _detail_for(930005, [("Yes", 0.31), ("No", 0.69)], stamp=stamp, name="Will Severance win Best Drama at the 2025 Emmys?")
    details[930005]["description"] = "Television Academy voters cast drama ballots in August."
    details[930006] = _detail_for(930006, [("Yes", 0.72), ("No", 0.28)], stamp=stamp, name="Will Wicked pass box office milestone?")
    details[930006]["description"] = "Wicked plays theaters worldwide."
    details[930007] = _detail_for(930007, [("Yes", 0.64), ("No", 0.36)], stamp=stamp, name="Will Starship finish orbital test?")
    details[930008] = _detail_for(930008, [("Yes", 0.62), ("No", 0.38)], stamp=stamp, name="Will Portland finish above Seattle?")
    details[930008]["description"] = "Portland faces Seattle in league play."
    details[930009] = _detail_for(930009, [("Yes", 0.35), ("No", 0.65)], stamp=stamp, name="Will The Bear win comedy trophy?")
    details[930009]["description"] = "The Bear enters television voting."
    for offset in range(10, 26):
        details[930000 + offset] = _detail_for(
            930000 + offset,
            [("Alpha", 0.44), ("Beta", 0.26), ("Gamma", 0.18), ("Delta", 0.12)] if offset in (16, 17, 18) else [("Yes", 0.33 + 0.01 * (offset % 5)), ("No", 0.67 - 0.01 * (offset % 5))],
            stamp=stamp,
            name=f"Will SubjectWord{offset} TeamClub{offset} achieve milestone {offset}?",
        )

    easy_batch = [
        {"kind": "side", "topic": "Sports", "prompt": "Boston Celtics win the NBA championship", "short": "Celtics NBA champion", "context": "Seven-game series decides the league crown in June.", "emoji": "🏀", "extras": ["🏆", "🏀"], "source": {"market_id": 930001, "outcome_name": "Yes"}},
        {"kind": "side", "topic": "Sports", "prompt": "Edmonton Oilers win the Stanley Cup championship", "short": "Oilers Stanley Cup", "context": "Playoff hockey runs four best-of-seven rounds.", "emoji": "🏒", "extras": ["🏆", "🏒"], "source": {"market_id": 930002, "outcome_name": "Yes"}},
        {"kind": "side", "topic": "Odd stuff", "prompt": "Starship finishes its orbital test", "short": "Starship orbital test", "context": "FAA launch licensing clears each flight test window.", "emoji": "🚀", "extras": ["🛰️", "🚀"], "source": {"market_id": 930007, "outcome_name": "Yes"}},
        {"kind": "side", "topic": "Stars", "prompt": "Dune wins Best Sound at the 2025 Oscars", "short": "Dune Best Sound", "context": "Sound branch members vote on nominees and winners.", "emoji": "🎬", "extras": ["🎧", "🏆"], "source": {"market_id": 930004, "outcome_name": "Yes"}},
        {"kind": "versus", "topic": "Stars", "prompt": "Which is more likely?", "short": "Wicked milestone vs The Bear trophy", "context": "Wicked plays theaters worldwide while The Bear enters television voting.", "emoji": "🎭", "options": [
            {"market_id": 930006, "outcome_name": "Yes", "label": "Wicked passes box office milestone", "short": "Wicked milestone", "emoji": "🎭"},
            {"market_id": 930009, "outcome_name": "Yes", "label": "The Bear wins comedy trophy", "short": "The Bear trophy", "emoji": "📺"},
        ]},
        {"kind": "versus", "topic": "Sports", "prompt": "Which is more likely?", "short": "Portland above Seattle vs Kansas City champion", "context": "Portland faces Seattle in league play while Kansas City enters playoffs.", "emoji": "⚡", "options": [
            {"market_id": 930008, "outcome_name": "Yes", "label": "Portland finishes above Seattle", "short": "Portland over Seattle", "emoji": "⚽"},
            {"market_id": 930003, "outcome_name": "Yes", "label": "Kansas City wins Super Bowl", "short": "Kansas City champion", "emoji": "🏈"},
        ]},
        {"kind": "side", "topic": "Stars", "prompt": "Severance wins Best Drama at the 2025 Emmys", "short": "Severance Best Drama", "context": "Television Academy voters cast drama ballots in August.", "emoji": "📺", "extras": ["🎬", "🏆"], "source": {"market_id": 930005, "outcome_name": "Yes"}},
    ]
    medium_batch = [
        {
            "kind": "four",
            "topic": "Sports" if m in (10, 11) else "Odd stuff",
            "prompt": f"SubjectWord{m} TeamClub{m} achieves milestone {m}",
            "short": f"SubjectWord{m} milestone",
            "context": "Independent monitors publish official league counts.",
            "emoji": "📊",
            "extras": ["📈", "📊"],
            "source": {"market_id": 930000 + m, "outcome_name": "Yes"},
        }
        for m in range(10, 14)
    ] + [
        {"kind": "leader", "topic": "Sports" if m == 16 else "Odd stuff", "prompt": f"Which entrant is most likely to win race {m}?", "short": f"Leader race {m}", "context": "Alpha, Beta, Gamma, and Delta compete in this yearly ranking.", "emoji": "🏁", "market_id": 930000 + m, "options": [
            {"outcome_name": "Alpha", "label": "Alpha leads", "short": "Alpha", "emoji": "🥇"},
            {"outcome_name": "Beta", "label": "Beta leads", "short": "Beta", "emoji": "🥈"},
            {"outcome_name": "Gamma", "label": "Gamma leads", "short": "Gamma", "emoji": "🥉"},
            {"outcome_name": "Delta", "label": "Delta leads", "short": "Delta", "emoji": "🏅"},
        ]}
        for m in (16, 17, 18)
    ]
    hard_batch = [
        {
            "kind": "chance",
            "topic": "Sports" if m in (19, 20) else ("Odd stuff" if m in (21, 22) else "Stars"),
            "prompt": f"SubjectWord{m} TeamClub{m} achieves milestone {m}",
            "short": f"SubjectWord{m} milestone",
            "context": "Inspectors publish final certified figures at season end.",
            "emoji": "🎯",
            "extras": ["🔥", "👀"],
            "source": {"market_id": 930000 + m, "outcome_name": "Yes"},
            "roastHigh": "{n} said {g}%. {n} already engraved the trophy." if m == 19 else "{n} said {g}%. Optimistic reading of SubjectWord" + str(m) + ".",
            "roastLow": "{n} said {g}%. Selling SubjectWord" + str(m) + " short there.",
        }
        for m in range(19, 26)
    ]
    for _c in (*easy_batch, *medium_batch, *hard_batch):
        _c.setdefault("payout_shape", "binary")
        _c.setdefault("count_basis", "total")
        _c.setdefault("date_basis", "publication")

    def _transport(request):
        body = json.loads(request.content.decode("utf-8"))
        sys_txt = str(body.get("system") or "")
        user_payload = json.loads(body["messages"][-1]["content"])
        if "duplicate_pairs" in sys_txt:
            reply = json.dumps({"duplicate_pairs": []})
        elif "roast_specific" in sys_txt or "verdicts" in sys_txt:
            verdicts = [
                {"idx": i, "ok": True, "context_leans": False, "casual_fan_knows": True, "roast_specific": True, "reason": "ok"}
                for i in range(len(user_payload.get("cards") or []))
            ]
            reply = json.dumps({"verdicts": verdicts})
        elif user_payload.get("stage") == "choose":
            reply = json.dumps({"plan": _plan_from_cards(easy_batch + medium_batch + hard_batch, user_payload.get("candidates") or ())})
        else:
            step = user_payload.get("step")
            batch = easy_batch if step == "easy" else (medium_batch if step == "medium" else hard_batch)
            reply = json.dumps({"cards": batch})
        return http_lib.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            content=_anthropic_sse_bytes(reply),
        )

    sdk_client = anthropic.Anthropic(
        api_key="test-key",
        http_client=http_lib.Client(transport=http_lib.MockTransport(_transport)),
        max_retries=0,
    )

    class _MemDb:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    cands = [
        {
            "id": mid,
            "t": (
                "Sports"
                if mid in (930001, 930002, 930003, 930008, 930010, 930011, 930016, 930019, 930020)
                else ("Stars" if mid in (930004, 930005, 930006, 930009, 930023, 930024, 930025) else "Odd stuff")
            ),
            "q": d["name"],
            "end": None,
            "o": [[o["name"], round(float(o["probability"]) * 100)] for o in d["outcomes"]],
        }
        for mid, d in details.items()
        if mid >= 930001
    ]
    stage_draft = AsyncMock()
    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: _MemDb())
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", AsyncMock(return_value=set()))
    monkeypatch.setattr(guess_tasks, "load_candidate_markets_for_writer", AsyncMock(return_value=(cands, details)))
    monkeypatch.setattr(guess_tasks, "stage_written_daily_draft", stage_draft)
    monkeypatch.setattr(guess_tasks, "stage_written_daily_failure", AsyncMock())

    res = await guess_tasks.run_write_guess_daily_cards(
        now_utc=now,
        target_day=date(2025, 6, 16),
        client=sdk_client,
        second_look_client=sdk_client,
    )
    assert res["terminal"] == "complete", res
    assert res["cards_written"] == 15
    assert res["spares_written"] >= 3
    assert res["write_calls"] == 3
    assert res["choose_calls"] == 1
    assert res["llm_calls"] == 4
    assert stage_draft.await_count == 1


def test_market_series_colon_prefix_and_league_labels_do_not_collide_684a():
    now = _past_now()
    details = _past_details()
    stamp = (now - timedelta(hours=1)).isoformat()
    details[940001] = _detail_for(940001, [("Yes", 0.34), ("No", 0.66)], stamp=stamp, name="Pro Football: 2025 Champion")
    details[940001]["description"] = "Single-elimination playoffs follow a 17-game regular season."
    details[940002] = dict(_detail_for(940002, [("Yes", 0.31), ("No", 0.69)], stamp=stamp, name="Pro Football: MVP"), description="Fifty sports writers cast ranked MVP ballots at season end.")
    details[940003] = dict(_detail_for(940003, [("Yes", 0.28), ("No", 0.72)], stamp=stamp, name="Pro Football: AFC North Winner"), description="Four teams play twice each inside the division.")

    card_champ = {
        "kind": "side",
        "topic": "Sports",
        "prompt": "Baltimore Ravens win the Pro Football 2025 Champion title",
        "short": "Ravens win 2025 title",
        "context": "Single-elimination playoffs follow a 17-game regular season.",
        "emoji": "🏈",
        "extras": ["🏆", "🏈"],
        "source": {"market_id": 940001, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    card_mvp = {
        "kind": "side",
        "topic": "Sports",
        "prompt": "Josh Allen wins the Pro Football MVP trophy",
        "short": "Josh Allen MVP",
        "context": "Fifty sports writers cast ranked MVP ballots at season end.",
        "emoji": "🏈",
        "extras": ["🏅", "🏈"],
        "source": {"market_id": 940002, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    r_ok: list[str] = []
    assert validate_written_card(card_champ, expected_step="easy", market_details=details, reference_time=now, day_seed="2025-06-16", played_fps=set(), reasons_out=r_ok), r_ok
    keys = _card_subject_keys(card_champ, details)
    assert "pro football" not in keys
    assert "baltimore ravens" in keys
    r_ok2: list[str] = []
    assert validate_written_card(
        card_mvp,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-06-16",
        played_fps=set(),
        used_market_ids={940001},
        used_subject_keys=keys,
        reasons_out=r_ok2,
    ), r_ok2

    same_team = {
        "kind": "side",
        "topic": "Sports",
        "prompt": "Baltimore Ravens win the AFC North title",
        "short": "Ravens AFC North",
        "context": "Four teams play twice each inside the division.",
        "emoji": "🏈",
        "extras": ["🏆", "🏈"],
        "source": {"market_id": 940003, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    r_dup: list[str] = []
    assert not validate_written_card(
        same_team,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-06-16",
        played_fps=set(),
        used_market_ids={940001, 940002},
        used_subject_keys=keys | _card_subject_keys(card_mvp, details),
        reasons_out=r_dup,
    )
    assert r_dup == ["duplicate_day_subject"]


def test_plural_and_count_threshold_outcome_grounding_684a():
    now = _past_now()
    details = _past_details()
    stamp = (now - timedelta(hours=1)).isoformat()
    details[940010] = dict(
        _detail_for(
            940010,
            [("1+ championships", 0.38), ("No", 0.62)],
            stamp=stamp,
            name="Oklahoma City Thunder: Championships before Jul 1, 2026",
            resolution_date="2026-07-01T00:00:00+00:00",
        ),
        description="The NBA Finals conclude every June after four playoff rounds.",
    )
    good_card = {
        "kind": "side",
        "topic": "Sports",
        "prompt": "Oklahoma City Thunder wins a championship before July 2026",
        "short": "Thunder win championship by July 2026",
        "context": "The NBA Finals conclude every June after four playoff rounds.",
        "emoji": "🏀",
        "extras": ["🏆", "🏀"],
        "source": {"market_id": 940010, "outcome_name": "1+ championships"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    r_ok: list[str] = []
    assert validate_written_card(good_card, expected_step="easy", market_details=details, reference_time=now, day_seed="2025-06-16", played_fps=set(), reasons_out=r_ok), r_ok

    unrelated_card = dict(
        good_card,
        prompt="SpaceX launches Starship this autumn",
        short="SpaceX Starship launch",
    )
    r_bad: list[str] = []
    assert not validate_written_card(unrelated_card, expected_step="easy", market_details=details, reference_time=now, day_seed="2025-06-16", played_fps=set(), reasons_out=r_bad)
    assert r_bad == ["outcome_not_grounded"]


def test_writer_brief_has_no_percent_figures_or_leaky_bad_examples_684a():
    from app.utils.guess_daily_writer import WRITER_BRIEF_PATH
    from app.utils.guess_rodeo_rules import _CONTEXT_LEAN_RE

    text = WRITER_BRIEF_PATH.read_text(encoding="utf-8")
    assert not re.search(r"\b\d+(?:\.\d+)?\s*(?:%|percent\b)", text, re.IGNORECASE)
    for forbidden_old in ("Carolina is the slight favorite", "Joe Burrow leads", "rate decision at 97", "game award at 96"):
        assert forbidden_old not in text
    for line in text.splitlines():
        if "Bad:" not in line:
            continue
        for quoted in re.findall(r'"([^"]+)"', line):
            # Ignore the question-stem example ("How likely is it ...?") whose fault is question form, not lean.
            cleaned_for_lean = re.sub(r"^\s*how\s+likely\b", "", quoted, flags=re.IGNORECASE)
            if _CONTEXT_LEAN_RE.search(cleaned_for_lean):
                # Quoted lean phrasing inside a "Bad:" line must be generic/made-up, not a named subject.
                assert not re.search(r"\b[A-Z][a-z]{2,}\b", cleaned_for_lean), (
                    f"Leaky named subject in Bad line: {line!r}"
                )


def test_writer_brief_allows_gov_money_with_daily_cap_693b():
    from app.utils.guess_daily_writer import WRITER_BRIEF_PATH

    text = WRITER_BRIEF_PATH.read_text(encoding="utf-8")
    assert "interest-rate decisions and economic releases" not in text
    assert "No more than two government-and-money cards in a day." in text
    assert "Government-and-money stories everyone has heard of are welcome, two a day at most" in text
    assert "Not a foreign central bank, not a vote count in Congress, not a named politician's fate." in text
    for kept in (
        "wars, ceasefires and attacks",
        "elections, nominations and people who hold political office",
        "criminal charges and trials",
        "deaths, illness and disasters",
        "foreign politicians and central banks",
    ):
        assert kept in text


def test_writer_brief_awards_cap_and_call271_rules_15352():
    from app.utils.guess_daily_writer import WRITER_BRIEF_PATH

    text = WRITER_BRIEF_PATH.read_text(encoding="utf-8")
    assert '"this season"' not in text
    assert '"the 2026-27 season"' in text
    assert "At most three awards-show cards in a day's fifteen," in text
    assert "The same person, team or title does not appear on two days running." in text
    assert "An awards show is limited by the cap, not by this rule." in text
    assert "## Do not over-correct" in text
    for item_num in range(11, 19):
        assert f"\n{item_num}. **" in text
    assert not re.search(r"\b\d+(?:\.\d+)?\s*(?:%|percent\b)", text, re.IGNORECASE)
