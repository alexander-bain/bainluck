"""#16422 (Call 578) — MLB playoff grid season rollover and stale-cache guards.

Four invariants tested strictly offline with invented inputs:
1. Rollover: MLB rolls from "2026" (pre-November) to "2027" (Nov+) via
   `season_windows.season_string("mlb", now)`, keeping the reader-facing grid
   name aligned and keeping non-MLB leagues on `config.season_pattern`.
2. Empty refresh protects last usable result: when `get_playoff_grid` returns
   an unusable/empty payload, `get_playoff_grid_cached` skips writing BOTH
   `cache_key` and `cache_key:stale` (never clobbering last-good), while still
   returning the empty payload so the Grid Sentinel stays truthful.
3. Distinct season protection: cached fresh or `:stale` payloads carrying a
   different `season` (e.g. `"2026"` after rollover to `"2027"`) are rejected
   on read, on cache-miss fallback, on timeout degradation, and on SQLSTATE
   57014 DB-cancel degradation — never serving the finished season's odds.
4. Four expected offseason omissions & grid alarm intact: `grid_sentinel`
   still classifies an empty MLB offseason payload as `real=1` (`grid_empty`,
   `critical`, `seasonal_ok=False`, fingerprint `655b9f1d5e2a`) with the four
   missing columns (`championship`, `division`, `make_playoffs`, `pennant`)
   explained by offseason; a populated offseason championship grid passes green.
"""

import asyncio
import importlib
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.config.league_configs import (
    MLB_CONFIG,
    NBA_CONFIG,
    NFL_CONFIG,
    WNCAA_BASKETBALL_CONFIG,
)
from app.routes import events as ev
from app.routes.playoffs import (
    GRID_FAILURE_DB_CANCELED,
    _effective_grid_name,
    _effective_grid_season,
    _extract_season_max_year,
    _get_team_progression_for_event_uncached,
    _grid_payload_matches_season,
    _is_future_season_market,
    _is_past_season_market,
    _serve_grid_degraded,
    get_playoff_grid_cached,
    list_leagues,
)
from app.utils import season_windows

grid_sentinel = importlib.import_module("app.tasks.grid_sentinel")

MLB_KEY = "bainluck:category:playoffs:mlb"
MLB_STALE_KEY = f"{MLB_KEY}:stale"

BEFORE_ROLLOVER = datetime(2026, 10, 15, 12, 0, 0, tzinfo=timezone.utc)
ROLLOVER_DAY = datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc)
OFFSEASON_DAY = datetime(2026, 12, 23, 7, 28, 47, tzinfo=timezone.utc)

INVENTED_2027_MLB_FUTURES = [
    "2027 World Series",
    "2027 MLB Champion",
    "2027 AL Pennant",
    "2027 NL West",
    "2027 MLB Make Playoffs",
]


@pytest.fixture(autouse=True)
def _freeze_mlb_offseason_clock(monkeypatch):
    """Pin `season_windows._now` to an offseason moment for deterministic tests."""
    monkeypatch.setattr(season_windows, "_now", lambda now=None: now or OFFSEASON_DAY)
    ev._STALE_REFRESH_INFLIGHT.discard("playoff_grid:mlb")
    yield
    ev._STALE_REFRESH_INFLIGHT.discard("playoff_grid:mlb")


def _redis_mock(values: dict[str, str]):
    rc = MagicMock()
    rc.writes = []

    async def _get(key):
        return values.get(key)

    async def _set(key, value, ex=None):
        rc.writes.append((key, value, ex))

    rc.get = AsyncMock(side_effect=_get)
    rc.set = AsyncMock(side_effect=_set)
    rc.aclose = AsyncMock()
    return rc


