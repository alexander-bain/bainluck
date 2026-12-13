"""Guard: games-only backfill (`include_futures=false`) keeps seen & dismissed games (#15184).

Root cause on #15184: on a day with two NBA Cup semifinals (4:00 PM PT and
6:30 PM PT), `/api/feed?mode=sports&limit=50` placed the second game past rank 50,
so the Sports tab relies on `/api/feed?limit=200&include_futures=false` to
backfill games past 50. Because `get_feed` only passed `sports_mode=True` when
`mode == "sports"`, `_score_events` treated the games-only backfill like
Discover and dropped every non-live game the viewer had seen in the last 48h
or dismissed in the last 14d.

Both directions are verified end-to-end through `GET /api/feed`:
1. Games-only backfill (`limit=200&include_futures=false`) and `mode=sports`
   both serve seen and dismissed games (including when a viewer has seen every
   game on the slate).
2. Discover (`GET /api/feed?limit=50`, default `include_futures=true`) still
   drops the same seen (non-live) and dismissed games while sparing live seen
   and untouched games.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

import app.routes.feed as feed_mod
from app.utils.personalization import PersonalizationContext

NOW = datetime.now(timezone.utc)

# Three scheduled games where a viewer has seen every one of them (e.g., both
# same-day NBA Cup semifinals plus another scheduled game).
ALL_SEEN_NBA_1 = 1518401
ALL_SEEN_NBA_2 = 1518402
ALL_SEEN_NHL_1 = 1518403

# Mixed slate mirroring #10001 across all Discover suppression arms.
SEEN_SCHEDULED = 1518411
SEEN_COMPLETED = 1518412
DISMISSED_LIVE = 1518413
DISMISSED_COMPLETED = 1518414
SEEN_LIVE = 1518415
UNTOUCHED = 1518416


def _sport(key: str, name: str):
    s = MagicMock()
    s.key = key
    s.name = name
    return s


def _event(
    event_id: int,
    status: str,
    *,
    started_hours_ago: float,
    sport_key: str = "basketball_nba",
    sport_name: str = "NBA",
):
    e = MagicMock()
    e.id = event_id
    e.status = status
    e.commence_time = NOW - timedelta(hours=started_hours_ago)
    e.home_team_id = event_id * 10 + 1
    e.away_team_id = event_id * 10 + 2
    e.home_team_name = f"HomeTeam {event_id}"
    e.away_team_name = f"AwayTeam {event_id}"
    e.opening_home_probability = 0.58
    e.opening_away_probability = 0.42
    e.win_probability_sources = {"betting": {"home_probability": 0.58}}
    e.opening_home_spread = -3.5
    e.opening_over_under = 218.5
    e.opening_favorite = e.home_team_name
    e.llm_importance = "playoff"
    e.llm_gender = None
    e.llm_level = None
    e.llm_league = None
    e.sport = _sport(sport_key, sport_name)
    e.statpal_end_time = None
    e.completed_at = (
        NOW - timedelta(hours=started_hours_ago - 2.5) if status == "completed" else None
    )
    e.period = "Q2" if status == "live" else None
    e.raw_ei = 75.0
    e.ei_metadata = None
    e.home_score = 54 if status != "scheduled" else None
    e.away_score = 51 if status != "scheduled" else None
    e.external_id = f"ext-{event_id}"
    e.game_clock = "4:20" if status == "live" else None
    e.broadcast_info = None
    e.event_tags = []
    return e


def _all_seen_slate():
    return [
        _event(
            ALL_SEEN_NBA_1,
            "scheduled",
            started_hours_ago=-4.0,
            sport_key="basketball_nba",
            sport_name="NBA",
        ),
        _event(
            ALL_SEEN_NBA_2,
            "scheduled",
            started_hours_ago=-6.5,
            sport_key="basketball_nba",
            sport_name="NBA",
        ),
        _event(
            ALL_SEEN_NHL_1,
            "scheduled",
            started_hours_ago=-5.0,
            sport_key="icehockey_nhl",
            sport_name="NHL",
        ),
    ]


def _mixed_slate():
    return [
        _event(
            SEEN_SCHEDULED,
            "scheduled",
            started_hours_ago=-2.0,
            sport_key="basketball_nba",
            sport_name="NBA",
        ),
        _event(
            SEEN_COMPLETED,
            "completed",
            started_hours_ago=3.0,
            sport_key="baseball_mlb",
            sport_name="MLB",
        ),
        _event(
            DISMISSED_LIVE,
            "live",
            started_hours_ago=1.0,
            sport_key="icehockey_nhl",
            sport_name="NHL",
        ),
        _event(
            DISMISSED_COMPLETED,
            "completed",
            started_hours_ago=4.0,
            sport_key="soccer_usa_mls",
            sport_name="MLS",
        ),
        _event(
            SEEN_LIVE,
            "live",
            started_hours_ago=1.0,
            sport_key="basketball_ncaab",
            sport_name="NCAAB",
        ),
        _event(
            UNTOUCHED,
            "scheduled",
            started_hours_ago=-1.0,
            sport_key="americanfootball_nfl",
            sport_name="NFL",
        ),
    ]


def _mock_db_with_events(events):
    db = AsyncMock()

    def _result(rows):
        r = MagicMock()
        r.scalars.return_value.all.return_value = rows
        r.scalars.return_value.first.return_value = None
        r.scalar_one_or_none.return_value = None
        r.scalar.return_value = None
        r.fetchall.return_value = []
        r.all.return_value = []
        r.first.return_value = None
        return r

    async def _execute(stmt, *a, **k):
        sql = str(stmt).lower()
        if "win_prob_snapshots" in sql:
            return _result([])
        if "from events" in sql or "events." in sql:
            return _result(events)
        return _result([])

    db.execute = AsyncMock(side_effect=_execute)
    return db


async def _run_feed_request(
    events,
    ctx: PersonalizationContext,
    params: dict,
    *,
    viewer_id: int,
    session_id: str,
) -> set[int]:
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services.database import get_db, get_db_rw
    from app.utils import request_cache as rc
    from app.utils.principal_independent_cache import clear_shared_builds

    clear_shared_builds()
    db = _mock_db_with_events(events)
    signed_in_user = MagicMock()
    signed_in_user.id = viewer_id

    async def _mock_get_db():
        yield db

    async def _mock_user():
        return signed_in_user

    async def _mock_ctx(*a, **kw):
        return ctx

    async def _empty(*a, **kw):
        return []

    async def _empty_dict(*a, **kw):
        return {}

    async def _attach_team_media(_db, feed_items, *a, **kw):
        for item in feed_items:
            if item.get("type") == "event":
                data = item["data"]
                data["home_team_data"] = {"name": data.get("home_team"), "logo_url": "https://example.com/h.png"}
                data["away_team_data"] = {"name": data.get("away_team"), "logo_url": "https://example.com/a.png"}

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _mock_user
    try:
        with (
            patch("app.main.init_db", new_callable=AsyncMock),
            patch.dict("os.environ", {"BYPASS_RATE_LIMITS": "1"}),
            patch.object(rc, "get_shared_async_redis", new=AsyncMock(return_value=None)),
            patch.object(feed_mod, "_load_personalization_context", side_effect=_mock_ctx),
            patch.object(feed_mod, "_score_futures", side_effect=_empty),
            patch.object(feed_mod, "_score_sports_mode_futures", side_effect=_empty),
            patch.object(feed_mod, "_score_golf_tournaments", side_effect=_empty),
            patch.object(feed_mod, "_score_event_concepts", side_effect=_empty),
            patch.object(feed_mod, "_get_championship_probabilities", side_effect=_empty_dict),
            patch.object(feed_mod, "_load_discover_runtime_config", side_effect=_empty_dict),
            patch.object(feed_mod, "_load_live_sports_size_scores", side_effect=_empty_dict),
            patch.object(feed_mod, "enrich_event_team_data", side_effect=_attach_team_media),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.get(
                    "/api/feed",
                    params=params,
                    headers={"x-session-id": session_id},
                )
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        return {
            item["data"]["id"]
            for item in payload.get("items", [])
            if item.get("type") == "event"
        }
    finally:
        app.dependency_overrides.clear()
        clear_shared_builds()


@pytest.mark.asyncio
async def test_games_only_backfill_keeps_all_seen_games_when_viewer_has_seen_every_game():
    """Viewer who has seen all 3 games still receives all 3 on include_futures=false."""
    slate = _all_seen_slate()
    ctx = PersonalizationContext(
        recent_seen_event_ids={ALL_SEEN_NBA_1, ALL_SEEN_NBA_2, ALL_SEEN_NHL_1}
    )

    ids = await _run_feed_request(
        slate,
        ctx,
        {"limit": 200, "include_futures": "false"},
        viewer_id=424241,
        session_id="t15184-viewer-all-seen",
    )
    assert ids == {ALL_SEEN_NBA_1, ALL_SEEN_NBA_2, ALL_SEEN_NHL_1}, (
        f"Expected all 3 seen games in games-only backfill, got {sorted(ids)}"
    )


@pytest.mark.asyncio
async def test_games_only_backfill_and_sports_mode_keep_seen_and_dismissed_while_discover_drops_them():
    """Both directions (#15184 / gotcha 43): backfill and mode=sports keep all 6; Discover drops seen/dismissed."""
    slate = _mixed_slate()
    ctx = PersonalizationContext(
        recent_seen_event_ids={
            SEEN_SCHEDULED,
            SEEN_COMPLETED,
            DISMISSED_LIVE,
            DISMISSED_COMPLETED,
            SEEN_LIVE,
        },
        recent_dismissed_event_ids={DISMISSED_LIVE, DISMISSED_COMPLETED},
        team_relations={e.home_team_id: {"follow"} for e in slate},
    )
    all_six = {
        SEEN_SCHEDULED,
        SEEN_COMPLETED,
        DISMISSED_LIVE,
        DISMISSED_COMPLETED,
        SEEN_LIVE,
        UNTOUCHED,
    }

    backfill_ids = await _run_feed_request(
        slate,
        ctx,
        {"limit": 200, "include_futures": "false"},
        viewer_id=424242,
        session_id="t15184-viewer-mixed",
    )
    assert backfill_ids == all_six, (
        f"games-only backfill dropped {sorted(all_six - backfill_ids)}"
    )

    sports_ids = await _run_feed_request(
        slate,
        ctx,
        {"mode": "sports", "limit": 50},
        viewer_id=424242,
        session_id="t15184-viewer-mixed",
    )
    assert sports_ids == all_six, (
        f"mode=sports dropped {sorted(all_six - sports_ids)}"
    )

    discover_ids = await _run_feed_request(
        slate,
        ctx,
        {"limit": 50},
        viewer_id=424242,
        session_id="t15184-viewer-mixed",
    )
    assert discover_ids == {SEEN_LIVE, UNTOUCHED}, (
        f"Discover must still drop non-live seen and dismissed games; got {sorted(discover_ids)}"
    )
