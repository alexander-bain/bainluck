"""Item 8 regression tests: team lines are not filed under Player Props."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.dependencies.auth import get_optional_user
from app.services.database import get_db, get_db_rw
from app.utils.game_nuggets import rank_game_nuggets


def _make_event(
    *,
    event_id: int,
    home_team: str,
    away_team: str,
    sport_key: str,
    status: str = "live",
    now: datetime,
):
    event = MagicMock()
    event.id = event_id
    event.external_id = f"ext-{event_id}"
    event.home_team_name = home_team
    event.away_team_name = away_team
    event.status = status
    event.sport_key = sport_key
    event.sport_id = 1
    event.sport = MagicMock()
    event.sport.key = sport_key
    event.sport.name = "Football"
    event.commence_time = now - timedelta(hours=1)
    event.completed_at = (now - timedelta(minutes=15)) if status == "completed" else None
    event.home_score = 24
    event.away_score = 21
    event.win_probability_sources = {"betting": {"value": 0.58, "home_probability": 0.58}}
    event.current_home_probability = 0.58
    event.current_away_probability = 0.42
    event.espn_game_id = None
    event.espn_id = f"espn-{event_id}"
    event.espn_data = None
    event.espn_win_prob_home = 0.56
    event.game_clock = "4:12" if status == "live" else None
    event.period = "4th Quarter" if status == "live" else "Final"
    event.broadcast_info = "FOX"
    event.event_tags = []
    event.pulse_score = None
    event.pulse_label = None
    event.excite_index = None
    event.raw_ei = None
    event.ei_metadata = None
    event.home_team_id = None
    event.away_team_id = None
    event.llm_gender = None
    event.llm_level = "professional"
    event.llm_league = "NFL"
    event.llm_importance = "regular"
    event.opening_home_probability = 0.55
    event.opening_away_probability = 0.45
    event.opening_favorite = home_team
    event.opening_home_spread = -3.0
    event.opening_over_under = 47.5
    event.box_score_data = None
    return event


def _make_market(
    *,
    market_id: int,
    name: str,
    event_id: int,
    source: str = "kalshi",
    status: str = "open",
    now: datetime,
):
    market = MagicMock()
    market.id = market_id
    market.name = name
    market.source = source
    market.status = status
    market.llm_sport_category = "football"
    market.market_tier = 2
    market.category = "game_prop"
    market.event_id = event_id
    market.sport_id = 1
    market.volume_24h = 5000.0
    market.commence_time = now - timedelta(hours=1)
    market.resolution_date = None
    market.image_url = None
    market.hook_description = None
    market.external_id = f"{source}-{market_id}"
    market.canonical_market_key = None
    market.outcome_count = 4
    market.group_id = None
    market.group_type = None
    market.market_type = None
    market.market_metadata = None
    return market


def _make_outcome(
    *,
    outcome_id: int,
    market_id: int,
    name: str,
    probability: float,
    now: datetime,
    opening_probability: float | None = None,
    is_winner: bool | None = None,
    resolution_source: str | None = None,
):
    outcome = MagicMock()
    outcome.id = outcome_id
    outcome.market_id = market_id
    outcome.name = name
    outcome.probability = probability
    outcome.current_probability = probability
    outcome.opening_probability = (
        opening_probability if opening_probability is not None else round(max(0.02, probability - 0.03), 4)
    )
    outcome.is_winner = is_winner
    outcome.resolution_source = resolution_source
    outcome.updated_at = now - timedelta(minutes=2)
    outcome.created_at = now - timedelta(hours=4)
    return outcome


def _make_session(event, markets, outcomes):
    session = AsyncMock()

    def _scalar(data):
        res = MagicMock()
        res.scalar_one_or_none.return_value = data
        res.scalars.return_value.all.return_value = [data] if data else []
        res.scalars.return_value.first.return_value = data
        res.fetchall.return_value = []
        res.all.return_value = []
        res.first.return_value = None
        return res

    def _list(data):
        res = MagicMock()
        res.scalars.return_value.all.return_value = data
        res.scalars.return_value.first.return_value = data[0] if data else None
        res.scalar_one_or_none.return_value = len(data)
        res.scalar.return_value = len(data)
        res.fetchall.return_value = data
        res.all.return_value = [(r,) for r in data]
        res.first.return_value = (data[0],) if data else None
        return res

    empty = _list([])

    async def _execute(stmt, *args, **kwargs):
        stmt_str = str(stmt).lower() if hasattr(stmt, "__str__") else ""
        if "odds_snapshots" in stmt_str:
            return empty
        if "events" in stmt_str:
            return _scalar(event)
        if "futures_outcomes" in stmt_str:
            return _list(outcomes)
        if "futures_markets" in stmt_str:
            return _list(markets)
        return empty

    session.execute = AsyncMock(side_effect=_execute)
    return session


async def _fetch_game_markets(event, markets, outcomes):
    from app.main import app
    from app.routes.events import _event_detail_cache, _game_markets_cache

    _event_detail_cache.clear()
    _game_markets_cache.clear()
    session = _make_session(event, markets, outcomes)

    async def _mock_get_db():
        yield session

    async def _mock_user():
        return None

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _mock_user
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get(f"/api/events/{event.id}/game-markets")
    finally:
        _game_markets_cache.clear()
        app.dependency_overrides.clear()

    assert resp.status_code == 200, resp.text
    return resp.json()


class TestTeamLinesOutOfPlayerProps:
    @pytest.mark.parametrize("status", ["live", "completed"])
    async def test_michigan_ohio_st_team_lines_leave_player_props_and_keep_team_totals_and_players(
        self,
        status: str,
    ):
        now = datetime.now(timezone.utc)
        settled = status == "completed"
        event = _make_event(
            event_id=14792841,
            home_team="Ohio St.",
            away_team="Michigan",
            sport_key="americanfootball_ncaaf",
            status=status,
            now=now,
        )
        m_status = "resolved" if settled else "open"
        markets = [
            _make_market(
                market_id=101,
                name="Michigan vs Ohio St.: Team Receiving Touchdowns",
                event_id=14792841,
                status=m_status,
                now=now,
            ),
            _make_market(
                market_id=102,
                name="Michigan vs Ohio St.: Team Receiving Yards",
                event_id=14792841,
                status=m_status,
                now=now,
            ),
            _make_market(
                market_id=103,
                name="Michigan vs Ohio St.: Team Rushing Yards",
                event_id=14792841,
                status=m_status,
                now=now,
            ),
            _make_market(
                market_id=104,
                name="Michigan vs Ohio St.: Team Total",
                event_id=14792841,
                status=m_status,
                now=now,
            ),
            _make_market(
                market_id=105,
                name="Michigan at Ohio St.: C.J. Stroud Rushing Yards",
                event_id=14792841,
                status=m_status,
                now=now,
            ),
        ]
        outcomes = [
            _make_outcome(
                outcome_id=1001,
                market_id=101,
                name="Michigan: 1.5+",
                probability=1.0 if settled else 0.44,
                is_winner=True if settled else None,
                resolution_source="kalshi" if settled else None,
                now=now,
            ),
            _make_outcome(
                outcome_id=1002,
                market_id=102,
                name="Ohio St.: 225.5+",
                probability=0.0 if settled else 0.51,
                is_winner=False if settled else None,
                resolution_source="kalshi" if settled else None,
                now=now,
            ),
            _make_outcome(
                outcome_id=1007,
                market_id=102,
                name="Ohio St.: 175.5+",
                probability=1.0 if settled else 0.71,
                is_winner=True if settled else None,
                resolution_source="kalshi" if settled else None,
                now=now,
            ),
            _make_outcome(
                outcome_id=1003,
                market_id=103,
                name="Michigan: 165.5+",
                probability=1.0 if settled else 0.47,
                is_winner=True if settled else None,
                resolution_source="kalshi" if settled else None,
                now=now,
            ),
            _make_outcome(
                outcome_id=1004,
                market_id=104,
                name="Michigan over 20.5 points scored",
                probability=1.0 if settled else 0.55,
                is_winner=True if settled else None,
                resolution_source="kalshi" if settled else None,
                now=now,
            ),
            _make_outcome(
                outcome_id=1005,
                market_id=105,
                name="C.J. Stroud: 15+",
                probability=0.0 if settled else 0.49,
                is_winner=False if settled else None,
                resolution_source="kalshi" if settled else None,
                now=now,
            ),
            _make_outcome(
                outcome_id=1006,
                market_id=105,
                name="C.J. Stroud: 10+",
                probability=1.0 if settled else 0.72,
                is_winner=True if settled else None,
                resolution_source="kalshi" if settled else None,
                now=now,
            ),
        ]

        body = await _fetch_game_markets(event, markets, outcomes)

        prop_markets = [p["market_name"] for p in body["player_props"]]
        assert set(prop_markets) == {"Michigan at Ohio St.: C.J. Stroud Rushing Yards"}
        expected_outcomes = (
            {"C.J. Stroud: 10+"} if settled else {"C.J. Stroud: 10+", "C.J. Stroud: 15+"}
        )
        assert {p["outcome_name"] for p in body["player_props"]} == expected_outcomes

        script_text = " ".join(
            f"{s.get('market_name', '')} {s.get('outcome_name', '')}"
            for s in body.get("props_script", [])
        )
        assert "Team Receiving" not in script_text
        assert "Team Rushing" not in script_text

        team_total_markets = [t["market_name"] for t in body["team_totals"]]
        assert team_total_markets == ["Michigan vs Ohio St.: Team Total"]

        other_markets = [o["market_name"] for o in body["other"]]
        assert "Michigan vs Ohio St.: Team Receiving Touchdowns" in other_markets
        assert "Michigan vs Ohio St.: Team Receiving Yards" in other_markets
        assert "Michigan vs Ohio St.: Team Rushing Yards" in other_markets
        assert "Michigan vs Ohio St.: Team Total" not in other_markets
        if settled:
            rushing = next(
                o for o in body["other"]
                if o["market_name"] == "Michigan vs Ohio St.: Team Rushing Yards"
            )
            assert rushing["is_winner"] is True
            assert rushing["probability"] == 1.0

    async def test_saints_bengals_team_field_goals_and_dst_stay_out_of_player_props(self):
        now = datetime.now(timezone.utc)
        event = _make_event(
            event_id=15176004,
            home_team="New Orleans Saints",
            away_team="Cincinnati Bengals",
            sport_key="americanfootball_nfl",
            status="live",
            now=now,
        )
        markets = [
            _make_market(
                market_id=201,
                name="New Orleans vs Cincinnati: Team Field Goals",
                event_id=15176004,
                now=now,
            ),
            _make_market(
                market_id=202,
                name="Cincinnati at New Orleans: NO Saints D/ST Touchdowns",
                event_id=15176004,
                now=now,
            ),
            _make_market(
                market_id=203,
                name="Cincinnati at New Orleans: CIN Bengals D/ST",
                event_id=15176004,
                now=now,
            ),
            _make_market(
                market_id=204,
                name="Cincinnati at New Orleans: Joe Burrow Passing Yards",
                event_id=15176004,
                now=now,
            ),
            _make_market(
                market_id=205,
                name="Buffalo at Miami: Josh Allen Rushing Yards",
                event_id=15176004,
                now=now,
            ),
        ]
        outcomes = [
            _make_outcome(
                outcome_id=2001,
                market_id=201,
                name="New Orleans: 1.5+",
                probability=0.55,
                now=now,
            ),
            _make_outcome(
                outcome_id=2002,
                market_id=201,
                name="Cincinnati: 1.5+",
                probability=0.53,
                now=now,
            ),
            _make_outcome(
                outcome_id=2003,
                market_id=202,
                name="NO Saints D/ST: 0.5+",
                probability=0.14,
                now=now,
            ),
            _make_outcome(
                outcome_id=2004,
                market_id=203,
                name="CIN Bengals D/ST: Fantasy Points O/U 5.5",
                probability=0.46,
                now=now,
            ),
            _make_outcome(
                outcome_id=2005,
                market_id=204,
                name="Joe Burrow: 250+",
                probability=0.58,
                now=now,
            ),
            _make_outcome(
                outcome_id=2006,
                market_id=205,
                name="Josh Allen: 35+",
                probability=0.52,
                now=now,
            ),
        ]

        body = await _fetch_game_markets(event, markets, outcomes)

        prop_names = {p["outcome_name"] for p in body["player_props"]}
        assert prop_names == {"Joe Burrow: 250+", "Josh Allen: 35+"}

        script_outcomes = {s.get("outcome_name") for s in body.get("props_script", [])}
        assert all("D/ST" not in str(n) for n in script_outcomes)
        assert "New Orleans: 1.5+" not in script_outcomes

        other_pairs = {(o["market_name"], o["outcome_name"]) for o in body["other"]}
        assert ("New Orleans vs Cincinnati: Team Field Goals", "New Orleans: 1.5+") in other_pairs
        assert ("New Orleans vs Cincinnati: Team Field Goals", "Cincinnati: 1.5+") in other_pairs
        assert ("Cincinnati at New Orleans: NO Saints D/ST Touchdowns", "NO Saints D/ST: 0.5+") in other_pairs
        assert (
            "Cincinnati at New Orleans: CIN Bengals D/ST",
            "CIN Bengals D/ST: Fantasy Points O/U 5.5",
        ) in other_pairs

    def test_game_nuggets_keeps_team_stat_ladders_from_other_as_teams_and_drops_dst_from_oddities(self):
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        fresh = (now - timedelta(minutes=1)).isoformat()

        res = rank_game_nuggets(
            event_info={
                "event_id": 14792841,
                "home_team": "Ohio St.",
                "away_team": "Michigan",
                "sport": "americanfootball_ncaaf",
                "status": "scheduled",
                "commence_time": (now + timedelta(hours=2)).isoformat(),
            },
            game_markets={
                "player_props": [],
                "other": [
                    {
                        "_market_id": 801,
                        "market_name": "Michigan vs Ohio St.: Team Rushing Yards",
                        "outcome_name": "Michigan: 150+",
                        "probability": 0.62,
                        "observed_at": fresh,
                    },
                    {
                        "_market_id": 802,
                        "market_name": "Michigan vs Ohio St.: Team Rushing Yards",
                        "outcome_name": "Michigan: 175+",
                        "probability": 0.44,
                        "observed_at": fresh,
                    },
                    {
                        "_market_id": 803,
                        "market_name": "Cincinnati at New Orleans: CIN Bengals D/ST",
                        "outcome_name": "CIN Bengals D/ST: Fantasy Points O/U 5.5",
                        "probability": 0.46,
                        "observed_at": fresh,
                    },
                ],
            },
            related_futures={},
            team_progression={},
            now=now,
        )

        nuggets = res["nuggets"]
        assert any(
            n.get("kind") == "teams" and "Michigan" in n.get("claim", "")
            for n in nuggets
        )
        assert not any(n.get("kind") == "players" for n in nuggets)
        assert not any("D/ST" in str(n) for n in nuggets)
        assert not any(n.get("kind") == "oddities" for n in nuggets)

    async def test_15176004_real_shapes_defense_rule_rescues_zero_prob_and_team_total_control(self):
        from app.routes.events import _classify_game_market, _PLAYER_OUTCOME_RE, _PLAYER_PROP_RE, _is_team_stat_line

        # Unified defense rule check: D/ST stat lines & D/ST markets are team lines,
        # while a D/ST contender inside a one-winner field (1st Touchdown) is NOT.
        assert _is_team_stat_line("New Orleans vs Cincinnati: D/ST Touchdown", "D/ST touchdown") is True
        assert _is_team_stat_line("New Orleans Saints vs Cincinnati Bengals: Touchdowns", "CIN Bengals D/ST: 1+") is True
        assert _is_team_stat_line("New Orleans vs Cincinnati: Fantasy Points", "NO Saints D/ST: Over 3.7") is True
        assert _is_team_stat_line("New Orleans vs Cincinnati: 1st Touchdown", "CIN Bengals D/ST") is False
        assert _is_team_stat_line("New Orleans vs Cincinnati: Team Total", "Cincinnati: 21+") is False

        # Precondition assertions ensuring each rescue branch in _build_game_markets is hit.
        assert _classify_game_market("New Orleans vs Cincinnati: Team First Downs") == "other"
        assert _PLAYER_OUTCOME_RE.match("New Orleans: 15+")
        assert _classify_game_market("New Orleans vs Cincinnati: Both Teams to Score D/ST Touchdowns") == "btts"
        assert not _PLAYER_OUTCOME_RE.match("Yes")
        assert _PLAYER_PROP_RE.search("New Orleans vs Cincinnati: Both Teams to Score D/ST Touchdowns")

        now = datetime.now(timezone.utc)
        event = _make_event(
            event_id=15176004,
            home_team="New Orleans Saints",
            away_team="Cincinnati Bengals",
            sport_key="americanfootball_nfl",
            status="live",
            now=now,
        )
        markets = [
            _make_market(market_id=301, name="New Orleans vs Cincinnati: Team Field Goals", event_id=15176004, now=now),
            _make_market(market_id=302, name="New Orleans Saints vs Cincinnati Bengals: Touchdowns", event_id=15176004, now=now),
            _make_market(market_id=303, name="New Orleans vs Cincinnati: Fantasy Points", event_id=15176004, now=now),
            _make_market(market_id=304, name="New Orleans vs Cincinnati: 1st Touchdown", event_id=15176004, now=now),
            _make_market(market_id=305, name="New Orleans vs Cincinnati: D/ST Touchdown", event_id=15176004, now=now),
            # Control: Team Total stays in team_totals[], even with subject: threshold outcome.
            _make_market(market_id=306, name="New Orleans vs Cincinnati: Team Total", event_id=15176004, now=now),
            _make_market(market_id=307, name="Bengals Team Total: O/U 16.5", event_id=15176004, now=now),
            # Rescue 1 (_PLAYER_OUTCOME_RE in `other` branch).
            _make_market(market_id=308, name="New Orleans vs Cincinnati: Team First Downs", event_id=15176004, now=now),
            # Rescue 2 (_PLAYER_PROP_RE in `else` branch).
            _make_market(market_id=309, name="New Orleans vs Cincinnati: Both Teams to Score D/ST Touchdowns", event_id=15176004, now=now),
        ]
        outcomes = [
            _make_outcome(outcome_id=3001, market_id=301, name="Cincinnati: 1+", probability=0.68, now=now),
            _make_outcome(outcome_id=3002, market_id=301, name="Cincinnati: 4+", probability=0.0, now=now),
            _make_outcome(outcome_id=3003, market_id=302, name="CIN Bengals D/ST: 1+", probability=0.22, now=now),
            _make_outcome(outcome_id=3004, market_id=302, name="Drew Sample: 1+", probability=0.21, now=now),
            _make_outcome(outcome_id=3005, market_id=303, name="NO Saints D/ST: Over 3.7", probability=0.505, now=now),
            _make_outcome(outcome_id=3006, market_id=303, name="CIN Bengals D/ST: Over 8.4", probability=0.395, now=now),
            _make_outcome(outcome_id=3007, market_id=303, name="Joe Burrow: Over 23.6", probability=0.52, now=now),
            _make_outcome(outcome_id=3008, market_id=304, name="Ja'Marr Chase", probability=0.155, now=now),
            _make_outcome(outcome_id=3009, market_id=304, name="CIN Bengals D/ST", probability=0.03, now=now),
            _make_outcome(outcome_id=3010, market_id=305, name="D/ST touchdown", probability=0.225, now=now),
            _make_outcome(outcome_id=3011, market_id=306, name="Cincinnati: 21+", probability=0.56, now=now),
            _make_outcome(outcome_id=3012, market_id=306, name="Cincinnati over 14.5 points", probability=0.77, now=now),
            _make_outcome(outcome_id=3013, market_id=307, name="Over", probability=0.54, now=now),
            _make_outcome(outcome_id=3014, market_id=308, name="New Orleans: 15+", probability=0.61, now=now),
            _make_outcome(outcome_id=3015, market_id=309, name="Yes", probability=0.04, now=now),
        ]

        body = await _fetch_game_markets(event, markets, outcomes)

        prop_names = {p["outcome_name"] for p in body["player_props"]}
        assert prop_names == {"Drew Sample: 1+", "Joe Burrow: Over 23.6", "Cincinnati: 21+"}
        assert "Cincinnati: 1+" not in prop_names
        assert "Cincinnati: 4+" not in prop_names
        assert "NO Saints D/ST: Over 3.7" not in prop_names
        assert "CIN Bengals D/ST: Over 8.4" not in prop_names
        assert "CIN Bengals D/ST: 1+" not in prop_names
        assert "New Orleans: 15+" not in prop_names
        assert all(p["market_name"] != "New Orleans vs Cincinnati: Both Teams to Score D/ST Touchdowns" for p in body["player_props"])

        # Control: Team Total stays out of other[] and remains in team_totals[].
        team_total_markets = {t["market_name"] for t in body["team_totals"]}
        assert "New Orleans vs Cincinnati: Team Total" in team_total_markets
        assert "Bengals Team Total: O/U 16.5" in team_total_markets

        other_by_pair = {(o["market_name"], o["outcome_name"]): o for o in body["other"]}
        assert "New Orleans vs Cincinnati: Team Total" not in {m for m, _ in other_by_pair}
        assert "Bengals Team Total: O/U 16.5" not in {m for m, _ in other_by_pair}

        # Real shapes moved cleanly to other[], and 0% keeps numeric 0.0 (never None).
        assert ("New Orleans vs Cincinnati: Team Field Goals", "Cincinnati: 1+") in other_by_pair
        zero_row = other_by_pair[("New Orleans vs Cincinnati: Team Field Goals", "Cincinnati: 4+")]
        assert zero_row["probability"] == 0.0
        assert ("New Orleans Saints vs Cincinnati Bengals: Touchdowns", "CIN Bengals D/ST: 1+") in other_by_pair
        assert ("New Orleans vs Cincinnati: Fantasy Points", "NO Saints D/ST: Over 3.7") in other_by_pair
        assert ("New Orleans vs Cincinnati: Fantasy Points", "CIN Bengals D/ST: Over 8.4") in other_by_pair
        assert ("New Orleans vs Cincinnati: 1st Touchdown", "CIN Bengals D/ST") in other_by_pair
        assert ("New Orleans vs Cincinnati: D/ST Touchdown", "D/ST touchdown") in other_by_pair
        assert ("New Orleans vs Cincinnati: Team First Downs", "New Orleans: 15+") in other_by_pair

    def test_game_nuggets_excludes_extreme_team_and_dst_stat_oddities(self):
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        fresh = (now - timedelta(minutes=1)).isoformat()

        res = rank_game_nuggets(
            event_info={
                "event_id": 15176004,
                "home_team": "New Orleans Saints",
                "away_team": "Cincinnati Bengals",
                "sport": "americanfootball_nfl",
                "status": "scheduled",
                "commence_time": (now + timedelta(hours=2)).isoformat(),
            },
            game_markets={
                "player_props": [],
                "other": [
                    {
                        "_market_id": 901,
                        "market_name": "New Orleans vs Cincinnati: Team Receiving Touchdowns",
                        "outcome_name": "Cincinnati",
                        "probability": 0.44,
                        "observed_at": fresh,
                    },
                    {
                        "_market_id": 902,
                        "market_name": "New Orleans vs Cincinnati: Team Safety",
                        "outcome_name": "Yes",
                        "probability": 0.12,
                        "observed_at": fresh,
                    },
                    {
                        "_market_id": 903,
                        "market_name": "New Orleans vs Cincinnati: Fantasy Points",
                        "outcome_name": "CIN Bengals D/ST: Over 8.4",
                        "probability": 0.94,
                        "observed_at": fresh,
                    },
                    {
                        "_market_id": 904,
                        "market_name": "New Orleans vs Cincinnati: 1st Touchdown",
                        "outcome_name": "Ja'Marr Chase",
                        "probability": 0.155,
                        "observed_at": fresh,
                    },
                ],
            },
            related_futures={},
            team_progression={},
            now=now,
        )

        oddities = [n for n in res["nuggets"] if n.get("kind") == "oddities"]
        claims = [str(n.get("claim", "")) for n in oddities]
        assert claims == ["Ja'Marr Chase scores the first touchdown"], claims
        assert not any("Cincinnati scores" in c or "safety" in c.lower() for c in claims)

    async def test_second_rescue_band_admitted_dst_stays_out_of_player_props(self):
        """Fault 1 (#13973): events.py second rescue `and not _is_team_stat_line(...)`."""
        now = datetime.now(timezone.utc)
        event = _make_event(
            event_id=15176004,
            home_team="New Orleans Saints",
            away_team="Cincinnati Bengals",
            sport_key="americanfootball_nfl",
            status="live",
            now=now,
        )
        markets = [
            _make_market(
                market_id=401,
                name="New Orleans vs Cincinnati: Both Teams to Score D/ST Touchdowns",
                event_id=15176004,
                now=now,
            ),
        ]
        # 0.28 sits cleanly inside Step 9's [0.05, 0.95] band, so only the second
        # rescue's `_is_team_stat_line` guard keeps this market out of `player_props`.
        outcomes = [
            _make_outcome(outcome_id=4001, market_id=401, name="Yes", probability=0.28, now=now),
        ]

        body = await _fetch_game_markets(event, markets, outcomes)
        assert body["player_props"] == []
        assert any(
            o.get("_market_id") == 401
            and o["market_name"] == "Both teams to score"
            and o["outcome_name"] == "Yes"
            for o in body["other"]
        )

    async def test_team_total_classified_team_stat_line_keeps_exact_zero_probability(self):
        """Fault 2 (#13973): `preserve_zero_prob=True` in the `team_total` branch."""
        from app.routes.events import _classify_game_market, _is_team_stat_line, _leg_names_its_own_subject

        mname = "New Orleans vs Cincinnati: Team Field Goals Total"
        oname = "Cincinnati: 4+"
        assert _classify_game_market(mname) == "team_total"
        assert _leg_names_its_own_subject(oname)
        assert _is_team_stat_line(mname, oname) is True

        now = datetime.now(timezone.utc)
        event = _make_event(
            event_id=15176004,
            home_team="New Orleans Saints",
            away_team="Cincinnati Bengals",
            sport_key="americanfootball_nfl",
            status="live",
            now=now,
        )
        markets = [_make_market(market_id=402, name=mname, event_id=15176004, now=now)]
        outcomes = [
            _make_outcome(outcome_id=40020, market_id=402, name="Cincinnati: 1+", probability=0.68, now=now),
            _make_outcome(outcome_id=4002, market_id=402, name=oname, probability=0.0, now=now),
        ]

        body = await _fetch_game_markets(event, markets, outcomes)
        assert body["player_props"] == []
        matched = [
            o for o in body["other"] if o["market_name"] == mname and o["outcome_name"] == oname
        ]
        assert len(matched) == 1
        assert matched[0]["probability"] == 0.0

    async def test_wider_team_total_exclusion_keeps_all_points_total_shapes_out_of_other(self):
        """Fault 3 (#13973): server's `_TEAM_POINTS_TOTAL_SUFFIX_RE` exclusion."""
        from app.routes.events import _is_team_stat_line

        for title, outcome in [
            ("New Orleans vs Cincinnati: Team Total O/U 24.5", "Over"),
            ("New Orleans vs Cincinnati: Team Total: Saints", "Over 20.5"),
            ("New Orleans vs Cincinnati: Team Total (Bengals)", "Over 24.5"),
            ("New Orleans vs Cincinnati: Team Points O/U 21.5", "Over"),
            ("New Orleans vs Cincinnati: Team Score - Over 20.5", "Yes"),
        ]:
            assert _is_team_stat_line(title, outcome) is False, title

        now = datetime.now(timezone.utc)
        event = _make_event(
            event_id=15176004,
            home_team="New Orleans Saints",
            away_team="Cincinnati Bengals",
            sport_key="americanfootball_nfl",
            status="live",
            now=now,
        )
        markets = [
            _make_market(market_id=403, name="New Orleans vs Cincinnati: Team Total O/U 24.5", event_id=15176004, now=now),
            _make_market(market_id=404, name="New Orleans vs Cincinnati: Team Total: Saints", event_id=15176004, now=now),
        ]
        outcomes = [
            _make_outcome(outcome_id=4003, market_id=403, name="Cincinnati: Over 24.5", probability=0.52, now=now),
            _make_outcome(outcome_id=4004, market_id=404, name="Over 20.5", probability=0.49, now=now),
        ]

        body = await _fetch_game_markets(event, markets, outcomes)
        team_total_names = {t["market_name"] for t in body["team_totals"]}
        assert "New Orleans vs Cincinnati: Team Total O/U 24.5" in team_total_names
        assert "New Orleans vs Cincinnati: Team Total: Saints" in team_total_names
        other_names = {o["market_name"] for o in body["other"]}
        assert "New Orleans vs Cincinnati: Team Total O/U 24.5" not in other_names
        assert "New Orleans vs Cincinnati: Team Total: Saints" not in other_names

    def test_game_nuggets_bare_defense_contender_is_not_treated_as_dst_row(self):
        """Fault 4 (#13973): `_is_dst_other_row` in `game_nuggets.py` skips stat D/ST only."""
        now = datetime(2027, 6, 15, 12, 0, tzinfo=timezone.utc)
        fresh = (now - timedelta(minutes=1)).isoformat()
        event_info = {
            "event_id": 15176004,
            "home_team": "New Orleans Saints",
            "away_team": "Cincinnati Bengals",
            "sport": "americanfootball_nfl",
            "status": "scheduled",
            "commence_time": (now + timedelta(hours=2)).isoformat(),
        }

        bare_res = rank_game_nuggets(
            event_info=event_info,
            game_markets={
                "player_props": [],
                "other": [
                    {
                        "_market_id": 910,
                        "market_name": "New Orleans vs Cincinnati: 1st Touchdown",
                        "outcome_name": "CIN Bengals D/ST",
                        "probability": 0.14,
                        "observed_at": fresh,
                    }
                ],
            },
            related_futures={},
            team_progression={},
            now=now,
        )
        # Bare defense contender is NOT intercepted by `_is_dst_other_row`; it
        # reaches `_plain_oddity_claim`, which drops D/ST scorer claims as unreadable.
        assert bare_res["excluded_counts"].get("unreadable_claim", 0) == 1

        stat_res = rank_game_nuggets(
            event_info=event_info,
            game_markets={
                "player_props": [],
                "other": [
                    {
                        "_market_id": 911,
                        "market_name": "New Orleans vs Cincinnati: Fantasy Points",
                        "outcome_name": "CIN Bengals D/ST: Over 8.4",
                        "probability": 0.44,
                        "observed_at": fresh,
                    },
                    {
                        "_market_id": 912,
                        "market_name": "New Orleans vs Cincinnati: D/ST Touchdown",
                        "outcome_name": "Yes",
                        "probability": 0.20,
                        "observed_at": fresh,
                    },
                ],
            },
            related_futures={},
            team_progression={},
            now=now,
        )
        assert stat_res["excluded_counts"].get("unreadable_claim", 0) == 0
