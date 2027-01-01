"""A failed evening try leaves the cards it passed for the next try of the same night.

In #17057 four tries for one day passed 11, 18, 10 and 16 cards and each one started again from nothing, so
the day was served from stock. Together they had far more than the fifteen a day needs.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.tasks import guess_daily as guess_tasks
from app.utils import guess_daily
from app.utils import guess_daily_writer as writer
from app.utils.guess_daily import build_daily_pack
from tests.test_daily_two_worlds_opener import DAY, NOW
from tests.test_guess_daily_writer_14482 import (
    _fake_openai_client,
    _market_details_for_sample,
    _sample_written_cards,
)

STEP_OF = {"side": "easy", "versus": "easy", "four": "medium", "leader": "medium", "chance": "hard"}


def _by_step(cards) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {"easy": [], "medium": [], "hard": []}
    for card in cards:
        out[STEP_OF[card["kind"]]].append(card)
    return out


async def _one_try(cards, *, markets=None, kept=None, **kwargs):
    markets = markets or _market_details_for_sample(NOW)
    passed: dict[str, list[dict]] = {}
    client = _fake_openai_client(cards)
    entry, metrics = await writer.write_guess_daily_day(
        target_day=DAY,
        candidates=[
            {"id": mid, "t": "Sports", "q": detail["name"], "end": None,
             "o": [[row["name"], round(row["probability"] * 100)] for row in detail["outcomes"]]}
            for mid, detail in markets.items()
        ],
        market_details=markets,
        played_fps=set(),
        reference_time=NOW,
        client=client,
        second_look_enabled=False,
        today=NOW.date(),
        kept_cards=kept,
        passed_cards_out=passed,
        **kwargs,
    )
    return entry, metrics, passed, client


def _halves() -> tuple[list[dict], list[dict]]:
    """Two nights' worth of half a day: neither half makes a set, and both together do."""
    steps = _by_step(_sample_written_cards())
    first = [card for cards in steps.values() for card in cards[:3]]
    second = [card for cards in steps.values() for card in cards[3:]]
    return first, second


@pytest.mark.asyncio
async def test_the_next_try_builds_on_what_the_failed_one_passed():
    first, second = _halves()
    entry, metrics, passed, _ = await _one_try(first)
    assert entry is None and metrics["kept_cards"] == 0
    assert {step: len(cards) for step, cards in passed.items()} == {"easy": 3, "medium": 3, "hard": 3}

    alone, *_ = await _one_try(second)
    assert alone is None

    entry, metrics, _, client = await _one_try(second, kept=json.loads(json.dumps(passed)))
    assert entry is not None, metrics["rejections"]
    assert metrics["kept_cards"] == 9
    pack, _ = build_daily_pack(DAY, entry, _market_details_for_sample(NOW), NOW)
    assert len(pack["cards"]) == 15
    choose = json.loads(client.calls[0]["messages"][-1]["content"])
    kept_markets = {mid for cards in passed.values() for c in cards for mid in writer._referenced_market_ids(c)}
    assert not kept_markets & {c["id"] for c in choose["candidates"]}
    assert sum(choose["already_written_topics"].values()) == 9


@pytest.mark.asyncio
async def test_a_kept_card_is_checked_again_at_todays_prices():
    first, second = _halves()
    _, _, passed, _ = await _one_try(first)
    side = passed["easy"][0]
    mid = side["source"]["market_id"]
    markets = _market_details_for_sample(NOW)
    for row in markets[mid]["outcomes"]:
        row["is_winner"] = True
    _, metrics, later, _ = await _one_try(second, markets=markets, kept=passed)
    assert metrics["kept_cards"] == 8
    assert mid not in {m for cards in later.values() for c in cards for m in writer._referenced_market_ids(c)}


@pytest.mark.asyncio
async def test_a_kept_card_whose_market_left_the_pool_is_dropped():
    first, second = _halves()
    _, _, passed, _ = await _one_try(first)
    mid = passed["easy"][0]["source"]["market_id"]
    _, metrics, _, _ = await _one_try(second, kept=passed, avoid_main_market_ids=[mid])
    assert metrics["kept_cards"] == 8


@pytest.mark.asyncio
async def test_kept_cards_leave_room_in_every_step_and_topic(monkeypatch):
    monkeypatch.setattr(writer, "_KEPT_CARDS_PER_STEP", 2)
    first, second = _halves()
    _, _, passed, _ = await _one_try(first)
    _, metrics, _, _ = await _one_try(second, kept=passed)
    assert metrics["kept_cards"] == 6

    monkeypatch.setattr(writer, "_KEPT_CARDS_PER_STEP", 5)
    monkeypatch.setattr(writer, "_KEPT_CARDS_PER_TOPIC", 1)
    _, metrics, _, _ = await _one_try(second, kept=passed)
    assert metrics["kept_cards"] == len({c["topic"] for cards in passed.values() for c in cards})


