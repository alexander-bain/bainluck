"""Rules of the cross-market ripple detector, each tested in both directions.

Every clock is passed in, and every date is in 2024, so no test ages.
"""

from __future__ import annotations

import ast
import calendar
import copy
import json
import math
import os
import random
import re
import subprocess
import sys
import time
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from itertools import permutations, product
from pathlib import Path
from typing import Any

import pytest

from app.utils import cu_ripples
from app.utils.cu_ripples import (
    WINDOW_LIMITS,
    MarketRipple,
    Refusal,
    RipplePolicy,
    RippleResult,
    detect_ripples,
    detect_ripples_all_windows,
    verify_summary,
)
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY
from app.utils.futures_liveness import (
    BOOK_REFUSED_KEY,
    ENTITY_LINKS_METADATA_KEY,
    VENUE_SETTLED_KEY,
)

NOW = datetime(2024, 7, 15, 12, 0, tzinfo=UTC)
CELTICS, LAKERS, NBA, SWIFT, GEORGIA_A, GEORGIA_B, SIXERS, VENUE_ORG = range(1, 9)
PARIS, CAVALIERS, CITY, MUNICH = range(31, 35)
ITALY, WORLD_CUP, DEMOCRATS, NEVADA, ARIZONA, SENATE, IRAN, ISRAEL = range(11, 19)
FED, BITCOIN, UKRAINE, RUSSIA, USA, OSCARS, FILM, CHIPS = range(21, 29)
REPUBLICANS = 29
SPAIN_VOTE = 30
#: Seconds of processor time for a whole catalog. At least five times what it takes, so
#: a slow machine does not fail it, and work that grows with the square still does.
TIME_LIMIT = 15
#: Built here, so that no test file holds a date without its year.
YEAR_END = f"{calendar.month_name[12]} 31"


def entity(eid: int, name: str, kind: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": eid,
        "kind": kind,
        "canonical_name": name,
        "slug": None,
        "sport_key": None,
        "source_team_id": None,
        "external_ref": None,
        **extra,
    }


def team(eid: int, name: str) -> dict[str, Any]:
    return entity(
        eid, name, "team", sport_key="basketball_nba", source_team_id=100 + eid
    )


ENTITIES = {
    CELTICS: team(CELTICS, "Boston Celtics"),
    LAKERS: team(LAKERS, "Los Angeles Lakers"),
    NBA: entity(NBA, "NBA", "competition"),
    SWIFT: entity(SWIFT, "Taylor Swift", "person"),
    GEORGIA_A: entity(GEORGIA_A, "Georgia", "place"),
    GEORGIA_B: entity(GEORGIA_B, "Georgia", "place"),
    SIXERS: team(SIXERS, "Philadelphia 76ers"),
    VENUE_ORG: entity(VENUE_ORG, "Kalshi", "organisation"),
    ITALY: entity(ITALY, "Italy", "place"),
    WORLD_CUP: entity(WORLD_CUP, "World Cup", "competition"),
    DEMOCRATS: entity(DEMOCRATS, "Democratic Party", "organisation"),
    REPUBLICANS: entity(REPUBLICANS, "Republican Party", "organisation"),
    NEVADA: entity(NEVADA, "Nevada", "place"),
    ARIZONA: entity(ARIZONA, "Arizona", "place"),
    SENATE: entity(SENATE, "US Senate", "competition"),
    IRAN: entity(IRAN, "Iran", "place"),
    ISRAEL: entity(ISRAEL, "Israel", "place"),
    FED: entity(FED, "Federal Reserve", "organisation"),
    BITCOIN: entity(BITCOIN, "Bitcoin", "asset"),
    UKRAINE: entity(UKRAINE, "Ukraine", "place"),
    RUSSIA: entity(RUSSIA, "Russia", "place"),
    USA: entity(USA, "United States", "place"),
    OSCARS: entity(OSCARS, "Oscars", "competition"),
    FILM: entity(FILM, "The Paper Lighthouse", "work"),
    CHIPS: entity(CHIPS, "Nvidia", "company"),
    PARIS: entity(PARIS, "Paris Saint-Germain", "team", sport_key="soccer_france"),
    CITY: entity(CITY, "Manchester City", "team", sport_key="soccer_epl"),
    MUNICH: entity(MUNICH, "Bayern Munich", "team", sport_key="soccer_germany"),
    CAVALIERS: team(CAVALIERS, "Cleveland Cavaliers"),
}


def answer(oid: int, mid: int, name: str = "Yes", p: Any = 0.19, **over: Any) -> dict:
    half = 0.01
    row = {
        "id": oid,
        "external_id": f"x-{oid}",
        "market_id": mid,
        "team_id": None,
        "name": name,
        "current_probability": p,
        "current_yes_bid": p - half if isinstance(p, float) else None,
        "current_yes_ask": p + half if isinstance(p, float) else None,
        "last_updated": NOW,
        "is_winner": None,
        "resolution_source": None,
    }
    return {**row, **over}


def market(
    mid: int,
    title: str,
    now_p: float = 0.19,
    *,
    links: tuple[int, ...] | None = (CELTICS,),
    options: tuple[int, ...] = (),
    meta: dict[str, Any] | None = None,
    answers: list[dict] | None = None,
    **over: Any,
) -> dict[str, Any]:
    metadata: dict[str, Any] = dict(meta or {})
    if links is not None:
        metadata[ENTITY_LINKS_METADATA_KEY] = {
            "batch": "example",
            "title": list(links),
            "options": list(options),
        }
    row = {
        "id": mid,
        "source": "kalshi",
        "external_id": f"m-{mid}",
        "name": title,
        "category": "sports",
        "group_id": None,
        "market_type": "claim",
        "mutually_exclusive": True,
        "status": "open",
        "resolution_date": datetime(2024, 12, 31, tzinfo=UTC),
        "expiration_time": None,
        "market_metadata": metadata,
        "outcomes": answers or [answer(mid * 10, mid, p=now_p)],
    }
    return {**row, **over}


def reading(
    hours_ago: float, p: Any, bookmaker: str = "kalshi", **over: Any
) -> dict[str, Any]:
    priced = isinstance(p, float) and math.isfinite(p)
    row = {
        "captured_at": NOW - timedelta(hours=hours_ago),
        "probability": p,
        "yes_bid": round(p - 0.01, 6) if priced else None,
        "yes_ask": round(p + 0.01, 6) if priced else None,
        "bookmaker": bookmaker,
    }
    return {**row, **over}


def path(*points: tuple[float, Any], bookmaker: str = "kalshi") -> list[dict]:
    return [reading(hours, p, bookmaker) for hours, p in points]


def steady_move(
    before: float, after: float, *, at: float = 3.0, bookmaker: str = "kalshi"
) -> list[dict]:
    """Polled hourly for thirty hours, with one step ``at`` hours ago."""
    return [
        reading(h / 2, before if h / 2 > at else after, bookmaker)
        for h in range(60, -1, -1)
    ]


#: A second, different market about the same subject that always qualifies.
def partner(mid: int = 90, **over: Any) -> tuple[dict, dict[int, list[dict]]]:
    row = market(mid, "Will the Boston Celtics win the East?", 0.31, **over)
    return row, {mid * 10: steady_move(0.22, 0.31, bookmaker=row["source"])}


def run(
    rows: list[Any],
    readings: dict[int, Any],
    *,
    window_hours: int = 6,
    entities: dict[int, Any] | None = None,
    policy: RipplePolicy | None = None,
) -> RippleResult:
    return detect_ripples(
        rows,
        readings,
        now=NOW,
        window_hours=window_hours,
        entities=ENTITIES if entities is None else entities,
        policy=policy or RipplePolicy(),
    )


TITLE = "Will the Boston Celtics win the NBA title?"


def with_partner(
    readings: Any,
    now_p: float = 0.19,
    *,
    window_hours: int = 6,
    policy: RipplePolicy | None = None,
    **over: Any,
) -> RippleResult:
    """Run one leg under test next to a market that always qualifies."""
    row = market(1, TITLE, now_p, **over)
    other, other_readings = partner()
    if window_hours == 1:
        other_readings = {
            900: path((3, 0.22), (1.5, 0.22), (0.5, 0.31), (0.2, 0.31), (0, 0.31))
        }
    return run(
        [row, other],
        {10: readings, **other_readings},
        window_hours=window_hours,
        policy=policy,
    )


def mover_of(result: RippleResult, mid: int = 1) -> Any:
    found = [
        mover
        for ripple in result.ripples
        for mover in ripple.movers
        if mover.market_id == mid
    ]
    assert len(found) == 1, result.refusals
    return found[0]


def assert_refused(result: RippleResult, reason: Refusal) -> None:
    assert result.ripples == (), result.ripples
    assert result.refusals.get(reason.value), result.refusals


# ── the number contract ────────────────────────────────────────────────────


def test_two_markets_about_one_team_are_one_ripple():
    result = with_partner(steady_move(0.12, 0.19))
    (ripple,) = result.ripples
    assert ripple.summary == (
        "Two markets about the Boston Celtics moved in the last 6 hours. "
        '"Will the Boston Celtics win the East?" went from 22% to 31%. '
        '"Will the Boston Celtics win the NBA title?" went from 12% to 19%.'
    )
    assert ripple.anchor_entity.to_dict() == {
        "id": "1",
        "name": "Boston Celtics",
        "kind": "entity",
        "phrase": "markets about the Boston Celtics",
    }
    assert ripple.window == "6h"
    assert ripple.cutoff_at == NOW - timedelta(hours=6)
    assert ripple.as_of == NOW
    assert ripple.directions == "up"
    assert ripple.more_markets == 0
    assert ripple.lead_mover.market_id == 90
    assert [m.market_id for m in ripple.companion_movers] == [1]
    assert verify_summary(ripple)


def test_cutoff_is_the_last_reading_before_the_window_never_the_first_inside_it():
    points = path((9, 0.10), (7, 0.12), (6.5, 0.12), (5.5, 0.15), (1, 0.19), (0, 0.19))
    mover = mover_of(with_partner(points))
    assert (mover.cutoff_pct, mover.now_pct, mover.delta_pts) == (12, 19, 7)
    assert mover.cutoff_reading_at == NOW - timedelta(hours=6.5)


def test_a_market_first_read_inside_the_window_has_no_cutoff_number():
    points = path((5.9, 0.12), (5, 0.12), (1, 0.19), (0, 0.19))
    assert_refused(with_partner(points), Refusal.NO_CUTOFF_READING)


def test_a_reading_exactly_at_the_cutoff_counts():
    points = path((7, 0.12), (6, 0.12), (1, 0.19), (0, 0.19))
    mover = mover_of(with_partner(points))
    assert mover.cutoff_reading_at == NOW - timedelta(hours=6)


def opened(hours: int, age: float, *inside: dict[str, Any]) -> RippleResult:
    """The last number before the window is ``age`` hours old, and ``inside`` is what the
    window saw before the move, which came an hour or less ago."""
    points = path((hours + age + 1, 0.12), (hours + age, 0.12))
    points += [*inside, *path((0.8, 0.19), (0.4, 0.19), (0, 0.19))]
    return with_partner(points, window_hours=hours)


@pytest.mark.parametrize("limits", WINDOW_LIMITS, ids=lambda w: f"{w.hours}h")
@pytest.mark.parametrize("late", [False, True])
def test_a_move_after_a_gap_in_the_polls_may_be_older_than_the_window(limits, late):
    """No poll between the old number and the new one says on which side it moved."""
    age = limits.now_max_age / timedelta(hours=1) + (0.01 if late else 0)
    result = opened(limits.hours, age)
    if late:
        assert_refused(result, Refusal.STALE_CUTOFF_READING)
    else:
        assert mover_of(result).cutoff_pct == 12


@pytest.mark.parametrize("limits", WINDOW_LIMITS, ids=lambda w: f"{w.hours}h")
@pytest.mark.parametrize("late", [False, True])
def test_a_poll_inside_the_window_proves_that_an_old_number_still_held(limits, late):
    age = limits.cutoff_max_age / timedelta(hours=1) + (0.01 if late else 0)
    result = opened(limits.hours, age, reading(0.95, 0.12))
    if late:
        assert_refused(result, Refusal.STALE_CUTOFF_READING)
    else:
        assert mover_of(result).cutoff_pct == 12


@pytest.mark.parametrize(
    "inside, proved",
    [
        (reading(5, 0.13), True),
        (reading(5, 0.131), False),
        (reading(5, 0.11), True),
        (reading(5, 0.19), False),
        # The same number on another basis, and a number without a book.
        (reading(5, 0.12, yes_bid=0.10, yes_ask=0.18), False),
        (reading(5, 0.12, yes_bid=None, yes_ask=None), False),
        (reading(5, 0.12, yes_ask=0.40), False),
        (reading(5, 0.12, yes_bid=0.02, yes_ask=0.22), False),
        # A last trade that left the unmoved middle of the book.
        (reading(5, 0.14, yes_bid=0.11, yes_ask=0.13), False),
        (reading(5, 0.15, yes_bid=0.08, yes_ask=0.16), False),
    ],
)
def test_only_the_old_number_itself_proves_that_it_still_held(inside, proved):
    later = reading(4, 0.12)
    result = opened(6, 10, inside, later)
    if proved:
        assert mover_of(result).cutoff_pct == 12
    else:
        # A later poll at the old number does not help: it may have moved back.
        assert_refused(result, Refusal.STALE_CUTOFF_READING)


def test_a_poll_on_the_far_side_of_a_small_floor_proves_nothing():
    """One point is a move of its own when the policy says so."""
    for points, told in ((1, False), (2, True)):
        policy = RipplePolicy(min_move_points=points)
        rows = [*path((17, 0.12), (16, 0.12)), *path((5, 0.13), (4, 0.13))]
        rows += path((2, 0.19), (1, 0.19), (0, 0.19))
        result = with_partner(rows, policy=policy)
        assert bool(result.ripples) is told


def test_a_rivals_number_from_before_a_gap_takes_no_share():
    """The rival moved after its last old poll and nobody saw when. The list at the cutoff
    is not known, so the plain reading is printed. It would be 50 in 103 otherwise."""
    then, now = (0.50, 0.25, 0.25), (0.60, 0.20, 0.20)
    gap = path((11, 0.28), (10, 0.28), (3, 0.20), (1, 0.20), (0, 0.20))
    assert mover_of(field_run(then, now, {11: gap})).cutoff_pct == 50
    held = path((11, 0.28), (10, 0.28), (5, 0.28), (1, 0.20), (0, 0.20))
    assert mover_of(field_run(then, now, {11: held})).cutoff_pct == 49


def test_a_rival_that_moved_more_in_a_gap_keeps_the_news_to_itself():
    """It may have moved before the window. But the answer beside it is not the news."""
    then, now = (0.50, 0.25, 0.25), (0.60, 0.20, 0.20)
    gap = path((11, 0.50), (10, 0.50), (3, 0.20), (1, 0.20), (0, 0.20))
    result = field_run(then, now, {11: gap})
    assert_refused(result, Refusal.NOT_THE_SHOWN_NUMBER)
    assert result.refusals[Refusal.STALE_CUTOFF_READING] == 1
    # On a board of separate claims each answer has its own news.
    assert mover_of(field_run(then, now, {11: gap}, mutually_exclusive=False))


def test_a_rival_that_was_never_polled_again_keeps_its_number_for_a_while():
    """Nothing says that it changed. After a day it says nothing any more."""
    then, now = (0.55, 0.40, 0.36), (0.61, 0.40, 0.28)
    recent = path((11, 0.40), (10, 0.40))
    mover = mover_of(field_run(then, now, {11: recent}))
    assert (mover.cutoff_pct, mover.now_pct) == (42, 47)
    old = path((32, 0.40), (31, 0.40))
    assert_refused(field_run(then, now, {11: old}), Refusal.NOT_THE_SHOWN_NUMBER)


@pytest.mark.parametrize("limits", WINDOW_LIMITS, ids=lambda w: f"{w.hours}h")
@pytest.mark.parametrize("late", [False, True])
def test_the_newest_reading_must_be_fresh(limits, late):
    age = limits.now_max_age / timedelta(hours=1) + (0.01 if late else 0)
    hold = limits.min_hold / timedelta(hours=1)
    before = limits.hours + 0.4
    points = path((before + 1, 0.12), (before, 0.12), (age + hold, 0.19), (age, 0.19))
    result = with_partner(points, window_hours=limits.hours)
    if late:
        assert_refused(result, Refusal.STALE_NOW_READING)
    else:
        assert mover_of(result).now_reading_at == NOW - timedelta(hours=age)


def test_readings_from_the_future_are_ignored():
    points = [*steady_move(0.12, 0.19), reading(-1, 0.60)]
    assert mover_of(with_partner(points)).now_pct == 19


@pytest.mark.parametrize(
    "before, after, moved",
    [
        (0.124, 0.165, True),  # 12 to 17, although the readings are 4.1 apart
        (0.125, 0.174, False),  # 13 to 17, although the readings are 4.9 apart
        (0.12, 0.17, True),
        (0.12, 0.16, False),
        (0.17, 0.12, True),
        (0.16, 0.12, False),
    ],
)
def test_the_floor_is_applied_to_the_printed_numbers(before, after, moved):
    result = with_partner(steady_move(before, after), after)
    if moved:
        mover = mover_of(result)
        assert abs(mover.delta_pts) == 5
        assert mover.cutoff_pct + mover.delta_pts == mover.now_pct
    else:
        assert_refused(result, Refusal.ONE_MOVER)


def test_percentages_round_a_half_up_like_every_other_surface():
    contract = json.loads(
        (
            Path(__file__).resolve().parents[2] / "contracts/rendered_percent.json"
        ).read_text(encoding="utf-8")
    )
    rows = [
        (row["probability"], row["percent"])
        for row in contract["cases"]
        if isinstance(row["probability"], float) and 0.08 <= row["probability"] <= 0.9
    ]
    assert len(rows) >= 5
    for probability, printed in rows:
        start = 0.03 if probability > 0.5 else 0.95
        result = with_partner(steady_move(start, probability), probability)
        assert mover_of(result).now_pct == printed, probability


def test_a_round_trip_inside_the_window_is_not_a_move():
    points = path((8, 0.40), (7, 0.40), (4, 0.70), (3, 0.70), (1, 0.41), (0, 0.41))
    result = with_partner(points, 0.41)
    assert_refused(result, Refusal.ONE_MOVER)
    # The nearest true move: the same path that stays up.
    points = path((8, 0.40), (7, 0.40), (4, 0.70), (3, 0.70), (1, 0.70), (0, 0.70))
    assert mover_of(with_partner(points, 0.70)).delta_pts == 30


def test_the_printed_number_must_match_the_market_row():
    assert_refused(
        with_partner(steady_move(0.12, 0.19), 0.21), Refusal.NOT_THE_SHOWN_NUMBER
    )
    # 19.4 and 18.6 both print 19.
    assert mover_of(with_partner(steady_move(0.12, 0.194), 0.186)).now_pct == 19


# ── persistence: one bad poll never makes a move ───────────────────────────


def test_one_bad_poll_now_is_not_a_move():
    points = path((8, 0.12), (7, 0.12), (2, 0.12), (1, 0.12), (0, 0.19))
    assert_refused(with_partner(points), Refusal.UNCONFIRMED_NOW)
    points = path((8, 0.12), (7, 0.12), (2, 0.12), (1, 0.19), (0, 0.19))
    assert mover_of(with_partner(points)).delta_pts == 7


def test_one_bad_poll_at_the_cutoff_is_not_a_move():
    points = path((8, 0.19), (7, 0.19), (6.1, 0.12), (5, 0.19), (1, 0.19), (0, 0.19))
    assert_refused(with_partner(points), Refusal.UNCONFIRMED_CUTOFF)


def test_the_cutoff_level_may_be_confirmed_from_either_side():
    earlier = path((8, 0.19), (7, 0.12), (6.1, 0.12), (5, 0.16), (1, 0.19), (0, 0.19))
    later = path((8, 0.16), (7, 0.16), (6.1, 0.12), (5, 0.12), (1, 0.19), (0, 0.19))
    for points in (earlier, later):
        assert mover_of(with_partner(points)).cutoff_pct == 12


def test_a_flapping_market_confirms_nothing():
    points = path(*((h, 0.12 if h % 2 else 0.19) for h in range(12, -1, -1)))
    result = with_partner(points)
    assert result.ripples == ()


def test_two_polls_moments_apart_are_one_poll():
    points = path((8, 0.12), (7, 0.12), (1, 0.12), (0.05, 0.19), (0, 0.19))
    assert_refused(with_partner(points), Refusal.UNCONFIRMED_NOW)
    points = path((8, 0.12), (7, 0.12), (1, 0.12), (0.5, 0.19), (0, 0.19))
    assert mover_of(with_partner(points)).delta_pts == 7


def test_the_floor_must_hold_for_the_confirming_poll_too():
    # Without the very last poll this market moved four points, not five.
    points = path((8, 0.12), (7, 0.12), (2, 0.16), (1, 0.16), (0, 0.17))
    assert_refused(with_partner(points, 0.17), Refusal.UNCONFIRMED_NOW)
    points = path((8, 0.12), (7, 0.12), (2, 0.17), (1, 0.17), (0, 0.18))
    assert mover_of(with_partner(points, 0.18)).delta_pts == 6


#: The same level twice, two hours apart, with a poll between them that cannot be used.
UNUSABLE = [
    {"yes_bid": 0.17, "yes_ask": 0.29},  # a book twelve points wide
    {"yes_bid": None, "yes_ask": None},
    {"yes_bid": 0.23, "yes_ask": 0.0},
]


@pytest.mark.parametrize("patch", [{}, *UNUSABLE])
def test_a_bad_poll_is_not_confirmed_across_a_poll_at_another_level(patch):
    """The market had already left 46% when one stale 46% was read at the cutoff."""
    old = path((10, 0.46), (9, 0.46), (8, 0.46))
    new = path((5, 0.23), (4, 0.23), (2, 0.33), (1, 0.33), (0, 0.33))
    points = [*old, reading(7, 0.23, **patch), reading(6.2, 0.46), *new]
    assert_refused(with_partner(points, 0.33), Refusal.UNCONFIRMED_CUTOFF)
    # The same the other way round: one old spike does not confirm one new spike.
    quiet = [reading(h, 0.12, yes_bid=0.06, yes_ask=0.18) for h in (4, 3, 2, 1)]
    points = [*path((8, 0.12), (7, 0.12), (5, 0.19)), *quiet, reading(0, 0.19)]
    assert_refused(with_partner(points), Refusal.UNCONFIRMED_NOW)


@pytest.mark.parametrize("patch", UNUSABLE)
def test_polls_that_cannot_be_used_confirm_nothing_and_hide_nothing(patch):
    def points(far: list[dict]) -> list[dict]:
        held = [reading(h, 0.23, **patch) for h in (8, 7, 5, 4)]
        return [*far, *held, reading(6.2, 0.23), *path((2, 0.33), (1, 0.33), (0, 0.33))]

    assert_refused(with_partner(points([]), 0.33), Refusal.UNCONFIRMED_CUTOFF)
    # A good poll of the same level beyond them is proof: it never left that level.
    assert mover_of(with_partner(points(path((9, 0.23))), 0.33)).cutoff_pct == 23


def test_a_switch_from_last_trade_to_middle_price_is_not_a_move():
    """A book of ten points is stored as the last trade and a tighter one as its middle.
    Nobody traded and the middle stayed at 15, but the stored number fell from 20."""
    wide = {"yes_bid": 0.10, "yes_ask": 0.20}
    tight = {"yes_bid": 0.11, "yes_ask": 0.19}
    book = {"current_yes_bid": 0.11, "current_yes_ask": 0.19}
    points = [
        *(reading(h, 0.20, **wide) for h in (9, 8, 7, 6, 5)),
        *(reading(h, 0.15, **tight) for h in (3, 2, 1, 0)),
    ]
    row = {"answers": [answer(10, 1, p=0.15, **book)]}
    assert_refused(with_partner(points, **row), Refusal.BASIS_CHANGED)
    # When the book itself moved as far, it is a move.
    moved = [
        *(reading(h, 0.22, yes_bid=0.17, yes_ask=0.27) for h in (9, 8, 7, 6, 5)),
        *points[5:],
    ]
    mover = mover_of(with_partner(moved, **row))
    assert (mover.cutoff_pct, mover.now_pct) == (22, 15)
    # One point of drift is rounding, two are another kind of number.
    for middle, reason in ((0.21, None), (0.20, Refusal.BASIS_CHANGED)):
        book = {"yes_bid": middle - 0.05, "yes_ask": middle + 0.05}
        drift = [*(reading(h, 0.22, **book) for h in (9, 8, 7)), *points[5:]]
        result = with_partner(drift, **row)
        assert bool(result.ripples) == (reason is None)
        assert reason is None or result.refusals[reason]


def test_what_storage_cannot_prove_about_the_last_hour_stays_refused():
    """The fast poll writes a row only when the number changes. One old row may still have
    been the level at the cutoff, but nothing stored says that anybody looked."""
    jump = path((0.9, 0.19), (0.5, 0.19), (0, 0.19))
    single = with_partner([reading(3, 0.12), *jump], window_hours=1)
    assert_refused(single, Refusal.STALE_CUTOFF_READING)
    single = with_partner([reading(1.4, 0.12), *jump], window_hours=1)
    assert_refused(single, Refusal.UNCONFIRMED_CUTOFF)
    # ``valid_until`` alone only closes the gap to the next row.
    until = NOW - timedelta(hours=0.9)
    closed = reading(1.4, 0.12, valid_until=until, reading_count=1)
    result = with_partner([closed, *jump], window_hours=1)
    assert_refused(result, Refusal.UNCONFIRMED_CUTOFF)
    # Two equal polls folded into one row, or a second row, are proof.
    folded = reading(3, 0.12, valid_until=until, reading_count=2)
    for proof in ([folded], path((3, 0.12), (1.4, 0.12))):
        (ripple,) = with_partner([*proof, *jump], window_hours=1).ripples
        assert ripple.window == "1h"


def test_an_end_time_in_the_future_does_not_make_a_level_older():
    still_open = {"reading_count": 2, "valid_until": NOW + timedelta(hours=1)}
    points = path((2, 0.12), (1.4, 0.12))
    result = with_partner([*points, reading(0.1, 0.19, **still_open)], window_hours=1)
    assert_refused(result, Refusal.UNCONFIRMED_NOW)
    points.append(reading(0.5, 0.19, **still_open))
    mover = mover_of(with_partner(points, window_hours=1))
    assert mover.now_reading_at == NOW


def test_a_poll_that_cannot_be_used_does_not_say_when_the_move_was():
    bookless = {"yes_bid": None, "yes_ask": None}
    before, after = path((9, 0.12), (8, 0.12)), path((3, 0.19), (1, 0.19), (0, 0.19))
    early = [*before, *path((5, 0.12)), reading(4, 0.19, **bookless), *after]
    late = [*before, *path((5, 0.12)), *after, reading(2, 0.12, **bookless)]
    for points in (early, late):
        mover = mover_of(with_partner(points))
        assert mover.half_move_at == NOW - timedelta(hours=3)


def test_a_missing_poll_is_a_gap_and_never_a_zero():
    points = path((8, 0.12), (7, 0.12), (1, 0.19), (0.2, None), (0.1, None))
    points += path((0.4, 0.19))
    mover = mover_of(with_partner(points))
    assert (mover.cutoff_pct, mover.now_pct) == (12, 19)


@pytest.mark.parametrize("bad", [math.nan, math.inf, "0.19", True, [0.19]])
def test_an_unreadable_stored_number_refuses_the_end_it_sits_on(bad):
    points = [*steady_move(0.12, 0.19), reading(-0.0, bad)]
    points = [p for p in points if p["captured_at"] < NOW or p["probability"] is bad]
    assert_refused(with_partner(points), Refusal.BAD_PRICE)
    # In the middle of the window it is no evidence either way.
    points = [*steady_move(0.12, 0.19), reading(4.25, bad)]
    assert mover_of(with_partner(points)).delta_pts == 7


def test_a_folded_run_of_readings_confirms_itself():
    """Storage folds equal readings into one row with a count and an end time."""
    held = {"reading_count": 9, "valid_until": NOW - timedelta(minutes=5)}
    points = [
        reading(30, 0.12, reading_count=20, valid_until=NOW - timedelta(hours=4)),
        reading(3, 0.19, **held),
    ]
    mover = mover_of(with_partner(points))
    assert mover.delta_pts == 7
    assert mover.now_reading_at == NOW - timedelta(minutes=5)


def test_an_end_time_on_a_single_reading_confirms_nothing():
    """Storage also stamps an end time on single readings, only to close the gap."""
    points = [
        reading(8, 0.12),
        reading(7, 0.12),
        reading(1, 0.19, reading_count=1, valid_until=NOW),
    ]
    assert_refused(with_partner(points), Refusal.UNCONFIRMED_NOW)


def test_two_numbers_at_one_instant_are_refused_in_any_order():
    clash = [reading(0, 0.19), reading(0, 0.40)]
    for pair in (clash, clash[::-1]):
        points = [p for p in steady_move(0.12, 0.19) if p["captured_at"] < NOW] + pair
        assert_refused(with_partner(points), Refusal.CONFLICTING_READINGS)
    points = [*steady_move(0.12, 0.19), reading(0, 0.19)]
    assert mover_of(with_partner(points)).now_pct == 19
    earlier = [p for p in steady_move(0.12, 0.19) if p["captured_at"] < NOW]
    for three in permutations((0.19, 0.19, 0.40)):
        points = [*earlier, *(reading(0, p) for p in three)]
        assert_refused(with_partner(points), Refusal.CONFLICTING_READINGS)


