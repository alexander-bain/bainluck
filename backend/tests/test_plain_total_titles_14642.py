"""#14642: a served market title never says "O/U"; it says what would happen.

"Dana Harlow: Rebounds O/U 11.5" is the venue's name for a line. The search page,
the dropdown and the market's own page print "Dana Harlow: at least 12 rebounds"
(Call 137), while the stored name, which matching and grading read, stays as it is.
Every person, team and market here is made up.
"""

from __future__ import annotations

import re
from itertools import product
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql

from app.models.models import FuturesMarket, FuturesOutcome
from app.routes import events as ev
from app.routes import futures as futures_routes
from app.utils.plain_total_title import (
    plain_total_title,
    stored_words_for_plain_total,
    total_title_sport,
)

BANNED = re.compile(r"\bo\s?/\s?u\b|over\s*[/-]\s*under", re.IGNORECASE)

# (stored name, sport, the title a reader sees)
AGREED = [
    # A player's line: the venue names what is counted.
    (
        "Dana Harlow: Rebounds O/U 11.5",
        "basketball",
        "Dana Harlow: at least 12 rebounds",
    ),
    ("Dana Harlow: Assists O/U 11.5", "basketball", "Dana Harlow: at least 12 assists"),
    ("Dana Harlow: Points O/U 9.5", "basketball", "Dana Harlow: at least 10 points"),
    (
        "Dana Harlow: 3-Pointers Made O/U 2.5",
        "basketball",
        "Dana Harlow: at least 3 three-pointers",
    ),
    # A game's own score: the sport says what is counted.
    ("Elms FC vs. Oaks FC: O/U 1.5", "soccer", "Elms FC vs. Oaks FC: at least 2 goals"),
    ("Elms vs. Oaks: O/U 177.5", "basketball", "Elms vs. Oaks: at least 178 points"),
    ("Elms vs. Oaks: O/U 6.5", "hockey", "Elms vs. Oaks: at least 7 goals"),
    # Part of the game, or one side of it.
    (
        "Elms FC vs. Oaks FC: 1st Half O/U 1.5",
        "soccer",
        "Elms FC vs. Oaks FC: 1st half, at least 2 goals",
    ),
    (
        "Elms FC vs. Oaks FC: Elms FC O/U 2.5",
        "soccer",
        "Elms FC vs. Oaks FC: Elms FC, at least 3 goals",
    ),
    (
        "Reed Vale vs. Kit Moss: Total Sets O/U 2.5",
        "tennis",
        "Reed Vale vs. Kit Moss: at least 3 sets",
    ),
    # The title itself says what is counted.
    ("Games Total: O/U 3.5", None, "At least 4 games"),
    # Nothing says what is counted, so nothing is named but the place.
    (
        "Vale vs. Moss: Match O/U 21.5",
        "tennis",
        "Vale vs. Moss: more than 21.5 in the match",
    ),
]

