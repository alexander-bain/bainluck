"""The private snapshot export carries the site's own numbers and the book behind them (#16813).

Every contest, contender and price is invented. Each market is written the way the database
stores it, and the numbers expected are the ones its page prints.
"""

from __future__ import annotations

import asyncio
import functools
import json
import math
import stat
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine, func, insert, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.models import Base, FuturesMarket, FuturesOutcome
from scripts import export_derived_cu_snapshot as export

AS_OF = datetime(2026, 8, 1, 12, tzinfo=UTC)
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


def market(outcomes, *, source="kalshi", mid=11, **extra):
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
        "market_metadata": None,
        "mutually_exclusive": True,
        "status": "open",
        "rules": RULES,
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
    result = built(
        [*options(0.60, 0.37), option(107, name, None, None, None)], source="polymarket"
    )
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


# --- books staging has to see as they are ------------------------------------------


@pytest.mark.parametrize(
    ("bid", "ask"),
    [
        (0.25, 0.35),  # exactly ten cents, a hair under it as floats
        (0.20, 0.44),  # wider still
        (0.31, None),  # nobody is selling
        (None, 0.32),  # nobody is buying
        (0.33, 0.31),  # crossed
    ],
)
def test_a_poor_book_is_exported_as_it_was_recorded(bid, ask):
    rows = [*options(0.60, 0.10), option(103, NAMES[2], 0.30, bid, ask)]
    row = by_name(built(rows, source="polymarket"))[NAMES[2]]
    assert (row["bid"], row["ask"]) == (bid, ask)


@pytest.mark.parametrize("hours", [0.0, 23.5, 24.0, 24.01, 720.0])
def test_a_quote_carries_its_real_age(hours):
    rows = options(0.60, 0.40)
    rows[1]["last_updated"] = (AS_OF - timedelta(hours=hours)).isoformat()
    assert by_name(built(rows))[NAMES[1]]["quote_age_hours"] == pytest.approx(
        hours, abs=1e-6
    )


def test_a_quote_stamped_seconds_ahead_of_the_clock_is_new():
    rows = options(0.60, 0.40)
    rows[1]["last_updated"] = (AS_OF + timedelta(seconds=90)).isoformat()
    assert by_name(built(rows))[NAMES[1]]["quote_age_hours"] == 0


# --- markets held back -------------------------------------------------------------


def _with(rows, index, **changes):
    rows[index].update(changes)
    return rows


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
        (
            "not_mutually_exclusive",
            [
                option(101, "70+ wins", 0.6, 0.59, 0.61),
                option(102, "80+ wins", 0.4, 0.39, 0.41),
            ],
            {"name": "Harbor Cup wins"},
        ),
        # One question of an event, stored beside the event itself.
        ("sub_market", options(0.6, 0.4), {"group_type": "polymarket_sub_market"}),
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
        (
            "no_book",
            _with(options(0.6, 0.4), 1, current_yes_bid=None, current_yes_ask=None),
            {"source": "odds_api"},
        ),
        ("no_quote_time", _with(options(0.6, 0.4), 1, last_updated=None), {}),
        (
            "future_quote_time",
            _with(options(0.6, 0.4), 1, last_updated="2026-08-01T13:00:00+00:00"),
            {},
        ),
        (
            "unusable_row",
            _with(options(0.6, 0.4), 1, current_probability=float("nan")),
            {},
        ),
        ("unusable_row", _with(options(0.6, 0.4), 1, current_probability=1.4), {}),
        ("unusable_row", _with(options(0.6, 0.4), 1, current_probability=True), {}),
        (
            "unusable_row",
            _with(options(0.6, 0.4), 1, last_updated="2026-08-01T10:00:00"),
            {},
        ),
        ("unusable_row", _with(options(0.6, 0.4), 1, id=101), {}),
        ("unusable_row", None, {}),
        ("unusable_row", options(0.6, 0.4), {"market_metadata": {"shape": "field"}}),
        ("no_rules_text", options(0.6, 0.4), {"rules": None}),
        ("no_rules_text", options(0.6, 0.4), {"rules": " \n"}),
        # The rules are asked for last, so this reason means nothing else is missing.
        (
            "no_book",
            _with(options(0.6, 0.4), 1, current_yes_bid=None, current_yes_ask=None),
            {"source": "odds_api", "rules": None},
        ),
    ],
)
def test_a_market_that_cannot_be_exported_says_why(reason, rows, extra):
    assert refused(rows, **extra) == reason


