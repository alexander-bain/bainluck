"""State and edge-case matrix for Diverging Twins and Biggest Riser (offline prototype).

Every market, contender and contest here is invented, and every date is in the past. The
matrix was written before the module. Each row breaks one thing about a pair of histories
that otherwise makes a card, and names the reason the card must be refused for.
"""

from __future__ import annotations

import ast
import json
import re
import time
import zlib
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from itertools import count
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.models.models import FuturesMarket, FuturesOutcome
from app.utils import guess_movement_card_kinds as kinds
from app.utils.derived_cu_field import listing_key
from app.utils.folded_futures_snapshots import FoldedSnapshotPoint
from app.utils.futures_verified_title import NFL_TITLE
from app.utils.guess_rodeo_rules import _COPY_BAN_PATTERNS, has_banned_market_language
from tests.lib_movement_cards import printed_on

BACKEND = Path(__file__).resolve().parents[1]
PT = ZoneInfo("America/Los_Angeles")
DAY = date(2025, 10, 1)
DAILY = kinds.daily_clock(DAY)
RODEO = kinds.rodeo_clock(datetime(2025, 10, 1, 19, 20, tzinfo=timezone.utc))
HOUR = timedelta(hours=1)
AT_NINE = DAILY.as_of + 9 * HOUR
COMETS = "Cedar Bay Comets"

#: Percent a month ago, a week ago and now. The first two options are the brief's example.
PELL = {
    "Harbor Seals": (12, 20, 44),
    "Bayview Owls": (25, 21, 9),
    "Cedar Bay Comets": (33, 30, 27),
    "Port City Herons": (20, 19, 13),
    "Willow Foxes": (10, 10, 7),
}
LARKSPUR = {
    "Paper Lanterns": (30, 20, 8),
    "The Quiet Orchard": (10, 22, 41),
    "Salt and Cedar": (40, 38, 33),
    "Night Ferry": (20, 20, 18),
}
_ids = count(1)


@pytest.fixture(autouse=True)
def _the_same_ids(monkeypatch):
    """The places of a card's options come from ids, so no test may depend on the ones before it."""
    monkeypatch.setitem(globals(), "_ids", count(1))


def _percent(path, days_ago: float) -> float:
    """A month-old price, a climb to last week's, a week at that price, then today's."""
    month, week, now = path
    if days_ago >= 20:
        return month
    if days_ago > 12:
        return week + (month - week) * (days_ago - 12) / 8
    if days_ago >= 5:
        return week
    if days_ago > 2:
        return now + (week - now) * (days_ago - 2) / 3
    return now


def _hours(days: int):
    """Two-hourly readings near each end of a window, eight-hourly ones between."""
    for hour in range(1, days * 24 + 10, 2):
        if any(abs(hour - end * 24) <= 9 for end in (0, 7, 30)) or hour % 8 == 1:
            yield hour


def _history(
    options,
    *,
    title="2026 Pell Cup Winner",
    clock=DAILY,
    days=9,
    source="kalshi",
    spread=0.02,
    exclusive=True,
    category="sports",
    **market,
) -> kinds.MarketHistory:
    """One market and its recorded prices, as the two-hour poll would have left them."""
    market_id = next(_ids)
    outcomes, rows = [], []
    for place, (name, path) in enumerate(options.items()):
        oid, now, changed = market_id * 100 + place, path[2] / 100, 24 * 90
        for hour in _hours(days):
            p = _percent(path, hour / 24) / 100
            if p == now:
                changed = hour
            rows.append(
                FoldedSnapshotPoint(
                    id=next(_ids),
                    outcome_id=oid,
                    bookmaker=source,
                    probability=p,
                    captured_at=clock.as_of - timedelta(hours=hour),
                    yes_bid=round(p - spread / 2, 4),
                    yes_ask=round(p + spread / 2, 4),
                    last_price=round(p, 2),
                )
            )
        outcomes.append(
            FuturesOutcome(
                id=oid,
                market_id=market_id,
                external_id=f"LEG-{oid}",
                name=name,
                current_probability=now,
                current_yes_bid=round(now - spread / 2, 4),
                current_yes_ask=round(now + spread / 2, 4),
                opening_captured_at=clock.as_of - timedelta(days=90),
                last_updated=clock.as_of - HOUR,
                price_changed_at=clock.as_of - changed * HOUR,
                is_winner=None,
                volume_24h=5000,
                volume_24h_at=clock.as_of - HOUR,
            )
        )
    fields = {
        "source": source,
        "external_id": f"EVENT-{market_id}",
        "name": title,
        "category": category,
        "status": "open",
        "mutually_exclusive": exclusive,
        "market_metadata": {},
        "created_at": clock.as_of - timedelta(days=90),
        "resolution_date": clock.as_of + timedelta(days=60),
        "settled_at": None,
        **market,
    }
    row = FuturesMarket(id=market_id, outcomes=outcomes, **fields)
    return kinds.MarketHistory(market=row, rows=tuple(rows))


def _filed_under(topic, version=2):
    """What the app's Content Understanding stores with a market."""
    return {"discover_llm": {"schema_version": version, "topic": topic}}


def _oid(history, name: str) -> int:
    return next(o.id for o in history.market.outcomes if o.name == name)


def _outcome(history, name: str):
    return next(o for o in history.market.outcomes if o.name == name)


def _rows(history, change):
    """The same history with every row passed through ``change``; ``None`` drops a row."""
    kept = [change(replace(row)) for row in history.rows]
    return replace(history, rows=tuple(r for r in kept if r is not None))


def _read_again(history, times, prices):
    """The whole field read again at these moments, and what its rows say after the last of them."""
    outcomes, times = history.market.outcomes, sorted(times)
    fresh = tuple(
        FoldedSnapshotPoint(
            id=next(_ids),
            outcome_id=o.id,
            bookmaker="kalshi",
            probability=p,
            captured_at=at,
            yes_bid=p - 0.01,
            yes_ask=p + 0.01,
            last_price=p,
        )
        for at in times
        for o, p in zip(outcomes, prices)
        if p is not None
    )
    for o, p in zip(outcomes, prices):
        if times[-1] > o.last_updated and p is not None:
            if o.current_probability != p:
                o.price_changed_at = times[0]
            o.current_probability, o.last_updated = p, times[-1]
            o.current_yes_bid, o.current_yes_ask = p - 0.01, p + 0.01
    return replace(history, rows=history.rows + fresh)


def _eight_hours_later(history, prices):
    """A Rodeo bank's next refresh, after four more polls."""
    times = [RODEO.as_of + hour * HOUR for hour in (1, 3, 5, 7)]
    later = kinds.rodeo_clock(RODEO.as_of + 8 * HOUR)
    return _read_again(history, times, prices), later


def _run(*histories, clock=DAILY, kind=None, windows=(7,)):
    wanted = (kind,) if kind else (kinds.TWINS, kinds.RISER)
    return kinds.movement_cards(histories, clock, kinds=wanted, windows=windows)


def _only(run, kind):
    cards = [c for c in run.cards if c["kind"] == kind]
    assert len(cards) == 1, (run.refusals, [c["kind"] for c in run.cards])
    return cards[0]


def _text(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _text(v)]
    if isinstance(value, (list, tuple)):
        return [t for v in value for t in _text(v)]
    return []


# --- what a player sees -------------------------------------------------------------


def test_twins_in_one_field_read_like_the_brief():
    """Two contenders near 20% a week ago. One is at 44% now and the other at 9%."""
    history = _history(PELL)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)

    front = card["front"]
    assert front["prompt"] == "Which one surged?"
    assert front["context"] == "A week ago, both were around 20%."
    assert front["stamp"] == "As of Wed Oct 1, 12:00 AM PT"
    assert {(o["label"], o["line"]) for o in front["options"]} == {
        ("Harbor Seals", "to win the 2026 Pell Cup"),
        ("Bayview Owls", "to win the 2026 Pell Cup"),
    }

    reveal = card["reveal"]
    paths = {row["label"]: row["text"] for row in reveal["rows"]}
    assert paths == {"Harbor Seals": "20% → 44%", "Bayview Owls": "21% → 9%"}
    answer = next(o for o in front["options"] if o["key"] == reveal["answer"])
    assert answer["label"] == "Harbor Seals"
    assert reveal["headline"] == "Harbor Seals surged."
    assert reveal["detail"] == (
        "Harbor Seals went from 20% to 44% in 7 days. Bayview Owls went from 21% to 9%."
    )
    assert card["pairing"] == "same_field"


def test_twins_can_come_from_two_worlds():
    """A cup contender and a film, both near 20% last week, that went opposite ways."""
    cup = _history(
        {
            "Harbor Seals": (12, 20, 44),
            "Cedar Bay Comets": (50, 45, 30),
            "Willow Foxes": (38, 35, 26),
        }
    )
    film = _history(
        {
            "Paper Lanterns": (30, 21, 9),
            "Salt and Cedar": (40, 44, 51),
            "Night Ferry": (30, 35, 40),
        },
        title="2026 Larkspur Prize Winner",
        category="entertainment",
    )
    card = _only(_run(cup, film, kind=kinds.TWINS), kinds.TWINS)
    assert card["pairing"] == "cross_world"
    assert {(o["label"], o["line"]) for o in card["front"]["options"]} == {
        ("Harbor Seals", "to win the 2026 Pell Cup"),
        ("Paper Lanterns", "to win the 2026 Larkspur Prize"),
    }
    assert {row["text"] for row in card["reveal"]["rows"]} == {"20% → 44%", "21% → 9%"}


@pytest.mark.parametrize(
    "stored, world",
    [
        ({"market_metadata": _filed_under("entertainment")}, "screen"),
        ({"market_metadata": _filed_under("tech", version=1)}, "tech"),
        ({"market_metadata": _filed_under("a word that nobody knows")}, None),
        ({"llm_sport_category": "hockey", "category": "politics"}, "sports"),
        ({"llm_sport_category": "other", "category": "culture"}, "screen"),
        ({"llm_sport_category": "other", "category": "other"}, None),
        ({"category": "politics"}, "world"),
        ({"category": None}, None),
    ],
)
def test_a_market_s_world_is_what_content_understanding_says(stored, world):
    """And its category, where nothing is stored of it. The fixture's own one is "sports"."""
    assert kinds.world_of(_history(PELL, **stored).market) == world


def test_a_market_of_no_known_world_is_compared_with_no_other():
    """Its own field still makes a card, and the run says what is missing."""
    halves = [
        _history(
            {"Harbor Seals": (12, 20, 44), "Cedar Bay Comets": (88, 80, 56)}, category="other"
        ),
        _history(
            {"Paper Lanterns": (30, 21, 9), "Salt and Cedar": (70, 79, 91)},
            title="2026 Larkspur Prize Winner",
            category="entertainment",
        ),
    ]
    run = _run(*halves, kind=kinds.TWINS)
    assert (run.cards, run.refusals["world_unknown"]) == ((), 1)
    halves[0].market.market_metadata = _filed_under("sports")
    run = _run(*halves, kind=kinds.TWINS)
    assert {card["pairing"] for card in run.cards} == {"cross_world"}
    assert "world_unknown" not in run.refusals
    unfiled = _run(_history(PELL, category="other"), kind=kinds.TWINS)
    assert [card["pairing"] for card in unfiled.cards] == ["same_field"]


def test_riser_over_seven_days_offers_four_contenders():
    card = _only(_run(_history(PELL), kind=kinds.RISER), kinds.RISER)
    front, reveal = card["front"], card["reveal"]
    assert front["prompt"] == "Whose chance climbed the most over the last 7 days?"
    assert front["context"] == "Each is a contender to win the 2026 Pell Cup."
    assert len(front["options"]) == 4
    assert reveal["headline"] == "Harbor Seals climbed the most, up 24 points."
    assert [row["label"] for row in reveal["rows"]][0] == "Harbor Seals"
    moves = [row["move"] for row in reveal["rows"]]
    assert moves == sorted(moves, reverse=True)
    assert moves[0] - moves[1] >= 5


def test_riser_over_thirty_days_uses_the_month_old_reading():
    card = _only(_run(_history(PELL, days=32), kind=kinds.RISER, windows=(30,)), kinds.RISER)
    assert card["front"]["prompt"] == "Whose chance climbed the most over the last 30 days?"
    top = card["reveal"]["rows"][0]
    assert (top["label"], top["text"], top["move"]) == ("Harbor Seals", "12% → 44%", 32)


def test_riser_with_three_open_contenders_has_three_options():
    field = {
        "Harbor Seals": (12, 20, 44),
        "Cedar Bay Comets": (50, 45, 30),
        "Willow Foxes": (38, 35, 26),
    }
    card = _only(_run(_history(field), kind=kinds.RISER), kinds.RISER)
    assert len(card["front"]["options"]) == 3


def test_riser_can_gather_one_world_from_several_contests():
    """No single field has three comparable contenders, so the options name their contests."""

    def duel(title, a, b):
        return _history({a[0]: a[1], b[0]: b[1], "Lowland Terns": (4, 4, 4)}, title=title)

    run = _run(
        duel(
            "2026 Pell Cup Winner", ("Harbor Seals", (20, 20, 36)), ("Bayview Owls", (76, 76, 60))
        ),
        duel(
            "2026 Rowan Shield Winner",
            ("Quarry Larks", (22, 22, 25)),
            ("Ferry Wolves", (74, 74, 71)),
        ),
        duel(
            "2026 Alder Trophy Winner",
            ("Marsh Kites", (18, 18, 14)),
            ("Ridge Otters", (78, 78, 82)),
        ),
        kind=kinds.RISER,
    )
    gathered = [c for c in run.cards if c["pairing"] == "same_world"]
    assert len(gathered) == 1, run.refusals
    lines = [o["line"] for o in gathered[0]["front"]["options"]]
    assert len(set(lines)) == len(lines) >= 3
    assert gathered[0]["front"]["context"] is None


def test_a_title_no_rule_can_restate_is_printed_as_the_market_wrote_it():
    card = _only(_run(_history(PELL, title="Lakeside Golden Boot"), kind=kinds.TWINS), kinds.TWINS)
    assert {o["line"] for o in card["front"]["options"]} == {"Lakeside Golden Boot"}
    card = _only(_run(_history(PELL, title="Lakeside Golden Boot"), kind=kinds.RISER), kinds.RISER)
    assert card["front"]["context"] == "Lakeside Golden Boot"


@pytest.mark.parametrize(
    "title, line",
    [
        ("Which teams will make the Lowland Playoffs?", "to make the Lowland Playoffs"),
        ("Who will advance to the Pell Cup Final?", "to advance to the Pell Cup Final"),
        ("Which old mill towns will host the Pell Cup?", "to host the Pell Cup"),
    ],
)
def test_a_title_that_asks_who_gets_in_says_what_each_is_up_for(title, line):
    run = _run(_history(PELL, title=title), kind=kinds.RISER)
    front = _only(run, kinds.RISER)["front"]
    assert front["context"] == f"Each is a contender {line}."


@pytest.mark.parametrize(
    "title, context",
    [
        ("Pell City Mayor winner?", "Pell City Mayor winner"),
        ("2026\u201327 Pell Cup Winner", "Each is a contender to win the 2026-27 Pell Cup."),
        ("Pell Globe: Best Film \u2013 Drama", "Pell Globe: Best Film - Drama"),
    ],
)
def test_a_mark_or_a_long_dash_costs_a_title_nothing(title, context):
    run = _run(_history(PELL, title=title), kind=kinds.RISER)
    assert _only(run, kinds.RISER)["front"]["context"] == context


@pytest.mark.parametrize(
    "word",
    (
        "who whose whom what which how when where why if or by will would can could shall should"
        " am are is was were do does did has have had"
    ).split(),
)
def test_a_title_that_asks_something_has_no_line(word):
    """Without its mark it would be printed as if it were so."""
    assert kinds._line_for("Pell Cup the Seals play?") == "Pell Cup the Seals play"
    assert kinds._line_for(f"Pell Cup {word} the Seals play?") is None


def test_a_club_and_its_cup_can_be_called_after_an_office():
    """Outside of sports a senator is a subject that the games never deal."""
    others = {n: p for n, p in PELL.items() if n != "Harbor Seals"}
    field = {"Port Ellery Senators": PELL["Harbor Seals"], **others}
    run = _run(_history(field, title="2026 Governors Cup Winner"), kind=kinds.TWINS)
    headline = _only(run, kinds.TWINS)["reveal"]["headline"]
    assert headline == "Port Ellery Senators surged."


# --- the two games' clocks -----------------------------------------------------------


@pytest.mark.parametrize(
    "day, then_utc_hour, now_utc_hour",
    [
        (date(2026, 10, 1), 7, 7),  # summer time at both ends
        (date(2026, 3, 11), 8, 7),  # the clocks went forward in between
        (date(2025, 11, 5), 7, 8),  # the clocks went back in between
        (date(2026, 3, 8), 8, 8),  # a day of 23 hours
        (date(2026, 11, 1), 7, 7),  # a day of 25 hours
    ],
)
def test_a_daily_card_reads_both_ends_at_midnight_pacific(day, then_utc_hour, now_utc_hour):
    clock = kinds.daily_clock(day)
    for at, hour in ((clock.as_of, now_utc_hour), (clock.baseline(7), then_utc_hour)):
        local = at.astimezone(PT)
        assert (local.hour, local.minute) == (0, 0)
        assert at.hour == hour
    assert clock.baseline(7).astimezone(PT).date() == day - timedelta(days=7)
    assert clock.stamp.endswith("12:00 AM PT")
    assert clock.good_until.astimezone(PT).date() == day + timedelta(days=1)
    assert clock.good_until.astimezone(PT).hour == 0