class TestMlbSeasonRollover:
    def test_pre_november_stays_on_2026(self):
        season = _effective_grid_season(MLB_CONFIG, now=BEFORE_ROLLOVER)
        assert season == "2026"
        assert _effective_grid_name(MLB_CONFIG, season) == "MLB Playoffs 2026"
        max_year = _extract_season_max_year(season)
        assert max_year == 2026
        assert _is_future_season_market("2026 World Series", max_year) is False
        assert _is_past_season_market("2026 World Series", max_year) is False
        assert _is_future_season_market("2027 World Series", max_year) is True

    @pytest.mark.parametrize("dt", [ROLLOVER_DAY, OFFSEASON_DAY])
    def test_november_and_december_roll_to_2027(self, dt):
        season = _effective_grid_season(MLB_CONFIG, now=dt)
        assert season == "2027"
        assert _effective_grid_name(MLB_CONFIG, season) == "MLB Playoffs 2027"
        max_year = _extract_season_max_year(season)
        assert max_year == 2027

        for title in INVENTED_2027_MLB_FUTURES:
            assert _is_future_season_market(title, max_year) is False, title
            assert _is_past_season_market(title, max_year) is False, title

        assert _is_past_season_market("2026 World Series", max_year) is True
        assert _is_future_season_market("2028 World Series", max_year) is True

    def test_other_leagues_keep_configured_season_pattern(self):
        assert _effective_grid_season(NFL_CONFIG, now=OFFSEASON_DAY) == NFL_CONFIG.season_pattern
        assert _effective_grid_season(NBA_CONFIG, now=OFFSEASON_DAY) == NBA_CONFIG.season_pattern
        assert (
            _effective_grid_season(WNCAA_BASKETBALL_CONFIG, now=OFFSEASON_DAY)
            == WNCAA_BASKETBALL_CONFIG.season_pattern
        )


class TestEmptyRefreshProtectsLastUsableResult:
    @pytest.mark.asyncio
    async def test_empty_build_does_not_overwrite_fresh_or_stale_cache(self):
        empty = {
            "league": "mlb",
            "name": "MLB Playoffs 2027",
            "season": "2027",
            "columns": [],
            "teams": [],
            "team_count": 0,
        }
        rc = _redis_mock({})

        with patch("app.tasks.redis_state.get_async_redis_client", return_value=rc), \
             patch("app.routes.playoffs.get_playoff_grid", new=AsyncMock(return_value=empty)):
            result = await get_playoff_grid_cached("mlb", None, 10, False, MagicMock())

        assert result == empty
        assert rc.writes == []

    @pytest.mark.asyncio
    async def test_populated_2027_build_writes_fresh_and_stale_keys(self):
        built = {
            "league": "mlb",
            "name": "MLB Playoffs 2027",
            "season": "2027",
            "columns": [{"key": "championship"}],
            "teams": [{"name": "Invented Sox"}],
            "team_count": 1,
        }
        rc = _redis_mock({})

        with patch("app.tasks.redis_state.get_async_redis_client", return_value=rc), \
             patch("app.routes.playoffs.get_playoff_grid", new=AsyncMock(return_value=built)):
            result = await get_playoff_grid_cached("mlb", None, 10, False, MagicMock())

        assert result == built
        assert [(k, ex) for k, _, ex in rc.writes] == [
            (MLB_KEY, 3900),
            (MLB_STALE_KEY, 86400),
        ]
        assert json.loads(rc.writes[0][1])["season"] == "2027"
        assert json.loads(rc.writes[1][1])["season"] == "2027"


