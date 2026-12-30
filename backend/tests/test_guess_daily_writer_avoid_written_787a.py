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
    details[extra_mid] = dict(
        _detail_for(
            extra_mid,
            [("Yes", 0.58), ("No", 0.42)],
            stamp=stamp,
            name="Chicago baseball club finishes above .500",
            resolution_date=future_res,
        ),
        description="Two division rivals sit within three games in the standings.",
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
    details[repl_mid] = dict(
        _detail_for(
            repl_mid,
            [("Yes", 0.72), ("No", 0.28)],
            stamp=stamp,
            name="Will Chicago finish above .500 at the All-Star break?",
            resolution_date=future_res,
        ),
        description="Two division rivals sit within three games in the standings.",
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
async def test_run_write_guess_daily_cards_protects_dec17_through_jan1_and_dec24_dec26(monkeypatch):
    captured_avoid_args: list[tuple[date, object]] = []

    class _DummyDB:
        pass

    @asynccontextmanager
    async def _fake_session():
        yield _DummyDB()

    first_day = guess_tasks._TRANSITION_WRITER_START
    last_day = guess_tasks._TRANSITION_WRITER_END
    before_day = first_day - timedelta(days=1)
    after_day = last_day + timedelta(days=1)

    assert len(guess_tasks._TRANSITION_WRITTEN_DAYS) == 5
    for offset in (0, 2, 4, 6, 8):
        assert (first_day + timedelta(days=1 + offset)) in guess_tasks._TRANSITION_WRITTEN_DAYS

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
        lambda day, **_kw: [555001, 555002],
    )
    monkeypatch.setattr(guess_tasks, "write_guess_daily_day", _fake_write_day)
    # These are real dates, and this test is only about the avoid list. A hand-picked first
    # card for one of them would read its two markets from a session this test doesn't have.
    monkeypatch.setattr(guess_tasks, "load_daily_lead_questions", lambda: {})

    dummy_client = SimpleNamespace()
    for probe_day in (before_day, first_day, first_day + timedelta(days=8), last_day, after_day):
        await guess_tasks.run_write_guess_daily_cards(
            now_utc=datetime.combine(
                probe_day - timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc
            )
            + timedelta(hours=20),
            target_day=probe_day,
            client=dummy_client,
            second_look_client=dummy_client,
        )

    assert captured_avoid_args == [
        (before_day, None),
        (first_day, [555001, 555002]),
        (first_day + timedelta(days=8), [555001, 555002]),
        (last_day, [555001, 555002]),
        (after_day, None),
    ]


@pytest.mark.asyncio
async def test_step_holding_five_cards_that_cannot_assemble_never_uses_avoid_list_before_day_exists():
    """Call 321: while no 15-card day has been built, even a 5-card step obeys avoid_main_market_ids."""
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    target_day = now.date() + timedelta(days=1)
    future_res = (now + timedelta(days=90)).isoformat()
    stamp = (now - timedelta(hours=1)).isoformat()

    base_cards = _sample_written_cards(base_mid=930000)
    details = _market_details_for_sample(now, base_mid=930000)
    # Make all 3 Easy side primaries in base_cards (<50%) fail the easy >50/<50 assembly invariant!
    # Look up Easy side IDs (930001, 930004, 930007): set them all to 0.35 (<50%).
    for side_mid in (930001, 930004, 930007):
        orig_desc = details[side_mid].get("description")
        details[side_mid] = _detail_for(
            side_mid,
            [("Yes", 0.35), ("No", 0.65)],
            stamp=stamp,
            name=details[side_mid]["name"],
            resolution_date=future_res,
        )
        if orig_desc:
            details[side_mid]["description"] = orig_desc

    # Listed market (high prob >50%) is in avoid_main_market_ids; safe rescue market (high prob >50%) is NOT.
    listed_mid = 930088
    rescue_mid = 930099
    for mid, club in ((listed_mid, "Listed Club"), (rescue_mid, "Rescue Club")):
        details[mid] = dict(
            _detail_for(
                mid,
                [("Yes", 0.68), ("No", 0.32)],
                stamp=stamp,
                name=f"{club} reaches the playoffs",
                resolution_date=future_res,
            ),
            description="Two division rivals sit within three games in the standings.",
        )
    # Rescue card uses an under-represented topic ("Stars") and >50% prob so _assemble_day_entry picks it for Easy!
    listed_card = dict(_extra_easy_side_card(listed_mid), topic="Stars", prompt="Listed Star wins an award this year", short="Listed Star award")
    rescue_card = dict(_extra_easy_side_card(rescue_mid), topic="Odd stuff", prompt="Rescue City opens a new bridge this year", short="Rescue City bridge")

    cards_by_step = {"easy": [], "medium": [], "hard": []}
    for card in base_cards:
        step = "easy" if card["kind"] in ("side", "versus") else ("medium" if card["kind"] in ("four", "leader") else "hard")
        cards_by_step[step].append(card)

    initial_plan = _plan_from_card_list(base_cards)
    # Pre-put listed_mid in easy initial plan too: choose/write must keep it blocked until a day is built!
    initial_plan["easy"].append({"kind": "side", "market_id": listed_mid})
    initial_plan["easy"].append({"kind": "side", "market_id": rescue_mid})

    step_calls: list[tuple[str, list[int]]] = []

    def responder(payload):
        if "candidates" in payload and "steps" in payload:
            # Follow-up choose call when easy holds 5 cards but cannot assemble: still obeys avoid list!
            step_calls.append(("choose", sorted(c["id"] for c in payload["candidates"])))
            return json.dumps({"steps": {"easy": [{"kind": "side", "market_id": rescue_mid}]}})
        if "cards" in payload:
            return json.dumps({
                "verdicts": [
                    {
                        "idx": idx,
                        "ok": True,
                        "context_leans": False,
                        "casual_fan_knows": True,
                        "roast_specific": True,
                        "context_earns_place": True,
                        "measure_unambiguous": True,
                        "facts_grounded": True,
                        "action_exact": True,
                        "dates_exact": True,
                        "reason": "ok",
                    }
                    for idx in range(len(payload["cards"]))
                ]
            })
        step = payload["step"]
        cand_ids = [c["id"] for c in payload["candidates"]]
        step_calls.append((step, sorted(cand_ids)))
        if step == "easy" and len(step_calls) == 1:
            return json.dumps({"cards": cards_by_step["easy"]})
        if step == "easy":
            # Rescue attempt tries returning listed_card (even if model emits it) AND rescue_card:
            # listed_card MUST be refused (`avoid_main_market`) because no 15-card day has been built yet!
            return json.dumps({"cards": [listed_card, rescue_card]})
        return json.dumps({"cards": cards_by_step[step]})

    client = _anthropic_mock_client(responder)
    day_entry, metrics = await gdw.write_guess_daily_day(
        target_day=target_day,
        candidates=_candidate_stubs_from_details(details),
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=client,
        second_look_client=client,
        today=now.date(),
        fixed_plan=initial_plan,
        max_calls=6,
        avoid_main_market_ids=[listed_mid],
    )

    assert day_entry is not None
    # Before a 15-card day exists, even when Easy already held 5 cards, `listed_mid` was NOT offered in the rescue write call!
    easy_calls = [cids for st, cids in step_calls if st == "easy"]
    assert len(easy_calls) >= 2
    assert listed_mid not in easy_calls[0]
    assert listed_mid not in easy_calls[1]
    assert metrics["rejections"].get("avoid_main_market", 0) >= 1
    assert listed_mid not in _card_market_set(day_entry["step_cards"])
    assert rescue_mid in _card_market_set(day_entry["step_cards"])