READ_FROM_THE_SAME_RULE = [
    # One is one thing.
    ("Dana Harlow: Home Runs O/U 0.5", "baseball", "Dana Harlow: at least 1 home run"),
    (
        "Dana Harlow: Total Bases O/U 2.5",
        "baseball",
        "Dana Harlow: at least 3 total bases",
    ),
    (
        "Dana Harlow: Outs Recorded O/U 16.5",
        "baseball",
        "Dana Harlow: at least 17 outs",
    ),
    (
        "Dana Harlow: Hits + Runs + RBIs O/U 1.5",
        "baseball",
        "Dana Harlow: at least 2 hits, runs and RBIs",
    ),
    (
        "Dana Harlow: Shots on Goal O/U 0.5",
        "hockey",
        "Dana Harlow: at least 1 shot on goal",
    ),
    (
        "Dana Harlow: Assists O/U 3.5 in Elms vs. Oaks",
        "basketball",
        "Dana Harlow: at least 4 assists in Elms vs. Oaks",
    ),
    # A whole-number line is never "at least": exactly 7 is not a yes on 7.
    ("Elms vs. Oaks: O/U 7", "hockey", "Elms vs. Oaks: more than 7 goals"),
    ("Dana Harlow: Home Runs O/U 1", "baseball", "Dana Harlow: more than 1 home run"),
    # Counted in parts of one, so the line is not rounded up.
    (
        "Elms D/ST: Fantasy Points O/U 5.5",
        "football",
        "Elms D/ST: more than 5.5 fantasy points",
    ),
    # A distance nobody told us the unit of keeps the venue's words.
    (
        "Dana Harlow: Longest Reception O/U 22.5",
        "football",
        "Dana Harlow: longest reception, more than 22.5",
    ),
    (
        "Elms vs. Oaks: 1st Quarter O/U 6.5",
        "football",
        "Elms vs. Oaks: 1st quarter, at least 7 points",
    ),
    (
        "Elms vs. Oaks: 1st 5 Innings O/U 4.5",
        "baseball",
        "Elms vs. Oaks: first 5 innings, at least 5 runs",
    ),
    (
        "Vale vs. Moss: Set 1 Games O/U 10.5",
        "tennis",
        "Vale vs. Moss: set 1, at least 11 games",
    ),
    (
        "Valley Open: Vale vs Moss Set 2 O/U 9.5",
        "tennis",
        "Valley Open: Vale vs Moss: more than 9.5 in set 2",
    ),
    (
        "Elms vs. Oaks: O/U 9.5 Total Corners",
        "soccer",
        "Elms vs. Oaks: at least 10 corners",
    ),
    ("Elms Team Total: O/U 4.5", "baseball", "Elms: at least 5 runs"),
    ("Elms O/U 27.5", "football", "Elms: at least 28 points"),
    ("Map 2 Total Rounds: Over/Under 21.5", "esports", "Map 2: at least 22 rounds"),
    ("O/U 2.5 Rounds", "mma", "At least 3 rounds"),
    ("O/U 50.5", "football", "At least 51 points"),
    # The sport is not one whose score we can name: no guess.
    ("Vale vs. Moss: O/U 2.5", "tennis", "Vale vs. Moss: more than 2.5 in the match"),
    ("Elms vs. Oaks: O/U 2.5", None, "Elms vs. Oaks: more than 2.5 in the match"),
]

ORDINARY = [
    "",
    "Dana Harlow's Next Team",
    "Elms vs. Oaks",
    "Elms vs. Oaks: Total Goals",
    "Will the harbor bridge open by June?",
    "Dana Harlow: at least 12 rebounds",
    "Spread: Elms (-3.5)",
    "Over the Hills wins Best Picture?",
    "Will interest rates stay under 4%?",
    "Who takes over under the new charter?",
    "KOU/USD above 10?",
    "Tokyo/Umeda rail strike?",
]


@pytest.mark.parametrize(("stored", "sport", "shown"), AGREED + READ_FROM_THE_SAME_RULE)
def test_a_line_reads_as_what_would_happen(stored, sport, shown):
    assert plain_total_title(stored, sport) == shown


@pytest.mark.parametrize(
    "sport", ["soccer_epl", "basketball_nba", "icehockey_nhl", None]
)
def test_a_players_count_never_comes_from_the_sport(sport):
    assert (
        plain_total_title("Dana Harlow: Rebounds O/U 11.5", sport)
        == "Dana Harlow: at least 12 rebounds"
    )


@pytest.mark.parametrize("title", ORDINARY)
def test_a_title_without_the_format_is_the_same_object(title):
    assert plain_total_title(title, "soccer") is title


def test_no_name_is_no_title():
    assert plain_total_title(None, "soccer") is None


TOKENS = ["O/U", "o/u", "Over/Under", "over/under", "Over-Under"]
LINES = ["0.5", "1", "2.25", "11.5", "177.5"]


@pytest.mark.parametrize(
    "shape",
    [
        "Dana Harlow: Rebounds {t} {n}",
        "Dana Harlow: Something Nobody Has Read {t} {n}",
        "Dana Harlow: Rebounds {t}{n}",
        "Elms vs. Oaks: {t} {n}",
        "Elms vs. Oaks: Oaks 2H {t} {n}",
        "Elms @ Oaks {t} {n}",
        "{t} {n}",
        "{t} {n} goals: Elms vs. Oaks",
        "Spread -20.5 | {t} {n} | Elms",
        "Total Kills {t} in Game 2",
        "Elms {t} {n} and {t} 3.5",
    ],
)
def test_no_title_that_goes_in_with_the_format_comes_out_with_it(shape):
    for token, line, sport in product(TOKENS, LINES, ["soccer", "tennis", None]):
        shown = plain_total_title(shape.format(t=token, n=line), sport)
        assert shown
        assert not BANNED.search(shown), shown
        assert "  " not in shown


