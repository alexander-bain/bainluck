"""The private snapshot export carries the site's own numbers and the book behind them (#16813).

Every contest, contender and price is invented. Each market is written the way the database
stores it, and the numbers expected are the ones its page prints.
"""

from __future__ import annotations

import asyncio
import functools
import itertools
import json
import math
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine, func, insert, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.models import (
    Base,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
)
from app.utils.derived_cu_review import review_batch
from app.utils.event_awards import GRAMMY_NOMINEE_FIELDS
from app.utils.futures_verified_title import NFL_TITLE
from app.utils.grid_out_division_legs import DIVISION_OF_CHAMPION_KEY_PREFIX
from app.utils.market_shape import classify_market_semantics
from app.utils.registered_futures_pairs import PRESIDENTIAL_RACE_2028
from scripts import export_derived_cu_snapshot as export
from scripts import stage_derived_cu_candidates as staging
from scripts.local_review_inbox import validate_batch
from tests import test_futures_page_and_chart_withheld_parity_14017 as market_page

AS_OF = datetime(2026, 8, 1, 12, tzinfo=UTC)
PAGE_MIDPOINTS = market_page.futures_route._refuted_midpoint_outcome_ids
NAMES = (
    "Brackwater Elms",
    "Kellmark Otters",
    "Norhaven Gulls",
    "Osterly Kites",
    "Sundvik Larks",
    "Tarnby Foxes",
)
#: The only keys staging accepts. One more and it refuses the whole market.
MARKET_KEYS = {
    "id",
    "name",
    "domain",
    "status",
    "mutually_exclusive",
    "outcome_prices_are_independent",
    "outcomes",
    "raw_mass",
    "unpriced_options",
    "unpriced_catchall",
    "shared_win",
}
OPTION_KEYS = {
    "id",
    "name",
    "probability",
    "rendered_percent",
    "kalshi_no_bid",
    "withheld",
    "bid",
    "ask",
    "quote_age_hours",
}


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


def option(oid, name, price, bid, ask, *, hours=1.0, **extra):
    return {
        "id": oid,
        "external_id": f"leg-{oid}",
        "name": name,
        "current_probability": price,
        "current_yes_bid": bid,
        "current_yes_ask": ask,
        "is_winner": False,
        "resolution_source": None,
        "last_updated": (AS_OF - timedelta(hours=hours)).isoformat(),
        "volume_24h": None,
        "volume_24h_at": None,
        "newest_trades": None,
        **extra,
    }


def options(*prices, start=101):
    """One contender per price, each with a book a cent either side of it."""
    return [
        option(
            start + i, NAMES[i], p, round(max(p - 0.01, 0.001), 4), round(p + 0.01, 4)
        )
        for i, p in enumerate(prices)
    ]


def other(price=None, bid=None, ask=None, **extra):
    return option(190, "Other", price, bid, ask, **extra)


RULES = "If the listed team wins the 2031 Harbor Cup, this market will resolve to Yes."


def said(name, state="open", *, rules=RULES, bid=None, ask=None):
    """The venue's own word on one option."""
    return {"name": name, "state": state, "rules": rules, "bid": bid, "ask": ask}


def answer(outcomes, *, rules=RULES, hours=0.0, more=(), unread=0, **states):
    """Its word on each option of a row, with the book the row holds, and on any ``more``.

    All of them are open but for those named in ``states``: ``leg_104="lost"``.
    """
    legs = {
        o["external_id"]: said(
            o["name"],
            states.get(o["external_id"].replace("-", "_"), "open"),
            rules=rules,
            bid=o["current_yes_bid"],
            ask=o["current_yes_ask"],
        )
        for o in outcomes or ()
    }
    return {
        "read_at": (AS_OF - timedelta(hours=hours)).isoformat(),
        "legs": legs | {f"more-{i}": leg for i, leg in enumerate(more)},
        "unread": unread,
    }


def market(outcomes, *, source="kalshi", mid=11, rules=RULES, **extra):
    return {
        "id": mid,
        "source": source,
        "external_id": f"9000{mid}",
        "group_type": "championship",
        "name": "2031 Harbor Cup Winner",
        "category": "championship",
        "llm_sport_category": "football",
        "category_tags": [],
        "market_type": "field",
        "canonical_market_key": None,
        "market_metadata": None,
        "mutually_exclusive": True,
        "status": "open",
        "venue": answer(outcomes, rules=rules),
        "outcomes": outcomes,
        **extra,
    }


def built(outcomes, **extra):
    return export.build_market(market(outcomes, **extra), as_of=AS_OF)


def refused(outcomes, **extra):
    with pytest.raises(export.Excluded) as caught:
        built(outcomes, **extra)
    return str(caught.value)


def by_name(result):
    return {row["name"]: row for row in result["outcomes"]}


def printed(result):
    return [(row["probability"], row["rendered_percent"]) for row in result["outcomes"]]


def _with(rows, index, **changes):
    rows[index].update(changes)
    return rows


def _shape(names, *, listed):
    """The site's own reading of a one-winner field whose venue lists ``listed`` options."""
    return classify_market_semantics(
        outcome_names=list(names),
        expected_winners=1,
        mutually_exclusive=True,
        venue_leg_count=listed,
    )


def _listed(count, *, title="2031 Harbor Cup Winner"):
    """What the poller writes beside a market about the venue's event."""
    return {"event_title": title, "market_count": count}


# --- what a valid field carries ----------------------------------------------------


def test_a_field_carries_its_served_numbers_and_the_book_behind_each():
    result = built(options(0.47, 0.32, 0.16, 0.08))
    rows = result.pop("outcomes")
    assert result == {
        "id": 11,
        "name": "2031 Harbor Cup Winner",
        "domain": "football",
        "status": "open",
        "mutually_exclusive": True,
        "outcome_prices_are_independent": False,
        "raw_mass": 1.03,
        "unpriced_options": 0,
        "unpriced_catchall": False,
        "shared_win": None,
    }
    assert rows[0] == {
        "id": 101,
        "name": "Brackwater Elms",
        "probability": 0.45631068,
        "rendered_percent": 46,
        "kalshi_no_bid": False,
        "bid": 0.46,
        "ask": 0.48,
        "quote_age_hours": 1.0,
    }
    assert [row["rendered_percent"] for row in rows] == [46, 31, 15, 8]


#: What 0.60, 0.30 and 0.14 print once they are scaled to 100.
OVER_ONE = [(0.57692308, 58), (0.28846154, 29), (0.13461538, 13)]


@pytest.mark.parametrize(
    ("source", "rows", "expected", "raw_mass"),
    [
        # Kalshi, under one: the site scales up to 100.
        (
            "kalshi",
            options(0.48, 0.30, 0.19),
            [(0.49484536, 49), (0.30927835, 31), (0.19587629, 20)],
            0.97,
        ),
        # Six the same: the points left over go by name.
        (
            "kalshi",
            options(*[0.17] * 6),
            [(0.16666667, 17)] * 4 + [(0.16666667, 16)] * 2,
            1.02,
        ),
        # A cent with a bid behind it is a price like the others, and prints 1.
        (
            "kalshi",
            options(0.55, 0.30, 0.17, 0.01),
            [(0.53398058, 53), (0.29126214, 29), (0.16504854, 17), (0.00970874, 1)],
            1.03,
        ),
        # A price its own book rules out is withheld, and the rest stand as they are.
        (
            "kalshi",
            [*options(0.60, 0.35), option(103, NAMES[2], 0.30, 0.02, 0.04)],
            [(0.60, 60), (0.35, 35), (None, None)],
            0.95,
        ),
        # Polymarket, under one beside a one-cent leg: every price stands as it is.
        (
            "polymarket",
            options(0.52, 0.30, 0.14, 0.01),
            [(0.52, 52), (0.30, 30), (0.14, 14), (0.01, 1)],
            0.97,
        ),
        # The rest come to one without it: nothing is divided, and it prints 1.
        (
            "polymarket",
            options(0.35, 0.29, 0.23, 0.13, 0.01),
            [(0.35, 35), (0.29, 29), (0.23, 23), (0.13, 13), (0.01, 1)],
            1.01,
        ),
        # Over one: the one-cent leg stays out of the division and prints 0.
        (
            "polymarket",
            options(0.55, 0.30, 0.17, 0.01),
            [(0.53921569, 54), (0.29411765, 29), (0.16666667, 17), (0.00980392, 0)],
            1.03,
        ),
        # Beside an "Other" nobody bids on, 99 points go out and not 35, 28, 28 and 7.
        (
            "kalshi",
            [*options(0.352, 0.285, 0.282, 0.071), other(0.01, 0, 0.01)],
            [(0.352, 35), (0.285, 29), (0.282, 28), (0.071, 7)],
            0.99,
        ),
        # The last of them goes to the larger of 34.5 and 33.5, whoever is named first.
        (
            "kalshi",
            [*options(0.335, 0.345, 0.31), other(0.01, 0, 0.01)],
            [(0.345, 35), (0.335, 33), (0.31, 31)],
            0.99,
        ),
        # An unpriced "Other", contender or reserved slot changes no other number.
        ("polymarket", [*options(0.60, 0.30, 0.14), other()], OVER_ONE, 1.04),
        (
            "polymarket",
            [*options(0.60, 0.30, 0.14), option(107, NAMES[5], None, None, None)],
            [*OVER_ONE, (None, None)],
            1.04,
        ),
        (
            "polymarket",
            [*options(0.60, 0.30, 0.14), option(107, "Person C", None, None, None)],
            OVER_ONE,
            1.04,
        ),
        # The same contender stored three times over is one contender.
        (
            "polymarket",
            [
                option(101, NAMES[0], 0.62, 0.61, 0.63, external_id="0xc1"),
                option(102, NAMES[1], 0.40, 0.39, 0.41, external_id="0xc2"),
                option(103, NAMES[0], 0.62, 0.61, 0.63, external_id="0xc1_yes"),
                option(104, NAMES[0], 0.38, 0.37, 0.39, external_id="0xc1_no"),
            ],
            [(0.60784314, 61), (0.39215686, 39)],
            1.02,
        ),
    ],
)
def test_every_kind_of_field_keeps_the_pages_numbers(source, rows, expected, raw_mass):
    result = built(rows, source=source)
    assert printed(result) == expected
    assert result["raw_mass"] == raw_mass
    assert set(result) == MARKET_KEYS
    assert all(set(o) <= OPTION_KEYS for o in result["outcomes"])


@pytest.mark.parametrize(
    ("prices", "total", "percents"),
    [
        ((0.34, 0.34, 0.34), 0.99999999, [34, 33, 33]),
        ((0.68, 0.17, 0.17), 1.00000001, [67, 17, 16]),
    ],
)
def test_a_total_a_hair_off_one_still_prints_100(prices, total, percents):
    result = built(options(*prices))
    assert math.fsum(row["probability"] for row in result["outcomes"]) == pytest.approx(
        total, abs=1e-12
    )
    assert [row["rendered_percent"] for row in result["outcomes"]] == percents


def test_an_option_is_named_as_the_page_names_it():
    rows = options(0.60, 0.40)
    rows[0]["name"] = "25 bps increase"
    assert "Quarter-point increase" in by_name(
        built(rows, name="Norhaven rate decision")
    )


# --- options with no price ---------------------------------------------------------


@pytest.mark.parametrize("stored", [0.01, 0.12, None])
def test_a_kalshi_option_nobody_bids_on_has_no_price_and_is_counted(stored):
    """418-A: a zero bid under a one-cent ask, whatever number was stored before it."""
    result = built([*options(0.60, 0.40), option(103, NAMES[2], stored, 0, 0.01)])
    assert by_name(result)[NAMES[2]] == {
        "id": 103,
        "name": NAMES[2],
        "probability": None,
        "rendered_percent": None,
        "kalshi_no_bid": True,
        "bid": 0.0,
        "ask": 0.01,
        "quote_age_hours": 1.0,
    }
    assert result["unpriced_options"] == 1
    assert result["raw_mass"] == 1.0


@pytest.mark.parametrize(
    ("source", "slot"), [("polymarket", other()), ("kalshi", other(0.05, 0, 0.05))]
)
def test_an_unpriced_other_is_flagged_and_never_listed(source, slot):
    result = built([*options(0.60, 0.37), slot], source=source)
    assert [row["name"] for row in result["outcomes"]] == list(NAMES[:2])
    assert (result["unpriced_catchall"], result["unpriced_options"]) == (True, 0)
    assert result["raw_mass"] == 0.97


def test_a_priced_other_stays_in_the_list_for_staging_to_refuse():
    result = built([*options(0.60, 0.37), other(0.04, 0.03, 0.05)], source="polymarket")
    assert by_name(result)["Other"]["bid"] == 0.03
    assert result["unpriced_catchall"] is False


@pytest.mark.parametrize("name", [NAMES[5], "Person C"])
def test_a_contender_or_reserved_slot_without_a_price_is_counted(name):
    """Nobody has hidden its price, and it needs no time."""
    never = option(107, name, None, None, None, last_updated=None)
    result = built([*options(0.60, 0.37), never], source="polymarket")
    assert not any(row.get("withheld") for row in result["outcomes"])
    assert result["unpriced_options"] == 1
    assert result["unpriced_catchall"] is False
    listed = by_name(result)
    assert (name in listed) is (name == NAMES[5])
    assert all(
        row["probability"] is not None
        for row in result["outcomes"]
        if row["name"] != name
    )


def test_a_price_the_site_withholds_is_marked_withheld():
    """The page hides a Kalshi price its own book rules out. It is not a price here either."""
    result = built([*options(0.60, 0.35), option(103, NAMES[2], 0.30, 0.02, 0.04)])
    row = by_name(result)[NAMES[2]]
    assert (row["probability"], row["withheld"]) == (None, True)
    assert result["unpriced_options"] == 1


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("bid", [0.06, 0.0, None])
def test_an_other_whose_price_the_page_hides_is_not_an_empty_slot(source, bid):
    """It was priced, so the contenders beside it are not known to be the whole field."""
    late = other(0.07, bid, 0.08, hours=192)
    result = built([*options(0.40, 0.32, 0.30), late], source=source)
    row = by_name(result)["Other"]
    assert (row["probability"], row["withheld"]) == (None, True)
    assert (row["bid"], row["ask"], row["quote_age_hours"]) == (bid, 0.08, 192.0)
    assert (result["unpriced_options"], result["unpriced_catchall"]) == (1, False)


@pytest.mark.parametrize(
    "slot",
    [
        # Hidden because its own book rules it out, and never priced though it has a bid.
        other(0.30, 0.02, 0.04),
        other(None, 0.05, 0.40),
    ],
)
def test_an_other_with_a_bid_behind_it_is_counted(slot):
    rows = [*options(0.60, 0.35), slot]
    told = answer(rows)
    told["legs"]["leg-190"]["bid"] = None  # gone by the time the venue was asked
    result = built(rows, venue=told)
    assert "Other" in by_name(result)
    assert (result["unpriced_options"], result["unpriced_catchall"]) == (1, False)


@pytest.mark.parametrize("slot", [other(), other(0.01, 0, 0.01)])
def test_an_other_the_venue_now_has_a_bid_for_is_counted(slot):
    rows = [*options(0.60, 0.35), slot]
    told = answer(rows)
    assert built(rows, venue=told)["unpriced_catchall"] is True
    told["legs"]["leg-190"].update(bid=0.05, ask=0.40)
    result = built(rows, venue=told)
    assert (result["unpriced_options"], result["unpriced_catchall"]) == (1, False)


@pytest.mark.parametrize("slot", [other(), other(0.01, 0, 0.01)])
def test_an_other_the_venue_now_calls_somebody_is_counted_under_that_name(slot):
    rows = [*options(0.60, 0.35), slot]
    told = answer(rows)
    told["legs"]["leg-190"]["name"] = NAMES[3]
    result = built(rows, venue=told)
    assert by_name(result)[NAMES[3]]["probability"] is None
    assert (result["unpriced_options"], result["unpriced_catchall"]) == (1, False)


def test_a_price_a_week_behind_the_others_is_withheld_with_its_book_and_age():
    late = option(103, NAMES[2], 0.12, 0.11, 0.13, hours=24 * 8)
    result = built([*options(0.60, 0.30), late])
    row = by_name(result)[NAMES[2]]
    assert (row["probability"], row["rendered_percent"], row["withheld"]) == (
        None,
        None,
        True,
    )
    assert (row["bid"], row["ask"], row["quote_age_hours"]) == (0.11, 0.13, 192.0)
    assert (result["unpriced_options"], result["raw_mass"]) == (1, 0.9)


# --- prices the page does not add up ------------------------------------------------


def _columns(o):
    """An option as its database row holds it. Its trades are in a table of their own."""
    times = {
        name: o[name] and datetime.fromisoformat(o[name])
        for name in ("last_updated", "volume_24h_at")
    }
    return {k: v for k, v in {**o, **times}.items() if k != "newest_trades"}


def _served_page(monkeypatch, row):
    """The same row through the route behind the market's own page, trades and all."""
    stored = FuturesMarket(
        **{k: v for k, v in row.items() if k not in ("venue", "outcomes")}
    )
    stored.outcomes = [FuturesOutcome(**_columns(o)) for o in row["outcomes"]]
    trades = {o["id"]: o["newest_trades"] or () for o in row["outcomes"]}

    async def newest_rows(_db, _venue, ids):
        return [(i, price) for i in ids for price in trades[i]]

    async def highest(_db, ids):
        return {
            i: max((p for p in trades[i] if p is not None), default=None)
            for i in ids
            if trades[i]
        }

    # The test of the page this borrows leaves the trades out.
    ours = {
        "_newest_kalshi_trades": highest,
        "_newest_venue_trade_rows": newest_rows,
        "_refuted_midpoint_outcome_ids": PAGE_MIDPOINTS,
    }

    def put(target, name, value):
        monkeypatch.setattr(target, name, ours.get(name, value))

    monkeypatch.setattr(
        market_page.futures_route, "_newest_venue_trade_rows", newest_rows
    )
    return asyncio.run(
        market_page.TestUnscaledOneWinnerRenderedPercent14017._route_detail(
            SimpleNamespace(setattr=put), stored
        )
    )


