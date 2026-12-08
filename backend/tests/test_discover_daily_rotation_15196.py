"""Guard: Discover first-page day-to-day rotation (Call 238) + Call 239 grouping cap (#15196 Job B).

Tests both directions of every rule:
1. At least 12 of the first 20 cards were not in yesterday's first 20; unchanged
   yesterday cards yield when fresh cards are available.
2. Yesterday cards return only when changed since yesterday (leader probability
   moved >= 3 points vs 2 points yielding; leader changed; settlement <= 48h
   vs 72h yielding; game is today vs tomorrow yielding).
3. Seat 1 (index 0) never repeats yesterday's #1 two days running, even when
   yesterday's #1 moved >= 3 points.
4. Groupings stay capped at <= 9 of the first 20 when single-market cards exist
   beside them, unchanged yesterday groupings yield to fresh groupings, and a
   grouping flood never shrinks or empties the feed.
5. Malformed items never raise or shrink the list.
6. `GET /api/feed` applies daily rotation to Discover only (not `mode=sports` or
   `my_teams_only=true`) and fails open when Redis raises.
"""

from datetime import datetime, timedelta, timezone
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

import app.routes.feed as feed_mod
from app.utils.discover_daily_rotation import (
    MAX_GROUPINGS_IN_FIRST_20,
    apply_discover_daily_rotation,
    build_daily_first_page_snapshot,
    daily_rotation_card_key,
    daily_rotation_day_keys,
)

FIXED_NOW = datetime(2025, 11, 15, 19, 0, tzinfo=timezone.utc)  # 11:00 AM PT


def _futures_card(
    market_id: int,
    *,
    leader_name: str = "Alpha",
    leader_prob: float = 0.55,
    resolution_dt: datetime | None = None,
) -> dict:
    return {
        "type": "futures",
        "score": 80,
        "data": {
            "id": market_id,
            "name": f"Market {market_id}",
            "category": "politics",
            "status": "open",
            "resolution_date": resolution_dt.isoformat() if resolution_dt else None,
            "top_outcomes": [
                {
                    "name": leader_name,
                    "probability": leader_prob,
                    "current_probability": leader_prob,
                },
                {
                    "name": "RunnerUp",
                    "probability": round(1.0 - leader_prob, 4),
                    "current_probability": round(1.0 - leader_prob, 4),
                },
            ],
        },
    }


def _event_card(
    event_id: int,
    *,
    home_team: str = "HomeA",
    away_team: str = "AwayB",
    home_prob: float = 0.60,
    commence_dt: datetime | None = None,
    status: str = "scheduled",
) -> dict:
    return {
        "type": "event",
        "score": 78,
        "data": {
            "id": event_id,
            "sport": "basketball_nba",
            "status": status,
            "home_team": home_team,
            "away_team": away_team,
            "home_win_probability": home_prob,
            "away_win_probability": round(1.0 - home_prob, 4),
            "commence_time": commence_dt.isoformat() if commence_dt else None,
        },
    }


def _grouping_card(
    bundle_id: int,
    *,
    leader_name: str = "GroupLeader",
    leader_prob: float = 0.52,
    resolution_dt: datetime | None = None,
) -> dict:
    return {
        "type": "bundle",
        "score": 85,
        "data": {
            "id": f"grp-{bundle_id}",
            "title": f"Grouping {bundle_id}",
            "items": [
                {
                    "id": bundle_id * 100 + 1,
                    "name": leader_name,
                    "probability": leader_prob,
                    "resolution_date": resolution_dt.isoformat() if resolution_dt else None,
                }
            ],
        },
    }


