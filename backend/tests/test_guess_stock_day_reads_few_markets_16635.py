"""#16635: a stock day is built from the first cards and a few spares, not from every market.

A stock day carries every card ever played as a spare, over 400 markets, and each market
is one read. One night the first visitor waited for all of them: 50 seconds, and an error
after 30.
"""

from __future__ import annotations

import random
import time
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.models import GuessDailyEdition, GuessGroupEntry
from app.utils import guess_daily
from app.utils.guess_daily import (
    GuessEditionUnavailableError,
    GuessEditionUnscheduledError,
    _build_stock_pack,
    _repair_or_raise_auto_bank_pack,
    _schedule_market_ids,
    build_daily_pack,
    get_or_freeze_daily_edition,
    load_daily_schedule,
    synthesize_daily_schedule_day,
)
from tests.test_guess_daily_auto_bank_14358 import (
    _build_full_bank_details,
    _SyncAsyncSession,
)


@pytest.fixture(scope="module")
def stock():
    """A day nobody wrote, with a made-up price for every market of the stock."""
    schedule = load_daily_schedule()
    day = max(date.fromisoformat(key) for key in schedule["days"]) + timedelta(days=1)
    now = datetime(day.year, day.month, day.day, 8, 1, tzinfo=timezone.utc)
    entry = synthesize_daily_schedule_day(day, schedule)
    details = _build_full_bank_details(
        schedule, stamp=(now - timedelta(hours=1)).isoformat()
    )
    return day, now, entry, details


async def _build(monkeypatch, stock, *, closed=frozenset()):
    """Build with only the markets that are not ``closed``; returns the day and every read."""
    day, now, entry, details = stock
    batches: list[list[int]] = []

    async def _read(_db, market_ids):
        batches.append(list(market_ids))
        return {
            mid: details[mid]
            for mid in market_ids
            if mid in details and mid not in closed
        }

    monkeypatch.setattr(guess_daily, "load_site_market_details", _read)
    try:
        pack, _provenance = await _build_stock_pack(None, day, entry, None, now)
    except GuessEditionUnavailableError as exc:
        return exc, batches
    return pack, batches


@pytest.mark.asyncio
async def test_fifteen_cards_come_from_one_short_read(monkeypatch, stock):
    all_of_them = _schedule_market_ids(stock[2])
    assert len(all_of_them) > 400

    pack, batches = await _build(monkeypatch, stock)

    assert len(pack["cards"]) == 15
    assert len(batches) == 1 and len(batches[0]) < 80


@pytest.mark.asyncio
@pytest.mark.parametrize("written_by_hand", [False, True])
async def test_the_first_visitor_waits_for_a_few_reads(monkeypatch, written_by_hand):
    """Through the function the page and the nightly job call: a day nobody wrote, and a
    day written by hand of which not one market is open any more."""
    schedule = load_daily_schedule()
    last = max(schedule["days"])
    day = date.fromisoformat(last) + timedelta(days=0 if written_by_hand else 1)
    now = datetime(day.year, day.month, day.day, 8, 1, tzinfo=timezone.utc)
    stamp = (now - timedelta(hours=1)).isoformat()
    open_now = _build_full_bank_details(schedule, stamp=stamp)
    if written_by_hand:
        for market_id in _schedule_market_ids(schedule["days"][last]):
            open_now.pop(market_id, None)
    reads: list[int] = []

    async def _read(_db, market_ids):
        reads.extend(market_ids)
        return {mid: open_now[mid] for mid in market_ids if mid in open_now}

    monkeypatch.setattr(guess_daily, "load_site_market_details", _read)
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    GuessGroupEntry.__table__.create(engine)
    with Session(engine) as session:
        edition = await get_or_freeze_daily_edition(
            _SyncAsyncSession(session), day, now_utc=now, schedule=schedule
        )

    assert len(edition.pack_json["cards"]) == 15
    assert len(reads) < 150


@pytest.mark.asyncio
async def test_more_is_read_when_the_first_cards_and_spares_are_gone(
    monkeypatch, stock
):
    _day, _now, entry, _details = stock
    first = {
        **entry,
        "spares": {step: pool[:6] for step, pool in entry["spares"].items()},
    }

    pack, batches = await _build(
        monkeypatch, stock, closed=frozenset(_schedule_market_ids(first))
    )

    assert len(pack["cards"]) == 15
    assert 2 <= len(batches) <= 3
    read = [mid for batch in batches for mid in batch]
    assert len(read) == len(set(read)), "no market is read twice"