@pytest.mark.parametrize("stamp", [None, "2024-07-15", datetime(2024, 7, 15, 11), 5])
def test_a_reading_without_a_zoned_time_is_skipped_and_counted(stamp):
    points = [*steady_move(0.12, 0.19), reading(0, 0.60, captured_at=stamp)]
    result = with_partner(points)
    assert mover_of(result).now_pct == 19
    assert result.refusals[Refusal.UNDATED_READING.value] == 1


def test_times_in_another_zone_are_the_same_instants():
    zone = timezone(timedelta(hours=-5))
    points = [
        {**p, "captured_at": p["captured_at"].astimezone(zone)}
        for p in steady_move(0.12, 0.19)
    ]
    assert (
        with_partner(points).to_dict()
        == with_partner(steady_move(0.12, 0.19)).to_dict()
    )


# ── both ends need a real, open book ───────────────────────────────────────

BAD_BOOKS = [
    ({"yes_bid": 0}, Refusal.NO_BOOK),
    ({"yes_bid": None}, Refusal.NO_BOOK),
    ({"yes_ask": None}, Refusal.NO_BOOK),
    ({"yes_ask": 0}, Refusal.NO_BOOK),
    ({"yes_ask": 1}, Refusal.NO_BOOK),
    ({"yes_bid": "0.11"}, Refusal.NO_BOOK),
    ({"yes_bid": math.nan}, Refusal.NO_BOOK),
    ({"yes_ask": 0.115, "yes_bid": 0.118}, Refusal.PRICE_OUTSIDE_BOOK),
    ({"yes_bid": 0.30, "yes_ask": 0.32}, Refusal.PRICE_OUTSIDE_BOOK),
]


@pytest.mark.parametrize("patch, reason", BAD_BOOKS)
@pytest.mark.parametrize("end", ["cutoff", "now"])
def test_either_end_without_a_real_book_is_refused(patch, reason, end):
    points = steady_move(0.12, 0.19)
    index = -1 if end == "now" else 48  # thirty hours of half-hours, six from the end
    points[index] = {**points[index], **patch}
    assert points[48]["captured_at"] == NOW - timedelta(hours=6)
    assert_refused(with_partner(points), reason)


@pytest.mark.parametrize("end", [48, 60])
def test_a_wide_book_is_refused_and_ten_points_is_not_wide(end):
    points = steady_move(0.12, 0.19)
    p = points[end]["probability"]
    points[end].update(yes_bid=round(p - 0.05, 4), yes_ask=round(p + 0.05, 4))
    assert mover_of(with_partner(points)).delta_pts == 7
    points[end].update(yes_ask=round(p + 0.051, 4))
    assert_refused(with_partner(points), Refusal.WIDE_BOOK)


@pytest.mark.parametrize(
    "p, reason",
    [
        (0.0, Refusal.BAD_PRICE),
        (1.0, Refusal.BAD_PRICE),
        (1.2, Refusal.BAD_PRICE),
        (-0.1, Refusal.BAD_PRICE),
        (0.014, Refusal.DECIDED),
        (0.986, Refusal.DECIDED),
    ],
)
def test_decided_and_impossible_numbers_are_refused_at_both_ends(p, reason):
    book = {"yes_bid": max(0.001, p - 0.005), "yes_ask": min(0.999, p + 0.005)}
    ending = [*steady_move(0.50, 0.50)[:-4]] + [
        reading(h, p, **book) for h in (1.5, 1, 0.5, 0)
    ]
    row_book = {f"current_{k}": v for k, v in book.items()}
    row = [answer(10, 1, p=0.5, current_probability=p, **row_book)]
    assert_refused(with_partner(ending, answers=row), reason)
    starting = [reading(h, p, **book) for h in (8, 7, 6)] + path((1, 0.5), (0, 0.5))
    assert_refused(with_partner(starting, 0.5), reason)


@pytest.mark.parametrize("p, printed", [(0.02, 2), (0.98, 98)])
def test_two_and_ninety_eight_percent_are_still_open(p, printed):
    assert mover_of(with_partner(steady_move(0.50, p), p)).now_pct == printed


def test_a_zero_bid_on_the_market_row_is_refused():
    row = [answer(10, 1, p=0.19, current_yes_bid=0.0)]
    assert_refused(with_partner(steady_move(0.12, 0.19), answers=row), Refusal.NO_BOOK)


def test_decimals_read_like_floats():
    points = [
        {
            **p,
            "probability": Decimal(str(p["probability"])),
            "yes_bid": Decimal(str(p["yes_bid"])),
            "yes_ask": Decimal(str(p["yes_ask"])),
        }
        for p in steady_move(0.12, 0.19)
    ]
    assert mover_of(with_partner(points)).delta_pts == 7
    points[-1]["probability"] = Decimal("sNaN")
    assert_refused(with_partner(points), Refusal.BAD_PRICE)


def test_a_change_of_bookmaker_is_not_a_move():
    points = [
        {**p, "bookmaker": "draftkings" if p["probability"] == 0.12 else "kalshi"}
        for p in steady_move(0.12, 0.19)
    ]
    assert_refused(with_partner(points), Refusal.BASIS_CHANGED)
    for unknown in (None, "", 7):
        points = [{**p, "bookmaker": unknown} for p in steady_move(0.12, 0.19)]
        assert_refused(with_partner(points), Refusal.BASIS_CHANGED)


def test_another_bookmakers_readings_do_not_disturb_the_venues_own():
    noise = [{**p, "bookmaker": "draftkings"} for p in steady_move(0.70, 0.30)]
    points = [val for pair in zip(noise, steady_move(0.12, 0.19)) for val in pair]
    assert mover_of(with_partner(points)).delta_pts == 7


# ── the market must be open, undecided and not a game ──────────────────────


@pytest.mark.parametrize(
    "patch, reason",
    [
        ({"status": "resolved"}, Refusal.NOT_OPEN),
        ({"status": None}, Refusal.NOT_OPEN),
        ({"settled_at": NOW}, Refusal.NOT_OPEN),
        ({"resolution_date": NOW}, Refusal.EXPIRED),
        ({"resolution_date": None}, Refusal.EXPIRED),
        ({"resolution_date": datetime(2024, 12, 31)}, Refusal.EXPIRED),
        ({"expiration_time": NOW - timedelta(seconds=1)}, Refusal.EXPIRED),
        ({"meta": {VENUE_SETTLED_KEY: "2024-07-15T11:00:00"}}, Refusal.VENUE_SETTLED),
        ({"meta": {BOOK_REFUSED_KEY: "2024-07-15T11:00:00"}}, Refusal.BOOK_REFUSED),
        ({"event_id": 5}, Refusal.GAME_LINKED),
        ({"source": "odds_api"}, Refusal.UNSUPPORTED_SOURCE),
    ],
)
def test_a_market_that_is_not_plainly_open_is_refused(patch, reason):
    assert_refused(with_partner(steady_move(0.12, 0.19), **patch), reason)


def test_a_market_one_second_from_its_end_is_still_open():
    end = NOW + timedelta(seconds=1)
    result = with_partner(
        steady_move(0.12, 0.19), resolution_date=end, expiration_time=end
    )
    assert mover_of(result).delta_pts == 7


@pytest.mark.parametrize(
    "graded",
    [
        {"is_winner": True},
        {"resolution_source": "api_settlement"},
        {"resolution_source": "ungradeable_result"},
    ],
)
def test_a_graded_answer_is_refused(graded):
    row = [answer(10, 1, p=0.19, **graded)]
    assert_refused(with_partner(steady_move(0.12, 0.19), answers=row), Refusal.GRADED)


def test_false_is_the_columns_default_and_not_a_grade():
    row = [answer(10, 1, p=0.19, is_winner=False)]
    assert mover_of(with_partner(steady_move(0.12, 0.19), answers=row)).now_pct == 19


@pytest.mark.parametrize(
    "exclusive, kept", [(True, False), (None, False), (False, True)]
)
def test_a_winner_ends_the_whole_field_but_not_an_independent_board(exclusive, kept):
    answers = [
        answer(10, 1, "First", 0.19),
        answer(11, 1, "Second", 0.97, is_winner=True),
        answer(12, 1, "Third", 0.30),
    ]
    result = with_partner(
        steady_move(0.12, 0.19), answers=answers, mutually_exclusive=exclusive
    )
    if kept:
        assert mover_of(result).outcome_id == 10
    else:
        assert_refused(result, Refusal.GRADED)


@pytest.mark.parametrize("exclusive", [True, False])
def test_a_graded_no_decides_the_yes(exclusive):
    answers = [answer(10, 1, "Yes", 0.19), answer(11, 1, "No", 0.81, is_winner=True)]
    result = with_partner(
        steady_move(0.12, 0.19), answers=answers, mutually_exclusive=exclusive
    )
    assert_refused(result, Refusal.GRADED)


@pytest.mark.parametrize("name", ["No", " NO ", "no"])
def test_the_no_side_is_never_the_mover(name):
    answers = [answer(10, 1, name, 0.81), answer(11, 1, "Yes", 0.19)]
    row = market(1, TITLE, answers=answers)
    other, more = partner()
    sides = {10: steady_move(0.88, 0.81), 11: steady_move(0.12, 0.19)}
    result = run([row, other], {**sides, **more})
    assert mover_of(result).outcome_id == 11
    alone = run([market(1, TITLE, answers=answers[:1]), other], {**sides, **more})
    assert_refused(alone, Refusal.NO_SIDE)


def test_an_answer_of_another_market_is_malformed():
    for owner, refused in ((1, False), (2, True), (None, True)):
        answers = [{**answer(10, 1, "Yes", 0.19), "market_id": owner}]
        result = with_partner(steady_move(0.12, 0.19), answers=answers)
        assert bool(result.refusals.get(Refusal.MALFORMED)) == refused
        assert bool(result.ripples) != refused


# ── a field prints each answer as its share of 100 ─────────────────────────


def field(answers: list[tuple[str, float]], **over: Any) -> dict[str, Any]:
    return market(
        1,
        "Who will lead the Boston Celtics in scoring?",
        answers=[answer(10 + i, 1, n, p) for i, (n, p) in enumerate(answers)],
        market_type="field",
        **over,
    )


NAMES = ("Ada Poole", "Ben Marsh", "Cy Dunn")


def field_run(
    then: tuple[float, ...],
    now: tuple[float, ...],
    extra: dict | None = None,
    **over: Any,
) -> RippleResult:
    other, more = partner()
    readings = {10 + i: steady_move(a, b) for i, (a, b) in enumerate(zip(then, now))}
    row = field(list(zip(NAMES, now)), **over)
    return run([row, other], {**readings, **(extra or {}), **more})


def test_an_exclusive_field_prints_what_its_own_page_printed():
    # 55 in a list of 131 is a 42% share; 61 in a list of 124 is a 49% share.
    mover = mover_of(field_run((0.55, 0.40, 0.36), (0.61, 0.35, 0.28)))
    assert (mover.cutoff_pct, mover.now_pct, mover.delta_pts) == (42, 49, 7)
    assert mover.label == "Who will lead the Boston Celtics in scoring? Ada Poole"


def test_an_independent_board_prints_its_plain_readings():
    result = field_run((0.55, 0.40, 0.36), (0.61, 0.40, 0.36), mutually_exclusive=False)
    mover = mover_of(result)
    assert (mover.cutoff_pct, mover.now_pct) == (55, 61)


def test_a_bad_poll_on_another_answer_cannot_stretch_the_printed_move():
    # The leader really rose 42 to 50. One bad poll on a rival at the cutoff would
    # have shrunk the leader's share then, and the move would print as 30 to 50.
    then, now = (0.42, 0.28, 0.30), (0.50, 0.22, 0.28)
    clean = mover_of(field_run(then, now))
    assert (clean.cutoff_pct, clean.now_pct) == (42, 50)
    rival = steady_move(0.28, 0.22)
    rival[48] = reading(6, 0.70)
    assert_refused(field_run(then, now, {11: rival}), Refusal.NOT_THE_SHOWN_NUMBER)


@pytest.mark.parametrize(
    "then, now, printed",
    [
        ((0.20, 0.60, 0.40), (0.50, 0.40, 0.30), (17, 42)),
        ((0.15, 0.55, 0.40), (0.45, 0.35, 0.30), (14, 41)),
        ((0.50, 0.40, 0.30), (0.20, 0.60, 0.40), (42, 17)),
    ],
)
def test_the_answer_that_moved_most_is_shown_and_never_its_rival(then, now, printed):
    """A list above 100 shrinks a large move. It is still that answer's own move."""
    mover = mover_of(field_run(then, now))
    assert mover.label.endswith("Ada Poole")
    assert (mover.cutoff_pct, mover.now_pct) == printed


@pytest.mark.parametrize(
    "broken",
    [
        {"current_yes_bid": 0.30, "current_yes_ask": 0.55},  # a wide book now
        {"current_yes_bid": None},
        {"current_probability": 0.60},  # not the number that was stored last
    ],
)
def test_a_rival_is_not_shown_when_the_real_mover_cannot_be(broken):
    then, now = (0.20, 0.60, 0.20), (0.50, 0.40, 0.10)
    row = field(list(zip(NAMES, now)))
    row["outcomes"][0].update(broken)
    other, more = partner()
    steady = {10 + i: steady_move(a, b) for i, (a, b) in enumerate(zip(then, now))}
    result = run([row, other], {**steady, **more})
    assert_refused(result, Refusal.NOT_THE_SHOWN_NUMBER)
    # On a board of separate claims each answer has its own news.
    row["mutually_exclusive"] = False
    assert mover_of(run([row, other], {**steady, **more})).label.endswith("Ben Marsh")


def test_a_share_that_cannot_be_trusted_refuses_the_whole_race():
    """Every time another answer could be shown with its own, smaller news."""
    # One bad poll of Ben made the list 110, so Ada would print 38 to 60 and not 42 to 60.
    bad = steady_move(0.28, 0.20)
    bad[48] = reading(6, 0.38)
    result = field_run((0.42, 0.28, 0.30), (0.60, 0.20, 0.20), {11: bad})
    assert_refused(result, Refusal.NOT_THE_SHOWN_NUMBER)
    # The list went from 110 to 100, and Ben's share does not follow Ben's price.
    result = field_run((0.60, 0.40, 0.10), (0.50, 0.26, 0.24))
    assert_refused(result, Refusal.NOT_THE_SHOWN_NUMBER)
    # Ben has no number at the cutoff, so Ada's share then is not known. Cy's is so small
    # that share and price print alike.
    late = {11: path((2, 0.50), (1, 0.50), (0, 0.50))}
    result = field_run((0.50, 0.44, 0.02), (0.56, 0.50, 0.074), late)
    assert_refused(result, Refusal.NOT_THE_SHOWN_NUMBER)


def test_a_falling_answer_whose_share_falls_much_further_is_refused():
    """Ten rivals each rise by less than the floor, and together by 40 points."""
    rivals = [f"Rival {i}" for i in range(10)]
    other, more = partner()

    def outcome(rival_now: float) -> RippleResult:
        row = field([("Ada Poole", 0.40), *((name, rival_now) for name in rivals)])
        readings = {11 + i: steady_move(0.05, rival_now) for i in range(10)}
        return run([row, other], {10: steady_move(0.50, 0.40), **readings, **more})

    mover = mover_of(outcome(0.06))
    assert (mover.cutoff_pct, mover.now_pct) == (50, 40)
    assert_refused(outcome(0.09), Refusal.NOT_THE_SHOWN_NUMBER)  # 50 to 31


def test_a_shown_number_far_from_the_last_reading_refuses_the_whole_race():
    then, now = (0.30, 0.50, 0.20), (0.38, 0.42, 0.27)
    other, more = partner()
    steady = {10 + i: steady_move(a, b) for i, (a, b) in enumerate(zip(then, now))}
    for shown, reason in ((0.31, True), (0.37, False)):
        row = field(list(zip(NAMES, (shown, 0.42, 0.27))))
        result = run([row, other], {**steady, **more})
        assert result.refusals[Refusal.NOT_THE_SHOWN_NUMBER]
        assert bool(result.ripples) != reason


def test_an_answer_that_is_no_row_leaves_the_shares_of_the_field_unknown():
    row = field(list(zip(NAMES, (0.58, 0.30, 0.26))))
    row["outcomes"][2] = None
    other, more = partner()
    readings = {10: steady_move(0.50, 0.58), 11: steady_move(0.30, 0.30), **more}
    result = run([row, other], readings)
    assert result.refusals[Refusal.MALFORMED] == 1
    # The list is not complete, so the page prints the plain price.
    assert mover_of(result).now_pct == 58


def test_an_answer_that_hardly_moved_can_be_refused_without_harm():
    then, now = (0.20, 0.60, 0.20), (0.50, 0.40, 0.10)
    row = field(list(zip(NAMES, now)))
    row["outcomes"][2]["current_yes_ask"] = 0.45
    other, more = partner()
    steady = {10 + i: steady_move(a, b) for i, (a, b) in enumerate(zip(then, now))}
    assert mover_of(run([row, other], {**steady, **more})).label.endswith("Ada Poole")


def test_two_numbers_at_one_instant_on_a_rival_are_read_alike_in_any_order():
    then, now = (0.50, 0.28, 0.22), (0.57, 0.24, 0.19)
    rival = [*steady_move(0.28, 0.24), reading(6, 0.30)]
    results = [field_run(then, now, {11: r}) for r in (rival, rival[::-1])]
    assert results[0] == results[1]
    assert mover_of(results[0]).cutoff_pct == 50


def folded_row(since: float, until: float, p: float, count: int = 9) -> dict:
    """One stored row for every equal poll between two times, in hours ago."""
    seen = {"reading_count": count, "valid_until": NOW - timedelta(hours=until)}
    return reading(since, p, **seen)


def test_a_folded_row_is_as_fresh_as_its_last_poll():
    """It was first written far too long ago, and polled again until just now."""
    rows = [folded_row(40, 6.5, 0.12), folded_row(5, 0.1, 0.19)]
    mover = mover_of(with_partner(rows))
    assert mover.cutoff_reading_at == NOW - timedelta(hours=6.5)
    assert mover.now_reading_at == NOW - timedelta(hours=0.1)
    # Two rows at one time say one thing, and the longer of them counts.
    for twice in ([reading(5, 0.19), rows[1]], [rows[1], reading(5, 0.19)]):
        found = mover_of(with_partner([rows[0], *twice]))
        assert found.now_reading_at == NOW - timedelta(hours=0.1)


def test_an_end_time_before_its_own_row_is_ignored():
    rows = [*path((8, 0.12), (7, 0.12), (1.5, 0.19)), folded_row(0.5, 9, 0.19)]
    mover = mover_of(with_partner(rows))
    assert mover.now_reading_at == NOW - timedelta(hours=0.5)


def test_a_neighbour_exactly_two_points_away_is_at_the_same_level():
    """0.14 - 0.12 is a little more than 0.02 for a computer."""
    late = (3, 0.19), (1, 0.19), (0, 0.19)
    assert with_partner(path((7.5, 0.14), (6.5, 0.12), *late)).ripples
    too_far = with_partner(path((7.5, 0.145), (6.5, 0.12), *late))
    assert_refused(too_far, Refusal.UNCONFIRMED_CUTOFF)


def test_a_neighbour_on_the_other_side_confirms_no_level():
    """With a floor of one point, 11% and 13% are near and moved opposite ways."""
    policy = RipplePolicy(min_move_points=1)
    early = (30, 0.12), (8, 0.12), (7, 0.12)
    fell_first = path(*early, (1.5, 0.11), (0, 0.13))
    assert_refused(
        with_partner(fell_first, 0.13, policy=policy), Refusal.UNCONFIRMED_NOW
    )
    assert with_partner(
        path(*early, (1.5, 0.13), (0, 0.13)), 0.13, policy=policy
    ).ripples


def test_a_price_at_the_edge_of_its_book_is_inside_it():
    """A bid stored as one less the other side's offer is 0.30000000000000004."""
    book = {"yes_bid": 1 - 0.7, "yes_ask": 0.32}
    rows = [{**r, **(book if r["probability"] == 0.3 else {})} for r in EDGE]
    assert mover_of(with_partner(rows, 0.3)).now_pct == 30
    rows = [
        {**r, **({"yes_bid": 0.31} if r["probability"] == 0.3 else {})} for r in EDGE
    ]
    assert_refused(with_partner(rows, 0.3), Refusal.PRICE_OUTSIDE_BOOK)


EDGE = steady_move(0.20, 0.3)


def test_a_neighbour_confirms_a_level_for_as_long_as_it_was_seen():
    """The poll before the window stands alone. The next row was seen for an hour."""
    after = [folded_row(3, 0, 0.19)]
    before = reading(6.05, 0.12)
    held = with_partner([before, folded_row(5.9, 5, 0.12), *after])
    assert mover_of(held).cutoff_pct == 12
    single = with_partner([before, reading(5.9, 0.12), *after])
    assert_refused(single, Refusal.UNCONFIRMED_CUTOFF)


@pytest.mark.parametrize("before, after", [(0.25, 0.75), (0.75, 0.25)])
def test_a_poll_exactly_in_the_middle_is_half_way(before, after):
    points = path(
        (8, before), (7, before), (4, 0.5), (2, after), (1, after), (0, after)
    )  # fmt: skip
    found = mover_of(with_partner(points, after)).half_move_at
    assert found == NOW - timedelta(hours=4)


def test_a_rivals_folded_row_shares_the_page_until_its_last_poll():
    """The list at the cutoff was 104, so 50 in it prints as 48."""
    rival = [folded_row(60, 6.5, 0.28), *path((2, 0.20), (1, 0.20), (0, 0.20))]
    result = field_run((0.50, 0.28, 0.26), (0.60, 0.20, 0.20), {11: rival})
    mover = mover_of(result)
    assert (mover.cutoff_pct, mover.now_pct) == (48, 60)


def test_the_id_holds_every_claim_and_not_only_the_six_shown():
    rows, readings = many(9)
    ids = {run(rows, readings).ripples[0].ripple_id}
    for i in range(9):
        fewer = run([*rows[:i], *rows[i + 1 :]], readings).ripples[0]
        ids.add(fewer.ripple_id)
    assert len(ids) == 10


@pytest.mark.parametrize("opening", [False, True])
def test_a_share_that_is_nearly_decided_is_refused(opening):
    # 2% in a list of 137 is a share of 1%.
    then = (0.08, 0.40, 0.40, 0.40)
    now = (0.02, 0.45, 0.45, 0.45)
    if opening:
        then, now = now, then
    row = field([(n, p) for n, p in zip((*NAMES, "Di Ash"), now)])
    other, more = partner()
    steady = {10 + i: steady_move(a, b) for i, (a, b) in enumerate(zip(then, now))}
    result = run([row, other], {**steady, **more})
    assert result.refusals[Refusal.DECIDED.value] == 1


def test_a_rivals_old_row_is_too_old_to_share_the_page_with():
    # Without the rival's row the list at the cutoff is not known, so the plain reading
    # is printed. The row that is 40 hours old would have made it 50 in 100.
    then, now = (0.50, 0.25, 0.25), (0.60, 0.20, 0.20)
    old = [reading(46, 0.90), *path((2, 0.20), (1, 0.20), (0, 0.20))]
    assert mover_of(field_run(then, now, {11: old})).cutoff_pct == 50


# ── anchors: one verified subject ──────────────────────────────────────────


def pair(first: dict, second: dict, **kwargs: Any) -> RippleResult:
    """Two different claims that both move, whatever they are about."""
    rows = [
        market(1, "Will Alpha win the cup?", 0.19, **first),
        market(2, "Will Beta host the gala?", 0.44, **second),
    ]
    readings = {10: steady_move(0.12, 0.19), 20: steady_move(0.30, 0.44)}
    return run(rows, readings, **kwargs)


def test_one_verified_subject_anchors_and_two_contending_do_not():
    assert pair({"links": (CELTICS,)}, {"links": (CELTICS,)}).ripples
    result = pair({"links": (CELTICS, LAKERS)}, {"links": (CELTICS, LAKERS)})
    assert_refused(result, Refusal.NO_ANCHOR)


def told_by_name(result: RippleResult) -> dict[str | None, set[int]]:
    return {
        r.anchor_entity.name: {m.market_id for m in r.movers} for r in result.ripples
    }


def test_a_title_with_two_subjects_is_offered_to_each_of_them():
    """Israel is all that the two markets share, whoever else each one names."""
    strikes = (
        board(1, "Israel strikes Iran?", ("Yes", 0.12, 0.19), links=(ISRAEL, IRAN)),
        board(2, "Israel strikes Ukraine?", ("Yes", 0.3, 0.4), links=(ISRAEL, UKRAINE)),
    )
    assert told_by_name(run_boards(*strikes)) == {"Israel": {1, 2}}
    alone = board(3, "Israel election called?", ("Yes", 0.5, 0.6), links=(ISRAEL,))
    assert told_by_name(run_boards(strikes[0], alone)) == {"Israel": {1, 3}}
    assert told_by_name(run_boards(*strikes, alone)) == {"Israel": {1, 2, 3}}
    # Iran has a ripple of its own, with one of the markets in both.
    bomb = board(4, "Iran tests a bomb?", ("Yes", 0.5, 0.6), links=(IRAN,))
    both = run_boards(*strikes, bomb)
    assert told_by_name(both) == {"Israel": {1, 2}, "Iran": {1, 4}}


def test_two_subjects_that_all_the_markets_share_are_refused():
    names = {"links": (RUSSIA, UKRAINE)}
    war = (
        board(1, "Russia invades Ukraine?", ("Yes", 0.12, 0.19), **names),
        board(2, "Russia and Ukraine talks?", ("Yes", 0.3, 0.4), **names),
    )
    assert_refused(run_boards(*war), Refusal.NO_ANCHOR)
    # A third market that names one of the two says which it is.
    third = board(9, "Ukraine election called?", ("Yes", 0.5, 0.6), links=(UKRAINE,))
    assert told_by_name(run_boards(*war, third)) == {"Ukraine": {1, 2, 9}}
    # Also when it is the seventh, which is counted and not shown.
    many_talks = [
        board(i, f"Russia and Ukraine: {word}?", ("Yes", 0.3, 0.5), **names)
        for i, word in enumerate(("grain", "gas", "coal", "visas", "rails", "ports"), 3)
    ]
    assert_refused(run_boards(*many_talks), Refusal.NO_ANCHOR)
    (ripple,) = run_boards(*many_talks, third).ripples
    assert (ripple.anchor_entity.name, ripple.more_markets) == ("Ukraine", 1)


def test_a_profile_says_which_of_two_subjects_a_title_is_about():
    """The profile knows that the other one is only mentioned."""

    def about(eid: int, *links: int) -> dict[str, Any]:
        meta = {DISCOVER_LLM_METADATA_KEY: {"subject_entity_id": eid}}
        return {"links": links, "meta": meta}

    first = about(ISRAEL, ISRAEL, IRAN)
    for second, name in (
        (about(ISRAEL, ISRAEL, UKRAINE), {"Israel": {1, 2}}),
        (about(UKRAINE, ISRAEL, UKRAINE), {}),
        (about(IRAN, IRAN), {}),
    ):
        assert told_by_name(pair(first, second)) == name


def test_a_competition_in_the_title_does_not_contend_with_the_subject():
    result = pair({"links": (CELTICS, NBA)}, {"links": (NBA, CELTICS)})
    (ripple,) = result.ripples
    assert ripple.anchor_entity.kind == "entity"
    # Two markets that share only one of two competitions are about that one.
    result = pair({"links": (NBA, WORLD_CUP)}, {"links": (NBA,)})
    assert told_by_name(result) == {"NBA": {1, 2}}


def test_an_event_is_a_contest_wherever_a_competition_is():
    gala = 41
    events = {**ENTITIES, gala: entity(gala, "Vega Gala", "event_concept")}
    # It names the ripple, and it never contends with the subject.
    links = {"links": (gala,)}
    (ripple,) = pair(links, links, entities=events).ripples
    assert ripple.anchor_entity.kind == "competition"
    assert ripple.summary.startswith("Two Vega Gala markets moved in the last 6 hours.")
    both = {"links": (CELTICS, gala)}
    assert set(told_by_name(pair(both, both, entities=events))) == {"Boston Celtics"}
    # Its field proves who an answer is, and its name may be left out of a title.
    over = {"links": (gala,), "options": (SWIFT,), "mutually_exclusive": False}
    boards = [
        board(1, "Gala host", ("Taylor Swift", 0.2, 0.3), **over),
        board(2, "Gala singer", ("Taylor Swift", 0.3, 0.4), **over),
    ]
    assert set(told_by_name(run_boards(*boards, entities=events))) == {"Taylor Swift"}
    sides = ("Swift sings at the Vega gala?", 0.12, 0.19), ("Swift sings?", 0.4, 0.5)
    rows = [
        board(i, title, ("Yes", a, b), links=(SWIFT,))
        for i, (title, a, b) in enumerate(sides, 1)
    ]
    assert_refused(run_boards(*rows, entities=events), Refusal.ONE_CLAIM)
    assert run_boards(*rows).ripples


def test_a_market_is_offered_to_one_story_and_to_no_key_beside_its_competition():
    def told(first: dict, second: dict) -> bool:
        return bool(pair(first, second).ripples)

    story, other = {"story_key": "s"}, {"story_key": "s", "story_cluster_id": "c"}
    assert told({"meta": story, "links": None}, {"meta": story, "links": None})
    assert not told({"meta": other, "links": None}, {"meta": story, "links": None})
    cup = {"meta": {"competition_key": "cup"}}
    assert told({**cup, "links": None}, {**cup, "links": None})
    assert not told({**cup, "links": (NBA,)}, {**cup, "links": None})


def test_an_unknown_id_in_the_title_keeps_its_options_from_being_the_subject():
    """The title may be about that one, and only mention the league."""

    def told(*unknown: int) -> str | None:
        rows = [
            champion_field(mid, title, links=(NBA, eid))
            for mid, title, eid in zip((1, 2), ("NBA champion", "NBA MVP"), unknown)
        ]
        rise, flat = steady_move(0.12, 0.19), steady_move(0.10, 0.10)
        (ripple,) = run(rows, {10: rise, 11: flat, 20: rise, 21: flat}).ripples
        return ripple.anchor_entity.name

    assert fields().ripples[0].anchor_entity.name == "Boston Celtics"
    assert told(404, 404) == told(404, 405) == "NBA"


