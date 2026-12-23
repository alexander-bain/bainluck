"""#13834: a Hawai'i home game gets its markets although the venues write Hawaii.

Three alarms in four weeks said "a live game has zero markets in every section",
and all three were Hawai'i home games. Our row prints "Hawai'i Rainbow Warriors";
Kalshi prints "Hawaii" and Polymarket "Hawaii Rainbow Warriors". The lookup asked
for "%Hawaii%", which our row does not contain, and the two-team check refused the
pair when the other school found the row.

The fix is that one word, never a rule about apostrophes: see the controls.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.sql import visitors

from app.tasks.prediction_market_matching import _find_matching_event
from app.utils.prediction_market_matching import (
    _expand_team_search_terms,
    _fuzzy_team_match,
    _names_both_sides,
    extract_matchup_with_ticker_fallback,
)
from scripts.repair_event_final_scores import _names_could_describe_same_team

HAWAII = "Hawai'i Rainbow Warriors"
NOW = datetime(2020, 11, 26, 4, 0, tzinfo=timezone.utc)
TIP_OFF = datetime(2020, 11, 26, 5, 0, tzinfo=timezone.utc)  # 7 PM in Honolulu


@pytest.mark.parametrize(
    "venue_away, our_away",
    [
        ("Alabama St.", "Alabama St Hornets"),
        ("Alabama State Hornets", "Alabama St Hornets"),
        ("Incarnate Word", "Incarnate Word Cardinals"),
        ("Incarnate Word Cardinals", "Incarnate Word Cardinals"),
        ("Portland", "Portland Pilots"),
        ("SE Louisiana Lions", "SE Louisiana Lions"),
    ],
)
@pytest.mark.parametrize("venue_home", ["Hawaii", "Hawaii Rainbow Warriors"])
def test_the_real_pairs_name_our_game(venue_home, venue_away, our_away):
    assert _names_both_sides(venue_away, venue_home, HAWAII, our_away)
    assert _names_both_sides(venue_home, venue_away, HAWAII, our_away)


@pytest.mark.parametrize("mark", ["'", "\u2018", "\u2019", "\u02bb"])
def test_every_way_our_row_can_print_the_mark(mark):
    assert _fuzzy_team_match("Hawaii", f"Hawai{mark}i Rainbow Warriors")


def test_the_womens_team_reads_the_same_way():
    assert _fuzzy_team_match("Hawaii Rainbow Wahine", "Hawai'i Rainbow Wahine")
    assert not _fuzzy_team_match("Hawaii Rainbow Wahine", HAWAII)


@pytest.mark.parametrize(
    "venue, ours",
    [
        # Another team called Warriors.
        ("Hawaii", "Golden State Warriors"),
        ("Hawaii Rainbow Warriors", "Golden State Warriors"),
        ("Hawaii Rainbow Warriors", "Merrimack Warriors"),
        # Two more schools with the state in their name.
        ("Hawaii Hilo", HAWAII),
        ("Hawaii Pacific", HAWAII),
        ("Hawaii", "Hawai'i Hilo Vulcans"),
        ("Hawaii", "Hawai'i-Hilo Vulcans"),
        ("Hawaii", "Hawai'i Pacific Sharks"),
        # Why the mark is not dropped from every name: a Glasgow club and a London one.
        ("Queen's Park", "Queens Park Rangers"),
    ],
)
def test_a_different_team_stays_apart(venue, ours):
    assert not _fuzzy_team_match(venue, ours)


def test_the_score_repair_reads_names_as_before():
    """The word is folded where markets look for games, not where a score is proven."""
    assert not _names_could_describe_same_team("Hawaii Rainbow Warriors", HAWAII)


def test_the_lookup_asks_for_both_spellings():
    assert "Hawai'i" in _expand_team_search_terms("Hawaii")
    assert "Hawai'i Rainbow Warriors" in _expand_team_search_terms(
        "Hawaii Rainbow Warriors"
    )
    # Our football rows print the word without the mark.
    assert "Hawaii" in _expand_team_search_terms("Hawai'i")
    assert _expand_team_search_terms("Clemson") == ["Clemson"]


class _RowsNamedByTheQuery:
    """Answers with the rows whose name holds a text the statement asked for."""

    def __init__(self, rows):
        self.rows = rows

    async def execute(self, statement):
        asked = {
            node.value.strip("%").lower()
            for node in visitors.iterate(statement.whereclause)
            if isinstance(getattr(node, "value", None), str)
            and node.value.startswith("%")
        }
        found = [
            row
            for row in self.rows
            if any(
                text in name.lower()
                for text in asked
                for name in (row.home_team_name, row.away_team_name)
            )
        ]
        result = MagicMock()
        result.scalars.return_value.unique.return_value.all.return_value = found
        return result


def _row(event_id, home, away):
    return SimpleNamespace(
        id=event_id,
        home_team_name=home,
        away_team_name=away,
        commence_time=TIP_OFF,
        status="scheduled",
        external_id=None,
        event_tags=[],
        sport=SimpleNamespace(key="basketball_ncaab"),
        sport_id=1,
    )


async def _picked(name, rows):
    ticker = "KXNCAAMBGAME-20NOV26INVHAW"
    market = SimpleNamespace(
        id=1,
        source="kalshi",
        external_id=ticker,
        name=name,
        commence_time=TIP_OFF,
        llm_sport_category="basketball",
        market_metadata={},
    )
    matchup = extract_matchup_with_ticker_fallback(name, external_id=ticker)
    picked = await _find_matching_event(
        _RowsNamedByTheQuery(rows), matchup, market, NOW
    )
    return picked and picked["event_id"]


@pytest.mark.asyncio
async def test_the_kalshi_market_finds_its_game():
    rows = [
        _row(1, "Golden State Warriors", "Phoenix Suns"),
        _row(2, HAWAII, "Alabama St Hornets"),
    ]
    assert await _picked("Alabama St. vs Hawaii", rows) == 2


@pytest.mark.asyncio
async def test_another_schools_game_is_not_taken():
    rows = [_row(3, "Hawai'i Hilo Vulcans", "Alabama St Hornets")]
    assert await _picked("Alabama St. vs Hawaii", rows) is None
