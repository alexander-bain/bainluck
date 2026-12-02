"""Tests for #14137 web memory reductions on `/game-markets` and `principal_independent_cache`."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import time
from unittest.mock import AsyncMock, MagicMock, call, patch

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes import events as events_route
from app.routes import feed as feed_route
from app.utils import game_markets_cache as gmc
from app.utils import game_markets_json as gmj
from app.utils import principal_independent_cache as pic


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key: str):
        return self.store.get(key)

    def setex(self, key: str, ttl: int, value):
        self.ttls[key] = ttl
        self.store[key] = value.encode() if isinstance(value, str) else value
        return True

    def delete(self, key: str) -> int:
        self.ttls.pop(key, None)
        return int(self.store.pop(key, None) is not None)


def _clear_gm() -> None:
    events_route._game_markets_cache.clear()
    events_route._game_markets_encoded_cache.clear()
    events_route._STALE_REFRESH_INFLIGHT.clear()


@pytest.mark.asyncio
async def test_http_game_markets_stores_compressed_memo_and_serves_byte_identical_response():
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services import get_db, get_db_rw

    _clear_gm()
    rc = _FakeRedis()
    builds = 0
    when = (datetime.now(timezone.utc) - timedelta(days=1)).replace(minute=0, second=0, microsecond=0)

    async def _fake_build(event_id, db):
        nonlocal builds
        builds += 1
        return (
            {
                "event_id": event_id,
                "status": "completed",
                "totals": [],
                "player_props": [
                    {
                        "market_name": f"Points O/U {10.5 + i}",
                        "probability": Decimal("0.515"),
                        "as_of": when,
                        "notes": "shared text payload " * 6,
                    }
                    for i in range(120)
                ],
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
                memo_entry = events_route._game_markets_cache[15176004]
                assert isinstance(memo_entry[3], events_route._CompressedGameMarketsMemo)
                assert len(memo_entry[3].zbytes) < len(r1.content) * 0.25
                assert events_route._game_markets_encoded_cache[15176004] == (
                    id(memo_entry[3]),
                    memo_entry[3].zbytes,
                )

                # Repeat HTTP hit decompresses compressed memo without calling encode_json_bytes.
                with patch.object(
                    gmj,
                    "encode_json_bytes",
                    side_effect=AssertionError("HTTP L1 hit must not re-encode JSON"),
                ):
                    r2 = await ac.get("/api/events/15176004/game-markets")
                assert r2.status_code == 200
                assert r2.content == r1.content

                # Direct Python call reconstructs dict from compressed L1 with no extra build.
                direct = await events_route.get_game_markets(15176004, db=object())
                assert direct == r1.json()
                assert builds == 1

                # Clear L1 -> L2 Redis hit re-populates compressed memo rather than raw dict.
                events_route._game_markets_cache.clear()
                events_route._game_markets_encoded_cache.clear()
                r3 = await ac.get("/api/events/15176004/game-markets")
                assert r3.status_code == 200
                assert r3.content == r1.content
                assert builds == 1
                assert isinstance(
                    events_route._game_markets_cache[15176004][3],
                    events_route._CompressedGameMarketsMemo,
                )
    finally:
        _clear_gm()
        app.dependency_overrides.clear()


def test_http_game_markets_compressed_memo_honors_eviction_build_id_and_ttl():
    _clear_gm()
    try:
        assert events_route._GAME_MARKETS_MAX_SIZE == 10
        now = time.time()
        for i in range(events_route._GAME_MARKETS_MAX_SIZE + 3):
            raw = json.dumps({"event_id": i}).encode("utf-8")
            events_route._write_game_markets_http_memo(
                i,
                "completed",
                raw,
                stamped_ts=now - (100 - i),
                has_open_winner_quote=False,
            )

        assert len(events_route._game_markets_cache) == events_route._GAME_MARKETS_MAX_SIZE
        assert 0 not in events_route._game_markets_cache
        assert 0 not in events_route._game_markets_encoded_cache
        assert 12 in events_route._game_markets_cache
        assert json.loads(events_route._read_game_markets_http_bytes(12)) == {"event_id": 12}

        # Build mismatch rejects both HTTP bytes and dict memo reads.
        ts, status, _build, memo = events_route._game_markets_cache[12]
        events_route._game_markets_cache[12] = (ts, status, "stale-build", memo)
        assert events_route._read_game_markets_http_bytes(12) is None
        assert events_route._read_game_markets_memo(12) is None

        # Open winner quote keeps final entry at live TTL; closed quote gets final TTL.
        events_route._write_game_markets_http_memo(
            99,
            "completed",
            b'{"event_id":99}',
            stamped_ts=now - (gmc.FRESH_TTL_LIVE + 5),
            has_open_winner_quote=True,
        )
        assert events_route._read_game_markets_http_bytes(99) is None

        events_route._write_game_markets_http_memo(
            98,
            "completed",
            b'{"event_id":98}',
            stamped_ts=now - (gmc.FRESH_TTL_LIVE + 5),
            has_open_winner_quote=False,
        )
        assert events_route._read_game_markets_http_bytes(98) == b'{"event_id":98}'
    finally:
        _clear_gm()


@pytest.mark.asyncio
async def test_pic_compressed_l1_namespaces_compress_isolate_and_avoid_deepcopy(monkeypatch):
    pic.clear_shared_builds()
    monkeypatch.setenv("FEED_SHARED_BUILD_CROSS_WORKER", "0")
    try:
        when = (datetime.now(timezone.utc) - timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
        payload = {
            "rows": [
                {
                    "id": 1,
                    "prob": Decimal("0.625000"),
                    "at": when,
                    "tags": ("nfl", "playoffs"),
                }
            ]
        }

        deepcopy_calls = 0
        real_deepcopy = copy.deepcopy

        def _counting_deepcopy(obj, memo=None):
            nonlocal deepcopy_calls
            deepcopy_calls += 1
            return real_deepcopy(obj, memo)

        monkeypatch.setattr(pic.copy, "deepcopy", _counting_deepcopy)

        for ns in ("market_load", "events_scored", "sports_futures_scored"):
            deepcopy_calls = 0
            key = ("k", ns)
            built = await pic.get_or_build(ns, key, AsyncMock(return_value=real_deepcopy(payload)))
            assert deepcopy_calls == 0
            assert isinstance(pic._store[ns][key][1], pic._CompressedL1Entry)
            assert built["rows"][0]["prob"] == Decimal("0.625000")

            deepcopy_calls = 0
            hit1 = await pic.get_or_build(ns, key, AsyncMock(side_effect=AssertionError("no rebuild")))
            assert deepcopy_calls == 0
            assert hit1["rows"][0]["at"] == when
            assert hit1["rows"][0]["tags"] == ("nfl", "playoffs")

            # Mutating returned copy must not leak into subsequent L1 hits.
            hit1["rows"][0]["id"] = 999
            hit2 = await pic.get_or_build(ns, key, AsyncMock(side_effect=AssertionError("no rebuild")))
            assert hit2["rows"][0]["id"] == 1

        # Fallback: direct plain dict injection into _store still serves safely.
        injected_key = ("manual",)
        pic._store["market_load"][injected_key] = (time.monotonic(), {"injected": True})
        injected = await pic.get_or_build(
            "market_load", injected_key, AsyncMock(side_effect=AssertionError("no rebuild"))
        )
        assert injected == {"injected": True}

        # sports_metadata must stay uncompressed plain dict (contract for #10090 integration tests).
        sm_key = ("sm",)
        await pic.get_or_build("sports_metadata", sm_key, AsyncMock(return_value={"rows": [[1, when]]}))
        assert isinstance(pic._store["sports_metadata"][sm_key][1], dict)
    finally:
        pic.clear_shared_builds()


@pytest.mark.asyncio
async def test_pic_peek_shared_build_materializes_compressed_l1(monkeypatch):
    pic.clear_shared_builds()
    monkeypatch.setenv("FEED_SHARED_BUILD_CROSS_WORKER", "0")
    try:
        payload = {"rows": [{"id": 7, "prob": Decimal("0.42")}]}
        await pic.get_or_build("market_load", ("peek",), AsyncMock(return_value=copy.deepcopy(payload)))
        assert isinstance(pic._store["market_load"][("peek",)][1], pic._CompressedL1Entry)
        peeked = pic.peek_shared_build("market_load")
        assert isinstance(peeked, dict)
        assert peeked == payload
    finally:
        pic.clear_shared_builds()


def test_expunge_helpers_release_async_session_rows_and_ignore_non_sessions():
    r1, r2 = object(), object()
    db_session = MagicMock(spec=AsyncSession)
    events_route._expunge_orm_rows(db_session, [r1, r2])
    assert db_session.expunge.call_args_list == [call(r1), call(r2)]

    db_session2 = MagicMock(spec=AsyncSession)
    feed_route._expunge_feed_orm_rows(db_session2, [r1, r2])
    assert db_session2.expunge.call_args_list == [call(r1), call(r2)]

    # Plain non-AsyncSession test doubles must no-op without raising.
    events_route._expunge_orm_rows(object(), [r1])
    feed_route._expunge_feed_orm_rows(object(), [r1])


@pytest.mark.asyncio
async def test_rebuild_game_markets_writes_compressed_memo_and_resets_http_only():
    _clear_gm()
    rc = _FakeRedis()
    fake_session = AsyncMock()

    class _SessionCM:
        async def __aenter__(self):
            return fake_session

        async def __aexit__(self, exc_type, exc, tb):
            return False

    built_body = {
        "event_id": 15176005,
        "status": "completed",
        "totals": [],
        "player_props": [{"market_name": f"Line {i}", "notes": "shared " * 8} for i in range(60)],
        "spreads": [],
        "matchups": [],
        "other": [],
        "pace": None,
        "props_script": [],
    }
    try:
        assert events_route._GAME_MARKETS_HTTP_ONLY.get() is False
        with (
            patch("app.services.database.async_session_maker", return_value=_SessionCM()),
            patch.object(gmc, "get_client", return_value=rc),
            patch.object(gmc, "compute_watermark", AsyncMock(return_value=None)),
            patch.object(
                events_route,
                "_build_game_markets",
                AsyncMock(return_value=(built_body, "completed", [])),
            ),
        ):
            await events_route._rebuild_game_markets(15176005)
        assert isinstance(
            events_route._game_markets_cache[15176005][3],
            events_route._CompressedGameMarketsMemo,
        )
        assert events_route._GAME_MARKETS_HTTP_ONLY.get() is False
    finally:
        _clear_gm()