# ---------------------------------------------------------------------------
# The three places a title is served, and the stored name behind them.
# ---------------------------------------------------------------------------


def _line_market(name: str, sport: str | None, market_id: int = 9101) -> FuturesMarket:
    market = FuturesMarket(
        id=market_id,
        source="polymarket",
        external_id=f"made-up-{market_id}",
        name=name,
        category="sports",
        market_type="duel",
        market_tier=5,
        llm_sport_category=sport,
        status="open",
        mutually_exclusive=True,
    )
    market.sport = None
    market.outcomes = [
        FuturesOutcome(
            id=market_id * 10 + i,
            name=side,
            current_probability=price,
            external_id=f"{market_id}-{side}",
        )
        for i, (side, price) in enumerate((("Over", 0.41), ("Under", 0.59)))
    ]
    return market


def _empty_result():
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    result.scalars.return_value.unique.return_value.all.return_value = []
    result.fetchall.return_value = []
    result.all.return_value = []
    result.scalar.return_value = 0
    result.scalar_one_or_none.return_value = None
    result.first.return_value = None
    result.mappings.return_value.all.return_value = []
    return result


async def _dropdown_row(market: FuturesMarket) -> dict:
    db = AsyncMock()
    db.begin_nested = AsyncMock(return_value=AsyncMock())
    db.execute = AsyncMock(side_effect=lambda *a, **k: _empty_result())
    cache = MagicMock()
    cache.get.return_value = None
    request = MagicMock()
    request.headers = {}
    with (
        patch("app.tasks.redis_state.get_redis_client", return_value=cache),
        patch("app.routes.events._record_trending", new=MagicMock()),
        patch("app.routes.events._apply_search_statement_timeout", new=AsyncMock()),
        patch(
            "app.routes.events._rerank_search_futures",
            side_effect=lambda rows, *a, **k: [market],
        ),
    ):
        payload = await ev.typeahead_search(
            q="made up",
            debug_evidence=False,
            debug_timing=False,
            db=db,
            request=request,
        )
    (row,) = [s for s in payload["suggestions"] if s.get("type") == "futures"]
    return row


@pytest.mark.parametrize(("stored", "sport", "shown"), AGREED)
async def test_search_the_dropdown_and_the_page_print_one_title(stored, sport, shown):
    market = _line_market(stored, sport)

    assert ev._format_futures_for_search(market)["name"] == shown
    assert futures_routes._format_market_detail(market)["name"] == shown
    row = await _dropdown_row(market)
    assert row["text"] == shown
    assert not [key for key in row if key.startswith("_")]

    assert market.name == stored, "matching and grading read the stored name"
    assert ev.futures_reader_name(market) == stored, "and so do dedup and ranking"


def test_the_rows_keep_their_own_words_and_numbers():
    """Call 137: the title changes, the outcome rows do not."""
    card = ev._format_futures_for_search(
        _line_market("Dana Harlow: Rebounds O/U 11.5", "basketball")
    )
    assert {o["name"]: o["probability"] for o in card["top_outcomes"]} == {
        "Over": 0.41,
        "Under": 0.59,
    }


def _priced(market: FuturesMarket, *rows) -> FuturesMarket:
    market.outcomes = [
        FuturesOutcome(
            id=market.id * 10 + i,
            name=name,
            current_probability=price,
            external_id=f"{market.id}-{i}",
        )
        for i, (name, price) in enumerate(rows)
    ]
    return market


def _leads_with(name: str, *rows, status: str = "open") -> str | None:
    """The name of the row the market's page is told to lead with, or None."""
    market = _priced(_line_market(name, "basketball"), *rows)
    market.status = status
    detail = futures_routes._format_market_detail(market)
    named = {row["id"]: row["name"] for row in detail["outcomes"]}
    return named.get(detail["lead_outcome_id"])


