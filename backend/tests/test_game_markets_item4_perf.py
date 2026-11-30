"""Guards for Item 4 Options 2 & 3 (#14022): pre-encoded cache bytes, mirror cap, and cold cleanup."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.encoders import jsonable_encoder
from httpx import ASGITransport, AsyncClient

from app.models import Event
from app.routes import events as events_route
from app.utils import game_markets_cache as gmc
from app.utils import game_markets_json as gmj


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, bytes] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key):
        return self.store.get(key)

    def setex(self, key, ttl, value):
        self.ttls[key] = ttl
        self.store[key] = value.encode() if isinstance(value, str) else value

    def delete(self, key):
        self.ttls.pop(key, None)
        return int(self.store.pop(key, None) is not None)


def _clear_caches():
    events_route._game_markets_cache.clear()
    events_route._game_markets_encoded_cache.clear()
    events_route._STALE_REFRESH_INFLIGHT.clear()


def test_encode_json_bytes_matches_fastapi_jsonable_encoder():
    now = datetime.now(timezone.utc)
    payload = {
        "event_id": 15176004,
        "when": now,
        "day": now.date(),
        "prob": Decimal("0.175"),
        "nested": [{"score": Decimal("19"), "tags": ("nfl",)}],
    }
    expected = json.loads(json.dumps(jsonable_encoder(payload)))
    actual = json.loads(gmj.encode_json_bytes(payload))
    assert actual == expected


def test_oversized_payload_skips_redis_stale_mirror_while_normal_keeps_both():
    rc = _FakeRedis()
    small = gmc.stamp({"event_id": 10, "player_props": [{"p": 0.5}]}, source_status="completed")
    gmc.write(10, small, rc=rc)
    small_keys = gmc.keys_for(10)
    assert small_keys.primary in rc.store
    assert small_keys.stale in rc.store

    big = gmc.stamp(
        {"event_id": 11, "player_props": [{"label": "x" * 200} for _ in range(6000)]},
        source_status="completed",
    )
    assert len(gmj.encode_json_bytes(big)) > gmc.MAX_MIRROR_BYTES
    gmc.write(11, big, rc=rc)
    big_keys = gmc.keys_for(11)
    assert big_keys.primary in rc.store
    assert big_keys.stale not in rc.store


@pytest.mark.asyncio
async def test_l1_http_hit_uses_preencoded_bytes_while_direct_python_call_returns_dict():
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services import get_db, get_db_rw

    _clear_caches()
    rc = _FakeRedis()
    builds = 0

    async def _fake_build(event_id, db):
        nonlocal builds
        builds += 1
        return (
            {
                "event_id": event_id,
                "status": "completed",
                "totals": [],
                "player_props": [{"market_name": "Pass Yds", "probability": Decimal("0.42")}],
                "spreads": [],
                "matchups": [],
                "other": [],
                "pace": None,
                "props_script": [],
            },
            "completed",
            [],
        )

    async def _mock_db():
        yield object()

    async def _anon():
        return None

    app.dependency_overrides[get_db] = _mock_db
    app.dependency_overrides[get_db_rw] = _mock_db
    app.dependency_overrides[get_optional_user] = _anon
    try:
        with (
            patch.object(gmc, "get_client", return_value=rc),
            patch.object(events_route, "_build_game_markets", _fake_build),
            patch.object(gmc, "compute_watermark", AsyncMock(return_value=None)),
            patch("app.main.init_db", new_callable=AsyncMock),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                r1 = await ac.get("/api/events/15176004/game-markets")
                assert r1.status_code == 200
                body1 = r1.json()
                assert body1["event_id"] == 15176004

                with patch.object(
                    gmj,
                    "encode_json_bytes",
                    side_effect=AssertionError("L1 HTTP hit should reuse pre-encoded bytes"),
                ):
                    r2 = await ac.get("/api/events/15176004/game-markets")
                assert r2.status_code == 200
                assert r2.content == r1.content

            direct = await events_route.get_game_markets(15176004, db=object())
            assert isinstance(direct, dict)
            assert direct["event_id"] == 15176004
            assert builds == 1
    finally:
        _clear_caches()
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_finished_event_with_linked_markets_skips_unlinked_scan_and_settled_observations():
    event = MagicMock()
    event.id = 15176004
    event.home_team_name = "Cincinnati Bengals"
    event.away_team_name = "New Orleans Saints"
    event.status = "completed"
    event.sport_id = 1
    event.sport = MagicMock()
    event.sport.key = "americanfootball_nfl"
    event.commence_time = datetime.now(timezone.utc) - timedelta(days=1)
    event.home_score = 19
    event.away_score = 9
    event.period = "Final"
    event.game_clock = None
    event.box_score_data = None

    market = MagicMock()
    market.id = 9001
    market.name = "Joe Burrow: Passing Yards O/U 250.5"
    market.external_id = "KXNFLPASSYDS-26NOV29NOCIN-250"
    market.event_id = 15176004
    market.category = "game_prop"
    market.status = "resolved"
    market.source = "kalshi"
    market.sport_id = 1
    market.llm_sport_category = "football"
    market.commence_time = event.commence_time
    market.resolution_date = event.commence_time
    market.group_id = None
    market.group_type = None
    market.market_type = None

    settled_out = MagicMock()
    settled_out.id = 101
    settled_out.market_id = 9001
    settled_out.name = "Over"
    settled_out.current_probability = 1.0
    settled_out.opening_probability = 0.52
    settled_out.is_winner = True
    settled_out.resolution_source = "api_settlement"
    settled_out.last_updated = event.commence_time
    settled_out.external_id = "ext-101"

    open_out = MagicMock()
    open_out.id = 102
    open_out.market_id = 9001
    open_out.name = "Under"
    open_out.current_probability = 0.01
    open_out.opening_probability = 0.48
    open_out.is_winner = None
    open_out.resolution_source = None
    open_out.last_updated = event.commence_time
    open_out.external_id = "ext-102"

    seen_observed_ids: list[list[int]] = []

    async def _fake_load_latest(db, ids):
        seen_observed_ids.append(list(ids))
        return {}

    def _res(*, scalar=None, rows=None):
        r = MagicMock()
        r.scalar_one_or_none.return_value = scalar
        r.scalars.return_value.all.return_value = rows or []
        r.all.return_value = []
        return r

    executed_sqls: list[str] = []

    async def _exec(stmt, *a, **k):
        s = str(stmt)
        executed_sqls.append(s)
        col_descs = getattr(stmt, "column_descriptions", None) or []
        if col_descs and col_descs[0].get("entity") is Event:
            return _res(scalar=event)
        if "FROM futures_markets" in s:
            return _res(rows=[market])
        if "FROM futures_outcomes" in s:
            return _res(rows=[settled_out, open_out])
        return _res()

    db = MagicMock()
    db.execute = AsyncMock(side_effect=_exec)

    with patch(
        "app.utils.latest_observation.load_latest_observed_at",
        AsyncMock(side_effect=_fake_load_latest),
    ):
        await events_route._build_game_markets(15176004, db)

    assert len([s for s in executed_sqls if "FROM futures_markets" in s]) == 1
    assert not any("futures_markets.event_id IS NULL" in s for s in executed_sqls)
    assert seen_observed_ids == [[102]]