@pytest.mark.parametrize(
    ("source", "rows", "independent"),
    [
        ("kalshi", options(0.40, 0.32, 0.27), False),
        ("polymarket", options(0.40, 0.32, 0.29), False),
        ("polymarket", options(0.52, 0.30, 0.14, 0.01), True),
        # Nobody bids on this "Other", and Kalshi's page still gives out the points.
        ("kalshi", [*options(0.40, 0.32, 0.27), other(0.01, 0, 0.01)], False),
        ("kalshi", [*options(0.40, 0.32, 0.27), other()], True),
        ("polymarket", [*options(0.40, 0.32, 0.27), other()], True),
        # Over one, the page scales it down and gives out the points after all.
        ("polymarket", [*options(0.40, 0.32, 0.29), other()], False),
        (
            "kalshi",
            [*options(0.40, 0.32, 0.27), other(0.07, 0.06, 0.08, hours=192)],
            True,
        ),
        (
            "polymarket",
            [*options(0.40, 0.32, 0.27), other(0.07, 0.06, 0.08, hours=192)],
            True,
        ),
        (
            "polymarket",
            [*options(0.40, 0.32, 0.27), option(107, NAMES[5], None, None, None)],
            True,
        ),
    ],
)
def test_prices_the_page_calls_independent_are_exported_as_that(
    monkeypatch, source, rows, independent
):
    row = market(rows, source=source)
    page = _served_page(monkeypatch, row)
    assert page.get("outcome_prices_are_independent", False) is independent
    result = export.build_market(row, as_of=AS_OF)
    assert result["outcome_prices_are_independent"] is independent
    # Staging adds up the prices of an exclusive field only.
    assert result["mutually_exclusive"] is not independent


@pytest.mark.parametrize("market_type", [None, "duel", "field"])
def test_prices_no_percents_were_given_out_over_are_never_added_up(market_type):
    """The page says so on a field alone. On a row nobody has classified it is as true."""
    rows = [*options(0.60, 0.37), other()]
    assert built(rows, market_type=market_type)["outcome_prices_are_independent"]
    assert not built(rows[:2], market_type=market_type)[
        "outcome_prices_are_independent"
    ]


# --- prices behind a wide stored book -----------------------------------------------

WHOLE = {"shape": _shape(NAMES[:3], listed=3), **_listed(3)}
UNTRADED = {"volume_24h": 0.0, "volume_24h_at": AS_OF.isoformat()}


@pytest.mark.parametrize(
    ("source", "price", "book", "trades", "extra", "shown"),
    [
        ("polymarket", 0.40, (0.25, 0.55), [0.30], {}, False),
        ("polymarket", 0.40, (0.25, 0.55), [0.39], {}, False),
        ("polymarket", 0.40, (0.25, 0.55), [0.40], {}, True),
        # Two trades from one instant: the one nearer the price counts.
        ("polymarket", 0.40, (0.25, 0.55), [0.30, 0.40], {}, True),
        # Nobody is in this book. It hides the price by itself, so no trade is asked about.
        ("polymarket", 0.50, (0.01, 0.99), None, {}, False),
        ("kalshi", 0.50, (0.01, 0.99), None, {}, False),
        # No trade is known, so nothing speaks against the price.
        ("polymarket", 0.40, (0.25, 0.55), [], {}, True),
        ("polymarket", 0.40, (0.25, 0.55), [None], {}, True),
        # A zero is a trade at one venue, and no trade at the other.
        ("polymarket", 0.25, (0.05, 0.45), [0.0], {}, False),
        ("kalshi", 0.25, (0.05, 0.45), [0.0], {}, True),
        ("kalshi", 0.25, (0.05, 0.45), [0.02], {}, False),
        ("kalshi", 0.25, (0.05, 0.45), [0.25], {}, True),
        # A bid like this one is enough there, whatever the last trade was.
        ("kalshi", 0.40, (0.25, 0.55), None, {}, True),
        # The price is the ask, a cent is bid, and nobody traded today.
        ("kalshi", 0.55, (0.01, 0.55), [0.55], UNTRADED, False),
        ("kalshi", 0.55, (0.01, 0.55), [None, 0.55], UNTRADED, False),
        ("kalshi", 0.55, (0.01, 0.55), [0.20, 0.55], UNTRADED, False),
        ("kalshi", 0.55, (0.01, 0.55), [0.20], UNTRADED, True),
        ("kalshi", 0.55, (0.01, 0.55), [], UNTRADED, True),
        ("kalshi", 0.55, (0.01, 0.55), [None], UNTRADED, True),
        ("kalshi", 0.55, (0.01, 0.55), None, {}, True),
    ],
)
def test_a_price_behind_a_wide_book_is_shown_only_when_the_page_shows_it(
    monkeypatch, source, price, book, trades, extra, shown
):
    rows = options(price, 0.30, 0.25)
    told = answer(rows)  # by now the venue has a book a cent either side of the price
    rows[0].update(
        current_yes_bid=book[0], current_yes_ask=book[1], newest_trades=trades, **extra
    )
    row = market(rows, source=source, market_metadata=WHOLE, venue=told)
    page = _served_page(monkeypatch, row)
    result = export.build_market(row, as_of=AS_OF)
    assert [(o["id"], o["probability"]) for o in result["outcomes"]] == [
        (o["id"], o["probability"]) for o in page["outcomes"]
    ]
    first = by_name(result)[NAMES[0]]
    assert (first["probability"] is not None, first.get("withheld", False)) == (
        shown,
        not shown,
    )
    assert result["unpriced_options"] == (not shown)


@pytest.mark.parametrize(("second", "shown"), [(0.55, False), (0.35, True)])
def test_a_price_nothing_locates_is_hidden_in_a_field_with_two_favorites(
    monkeypatch, second, shown
):
    """Two contenders over one half cannot both be right, so the page trusts no guess."""
    rows = options(0.60, second, 0.05)
    told = answer(rows)
    _with(rows, 2, current_yes_bid=0.01, current_yes_ask=0.95)
    row = market(rows, market_metadata=WHOLE, venue=told)
    result = export.build_market(row, as_of=AS_OF)
    assert [o["probability"] for o in result["outcomes"]] == [
        o["probability"] for o in _served_page(monkeypatch, row)["outcomes"]
    ]
    assert (by_name(result)[NAMES[2]]["probability"] is not None) is shown


# --- books staging has to see as they are ------------------------------------------


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize(
    ("bid", "ask"),
    [
        (0.25, 0.35),  # exactly ten cents, a hair under it as floats
        (0.20, 0.44),  # wider still
        (0.31, None),  # nobody is selling
        (None, 0.32),  # nobody is buying
        (0.33, 0.31),  # crossed
        (0.55, 0.57),  # somewhere else by now
    ],
)
def test_the_book_is_the_venues_own_and_not_the_one_the_row_kept(source, bid, ask):
    """A trade moves a row's price and its time, and leaves the bid and the ask behind."""
    rows = options(0.60, 0.10, 0.30)
    told = answer(rows)
    told["legs"]["leg-103"].update(bid=bid, ask=ask)
    row = by_name(built(rows, source=source, venue=told))[NAMES[2]]
    assert (row["probability"], row["bid"], row["ask"]) == (0.30, bid, ask)
    assert row["quote_age_hours"] == 1.0


def test_a_book_read_before_the_price_was_recorded_is_not_evidence_for_it():
    rows = options(0.60, 0.40)
    rows[1]["last_updated"] = (AS_OF - timedelta(hours=3)).isoformat()
    assert built(rows, venue=answer(rows, hours=1.0))
    for hours in (1.001, 2.0, 25.0):
        assert refused(rows, venue=answer(rows, hours=hours)) == "book_behind_price"


@pytest.mark.parametrize("hours", [0.0, 23.5, 24.0, 24.01, 720.0])
def test_a_quote_carries_its_real_age(hours):
    rows = options(0.60, 0.40)
    rows[1]["last_updated"] = (AS_OF - timedelta(hours=hours)).isoformat()
    assert by_name(built(rows))[NAMES[1]]["quote_age_hours"] == pytest.approx(
        hours, abs=1e-6
    )


def test_a_quote_stamped_five_minutes_ahead_of_the_clock_is_new():
    rows = options(0.60, 0.40)
    rows[1]["last_updated"] = (AS_OF + timedelta(seconds=300)).isoformat()
    result = built(rows, venue=answer(rows, hours=-300 / 3600))
    assert by_name(result)[NAMES[1]]["quote_age_hours"] == 0
    rows[1]["last_updated"] = (AS_OF + timedelta(seconds=301)).isoformat()
    assert refused(rows) == "future_quote_time"


# --- markets held back -------------------------------------------------------------


NO_BOOK = {"current_yes_bid": None, "current_yes_ask": None}


@pytest.mark.parametrize(
    ("reason", "rows", "extra"),
    [
        ("not_open", options(0.6, 0.4), {"status": "suspended"}),
        (
            "not_open",
            options(0.6, 0.4),
            {
                "market_metadata": {
                    "price_refresh_venue_settled_since": "2026-08-01T10:00:00"
                }
            },
        ),
        ("not_mutually_exclusive", options(0.6, 0.4), {"mutually_exclusive": False}),
        ("not_mutually_exclusive", options(0.6, 0.4), {"mutually_exclusive": None}),
        (
            "not_mutually_exclusive",
            options(0.6, 0.4),
            {"market_metadata": {"shape": {"expected_winners": 3}}},
        ),
        (
            "not_mutually_exclusive",
            options(0.6, 0.4),
            {
                "market_metadata": {
                    "shape": {"outcome_relation": "independent_participation"}
                }
            },
        ),
        # A relation this command does not know is not taken for one winner.
        (
            "not_mutually_exclusive",
            options(0.6, 0.4),
            {"market_metadata": {"shape": {"outcome_relation": "best_two"}}},
        ),
        (
            "not_mutually_exclusive",
            options(0.6, 0.4),
            {"market_metadata": {"shape": {"outcome_relation": ["competitors"]}}},
        ),
        # Steps of one ladder: who passes the second passes the first as well.
        *(
            (
                "not_mutually_exclusive",
                [
                    option(101, first, 0.6, 0.59, 0.61),
                    option(102, second, 0.4, 0.39, 0.41),
                ],
                {"name": title},
            )
            for title, first, second in (
                ("Harbor Cup wins", "70+ wins", "80+ wins"),
                ("Harbor Cup draw", "By March 2031", "By June 2031"),
                ("Harbor Cup wins above ___?", "70", "80"),
            )
        ),
        # One question of an event, stored beside the event itself.
        ("sub_market", options(0.6, 0.4), {"group_type": "polymarket_sub_market"}),
        # The venue lists more contenders than the row holds.
        (
            "partial_field",
            options(0.40, 0.25, 0.35),
            {"market_metadata": {"shape": _shape(NAMES[:3], listed=4)}},
        ),
        (
            "partial_field",
            options(0.6, 0.4),
            {"market_metadata": {"shape": {"exhaustive": False}}},
        ),
        (
            "partial_field",
            options(0.6, 0.4),
            {"market_metadata": {"shape": {"evidence": ["partial_field:2of3"]}}},
        ),
        # The same mark, without a number anybody can read.
        (
            "partial_field",
            options(0.6, 0.4),
            {"market_metadata": {"shape": {"evidence": ["partial_field:some"]}}},
        ),
        ("partial_field", options(0.40, 0.25, 0.35), {"market_metadata": _listed(4)}),
        # Two rows for one of its conditions do not make up for a contender.
        (
            "partial_field",
            [
                option(101, NAMES[0], 0.60, 0.59, 0.61, external_id="0xc1"),
                option(102, NAMES[1], 0.40, 0.39, 0.41, external_id="0xc2"),
                option(103, NAMES[0], 0.60, 0.59, 0.61, external_id="0xc1_yes"),
            ],
            {"source": "polymarket", "market_metadata": _listed(3)},
        ),
        ("too_few_options", options(0.6), {}),
        ("too_few_options", [*options(0.6), other()], {"source": "polymarket"}),
        (
            "graded_option",
            _with(options(0.6, 0.4), 1, resolution_source="api_settlement"),
            {},
        ),
        ("graded_option", _with(options(0.6, 0.4), 1, is_winner=True), {}),
        (
            "retracted_grade",
            _with(options(0.6, 0.4), 1, resolution_source="ungradeable_result"),
            {},
        ),
        ("option_without_venue_id", _with(options(0.6, 0.4), 1, external_id=" "), {}),
        (
            "dated_trade_price",
            options(0.6, 0.4),
            {"market_metadata": {"dated_trade_outcomes": {"102": "leg-102"}}},
        ),
        (
            "no_priced_option",
            [
                option(101, NAMES[0], None, None, None),
                option(102, NAMES[1], None, None, None),
            ],
            {"source": "polymarket"},
        ),
        # The page prints no number when only one of three or more options has one.
        (
            "no_priced_option",
            [
                *options(0.6),
                *(option(i, NAMES[i - 101], None, None, None) for i in (102, 103)),
            ],
            {"source": "polymarket"},
        ),
        # The page leaves these out: a date that has passed, an "Other" that is nearly
        # everything, and two names that cannot both be nearly certain.
        (
            "option_not_on_page",
            [
                option(101, "May 3, 2026", 0.02, 0.01, 0.03),
                option(102, "Later in the season", 0.60, 0.59, 0.61),
                option(103, "No draw", 0.38, 0.37, 0.39),
            ],
            {"name": "Harbor Cup draw day"},
        ),
        ("option_not_on_page", [*options(0.03, 0.02), other(0.95, 0.94, 0.96)], {}),
        ("option_not_on_page", options(0.97, 0.96, 0.02), {}),
        # The venue has nobody on either side of an option the page prices.
        (
            "no_book",
            options(0.6, 0.4),
            {"venue": answer(_with(options(0.6, 0.4), 1, **NO_BOOK))},
        ),
        # The page reads trades behind this book, and the row does not say what they were.
        (
            "no_trade_evidence",
            _with(
                options(0.40, 0.25, 0.35), 0, current_yes_bid=0.25, current_yes_ask=0.55
            ),
            {"source": "polymarket"},
        ),
        (
            "no_trade_evidence",
            _with(
                options(0.55, 0.30, 0.15),
                0,
                current_yes_bid=0.01,
                current_yes_ask=0.55,
                **UNTRADED,
            ),
            {"market_metadata": WHOLE},
        ),
        ("no_quote_time", _with(options(0.6, 0.4), 1, last_updated=None), {}),
        (
            "future_quote_time",
            _with(options(0.6, 0.4), 1, last_updated="2026-08-01T13:00:00+00:00"),
            {},
        ),
        # A snapshot of an earlier moment cannot know a book that was read after it.
        (
            "future_quote_time",
            options(0.6, 0.4),
            {"venue": answer(options(0.6, 0.4), hours=-0.1)},
        ),
        (
            "unusable_row",
            _with(options(0.6, 0.4), 1, current_probability=float("nan")),
            {},
        ),
        ("unusable_row", _with(options(0.6, 0.4), 1, current_probability=1.4), {}),
        ("unusable_row", _with(options(0.6, 0.4), 1, current_probability=True), {}),
        ("unusable_row", _with(options(0.6, 0.4), 1, current_probability="0.4"), {}),
        ("unusable_row", _with(options(0.6, 0.4), 1, volume_24h=math.inf), {}),
        # A key nobody here knows can change what the others mean.
        ("unusable_row", _with(options(0.6, 0.4), 1, notes="Harbor"), {}),
        ("unusable_row", options(0.6, 0.4), {"notes": "Harbor"}),
        (
            "unusable_row",
            _with(options(0.6, 0.4), 1, last_updated="2026-08-01T10:00:00"),
            {},
        ),
        ("unusable_row", _with(options(0.6, 0.4), 1, id=101), {}),
        ("unusable_row", None, {}),
        ("unusable_row", options(0.6, 0.4), {"market_metadata": {"shape": "field"}}),
        # What 1e999 in a rows file is read as.
        ("unusable_row", options(0.6, 0.4), {"market_metadata": _listed(math.inf)}),
        ("no_venue_answer", options(0.6, 0.4), {"venue": None}),
        # The venue is asked last, so that reason means nothing else is missing.
        (
            "no_quote_time",
            _with(options(0.6, 0.4), 1, last_updated=None),
            {"venue": None},
        ),
    ],
)
def test_a_market_that_cannot_be_exported_says_why(reason, rows, extra):
    assert refused(rows, **extra) == reason


AWARD = next(iter(GRAMMY_NOMINEE_FIELDS.items()))
#: Pages that print more than the market's own row: one number made from several venues,
#: another venue's list, or a list the playoff grid has shortened.
JOINED = [
    {"external_id": NFL_TITLE.kalshi_event_ticker("2031")},
    {
        "source": "polymarket",
        "market_metadata": {
            "polymarket_event_slug": NFL_TITLE.polymarket_slug_stem("2031")
        },
    },
    {"mid": PRESIDENTIAL_RACE_2028.canonical.market_id},
    {"mid": PRESIDENTIAL_RACE_2028.alias.market_id},
    {"source": "polymarket", "external_id": AWARD[0]},
    {"source": "kalshi", "external_id": AWARD[1]},
    {
        "name": "Harbor World Series: Division Winner",
        "canonical_market_key": f"{DIVISION_OF_CHAMPION_KEY_PREFIX}2031",
    },
]