def test_call_238_at_least_12_of_first_20_are_new_and_unchanged_yield():
    yesterday_items = [_futures_card(100 + i) for i in range(20)]
    yday_snap = build_daily_first_page_snapshot(
        yesterday_items, now=FIXED_NOW - timedelta(days=1)
    )

    # Today's raw score puts all 20 unchanged yesterday cards first, followed by 15 fresh ones.
    fresh_items = [_futures_card(200 + i) for i in range(15)]
    today_pool = yesterday_items + fresh_items

    rotated, meta = apply_discover_daily_rotation(
        today_pool, now=FIXED_NOW, yesterday_snapshot=yday_snap
    )
    assert len(rotated) == len(today_pool)
    first_20_ids = {it["data"]["id"] for it in rotated[:20]}
    fresh_in_20 = {i for i in first_20_ids if i >= 200}
    assert len(fresh_in_20) >= 12
    assert meta["new_in_first_20"] >= 12
    # All 15 fresh cards take the top slots over the 20 unchanged yesterday cards.
    assert len(fresh_in_20) == 15


def test_call_238_changed_cards_keep_place_in_both_directions():
    # Yesterday had 8 candidates:
    # 1: moved >= 3 pts (0.50 -> 0.53) -> STAYS
    # 2: moved only 2 pts (0.50 -> 0.52) -> YIELDS
    # 3: leader changed (Alpha -> Beta) -> STAYS
    # 4: settles within 48h (now + 24h) -> STAYS
    # 5: settles beyond 48h (now + 72h) -> YIELDS
    # 6: game scheduled today (now + 4h PT) -> STAYS
    # 7: game scheduled tomorrow (now + 28h PT, same prob) -> YIELDS
    # 8..20: unchanged filler -> YIELD
    yday_now = FIXED_NOW - timedelta(days=1)
    yesterday_items = [
        _futures_card(1, leader_name="Alpha", leader_prob=0.50),
        _futures_card(2, leader_name="Alpha", leader_prob=0.50),
        _futures_card(3, leader_name="Alpha", leader_prob=0.55),
        _futures_card(4, leader_name="Alpha", leader_prob=0.50),
        _futures_card(5, leader_name="Alpha", leader_prob=0.50),
        _event_card(6, home_team="Celtics", away_team="Hawks", home_prob=0.60, commence_dt=FIXED_NOW + timedelta(hours=4)),
        _event_card(7, home_team="Knicks", away_team="Heat", home_prob=0.60, commence_dt=FIXED_NOW + timedelta(hours=28)),
    ] + [_futures_card(10 + i) for i in range(13)]
    yday_snap = build_daily_first_page_snapshot(yesterday_items, now=yday_now)

    # Keep candidate #99 in slot 0 so #1 doesn't trip the non-repeat rule when testing move.
    today_pool = [
        _futures_card(99, leader_name="FreshLead", leader_prob=0.61),
        _futures_card(1, leader_name="Alpha", leader_prob=0.53),   # +3pt -> stays
        _futures_card(2, leader_name="Alpha", leader_prob=0.52),   # +2pt -> yields
        _futures_card(3, leader_name="Beta", leader_prob=0.55),    # leader change -> stays
        _futures_card(4, leader_name="Alpha", leader_prob=0.50, resolution_dt=FIXED_NOW + timedelta(hours=24)),  # <=48h -> stays
        _futures_card(5, leader_name="Alpha", leader_prob=0.50, resolution_dt=FIXED_NOW + timedelta(hours=72)),  # >48h -> yields
        _event_card(6, home_team="Celtics", away_team="Hawks", home_prob=0.60, commence_dt=FIXED_NOW + timedelta(hours=4)),  # today -> stays
        _event_card(7, home_team="Knicks", away_team="Heat", home_prob=0.60, commence_dt=FIXED_NOW + timedelta(hours=28)),   # tomorrow -> yields
    ] + [_futures_card(10 + i) for i in range(13)] + [_futures_card(500 + i) for i in range(15)]

    rotated, _meta = apply_discover_daily_rotation(
        today_pool, now=FIXED_NOW, yesterday_snapshot=yday_snap
    )
    first_20_ids = {it["data"]["id"] for it in rotated[:20]}

    # Kept (4 changed carryovers + 16 fresh cards = 20)
    assert {1, 3, 4, 6}.issubset(first_20_ids)
    # Yielded in favor of the 16 fresh cards (99 + 500..514)
    assert 2 not in first_20_ids
    assert 5 not in first_20_ids
    assert 7 not in first_20_ids
    assert len({i for i in first_20_ids if i == 99 or i >= 500}) == 16