@pytest.mark.parametrize(
    "broken",
    [
        {},
        {CELTICS: None},
        {CELTICS: {**ENTITIES[CELTICS], "id": 99}},
        {CELTICS: {**ENTITIES[CELTICS], "ambiguous": True}},
        {CELTICS: {**ENTITIES[CELTICS], "canonical_name": "unresolved:celtics"}},
        {CELTICS: {**ENTITIES[CELTICS], "canonical_name": "  "}},
        {CELTICS: {**ENTITIES[CELTICS], "kind": None}},
    ],
)
def test_an_unverified_entity_never_anchors(broken):
    links = {"links": (CELTICS,)}
    assert_refused(pair(links, links, entities=broken), Refusal.NO_ANCHOR)


def test_two_competitions_contend_and_a_cluster_is_closer_than_a_key():
    links = {"links": (NBA, WORLD_CUP)}
    assert_refused(pair(links, links), Refusal.NO_ANCHOR)
    both = {"meta": {"story_key": "s", "story_cluster_id": "c"}, "links": None}
    (ripple,) = pair(both, both).ripples
    assert ripple.anchor_entity.id == "cluster:c"


def test_an_unknown_second_id_may_be_another_subject():
    links = {"links": (CELTICS, 404)}
    assert_refused(pair(links, links), Refusal.NO_ANCHOR)


def test_two_entities_with_one_display_name_never_merge():
    result = pair({"links": (GEORGIA_A,)}, {"links": (GEORGIA_B,)})
    assert_refused(result, Refusal.ONE_MOVER)
    result = pair({"links": (GEORGIA_A,)}, {"links": (GEORGIA_A,)})
    assert result.ripples[0].anchor_entity.id == str(GEORGIA_A)


@pytest.mark.parametrize("links", [None, "x", {"title": "1"}, {"title": [True]}, 4])
def test_malformed_links_give_no_anchor(links):
    meta = {ENTITY_LINKS_METADATA_KEY: links}
    result = pair({"links": None, "meta": meta}, {"links": None, "meta": meta})
    assert_refused(result, Refusal.NO_ANCHOR)


def test_a_profile_that_names_another_subject_blocks_the_anchor():
    def profile(eid: int) -> dict:
        return {"meta": {DISCOVER_LLM_METADATA_KEY: {"subject_entity_id": eid}}}

    assert pair(profile(CELTICS), profile(CELTICS)).ripples
    assert_refused(pair(profile(LAKERS), profile(LAKERS)), Refusal.NO_ANCHOR)


def champion_field(mid: int, title: str, **over: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "links": (NBA,),
        "options": (CELTICS, LAKERS),
        "market_type": "field",
        "mutually_exclusive": False,
        "answers": [
            answer(mid * 10, mid, "Boston Celtics", 0.19, team_id=100 + CELTICS),
            answer(mid * 10 + 1, mid, "Los Angeles Lakers", 0.10),
        ],
    }
    return market(mid, title, **{**args, **over})


def fields(**over: Any) -> RippleResult:
    rows = [
        champion_field(1, "NBA champion", **over),
        champion_field(2, "NBA East winner", **over),
    ]
    rise, flat = steady_move(0.12, 0.19), steady_move(0.10, 0.10)
    return run(rows, {10: rise, 11: flat, 20: rise, 21: flat})


def test_a_field_answer_anchors_to_the_entity_its_link_proves():
    (ripple,) = fields().ripples
    assert ripple.anchor_entity.name == "Boston Celtics"
    assert ripple.lead_mover.label == "NBA champion: Boston Celtics"


@pytest.mark.parametrize(
    "over",
    [
        {"options": (LAKERS,)},  # the moved answer is not among the linked options
        {"options": ()},
        {"links": (NBA, 404)},  # the title may be about someone we cannot name
    ],
)
def test_an_unproved_field_answer_falls_back_to_the_competition(over):
    (ripple,) = fields(**over).ripples
    assert ripple.anchor_entity.kind == "competition"


@pytest.mark.parametrize(
    "name, kind",
    [
        ("Boston Celtics", "entity"),
        ("Boston", "competition"),  # near a linked option, but not its name
        ("Golden State Warriors", "competition"),
    ],
)
def test_without_a_team_id_only_the_exact_name_proves_an_answer(name, kind):
    rows = [
        champion_field(mid, title, answers=[answer(mid * 10, mid, name, 0.19)])
        for mid, title in ((1, "NBA champion"), (2, "NBA East winner"))
    ]
    rise = steady_move(0.12, 0.19)
    (ripple,) = run(rows, {10: rise, 20: rise}).ripples
    assert ripple.anchor_entity.kind == kind