class TestDistinctSeasonProtection:
    def test_season_match_predicate(self):
        assert _grid_payload_matches_season({"season": "2027"}, "2027") is True
        assert _grid_payload_matches_season({"season": "2026"}, "2027") is False
        assert _grid_payload_matches_season({"teams": [{"name": "Legacy"}]}, "2027") is True
        assert _grid_payload_matches_season({"season": "2026"}, None) is True

    @pytest.mark.asyncio
    async def test_wrong_season_fresh_and_stale_cache_are_skipped(self):
        old_2026 = {
            "league": "mlb",
            "name": "MLB Playoffs 2026",
            "season": "2026",
            "columns": [{"key": "championship"}],
            "teams": [{"name": "Old 2026 Team"}],
            "team_count": 1,
        }
        fresh_2027 = {
            "league": "mlb",
            "name": "MLB Playoffs 2027",
            "season": "2027",
            "columns": [{"key": "championship"}],
            "teams": [{"name": "New 2027 Team"}],
            "team_count": 1,
        }
        rc = _redis_mock({
            MLB_KEY: json.dumps(old_2026),
            MLB_STALE_KEY: json.dumps(old_2026),
        })
        schedule_mock = MagicMock()

        with patch("app.tasks.redis_state.get_async_redis_client", return_value=rc), \
             patch("app.routes.playoffs._schedule_grid_refresh", schedule_mock), \
             patch("app.routes.playoffs.get_playoff_grid", new=AsyncMock(return_value=fresh_2027)):
            result = await get_playoff_grid_cached("mlb", None, 10, False, MagicMock())

        assert result == fresh_2027
        assert result["season"] == "2027"
        schedule_mock.assert_not_called()

    @pytest.mark.asyncio
    async def test_timeout_rejects_wrong_season_stale_and_raises_503(self):
        old_2026 = {
            "league": "mlb",
            "name": "MLB Playoffs 2026",
            "season": "2026",
            "columns": [{"key": "championship"}],
            "teams": [{"name": "Old 2026 Team"}],
            "team_count": 1,
        }
        rc = _redis_mock({MLB_STALE_KEY: json.dumps(old_2026)})

        with patch("app.tasks.redis_state.get_async_redis_client", return_value=rc), \
             patch("asyncio.wait_for", side_effect=asyncio.TimeoutError):
            with pytest.raises(HTTPException) as exc:
                await get_playoff_grid_cached("mlb", None, 10, False, MagicMock())

        assert exc.value.status_code == 503

    @pytest.mark.asyncio
    async def test_db_cancel_rejects_wrong_season_stale_and_serves_matching_season(self):
        old_2026 = {
            "league": "mlb",
            "season": "2026",
            "columns": [{"key": "championship"}],
            "teams": [{"name": "Old 2026 Team"}],
        }
        rc_old = _redis_mock({MLB_STALE_KEY: json.dumps(old_2026)})
        with patch("app.tasks.redis_state.get_async_redis_client", return_value=rc_old):
            with pytest.raises(HTTPException) as exc:
                await _serve_grid_degraded(
                    "mlb",
                    MLB_KEY,
                    True,
                    GRID_FAILURE_DB_CANCELED,
                    expected_season="2027",
                )
        assert exc.value.status_code == 503

        good_2027 = {
            "league": "mlb",
            "season": "2027",
            "columns": [{"key": "championship"}],
            "teams": [{"name": "Current 2027 Team"}],
        }
        rc_good = _redis_mock({MLB_STALE_KEY: json.dumps(good_2027)})
        with patch("app.tasks.redis_state.get_async_redis_client", return_value=rc_good):
            result = await _serve_grid_degraded(
                "mlb",
                MLB_KEY,
                True,
                GRID_FAILURE_DB_CANCELED,
                expected_season="2027",
            )
        assert result["season"] == "2027"
        assert result["degraded"] is True
        assert result["degraded_reason"] == GRID_FAILURE_DB_CANCELED

    @pytest.mark.asyncio
    async def test_same_season_stale_is_served_on_cache_miss_with_refresh(self):
        good_2027 = {
            "league": "mlb",
            "season": "2027",
            "columns": [{"key": "championship"}],
            "teams": [{"name": "Current 2027 Team"}],
        }
        rc = _redis_mock({MLB_STALE_KEY: json.dumps(good_2027)})
        schedule_mock = MagicMock()

        with patch("app.tasks.redis_state.get_async_redis_client", return_value=rc), \
             patch("app.routes.playoffs._schedule_grid_refresh", schedule_mock):
            result = await get_playoff_grid_cached("mlb", None, 10, False, MagicMock())

        assert result["season"] == "2027"
        assert result["stale"] is True
        assert result["stale_reason"] == "cache_miss"
        assert "degraded" not in result
        schedule_mock.assert_called_once_with("mlb")