def test_call_238_first_card_never_repeats_two_days_running():
    yday_snap = build_daily_first_page_snapshot(
        [_futures_card(1001, leader_prob=0.50), _futures_card(1002)],
        now=FIXED_NOW - timedelta(days=1),
    )
    # Card 1001 moved +5pt and ranked #1 again today.
    today_pool = [
        _futures_card(1001, leader_prob=0.55),
        _futures_card(1002, leader_prob=0.50),
    ] + [_futures_card(2000 + i) for i in range(18)]

    rotated, meta = apply_discover_daily_rotation(
        today_pool, now=FIXED_NOW, yesterday_snapshot=yday_snap
    )
    assert rotated[0]["data"]["id"] != 1001
    assert 1001 in {it["data"]["id"] for it in rotated[:20]}
    assert meta["first_card_rotated"] is True


def test_call_238_and_239_grouping_seat_cap_both_directions():
    # Yesterday had 9 groupings + 11 singles (all unchanged today).
    yesterday_groupings = [_grouping_card(10 + i) for i in range(9)]
    yesterday_singles = [_futures_card(100 + i) for i in range(11)]
    yday_snap = build_daily_first_page_snapshot(
        yesterday_groupings + yesterday_singles,
        now=FIXED_NOW - timedelta(days=1),
    )

    # Today has 15 fresh groupings at top, then 12 fresh singles, plus unchanged yesterday cards.
    fresh_groupings = [_grouping_card(500 + i) for i in range(15)]
    fresh_singles = [_futures_card(600 + i) for i in range(12)]
    today_pool = fresh_groupings + fresh_singles + yesterday_groupings + yesterday_singles

    rotated, meta = apply_discover_daily_rotation(
        today_pool, now=FIXED_NOW, yesterday_snapshot=yday_snap
    )
    assert len(rotated) == len(today_pool)
    first_20 = rotated[:20]
    first_20_groupings = [it for it in first_20 if it["type"] == "bundle"]
    first_20_singles = [it for it in first_20 if it["type"] == "futures"]

    assert len(first_20_groupings) == MAX_GROUPINGS_IN_FIRST_20
    assert len(first_20_singles) == 20 - MAX_GROUPINGS_IN_FIRST_20
    # Unchanged yesterday groupings yield to fresh groupings.
    assert all(str(it["data"]["id"]).startswith("grp-5") for it in first_20_groupings)
    assert meta["groupings_in_first_20"] == 9


def test_roundup_machinery_card_rows_extract_leader_and_rotate():
    """Machinery groupings using data.roundup.machinery_card.rows rotate via Call 238 & cap at 9."""
    def _machinery_roundup(slug: str, prob: float) -> dict:
        return {
            "type": "roundup",
            "score": 88,
            "data": {
                "id": slug,
                "is_roundup": True,
                "roundup": {
                    "slug": slug,
                    "machinery_card": {
                        "rows": [
                            {"name": "Outcome A", "probability": prob},
                            {"name": "Outcome B", "probability": round(1.0 - prob, 4)},
                        ]
                    },
                },
            },
        }

    yday_unchanged = _machinery_roundup("machinery-unchanged", 0.50)
    yday_moved = _machinery_roundup("machinery-moved", 0.50)
    yday_snap = build_daily_first_page_snapshot(
        [_futures_card(10), yday_unchanged, yday_moved] + [_futures_card(11 + i) for i in range(17)],
        now=FIXED_NOW - timedelta(days=1),
    )

    today_pool = (
        [
            _machinery_roundup("machinery-unchanged", 0.50),
            _machinery_roundup("machinery-moved", 0.54),
        ]
        + [_futures_card(300 + i) for i in range(19)]
    )
    rotated, _ = apply_discover_daily_rotation(
        today_pool, now=FIXED_NOW, yesterday_snapshot=yday_snap
    )
    first_20_keys = {
        daily_rotation_card_key(it) for it in rotated[:20]
    }
    assert "roundup:machinery-moved" in first_20_keys
    assert "roundup:machinery-unchanged" not in first_20_keys


