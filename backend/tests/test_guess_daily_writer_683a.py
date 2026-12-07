"""Tests for Decision 683: A — nightly writer Opus upgrade, examples, statement gate, judge checks, context log, retry subjects."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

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
from tests.test_guess_daily_writer_14482 import _detail_for, _fake_openai_client, _sample_written_cards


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
        base_mid + 1: _detail_for(base_mid + 1, [("Yes", 0.72), ("No", 0.28)], stamp=stamp, name="Will Boston finish top two in the East?"),
        base_mid + 2: _detail_for(base_mid + 2, [("Yes", 0.68), ("No", 0.32)], stamp=stamp, name="Will Dune win Best Sound?"),
        base_mid + 3: _detail_for(base_mid + 3, [("Yes", 0.44), ("No", 0.56)], stamp=stamp, name="Will Severance win Best Drama Series?"),
        base_mid + 4: _detail_for(base_mid + 4, [("Yes", 0.31), ("No", 0.69)], stamp=stamp, name="Will Starship complete orbital refuel test by May?", resolution_date=may_iso),
        base_mid + 5: _detail_for(base_mid + 5, [("Yes", 0.64), ("No", 0.36)], stamp=stamp, name="Will Edmonton reach the Western Conference Final?"),
        base_mid + 6: _detail_for(base_mid + 6, [("Yes", 0.46), ("No", 0.54)], stamp=stamp, name="Will Florida win the Eastern Conference again?"),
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
    assert MAX_WRITER_TOKENS_PER_NIGHT == 200_000
    assert MAX_WRITER_CALLS_PER_NIGHT == 5
    assert MAX_WRITER_COST_USD_PER_NIGHT == 6.00
    assert WRITER_MAX_OUTPUT_TOKENS == 24_000
    assert WRITER_STEP_MAX_OUTPUT_TOKENS == {"easy": 24_000, "medium": 28_000, "hard": 24_000}
    assert WRITER_CUTOFF_RETRY_MAX_OUTPUT_TOKENS == 32_000
    assert SECOND_LOOK_MAX_OUTPUT_TOKENS == 8_000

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
    writer_client = _fake_openai_client([cards[0]], p_tok=500, c_tok=22_000)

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
        max_cost_usd=1.12,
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
    payloads_seen: list[dict] = []

    def _step_writer(**kwargs):
        payload = json.loads(kwargs["messages"][0]["content"])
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
        "prompt": "How many posts does Elon Musk finish with this week?",
        "short": "Elon post bracket",
        "context": "Counts track public posts across a seven-day window.",
        "market_id": 970001,
        "options": [
            {"outcome_name": "320-339", "label": "320 to 339 posts", "short": "320-339", "emoji": "1️⃣"},
            {"outcome_name": "340-359", "label": "340 to 359 posts", "short": "340-359", "emoji": "2️⃣"},
            {"outcome_name": "360-379", "label": "360 to 379 posts", "short": "360-379", "emoji": "3️⃣"},
            {"outcome_name": "380+", "label": "380 or more posts", "short": "380+", "emoji": "4️⃣"},
        ],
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
    nba_standings_detail = _detail_for(
        980005,
        [("Yes", 0.72), ("No", 0.28)],
        stamp=stamp,
        name="Will Boston finish top two in the East?",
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
    details[900001] = _detail_for(
        900001,
        [("Yes", 0.38), ("No", 0.62)],
        stamp=(now - timedelta(hours=1)).isoformat(),
        name="Will Brooks Koepka win a major in 2025?",
        resolution_date="2026-01-14T00:00:00+00:00",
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
    details[900001]["rules"] = "Measures official O'Hare snowfall during December 2025."
    card = {
        "kind": "side",
        "topic": "Odd stuff",
        "prompt": "Chicago gets over four inches of snow in December",
        "short": "Chicago December snow",
        "context": "O'Hare Airport records official winter totals for the city.",
        "emoji": "❄️",
        "extras": ["🌨️", "❄️"],
        "source": {"market_id": 900001, "outcome_name": "Yes"},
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
    import httpx
    from app.services.llm_request import complete_chat_detailed
    from app.utils.guess_daily_writer import _extract_response_text

    set_ledger(MemoryBudgetLedger())
    recorded_bodies: list[dict] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        recorded_bodies.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            content=_anthropic_sse_bytes('{"cards":[{"kind":"side","topic":"Sports"}]}'),
        )

    # Real SDK with NO timeout override (default timeout would reject >21,333 tokens unless streamed).
    client = anthropic.Anthropic(
        api_key="test-key",
        http_client=httpx.Client(transport=httpx.MockTransport(_handler)),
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
    import httpx
    from app.tasks import guess_daily as guess_tasks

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

    def _timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out reading stream", request=request)

    timeout_client = anthropic.Anthropic(
        api_key="test-key",
        http_client=httpx.Client(transport=httpx.MockTransport(_timeout_handler)),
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


def test_write_guess_daily_cards_time_limits_and_client_timeout_684a(monkeypatch):
    import httpx
    from app.tasks import write_guess_daily_cards
    from app.utils.discover_fun_scout import SCOUT_ANTHROPIC_API_KEY_ENV
    from app.utils.guess_daily_writer import (
        WRITER_ANTHROPIC_READ_TIMEOUT_SECONDS,
        WRITER_ANTHROPIC_TOTAL_TIMEOUT_SECONDS,
        build_writer_anthropic_client,
    )

    assert write_guess_daily_cards.soft_time_limit == 1800
    assert write_guess_daily_cards.time_limit == 1860

    monkeypatch.setenv(SCOUT_ANTHROPIC_API_KEY_ENV, "sk-ant-test-key-123")
    client = build_writer_anthropic_client()
    assert isinstance(client.timeout, httpx.Timeout)
    assert client.timeout.read == WRITER_ANTHROPIC_READ_TIMEOUT_SECONDS
    assert client.timeout.connect == 30.0
    assert WRITER_ANTHROPIC_TOTAL_TIMEOUT_SECONDS >= 600.0
    assert client.max_retries == 0


def test_writer_brief_has_no_percent_figures_or_leaky_bad_examples_684a():
    from app.utils.guess_daily_writer import WRITER_BRIEF_PATH, _CONTEXT_LEAN_RE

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