@pytest.mark.asyncio
async def test_only_one_two_market_card_is_kept():
    pairs = [c for c in _sample_written_cards() if writer._cross_market_pair_ids(c)]
    assert len(pairs) >= 2
    _, metrics, _, _ = await _one_try([], kept={"easy": pairs}, max_daily_pairs=1)
    assert metrics["kept_cards"] == 1


class _Row(SimpleNamespace):
    """One stored day, as the draft helpers read and write it."""


def _db(row):
    return SimpleNamespace(scalar=AsyncMock(return_value=row), commit=AsyncMock())


@pytest.mark.asyncio
async def test_passed_cards_wait_in_the_failed_draft_and_outlive_an_empty_try():
    row = _Row(pack_json={"status": "draft", "draft_day_entry": None}, source_snapshot=[], edition_code="", frozen_at=NOW)
    db = _db(row)
    assert await guess_daily.load_passed_writer_cards(db, DAY) == {}
    cards = {"easy": [{"id": "a"}], "medium": [], "hard": [{"id": "b"}]}
    await guess_daily.stage_written_daily_failure(db, DAY, reason="insufficient_valid_cards", passed_cards=cards)
    assert row.pack_json["draft_day_entry"] is None and row.pack_json["cards"] == []
    assert await guess_daily.load_passed_writer_cards(db, DAY) == cards

    await guess_daily.stage_written_daily_failure(db, DAY, reason="candidate_load_statement_timeout")
    assert row.pack_json["writer_failure_reason"] == "candidate_load_statement_timeout"
    assert await guess_daily.load_passed_writer_cards(db, DAY) == cards

    # Two tries overlapped in #17057: the later to finish passed fewer cards than the first.
    await guess_daily.stage_written_daily_failure(
        db, DAY, reason="insufficient_valid_cards", passed_cards={"easy": [{"id": "a"}, {"id": "c"}], "medium": [], "hard": []}
    )
    cards["easy"].append({"id": "c"})
    assert await guess_daily.load_passed_writer_cards(db, DAY) == cards

    # A finished draft takes the row over, and a failed try after that leaves it alone.
    await guess_daily.stage_written_daily_draft(db, DAY, {"step_cards": {}})
    assert await guess_daily.load_passed_writer_cards(db, DAY) == {}
    await guess_daily.stage_written_daily_failure(db, DAY, reason="insufficient_valid_cards", passed_cards=cards)
    assert row.pack_json["draft_day_entry"] == {"step_cards": {}}


@pytest.mark.asyncio
async def test_nothing_is_read_from_a_missing_or_served_day():
    assert await guess_daily.load_passed_writer_cards(_db(None), DAY) == {}
    served = _Row(pack_json={"cards": [{}], "passed_cards": {"easy": [{"id": "a"}]}}, source_snapshot=[])
    assert await guess_daily.load_passed_writer_cards(_db(served), DAY) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["short", "timeout"])
async def test_the_job_passes_the_cards_from_one_try_to_the_next(monkeypatch, ending):
    stored = {"easy": [{"id": "old"}], "medium": [], "hard": []}
    seen: dict = {}

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class _Limit(Exception):
        pass

    async def _write(**kwargs):
        seen.update(kwargs)
        kwargs["passed_cards_out"].update(easy=[{"id": "old"}, {"id": "new"}], medium=[], hard=[])
        if ending == "timeout":
            raise _Limit
        return None, {"stopped_reason": None}

    stage = AsyncMock()
    for name, value in {
        "SoftTimeLimitExceeded": _Limit,
        "get_task_session": lambda: _Session(),
        "load_daily_lead_questions": lambda: {},
        "collect_all_played_fingerprints": AsyncMock(return_value={}),
        "load_owner_great_pairings": AsyncMock(return_value=None),
        "load_candidate_markets_for_writer": AsyncMock(return_value=([{"id": 1, "t": "Stars"}], {1: {"id": 1}})),
        "load_passed_writer_cards": AsyncMock(return_value=stored),
        "write_guess_daily_day": _write,
        "stage_written_daily_failure": stage,
    }.items():
        monkeypatch.setattr(guess_tasks, name, value)
    monkeypatch.setattr(
        "app.services.oddly_fun_reservation_reader.read_game_day_reservation", AsyncMock(return_value=None)
    )
    result = await guess_tasks._run_write_guess_daily_cards_once(
        now=datetime(2024, 1, 2, 3, 7, tzinfo=timezone.utc), day=DAY, client=object(), second_look_client=object()
    )
    assert result["terminal"] == "failed"
    assert seen["kept_cards"] == stored
    assert stage.await_args.kwargs["passed_cards"]["easy"] == [{"id": "old"}, {"id": "new"}]