def test_malformed_item_never_empties_or_raises():
    yday_snap = {
        "version": 1,
        "day": "2025-11-14",
        "first_key": "futures:1",
        "cards": {"futures:1": {"rank": 0, "leader_name": "Yes", "leader_prob": 0.5}},
    }
    pool = [None, {}, {"type": "unknown", "data": "bad"}, _futures_card(2)]
    rotated, meta = apply_discover_daily_rotation(
        pool, now=FIXED_NOW, yesterday_snapshot=yday_snap
    )
    assert len(rotated) == 4
    assert meta["applied"] is True


@pytest.mark.asyncio
async def test_route_wires_daily_rotation_for_discover_only_and_fails_open_on_redis_error(caplog):
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services.database import get_db, get_db_rw
    from app.utils import request_cache as rc
    from app.utils.principal_independent_cache import clear_shared_builds

    clear_shared_builds()
    now_utc = datetime.now(timezone.utc)
    _, yesterday_key = daily_rotation_day_keys(now_utc)

    yesterday_cards = [_futures_card(900 + i) for i in range(15)]
    fresh_cards = [_futures_card(950 + i) for i in range(15)]
    for idx, c in enumerate(yesterday_cards):
        c["score"] = 95 - idx
    for idx, c in enumerate(fresh_cards):
        c["score"] = 70 - idx

    yday_snap = json.dumps(
        build_daily_first_page_snapshot(
            yesterday_cards, now=now_utc - timedelta(days=1)
        )
    )

    redis_writes: list[tuple[str, str]] = []
    mock_redis = MagicMock()

    async def _redis_get(key):
        if key == yesterday_key:
            return yday_snap
        return None

    async def _redis_set(key, val, **kw):
        redis_writes.append((key, val))
        return True

    mock_redis.get = AsyncMock(side_effect=_redis_get)
    mock_redis.mget = AsyncMock(return_value=[None, None])
    mock_redis.set = AsyncMock(side_effect=_redis_set)

    db = AsyncMock()
    res = MagicMock()
    res.scalars.return_value.all.return_value = []
    res.scalars.return_value.first.return_value = None
    res.scalar_one_or_none.return_value = None
    res.scalar.return_value = None
    res.fetchall.return_value = []
    res.all.return_value = []
    res.first.return_value = None
    db.execute = AsyncMock(return_value=res)

    async def _mock_get_db():
        yield db

    async def _no_user():
        return None

    async def _scored_futures(*a, **kw):
        return [dict(c, data=dict(c["data"])) for c in (yesterday_cards + fresh_cards)]

    async def _empty(*a, **kw):
        return []

    async def _empty_dict(*a, **kw):
        return {}

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _no_user
    try:
        with (
            patch("app.main.init_db", new_callable=AsyncMock),
            patch.dict("os.environ", {"BYPASS_RATE_LIMITS": "1", "FEED_CACHE_ENABLED": "1"}),
            patch.object(rc, "get_shared_async_redis", new=AsyncMock(return_value=mock_redis)),
            patch.object(feed_mod, "_score_events", side_effect=_empty),
            patch.object(feed_mod, "_score_futures", side_effect=_scored_futures),
            patch.object(feed_mod, "_score_sports_mode_futures", side_effect=_empty),
            patch.object(feed_mod, "_score_golf_tournaments", side_effect=_empty),
            patch.object(feed_mod, "_score_event_concepts", side_effect=_empty),
            patch.object(feed_mod, "_load_discover_runtime_config", side_effect=_empty_dict),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. Discover rotates fresh cards ahead of unchanged yesterday cards.
                resp = await client.get("/api/feed", params={"limit": 20})
                assert resp.status_code == 200, resp.text
                disc_ids = [it["data"]["id"] for it in resp.json()["items"]]
                assert len([i for i in disc_ids if i >= 950]) >= 12
                assert disc_ids[0] != 900
                assert any(yesterday_key.rsplit(":", 1)[0] in k for k, _ in redis_writes)

                # 2. Discover fails open if Redis raises.
                clear_shared_builds()
                mock_redis.get = AsyncMock(side_effect=RuntimeError("redis down"))
                mock_redis.set = AsyncMock(side_effect=RuntimeError("redis down"))
                resp_fail_open = await client.get("/api/feed", params={"limit": 20})
                assert resp_fail_open.status_code == 200
                assert len(resp_fail_open.json()["items"]) == 20

                # 2b. Discover fails open on corrupt yesterday snapshot (leader_prob is a word),
                # logs warning naming ValueError, marks timing meta, and returns full list.
                clear_shared_builds()
                corrupt_snap = json.dumps(
                    {
                        "version": 1,
                        "day": (now_utc - timedelta(days=1)).date().isoformat(),
                        "first_key": "futures:900",
                        "cards": {
                            "futures:900": {
                                "rank": 0,
                                "leader_name": "Alpha",
                                "leader_prob": "not-a-number",
                            }
                        },
                    }
                )
                mock_redis.get = AsyncMock(return_value=corrupt_snap)
                mock_redis.set = AsyncMock(return_value=True)
                with caplog.at_level("WARNING"):
                    resp_corrupt = await client.get("/api/feed", params={"limit": 20})
                assert resp_corrupt.status_code == 200
                corrupt_items = resp_corrupt.json()["items"]
                assert len(corrupt_items) == 20
                assert "daily_rotation_error" in resp_corrupt.headers.get("X-Feed-Stages", "")
                assert any(
                    rec.levelname == "WARNING" and "ValueError" in rec.getMessage()
                    for rec in caplog.records
                )

                # 3. Sports and My Stuff do NOT call daily rotation.
                clear_shared_builds()
                with patch.object(
                    feed_mod, "apply_discover_display_chain",
                    wraps=feed_mod.apply_discover_display_chain,
                ):
                    with patch(
                        "app.utils.discover_daily_rotation.apply_discover_daily_rotation"
                    ) as rot_spy:
                        await client.get("/api/feed", params={"mode": "sports", "limit": 20})
                        await client.get("/api/feed", params={"my_teams_only": "true", "limit": 20})
                        rot_spy.assert_not_called()
    finally:
        app.dependency_overrides.clear()
        clear_shared_builds()


def test_no_yesterday_snapshot_still_caps_groupings_both_directions():
    """Call 239 grouping cap holds even when no yesterday snapshot exists."""
    # Direction 1: flood of groupings alongside single-market cards -> capped at 9, ranked order preserved.
    flood_with_singles = [_grouping_card(i, leader_prob=0.50) for i in range(15)] + [
        _futures_card(2000 + i) for i in range(12)
    ]
    capped, meta = apply_discover_daily_rotation(
        flood_with_singles, now=FIXED_NOW, yesterday_snapshot=None
    )
    assert meta["applied"] is False
    assert meta["reason"] == "no_yesterday_snapshot"
    assert meta["grouping_cap_applied"] is True
    assert meta["groupings_in_first_page"] == MAX_GROUPINGS_IN_FIRST_20
    assert len(capped) == len(flood_with_singles)
    top20_grp_ids = [
        it["data"]["id"] for it in capped[:20] if it["type"] != "futures"
    ]
    assert len(top20_grp_ids) == MAX_GROUPINGS_IN_FIRST_20
    assert top20_grp_ids == [f"grp-{i}" for i in range(MAX_GROUPINGS_IN_FIRST_20)]

    # Direction 2: flood of groupings with NO single-market cards -> groupings stay, list stays whole.
    flood_only = [_grouping_card(100 + i, leader_prob=0.50) for i in range(22)]
    kept, kept_meta = apply_discover_daily_rotation(
        flood_only, now=FIXED_NOW, yesterday_snapshot=None
    )
    assert kept_meta["grouping_cap_applied"] is False
    assert kept_meta["groupings_in_first_page"] == 20
    assert [it["data"]["id"] for it in kept] == [f"grp-{100 + i}" for i in range(22)]