def test_a_team_id_that_contradicts_the_name_proves_nothing():
    wrong = [
        answer(oid, oid // 10, "Boston Celtics", 0.19, team_id=100 + LAKERS)
        for oid in (10, 20)
    ]
    rows = [
        champion_field(1, "NBA champion", answers=wrong[:1]),
        champion_field(2, "NBA East winner", answers=wrong[1:]),
    ]
    rise = steady_move(0.12, 0.19)
    (ripple,) = run(rows, {10: rise, 20: rise}).ripples
    assert ripple.anchor_entity.kind == "competition"


def test_two_linked_options_with_one_name_or_one_id_prove_nothing():
    def kind(answers: tuple, options: tuple[int, int], rows: dict[int, Any]) -> str:
        boards = [
            champion_field(mid, title, answers=[one], options=options)
            for mid, title, one in zip((1, 2), ("NBA champion", "NBA East"), answers)
        ]
        rise = steady_move(0.12, 0.19)
        found = run(boards, {10: rise, 20: rise}, entities={**ENTITIES, **rows})
        return found.ripples[0].anchor_entity.kind

    named = tuple(answer(oid, oid // 10, "Georgia") for oid in (10, 20))
    assert kind(named, (GEORGIA_A, GEORGIA_B), {}) == "competition"
    assert kind(named, (GEORGIA_A, LAKERS), {}) == "entity"
    # Only a team has the id of a team.
    coach = {80: entity(80, "Ada Poole", "person", source_team_id=555)}
    by_id = tuple(answer(oid, oid // 10, "Boston", team_id=555) for oid in (10, 20))
    assert kind(by_id, (80, LAKERS), coach) == "competition"


def test_the_order_of_the_linked_ids_changes_nothing():
    """Two linked names share a word, and a set of these two ids keeps their order."""
    clubs = {
        i: entity(i, f"Vega {side}", "person")
        for i, side in ((8, "North"), (16, "Pier"))
    }
    sides = ("Vega hires a cook?", 0.12, 0.19), ("Vega Pier hires a cook?", 0.40, 0.52)
    readings = {i * 10: steady_move(a, b) for i, (_, a, b) in enumerate(sides, 1)}
    found = set()
    for links in permutations(clubs):
        over = {"links": links, "meta": {"story_key": "s"}}
        rows = [market(i, t, now, **over) for i, (t, _, now) in enumerate(sides, 1)]
        found.add(bool(run(rows, readings, entities={**ENTITIES, **clubs}).ripples))
    assert len(found) == 1


def test_a_field_whose_title_names_nothing_verified_is_skipped():
    assert_refused(fields(links=()), Refusal.NO_ANCHOR)


@pytest.mark.parametrize(
    "end, between", [("?", " "), ("!", " "), (".", " "), ("", ": ")]
)
def test_an_answer_follows_the_end_of_its_title(end, between):
    boards = [
        board(1, f"Best coach{end}", ("Ada Poole", 0.20, 0.32)),
        board(2, "New arena?", ("Yes", 0.40, 0.50)),
    ]
    (ripple,) = run_boards(*boards).ripples
    assert ripple.lead_mover.label == f"Best coach{end}{between}Ada Poole"


def test_two_numbers_in_either_order_are_one_level():
    first, second = "Celtics sell 20 to 30 seats?", "Celtics sell 30 to 20 seats?"
    sides = (first, 0.52, 0.60), (second, 0.12, 0.19)
    result = claims(*sides, None, POLY)
    assert result.refusals[Refusal.TWINS_DISAGREE] == 1


def test_competition_and_story_anchors():
    (by_entity,) = pair({"links": (NBA,)}, {"links": (NBA,)}).ripples
    assert by_entity.anchor_entity.kind == "competition"
    assert by_entity.summary.startswith("Two NBA markets moved in the last 6 hours.")

    key = {"links": None, "meta": {"competition_key": "basketball_nba"}}
    (by_key,) = pair(key, key).ripples
    assert by_key.anchor_entity.id == "key:basketball_nba"
    assert by_key.summary.startswith("Two markets in one competition moved in the last")

    for name in ("story_cluster_id", "story_key"):
        story = {"links": None, "meta": {name: "story:trade_deadline"}}
        (by_story,) = pair(story, story).ripples
        assert by_story.anchor_entity.kind == "story"
        assert by_story.summary.startswith("Two markets on one story moved in the last")


@pytest.mark.parametrize("value", ["unresolved:x", "", "  ", None, True, 0, ["a"]])
def test_an_unresolved_story_or_competition_never_anchors(value):
    for name in ("story_key", "story_cluster_id", "competition_key"):
        side = {"links": None, "meta": {name: value}}
        assert_refused(pair(side, side), Refusal.NO_ANCHOR)


def test_one_set_of_markets_keeps_its_most_specific_anchor():
    meta = {"story_key": "story:a", "competition_key": "nba"}
    full = {"links": (CELTICS, NBA), "meta": meta}
    assert [r.anchor_entity.kind for r in pair(full, full).ripples] == ["entity"]
    story = {"links": (NBA,), "meta": meta}
    assert [r.anchor_entity.kind for r in pair(story, story).ripples] == ["story"]


def test_a_wider_set_keeps_its_own_anchor():
    rows = [
        market(1, "Will Alpha win the cup?", 0.19, links=(CELTICS, NBA)),
        market(2, "Will Beta host the gala?", 0.44, links=(CELTICS, NBA)),
        market(3, "Will Gamma sign a guard?", 0.60, links=(LAKERS, NBA)),
    ]
    readings = {
        10: steady_move(0.12, 0.19),
        20: steady_move(0.30, 0.44),
        30: steady_move(0.50, 0.60),
    }
    kinds = [(r.anchor_entity.kind, len(r.movers)) for r in run(rows, readings).ripples]
    assert sorted(kinds) == [("competition", 3), ("entity", 2)]


# ── Stage 0: one claim is one mover ────────────────────────────────────────


def claims(
    first: tuple[str, float, float],
    second: tuple[str, float, float],
    one: dict | None = None,
    two: dict | None = None,
    links: tuple[int, ...] = (CELTICS,),
) -> RippleResult:
    rows, readings = [], {}
    for mid, (title, before, after), over in ((1, first, one), (2, second, two)):
        row = market(mid, title, after, **{"links": links, **(over or {})})
        rows.append(row)
        readings[mid * 10] = steady_move(before, after, bookmaker=row["source"])
    return run(rows, readings)


POLY = {"source": "polymarket"}


@pytest.mark.parametrize(
    "first, second",
    [
        ("Will the Boston Celtics win the NBA title?", "Boston Celtics NBA champion"),
        (
            "Boston Celtics to win the Super Bowl?",
            "Will the Boston Celtics be champions?",
        ),
        (
            "Will the Celtics win the East?",
            "Boston Celtics: Eastern Conference champion",
        ),
        ("Will the Celtics make the playoffs?", "Celtics to reach the postseason"),
        ("Will the Celtics' coach leave?", "WILL THE CELTICS COACH LEAVE"),
        ("Will the Celtics win Super Bowl LX?", "Celtics pro football champion"),
        ("Celtics most valuable player award", "Celtics MVP award"),
        ("Will the Celtics win the mayoral election?", "Will the Celtics be mayor?"),
        ("Celtics elected governor", "Celtics gubernatorial race"),
        ("Celtics win the primary", "Celtics to be the nominee"),
        ("Will the Celtics win the title?", "Which team wins the NBA Finals: Celtics"),
        ("Celtics to clinch the playoffs", "Celtics playoff qualifiers"),
        ("Celtics MVP award", "Celtics MVP"),
    ],
)
def test_one_claim_about_a_team_is_one_mover(first, second):
    result = claims((first, 0.12, 0.19), (second, 0.52, 0.60))
    assert_refused(result, Refusal.ONE_CLAIM)


def linked(*ids: int, **over: Any) -> dict[str, Any]:
    return {"links": ids, **over}


#: Two ways to write one claim, with the subject that each of them is linked to.
ONE_CLAIM = [
    # the last game of a conference that is named by its side alone
    (
        CELTICS,
        "Will the Celtics make the 2024 NFL Playoffs?",
        "Pro Football: Team to advance to AFC Championship Game: Celtics",
    ),
    # what one market writes and the other does not
    (SWIFT, "Swift @Vega gala?", "Swift at the Vega gala?"),
    (USA, "US mortgage cut of 25bps?", "US mortgage cut of 50 bps?"),
    (FED, "Fed rate cut by the end of January?", "Fed rate cut by end of March?"),
    (FED, "Fed rate cut by Q1 2024?", "Fed rate cut by Q3 2024?"),
    (SWIFT, "Swift resigns in Q1 2024?", "Swift resigns in Q2 2024?"),
    (SWIFT, "Swift cuts a ribbon in May 2024?", "Swift cuts a ribbon in June 2024?"),
    (CELTICS, "Celtics reach the WNBA title game?", "Celtics reach the WNBA final?"),
    (CELTICS, "Celtics win the WNBA?", "Celtics win the WNBA title?"),
    (CELTICS, "Celtics win the cup?", "Celtics win the World Cup?"),
    (CELTICS, "Will the Celtics advance?", "Will the Celtics advance to the final?"),
    (CELTICS, "Celtics win the NL West division?", "Celtics win the NL West?"),
    (SWIFT, "Swift reaches a truce with Vega?", "Swift truce with Vega?"),
    (
        SWIFT,
        "Swift the Republican nominee?",
        "Swift the Republican presidential nominee?",
    ),
    # numbers
    (BITCOIN, "Bitcoin above $100k in 2024?", "Will BTC hit $100,000 in 2024?"),
    (BITCOIN, "Bitcoin above $100k?", "Will Bitcoin exceed 120 thousand dollars?"),
    (CHIPS, "NVDA worth $4 trillion?", "Will Nvidia be worth more than $5tn?"),
    (CELTICS, "Celtics win 50+ games", "Will the Celtics win at least 55 games?"),
    # dates
    (CELTICS, "New arena by December 2024?", "New arena by December 31, 2024?"),
    (CELTICS, "New arena by Dec 31, 2024?", "New arena in 2024?"),
    (CELTICS, "New arena before 2025?", "New arena by end of year?"),
    (CELTICS, "New arena by 11:59pm ET on Friday?", "New arena by Monday?"),
    (CELTICS, "New arena in the 2024-25 season?", "New arena?"),
    # names
    (CELTICS, "Will the Celtics hire a coach?", "Boston Celtics hire coach"),
    (
        DEMOCRATS,
        "Will Democrats win the Senate?",
        "Democratic Party control the Senate",
    ),
    (DEMOCRATS, "Dems flip the U.S. Senate", "Will the Democrats take the Senate?"),
    (FED, "Fed rate cut in March 2024?", "Will the FOMC lower interest rates?"),
    (USA, "Will the US strike a mine?", "Will the U.S. bomb a mine?"),
    # verbs
    (SWIFT, "Will Taylor Swift marry in 2024?", "Taylor Swift wedding in 2024?"),
    (SWIFT, "Taylor Swift releases an album", "Will Swift launch an album?"),
    (CELTICS, "Will the Celtics coach be fired?", "Celtics coach out?"),
    (CELTICS, "Will the Celtics coach resign?", "Celtics coach to step down"),
    (CHIPS, "Nvidia to acquire a lab", "Nvidia lab acquisition"),
    (UKRAINE, "Ukraine ceasefire in 2024?", "Ukraine truce agreement before 2025?"),
    # one race
    (SWIFT, "Will Taylor Swift be elected president?", "Swift to win the presidency"),
    (CELTICS, "Will the Celtics win the NBA Finals?", "Celtics: 2024 NBA champion"),
    (CELTICS, "Will the Celtics reach the NBA Finals?", "Celtics win the East?"),
    (CELTICS, "Will the Celtics win Super Bowl LIX?", "Celtics win the Super Bowl 59?"),
    (ITALY, "Will Italy reach the World Cup final?", "Italy to make World Cup semis"),
    (ITALY, "Will Italy reach the World Cup final?", "Italy to qualify for World Cup"),
    (ITALY, "Will Italy reach the Cup final?", "Italy to make the Cup semis"),
    (ITALY, "Will Italy reach the final?", "Italy to make the Cup semis"),
    (CELTICS, "Celtics make the playoffs", "Celtics reach the conference finals"),
    # figures that are no year and no day
    (CHIPS, "Will Nvidia hit $2,000?", "Will Nvidia close above $900?"),
    (CHIPS, "Will Nvidia hit 95?", "Will Nvidia close above 90?"),
    # one title inside the other, and only light words more
    (CELTICS, "Celtics trade a guard?", "Will the Celtics agree to trade a guard?"),
    (CELTICS, "Celtics arena deal?", "Will the Celtics officially sign an arena deal?"),
    (UKRAINE, "Ukraine peace agreement?", "Will Ukraine formally sign a peace deal?"),
    (CHIPS, "Nvidia splits its stock?", "Nvidia announces that it splits its stock?"),
    # two meetings or two months, when the month is only a deadline
    (FED, "Fed rate cut by March?", "Will the Fed cut rates before June?"),
    (FED, "Fed rate cut by March?", "Fed rate cut by the June meeting?"),
    (CELTICS, "New arena in March?", "New arena in June?"),
    (FED, "Fed rate cut in March 2024?", "Fed rate hike in March 2024?"),
    (FED, "Fed rate cut in March?", "Fed rate cut in 2024?"),
    (CHIPS, "Nvidia earnings above $2 in Q1?", "Nvidia earnings above $3 in Q1?"),
    # a short name that only the link explains
    (PARIS, "Will PSG win the Champions League?", "Paris Saint-Germain win the UCL?"),
    (CITY, "Man City Premier League winner", "Will Manchester City win the EPL?"),
    (CAVALIERS, "Cavs win the East?", "Will Cleveland win the Eastern Conference?"),
    (SIXERS, "Sixers win the NBA title?", "Will the 76ers be NBA champions?"),
    # one award or game, named in two ways
    (
        SWIFT,
        "Taylor Swift wins the CFB title",
        "Will Swift win the College Football title?",
    ),
    (
        SWIFT,
        "Swift wins NCAA Football title",
        "Will Swift win the College Football title?",
    ),
    (SWIFT, "Taylor Swift wins the F1 title?", "Will Swift win the Formula 1 title?"),
    (SWIFT, "Swift wins the song trophy", "Will Taylor Swift win the song award?"),
    # a verb and its noun, and the past
    (UKRAINE, "Will Ukraine hold a vote?", "Ukraine vote held?"),
    (IRAN, "Will Iran invade a neighbour?", "Iran's invasion of a neighbour?"),
    (SWIFT, "Will Swift be convicted?", "Taylor Swift conviction?"),
    (SWIFT, "Will Swift sue a label?", "Label sued by Taylor Swift?"),
    (CHIPS, "Will Nvidia buy a lab?", "Lab bought by Nvidia?"),
    (CHIPS, "Will Nvidia sell a lab?", "Nvidia lab sale?"),
    (SWIFT, "Will Taylor Swift die?", "Taylor Swift dead?"),
    (USA, "Will the US recognize a state?", "US recognition of a state?"),
    (USA, "Will the US approve a drug?", "US approval of a drug?"),
    # one leader who goes
    (SWIFT, "Swift out as President?", "Will Taylor Swift leave office?"),
    (SWIFT, "Swift out as President by June?", "Will Taylor Swift resign?"),
    (SWIFT, "Swift removed as head of the bureau by June?", "Swift out by March?"),
    (SWIFT, "Swift out as FBI director in 2024?", "Will Swift leave the Cabinet?"),
    # winning the conference and getting to the last series
    (CELTICS, "Will the Celtics win the AFC?", "Celtics reach the Super Bowl?"),
    (CELTICS, "Celtics NFC champion", "Will the Celtics make the Super Bowl?"),
    (
        CELTICS,
        "Celtics win the NL pennant?",
        "Will the Celtics play in the World Series?",
    ),
    (
        CELTICS,
        "Will the Celtics win the American League?",
        "Will the Celtics advance to the World Series in the 2024 MLB Playoffs?",
    ),
    # a level board and the board that says up or down
    (BITCOIN, "Bitcoin above $100k on Jun 3, 2024?", "Bitcoin up or down Jun 3, 2024?"),
    (BITCOIN, "Bitcoin all-time high by June?", "Bitcoin above $100k by June?"),
    # titles that name only the subject
    (CELTICS, "Above 10 days", "Above 12 days"),
    # text in brackets is a label of the venue, also when it names another prize
    (DEMOCRATS, "Dems' House margin?", "Dems' House margin? (Higher strikes)"),
    (DEMOCRATS, "Dems' House margin (Directional)", "Dems' House margin [Generic]"),
    (SWIFT, "Swift wins Best Series (Drama)?", "Swift wins Best Series (Comedy)?"),
    (
        USA,
        "Will gold (GC) hit $2,400 by May?",
        "Will gold (XAUUSD) hit $2,500 by June?",
    ),
    # a ticker after its name, and the length of a bond
    (USA, "Gold GC above $2,400?", "Gold XAUUSD above $2,500?"),
    (USA, "Crude oil (CL) above $80?", "WTI crude oil above $90?"),
    (USA, "US 10Y yield above 4%?", "US 10-year yield above 5%?"),
    (USA, "US 10 year yield above 4%?", "US 10-yr yield above 5%?"),
    # one meeting of a bank: the step, the rate after it, and the rate in that month
    (
        FED,
        "Fed hike in March 2024?",
        "Fed funds rate after March 2024 meeting above 5%?",
    ),
    (FED, "Fed decision in March 2024: hold?", "Fed rate on March 31, 2024 above 5%?"),
    (FED, "Fed decision in Dec 2024: cut?", "Fed funds rate at end of 2024 above 5%?"),
    (
        FED,
        "Fed decision in Dec 2024: cut?",
        "Fed funds rate at end of Q4 2024 above 5%?",
    ),
    (
        FED,
        "Fed decision in March?",
        "Fed funds rate after March 2024 meeting above 5%?",
    ),
    (FED, "ECB hike in March 2024?", "ECB rate after the March 2024 meeting above 3%?"),
    (FED, "BOJ hike in March 2024?", "BOJ rate after the March 2024 meeting above 3%?"),
    (FED, "BoE hike in March 2024?", "BoE rate after the March 2024 meeting above 3%?"),
    (FED, "RBA hike in March 2024?", "RBA rate after the March 2024 meeting above 3%?"),
    (FED, "Another Fed rate hike in 2024?", "Fed rate hike by March 2024?"),
    # two counts of one thing
    (FED, "How many Fed rate cuts in 2024: 2?", "Number of Fed rate cuts in 2024: 3?"),
    (DEMOCRATS, "How many seats will Democrats hold: 51?", "Democrats seat count: 52?"),
    (CHIPS, "How many labs will Nvidia open: 2?", "Nvidia labs open above 4?"),
    # steps of one knockout, also when it is won
    (CELTICS, "Will the Celtics win the title?", "Will the Celtics make the playoffs?"),
    (CELTICS, "Celtics win the NBA title?", "Will the Celtics reach the NBA Finals?"),
    (CELTICS, "Will the Celtics win the NBA Cup?", "Celtics reach the NBA Cup final?"),
    (CELTICS, "Celtics win the East?", "Celtics make the NBA playoffs?"),
    (ITALY, "Will Italy win the World Cup?", "Will Italy reach the World Cup final?"),
    (
        CELTICS,
        "Will the Celtics make the 2024 NFL Playoffs?",
        "Will the Celtics advance to the Divisional Round in the 2024 NFL Playoffs?",
    ),
    (
        CELTICS,
        "Will the Celtics make the 2023-24 NHL Playoffs?",
        "Celtics advance to the Second Round of the 2024 Stanley Cup Playoffs?",
    ),
    (
        CELTICS,
        "College Football Playoff Semifinals Qualifiers: Celtics",
        "College Football National Championship Qualifiers: Celtics",
    ),
    (
        CELTICS,
        "Celtics make the 2024 College Football Playoff National Championship Game?",
        "NCAA Football: Team to Make National Championship: Celtics",
    ),
    (
        CELTICS,
        "MLB Playoffs: Team to advance to 2024 World Series: Celtics",
        "MLB: 2024 National League Champion: Celtics",
    ),
    (CELTICS, "Celtics make the Final Four?", "Celtics make the Elite Eight?"),
    # one season's wins
    (
        CELTICS,
        "Celtics win 50+ games in the NBA season?",
        "Celtics win over 54.5 games?",
    ),
    (CELTICS, "Celtics win total above 50.5?", "Celtics win 55 or more games?"),
    (CELTICS, "NBA title: Celtics", "Which team in 2024 wins the NBA title: Celtics"),
    (CELTICS, "Celtics make the NBA playoffs?", "Celtics win the title?"),
    (CELTICS, "Will the Celtics use GM's plant?", "Will the Celtics use the GM plant?"),
    (SWIFT, "Will Swift lead Vega de facto?", "Will Swift officially lead Vega?"),
    (SWIFT, "Will President Swift resign?", "Will Swift resign?"),
    (SWIFT, "President Taylor Swift resigns?", "Taylor Swift resigns?"),
    # the end of a term is a date that no title says
    *(
        (SWIFT, "Swift impeached by June 2024?", f"Swift impeached {end}?")
        for end in (
            "before her term ends",
            "during Swift's term",
            "in her first term",
            "by the end of her second term",
            "before the end of her term",
            "while in office",
            "before she leaves office",
        )
    ),
    (SWIFT, "Swift impeached in 2024?", "Will Swift be impeached during her term?"),
    # how much of one thing
    *(
        (RUSSIA, "Will Russia capture Vega by June?", f"Will Russia {part} by March?")
        for part in (
            "capture all of Vega",
            "capture any part of Vega",
            "capture part of Vega",
            "capture at least part of Vega",
            "fully capture Vega",
            "partially capture Vega",
            "officially capture Vega",
        )
    ),
    (RUSSIA, "Mandatory Russia blackout?", "Russia blackout?"),
    # words that are all filler when they stand alone
    (FILM, "Lighthouse wins Game of the Year?", "Lighthouse game-of-the-year award?"),
    (USA, "US CPI YoY above 3%?", "US CPI year-over-year above 4%?"),
    (USA, "US CPI MoM above 0.3%?", "US CPI month over month above 0.4%?"),
    (CHIPS, "Nvidia's labs open above 4?", "Nvidia labs open above 6?"),
    (CHIPS, "Will ASML's rival Nvidia open a lab?", "ASML rival Nvidia opens a lab?"),
    (USA, "US stocks: S&P 500 Index above 5,000?", "US stocks: S&P above 6,000?"),
    (CELTICS, "Women's Pro Basketball champion: Celtics", "WNBA champion: Celtics"),
    (CELTICS, "Celtics wins above 50.5?", "Celtics regular season wins above 55?"),
    (SWIFT, "Swift wins the 2024 US Open?", "Swift reaches the semis of the US Open?"),
    (SWIFT, "Swift holder of the cup in May?", "Swift holds the cup in May?"),
    (
        SWIFT,
        "Swift leaves the cabinet?",
        "Swift leaves her role in the administration?",
    ),
    # the shares of two rivals in one vote
    (
        NEVADA,
        "Nevada Senate election: Ada Poole vote percent above 42%",
        "Nevada Senate election: Ben Marsh vote percent above 50%",
    ),
    (
        NEVADA,
        "Nevada Assembly election: The Reds number of seats above 20",
        "Nevada Assembly election: The Blues number of seats above 22",
    ),
]


@pytest.mark.parametrize("subject, first, second", ONE_CLAIM)
@pytest.mark.parametrize("venue", ["kalshi", "polymarket"])
def test_one_claim_in_two_spellings_is_one_mover(subject, first, second, venue):
    sides = (first, 0.12, 0.19), (second, 0.52, 0.60)
    source = {"source": venue}
    result = claims(*sides, source, source, links=(subject,))
    assert_refused(result, Refusal.ONE_CLAIM)


#: The subject, a claim about it, and other ways to write that claim.
SPELLINGS = [
    # until when
    (FED, "Fed rate cut by June?", "Fed rate cut until March?"),
    (FED, "Fed rate cut by June?", "Fed rate cut through March?"),
    (FED, "Fed rate cut by June?", "Fed rate cut prior to March?"),
    (SWIFT, "Swift resigns?", "Swift resigns during President Taylor Swift's term?"),
    (SWIFT, "Swift resigns?", "Swift resigns during her presidency?"),
    (SWIFT, "Swift resigns?", "Swift resigns before her term ends?"),
    (SWIFT, "Swift resigns?", "Swift resigns before her term expires?"),
    # who leaves a post
    (SWIFT, "Swift resigns?", "Swift out as Vega Labs CEO by March?"),
    (SWIFT, "Swift resigns?", "Swift out as Vega Labs CEO before March?"),
    (SWIFT, "Swift resigns?", "Swift out as Vega Labs CEO in 2024?"),
    (SWIFT, "Swift resigns?", "Swift out as Vega Labs CEO on Friday?"),
    (SWIFT, "Swift resigns in a storm?", "Swift out as CEO after a storm?"),
    (SWIFT, "Swift resigns in a storm?", "Swift out as CEO during a storm?"),
    (SWIFT, "Swift resigns?", "Swift out as Vega Labs CEO this year?"),
    (SWIFT, "Swift resigns?", "Swift out as Vega Labs CEO"),
    (SWIFT, "Swift leaves office?", "Swift out of office?"),
    (SWIFT, "Swift leaves office?", "Swift removed from office?"),
    (SWIFT, "Swift leaves office?", "Swift exits the White House?"),
    (SWIFT, "Swift leaves office?", "Swift leaves the administration?"),
    # the one that is the most of all
    (CHIPS, "Nvidia the largest company?", "Will Nvidia be the biggest company?"),
    (CHIPS, "Nvidia the richest company?", "Will Nvidia become the richest company?"),
    (CHIPS, "Nvidia the highest riser?", "Will Nvidia be the highest riser?"),
    (SWIFT, "Swift wins number 1?", "Will Swift be number 1?"),
    # seats and votes
    (DEMOCRATS, "Democrats win the House?", "Democrats keep the House?"),
    (DEMOCRATS, "Democrats win Congress?", "Democrats control Congress?"),
    (DEMOCRATS, "Democrats win the House?", "Democrats win the United States House?"),
    (DEMOCRATS, "Democrats win Congress?", "Democrats win the US Congress?"),
    (DEMOCRATS, "Democrats win the election?", "Democrats win the US election?"),
    (SWIFT, "Swift wins the presidency?", "Swift wins the US presidency?"),
    (ITALY, "Italy: Ada seat share above 40%", "Italy: Ada # of seats above 90"),
    (ITALY, "Italy: Ada vote percent above 40%", "Italy: Ada vote share above 50%"),
    (SWIFT, "Gala nominates Swift as host?", "Gala nominates Swift for host?"),
    (SWIFT, "Gala nominates Swift as host?", "Gala nominates Swift to be host?"),
    # games won
    (CELTICS, "Celtics regular season wins: 50", "Celtics win total above 55?"),
    (CELTICS, "Celtics regular season wins: 50", "Celtics: 55+ total wins"),
    (CELTICS, "Celtics regular season wins: 50", "How many wins for the Celtics: 55?"),
    (CELTICS, "Celtics regular season wins: 50", "Celtics to win 55+ games"),
    (CELTICS, "Celtics regular season wins: 50", "Celtics 55 or more wins"),
    (
        CELTICS,
        "Celtics regular season wins: 50",
        "How many games will the Celtics win: 55?",
    ),
    (CELTICS, "Celtics have the best record?", "Celtics have the most wins?"),
    (CELTICS, "How many Celtics trades: 3?", "# of Celtics trades: 4?"),
    # a prize of plain words, and a figure
    (SWIFT, "Swift song-of-the-year?", "Swift wins song of the year?"),
    (SWIFT, "Swift song-of-the-month?", "Swift wins song of the month?"),
    (SWIFT, "Swift song-of-the-season?", "Swift wins song of the season?"),
    (SWIFT, "Swift resigns?", "Swift resigns by the rest of the year?"),
    (SWIFT, "Swift resigns?", "Swift resigns at the start of the year?"),
    (SWIFT, "Swift resigns?", "Swift resigns by the end of the month?"),
    (SWIFT, "Swift resigns?", "Swift resigns by the end of the season?"),
    (USA, "US GDP QoQ above 2%?", "US GDP quarter over quarter above 3%?"),
    (USA, "US GDP QoQ above 2%?", "US GDP quarter-on-quarter above 3%?"),
    (USA, "US GDP QoQ above 2%?", "US GDP Q/Q above 3%?"),
    (USA, "US CPI YoY above 2%?", "US CPI annual above 3%?"),
    (USA, "US CPI MoM above 2%?", "US CPI monthly above 3%?"),
    # names with a number or a ticker
    (USA, "US 10y yield above 4%?", "US 10 yr yield above 5%?"),
    (USA, "US 10y yield above 4%?", "US 10-year yield above 5%?"),
    (USA, "US silver above $30?", "US silver SI above $35?"),
    (USA, "US oil above $60?", "US oil CL above $70?"),
    (USA, "US oil above $60?", "US oil WTI above $70?"),
    (USA, "US gas above $3?", "US gas NG above $4?"),
    (USA, "S&P 500 above 6,000?", "S&P 500 SPY above 6,500?"),
    (USA, "S&P 500 above 6,000?", "S&P 500 SPX above 6,500?"),
    (USA, "Nasdaq 100 above 20,000?", "Nasdaq 100 NDX above 25,000?"),
    (USA, "Nasdaq 100 above 20,000?", "Nasdaq 100 QQQ above 25,000?"),
    (CELTICS, "Celtics win the Super Bowl?", "Celtics win Super Bowl 59?"),
    (USA, "US GDP above 2 pct?", "US GDP above 3pct?"),
    # rounds
    (CELTICS, "Celtics win the 1st round?", "Celtics win the first round?"),
    (CELTICS, "Celtics win the 2nd round?", "Celtics win the second round?"),
    (CELTICS, "Celtics win the 3rd round?", "Celtics win the third round?"),
    (CELTICS, "Celtics win the 4th round?", "Celtics win the wild card round?"),
    (CELTICS, "Celtics make the playoffs?", "Celtics reach the Final Four?"),
    (CELTICS, "Celtics make the playoffs?", "Celtics reach the Sweet Sixteen?"),
    (CELTICS, "Celtics make the playoffs?", "Celtics reach the Sweet 16?"),
    (CELTICS, "Celtics win the college title?", "Celtics college national champion?"),
    # getting there
    (CELTICS, "Celtics reach the playoffs?", "Celtics make the playoffs?"),
    (CELTICS, "Celtics reach the playoffs?", "Celtics clinch a playoff spot?"),
    (
        CELTICS,
        "Celtics reach the playoffs?",
        "Celtics clinch a spot in the postseason?",
    ),
    (
        CELTICS,
        "Celtics reach the playoffs?",
        "Celtics clinch a berth in the postseason?",
    ),
    (CELTICS, "Celtics reach the final?", "Celtics advance to the final?"),
    (CELTICS, "Celtics reach the final?", "Celtics qualify for the final?"),
    # who leaves, and who says so
    (SWIFT, "Swift resigns?", "Swift announces departure as Vega Labs CEO?"),
    (SWIFT, "Swift resigns?", "Swift departures as Vega Labs CEO?"),
    # only the House impeaches
    (SWIFT, "Swift impeached?", "Will the House impeach Swift?"),
    (SWIFT, "Swift impeached?", "Will the US House impeach Swift?"),
    (SWIFT, "Swift impeached?", "House of Representatives votes to impeach Swift?"),
    (SWIFT, "Swift impeached?", "Will Swift be impeached by the House?"),
    # a maker before the name of its own thing
    (SWIFT, "Swift sings Gemini 4?", "Swift sings Google Gemini 5?"),
    (SWIFT, "Swift sings GPT?", "Swift sings OpenAI's GPT?"),
    (SWIFT, "Swift sings ChatGPT?", "Swift sings OpenAI ChatGPT?"),
    (SWIFT, "Swift sings Claude?", "Swift sings Anthropic's Claude?"),
    (SWIFT, "Swift sings Grok?", "Swift sings xAI Grok?"),
    (SWIFT, "Swift sings Llama?", "Swift sings Meta's Llama?"),
    (SWIFT, "Swift sings about an iPhone?", "Swift sings about an Apple iPhone?"),
    (SWIFT, "Swift sings about iPhones?", "Swift sings about Apple iPhones?"),
    # light words
    (SWIFT, "Swift insults Vega?", "Swift publicly insults Vega?"),
    (SWIFT, "Swift speaks to Vega?", "Will Swift talk to Vega?"),
    (SWIFT, "Swift meets Vega?", "Swift meets Ayatollah Vega?"),
    (SWIFT, "Swift meets Vega?", "Swift meets Crown Prince Vega?"),
]


@pytest.mark.parametrize("subject, first, second", SPELLINGS)
def test_a_claim_may_be_written_in_many_ways(subject, first, second):
    sides = (first, 0.12, 0.19), (second, 0.52, 0.60)
    assert_refused(claims(*sides, links=(subject,)), Refusal.ONE_CLAIM)
    # None of them hides another claim.
    for side in sides:
        other = ("Ferry strike averted?", 0.30, 0.40)
        assert claims(side, other, links=(subject,)).ripples


#: Words that stand in one place of a title, the title beside it, and whether the two are
#: one claim.
WORDS_IN_TITLES = [
    # when
    (
        (
            "monday tuesday wednesday thursday friday saturday sunday today tonight tomorrow"
            " spring summer autumn winter"
        ),
        "Celtics trade a guard {}?",
        "Celtics trade a guard?",
        True,
    ),
    # above and below, and the opposite
    (
        "above over more least exceed higher greater below under less fewer most",
        "Nvidia worth {} $900?",
        "Nvidia worth $950 or more?",
        True,
    ),
    (
        "not no never without cannot wont doesnt dont isnt didnt fail lose",
        "Celtics {} trade a guard?",
        "Celtics trade a guard?",
        True,
    ),
    ("go end", "Gold {} above $2,000?", "Gold above $2,400?", True),
    # how it is said
    (
        (
            "a after again against an and another any ap are as at award be become before"
            " best by do does during ever fifa first for from has have head his her holder"
            " how if in into is it its many market much new next number of on party"
            " regular s single so st t team than that the their there this through to"
            " uefa until up v vs x what when where which who will with year month week day"
            " season game pro professional basketball football baseball hockey soccer tennis"
            " league mens percent pct point basis bp bps dollar interest rate price time"
            " reach make decision meeting"
        ),
        "Celtics {} trade a guard?",
        "Celtics trade a guard?",
        True,
    ),
    (
        (
            "agree agreement announce announcement appear call complete confirm deal declare"
            " end enter entire entirely finalize formal formally fully happen hold launch"
            " mandatory occur official officially partially race release sign trophy seat"
            " election division title"
        ),
        "Celtics {} trade a guard?",
        "Celtics trade a guard?",
        True,
    ),
    (
        "end close finish settle",
        "Celtics price {} of 2024 above $2,000?",
        "How high will the Celtics get? Above $2,400",
        True,
    ),
    # winning
    (
        "win won winning victory",
        "Celtics {} the cup?",
        "Celtics winner of a cup?",
        True,
    ),
    ("be become", "Ada Poole to {} the nominee?", "Ben Marsh to {} a nominee?", True),
    (
        (
            "match opener series division conference medal gold silver bronze seat set vote"
            " state prize contract"
        ),
        "Ada Poole wins a {}?",
        "Ben Marsh wins a {}?",
        False,
    ),
    (
        "midterm election",
        "Celtics win the {}?",
        "Celtics win a seat in Ohio?",
        True,
    ),
    # a knockout
    (
        (
            "final semifinal quarterfinal semis quarter round knockout runoff stage playoff"
            " tournament"
        ),
        "Celtics reach the {}?",
        "Celtics make the playoffs?",
        True,
    ),
    ("cup tournament ucl euro", "Celtics reach the {}?", "Celtics win the {}?", True),
    # leagues
    (
        "nfl mlb nhl wnba epl laliga bundesliga seriea ligueun college",
        "Celtics win the {} title?",
        "Celtics win the NBA title?",
        False,
    ),
    (
        "nba nfl mlb nhl wnba epl laliga bundesliga seriea ligueun college",
        "Celtics win the {} title?",
        "Celtics win the title?",
        True,
    ),
    # one for each month, and one for each meeting
    (
        "cpi pce ppi gdp job jobless payroll unemployment retail earning",
        "Vega {} above 2% in May?",
        "Vega {} above 2% in June?",
        False,
    ),
    (
        "bank ecb boj boe rba",
        "Vega {} rate cut in May?",
        "Vega {} rate cut in June?",
        False,
    ),
    (
        "cut raise hold decision meeting fund rate",
        "Fed {} of note in May?",
        "Fed {} of note in June?",
        False,
    ),
]


@pytest.mark.parametrize(
    "title, other, same",
    [
        (title.format(word), other.format(word), same)
        for words, title, other, same in WORDS_IN_TITLES
        for word in words.split()
    ],
)
def test_each_word_of_a_title_has_its_weight(title, other, same):
    sides = (title, 0.12, 0.19), (other, 0.52, 0.60)
    result = claims(*sides, STORY_ONLY, STORY_ONLY)
    if same:
        assert_refused(result, Refusal.ONE_CLAIM)
    else:
        assert result.ripples, result.refusals


LEVEL_WORDS = """
hits touches closes trades settles finishes ends stays goes gets rises climbs surges
jumps falls drops dips crashes sinks range tops total crosses high low max maximum min
minimum
"""


@pytest.mark.parametrize("word", LEVEL_WORDS.split())
def test_how_a_level_is_reached_is_no_claim_of_its_own(word):
    sides = (f"Gold {word} above $2,000?", 0.12, 0.19), ("Gold above $2,400?", 0.5, 0.6)
    assert_refused(claims(*sides, STORY_ONLY, STORY_ONLY), Refusal.ONE_CLAIM)
    # The same word is a claim where no level is named.
    other = ("Gold mine opens?", 0.5, 0.6)
    assert claims(sides[0], other, STORY_ONLY, STORY_ONLY).ripples


def test_only_the_start_of_an_endless_title_is_compared():
    start = "Will the Celtics hire a coach " + "from a club " * 50
    sides = (start + "in Ohio?", 0.12, 0.19), (start + "with a beard?", 0.5, 0.6)
    assert_refused(claims(*sides, links=(CELTICS,)), Refusal.ONE_CLAIM)
    short = start[:400]
    sides = (short + "in Ohio?", 0.12, 0.19), (short + "with a beard?", 0.5, 0.6)
    assert claims(*sides, links=(CELTICS,)).ripples


@pytest.mark.parametrize("first, second", [("Paris", "Pari"), ("campus", "campu")])
def test_an_ending_in_is_or_us_is_no_plural(first, second):
    titles = (f"Celtics visit a {first}?", f"Celtics visit a {second}?")
    sides = (titles[0], 0.12, 0.19), (titles[1], 0.5, 0.6)
    assert claims(*sides, links=(CELTICS,)).ripples


#: Each line has the ways to write one thing. The first is compared with the others.
SAME_THING = """
New York, NY
Los Angeles, LA
the Mideast, the Middle East
leaving, stepping down, steps down, step down
a ceasefire, a cease-fire
a shutdown, a shut down
below $90k, lower than $90k
a record high, an all-time high
the opener, the first game, the opening game
the premier, the prime minister, the PM
the president, POTUS, the President of the United States
the House, the House of Representatives
the United States, the US, the USA, the U.S., an American
the United Kingdom, the UK, Britain
the European Union, the EU
the Republican Party, the GOP, Republicans, a Republican
the Democratic Party, the Dems, Democrats, a Democrat, the Democratic
the Federal Reserve, the Fed, the FOMC
the Supreme Court, SCOTUS
the Oklahoma City Thunder, OKC
Bitcoin, BTC
Ethereum, ETH, Ether
Solana, SOL
Dogecoin, DOGE
the S&P 500, the SPX, the SP500
Nvidia, NVDA
Tesla, TSLA
Apple, AAPL
Microsoft, MSFT
Amazon, AMZN
Russia, a Russian
Ukraine, a Ukrainian
Israel, an Israeli
Iran, an Iranian
China, a Chinese
the NBA Finals MVP, Finals MVP, Super Bowl MVP, World Series MVP, Championship MVP
the National League, the NL
NCAAF, CFB
the president, the President of the US
an all-time high, an ATH
an MVP, a most valuable player
All-NBA, AllNBA
All-Star, AllStar
All-Pro, AllPro
no change, unchanged, a hold
an IPO, goes public, go public
France, a French
Germany, a German
Brazil, a Brazilian
Argentina, an Argentine
the 76ers, the Sixers
the 49ers, the Niners
a win for the Senate, Senate control
a win for the House, House control
raises, hikes, increases
cuts, cutting, lowers, decreases, reduces, a reduction, slashes
leaves, is out, resigns, a resignation, fired, ousted, departs, a departure
leaves, exits, quits, sacked, removed, a removal, leaving, retires, a retirement
married, a wedding, a marriage, wedded, marry
strikes, attacks, bombs
releases, launches
buys, bought, acquires, an acquisition, purchases
sells, sold, a sale
a ceasefire, a truce
holds, held, maintains
a playoff, the postseason
the president, the presidency, a presidential
the mayor, a mayoral
the governor, a gubernatorial
the nominee, a nomination, a primary
elects, an election, elected
the East, the Eastern
qualifies, a qualifier, qualified
invades, an invasion
sues, sued
withdraws, a withdrawal
recognizes, a recognition
normalizes, a normalization
CPI, inflation
convicts, a conviction
impeaches, an impeachment
indicts, an indictment
relegated, a relegation
approves, an approval
confirms, a confirmation
merges, a merger
annexes, an annexation
dies, died, dead, a death
pregnant, a pregnancy
a title, a championship, a champion, a pennant
Montreal, Montréal
the West, the Western Conference
""".strip().split("\n")


@pytest.mark.parametrize(
    "first, second",
    [
        (first, second)
        for first, *others in (line.split(", ") for line in SAME_THING)
        for second in others
    ],
)
def test_a_name_or_word_written_another_way_is_the_same(first, second):
    sides = [(f"Taylor Swift and {words}?", 0.12, 0.19) for words in (first, second)]
    result = claims(sides[0], (sides[1][0], 0.52, 0.60), None, {}, links=(SWIFT,))
    assert_refused(result, Refusal.ONE_CLAIM)


@pytest.mark.parametrize(
    "first, second",
    [
        ("NBA title", "Pro basketball champion"),
        ("NFL title", "Pro football champion"),
        ("NFL title", "Super Bowl 59 winner"),
        ("NFL title", "Super Bowl LIX winner"),
        ("MLB title", "Pro baseball champion"),
        ("NHL title", "Pro hockey champion"),
        ("MLB title", "MLB World Series winner"),
        ("NHL title", "NHL Stanley Cup winner"),
        ("EPL winner", "Premier League winner"),
        ("EPL winner", "English Premier League winner"),
        ("LaLiga winner", "La Liga winner"),
        ("SerieA winner", "Serie A winner"),
        ("LigueUn winner", "Ligue 1 winner"),
        ("UCL winner", "Champions League winner"),
    ],
)
def test_rivals_for_one_prize_are_one_claim_however_it_is_written(first, second):
    story = {"meta": {"story_key": "s"}}
    sides = (f"{first}: Ada Poole", 0.12, 0.19), (f"{second}: Ben Marsh", 0.52, 0.60)
    rows, readings = [], {}
    for mid, (title, then, now) in enumerate(sides, start=1):
        title, name = title.split(": ")
        answers = [answer(mid * 10, mid, name, now)]
        rows.append(market(mid, title, now, links=None, answers=answers, **story))
        readings[mid * 10] = steady_move(then, now)
    assert_refused(run(rows, readings), Refusal.ONE_CLAIM)
    # The same two names and two prizes are two claims.
    rows[1]["name"] = "Best song of the summer"
    assert len(run(rows, readings).ripples) == 1


@pytest.mark.parametrize(
    "end", ["end of the year", "end of year", "year end", "year's end"]
)
def test_the_end_of_the_year_is_the_end_of_december(end):
    """Two venues give one deadline two numbers, so neither is believed."""
    sides = ("New arena by December?", 0.12, 0.19), (f"New arena by {end}?", 0.52, 0.60)
    result = claims(*sides, None, POLY)
    assert result.refusals[Refusal.TWINS_DISAGREE] == 1


#: Claims about one subject that share words and are not the same.
TWO_CLAIMS = [
    (CELTICS, "Pro Football: 2024 MVP Winner", "Pro Football Championship MVP?"),
    (
        CELTICS,
        "How many elections will the Celtics enter: 3?",
        "How many titles will the Celtics win: 3?",
    ),
    (
        ITALY,
        "Will Italy reach the Champions League final?",
        "Will Italy win the Premier League?",
    ),
    (SWIFT, "Swift elected president?", "Swift elected mayor?"),
    (SWIFT, "Swift wins the election with 300?", "Swift wins the song trophy?"),
    (CELTICS, "Celtics reach the NBA playoffs?", "Celtics win the WNBA title?"),
    (CELTICS, "Will the Celtics beat their win total?", "Celtics win the NBA title?"),
    (
        CELTICS,
        "Will the Celtics beat last year's total wins?",
        "Celtics win the title?",
    ),
    (CELTICS, "Celtics regular season wins up?", "Celtics win the title?"),
    (CELTICS, "Will the Celtics have the most wins?", "Celtics win the title?"),
    (CELTICS, "Celtics player of the month?", "Celtics player of the season?"),
    (CELTICS, "Celtics win team of the month?", "Celtics win the title?"),
    (CELTICS, "Celtics win team of the season?", "Celtics win the title?"),
    (CELTICS, "# of Celtics trades in May?", "Celtics trade in May?"),
    # a title that says nothing is no step to the title
    (CELTICS, "Celtics 2024 season?", "Celtics make the playoffs?"),
    (DEMOCRATS, "Democrats win TX-04?", "Democrats win TX-05?"),
    (FED, "Fed cuts rates in 2024?", "Fed raises rates in 2024?"),
    (SWIFT, "Will Jan Vega join Swift?", "Will Mar Vega join Swift?"),
    (DEMOCRATS, "Dems win the East Texas seat?", "Dems win the West Texas seat?"),
    (SWIFT, "Swift sings at the NBA final?", "Swift sings at the WNBA final?"),
    (SWIFT, "Swift in the midterms?", "Swift sells a house?"),
    (PARIS, "PSG sell the main stand?", "PSG sell the stand?"),
    (PARIS, "PSG GM out?", "PSG out?"),
    (
        ITALY,
        "Will Italy win the Champions League?",
        "Will Italy win the Premier League?",
    ),
    (
        CELTICS,
        "Will the Celtics win the NBA Cup?",
        "Will the Celtics win the NBA title?",
    ),
    (SWIFT, "Will Swift win the nomination?", "Will Swift win the presidency?"),
    (SWIFT, "Will Taylor Swift marry?", "Will Taylor Swift release an album?"),
    (FED, "Fed rate cut in March 2024?", "Will the Fed chair resign?"),
    (CHIPS, "Will Nvidia acquire a lab?", "Nvidia value above $4 trillion?"),
    (SWIFT, "Will Swift drop the tour?", "Will Swift finish the tour?"),
    (BITCOIN, "Bitcoin above $100k?", "United States to hold a Bitcoin reserve?"),
    # one title inside the other, with a name, a side, a rank or another content word more
    (
        DEMOCRATS,
        "Will Democrats control the Senate?",
        "Will Democrats win the Michigan Senate race?",
    ),
    (CELTICS, "Will the Celtics win the AFC?", "Will the Celtics win the AFC West?"),
    (SWIFT, "Will Swift win the Open?", "Will Swift win the U.S. Open?"),
    (SWIFT, "Swift elected governor?", "Swift elected lieutenant governor?"),
    (SWIFT, "Will Swift win the cup?", "Will Swift win the women's cup?"),
    (CHIPS, "Nvidia the largest company?", "Nvidia the second largest company?"),
    (CHIPS, "Nvidia has the best AI model?", "Nvidia has the best coding AI model?"),
    (FED, "Fed rate cut in 2024?", "Fed emergency rate cut in 2024?"),
    (USA, "US CPI above 3%?", "US core CPI above 3%?"),
    (SWIFT, "Swift leaves the label?", "Swift leaves?"),
    # each has a word of its own, and more than half are shared
    (CHIPS, "Nvidia lands a robot on the Moon?", "Nvidia lands a robot on Mars?"),
    (RUSSIA, "Russia tests a nuclear weapon?", "Russia uses a nuclear weapon?"),
    (SWIFT, "Swift film top grossing of 2024?", "Swift film grossing above $2B?"),
    (CELTICS, "New arena opens by end of June?", "New arena sold by end of June?"),
    # awards that share their last words
    (CELTICS, "Celtics guard wins MVP?", "Celtics guard wins Finals MVP?"),
    (CELTICS, "Celtics guard wins MVP?", "Celtics guard wins Super Bowl MVP?"),
    (CELTICS, "Celtics guard wins MVP?", "Celtics guard wins World Series MVP?"),
    (CELTICS, "Celtics win the NBA Finals?", "Celtics guard wins NBA Finals MVP?"),
    (CELTICS, "Celtics guard All-Star?", "Celtics guard All-NBA?"),
    (
        SWIFT,
        "Swift wins Offensive Player of the Year?",
        "Swift wins Comeback Player of the Year?",
    ),
    # every meeting and every month's figure is an event of its own
    (FED, "Fed rate cut in January?", "Fed rate cut in March?"),
    (FED, "Fed rate cut at the March meeting?", "Fed rate cut at the May meeting?"),
    (FED, "Fed decision in January: hold?", "Fed decision in March: hold?"),
    (USA, "US CPI above 3% in January?", "US CPI above 3% in February?"),
    (USA, "US unemployment in January?", "US unemployment in February?"),
    (CHIPS, "Nvidia sales above $40B in Q1?", "Nvidia sales above $40B in Q2?"),
    # names that only look like months
    (CHIPS, "Nvidia robot on Mars by June?", "Nvidia robot in a mine by June?"),
    (SWIFT, "Swift sings with Maye?", "Swift sings with Jules?"),
    (SWIFT, "Swift sings with Jane?", "Swift sings with April's band?"),
    # "department" is no departure, and to fire somebody is not to go
    (SWIFT, "Will Swift resign?", "Will Swift end the Department of Education?"),
    (SWIFT, "Will Swift resign?", "Will Swift fire a general?"),
    (SWIFT, "Will Swift resign?", "Will Swift fire a Cabinet member?"),
    (SWIFT, "Will Swift resign?", "Will anyone leave the Cabinet before Swift?"),
    # a month in brackets is still the month
    (USA, "US CPI above 3%? (January)", "US CPI above 3%? (February 2024)"),
    (USA, "US 10Y yield above 4%?", "US 30-year yield above 4%?"),
    # another meeting, the same month of another year, and how many
    (
        FED,
        "Fed hike in March 2024?",
        "Fed funds rate after June 2024 meeting above 5%?",
    ),
    (FED, "Fed decision in Dec 2024: cut?", "Fed funds rate at end of 2025 above 5%?"),
    (FED, "ECB hike in March 2024?", "ECB rate after the June 2024 meeting above 3%?"),
    (FED, "Fed rate cut in March 2024?", "How many Fed rate cuts in 2024: 2?"),
    (FED, "Fed rate cut in 2024?", "Number of Fed rate cuts in 2024: 2?"),
    (FED, "How many Fed cuts in 2024: 2?", "How many Fed hikes in 2024: 2?"),
    (SWIFT, "Will Swift sue a label?", "How many labels will Swift sue: 2?"),
    (SWIFT, "Will Swift sue the labels?", "Will Swift sue 3+ of the labels?"),
    (DEMOCRATS, "Spain vote: PSOE # of seats?", "Spain vote: PSOE gains seats?"),
    # two competitions, and the two prizes that stay apart as before
    (CELTICS, "Celtics win the East?", "Celtics win the NBA title?"),
    (CELTICS, "Celtics win the Atlantic Division?", "Celtics make the playoffs?"),
    (CELTICS, "Celtics win the NBA Cup?", "Celtics reach the NBA Finals?"),
    (CITY, "City win the Champions League?", "City reach the FA Cup final?"),
    # a season's wins are not the title
    (
        CELTICS,
        "Celtics win 100 or more games during the 2024 MLB Regular Season?",
        "Celtics win the 2024 World Series?",
    ),
    (CELTICS, "Celtics have more than 11.5 NFL wins?", "Celtics win the Super Bowl?"),
    (CELTICS, "NBA: Celtics win total above 50.5", "Will the Celtics win the NBA?"),
    (CELTICS, "MLB: Team to win 100+ games: Celtics", "MLB Champion 2024: Celtics"),
    (CITY, "City over 80 points in the EPL?", "City win the EPL?"),
    (
        CELTICS,
        "Team to win the most games in the NBA regular season: Celtics",
        "NBA champion: Celtics",
    ),
    (SWIFT, "Swift impeached in her term?", "Swift pardons Vega in her term?"),
    (RUSSIA, "Russia captures all of Vega?", "Russia captures all of Orel?"),
    (FILM, "Lighthouse wins Game of the Year?", "Lighthouse wins Best Narrative?"),
    (SWIFT, "Swift wins Artist of the Year?", "Swift wins Best New Artist?"),
    (SWIFT, "Swift wins Best New Artist?", "Swift wins Best Artist?"),
    (SWIFT, "Taylor Swift's next team?", "Will Taylor Swift win?"),
    (SWIFT, "Google buys Swift's label?", "Swift sings about a label?"),
    (SWIFT, "Swift impeached by the House?", "Swift convicted by the Senate?"),
    (SWIFT, "Google sues Swift?", "Will Swift be sued?"),
    # a third term is the news itself and not a date
    (SWIFT, "Will Swift tour in a third term?", "Will Swift tour?"),
    (SWIFT, "Anthropic sues Swift?", "Will Swift be sued?"),
    (SWIFT, "What gas price will Swift pay?", "What oil price will Swift pay?"),
    (SWIFT, "What tax rate will Swift pay?", "What loan rate will Swift pay?"),
    (SWIFT, "What will Swift's gala have?", "What will Swift's dinner have?"),
    # "Data" has letters of "Democratic Party" in their order, and "Dems" is that party.
    (DEMOCRATS, "Dems pass the data bill?", "Dems pass the bill?"),
    (USA, "US CPI year-over-year above 3%?", "US CPI month-over-month above 0.3%?"),
    (
        NEVADA,
        "Nevada Senate election: Ada Poole vote percent above 42%",
        "Nevada governor election: Ben Marsh vote percent above 50%",
    ),
]


WITH_SPAIN = ENTITIES | {
    SPAIN_VOTE: entity(SPAIN_VOTE, "Spain General Election", "event_concept")
}
#: Two boards with their answers, as one venue writes them, that are one claim.
ONE_CLAIM_ON_TWO_BOARDS = [
    # the decision of a meeting, and the rate it sets
    *[
        (
            FED,
            "Fed Decision in December?",
            decision,
            "Another Fed rate hike in 2026?",
            "",
        )
        for decision in ("Quarter-point increase", "Half-point or larger increase")
    ],
    *[
        (
            FED,
            "Fed Decision in December?",
            decision,
            "What will the Fed rate be at the end of 2026?",
            "4.25%",
        )
        for decision in (
            "25 bps increase",
            "Quarter-point increase",
            "Quarter-point cut",
            "Half-point or larger cut",
            "Three-quarter-point cut",
            "No change",
        )
    ],
    # the seats of two parties in one chamber
    *[
        (
            SENATE,
            f"How many {chamber} seats will Democrats {verb} after the {vote}?",
            "Above 52",
            f"How many {chamber} seats will Republicans {verb} after the {vote}?",
            "Below 49",
        )
        for chamber, verb, vote in (
            ("House", "hold", "Midterms"),
            ("Senate", "hold", "2028 election"),
            ("House", "win", "Midterms"),
        )
    ],
    (
        SENATE,
        "How many House seats will the Democrats hold after the Midterms?",
        "Above 235",
        "How many House seats will Republicans hold after the Midterms?",
        "Above 205",
    ),
    (
        SENATE,
        "How many Senate seats will Democrats hold after the 2028 election?",
        "Above 52",
        "Democratic Senate Seat Count (2028)",
        "50",
    ),
    (
        NEVADA,
        "How many House seats will Democrats win in Nevada?",
        "3",
        "How many House seats will Republicans win in Nevada?",
        "1",
    ),
    # the shares of two parties in one vote
    (
        SPAIN_VOTE,
        "Spain General Election: PP % of vote?",
        "30-33%",
        "Spain General Election: Vox % of vote?",
        "18-21%",
    ),
    (
        SPAIN_VOTE,
        "Spain General Election: PP % of the vote?",
        "30-33%",
        "Spain General Election: Vox percent of vote?",
        "18-21%",
    ),
    # where somebody ends up in one contest
    (
        SPAIN_VOTE,
        "Spain General Election Winner",
        "PSOE",
        "Spain General Election: 2nd Place",
        "PSOE",
    ),
    (
        SPAIN_VOTE,
        "Spain General Election: 2nd Place",
        "PSOE",
        "Spain General Election: Third Place",
        "PP",
    ),
    *[
        (
            SPAIN_VOTE,
            "Spain General Election: 2nd Place",
            "PSOE",
            f"Spain General Election: {place} place",
            "PP",
        )
        for place in ("1st", "First", "Second", "3rd", "7th")
    ],
    (
        SWIFT,
        "#1 searched person on Google in 2026",
        "Taylor Swift",
        "Top 5 most searched people on Google in 2026",
        "Taylor Swift",
    ),
    # one figure, and one job
    (
        USA,
        "US GDP growth in Q4 2026?",
        "Above 1.0%",
        "US real GDP growth in Q4 2026?",
        "Above 1.5%",
    ),
    (
        IRAN,
        "Iran leader end of 2026?",
        "Ada Poole",
        "Will Ada Poole lead Iran in 2026?",
        "",
    ),
    (
        SWIFT,
        "Which agencies will Swift eliminate?",
        "Coast Guard",
        "Will Swift abolish the Coast Guard?",
        "",
    ),
]


@pytest.mark.parametrize("subject, first, one, second, two", ONE_CLAIM_ON_TWO_BOARDS)
@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
def test_one_claim_on_two_boards_is_one_mover(subject, first, one, second, two, source):
    over = {"links": (subject,), "source": source}
    boards = [
        board(1, first, (one, 0.30, 0.44), **over),
        board(2, second, (two or "Yes", 0.55, 0.40), **over),
    ]
    assert_refused(run_boards(*boards, entities=WITH_SPAIN), Refusal.ONE_CLAIM)


@pytest.mark.parametrize(
    "subject, first, one, second, two",
    [
        # the seats of two chambers, of two states, and of two votes
        (
            DEMOCRATS,
            "How many House seats will Democrats hold after the Midterms?",
            "Above 235",
            "How many Senate seats will Democrats hold after the Midterms?",
            "Above 50",
        ),
        (
            DEMOCRATS,
            "How many House seats will Democrats win in Nevada?",
            "3",
            "How many House seats will Democrats win in Arizona?",
            "4",
        ),
        (
            SWIFT,
            "Spain General Election: Swift % of vote?",
            "30-33%",
            "Italy General Election: Swift % of vote?",
            "18-21%",
        ),
        (
            SWIFT,
            "Spain General Election: 2nd Place",
            "Taylor Swift",
            "Italy General Election: 2nd Place",
            "Taylor Swift",
        ),
        (
            DEMOCRATS,
            "Democratic Senate Seat Count (2028)",
            "50",
            "Democratic House Seat Count (2028)",
            "230",
        ),
        # two meetings
        (
            FED,
            "Fed Decision in January?",
            "Quarter-point increase",
            "Fed Decision in March?",
            "Quarter-point increase",
        ),
        # two articles of one treaty are no two rungs of one number
        (
            USA,
            "US invokes NATO article 4?",
            "Yes",
            "US invokes NATO article 5?",
            "Yes",
        ),
        (USA, "US nominal GDP in 2026?", "Above 3", "US real GDP in 2026?", "Above 3"),
    ],
)
def test_two_claims_on_two_boards_are_two_movers(subject, first, one, second, two):
    boards = [
        board(1, first, (one, 0.30, 0.44), links=(subject,)),
        board(2, second, (two, 0.55, 0.40), links=(subject,)),
    ]
    assert len(run_boards(*boards, entities=WITH_SPAIN).ripples) == 1


@pytest.mark.parametrize("subject, first, second", TWO_CLAIMS)
@pytest.mark.parametrize("venue", ["kalshi", "polymarket"])
def test_two_claims_about_one_subject_are_two_movers(subject, first, second, venue):
    sides = (first, 0.12, 0.19), (second, 0.40, 0.50)
    source = {"source": venue}
    result = claims(*sides, source, source, links=(subject,))
    assert len(result.ripples) == 1, result.refusals


@pytest.mark.parametrize(
    "first, second, one, two, anchor",
    [
        (
            "Will Israel strike Iran?",
            "Will the United States strike Iran?",
            (ISRAEL, IRAN),
            (USA, IRAN),
            {"story_key": "story:strike"},
        ),
        (
            "Will the Lakers fire their coach?",
            "Will the Celtics fire their coach?",
            (LAKERS,),
            (CELTICS,),
            {"competition_key": "nba"},
        ),
        (
            "Will Democrats win the Nevada Senate race?",
            "Will Democrats win the Arizona Senate race?",
            (DEMOCRATS,),
            (DEMOCRATS,),
            {},
        ),
        (
            "Will Democrats win the Nevada Senate race?",
            "Will Democrats win the Arizona Senate race?",
            (DEMOCRATS, NEVADA, SENATE),
            (DEMOCRATS, ARIZONA, SENATE),
            {},
        ),
    ],
)
def test_the_same_words_about_two_subjects_are_two_claims(
    first, second, one, two, anchor
):
    result = claims(
        (first, 0.10, 0.19),
        (second, 0.40, 0.58),
        linked(*one, meta=anchor),
        linked(*two, meta=anchor),
    )
    assert len(result.ripples[0].movers) == 2


STORY = {"meta": {"story_key": "story:a"}}


@pytest.mark.parametrize(
    "first, second, one, two",
    [
        # One title, and the subject is linked on one side only.
        (TITLE, TITLE, linked(CELTICS, NBA), linked(NBA)),
        # Two deadlines of one event.
        (
            "Ukraine ceasefire by March 31, 2024?",
            "Ukraine ceasefire agreement by December 31, 2024?",
            linked(UKRAINE),
            linked(UKRAINE, RUSSIA),
        ),
        # Two contestants of one race, one of them without a link.
        (
            "Will The Paper Lighthouse win Best Picture at the Oscars?",
            "Will Gone North win Best Picture at the Oscars?",
            linked(FILM, OSCARS),
            linked(OSCARS),
        ),
        (
            "Will Democrats win the Nevada Senate race?",
            "Will Republicans win the Nevada Senate race?",
            linked(DEMOCRATS, NEVADA),
            linked(NEVADA),
        ),
    ],
)
def test_uneven_links_never_make_two_claims_of_one(first, second, one, two):
    sides = (first, 0.10, 0.19), (second, 0.40, 0.58)
    one, two = {**one, **STORY}, {**two, **STORY}
    assert_refused(claims(*sides, one, two), Refusal.ONE_CLAIM)


def on_both_venues(*sides: tuple[str, float, float], skip: int = 0) -> RippleResult:
    """The same claims on Kalshi and on Polymarket, where one of them may be missing."""
    rows, readings = [], {}
    for i, (title, before, after) in enumerate(sides):
        for venue, source in enumerate(("kalshi", "polymarket")):
            mid = 1 + 2 * i + venue
            if mid != skip:
                rows.append(market(mid, title, after, source=source))
                readings[mid * 10] = steady_move(before, after, bookmaker=source)
    return run(rows, readings)


def test_a_second_venue_that_lists_both_claims_never_erases_the_ripple():
    sides = (
        ("Will the Boston Celtics win the NBA title?", 0.12, 0.19),
        ("Will the Boston Celtics win the East?", 0.15, 0.23),
    )
    (ripple,) = on_both_venues(*sides).ripples
    assert [m.market_id for m in ripple.movers] == [3, 1]
    assert [m.absorbed_market_ids for m in ripple.movers] == [(4,), (2,)]
    # One venue that lists both is enough, also when the other lists only one.
    assert on_both_venues(*sides, skip=2).ripples == ripple_without(ripple, 2)


def ripple_without(ripple: MarketRipple, mid: int) -> tuple[MarketRipple, ...]:
    def less(mover: Any) -> Any:
        kept = tuple(i for i in mover.absorbed_market_ids if i != mid)
        return replace(mover, absorbed_market_ids=kept)

    return (
        replace(
            ripple,
            lead_mover=less(ripple.lead_mover),
            companion_movers=tuple(map(less, ripple.companion_movers)),
        ),
    )


def board(mid: int, title: str, *sides: tuple, **over: Any) -> tuple[dict, dict]:
    """A market with several answers, each as (name, before, after)."""
    source = over.get("source", "kalshi")
    team_ids = over.pop("team_ids", {})
    answers = [
        answer(mid * 10 + i, mid, name, after, team_id=team_ids.get(name))
        for i, (name, _, after) in enumerate(sides)
    ]
    readings = {
        mid * 10 + i: steady_move(before, after, bookmaker=source)
        for i, (_, before, after) in enumerate(sides)
    }
    return market(mid, title, answers=answers, **over), readings


def run_boards(*boards: tuple[dict, dict], **kwargs: Any) -> RippleResult:
    readings = {oid: rows for _, found in boards for oid, rows in found.items()}
    return run([row for row, _ in boards], readings, **kwargs)


STORY_ONLY = {"meta": {"story_key": "s"}, "links": None}


@pytest.mark.parametrize(
    "first, second",
    [
        ("Ada Poole: NBA title", "Ben Marsh: NFL title"),
        ("World Series: Ada Poole", "Stanley Cup: Ben Marsh"),
        ("A medal: Ada Poole", "A medal: Ben Marsh"),
        ("The opener: Ada Poole", "The opener: Ben Marsh"),
        ("The Nevada seat: Ada Poole", "The Arizona seat: Ben Marsh"),
        ("2 titles: Ada Poole", "2 titles: Ben Marsh"),
    ],
)
def test_two_prizes_or_a_prize_that_many_win_are_two_claims(first, second):
    names = "Ada Poole", "Ben Marsh"
    titles = []
    for name, side in zip(names, (first, second)):
        prize = side.replace(name, "").strip(": ")
        titles.append(f"Will {name} win {prize}?")
    sides = (titles[0], 0.12, 0.19), (titles[1], 0.40, 0.52)
    assert claims(*sides, STORY_ONLY, STORY_ONLY).ripples


def test_two_rivals_for_a_title_need_the_same_league():
    """When the title does not say which, a linked competition or club does."""
    known = {
        **ENTITIES,
        30: entity(30, "Salem Owls", "team", sport_key="icehockey_nhl"),
        31: entity(31, "NHL", "competition"),
    }

    def rivals(one: int, two: int) -> RippleResult:
        title, story = "Who will win the title?", STORY["meta"]
        first = board(1, title, ("Ada Poole", 0.12, 0.19), links=(one,), meta=story)
        second = board(2, title, ("Ben Marsh", 0.40, 0.52), links=(two,), meta=story)
        return run_boards(first, second, entities=known)

    for basketball, hockey in ((CELTICS, 30), (NBA, 31)):
        assert rivals(basketball, hockey).ripples
        assert_refused(rivals(basketball, basketball), Refusal.ONE_CLAIM)


@pytest.mark.parametrize(
    "form",
    [
        "Will {name} win the Daytona 500?",
        "Will {name} win the 2024 F1 title?",
        "Will {name} win the Formula 1 championship?",
        "Will {name} win TX-04?",
        "Will {name} be the next James Bond?",
        "Will {name} become the next Fed chair?",
        "Will {name} be named the next coach?",
        "Will {name} be the nominee for governor?",
        "Will the chair nominate {name} as treasurer?",
        "Will {name} be the largest company?",
        "Will {name} be the biggest company?",
        "Will {name} become the richest person?",
        "Will {name} have the highest score?",
        "Will {name} win Super Bowl 59?",
        "Will {name} be the best AI model?",
        "{name} to win the Gold Cup?",
        "{name} wins the 2024 mayoral election?",
    ],
)
def test_two_rivals_for_one_thing_are_one_claim(form):
    sides = (form.format(name="Ada Poole"), 0.12, 0.19), (
        form.format(name="Ben Marsh"), 0.52, 0.60,
    )  # fmt: skip
    assert_refused(claims(*sides, STORY_ONLY, STORY_ONLY), Refusal.ONE_CLAIM)


def test_a_prize_is_one_wherever_its_title_names_the_league_or_the_winner():
    first = "NBA: Ada Poole wins the title?", 0.12, 0.19
    second = "Ben Marsh wins the NBA title?", 0.52, 0.60
    assert_refused(claims(first, second, STORY_ONLY, STORY_ONLY), Refusal.ONE_CLAIM)
    named = board(
        1, "NBA champion: Boston Celtics", ("Boston Celtics", 0.12, 0.19), **STORY_ONLY
    )
    bare = board(2, "NBA champion", ("Los Angeles Lakers", 0.52, 0.60), **STORY_ONLY)
    assert_refused(run_boards(named, bare), Refusal.ONE_CLAIM)


def test_the_answers_of_two_fields_are_rivals_without_a_word_for_winning():
    def fields(other: str, **over: Any) -> RippleResult:
        sides = [("Ada Poole", 0.12, 0.19), ("Cy Hale", 0.88, 0.81)]
        first = board(1, "Who will host the gala?", *sides, **STORY_ONLY)
        sides = [("Ben Marsh", 0.52, 0.60), ("Di Ash", 0.48, 0.40)]
        return run_boards(first, board(2, other, *sides, **STORY_ONLY, **over))

    assert_refused(fields("Gala host?"), Refusal.ONE_CLAIM)
    assert fields("Gala singer?").ripples
    # Where several can be right, two names are two claims.
    assert fields("Gala host?", mutually_exclusive=False).ripples


@pytest.mark.parametrize("one_winner", [True, None])
def test_the_markets_of_two_rivals_are_one_claim_when_a_third_lists_both(one_winner):
    """Many win an opener, so the words alone do not say that one of them loses."""
    sides = [("Ada Poole", 0.50, 0.50), ("Ben Marsh", 0.50, 0.50)]
    both = board(3, "The opener", *sides, **STORY_ONLY, mutually_exclusive=one_winner)
    ada = board(1, "Ada Poole wins the opener?", ("Yes", 0.50, 0.60), **STORY_ONLY)
    ben = board(2, "Ben Marsh wins the opener?", ("Yes", 0.50, 0.40), **STORY_ONLY)
    assert run_boards(ada, ben).ripples
    assert_refused(run_boards(ada, ben, both), Refusal.ONE_CLAIM)


@pytest.mark.parametrize(
    "first, second",
    [
        ("Will Ada Poole win the Daytona 500?", "Will Ben Marsh win the Indy 500?"),
        ("Will Ada Poole win TX-04?", "Will Ben Marsh win TX-05?"),
        ("Will Ada Poole win the Daytona 500?", "Will Ben Marsh win the Daytona 300?"),
        ("Will Ada Poole win an NBA match?", "Will Ben Marsh win an NBA match?"),
        ("Will Ada Poole win over 50 tickets?", "Will Ben Marsh win over 50 tickets?"),
        ("Boston Celtics song titled Roof?", "Los Angeles Lakers song titled Roof?"),
        ("Will Ada Poole be the next James Bond?", "Ben Marsh to be the next coach?"),
        ("Ada Poole nominee for governor?", "Ben Marsh to be the nominee for mayor?"),
        ("Will Ada Poole win in May?", "Will Ben Marsh be fined in May?"),
        ("Will Ada Poole win 3 titles?", "Will Ben Marsh win 3 titles?"),
        (
            "How many races will Ada Poole win in 2024: 4?",
            "How many races will Ben Marsh win in 2024: 4?",
        ),
    ],
)
def test_two_people_and_two_things_are_two_claims(first, second):
    sides = (first, 0.12, 0.19), (second, 0.40, 0.52)
    assert claims(*sides, STORY_ONLY, STORY_ONLY).ripples


@pytest.mark.parametrize("answers", [("Yes", "Yes"), ("Above 42%", "Above 52%")])
def test_shares_of_one_vote_are_one_claim_wherever_the_number_is(answers):
    titles = (
        "Montana Senate election: Ada Poole vote percent",
        "Montana Senate election: Ben Marsh vote percent",
        "Nevada Senate election: Ben Marsh vote percent",
    )
    boards = [
        board(i, title, (answer, 0.30, 0.40), **STORY_ONLY)
        for i, (title, answer) in enumerate(zip(titles, (*answers, answers[1])), 1)
    ]
    assert_refused(run_boards(*boards[:2]), Refusal.ONE_CLAIM)
    assert run_boards(boards[0], boards[2]).ripples


@pytest.mark.parametrize(
    "title, answer, same",
    [
        # a level of the same number, wherever the level is
        ("Celtics launches in 2024", "200", True),
        ("Celtics launches above 200 in 2024?", "Yes", True),
        # the thing itself
        ("Celtics launch by?", "December 31, 2024", False),
        ("Celtics launch in 2024?", "Yes", False),
        ("Celtics launch an Apollo 11 in 2024?", "Yes", False),
    ],
)
def test_a_count_is_a_level_of_its_own_number_only(title, answer, same):
    found = [
        board(1, title, (answer, 0.20, 0.30), links=(CELTICS,)),
        board(2, "How many Celtics launches in 2024?", ("160", 0.4, 0.5)),
    ]
    if same:
        assert_refused(run_boards(*found), Refusal.ONE_CLAIM)
    else:
        assert run_boards(*found).ripples


@pytest.mark.parametrize(
    "title, more",
    [
        ("MLB: Team to win 100+ games", ""),
        ("MLB: 100+ Wins", ""),
        ("MLB Win Total", " 90+"),
        ("MLB Total Wins", " 90+"),
        ("MLB Regular Season Wins", " 90+"),
        ("MLB: How many wins?", " 90+"),
    ],
)
def test_a_name_that_nobody_knows_does_not_join_the_games_won_with_the_title(
    title, more
):
    """One answer that is both claims would join all the others."""
    names = ("Boston Celtics", 0.20, 0.30), ("Vega Comets", 0.40, 0.40)
    over = {"links": (NBA,), "options": (CELTICS,)}
    wins = board(1, title, *((n + more, a, b) for n, a, b in names), **over, **LADDER)
    prize = board(2, "MLB Champion", *names, **over)
    assert run_boards(wins, prize).ripples


LADDER = {"mutually_exclusive": False, "meta": {"entailment_group_id": "7"}}


@pytest.mark.parametrize(
    "first, second",
    [
        # the two rivals of one race
        ("Ada Poole, 5+ pts", "Ben Marsh, 5+ pts"),
        # one names the person, the other the party or nobody
        ("Ada Poole, 5+ pts", "Democratic, above 5%"),
        ("Ada Poole, 5+ pts", "Above 5%"),
        ("Ada Poole, 4 to 6%", "Democrats, 4 to 6%"),
    ],
)
@pytest.mark.parametrize(
    "title, again",
    [
        ("Nevada Senate margin of victory", "Nevada Senate: margin of victory"),
        ("Nevada mayor margin of victory?", "Nevada mayor margin of victory? (Poole)"),
        ("Nevada recall: margin of victory", "Nevada recall winning margin?"),
        ("Nevada recall: margins of victory", "Nevada recall victory margin?"),
    ],
)
def test_the_margin_of_one_race_is_one_number(title, again, first, second):
    over = {"links": (NEVADA,), "mutually_exclusive": False}
    boards = [
        board(1, title, (first, 0.24, 0.36), **over),
        board(2, again, (second, 0.41, 0.30), **over),
    ]
    assert_refused(run_boards(*boards), Refusal.ONE_CLAIM)


@pytest.mark.parametrize(
    "other",
    [
        "Nevada governor margin of victory",
        "Nevada Senate primary margin of victory",
        "Nevada Senate turnout",
    ],
)
def test_the_margins_of_two_races_are_two_numbers(other):
    states = {NEVADA: "Nevada", ARIZONA: "Arizona"}
    both = [
        board(i, f"{name} Senate margin of victory", ("Above 5%", 0.24, 0.36))
        for i, name in states.items()
    ]
    for row, _ in both:
        row["market_metadata"] = {"story_key": "s"}
    assert run_boards(*both).ripples
    over = {"links": (NEVADA,), "mutually_exclusive": False}
    boards = [
        board(1, "Nevada Senate margin of victory", ("Above 5%", 0.24, 0.36), **over),
        board(2, other, ("Above 5%", 0.41, 0.30), **over),
    ]
    assert run_boards(*boards).ripples


@pytest.mark.parametrize(
    "asked, single, same",
    [
        ("Which countries will Swift visit in 2024?", "Will Swift visit Italy?", True),
        ("What countries will Swift visit in 2024?", "Will Swift visit Italy?", True),
        ("Which country will Swift visit next?", "Will Swift visit Italy?", True),
        ("Which G7 leaders will Swift visit?", "Will Swift visit Italy?", True),
        ("Which of these countries has Swift visited?", "Swift visits Italy?", True),
        ("Which G7 countries have sued Swift?", "Will Italy sue Swift?", True),
        ("Which city wins a Swift gala?", "Will Italy win a Swift gala?", True),
        ("Who will Swift visit in 2024?", "Will Swift visit Italy?", True),
        ("Which of these Swifts will be sued?", "Will Italy be sued?", True),
        ("Which of these G7 countries will Swift visit?", "Swift visits Italy?", True),
        ("Which NBA player will win MVP?", "Will Italy win the NBA MVP?", True),
        ("Which Pro Hockey team will Swift buy?", "Swift buys Italy (NHL)?", True),
        # a league or a figure tells two claims apart
        ("Which NBA player will win MVP?", "Will Italy win the WNBA MVP?", False),
        ("Which Pro Hockey team will Swift buy?", "Swift buys Italy in MLB?", False),
        ("Which College team will Swift buy?", "Swift buys Italy in the NFL?", False),
        ("Which NFL team will Swift buy?", "Swift buys Italy in MLB?", False),
        ("Which MLB team will Swift buy?", "Swift buys Italy in the NHL?", False),
        ("Which NHL team will Swift buy?", "Swift buys Italy in the NFL?", False),
        ("Which Champions League team wins?", "Italy wins La Liga?", False),
        ("Which NBA team will Swift buy?", "Will Swift buy Italy's WNBA team?", False),
        ("What price will Swift tickets hit?", "Swift tickets sold in Italy?", False),
        ("What will Swift have for Italy?", "Will Italy have a gala?", False),
    ],
)
def test_a_board_asks_for_one_kind_of_thing_and_that_is_no_part_of_the_claim(
    asked, single, same
):
    boards = [
        board(1, asked, ("Italy", 0.20, 0.32), ("Iran", 0.3, 0.3), links=(SWIFT,)),
        board(2, single, ("Yes", 0.24, 0.35), links=(SWIFT,)),
    ]
    if same:
        assert_refused(run_boards(*boards), Refusal.ONE_CLAIM)
    else:
        assert run_boards(*boards).ripples


def test_a_name_that_was_asked_for_is_not_looked_for_again():
    """ "Run" has the letters of "Republican Party" in their order."""
    asked = "Which of these Republicans will announce a presidential run?"
    boards = [
        board(1, asked, ("Ada Poole", 0.20, 0.32), links=(REPUBLICANS,)),
        board(2, "Ada Poole announces a presidential run?", ("Yes", 0.24, 0.35)),
    ]
    for row, _ in boards:
        row["market_metadata"]["story_key"] = "s"
    assert_refused(run_boards(*boards), Refusal.ONE_CLAIM)


@pytest.mark.parametrize(
    "when",
    [
        "during Swift's term",
        "during Taylor Swift’s second term",
        "before the end of Swift's presidency",
        "during the Swift administration",
        "while Swift is in office",
        "before Swift leaves office",
    ],
)
def test_a_name_that_only_says_when_is_no_subject(when):
    titles = f"Will Italy recognize Ukraine {when}?", f"Arena sold {when}?"
    result = claims(
        *((title, 0.24, 0.36) for title in titles),
        {"links": (ITALY, UKRAINE, SWIFT)},
        {"links": (SWIFT,)},
    )
    assert_refused(result, Refusal.NO_ANCHOR)
    # Nor does it stand beside the subject as a second one.
    first, second = f"Will Italy sue Vega {when}?", f"Will Italy hire Vega {when}?"
    sides = (first, 0.24, 0.36), (second, 0.40, 0.52)
    (ripple,) = claims(*sides, links=(ITALY, SWIFT)).ripples
    assert ripple.anchor_entity.name == "Italy"


@pytest.mark.parametrize(
    "first, second",
    [
        ("Will Swift resign during her term?", "Will Swift be sued in her term?"),
        ("Swift sued during Swift's term?", "Swift hires a coach in Swift's term?"),
        ("Swift leaves the administration?", "Swift joins the administration?"),
    ],
)
def test_a_name_that_also_says_who_stays_a_subject(first, second):
    sides = (first, 0.24, 0.36), (second, 0.40, 0.52)
    (ripple,) = claims(*sides, links=(SWIFT,)).ripples
    assert ripple.anchor_entity.name == "Taylor Swift"


def test_how_often_a_bank_cuts_is_no_step_of_one_cut():
    one = board(1, "Next Fed rate cut?", ("25 bps", 0.20, 0.30), links=(FED,))
    count = board(2, "How many Fed rate cuts?", ("3", 0.40, 0.50), links=(FED,))
    assert run_boards(one, count).ripples


def test_an_id_of_one_kind_is_no_id_of_another():
    first, second = ("Celtics hire a coach?", 0.12, 0.19), ("Arena sold?", 0.40, 0.50)
    twin, ladder = ({"meta": {key: "7"}} for key in STORED_IDS)
    assert claims(first, second, twin, ladder).ripples
    assert_refused(claims(first, second, twin, twin), Refusal.ONE_CLAIM)
    assert_refused(claims(first, second, ladder, ladder), Refusal.ONE_CLAIM)


STORED_IDS = "twin_equivalence_id", "entailment_group_id"


REGISTRY = {
    **{i: row for i, row in ENTITIES.items() if i != GEORGIA_B},
    60: entity(60, "Georgia Tech", "organisation"),
    61: entity(61, "Boston Marathon", "competition"),
    62: entity(62, "Gold Cup", "competition"),
    63: team(63, "Hannover 96"),
    64: entity(64, "Ada Price", "person"),
    65: team(65, "Washington Wizards"),
    66: entity(66, "Brazil", "place"),
}


@pytest.mark.parametrize(
    "first, second, links, one_claim",
    [
        # The longest name counts, so the other title may leave out what is won.
        ("Will Georgia Tech win?", "Georgia Tech win the gala?", None, True),
        # "Boston" in a marathon's name does not make a club's title name a contest.
        ("Celtics win the NBA title?", "Celtics win the title?", None, True),
        ("Brazil win the Gold Cup?", "Brazil win gold?", None, False),
        # A number or a common word is no name, also when a name ends in it.
        ("Celtics score above 96?", "Celtics score above 110?", None, True),
        ("Hannover score above 96?", "Hannover score above 110?", (63,), True),
        ("Gala ticket price above 96?", "Gala ticket above 110?", None, True),
        ("Will the Wiz win?", "Washington Wizards win the title?", (65,), True),
    ],
)
def test_a_word_is_a_name_only_when_it_can_be_nothing_else(
    first, second, links, one_claim
):
    where = {**STORY_ONLY, "links": links}
    sides = (first, 0.12, 0.19), (second, 0.40, 0.52)
    boards = [
        board(i, title, ("Yes", *levels), **where)
        for i, (title, *levels) in enumerate(sides, start=1)
    ]
    result = run_boards(*boards, entities=REGISTRY)
    assert bool(result.ripples) != one_claim, result.refusals


def test_a_number_that_is_also_in_the_name_of_the_club_is_still_a_level():
    about = {"links": (63,)}
    found = [
        board(1, "Hannover score above 96?", ("Yes", 0.40, 0.50), **about),
        board(2, "Hannover score below 96?", ("Yes", 0.60, 0.50), **about, **POLY),
        board(3, "Hannover hire a coach?", ("Yes", 0.12, 0.19), **about),
    ]
    assert run_boards(*found, entities=REGISTRY).ripples


def test_a_word_that_ends_two_names_stays_a_word_in_any_order_of_the_registry():
    def together(first: str, second: str) -> set[bool]:
        sides = (first, 0.12, 0.19), (second, 0.40, 0.52)
        boards = [
            board(i, title, ("Yes", *levels), **STORY_ONLY)
            for i, (title, *levels) in enumerate(sides, start=1)
        ]
        clubs = [team(70, "New York Rangers"), team(71, "Texas Rangers")]
        return {
            bool(run_boards(*boards, entities={r["id"]: r for r in order}).ripples)
            for order in permutations(clubs)
        }

    for name in ("New York Rangers", "Texas Rangers"):
        assert together("Rangers hire a coach", f"{name} hire a coach") == {True}
    assert together("Rangers hire a coach", "Rangers hire coach") == {False}


def test_a_claim_asks_only_what_all_its_titles_leave_out():
    """One title of the claim says which league, so another league is another claim."""
    stored = {"meta": {"twin_equivalence_id": "t", "story_key": "s"}, "links": None}
    vague = board(1, "Celtics win the title?", ("Yes", 0.12, 0.19), **stored)
    exact = board(2, "Celtics win the NFL title?", ("Yes", 0.12, 0.20), **stored)
    other = board(3, "Celtics win the WNBA title?", ("Yes", 0.40, 0.52), **STORY_ONLY)
    assert run_boards(vague, exact, other).ripples
    assert_refused(run_boards(vague, other), Refusal.ONE_CLAIM)


def test_a_short_name_is_the_subject_only_when_it_is_the_only_one():
    """Two titles that differ in one word only, and the link may explain that word."""

    def together(short: str, *links: int) -> RippleResult:
        sides = (f"{short} arena news", 0.12, 0.19), ("The arena news", 0.40, 0.52)
        link = {"links": links, **STORY}
        return claims(*sides, link, link)

    full = claims(
        ("PSG arena news", 0.12, 0.19), ("Paris Saint-Germain arena news", 0.40, 0.52),
        linked(PARIS), linked(PARIS),
    )  # fmt: skip
    assert_refused(full, Refusal.ONE_CLAIM)
    both = {"links": (PARIS, CITY), **STORY}
    for short, name in (("PSG", "Paris Saint-Germain"), ("MCY", "Manchester City")):
        news = f"{short} arena news", 0.12, 0.19
        assert claims(news, (f"{name} arena news", 0.4, 0.52), both, both).ripples
    for short, links in (
        ("PSG", (PARIS, CITY)),  # two subjects, so nothing says which it is
        ("PSG", ()),
        ("PSG", (CITY,)),  # not the letters of its name
        ("SPG", (PARIS,)),  # nor in this order
        ("PG", (PARIS,)),  # two letters are in too many names
        ("Roof", (PARIS,)),
    ):
        assert together(short, *links).ripples, (short, links)

    def about(title: str, other: str) -> RippleResult:
        sides = (title, 0.12, 0.19), (other, 0.40, 0.52)
        return claims(*sides, linked(CITY), linked(CITY))

    # The word before a known last word is a part of the name, or of another name.
    city = "Manchester City sells its arena"
    assert_refused(about("Man City sells its arena", city), Refusal.ONE_CLAIM)
    assert about("Hull City sells its arena", city).ripples
    # A title that has the name keeps its other words.
    assert about("Manchester City mcy arena", "Manchester City arena").ripples


def test_rivals_without_a_verb_are_rivals_too():
    sides = ("Boston Celtics NBA champion", 0.12, 0.19), (
        "Lakers NBA champion",
        0.4,
        0.5,
    )
    assert_refused(claims(*sides, STORY_ONLY, STORY_ONLY), Refusal.ONE_CLAIM)


def test_a_known_name_is_found_without_a_link_and_only_when_it_is_certain():
    rangers = {
        40: entity(40, "New York Rangers", "team", sport_key="icehockey_nhl"),
        41: entity(41, "Texas Rangers", "team", sport_key="baseball_mlb"),
        42: entity(42, "New York", "place"),
        43: entity(43, "Ada May", "person"),
        44: entity(44, "Winner", "work"),
        45: entity(45, "Georgia Tech", "organisation"),
        **{i: row for i, row in ENTITIES.items() if i != GEORGIA_B},
    }

    def together(first: str, second: str, **over: Any) -> RippleResult:
        sides = (first, 0.12, 0.19), (second, 0.40, 0.52)
        boards = [
            board(i, title, ("Yes", *levels), **{**STORY_ONLY, **over})
            for i, (title, *levels) in enumerate(sides, start=1)
        ]
        return run_boards(*boards, entities=rangers)

    one_claim = (
        ("Will the Celtics hire a coach?", "Boston Celtics hire a coach"),
        ("New arena by May 2024?", "New arena by March 2024?"),
        ("Celtics winner of the gala", "Celtics win the gala"),
    )
    for first, second in one_claim:
        assert_refused(together(first, second), Refusal.ONE_CLAIM)
    two_claims = (
        ("New York Rangers hire a coach", "Texas Rangers hire a coach"),
        ("Georgia hires a coach", "Georgia Tech hires a coach"),
        ("New York Rangers hire a coach", "New York hires a coach"),
    )
    for first, second in two_claims:
        assert together(first, second).ripples, (first, second)
    # May is a month here, so the two venues speak of one deadline and disagree.
    far = "New arena by May 31, 2024?", "New arena?"
    first = board(1, far[0], ("Yes", 0.12, 0.19), **STORY_ONLY)
    second = board(2, far[1], ("Yes", 0.40, 0.52), **STORY_ONLY, **POLY)
    result = run_boards(first, second, entities=rangers)
    assert_refused(result, Refusal.TWINS_DISAGREE)
    # A link tells which of two clubs is meant, by any word of its name.
    linked_to = {"links": (CELTICS,)}
    result = together("Will Boston hire a coach?", "Celtics hire a coach", **linked_to)
    assert_refused(result, Refusal.ONE_CLAIM)


def test_the_last_word_stands_for_clubs_and_people_only():
    """A lighthouse is not "The Paper Lighthouse", so the two venues do not disagree."""
    sides = ("A lighthouse to open", 0.12, 0.19), (
        "The Paper Lighthouse to open",
        0.5,
        0.6,
    )
    result = claims(*sides, STORY_ONLY, {**STORY_ONLY, **POLY})
    assert Refusal.TWINS_DISAGREE.value not in result.refusals


def test_an_answer_that_is_a_date_is_a_date():
    first = board(1, "New arena by?", ("March 31, 2024", 0.40, 0.50))
    second = board(2, "New arena by March 31, 2024?", ("Yes", 0.70, 0.80), **POLY)
    assert_refused(run_boards(first, second), Refusal.TWINS_DISAGREE)


def test_every_claim_that_two_venues_disagree_on_is_counted():
    boards = []
    for i, claim in enumerate(("open an arena", "hire a coach", "sell a mine"), 1):
        title = f"Will the Celtics {claim}?"
        boards.append(board(i, title, ("Yes", 0.40, 0.50)))
        boards.append(board(i + 10, title, ("Yes", 0.70, 0.80), **POLY))
    for count in (1, 2, 3):
        result = run_boards(*boards[: 2 * count])
        assert result.refusals[Refusal.TWINS_DISAGREE] == count


def test_an_answer_is_known_by_its_team_and_not_only_by_its_name():
    playoffs = {"links": (NBA,), "mutually_exclusive": False}
    field_row = board(
        1, "Who will make the playoffs?", ("Boston", 0.12, 0.19), ("LA", 0.30, 0.31),
        options=(CELTICS, LAKERS), team_ids={"Boston": 101, "LA": 102}, **playoffs,
    )  # fmt: skip
    single = board(2, "Will the Boston Celtics make the playoffs?", ("Yes", 0.40, 0.52))
    assert_refused(run_boards(field_row, single), Refusal.ONE_CLAIM)


def test_the_rivals_of_one_field_are_one_claim_also_through_other_markets():
    """Ada and Ben are rivals in the field only. Each has a market of their own too."""
    who = board(
        1, "Who will leave first?", ("Ada Poole", 0.30, 0.31), ("Ben Marsh", 0.50, 0.50)
    )
    ada = board(2, "Will Ada Poole leave first?", ("Yes", 0.12, 0.19))
    ben = board(3, "Will Ben Marsh leave first?", ("Yes", 0.52, 0.40))
    assert_refused(run_boards(who, ada, ben), Refusal.ONE_CLAIM)
    assert run_boards(ada, ben).ripples
    # On a board of separate claims both can happen.
    who[0]["mutually_exclusive"] = False
    assert run_boards(who, ada, ben).ripples


def test_no_ordinary_word_joins_a_group_by_its_ending_alone():
    """ "Department" is no departure. Every word of the stored titles is looked up."""
    source = Path(cu_ripples.__file__).read_text()
    (table,) = (
        node
        for node in ast.parse(source).body
        if isinstance(node, ast.AnnAssign) and node.target.id == "_SAME_WORD"
    )
    written = {
        word
        for node in ast.walk(table)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        for word in re.findall(r"[a-z]{3,}", node.value)
    }
    kin = {
        form
        for word in written
        for stem in (word, word.removesuffix("e"), word + word[-1])
        for form in (word, f"{stem}s", f"{stem}es", f"{stem}ed", f"{stem}ing")
    }
    titles = [
        "Department of Education statement on the apartment settlement",
        "A government document, an amendment and an investment in a firm",
        "An album titled Firm, a diet, a leaf, a salad, a stripe and a wedge",
    ]
    for name in ("labeling_sampler_candidates_20260819", "feed_futures_cards_20260829"):
        text = (Path(__file__).parent / "fixtures" / f"{name}.json").read_text()
        titles += re.findall(r'"(?:name|title|question)": "([^"]+)"', text)
    words = {word for t in titles for word in re.findall(r"[a-z]+", t.casefold())}
    assert len(words) > 1000
    grouped = {
        word
        for word in words
        for token in cu_ripples._tokens(word)
        if cu_ripples._root(word) in cu_ripples._SAME_WORD and token != "call"
    }
    assert len(grouped) > 10
    assert grouped.issubset(kin), grouped - kin


def test_a_twin_id_makes_twins_of_like_answers_and_of_single_ones():
    twin = {"meta": {"twin_equivalence_id": "t"}}
    sides = ("Ada Poole", 0.20, 0.30), ("Ben Marsh", 0.60, 0.50)
    fields = [
        board(1, "Song contest", *sides, **twin),
        board(2, "Best tune", *sides, **twin, **POLY),
    ]
    result = run_boards(*fields, partner())
    assert Refusal.TWINS_DISAGREE.value not in result.refusals
    assert result.ripples
    # A single answer is the claim itself, whatever it is called.
    singles = [
        board(1, "Ada Poole on top", ("Yes", 0.20, 0.30), **twin),
        board(2, "Song contest", ("Ada Poole", 0.60, 0.70), **twin, **POLY),
    ]
    result = run_boards(*singles, partner())
    assert result.refusals[Refusal.TWINS_DISAGREE]


def test_a_stored_id_may_be_a_number():
    twin = {"meta": {"twin_equivalence_id": 7}}
    sides = ("A hush falls", 0.12, 0.19), ("The lake freezes", 0.40, 0.52)
    assert claims(*sides).ripples
    assert_refused(claims(*sides, twin, twin), Refusal.ONE_CLAIM)


def test_a_time_before_the_calendar_starts_is_no_time():
    first = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=9)))
    points = [*steady_move(0.12, 0.19), {**reading(1, 0.5), "captured_at": first}]
    result = with_partner(points)
    assert result.ripples and result.refusals[Refusal.UNDATED_READING] == 1


@pytest.mark.parametrize("same_market", [True, False])
def test_an_id_used_twice_never_joins_two_healthy_claims(same_market):
    titles = "Will the Celtics hire a coach?", "Will the Celtics open an arena?"
    sides = (titles[0], 0.12, 0.19), (titles[1], 0.40, 0.52)
    healthy = [board(i, t, ("Yes", *p)) for i, (t, *p) in enumerate(sides, start=1)]
    copies = []
    for place, title in enumerate(titles):
        mid = 5 if same_market else 5 + place
        row = market(mid, title, **POLY)
        row["outcomes"] = [answer(50 + place * same_market, mid)]
        copies.append((row, {}))
    assert run_boards(*healthy).ripples
    (ripple,) = run_boards(*healthy, *copies).ripples
    assert {m.market_id for m in ripple.movers} == {1, 2}


def test_an_open_board_is_shown_by_the_answer_that_moved_most():
    sides = (
        ("Ada Poole", 0.50, 0.56),
        ("Ben Marsh", 0.59, 0.73),
        ("Cy Dunn", 0.30, 0.22),
    )
    open_board = {"mutually_exclusive": False}
    for order in (sides, sides[::-1]):
        specials = board(1, "Celtics specials", *order, **open_board)
        (ripple,) = run_boards(specials, partner()).ripples
        assert ripple.lead_mover.label == "Celtics specials: Ben Marsh"
        assert len(ripple.movers) == 2
        # A market of its own tells that answer, so the board tells its next one.
        other = board(2, "Celtics specials: Ben Marsh", ("Yes", 0.40, 0.50))
        (ripple,) = run_boards(specials, other).ripples
        told = [(m.market_id, m.label) for m in ripple.movers]
        assert told == [
            (2, "Celtics specials: Ben Marsh"),
            (1, "Celtics specials: Cy Dunn"),
        ]


@pytest.mark.parametrize("volume", [0, 9])
def test_a_board_and_a_single_market_in_any_order_tell_the_most_claims(volume):
    """Both list one claim. The single market tells it, and the board its other one."""
    answers = ("Buys an island", 0.20, 0.30), ("Opens a bank", 0.10, 0.20)
    open_board = {"mutually_exclusive": False, "volume_24h": volume, "links": (SWIFT,)}
    for first, second in permutations((1, 2)):
        for order in permutations(answers):
            result = run_boards(
                board(
                    first, "What will Taylor Swift do in 2024?", *order, **open_board
                ),
                board(
                    second,
                    "What will Taylor Swift do in 2024? Buys an island",
                    ("Yes", 0.20, 0.30),
                    links=(SWIFT,),
                ),
            )
            (ripple,) = result.ripples
            assert {m.market_id for m in ripple.movers} == {1, 2}
            assert len({m.label for m in ripple.movers}) == 2


def test_the_id_does_not_depend_on_which_listing_of_a_claim_moved():
    ids = set()
    for now in (0.20, 0.23, 0.30, 0.45):
        answers = ("Buys an island", 0.20, now), ("Opens a bank", 0.10, 0.20)
        (ripple,) = run_boards(
            board(1, "Celtics news", *answers, mutually_exclusive=False),
            board(2, "Celtics news: Buys an island", ("Yes", 0.20, 0.30)),
        ).ripples
        assert {m.market_id for m in ripple.movers} == {1, 2}
        ids.add(ripple.ripple_id)
    assert len(ids) == 1


def test_the_id_does_not_depend_on_how_exact_the_title_of_a_told_claim_is():
    answers = ("Win the NBA title", 0.20, 0.30), ("Trade Ada Poole", 0.10, 0.20)
    both = board(1, "Celtics news", *answers, mutually_exclusive=False)
    vague = board(2, "Will the Celtics win?", ("Yes", 0.20, 0.30))
    exact = board(3, "Will the Celtics win the NBA title?", ("Yes", 0.20, 0.30))
    ids = set()
    for others in ((vague,), (exact,), (vague, exact)):
        (ripple,) = run_boards(both, *others).ripples
        assert len(ripple.movers) == 2
        ids.add(ripple.ripple_id)
    assert len(ids) == 1


def test_the_answer_that_moved_most_stands_for_the_rungs_of_one_board():
    rungs = ("50 or more", 0.60, 0.70), ("55 or more", 0.30, 0.60)
    for order in permutations(rungs):
        wins = board(1, "Celtics wins this season", *order, mutually_exclusive=False)
        (ripple,) = run_boards(wins, partner_board()).ripples
        assert "Celtics wins this season: 55 or more" in {
            m.label for m in ripple.movers
        }


def partner_board() -> tuple[dict, dict]:
    return board(9, "Will the Celtics open an arena?", ("Yes", 0.30, 0.40))


def test_a_twin_is_absorbed_by_the_market_that_stands_for_its_claim():
    answers = ("Buys an island", 0.20, 0.40), ("Opens a bank", 0.10, 0.20)
    both = board(1, "Celtics news", *answers, mutually_exclusive=False)
    single = board(2, "Celtics news: Opens a bank", ("Yes", 0.10, 0.20))
    twin = board(3, "Celtics news: Opens a bank?", ("Yes", 0.10, 0.20), **POLY)
    (ripple,) = run_boards(both, single, twin).ripples
    absorbed = {m.market_id: m.absorbed_market_ids for m in ripple.movers}
    assert absorbed == {1: (), 2: (3,)}
    # Without a market of its own, the claim is told by the board that lists it.
    (ripple,) = run_boards(both, twin, partner_board()).ripples
    absorbed = {m.market_id: m.absorbed_market_ids for m in ripple.movers}
    assert absorbed == {1: (3,), 9: ()}


def test_more_claims_than_boards_to_tell_them_take_no_time():
    """Each claim that finds no board asks every board once, and not in every order."""
    names = map("".join, product(("gor", "bel", "tam", "vik"), "abcdefg"))
    answers = [(name, 0.30, 0.40) for name in names]
    # Every third id, for the ids of 28 answers.
    boards = [
        board(3 * i, "Celtics news", *answers, mutually_exclusive=False)
        for i in range(1, 27)
    ]
    started = time.process_time()
    (ripple,) = run_boards(*boards).ripples
    assert time.process_time() - started < 2
    assert len(ripple.movers) + ripple.more_markets == 26


def test_claims_change_places_along_a_whole_chain_of_boards():
    """Each board lists its claim and the next one's, and only the last is free."""
    count = 8
    names = ("grain", "gas", "coal", "visas", "rails", "ports", "fish", "steel", "tin")
    boards = [
        board(
            i,
            "Celtics news",
            (names[i], 0.30, 0.60 - i / 100),
            (names[i - 1], 0.30, 0.61 - i / 100),
            mutually_exclusive=False,
        )
        for i in range(1, count + 1)
    ]
    last = board(9, "Celtics news", (names[0], 0.30, 0.60), mutually_exclusive=False)
    (ripple,) = run_boards(last, *boards).ripples
    assert len(ripple.movers) + ripple.more_markets == count + 1
    (ripple,) = run_boards(*boards).ripples
    assert len(ripple.movers) + ripple.more_markets == count


def test_a_market_that_is_shown_is_never_also_absorbed():
    sides = ("Ada Poole", 0.20, 0.30), ("Ben Marsh", 0.59, 0.73)
    specials = board(2, "Celtics specials", *sides, mutually_exclusive=False)
    single = board(1, "Celtics specials: Ada Poole", ("Yes", 0.20, 0.30), volume_24h=9)
    (ripple,) = run_boards(specials, single).ripples
    assert {m.market_id for m in ripple.movers} == {1, 2}
    assert [m.absorbed_market_ids for m in ripple.movers] == [(), ()]


def test_a_title_like_any_market_of_a_claim_is_the_same_claim():
    """An id joins one and two. Three leaves the league out of two, which is not shown."""
    twin = {"meta": {"twin_equivalence_id": "t"}}
    boards = [
        board(1, "A hush falls", ("Yes", 0.12, 0.22), volume_24h=9, **twin),
        board(2, "Celtics coach fined by the NBA?", ("Yes", 0.13, 0.21), **twin),
        board(3, "Celtics coach fined?", ("Yes", 0.40, 0.52)),
    ]
    assert_refused(run_boards(*boards), Refusal.ONE_CLAIM)
    assert run_boards(boards[0], boards[2]).ripples


@pytest.mark.parametrize("middle_now", [0.31, 0.29])
def test_a_twin_that_did_not_move_still_joins_what_it_is_the_twin_of(middle_now):
    """One id joins one and two, another joins two and three. At 29% two is no mover."""
    twin, group = {"twin_equivalence_id": "t"}, {"entailment_group_id": "e"}
    first = board(1, "Alpha signs", ("Yes", 0.20, 0.30), meta=twin)
    middle = board(2, "Beta hosts", ("Yes", 0.25, middle_now), meta={**twin, **group})
    last = board(3, "Gamma trade", ("Yes", 0.40, 0.52), meta=group)
    assert_refused(run_boards(first, middle, last), Refusal.ONE_CLAIM)
    # Without the one in the middle nothing says that they are one claim.
    assert run_boards(first, last).ripples


def test_a_market_that_did_not_move_joins_two_by_an_id_and_by_its_words():
    """One and two share an id, two and three share their words."""
    twin = {"meta": {"twin_equivalence_id": "t"}}
    first = board(1, "Alpha wins", ("Yes", 0.22, 0.27), **twin)
    last = board(3, "Beta hosts", ("Yes", 0.30, 0.40))
    for now in (0.31, 0.29):
        middle = board(2, "Beta hosts", ("Yes", 0.25, now), **twin)
        assert_refused(run_boards(first, middle, last), Refusal.ONE_CLAIM)
    assert run_boards(first, last).ripples


def test_a_vague_title_never_makes_one_claim_of_two_clear_ones():
    """ "Will Italy win?" may be either cup, so it counts with one of them."""
    boards = [
        board(1, "Will Italy win?", ("Yes", 0.10, 0.19), links=(ITALY,)),
        board(2, "Will Italy win the Gold Cup?", ("Yes", 0.20, 0.30), links=(ITALY,)),
        board(3, "Will Italy win the World Cup?", ("Yes", 0.40, 0.50), links=(ITALY,)),
    ]
    (ripple,) = run_boards(*boards).ripples
    assert [m.market_id for m in ripple.movers] == [2, 3]
    assert [m.absorbed_market_ids for m in ripple.movers] == [(), (1,)]
    for cup in boards[1:]:
        assert_refused(run_boards(boards[0], cup), Refusal.ONE_CLAIM)


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
def test_movers_are_never_added_up_across_venues(source):
    """Two venues may word one claim in two ways, so only one of them is counted."""
    other = {"kalshi": "polymarket", "polymarket": "kalshi"}[source]
    titles = TITLE, "Will the Boston Celtics win the East?", "Celtics sell the arena?"
    moves = (0.12, 0.19), (0.22, 0.31), (0.40, 0.58)
    here, there = {"source": source}, {"source": other}

    def listed(*places: dict) -> RippleResult:
        return run_boards(
            *(
                board(i, title, ("Yes", *move), **place)
                for i, (title, move, place) in enumerate(zip(titles, moves, places), 1)
            )
        )

    # One each: no venue proves that they are two things.
    spread = listed(here, there)
    assert_refused(spread, Refusal.ONE_PER_VENUE)
    assert Refusal.ONE_CLAIM.value not in spread.refusals
    # One venue lists two of them, so that venue tells the story.
    (ripple,) = listed(here, here, there).ripples
    assert [m.market_id for m in ripple.movers] == [2, 1]
    assert "Two markets" in ripple.summary
    assert ripple.more_markets == 0
    (ripple,) = listed(here, here, here).ripples
    assert [m.market_id for m in ripple.movers] == [3, 2, 1]
    # One claim on both venues is still one claim.
    twins = board(1, TITLE, ("Yes", 0.12, 0.19), **here), board(
        2, TITLE, ("Yes", 0.12, 0.19), **there
    )
    same = run_boards(*twins)
    assert_refused(same, Refusal.ONE_CLAIM)
    assert Refusal.ONE_PER_VENUE.value not in same.refusals


def test_the_venue_with_the_most_movers_tells_then_the_one_with_the_largest():
    """Kalshi lists two claims here and Polymarket three, or the same two."""
    titles = TITLE, "Will the Boston Celtics win the East?", "Celtics sell the arena?"
    first = [
        board(1, titles[0], ("Yes", 0.12, 0.19)),
        board(2, titles[1], ("Yes", 0.30, 0.60)),
    ]
    second = [
        board(11, titles[0], ("Yes", 0.12, 0.19), **POLY),
        board(12, titles[1], ("Yes", 0.30, 0.60), **POLY),
        board(13, titles[2], ("Yes", 0.40, 0.46), **POLY),
    ]
    for boards in ([*first, *second], [*second, *first]):
        (ripple,) = run_boards(*boards).ripples
        assert [m.market_id for m in ripple.movers] == [12, 11, 13]
        assert [m.absorbed_market_ids for m in ripple.movers] == [(2,), (1,), ()]
        # As many on each, so the larger lead is told, here and there.
        (ripple,) = run_boards(*(b for b in boards if b[0]["id"] != 13)).ripples
        assert [m.market_id for m in ripple.movers] == [2, 1]
    larger = board(12, titles[1], ("Yes", 0.30, 0.62), **POLY)
    (ripple,) = run_boards(*first, second[0], larger).ripples
    assert [m.market_id for m in ripple.movers] == [12, 11]


def test_the_sentence_never_says_which_venue_it_is_from():
    for source in ("kalshi", "polymarket"):
        boards = (
            board(1, TITLE, ("Yes", 0.12, 0.19), source=source),
            board(2, "New arena by June?", ("Yes", 0.30, 0.40), source=source),
        )
        (ripple,) = run_boards(*boards).ripples
        said = json.dumps(ripple.to_dict()).casefold()
        assert "kalshi" not in said
        assert "polymarket" not in said


@pytest.mark.parametrize(
    "first, second",
    [
        ("Will the Celtics win 50 games?", "Will the Celtics win 55 games?"),
        ("Celtics wins above 50.5", "Celtics wins below 48.5"),
        ("Celtics value above 100", "Will the Celtics value hit 120?"),
        ("New arena by Monday?", "New arena by Friday?"),
        ("New arena by March 2022?", "New arena by June 2023?"),
        ("New arena before 2022?", "New arena by the end of 2023?"),
        ("Will the Celtics trade a guard?", "Will the Celtics not trade a guard?"),
        ("Will the Celtics make the playoffs?", "Will the Celtics miss the playoffs?"),
    ],
)
def test_rungs_deadlines_and_mirror_claims_are_one_mover(first, second):
    result = claims((first, 0.12, 0.19), (second, 0.40, 0.50))
    assert_refused(result, Refusal.ONE_CLAIM)


@pytest.mark.parametrize("name", ["twin_equivalence_id", "entailment_group_id"])
def test_an_explicit_relation_joins_two_claims(name):
    first, second = ("Alpha wins", 0.12, 0.19), ("Beta hosts", 0.16, 0.26)
    same, other = {"meta": {name: "r1"}}, {"meta": {name: "r2"}}
    assert_refused(claims(first, second, same, same), Refusal.ONE_CLAIM)
    assert claims(first, second, same, other).ripples


def test_one_group_is_one_mover_only_inside_its_own_venue():
    first, second = ("Alpha wins", 0.12, 0.19), ("Beta hosts", 0.30, 0.40)
    group = {"group_id": "g1"}
    assert_refused(claims(first, second, group, group), Refusal.ONE_CLAIM)
    assert claims(first, second, group, {"group_id": "g2"}).ripples
    # Two venues may use one id for two things, so a third claim is needed to see it.
    far = claims(first, second, group, {"group_id": "g1", **POLY})
    assert_refused(far, Refusal.ONE_PER_VENUE)
    assert claims(first, second, {"group_id": ""}, {"group_id": ""}).ripples


def test_one_market_gives_one_mover():
    answers = [
        answer(10 + i, 1, n, p) for i, (n, p) in enumerate(zip("AB", (0.3, 0.4)))
    ]
    row = market(1, "Celtics specials", answers=answers, mutually_exclusive=False)
    rise = {10: steady_move(0.20, 0.30), 11: steady_move(0.20, 0.40)}
    assert_refused(run([row], rise), Refusal.ONE_CLAIM)


def test_one_field_split_into_teams_is_one_claim_under_the_competition():
    titles = ("Will the Boston Celtics win the East?", "Will the Lakers win the East?")
    rows = [
        market(1, titles[0], 0.19, links=(CELTICS, NBA)),
        market(
            2,
            titles[1].replace("the L", "the Los Angeles L"),
            0.30,
            links=(LAKERS, NBA),
        ),
    ]
    readings = {10: steady_move(0.12, 0.19), 20: steady_move(0.40, 0.30)}
    assert_refused(run(rows, readings), Refusal.ONE_CLAIM)


def test_the_representative_is_the_most_liquid_then_the_tightest_then_the_lowest_id():
    def chosen(one: dict, two: dict) -> Any:
        rows = [
            market(1, "Celtics win 50 games", 0.19, **one),
            market(2, "Celtics win 55 games", 0.19, **two),
        ]
        other, more = partner()
        rise = steady_move(0.12, 0.19)
        (ripple,) = run([*rows, other], {10: rise, 20: rise, **more}).ripples
        return next(m for m in ripple.movers if m.market_id != 90)

    tight = {"answers": [answer(20, 2, p=0.19, current_yes_bid=0.185)]}
    assert chosen({}, {}).market_id == 1
    assert chosen({}, tight).market_id == 2
    assert chosen({"volume_24h": 50}, tight).market_id == 1
    assert chosen({"volume_24h": math.nan}, tight).market_id == 2
    assert chosen({}, tight).absorbed_market_ids == (1,)


def test_twins_that_disagree_are_no_evidence():
    title = "Will the Boston Celtics win the NBA title?"

    def outcome(before: float, after: float, name: str = title) -> RippleResult:
        other, more = partner()
        row = market(2, name, after, source="polymarket")
        readings = {
            10: steady_move(0.40, 0.50),
            20: steady_move(before, after, bookmaker="polymarket"),
            **more,
        }
        return run([market(1, title, 0.50), row, other], readings)

    assert outcome(0.42, 0.52).ripples  # agrees
    assert outcome(0.45, 0.45).ripples  # did not move, but is close at both ends
    assert outcome(0.50, 0.60).ripples  # exactly ten points apart
    assert_refused(outcome(0.51, 0.61), Refusal.TWINS_DISAGREE)  # eleven apart
    assert_refused(outcome(0.50, 0.49), Refusal.TWINS_DISAGREE)  # the other way
    assert_refused(outcome(0.45, 0.39), Refusal.TWINS_DISAGREE)
    negated = "Will the Boston Celtics not win the NBA title?"
    assert outcome(0.58, 0.48, negated).ripples  # the same news, said the other way
    assert_refused(outcome(0.42, 0.52, negated), Refusal.TWINS_DISAGREE)


def twin_result(
    title: str, other: str, before: float, after: float, **over: Any
) -> RippleResult:
    """One rise from 40% to 50%, a twin of it on the other venue, and a healthy pair."""
    partner_row, more = partner()
    row = market(2, other, after, **{**POLY, **over})
    readings = {
        10: steady_move(0.40, 0.50),
        20: steady_move(before, after, bookmaker="polymarket"),
        **more,
    }
    return run([market(1, title, 0.50), row, partner_row], readings)


@pytest.mark.parametrize("links", [(CELTICS,), (), (NBA,), (CELTICS, LAKERS)])
@pytest.mark.parametrize("before, after", [(0.50, 0.40), (0.70, 0.80)])
def test_a_twin_disagrees_whatever_it_is_linked_to(links, before, after):
    result = twin_result(TITLE, TITLE, before, after, links=links)
    assert_refused(result, Refusal.TWINS_DISAGREE)
    assert twin_result(TITLE, TITLE, 0.41, 0.51, links=links).ripples


@pytest.mark.parametrize(
    "first, second",
    [
        ("Celtics worth above $100k?", "Will the Celtics be worth more than $100,000?"),
        ("New arena by December 2024?", "New arena by Dec 31, 2024?"),
        ("New arena by December 31, 2024?", "New arena?"),
        ("New arena in 2024?", f"New arena by {YEAR_END}?"),
        ("New arena before 2025?", "New arena by December 31, 2024?"),
        ("New arena by December?", "New arena by 11:59 PM ET on December 31, 2024?"),
        ("New arena in the 2024-25 season?", "New arena in 2025?"),
        ("Republicans win the Senate", "Republican Party wins the Senate"),
        ("A Republican to win the Senate", "GOP wins the Senate"),
        ("Democratic win in the Senate", "Democratic Party wins the Senate"),
        ("S&P above 6,000?", "S&P 500 above 6,000?"),
        ("Crude above $80?", "Oil above $80?"),
        ("Crude oil above $80?", "WTI above $80?"),
        ("SP500 above 6,000?", "S&P 500 above 6,000?"),
        ("Celtics reach the gala title game?", "Celtics reach the gala final?"),
        # who wins the conference plays in the last series
        ("Celtics win the East?", "Celtics reach the finals?"),
        ("Celtics win the East?", "Celtics make the 2024 NBA Finals?"),
        ("Celtics win the East?", "Celtics advance to the Stanley Cup Final?"),
        ("Celtics win the AFC?", "Celtics play in the Super Bowl?"),
        ("Celtics win the National League?", "Celtics qualify for the World Series?"),
        (
            "MLB: 2024 National League Champion: Celtics",
            "MLB Playoffs: Team to advance to 2024 World Series: Celtics",
        ),
        # and that is not the last round of anything else
        ("Celtics reach the gala finals?", "Celtics reach the finals of the gala?"),
        ("Celtics reach the gala finals?", "Celtics reach the finals at the gala?"),
    ],
)
def test_figures_and_dates_written_two_ways_do_not_hide_a_disagreement(first, second):
    for levels in ((0.50, 0.40), (0.70, 0.80)):
        result = twin_result(first, second, *levels)
        assert_refused(result, Refusal.TWINS_DISAGREE)


@pytest.mark.parametrize(
    "first, second",
    [
        ("Celtics worth above $100k?", "Will the Celtics be worth more than $120,000?"),
        ("New arena by March 2024?", "New arena by December 2024?"),
        ("New arena by March 30, 2024?", "New arena by March 15, 2024?"),
        ("New arena before 2025?", "New arena by December 2025?"),
        ("New arena by Friday?", "New arena by Monday?"),
        # A number of three digits is no day of the month after it.
        ("Seats above 250 by May 5, 2025?", "Seats above 300 by May 5, 2025?"),
        ("Coach out as chair by May 3, 2024?", "Coach out as chair by May 9, 2024?"),
        ("Coach out as chair by 2024?", "Coach out as chair by 2025?"),
        ("Celtics reach the gala final?", "Celtics win the gala?"),
        ("Celtics reach the UCL?", "Celtics win the UCL?"),
        ("Celtics reach the Euro?", "Celtics win the Euro?"),
        ("Coach out as chair in 2024?", "Coach out as chair in 2025?"),
        ("Coach out as chair on Friday?", "Coach out as chair on Monday?"),
        ("Coach out as chair before Friday?", "Coach out as chair before Monday?"),
        ("Celtics cut 25 seats", "Celtics cut more than 25 seats"),
    ],
)
def test_two_rungs_and_two_deadlines_may_differ(first, second):
    (ripple,) = twin_result(first, second, 0.70, 0.80).ripples
    assert {m.market_id for m in ripple.movers} == {1, 90}


def test_a_number_in_an_answer_is_no_day_of_the_month_before_it():
    title = "Celtics rate cut in January?"
    other, more = partner()
    found = [board(1, title, ("25 bps cut", 0.40, 0.50))]
    found.append(board(2, title, ("Cut 25 bps", 0.50, 0.40), **POLY))
    assert_refused(run_boards(*found, (other, more)), Refusal.TWINS_DISAGREE)


def test_a_claim_and_its_opposite_on_one_venue_must_agree():
    no = "Celtics do not hire a coach?"
    for after, agree in ((0.40, True), (0.60, False)):
        other, more = partner()
        rows = [market(1, "Celtics hire a coach?", 0.60), market(2, no, after), other]
        readings = {10: steady_move(0.50, 0.60), 20: steady_move(0.50, after), **more}
        found = run(rows, readings)
        assert (Refusal.TWINS_DISAGREE.value in found.refusals) != agree
        assert bool(found.ripples) == agree


def test_a_twin_is_as_fresh_as_its_last_poll():
    """Its level was first stored before the news, and polled again after it."""
    other, more = partner()
    rows = [market(1, TITLE, 0.50), market(2, TITLE, 0.38, **POLY), other]
    for last_poll, disputes in ((0.2, True), (2.6, False)):
        twin = {**folded_row(30, last_poll, 0.38), "bookmaker": "polymarket"}
        readings = {10: steady_move(0.40, 0.50, at=2.2), 20: [twin], **more}
        found = run(rows, readings).refusals
        assert (Refusal.TWINS_DISAGREE.value in found) == disputes


def test_both_sides_of_a_stored_twin_go_when_only_one_has_seen_the_other():
    """The words differ, so each side is dropped by its own."""
    stored = {"meta": {"twin_equivalence_id": "t"}}
    other, more = partner()
    rows = [
        market(1, "Celtics hire a coach?", 0.52, **stored),
        market(2, "New face on the Celtics bench?", 0.40, **stored, **POLY),
        other,
    ]
    for before, last_poll in ((0.47, 2.5), (0.40, 0)):
        twin = [
            reading(h / 2, before if h / 2 > 5 else 0.40, "polymarket")
            for h in range(60, -1, -1)
            if h / 2 >= last_poll
        ]
        readings = {10: steady_move(0.44, 0.52, at=1.2), 20: twin, **more}
        assert_refused(run(rows, readings), Refusal.TWINS_DISAGREE)


def test_two_deadlines_on_one_venue_may_differ_also_when_one_is_not_written():
    result = claims(("New arena?", 0.40, 0.50), ("New arena by March?", 0.12, 0.19))
    assert_refused(result, Refusal.ONE_CLAIM)
    assert Refusal.TWINS_DISAGREE.value not in result.refusals


@pytest.mark.parametrize(
    "first, second, mirror",
    [
        ("Celtics have the No. 1 song?", "Celtics have the number 1 song?", False),
        ("Celtics do not miss the playoffs", "Celtics make the playoffs", False),
        ("Celtics miss the playoffs", "Celtics make the playoffs", True),
        ("Celtics worth below $90k", "Celtics worth above $90,000", True),
        ("Celtics worth at most $90k", "Celtics worth above $90,000", True),
        ("Celtics worth <$90k", "Celtics worth above $90,000", True),
        ("Celtics worth <5000", "Celtics worth below 5000", False),
        ("Celtics worth below 5000", "Celtics worth above 5000", True),
        ("Celtics won't trade a guard", "Celtics trade a guard", True),
        (
            "Celtics owner testifies under oath",
            "Celtics owner testifies on oath",
            False,
        ),
        ("Celtics win 50+ games", "Celtics win more than 50 games", False),
    ],
)
def test_the_same_and_the_opposite_are_told_apart(first, second, mirror):
    for levels in ((0.41, 0.51), (0.59, 0.49)):
        result = twin_result(first, second, *levels)
        agrees = (levels[0] > 0.5) == mirror
        assert (Refusal.TWINS_DISAGREE.value in result.refusals) != agrees


@pytest.mark.parametrize(
    "first, second",
    [
        ("Will the Celtics win the NBA Cup?", "Will the Celtics reach the Cup final?"),
        ("Will the Celtics not win the division?", "Will the Celtics win the title?"),
    ],
)
@pytest.mark.parametrize("levels", [(0.70, 0.60), (0.20, 0.20)])
def test_two_claims_with_like_words_are_not_disagreeing_twins(first, second, levels):
    for one, two in ((first, second), (second, first)):
        result = twin_result(one, two, *levels)
        assert {1, 90}.issubset({m.market_id for m in result.ripples[0].movers})


def test_the_womens_cup_does_not_disagree_with_the_mens():
    titles = "Will Italy win the World Cup?", "Will Italy win the Women's World Cup?"
    result = twin_result(*titles, 0.70, 0.60)
    assert Refusal.TWINS_DISAGREE.value not in result.refusals
    assert result.ripples


@pytest.mark.parametrize(
    "first, second",
    [
        ("NL MVP winner", "NL MVP"),
        ("Best song award winner", "Best song"),
        ("Will the Celtics win the NBA title?", "Celtics: NBA title"),
        ("French presidential election winner", "Next French presidential election"),
        ("College Football title winner", "NCAA Football champion"),
        ("Celtics F1 title", "Celtics win the Formula 1 championship"),
    ],
)
def test_the_word_winner_in_one_title_only_does_not_hide_a_disagreement(first, second):
    for one, two in ((first, second), (second, first)):
        assert_refused(twin_result(one, two, 0.50, 0.40), Refusal.TWINS_DISAGREE)
        (ripple,) = twin_result(one, two, 0.41, 0.51).ripples
        assert {m.market_id for m in ripple.movers} == {1, 90}
        assert mover_of(twin_result(one, two, 0.41, 0.51)).absorbed_market_ids == (2,)


@pytest.mark.parametrize(
    "first, second",
    [
        ("Celtics guard wins MVP?", "Celtics guard wins Finals MVP?"),
        ("Celtics guard wins MVP?", "Celtics guard wins Super Bowl MVP?"),
        ("Will the Celtics win the Open?", "Will the Celtics win the U.S. Open?"),
        ("Celtics guard All-Star?", "Celtics guard All-NBA?"),
        ("Will Ada Poole fire the coach?", "Will Ben Marsh fire the coach?"),
        ("Celtics hire Ada Poole?", "Celtics hire Ben Marsh?"),
        ("New arena in March?", "New arena in June?"),
        ("Fed rate cut in January?", "Fed rate cut in March?"),
        ("Celtics score 100 points?", "Celtics score 120 points?"),
    ],
)
def test_another_venue_with_another_claim_disputes_nothing(first, second):
    for levels in ((0.50, 0.40), (0.70, 0.80)):
        result = twin_result(first, second, *levels)
        assert Refusal.TWINS_DISAGREE.value not in result.refusals
        assert mover_of(result).market_id == 1


@pytest.mark.parametrize("key", ["resolution_date", "expiration_time"])
@pytest.mark.parametrize("days, twins", [(0, True), (7, True), (8, False)])
def test_a_title_without_a_date_is_a_twin_only_when_the_markets_end_together(
    key, days, twins
):
    end = datetime(2024, 9, 30, tzinfo=UTC)
    dated, undated = "New arena by September 2024?", "New arena?"
    half = "New arena by September?"  # of any year
    titles = (dated, undated), (undated, dated), (undated, undated), (dated, half)
    for first, second in titles:
        for apart in (timedelta(days=days), -timedelta(days=days)):
            other, more = partner()
            rows = [
                market(1, first, 0.50, **{key: end}),
                market(2, second, 0.40, **POLY, **{key: end + apart}),
                other,
            ]
            readings = {
                10: steady_move(0.40, 0.50),
                20: steady_move(0.50, 0.40, bookmaker="polymarket"),
                **more,
            }
            found = run(rows, readings)
            assert (Refusal.TWINS_DISAGREE.value in found.refusals) == twins
            assert bool(found.ripples) != twins


def test_two_titles_with_one_date_are_twins_wherever_their_markets_end():
    """One venue pays out at once, the other waits some weeks for the last appeal."""
    title = "New arena by September 2024?"
    other, more = partner()
    later = datetime(2024, 12, 31, tzinfo=UTC), datetime(2024, 10, 5, tzinfo=UTC)
    rows = [
        market(1, title, 0.50, resolution_date=later[0]),
        market(2, title, 0.40, **POLY, resolution_date=later[1]),
        other,
    ]
    readings = {
        10: steady_move(0.40, 0.50),
        20: steady_move(0.50, 0.40, bookmaker="polymarket"),
        **more,
    }
    assert_refused(run(rows, readings), Refusal.TWINS_DISAGREE)
    # A day of the week is a date too, but says nothing about which week.
    for row in rows[:2]:
        row["name"] = "New arena by Friday?"
    assert run(rows, readings).ripples


def lagging(then: float, late: float, last_poll: float) -> RippleResult:
    """A rise from 40% to 50% three hours ago, and its twin, last polled before now."""
    other, more = partner()
    twin = [
        reading(h / 2, then if h / 2 > 3.2 else late, "polymarket")
        for h in range(60, -1, -1)
        if h / 2 >= last_poll
    ]
    rows = [market(1, TITLE, 0.50), market(2, TITLE, late, **POLY), other]
    readings = {10: steady_move(0.40, 0.50, at=2.2), 20: twin, **more}
    return run(rows, readings)


def test_a_twin_last_polled_before_the_news_does_not_dispute_it():
    # The mover was half way two hours ago. Its twin still says 38% from before that.
    assert lagging(0.38, 0.38, 2.5).ripples
    # Polled after the news and still at 38%, it does not agree.
    assert_refused(lagging(0.38, 0.38, 1.5), Refusal.TWINS_DISAGREE)
    # At the very same time it cannot have seen more than the mover did.
    assert lagging(0.38, 0.38, 2.0).ripples
    # A small step down before the news is no answer to it. A large one is.
    assert lagging(0.41, 0.39, 2.5).ripples
    assert_refused(lagging(0.46, 0.39, 2.5), Refusal.TWINS_DISAGREE)
    # Both were in force when the window opened, so that end always counts.
    assert_refused(lagging(0.52, 0.52, 2.5), Refusal.TWINS_DISAGREE)


def test_two_listings_on_one_venue_do_not_dispute_each_other():
    """One venue's second listing of a title is another date or another round."""
    for over in ({}, {"twin_equivalence_id": "t"}):
        result = twin_result(TITLE, TITLE, 0.50, 0.40, source="kalshi", meta=over)
        assert Refusal.TWINS_DISAGREE.value not in result.refusals or over


def test_a_field_that_lists_one_name_twice_is_refused_in_any_order():
    """An old copy of an answer keeps its last price, and no name says which is which."""
    other, more = partner(links=(CELTICS,))
    sides = [
        ("Ada Poole", 0.20, 0.30),
        ("Ben Marsh", 0.50, 0.42),
        ("Cy Dunn", 0.2, 0.2),
    ]
    clean = board(1, "Who will be the coach?", *sides)
    assert mover_of(run_boards(clean, (other, more))).cutoff_pct == 22
    sides.append(("Ada Poole", 0.20, 0.20))
    row, readings = board(1, "Who will be the coach?", *sides)
    found = set()
    for order in permutations(row["outcomes"]):
        result = run_boards(({**row, "outcomes": list(order)}, readings), (other, more))
        assert_refused(result, Refusal.ONE_MOVER)
        # Counted for each answer that moved.
        assert result.refusals[Refusal.REPEATED_ANSWER.value] == 2
        found.add(json.dumps(result.to_dict(), sort_keys=True))
    assert len(found) == 1
    # On a board of separate claims each answer has a price of its own.
    open_board = board(1, "Who will be a coach?", *sides, mutually_exclusive=False)
    assert mover_of(run_boards(open_board, (other, more))).cutoff_pct == 20


def test_a_dispute_about_one_answer_leaves_the_others_alone():
    def board(mid: int, source: str, levels: tuple[float, float]) -> dict:
        return champion_field(
            mid,
            "NBA champion",
            source=source,
            links=(CELTICS,),
            options=(),
            answers=[
                answer(mid * 10 + i, mid, name, p)
                for i, (name, p) in enumerate(zip(NAMES, levels))
            ],
        )

    other, more = partner()
    rows = [board(1, "kalshi", (0.50, 0.30)), board(2, "polymarket", (0.40, 0.31))]
    readings = {
        10: steady_move(0.40, 0.50),
        11: steady_move(0.20, 0.30),
        20: steady_move(0.50, 0.40, bookmaker="polymarket"),
        21: steady_move(0.21, 0.31, bookmaker="polymarket"),
        **more,
    }
    result = run([*rows, other], readings)
    assert result.refusals[Refusal.TWINS_DISAGREE.value] == 1
    assert mover_of(result, 1).label == "NBA champion: Ben Marsh"


def test_an_explicit_twin_can_disagree_too():
    meta = {"meta": {"twin_equivalence_id": "t1"}}
    other, more = partner()
    rows = [
        market(1, "Alpha wins", 0.50, **meta),
        market(2, "Beta hosts", 0.80, source="polymarket", **meta),
        other,
    ]
    readings = {
        10: steady_move(0.40, 0.50),
        20: steady_move(0.70, 0.80, bookmaker="polymarket"),
        **more,
    }
    assert_refused(run(rows, readings), Refusal.TWINS_DISAGREE)


# ── coherence, order and the left-out count ────────────────────────────────


def many(count: int, **over: Any) -> tuple[list[dict], dict[int, list[dict]]]:
    topics = (
        "coach", "arena", "draft", "trade", "jersey", "captain", "playoffs", "owner",
        "rookie", "mascot", "anthem", "parade",
    )  # fmt: skip
    rows, readings = [], {}
    for i in range(count):
        mid, before, after = i + 1, 0.20, 0.30 + 0.02 * i
        rows.append(market(mid, f"Celtics {topics[i]} news", after, **over))
        readings[mid * 10] = steady_move(before, after)
    return rows, readings


def test_more_than_six_movers_keep_the_largest_and_say_how_many_are_left_out():
    rows, readings = many(9)
    (ripple,) = run(rows, readings).ripples
    assert [m.market_id for m in ripple.movers] == [9, 8, 7, 6, 5, 4]
    assert ripple.more_markets == 3
    assert ripple.summary.startswith("Nine markets about the Boston Celtics moved")
    assert ripple.summary.endswith("Three more moved too.")
    assert verify_summary(ripple)
    (exactly_six,) = run(*many(6)).ripples
    assert exactly_six.more_markets == 0
    assert "more moved" not in exactly_six.summary


def test_coherence_parts_are_the_documented_arithmetic():
    first, other = market(1, TITLE, 0.19), partner()
    readings = {
        10: path((8, 0.12), (7, 0.12), (4, 0.19), (0, 0.19)),
        900: path((8, 0.22), (7, 0.22), (1, 0.32), (0, 0.32)),
    }
    second = {**other[0], "outcomes": [answer(900, 90, p=0.32)]}
    (ripple,) = run([first, second], readings).ripples
    assert mover_of(run([first, second], readings)).half_move_at == (
        NOW - timedelta(hours=4)
    )
    parts = ripple.coherence_parts
    assert parts.synchrony == 0.5  # three hours apart in a six-hour window
    assert parts.evenness == 0.85  # the mean of 7 and 10 over 10
    assert parts.breadth == 0.3333  # two of six
    assert ripple.coherence_score == round(0.5 * 0.5 + 0.25 * 0.85 + 0.25 * 2 / 6, 4)


def test_breadth_counts_the_movers_that_are_not_shown_too():
    rows, readings = many(5)
    policy = RipplePolicy(max_movers=3)
    (ripple,) = run(rows, readings, policy=policy).ripples
    assert (len(ripple.movers), ripple.more_markets) == (3, 2)
    assert ripple.coherence_parts.breadth == 0.8333  # five of six


def test_the_half_way_time_is_the_last_crossing():
    points = path(
        (8, 0.40), (7, 0.40), (5, 0.70), (4, 0.40), (3, 0.40), (2, 0.60), (0, 0.60)
    )  # fmt: skip
    assert mover_of(with_partner(points, 0.60)).half_move_at == NOW - timedelta(hours=2)


def test_directions_are_only_the_signs_of_the_printed_changes():
    def directions(a: tuple[float, float], b: tuple[float, float]) -> str:
        return claims(("Alpha wins", *a), ("Beta hosts", *b)).ripples[0].directions

    up, down = (0.12, 0.19), (0.50, 0.40)
    assert directions(up, (0.30, 0.50)) == "up"
    assert directions(down, (0.70, 0.60)) == "down"
    assert directions(up, down) == "mixed"


def test_a_tied_lead_goes_to_the_tighter_book_then_the_lower_id():
    def lead(**book: Any) -> int:
        rows = [
            market(1, "Alpha wins", 0.30),
            market(2, "Beta hosts", answers=[answer(20, 2, p=0.30, **book)]),
        ]
        rise = steady_move(0.20, 0.30)
        return run(rows, {10: rise, 20: rise}).ripples[0].lead_mover.market_id

    assert lead() == 1
    assert lead(current_yes_bid=0.295) == 2


def group(
    first: int, links: tuple[int, ...], moves: list[tuple[float, float, float]], **over
) -> tuple[list[dict], dict[int, list[dict]]]:
    """Unlike claims about one subject: ``(before, after, hours ago)`` of each."""
    words = ("coach", "arena", "draft")
    rows, readings = [], {}
    for i, (before, after, at) in enumerate(moves):
        mid = first + i
        title = f"{'abcdefghi'[first]}{words[i]} news"
        rows.append(market(mid, title, after, links=links, **over))
        readings[mid * 10] = steady_move(before, after, at=at)
    return rows, readings


def order_of(*groups: tuple[list[dict], dict]) -> list[str]:
    rows = [row for found, _ in groups for row in found]
    readings = {k: v for _, found in groups for k, v in found.items()}
    return [r.anchor_entity.id for r in run(rows, readings).ripples]


def test_ripples_come_in_the_documented_order():
    even = [(0.20, 0.30, 3), (0.30, 0.40, 3)]
    apart = [(0.20, 0.50, 3), (0.30, 0.40, 1)]
    larger = [(0.20, 0.35, 3), (0.30, 0.45, 3)]
    celtics, lakers = str(CELTICS), str(LAKERS)
    # The most coherent first, although the other has the larger lead.
    assert order_of(group(1, (CELTICS,), apart), group(5, (LAKERS,), even)) == [
        lakers,
        celtics,
    ]
    # Then the larger lead.
    assert order_of(group(1, (CELTICS,), even), group(5, (LAKERS,), larger)) == [
        lakers,
        celtics,
    ]
    # Then the more specific subject.
    story = group(5, (), even, meta={"story_key": "a"})
    league = group(8, (NBA,), even)
    assert order_of(league, story, group(1, (SWIFT,), even)) == [
        str(SWIFT),
        "key:a",
        str(NBA),
    ]
    # And then the id.
    assert order_of(group(1, (LAKERS,), even), group(5, (CELTICS,), even)) == [
        celtics,
        lakers,
    ]


STORED_KEYS = ("story_key", "story_cluster_id", "competition_key")


def test_the_id_says_which_subject_and_which_claims_and_nothing_else():
    def only(rows: list[dict], readings: dict, **kwargs: Any) -> MarketRipple:
        (ripple,) = run(rows, readings, **kwargs).ripples
        return ripple

    rows, readings = many(9)
    first = only(rows, readings)
    # A hidden mover that overtakes a shown one changes the sentence and not the id.
    rows[0] = market(1, rows[0]["name"], 0.70)
    other = only(rows, {**readings, 10: steady_move(0.20, 0.70)})
    assert other.ripple_id == first.ripple_id
    assert other.lead_mover.market_id == 1
    assert only(rows[:8], readings).ripple_id != first.ripple_id
    # Whichever listing has the tighter book stands for the claim.
    twin = market(1, TITLE, 0.19), market(2, TITLE, 0.19), partner()[0]
    moves = {
        10: steady_move(0.12, 0.19),
        20: steady_move(0.12, 0.19),
        **partner()[1],
    }
    one = only(list(twin), moves)
    tight = answer(20, 2, p=0.19, current_yes_bid=0.185)
    two = only([twin[0], {**twin[1], "outcomes": [tight]}, twin[2]], moves)
    assert [m.market_id for m in (*one.movers, *two.movers)] == [90, 1, 90, 2]
    assert one.ripple_id == two.ripple_id
    # A twin that cannot be read today is still the same claim.
    assert only(list(twin), {**moves, 10: None}).ripple_id == one.ripple_id
    # Nor does it matter which venue tells.
    sides = ("A hush falls", 0.12, 0.19), ("The lake freezes", 0.30, 0.40)
    (here,) = on_both_venues(*sides).ripples
    (there,) = on_both_venues(*sides, skip=1).ripples
    assert {m.market_id for m in here.movers} == {1, 3}
    assert {m.market_id for m in there.movers} == {2, 4}
    lakers = only(*group(1, (LAKERS,), [(0.2, 0.3, 3), (0.3, 0.4, 3)]))
    celtics = only(*group(1, (CELTICS,), [(0.2, 0.3, 3), (0.3, 0.4, 3)]))
    assert lakers.ripple_id != celtics.ripple_id
    # A story and a competition may happen to have one key.
    kinds = [{"meta": {name: "x"}, "links": None} for name in STORED_KEYS]
    assert len({pair(k, k).ripples[0].ripple_id for k in kinds}) == len(kinds)


def test_the_policys_numbers_of_movers_reach_the_result():
    rows, readings = many(5)
    (ripple,) = run(rows, readings, policy=RipplePolicy(max_movers=3)).ripples
    assert (len(ripple.movers), ripple.more_markets) == (3, 2)
    assert run(rows, readings, policy=RipplePolicy(min_movers=5)).ripples
    result = run(rows[:4], readings, policy=RipplePolicy(min_movers=5))
    assert_refused(result, Refusal.ONE_MOVER)
    twins = [*rows[:4], {**market(7, rows[0]["name"], 0.30), **POLY}]
    readings[70] = steady_move(0.20, 0.30, bookmaker="polymarket")
    result = run(twins, readings, policy=RipplePolicy(min_movers=5))
    assert_refused(result, Refusal.ONE_CLAIM)


def test_a_negative_volume_counts_as_none():
    rise = steady_move(0.20, 0.30)
    for volume, other in product((-5, math.inf, True, "9", None), (0, None)):
        rows = [
            market(1, "Alpha wins", 0.30, volume_24h=volume),
            market(2, "Beta hosts", 0.30, volume_24h=other),
        ]
        (ripple,) = run(rows, {10: rise, 20: rise}).ripples
        assert ripple.lead_mover.market_id == 1


def test_the_id_is_stable_across_prices_order_and_window():
    first = with_partner(steady_move(0.12, 0.19)).ripples[0]
    again = with_partner(steady_move(0.10, 0.25), 0.25).ripples[0]
    daily = with_partner(steady_move(0.12, 0.19), window_hours=24).ripples[0]
    assert first.ripple_id == again.ripple_id == daily.ripple_id
    other = run(*many(3)).ripples[0]
    assert other.ripple_id != first.ripple_id


# ── the sentence ───────────────────────────────────────────────────────────

BANNED = re.compile(
    r"question|odds|\bbet|wager|parlay|\bline|favou?rite|because|\bafter\b|driven by"
    r"|due to|spark|on news|kalshi|polymarket|[—–]",
    re.IGNORECASE,
)


def unquoted(text: str) -> str:
    return re.sub(r'"[^"]*"', "", text)


def test_the_sentence_uses_none_of_the_forbidden_words():
    seen = [r.summary for r in run(*many(9)).ripples]
    for meta in ({"competition_key": "nba"}, {"story_key": "s"}):
        side = {"links": None, "meta": meta}
        seen += [r.summary for r in pair(side, side).ripples]
    assert len(seen) == 3
    for text in seen:
        assert not BANNED.search(unquoted(text)), text


def test_a_title_may_hold_a_venue_or_betting_word_inside_its_quotes():
    row = market(1, 'Will "Kalshi" odds\n on the\u202e Celtics bet 50% hold?', 0.19)
    other, more = partner()
    (ripple,) = run([row, other], {10: steady_move(0.12, 0.19), **more}).ripples
    assert "\"Will 'Kalshi' odds on the Celtics bet 50% hold?\"" in ripple.summary
    assert not BANNED.search(unquoted(ripple.summary))
    assert ripple.summary.count('"') == 4
    assert verify_summary(ripple)


def test_a_long_title_is_cut_between_words_and_keeps_its_answer():
    title = "Celtics " + "wonderful " * 40
    row = champion_field(1, title, links=(CELTICS,), options=())
    other, more = partner()
    result = run([row, other], {10: steady_move(0.12, 0.19), **more})
    label = mover_of(result).label
    assert len(label) <= 160
    assert label.endswith("wonderful…: Boston Celtics")
    solid = market(1, "Celtics" + "x" * 500, 0.19)
    result = run([solid, other], {10: steady_move(0.12, 0.19), **more})
    assert len(mover_of(result).label) <= 160


@pytest.mark.parametrize("title", ["", "   ", "\u200b\u202e", None, 7])
def test_a_market_without_a_readable_title_is_refused(title):
    assert_refused(with_partner(steady_move(0.12, 0.19), name=title), Refusal.MALFORMED)


def test_a_number_in_the_subjects_name_does_not_confuse_the_check():
    links = {"links": (SIXERS,)}
    (ripple,) = pair(links, links).ripples
    assert ripple.summary.startswith("Two markets about the Philadelphia 76ers moved")
    assert verify_summary(ripple)


def test_a_person_takes_no_article_and_a_venue_is_never_named():
    links = {"links": (SWIFT,)}
    assert "about Taylor Swift moved" in pair(links, links).ripples[0].summary
    links = {"links": (VENUE_ORG,)}
    (ripple,) = pair(links, links).ripples
    assert ripple.summary.startswith("Two markets about one subject moved")
    assert ripple.anchor_entity.name == "Kalshi"


def phrase_of(name: str, kind: str = "organisation", **extra: Any) -> str:
    row = entity(40, name, kind, **extra)
    side = {"links": (40,)}
    (ripple,) = pair(side, side, entities={40: row}).ripples
    assert verify_summary(ripple)
    assert ripple.anchor_entity.name == name
    return ripple.anchor_entity.phrase


@pytest.mark.parametrize(
    "name",
    [
        "Kalshi", "KalshiEX LLC", "Polymarket US", "bet365", "BetMGM", "DraftKings Inc",
        "FanDuel", "PrizePicks", "Bovada", "PredictIt", "Caesars Sportsbook",
        "William Hill", "The Odds Company", "Best Bet Club", "Crowd Favourite",
        "Fan Favorites", "Parlay Kings", "Question Time",
    ],
)  # fmt: skip
def test_no_venue_or_betting_word_is_said_in_our_own_words(name):
    assert phrase_of(name) == "markets about one subject"
    assert phrase_of(name, "competition") == "markets in one competition"


@pytest.mark.parametrize(
    "name",
    ["Delta Air Lines", "Norwegian Cruise Line", "Alphabet", "Bethesda", "Betty Poole"],
)
def test_a_name_that_only_looks_like_a_betting_word_is_said(name):
    assert phrase_of(name, "company") == f"markets about {name}"


@pytest.mark.parametrize(
    "name, kind, said",
    [
        ("United States", "place", "the United States"),
        ("Netherlands", "place", "the Netherlands"),
        ("Federal Reserve", "organisation", "the Federal Reserve"),
        ("Supreme Court", "organisation", "the Supreme Court"),
        ("European Union", "organisation", "the European Union"),
        ("Democratic Party", "organisation", "the Democratic Party"),
        ("Bank of England", "organisation", "the Bank of England"),
        ("FBI", "organisation", "the FBI"),
        ("The Hague", "place", "The Hague"),
        ("Italy", "place", "Italy"),
        ("US Soccer", "organisation", "US Soccer"),
        ("Union Pacific", "company", "Union Pacific"),
        ("Credit Union", "company", "Credit Union"),
        ("The White House", "organisation", "The White House"),
        ("US House", "organisation", "the US House"),
        ("US Senate", "organisation", "the US Senate"),
        ("Senate", "organisation", "the Senate"),
        ("Vatican", "place", "the Vatican"),
        ("Pentagon", "organisation", "the Pentagon"),
    ],
)
def test_places_and_institutions_are_said_with_their_article(name, kind, said):
    assert phrase_of(name, kind) == f"markets about {said}"


@pytest.mark.parametrize(
    "league",
    [
        "americanfootball_nfl",
        "baseball_mlb",
        "basketball_nba",
        "basketball_wnba",
        "icehockey_nhl",
    ],
)
def test_a_club_takes_the_article_only_in_leagues_that_say_it(league):
    key = {"sport_key": league}
    assert phrase_of("Salem Owls", "team", **key) == "markets about the Salem Owls"
    assert phrase_of("The Salem Owls", "team", **key) == "markets about The Salem Owls"
    assert phrase_of("Ada Poole", "person", **key) == "markets about Ada Poole"
    # A club in another league keeps its name, also when it ends like an institution.
    assert phrase_of("Leeds Union", "team") == "markets about Leeds Union"
    assert phrase_of("Salem", "team", sport_key="soccer_epl") == "markets about Salem"


@pytest.mark.parametrize(
    "title, name, label",
    [
        ("How many rate cuts in 2024?", "2", "How many rate cuts in 2024? 2"),
        ("Celtics vs. Lakers: Winner", "Lakers", "Celtics vs. Lakers: Winner: Lakers"),
        ("Celtics coach finalists", "Al", "Celtics coach finalists: Al"),
        ("New Celtics coach: Ada Poole", "Ada Poole", "New Celtics coach: Ada Poole"),
        (f"New arena by {YEAR_END}", YEAR_END, f"New arena by {YEAR_END}"),
        ("New Celtics coach?", "ada poole", "New Celtics coach? ada poole"),
        ("Is it Ada Poole?", "ADA POOLE", "Is it Ada Poole?"),
        ("Will the Celtics move?", "YES", "Will the Celtics move?"),
        ("Will the Celtics move?", "?!", "Will the Celtics move? ?!"),
    ],
)
def test_a_single_answer_is_left_out_only_when_the_title_ends_with_it(
    title, name, label
):
    result = with_partner(
        steady_move(0.12, 0.19), name=title, answers=[answer(10, 1, name, 0.19)]
    )
    assert mover_of(result).label == label


def test_two_answers_are_always_named():
    answers = [answer(10, 1, "Ada Poole", 0.19), answer(11, 1, "Ben Marsh", 0.19)]
    result = with_partner(
        steady_move(0.12, 0.19),
        name="New Celtics coach: Ada Poole",
        answers=answers,
        mutually_exclusive=False,
    )
    assert mover_of(result).label == "New Celtics coach: Ada Poole: Ada Poole"


def test_no_kind_of_double_quote_stays_in_a_title():
    title = "Will “A” „B‟ «C» ＂D＂ play for the Celtics?"
    (ripple,) = with_partner(steady_move(0.12, 0.19), name=title).ripples
    assert "\"Will 'A' 'B' 'C' 'D' play for the Celtics?\"" in ripple.summary


def test_a_huge_title_is_read_only_at_its_start():
    title = "Celtics " + "\u200b" * 5_000_000 + " hidden"
    started = time.process_time()
    label = mover_of(with_partner(steady_move(0.12, 0.19), name=title)).label
    assert label == "Celtics"
    assert time.process_time() - started < 1


def test_one_hour_reads_as_the_last_hour():
    points = path((3, 0.12), (1.5, 0.12), (0.5, 0.19), (0.2, 0.19), (0, 0.19))
    (ripple,) = with_partner(points, window_hours=1).ripples
    assert ripple.window == "1h"
    assert "moved in the last hour. " in ripple.summary
    assert verify_summary(ripple)


@pytest.mark.parametrize(
    "old, new",
    [
        ("Two markets", "Three markets"),
        ("last 6 hours", "last 7 hours"),
        ("from 12% to 19%", "from 12% to 20%"),
        ("from 12% to 19%", "from 19% to 12%"),
        ("NBA title", "NBA cup"),
        ("19%.", "19%. Up 7 points."),
        ("Two", "2 of 9"),
        (' went from 22% to 31%. "', ' went from 22%. "'),
    ],
)
def test_the_check_catches_any_changed_number(old, new):
    (ripple,) = with_partner(steady_move(0.12, 0.19)).ripples
    assert verify_summary(ripple)
    assert old in ripple.summary
    assert not verify_summary(
        replace(ripple, summary=ripple.summary.replace(old, new, 1))
    )


def test_a_sentence_that_fails_its_check_is_never_returned(monkeypatch):
    monkeypatch.setattr(cu_ripples, "verify_summary", lambda _ripple: False)
    result = with_partner(steady_move(0.12, 0.19))
    assert_refused(result, Refusal.UNVERIFIED_SENTENCE)


def test_the_check_reads_the_fields_and_not_only_the_sentence():
    (ripple,) = run(*many(9)).ripples
    text = ripple.summary.replace("Three more moved too.", "Four more moved too.")
    assert text != ripple.summary
    assert not verify_summary(replace(ripple, summary=text))
    lead = replace(ripple.lead_mover, now_pct=ripple.lead_mover.now_pct + 1)
    for changed in (
        replace(ripple, lead_mover=lead),
        replace(ripple, more_markets=2),
        replace(ripple, window="24h"),
        replace(ripple, companion_movers=ripple.companion_movers[:-1]),
    ):
        assert not verify_summary(changed)


# ── every window together ──────────────────────────────────────────────────


def all_windows(rows: list[dict], readings: dict) -> RippleResult:
    return detect_ripples_all_windows(rows, readings, now=NOW, entities=ENTITIES)


def test_one_set_of_markets_is_reported_once_under_its_shortest_window():
    rows = [market(1, TITLE, 0.19), partner()[0]]
    slow = {10: steady_move(0.12, 0.19), 900: steady_move(0.22, 0.31)}
    assert [r.window for r in all_windows(rows, slow).ripples] == ["6h"]
    fast = {
        10: steady_move(0.12, 0.19, at=0.5),
        900: steady_move(0.22, 0.31, at=0.5),
    }
    assert [r.window for r in all_windows(rows, fast).ripples] == ["1h"]


def test_a_longer_window_that_adds_a_market_is_reported_too():
    rows = [market(1, TITLE, 0.19), partner()[0], market(3, "Celtics coach", 0.60)]
    readings = {
        10: steady_move(0.12, 0.19),
        900: steady_move(0.22, 0.31),
        30: steady_move(0.50, 0.60, at=12),
    }
    found = [(r.window, len(r.movers)) for r in all_windows(rows, readings).ripples]
    assert sorted(found) == [("24h", 3), ("6h", 2)]


@pytest.mark.parametrize("words", [TITLE, "Will the owner of the Celtics resign?"])
def test_another_venue_that_tells_a_longer_window_does_not_repeat_the_ripple(words):
    # At six hours only the second venue has moved far enough, so it tells the story.
    rows = [
        market(1, TITLE, 0.20),
        market(2, words, 0.18, **POLY),
        partner()[0],
        partner(91, **POLY)[0],
    ]
    first = path((40, 0.10), (26, 0.10), (20, 0.16), (7, 0.16), (3, 0.20), (0, 0.20))
    readings = {
        10: first,
        20: steady_move(0.12, 0.18, bookmaker="polymarket"),
        900: steady_move(0.21, 0.31),
        **partner(91, **POLY)[1],
    }
    result = all_windows(rows, readings)
    assert [r.window for r in result.ripples] == ["6h"]
    daily = run(rows, readings, window_hours=24).ripples[0]
    assert {m.market_id for m in daily.movers} == {1, 90}
    assert {m.market_id for m in result.ripples[0].movers} == {2, 91}


def told(result: RippleResult) -> list[tuple[str, str, int]]:
    return [
        (r.window, r.anchor_entity.kind, len(r.movers) + r.more_markets)
        for r in result.ripples
    ]


def test_a_claim_absorbed_in_one_window_does_not_repeat_the_ripple_of_another():
    """The title without its league is its own mover, until the one with it moves."""
    late = (40, 30, 20, 7, 6.2, 4, 3, 2, 1.5, 1.1), (0.8, 0.5, 0.2, 0)

    def rise(then: float, now: float) -> list[dict]:
        return path(*((h, then) for h in late[0]), *((h, now) for h in late[1]))

    titles = "Celtics win the title?", "New arena?", "Celtics win the WNBA title?"
    rows = [market(i, t, 0.19, **STORY_ONLY) for i, t in enumerate(titles, start=1)]
    rows[1]["outcomes"][0].update(
        current_probability=0.52, current_yes_bid=0.51, current_yes_ask=0.53
    )
    moved_before = path(*((h, 0.12 if h > 3.5 else 0.19) for h in sum(late, ())))
    dipped = path(*((h, 0.12 if 1 < h < 5 else 0.19) for h in sum(late, ())))
    for third in (moved_before, dipped):
        readings = {10: rise(0.12, 0.19), 20: rise(0.40, 0.52), 30: third}
        assert [r.window for r in all_windows(rows, readings).ripples] == ["1h"]
        for hours in (1, 6, 24):
            assert len(run(rows, readings, window_hours=hours).ripples) == 1


def test_two_subjects_on_two_venues_are_both_told():
    about = linked(SWIFT, **POLY)
    rows = [
        *(board(1, TITLE, ("Yes", 0.12, 0.19)), partner()),
        board(2, "Swift sells a house?", ("Yes", 0.12, 0.19), **about),
        board(3, "Swift sings at the gala?", ("Yes", 0.40, 0.52), **about),
    ]
    found = run_boards(*rows).ripples
    assert {r.anchor_entity.id for r in found} == {str(CELTICS), str(SWIFT)}


def test_the_same_claims_under_two_anchors_are_told_once():
    """Kalshi's market names the team only. Its twin also carries the story."""
    rows = [
        market(1, TITLE, 0.19),
        market(2, TITLE, 0.19, **POLY, **STORY),
        market(3, "Will the Boston Celtics win the East?", 0.31, **STORY),
    ]
    readings = {
        10: steady_move(0.12, 0.19, at=5),
        20: steady_move(0.12, 0.19, bookmaker="polymarket"),
        30: steady_move(0.22, 0.31),
    }
    assert told(run(rows, readings)) == [("6h", "entity", 2)]
    assert told(all_windows(rows, readings)) == [("6h", "entity", 2)]


@pytest.mark.parametrize("winner", ["Boston Celtics", "Los Angeles Lakers"])
def test_two_fields_with_two_rivals_are_told_once_about_the_larger_move(winner):
    sides = [
        (CELTICS, "Boston Celtics", 0.40, 0.54),
        (LAKERS, "Los Angeles Lakers", 0.40, 0.32),
        (404, "Ada Poole", 0.20, 0.14),
    ]
    if winner != "Boston Celtics":
        sides[:2] = [
            (CELTICS, "Boston Celtics", 0.40, 0.32),
            (LAKERS, "Los Angeles Lakers", 0.40, 0.54),
        ]
    rows, readings = [], {}
    for mid, title in ((1, "East champion"), (2, "NBA champion")):
        answers = []
        for i, (eid, name, before, after) in enumerate(sides):
            oid = mid * 10 + i
            answers.append(answer(oid, mid, name, after, team_id=100 + eid))
            readings[oid] = steady_move(before, after)
        exclusive = {"answers": answers, "mutually_exclusive": True}
        rows.append(champion_field(mid, title, **exclusive))
    (ripple,) = run(rows, readings).ripples
    assert ripple.anchor_entity.name == winner


def test_every_claim_counts_when_two_ripples_are_compared_and_not_only_six():
    rows, _ = many(12)
    # The same six are the largest in both windows, but the day has six more.
    wider = {
        row["id"] * 10: steady_move(0.30, now, at=3 if i < 6 else 15)
        for i, row in enumerate(rows)
        for now in [0.40 if i < 6 else 0.37]
    }
    for row in rows:
        now = 0.40 if row["id"] < 7 else 0.37
        row["outcomes"] = [answer(row["id"] * 10, row["id"], p=now)]
    assert told(all_windows(rows, wider)) == [
        ("6h", "entity", 6),
        ("24h", "entity", 12),
    ]
    # Eight markets that move in both windows are told once, whichever six are shown.
    same = {}
    for i, row in enumerate(rows[:8]):
        now = round(0.40 + 0.01 * i, 2)
        row["outcomes"] = [answer(row["id"] * 10, row["id"], p=now)]
        older = round(0.16 + 0.02 * i, 2)
        same[row["id"] * 10] = [
            reading(h / 2, older if h > 17 else 0.30 if h > 6 else now)
            for h in range(60, -1, -1)
        ]
    largest = [
        {m.market_id for m in run(rows[:8], same, window_hours=hours).ripples[0].movers}
        for hours in (6, 24)
    ]
    assert largest[0] != largest[1]
    assert told(all_windows(rows[:8], same)) == [("6h", "entity", 8)]


def test_a_twin_that_only_one_window_can_read_does_not_repeat_the_ripple():
    """The first market was listed five hours ago, so only its twin has six hours."""

    def quarter_hours(
        before: float, after: float, at: float, **over: Any
    ) -> list[dict]:
        since = over.pop("since", 40)
        return [
            reading(q / 4, before if q / 4 > at else after, **over)
            for q in range(since * 4)
        ]

    rows = [market(1, TITLE, 0.19), market(2, TITLE, 0.19, **POLY), partner()[0]]
    readings = {
        10: quarter_hours(0.12, 0.19, 0.6, since=5),
        20: quarter_hours(0.12, 0.19, 2, bookmaker="polymarket"),
        900: quarter_hours(0.22, 0.31, 0.6),
    }
    assert told(all_windows(rows, readings)) == [("1h", "entity", 2)]


def test_refusals_say_which_window_they_belong_to():
    result = all_windows([market(1, TITLE, 0.19)], {10: steady_move(0.12, 0.19)})
    assert result.refusals["6h:one_mover"] == 1
    assert "1h:one_mover" not in result.refusals


# ── robustness ─────────────────────────────────────────────────────────────


class Hostile(dict):
    def get(self, *_args: Any) -> Any:
        raise ValueError("no")


def malformed_rows() -> list[Any]:
    good = market(50, "Celtics mascot", 0.30)
    leg = good["outcomes"][0]
    return [
        None,
        7,
        "row",
        {},
        {**good, "id": True},
        {**good, "id": "50"},
        {**good, "id": -1},
        {**good, "outcomes": None},
        {**good, "outcomes": []},
        {**good, "outcomes": "Yes"},
        {**good, "market_metadata": [1]},
        {**good, "id": 51, "outcomes": [None, 5, {**leg, "id": None, "market_id": 51}]},
        {**good, "id": 52, "outcomes": [{**leg, "market_id": 999}]},
        {**good, "id": 53, "outcomes": [{**leg, "market_id": 53, "name": None}]},
        {**good, "id": 54, "market_metadata": Hostile()},
        {**good, "id": 55, "source": ["kalshi"]},
        {**good, "id": 56, "group_id": {"a": 1}, "volume_24h": "lots"},
    ]


def test_malformed_markets_are_counted_and_healthy_ones_survive():
    other, more = partner()
    healthy = [market(1, TITLE, 0.19), other]
    readings = {10: steady_move(0.12, 0.19), **more}
    clean = run(healthy, readings)
    rows = malformed_rows()
    dirty = run([*rows[:9], healthy[0], *rows[9:], healthy[1]], readings)
    assert dirty.ripples == clean.ripples
    assert dirty.refusals[Refusal.MALFORMED.value] >= 12


@pytest.mark.parametrize("broken", [None, "abc", 5, {}, [None, 3, "x"], [{}]])
def test_malformed_readings_refuse_only_their_own_leg(broken):
    result = with_partner(broken)
    assert_refused(result, Refusal.NO_READINGS)
    rows = [market(1, TITLE, 0.19), *many(2)[0][1:], partner()[0]]
    readings = {10: broken, 20: steady_move(0.20, 0.32), **partner()[1]}
    assert len(run(rows, readings).ripples[0].movers) == 2


@pytest.mark.parametrize(
    "error", [TypeError, ValueError, KeyError, AttributeError, ZeroDivisionError]
)
def test_a_row_that_raises_costs_only_itself(monkeypatch, error):
    """Whatever a stored row does, the healthy ripple next to it is still told."""
    other, more = partner()
    healthy, readings = [market(1, TITLE, 0.19), other], {
        10: steady_move(0.12, 0.19),
        770: steady_move(0.30, 0.44),
        **more,
    }
    clean = run(healthy, readings)
    bad = market(77, "Celtics mascot", 0.44)
    for name in ("_order", "_stored_joins"):
        real = getattr(cu_ripples, name)

        def fails(row: Any, *rest: Any, real: Any = real) -> Any:
            if row["id"] == 77:
                raise error("unforeseen")
            return real(row, *rest)

        with monkeypatch.context() as patched:
            patched.setattr(cu_ripples, name, fails)
            result = run([bad, *healthy], readings)
        assert result.ripples == clean.ripples
        assert result.refusals == {Refusal.MALFORMED.value: 1}


def test_a_subject_that_cannot_be_told_costs_only_itself(monkeypatch):
    first = group(1, (CELTICS,), [(0.2, 0.3, 3), (0.3, 0.4, 3)])
    second = group(5, (LAKERS,), [(0.2, 0.3, 3), (0.3, 0.4, 3)])
    rows, readings = first[0] + second[0], {**first[1], **second[1]}
    real = cu_ripples._sentence

    def fails(anchor: Any, *rest: Any) -> str:
        if anchor.id == str(CELTICS):
            raise UnicodeEncodeError("utf-8", "", 0, 1, "unforeseen")
        return real(anchor, *rest)

    monkeypatch.setattr(cu_ripples, "_sentence", fails)
    result = run(rows, readings)
    assert [r.anchor_entity.id for r in result.ripples] == [str(LAKERS)]
    assert result.refusals == {Refusal.BROKEN_SUBJECT.value: 1}


@pytest.mark.parametrize("key", ["story_key", "story_cluster_id", "competition_key"])
def test_an_id_with_a_broken_character_is_no_anchor(key):
    """Half of a pair of code units can be neither hashed nor sent to a page."""
    other, more = partner()
    side = {"links": None, "meta": {key: "a\ud83d_trade"}}
    rows = [
        market(1, TITLE, 0.19),
        other,
        market(61, "Alpha wins", 0.19, **side),
        market(62, "Beta hosts", 0.44, **side),
    ]
    readings = {
        10: steady_move(0.12, 0.19),
        610: steady_move(0.12, 0.19),
        620: steady_move(0.30, 0.44),
        **more,
    }
    result = run(rows, readings)
    assert [m.market_id for m in result.ripples[0].movers] == [90, 1]
    assert result.refusals == {Refusal.NO_ANCHOR.value: 2}


@pytest.mark.parametrize(
    "crowd, claimed",
    [
        ("Celtics {word} blue train", 4096),  # most words are shared
        ("Will {word} fire the coach?", 4096),
        ("Will the Celtics fire the coach?", 1),
    ],
)
@pytest.mark.parametrize("sources", [("kalshi",), ("kalshi", "polymarket")])
def test_thousands_of_alike_titles_take_seconds(crowd, claimed, sources):
    rows, readings = [], {}
    for mid in range(1, 4097):
        word = "".join(chr(97 + mid // 26**place % 26) for place in range(3))
        source = sources[mid % len(sources)]
        rows.append(market(mid, crowd.format(word=f"q{word}"), 0.30, source=source))
        readings[mid * 10] = steady_move(0.20, 0.30, bookmaker=source)[::4]
    started = time.process_time()
    result = run(rows, readings)
    assert time.process_time() - started < TIME_LIMIT
    if claimed == 1:
        assert_refused(result, Refusal.ONE_CLAIM)
    else:
        (ripple,) = result.ripples
        assert ripple.more_markets == claimed // len(sources) - 6


def test_one_id_on_two_markets_or_two_answers_is_refused():
    other, more = partner()
    twice = [market(1, TITLE, 0.19), market(1, "Celtics coach", 0.19), other]
    readings = {10: steady_move(0.12, 0.19), **more}
    assert_refused(run(twice, readings), Refusal.DUPLICATE_ID)
    shared = [
        market(1, TITLE, 0.19),
        market(2, "Celtics coach", answers=[answer(10, 2, p=0.19)]),
        other,
    ]
    assert_refused(run(shared, readings), Refusal.DUPLICATE_ID)


def test_inputs_are_never_changed():
    rows, readings = many(9)
    before = copy.deepcopy((rows, readings, ENTITIES))
    run(rows, readings)
    all_windows(rows, readings)
    assert (rows, readings, ENTITIES) == before


def test_any_order_of_the_same_input_gives_the_same_bytes():
    rows, readings = many(9)
    rows += [market(40, "Celtics anthem news", 0.33, source="polymarket")]
    readings[400] = steady_move(0.21, 0.33, bookmaker="polymarket")
    expected = json.dumps(all_windows(rows, readings).to_dict())
    rng = random.Random(17)
    for _ in range(12):
        mixed = [{**r, "outcomes": rng.sample(r["outcomes"], 1)} for r in rows]
        rng.shuffle(mixed)
        keys = rng.sample(sorted(readings), len(readings))
        shuffled = {k: rng.sample(readings[k], len(readings[k])) for k in keys}
        assert json.dumps(all_windows(mixed, shuffled).to_dict()) == expected


def test_the_order_of_sets_never_reaches_the_output():
    """Python shuffles sets of text from one process to the next, by this seed."""
    script = (
        "import json, test_cu_ripples as t;"
        "rows, readings = t.many(9);"
        "print(json.dumps(t.all_windows(rows, readings).to_dict()))"
    )
    here = Path(__file__).resolve().parent
    outputs = {
        subprocess.run(
            [sys.executable, "-c", script],
            cwd=here,
            env={
                **os.environ,
                "PYTHONHASHSEED": seed,
                "PYTHONPATH": f"{here.parent}{os.pathsep}{here}",
            },
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
        for seed in ("1", "2", "3")
    }
    assert len(outputs) == 1
    assert b"Nine markets about the Boston Celtics" in outputs.pop()


def test_the_result_is_frozen_and_json_safe():
    result = with_partner(steady_move(0.12, 0.19))
    (ripple,) = result.ripples
    assert isinstance(ripple, MarketRipple)
    with pytest.raises(FrozenInstanceError):
        ripple.summary = "x"  # type: ignore[misc]
    assert not hasattr(ripple, "__dict__")
    body = json.loads(json.dumps(result.to_dict()))
    first = body["ripples"][0]
    lead = first["lead_mover"]
    assert lead["cutoff_pct"] + lead["delta_pts"] == lead["now_pct"]
    assert first["as_of"] == "2024-07-15T12:00:00+00:00"


def test_nothing_in_means_nothing_out():
    assert run([], {}).to_dict() == {"ripples": [], "refusals": {}}
    assert detect_ripples_all_windows([], {}, now=NOW).ripples == ()


def test_story_anchors_need_no_entities():
    side = {"links": None, "meta": {"story_key": "story:a"}}
    rows = [
        market(1, "Will Alpha win the cup?", 0.19, **side),
        market(2, "Will Beta host the gala?", 0.44, **side),
    ]
    readings = {10: steady_move(0.12, 0.19), 20: steady_move(0.30, 0.44)}
    assert detect_ripples(rows, readings, now=NOW, window_hours=6).ripples


@pytest.mark.parametrize(
    "over",
    [
        {"now": datetime(2024, 7, 15)},
        {"now": None},
        {"window_hours": 2},
        {"window_hours": True},
        {"window_hours": 6.0},
        {"readings": []},
        {"entities": []},
    ],
)
def test_a_wrong_call_is_an_error_and_not_an_empty_answer(over):
    args: dict[str, Any] = {"readings": {}, "now": NOW, "window_hours": 6, **over}
    with pytest.raises((TypeError, ValueError)):
        detect_ripples([], args.pop("readings"), **args)


@pytest.mark.parametrize(
    "over",
    [
        {"min_movers": 1},
        {"max_movers": 7},
        {"max_movers": 1},
        {"min_move_points": 0},
        {"windows": ()},
    ],
)
def test_a_policy_cannot_undo_the_shape_of_a_ripple(over):
    with pytest.raises(ValueError):
        RipplePolicy(**over)


# ── the module itself ──────────────────────────────────────────────────────


def test_the_module_is_a_leaf_and_never_reads_a_clock():
    source = Path(cu_ripples.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }
    assert not [
        name
        for name in imported
        if name
        and re.match(
            r"app\.(routes|tasks|models|services)|app\.utils\.(container|grouping)"
            r"|app\.utils\.(biggest_movers|big_movers|long_shot|concept_movement)",
            name,
        )
    ]
    calls = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert calls.isdisjoint({"now", "utcnow", "today", "time", "monotonic"})


def test_a_full_catalog_takes_seconds():
    """4,096 markets, 24,576 answers and 50 readings of each, all about one subject.

    One answer in ten moves, so thousands of movers meet under a single subject. Work
    that compared each with every other would take minutes.
    """
    levels = [(0.20, 0.20)] * 9 + [(0.20, 0.30)]
    histories = {
        source: [steady_move(*pair, bookmaker=source)[-50:] for pair in levels]
        for source in ("kalshi", "polymarket")
    }
    rows, readings = [], {}
    for mid in range(1, 4097):
        source = "kalshi" if mid % 2 else "polymarket"
        legs = []
        for i in range(6):
            step = (mid * 7 + i) % 10
            legs.append(answer(mid * 10 + i, mid, f"Side {i}", levels[step][1]))
            readings[mid * 10 + i] = histories[source][step]
        word = "".join(chr(97 + mid // 26**place % 26) for place in range(3))
        rows.append(
            market(
                mid,
                f"Celtics item{word} news",
                answers=legs,
                source=source,
                mutually_exclusive=False,
            )
        )
    assert all(len(points) == 50 for points in readings.values())
    started = time.process_time()
    result = run(rows, readings)
    spent = time.process_time() - started
    # Two venues at one level may be one claim, so only one venue's markets are counted.
    (ripple,) = result.ripples
    assert {m.market_id % 2 for m in ripple.movers} == {1}
    assert ripple.more_markets > 1200
    assert spent < TIME_LIMIT, spent