def test_a_daily_card_is_the_same_whenever_the_day_is_first_opened():
    """The day freezes on its first read, hours after midnight. The card still says midnight, when
    the Seals were far above what anybody asks for them now."""
    history = _history(PELL)
    frozen = _run(history).cards
    polls = [DAILY.as_of + hour * HOUR for hour in (1, 3, 9)]
    assert _run(_read_again(history, polls, [0.20] * 5)).cards == frozen != ()


@pytest.mark.parametrize("name", ["Harbor Seals", "Bayview Owls", "Willow Foxes"])
def test_a_daily_card_does_not_know_what_happened_before_it_was_opened(name):
    """By noon one contender has lost its bid and its price. At midnight it had both."""
    history, noon = _history(PELL), DAILY.as_of + 12 * HOUR
    frozen = _run(history).cards
    opened = _recast(
        _written(history, noon), name, [-11], probability=0.70, yes_bid=0.69, yes_ask=0.71
    )
    _with_option(
        opened,
        name,
        current_probability=None,
        current_yes_bid=0.0,
        current_yes_ask=0.99,
        price_changed_at=noon,
    )
    assert _run(opened).cards == frozen != ()


@pytest.mark.parametrize("days", [0, 1, 7, 30])
def test_a_daily_card_can_be_proved_again_days_later(days):
    """Nobody has bid on the Foxes since before the week, so no row says when they were last read.
    The stamp of this morning makes the others, last read at midnight, no older than they were.
    """
    history = _without_a_price(_history(PELL), "Willow Foxes", 240)
    card = _only(_run(_written(history, DAILY.as_of + HOUR / 12)), kinds.TWINS)
    later = _written(history, DAILY.as_of + timedelta(days=days, hours=9))
    assert kinds.card_faults(card, [later], DAILY) == []


def test_a_daily_card_waits_for_its_midnight():
    """Tomorrow's Daily is written in the evening before. Nobody knows its midnight's prices then."""
    evening = datetime(2025, 10, 1, 5, 42, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="after its midnight"):
        kinds.daily_clock(DAY, now=evening)
    midnight = datetime(2025, 10, 1, 7, tzinfo=timezone.utc)
    assert kinds.daily_clock(DAY, now=midnight) == DAILY
    with pytest.raises(ValueError, match="after its midnight"):
        kinds.daily_clock(date(9999, 1, 1))  # from today's own clock


def test_a_reading_from_after_midnight_never_proves_a_daily_card():
    """Without the readings before midnight there is no card, whatever came after."""
    history = _rows(_history(PELL), lambda r: r if r.captured_at < DAILY.as_of - 7 * HOUR else None)
    after = tuple(
        FoldedSnapshotPoint(
            id=next(_ids),
            outcome_id=o.id,
            bookmaker="kalshi",
            probability=float(o.current_probability),
            captured_at=DAILY.as_of + h * HOUR,
            yes_bid=float(o.current_yes_bid),
            yes_ask=float(o.current_yes_ask),
            last_price=None,
        )
        for h in (1, 2, 3)
        for o in history.market.outcomes
    )
    run = _run(replace(history, rows=history.rows + after))
    assert run.cards == ()
    assert run.refusals["no_recent_reading"]


def test_a_rodeo_card_is_stamped_with_its_refresh_and_expires():
    card = _only(_run(_history(PELL, clock=RODEO), clock=RODEO, kind=kinds.TWINS), kinds.TWINS)
    assert card["front"]["stamp"] == "As of Wed Oct 1, 12:20 PM PT"
    assert card["good_until"] == (RODEO.as_of + timedelta(hours=24)).isoformat()


def test_a_rodeo_refresh_reads_both_ends_again_and_keeps_the_card():
    history = _history(PELL, clock=RODEO)
    card = _only(_run(history, clock=RODEO, kind=kinds.TWINS), kinds.TWINS)
    later = kinds.rodeo_clock(RODEO.as_of + 4 * HOUR)
    fresh = tuple(
        FoldedSnapshotPoint(
            id=next(_ids),
            outcome_id=o.id,
            bookmaker="kalshi",
            probability=p,
            captured_at=RODEO.as_of + h * HOUR,
            yes_bid=p - 0.01,
            yes_ask=p + 0.01,
            last_price=p,
        )
        for h in (1, 3)
        for o, p in zip(history.market.outcomes, (0.46, 0.09, 0.26, 0.12, 0.07))
    )
    for outcome, p in zip(history.market.outcomes, (0.46, 0.09, 0.26, 0.12, 0.07)):
        outcome.current_probability, outcome.last_updated = p, later.as_of - HOUR
        outcome.current_yes_bid, outcome.current_yes_ask = p - 0.01, p + 0.01
    kept, reason = kinds.refresh_card(card, [replace(history, rows=history.rows + fresh)], later)
    assert reason is None
    assert kept["card_id"] == card["card_id"]
    assert kept["front"]["stamp"] == "As of Wed Oct 1, 4:20 PM PT"
    assert {r["text"] for r in kept["reveal"]["rows"]} == {"20% → 46%", "21% → 9%"}


@pytest.mark.parametrize(
    "seals, owls, expected", [(0.25, 0.28, "rise_too_small"), (0.09, 0.44, "answer_changed")]
)
def test_a_rodeo_card_is_retired_when_the_week_moves_on(seals, owls, expected):
    history = _history(PELL, clock=RODEO)
    card = _only(_run(history, clock=RODEO, kind=kinds.TWINS), kinds.TWINS)
    again, later = _eight_hours_later(history, (seals, owls, 0.27, 0.13, 0.07))
    assert kinds.refresh_card(card, [again], later) == (None, expected)


@pytest.mark.parametrize(
    "prices, reason",
    [
        ((0.20, 0.40, 0.22, 0.11, 0.07), "answer_changed"),
        # The Foxes are not among its four options.
        ((0.30, 0.09, 0.15, 0.06, 0.40), "bigger_climb_left_out"),
    ],
)
def test_a_riser_is_retired_when_somebody_else_climbed_the_most(prices, reason):
    history = _history(PELL, clock=RODEO)
    card = _only(_run(history, clock=RODEO, kind=kinds.RISER), kinds.RISER)
    assert "Willow Foxes" not in {o["label"] for o in card["front"]["options"]}
    again, later = _eight_hours_later(history, prices)
    assert kinds.refresh_card(card, [again], later) == (None, reason)


def test_the_same_options_dealt_again_are_another_card():
    """A player may have answered the old one, and now another answer is right."""
    history = _history(PELL, clock=RODEO)
    old = _only(_run(history, clock=RODEO, kind=kinds.RISER), kinds.RISER)
    history, later = _eight_hours_later(history, (0.20, 0.40, 0.22, 0.11, 0.07))
    new = _only(_run(history, clock=later, kind=kinds.RISER), kinds.RISER)
    options = [{o["label"] for o in card["front"]["options"]} for card in (old, new)]
    assert options[0] == options[1]
    assert old["reveal"]["headline"].startswith("Harbor Seals climbed the most")
    assert new["reveal"]["headline"].startswith("Bayview Owls climbed the most")
    assert old["card_id"] != new["card_id"]


def test_a_card_says_when_it_was_dealt():
    history = _history(PELL, clock=RODEO)
    card = _only(_run(history, clock=RODEO, kind=kinds.TWINS), kinds.TWINS)
    assert card["dealt_at"] == RODEO.as_of.isoformat()
    again, later = _eight_hours_later(history, (0.46, 0.09, 0.26, 0.12, 0.07))
    kept, _ = kinds.refresh_card(card, [again], later)
    assert kept["dealt_at"] == card["dealt_at"]
    assert kept["as_of"] == later.as_of.isoformat()

    tomorrow = (later.as_of + 24 * HOUR).isoformat()
    assert kinds.card_faults({**kept, "dealt_at": tomorrow}, [again], later) == [
        "dealt_at_another_time"
    ]
    assert kinds.card_faults({**kept, "dealt_at": kept["as_of"]}, [again], later)
    daily = _history(PELL)
    card = _only(_run(daily, kind=kinds.TWINS), kinds.TWINS)
    earlier = (DAILY.as_of - 24 * HOUR).isoformat()
    assert kinds.card_faults({**card, "dealt_at": earlier}, [daily], DAILY) == [
        "dealt_at_another_time"
    ]


