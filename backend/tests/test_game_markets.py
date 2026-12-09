"""Tests for the game-markets endpoint helpers."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from app.routes.events import (
    _classify_game_market, _extract_threshold, _estimate_game_pace,
    _PLAYER_OUTCOME_RE, _extract_period_from_ticker, _extract_period_from_name,
    _game_markets_cache, get_game_markets,
    _SPORT_TOTAL_RANGE, _SPORT_TEAM_TOTAL_RANGE,
)


def _make_result(scalar=None, rows=None, all_rows=None):
    rows = rows or []
    result = MagicMock()
    result.scalar_one_or_none.return_value = scalar
    result.scalars.return_value.all.return_value = rows
    result.all.return_value = all_rows if all_rows is not None else []
    return result


def _make_event(
    *,
    id=42,
    home_team_name="Boston Celtics",
    away_team_name="New York Knicks",
    sport_key="basketball_nba",
    status="live",
):
    event = MagicMock()
    event.id = id
    event.home_team_name = home_team_name
    event.away_team_name = away_team_name
    event.status = status
    event.sport_id = 1
    event.sport = MagicMock()
    event.sport.key = sport_key
    event.commence_time = datetime(2026, 5, 17, 23, 0, tzinfo=timezone.utc)
    event.home_score = 88
    event.away_score = 82
    event.period = "3rd Quarter"
    event.game_clock = "6:32"
    return event


def _make_market(
    *,
    id,
    name,
    external_id=None,
    event_id=42,
    category="game_prop",
    status="open",
    source="kalshi",
    sport_id=1,
    sport_category="basketball",
    commence_time=None,
):
    market = MagicMock()
    market.id = id
    market.name = name
    market.external_id = external_id
    market.event_id = event_id
    market.category = category
    market.status = status
    market.source = source
    market.sport_id = sport_id
    market.llm_sport_category = sport_category
    market.commence_time = commence_time or datetime(2026, 5, 17, 23, 0, tzinfo=timezone.utc)
    market.group_id = None
    market.group_type = None
    return market


def _make_outcome(
    *,
    id,
    market_id,
    name,
    probability,
    opening_probability=None,
    is_winner=None,
    resolution_source=None,
):
    outcome = MagicMock()
    outcome.id = id
    outcome.market_id = market_id
    outcome.name = name
    outcome.current_probability = probability
    outcome.opening_probability = opening_probability
    # UNGRADED UNLESS THE TEST SAYS OTHERWISE (#6751).
    #
    # These two were left unset, and on a MagicMock that is not "absent" — it is
    # an auto-created child mock, which is truthy and is not None. So every
    # outcome in this file arrived at `_settled_grade_fields` looking
    # AUTHORITATIVELY GRADED, and the payload served `resolution_source: {}` and
    # `is_winner: {}` on rows the fixtures describe as ordinary live prices.
    # Production spells an ungraded row NULL in both columns; the fixture now
    # spells it the same way. Verified against the pre-#6751 tree: the junk
    # values were already being served, so this corrects the rig rather than
    # accommodating a change.
    outcome.is_winner = is_winner
    outcome.resolution_source = resolution_source
    return outcome


@pytest.fixture(autouse=True)
def clear_game_markets_cache():
    _game_markets_cache.clear()
    yield
    _game_markets_cache.clear()


class TestClassifyGameMarket:
    def test_game_total(self):
        assert _classify_game_market("Boston at Atlanta: Total Points") == "game_total"

    def test_over_under(self):
        assert _classify_game_market("Over 224.5") == "game_total"

    def test_under(self):
        assert _classify_game_market("Under 218.5") == "game_total"

    def test_team_total(self):
        assert _classify_game_market("Team Total Points") == "team_total"

    def test_half_total(self):
        assert _classify_game_market("1st Half Total") == "half_total"

    def test_quarter_total(self):
        assert _classify_game_market("1st Quarter Total") == "quarter_total"

    def test_player_prop_points(self):
        assert _classify_game_market("Boston at Atlanta: Trae Young Points") == "player_prop"

    def test_player_prop_assists(self):
        assert _classify_game_market("Jaylen Brown Assists") == "player_prop"

    def test_player_prop_rebounds(self):
        assert _classify_game_market("Rebounds Over 8.5") == "player_prop"

    def test_team_stat_points(self):
        assert _classify_game_market("Cleveland at Los Angeles L: Points") == "team_total"

    def test_team_stat_rebounds(self):
        assert _classify_game_market("Cleveland at Los Angeles L: Rebounds") == "team_total"

    def test_team_stat_assists(self):
        assert _classify_game_market("Boston at Atlanta: Assists") == "team_total"

    def test_team_stat_steals(self):
        assert _classify_game_market("Portland at Denver: Steals") == "team_total"

    def test_spread(self):
        assert _classify_game_market("Spread -4.5") == "spread"

    def test_moneyline(self):
        assert _classify_game_market("Moneyline") == "moneyline"

    def test_winner(self):
        assert _classify_game_market("Game Winner") == "moneyline"

    # ── Ticker-based period classification (2H / quarter) ──────────────
    # Kalshi market names are often just "Celtics at Warriors" with the
    # period encoded only in the ticker prefix (e.g. KXNBA2HSPREAD-…).

    def test_2h_spread_via_ticker(self):
        """2nd half spread ticker with a generic matchup name."""
        assert _classify_game_market(
            "Celtics at Warriors", external_id="KXNBA2HSPREAD-26MAY14BOSGSW"
        ) == "half_spread"

    def test_2h_total_via_ticker(self):
        assert _classify_game_market(
            "Celtics at Warriors", external_id="KXNBA2HTOTAL-26MAY14BOSGSW"
        ) == "half_total"

    def test_2h_winner_via_ticker(self):
        assert _classify_game_market(
            "Celtics at Warriors", external_id="KXNBA2HWINNER-26MAY14BOSGSW"
        ) == "half_winner"

    def test_1h_spread_via_ticker(self):
        """1st half should also work via ticker (consistency check)."""
        assert _classify_game_market(
            "Celtics at Warriors", external_id="KXNBA1HSPREAD-26MAY14BOSGSW"
        ) == "half_spread"

    def test_quarter_total_via_ticker(self):
        assert _classify_game_market(
            "Celtics at Warriors", external_id="KXNBA3QTOTAL-26MAY14BOSGSW"
        ) == "quarter_total"

    def test_nfl_2h_spread_via_ticker(self):
        assert _classify_game_market(
            "Chiefs at Eagles", external_id="KXNFL2HSPREAD-26FEB09KCEPHI"
        ) == "half_spread"

    def test_ncaamb_2h_total_via_ticker(self):
        assert _classify_game_market(
            "Duke at North Carolina", external_id="KXNCAAMB2HTOTAL-26MAR20DUKEUNC"
        ) == "half_total"

    def test_ncaamb_2h_spread_via_ticker(self):
        assert _classify_game_market(
            "Duke at North Carolina", external_id="KXNCAAMB2HSPREAD-26MAR20DUKEUNC"
        ) == "half_spread"

    def test_name_still_wins_when_explicit(self):
        """When the name already says '1st Half Total', the ticker is irrelevant."""
        assert _classify_game_market(
            "1st Half Total", external_id="KXNBA2HTOTAL-26MAY14BOSGSW"
        ) == "half_total"

    # ── H2H / 3-ball matchup classification ────────────────────────────

    def test_h2h_head_to_head(self):
        assert _classify_game_market("Head-to-Head: Scheffler vs McIlroy") == "h2h"

    def test_h2h_h2h_keyword(self):
        assert _classify_game_market("H2H Scheffler vs Rahm") == "h2h"

    def test_h2h_head_to_head_no_hyphen(self):
        assert _classify_game_market("Head to Head: Morikawa vs Hovland") == "h2h"

    def test_h2h_matchup_with_vs(self):
        """'matchup' + 'vs.' is golf-specific enough to classify as h2h."""
        assert _classify_game_market("Matchup: Scheffler vs. McIlroy") == "h2h"

    def test_matchup_alone_is_not_h2h(self):
        """Bare 'matchup' without golf signals is not h2h — it is the game's
        winner (#1529: this used to assert "other", which encoded the leak)."""
        assert _classify_game_market("Celtics at Warriors") == "moneyline"

    def test_3ball(self):
        assert _classify_game_market("3-Ball: Scheffler, McIlroy, Thomas") == "3ball"

    def test_3ball_no_hyphen(self):
        assert _classify_game_market("3Ball Matchup") == "3ball"

    def test_three_ball(self):
        assert _classify_game_market("Three-Ball: Group A") == "3ball"

    def test_three_ball_no_hyphen(self):
        assert _classify_game_market("Three Ball Group B") == "3ball"

    def test_no_ticker_bare_matchup_is_moneyline(self):
        """A bare matchup name with no ticker is the game's winner (#1529).

        It used to assert "other" — the Polymarket bare-matchup leak written
        down as the expected answer. The endpoint serves both labels from the
        same branch, so the player-contract rescue below is unaffected.
        """
        assert _classify_game_market("Celtics at Warriors") == "moneyline"


class TestExtractThreshold:
    def test_over(self):
        assert _extract_threshold("Over 224.5") == 224.5

    def test_under(self):
        assert _extract_threshold("Under 218.5") == 218.5

    def test_integer(self):
        assert _extract_threshold("Over 220") == 220.0

    def test_no_number(self):
        assert _extract_threshold("No threshold") is None


class TestEstimateGamePace:
    def test_basketball_q3(self):
        pace = _estimate_game_pace(82, 74, "3rd Quarter", "6:55", "basketball_nba")
        assert pace is not None
        assert pace["total_scored"] == 156
        assert pace["projected_total"] is not None
        assert pace["projected_total"] > 156  # Should project higher
        assert pace["fraction_elapsed"] > 0.4

    def test_basketball_with_clock_prefix(self):
        pace = _estimate_game_pace(82, 74, "6:55 - 3rd Quarter", "6:55", "basketball_nba")
        assert pace is not None
        assert pace["total_scored"] == 156

    def test_halftime(self):
        pace = _estimate_game_pace(55, 52, "Halftime", "", "basketball_nba")
        assert pace is not None
        assert pace["fraction_elapsed"] == pytest.approx(0.5, abs=0.05)

    def test_no_scores(self):
        assert _estimate_game_pace(None, None, "Q1", "10:00", "basketball_nba") is None

    def test_no_period(self):
        assert _estimate_game_pace(10, 8, None, "10:00", "basketball_nba") is None

    def test_unknown_sport(self):
        assert _estimate_game_pace(10, 8, "Period 1", "10:00", "unknown_sport") is None

    def test_football_q2(self):
        pace = _estimate_game_pace(14, 7, "2nd Quarter", "8:00", "americanfootball_nfl")
        assert pace is not None
        assert pace["total_scored"] == 21
        assert pace["projected_total"] is not None

    def test_overtime(self):
        pace = _estimate_game_pace(110, 108, "OT", "", "basketball_nba")
        assert pace is not None
        assert pace["fraction_elapsed"] == 1.0


class TestPlayerOutcomeRegex:
    """Tests for _PLAYER_OUTCOME_RE — detects player props hiding in team stat markets."""

    def test_simple_name(self):
        assert _PLAYER_OUTCOME_RE.match("Joel Embiid: 1+")

    def test_initials(self):
        assert _PLAYER_OUTCOME_RE.match("VJ Edgecombe: 1+")

    def test_suffix_jr(self):
        assert _PLAYER_OUTCOME_RE.match("Kelly Oubre Jr.: 1+")

    def test_apostrophe(self):
        assert _PLAYER_OUTCOME_RE.match("De'Aaron Fox: 3+")

    def test_hyphenated(self):
        assert _PLAYER_OUTCOME_RE.match("Shai Gilgeous-Alexander: 2+")

    def test_high_threshold(self):
        assert _PLAYER_OUTCOME_RE.match("Jaylen Brown: 30+")

    def test_over_not_player(self):
        assert not _PLAYER_OUTCOME_RE.match("Over 224.5 points scored")

    def test_under_not_player(self):
        assert not _PLAYER_OUTCOME_RE.match("Under 218.5")

    def test_total_not_player(self):
        assert not _PLAYER_OUTCOME_RE.match("Total: 3+")

    def test_yes_no_not_player(self):
        assert not _PLAYER_OUTCOME_RE.match("Yes")
        assert not _PLAYER_OUTCOME_RE.match("No")


class TestExtractPeriodFromTicker:
    """Period extraction from Kalshi ticker prefixes."""

    def test_nba_1h_total(self):
        assert _extract_period_from_ticker("KXNBA1HTOTAL-26MAY15BOSNYQ") == "1H"

    def test_nba_2h_total(self):
        assert _extract_period_from_ticker("KXNBA2HTOTAL-26MAY15BOSNYQ") == "2H"

    def test_nba_2h_spread(self):
        assert _extract_period_from_ticker("KXNBA2HSPREAD-26MAY15BOSNYQ") == "2H"

    def test_nba_2h_winner(self):
        assert _extract_period_from_ticker("KXNBA2HWINNER-26MAY15BOSNYQ") == "2H"

    def test_nba_1h_spread(self):
        assert _extract_period_from_ticker("KXNBA1HSPREAD-26MAY15BOSNYQ") == "1H"

    def test_nfl_2h_spread(self):
        assert _extract_period_from_ticker("KXNFL2HSPREAD-26FEB09KCEPHI") == "2H"

    def test_ncaamb_1h_spread(self):
        assert _extract_period_from_ticker("KXNCAAMB1HSPREAD-26MAR20DUKEUNC") == "1H"

    def test_ncaamb_2h_total(self):
        assert _extract_period_from_ticker("KXNCAAMB2HTOTAL-26MAR20DUKEUNC") == "2H"

    def test_nba_1q(self):
        assert _extract_period_from_ticker("KXNBA1QTOTAL-26MAY15BOSNYQ") == "1Q"

    def test_nba_3q(self):
        assert _extract_period_from_ticker("KXNBA3QTOTAL-26MAY15BOSNYQ") == "3Q"

    def test_nba_4q(self):
        assert _extract_period_from_ticker("KXNBA4QSPREAD-26MAY15BOSNYQ") == "4Q"

    def test_mlb_1h(self):
        assert _extract_period_from_ticker("KXMLB1HTOTAL-26MAY15NYYLAAD") == "1H"

    def test_mlb_2h(self):
        assert _extract_period_from_ticker("KXMLB2HTOTAL-26MAY15NYYLAAD") == "2H"

    def test_nhl_2h(self):
        assert _extract_period_from_ticker("KXNHL2HSPREAD-26MAY15NYRCAR") == "2H"

    def test_full_game_returns_none(self):
        assert _extract_period_from_ticker("KXNBAGAME-26MAY15BOSNYQ") is None

    def test_full_game_total_returns_none(self):
        assert _extract_period_from_ticker("KXNBATOTAL-26MAY15BOSNYQ") is None

    def test_none_input(self):
        assert _extract_period_from_ticker(None) is None

    def test_empty_input(self):
        assert _extract_period_from_ticker("") is None


class TestExtractPeriodFromName:
    """Period extraction from market/outcome name text (fallback)."""

    def test_1st_half_total(self):
        assert _extract_period_from_name("1st Half Total: Celtics at Knicks", "Over 103.5") == "1H"

    def test_2nd_half_total(self):
        assert _extract_period_from_name("2nd Half Total: Celtics at Knicks", "Over 103.5") == "2H"

    def test_first_half(self):
        assert _extract_period_from_name("First Half Spread", "") == "1H"

    def test_second_half(self):
        assert _extract_period_from_name("Second Half Spread", "") == "2H"

    def test_1h_shorthand(self):
        assert _extract_period_from_name("1H Total", "") == "1H"

    def test_2h_shorthand(self):
        assert _extract_period_from_name("2H Total", "") == "2H"

    def test_first_5_innings(self):
        assert _extract_period_from_name("First 5 Innings", "") == "1H"

    def test_generic_matchup_returns_none(self):
        assert _extract_period_from_name("Celtics at Knicks", "Over 103.5") is None

    def test_1st_quarter(self):
        assert _extract_period_from_name("1st Quarter Total", "") == "1Q"

    def test_3rd_quarter(self):
        assert _extract_period_from_name("3rd Quarter Spread", "") == "3Q"

    def test_outcome_has_period(self):
        assert _extract_period_from_name("Celtics at Knicks", "1st Half Over 55.5") == "1H"


class TestGetGameMarketsFormatting:
    @pytest.mark.asyncio
    async def test_linked_ticker_period_total_serializes_backend_period(self):
        event = _make_event()
        market = _make_market(
            id=101,
            name="Celtics at Knicks",
            external_id="KXNBA2HTOTAL-26MAY17BOSNYK",
        )
        outcome = _make_outcome(
            id=201,
            market_id=101,
            name="Over 105.5",
            probability=0.52,
            opening_probability=0.47,
        )
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=[market]),
            _make_result(all_rows=[]),
            _make_result(rows=[]),
            _make_result(rows=[outcome]),
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        assert response["totals"] == []
        assert response["period_markets"] == [
            {
                "threshold": 105.5,
                "over_probability": 0.52,
                # #13529 — every game-market row carries its pregame mark and
                # provenance ('opening' fallback here since no kickoff pin was captured).
                "pregame_mark": 0.47,
                "pregame_mark_source": "opening",
                "source": "kalshi",
                "market_type": "half_total",
                "market_name": "Celtics at Knicks",
                "outcome_name": "Over 105.5",
                # #4970 — the price's own age. `None` here because this rig
                # feeds no observation rows; on production every leg carries the
                # newest `futures_odds_snapshots.captured_at` for its outcome.
                "observed_at": None,
                "movement": 0.05,
                "period": "2H",
                # #2089: every game-market row carries the settlement verdict.
                # Both None here because this market is not authoritatively
                # graded — an ungraded row states NO verdict, never a bare
                # `false` (gotcha #33's default-false trap).
                "is_winner": None,
                "resolution_source": None,
                "contributor_outcome_ids": [201],
                "source_mark": {"state": "single", "sources": [{
                    "key": "kalshi", "name": "Kalshi", "probability": 0.52,
                    "observed_at": None, "reason": "observation_unknown",
                }]},
                "_market_id": 101,
                "_external_id": "KXNBA2HTOTAL-26MAY17BOSNYK",
            }
        ]

    @pytest.mark.asyncio
    async def test_linked_market_ignores_stale_category_and_status_filters(self):
        event = _make_event(status="live")
        market = _make_market(
            id=102,
            name="Celtics at Knicks",
            external_id="KXNBA2HSPREAD-26MAY17BOSNYK",
            category="championship",
            status="closed",
            sport_category="politics",
        )
        outcome = _make_outcome(
            id=202,
            market_id=102,
            name="Celtics -3.5",
            probability=0.54,
        )
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=[market]),
            _make_result(all_rows=[]),
            _make_result(rows=[]),
            _make_result(rows=[outcome]),
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        assert response["period_markets"] == [
            {
                "market_name": "Celtics at Knicks",
                "outcome_name": "Celtics -3.5",
                # #4970 — the price's own age; `None` because this rig feeds no
                # observation rows. See the note in the 2H-total case above.
                "observed_at": None,
                "threshold": 3.5,
                "probability": 0.54,
                # #13529 — pregame baseline and source ('kickoff_pin' | 'opening' | None).
                "pregame_mark": None,
                "pregame_mark_source": None,
                "source": "kalshi",
                "market_type": "half_spread",
                "period": "2H",
                # #2089 — ungraded row, so no verdict (see the note above).
                "is_winner": None,
                "resolution_source": None,
                "contributor_outcome_ids": [202],
                "source_mark": {"state": "single", "sources": [{
                    "key": "kalshi", "name": "Kalshi", "probability": 0.54,
                    "observed_at": None, "reason": "observation_unknown",
                }]},
                # #4189 — row-level provenance, so the container-parent
                # suppression can be decided against the payload instead of a
                # bucket. `totals` has carried `_market_id`/`_external_id` since
                # long before this; every rendered row now does.
                "_market_id": market.id,
            }
        ]

    @pytest.mark.asyncio
    async def test_other_market_with_player_outcome_rescued_to_player_props(self):
        """Markets classified as 'other' should be rescued to player_props
        when outcomes match the player-name pattern (e.g., 'Joel Embiid: 1+')."""
        event = _make_event()
        # Generic matchup name with no keywords -> classifies as "other"
        market = _make_market(
            id=110,
            name="Celtics at Knicks",
            external_id=None,
        )
        outcome = _make_outcome(
            id=210,
            market_id=110,
            name="Jaylen Brown: 25+",
            probability=0.38,
            opening_probability=0.42,
        )
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=[market]),
            _make_result(all_rows=[]),
            _make_result(rows=[]),
            _make_result(rows=[outcome]),
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        # Should be rescued from 'other' into player_props
        assert len(response["player_props"]) == 1
        assert response["other"] == []
        prop = response["player_props"][0]
        assert prop["outcome_name"] == "Jaylen Brown: 25+"
        assert prop["threshold"] == 25.0
        assert prop["source"] == "kalshi"

    @pytest.mark.asyncio
    async def test_other_market_with_player_stat_name_rescued_to_player_props(self):
        """Markets classified as 'other' should be rescued to player_props
        when the market name contains a player-stat pattern."""
        event = _make_event()
        # Market name has player stat pattern but no over/under/total keyword
        # so _classify_game_market returns "other"
        market = _make_market(
            id=111,
            name="Jaylen Brown First Basket",
            external_id=None,
        )
        outcome = _make_outcome(
            id=211,
            market_id=111,
            name="Yes",
            probability=0.15,
            opening_probability=0.12,
        )
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=[market]),
            _make_result(all_rows=[]),
            _make_result(rows=[]),
            _make_result(rows=[outcome]),
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        assert len(response["player_props"]) == 1
        assert response["other"] == []

    @pytest.mark.asyncio
    async def test_truly_generic_other_market_stays_in_other(self):
        """Markets with no player pattern in name or outcomes stay in 'other'."""
        event = _make_event()
        market = _make_market(
            id=112,
            name="Celtics at Knicks",
            external_id=None,
        )
        outcome = _make_outcome(
            id=212,
            market_id=112,
            name="Yes",
            probability=0.60,
        )
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=[market]),
            _make_result(all_rows=[]),
            _make_result(rows=[]),
            _make_result(rows=[outcome]),
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        assert response["player_props"] == []
        assert len(response["other"]) == 1
        assert response["other"][0]["outcome_name"] == "Yes"

    @pytest.mark.asyncio
    async def test_unlinked_fallback_game_prop_uses_name_period_when_ticker_missing(self):
        event = _make_event()
        market = _make_market(
            id=103,
            name="2nd Half Spread: Boston Celtics at New York Knicks",
            external_id=None,
            event_id=None,
        )
        outcome = _make_outcome(
            id=203,
            market_id=103,
            name="Knicks +2.5",
            probability=0.49,
        )
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=[]),
            _make_result(all_rows=[]),
            _make_result(rows=[market]),
            _make_result(rows=[outcome]),
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        assert response["period_markets"] == [
            {
                "market_name": "2nd Half Spread: Boston Celtics at New York Knicks",
                "outcome_name": "Knicks +2.5",
                # #4970 — the price's own age; `None` because this rig feeds no
                # observation rows. See the note in the 2H-total case above.
                "observed_at": None,
                "threshold": 2.5,
                "probability": 0.49,
                # #13529 — pregame baseline and source ('kickoff_pin' | 'opening' | None).
                "pregame_mark": None,
                "pregame_mark_source": None,
                "source": "kalshi",
                "market_type": "half_spread",
                "period": "2H",
                # #2089 — ungraded row, so no verdict (see the note above).
                "is_winner": None,
                "resolution_source": None,
                "contributor_outcome_ids": [203],
                "source_mark": {"state": "single", "sources": [{
                    "key": "kalshi", "name": "Kalshi", "probability": 0.49,
                    "observed_at": None, "reason": "observation_unknown",
                }]},
                # #4189 — see the note on the sibling assertion above.
                "_market_id": market.id,
            }
        ]


