"""Tests for 787: A — narrow avoid_main_market_ids writer support and spare exemption."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import anthropic
import pytest

from app.services.llm_request import MemoryBudgetLedger, set_ledger
from app.tasks import guess_daily as guess_tasks
from app.utils import guess_daily_writer as gdw
from tests.test_guess_daily_writer_14482 import (
    _detail_for,
    _market_details_for_sample,
    _sample_written_cards,
)
from tests.test_guess_daily_writer_683a import _anthropic_sse_bytes


@pytest.fixture(autouse=True)
def _clean_ledger():
    set_ledger(MemoryBudgetLedger())
    yield
    set_ledger(None)


def _card_market_set(cards_by_step: dict[str, list[dict]]) -> set[int]:
    mids: set[int] = set()
    for step_cards in cards_by_step.values():
        for card in step_cards:
            mids.update(gdw._referenced_market_ids(card))
    return mids


def _extra_easy_side_card(market_id: int) -> dict:
    return {
        "kind": "side",
        "topic": "Sports",
        "emoji": "⚾",
        "extras": ["🏟️", "🔥"],
        "prompt": "Chicago finishes above .500 at the All-Star break",
        "short": "Chicago above .500 at break",
        "context": "Two division rivals sit within three games in the standings.",
        "source": {"market_id": market_id, "outcome_name": "Yes"},
    }


def _candidate_stubs_from_details(
    details: dict[int, dict], *, topic: str = "Sports"
) -> list[dict]:
    stubs = []
    for mid in sorted(details):
        det = details[mid]
        stubs.append(
            {
                "id": mid,
                "n": det["name"],
                "t": topic,
                "end": "2025-12-30",
                "o": [[o["name"], round(o["probability"] * 100)] for o in det["outcomes"]],
            }
        )
    return stubs


def _plan_from_card_list(cards: list[dict]) -> dict[str, list[dict]]:
    plan: dict[str, list[dict]] = {"easy": [], "medium": [], "hard": []}
    for card in cards:
        kind = card["kind"]
        step = "easy" if kind in ("side", "versus") else ("medium" if kind in ("four", "leader") else "hard")
        entry: dict = {"kind": kind}
        if kind == "versus":
            entry["market_ids"] = gdw._referenced_market_ids(card)
        else:
            entry["market_id"] = gdw._referenced_market_ids(card)[0]
        plan[step].append(entry)
    return plan


def _anthropic_mock_client(responder):
    http_lib = gdw._anthropic_http_lib()

    def _transport(request):
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["messages"][-1]["content"])
        reply_text = responder(user_payload)
        return http_lib.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            content=_anthropic_sse_bytes(reply_text),
        )

    return anthropic.Anthropic(
        api_key="test-key",
        http_client=http_lib.Client(transport=http_lib.MockTransport(_transport)),
        max_retries=0,
    )


@pytest.mark.asyncio
async def test_listed_market_excluded_from_main_cards_and_empty_list_unchanged():
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    target_day = now.date() + timedelta(days=1)
    future_res = (now + timedelta(days=90)).isoformat()
    stamp = (now - timedelta(hours=1)).isoformat()

    base_cards = _sample_written_cards(base_mid=920000)
    details = _market_details_for_sample(now, base_mid=920000)
    extra_mid = 920099
    extra_card = _extra_easy_side_card(extra_mid)
    details[extra_mid] = _detail_for(
        extra_mid,
        [("Yes", 0.58), ("No", 0.42)],
        stamp=stamp,
        name="Chicago baseball club finishes above .500",
        resolution_date=future_res,
    )
    for d in details.values():
        d["resolution_date"] = future_res

    candidates = _candidate_stubs_from_details(details)
    avoid_mid = 920001  # primary card #1 (`easy`)
    full_cards_with_spare = [*base_cards, extra_card]
    fixed_plan = _plan_from_card_list(full_cards_with_spare)

    def _client_for(cards_list: list[dict]):
        by_step = {
            "easy": [c for c in cards_list if c["kind"] in ("side", "versus")],
            "medium": [c for c in cards_list if c["kind"] in ("four", "leader")],
            "hard": [c for c in cards_list if c["kind"] == "chance"],
        }

        def _respond(user_payload: dict) -> str:
            step = user_payload["step"]
            return json.dumps({"cards": by_step[step]})

        return _anthropic_mock_client(_respond)

    # None / empty list keeps identical baseline behavior: 920001 IS chosen as main card e1.
    day_default, metrics_default = await gdw.write_guess_daily_day(
        target_day=target_day,
        candidates=candidates,
        market_details=details,
        played_fps={},
        reference_time=now,
        client=_client_for(base_cards),
        second_look_enabled=False,
        fixed_plan=fixed_plan,
        max_calls=3,
    )
    assert day_default is not None
    assert metrics_default["avoid_main_candidates_excluded"] == 0
    assert avoid_mid in _card_market_set(day_default["step_cards"])

    # Empty sequence [] behaves identically to None.
    day_empty, metrics_empty = await gdw.write_guess_daily_day(
        target_day=target_day,
        candidates=candidates,
        market_details=details,
        played_fps={},
        reference_time=now,
        client=_client_for(base_cards),
        second_look_enabled=False,
        fixed_plan=fixed_plan,
        max_calls=3,
        avoid_main_market_ids=[],
    )
    assert day_empty == day_default
    assert metrics_empty["avoid_main_candidates_excluded"] == 0

    # With avoid_main_market_ids=[920001], main cards skip 920001 and select replacement 920099.
    day_filtered, metrics_filtered = await gdw.write_guess_daily_day(
        target_day=target_day,
        candidates=candidates,
        market_details=details,
        played_fps={},
        reference_time=now,
        client=_client_for(full_cards_with_spare),
        second_look_enabled=False,
        fixed_plan=fixed_plan,
        max_calls=3,
        avoid_main_market_ids=[avoid_mid],
    )
    assert day_filtered is not None
    assert metrics_filtered["cards_written"] == 15
    assert metrics_filtered["avoid_main_candidates_excluded"] == 1
    assert avoid_mid not in _card_market_set(day_filtered["step_cards"])
    assert extra_mid in _card_market_set(day_filtered["step_cards"])


@pytest.mark.asyncio
async def test_two_stage_choose_refuses_main_card_in_avoid_list_but_allows_as_spare():
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    target_day = now.date() + timedelta(days=1)
    future_res = (now + timedelta(days=90)).isoformat()
    stamp = (now - timedelta(hours=1)).isoformat()

    base_cards = _sample_written_cards(base_mid=921000)
    details = _market_details_for_sample(now, base_mid=921000)
    avoid_mid = 921001
    spare_mid = avoid_mid
    repl_mid = 921099
    repl_card = _extra_easy_side_card(repl_mid)
    details[repl_mid] = _detail_for(
        repl_mid,
        [("Yes", 0.72), ("No", 0.28)],
        stamp=stamp,
        name="Will Chicago finish above .500 at the All-Star break?",
        resolution_date=future_res,
    )
    for d in details.values():
        d["resolution_date"] = future_res

    candidates = _candidate_stubs_from_details(details)
    clean_easy = [
        c
        for c in base_cards
        if c["kind"] in ("side", "versus") and avoid_mid not in gdw._referenced_market_ids(c)
    ]
    clean_easy.insert(0, repl_card)
    clean_medium = [c for c in base_cards if c["kind"] in ("four", "leader")]
    clean_hard = [c for c in base_cards if c["kind"] == "chance"]
    plan_clean = _plan_from_card_list([*clean_easy, *clean_medium, *clean_hard])

    recorded_choose_ids: list[set[int]] = []

    def _respond(user_payload: dict) -> str:
        if user_payload.get("stage") == "choose":
            recorded_choose_ids.append({int(c["id"]) for c in user_payload["candidates"]})
            if len(recorded_choose_ids) == 1:
                return json.dumps({"plan": plan_clean})
            return json.dumps(
                {
                    "plan": {
                        "easy": [{"kind": "side", "market_id": spare_mid}],
                        "medium": [],
                        "hard": [],
                    }
                }
            )
        step = user_payload["step"]
        if step == "easy":
            # Main pass emits one forbidden card (must be refused!) plus the 5 clean primaries;
            # spare pass emits the card referencing spare_mid as a valid spare.
            if int(user_payload.get("existing_step_count") or 0) >= 5:
                batch = [base_cards[0]]
            else:
                batch = [base_cards[0], *clean_easy]
        elif step == "medium":
            batch = clean_medium
        else:
            batch = clean_hard
        return json.dumps({"cards": batch})

    day_entry, metrics = await gdw.write_guess_daily_day(
        target_day=target_day,
        candidates=candidates,
        market_details=details,
        played_fps={},
        reference_time=now,
        client=_anthropic_mock_client(_respond),
        second_look_enabled=False,
        max_calls=5,
        avoid_main_market_ids=[avoid_mid],
    )
    assert day_entry is not None
    # Initial choose omitted avoid_mid from candidates
    assert avoid_mid not in recorded_choose_ids[0]
    # Main-slot draft referencing avoid_mid was refused at validation
    assert metrics["rejections"].get("avoid_main_market", 0) >= 1
    assert avoid_mid not in _card_market_set(day_entry["step_cards"])
    # Spare pass allowed spare_mid in spares!
    assert spare_mid in _card_market_set(day_entry["spares"])


def test_collect_scheduled_main_market_ids_near_day_window_and_spares():
    anchor = date(2025, 6, 17)
    synth_schedule = {
        "days": {
            (anchor - timedelta(days=7)).isoformat(): {  # -7d -> outside ±6d window
                "step_cards": {"easy": [{"kind": "side", "source": {"market_id": 1001, "outcome_name": "Yes"}}], "medium": [], "hard": []},
                "spares": {"easy": [], "medium": [], "hard": []},
            },
            (anchor - timedelta(days=6)).isoformat(): {  # -6d -> inside ±6d window
                "step_cards": {"easy": [{"kind": "side", "source": {"market_id": 1002, "outcome_name": "Yes"}}], "medium": [], "hard": []},
                "spares": {"easy": [{"kind": "side", "source": {"market_id": 1099, "outcome_name": "Yes"}}], "medium": [], "hard": []},
            },
            (anchor + timedelta(days=1)).isoformat(): {  # +1d
                "step_cards": {
                    "easy": [{"kind": "versus", "options": [{"market_id": 2001}, {"market_id": 2002}]}],
                    "medium": [{"kind": "leader", "market_id": 2003, "options": []}],
                    "hard": [],
                },
                "spares": {"easy": [{"kind": "side", "source": {"market_id": 2099, "outcome_name": "Yes"}}], "medium": [], "hard": []},
            },
            (anchor + timedelta(days=6)).isoformat(): {  # +6d
                "step_cards": {"easy": [{"kind": "side", "source": {"market_id": 3001, "outcome_name": "Yes"}}], "medium": [], "hard": []},
                "spares": {"easy": [], "medium": [], "hard": []},
            },
            (anchor + timedelta(days=7)).isoformat(): {  # +7d -> outside ±6d window
                "step_cards": {"easy": [{"kind": "side", "source": {"market_id": 4001, "outcome_name": "Yes"}}], "medium": [], "hard": []},
                "spares": {"easy": [], "medium": [], "hard": []},
            },
        }
    }

    assert gdw.collect_scheduled_main_market_ids_near_day(
        anchor, window_days=6, schedule=synth_schedule
    ) == [1002, 2001, 2002, 2003, 3001]

    # Restricting `only_days` to protected written days excludes neighboring days
    assert gdw.collect_scheduled_main_market_ids_near_day(
        anchor,
        window_days=6,
        only_days={anchor + timedelta(days=1), anchor + timedelta(days=3), anchor + timedelta(days=5)},
        schedule=synth_schedule,
    ) == [2001, 2002, 2003]


@pytest.mark.asyncio
async def test_run_write_guess_daily_cards_protects_only_transition_days(monkeypatch):
    captured_avoid_args: list[tuple[date, object]] = []

    class _DummyDB:
        pass

    @asynccontextmanager
    async def _fake_session():
        yield _DummyDB()

    transition_day = min(guess_tasks._TRANSITION_WRITER_DAYS)
    post_day = max(guess_tasks._TRANSITION_WRITER_DAYS) + timedelta(days=1)

    async def _fake_write_day(**kwargs):
        captured_avoid_args.append((kwargs["target_day"], kwargs.get("avoid_main_market_ids")))
        return None, {"stopped_reason": "test_short_circuit", "cards_written": 0, "spares_written": 0}

    monkeypatch.setattr(guess_tasks, "get_task_session", _fake_session)
    monkeypatch.setattr(
        "app.services.oddly_fun_reservation_reader.read_game_day_reservation",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", AsyncMock(return_value={}))
    monkeypatch.setattr(guess_tasks, "load_candidate_markets_for_writer", AsyncMock(return_value=([], {})))
    monkeypatch.setattr(guess_tasks, "stage_written_daily_failure", AsyncMock())
    monkeypatch.setattr(
        guess_tasks,
        "collect_scheduled_main_market_ids_near_day",
        lambda day, **_kw: [555001, 555002] if day == transition_day else [],
    )
    monkeypatch.setattr(guess_tasks, "write_guess_daily_day", _fake_write_day)

    dummy_client = SimpleNamespace()
    await guess_tasks.run_write_guess_daily_cards(
        now_utc=datetime.combine(
            transition_day - timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc
        )
        + timedelta(hours=20),
        target_day=transition_day,
        client=dummy_client,
        second_look_client=dummy_client,
    )
    await guess_tasks.run_write_guess_daily_cards(
        now_utc=datetime.combine(
            post_day - timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc
        )
        + timedelta(hours=20),
        target_day=post_day,
        client=dummy_client,
        second_look_client=dummy_client,
    )

    assert captured_avoid_args == [
        (transition_day, [555001, 555002]),
        (post_day, None),
    ]