@pytest.mark.parametrize("extra", JOINED)
def test_a_market_whose_page_prints_more_than_its_own_row_is_held_back(extra):
    assert refused(options(0.6, 0.4), **extra) == "joined_page"
    # Its options are not read, and no venue is asked about it.
    assert refused(None, venue=None, **extra) == "joined_page"


@pytest.mark.parametrize(
    "extra",
    [
        {"external_id": NFL_TITLE.kalshi_event_ticker("2031") + "-EAST"},
        {
            "source": "polymarket",
            "market_metadata": {
                "polymarket_event_slug": f"{NFL_TITLE.polymarket_slug_prefix}-2031-east"
            },
        },
        {"source": "kalshi", "external_id": AWARD[0]},
        {"canonical_market_key": f"{DIVISION_OF_CHAMPION_KEY_PREFIX}2031"},
    ],
)
def test_a_market_that_only_looks_like_one_of_those_is_exported(extra):
    assert printed(built(options(0.6, 0.4), **extra)) == [(0.6, 60), (0.4, 40)]


@pytest.mark.parametrize(
    "relation", ["competitors", "complements", "exclusive_ranges", "unknown", None]
)
def test_every_way_to_have_one_winner_is_exported(relation):
    meta = {"shape": {"outcome_relation": relation}}
    assert printed(built(options(0.6, 0.4), market_metadata=meta)) == [
        (0.6, 60),
        (0.4, 40),
    ]


LEG = said(NAMES[0], bid=0.59, ask=0.61)
TOLD = answer(options(0.6, 0.4))


def _but(whole, key):
    return {k: v for k, v in whole.items() if k != key}


@pytest.mark.parametrize(
    "told",
    [
        *(_but(TOLD, key) for key in TOLD),
        # A time without a zone.
        TOLD | {"read_at": "2026-08-01T12:00:00"},
        TOLD | {"unread": -1},
        TOLD | {"unread": None},
        TOLD | {"unread": "0"},
        TOLD | {"notes": "Harbor"},
        *(
            TOLD | {"legs": {"leg-101": leg, "leg-102": LEG}}
            for leg in (
                *(_but(LEG, key) for key in LEG),
                LEG | {"state": "paused"},
                LEG | {"state": None},
                LEG | {"bid": "0.59"},
                LEG | {"bid": -0.1},
                LEG | {"ask": 61},
                LEG | {"ask": float("nan")},
                LEG | {"notes": "Harbor"},
            )
        ),
    ],
)
def test_half_an_answer_from_a_venue_is_no_evidence(told):
    assert built(options(0.6, 0.4), venue=TOLD)
    assert refused(options(0.6, 0.4), venue=told) == "unusable_row"


@pytest.mark.parametrize(
    "meta",
    [
        {"shape": _shape(NAMES[:3], listed=3), **_listed(3)},
        # Nobody has said how many there are.
        {"shape": _shape(NAMES[:3], listed=None)},
        # This count is of every market in a whole evening, not of one field's options.
        _listed(30, title="Harbor Cup Finals Night"),
    ],
)
def test_a_field_the_venue_lists_no_more_options_for_is_whole(meta):
    assert built(options(0.40, 0.25, 0.35), market_metadata=meta)["raw_mass"] == 1.0


# --- options the venue lists and a card leaves out -----------------------------------


def _field(*more, rows=None, **told):
    """Three contenders of ours, and what else the venue has in its list."""
    rows = rows or options(0.40, 0.25, 0.35)
    return {"outcomes": rows, "venue": answer(rows, more=more, **told)}


#: Names that say there is nobody yet, and the one for everybody else.
NOBODY = (
    "Player AB",
    "Person C",
    "Candidate Z",
    "Nominee A",
    "player  B",
    "Placeholder k - TBD Artist",
    "Placeholder ab - TBD Artist",
    "TBD",
)
THE_REST = (
    "Other",
    "others",
    "Any other",
    "Someone  else",
    "The Field",
    "None of the above",
)
#: Somebody can have one of these, and a rule that turns doubtful names away refuses them.
EITHER = (
    "Team GB",
    "Driver 44",
    "Coach V",
    "Team C",
    "Movie 43",
    "Person 7",
    "Country CL",
    "Driver AA",
    "Team ab",
    "Winner of Group A",
    "8th Seed",
    "Bye",
    "Group A",
    "Option B",
    "Placeholder",
    "No One",
    "Another",
    "Neither",
    "None",
    "Field",
    # The words of a slot, or of everybody else, with something more to them.
    "Player ABC",
    "Player Al",
    "Player C Ward",
    "First Player C",
    "Other Harbors",
    "Brother Elm",
    "TBD Ward",
)


def _idle(*names):
    return [said(name, "never_opened") for name in names]


@pytest.mark.parametrize(
    "leg",
    [
        *_idle(*NOBODY, *THE_REST),
        # An empty book, as the other venue writes it.
        said("Player AB", "never_opened", bid=0.0, ask=0.0),
        said("Player AB", "never_opened", bid=0.0, ask=1.0),
        *(said(name, "lost") for name in (NAMES[3], "Team GB", "Other", "X", None)),
    ],
)
def test_a_slot_that_never_opened_and_a_contender_who_is_out_are_not_missing(leg):
    alone = built(**_field())
    assert (alone["unpriced_options"], alone["unpriced_catchall"]) == (0, False)
    assert built(**_field(leg)) == built(**_field(leg, leg)) == alone


@pytest.mark.parametrize(
    "names",
    [
        # The venue counts its empty slots by letter, and the first ones fill up first.
        ("Team A", "Team B"),
        ("Team F", "Team G", "Team H"),
        ("Movie Y", "Movie Z", "Movie AA", "Movie AB"),
        ("Country AA", "Country AB", "Country AC"),
        ("Coach U", "Coach V", "Coach W"),
        # Two rows, and the venue's list in some other order.
        ("Party B", "Film A", "Party A", "film B"),
        # The same slot twice over.
        ("Song A", "Song B", "Song B"),
    ],
)
def test_slots_in_an_unbroken_row_are_nobody(names):
    for order in itertools.permutations(_idle(*names)):
        assert built(**_field(*order)) == built(**_field())


@pytest.mark.parametrize(
    "word",
    [
        "Participant",
        "Team",
        "Party",
        "Country",
        "Company",
        "Movie",
        "Film",
        "Song",
        "Artist",
        "Actor",
        "Actress",
        "Director",
        "Fighter",
        "Goalie",
        "Coach",
        "Manager",
        "Driver",
    ],
)
def test_a_row_of_slots_has_one_of_the_words_for_a_contender(word):
    assert built(**_field(*_idle(f"{word} A", f"{word} B"))) == built(**_field())
    assert refused(**_field(*_idle(f"{word} A"))) == "partial_field"


@pytest.mark.parametrize(
    "names",
    [
        # One letter of a row, and two that somebody else may share.
        ("Team A",),
        ("Coach V", "Coach W"),
        # Country codes come after AA.
        ("Team CL", "Team CM", "Team CN"),
        ("Team GA", "Team GB", "Team GC"),
        ("Country AB", "Country AC", "Country AD"),
        # A gap, and the same letter twice.
        ("Team A", "Team C"),
        ("Team F", "Team G", "Team I"),
        ("Movie Y", "Movie Z", "Movie AB"),
        ("Team A", "Team A"),
        # Small letters are no place in a row.
        ("Team A", "Team b"),
        (*(f"Country A{letter}" for letter in "ABCDEF"), "Country a"),
        # Each word has its own row, and only words for a contender have one.
        ("Team A", "Country B"),
        ("Group A", "Group B", "Group C"),
        ("Vitamin A", "Vitamin B", "Vitamin C"),
        # A number is somebody's own: a car, a bib, a film.
        ("Driver 43", "Driver 44", "Driver 45"),
        ("Team 1", "Team 2", "Team 3"),
        # A whole row, and one more beside it.
        ("Team A", "Team B", "Team GB"),
        ("Team A", "Team B", "Driver 44"),
        ("Team A", "Team B Juniors"),
        ("Team A", "Dream Team B"),
    ],
)
def test_names_that_only_look_like_a_row_of_slots_hold_the_market_back(names):
    assert refused(**_field(*_idle(*names))) == "partial_field"


@pytest.mark.parametrize(
    "beside",
    [
        said("Team B"),
        said("Team B", "lost"),
        said("Team B", "unclear"),
        said("Team B", "never_opened", bid=0.02),
        said("Team B", "never_opened", ask=0.05),
    ],
)
def test_only_a_slot_that_never_opened_makes_a_row(beside):
    assert refused(**_field(*_idle("Team A"), beside)) == "partial_field"
    assert built(**_field(*_idle("Team A", "Team B")))


@pytest.mark.parametrize(
    ("leg", "reason"),
    [
        # It is open today, whatever it is called.
        (said(NAMES[3]), "partial_field"),
        (said("Player AB"), "partial_field"),
        (said("Other"), "partial_field"),
        # It never opened, and the name may be somebody's.
        *(
            (said(name, "never_opened"), "partial_field")
            for name in (NAMES[3], *EITHER, "X", "QZ", "4012", " ", None)
        ),
        # Somebody has quoted it all the same.
        (said("Player AB", "never_opened", bid=0.02), "partial_field"),
        (said("Player AB", "never_opened", ask=0.05), "partial_field"),
        # Paused, disputed, split, or closed without a word on who won.
        (said(NAMES[3], "unclear"), "partial_field"),
        (said("Player AB", "unclear"), "partial_field"),
        (said(NAMES[3], "won"), "graded_option"),
        (said("Other", "won"), "graded_option"),
    ],
)
def test_any_other_option_we_lack_holds_the_market_back(leg, reason):
    assert refused(**_field(leg)) == reason
    beside = (said("Player CD", "never_opened"), said(NAMES[4], "lost"))
    assert refused(**_field(*beside, leg)) == reason


@pytest.mark.parametrize(
    ("meta", "unread", "whole"),
    [
        (_listed(5), 0, True),
        (_listed(6), 0, False),
        ({"shape": _shape(NAMES[:3], listed=5)}, 0, True),
        ({"shape": _shape(NAMES[:3], listed=6)}, 0, False),
        # Two records of ours, and the longer one counts.
        ({"shape": _shape(NAMES[:3], listed=6), **_listed(5)}, 0, False),
        ({"shape": _shape(NAMES[:3], listed=5), **_listed(6)}, 0, False),
        # One more stands in the venue's own list, and nobody can read it.
        (None, 1, False),
        (_listed(5), 1, False),
    ],
)
def test_every_option_anybody_has_counted_is_accounted_for(meta, unread, whole):
    """Three contenders, a slot and somebody who is out make five."""
    row = _field(
        said("Player AB", "never_opened"), said(NAMES[3], "lost"), unread=unread
    )
    if whole:
        assert len(built(**row, market_metadata=meta)["outcomes"]) == 3
    else:
        assert refused(**row, market_metadata=meta) == "partial_field"


def _fourth(price, *, graded=False, name=NAMES[3]):
    return [
        *options(0.40, 0.25, 0.35),
        option(
            104,
            name,
            price,
            None,
            None,
            resolution_source="api_settlement" if graded else None,
        ),
    ]


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("graded", [True, False])
@pytest.mark.parametrize("price", [0.0, None])
def test_a_contender_who_is_out_is_not_listed_and_the_others_keep_their_numbers(
    monkeypatch, source, graded, price
):
    rows = _fourth(price, graded=graded)
    row = market(rows, source=source, venue=answer(rows, leg_104="lost"))
    page = _served_page(monkeypatch, row)
    assert len(page["outcomes"]) == 4
    result = export.build_market(row, as_of=AS_OF)
    assert printed(result) == [
        (
            o["probability"],
            o.get("rendered_percent", export.rendered_percent(o["probability"])),
        )
        for o in page["outcomes"]
        if o["id"] != 104
    ]
    assert NAMES[3] not in by_name(result)
    assert (result["unpriced_options"], result["raw_mass"]) == (0, 1.0)


@pytest.mark.parametrize(
    ("price", "graded", "state", "reason"),
    [
        # The page still has a number for somebody who is out.
        (0.03, True, "lost", "graded_option"),
        (0.03, False, "lost", "graded_option"),
        # Our record says who is out, and the venue does not.
        (0.0, True, "open", "graded_option"),
        (0.0, True, "never_opened", "graded_option"),
        (0.0, True, "unclear", "graded_option"),
        (0.0, True, "won", "graded_option"),
        (0.03, False, "won", "graded_option"),
        # The page lists a contender nobody can be sure is still in it.
        (0.03, False, "unclear", "option_not_open"),
        (None, False, "unclear", "option_not_open"),
        (0.03, False, "never_opened", "option_not_open"),
        (None, False, "never_opened", "option_not_open"),
    ],
)
def test_a_contender_we_hold_is_open_or_out_by_the_venues_own_word(
    price, graded, state, reason
):
    rows = _fourth(price, graded=graded)
    assert refused(rows, venue=answer(rows, leg_104=state)) == reason


@pytest.mark.parametrize("state", ["lost", "open", "never_opened", "unclear", "won"])
def test_a_settled_option_the_page_leaves_out_for_a_live_one_of_its_name(state):
    """The page no longer lists it, so the venue has to say that it is not in the field."""
    rows = _fourth(0.0, graded=True, name=NAMES[0])
    told = answer(rows, leg_104=state)
    if state == "lost":
        assert built(rows, venue=told) == built(rows[:3])
    else:
        assert refused(rows, venue=told) == "graded_option"


def test_a_grade_of_ours_the_venue_says_nothing_about_holds_the_market_back():
    rows = _fourth(0.0, graded=True)
    assert refused(rows, venue=answer(rows[:3])) == "graded_option"
    # Nobody has asked the venue yet, and that is all this market lacks.
    assert refused(rows, venue=None) == "no_venue_answer"
    # No answer helps when the page has a number for somebody who is out, or when the grade
    # does not say which way it went.
    assert refused(_fourth(0.03, graded=True), venue=None) == "graded_option"
    assert refused(_with(rows, 3, is_winner=None), venue=None) == "graded_option"


@pytest.mark.parametrize(
    ("name", "state", "told"),
    [
        # An "Other" nobody has priced is on the page until the venue settles it.
        ("Other", "open", (0, True)),
        ("Other", "never_opened", (0, True)),
        ("Other", "lost", (0, False)),
        # The page leaves a slot like this one out. Somebody may fill it once it is open.
        ("Person C", "open", (1, False)),
        ("Person C", "never_opened", (0, False)),
        ("Person C", "lost", (0, False)),
        ("Other", "unclear", "option_not_open"),
        ("Person C", "unclear", "option_not_open"),
    ],
)
def test_an_empty_slot_we_hold_counts_while_it_is_open(name, state, told):
    row = {
        "outcomes": (rows := _fourth(None, name=name)),
        "venue": answer(rows, leg_104=state),
        "source": "polymarket",
    }
    if isinstance(told, str):
        assert refused(**row) == told
        return
    result = built(**row)
    assert (result["unpriced_options"], result["unpriced_catchall"]) == told
    assert list(by_name(result)) == [NAMES[0], NAMES[2], NAMES[1]]


@pytest.mark.parametrize("name", ["Other", "Person 7"])
def test_a_slot_the_page_prices_before_it_opens_is_no_contender(name):
    rows = _fourth(0.05, name=name)
    assert refused(rows, venue=answer(rows, leg_104="never_opened")) == (
        "option_not_open"
    )


STATES = ("open", "never_opened", "lost", "won", "unclear")
#: Who the venue says our option is: the same as we do, somebody, nobody, or either one.
THEIRS = (NAMES[3], NAMES[4], "Player AB", "Other", "Team GB", "Coach V", None)


def _where_it_stands(rows, name=None, *, theirs=None, **told):
    """What a market comes to in each state the venue can give its last option.

    That is the reason it is left out, or what it says of the options without a price.
    """
    found = {}
    for state in STATES:
        row = {"outcomes": rows, "venue": answer(rows), "source": "polymarket"}
        row["venue"]["legs"][name or rows[-1]["external_id"]] = said(
            theirs, state, **told
        )
        try:
            result = built(**row)
        except export.Excluded as reason:
            found[state] = str(reason)
        else:
            found[state] = result["unpriced_options"], result["unpriced_catchall"]
    return found


@pytest.mark.parametrize("theirs", THEIRS)
def test_every_mix_for_an_option_we_lack(theirs):
    """Open, it is a contender we lack, whatever its name. Out, it is none."""
    nobody = theirs in ("Player AB", "Other")
    assert _where_it_stands(options(0.40, 0.25, 0.35), "0xfourth", theirs=theirs) == {
        "open": "partial_field",
        "never_opened": (0, False) if nobody else "partial_field",
        "lost": (0, False),
        "won": "graded_option",
        "unclear": "partial_field",
    }


@pytest.mark.parametrize("theirs", THEIRS)
@pytest.mark.parametrize(
    # Two the page lists, two it leaves out, and its own line for everybody else.
    "ours",
    [NAMES[3], "Team GB", "Player AB", "Coach V", "Other"],
)
def test_every_mix_for_an_option_we_hold_without_a_price(ours, theirs):
    """Open, it is a contender without a price, but for an "Other" both of us call that.
    Never opened, it is nobody when both of us give it the name of a slot.
    """
    agreed = theirs == ours
    nobody = agreed and ours in ("Player AB", "Other")
    assert _where_it_stands(_fourth(None, name=ours), theirs=theirs) == {
        "open": (0, True) if agreed and ours == "Other" else (1, False),
        "never_opened": (0, ours == "Other") if nobody else "option_not_open",
        "lost": (0, False),
        "won": "graded_option",
        "unclear": "option_not_open",
    }