class TestSportTotalRangeGuard:
    """Cross-game contamination: wrong-sport thresholds must be filtered."""

    def test_range_dicts_cover_major_sports(self):
        for sport in ("basketball", "americanfootball", "baseball", "icehockey", "soccer"):
            assert sport in _SPORT_TOTAL_RANGE
            assert sport in _SPORT_TEAM_TOTAL_RANGE

    @pytest.mark.asyncio
    async def test_nhl_thresholds_filtered_from_nba_event(self):
        """NHL-range thresholds (5.5, 10.5, 11.5) must not appear in an NBA total map."""
        event = _make_event(sport_key="basketball_nba")
        # One correct NBA market + two wrong-sport (hockey-range) markets,
        # all linked via event_id (simulating a mis-link bug).
        nba_market = _make_market(
            id=301, name="Thunder at Lakers: Total Points",
            external_id="KXNBATOTAL-26MAY25OKCLADL",
        )
        nhl_market_1 = _make_market(
            id=302, name="Oilers at Kings: Total Goals",
            external_id="KXNHLTOTAL-26MAY25EDMLADL",
        )
        nhl_market_2 = _make_market(
            id=303, name="Oilers at Kings: Total Goals",
            external_id="KXNHLTOTAL-26MAY25EDMLADL2",
        )
        outcomes = [
            _make_outcome(id=401, market_id=301, name="Over 220.5", probability=0.55, opening_probability=0.50),
            _make_outcome(id=402, market_id=301, name="Over 224.5", probability=0.42, opening_probability=0.45),
            _make_outcome(id=403, market_id=302, name="Over 5.5", probability=0.62, opening_probability=0.58),
            _make_outcome(id=404, market_id=302, name="Over 1", probability=0.98, opening_probability=0.97),
            _make_outcome(id=405, market_id=303, name="Over 10.5", probability=0.12, opening_probability=0.15),
            _make_outcome(id=406, market_id=303, name="Over 11.5", probability=0.05, opening_probability=0.08),
        ]
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=[nba_market, nhl_market_1, nhl_market_2]),
            _make_result(all_rows=[]),   # poly parent groups
            _make_result(rows=[]),        # unlinked fallback
            _make_result(rows=outcomes),  # outcomes
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        thresholds = [t["threshold"] for t in response["totals"]]
        # Only NBA-range thresholds should survive
        assert 220.5 in thresholds
        assert 224.5 in thresholds
        # Hockey-range thresholds must be filtered out
        assert 1 not in thresholds
        assert 5.5 not in thresholds
        assert 10.5 not in thresholds
        assert 11.5 not in thresholds

    @pytest.mark.asyncio
    async def test_nba_thresholds_filtered_from_nhl_event(self):
        """NBA-range thresholds (220.5) must not appear on an NHL total map."""
        event = _make_event(
            sport_key="icehockey_nhl",
            home_team_name="Edmonton Oilers",
            away_team_name="Los Angeles Kings",
        )
        nhl_market = _make_market(
            id=310, name="Oilers at Kings: Total Goals",
            external_id="KXNHLTOTAL-26MAY25EDMLADL",
        )
        nba_market = _make_market(
            id=311, name="Thunder at Lakers: Total Points",
            external_id="KXNBATOTAL-26MAY25OKCLADL",
        )
        outcomes = [
            _make_outcome(id=410, market_id=310, name="Over 5.5", probability=0.55, opening_probability=0.50),
            _make_outcome(id=411, market_id=311, name="Over 220.5", probability=0.50, opening_probability=0.48),
        ]
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=[nhl_market, nba_market]),
            _make_result(all_rows=[]),
            _make_result(rows=[]),
            _make_result(rows=outcomes),
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        thresholds = [t["threshold"] for t in response["totals"]]
        assert 5.5 in thresholds
        assert 220.5 not in thresholds

    @pytest.mark.asyncio
    async def test_team_totals_also_filtered_by_sport_range(self):
        """Team totals with wrong-sport thresholds must also be filtered."""
        event = _make_event(sport_key="basketball_nba")
        # A team_total market with a hockey-range threshold mis-linked to NBA
        market = _make_market(
            id=320, name="Boston Celtics: Total Goals",
            external_id="KXNHLTEAM-26MAY25BOSNYQ",
        )
        outcomes = [
            _make_outcome(id=420, market_id=320, name="Over 3.5", probability=0.45, opening_probability=0.50),
        ]
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=[market]),
            _make_result(all_rows=[]),
            _make_result(rows=[]),
            _make_result(rows=outcomes),
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        # 3.5 is below the basketball team_total range (60-180); should be filtered
        assert len(response["team_totals"]) == 0

    @pytest.mark.asyncio
    async def test_correct_sport_thresholds_preserved(self):
        """Valid thresholds within the sport's range must not be filtered."""
        event = _make_event(sport_key="baseball_mlb",
                            home_team_name="New York Yankees",
                            away_team_name="Boston Red Sox")
        market = _make_market(
            id=330, name="Yankees at Red Sox: Total Runs",
            external_id="KXMLBTOTAL-26MAY25NYYBOS",
        )
        outcomes = [
            _make_outcome(id=430, market_id=330, name="Over 7.5", probability=0.60, opening_probability=0.55),
            _make_outcome(id=431, market_id=330, name="Over 8.5", probability=0.42, opening_probability=0.40),
            _make_outcome(id=432, market_id=330, name="Over 9.5", probability=0.25, opening_probability=0.28),
        ]
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=[market]),
            _make_result(all_rows=[]),
            _make_result(rows=[]),
            _make_result(rows=outcomes),
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        thresholds = [t["threshold"] for t in response["totals"]]
        assert thresholds == [7.5, 8.5, 9.5]

    @pytest.mark.asyncio
    async def test_unknown_sport_skips_range_filter(self):
        """When sport has no range mapping, all thresholds pass through."""
        event = _make_event(sport_key="curling_world")
        market = _make_market(
            id=340, name="Curling Total",
            external_id="KXCURLTOTAL-26MAY25TEAMA",
        )
        outcomes = [
            _make_outcome(id=440, market_id=340, name="Over 8.5", probability=0.50, opening_probability=0.50),
        ]
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=[market]),
            _make_result(all_rows=[]),
            _make_result(rows=[]),
            _make_result(rows=outcomes),
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        assert len(response["totals"]) == 1
        assert response["totals"][0]["threshold"] == 8.5