def test_a_time_without_a_zone_is_utc_on_every_computer(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    try:
        assert kinds.rodeo_clock(datetime(2025, 10, 1, 19, 20)) == RODEO
        assert kinds.daily_clock(DAY, datetime(2025, 10, 1, 7)) == DAILY
    finally:
        monkeypatch.undo()
        time.tzset()


def test_every_daily_edition_has_cards_of_its_own(monkeypatch):
    ids = []
    for clock in (DAILY, kinds.daily_clock(DAY + timedelta(days=1))):
        monkeypatch.setitem(globals(), "_ids", count(1))  # the same contenders
        run = _run(_history(PELL, clock=clock), clock=clock, kind=kinds.TWINS)
        ids.append(_only(run, kinds.TWINS)["card_id"])
    assert ids[0] != ids[1]


def test_a_card_of_several_contests_is_retired_when_one_is_of_another_world():
    def contest(title, *legs):
        rest = {"Lowland Terns": (4, 4, 4)}
        return _history({**dict(legs), **rest}, title=title, clock=RODEO)

    histories = [
        contest(
            "2026 Pell Cup Winner", ("Harbor Seals", (20, 20, 36)), ("Bayview Owls", (76, 76, 60))
        ),
        contest(
            "2026 Rowan Shield Winner",
            ("Quarry Larks", (22, 22, 25)),
            ("Ferry Wolves", (74, 74, 71)),
        ),
        contest(
            "2026 Alder Trophy Winner",
            ("Marsh Kites", (18, 18, 14)),
            ("Ridge Otters", (78, 78, 82)),
        ),
    ]
    card = _only(_run(*histories, clock=RODEO, kind=kinds.RISER), kinds.RISER)
    assert kinds.refresh_card(card, histories, RODEO) == (card, None)
    histories[1].market.market_metadata = _filed_under("culture")
    assert kinds.refresh_card(card, histories, RODEO) == (None, "world_unknown")
    assert "world_unknown" in kinds.card_faults(card, histories, RODEO)


def test_a_card_whose_market_cannot_be_read_any_more_is_retired():
    history = _history(PELL, clock=RODEO)
    card = _only(_run(history, clock=RODEO, kind=kinds.TWINS), kinds.TWINS)
    history.market.outcomes[0].current_yes_bid = object()
    assert kinds.refresh_card(card, [history], RODEO) == (None, "market_not_readable")
    assert kinds.refresh_card(card, [], RODEO) == (None, "market_missing")


def test_a_refresh_reads_each_market_once(monkeypatch):
    history = _history(PELL, clock=RODEO)
    card = _only(_run(history, clock=RODEO, kind=kinds.RISER), kinds.RISER)
    assert len(card["front"]["options"]) == 4
    read, seen = kinds._read, []
    monkeypatch.setattr(kinds, "_read", lambda *a: seen.append(a) or read(*a))
    assert kinds.refresh_card(card, [history], RODEO) == (card, None)
    assert len(seen) == 1


def test_a_daily_card_is_never_refreshed():
    history = _history(PELL)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    with pytest.raises(ValueError, match="frozen"):
        kinds.refresh_card(card, [history], RODEO)


# --- the state matrix: one thing wrong, one reason --------------------------------------


def _with(history, **fields):
    for name, value in fields.items():
        setattr(history.market, name, value)
    return history


def _with_option(history, name, **fields):
    for key, value in fields.items():
        setattr(_outcome(history, name), key, value)
    return history


def _second_source(history, hours, earlier=0, **fields):
    """Another source stored the Seals' price in these hours before midnight, or ``earlier``."""
    oid, when = _oid(history, "Harbor Seals"), [DAILY.as_of - h * HOUR for h in hours]
    its_rows = [
        replace(
            row,
            id=next(_ids),
            bookmaker="polymarket",
            captured_at=row.captured_at - earlier * HOUR,
            **fields,
        )
        for row in history.rows
        if row.outcome_id == oid and row.captured_at in when
    ]
    return replace(history, rows=(*history.rows, *its_rows))


def _renamed(history, old, new):
    _outcome(history, old).name = new
    return history


def _late_option(history, hours, opening):
    """A new contender that appears ``hours`` before the card, or whose opening is unknown."""
    oid = history.market.id * 100 + 90
    rows = tuple(
        FoldedSnapshotPoint(
            id=next(_ids),
            outcome_id=oid,
            bookmaker="kalshi",
            probability=0.05,
            captured_at=DAILY.as_of - timedelta(hours=h),
            yes_bid=0.04,
            yes_ask=0.06,
            last_price=0.05,
        )
        for h in range(1, hours, 2)
    )
    history.market.outcomes.append(
        FuturesOutcome(
            id=oid,
            external_id=f"LEG-{oid}",
            name="Quarry Larks",
            current_probability=0.05,
            current_yes_bid=0.04,
            current_yes_ask=0.06,
            last_updated=DAILY.as_of - HOUR,
            opening_captured_at=opening,
        )
    )
    return replace(history, rows=history.rows + rows)


def _drop(history, name, hours):
    oid = _oid(history, name)
    gone = {DAILY.as_of - timedelta(hours=h) for h in hours}
    return _rows(history, lambda r: None if r.outcome_id == oid and r.captured_at in gone else r)


def _lost(history, name, hours):
    """The polls of these hours found no price for this contender, and the one after them did again."""
    it, back = _outcome(history, name), DAILY.as_of - (min(hours) - 2) * HOUR
    it.price_changed_at = max(it.price_changed_at, back)
    return _drop(history, name, hours)


def _recast(history, name, hours, **fields):
    oid = _oid(history, name)
    at = {DAILY.as_of - timedelta(hours=h) for h in hours}

    def change(row):
        if row.outcome_id == oid and row.captured_at in at:
            for key, value in fields.items():
                setattr(row, key, value)
        return row

    return _rows(history, change)


def _bridged(history, name, readings=1):
    """One old row that the fold closed six days later, and nothing since."""
    oid = _oid(history, name)
    first = DAILY.as_of - timedelta(days=12)
    kept = [
        r
        for r in history.rows
        if r.outcome_id != oid or r.captured_at > DAILY.as_of - timedelta(days=6, hours=6)
    ]
    kept.append(
        FoldedSnapshotPoint(
            id=next(_ids),
            outcome_id=oid,
            bookmaker="kalshi",
            probability=0.20,
            captured_at=first,
            yes_bid=0.19,
            yes_ask=0.21,
            last_price=0.2,
            valid_until=DAILY.as_of - timedelta(days=6, hours=6),
            reading_count=readings,
        )
    )
    return replace(history, rows=tuple(kept))


NEAR_THEN = range(7 * 24 - 9, 7 * 24 + 10, 2)
NEAR_NOW = range(1, 8, 2)


def _by_reason(**states: dict) -> dict[str, tuple]:
    """A name for each state, and then the change that makes it and the reason it is refused for."""
    return {name: (make, why) for why, made in states.items() for name, make in made.items()}


OF_THE_TRADE = (
    # fmt: off
    "Spread: Harbor Seals (-3.5)", "Asian Handicap: Harbor Seals",
    "Harbor Seals (-1.5) vs Bayview Owls", "Seals vs Owls: 1st Half Spreads",
    "2026 Pell Cup Point Spread Winner", "2026 Pell Cup Underdog Winner",
    "2026 Pell Cup Long Shot Winner", "2026 Pell Cup Favorite", "2026 Pell Cup Lock of the Week",
    "2026 Pell Casino License Winner", "2026 Pell Lottery Jackpot Winner",
    "2026 Pell Investment Prize Winner",
    # fmt: on
)
MARKET_STATES = _by_reason(
    # fmt: off
    market_not_open={
        "settled": lambda h: _with(h, status="resolved", settled_at=DAILY.as_of - HOUR),
        "settled but still marked open": lambda h: _with(h, settled_at=DAILY.as_of - HOUR),
        "suspended": lambda h: _with(h, status="suspended")},
    closes_too_soon={
        "past its closing date": lambda h: _with(h, resolution_date=DAILY.as_of - HOUR),
        "closes while the card is out": lambda h: _with(
            h, resolution_date=DAILY.as_of + 20 * HOUR)},
    winner_decided={
        "a contender has won": lambda h: _with_option(h, "Willow Foxes", is_winner=True)},
    game_started={
        "its game has started": lambda h: replace(
            h, linked_event={"status": "in_progress", "commence_time": DAILY.as_of - HOUR}),
        "its game is being played and nobody knows since when": lambda h: replace(
            h, linked_event={"status": "live", "commence_time": None}),
        "its game starts while the card is out": lambda h: replace(
            h, linked_event={"status": "scheduled", "commence_time": DAILY.as_of + 5 * HOUR})},
    event_missing={"it has a game that nobody handed over": lambda h: _with(h, event_id=77)},
    listed_inside_window={
        "listed this week": lambda h: _with(h, created_at=DAILY.as_of - timedelta(days=5)),
        "listing date unknown": lambda h: _with(h, created_at=None)},
    option_added_inside_window={
        "a contender was added this week": lambda h: _late_option(
            h, 72, DAILY.as_of - timedelta(days=3)),
        "a contender was added, opening unknown": lambda h: _late_option(h, 72, None),
        "a contender has a price and no history": lambda h: _late_option(h, 1, None),
        "a contender was listed long ago and had its first price this week": lambda h: _late_option(
            h, 72, DAILY.as_of - timedelta(days=90)),
        "a contender had its first price an hour into the week": lambda h: _late_option(
            h, 168, DAILY.as_of - timedelta(days=90))},
    page_blends_venues={
        "its page prints one number from several venues": lambda h: _with(
            h, external_id=f"{NFL_TITLE.kalshi_series}-31"),
        "its prices come from sportsbooks": lambda h: _with(h, source="odds_api")},
    options_not_contenders={
        "one option is two of the others together": lambda h: _renamed(
            h, "Willow Foxes", "Harbor Seals or Bayview Owls")},
    subject_not_allowed={
        "a subject the games never deal": lambda h: _with(
            h, name="2026 Assassination Prize Winner")},
    same_contender={
        "one name on two rows": lambda h: _renamed(h, COMETS, "Bayview Owls F.C."),
        "a name listed again after its first row was settled": lambda h: _with_option(
            _renamed(h, "Willow Foxes", COMETS), COMETS, is_winner=False, current_probability=0.0,
            resolution_source="api_settlement", price_changed_at=DAILY.as_of - 60 * HOUR)},
    title_not_usable={
        "a title that is a sentence to answer": lambda h: _with(
            h, name="Will the Pell Cup be played?"),
        "a title that asks without a mark": lambda h: _with(h, name="How far will the Pell Cup go"),
        "a title that asks at its end": lambda h: _with(
            h, name="2026 Pell Cup: Seals, Owls or Comets?"),
        "a title that asks after its first words": lambda h: _with(
            h, name="In what year will the Pell Cup end?"),
        "a title that leaves off": lambda h: _with(h, name="Rae Linden out as mayor...?"),
        "a letter of another alphabet in its title": lambda h: _with(
            h, name="2026 Pell \u0421up Winner"),
        "a title that asks who stays out": lambda h: _with(
            h, name="Which teams will miss the Lowland Playoffs?"),
        "a title that asks two things": lambda h: _with(
            h, name="Which teams will make the Playoffs, and who will win?"),
        "a title whose verb is a name": lambda h: _with(
            h, name="What will Advance to Market say on its next call?"),
        "a title in the words of a bettor": lambda h: _with(h, name="2026 Pell Cup Betting Winner"),
        "a title with a blank in it": lambda h: _with(h, name="Pell Cup gate hits __"),
        "a title longer than a card's line": lambda h: _with(
            h, name=f"Lakeside Golden Boot for the best {'very ' * 9}young scorer"),
        "a title with a word that the games never print": lambda h: _with(
            h, name="2026 Lakeside Stale Bread Prize Winner"),
        **{f"a line of the trade: {title}": lambda h, title=title: _with(h, name=title)
           for title in OF_THE_TRADE}},
    # fmt: on
)

OPTION_STATES = _by_reason(
    # fmt: off
    options_not_contenders={
        "a letter of another alphabet in its name": lambda h: _renamed(
            h, "Harbor Seals", "Harbor Se\u0430ls")},
    price_withheld={
        "nobody bids on it now": lambda h: _with_option(h, "Harbor Seals", current_yes_bid=0.0),
        "the market page withholds it": lambda h: replace(
            h, withheld_ids=frozenset({_oid(h, "Harbor Seals")})),
        "nobody bid on it at the last poll before the week": lambda h: _lost(
            h, "Harbor Seals", {169}),
        "nobody bid on it at the last poll before midnight": lambda h: _lost(
            _written(h, AT_NINE), "Harbor Seals", {1})},
    settled_elsewhere={
        "another venue has settled it": lambda h: replace(
            h, settled_elsewhere=frozenset({_oid(h, "Harbor Seals")}))},
    option_decided={
        "it has been knocked out": lambda h: _with_option(
            h, "Harbor Seals", is_winner=False, resolution_source="api_settlement"),
        "it is out, and no venue has said so": lambda h: _with_option(
            h, "Harbor Seals", is_winner=False, resolution_source="clean_resolution")},
    no_reading_then={
        "no reading a week ago": lambda h: _drop(h, "Harbor Seals", NEAR_THEN),
        "only a filled-in closing stamp a week ago": lambda h: _bridged(h, "Harbor Seals"),
        "one row for two readings six days apart": lambda h: _bridged(
            h, "Harbor Seals", readings=2)},
    no_recent_reading={"no reading in six hours": lambda h: _drop(h, "Harbor Seals", NEAR_NOW)},
    unsteady_now={
        "two readings in the last eight hours": lambda h: _drop(h, "Harbor Seals", (3, 5)),
        "one reading at 44% after days at 20%": lambda h: _recast(
            h, "Harbor Seals", range(3, 60), probability=0.20, yes_bid=0.19, yes_ask=0.21),
        "at 44% for three of the last eight hours": lambda h: _recast(
            h, "Harbor Seals", range(5, 60), probability=0.20, yes_bid=0.19, yes_ask=0.21)},
    unsteady_then={
        "two readings around a week ago": lambda h: _drop(
            h, "Harbor Seals", set(NEAR_THEN) - {167, 169}),
        "one reading at 20% in a day at 40%": lambda h: _recast(
            h, "Harbor Seals", set(range(150, 190)) - {169}, probability=0.40, yes_bid=0.39,
            yes_ask=0.41)},
    gap_in_history={
        "a day and a half with no reading": lambda h: _drop(h, "Harbor Seals", range(73, 73 + 37))},
    source_changed={
        "another source at the start": lambda h: _recast(
            h, "Harbor Seals", NEAR_THEN, bookmaker="polymarket"),
        "another source in the middle": lambda h: _recast(
            h, "Harbor Seals", range(60, 120), bookmaker="polymarket"),
        "a second source joined by now": lambda h: _second_source(h, range(8), probability=0.44),
        "one of its two sources stopped four days ago": lambda h: _second_source(h, range(97, 300)),
        "a second source stopped a day before the week": lambda h: _second_source(
            h, [169], earlier=24)},
    loose_prices={
        "priced off its last trade now": lambda h: _recast(
            h, "Harbor Seals", NEAR_NOW, yes_bid=0.20, yes_ask=0.60),
        "priced off its last trade then": lambda h: _recast(
            h, "Harbor Seals", NEAR_THEN, yes_bid=0.05, yes_ask=0.35),
        "priced off its last trade all week": lambda h: _recast(
            h, "Harbor Seals", range(1, 240), yes_bid=0.05, yes_ask=0.60),
        "priced outside its own book now": lambda h: _recast(
            h, "Harbor Seals", NEAR_NOW, yes_bid=0.37, yes_ask=0.39),
        "no book then, and one now": lambda h: _recast(
            h, "Harbor Seals", NEAR_THEN, yes_bid=None, yes_ask=None)},
    # fmt: on
)


@pytest.mark.parametrize("state", MARKET_STATES, ids=str)
@pytest.mark.parametrize("kind", [kinds.TWINS, kinds.RISER])
def test_a_market_in_this_state_makes_no_card(state, kind):
    change, reason = MARKET_STATES[state]
    run = _run(change(_history(PELL)), kind=kind)
    assert run.cards == ()
    assert run.refusals[reason] >= 1, run.refusals


@pytest.mark.parametrize("state", OPTION_STATES, ids=str)
def test_an_option_in_this_state_is_in_no_card(state):
    change, reason = OPTION_STATES[state]
    history = change(_history(PELL))
    run = _run(history)
    dealt = {o["label"] for c in run.cards for o in c["front"]["options"]}
    assert "Harbor Seals" not in dealt
    assert run.refusals[reason] >= 1, run.refusals


@pytest.mark.parametrize("now, dealt", [(4, False), (5, True), (95, True), (96, False)])
def test_an_option_near_certain_either_way_is_not_dealt(now, dealt):
    """Independent prices, so one contender can stand anywhere without moving the others."""
    other = (21, 21, 44) if now < 50 else (21, 21, 9)
    field = {"Harbor Seals": (20, 20, now), "Bayview Owls": other, "Cedar Bay Comets": (30, 30, 30)}
    run = _run(_history(field, exclusive=False), kind=kinds.TWINS)
    assert bool(run.cards) is dealt
    assert run.refusals["outside_the_dealt_range"] == (0 if dealt else 1)


@pytest.mark.parametrize("then, dealt", [(0.4, False), (0.6, True)])
def test_an_open_contender_never_starts_from_nothing(then, dealt):
    """A start that prints 0% would say that it had no chance at all."""
    field = {
        "Harbor Seals": (then, then, 30),
        "Bayview Owls": (3, 3, 6),
        "Cedar Bay Comets": (4, 4, 6),
    }
    run = _run(_history(field, exclusive=False, spread=0.006), kind=kinds.RISER)
    assert bool(run.cards) is dealt, run.refusals
    assert run.refusals["outside_the_dealt_range"] == (0 if dealt else 1)


@pytest.mark.parametrize(
    "names",
    # fmt: off
    (
        "Yes | No", "Over | Under", "64 to 65 | 66 to 67", "Under a week | One to two weeks",
        "Over a month | Less than 3 months", "Four games | Five games",
        "2 goals | Three or four goals", "Seals by 1 to 6 | Owls by ten or more",
        "Seals win 2-0 | Seals win 2-1", "Party A, 1.9% or below | Party A, 2.0%",
        "Party A, below $47T | Party A, $47T-$48T", "Cut more than 25bps | Maintain current rate",
        "Rate: 25bp cut, Dissents: 0 | Rate: No change, Dissents: 1", "Group stage | Round of 16",
        "Group stage | Divisional Round", "Regular season | Conference Championship",
        "Quarterfinals | Semi-finals", "Runner-up | Final", "First half | Extra time",
        "Seals win 1st Half | Tie 1st Half", "Seals 1H / Seals game | Owls 1H / Tie game",
        "Dana Moor: 25+ | Rae Linden: 30+",
        "Seals win by over 3.5 points | Owls win by over 1.5 points",
        "Seals over 3.5 goals | Owls over 2.5 goals",
        "Seals allow 0 points in a single game | Owls score 9 points in any game",
        "Spread -2.5 | Spread -3.5", "Race to 10 | Race to 20", "Rank 1 to 2 | Rank 3 to 4",
        "#1 seed | #2 seed", "Seals: #3 seed or better | Owls: #2 seed or better",
        "D0 \u00b7 Abnormally dry | D1 \u00b7 Moderate drought",
        "21 mph or higher | 24 mph or higher", "Above RM120 billion | Above AMD 980 billion",
        "Out before Jan 1, 2026 | Out by the end of Q2 2026", "Week 1 | Week 2", "Game 5 | Game 6",
        "Day 3 | Day 4", "Seals in 6 | Owls in 7", "Seals 4-2 | Seals 4-3",
        "25 bps increase | 25 bps decrease", "Cut 25bps | Cut >25bps",
        "Pause-Hike-Hike | Hike-Hike-Hike",
    ),
    # fmt: on
)
def test_a_list_that_is_half_measures_has_no_contenders(names):
    """The other half would make a card."""
    one, other = names.split(" | ")
    field = {
        one: (30, 30, 25),
        other: (29, 29, 22),
        "Harbor Seals": (20, 20, 44),
        "Bayview Owls": (21, 21, 9),
    }
    run = _run(_history(field))
    assert run.cards == () and run.refusals == {"options_not_contenders": 1}


@pytest.mark.parametrize(
    "nobody",
    [
        # fmt: off
        "No team", "Retires / No team", "Retires", "No winner", "No goal", "No announcement",
        "No new member", "No qualifying song", "Any other club in the league", "No country",
        "No top scorer", "No deal by March 2026", "No Goalscorer", "No MVP", "Draw/Tie", "Own goal",
        "Hung parliament", "Free agent", "Remains unsigned", "Stays with Harbor Seals",
        "Does not sign", "Retirement", "Title is vacant",
        # fmt: on
    ],
)
def test_the_row_for_nobody_is_dealt_to_nobody(nobody):
    """It is the biggest climber here, so the card of the others is not made either."""
    others = {n: p for n, p in PELL.items() if n != "Harbor Seals"}
    run = _run(_history({nobody: PELL["Harbor Seals"], **others}))
    dealt = {o["label"] for card in run.cards for o in card["front"]["options"]}
    assert nobody not in dealt
    assert run.refusals["options_not_contenders"] == 1


@pytest.mark.parametrize(
    "name",
    [
        # fmt: off
        "28 Winters Later: The Salt Temple", "Gull Season", "No, You Go", "No Time for Owls",
        "No Other Shore", "No I.D. Required", "Maintain Your Lane", "Seven", "One by One",
        "Better or Worse", "The Second Half", "Port City 49ers", "1. FC Larkspur", "Salt Story 5",
        "Live at Cedar Hall 2025", "Lanterns in March",
        # fmt: on
    ],
)
def test_a_name_like_a_measure_is_still_a_name(name):
    field = {name: PELL["Harbor Seals"], **dict(list(PELL.items())[1:])}
    run = _run(_history(field, title="Pell Prize for Best Song Winner"))
    assert {row["label"] for card in run.cards for row in card["reveal"]["rows"][:1]} == {name}


@pytest.mark.parametrize(
    "name",
    [
        "18 Nights",
        "Other",
        "Dana Moor: 2+ Touchdowns",
        "Spread -28.5",
        "Exact Margin: Seals by 7-12",
        "Out before Jan 1, 2026",
        # fmt: off
        "Seals -3.5", "Seals +7", "Seals in 6", "Seals win in 7 games", "Seals win 4-2", "Seals 4-2",
        "Total 45.5", "Dana Moor o25.5", "Either", "All", "Each", "Harbor Seals (WD)", "The Jackpot",
        "Old Pinnacle", "Who Goes There?", "Old Mill \u2013 Live", "The Death of Old Mill", "Hike 25bps",
        "The Long Song of an Old Harbor and of All of Its Gulls",
        # fmt: on
    ],
)
def test_one_row_that_is_no_contender_costs_the_others_nothing(name):
    """Nobody can tell a film called "18 Nights" from a count of nights, so it alone is left out."""
    field = {name: PELL["Willow Foxes"], **PELL}
    del field["Willow Foxes"]
    run = _run(_history(field, title="Pell Prize for Best Film Winner"))
    assert len(run.cards) == 2
    assert run.refusals["options_not_contenders"] == 1


def test_a_club_that_the_venue_cuts_off_has_its_whole_name(monkeypatch):
    """The ticker says which of its city's clubs "Port City H" is, and the market's page prints it."""
    clubs = {"PELL-26-PCH": "Port City Herons", "PELL-26-PCL": "Port City Larks"}
    monkeypatch.setattr(kinds, "reader_outcome_name", lambda ticker, _: clubs.get(ticker))
    history = _history(
        {
            "Port City H": PELL["Harbor Seals"],
            "Port City L": PELL["Bayview Owls"],
            "Cedar Bay Comets": PELL["Cedar Bay Comets"],
            "Willow Foxes": PELL["Port City Herons"],
        },
        exclusive=False,
    )
    for outcome, club in zip(history.market.outcomes, ("PCH", "PCL", "CBC", "WFX")):
        outcome.external_id = f"PELL-26-{club}"
    twins = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    assert {o["label"] for o in twins["front"]["options"]} == {*clubs.values()}
    assert twins["reveal"]["headline"] == "Port City Herons surged."
    assert kinds.card_faults(twins, [history], DAILY) == []
    _outcome(history, COMETS).name = "Port City Herons"  # now two rows print this name
    assert _run(history).refusals["same_contender"] == 1


def test_a_market_whose_game_is_far_off_is_dealt():
    game = {"status": "scheduled", "commence_time": DAILY.as_of + timedelta(days=9)}
    history = replace(_with(_history(PELL), event_id=77), linked_event=game)
    assert len(_run(history).cards) == 2


@pytest.mark.parametrize("end, fault", [("now", "unsteady_now"), ("then", "unsteady_then")])
def test_a_jump_of_an_hour_is_no_climb_however_often_it_was_read(end, fault):
    """The fast poll stores a price every few minutes while it jumps. In a calm night the slow one
    stores four, and ten readings of one hour would outvote them."""
    week = (0.20, 0.21, 0.30, 0.19, 0.10)
    now = (0.44, 0.09, 0.27, 0.13, 0.07)
    calm, jump = (week, now) if end == "now" else (now, week)
    field = {name: (p * 100,) * 3 for name, p in zip(PELL, calm)}
    last = DAILY.as_of if end == "now" else DAILY.baseline(7)
    minutes = [last - timedelta(minutes=m) for m in range(1, 56, 3)]
    history = _read_again(_history(field), minutes, jump)
    run = _run(history)
    assert run.cards == ()
    assert run.refusals[fault] >= 2, run.refusals
    # A card that was made while the jump was all that anybody had read.
    card = _only(_run(_history(PELL), kind=kinds.TWINS), kinds.TWINS)
    for option in card["evidence"]["options"]:
        place = option["outcome_id"] % 100
        option |= {
            "market_id": history.market.id,
            "outcome_id": history.market.outcomes[place].id,
            f"{end}_at": minutes[0].isoformat(),
        }
    for row in card["reveal"]["rows"]:
        row["path"][-1 if end == "now" else 0][0] = minutes[0].isoformat()
    assert kinds.card_faults(card, [history], DAILY) == [fault]


@pytest.mark.parametrize("before, steady", [(0.415, True), (0.405, False)])
def test_the_hours_around_an_end_are_within_three_points_of_it(before, steady):
    """Three of the last four readings, and the Comets make up for them."""
    history = _history(PELL)
    for name, price in (("Harbor Seals", before), ("Cedar Bay Comets", round(0.71 - before, 4))):
        history = _recast(
            history, name, (3, 5, 7), probability=price, yes_bid=price - 0.01, yes_ask=price + 0.01
        )
    run = _run(history, kind=kinds.TWINS)
    assert bool(run.cards) is steady
    assert bool(run.refusals["unsteady_now"]) is not steady, run.refusals


def test_the_hours_around_an_end_are_calm_in_the_price_itself_too():
    """The prices add up to 140, so four points of a price are less than three of its share."""
    field = {
        "Harbor Seals": (28, 28, 60),
        "Bayview Owls": (30, 30, 12),
        "Cedar Bay Comets": (42, 42, 34),
        "Port City Herons": (40, 40, 34),
    }
    history = _history(field)
    for name, price in (("Harbor Seals", 0.32), ("Cedar Bay Comets", 0.38)):
        history = _recast(
            history,
            name,
            (161, 163, 165, 167, 173, 175),
            probability=price,
            yes_bid=price - 0.01,
            yes_ask=price + 0.01,
        )
    run = _run(history)
    assert run.cards == ()
    assert run.refusals["unsteady_then"] == 2
    assert not [reason for reason in run.refusals if reason.startswith("not_proved")]


@pytest.mark.parametrize("hours, made", [(5.9, True), (6.5, False)])
def test_a_reading_speaks_for_six_hours(hours, made):
    """The last poll came so long before midnight, and two others within the hour before it."""
    moved = {5: hours, 7: hours + 0.5, 9: hours + 1}

    def earlier(row):
        age = (DAILY.as_of - row.captured_at) / HOUR
        if age in moved:
            row = replace(row, captured_at=DAILY.as_of - moved[age] * HOUR)
        return None if age < 5 else row

    history = _rows(_history(PELL), earlier)
    for outcome in history.market.outcomes:
        outcome.last_updated = DAILY.as_of - hours * HOUR
    run = _run(history, kind=kinds.TWINS)
    assert bool(run.cards) is made, run.refusals
    assert bool(run.refusals["no_recent_reading"]) is not made


@pytest.mark.parametrize(
    "days, silence, made", [(7, 23, True), (7, 25, False), (30, 47, True), (30, 49, False)]
)
def test_the_longest_silence_is_a_day_in_a_week_and_two_in_a_month(days, silence, made):
    """Nobody read any of them for so long, in the calm middle of last week."""
    history, first = _history(PELL, days=days + 2), DAILY.as_of - 161 * HOUR
    last = first + silence * HOUR
    week = (0.20, 0.21, 0.30, 0.19, 0.10)
    history = _rows(history, lambda row: None if first <= row.captured_at <= last else row)
    history = _read_again(history, [first, last], week)
    run = _run(history, kind=kinds.RISER, windows=(days,))
    assert bool(run.cards) is made, run.refusals
    assert bool(run.refusals["gap_in_history"]) is not made


def test_a_move_the_source_never_made_is_refused():
    """A rival's price left the field, so every share grew. Nobody's own price moved."""
    field = {
        "Harbor Seals": (30, 30, 30),
        "Bayview Owls": (35, 35, 35),
        "Cedar Bay Comets": (35, 35, 35),
        "Willow Foxes": (60, 60, 1),
    }
    history = _history(field)
    run = _run(history)
    assert run.cards == ()
    assert run.refusals["not_in_the_source"]


@pytest.mark.parametrize("now, backed", [(33, False), (41, True)])
def test_a_share_needs_half_of_its_climb_in_the_source(now, backed):
    """A rival fell away, so a contender's share grew by far more than its own price did."""
    field = {
        "Harbor Seals": (30, 30, now),
        "Bayview Owls": (35, 35, 20),
        "Cedar Bay Comets": (35, 35, 20),
        "Willow Foxes": (50, 50, 20),
    }
    history = _history(field)
    lines = {t.label: t for t in kinds._read(history, DAILY, 7).lines}
    assert ("Harbor Seals" in lines) is backed
    if backed:
        assert lines["Harbor Seals"].move >= 10 and lines[
            "Harbor Seals"
        ].source_move == pytest.approx(11)


def test_a_confirmed_folded_run_counts_as_readings():
    """A price that held was folded into one row: two hundred readings, not one."""
    history = _history(PELL)
    oid = _oid(history, "Harbor Seals")
    start, end = DAILY.as_of - timedelta(days=9), DAILY.as_of - timedelta(days=5, hours=3)
    kept = [r for r in history.rows if r.outcome_id != oid or r.captured_at > end]
    folded = FoldedSnapshotPoint(
        id=next(_ids),
        outcome_id=oid,
        bookmaker="kalshi",
        probability=0.20,
        captured_at=start,
        yes_bid=0.19,
        yes_ask=0.21,
        last_price=0.2,
        valid_until=end,
        reading_count=200,
    )
    card = _only(_run(replace(history, rows=(*kept, folded)), kind=kinds.TWINS), kinds.TWINS)
    assert {r["text"] for r in card["reveal"]["rows"]} == {"20% → 44%", "21% → 9%"}


@pytest.mark.parametrize(
    "readings, refusals",
    [(2, {"gap_in_history": 1}), (7, {"not_proved:gap_in_history": 1}), (21, {})],
)
def test_a_folded_run_has_to_have_been_read_often(readings, refusals):
    """Forty hours at 20%, in one row. Two readings are a gap on the page's chart as well. Seven
    are not, and the validator still doesn't take them for all of the time between them.
    """
    history, hours = _history(PELL), range(121, 162)
    row = next(
        replace(r, id=next(_ids), valid_until=DAILY.as_of - 121 * HOUR, reading_count=readings)
        for r in history.rows
        if r.outcome_id == _oid(history, "Harbor Seals")
        and r.captured_at == DAILY.as_of - 161 * HOUR
    )
    history = _drop(history, "Harbor Seals", hours)
    run = _run(replace(history, rows=(*history.rows, row)), kind=kinds.TWINS)
    assert dict(run.refusals) == refusals
    assert bool(run.cards) is not bool(refusals)


def _in_one_row(history, name, **fields):
    """This contender's last row in place of all of them, with ``fields`` changed."""
    own = [r for r in history.rows if r.outcome_id == _oid(history, name)]
    row = replace(max(own, key=lambda r: r.captured_at), id=next(_ids), **fields)
    return replace(history, rows=(*(r for r in history.rows if r not in own), row))


def _written(history, at):
    """The day is first opened after ``at``. Until then the polls went on as in the evening, and no
    price changed."""
    hours = range(1, int((at - DAILY.as_of) / HOUR) + 1, 2)
    evening = DAILY.as_of - 3 * HOUR
    read = {
        r.outcome_id
        for r in history.rows
        if max(r.captured_at, r.valid_until or r.captured_at) > evening
    }
    if hours:
        tonight = [o.current_probability if o.id in read else None for o in history.market.outcomes]
        polls = [DAILY.as_of + hour * HOUR for hour in hours]
        history = _read_again(history, polls, tonight)
    for outcome in history.market.outcomes:
        if outcome.last_updated > evening:
            outcome.last_updated = at
    return history


@pytest.mark.parametrize("opened", [-HOUR, 9 * HOUR], ids=["at midnight", "at nine"])
@pytest.mark.parametrize("readings", [10, 1])
def test_a_rival_in_one_old_row_takes_its_share_when_it_was_read_again(readings, opened):
    """The Foxes have stood at 10% for a month, in a single stored row. Ten readings prove too
    little to deal them, but the page counts them at both ends: the Seals' 44 of 103 points make
    43. One reading of a month ago does not say so, whatever stamp the fold closed it with.
    """
    history = _in_one_row(
        _history({**PELL, "Willow Foxes": (10, 10, 10)}),
        "Willow Foxes",
        captured_at=DAILY.as_of - timedelta(days=30),
        valid_until=DAILY.as_of - HOUR,
        reading_count=readings,
    )
    run = _run(_written(history, DAILY.as_of + opened), kind=kinds.TWINS)
    if readings > 1:
        assert {r["text"] for r in _only(run, kinds.TWINS)["reveal"]["rows"]} == {
            "20% → 43%",
            "21% → 9%",
        }
    else:
        assert run.cards == () and run.refusals["share_not_certain"], run.refusals


def test_a_price_that_stands_for_ten_more_days_makes_nobody_else_look_old():
    """The Foxes' last row goes on long after midnight. The others were read as late as it was."""
    history = _history({**PELL, "Willow Foxes": (10, 10, 10)})
    frozen = _run(history)
    last = DAILY.as_of - HOUR
    history = _recast(
        history, "Willow Foxes", [1], valid_until=last + timedelta(days=10), reading_count=121
    )
    assert _run(_written(history, last + timedelta(days=10))) == frozen
    assert frozen.cards


def test_a_price_last_seen_before_the_window_s_first_days_takes_no_share():
    """Ten days ago somebody still bid on the Foxes. Nobody noted when that ended."""
    history = _history({**PELL, "Willow Foxes": (10, 10, 10)}, days=12)
    _with_option(
        history, "Willow Foxes", current_probability=None, current_yes_bid=0.0, current_yes_ask=0.03
    )
    card = _only(_run(_drop(history, "Willow Foxes", range(240)), kind=kinds.TWINS), kinds.TWINS)
    assert {r["text"] for r in card["reveal"]["rows"]} == {"20% → 44%", "21% → 9%"}


def _wide(days=9):
    """Every price is higher by an eighth, so that the page shares 100 out over 112."""
    return _history({name: tuple(p * 1.12 for p in path) for name, path in PELL.items()}, days=days)


@pytest.mark.parametrize(
    "hours",
    [range(150, 190), range(150, 240), range(0, 9)],
    ids=["a week ago", "for three days a week ago", "at midnight"],
)
def test_a_rival_that_was_not_read_leaves_the_share_unknown(hours):
    """Beside the Comets' old price the Seals print 20% a week ago, and beside a dash 22%."""
    whole = _written(_wide(12), AT_NINE)
    assert _run(whole, kind=kinds.TWINS).cards
    run = _run(_lost(whole, COMETS, hours), kind=kinds.TWINS)
    assert run.cards == ()
    assert run.refusals["share_not_certain"] == 4


def test_a_rival_that_was_not_read_is_no_matter_when_the_share_is_the_same_without_it():
    """PELL adds up to 100, so nobody's price is scaled."""
    history = _drop(
        _written(_history(PELL), AT_NINE), "Cedar Bay Comets", [*range(150, 190), *range(9)]
    )
    assert {
        r["text"] for r in _only(_run(history, kind=kinds.TWINS), kinds.TWINS)["reveal"]["rows"]
    } == {"20% → 44%", "21% → 9%"}


def test_a_rival_whose_price_is_held_back_today_had_its_share_a_week_ago():
    """The page's chart leaves the Comets out of every day, but a week ago the page did not."""
    history = _wide()
    held = frozenset({_oid(history, "Cedar Bay Comets")})
    run = _run(replace(history, withheld_ids=held), kind=kinds.TWINS)
    assert run.cards == ()
    assert run.refusals["share_not_certain"] == 4


@pytest.mark.parametrize(
    "ends, wide, dealt",
    [([0, 1], [], 1), ([0], [], 1), ([1], [], 1), ([0, 1], [167], 0), ([0, 1], [1], 0)],
)
def test_a_streamed_price_is_of_the_kind_of_the_polls_around_it(ends, wide, dealt):
    """Polymarket's stream stored it minutes before a week ago and midnight, with nothing beside it."""
    history = _history(PELL, source="polymarket")
    history = _recast(history, "Harbor Seals", wide, yes_bid=0.1, yes_ask=0.3)
    streamed = tuple(
        FoldedSnapshotPoint(
            id=next(_ids),
            outcome_id=_oid(history, "Harbor Seals"),
            bookmaker="polymarket",
            probability=p,
            captured_at=DAILY.as_of - timedelta(hours=hours),
        )
        for hours, p in [((168.2, 0.204), (0.2, 0.443))[end] for end in ends]
    )
    run = _run(replace(history, rows=(*history.rows, *streamed)), kind=kinds.TWINS)
    assert len(run.cards) == dealt, run.refusals
    assert run.refusals["loose_prices"] == (not dealt)


def test_rivals_whose_prices_the_page_held_back_take_no_share():
    """Nobody has paid the 20% that lies between the bid and the ask of three long shots, so the
    page has a dash for each and shares 100 out among the others. Counted in, they would make the
    list so long that every price prints as it is: 21% and 46%, and not 20% and 43%.
    """
    field = {
        "Harbor Seals": (21, 21, 46),
        "Bayview Owls": (22, 22, 10),
        "Cedar Bay Comets": (33, 33, 27),
        "Port City Herons": (30, 30, 23),
        **dict.fromkeys(("Willow Foxes", "Quarry Larks", "Marsh Kites"), (20, 20, 20)),
    }
    history = _written(_history(field), AT_NINE)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    seals = [r["text"] for r in card["reveal"]["rows"]].index("21% \u2192 46%")
    long_shots = frozenset(o.id for o in history.market.outcomes[4:])
    for name in list(field)[4:]:
        thin = {"yes_bid": 0.03, "yes_ask": 0.37, "last_price": 0.01}
        history = _recast(history, name, range(1, 240), **thin)
    history = replace(history, withheld_ids=long_shots)
    run = _run(history)
    assert run.cards == ()
    assert run.refusals["price_withheld"] == 3
    assert run.refusals["share_not_certain"] == 4
    faults = kinds.card_faults(card, [history], DAILY)
    assert f"differs.reveal.rows.{seals}.text" in faults


@pytest.mark.parametrize("hour", [169, 1], ids=["the week", "the card"])
def test_a_rival_that_nobody_bid_on_at_the_last_poll_leaves_the_shares_unknown(hour):
    """Four prices near 30 are about 25% each, and three are 30%. A poll stores nothing for a
    contender that nobody bids on, and the page drops its price until the next one."""
    field = {
        "Harbor Seals": (30, 30, 54),
        "Bayview Owls": (31, 31, 13),
        "Cedar Bay Comets": (30, 30, 30),
        "Willow Foxes": (30, 30, 30),
    }
    history = _written(_history(field), AT_NINE)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    lost = _lost(history, "Willow Foxes", {hour})
    run = _run(lost, kind=kinds.TWINS)
    assert run.cards == ()
    assert run.refusals["price_withheld"] == 1
    assert run.refusals["share_not_certain"] == 3
    assert kinds.card_faults(card, [lost], DAILY) == ["share_not_certain"]


def _stream_stopped_before_the_week(history, name=None):
    """The stream stores each price every quarter of an hour, and this one's for the last time 18
    minutes before the week begins."""
    rows = [
        replace(row, id=next(_ids), captured_at=DAILY.as_of - at * HOUR, last_price=None)
        for row in history.rows
        if row.captured_at == DAILY.as_of - 169 * HOUR
        for at in [169 - n / 4 - 0.05 for n in range(8)]
        if at > 168.2 or not name or row.outcome_id != _oid(history, name)
    ]
    return replace(history, rows=(*history.rows, *rows))


def _nobody_took_the_offer(history, hour):
    """Nobody has paid the 60% that the Comets are offered for. The page of a list with one winner
    then has a dash, if nobody traded them that day. Its history does not say."""
    shape = {"exhaustive": True, "expected_winners": 1, "outcome_relation": "competitors"}
    offer = dict(probability=0.6, yes_bid=0.02, yes_ask=0.6, last_price=0.6)
    return _recast(
        _with(history, market_type="field", market_metadata={"shape": shape}),
        COMETS,
        {hour},
        **offer,
    )


def _nobody_read_it(history, *hours):
    missing = [DAILY.as_of - hour * HOUR for hour in hours]
    return _rows(history, lambda r: None if r.captured_at in missing else r)


#: What the history leaves open about one contender of ``_wide`` at one of the ends, and how many
#: contenders that costs. Beside the Comets the Seals print 20% and 44%, and beside a dash 22% and 49%.
LEFT_OPEN = {
    # fmt: off
    "the first poll of the week has no price for a rival": (
        lambda h: _lost(h, COMETS, {167}), "share_not_certain", 4),
    "the first poll of the week has no price for the Seals": (
        lambda h: _lost(h, "Harbor Seals", {167}), "price_withheld", 1),
    "the first poll after midnight has no price for a rival": (
        lambda h: _lost(_written(h, AT_NINE), COMETS, {-1}), "share_not_certain", 4),
    "the first poll after midnight has no price for the Seals": (
        lambda h: _lost(_written(h, AT_NINE), "Harbor Seals", {-1}), "price_withheld", 1),
    "the stream stopped storing a rival": (
        lambda h: _stream_stopped_before_the_week(h, COMETS), "share_not_certain", 4),
    "the stream stopped storing the Seals": (
        lambda h: _stream_stopped_before_the_week(h, "Harbor Seals"), "price_withheld", 1),
    "nobody read the list for six hours as the week began": (
        lambda h: _nobody_read_it(h, 165, 167), "price_withheld", 5),
    "nobody read the list for six hours before the week began": (
        lambda h: _nobody_read_it(h, 169, 171), "price_withheld", 5),
    "another source had a rival's price as the week began": (
        lambda h: _recast(h, COMETS, NEAR_THEN, bookmaker="polymarket"), "share_not_certain", 4),
    "nobody had taken a rival's offer a week ago": (
        lambda h: _nobody_took_the_offer(h, 169), "share_not_certain", 4),
    "nobody had taken a rival's offer at midnight": (
        lambda h: _nobody_took_the_offer(_written(h, AT_NINE), 1), "share_not_certain", 4),
    # fmt: on
}


@pytest.mark.parametrize("case", LEFT_OPEN)
def test_an_end_that_the_history_leaves_open_makes_no_card(case):
    change, reason, cost = LEFT_OPEN[case]
    assert _run(_written(_wide(12), AT_NINE), kind=kinds.TWINS).cards
    run = _run(change(_wide(12)), kind=kinds.TWINS)
    assert run.cards == () and run.refusals[reason] == cost, run.refusals


def test_a_bid_that_went_away_without_a_stamp_may_have_been_there_at_midnight():
    """The hourly refresh found nobody who bids on the Comets, and an offer so high that it kept their
    price. It wrote that into their row, and not when."""
    history = _wide(12)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    opened = _drop(_written(history, AT_NINE), COMETS, range(-9, 0))
    row = dict(current_yes_bid=0.0, current_yes_ask=0.9, last_updated=DAILY.as_of - HOUR)
    _with_option(opened, COMETS, **row)
    assert kinds.card_faults(card, [opened], DAILY) == ["share_not_certain"]


def test_the_stream_that_stored_everybody_leaves_nothing_open():
    """Each has its last row at another minute, and none of them stopped."""
    history = _stream_stopped_before_the_week(_wide(12))
    assert _run(history, kind=kinds.TWINS).cards


def _nobody_bids_then(history):
    return _recast(history, "Willow Foxes", range(150, 240), yes_bid=0.0)


def _at_a_cent(history):
    """Somebody bids the cent that the Foxes are at."""
    _with_option(history, "Willow Foxes", current_yes_bid=0.01, current_yes_ask=0.011)
    return _recast(history, "Willow Foxes", range(240), yes_bid=0.01, yes_ask=0.011)


def _gone(history, hours, bid):
    return _with_option(
        _without_a_price(history, "Willow Foxes", hours), "Willow Foxes", current_yes_bid=bid
    )


def _out_since(history, hours, last_read=None, **fields):
    """The Foxes are out. Their verdict set the price to 0 and said when, and nobody read it again."""
    return _with_option(
        _drop(history, "Willow Foxes", range(last_read or hours)),
        "Willow Foxes",
        **{
            "is_winner": False,
            "resolution_source": "api_settlement",
            "current_probability": 0.0,
            "price_changed_at": DAILY.as_of - hours * HOUR,
            "last_updated": DAILY.as_of - HOUR,
            **fields,
        },
    )


def _stored_at_nothing(history, hours):
    """Nobody noted when they went out, and each poll since then has stored the 0."""
    out = _out_since(
        history, hours, last_read=1, current_yes_bid=0.0, current_yes_ask=1.0, price_changed_at=None
    )
    return _recast(out, "Willow Foxes", range(hours), probability=0.0, yes_bid=0.0, yes_ask=1.0)


def _out_at_one_cent(history, hours):
    """Nobody bid on them for weeks, and their verdict left that price alone."""
    return _out_since(
        _recast(history, "Willow Foxes", range(400), yes_bid=0.0),
        hours,
        current_probability=0.01,
        current_yes_bid=0.0,
        price_changed_at=DAILY.as_of - 400 * HOUR,
        last_updated=DAILY.as_of - 99 * HOUR,
    )


def _last_read_18_days_ago(history):
    row = next(r for r in history.rows if r.outcome_id == _oid(history, "Willow Foxes"))
    readings = [
        replace(row, id=next(_ids), captured_at=DAILY.as_of - timedelta(days=days))
        for days in (19, 18)
    ]
    history = _drop(history, "Willow Foxes", range(400))
    return replace(history, rows=(*history.rows, *readings))


def _out_for_two_weeks(history, **fields):
    return _out_since(_last_read_18_days_ago(history), 400, **fields)


def _last_read_ten_days_ago(history, bid=0.01):
    """The Foxes' only readings are 12% twelve days ago and 2% ten days ago."""
    row = next(r for r in history.rows if r.outcome_id == _oid(history, "Willow Foxes"))
    readings = [
        replace(
            row,
            id=next(_ids),
            captured_at=DAILY.as_of - timedelta(days=days),
            probability=p,
            yes_bid=b,
            yes_ask=p + 0.01,
        )
        for days, p, b in ((12, 0.12, 0.11), (10, 0.02, bid))
    ]
    history = _drop(history, "Willow Foxes", range(400))
    return replace(history, rows=(*history.rows, *readings))


def _without_a_price_tonight(history):
    """They lost it some time after their last reading. The note of it says five hours ago."""
    return _with_option(
        history,
        "Willow Foxes",
        current_probability=None,
        current_yes_bid=0.0,
        price_changed_at=DAILY.as_of - 5 * HOUR,
    )


def _no_price_at_midnight(history, **morning):
    """No reading of theirs has ever been stored before midnight. Their row was written at nine."""
    history = _with_option(
        _drop(history, "Willow Foxes", range(400)),
        "Willow Foxes",
        **{
            "current_probability": None,
            "current_yes_bid": None,
            "current_yes_ask": None,
            "price_changed_at": None,
            **morning,
        },
    )
    return _written(history, AT_NINE)


#: The Seals, Owls, Comets and Foxes a week ago and now, what is special about the Foxes, and what
#: the page printed for the Seals on each day.
FOXES = {
    # fmt: off
    "held back tonight": (
        ((20, 44), (21, 9), (50, 48), (10, 10)),
        lambda h: replace(h, withheld_ids=frozenset({_oid(h, "Willow Foxes")})), [20, 20, 20, 44]),
    "without a price since half an hour into the week": (
        ((20, 44), (19, 10), (62, 54), (2, 2)), lambda h: _gone(h, 167.5, 0.0),
        [19, 20, 20, 27, 34, 41, 41, 41]),
    "without a price since the week began": (
        ((22, 45), (21, 9), (46, 38), (4, 6)), lambda h: _gone(h, 168, None),
        [22, 22, 22, 29, 37, 45, 45, 45]),
    "without a price, and not for want of a bid": (
        ((18, 38), (20, 8), (54, 47), (1, 1)), lambda h: _gone(h, 240, None),
        [18, 18, 18, 24, 31, 38, 38, 38]),
    # A bid of two cents and an offer of 98 make no price, and the poll stores neither.
    "never priced, though somebody bids on them": (
        ((18.5, 44), (19.5, 8), (58.5, 46), (2, 2)), _no_price_at_midnight,
        [19, 19, 19, 27, 35, 44, 44, 44]),
    "never priced, and nobody bids on them": (
        ((18.5, 44), (19.5, 8), (58.5, 46), (2, 2)),
        lambda h: _no_price_at_midnight(h, current_yes_bid=0.0), [18, 18, 18, 26, 35, 43, 44, 44]),
    # Without their line the page makes 100 of the other three, and the Seals were 19.
    "never priced, and perhaps listed since": (
        ((18.5, 44), (19.5, 8), (58.5, 46), (2, 2)),
        lambda h: _with_option(
            _no_price_at_midnight(h, current_yes_bid=0.0), "Willow Foxes", id=9_000_000,
            opening_captured_at=None), None),
    "priced for the first time since midnight": (
        ((18.5, 44), (19.5, 8), (58.5, 46), (2, 2)),
        lambda h: _no_price_at_midnight(h, current_probability=0.02, current_yes_bid=0.01), None),
    "with a price that nobody bid on a week ago": (
        ((20, 44), (19, 10), (60, 33), (10, 10)), _nobody_bids_then,
        [20, 18, 18, 26, 35, 45, 46, 46]),
    # Beside an empty bid the others are 96, whether the Foxes' last price was still there or not.
    "last read ten days ago, when nobody bid on them": (
        ((18.5, 44), (19.5, 8), (58.5, 46), (2, 2)),
        lambda h: _without_a_price_tonight(_last_read_ten_days_ago(h, bid=0.0)),
        [18, 18, 18, 26, 35, 43, 44, 44]),
    "last read ten days ago, when somebody bid on them": (
        ((18.5, 44), (19.5, 8), (58.5, 46), (2, 2)),
        lambda h: _without_a_price_tonight(_last_read_ten_days_ago(h)), None),
    "at one cent, which somebody bids": (
        ((20, 44), (19, 10), (69, 50), (1, 1)), _at_a_cent, [18, 18, 18, 26, 34, 41, 42, 42]),
    "at a price that their own book rules out": (
        ((20, 44), (21, 9), (50, 48), (10, 10)),
        lambda h: _recast(
            _with_option(h, "Willow Foxes", current_yes_bid=0.30, current_yes_ask=0.32),
            "Willow Foxes", range(400), yes_bid=0.30, yes_ask=0.32), [20, 20, 20, 28, 36, 44, 44]),
    "at a price above what anybody asks for them": (
        ((20, 44), (21, 9), (50, 48), (10, 10)),
        lambda h: _recast(
            _with_option(h, "Willow Foxes", current_yes_bid=0.04, current_yes_ask=0.06),
            "Willow Foxes", range(400), yes_bid=0.04, yes_ask=0.06), [20, 20, 20, 28, 36, 44, 44]),
    "out for four days": (
        ((20, 40), (20, 8), (49, 56), (3, 3)), lambda h: _out_since(h, 100),
        [22, 22, 22, 28, 34, 38, 38, 38]),
    "out for four days, and nobody bids on them": (
        ((20, 40), (20, 8), (57, 47), (3, 3)), lambda h: _out_since(h, 100, current_yes_bid=0.0),
        [20, 20, 20, 27, 34, 42, 42, 42]),
    "out for four days, and their row is as old": (
        ((20, 40), (20, 8), (57, 47), (3, 3)),
        lambda h: _out_since(h, 100, current_yes_bid=0.0, last_updated=DAILY.as_of - 100 * HOUR),
        [20, 20, 20, 27, 34, 42, 42, 42]),
    "out for four days, and stored at 0 since": (
        ((20, 40), (20, 8), (57, 47), (3, 3)), lambda h: _stored_at_nothing(h, 100),
        [20, 20, 20, 27, 34, 42, 42, 42]),
    "out since hours after the week began, and last read hours before it": (
        ((20, 44), (19, 8), (60, 49), (10, 10)), lambda h: _out_since(h, 160, last_read=175), None),
    "out since hours after the week began, and read until then": (
        ((20, 44), (19, 8), (60, 49), (10, 10)), lambda h: _out_since(h, 160),
        [18, 20, 20, 28, 35, 43, 44, 44]),
    "out since some day of the week": (
        ((20, 44), (19, 8), (60, 49), (10, 10)),
        lambda h: _out_since(h, 150, price_changed_at=None), [18, 44]),
    "out since some day of the week, with the date of an older price": (
        ((20, 44), (19, 8), (60, 49), (10, 10)),
        lambda h: _out_since(h, 150, price_changed_at=DAILY.as_of - 300 * HOUR), [18, 44]),
    "out since some day, and last read an hour before the week began": (
        ((20, 44), (19, 8), (60, 49), (10, 10)),
        lambda h: _out_since(h, 169, price_changed_at=None), None),
    "out since some day before the week": (
        ((20, 44), (19, 8), (60, 49), (10, 10)),
        lambda h: _out_since(h, 175, price_changed_at=None, last_updated=DAILY.as_of - 170 * HOUR),
        [20, 20, 20, 28, 44, 44]),
    "out for four days, with the price that nobody bid on": (
        ((18, 38), (20, 8), (60, 53), (1, 1)), lambda h: _out_at_one_cent(h, 100),
        [18, 18, 18, 25, 38, 38, 38]),
    "out for four days, and their price was taken away": (
        ((20, 40), (20, 8), (57, 47), (3, 3)),
        lambda h: _out_since(h, 100, current_probability=None, current_yes_bid=0.0),
        [20, 20, 20, 26, 33, 40, 40, 40]),
    # An empty bid rounds the others to 95, until a verdict. When that came, nobody can tell.
    "without a price for ten days, and out since some day": (
        ((20, 44), (20, 8), (57, 46), (2, 2)),
        lambda h: _with_option(
            _gone(h, 240, 0.0), "Willow Foxes", is_winner=False, resolution_source="api_settlement",
            last_updated=DAILY.as_of - HOUR), [20, 20, 20, 28, 44, 44]),
    "out for two weeks": (
        ((18, 40), (19, 8), (57, 47), (3, 3)), _out_for_two_weeks,
        [19, 19, 19, 27, 34, 42, 42, 42]),
    # A row that nobody wrote for a week prints a dash, and the others are no longer shares of 100.
    "out for two weeks, and their row is as old": (
        ((18, 40), (19, 8), (57, 47), (3, 3)),
        lambda h: _out_for_two_weeks(h, last_updated=DAILY.as_of - 400 * HOUR),
        [18, 18, 18, 25, 32, 40, 40, 40]),
    "out for two weeks, and their row got too old during this one": (
        ((18, 40), (19, 8), (57, 47), (3, 3)),
        lambda h: _out_for_two_weeks(h, last_updated=DAILY.as_of - 326 * HOUR), None),
    "never priced, and out for two weeks": (
        ((18.5, 44), (19.5, 8), (58.5, 46), (2, 2)), lambda h: _out_since(h, 336, last_read=400),
        [19, 19, 19, 28, 36, 45, 45, 45]),
    "never priced, and out since this week": (
        ((20, 44), (20, 8), (59, 46), (2, 2)), lambda h: _out_since(h, 99, last_read=400),
        [20, 20, 20, 28, 36, 45, 45, 45]),
    "last read ten days ago, at less than before": (
        ((20, 44), (20, 8), (57, 47), (2, 2)), _last_read_ten_days_ago, [20, 20, 20, 36, 44, 44]),
    "not read a week ago, and that changes no printed number": (
        ((20, 44), (20, 8), (57, 53), (2, 2)),
        lambda h: _drop(h, "Willow Foxes", range(150, 190)),
        [20, 20, 20, 27, 34, 41, 41, 41]),
    # A row that nobody wrote for a week prints a dash.
    "not read for 18 days, and neither was their row": (
        ((20, 44), (21, 9), (50, 48), (10, 10)),
        lambda h: _with_option(
            _last_read_18_days_ago(h), "Willow Foxes", last_updated=DAILY.as_of - timedelta(days=18)),
        [20, 20, 20, 28, 44, 44]),
    "their row was seven days behind the last poll, to the minute": (
        ((20, 44), (21, 9), (50, 48), (10, 10)), lambda h: _left_behind(h, 169), None),
    "their row was half an hour less than seven days behind": (
        ((20, 44), (21, 9), (50, 48), (10, 10)), lambda h: _left_behind(h, 168.5),
        [20, 20, 20, 27, 33, 40, 40, 40]),
    "perhaps listed this week, and never priced": (
        ((20, 44), (19, 8), (61, 43), (2, 2)),
        lambda h: _with_option(
            _no_price_at_midnight(h, current_yes_bid=0.0), "Willow Foxes", id=9_000_000,
            opening_captured_at=None, last_updated=DAILY.as_of - HOUR), [20, 20, 20, 28, 44]),
    # The last poll found nobody who bids on them. Since then their row, and the page, say otherwise.
    "somebody bids on them again, and only their row says so": (
        ((20, 44), (21, 9), (50, 48), (10, 10)),
        lambda h: _recast(h, "Willow Foxes", {1}, yes_bid=0.0), "unsteady_now"),
    "nobody bids on them any more, and only their row says so": (
        ((18.5, 43.6), (19.5, 8.2), (60, 46.7), (2, 2)),
        lambda h: _with_option(
            h, "Willow Foxes", current_probability=None, current_yes_bid=0.0,
            price_changed_at=DAILY.as_of - 300 * HOUR), [18, 18, 18, 26, 35, 43, 43, 43]),
    "not read for eight hours, and neither was their row": (
        ((20, 44), (21, 9), (50, 48), (10, 10)),
        lambda h: _with_option(
            _drop(h, "Willow Foxes", range(8)), "Willow Foxes",
            last_updated=DAILY.as_of - 9 * HOUR), [20, 20, 20, 27, 33, 40, 40, 40]),
    # fmt: on
}


def _left_behind(history, hours):
    """Nobody has read the Foxes in this week, and their row was last stamped so long ago."""
    return _with_option(
        _drop(history, "Willow Foxes", range(169)),
        "Willow Foxes",
        last_updated=DAILY.as_of - hours * HOUR,
    )


async def _page_tonight(history):
    columns = [c for c in FoldedSnapshotPoint.__slots__ if c != "id"]
    readings = [{c: getattr(row, c) for c in columns} for row in history.rows]
    return await printed_on(
        history.market.id, [history.market], readings, DAILY.as_of, history.withheld_ids
    )


#: By nine their row was written again, and nobody can say what it said at midnight.
ONLY_AT_MIDNIGHT = (
    "held back tonight",
    "perhaps listed this week, and never priced",
    "out since some day of the week",
    "out since some day of the week, with the date of an older price",
)


@pytest.mark.parametrize("case", FOXES)
async def test_the_seals_share_beside_the_foxes(case):
    prices, change, seals = FOXES[case]
    names = ("Harbor Seals", "Bayview Owls", "Cedar Bay Comets", "Willow Foxes")
    history = change(
        _history({name: (then, then, now) for name, (then, now) in zip(names, prices)})
    )
    run = _run(history, kind=kinds.TWINS)
    if not isinstance(seals, list):
        reason = seals or "share_not_certain"
        assert run.cards == () and run.refusals[reason] >= 2, run.refusals
        return
    card = _only(run, kinds.TWINS)
    rows = {row["label"]: row for row in card["reveal"]["rows"]}
    assert [percent for _, percent in rows["Harbor Seals"]["path"]] == seals
    page = await _page_tonight(history)
    assert {name: row["now_percent"] for name, row in rows.items()} == {
        name: page[name] for name in rows
    }
    at_nine = _run(_written(history, AT_NINE), kind=kinds.TWINS)
    assert at_nine.cards == (() if case in ONLY_AT_MIDNIGHT else (card,)), at_nine


def test_a_day_is_opened_when_one_of_them_was_not_read_for_a_week():
    """Their row was left behind on the days after this one."""
    history = _wide(12)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    later = _written(history, DAILY.as_of + timedelta(days=9))
    later = _drop(later, "Willow Foxes", range(-216, 0))
    later = _with_option(later, "Willow Foxes", last_updated=DAILY.as_of - HOUR)
    assert card in _run(later, kind=kinds.TWINS).cards


def _without_the_comets(out, written=-HOUR, **fields):
    """The Comets went out ``out`` hours before midnight, and their row was last written later."""
    history = _written(_wide(12), DAILY.as_of + written)
    history = _drop(history, COMETS, range(-9, int(out)))
    return _run(
        _with_option(
            history,
            "Cedar Bay Comets",
            **{
                "is_winner": False,
                "resolution_source": "api_settlement",
                "current_probability": 0.0,
                "price_changed_at": DAILY.as_of - out * HOUR,
                **fields,
            },
        ),
        kind=kinds.TWINS,
    )


@pytest.mark.parametrize("written", [-HOUR, 9 * HOUR], ids=["before midnight", "after midnight"])
@pytest.mark.parametrize(
    "out, seals", [(190, "29% → 60%"), (160, "20% → 60%")], ids=["before the week", "since"]
)
def test_the_others_share_100_since_a_rival_is_out(out, seals, written):
    """Until then the rival had its share."""
    assert seals in {
        r["text"] for r in _only(_without_the_comets(out, written), kinds.TWINS)["reveal"]["rows"]
    }


@pytest.mark.parametrize("bid", [None, 0.0])
def test_a_rival_that_is_out_may_have_no_price_at_all(bid):
    """Some sources settle it at 0, and some take its price away."""
    run = _without_the_comets(190, -189 * HOUR, current_probability=None, current_yes_bid=bid)
    assert run.refusals["unreadable_market"] == 0, run.refusals
    assert "22% → 49%" in {r["text"] for r in _only(run, kinds.TWINS)["reveal"]["rows"]}


def test_a_rival_that_went_out_around_midnight():
    """Out in the night, it has its share of a Daily card. Out in the last hour before midnight, it
    has none on the page and one on the chart, so there is no card."""
    card = _only(_without_the_comets(-2, 9 * HOUR), kinds.TWINS)
    assert "20% → 44%" in {r["text"] for r in card["reveal"]["rows"]}
    assert _without_the_comets(0.5).refusals["share_not_certain"] == 4


@pytest.mark.parametrize(
    "read_again", [True, False], ids=["read after midnight", "not read after midnight"]
)
def test_nobody_noted_when_in_the_night_a_rival_went_out(read_again):
    """A price of its own after midnight tells that it was still in at midnight."""
    history = _drop(_written(_wide(12), AT_NINE), COMETS, range(-9, -read_again))
    history = _with_option(
        history,
        "Cedar Bay Comets",
        is_winner=False,
        resolution_source="api_settlement",
        current_probability=0.0,
        price_changed_at=None,
    )
    run = _run(history, kind=kinds.TWINS)
    assert len(run.cards) == read_again, run.refusals
    assert run.refusals["share_not_certain"] == (0 if read_again else 4)


def test_the_rival_s_own_row_says_that_it_was_read():
    """No price of the Comets was stored for eight hours, but their row was written an hour ago."""
    assert _run(_drop(_wide(), "Cedar Bay Comets", range(9)), kind=kinds.TWINS).cards


@pytest.mark.parametrize(
    "rivals",
    [
        {"Cedar Bay Comets": (88, 80, 56)},
        {"Cedar Bay Comets": (50, 45, 30), "Willow Foxes": (38, 35, 26)},
    ],
    ids=len,
)
@pytest.mark.parametrize(
    "hours", [range(240), range(150, 200), range(40)], ids=["all week", "a week ago", "now"]
)
def test_the_only_price_on_a_list_of_three_is_held_back(rivals, hours):
    """559 A: the page prints a dash for it. On a list of two it prints the price."""
    cup = _history({"Harbor Seals": (12, 20, 44), **rivals})
    for name in rivals:
        cup = _drop(cup, name, hours)
        if 1 in hours:
            _with_option(
                cup,
                name,
                current_probability=None,
                current_yes_bid=0.0,
                current_yes_ask=0.03,
                price_changed_at=DAILY.as_of - 41 * HOUR,
            )
    film = _history(
        {
            "Paper Lanterns": (30, 21, 9),
            "Salt and Cedar": (40, 44, 51),
            "Night Ferry": (30, 35, 40),
        },
        title="2026 Larkspur Prize Winner",
        category="entertainment",
    )
    run = _run(cup, film, kind=kinds.TWINS)
    assert bool(run.cards) is (len(rivals) == 1), run.refusals
    gone_now = len(rivals) if 1 in hours else 0
    assert run.refusals["price_withheld"] == gone_now + (len(rivals) == 2)


@pytest.mark.parametrize("source, dealt", [("api_settlement", True), ("game_score", False)])
def test_the_last_open_contender_of_a_list_with_a_result_keeps_its_price(source, dealt):
    """559 A lets it go once the venue itself has given a result for a rival."""
    cup = _history(
        {
            "Harbor Seals": (12, 20, 44),
            "Cedar Bay Comets": (50, 45, 30),
            "Willow Foxes": (38, 35, 26),
        }
    )
    long_ago = DAILY.as_of - 400 * HOUR
    for name in ("Cedar Bay Comets", "Willow Foxes"):
        cup = _with_option(
            _drop(cup, name, range(400)),
            name,
            is_winner=False,
            resolution_source=source,
            current_probability=None,
            current_yes_bid=0.0,
            current_yes_ask=1.0,
            price_changed_at=long_ago,
            last_updated=long_ago,
        )
    film = _history(
        {
            "Paper Lanterns": (30, 21, 9),
            "Salt and Cedar": (40, 44, 51),
            "Night Ferry": (30, 35, 40),
        },
        title="2026 Larkspur Prize Winner",
        category="entertainment",
    )
    run = _run(cup, film, kind=kinds.TWINS)
    assert bool(run.cards) is dealt, run.refusals
    assert all(not kinds.card_faults(card, [cup, film], DAILY) for card in run.cards)


def test_a_price_has_to_stand_for_half_of_the_time_and_no_longer():
    """At 44% for five of the last eight hours."""
    before = dict(probability=0.20, yes_bid=0.19, yes_ask=0.21)
    history = _recast(_history(PELL), "Harbor Seals", range(7, 60), **before)
    assert _run(history, kind=kinds.TWINS).cards


def test_what_was_read_after_midnight_does_not_steady_the_price_of_midnight():
    """One reading in the last eight hours. That its price stood until noon is later news."""
    history = _history(PELL)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    history = _drop(history, "Harbor Seals", (3, 5, 7))
    history = _recast(
        history, "Harbor Seals", [1], valid_until=DAILY.as_of + 12 * HOUR, reading_count=13
    )
    assert kinds.card_faults(card, [history], DAILY) == ["unsteady_now"]


def test_a_contender_that_the_chart_does_not_draw_is_in_no_card(monkeypatch):
    monkeypatch.setattr(kinds, "_build_market_outcome_series", lambda *a, **k: {})
    assert _run(_history(PELL)).refusals["share_not_certain"] == 5
    # And no chart is drawn for a list without a contender.
    monkeypatch.setattr(kinds, "_build_market_outcome_series", None)
    assert _run(_history(PELL, spread=0.4)).refusals["loose_prices"] == 5


# --- the thresholds, on the printed numbers and on the numbers behind them ----------------


def _line(
    label, then, now, *, market=1, world="sports", line="to win the 2026 Pell Cup", field=5, **more
):
    """One contender's two ends, as the reader of a market's history would hand them over."""
    fields = dict(
        market_id=market,
        outcome_id=zlib.crc32(f"{market}|{label}".encode()),
        label=label,
        line=line,
        world=world,
        field_size=field,
        window_days=7,
        then_at=DAILY.baseline(7),
        now_at=DAILY.as_of - HOUR,
        then_probability=then / 100,
        now_probability=now / 100,
        then_percent=int(then + 0.5),
        now_percent=int(now + 0.5),
        source_then=then / 100,
        source_now=now / 100,
        path=(),
    )
    return kinds.Trajectory(**{**fields, **more})


@pytest.mark.parametrize(
    "up, down, fault",
    [
        ((20, 44), (21, 9), None),
        ((20, 28), (22, 13), None),  # exactly +8, and 15 apart now
        ((20, 27), (20, 9), "rise_too_small"),
        ((20, 44), (20, 14), "fall_too_small"),
        ((20, 44), (20, 13), None),  # exactly -7
        ((20, 44), (23, 9), "baselines_apart"),
        ((20, 44), (22, 9), None),  # exactly two apart
        ((20, 28), (22, 15), "gap_too_small"),  # 8 up and 7 down, but 13 apart now
        ((19.6, 44), (22.4, 9), "baselines_apart"),  # prints 20 and 22, and 2.8 apart
        ((19.6, 27.5), (20, 9), "rise_too_small"),  # prints 20 to 28, and rose 7.9
        ((20, 44), (19.6, 13.4), "fall_too_small"),  # prints 20 to 13, and fell 6.2
        ((20, 28.4), (19.6, 12.4), None),
        ((20, 27.6), (20, 12.9), "rise_too_small"),
        ((20, 9), (21, 44), "rise_too_small"),  # the pair in the wrong order
    ],
)
def test_twin_thresholds(up, down, fault):
    assert kinds.twin_fault(_line("Harbor Seals", *up), _line("Bayview Owls", *down)) == fault


@pytest.mark.parametrize(
    "up, down, printed, fault",
    [
        ((20.3, 44), (18.4, 9), (21, 44, 18, 9), "baselines_apart"),
        ((20.6, 28.7), (20.4, 9), (21, 28, 20, 9), "rise_too_small"),
        ((20.3, 44), (20.4, 13.3), (20, 44, 20, 14), "fall_too_small"),
        ((19.6, 27.7), (19.4, 12.3), (19, 27, 20, 13), "gap_too_small"),
    ],
)
def test_twins_keep_their_distance_on_the_card_as_well(up, down, printed, fault):
    """A page shares 100 out, so 20.3% can be its 21% and 18.4% its 18%."""
    up, down = _line("Harbor Seals", *up), _line("Bayview Owls", *down)
    assert kinds.twin_fault(up, down) is None
    up = replace(up, then_percent=printed[0], now_percent=printed[1])
    down = replace(down, then_percent=printed[2], now_percent=printed[3])
    assert kinds.twin_fault(up, down) == fault


@pytest.mark.parametrize(
    "starts, said", [((20, 21), 20), ((18, 19), 20), ((23, 24), 25), ((22, 24), 23)]
)
def test_twins_start_around_a_number_that_is_near_both(starts, said):
    assert kinds._around(*starts) == kinds._around(*reversed(starts)) == said


def test_twins_are_fifteen_apart_behind_the_print_as_well():
    """28 and 13 on the card, 27.6 and 13.4 behind it: 14.2 apart."""
    up = _line("Harbor Seals", 19.5, 27.6)
    down = _line("Bayview Owls", 20.5, 13.4)
    assert up.now_percent - down.now_percent == 15
    assert kinds.twin_fault(up, down) == "gap_too_small"


@pytest.mark.parametrize(
    "left, right, fault",
    [
        # fmt: off
        (
            {}, {"label": "harbor seals", "market": 2, "line": "to win the 2026 Rowan Shield"},
            "same_contender"),
        (
            {}, {"label": "Harbor Seals F.C.", "market": 2, "line": "to win the 2026 Rowan Shield"},
            "same_contender"),
        # A venue that lists cities calls them so.
        (
            {}, {"label": "Harbor", "market": 2, "line": "to win the 2026 Rowan Shield"},
            "same_contender"),
        ({}, {"label": "Bayview Owls", "market": 2}, "same_contest_twice"),
        ({"field": 2}, {"label": "Bayview Owls", "field": 2}, "mirror_field"),
        (
            {"world": None},
            {"label": "Paper Lanterns", "market": 2, "line": "to win the 2026 Larkspur Prize"},
            "world_unknown"),
        # fmt: on
    ],
)
def test_two_lines_that_are_one_story_are_not_twins(left, right, fault):
    label = right.pop("label")
    assert (
        kinds.twin_fault(_line("Harbor Seals", 20, 44, **left), _line(label, 21, 9, **right))
        == fault
    )


@pytest.mark.parametrize("shared, fault", [(2, None), (3, "same_contest_twice")])
def test_two_contests_are_one_when_half_of_the_names_are_the_same(shared, fault):
    names = [("seals",), ("owls",), ("comets",), ("herons",), ("foxes",), ("terns",)]
    other = [*names[:shared], *((f"{n[0]}-2",) for n in names[shared:])]
    up = _line("Ada Quill", 20, 44, rivals=frozenset(names))
    line = "to win the 2026 Rowan Shield"
    down = _line("Jo Pike", 21, 9, market=2, line=line, rivals=frozenset(other))
    assert kinds.twin_fault(up, down) == fault


def test_one_contest_under_two_titles_is_known_by_its_contenders():
    """Two venues list the same three teams, each in its own words."""
    one = {"Lake City": (12, 20, 44), "Bayview": (25, 27, 24), "Tarn": (63, 53, 32)}
    two = {
        "Bayview Owls": (25, 21, 9),
        "Lake City Comets": (30, 30, 46),
        "Tarn Gulls": (45, 49, 45),
    }
    title = "Pell Cup season champion 2026"
    assert _run(_history(one), _history(two, title=title), kind=kinds.TWINS).cards == ()
    others = dict(zip(("Bayview Owls", "Marsh Kites", "Mill Herons"), two.values()))
    run = _run(_history(one), _history(others, title=title), kind=kinds.TWINS)
    assert len(run.cards) == 1, run.refusals


@pytest.mark.parametrize(
    "moves, fault",
    [
        ([(20, 35), (22, 24), (18, 17)], None),
        ([(20, 25), (22, 22), (18, 17)], None),  # +5, and five clear
        ([(20, 24), (30, 20), (18, 10)], "climb_too_small"),
        ([(20, 35), (22, 33), (18, 17)], "margin_too_small"),  # +15 and +11
        ([(20, 35), (22, 32), (18, 17)], None),  # +15 and +10: exactly five
        ([(20, 34.6), (20, 29.9), (18, 17)], "margin_too_small"),  # prints five, 4.7 behind it
        ([(20, 35), (22, 24)], "too_few_options"),
        ([(20, 35), (22, 24), (18, 17), (19, 19), (21, 20)], "too_many_options"),
        ([(5, 35), (45, 40), (18, 17)], None),  # exactly 40 apart a week ago
        ([(5, 35), (46, 40), (18, 17)], "not_comparable"),
        ([(20.4, 25), (22, 20), (18, 17)], "climb_too_small"),  # prints five, 4.6 behind it
    ],
)
def test_riser_thresholds(moves, fault):
    lines = [_line(f"Contender {c}", *m) for c, m in zip("VWXYZ", moves)]
    assert kinds.riser_fault(lines) == fault


def test_a_climb_and_its_margin_are_five_points_on_the_card_as_well():
    """A page shares 100 out, so 20.45% can be its 21%, and 30.4% its 31%."""
    top = _line("Harbor Seals", 20.45, 25.45)
    rest = [_line("Bayview Owls", 20.4, 20.4), _line("Cedar Bay Comets", 20.3, 12)]
    assert kinds.riser_fault([top, *rest]) is None
    low = replace(top, then_percent=21)
    assert kinds.riser_fault([low, *rest]) == "climb_too_small"
    top, near = _line("Harbor Seals", 20.45, 35.45), _line("Bayview Owls", 20.4, 30.4)
    assert kinds.riser_fault([top, near, rest[1]]) is None
    near = replace(near, now_percent=31)
    assert kinds.riser_fault([top, near, rest[1]]) == "margin_too_small"


@pytest.mark.parametrize(
    "then, now, source_move, fault",
    [
        (20, 30, 5.0, None),  # half of it comes from the source
        (20, 30, 4.9, "not_in_the_source"),
        (20, 10, -5.0, None),
        (20, 10, 5.0, "not_in_the_source"),
        (20, 25, 0.0, "not_in_the_source"),
        (20, 24, 0.0, None),  # a small one may be the others' doing
        (1, 5, 4.0, None),
        (0, 5, 5.0, "outside_the_dealt_range"),  # "less than one" is no number
        (20, 4, -16.0, "outside_the_dealt_range"),
        (20, 95, 75.0, None),
        (20, 96, 76.0, "outside_the_dealt_range"),
    ],
)
def test_the_two_ends_of_a_line(then, now, source_move, fault):
    assert kinds._ends_fault(then, now, source_move) == fault


def test_a_field_deals_the_three_who_started_nearest_to_its_climber():
    """The furthest have the first ids."""
    peers = [
        _line(f"Contender {c}", percent, percent, outcome_id=place)
        for place, (c, percent) in enumerate(zip("VWXYZ", (41, 36, 31, 26, 21)))
    ]
    _, *beside = kinds._field_riser([_line("Harbor Seals", 20, 40), *peers])
    assert {t.then_percent for t in beside} == {31, 26, 21}


def _contests(*peers, worlds=("sports",) * 9):
    """The Seals, up from 20% to 40% in one contest, and others that stood still in theirs."""
    lines = [_line("Harbor Seals", 20, 40, world=worlds[0])]
    for (name, percent, market), world in zip(peers, worlds[1:]):
        line = f"to win the 2026 Shield {market}"
        peer = _line(name, percent, percent, market=market, line=line, world=world)
        lines.append(peer)
    return lines


def test_one_contender_is_not_two_options_of_a_card():
    lines = _contests(("Harbor Seals", 21, 2), ("Marsh Kites", 18, 3))
    assert kinds.riser_fault(lines) == "same_contender"


@pytest.mark.parametrize(
    "worlds, fault",
    [
        (("sports", "sports", "sports"), None),
        (("sports", "sports", "culture"), "world_unknown"),
        (("sports", None, "sports"), "world_unknown"),
        ((None, None, None), "world_unknown"),
    ],
)
def test_contenders_of_several_contests_come_from_one_known_world(worlds, fault):
    peers = ("Quarry Larks", 21, 2), ("Marsh Kites", 18, 3)
    lines = _contests(*peers, worlds=worlds)
    assert kinds.riser_fault(lines) == fault
    of_one_market = [_line(t.label, 20, t.now_percent, world=None) for t in lines]
    assert kinds.riser_fault(of_one_market) is None


@pytest.mark.parametrize(
    "peers, options",
    [
        # The nearest of each contest, and one of each.
        (
            [("Quarry Larks", 20, 2), ("Ferry Wolves", 21, 2), ("Marsh Kites", 23, 3)],
            {"Harbor Seals", "Quarry Larks", "Marsh Kites"},
        ),
        # 45% a week ago is not near 20%.
        (
            [("Quarry Larks", 20, 2), ("Ferry Wolves", 21, 4), ("Marsh Kites", 45, 3)],
            {"Harbor Seals", "Quarry Larks", "Ferry Wolves"},
        ),
        # The climber itself, in another contest.
        (
            [("Harbor Seals", 20, 2), ("Quarry Larks", 21, 4), ("Marsh Kites", 23, 3)],
            {"Harbor Seals", "Quarry Larks", "Marsh Kites"},
        ),
        # No more than four.
        (
            [
                ("Quarry Larks", 20, 2),
                ("Ferry Wolves", 21, 3),
                ("Marsh Kites", 22, 4),
                ("Mill Herons", 23, 5),
            ],
            {"Harbor Seals", "Quarry Larks", "Ferry Wolves", "Marsh Kites"},
        ),
        ([("Quarry Larks", 20, 2), ("Marsh Kites", 41, 3)], None),
    ],
)
def test_who_stands_beside_a_climber_of_another_contest(peers, options):
    cards = kinds._gathered_risers(_contests(*peers))
    assert [{t.label for t in card} for card in cards] == ([options] if options else [])


def test_one_who_climbed_nearly_as_much_leaves_the_place_to_the_next():
    close = _line("Mill Herons", 21, 37, market=2, line="to win the 2026 Tarn Bowl")
    lines = _contests(("Quarry Larks", 22, 3), ("Marsh Kites", 18, 4)) + [close]
    (card,) = kinds._gathered_risers(lines)
    assert {t.label for t in card} == {"Harbor Seals", "Quarry Larks", "Marsh Kites"}


def test_one_contender_is_dealt_in_one_card_of_two_contests():
    """The Seals lead both fields, and climbed a point more in the first."""
    cup = {
        "Harbor Seals": (20, 20, 36),
        "Bayview Owls": (22, 22, 20),
        "Willow Foxes": (28, 28, 22),
        "Mill Herons": (30, 30, 22),
    }
    shield = {
        "Harbor Seals": (21, 21, 36),
        "Quarry Larks": (22, 22, 20),
        "Marsh Kites": (27, 27, 22),
        "Gorse Gulls": (30, 30, 22),
    }
    title = "2026 Rowan Shield Winner"
    run = _run(_history(cup), _history(shield, title=title), kind=kinds.RISER)
    assert _only(run, kinds.RISER)["reveal"]["rows"][0]["move"] == 16


def test_one_contest_of_two_venues_is_dealt_once():
    """One lists cities and the other whole names, so the first reveal would give away the second."""
    cities = {" ".join(name.split()[:-1]): path for name, path in PELL.items()}
    run = _run(_history(PELL), _history(cities))
    assert sorted(card["kind"] for card in run.cards) == [kinds.RISER, kinds.TWINS]


def test_each_world_is_gathered_by_itself():
    """Two singers started nearer to the Seals than the other clubs did."""
    lines = _contests(("Quarry Larks", 11, 2), ("Marsh Kites", 12, 3))
    for market, (name, now) in enumerate([("Ada Quill", 37), ("Jo Pike", 21), ("Una Vale", 21)], 5):
        title = f"to win the 2026 Pell Prize {market}"
        lines.append(_line(name, 21, now, market=market, world="screen", line=title))
    fields = [kinds._Field(t.market_id, world=t.world, lines=[t]) for t in lines]
    cards = kinds._risers(fields, Counter())
    assert [[t.label for t in card[:1]] for card in cards] == [["Ada Quill"], ["Harbor Seals"]]
    assert [len({t.world for t in card}) for card in cards] == [1, 1]


def test_no_contender_is_gathered_who_is_on_a_card_already():
    """The Seals lead their own field. Gathered, the next climber needs two others beside it."""
    peers = ("Quarry Larks", 21, 2), ("Marsh Kites", 18, 3), ("Gorse Gulls", 22, 4)
    seals, *others = _contests(*peers)
    field = [seals, _line("Bayview Owls", 20, 9), _line(COMETS, 30, 27)]
    climber = _line("Mill Herons", 19, 34, market=5, line="to win the 2026 Tarn Bowl")
    fields = [
        kinds._Field(place, world=lines[0].world, lines=lines)
        for place, lines in enumerate([field, *([t] for t in (*others, climber))])
    ]
    cards = kinds._risers(fields, Counter())
    assert [card[0].label for card in cards] == ["Harbor Seals", "Mill Herons"]


def test_one_who_started_too_far_away_is_not_offered():
    """46 points from the Seals a week ago. The other three are near enough."""
    field = {
        "Harbor Seals": (10, 10, 30),
        "Bayview Owls": (20, 20, 18),
        "Cedar Bay Comets": (30, 30, 28),
        "Willow Foxes": (56, 56, 50),
    }
    card = _only(_run(_history(field, exclusive=False), kind=kinds.RISER), kinds.RISER)
    dealt = {o["label"] for o in card["front"]["options"]}
    assert dealt == {"Harbor Seals", "Bayview Owls", "Cedar Bay Comets"}


def test_the_source_has_to_name_the_same_biggest_climber():
    """Two markets, two totals. The top share grew by 15, but its own price by less than another's."""
    top = _line("Harbor Seals", 20, 35, source_now=0.28)
    peer = _line(
        "Quarry Larks", 22, 29, market=2, line="to win the 2026 Rowan Shield", source_now=0.33
    )
    third = _line("Marsh Kites", 18, 17, market=3, line="to win the 2026 Alder Trophy")
    assert kinds.riser_fault([top, peer, third]) == "not_in_the_source"
    assert kinds.riser_fault([replace(top, source_now=0.34), peer, third]) is None


def test_the_other_options_are_the_ones_who_started_nearest():
    """Where a contender went plays no part in whether it is offered, so it is no clue."""
    field = {
        "Harbor Seals": (20, 20, 42),
        "Bayview Owls": (19, 19, 8),
        "Cedar Bay Comets": (22, 22, 14),
        "Port City Herons": (17, 17, 11),
        "Willow Foxes": (12, 12, 13),
        "Quarry Larks": (10, 10, 12),
    }
    card = _only(_run(_history(field), kind=kinds.RISER), kinds.RISER)
    assert {o["label"] for o in card["front"]["options"]} == {
        "Harbor Seals",
        "Bayview Owls",
        "Cedar Bay Comets",
        "Port City Herons",
    }


@pytest.mark.parametrize(
    "others, twin",
    [
        # fmt: off
        (
            {
                "Cedar Bay Comets": (21, 21, 33), "Bayview Owls": (20, 20, 8),
                "Port City Herons": (39, 39, 15)}, "Bayview Owls"),
        # Two fell from as near, and the one that fell further is the clearer card.
        (
            {
                "Bayview Owls": (20, 20, 12), "Cedar Bay Comets": (21, 21, 5),
                "Port City Herons": (39, 39, 39)}, "Cedar Bay Comets"),
        # fmt: on
    ],
)
def test_a_contender_who_fits_two_pairs_is_dealt_in_one(others, twin):
    history = _history({"Harbor Seals": (20, 20, 44), **others})
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    assert {o["label"] for o in card["front"]["options"]} == {"Harbor Seals", twin}


def test_a_bigger_climber_outside_the_options_stops_the_card():
    """A contender at 2% that reached 40% has a gap in its history. It still climbed the most."""
    field = {
        "Harbor Seals": (20, 20, 30),
        "Bayview Owls": (30, 30, 12),
        "Cedar Bay Comets": (28, 28, 11),
        "Port City Herons": (20, 20, 7),
        "Willow Foxes": (2, 2, 40),
    }
    history = _drop(_history(field), "Willow Foxes", range(73, 73 + 37))
    run = _run(history, kind=kinds.RISER)
    assert run.refusals["gap_in_history"] == 1
    assert run.cards == ()
    assert run.refusals["not_proved:bigger_climb_left_out"]


# --- parity with the market page -------------------------------------------------------


def test_every_percent_is_the_market_pages_own():
    """Three thirds print 34, 33 and 33. Each rounded alone would print 33 three times."""
    field = {
        "Harbor Seals": (10, 10, 100 / 3),
        "Bayview Owls": (45, 45, 100 / 3),
        "Cedar Bay Comets": (45, 45, 100 / 3),
    }
    card = _only(_run(_history(field), kind=kinds.RISER), kinds.RISER)
    assert sorted(row["now_percent"] for row in card["reveal"]["rows"]) == [33, 33, 34]


def test_a_field_over_a_hundred_is_shared_out_at_both_ends():
    """Prices that add to 120 are shares of 100 on the page, then and now."""
    field = {name: tuple(p * 1.2 for p in path) for name, path in PELL.items()}
    card = _only(_run(_history(field), kind=kinds.TWINS), kinds.TWINS)
    assert {r["text"] for r in card["reveal"]["rows"]} == {"20% → 44%", "21% → 9%"}


def test_a_list_prints_the_number_of_a_contender_s_own_page():
    """That yes-or-no page shares 100 out between Yes and No: 20.5% is 20% there, and alone 21%."""
    field = {
        "Harbor Seals": (12, 20.5, 43.5),
        "Bayview Owls": (25, 20.5, 8.5),
        "Cedar Bay Comets": (33, 30, 27),
    }
    plain = _history(field, exclusive=False)
    listed = replace(plain, own_pages=frozenset({_oid(plain, "Harbor Seals")}))
    card = _only(_run(listed, kind=kinds.TWINS), kinds.TWINS)
    rows = {row["label"]: row for row in card["reveal"]["rows"]}
    assert {name: row["text"] for name, row in rows.items()} == {
        "Harbor Seals": "20% → 43%",
        "Bayview Owls": "21% → 9%",
    }
    assert [percent for _, percent in rows["Harbor Seals"]["path"]][:3] == [20, 20, 20]
    assert kinds.card_faults(card, [listed], DAILY) == []
    assert kinds.card_faults(card, [plain], DAILY) != []
    without = _only(_run(plain, kind=kinds.TWINS), kinds.TWINS)
    assert "21% → 44%" in {row["text"] for row in without["reveal"]["rows"]}
    assert kinds.card_faults(without, [listed], DAILY) != []


def _without_a_price(history, name, hours):
    """Nobody has bid on this contender since ``hours`` before midnight."""
    oid, since = _oid(history, name), DAILY.as_of - timedelta(hours=hours)
    _with_option(
        history,
        name,
        current_probability=None,
        current_yes_bid=0.0,
        current_yes_ask=0.03,
        price_changed_at=since,
    )
    return _rows(history, lambda r: None if r.outcome_id == oid and r.captured_at >= since else r)


def test_a_contender_that_lost_its_price_takes_no_share_of_the_days_after():
    """The five summed to 100 until the poll of four days ago, which found no bid on the Foxes. The
    other four have summed to 91 to 93 since then, so the page no longer rounds the Seals up. At the
    moment of that poll the chart still draws their 28 and the page prints 27: that day is left out.
    """
    history = _without_a_price(_history(PELL), "Willow Foxes", 97)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    seals = next(row for row in card["reveal"]["rows"] if row["label"] == "Harbor Seals")
    assert [percent for _, percent in seals["path"]] == [20, 20, 20, 35, 43, 44, 44]


def test_a_contender_has_its_share_of_the_days_when_somebody_still_bid_on_it():
    """The Foxes' price has not moved for eight days, but tonight the last bid on it went away. The
    page holds it back from then on. Yesterday it counted: the Seals' 44 of 103 points made 43.
    """
    history = _recast(
        _history({**PELL, "Willow Foxes": (10, 10, 10)}), "Willow Foxes", range(1, 9), yes_bid=0.0
    )
    _with_option(
        history,
        "Willow Foxes",
        current_yes_bid=0.0,
        price_changed_at=DAILY.as_of - timedelta(days=8),
    )
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    seals = next(row for row in card["reveal"]["rows"] if row["label"] == "Harbor Seals")
    assert [percent for _, percent in seals["path"]] == [20, 20, 20, 27, 35, 42, 43, 44]


@pytest.mark.parametrize("hours", [1, 0])
@pytest.mark.parametrize("name", ["Harbor Seals", "Willow Foxes"])
def test_a_price_that_was_gone_at_midnight_does_not_come_back_by_noon(name, hours):
    """Its row was written again after midnight, and still without a price."""
    frozen = _without_a_price(_history(PELL), name, hours)
    at_midnight = _run(frozen)
    assert at_midnight.refusals["price_withheld"] == 1
    _with_option(frozen, name, last_updated=DAILY.as_of + 12 * HOUR)
    assert _run(frozen) == at_midnight


@pytest.mark.parametrize("still_there", [True, False], ids=["there", "gone again"])
def test_a_rival_s_first_price_in_the_night_leaves_the_days_before_it_open(still_there):
    """Nobody bid on the Foxes before two in the morning. Beside an empty bid the page rounds the
    others another way than beside any other dash, and the app stores no row that says which. Once
    they have had a price, nobody can prove the days before it again.
    """
    history = _without_a_price(_history(PELL), "Willow Foxes", 240)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    at = DAILY.as_of + 2 * HOUR
    first = FoldedSnapshotPoint(
        id=next(_ids),
        outcome_id=_oid(history, "Willow Foxes"),
        bookmaker="kalshi",
        probability=0.02,
        captured_at=at,
        yes_bid=0.01,
        yes_ask=0.03,
        last_price=0.02,
    )
    written = {"current_probability": 0.02, "current_yes_bid": 0.01} if still_there else {}
    gone_at = at if still_there else at + 2 * HOUR
    opened = replace(
        _with_option(
            history, "Willow Foxes", last_updated=gone_at, price_changed_at=gone_at, **written
        ),
        rows=(*history.rows, first),
    )
    assert kinds.card_faults(card, [opened], DAILY) == ["share_not_certain"]


@pytest.mark.parametrize(
    "unread",
    [(), range(1, 40), range(1, 180)],
    ids=["until midnight", "two days ago", "a week ago"],
)
def test_a_rival_written_again_in_the_night_may_have_had_its_price_at_midnight(unread):
    """With the Foxes' 10 the Seals' 44 of 103 points make 43, and without it 44. At midnight their
    row said 10. At nine it says 12, and the stored prices are all that is left of midnight.
    """
    frozen = _drop(_history({**PELL, "Willow Foxes": (10, 10, 10)}), "Willow Foxes", unread)
    texts = {
        r["text"] for r in _only(_run(frozen, kind=kinds.TWINS), kinds.TWINS)["reveal"]["rows"]
    }
    assert "20% → 43%" in texts
    at = DAILY.as_of + 3 * HOUR
    foxes = frozen.rows[-1]
    assert foxes.outcome_id == _oid(frozen, "Willow Foxes")
    later = replace(foxes, id=next(_ids), probability=0.12, captured_at=at)
    _with_option(
        frozen, "Willow Foxes", current_probability=0.12, last_updated=at, price_changed_at=at
    )
    opened = _run(replace(frozen, rows=(*frozen.rows, later)), kind=kinds.TWINS)
    if unread:
        assert opened.cards == () and opened.refusals["share_not_certain"], opened.refusals
    else:
        assert {r["text"] for r in _only(opened, kinds.TWINS)["reveal"]["rows"]} == texts


# --- what never reaches a player ----------------------------------------------------------


def _all_cards():
    film = _history(LARKSPUR, title="2026 Larkspur Prize Winner", category="entertainment")
    daily = _run(_history(PELL, days=32), film, windows=(7, 30)).cards
    rodeo = _run(_history(PELL, clock=RODEO), clock=RODEO).cards
    assert len(daily) >= 4 and rodeo
    return [*daily, *rodeo]


def test_the_front_gives_nothing_away():
    for card in _all_cards():
        front = json.dumps(card["front"], ensure_ascii=False)
        printed = {int(n) for n in re.findall(r"(\d+)%", front)}
        assert printed <= {card["evidence"]["baseline_percent"]}
        for word in (
            # fmt: off
            "answer", "reveal", "then_percent", "now_percent", "outcome_id", "market_id",
            "evidence", "→",
            # fmt: on
        ):
            assert word not in front


def test_the_front_says_what_moved_over_how_long_and_as_of_when():
    """A team that only "climbed" could have climbed in its table."""
    for card in _all_cards():
        front, days = card["front"], card["window_days"]
        asked = f"{front['context']} {front['prompt']}"
        assert re.search(r"\bchance\b|\d%", asked), asked
        assert (
            "A week ago" if card["kind"] == kinds.TWINS else f"over the last {days} days"
        ) in asked
        assert re.fullmatch(r"As of \w{3} \w{3} \d+, \d+:\d\d [AP]M PT", front["stamp"])


def test_the_order_of_the_options_does_not_depend_on_the_answer():
    first = 0
    for _ in range(40):
        card = _only(_run(_history(PELL), kind=kinds.TWINS), kinds.TWINS)
        first += card["reveal"]["answer"] == card["front"]["options"][0]["key"]
    assert 8 <= first <= 32


def test_no_card_uses_a_word_the_games_ban():
    for card in _all_cards():
        for text in _text({k: card[k] for k in ("front", "reveal")}):
            assert not has_banned_market_language(text), text
            assert not re.search(
                r"\b(?:bet|wager|gambl|odds|payout|stake|favou?rite|underdog|long ?shot|spread)",
                text,
                re.I,
            )
            assert not [rule for rule, pattern in _COPY_BAN_PATTERNS if pattern.search(text)], text
            assert not re.search(r"\b(?:questions?|markets?|futures|venues?)\b", text, re.I)
            assert not re.search(r"\b(?:kalshi|polymarket|traders?|whales?)\b", text, re.I)
            assert "—" not in text and "–" not in text


def test_prompts_are_the_only_interrogative_lines():
    for card in _all_cards():
        front = card["front"]
        assert front["prompt"].endswith("?")
        rest = _text({k: v for k, v in front.items() if k != "prompt"}) + _text(card["reveal"])
        assert not any("?" in text for text in rest)


# --- the validator, against cards that were changed after they were built ---------------------


def _at(node, path):
    for key in path:
        node = node[key]
    return node


def _tampered(card, path, value):
    out = json.loads(json.dumps(card))
    node = out
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return out


def test_the_validator_passes_every_generated_card():
    history = _history(PELL, days=32)
    run = _run(history, windows=(7, 30))
    assert run.cards
    for card in run.cards:
        assert kinds.card_faults(card, [history], DAILY) == []


@pytest.mark.parametrize(
    "path, value",
    [
        (("reveal", "answer"), "other"),
        (("reveal", "rows", 0, "then_percent"), 30),
        (("reveal", "rows", 0, "move"), 24.0),  # the apps read a whole number
        (("reveal", "rows", 0, "now_percent"), 31),
        (("reveal", "rows", 0, "text"), "20% → 90%"),
        (("reveal", "headline"), "Bayview Owls surged."),
        (("reveal", "detail"), "Harbor Seals went from 20% to 44% in 30 days."),
        (("front", "context"), "A week ago, both were around 40%."),
        (("front", "prompt"), "Which one is the best bet?"),
        (("front", "stamp"), "As of Fri Oct 2, 12:00 AM PT"),
        (("front", "options", 0, "label"), "Cedar Bay Comets"),
        (("front", "options", 0, "line"), "to win the 2025 Pell Cup"),
        (("as_of",), "2025-10-02T07:00:00+00:00"),
        (("good_until",), "2025-11-01T07:00:00+00:00"),
        (("window_days",), 30),
        (("window_days",), 7.0),
        (("surface",), "rodeo"),
        (("kind",), "biggest_riser"),
        (("pairing",), "cross_world"),
        (("card_id",), "diverging_twins-7d-0000000000000000"),
        (("evidence", "options", 0, "outcome_id"), 999999),
        (("evidence", "options", 0, "source_now"), "a little off"),
        (("evidence", "baseline_percent"), 44),
    ],
    ids=lambda v: ".".join(map(str, v)) if isinstance(v, tuple) else None,
)
def test_the_validator_refuses_a_changed_card(path, value):
    history = _history(PELL)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    if value == "other":
        value = next(
            o["key"] for o in card["front"]["options"] if o["key"] != card["reveal"]["answer"]
        )
    if value == "a little off":
        value = _at(card, path) + 0.001
    assert kinds.card_faults(_tampered(card, path, value), [history], DAILY)


@pytest.mark.parametrize(
    "days",
    [
        lambda p: [p[0], p[2], p[1], *p[3:]],
        lambda p: [p[0], p[1], p[1], *p[2:]],
        lambda p: [p[0], *p],
        lambda p: [*p, p[-1]],
        lambda p: [p[0], [(DAILY.baseline(8)).isoformat(), 20], *p[1:]],
    ],
    ids=[
        "in another order",
        "a day twice",
        "the start twice",
        "the end twice",
        "a day before the week",
    ],
)
def test_the_validator_refuses_a_line_whose_days_do_not_follow_each_other(days):
    """Each point is what the page printed then. The line that they make is not."""
    history = _history(PELL)
    card = json.loads(json.dumps(_only(_run(history, kind=kinds.TWINS), kinds.TWINS)))
    row = card["reveal"]["rows"][0]
    row["path"] = days(row["path"])
    assert kinds.card_faults(card, [history], DAILY) == ["path_outside_the_window"]


def test_the_validator_refuses_a_line_through_a_day_that_nobody_can_tell():
    """A full recording makes the card. In the other one nobody read the Comets for a day."""
    card = _only(_run(_wide(), kind=kinds.TWINS), kinds.TWINS)
    history = _drop(_wide(), "Cedar Bay Comets", range(70, 90))
    for option, outcome in zip(
        sorted(card["evidence"]["options"], key=lambda o: o["outcome_id"]), history.market.outcomes
    ):
        option.update(outcome_id=int(outcome.id), market_id=int(history.market.id))
    assert kinds.card_faults(card, [history], DAILY) == ["share_not_certain"]


def test_the_validator_refuses_a_line_through_a_day_on_which_the_page_had_a_dash():
    """Nobody bid on the Seals at one reading. The card was built without that day."""
    history = _recast(_history(PELL), "Harbor Seals", [73], yes_bid=0.0, yes_ask=0.5)
    card = json.loads(json.dumps(_only(_run(history, kind=kinds.TWINS), kinds.TWINS)))
    row = next(r for r in card["reveal"]["rows"] if r["label"] == "Harbor Seals")
    at = (DAILY.as_of - timedelta(hours=73)).isoformat()
    assert at not in [day for day, _ in row["path"]]
    row["path"] = sorted([*row["path"], [at, 25]])
    assert kinds.card_faults(card, [history], DAILY) == ["price_withheld"]


def _places(node, path=()):
    """Every place of a card that holds a word or a number."""
    if not isinstance(node, (dict, list)):
        yield path
        return
    for key, inner in node.items() if isinstance(node, dict) else enumerate(node):
        yield from _places(inner, (*path, key))


@pytest.mark.parametrize("value", [None, [1]], ids=str)
def test_the_validator_reads_a_damaged_card_and_says_so(value):
    """An edited bank can hold anything. What the validator raises would stop the whole bank."""
    history = _history(PELL)
    card = json.loads(json.dumps(_only(_run(history, kind=kinds.TWINS), kinds.TWINS)))
    places = [p for p in _places(card) if _at(card, p) != value]
    assert len(places) > 50
    for place in places:
        faults = kinds.card_faults(_tampered(card, place, value), [history], DAILY)
        assert faults, place
    for key in card:
        short = {k: v for k, v in card.items() if k != key}
        assert kinds.card_faults(short, [history], DAILY), key


def _made_without(monkeypatch, history, rule, value):
    """A card that the generator made while one of its rules was off."""
    with monkeypatch.context() as loose:
        loose.setattr(kinds, rule, value)
        return _only(_run(history, kind=kinds.TWINS), kinds.TWINS)


def test_the_validator_refuses_an_option_that_is_as_good_as_decided(monkeypatch):
    history = _history(
        {
            "Harbor Seals": (20, 20, 44),
            "Bayview Owls": (21, 21, 3),
            "Cedar Bay Comets": (35, 35, 31),
            "Port City Herons": (24, 24, 22),
        }
    )
    card = _made_without(monkeypatch, history, "DEALT_NOW", (1, 99))
    assert kinds.card_faults(card, [history], DAILY) == ["outside_the_dealt_range"]


def test_the_validator_refuses_a_share_that_grew_by_itself(monkeypatch):
    """The Seals' own price rose by 3. The rest of their climb is what the Foxes lost."""
    history = _history(
        {
            "Harbor Seals": (30, 30, 33),
            "Bayview Owls": (30, 30, 8),
            "Cedar Bay Comets": (40, 40, 20),
            "Willow Foxes": (60, 60, 20),
        }
    )
    card = _made_without(monkeypatch, history, "_ends_fault", lambda *_: None)
    assert kinds.card_faults(card, [history], DAILY) == ["not_in_the_source"]


def test_the_validator_refuses_a_price_that_was_not_the_last():
    """The same share on the page at both readings, and the card names the older one."""
    history = _recast(
        _history(PELL), "Harbor Seals", {5}, probability=0.43, yes_bid=0.42, yes_ask=0.44
    )
    card = json.loads(json.dumps(_only(_run(history, kind=kinds.TWINS), kinds.TWINS)))
    before = (DAILY.as_of - 5 * HOUR).isoformat()
    seals = _oid(history, "Harbor Seals")
    option = next(o for o in card["evidence"]["options"] if o["outcome_id"] == seals)
    option |= {"now_at": before, "source_now": 0.43}
    row = next(r for r in card["reveal"]["rows"] if r["key"] == option["key"])
    row["path"][-1][0] = before
    faults = kinds.card_faults(card, [history], DAILY)
    assert faults == ["an_older_price_than_the_last"]


@pytest.mark.parametrize("hours", [8, -1])
def test_the_validator_refuses_readings_that_are_not_from_before_midnight(hours):
    """The card says 12:00 AM, and its prices are eight hours older, or an hour younger."""
    history = _history(PELL)
    card = json.loads(json.dumps(_only(_run(history, kind=kinds.TWINS), kinds.TWINS)))
    old = (DAILY.as_of - hours * HOUR).isoformat()
    for option in card["evidence"]["options"]:
        option["now_at"] = old
    for row in card["reveal"]["rows"]:
        days = [day for day in row["path"] if day[0] < old]
        row["path"] = [*days, [old, row["path"][-1][1]]]
    assert kinds.card_faults(card, [history], DAILY) == ["instant_not_near_the_end"]


def test_the_validator_refuses_twins_of_three():
    field = {
        "Harbor Seals": (20, 20, 44),
        "Bayview Owls": (21, 21, 9),
        "Cedar Bay Comets": (20, 20, 8),
        "Willow Foxes": (39, 39, 39),
    }
    history = _history(field)
    lines = {t.label: t for t in kinds._read(history, DAILY, 7).lines}
    three = [lines[name] for name in list(field)[:3]]
    card = json.loads(json.dumps(kinds._compose(kinds.TWINS, three, DAILY, 7)))
    assert kinds.card_faults(card, [history], DAILY) == ["two_options_needed"]


def test_the_validator_refuses_swapped_options_and_added_keys():
    history = _history(PELL)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    for part, options in (("front", "options"), ("reveal", "rows")):
        longer = json.loads(json.dumps(card))
        longer[part][options].append({**longer[part][options][0], "key": "c"})
        faults = kinds.card_faults(longer, [history], DAILY)
        assert faults == [f"differs.{part}.{options}"]
    swapped = json.loads(json.dumps(card))
    swapped["front"]["options"].reverse()
    assert kinds.card_faults(swapped, [history], DAILY)
    told = json.loads(json.dumps(card))
    told["front"]["hint"] = "It was a big week."
    assert kinds.card_faults(told, [history], DAILY)


@pytest.mark.parametrize("state", [*MARKET_STATES, *OPTION_STATES], ids=str)
def test_the_validator_refuses_a_good_card_whose_evidence_went_bad(state):
    """The same states as the generator's matrix, each found again and for its own reason."""
    history = _history(PELL)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    change, reason = {**MARKET_STATES, **OPTION_STATES}[state]
    assert reason in kinds.card_faults(card, [change(history)], DAILY)


def test_the_validator_names_what_is_wrong_with_each_contender():
    """Without the Seals' price of a day and a half, the Owls' share of those days is unknown too."""
    history = _history(PELL)
    card = _only(_run(history, kind=kinds.TWINS), kinds.TWINS)
    history = _drop(history, "Harbor Seals", range(73, 73 + 37))
    assert sorted(kinds.card_faults(card, [history], DAILY)) == [
        "gap_in_history",
        "share_not_certain",
    ]


@pytest.mark.parametrize("then", [0.09, 0.0], ids=["from ten", "from a price that nobody bid on"])
def test_the_validator_finds_the_bigger_climber_that_a_card_left_out(then):
    field = {
        "Harbor Seals": (20, 20, 42),
        "Bayview Owls": (19, 19, 8),
        "Cedar Bay Comets": (22, 22, 14),
        "Port City Herons": (17, 17, 11),
        "Willow Foxes": (10, 10, 12),
    }
    history = _history(field, exclusive=False)
    card = _only(_run(history, kind=kinds.RISER), kinds.RISER)
    assert "Willow Foxes" not in {o["label"] for o in card["front"]["options"]}
    assert kinds.card_faults(card, [history], DAILY) == []
    grown = _recast(
        history, "Willow Foxes", range(1, 48), probability=0.60, yes_bid=0.59, yes_ask=0.61
    )
    grown = _recast(grown, "Willow Foxes", range(150, 240), yes_bid=then)
    _with_option(
        grown, "Willow Foxes", current_probability=0.60, current_yes_bid=0.59, current_yes_ask=0.61
    )
    assert kinds.card_faults(card, [grown], DAILY) == ["bigger_climb_left_out"]


def test_a_contender_left_out_climbed_as_much_as_any_list_allows():
    """Nobody read the Larks' 2% for nine hours. With it the Owls are at 15% now, and without it at
    16%, so they are not dealt. Up two from 14%, they come within five points of the Seals' six.
    """
    field = {
        "Harbor Seals": (20, 20, 31),
        "Bayview Owls": (15, 15, 19),
        "Cedar Bay Comets": (25, 25, 24),
        "Port City Herons": (25, 25, 25),
        "Willow Foxes": (21, 21, 23),
        "Quarry Larks": (2, 2, 2),
    }
    history = _lost(_written(_history(field), AT_NINE), "Quarry Larks", range(9))
    run = _run(history, kind=kinds.RISER)
    assert run.cards == ()
    assert run.refusals["not_proved:bigger_climb_left_out"] == 1, run.refusals


@pytest.mark.parametrize(
    "line, fault",
    [
        ("Harbor Seals is the best bet.", "copy_banned_word"),
        ("Harbor Seals beat the odds.", "copy_banned_word"),
        ("Did Harbor Seals surge?", "copy_question_mark"),
        ("Harbor Seals surged \u2014 by far.", "copy_dash"),
        ("The market moved to Harbor Seals.", "copy_trade_word"),
    ],
)
def test_the_validator_reads_the_words_even_when_every_number_is_right(monkeypatch, line, fault):
    """The writer is shared by both halves. If it ever writes such a line, no card comes out."""
    write = kinds._compose

    def careless(*args):
        card = write(*args)
        card["reveal"]["headline"] = line
        return card

    monkeypatch.setattr(kinds, "_compose", careless)
    run = _run(_history(PELL), kind=kinds.TWINS)
    assert run.cards == ()
    assert [r for r in run.refusals if r.startswith(f"not_proved:{fault}")]


def test_no_card_comes_out_that_the_validator_refused(monkeypatch):
    monkeypatch.setattr(kinds, "card_faults", lambda *a: ["differs.reveal"])
    run = _run(_history(PELL))
    assert run.cards == ()
    assert run.refusals["not_proved:differs.reveal"] == 2


def test_the_validator_refuses_a_card_whose_market_is_missing():
    card = _only(_run(_history(PELL), kind=kinds.TWINS), kinds.TWINS)
    assert kinds.card_faults(card, [_history(PELL)], DAILY)


# --- one bad market, and where this module may be used --------------------------------------


def test_one_unreadable_market_does_not_stop_the_others():
    bad = _history(PELL)
    bad.market.outcomes[0].current_yes_bid = object()
    run = _run(bad, _history(PELL), kind=kinds.TWINS)
    assert len(run.cards) == 1


def test_an_outcome_is_dealt_once_per_kind_and_window():
    run = _run(_history(PELL, days=32), windows=(7, 30))
    for kind in (kinds.TWINS, kinds.RISER):
        for window in (7, 30):
            dealt = [
                listing_key(o["label"])
                for c in run.cards
                if (c["kind"], c["window_days"]) == (kind, window)
                for o in c["front"]["options"]
            ]
            assert len(dealt) == len(set(dealt))


def _imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found |= {node.module} | {f"{node.module}.{alias.name}" for alias in node.names}
    return found


def test_nothing_that_serves_a_game_imports_these_kinds():
    """828: C parked movement cards in the games. This prototype must stay out of them."""
    users = [
        path.relative_to(BACKEND).as_posix()
        for path in (BACKEND / "app").rglob("*.py")
        if path.name != "guess_movement_card_kinds.py"
        and "guess_movement_card_kinds" in path.read_text(encoding="utf-8")
    ]
    assert users == []


def test_the_module_opens_no_database_network_or_model():
    banned = (
        # fmt: off
        "httpx", "requests", "aiohttp", "anthropic", "openai", "redis", "celery", "app.routes",
        "app.tasks", "app.services",
        # fmt: on
    )
    found = _imports(BACKEND / "app/utils/guess_movement_card_kinds.py")
    assert not [name for name in found if name.startswith(banned)]