@pytest.mark.parametrize("theirs", THEIRS)
@pytest.mark.parametrize("ours", [NAMES[3], "Team GB", "Other"])
@pytest.mark.parametrize("hours", [1, 192])
def test_every_mix_for_an_option_we_hold_with_a_price(ours, theirs, hours):
    """The page hides one nobody has confirmed for a week, and lists the option still."""
    fourth = option(104, ours, 0.05, 0.04, 0.06, hours=hours)
    told = _where_it_stands(
        [*options(0.40, 0.25, 0.30), fourth], theirs=theirs, bid=0.04, ask=0.06
    )
    hidden = hours == 192
    agreed = theirs == ours
    assert told == {
        "open": (int(hidden), False) if hidden or agreed else "option_name_differs",
        "never_opened": "option_not_open",
        "lost": (0, False) if hidden else "graded_option",
        "won": "graded_option",
        "unclear": "option_not_open",
    }


@pytest.mark.parametrize(
    ("bid", "ask", "alone"),
    [(None, 0.03, True), (0.0, 0.03, True), (0.01, 0.03, False)],
)
def test_an_other_somebody_bids_on_is_not_empty(bid, ask, alone):
    told = _where_it_stands(
        _fourth(None, name="Other"), theirs="Other", bid=bid, ask=ask
    )
    assert told["open"] == ((0, True) if alone else (1, False))
    # Somebody has quoted it, so it is no slot that never opened.
    assert told["never_opened"] == "option_not_open"


@pytest.mark.parametrize("name", [*THE_REST, *NOBODY, *EITHER])
def test_only_a_name_for_everybody_else_makes_an_empty_other(name):
    """With any other name it is a contender without a price, as soon as it is open."""
    told = _where_it_stands(_fourth(None, name=name), theirs=name, ask=0.03)
    assert told["open"] == ((0, True) if name in THE_REST else (1, False))


@pytest.mark.parametrize("ours", ["Other", NAMES[4]])
def test_an_option_without_a_price_goes_by_the_name_the_venue_gives_it(ours):
    rows = _fourth(None, name=ours)
    told = answer(rows)
    for theirs, listed in (
        (NAMES[3], NAMES[3]),
        (f" {NAMES[3]}  ", NAMES[3]),
        ("Player AB", "Player AB"),
        # The page's own spelling stays, and so does our name when the venue has none.
        (f" {ours.upper()}", None if ours == "Other" else ours),
        (" ", ours),
        (None, ours),
    ):
        told["legs"]["leg-104"]["name"] = theirs
        names = by_name(built(rows, venue=told)).keys() - set(NAMES[:3])
        assert names == ({listed} if listed else set())


@pytest.mark.parametrize("place", [0, 1, 2])
def test_a_price_goes_out_only_under_a_name_the_venue_still_gives(place):
    rows = options(0.40, 0.25, 0.35)
    leg = (told := answer(rows))["legs"][rows[place]["external_id"]]
    for name in (f"  {NAMES[place].upper()} ", NAMES[place].replace(" ", "  ")):
        leg["name"] = name
        assert built(rows, venue=told) == built(rows)
    for name in (NAMES[3], f"{NAMES[place]} II", NAMES[place - 1], "Other", "", None):
        leg["name"] = name
        assert refused(rows, venue=told) == "option_name_differs"


def test_two_contenders_who_have_changed_places_are_not_exported():
    rows = options(0.40, 0.25, 0.35)
    told = answer(rows)
    legs = told["legs"]
    legs["leg-101"], legs["leg-102"] = legs["leg-102"], legs["leg-101"]
    assert refused(rows, venue=told) == "option_name_differs"


# --- the topic staging reads -------------------------------------------------------


@pytest.mark.parametrize(
    ("sport", "category", "tags", "domain"),
    [
        ("basketball", "championship", [], "basketball"),
        # Staging knows an awards show by the venue's word for it.
        ("entertainment", "entertainment", [], "culture"),
        (None, "entertainment", None, "culture"),
        ("other", "economics", [], "economics"),
        # A political label anywhere wins, so staging leaves the market out.
        ("economics", "government", [], "government"),
        ("entertainment", "entertainment", ["awards", "Politics"], "politics"),
        ("geopolitics", "other", [], "geopolitics"),
        # A tag can name more than one topic, so it only ever keeps a market out.
        (None, "other", ["basketball"], "other"),
    ],
)
def test_the_topic_label(sport, category, tags, domain):
    result = built(
        options(0.6, 0.4),
        llm_sport_category=sport,
        category=category,
        category_tags=tags,
    )
    assert result["domain"] == domain


# --- how a shared win counts -------------------------------------------------------

#: The forms venues use, with invented contests.
BY_LEAGUE = (
    "In the event of a tie, this market will resolve according to the official winner as "
    "determined by Harbor League rules."
)
BY_CONTEST = (
    "If two or more artists share the same ranking, ties will be broken according to the "
    "official tie-breaking procedures of Festa da Norhaven 2031."
)
BY_NAME = (
    "If multiple teams are declared winners, this market will resolve in favor of the team "
    "whose listed name comes first alphabetically."
)


@pytest.mark.parametrize(
    "text",
    [
        "",
        # The conditions every field has: nobody wins, or an option is out early.
        'If no winner is declared by the end of 2031, this market will resolve to "Other".',
        'If the 2031 Harbor Cup is cancelled, this market will resolve to "No".',
        (
            "If the 2031 season is cancelled, postponed after the end of 2031, or there is "
            "otherwise no winner declared within that timeframe, this market will resolve to "
            "\u201cOther\u201d."
        ),
        (
            "If at any point it becomes impossible for a listed team to win the 2031 Harbor Cup "
            "(e.g., they are eliminated), the corresponding market will resolve to \u201cNo\u201d."
        ),
        (
            "If a film is not officially nominated for the 2031 Harbor Prize, the corresponding "
            'market will immediately resolve to "No".'
        ),
        (
            'This market will resolve to "Yes" if the listed team is the league\'s champion. '
            'Otherwise, it will resolve to "No".'
        ),
        "If Brackwater Elms wins the 2031 Harbor Cup, then the market resolves to Yes.",
        # A sentence can end inside its quotation marks.
        (
            "The league calls it \u201cthe Cup.\u201d If no winner is declared by the end of "
            '2031, this market will resolve to "Other".'
        ),
        BY_LEAGUE,
        BY_CONTEST,
    ],
)
def test_a_market_without_its_own_rule_for_a_shared_win_follows_the_official_result(
    text,
):
    assert built(options(0.6, 0.4), rules=f"{RULES}\n\n{text}")["shared_win"] is None


@pytest.mark.parametrize(
    "text",
    [
        BY_NAME,
        (
            "In case of a tie for the winner, this market will resolve in favor of the "
            "nominated film whose listed title comes first in alphabetical order."
        ),
        (
            f"{BY_LEAGUE} If multiple winners are announced then this market will resolve "
            "to the player whose listed name comes first alphabetically."
        ),
        (
            f"{BY_CONTEST}\nIf still tied, ties will be broken alphabetically by the "
            "artist\u2019s name as listed in this market."
        ),
    ],
)
def test_a_shared_win_for_the_first_name_in_the_alphabet_is_said(text):
    result = built(options(0.6, 0.4), rules=f"{RULES} {text} The league is the source.")
    assert result["shared_win"] == "first_alphabetically"


@pytest.mark.parametrize(
    "text",
    [
        'If multiple winners are announced, this market will resolve to "Other".',
        (
            "If the league names more than one winner, each listed player's market, "
            'including those of the co-winners, will resolve to "No".'
        ),
        "If the final ends in a tie, the market will resolve to $0.50 for each team.",
        "If two winners are named, both options will resolve to Yes.",
        "If there is no outright winner, this market will resolve to a fair price.",
        "If still tied, ties will be broken by the total number of points received.",
        # A prize that is divided, in words that never say "tie".
        "If two teams finish in first place, each gets half the payout.",
        "Every club that finishes first is paid an equal part of 100 cents.",
        "Each champion's market pays 50%.",
        "If two clubs finish on the same points, both markets are void and refunded.",
        # By last name is another order than by the name this market lists.
        BY_NAME.replace("listed name", "listed last name"),
        (
            "In case of a tie for the winner, this market will resolve in favor of the "
            "nominated actor whose listed last name comes first in alphabetical order."
        ),
        (
            "If still tied, ties will be broken alphabetically by the artist's last name as "
            "listed in this market."
        ),
        BY_NAME.replace("listed name", "last name"),
        BY_NAME.replace("listed name", "surname"),
        BY_NAME.replace("listed name", "name"),
        # A case nobody here has read, whatever it is about.
        "If the top spot is not decided, the older club is the champion.",
        "If the league names no champion, this market resolves to the higher seed.",
        "If no winner is declared, this market will resolve to the higher seed.",
        "Should the league name no champion, this market resolves to the higher seed.",
        "The leader is the champion unless the older club is.",
        "The older club is the champion when the top spot is not decided.",
        "The older club is the champion whenever the top spot is not decided.",
        "Where the top spot is not decided, the older club is the champion.",
        "The older club is the champion while the top spot is open.",
        "The older club is the champion until the league decides.",
        "The leader is the champion, except after a replay.",
        "The leader is the champion, provided the league agrees.",
        "The league names the champion; otherwise the older club is.",
        "In the event of a replay, the older club is the champion.",
        "In the case of a replay, the older club is the champion.",
        # One word away from a form that is read.
        BY_NAME.replace("comes first", "comes last"),
        BY_NAME.replace("will resolve", "will not resolve"),
        BY_NAME.replace(
            "alphabetically.", "alphabetically, unless the league shares the cup."
        ),
        BY_LEAGUE.replace("rules.", "rules, or to the older club."),
        BY_CONTEST.replace("official tie-breaking", "older"),
        # A form that is read, for a part of the market only.
        f"For the men's final only: {BY_NAME}",
        f"For the men's final only: {BY_LEAGUE}",
        # A form that is read, run together with a case that is not.
        'Otherwise, it will resolve to "No".Where the top spot is open, a club wins.',
        f"{BY_LEAGUE}Where the top spot is open, the older club is the champion.",
        f"{BY_NAME}Where the top spot is open, the older club is the champion.",
        # A form that is read, beside one that is not.
        f"{BY_NAME} If the cup is shared, this market will resolve to a fair price.",
    ],
)
def test_any_other_rule_holds_the_market_back(text):
    assert refused(options(0.6, 0.4), rules=f"{RULES} {text}") == "unread_tie_rule"


@pytest.mark.parametrize(
    "text",
    [
        "A tie counts for neither team.",
        "Tied teams do not win.",
        "Tying teams do not win.",
        "The tiebreaker is goal difference.",
        "A dead heat counts for neither team.",
        "A draw counts for neither team.",
        "A drawn final counts for neither team.",
        "Teams level on points do not win.",
        "Co-holders do not win.",
        "A joint title counts for neither team.",
        "A shared title counts for neither team.",
        "The title can be split.",
        "Teams equal on points do not win.",
        "The order of the alphabet decides.",
        "Multiple teams can win.",
        "Several teams can win.",
        "Both teams can win.",
        "Each finalist can win.",
        "Two teams can win.",
        "Three teams can win.",
        "More than one team can win.",
        "Four or more teams can win.",
        "All winners count.",
        "All champions count.",
        "A single team can win.",
        "The sole leader wins.",
        "Only an outright win counts.",
        "A win alongside another team counts.",
        "Teams that finish together do not win.",
        "Simultaneous wins do not count.",
        "The market settles at half.",
        "The market settles in halves.",
        "The market settles at a fraction.",
        "The market settles pro rata.",
        "The market settles in proportion.",
        "A partial win counts.",
        "The title can be divided.",
        "The market pays the older club.",
        "The older club is paid.",
        "The payout goes to the older club.",
        "The market is refunded.",
        "The market is void.",
        "The last name decides.",
        "The family name decides.",
        "The surname decides.",
        "The market settles 50-50.",
        "The market settles at 50%.",
        "The market settles at $0.50.",
        "The market settles at $.50.",
        "The market settles at .5 for the older club.",
    ],
)
def test_a_word_for_two_winners_or_part_of_a_prize_needs_no_if(text):
    with pytest.raises(export.Excluded, match="unread_tie_rule"):
        export.shared_win(text)


@pytest.mark.parametrize(
    "text",
    [
        "The source is the official site of the Harbor Champions Cup.",
        "The listed team needs 10.5 points.",
    ],
)
def test_a_name_or_a_number_that_only_looks_like_one_is_not_a_rule(text):
    assert export.shared_win(text) is None


#: What a venue may say about the one option that is not like the others.
NOTHING = (
    None,
    {"rules": None},
    {"rules": " \n"},
    {"rules": f'{RULES} A tie resolves to "Other".'},
    {"rules": f"{RULES} {BY_NAME}"},
)


@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize("said", NOTHING)
@pytest.mark.parametrize("place", range(5))
def test_one_option_without_the_same_rule_holds_the_market_back(source, said, place):
    """The rules of the others say nothing about it, wherever in the field it stands."""
    slot = option(107, "Person C", None, None, None)
    rows = [*options(0.40, 0.25, 0.35), slot, other()]
    told = answer(rows)
    leg = list(told["legs"])[place]
    if said is None:
        del told["legs"][leg]
    else:
        told["legs"][leg].update(said)
    assert refused(rows, source=source, venue=told) == "unread_tie_rule"
    assert built(rows, source=source)["shared_win"] is None


# --- the receipt -------------------------------------------------------------------


def test_one_bad_market_does_not_take_the_others_with_it():
    rows = [
        market(options(0.6, 0.4), mid=1),
        market(_with(options(0.6, 0.4), 0, current_yes_bid="0.59"), mid=2),
        {"id": 3},
        {"id": [3]},
        market([*options(0.60, 0.30, 0.07), other()], mid=4, source="polymarket"),
        market(options(0.6, 0.4), mid=1),
    ]
    snapshot, receipt = export.build_snapshot(rows, as_of=AS_OF)
    assert [m["id"] for m in snapshot["markets"]] == [1, 4]
    assert receipt["markets_read"] == 6
    assert receipt["exported"] == 2
    assert receipt["excluded"] == {"unusable_row": 4}
    assert receipt["exported_with"]["unpriced_catchall"] == 1


def test_a_market_whose_page_fails_is_counted_and_the_others_go_on(monkeypatch):
    page = export._format_market_detail

    def fail_on_the_second(stored, **kwargs):
        if stored.id == 2:
            raise KeyError("shape")
        return page(stored, **kwargs)

    monkeypatch.setattr(export, "_format_market_detail", fail_on_the_second)
    rows = [market(options(0.6, 0.4), mid=mid) for mid in (1, 2, 3)]
    snapshot, receipt = export.build_snapshot(rows, as_of=AS_OF)
    assert [m["id"] for m in snapshot["markets"]] == [1, 3]
    assert receipt["excluded"] == {"page_failed": 1}


def test_the_receipt_counts_what_staging_will_ask_about():
    proved = {
        "shape": {
            "exhaustive": True,
            "expected_winners": 1,
            "outcome_relation": "competitors",
        }
    }
    rows = [
        market(options(0.6, 0.4), mid=1, market_metadata=proved),
        market(
            [*options(0.60, 0.40), option(103, NAMES[2], 0.01, 0, 0.01)],
            mid=2,
            rules=f"{RULES} {BY_NAME}",
        ),
        market(
            [
                *options(0.60, 0.37),
                option(107, "Person C", None, None, None),
                option(108, "Person D", None, None, None),
            ],
            mid=3,
            source="polymarket",
        ),
        market([*options(0.60, 0.37), other()], mid=4, source="polymarket"),
        market(**_field(said("Player AB", "never_opened")), mid=5),
        market(**_field(said("Other", "never_opened"), said(NAMES[3], "lost")), mid=6),
    ]
    _, receipt = export.build_snapshot(rows, as_of=AS_OF)
    assert receipt == {
        "as_of": "2026-08-01T12:00:00+00:00",
        "markets_read": 6,
        "exported": 6,
        "excluded": {},
        "exported_with": {
            "one_winner_proved": 1,
            "independent_prices": 1,
            "unpriced_catchall": 1,
            "unpriced_options": 2,
            "reserved_slots": 1,
            "shared_win_rule": 1,
            "slots_never_opened": 2,
            "contenders_out": 1,
        },
    }
    assert not any(name in json.dumps(receipt) for name in (*NAMES, "Harbor", "Person"))


# --- the command, offline ----------------------------------------------------------


def _rows_file(tmp_path, rows, **changes):
    path = tmp_path / "rows.json"
    path.write_text(
        json.dumps({"schema": export.ROWS_SCHEMA, "markets": rows, **changes})
    )
    return path


def _replay(tmp_path, rows, *extra, out="snapshot.json"):
    source = rows if hasattr(rows, "read_text") else _rows_file(tmp_path, rows)
    return export.main(
        ["--from-json", str(source), "--output", str(tmp_path / out), *extra]
    )