class TestPolymarketLinePlacement:
    """#1976 §5 — the prop set was never missing, it was mis-shaped.

    The assembly path assumed KALSHI's line placement: the number lives in the
    OUTCOME name ("Juan Soto: 2+") and the market name carries only the stat.
    Polymarket does the opposite — the number is in the MARKET name
    ("Juan Soto: Home Runs O/U 1.5") and the outcomes are a bare "Over"/"Under".

    Both halves of that assumption failed together, which is why the symptom was
    total rather than partial:
      1. "o/u" is tested before any player check, so every Polymarket player prop
         classified as a game_total;
      2. the totals path reads the threshold from the OUTCOME, gets None from
         "Over", and `continue`s.

    Net effect on a POLYMARKET-ONLY game (the 8/14 Sox-Pirates specimen,
    event 15191702): six empty sections served over 35 linked markets and a
    complete, correctly-priced prop set. Games that also carry Kalshi markets
    populated normally, which is what kept this invisible.

    The fixtures below are the real production shapes, verbatim.
    """

    def _poly_market(self, *, id, name):
        return _make_market(
            id=id, name=name, external_id=f"0x{id:040x}",
            source="polymarket", sport_id=1, sport_category="baseball",
            category="game_prop", status="resolved",
        )

    @pytest.mark.asyncio
    async def test_polymarket_player_props_reach_the_player_props_section(self):
        """The whole point: a Polymarket-only game serves its props."""
        event = _make_event(
            sport_key="baseball_mlb",
            home_team_name="Pittsburgh Pirates",
            away_team_name="Boston Red Sox",
            status="closed",
        )
        markets = [
            self._poly_market(id=901, name="Adley Rutschman: Home Runs O/U 0.5"),
            self._poly_market(id=902, name="Bubba Chandler: Strikeouts O/U 4.5"),
            # A near-certain rung, kept in the fixture deliberately — see the
            # last assertion. Real Polymarket prop sets are full of these.
            self._poly_market(id=903, name="Jarren Duran: Home Runs O/U 1.5"),
        ]
        outcomes = [
            _make_outcome(id=9011, market_id=901, name="Over", probability=0.065),
            _make_outcome(id=9012, market_id=901, name="Under", probability=0.935),
            _make_outcome(id=9021, market_id=902, name="Over", probability=0.41),
            _make_outcome(id=9022, market_id=902, name="Under", probability=0.59),
            _make_outcome(id=9031, market_id=903, name="Over", probability=0.0055),
            _make_outcome(id=9032, market_id=903, name="Under", probability=0.9945),
        ]
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=markets),
            _make_result(all_rows=[]),
            _make_result(rows=[]),
            _make_result(rows=outcomes),
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        props = response["player_props"]
        assert props, "Polymarket player props must not vanish (#1976 §5)"

        # The LINE has to survive, read off the market name.
        by_market = {p["market_name"]: p for p in props if p["outcome_name"] == "Over"}
        assert by_market["Adley Rutschman: Home Runs O/U 0.5"]["threshold"] == 0.5
        assert by_market["Bubba Chandler: Strikeouts O/U 4.5"]["threshold"] == 4.5

        # #15366 row 2: when a binary O/U market already serves its Over leg on
        # the Over axis, its inverted Under twin is omitted rather than served
        # a second time.
        rutschman = [p for p in props if p["market_name"].startswith("Adley")]
        assert [p["outcome_name"] for p in rutschman] == ["Over"]
        assert rutschman[0]["_inverted"] is False
        assert rutschman[0]["over_probability"] == pytest.approx(0.065, abs=1e-6)

        # BOUNDS THE CLAIM, so nobody reads this fix as "the whole prop set
        # renders now". The pre-existing "boring prop" band (step 9,
        # 0.05 <= over <= 0.95) still drops near-certain rungs, and Polymarket
        # prop sets are mostly near-certain: on the 8/14 Sox-Pirates specimen
        # only 12 of 29 O/U sub-markets sit inside the band, and 7 of 25 on
        # Red Sox @ Diamondbacks (production, 2026-08-18). 12 rendered props
        # instead of an empty page is the actual win — not 29.
        assert not [p for p in props if p["market_name"].startswith("Jarren")], (
            "the 0.55% rung is filtered by the boring-prop band, not by the "
            "line-placement fix — if this starts passing, step 9 changed"
        )

    @pytest.mark.asyncio
    async def test_polymarket_game_total_keeps_its_line(self):
        """The same placement bug emptied genuine totals, not just props."""
        event = _make_event(
            sport_key="baseball_mlb",
            home_team_name="Cincinnati Reds",
            away_team_name="St. Louis Cardinals",
            status="live",
        )
        market = self._poly_market(
            id=903, name="St. Louis Cardinals vs. Cincinnati Reds: O/U 10.5",
        )
        outcomes = [
            _make_outcome(id=9031, market_id=903, name="Over", probability=0.42),
            _make_outcome(id=9032, market_id=903, name="Under", probability=0.58),
        ]
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _make_result(scalar=event),
            _make_result(),  # #3391 serve-fold sports read: nothing foldable, no candidate read
            # #2693 — `folded_event_ids`: the canonical's suppressed twins, so
            # the surviving card carries the prices the ghost was holding. This
            # list is a POSITIONAL contract with the query sequence, so the
            # lookup has to appear here even when it finds nothing.
            _make_result(rows=[]),
            _make_result(rows=[market]),
            _make_result(all_rows=[]),
            _make_result(rows=[]),
            _make_result(rows=outcomes),
            # #4970 — `load_latest_observed_at`, the newest priced observation per
            # outcome. Positional contract, so it appears even when empty.
            _make_result(all_rows=[]),
        ])

        response = await get_game_markets(event.id, db)

        assert response["totals"], "a Polymarket total must keep its line (#1976 §5)"
        assert {t["threshold"] for t in response["totals"]} == {10.5}
        # A matchup subject means the line belongs to the GAME — it must NOT be
        # rerouted to player_props by the new O/U player test.
        assert response["player_props"] == []

    # ---- the other direction: what must NOT move -------------------------
    #
    # A cap's guard tests assert BOTH directions (gotcha #43). The Kalshi games
    # populate today; a classifier widened to rescue Polymarket must not empty
    # them, so these pin the three shapes that sit closest to the new test.

    @pytest.mark.parametrize("name,expected", [
        # Genuine game totals — no person in the subject.
        ("Boston at Atlanta: Total Points", "game_total"),
        ("Yankees vs Red Sox: Total Runs O/U 8.5", "game_total"),
        ("St. Louis Cardinals vs. Cincinnati Reds: O/U 10.5", "game_total"),
        # Team stat totals — the stat is the whole predicate.
        ("Team Total Points", "team_total"),
        ("Yankees at Red Sox: Total Runs", "game_total"),
        # The Polymarket player shape itself.
        ("Adley Rutschman: Home Runs O/U 0.5", "player_prop"),
        ("Jarren Duran: Home Runs O/U 1.5", "player_prop"),
        ("Bubba Chandler: Strikeouts O/U 4.5", "player_prop"),
        # A Polymarket EVENT parent is not a prop market — its outcomes are the
        # settled 0/1 snapshot of lines the sub-markets already carry.
        ("Boston Red Sox vs. Pittsburgh Pirates - Player Props", "other"),
    ])
    def test_neighbouring_shapes_are_unmoved(self, name, expected):
        assert _classify_game_market(name) == expected