class TestGridAlarmAndOffseasonOmissionsIntact:
    def test_empty_mlb_offseason_grid_still_fires_red_with_four_explained_columns(self):
        empty_2027 = {
            "league": "mlb",
            "name": "MLB Playoffs 2027",
            "season": "2027",
            "columns": [],
            "teams": [],
            "team_count": 0,
        }
        findings = (
            grid_sentinel.check_degraded_payload(empty_2027, "mlb")
            + grid_sentinel.check_teams_present(empty_2027, "mlb")
            + grid_sentinel.check_missing_columns(empty_2027, "mlb")
        )
        classified = grid_sentinel.classify_findings(findings, "mlb", now=OFFSEASON_DAY)

        assert classified["phase"] == "offseason"
        assert len(classified["real"]) == 1
        assert classified["real"][0]["check"] == "grid_empty"
        assert classified["real"][0]["severity"] == "critical"
        assert classified["real"][0]["seasonal_ok"] is False

        explained_cols = sorted(
            f["column"]
            for f in classified["explained"]
            if f["check"] == "grid_missing_column"
        )
        assert explained_cols == ["championship", "division", "make_playoffs", "pennant"]
        assert classified["watch"] == []
        assert grid_sentinel.grid_verdict(classified) == "red"
        assert grid_sentinel.grid_fingerprint("mlb") == "655b9f1d5e2a"

    def test_populated_2027_mlb_offseason_grid_is_green_with_quiet_columns_explained(self):
        populated_2027 = {
            "league": "mlb",
            "name": "MLB Playoffs 2027",
            "season": "2027",
            "columns": [{"key": "championship"}],
            "teams": [{"name": f"Invented Team {i}"} for i in range(30)],
            "team_count": 30,
        }
        findings = (
            grid_sentinel.check_degraded_payload(populated_2027, "mlb")
            + grid_sentinel.check_teams_present(populated_2027, "mlb")
            + grid_sentinel.check_missing_columns(populated_2027, "mlb")
        )
        classified = grid_sentinel.classify_findings(findings, "mlb", now=OFFSEASON_DAY)

        assert classified["phase"] == "offseason"
        assert classified["real"] == []
        assert sorted(f["column"] for f in classified["explained"]) == [
            "division",
            "make_playoffs",
            "pennant",
        ]
        assert grid_sentinel.grid_verdict(classified) == "green"


def _make_fake_market(
    market_id: int,
    external_id: str,
    name: str,
    home_prob: float,
    away_prob: float,
    home_name: str = "Boston Red Sox",
    away_name: str = "Chicago Cubs",
    source: str = "kalshi",
):
    return SimpleNamespace(
        id=market_id,
        external_id=external_id,
        name=name,
        source=source,
        status="open",
        market_tier=1,
        outcomes=[
            SimpleNamespace(
                id=market_id * 10 + 1,
                name=home_name,
                current_probability=home_prob,
                current_yes_bid=home_prob - 0.01,
                current_yes_ask=home_prob + 0.01,
            ),
            SimpleNamespace(
                id=market_id * 10 + 2,
                name=away_name,
                current_probability=away_prob,
                current_yes_bid=away_prob - 0.01,
                current_yes_ask=away_prob + 0.01,
            ),
        ],
    )


def _db_returning_markets(markets):
    db = MagicMock()
    scalars = MagicMock()
    scalars.unique.return_value.all.return_value = markets
    exec_res = MagicMock()
    exec_res.scalars.return_value = scalars
    db.execute = AsyncMock(return_value=exec_res)
    return db


def _stage_by_key(team_row: dict, key: str) -> dict:
    return next(s for s in team_row["stages"] if s["key"] == key)