def test_a_replay_writes_one_private_file_and_prints_counts_only(tmp_path, capsys):
    rows = [market(options(0.6, 0.4)), market(options(0.6), mid=12)]
    assert _replay(tmp_path, rows, "--as-of", AS_OF.isoformat()) == 0
    snapshot, receipt = export.build_snapshot(rows, as_of=AS_OF)
    shown = capsys.readouterr()
    assert json.loads(shown.out) == {**receipt, "clock": "fixed"}
    assert shown.err == ""
    out = tmp_path / "snapshot.json"
    assert json.loads(out.read_text()) == snapshot
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_the_command_runs_on_its_own_from_any_folder(tmp_path):
    rows = _rows_file(tmp_path, [market(options(0.6, 0.4))])
    out = tmp_path / "snapshot.json"
    done = subprocess.run(
        [
            sys.executable,
            export.__file__,
            "--from-json",
            str(rows),
            "--output",
            str(out),
        ],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert json.loads(done.stdout)["exported"] == 1
    assert len(json.loads(out.read_text())["markets"]) == 1


def test_titles_are_printed_only_when_asked_for(tmp_path, capsys):
    rows = [
        market(options(0.6, 0.4)),
        market(options(0.6), mid=12, name="2031 Tarn Shield Winner"),
    ]
    assert _replay(tmp_path, rows) == 0
    assert "Harbor" not in capsys.readouterr().out
    assert _replay(tmp_path, rows, "--show-titles", out="again.json") == 0
    assert json.loads(capsys.readouterr().out)["titles"] == {
        "exported": ["2031 Harbor Cup Winner"],
        "too_few_options": ["2031 Tarn Shield Winner"],
    }


def test_an_old_rows_file_does_not_pass_for_fresh(tmp_path, capsys):
    assert _replay(tmp_path, [market(options(0.6, 0.4))]) == 0
    assert json.loads(capsys.readouterr().out)["clock"] == "now"
    (exported,) = json.loads((tmp_path / "snapshot.json").read_text())["markets"]
    assert all(row["quote_age_hours"] > 24 for row in exported["outcomes"])


def test_an_export_of_nothing_fails_and_writes_no_snapshot(tmp_path, capsys):
    assert _replay(tmp_path, [market(options(0.6))]) == 1
    assert json.loads(capsys.readouterr().out)["excluded"] == {"too_few_options": 1}
    assert not (tmp_path / "snapshot.json").exists()


def test_the_output_stays_out_of_every_checkout(tmp_path, capsys):
    rows = _rows_file(tmp_path, [market(options(0.6, 0.4))])
    clone = tmp_path / "clone"
    (clone / ".git").mkdir(parents=True)
    (clone / "notes").mkdir()
    for folder in (export.REPO, export.REPO / "backend", clone, clone / "notes"):
        inside = folder / "snapshot-never-written.json"
        assert export.main(["--from-json", str(rows), "--output", str(inside)]) == 1
        assert "checkout" in capsys.readouterr().err
        assert not inside.exists()


@pytest.mark.parametrize("flag", ["--output", "--rows-output"])
def test_an_existing_file_is_never_replaced(tmp_path, flag):
    rows = _rows_file(tmp_path, [market(options(0.6, 0.4))])
    kept = tmp_path / "kept.json"
    kept.write_text("kept")
    args = {
        "--output": str(tmp_path / "new.json"),
        "--rows-output": str(tmp_path / "rows2.json"),
    }
    args[flag] = str(kept)
    command = [part for pair in args.items() for part in pair]
    assert export.main(["--from-json", str(rows), *command]) == 1
    # Not even one that appeared after the command looked.
    with pytest.raises(FileExistsError):
        export._write_private(kept, {})
    assert kept.read_text() == "kept"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["kept.json", "rows.json"]


@pytest.mark.parametrize(
    "text",
    [
        "[]",
        "not json",
        '{"schema": "derived-cu-rows/4"}',
        # Its answers can lack a contender without a word.
        '{"schema": "derived-cu-rows/3", "markets": []}',
        '{"schema": "derived-cu-rows/4", "markets": {}}',
        '{"schema": "derived-cu-rows/4", "markets": [7]}',
        '{"schema": "derived-cu-rows/4", "markets": [], "notes": "Harbor"}',
        '{"schema": "derived-cu-rows/4", "markets": [{"id": 1, "id": 2}]}',
        '{"schema": "derived-cu-rows/4", "markets": [{"id": NaN}]}',
    ],
)
def test_a_rows_file_in_another_shape_is_refused(tmp_path, capsys, text):
    source = tmp_path / "rows.json"
    source.write_text(text)
    assert _replay(tmp_path, source) == 1
    shown = capsys.readouterr()
    assert shown.out == "" and "Harbor" not in shown.err
    assert not (tmp_path / "snapshot.json").exists()


@pytest.mark.parametrize(
    "command",
    [
        ["--database", "--as-of", "2026-08-01T12:00:00+00:00"],
        ["--from-json", "rows.json", "--as-of", "2026-08-01T12:00:00"],
        [
            *("--from-json", "rows.json", "--ask-venues"),
            *("--as-of", "2026-08-01T12:00:00+00:00"),
        ],
        ["--from-json", "rows.json", "--database"],
        [],
    ],
)
def test_an_unclear_command_is_a_usage_error(tmp_path, command):
    with pytest.raises(SystemExit) as stopped:
        export.main([*command, "--output", str(tmp_path / "snapshot.json")])
    assert stopped.value.code == 2


# --- asking the venues -------------------------------------------------------------


class _Venues:
    """Both venues behind their own clients, holding what ``lists`` was told."""

    def __init__(self):
        self.events, self.books = {}, {}
        self.asked, self.down, self.broken = [], set(), {}

    def lists(self, row, *rules, about=RULES):
        """The venue's event for a row: an option for each text, in the row's order.

        Fewer texts leave the last options out. One more is an option the row lacks.
        """
        legs = [
            (o["external_id"], o["name"], (o["current_yes_bid"], o["current_yes_ask"]))
            for o in row["outcomes"]
        ] + [("0xadded", NAMES[3], (0.1, 0.12))]
        self.events[row["external_id"]] = {"about": about, "legs": [], "raw": {}}
        for (leg, name, book), text in zip(legs, rules):
            self.adds(row, name, leg=leg, text=text, book=book)
        return row

    def adds(self, row, name, *, leg="0xfourth", text=RULES, book=(None, None), **raw):
        """One more option in the venue's list, with any of its raw fields replaced."""
        self.events[row["external_id"]]["legs"].append((leg, name, text, raw))
        self.books[leg] = book

    def answer(self, request):
        self.asked.append(request.url)
        host = request.url.host
        if host == "clob.polymarket.com":
            items = json.loads(request.content)
            if len(items) > 2 * export.CLOB_TOKENS_PER_REQUEST:
                return httpx.Response(400)
            return httpx.Response(200, json=self._prices(items))
        ids = request.url.params.get_list("id") or [request.url.path.rsplit("/", 1)[-1]]
        if self.down & set(ids):
            return httpx.Response(503)
        if broken := self.broken.keys() & set(ids):
            return httpx.Response(200, text=self.broken[broken.pop()])
        known = [i for i in ids if i in self.events]
        if host == "gamma-api.polymarket.com":
            unasked = {"id": "1", "description": RULES, "markets": []}
            return httpx.Response(200, json=[*map(self._gamma, known), unasked])
        if not known:
            return httpx.Response(404)
        return httpx.Response(200, json={"event": self._kalshi(*known)})

    def _gamma(self, event_id):
        event = self.events[event_id]
        return {
            "id": event_id,
            "description": event["about"],
            "active": True,
            "closed": False,
            "archived": False,
            "markets": [
                {
                    "conditionId": leg,
                    "question": f"Will {name} win the 2031 Harbor Cup?",
                    "groupItemTitle": name,
                    "description": text,
                    "outcomes": '["Yes", "No"]',
                    "clobTokenIds": json.dumps([f"{leg}:yes", f"{leg}:no"]),
                    "active": True,
                    "closed": False,
                    "archived": False,
                    "acceptingOrders": True,
                    "umaResolutionStatuses": "[]",
                    "outcomePrices": '["0.505", "0.495"]',
                    "volume": "1200.5",
                    "volumeNum": 1200.5,
                    "volumeClob": 1200.5,
                    "lastTradePrice": 0.5,
                    # Gamma's own copy of the book runs behind the order book itself.
                    "bestBid": 0.5,
                    "bestAsk": 0.51,
                    **raw,
                }
                for leg, name, text, raw in event["legs"]
            ],
            **event["raw"],
        }

    def _prices(self, items):
        prices = {}
        for item in items:
            leg, _, side = item["token_id"].partition(":")
            if leg not in self.books:
                continue
            bid, ask = self.books[leg]
            if side == "no":
                bid, ask = ask and round(1 - ask, 4), bid and round(1 - bid, 4)
            told = bid if item["side"] == "BUY" else ask
            prices.setdefault(item["token_id"], {})[item["side"]] = str(told or 0)
        return prices

    def _kalshi(self, ticker):
        event = self.events[ticker]
        return {
            "event_ticker": ticker,
            "markets": [
                {
                    "ticker": leg,
                    "event_ticker": ticker,
                    "title": f"Will {name} win the 2031 Harbor Cup?",
                    "yes_sub_title": name,
                    "no_sub_title": name,
                    "status": "active",
                    "result": "",
                    "volume_fp": "1200.00",
                    "open_interest_fp": "310.00",
                    "last_price_dollars": "0.5000",
                    "rules_primary": text,
                    "rules_secondary": event["about"],
                    **{
                        f"yes_{side}_dollars": None if price is None else f"{price:.4f}"
                        for side, price in zip(("bid", "ask"), self.books[leg])
                    },
                    **raw,
                }
                for leg, name, text, raw in event["legs"]
            ],
            **event["raw"],
        }


@pytest.fixture
def venues(monkeypatch):
    held = _Venues()
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        functools.partial(
            httpx.AsyncClient, transport=httpx.MockTransport(held.answer)
        ),
    )
    return held


def _unasked(source, mid=11, prices=(0.40, 0.25, 0.35), **extra):
    """A row as the database gives it, with the ids that venue uses."""
    rows = options(*prices, start=100 * mid + 1)
    for o in rows:
        o["external_id"] = (
            f"0x{o['id']:x}" if source == "polymarket" else f"T-{o['id']}"
        )
    return market(rows, source=source, mid=mid, venue=None, **extra)


def _asked(rows):
    """What asking gave: how a shared win counts in each market, the rest, and the calls."""
    calls = asyncio.run(export.ask_venues(rows, clock=lambda: AS_OF))
    snapshot, receipt = export.build_snapshot(rows, as_of=AS_OF)
    exported = {m["id"]: m["shared_win"] for m in snapshot["markets"]}
    return exported, receipt["excluded"], calls


BOTH = pytest.mark.parametrize("source", ["kalshi", "polymarket"])


def test_a_venue_is_asked_only_when_told_to(tmp_path, venues, capsys):
    row = venues.lists(_unasked("polymarket"), *[BY_NAME] * 3)
    assert _replay(tmp_path, [row]) == 1
    assert json.loads(capsys.readouterr().out)["excluded"] == {"no_venue_answer": 1}
    assert venues.asked == []


def test_a_venue_is_asked_only_about_markets_that_lack_nothing_else(venues):
    rows = [
        venues.lists(_unasked("polymarket", 11), *[BY_NAME] * 3),
        market(options(0.6, 0.4), mid=12, source="polymarket"),
        venues.lists(
            _unasked("polymarket", 13, mutually_exclusive=False), *[RULES] * 3
        ),
        venues.lists(_unasked("polymarket", 14), *[BY_LEAGUE] * 3),
        # No client here reads this venue, and this price is from after the present.
        _unasked("elsewhere", 15),
        venues.lists(_unasked("polymarket", 16), *[RULES] * 3),
    ]
    _with(rows[-1]["outcomes"], 1, last_updated="2026-08-01T14:00:00+00:00")
    exported, excluded, calls = _asked(rows)
    assert exported == {11: "first_alphabetically", 12: None, 14: None}
    assert excluded == {
        "future_quote_time": 1,
        "no_venue_answer": 1,
        "not_mutually_exclusive": 1,
    }
    assert calls == {"needed": 2, "read": 2, "failed_calls": 0}
    events, _ = venues.asked
    assert events.path == "/events"
    assert events.params.get_list("id") == ["900011", "900014"]


@BOTH
@pytest.mark.parametrize(
    ("rules", "reason"),
    [
        # One option's own text is enough to change how the whole market settles.
        ((RULES, RULES, 'A tie resolves to "Other".'), "unread_tie_rule"),
        ((RULES, RULES, None), "unread_tie_rule"),
        ((RULES, RULES, " "), "unread_tie_rule"),
        # The venue left an option out of its answer, or all of them.
        ((RULES, RULES), "unread_tie_rule"),
        ((), "unread_tie_rule"),
        # It lists one more than the row holds.
        ((RULES, RULES, RULES, RULES), "partial_field"),
    ],
)
def test_every_option_the_venue_lists_is_read(venues, source, rules, reason):
    row = venues.lists(_unasked(source), *rules)
    assert _asked([row])[:2] == ({}, {reason: 1})


@BOTH
def test_a_rule_stated_once_for_all_the_options_is_read(venues, source):
    """Polymarket writes it on the event, and Kalshi under each option's own sentence."""
    row = venues.lists(_unasked(source), *[RULES] * 3, about=BY_NAME)
    assert _asked([row])[0] == {11: "first_alphabetically"}


def _books(row):
    result = export.build_market(row, as_of=AS_OF)
    return [(o["bid"], o["ask"]) for o in result["outcomes"]]


@BOTH
def test_each_bid_and_ask_is_what_the_venue_answers(venues, source, monkeypatch):
    """Not what the row kept, and on Polymarket not the older copy beside the rules."""
    monkeypatch.setattr(export, "CLOB_TOKENS_PER_REQUEST", 2)
    row = venues.lists(_unasked(source), *[RULES] * 3)
    first, second, _ = (o["external_id"] for o in row["outcomes"])
    venues.books.update({first: (0.35, 0.47), second: (0.24, None)})
    assert _asked([row])[0] == {11: None}
    assert _books(row) == [(0.35, 0.47), (0.34, 0.36), (0.24, None)]


@BOTH
def test_an_answer_carries_the_time_before_the_venue_was_asked(venues, source):
    """So each bid and ask is at least that new, however long the answer took."""
    row = venues.lists(_unasked(source), *[RULES] * 3)
    asyncio.run(
        export.ask_venues(
            [row], clock=lambda: AS_OF + timedelta(minutes=len(venues.asked))
        )
    )
    assert venues.asked
    assert row["venue"]["read_at"] == AS_OF.isoformat()


def test_a_polymarket_option_its_order_book_does_not_know_has_no_book(venues):
    row = venues.lists(_unasked("polymarket"), *[RULES] * 3)
    del venues.books[row["outcomes"][1]["external_id"]]
    assert _asked([row])[1] == {"no_book": 1}


def test_both_sides_of_one_polymarket_condition_are_read(venues):
    """Each side has its own name and order book, and a repeat of a side has the same."""
    row = _unasked("polymarket", prices=(0.62, 0.40, 0.62))
    first, second, repeat = row["outcomes"]
    second["external_id"] = f"{first['external_id']}_side1"
    repeat.update(external_id=f"{first['external_id']}_yes", name=first["name"])
    venues.lists(row)
    _pair(venues, row, *NAMES[:2], book=(0.61, 0.63))
    assert _asked([row])[0] == {11: None}
    assert _books(row) == [(0.61, 0.63), (0.37, 0.39)]
    # The venue has the two the other way round, or somebody else on the second side.
    for sides, reason in (
        (NAMES[1::-1], "option_name_differs"),
        ((NAMES[0], NAMES[3]), "option_name_differs"),
        (("Yes", "No"), "option_name_differs"),
        ((NAMES[0], "No"), "partial_field"),
    ):
        row["venue"] = None
        venues.lists(row)
        _pair(venues, row, *sides, book=(0.61, 0.63))
        assert _asked([row])[1] == {reason: 1}


def _pair(venues, row, *sides, title="Harbor Cup Final", **more):
    """The first option's condition as a contest between two, each with a side."""
    venues.adds(
        row,
        NAMES[0],
        leg=row["outcomes"][0]["external_id"].removesuffix("_side1"),
        groupItemTitle=None,
        question=title,
        outcomes=json.dumps(sides),
        **more,
    )


@pytest.mark.parametrize("held", ["", "_side1"])
def test_a_side_we_lack_is_an_option_we_lack(venues, held):
    """Each of two named sides is a contender of its own. The "No" of one is nobody."""
    row = _unasked("polymarket")
    first = row["outcomes"][0]
    alone = first["external_id"]
    first["external_id"] += held
    sides = [NAMES[0], NAMES[3]] if not held else [NAMES[3], NAMES[0]]
    for raw, reason in (
        ({}, "partial_field"),
        (IDLE["polymarket"], "partial_field"),
        # One side has won when the other is out.
        (OUT["polymarket"], "graded_option"),
    ):
        row["venue"] = None
        venues.lists(row)
        _pair(venues, row, *sides, book=(0.59, 0.61) if held else (0.39, 0.41), **raw)
        for o in row["outcomes"][1:]:
            book = o["current_yes_bid"], o["current_yes_ask"]
            venues.adds(row, o["name"], leg=o["external_id"], book=book)
        assert _asked([row])[1] == {reason: 1}
        other_side = alone if held else f"{alone}_side1"
        assert row["venue"]["legs"][other_side]["name"] == NAMES[3]


def test_the_no_of_an_option_is_no_option_of_its_own(venues):
    row = venues.lists(_unasked("polymarket"), *[RULES] * 3)
    for sides in ('["Yes", "No"]', '["YES", " no "]', '["Yes", ""]', '["Yes"]'):
        row["venue"] = None
        venues.events["900011"]["raw"] = {
            "markets": [
                {**m, "outcomes": sides} for m in venues._gamma("900011")["markets"]
            ]
        }
        assert _asked([row])[0] == {11: None}
        assert {leg["name"] for leg in row["venue"]["legs"].values()} == {*NAMES[:3]}


def _relabel(venues, row, labels, **raw):
    """The venue's list for a row of three, with these labels on its first condition."""
    venues.lists(row, *[RULES] * 3)
    first = venues.events[row["external_id"]]["legs"][0][3]
    first.update({"outcomes": json.dumps(labels), **raw})