class TestBaseballPace8443:
    """#8443: "bOTtom 4th" was read as overtime (fraction 1.0, projection = runs
    scored) and no top half was parsed at all. Specimen `/events/15318166`, Mets
    @ Rangers, Bottom 4th, 2-1: the Runs map said "Projected 3"."""

    def test_the_specimen_bottom_4th_projects_more_runs(self):
        pace = _estimate_game_pace(2, 1, "Bottom 4th", "0:00", "baseball_mlb")
        assert pace is not None
        assert pace["fraction_elapsed"] == pytest.approx(21 / 54, abs=0.001)
        assert pace["projected_total"] > 3

    def test_a_top_half_now_serves_a_pace(self):
        pace = _estimate_game_pace(2, 1, "Top 4th", None, "baseball_mlb")
        assert pace is not None and pace["fraction_elapsed"] == pytest.approx(18 / 54, abs=0.001)

    def test_middle_and_end_states(self):
        assert _estimate_game_pace(2, 1, "Middle 4th", None, "baseball_mlb")["fraction_elapsed"] == pytest.approx(21 / 54, abs=0.001)
        assert _estimate_game_pace(2, 1, "End 4th", None, "baseball_mlb")["fraction_elapsed"] == pytest.approx(24 / 54, abs=0.001)

    def test_top_first_serves_no_projection(self):
        assert _estimate_game_pace(0, 0, "Top 1st", None, "baseball_mlb") is None

    def test_extra_innings_cap_at_the_whole_game(self):
        pace = _estimate_game_pace(4, 4, "End 11th", None, "baseball_mlb")
        assert pace["fraction_elapsed"] == 1.0 and pace["projected_total"] == 8

    def test_a_final_still_serves_no_pace(self):
        assert _estimate_game_pace(5, 3, "Final", "0:00", "baseball_mlb") is None
        assert _estimate_game_pace(5, 3, "Final/10", "0:00", "baseball_mlb") is None


class TestOvertimeIsAWord8443:
    def test_overtime_spellings_still_read_as_the_whole_game(self):
        for period, sport in (("OT", "icehockey_nhl"), ("2OT", "basketball_nba"),
                              ("Overtime", "americanfootball_nfl"), ("Shootout", "icehockey_nhl")):
            pace = _estimate_game_pace(3, 2, period, None, sport)
            assert pace is not None and pace["fraction_elapsed"] == 1.0, period

    def test_the_4th_quarter_control_is_unchanged(self):
        pace = _estimate_game_pace(20, 17, "4th Quarter", "7:30", "americanfootball_nfl")
        assert pace["fraction_elapsed"] == pytest.approx(52.5 / 60, abs=0.001)