@pytest.mark.parametrize("prices", [(0.645, 0.355), (0.60, 0.30, 0.12, 0.01)])
def test_a_field_whose_percents_cannot_be_worked_out_again_is_held_back(prices):
    """Staging works each percent out from the served numbers and refuses one that differs.

    Beside an unpriced "Other" the site rounds 64.5 and 35.5 one row at a time, to 65 and 36.
    A total of one tells staging they were allotted, to 65 and 35. A one-cent leg the site
    divided along with the rest reads as a contender at 1% and not as the 0 the page prints.
    """
    assert (
        refused([*options(*prices), other()], source="polymarket")
        == "percents_not_told"
    )
    assert printed(built(options(*prices), source="polymarket"))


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
        ("entertainment", "entertainment", ["awards", "Politics"], "politics"),
        ("geopolitics", "other", [], "geopolitics"),
        (None, "other", [], "other"),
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
        'If no winner is declared by the end of 2031, this market will resolve to "Other".',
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
            "In case of a tie for the winner, this market will resolve in favor of the "
            "nominated actor whose listed last name comes first in alphabetical order."
        ),
        (
            f"{BY_LEAGUE} If multiple winners are announced then this market will resolve "
            "to the player whose listed last name comes first alphabetically."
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
        # One word away from a form that is read.
        BY_NAME.replace("comes first", "comes last"),
        BY_NAME.replace("will resolve", "will not resolve"),
        BY_NAME.replace(
            "alphabetically.", "alphabetically, unless the league shares the cup."
        ),
        BY_LEAGUE.replace("rules.", "rules, or to the older club."),
        # A form that is read, for a part of the market only.
        f"For the men's final only: {BY_NAME}",
        f"For the men's final only: {BY_LEAGUE}",
        # A form that is read, beside one that is not.
        f"{BY_NAME} If the cup is shared, this market will resolve to a fair price.",
    ],
)
def test_any_other_rule_is_named_for_staging_to_refuse(text):
    assert (
        built(options(0.6, 0.4), rules=f"{RULES} {text}")["shared_win"]
        == "another_rule"
    )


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
            [*options(0.60, 0.37), option(107, "Person C", None, None, None)],
            mid=3,
            source="polymarket",
        ),
    ]
    _, receipt = export.build_snapshot(rows, as_of=AS_OF)
    assert receipt == {
        "as_of": "2026-08-01T12:00:00+00:00",
        "markets_read": 3,
        "exported": 3,
        "excluded": {},
        "exported_with": {
            "one_winner_proved": 1,
            "unpriced_catchall": 0,
            "unpriced_options": 2,
            "reserved_slots": 1,
            "shared_win_rule": 1,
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
    inside = export.REPO / "backend" / "snapshot-never-written.json"
    assert export.main(["--from-json", str(rows), "--output", str(inside)]) == 1
    assert not inside.exists()
    (tmp_path / "clone" / ".git").mkdir(parents=True)
    (tmp_path / "clone" / "notes").mkdir()
    assert _replay(tmp_path, rows, out="clone/notes/snapshot.json") == 1
    assert not (tmp_path / "clone/notes/snapshot.json").exists()
    assert "checkout" in capsys.readouterr().err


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
    assert kept.read_text() == "kept"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["kept.json", "rows.json"]


@pytest.mark.parametrize(
    "text",
    [
        "[]",
        "not json",
        '{"schema": "derived-cu-rows/1"}',
        '{"schema": "derived-cu-rows/0", "markets": []}',
        '{"schema": "derived-cu-rows/1", "markets": {}}',
        '{"schema": "derived-cu-rows/1", "markets": [], "notes": "Harbor"}',
        '{"schema": "derived-cu-rows/1", "markets": [{"id": 1, "id": 2}]}',
        '{"schema": "derived-cu-rows/1", "markets": [{"id": NaN}]}',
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
        ["--from-json", "rows.json", "--database"],
        [],
    ],
)
def test_an_unclear_command_is_a_usage_error(tmp_path, command):
    with pytest.raises(SystemExit) as stopped:
        export.main([*command, "--output", str(tmp_path / "snapshot.json")])
    assert stopped.value.code == 2


# --- the rules, from the venues ----------------------------------------------------


@pytest.fixture
def venues(monkeypatch):
    """Both venues behind their own clients. ``legs`` holds each option's rules by event."""
    asked: list[httpx.URL] = []
    about: dict[str, str] = {}
    legs: dict[str, list[str | None]] = {}
    down: set[str] = set()

    def answer(request):
        asked.append(request.url)
        ids = request.url.params.get_list("id") or [request.url.path.rsplit("/", 1)[-1]]
        if down & set(ids):
            return httpx.Response(503)
        if request.url.host == "gamma-api.polymarket.com":
            events = [
                {
                    "id": i,
                    "description": about.get(i, RULES),
                    "markets": [{"description": t} for t in legs[i]],
                }
                for i in ids
                if i in legs
            ]
            return httpx.Response(200, json=events)
        (ticker,) = ids
        if ticker not in legs:
            return httpx.Response(404)
        markets = [
            {"event_ticker": ticker, "rules_primary": RULES, "rules_secondary": t}
            for t in legs[ticker]
        ]
        return httpx.Response(
            200, json={"event": {"event_ticker": ticker, "markets": markets}}
        )

    client = functools.partial(httpx.AsyncClient, transport=httpx.MockTransport(answer))
    monkeypatch.setattr(httpx, "AsyncClient", client)
    return SimpleNamespace(asked=asked, about=about, legs=legs, down=down)


def _polymarket(mid, **extra):
    return market(options(0.6, 0.4), source="polymarket", mid=mid, rules=None, **extra)


def _with_rules(tmp_path, capsys, rows):
    """Exported ids with how a shared win counts in each, and the receipt."""
    code = _replay(tmp_path, rows, "--venue-rules", "--as-of", AS_OF.isoformat())
    receipt = json.loads(capsys.readouterr().out)
    assert code == (0 if receipt["exported"] else 1)
    if code:
        return {}, receipt
    markets = json.loads((tmp_path / "snapshot.json").read_text())["markets"]
    return {m["id"]: m["shared_win"] for m in markets}, receipt


def test_a_venue_is_asked_only_when_told_to(tmp_path, venues, capsys):
    venues.legs["900011"] = [BY_NAME]
    assert _replay(tmp_path, [_polymarket(11)]) == 1
    assert json.loads(capsys.readouterr().out)["excluded"] == {"no_rules_text": 1}
    assert venues.asked == []


def test_a_venue_is_asked_only_about_markets_that_lack_nothing_else(
    tmp_path, venues, capsys
):
    venues.legs.update({"900011": [RULES, BY_NAME], "900014": [BY_LEAGUE]})
    rows = [
        _polymarket(11),
        {**_polymarket(12), "rules": RULES},
        _polymarket(13, mutually_exclusive=False),
        _polymarket(14),
    ]
    exported, receipt = _with_rules(tmp_path, capsys, rows)
    assert exported == {11: "first_alphabetically", 12: None, 14: None}
    assert receipt["venue_rules"] == {"needed": 2, "read": 2, "failed_calls": 0}
    (asked,) = venues.asked
    assert asked.path == "/events"
    assert asked.params.get_list("id") == ["900011", "900014"]


@pytest.mark.parametrize(
    ("legs", "exported", "excluded"),
    [
        # One option's own text is enough to change how the whole market settles.
        ([BY_NAME, f'{BY_NAME} A tie resolves to "Other".'], {11: "another_rule"}, {}),
        ([BY_NAME, None], {}, {"no_rules_text": 1}),
        ([BY_NAME, " "], {}, {"no_rules_text": 1}),
        ([], {}, {"no_rules_text": 1}),
    ],
)
def test_the_rules_of_every_option_are_read(
    tmp_path, venues, capsys, legs, exported, excluded
):
    venues.legs["900011"] = legs
    got, receipt = _with_rules(tmp_path, capsys, [_polymarket(11)])
    assert (got, receipt["excluded"]) == (exported, excluded)


def test_a_rule_only_the_event_states_is_read(tmp_path, venues, capsys):
    venues.about["900011"], venues.legs["900011"] = BY_NAME, [RULES, RULES]
    exported, _ = _with_rules(tmp_path, capsys, [_polymarket(11)])
    assert exported == {11: "first_alphabetically"}


def test_kalshi_is_asked_one_event_at_a_time_and_both_its_rules_are_read(
    tmp_path, venues, capsys
):
    venues.legs.update({"HARBOR-31": [BY_NAME, BY_NAME], "TARN-31": ["", ""]})
    rows = [
        market(options(0.6, 0.4), mid=mid, external_id=ticker, rules=None)
        for mid, ticker in ((1, "HARBOR-31"), (2, "TARN-31"), (3, "GONE-31"))
    ]
    exported, receipt = _with_rules(tmp_path, capsys, rows)
    assert exported == {1: "first_alphabetically", 2: None}
    assert receipt["excluded"] == {"no_rules_text": 1}
    assert receipt["venue_rules"] == {"needed": 3, "read": 2, "failed_calls": 0}
    assert sorted(url.path.rsplit("/", 1)[-1] for url in venues.asked) == [
        "GONE-31",
        "HARBOR-31",
        "TARN-31",
    ]


def test_a_failed_call_costs_only_the_markets_it_asked_about(
    tmp_path, venues, capsys, monkeypatch
):
    monkeypatch.setattr(export, "_POLYMARKET_BATCH", 2)
    venues.legs.update({f"90001{n}": [BY_NAME] for n in range(1, 6)})
    venues.down.add("900012")
    exported, receipt = _with_rules(
        tmp_path, capsys, [_polymarket(10 + n) for n in range(1, 6)]
    )
    assert set(exported) == {13, 14, 15}
    assert receipt["excluded"] == {"no_rules_text": 2}
    assert receipt["venue_rules"] == {"needed": 5, "read": 3, "failed_calls": 1}


def test_an_answer_between_failures_keeps_the_asking_going(
    tmp_path, venues, capsys, monkeypatch
):
    monkeypatch.setattr(export, "_POLYMARKET_BATCH", 1)
    venues.legs.update({"900013": [BY_NAME], "900016": [BY_NAME]})
    venues.down.update({"900011", "900012", "900014", "900015"})
    exported, receipt = _with_rules(
        tmp_path, capsys, [_polymarket(10 + n) for n in range(1, 7)]
    )
    assert set(exported) == {13, 16}
    assert receipt["venue_rules"] == {"needed": 6, "read": 2, "failed_calls": 4}


def test_a_venue_that_keeps_failing_is_not_asked_again(
    tmp_path, venues, capsys, monkeypatch
):
    monkeypatch.setattr(export, "_POLYMARKET_BATCH", 1)
    venues.down.update(f"90001{n}" for n in range(1, 7))
    _, receipt = _with_rules(
        tmp_path, capsys, [_polymarket(10 + n) for n in range(1, 7)]
    )
    assert receipt["venue_rules"] == {"needed": 6, "read": 0, "failed_calls": 3}
    assert len(venues.asked) == 3


# --- the database ------------------------------------------------------------------


@pytest.fixture
def catalog(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'catalog.db'}")
    Base.metadata.create_all(
        engine, tables=[FuturesMarket.__table__, FuturesOutcome.__table__]
    )
    yield engine
    engine.dispose()


def _store(engine, *rows):
    with Session(engine) as session:
        for row in rows:
            fields = {k: v for k, v in row.items() if k not in ("outcomes", "rules")}
            session.add(FuturesMarket(**fields))
            for o in row["outcomes"]:
                stamp = datetime.fromisoformat(o["last_updated"])
                session.add(
                    FuturesOutcome(market_id=row["id"], **{**o, "last_updated": stamp})
                )
        session.commit()


def test_the_reader_returns_open_markets_with_the_evidence_as_stored(catalog):
    read = market(
        [*options(0.6, 0.4), option(103, NAMES[2], None, None, None)],
        market_metadata={"shape": {"expected_winners": 1}, "threshold_label": None},
    )
    _store(
        catalog,
        {
            **read,
            "market_metadata": {**read["market_metadata"], "venue_text": "not needed"},
        },
        market(options(0.6, 0.4, start=201), mid=12, mutually_exclusive=False),
        market(options(0.6, 0.4, start=301), mid=13, status="resolved"),
    )
    with Session(catalog) as session:
        rows = export.read_rows(session)
    # The database has no column for a venue's rules.
    assert rows == [
        {**read, "rules": None},
        # Ruled out by its own row, so its options are counted out without being read.
        market(None, mid=12, mutually_exclusive=False, rules=None),
    ]
    _, receipt = export.build_snapshot(rows, as_of=AS_OF)
    assert receipt["excluded"] == {"no_rules_text": 1, "not_mutually_exclusive": 1}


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


class _Postgres:
    """A session that records what it is asked, for a server these tests do not have."""

    def __init__(self, answer):
        self.answer, self.asked, self.rolled_back = answer, [], False

    def in_transaction(self):
        return False

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def execute(self, statement):
        self.asked.append(str(statement))

    def scalar(self, statement):
        self.asked.append(str(statement))
        return self.answer

    def rollback(self):
        self.rolled_back = True


def test_a_server_that_does_not_confirm_read_only_is_not_read():
    session = _Postgres("off")
    with pytest.raises(export.ExportRefused):
        export.read_rows(session)
    assert "READ ONLY" in session.asked[0]
    assert not any("futures_markets" in statement for statement in session.asked)
    assert session.rolled_back


def test_an_async_session_reads_the_same_rows(catalog):
    _store(catalog, market(options(0.6, 0.4)))
    with Session(catalog) as session:

        async def run_sync(read, **kwargs):
            return read(session, **kwargs)

        rows = asyncio.run(export.read_rows_async(SimpleNamespace(run_sync=run_sync)))
    assert [row["id"] for row in rows] == [11]


def test_a_database_export_replays_offline_to_the_same_snapshot(
    catalog, venues, tmp_path, monkeypatch, capsys
):
    venues.legs["900011"] = [BY_NAME]
    _store(
        catalog,
        market([*options(0.60, 0.30, 0.07), other()], source="polymarket"),
        market(options(0.6, 0.4, start=201), mid=12, mutually_exclusive=False),
    )
    monkeypatch.setenv("DATABASE_URL", str(catalog.url))
    monkeypatch.setattr(export, "in_busy_window", lambda: False)
    first, rows, again = (
        str(tmp_path / n) for n in ("first.json", "rows.json", "again.json")
    )
    command = ["--database", "--venue-rules", "--output", first, "--rows-output", rows]
    assert export.main(command) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert (receipt["markets_read"], receipt["exported"], receipt["clock"]) == (
        2,
        1,
        "now",
    )
    assert receipt.pop("venue_rules") == {"needed": 1, "read": 1, "failed_calls": 0}
    assert stat.S_IMODE((tmp_path / "rows.json").stat().st_mode) == 0o600
    command = ["--from-json", rows, "--output", again, "--as-of", receipt["as_of"]]
    assert export.main(command) == 0
    assert json.loads(capsys.readouterr().out) == {**receipt, "clock": "fixed"}
    assert (tmp_path / "again.json").read_text() == (
        tmp_path / "first.json"
    ).read_text()
    assert len(venues.asked) == 1


def test_the_database_is_left_alone_in_busy_hours(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/never-opened")
    monkeypatch.setattr(export, "in_busy_window", lambda: True)
    monkeypatch.setattr(export, "create_engine", lambda *a, **k: pytest.fail("opened"))
    assert export.main(["--database", "--output", str(tmp_path / "snapshot.json")]) == 1
    assert "busy" in capsys.readouterr().err


def test_an_export_stops_when_busy_hours_begin(catalog):
    _store(catalog, market(options(0.6, 0.4)))
    with Session(catalog) as session, pytest.raises(export.ExportRefused):
        export.read_rows(session, stop=lambda: True)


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