def test_a_condition_is_read_only_when_its_labels_say_who_both_its_sides_are(venues):
    """Every pair of labels. "Yes" is the option itself and its "No" is nobody, also when
    only that label is lost. Two names are two options. In any other pair there can be a
    contender nobody can read.
    """
    row = _unasked("polymarket")
    sides = [
        f"{row['outcomes'][0]['external_id']}{suffix}" for suffix in ("", "_side1")
    ]
    words = (NAMES[0], NAMES[3], "Yes", " YES", "No", "no ", "", " ", "\u00a0", None)
    told = {}
    for labels in [(), *((a,) for a in words), *itertools.product(words, words)]:
        row["venue"] = None
        _relabel(venues, row, labels)
        _asked([row])
        legs = row["venue"]["legs"]
        told[labels] = [legs[side]["name"] for side in sides if side in legs]
        assert row["venue"]["unread"] == (0 if told[labels] else 1)
    expected = {labels: [] for labels in told}
    for yes in ("Yes", " YES"):
        expected[(yes,)] = [NAMES[0]]
        for no in ("No", "no ", "", " ", "\u00a0"):
            expected[yes, no] = [NAMES[0]]
    for two in (NAMES[0], NAMES[3]), (NAMES[3], NAMES[0]):
        expected[two] = [*two]
    assert told == expected


@pytest.mark.parametrize(
    ("labels", "unread"),
    [
        # The venue sends a string that holds a list. A plain list says the same.
        (["Yes", "No"], 0),
        (None, 1),
        ("", 1),
        ("Yes", 1),
        ('"Yes"', 1),
        ('{"Yes": "No"}', 1),
        ('[["Yes", "No"]]', 1),
        ('["Yes", "No"', 1),
        ('["Yes", "No", ""]', 1),
        ('["Yes", "No", "Draw"]', 1),
        (json.dumps([NAMES[0], "", NAMES[3]]), 1),
        (json.dumps([NAMES[0], NAMES[3], "Draw"]), 1),
    ],
)
def test_labels_that_are_no_pair_say_nothing(venues, labels, unread):
    row = _unasked("polymarket")
    _relabel(venues, row, (), outcomes=labels)
    assert _asked([row])[1] == ({"partial_field": 1} if unread else {})
    assert row["venue"]["unread"] == unread


#: A contest between two in which the venue does not say who one of them is, and labels
#: that say even less.
IN_DOUBT = [
    [NAMES[0], ""],
    [NAMES[0]],
    [NAMES[0], " "],
    [NAMES[0], None],
    [NAMES[0], "No"],
    [NAMES[0], "Yes"],
    [NAMES[0], NAMES[0].upper()],
    [NAMES[0], "", NAMES[3]],
    ["", NAMES[3]],
    [None, NAMES[3]],
    ["No", NAMES[3]],
    ["Yes", NAMES[3]],
    ["", "No"],
    ["No", "Yes"],
    ["No", "No"],
    ["Yes", "Yes"],
    ["", ""],
    [],
]


@pytest.mark.parametrize("state", STATES)
def test_a_side_nobody_can_read_holds_a_field_back_in_every_state(venues, state):
    """Whatever we hold of that condition, with a price or without. When its first side
    lost, the one nobody can read has won.
    """
    whole = set()
    for holds, priced, labels in itertools.product(
        ("first", "second", "both", "neither"),
        (True, False),
        (["Yes", "No"], *IN_DOUBT),
    ):
        row = _unasked("polymarket")
        _relabel(venues, row, labels, **SENT[state]["polymarket"])
        first, *others = row["outcomes"]
        second = option(190, NAMES[3], 0.60, 0.59, 0.61)
        second["external_id"] = f"{first['external_id']}_side1"
        sides = {"first": [first], "second": [second], "both": [first, second]}
        ours = sides.get(holds, [])
        if not priced:
            nothing = ("current_probability", "current_yes_bid", "current_yes_ask")
            ours = [o | dict.fromkeys(nothing) for o in ours]
        row["outcomes"] = [*ours, *others]
        exported, excluded, _ = _asked([row])
        if labels in IN_DOUBT:
            assert (exported, excluded) == ({}, {"partial_field": 1}), labels
        elif exported:
            market = export.build_market(row, as_of=AS_OF)
            if not market["unpriced_options"]:
                whole.add((holds, priced))
    # With "Yes" and "No" it is one option, and where that one stands decides.
    assert whole == {
        "open": {("first", True)},
        "lost": {("first", False), ("neither", True), ("neither", False)},
    }.get(state, set())


def test_kalshi_is_asked_one_event_at_a_time(venues):
    rows = [
        _unasked("kalshi", mid, external_id=ticker)
        for mid, ticker in ((1, "HARBOR-31"), (2, "TARN-31"), (3, "GONE-31"))
    ]
    for row in rows[:2]:
        venues.lists(row, *[RULES] * 3)
    exported, excluded, calls = _asked(rows)
    assert (exported, excluded) == ({1: None, 2: None}, {"no_venue_answer": 1})
    assert calls == {"needed": 3, "read": 2, "failed_calls": 0}
    assert [url.path.rsplit("/", 1)[-1] for url in venues.asked] == [
        "GONE-31",
        "HARBOR-31",
        "TARN-31",
    ]


def _polymarket_rows(venues, count):
    return [
        venues.lists(_unasked("polymarket", 10 + n), *[RULES] * 3)
        for n in range(1, count + 1)
    ]


def test_a_failed_call_costs_only_the_markets_it_asked_about(venues, monkeypatch):
    monkeypatch.setattr(export, "_POLYMARKET_BATCH", 2)
    rows = _polymarket_rows(venues, 5)
    venues.down.add("900012")
    exported, excluded, calls = _asked(rows)
    assert (set(exported), excluded) == ({13, 14, 15}, {"no_venue_answer": 2})
    assert calls == {"needed": 5, "read": 3, "failed_calls": 1}


@BOTH
@pytest.mark.parametrize(
    "text",
    [
        "<html>",
        "7",
        '[{"id": "900012"}, 7]',
        '[{"id": "900012", "markets": 7}]',
        '{"event": {"markets": [7]}}',
    ],
)
def test_an_answer_that_makes_no_sense_costs_only_its_own_market(
    venues, monkeypatch, source, text
):
    monkeypatch.setattr(export, "_POLYMARKET_BATCH", 1)
    rows = [venues.lists(_unasked(source, mid), *[RULES] * 3) for mid in (11, 12, 13)]
    venues.broken["900012"] = text
    exported, excluded, calls = _asked(rows)
    assert set(exported) == {11, 13}
    assert sum(excluded.values()) == 1
    assert calls["needed"] == 3


def test_a_book_no_market_can_have_is_no_answer(venues):
    """Polymarket's client leaves such a number out by itself."""
    rows = [venues.lists(_unasked("kalshi", mid), *[RULES] * 3) for mid in (11, 12)]
    venues.books[rows[0]["outcomes"][0]["external_id"]] = (0.39, 1.5)
    exported, excluded, calls = _asked(rows)
    assert (set(exported), excluded) == ({12}, {"no_venue_answer": 1})
    assert (calls["read"], rows[0]["venue"]) == (1, None)


def test_an_event_without_a_list_costs_only_its_own_market(venues):
    """The others asked about in the same call keep their answers."""
    rows = _polymarket_rows(venues, 2)
    venues.events["900011"]["raw"] = {"markets": None}
    exported, excluded, _ = _asked(rows)
    assert (set(exported), excluded) == ({12}, {"unread_tie_rule": 1})


#: What each venue sends for an option that never opened. Nobody has traded or quoted it.
IDLE = {
    "polymarket": {
        "active": False,
        "outcomePrices": '["0.5", "0.5"]',
        "volume": "0",
        "volumeNum": 0,
        "volumeClob": 0,
        "lastTradePrice": 0,
        "bestBid": 0,
        "bestAsk": 1,
    },
    "kalshi": {
        "status": "inactive",
        "volume_fp": "0.00",
        "open_interest_fp": "0.00",
        "last_price_dollars": "0.0000",
        "yes_bid_dollars": "0.0000",
        "yes_ask_dollars": "0.0000",
    },
}


def _paid(prices, status="resolved"):
    return {
        "closed": True,
        "acceptingOrders": False,
        "umaResolutionStatus": status,
        "outcomePrices": prices,
    }


OUT = {
    "polymarket": _paid('["0", "1"]'),
    "kalshi": {"status": "finalized", "result": "no"},
}
WON = {
    "polymarket": _paid('["1", "0"]'),
    "kalshi": {"status": "finalized", "result": "yes"},
}


@pytest.mark.parametrize(
    ("source", "raw", "state"),
    [
        *((source, {}, "open") for source in IDLE),
        *((source, IDLE[source], "never_opened") for source in IDLE),
        *((source, OUT[source], "lost") for source in IDLE),
        *((source, WON[source], "won") for source in IDLE),
        ("polymarket", {"acceptingOrders": None}, "open"),
        ("polymarket", {"acceptingOrders": False}, "unclear"),
        ("polymarket", {"active": None}, "unclear"),
        ("polymarket", {"closed": None}, "unclear"),
        ("polymarket", {"archived": True}, "unclear"),
        # Closed, and not settled: a quote is no result, and a dispute can turn one round.
        ("polymarket", _paid('["0", "1"]', None), "unclear"),
        ("polymarket", _paid('["0", "1"]', "proposed"), "unclear"),
        ("polymarket", _paid('["0", "1"]', "disputed"), "unclear"),
        ("polymarket", _paid('["0.006", "0.994"]'), "unclear"),
        ("polymarket", _paid('["0.5", "0.5"]'), "unclear"),
        ("polymarket", _paid("null"), "unclear"),
        # Open, and somebody has proposed a result.
        ("polymarket", {"umaResolutionStatus": "proposed"}, "unclear"),
        ("polymarket", {"umaResolutionStatus": "disputed"}, "unclear"),
        ("polymarket", {"umaResolutionStatuses": '["proposed"]'}, "unclear"),
        ("polymarket", IDLE["polymarket"] | {"archived": True}, "never_opened"),
        # Nobody has traded it yet, and anybody can.
        ("polymarket", IDLE["polymarket"] | {"active": True}, "open"),
        ("kalshi", IDLE["kalshi"] | {"status": "active"}, "open"),
        # A number the venue does not give is not a zero.
        ("polymarket", IDLE["polymarket"] | {"bestAsk": None}, "unclear"),
        *(
            ("polymarket", IDLE["polymarket"] | sign, "unclear")
            for sign in (
                {"volume": "12.5"},
                {"volumeNum": 12.5},
                {"volumeNum": "some"},
                {"lastTradePrice": 0.02},
                {"bestBid": 0.01},
                {"bestAsk": 0.68},
                {"umaResolutionStatus": "proposed"},
                {"closed": True},
            )
        ),
        ("kalshi", {"status": "listed"}, "unclear"),
        ("kalshi", {"status": "closed"}, "unclear"),
        ("kalshi", {"status": "inactive"}, "unclear"),
        ("kalshi", {"result": "no"}, "unclear"),
        # Called, and somebody can still dispute it.
        ("kalshi", {"status": "determined", "result": "no"}, "unclear"),
        ("kalshi", {"status": "disputed", "result": "no"}, "unclear"),
        ("kalshi", {"status": "amended", "result": "no"}, "unclear"),
        ("kalshi", {"status": "determined", "result": "yes"}, "won"),
        ("kalshi", {"status": "finalized", "result": ""}, "unclear"),
        ("kalshi", {"status": "finalized", "result": "scalar"}, "unclear"),
        ("kalshi", IDLE["kalshi"] | {"status": "closed"}, "unclear"),
        ("kalshi", IDLE["kalshi"] | {"status": "finalized"}, "unclear"),
        ("kalshi", IDLE["kalshi"] | {"status": "initialized"}, "never_opened"),
        ("kalshi", IDLE["kalshi"] | {"yes_ask_dollars": "1.0000"}, "never_opened"),
        *(
            ("kalshi", IDLE["kalshi"] | sign, "unclear")
            for sign in (
                {"volume_fp": "3.00"},
                {"open_interest_fp": "3.00"},
                {"last_price_dollars": "0.0200"},
                {"yes_bid_dollars": "0.0100"},
                {"yes_ask_dollars": "0.6800"},
                {"result": "no"},
            )
        ),
    ],
)
def test_where_an_option_stands_is_read_from_the_venues_own_fields(
    venues, source, raw, state
):
    row = venues.lists(_unasked(source), *[RULES] * 3)
    venues.adds(row, NAMES[3], **raw)
    _asked([row])
    legs = row["venue"]["legs"]
    assert (legs["0xfourth"]["name"], legs["0xfourth"]["state"]) == (NAMES[3], state)
    assert [legs[o["external_id"]]["state"] for o in row["outcomes"]] == ["open"] * 3


def test_a_number_the_venue_leaves_out_is_not_a_zero(venues):
    row = venues.lists(_unasked("polymarket"), *[RULES] * 3)
    venues.adds(row, "Player AB", **IDLE["polymarket"])
    told = venues._gamma("900011")["markets"]
    del told[-1]["volumeNum"]
    venues.events["900011"]["raw"] = {"markets": told}
    assert _asked([row])[1] == {"partial_field": 1}
    assert row["venue"]["legs"]["0xfourth"]["state"] == "unclear"


@pytest.mark.parametrize(
    "raw", [{"active": False}, {"closed": True}, {"archived": True}]
)
def test_no_option_of_an_event_that_is_over_is_open(venues, raw):
    row = venues.lists(_unasked("polymarket"), *[RULES] * 3)
    venues.events["900011"]["raw"] = raw
    assert _asked([row])[1] == {"option_not_open": 1}


def test_the_other_side_of_a_condition_wins_when_its_first_side_loses(venues):
    row = _unasked("polymarket", prices=(0.62, 0.38))
    first, second = row["outcomes"]
    second["external_id"] = f"{first['external_id']}_side1"
    venues.lists(row)
    _pair(venues, row, *NAMES[:2], **OUT["polymarket"])
    assert _asked([row])[1] == {"graded_option": 1}
    states = {i: leg["state"] for i, leg in row["venue"]["legs"].items()}
    assert states == {first["external_id"]: "lost", second["external_id"]: "won"}


def test_an_option_goes_by_its_short_name_or_else_by_its_question(venues):
    rows = []
    for source, short in (
        ("polymarket", {"groupItemTitle": None}),
        ("kalshi", {"yes_sub_title": " "}),
    ):
        row = venues.lists(_unasked(source, len(rows) + 11), *[RULES] * 3)
        venues.adds(row, NAMES[3], **short)
        rows.append(row)
    _asked(rows)
    assert {row["venue"]["legs"]["0xfourth"]["name"] for row in rows} == {
        f"Will {NAMES[3]} win the 2031 Harbor Cup?"
    }


@pytest.mark.parametrize(
    ("source", "raw"),
    [
        ("kalshi", [{"title": None}]),
        ("kalshi", [{"ticker": None}]),
        ("kalshi", [{"title": None}, {"ticker": None}]),
        # A second option under an id the list already has.
        ("kalshi", [{"ticker": "T-1101"}]),
        ("polymarket", [{"conditionId": None}]),
        ("polymarket", [{"conditionId": ["0xfourth"]}]),
        ("polymarket", [{"conditionId": "0x44d"}]),
    ],
)
def test_an_option_in_the_raw_list_that_cannot_be_read_is_counted(venues, source, raw):
    """It costs its own market only, and no option that can be read takes its place."""
    rows = [venues.lists(_unasked(source, mid), *[RULES] * 3) for mid in (11, 12)]
    for fields in raw:
        venues.adds(rows[0], "Player AB", **IDLE[source] | fields)
    exported, excluded, calls = _asked(rows)
    assert (set(exported), excluded) == ({12}, {"partial_field": 1})
    assert calls["read"] == 2
    assert [row["venue"]["unread"] for row in rows] == [len(raw), 0]


def test_an_entry_of_another_kind_in_a_polymarket_list_is_counted(venues):
    row = venues.lists(_unasked("polymarket"), *[RULES] * 3)
    venues.events["900011"]["raw"] = {
        "markets": [*venues._gamma("900011")["markets"], "0xfourth"]
    }
    assert _asked([row])[1] == {"partial_field": 1}
    assert row["venue"]["unread"] == 1


def test_an_answer_between_failures_keeps_the_asking_going(venues, monkeypatch):
    monkeypatch.setattr(export, "_POLYMARKET_BATCH", 1)
    rows = _polymarket_rows(venues, 6)
    venues.down.update({"900011", "900012", "900014", "900015"})
    exported, _, calls = _asked(rows)
    assert set(exported) == {13, 16}
    assert calls == {"needed": 6, "read": 2, "failed_calls": 4}


def test_a_venue_that_keeps_failing_is_not_asked_again(venues, monkeypatch):
    monkeypatch.setattr(export, "_POLYMARKET_BATCH", 1)
    rows = _polymarket_rows(venues, 6)
    venues.down.update(row["external_id"] for row in rows)
    assert _asked(rows)[2] == {"needed": 6, "read": 0, "failed_calls": 3}
    assert len(venues.asked) == 3


# --- through staging, to the review import -----------------------------------------

CONTEST = "Pro Football: 2031 Champion"