REBOUNDS = "Dana Harlow: Rebounds O/U 11.5"


@pytest.mark.parametrize(
    "rows",
    [
        (("Under", 0.59), ("Over", 0.41)),
        (("Over", 0.41), ("Under", 0.59)),
        (("Under", 0.5), ("Over", 0.5)),
        (("Under 11.5", 0.59), ("Over 11.5", 0.41)),
    ],
)
def test_the_number_beside_the_title_is_the_chance_of_what_it_says(rows):
    """59% for Under, printed big under "at least 12", reads as the chance of 12."""
    assert (_leads_with(REBOUNDS, *rows) or "").startswith("Over")


@pytest.mark.parametrize(
    ("name", "rows", "status"),
    [
        # Over leads on price already, so the page is right without being told.
        (REBOUNDS, (("Over", 0.56), ("Under", 0.44)), "open"),
        # A title that states no line, whatever its rows are called.
        ("Dana Harlow: rebounds", (("Under", 0.59), ("Over", 0.41)), "open"),
        # Not one Over and one Under.
        ("Elms vs. Oaks: O/U 7.5", (("Oaks", 0.59), ("Elms", 0.41)), "open"),
        (REBOUNDS, (("Under", 0.59), ("Over", 0.31), ("Exactly 11", 0.1)), "open"),
        # Over has no number, and a settled page leads with its result.
        (REBOUNDS, (("Under", 0.59), ("Over", None)), "open"),
        (REBOUNDS, (("Under", 0.59), ("Over", 0.41)), "resolved"),
    ],
)
def test_every_other_page_leads_as_it_did(name, rows, status):
    assert _leads_with(name, *rows, status=status) is None


def test_the_sport_is_read_without_a_database_load():
    assert (
        total_title_sport(_line_market("Elms vs. Oaks: O/U 1.5", "soccer")) == "soccer"
    )
    linked = SimpleNamespace(
        llm_sport_category=None, sport=SimpleNamespace(key="icehockey_nhl")
    )
    assert total_title_sport(linked) == "icehockey_nhl"
    assert total_title_sport(SimpleNamespace()) is None


# ---------------------------------------------------------------------------
# #14459: a market is found by the title we print, which is also how a tapped
# dropdown row is kept as a recent search.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stored", "sport"),
    [
        (stored, sport)
        for stored, sport, shown in AGREED + READ_FROM_THE_SAME_RULE
        # "At least 4 games" and "Map 2: ..." name no person, team or game.
        if ": " in shown and not shown.startswith("Map 2")
    ],
)
def test_the_printed_title_asks_for_the_stored_name(stored, sport):
    words = stored_words_for_plain_total(plain_total_title(stored, sport))
    assert words is not None
    who, line = words
    assert who in stored
    assert re.search(rf"(?:O/U|Over/Under) {re.escape(line)}(?!\d)", stored)


@pytest.mark.parametrize(
    "query",
    [
        "",
        "dana harlow",
        "Dana Harlow: Rebounds",
        "Harbor Bank: at least 3 rate cuts",
        "At least 4 games",
        "Dana Harlow: at least 1",
        "Mayor Moss: more than 50 orders signed",
    ],
)
def test_any_other_search_adds_nothing(query):
    assert stored_words_for_plain_total(query) is None
    assert ev._plain_total_title_futures_arms(query) == []


def test_the_added_arm_asks_for_the_person_and_the_line():
    (arm,) = ev._plain_total_title_futures_arms("Dana Harlow: at least 12 rebounds")
    sql = str(
        arm.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "Dana Harlow" in sql
    assert "O/U 11.5" in sql
    assert "Over/Under 11.5" in sql


def test_the_market_with_that_exact_title_leads():
    rebounds = _line_market("Dana Harlow: Rebounds O/U 11.5", "basketball", 9201)
    assists = _line_market("Dana Harlow: Assists O/U 11.5", "basketball", 9202)
    ordered = ev._exact_name_matches_first(
        [assists, rebounds], "Dana Harlow: at least 12 rebounds"
    )
    assert [m.id for m in ordered] == [9201, 9202]