class TestGeneratedResponsesAgreeAcrossSurfaces:
    @pytest.mark.asyncio
    async def test_list_leagues_uses_effective_name_before_and_after_rollover(
        self, monkeypatch
    ):
        monkeypatch.setattr(season_windows, "_now", lambda now=None: now or BEFORE_ROLLOVER)
        before_by_slug = {row["slug"]: row for row in (await list_leagues())["leagues"]}
        assert before_by_slug["mlb"]["name"] == "MLB Playoffs 2026"
        assert before_by_slug["nfl"]["name"] == NFL_CONFIG.name
        assert before_by_slug["nba"]["name"] == NBA_CONFIG.name

        monkeypatch.setattr(season_windows, "_now", lambda now=None: now or OFFSEASON_DAY)
        after_by_slug = {row["slug"]: row for row in (await list_leagues())["leagues"]}
        assert after_by_slug["mlb"]["name"] == "MLB Playoffs 2027"
        assert after_by_slug["nfl"]["name"] == NFL_CONFIG.name
        assert after_by_slug["nba"]["name"] == NBA_CONFIG.name

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "clock,expected_name,expected_home,expected_away,expected_market_name",
        [
            (BEFORE_ROLLOVER, "MLB Playoffs 2026", 0.31, 0.19, "2026 World Series"),
            (OFFSEASON_DAY, "MLB Playoffs 2027", 0.14, 0.09, "2027 World Series"),
        ],
    )
    async def test_event_team_progression_selects_active_year_and_matching_league_name(
        self,
        monkeypatch,
        clock,
        expected_name,
        expected_home,
        expected_away,
        expected_market_name,
    ):
        monkeypatch.setattr(season_windows, "_now", lambda now=None: now or clock)
        markets = [
            _make_fake_market(101, "KXMLB-26", "2026 World Series", 0.31, 0.19),
            _make_fake_market(102, "KXMLB-27", "2027 World Series", 0.14, 0.09),
            _make_fake_market(103, "KXMLB-28", "2028 World Series", 0.05, 0.03),
        ]
        db = _db_returning_markets(markets)

        with patch(
            "app.routes.playoffs._get_team_metadata",
            new=AsyncMock(return_value={}),
        ), patch(
            "app.routes.playoffs._compute_movers",
            new=AsyncMock(return_value={}),
        ):
            resp = await _get_team_progression_for_event_uncached(
                db, 999999, "Boston Red Sox", "Chicago Cubs", "baseball_mlb"
            )

        assert resp is not None
        assert resp["league"] == "mlb"
        assert resp["league_name"] == expected_name
        home_stage = _stage_by_key(resp["home_team"], "championship")
        away_stage = _stage_by_key(resp["away_team"], "championship")
        assert home_stage["probability"] == expected_home
        assert away_stage["probability"] == expected_away
        assert [s["market_name"] for s in home_stage["sources"]] == [expected_market_name]
        assert [s["market_name"] for s in away_stage["sources"]] == [expected_market_name]

    @pytest.mark.asyncio
    async def test_event_team_progression_non_mlb_control_keeps_configured_season_and_name(
        self, monkeypatch
    ):
        monkeypatch.setattr(season_windows, "_now", lambda now=None: now or OFFSEASON_DAY)
        markets = [
            _make_fake_market(
                201,
                "KXNFL-25",
                "2025-26 NFL Super Bowl",
                0.35,
                0.15,
                home_name="Kansas City Chiefs",
                away_name="Buffalo Bills",
            ),
            _make_fake_market(
                202,
                "KXNFL-26",
                "2026-27 NFL Super Bowl",
                0.22,
                0.12,
                home_name="Kansas City Chiefs",
                away_name="Buffalo Bills",
            ),
            _make_fake_market(
                203,
                "KXNFL-27",
                "2027-28 NFL Super Bowl",
                0.08,
                0.04,
                home_name="Kansas City Chiefs",
                away_name="Buffalo Bills",
            ),
        ]
        db = _db_returning_markets(markets)

        with patch(
            "app.routes.playoffs._get_team_metadata",
            new=AsyncMock(return_value={}),
        ), patch(
            "app.routes.playoffs._compute_movers",
            new=AsyncMock(return_value={}),
        ):
            resp = await _get_team_progression_for_event_uncached(
                db,
                888888,
                "Kansas City Chiefs",
                "Buffalo Bills",
                "americanfootball_nfl",
            )

        assert resp is not None
        assert resp["league"] == "nfl"
        assert resp["league_name"] == NFL_CONFIG.name
        home_stage = _stage_by_key(resp["home_team"], "championship")
        assert home_stage["probability"] == 0.22
        assert [s["market_name"] for s in home_stage["sources"]] == [
            "2026-27 NFL Super Bowl"
        ]