@pytest.fixture(scope="module")
def clubs(tmp_path_factory):
    """Three invented clubs. Two are from one state, so a card adds their prices up."""
    entities = [
        {
            "seed_id": i,
            "name": name,
            "domain": "football",
            "kind": "team",
            "verified_facts": {
                "home_state": {
                    "value": state,
                    "source": "espn",
                    "source_id": str(i),
                    "source_url": "https://github.com/fixture/teams",
                    "property_id": "venue_address_state",
                    "verified_at": "2000-01-01",
                }
            },
        }
        for i, name, state in zip((1, 2, 3), NAMES, ("Utah", "Utah", "Ohio"))
    ]
    path = tmp_path_factory.mktemp("clubs") / "clubs.json"
    path.write_text(json.dumps({"schema_version": 1, "entities": entities}))
    return staging.load_catalog(path)


def _review(row, clubs):
    """Why a market is left out, or what its group card says once the inbox takes it."""
    snapshot, receipt = export.build_snapshot([row], as_of=AS_OF)
    if not snapshot["markets"]:
        (reason,) = receipt["excluded"]
        return reason
    markets = json.loads(json.dumps(snapshot))["markets"]
    staged = staging.stage(markets, clubs, include_rodeo=True)
    if staged["rejected_markets"]:
        (reason,) = staged["rejected_markets"]
        return reason
    batch = review_batch(
        staged["cards"],
        max_derived_per_run=30,
        synthetic=False,
        series_by_market={m["id"]: staging.series_key(m["name"]) for m in markets},
    )
    asyncio.run(validate_batch(batch))
    (card,) = (c for c in staged["cards"] if c["card_kind"] == "group_by_fact")
    by_name = staging.SHARED_WIN_LINES["first_alphabetically"] in card["sub"]
    return card["answer_rp"], by_name


def _reviews(row, clubs, *, ask=False, last_moves=False):
    """The answer :func:`_review` gives for every order the options can be stored in.

    With ``last_moves`` only the last one changes its place.
    """
    answers = []
    *rest, last = row["outcomes"]
    places = (rest[:i] + [last] + rest[i:] for i in range(len(rest) + 1))
    for order in places if last_moves else itertools.permutations(row["outcomes"]):
        ordered = {**row, "outcomes": list(order)}
        if ask:
            asyncio.run(export.ask_venues([ordered], clock=lambda: AS_OF))
        answers.append(_review(ordered, clubs))
    assert answers == answers[:1] * len(answers)
    return answers[0]


@BOTH
def test_a_whole_field_with_all_its_evidence_reaches_the_review_inbox(
    clubs, venues, source
):
    row = _unasked(source, name=CONTEST)
    venues.lists(row, *[RULES] * 3)
    assert _reviews(row, clubs, ask=True) == (65, False)
    venues.lists(row, *[BY_NAME] * 3)
    assert _reviews(row, clubs, ask=True) == (65, True)


def test_staging_reads_the_percents_of_a_field_with_an_empty_other(clubs):
    """The page scaled the one-cent contender with the rest, and prints it as 0."""
    rows = [*options(0.35, 0.25, 0.42, 0.01), other()]
    row = market(rows, source="polymarket", name=CONTEST)
    told = by_name(export.build_market(row, as_of=AS_OF))
    assert [told[name]["rendered_percent"] for name in NAMES[:4]] == [34, 25, 41, 0]
    assert told[NAMES[3]]["probability"] == 0.00970874
    assert _reviews(row, clubs) == (34 + 25, False)


@BOTH
def test_a_known_missing_contender_keeps_a_field_out(clubs, venues, source):
    shape = _shape(NAMES[:3], listed=4)
    assert shape["exhaustive"] is False and "partial_field:3of4" in shape["evidence"]
    row = _unasked(source, name=CONTEST, market_metadata={"shape": shape})
    venues.lists(row, *[RULES] * 3)
    assert _reviews(row, clubs, ask=True) == "partial_field"
    # Our own record says nothing, and the venue's list is one longer.
    row["market_metadata"] = None
    venues.lists(row, *[RULES] * 4)
    assert _reviews(row, clubs, ask=True) == "partial_field"


@BOTH
@pytest.mark.parametrize(
    ("name", "sent", "outcome"),
    [
        ("Player AB", IDLE, (65, False)),
        ("Other", IDLE, (65, False)),
        (NAMES[3], OUT, (65, False)),
        ("Other", OUT, (65, False)),
        ("Team GB", OUT, (65, False)),
        # Real entrants have names like these, and nobody has opened them yet.
        ("Team GB", IDLE, "partial_field"),
        ("Team USA", IDLE, "partial_field"),
        ("Driver 44", IDLE, "partial_field"),
        ("Coach V", IDLE, "partial_field"),
        # It may be a slot, and it is open today.
        ("Player AB", {}, "partial_field"),
        (NAMES[3], {}, "partial_field"),
        (NAMES[3], IDLE, "partial_field"),
        (NAMES[3], WON, "graded_option"),
        ("Player AB", WON, "graded_option"),
        # Paused or closed without a result, disputed, and half each.
        (
            NAMES[3],
            {
                "polymarket": {"acceptingOrders": False},
                "kalshi": {"status": "inactive"},
            },
            "partial_field",
        ),
        (
            NAMES[3],
            {"polymarket": _paid('["0", "1"]', None), "kalshi": {"status": "closed"}},
            "partial_field",
        ),
        (
            NAMES[3],
            {
                "polymarket": _paid('["0", "1"]', "disputed"),
                "kalshi": {"status": "disputed", "result": "no"},
            },
            "partial_field",
        ),
        (
            NAMES[3],
            {
                "polymarket": _paid('["0.5", "0.5"]'),
                "kalshi": {"status": "finalized", "result": "scalar"},
            },
            "partial_field",
        ),
    ],
)
def test_an_option_we_lack_keeps_a_field_out_unless_it_is_no_contender(
    clubs, venues, source, name, sent, outcome
):
    row = venues.lists(_unasked(source, name=CONTEST), *[RULES] * 3)
    venues.adds(row, name, **sent.get(source, {}))
    assert _reviews(row, clubs, ask=True) == outcome
    # The same when our own record counts the option too, and more than one is like it.
    row["market_metadata"] = {
        "shape": _shape(NAMES[:3], listed=5),
        **_listed(5, title=CONTEST),
    }
    assert _reviews(row, clubs, ask=True) == (
        "graded_option" if outcome == "graded_option" else "partial_field"
    )
    venues.adds(row, name, leg="0xfifth", **sent.get(source, {}))
    assert _reviews(row, clubs, ask=True) == outcome


@BOTH
def test_a_slot_and_a_contender_who_is_out_can_stand_in_one_list(clubs, venues, source):
    row = venues.lists(_unasked(source, name=CONTEST), *[RULES] * 3)
    venues.adds(row, "Player AB", **IDLE[source])
    venues.adds(row, NAMES[3], leg="0xfifth", **OUT[source])
    assert _reviews(row, clubs, ask=True) == (65, False)


@BOTH
def test_a_row_of_empty_slots_is_nobody_and_a_name_beside_it_is(clubs, venues, source):
    row = venues.lists(_unasked(source, name=CONTEST), *[RULES] * 3)
    venues.adds(row, "Team A", **IDLE[source])
    assert _reviews(row, clubs, ask=True) == "partial_field"
    venues.adds(row, "Team B", leg="0xfifth", **IDLE[source])
    assert _reviews(row, clubs, ask=True) == (65, False)
    venues.adds(row, "Team GB", leg="0xsixth", **IDLE[source])
    assert _reviews(row, clubs, ask=True) == "partial_field"


#: What each venue sends for an option in each state.
SENT = {
    "open": {"polymarket": {}, "kalshi": {}},
    "never_opened": IDLE,
    "lost": OUT,
    "won": WON,
    "unclear": {
        "polymarket": {"acceptingOrders": False},
        "kalshi": {"status": "inactive"},
    },
}


@BOTH
@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("ours", [None, NAMES[3], "Player AB", "Coach V", "Other"])
def test_every_mix_reaches_the_inbox_or_stops_for_its_own_reason(
    clubs, venues, source, ours, state
):
    """A fourth option by our name for it, the venue's name today and where it stands.

    Nobody has priced it. An "Other" keeps its first name here until somebody does, even
    when the venue has given its place to a contender.
    """
    row = _unasked(source, prices=(0.40, 0.32, 0.29), name=CONTEST)
    if ours:
        fourth = option(190, ours, None, None, None, external_id="0xfourth")
        row["outcomes"].append(fourth)
    told = {}
    for theirs in filter(None, (*THEIRS, "Driver 44")):
        venues.lists(row, *[RULES] * 3)
        asked_for = (None, 0.03) if state == "open" else (None, None)
        venues.adds(row, theirs, leg="0xfourth", book=asked_for, **SENT[state][source])
        told[theirs] = _reviews(row, clubs, ask=True, last_moves=True)
    whole = (71, False)
    if state == "lost":
        expected = dict.fromkeys(told, whole)
    elif state == "won":
        expected = dict.fromkeys(told, "graded_option")
    elif state == "never_opened":
        expected = dict.fromkeys(told, "option_not_open" if ours else "partial_field")
        # Both of us have to give it the name of a slot.
        for name in ("Player AB", "Other"):
            if ours in (None, name):
                expected[name] = whole
    elif state == "unclear" or not ours:
        expected = dict.fromkeys(told, "option_not_open" if ours else "partial_field")
    else:
        expected = dict.fromkeys(told, "unpriced_option")
        if ours in (NAMES[3], "Other"):
            # The page lists it, and staging turns these names away before it counts.
            for name in ("Player AB", "Team GB", "Driver 44"):
                expected[name] = "placeholder_option"
            expected["Other"] = whole if ours == "Other" else "catchall_option"
    assert told == expected


@BOTH
@pytest.mark.parametrize(
    ("name", "bid", "outcome"),
    [
        ("Other", None, (71, False)),
        ("Other", 0.01, "catchall_option"),
        # Nobody has priced the contender yet, so our own row still says "Other".
        (NAMES[3], None, "unpriced_option"),
        (NAMES[3], 0.01, "unpriced_option"),
    ],
)
def test_an_other_the_venue_has_given_to_a_contender_is_not_empty(
    clubs, venues, source, name, bid, outcome
):
    row = _unasked(source, prices=(0.40, 0.32, 0.29), name=CONTEST)
    row["outcomes"].append(other(external_id="0xfourth"))
    venues.lists(row, *[RULES] * 3)
    venues.adds(row, name, book=(bid, 0.03))
    assert _reviews(row, clubs, ask=True) == outcome
    # It stops the market as it would under that name in our own row.
    row["outcomes"][3]["name"] = name
    assert _reviews(row, clubs, ask=True) == outcome


@BOTH
@pytest.mark.parametrize("place", [0, 1, 2])
def test_a_price_goes_out_under_the_name_the_venue_gives_it(
    clubs, venues, source, place
):
    """A poll stores the new name with its next price, so the market waits for that."""
    row = _unasked(source, name=CONTEST)
    for name, outcome in (
        (NAMES[place].upper(), (65, False)),
        (NAMES[3], "option_name_differs"),
        (NAMES[place - 1], "option_name_differs"),
    ):
        venues.lists(row, *[RULES] * 3)
        legs = venues.events[row["external_id"]]["legs"]
        leg, _, text, raw = legs[place]
        legs[place] = (leg, name, text, raw)
        assert _reviews(row, clubs, ask=True) == outcome


@BOTH
@pytest.mark.parametrize("name", [NAMES[3], NAMES[0]])
def test_a_contender_we_hold_who_is_out_stands_in_no_card(clubs, venues, source, name):
    """Also when it has the name of a live one, and the page lists that one alone."""
    row = _unasked(source, prices=(0.40, 0.25, 0.35, 0.05), name=CONTEST)
    _with(
        row["outcomes"],
        3,
        name=name,
        current_probability=0.0,
        current_yes_bid=None,
        current_yes_ask=None,
        resolution_source="api_settlement",
    )
    venues.lists(row, *[RULES] * 3)
    fourth = {"leg": row["outcomes"][3]["external_id"]}
    for sent, outcome in (
        (OUT, (65, False)),
        ({}, "graded_option"),
        (WON, "graded_option"),
    ):
        venues.adds(row, name, **fourth, **sent.get(source, {}))
        assert _reviews(row, clubs, ask=True) == outcome
        venues.events[row["external_id"]]["legs"].pop()


@pytest.mark.parametrize(
    ("source", "raw"),
    [
        ("kalshi", {"title": None}),
        ("polymarket", {"conditionId": None}),
        ("polymarket", {"groupItemTitle": None, "question": None}),
        # Under an id the list already has.
        ("kalshi", {"ticker": "T-1101"}),
        ("polymarket", {"conditionId": "0x44d"}),
        # One that can be read is missing all the same.
        ("kalshi", {}),
        ("polymarket", {}),
    ],
)
def test_a_fourth_option_nobody_can_read_keeps_a_field_out(clubs, venues, source, raw):
    """Our own record says nothing about how many there are."""
    row = venues.lists(_unasked(source, name=CONTEST), *[RULES] * 3)
    assert row["market_metadata"] is None
    assert _reviews(row, clubs, ask=True) == (65, False)
    venues.adds(row, NAMES[3], book=(0.10, 0.12), **raw)
    assert _reviews(row, clubs, ask=True) == "partial_field"


#: The two names a contest can go by: its question, and the short one of its first side.
CONTESTS = (
    {"groupItemTitle": None, "question": f"{NAMES[0]} vs. {NAMES[3]}"},
    {"groupItemTitle": NAMES[0], "question": f"{NAMES[0]} vs. {NAMES[3]}"},
    {"groupItemTitle": NAMES[0], "question": f"Will {NAMES[0]} win?"},
)


@pytest.mark.parametrize("labels", [*IN_DOUBT, [NAMES[0], NAMES[3]]], ids=json.dumps)
def test_a_contest_keeps_a_field_out_when_we_lack_one_of_the_two(
    clubs, venues, labels, tmp_path, capsys
):
    """It does so when the venue names the other one, and as much when nobody can read
    who that is. The saved rows say the same.
    """
    row = _unasked("polymarket", name=CONTEST)
    for title in CONTESTS:
        _relabel(venues, row, labels, **title)
        assert _reviews(row, clubs, ask=True) == "partial_field"
    _asked([row])
    assert _replay(tmp_path, [row], "--as-of", AS_OF.isoformat()) == 1
    assert json.loads(capsys.readouterr().out)["excluded"] == {"partial_field": 1}


@pytest.mark.parametrize(
    "labels", [["Yes", "No"], ["YES", " no "], ["Yes", ""], ["Yes"]], ids=json.dumps
)
def test_an_option_of_its_own_still_reaches_the_inbox(clubs, venues, labels):
    row = _unasked("polymarket", name=CONTEST)
    _relabel(venues, row, labels)
    assert _reviews(row, clubs, ask=True) == (65, False)
    # A fourth one that is out is no contender, and the "No" that won there is nobody.
    for sent, outcome in ((OUT, (65, False)), (WON, "graded_option")):
        venues.lists(row, *[RULES] * 3)
        more = {"outcomes": json.dumps(labels), **sent["polymarket"]}
        venues.adds(row, NAMES[3], **more)
        assert _reviews(row, clubs, ask=True) == outcome


@pytest.mark.parametrize(
    ("no_side", "outcome"),
    [
        # Kalshi repeats the option's own name there.
        (NAMES[0], (65, False)),
        (f" {NAMES[0].upper()} ", (65, False)),
        ("No", (65, False)),
        # A contender with an option of its own in the same list.
        (NAMES[1], (65, False)),
        (NAMES[3], "partial_field"),
        # The same contender, when nobody can read the name.
        (None, "partial_field"),
        ("", "partial_field"),
        (" ", "partial_field"),
        ("\u00a0", "partial_field"),
        (f"Not {NAMES[0]}", "partial_field"),
        ("Yes", "partial_field"),
    ],
)
def test_a_contender_on_a_kalshi_no_side_alone_keeps_a_field_out(
    clubs, venues, no_side, outcome, tmp_path, capsys
):
    """One option there can be a contest between two, and we never hold its other side."""
    row = _unasked("kalshi", name=CONTEST)
    for place in range(3):
        venues.lists(row, *[RULES] * 3)
        legs = venues.events[row["external_id"]]["legs"]
        legs[place][3].update(no_sub_title=no_side)
        assert _reviews(row, clubs, ask=True) == outcome
    _asked([row])
    found = {"partial_field": 1} if outcome == "partial_field" else {}
    assert _replay(tmp_path, [row], "--as-of", AS_OF.isoformat()) == len(found)
    assert json.loads(capsys.readouterr().out)["excluded"] == found


@pytest.mark.parametrize("state", STATES)
def test_the_no_side_of_a_kalshi_option_we_lack_counts_in_every_state(
    clubs, venues, state
):
    """When that option is out, whoever stands on its other side has won."""
    row = venues.lists(_unasked("kalshi", name=CONTEST), *[RULES] * 3)
    fourth = SENT[state]["kalshi"]
    venues.adds(row, NAMES[3], no_sub_title=NAMES[3], **fourth)
    alone = {"lost": (65, False), "won": "graded_option"}.get(state, "partial_field")
    assert _reviews(row, clubs, ask=True) == alone
    against = "graded_option" if state == "won" else "partial_field"
    no_label = {"yes_sub_title": None, "no_sub_title": None}
    for more in (
        {"no_sub_title": NAMES[4]},
        {"no_sub_title": ""},
        no_label | {"title": NAMES[3]},
        no_label | {"title": " "},
    ):
        venues.events[row["external_id"]]["legs"].pop()
        venues.adds(row, NAMES[3], **fourth | more)
        assert _reviews(row, clubs, ask=True) == against