@pytest.mark.asyncio
async def test_a_stock_with_nothing_left_still_says_so(monkeypatch, stock):
    everything = _schedule_market_ids(stock[2])

    refusal, batches = await _build(monkeypatch, stock, closed=frozenset(everything))

    assert isinstance(refusal, GuessEditionUnscheduledError)
    assert sorted(mid for batch in batches for mid in batch) == everything


@pytest.mark.asyncio
async def test_whatever_the_whole_stock_can_build_is_still_built(monkeypatch, stock):
    """The evening check reads everything and says whether midnight can serve (#16579)."""
    day, now, entry, details = stock
    everything = _schedule_market_ids(entry)
    built_before = refused_before = 0
    cases = [
        frozenset(random.Random(seed).sample(everything, int(len(everything) * seed / 12)))
        for seed in range(12)
    ]
    # A better spare search can rescue most of the random outages. Keep a
    # definite refusal for each difficulty as well as all twelve original cases.
    for step in entry["step_cards"]:
        cases.append(frozenset(_schedule_market_ids({
            "step_cards": {step: entry["step_cards"][step]},
            "spares": {step: entry["spares"][step]},
        })))
    for seed, gone in enumerate(cases):
        left = {mid: detail for mid, detail in details.items() if mid not in gone}
        try:
            build_daily_pack(day, entry, left, now)
        except GuessEditionUnavailableError as exc:
            try:
                _repair_or_raise_auto_bank_pack(day, entry, left, now, exc)
            except GuessEditionUnavailableError:
                refused_before += 1
                continue
        built_before += 1

        pack, _batches = await _build(monkeypatch, stock, closed=gone)

        assert isinstance(pack, dict) and len(pack["cards"]) == 15, f"seed {seed}"
    assert built_before >= 3 and refused_before >= 3


def test_a_step_that_can_never_be_filled_is_said_at_once(monkeypatch, stock):
    """The search would first go through every order of the other steps' spares: hours."""
    day, now, entry, details = stock
    hard = [*entry["step_cards"]["hard"], *entry["spares"]["hard"]]
    gone = {card["source"]["market_id"] for card in hard}
    gone |= set(_schedule_market_ids({"step_cards": entry["step_cards"]}))
    left = {mid: detail for mid, detail in details.items() if mid not in gone}
    calls = []
    real = guess_daily._resolve_with_step_fit
    monkeypatch.setattr(
        guess_daily,
        "_resolve_with_step_fit",
        lambda *args, **kwargs: calls.append(1) or real(*args, **kwargs),
    )

    with pytest.raises(GuessEditionUnavailableError, match="step 'hard'"):
        build_daily_pack(day, entry, left, now)

    cards = 15 + sum(len(pool) for pool in entry["spares"].values())
    assert len(calls) == cards, "every card is looked at once and no order is tried"


def test_only_a_set_that_keeps_the_rules_gets_the_slow_draws(monkeypatch, stock):
    day, now, entry, details = stock
    drawn = []
    real = guess_daily._draw_random_games_curve
    monkeypatch.setattr(
        guess_daily,
        "_draw_random_games_curve",
        lambda *args: drawn.append(1) or real(*args),
    )
    easy = [*entry["step_cards"]["easy"], *entry["spares"]["easy"]]
    sides = {card["source"]["market_id"] for card in easy if card["kind"] == "side"}
    lopsided = {
        mid: (
            {
                **detail,
                "outcomes": [{**o, "probability": 0.28} for o in detail["outcomes"]],
            }
            if mid in sides
            else detail
        )
        for mid, detail in details.items()
    }

    with pytest.raises(GuessEditionUnavailableError):
        build_daily_pack(day, entry, lopsided, now)
    assert drawn == []

    build_daily_pack(day, entry, details, now)
    assert drawn == [1]


def test_the_search_ends_when_no_set_exists(monkeypatch, stock):
    """All first cards are gone and a fifth hard card never fits: enough cards, and no day."""
    day, now, entry, details = stock
    monkeypatch.setattr(
        guess_daily,
        "_resolve_with_step_fit",
        lambda card, *_a, kept_in_step, step_key, **_k: (
            None
            if card in entry["step_cards"][step_key]
            or (step_key == "hard" and len(kept_in_step) == 4)
            else ({"id": card["id"], "kind": card["kind"]}, [])
        ),
    )
    looked_at_before = time.monotonic()

    with pytest.raises(GuessEditionUnavailableError, match="step 'hard'"):
        build_daily_pack(day, entry, details, now)

    assert time.monotonic() - looked_at_before < 20