@BOTH
@pytest.mark.parametrize(
    ("third", "fourth", "reason"),
    [
        (0.30, other(0.07, 0.06, 0.08), "catchall_option"),
        # By now the page hides its price, and somebody still bids on it.
        (0.30, other(0.07, 0.06, 0.08, hours=192), "catchall_option"),
        (0.30, option(190, NAMES[3], 0.07, 0.06, 0.08, hours=192), "unpriced_option"),
        # The page prints these three as they are and says that they do not add up.
        (0.27, other(), "independent_prices"),
    ],
)
def test_an_option_the_three_contenders_do_not_cover_keeps_a_field_out(
    clubs, source, third, fourth, reason
):
    rows = [*options(0.40, 0.32, third), fourth]
    assert _reviews(market(rows, source=source, name=CONTEST), clubs) == reason


@BOTH
@pytest.mark.parametrize(
    "rules",
    [
        (RULES, RULES, 'A tie resolves to "Other".'),
        (RULES, RULES, " "),
        # The venue's answer has no third option at all.
        (RULES, RULES),
        ["If two teams finish in first place, each gets half the payout."] * 3,
        [BY_NAME.replace("listed name", "listed last name")] * 3,
    ],
)
def test_rules_that_are_not_read_for_every_option_keep_a_field_out(
    clubs, venues, source, rules
):
    row = venues.lists(_unasked(source, name=CONTEST), *rules)
    assert _reviews(row, clubs, ask=True) == "unread_tie_rule"


@BOTH
def test_a_new_price_does_not_lend_its_time_to_an_old_book(clubs, venues, source):
    """The row has a book from the day before, under a price a trade moved an hour ago."""
    row = _unasked(source, prices=(0.41, 0.32, 0.27), name=CONTEST)
    first = row["outcomes"][0]
    first.update(current_yes_bid=0.38, current_yes_ask=0.42)
    venues.lists(row, *[RULES] * 3)
    assert _reviews(row, clubs, ask=True) == (73, False)
    venues.books[first["external_id"]] = (0.35, 0.47)
    assert _reviews(row, clubs, ask=True) == "wide_quote"
    row["venue"] = answer(row["outcomes"], hours=25)
    assert _reviews(row, clubs) == "book_behind_price"
    for o in row["outcomes"]:
        o["last_updated"] = (AS_OF - timedelta(hours=25)).isoformat()
    assert _reviews(row, clubs) == "old_quote"


@pytest.mark.parametrize(
    ("source", "place", "stored", "later", "trades", "outcome"),
    [
        # The page takes the price down, and a closer book later on does not put it back.
        # Without it the page does not add the others up either.
        ("polymarket", 0, (0.25, 0.55), (0.39, 0.41), [0.30], "independent_prices"),
        ("polymarket", 0, (0.25, 0.55), (0.39, 0.41), [0.39], "independent_prices"),
        ("kalshi", 1, (0.05, 0.45), (0.24, 0.26), [0.30], "independent_prices"),
        ("kalshi", 1, (0.05, 0.45), (0.24, 0.26), [0.24], "independent_prices"),
        # A trade at the price keeps it on the page.
        ("polymarket", 0, (0.25, 0.55), (0.39, 0.41), [0.40], (65, False)),
        ("kalshi", 1, (0.05, 0.45), (0.24, 0.26), [0.25], (65, False)),
        # The venue's own book is as wide as it was.
        ("polymarket", 0, (0.25, 0.55), (0.25, 0.55), [0.40], "wide_quote"),
        ("kalshi", 1, (0.05, 0.45), (0.05, 0.45), [0.25], "wide_quote"),
        # Nobody has said what was traded, so nobody knows what the page shows.
        ("polymarket", 0, (0.25, 0.55), (0.39, 0.41), None, "no_trade_evidence"),
        ("kalshi", 1, (0.05, 0.45), (0.24, 0.26), None, "no_trade_evidence"),
    ],
)
def test_a_later_book_does_not_bring_back_a_price_the_page_hides(
    clubs, venues, source, place, stored, later, trades, outcome
):
    row = _unasked(source, name=CONTEST)
    club = row["outcomes"][place]
    club.update(
        current_yes_bid=stored[0], current_yes_ask=stored[1], newest_trades=trades
    )
    venues.lists(row, *[RULES] * 3)
    venues.books[club["external_id"]] = later
    assert _reviews(row, clubs, ask=True) == outcome


# --- the database ------------------------------------------------------------------


@pytest.fixture
def catalog(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'catalog.db'}")
    Base.metadata.create_all(
        engine,
        tables=[
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            FuturesOddsSnapshot.__table__,
        ],
    )
    yield engine
    engine.dispose()


def _store(engine, *rows):
    with Session(engine) as session:
        for row in rows:
            fields = {k: v for k, v in row.items() if k not in ("venue", "outcomes")}
            session.add(FuturesMarket(**fields))
            session.add_all(
                FuturesOutcome(market_id=row["id"], **_columns(o))
                for o in row["outcomes"]
            )
        session.commit()


def test_the_reader_returns_open_markets_with_the_evidence_as_stored(catalog):
    read = market(
        [*options(0.6, 0.4), option(103, NAMES[2], None, None, None)],
        # Everything the checks go by, and nothing else of what a row keeps there.
        market_metadata={
            "shape": {"expected_winners": 1},
            **_listed(3),
            "polymarket_event_slug": "harbor-cup-2031",
            "price_refresh_venue_settled_since": None,
            "threshold_label": None,
            "dated_trade_outcomes": {},
        },
    )
    short = {"shape": _shape(NAMES[:2], listed=4)}
    _store(
        catalog,
        {
            **read,
            "market_metadata": {**read["market_metadata"], "venue_text": "not needed"},
        },
        market(options(0.6, 0.4, start=201), mid=12, mutually_exclusive=False),
        market(options(0.6, 0.4, start=301), mid=13, status="resolved"),
        market(options(0.6, 0.4, start=401), mid=14, market_metadata=short),
    )
    with Session(catalog) as session:
        rows = export.read_rows(session)
    # The database has no column for what the venue itself says.
    assert rows == [
        {**read, "venue": None},
        # Ruled out by its own row, so its options are counted out without being read.
        market(None, mid=12, mutually_exclusive=False, venue=None),
        # Its venue lists more options than we hold, and can say what they are.
        market(options(0.6, 0.4, start=401), mid=14, market_metadata=short, venue=None),
    ]
    _, receipt = export.build_snapshot(rows, as_of=AS_OF)
    assert receipt["excluded"] == {"no_venue_answer": 2, "not_mutually_exclusive": 1}


def test_the_reader_brings_what_says_that_a_page_prints_more_than_its_row(catalog):
    _store(
        catalog,
        *(
            market(
                options(0.6, 0.4, start=100 * n + 1),
                **{"mid": n, "external_id": f"joined-{n}", **extra},
            )
            for n, extra in enumerate(JOINED, start=1)
        ),
    )
    with Session(catalog) as session:
        rows = export.read_rows(session)
    assert [row["outcomes"] for row in rows] == [None] * len(JOINED)
    _, receipt = export.build_snapshot(rows, as_of=AS_OF)
    assert receipt["excluded"] == {"joined_page": len(JOINED)}


def test_the_reader_brings_the_trades_the_page_reads_behind_a_wide_book(catalog):
    """From the newest capture of that venue alone, and where the page asks for them."""
    rows = options(0.40, 0.25, 0.35)
    _with(rows, 0, current_yes_bid=0.25, current_yes_ask=0.55)
    _with(rows, 1, current_yes_bid=0.10, current_yes_ask=0.40)
    _store(catalog, market(rows, source="polymarket"))
    with Session(catalog) as session:
        session.add_all(
            FuturesOddsSnapshot(
                id=n,
                outcome_id=outcome,
                bookmaker=venue,
                probability=0.5,
                last_price=price,
                captured_at=AS_OF - timedelta(hours=hours),
            )
            for n, (outcome, venue, price, hours) in enumerate(
                (
                    (101, "polymarket", 0.40, 3),
                    (101, "polymarket", 0.41, 1),
                    (101, "polymarket", 0.30, 1),
                    (101, "polymarket", None, 1),
                    (101, "kalshi", 0.99, 0),
                    (103, "polymarket", 0.35, 0),
                ),
                start=1,
            )
        )
        session.commit()
        (row,) = export.read_rows(session)
    # No capture of the second is an answer too. Nobody asks about the third.
    assert [o["newest_trades"] for o in row["outcomes"]] == [
        [None, 0.30, 0.41],
        [],
        None,
    ]


def test_the_reader_brings_the_trades_behind_a_price_that_is_only_an_ask(catalog):
    rows = options(0.55, 0.30, 0.15)
    times = {"volume_24h": 0.0, "volume_24h_at": AS_OF.isoformat()}
    _with(rows, 0, current_yes_bid=0.01, current_yes_ask=0.55, **times)
    _store(catalog, market(rows, market_metadata=WHOLE))
    with Session(catalog) as session:
        session.add(
            FuturesOddsSnapshot(
                id=1,
                outcome_id=101,
                bookmaker="kalshi",
                probability=0.5,
                last_price=0.20,
                captured_at=AS_OF,
            )
        )
        session.commit()
        (row,) = export.read_rows(session)
    assert [o["newest_trades"] for o in row["outcomes"]] == [[0.20], None, None]


def test_an_option_no_page_could_print_costs_only_its_own_market(catalog):
    _store(
        catalog,
        market(_with(options(0.6, 0.4), 1, current_probability=1.4)),
        market(options(0.6, 0.4, start=201), mid=12),
    )
    with Session(catalog) as session:
        rows = export.read_rows(session)
    _, receipt = export.build_snapshot(rows, as_of=AS_OF)
    assert receipt["excluded"] == {"no_venue_answer": 1, "unusable_row": 1}


def test_a_page_read_that_waits_for_more_than_the_database_is_refused(
    catalog, monkeypatch
):
    async def patient(*_):
        await asyncio.sleep(0)

    monkeypatch.setattr(export, "_newest_venue_trade_rows", patient)
    rows = options(0.40, 0.25, 0.35)
    _with(rows, 0, current_yes_bid=0.25, current_yes_ask=0.55)
    _store(catalog, market(rows, source="polymarket"))
    with Session(catalog) as session:
        with pytest.raises(export.ExportRefused, match="waits for more"):
            export.read_rows(session)
        assert not session.in_transaction()


def test_the_reader_reaches_the_last_page(catalog, monkeypatch):
    monkeypatch.setattr(export, "_MARKETS_PER_READ", 2)
    _store(
        catalog, *(market(options(0.6, 0.4, start=100 * i), mid=i) for i in range(1, 6))
    )
    with Session(catalog) as session:
        rows = export.read_rows(session)
    assert [row["id"] for row in rows] == [1, 2, 3, 4, 5]
    assert all(len(row["outcomes"]) == 2 for row in rows)


def test_the_database_refuses_a_write_during_the_export(catalog):
    _store(catalog, market(options(0.6, 0.4)))
    late = insert(FuturesOutcome).values(
        id=999, market_id=11, external_id="late", name="Late", last_updated=AS_OF
    )
    with Session(catalog) as session:
        with pytest.raises(OperationalError), export.read_only(session):
            session.execute(late)
        # The caller gets its session back as it was: empty-handed and able to write.
        assert not session.in_transaction()
        session.execute(late)
        assert session.scalar(select(func.count()).select_from(FuturesOutcome)) == 3


def test_an_export_leaves_the_database_byte_for_byte(catalog, tmp_path):
    _store(catalog, market(options(0.6, 0.4)))
    before = (tmp_path / "catalog.db").read_bytes()
    with Session(catalog) as session:
        assert export.read_rows(session)
    assert (tmp_path / "catalog.db").read_bytes() == before


def test_a_session_that_holds_work_is_refused(catalog):
    with Session(catalog) as session:
        session.add(
            FuturesMarket(id=5, source="kalshi", external_id="5", name="Unsaved")
        )
        with pytest.raises(export.ExportRefused):
            export.read_rows(session)
        assert len(session.new) == 1
    with Session(catalog) as session:
        session.execute(select(FuturesMarket.id))
        with pytest.raises(export.ExportRefused):
            export.read_rows(session)


class _Server:
    """A session that records what it is asked, for a server these tests do not have."""

    def __init__(self, answer=None, kind="postgresql"):
        self.answer, self.kind = answer, kind
        self.asked, self.rolled_back = [], False

    def in_transaction(self):
        return False

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name=self.kind))

    def execute(self, statement):
        self.asked.append(str(statement))

    def scalar(self, statement):
        self.asked.append(str(statement))
        return self.answer

    def rollback(self):
        self.rolled_back = True


def test_a_server_that_does_not_confirm_read_only_is_not_read():
    session = _Server("off")
    with pytest.raises(export.ExportRefused):
        export.read_rows(session)
    assert "READ ONLY" in session.asked[0]
    assert not any("futures_markets" in statement for statement in session.asked)
    assert session.rolled_back


def test_a_server_gets_a_time_limit_before_the_first_read():
    session = _Server("on")
    with pytest.raises(export.ExportRefused, match="busy"):
        export.read_rows(session, stop=lambda: True)
    assert session.asked == [
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
        "SHOW transaction_read_only",
        "SET LOCAL statement_timeout = '15s'",
    ]
    assert session.rolled_back


def test_a_database_nobody_here_can_make_read_only_is_asked_nothing():
    session = _Server(kind="mysql")
    with pytest.raises(export.ExportRefused):
        export.read_rows(session)
    assert session.asked == []


def test_a_time_from_the_database_keeps_its_zone_and_is_utc_without_one():
    noon = datetime(2020, 1, 1, 12)
    west = noon.replace(tzinfo=timezone(timedelta(hours=-4)))
    assert export._plain({"closes": noon, "last_updated": west}) == {
        "closes": "2020-01-01T12:00:00+00:00",
        "last_updated": "2020-01-01T12:00:00-04:00",
    }


def test_an_async_session_reads_the_same_rows(catalog):
    _store(catalog, market(options(0.6, 0.4)))
    with Session(catalog) as session:

        async def run_sync(read, **kwargs):
            return read(session, **kwargs)

        held = SimpleNamespace(run_sync=run_sync)
        rows = asyncio.run(export.read_rows_async(held))
        with pytest.raises(export.ExportRefused):
            asyncio.run(export.read_rows_async(held, stop=lambda: True))
    assert [row["id"] for row in rows] == [11]


def test_a_database_export_replays_offline_to_the_same_snapshot(
    catalog, venues, tmp_path, monkeypatch, capsys
):
    _store(
        catalog,
        venues.lists(_unasked("polymarket"), *[BY_NAME] * 3),
        market(options(0.6, 0.4, start=201), mid=12, mutually_exclusive=False),
    )
    monkeypatch.setenv("DATABASE_URL", str(catalog.url))
    monkeypatch.setattr(export, "in_busy_window", lambda: False)
    first, rows, again = (
        str(tmp_path / n) for n in ("first.json", "rows.json", "again.json")
    )
    command = ["--database", "--ask-venues", "--output", first, "--rows-output", rows]
    assert export.main(command) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert (receipt["markets_read"], receipt["exported"], receipt["clock"]) == (
        2,
        1,
        "now",
    )
    assert receipt.pop("venues") == {"needed": 1, "read": 1, "failed_calls": 0}
    assert stat.S_IMODE((tmp_path / "rows.json").stat().st_mode) == 0o600
    command = ["--from-json", rows, "--output", again, "--as-of", receipt["as_of"]]
    assert export.main(command) == 0
    assert json.loads(capsys.readouterr().out) == {**receipt, "clock": "fixed"}
    assert (tmp_path / "again.json").read_text() == (
        tmp_path / "first.json"
    ).read_text()
    assert len(venues.asked) == 2


def test_the_database_is_left_alone_in_busy_hours(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/never-opened")
    monkeypatch.setattr(export, "in_busy_window", lambda: True)
    monkeypatch.setattr(export, "create_engine", lambda *a, **k: pytest.fail("opened"))
    assert export.main(["--database", "--output", str(tmp_path / "snapshot.json")]) == 1
    assert "busy" in capsys.readouterr().err


def test_an_export_stops_when_busy_hours_begin(catalog, tmp_path, monkeypatch, capsys):
    _store(catalog, market(options(0.6, 0.4)))
    monkeypatch.setenv("DATABASE_URL", str(catalog.url))
    monkeypatch.setattr(export, "in_busy_window", iter([False, True]).__next__)
    assert export.main(["--database", "--output", str(tmp_path / "snapshot.json")]) == 1
    assert "busy" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("address", "asked"),
    [
        ("postgres://db.example.com/x", {"connect_timeout": 10, "sslmode": "require"}),
        ("postgresql://localhost/x", {"connect_timeout": 10}),
        ("postgresql://127.0.0.1/x", {"connect_timeout": 10}),
        ("postgresql://[::1]/x", {"connect_timeout": 10}),
        ("postgresql:///x", {"connect_timeout": 10}),
        ("sqlite:///x", {}),
    ],
)
def test_a_server_elsewhere_is_reached_over_an_encrypted_connection(
    monkeypatch, address, asked
):
    def opened(url, **how):
        raise LookupError(how["connect_args"])

    monkeypatch.setenv("DATABASE_URL", address)
    monkeypatch.setattr(export, "in_busy_window", lambda: False)
    monkeypatch.setattr(export, "create_engine", opened)
    with pytest.raises(LookupError) as how:
        export._read_database()
    assert how.value.args == (asked,)


@pytest.mark.parametrize(
    "address", ["", "postgresql://owner:hunter2@127.0.0.1:1/private"]
)
def test_a_failed_connection_says_nothing_about_the_address(
    address, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("DATABASE_URL", address)
    monkeypatch.setattr(export, "in_busy_window", lambda: False)
    assert export.main(["--database", "--output", str(tmp_path / "snapshot.json")]) == 1
    shown = capsys.readouterr()
    assert shown.out == "" and shown.err
    assert not any(
        word in shown.err for word in ("hunter2", "owner", "127.0.0.1", "private")
    )
