"""Tests for #14515 Step 1 — Sports tab per-day endpoint (`GET /api/feed/sports-day`)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

from app.main import app
from app.models import Event, Sport
from app.models.models import Base
from app.services import get_db
from app.services.anchor_channel import duplicate_tag
from app.utils import request_cache as _rc
from app.utils.sports_day_feed import (
    build_sports_day_candidate_query,
    resolve_sports_day_window,
    sort_and_dedupe_sports_day_items,
    sports_day_cache_key,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(_type, compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


class _AsyncSessionAdapter:
    """Minimal AsyncSession wrapper over an in-memory SQLite Session."""

    def __init__(self, sync_session: Session):
        self._s = sync_session

    async def execute(self, statement, params=None):
        if params is not None:
            return self._s.execute(statement, params)
        return self._s.execute(statement)

    def expunge(self, instance):
        self._s.expunge(instance)

    async def close(self):
        self._s.close()


def _make_sport(id_: int, key: str, name: str, group: str) -> Sport:
    return Sport(id=id_, key=key, name=name, group=group, active=True)


def _make_event(
    *,
    id_: int,
    sport_id: int,
    home: str,
    away: str,
    commence_time: datetime,
    status: str,
    home_prob: float | None = None,
    home_score: int | None = None,
    away_score: int | None = None,
    tags: list[str] | None = None,
    llm_importance: str = "normal",
    raw_ei: float | None = None,
) -> Event:
    sources = (
        {
            "betting": {
                "value": home_prob,
                "updated_at": "2025-01-15T19:50:00+00:00",
            }
        }
        if home_prob is not None
        else None
    )
    return Event(
        id=id_,
        sport_id=sport_id,
        home_team_name=home,
        away_team_name=away,
        commence_time=commence_time,
        status=status,
        home_score=home_score,
        away_score=away_score,
        opening_home_probability=home_prob,
        opening_away_probability=round(1.0 - home_prob, 4) if home_prob is not None else None,
        closing_home_probability=home_prob,
        closing_away_probability=round(1.0 - home_prob, 4) if home_prob is not None else None,
        win_probability_sources=sources,
        event_tags=tags or [],
        llm_importance=llm_importance,
        raw_ei=raw_ei,
    )


def test_resolve_sports_day_window_partitions_days_handles_dst_and_rejects_bad_inputs() -> None:
    now = datetime(2025, 1, 15, 20, 0, tzinfo=timezone.utc)  # Jan 15 12:00 PM PST

    yest = resolve_sports_day_window("2025-01-14", tz="America/Los_Angeles", now=now)
    today = resolve_sports_day_window("2025-01-15", tz="America/Los_Angeles", now=now)
    sun = resolve_sports_day_window("2025-01-19", tz="America/Los_Angeles", now=now)

    assert yest.day_kind == "past"
    assert today.day_kind == "today"
    assert sun.day_kind == "future"
    assert yest.day_start_utc == datetime(2025, 1, 14, 8, 0, tzinfo=timezone.utc)
    assert yest.day_end_utc == today.day_start_utc
    assert today.day_end_utc == datetime(2025, 1, 16, 8, 0, tzinfo=timezone.utc)

    # US fall-back DST day (2025-11-02) spans 25 hours in America/Los_Angeles.
    dst_now = datetime(2025, 11, 2, 18, 0, tzinfo=timezone.utc)
    dst_today = resolve_sports_day_window("2025-11-02", tz="America/Los_Angeles", now=dst_now)
    assert dst_today.day_end_utc - dst_today.day_start_utc == timedelta(hours=25)

    # Resolved UTC window + sorted sport IDs drive cache keys, so IANA tz and -480 share a key.
    off_w = resolve_sports_day_window("2025-01-14", utc_offset_minutes=-480, now=now)
    assert off_w.day_start_utc == yest.day_start_utc
    assert sports_day_cache_key(off_w) == sports_day_cache_key(yest)
    assert sports_day_cache_key(yest, sport_ids=[5, 1]) == sports_day_cache_key(
        off_w, sport_ids=[1, 5, 1]
    )

    for bad_args in (
        ("not-a-date", None, None),
        ("2025-01-10", "America/Los_Angeles", None),  # > 2 days past
        ("2025-01-28", "America/Los_Angeles", None),  # > 8 days future
        ("2025-01-15", "Mars/Olympus_Mons", None),    # unknown IANA tz
        ("2025-01-15", None, -900),                   # invalid UTC offset
        ("2025-01-15", None, -466),                   # non-15-minute offset
    ):
        with pytest.raises(ValueError):
            resolve_sports_day_window(
                bad_args[0], tz=bad_args[1], utc_offset_minutes=bad_args[2], now=now
            )


def test_build_sports_day_candidate_query_compiles_for_postgres_without_box_score() -> None:
    now = datetime(2025, 1, 15, 20, 0, tzinfo=timezone.utc)
    window = resolve_sports_day_window("2025-01-14", tz="America/Los_Angeles", now=now)
    stmt = build_sports_day_candidate_query(window, now=now)
    compiled_obj = stmt.compile(dialect=postgresql.dialect())
    compiled = str(compiled_obj).lower()

    assert "events.commence_time >=" in compiled
    assert "events.commence_time <" in compiled
    assert 'lower(sports."group") !=' in compiled
    assert "esports" in [str(v).lower() for v in compiled_obj.params.values()]
    assert "box_score_data" not in compiled


def test_sort_and_dedupe_sports_day_items_never_repeats_ids_and_ranks_highest_first() -> None:
    items = [
        {"type": "event", "score": 40, "data": {"id": 2, "commence_time": "2025-01-14T23:00:00Z"}},
        {"type": "event", "score": 85, "data": {"id": 1, "commence_time": "2025-01-14T20:00:00Z"}},
        {"type": "event", "score": 85, "data": {"id": 1, "commence_time": "2025-01-14T20:00:00Z"}},
        {"type": "event", "score": 60, "data": {"id": 3, "commence_time": "2025-01-14T19:00:00Z"}},
    ]
    out = sort_and_dedupe_sports_day_items(items)
    assert [it["data"]["id"] for it in out] == [1, 3, 2]


@pytest.mark.asyncio
async def test_sports_day_route_serves_yesterday_and_future_days_without_repeats_or_drops(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("WARNING")
    now = datetime(2025, 1, 15, 20, 0, tzinfo=timezone.utc)  # Jan 15 12:00 PM PST
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine, tables=[Sport.__table__, Event.__table__])
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    with SessionLocal() as seed:
        seed.add_all(
            [
                _make_sport(1, "basketball_nba", "NBA", "Basketball"),
                _make_sport(2, "americanfootball_nfl", "NFL", "Football"),
                _make_sport(3, "esports_cs2", "CS2", "esports"),
            ]
        )
        seed.add_all(
            [
                # Yesterday afternoon PT (Jan 14 23:00Z = 3:00 PM PST) — ordinary completed final.
                _make_event(
                    id_=101,
                    sport_id=1,
                    home="Boston Celtics",
                    away="Miami Heat",
                    commence_time=datetime(2025, 1, 14, 23, 0, tzinfo=timezone.utc),
                    status="completed",
                    home_prob=0.68,
                    home_score=112,
                    away_score=101,
                ),
                # Yesterday late-night PT (Jan 15 06:30Z = Jan 14 10:30 PM PST):
                # belongs to Jan 14 in America/Los_Angeles and Jan 15 in UTC!
                # Marked marquee + high raw_ei so cap=1 keeps this later marquee game.
                _make_event(
                    id_=102,
                    sport_id=1,
                    home="Los Angeles Lakers",
                    away="Denver Nuggets",
                    commence_time=datetime(2025, 1, 15, 6, 30, tzinfo=timezone.utc),
                    status="closed",
                    home_prob=0.45,
                    home_score=104,
                    away_score=109,
                    llm_importance="marquee",
                    raw_ei=91.0,
                ),
                # Yesterday esports final — must be excluded from Sports tab.
                _make_event(
                    id_=103,
                    sport_id=3,
                    home="Team A",
                    away="Team B",
                    commence_time=datetime(2025, 1, 14, 21, 0, tzinfo=timezone.utc),
                    status="completed",
                    home_prob=0.55,
                    home_score=2,
                    away_score=0,
                ),
                # Proven duplicate of 101 — must be excluded by not_a_proven_duplicate.
                _make_event(
                    id_=104,
                    sport_id=1,
                    home="Boston Celtics",
                    away="Miami Heat",
                    commence_time=datetime(2025, 1, 14, 23, 1, tzinfo=timezone.utc),
                    status="completed",
                    home_prob=0.68,
                    home_score=112,
                    away_score=101,
                    tags=[duplicate_tag(101)],
                ),
                # Today live game PT (Jan 15 19:00Z = Jan 15 11:00 AM PST).
                _make_event(
                    id_=201,
                    sport_id=1,
                    home="New York Knicks",
                    away="Chicago Bulls",
                    commence_time=datetime(2025, 1, 15, 19, 0, tzinfo=timezone.utc),
                    status="live",
                    home_prob=0.61,
                    home_score=54,
                    away_score=48,
                ),
                # Sunday (Jan 19) upcoming NFL games with probability.
                _make_event(
                    id_=301,
                    sport_id=2,
                    home="Buffalo Bills",
                    away="Baltimore Ravens",
                    commence_time=datetime(2025, 1, 19, 23, 30, tzinfo=timezone.utc),
                    status="scheduled",
                    home_prob=0.52,
                ),
                # Sunday upcoming unpriced game (no odds yet) — skipped downstream cleanly.
                _make_event(
                    id_=302,
                    sport_id=2,
                    home="Detroit Lions",
                    away="Los Angeles Rams",
                    commence_time=datetime(2025, 1, 20, 1, 0, tzinfo=timezone.utc),  # 5 PM PST Jan 19
                    status="scheduled",
                    home_prob=None,
                ),
            ]
        )
        seed.commit()

    from app.routes import feed as feed_route

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is None else now.astimezone(tz)

    monkeypatch.setattr(feed_route, "datetime", _FrozenDateTime)

    # Lightweight stubbing of heavy secondary enrichment & Redis cache so the real
    # route + SQL query + card serializer run cleanly in-memory.
    async def _no_unified_reads(_db, events, **_kwargs):
        return SimpleNamespace(
            events=events,
            by_id={},
            fold_result=SimpleNamespace(dropped_ids=[], folded_count=0, merged_sources=[]),
        )

    monkeypatch.setattr(
        "app.utils.unified_game_read.load_unified_game_reads", _no_unified_reads
    )
    monkeypatch.setattr(
        feed_route, "_get_championship_probabilities", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        feed_route,
        "_attach_feed_venue_settlement",
        AsyncMock(return_value="nothing_askable"),
    )
    monkeypatch.setattr(
        feed_route, "_attach_card_projected_pairs", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        feed_route, "_attach_pregame_projections", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        feed_route, "read_prematch_priors", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        "app.utils.feed_snapshot_fallback.read_snapshot_fallbacks",
        AsyncMock(return_value={}),
    )

    redis_store: dict[str, str] = {}

    class _MemRedis:
        async def get(self, key: str):
            return redis_store.get(key)

        async def setex(self, key: str, _ttl: int, val: str):
            redis_store[key] = val
            return True

    mem_redis = _MemRedis()
    monkeypatch.setattr(_rc, "get_shared_async_redis", AsyncMock(return_value=mem_redis))
    monkeypatch.setattr(
        _rc, "bounded_redis_call", lambda fn, **_kw: _run_redis_fn(fn)
    )
    monkeypatch.setattr(
        _rc, "schedule_background", lambda coro: asyncio.ensure_future(coro)
    )

    async def _override_db():
        with SessionLocal() as s:
            yield _AsyncSessionAdapter(s)

    prior_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Yesterday in America/Los_Angeles gets both 101 and late-night 102, excluding esports/dup.
            r_yest = await client.get(
                "/api/feed/sports-day",
                params={"day": "2025-01-14", "tz": "America/Los_Angeles"},
            )
            assert r_yest.status_code == 200, r_yest.text
            assert r_yest.headers.get("X-Feed-Cache") == "miss"
            body_yest = r_yest.json()
            assert body_yest["day"] == "2025-01-14"
            assert body_yest["day_kind"] == "past"
            assert body_yest["timezone"] == "America/Los_Angeles"
            yest_ids = {item["data"]["id"] for item in body_yest["items"]}
            assert yest_ids == {101, 102}
            assert body_yest["candidate_count"] == 2
            assert body_yest["truncated"] is False
            assert body_yest["total"] == len(body_yest["items"]) == 2
            # Public item contract: zero underscore keys leaked.
            assert not any(k.startswith("_") for it in body_yest["items"] for k in it["data"])

            # 2. Today in PT excludes yesterday's late-night 102 (disjoint day boundaries!).
            r_today_pt = await client.get(
                "/api/feed/sports-day",
                params={"day": "2025-01-15", "tz": "America/Los_Angeles"},
            )
            assert r_today_pt.status_code == 200
            today_pt_ids = {it["data"]["id"] for it in r_today_pt.json()["items"]}
            assert today_pt_ids == {201}
            assert yest_ids.isdisjoint(today_pt_ids)

            # 3. Same UTC day includes 102 because 06:30Z is Jan 15 in UTC.
            r_today_utc = await client.get(
                "/api/feed/sports-day",
                params={"day": "2025-01-15", "tz": "UTC"},
            )
            assert r_today_utc.status_code == 200
            assert {it["data"]["id"] for it in r_today_utc.json()["items"]} == {102, 201}

            # 4. Sunday future day returns priced NFL game 301 and excludes unpriced 302,
            # logging the dropped candidate ID loudly.
            caplog.clear()
            r_sun = await client.get(
                "/api/feed/sports-day",
                params={"day": "2025-01-19", "tz_offset_minutes": -480},
            )
            assert r_sun.status_code == 200, r_sun.text
            sun_body = r_sun.json()
            assert sun_body["day_kind"] == "future"
            assert sun_body["candidate_count"] == 2
            assert sun_body["truncated"] is False
            assert sun_body["total"] == 1
            assert [it["data"]["id"] for it in sun_body["items"]] == [301]
            assert "sports_day scoring dropped" in caplog.text
            assert "302" in caplog.text

            # 5. Cache key shares tz=America/Los_Angeles and utc_offset_minutes=-480!
            await asyncio.sleep(0)
            r_hit = await client.get(
                "/api/feed/sports-day",
                params={"day": "2025-01-14", "tz": "America/Los_Angeles"},
            )
            assert r_hit.status_code == 200
            assert r_hit.headers.get("X-Feed-Cache") == "hit"
            assert r_hit.json() == body_yest

            r_off_hit = await client.get(
                "/api/feed/sports-day",
                params={"day": "2025-01-14", "utc_offset_minutes": -480},
            )
            assert r_off_hit.status_code == 200
            assert r_off_hit.headers.get("X-Feed-Cache") == "hit"
            assert r_off_hit.json() == {**body_yest, "timezone": "UTC-08:00"}

            # 6. Sport filter resolves sorted IDs (nba / NBA / basketball_nba share cache)
            # and escapes % and _ wildcards cleanly.
            r_sp1 = await client.get(
                "/api/feed/sports-day",
                params={"day": "2025-01-14", "tz": "America/Los_Angeles", "sport": "nba"},
            )
            assert r_sp1.status_code == 200
            assert r_sp1.headers.get("X-Feed-Cache") == "miss"
            assert {it["data"]["id"] for it in r_sp1.json()["items"]} == {101, 102}
            await asyncio.sleep(0)

            for alias in ("NBA", "basketball_nba"):
                r_alias = await client.get(
                    "/api/feed/sports-day",
                    params={"day": "2025-01-14", "tz": "America/Los_Angeles", "sport": alias},
                )
                assert r_alias.status_code == 200
                assert r_alias.headers.get("X-Feed-Cache") == "hit"
                assert r_alias.json() == r_sp1.json()

            for wildcard in ("%", "n_a"):
                r_wc = await client.get(
                    "/api/feed/sports-day",
                    params={"day": "2025-01-14", "tz": "America/Los_Angeles", "sport": wildcard},
                )
                assert r_wc.status_code == 200
                wc_body = r_wc.json()
                assert wc_body["candidate_count"] == 0
                assert wc_body["truncated"] is False
                assert wc_body["total"] == 0
                assert wc_body["items"] == []

            # 7. Cap keeps later marquee/higher-EI games ahead of earlier ordinary ones
            # and exposes candidate_count + truncated=True + warning log.
            from app.utils import sports_day_feed as _sdf

            redis_store.clear()
            caplog.clear()
            monkeypatch.setattr(_sdf, "SPORTS_DAY_SAFETY_CAP", 1)
            r_cap = await client.get(
                "/api/feed/sports-day",
                params={"day": "2025-01-14", "tz": "America/Los_Angeles"},
            )
            assert r_cap.status_code == 200
            cap_body = r_cap.json()
            assert cap_body["candidate_count"] == 1
            assert cap_body["truncated"] is True
            assert [it["data"]["id"] for it in cap_body["items"]] == [102]
            assert "truncated=True" in caplog.text

            # 8. Validation errors (including non-15-minute offset -466) return HTTP 400.
            assert (await client.get("/api/feed/sports-day", params={"day": "2025-01-01"})).status_code == 400
            assert (await client.get("/api/feed/sports-day", params={"day": "bad-day"})).status_code == 400
            assert (
                await client.get(
                    "/api/feed/sports-day",
                    params={"day": "2025-01-14", "tz": "Bad/Zone"},
                )
            ).status_code == 400
            for bad_off in ({"utc_offset_minutes": -466}, {"tz_offset_minutes": -466}):
                assert (
                    await client.get(
                        "/api/feed/sports-day",
                        params={"day": "2025-01-14", **bad_off},
                    )
                ).status_code == 400
            assert (
                await client.get(
                    "/api/feed/sports-day",
                    params={
                        "day": "2025-01-14",
                        "utc_offset_minutes": -480,
                        "tz_offset_minutes": -300,
                    },
                )
            ).status_code == 400
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)
        _rc._reset_inflight_for_tests()
        engine.dispose()


async def _run_redis_fn(fn):
    val = await fn()
    return _rc.RedisResult(_rc.OK if val is not None else _rc.MISS, val)


def test_sports_day_ttl_by_day_kind():
    from app.utils.sports_day_feed import sports_day_ttl_seconds

    assert sports_day_ttl_seconds("today") == 60
    assert sports_day_ttl_seconds("future") == 300
    assert sports_day_ttl_seconds("past") == 600


def test_sports_day_slim_item_strips_heavy_blobs_and_keeps_settled_prematch():
    from app.utils.sports_day_feed import publish_sports_day_items

    future_card = {
        "type": "event",
        "score": 60.0,
        "data": {
            "id": 10,
            "external_id": "ext-10",
            "sport": "nba",
            "sport_name": "NBA",
            "home_team": "Home",
            "away_team": "Away",
            "commence_time": "2025-01-19T23:00:00+00:00",
            "status": "scheduled",
            "current_odds": {"home_probability": 0.6, "away_probability": 0.4},
            "opening_odds": {"home_probability": 0.55},
            "prematch_odds": {"home_probability": 0.58, "source": "kalshi"},
            "win_probability_sources": {"betting": 0.6},
            "event_tags": ["nba", "marquee"],
            "confidence_signals": {"books": 8},
            "source_mark": {"label": "Books"},
            "hero_probability": 0.6,
            "hero_probability_away": 0.4,
            "_internal_rank": 1,
        },
    }
    settled_card = {
        "type": "event",
        "score": 70.0,
        "data": {
            "id": 11,
            "external_id": "ext-11",
            "sport": "nba",
            "sport_name": "NBA",
            "home_team": "Home2",
            "away_team": "Away2",
            "commence_time": "2025-01-14T23:00:00+00:00",
            "status": "completed",
            "home_score": 110,
            "away_score": 102,
            "current_odds": {"home_probability": 1.0, "away_probability": 0.0},
            "opening_odds": {"home_probability": 0.52},
            "prematch_odds": {"home_probability": 0.54, "source": "kalshi"},
            "win_probability_sources": {"betting": 0.54},
            "event_tags": ["nba"],
            "confidence_signals": {"books": 6},
        },
    }

    live_card = {
        "type": "event",
        "score": 85.0,
        "data": {
            "id": 12,
            "external_id": "ext-12",
            "sport": "nba",
            "sport_name": "NBA",
            "home_team": "Home3",
            "away_team": "Away3",
            "commence_time": "2025-01-15T22:00:00+00:00",
            "status": "live",
            "home_score": 55,
            "away_score": 51,
            "current_odds": {"home_probability": 0.62, "away_probability": 0.38},
            "opening_odds": {"home_probability": 0.50},
            "prematch_odds": {"home_probability": 0.53, "source": "kalshi"},
            "win_probability_sources": {"betting": 0.61},
            "event_tags": ["nba", "live"],
            "confidence_signals": {"books": 7},
            "source_mark": {"label": "Books"},
            "hero_probability": 0.62,
            "hero_probability_away": 0.38,
        },
    }

    def _strip_private(card):
        for k in [k for k in card["data"] if k.startswith("_")]:
            card["data"].pop(k)

    out = publish_sports_day_items([future_card, settled_card, live_card], _strip_private)
    by_id = {c["data"]["id"]: c["data"] for c in out}

    for k in ("win_probability_sources", "event_tags", "confidence_signals"):
        assert k not in by_id[10]
        assert k not in by_id[11]
        assert k not in by_id[12]
    assert "_internal_rank" not in by_id[10]
    assert by_id[10]["opening_odds"] == {"home_probability": 0.55}
    assert by_id[11]["opening_odds"] == {"home_probability": 0.52}
    assert by_id[12]["opening_odds"] == {"home_probability": 0.50}
    assert "prematch_odds" not in by_id[10]
    assert by_id[11]["prematch_odds"] == {"home_probability": 0.54, "source": "kalshi"}
    assert by_id[12]["prematch_odds"] == {"home_probability": 0.53, "source": "kalshi"}
    assert by_id[10]["source_mark"] == {"label": "Books"}
    assert by_id[10]["hero_probability"] == 0.6


@pytest.mark.asyncio
async def test_sports_day_cold_300_candidates_under_budget_and_compact(monkeypatch):
    """300-candidate guard: tight SQL statement ceiling, cache-only champ probs, compact payload."""
    import json
    import time as _time

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    now = datetime(2025, 1, 15, 19, 0, tzinfo=timezone.utc)

    with SessionLocal() as seed:
        seed.add(_make_sport(1, "basketball_nba", "NBA", "Basketball"))
        rows = [
            _make_event(
                id_=1000 + i,
                sport_id=1,
                home=f"Home Team {i}",
                away=f"Away Team {i}",
                commence_time=datetime(2025, 1, 19, 18, 0, tzinfo=timezone.utc)
                + timedelta(minutes=i % 240),
                status="scheduled",
                home_prob=0.45 + ((i % 10) * 0.01),
                tags=["nba", "scheduled", f"tag_{i}"],
                raw_ei=50.0 + (i % 30),
            )
            for i in range(300)
        ]
        seed.add_all(rows)
        seed.commit()

    from app.routes import feed as feed_route

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is None else now.astimezone(tz)

    monkeypatch.setattr(feed_route, "datetime", _FrozenDateTime)

    async def _no_unified_reads(_db, events, **_kwargs):
        return SimpleNamespace(
            events=events,
            by_id={},
            fold_result=SimpleNamespace(dropped_ids=[], folded_count=0, merged_sources=[]),
        )

    champ_db_mock = AsyncMock(return_value={})
    champ_full_mock = AsyncMock(return_value={})
    monkeypatch.setattr(feed_route, "_champ_prob_cache", None)
    monkeypatch.setattr(feed_route, "_champ_prob_cache_ts", 0.0)
    monkeypatch.setattr(feed_route.champ_cache, "read", lambda: ({1: 0.25}, _time.time()))
    monkeypatch.setattr("app.utils.unified_game_read.load_unified_game_reads", _no_unified_reads)
    monkeypatch.setattr(feed_route, "_query_championship_probabilities", champ_db_mock)
    monkeypatch.setattr(feed_route, "_get_championship_probabilities", champ_full_mock)
    monkeypatch.setattr(feed_route, "_attach_feed_venue_settlement", AsyncMock(return_value="ok"))
    monkeypatch.setattr(feed_route, "_attach_card_projected_pairs", AsyncMock(return_value=None))
    monkeypatch.setattr(feed_route, "_attach_pregame_projections", AsyncMock(return_value=None))
    monkeypatch.setattr(feed_route, "read_prematch_priors", AsyncMock(return_value={}))
    monkeypatch.setattr("app.utils.feed_snapshot_fallback.read_snapshot_fallbacks", AsyncMock(return_value={}))

    redis_store: dict[str, str] = {}

    class _MemRedis:
        async def get(self, key: str):
            return redis_store.get(key)

        async def setex(self, key: str, _ttl: int, val: str):
            redis_store[key] = val
            return True

    monkeypatch.setattr(_rc, "get_shared_async_redis", AsyncMock(return_value=_MemRedis()))
    monkeypatch.setattr(_rc, "bounded_redis_call", lambda fn, **_kw: _run_redis_fn(fn))
    monkeypatch.setattr(_rc, "schedule_background", lambda coro: asyncio.ensure_future(coro))

    exec_counts = {"db_execute": 0}

    class _CountingAsyncSession(_AsyncSessionAdapter):
        async def execute(self, statement, params=None):
            exec_counts["db_execute"] += 1
            return await super().execute(statement, params)

    async def _override_db():
        with SessionLocal() as s:
            yield _CountingAsyncSession(s)

    prior_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            started = _time.perf_counter()
            resp = await client.get(
                "/api/feed/sports-day",
                params={"day": "2025-01-19", "tz": "America/Los_Angeles"},
            )
            elapsed_s = _time.perf_counter() - started

        assert resp.status_code == 200, resp.text
        assert resp.headers.get("X-Feed-Cache") == "miss"
        assert exec_counts["db_execute"] <= 4, f"too many DB statements: {exec_counts['db_execute']}"
        assert champ_db_mock.await_count == 0
        assert champ_full_mock.await_count == 0
        assert feed_route._champ_prob_cache == {1: 0.25}
        assert elapsed_s < 15.0
        body = resp.json()
        assert body["candidate_count"] == 300
        assert body["total"] == 300
        assert body["truncated"] is False
        sample = body["items"][0]["data"]
        for dropped_key in ("win_probability_sources", "event_tags", "confidence_signals", "prematch_odds"):
            assert dropped_key not in sample
        assert "opening_odds" in sample
        encoded_bytes = len(json.dumps(body))
        assert encoded_bytes / len(body["items"]) < 1400
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)
        _rc._reset_inflight_for_tests()
        engine.dispose()


@pytest.mark.asyncio
async def test_prewarm_sports_day_upcoming_skips_warm_and_builds_cold(monkeypatch):
    import importlib
    from contextlib import asynccontextmanager

    pcp = importlib.import_module("app.tasks.precompute_category_pages")
    from app.utils.sports_day_feed import (
        SPORTS_DAY_PREWARM_DAY_OFFSETS,
        SPORTS_DAY_PREWARM_SCOPE_KEY,
        SPORTS_DAY_PREWARM_TIMEZONES,
        resolve_sports_day_window,
        sports_day_cache_key,
    )

    fixed_now = datetime(2025, 1, 15, 19, 0, tzinfo=timezone.utc)
    expected_warm_key = sports_day_cache_key(
        resolve_sports_day_window("2025-01-16", tz="America/Los_Angeles", now=fixed_now)
    )

    class _FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now if tz is None else fixed_now.astimezone(tz)

    calls: list[tuple[str, str, bool]] = []

    async def _fake_route(
        *,
        request,
        response,
        day,
        tz,
        utc_offset_minutes=None,
        tz_offset_minutes=None,
        sport=None,
        db,
    ):
        assert utc_offset_minutes is None
        assert tz_offset_minutes is None
        assert sport is None
        calls.append((day, tz, bool(request.scope.get(SPORTS_DAY_PREWARM_SCOPE_KEY))))
        return {"day": day, "total": 1, "items": []}

    @asynccontextmanager
    async def _fake_session():
        yield object()

    class _FakeRC:
        def ttl(self, key: str):
            return 220 if key == expected_warm_key else -2

    monkeypatch.setattr("app.routes.feed.get_sports_day_feed", _fake_route)
    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    with pytest.MonkeyPatch.context() as mp:
        # Freeze pcp._prewarm_sports_day_upcoming's `from datetime import datetime`.
        import datetime as _dt_mod

        mp.setattr(_dt_mod, "datetime", _FrozenDT)
        result = await pcp._prewarm_sports_day_upcoming(deadline_s=15.0, rc=_FakeRC())

    assert -1 in SPORTS_DAY_PREWARM_DAY_OFFSETS
    expected_total = len(SPORTS_DAY_PREWARM_TIMEZONES) * len(SPORTS_DAY_PREWARM_DAY_OFFSETS)
    assert result["skipped"] == 1
    assert result["warmed"] == expected_total - 1
    assert result["failed"] == 0
    assert all(scoped for _, _, scoped in calls)
    assert ("2025-01-14", "America/Los_Angeles", True) in calls
    assert ("2025-01-14", "America/New_York", True) in calls
    assert ("2025-01-16", "America/Los_Angeles", True) not in calls
    assert ("2025-01-16", "America/New_York", True) in calls


def test_prewarm_passes_every_get_sports_day_feed_parameter_explicitly():
    """Every `get_sports_day_feed` parameter must be passed explicitly so FastAPI Query defaults never leak."""
    import ast
    import importlib
    import inspect
    import textwrap

    pcp = importlib.import_module("app.tasks.precompute_category_pages")
    from app.routes.feed import get_sports_day_feed

    expected = set(inspect.signature(get_sports_day_feed).parameters)
    source = textwrap.dedent(inspect.getsource(pcp._prewarm_sports_day_upcoming))
    tree = ast.parse(source)
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "get_sports_day_feed"
    ]
    assert len(calls) == 1
    assert not calls[0].args
    passed = {kw.arg for kw in calls[0].keywords}
    assert expected == passed, f"mismatch: missing={expected - passed}, extra={passed - expected}"


@pytest.mark.asyncio
async def test_prewarm_calls_real_get_sports_day_feed_and_builds_busiest_day_first(monkeypatch):
    """Real route (with FastAPI Query defaults) succeeds and orders busiest day first."""
    import importlib
    from contextlib import asynccontextmanager
    from fastapi.params import Query as _FastAPIQuery

    pcp = importlib.import_module("app.tasks.precompute_category_pages")
    from app.routes import feed as feed_route

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    now = datetime(2025, 1, 15, 19, 0, tzinfo=timezone.utc)

    # Make Jan 18 (+3d PT/ET) much busier than Jan 16 (+1d) or Jan 17 (+2d) or Jan 14 (-1d).
    with SessionLocal() as seed:
        seed.add(_make_sport(1, "basketball_nba", "NBA", "Basketball"))
        rows = [
            _make_event(
                id_=2000 + i,
                sport_id=1,
                home=f"Home {i}",
                away=f"Away {i}",
                commence_time=datetime(2025, 1, 18, 20, 0, tzinfo=timezone.utc),
                status="scheduled",
                home_prob=0.55,
            )
            for i in range(6)
        ] + [
            _make_event(
                id_=2100 + i,
                sport_id=1,
                home=f"Light Home {i}",
                away=f"Light Away {i}",
                commence_time=datetime(2025, 1, 16, 20, 0, tzinfo=timezone.utc),
                status="scheduled",
                home_prob=0.52,
            )
            for i in range(2)
        ]
        seed.add_all(rows)
        seed.commit()

    class _FrozenDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is None else now.astimezone(tz)

    @asynccontextmanager
    async def _real_session():
        with SessionLocal() as s:
            yield _AsyncSessionAdapter(s)

    seen_calls: list[tuple[str, str, str]] = []
    real_route = feed_route.get_sports_day_feed

    async def _wrapped_real_route(**kwargs):
        resp = kwargs["response"]
        out = await real_route(**kwargs)
        seen_calls.append(
            (kwargs["day"], kwargs["tz"], resp.headers.get("X-Feed-Stages", ""))
        )
        return out

    # Also verify calling real get_sports_day_feed directly with omitted Query defaults succeeds.
    async def _no_ugr(_db, events, **_kwargs):
        return SimpleNamespace(
            events=events,
            by_id={},
            fold_result=SimpleNamespace(dropped_ids=[], folded_count=0, merged_sources=[]),
        )

    class _ColdRC:
        def ttl(self, _key: str):
            return -2

    monkeypatch.setattr(feed_route, "datetime", _FrozenDT)
    monkeypatch.setattr(feed_route, "get_sports_day_feed", _wrapped_real_route)
    monkeypatch.setattr(feed_route.champ_cache, "read", lambda: ({1: 0.25}, 1.0))
    monkeypatch.setattr("app.utils.unified_game_read.load_unified_game_reads", _no_ugr)
    monkeypatch.setattr(feed_route, "_attach_feed_venue_settlement", AsyncMock(return_value="ok"))
    monkeypatch.setattr(feed_route, "_attach_card_projected_pairs", AsyncMock(return_value=None))
    monkeypatch.setattr(feed_route, "_attach_pregame_projections", AsyncMock(return_value=None))
    monkeypatch.setattr(feed_route, "read_prematch_priors", AsyncMock(return_value={}))
    monkeypatch.setattr("app.utils.feed_snapshot_fallback.read_snapshot_fallbacks", AsyncMock(return_value={}))
    monkeypatch.setattr(_rc, "get_shared_async_redis", AsyncMock(return_value=None))
    monkeypatch.setattr("app.tasks.base.get_task_session", _real_session)

    try:
        from starlette.requests import Request
        from starlette.responses import Response

        direct_req = Request({"type": "http", "headers": [], "query_string": b""})
        direct_resp = Response()
        with SessionLocal() as s:
            direct_payload = await real_route(
                request=direct_req,
                response=direct_resp,
                day="2025-01-18",
                tz="America/Los_Angeles",
                utc_offset_minutes=_FastAPIQuery(None),
                tz_offset_minutes=_FastAPIQuery(None),
                sport=_FastAPIQuery(None),
                db=_AsyncSessionAdapter(s),
            )
        assert direct_payload["total"] == 6
        assert "sports_day.candidate_query=" in direct_resp.headers.get("X-Feed-Stages", "")

        import datetime as _dt_mod

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(_dt_mod, "datetime", _FrozenDT)
            res = await pcp._prewarm_sports_day_upcoming(deadline_s=15.0, rc=_ColdRC())

        assert res["outcome"] == "ok"
        assert res["failed"] == 0
        assert seen_calls[0][0] == "2025-01-18"
        assert "sports_day.candidate_query=" in seen_calls[0][2]
    finally:
        _rc._reset_inflight_for_tests()
        engine.dispose()


def test_prewarm_zero_filled_records_task_failure_in_tracked_run(monkeypatch):
    """#14515: when every Sports-day key fails in prewarm, _tracked_run records FAILED, never success."""
    import importlib
    from contextlib import asynccontextmanager

    pcp = importlib.import_module("app.tasks.precompute_category_pages")
    import app.tasks as tasks_mod
    import app.tasks.redis_state as redis_state_mod

    @asynccontextmanager
    async def _fake_session():
        yield object()

    async def _always_broken_route(**_kwargs):
        raise AttributeError("'Query' object has no attribute 'strip'")

    async def _ok_base():
        return 100

    async def _ok_champ():
        return {"outcome": "ok", "teams": 10}

    async def _ok_roundups():
        return {"outcome": "ok", "warmed": 1}

    class _FakeRC:
        def get(self, _key):
            return None

        def ttl(self, _key):
            return -2

        def setex(self, *_args, **_kwargs):
            return True

    recorded_success = []
    recorded_failure = []
    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr("app.routes.feed.get_sports_day_feed", _always_broken_route)
    monkeypatch.setattr(pcp, "_publish_discover_candidate_base", _ok_base)
    monkeypatch.setattr(pcp, "_prewarm_championship_probabilities", _ok_champ)
    monkeypatch.setattr(pcp, "_prewarm_standing_roundups", _ok_roundups)
    monkeypatch.setattr(pcp, "_prewarm_targets", lambda: [])
    monkeypatch.setattr(
        pcp, "_prewarm_machinery_roundups", AsyncMock(return_value={"outcome": "empty", "warmed": 0, "slugs": {}})
    )
    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda *_a, **_kw: _FakeRC())
    monkeypatch.setattr(redis_state_mod, "touch_worker_liveness", lambda: None)
    monkeypatch.setattr(redis_state_mod, "record_task_started", lambda *_a, **_kw: None)
    monkeypatch.setattr(redis_state_mod, "record_task_label", lambda *_a, **_kw: None)
    monkeypatch.setattr(redis_state_mod, "record_task_success", lambda *a, **kw: recorded_success.append((a, kw)))
    monkeypatch.setattr(redis_state_mod, "record_task_failure", lambda *a, **kw: recorded_failure.append((a, kw)))

    result = tasks_mod._tracked_run(
        "precompute_discover_candidate_base",
        pcp._precompute_discover_candidate_base(),
    )
    assert result["terminal"] == "failed"
    assert result["sports_day"]["warmed"] == 0
    assert result["sports_day"]["failed"] > 0
    assert recorded_success == []
    assert len(recorded_failure) == 1


def test_worker_ready_enqueues_sports_day_prewarm_only_on_discover_base_lane(monkeypatch):
    from threading import Event
    from unittest.mock import Mock
    from celery.signals import worker_ready
    import app.tasks as tasks_mod

    started_evt = Event()
    released_evt = Event()
    finished_evt = Event()

    def _fake_runner():
        started_evt.set()
        released_evt.wait(5)
        finished_evt.set()

    monkeypatch.setenv("SPORTS_DAY_BOOT_PREWARM_ENABLED", "1")
    monkeypatch.setattr(tasks_mod, "_run_sports_day_boot_prewarm", _fake_runner)

    def _send(app_obj, *queues):
        worker_ready.send(
            sender=Mock(
                app=app_obj,
                task_consumer=SimpleNamespace(
                    queues=[SimpleNamespace(name=name) for name in queues]
                ),
            )
        )

    _send(SimpleNamespace(), tasks_mod.DISCOVER_BASE_QUEUE)
    _send(tasks_mod.celery_app, "realtime")
    assert not started_evt.is_set()
    try:
        _send(tasks_mod.celery_app, tasks_mod.DISCOVER_BASE_QUEUE, "background")
        assert started_evt.wait(2)
        assert not finished_evt.is_set(), "worker_ready blocked on boot prewarm thread"
    finally:
        released_evt.set()
    assert finished_evt.wait(2)


def test_sports_day_odds_event_id_filter_skips_completed_and_non_projection_sports():
    from app.utils.sports_day_feed import sports_day_odds_event_id_filter

    now = datetime(2025, 1, 15, 19, 0, tzinfo=timezone.utc)
    past = _make_event(
        id_=1,
        sport_id=1,
        home="A",
        away="B",
        commence_time=now - timedelta(hours=18),
        status="completed",
        home_prob=0.6,
    )
    past.sport = _make_sport(1, "basketball_nba", "NBA", "Basketball")
    past.win_probability_sources = {**(past.win_probability_sources or {}), "betting_book_count": 8}

    hockey_sched = _make_event(
        id_=2,
        sport_id=2,
        home="C",
        away="D",
        commence_time=now + timedelta(hours=18),
        status="scheduled",
        home_prob=0.55,
    )
    hockey_sched.sport = _make_sport(2, "icehockey_nhl", "NHL", "Ice Hockey")
    hockey_sched.win_probability_sources = {
        **(hockey_sched.win_probability_sources or {}),
        "betting_book_count": 6,
    }

    ncaab_sched = _make_event(
        id_=3,
        sport_id=3,
        home="E",
        away="F",
        commence_time=now + timedelta(hours=18),
        status="scheduled",
        home_prob=0.52,
    )
    ncaab_sched.sport = _make_sport(3, "basketball_ncaab", "NCAAB", "Basketball")

    soccer_sched = _make_event(
        id_=4,
        sport_id=4,
        home="G",
        away="H",
        commence_time=now + timedelta(hours=18),
        status="scheduled",
        home_prob=0.45,
    )
    soccer_sched.sport = _make_sport(4, "soccer_epl", "EPL", "Soccer")

    live_nhl = _make_event(
        id_=5,
        sport_id=2,
        home="I",
        away="J",
        commence_time=now - timedelta(minutes=20),
        status="live",
        home_prob=0.65,
    )
    live_nhl.sport = hockey_sched.sport

    kalshi_only_past = _make_event(
        id_=6,
        sport_id=1,
        home="K",
        away="L",
        commence_time=now - timedelta(hours=18),
        status="completed",
        home_prob=None,
    )
    kalshi_only_past.sport = past.sport
    kalshi_only_past.win_probability_sources = {"kalshi": {"value": 0.62}}

    betting_missing_count = _make_event(
        id_=7,
        sport_id=2,
        home="M",
        away="N",
        commence_time=now + timedelta(hours=18),
        status="scheduled",
        home_prob=0.58,
    )
    betting_missing_count.sport = hockey_sched.sport

    filtered = sports_day_odds_event_id_filter(
        [
            past,
            hockey_sched,
            ncaab_sched,
            soccer_sched,
            live_nhl,
            kalshi_only_past,
            betting_missing_count,
        ],
        now=now,
    )
    assert filtered == {3, 4, 5, 7}


def test_run_sports_day_boot_prewarm_uses_25s_deadline(monkeypatch):
    import app.tasks as tasks_mod
    import app.tasks.precompute_category_pages as pcp

    seen_deadlines: list[float] = []

    async def _fake_prewarm(*, deadline_s: float):
        seen_deadlines.append(deadline_s)
        return {"outcome": "ok", "terminal": "complete", "warmed": 8, "failed": 0}

    monkeypatch.setattr(pcp, "_prewarm_sports_day_upcoming", _fake_prewarm)
    tasks_mod._run_sports_day_boot_prewarm()
    assert seen_deadlines == [25.0]


@pytest.mark.asyncio
async def test_score_events_day_events_falls_back_to_betting_book_count_when_filtered(monkeypatch):
    from app.routes import feed as feed_route

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    now = datetime(2025, 1, 15, 19, 0, tzinfo=timezone.utc)

    with SessionLocal() as seed:
        nhl = _make_sport(2, "icehockey_nhl", "NHL", "Ice Hockey")
        ev = _make_event(
            id_=901,
            sport_id=2,
            home="Toronto Maple Leafs",
            away="Montreal Canadiens",
            commence_time=now + timedelta(hours=18),
            status="scheduled",
            home_prob=0.58,
        )
        ev.sport = nhl
        ev.win_probability_sources = {**(ev.win_probability_sources or {}), "betting_book_count": 7}
        seed.add_all([nhl, ev])
        seed.commit()

    seen_filters: list[set[int] | None] = []

    async def _fake_ugr(_db, events, **kwargs):
        seen_filters.append(kwargs.get("odds_event_id_filter"))
        return SimpleNamespace(
            events=events,
            by_id={
                int(e.id): SimpleNamespace(
                    blend_view=e,
                    absorbed_ids=(),
                    three_way_books=None,
                    bookmaker_count=0,
                    snapshots=[],
                    external_sources={},
                )
                for e in events
            },
            fold_result=SimpleNamespace(dropped_ids=[], folded_count=0, merged_sources=[]),
        )

    monkeypatch.setattr("app.utils.unified_game_read.load_unified_game_reads", _fake_ugr)
    monkeypatch.setattr(feed_route, "_get_championship_probabilities", AsyncMock(return_value={}))
    monkeypatch.setattr(feed_route, "_attach_card_projected_pairs", AsyncMock(return_value=None))
    monkeypatch.setattr(feed_route, "_attach_pregame_projections", AsyncMock(return_value=None))
    monkeypatch.setattr(feed_route, "read_prematch_priors", AsyncMock(return_value={}))
    monkeypatch.setattr("app.utils.feed_snapshot_fallback.read_snapshot_fallbacks", AsyncMock(return_value={}))

    try:
        with SessionLocal() as s:
            day_evs = s.query(Event).all()
            items = await feed_route._score_events(
                _AsyncSessionAdapter(s),
                now,
                sport_filter=None,
                ctx=feed_route.PersonalizationContext(),
                sports_mode=True,
                day_events=day_evs,
            )
        assert seen_filters == [set()]
        assert len(items) == 1
        assert items[0]["data"]["current_odds"]["bookmaker_count"] == 7
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_card_projected_pair_skips_db_savepoint_when_preloaded_has_recent_lines(monkeypatch):
    from app.utils import card_projected_pair as cpp
    from app.utils import recent_line_readings as rl

    now = datetime(2025, 1, 15, 19, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(rl, "_utcnow", lambda: now)
    monkeypatch.setattr(cpp, "card_projection_cache_enabled", lambda: False)

    class _NoSavepointDB:
        def __init__(self):
            self.savepoints = 0

        def begin_nested(self):
            self.savepoints += 1
            raise AssertionError("savepoint should not open when preloaded snapshots satisfy lines")

    preloaded = {
        42: [
            SimpleNamespace(
                id=1,
                event_id=42,
                bookmaker="draftkings",
                home_spread=-3.5,
                over_under=224.5,
                projected_home_score=113.8,
                projected_away_score=110.2,
                captured_at=now - timedelta(minutes=5),
                valid_until=None,
            )
        ]
    }
    cards = [
        {
            "id": 42,
            "stored_status": "scheduled",
            "served_status": "scheduled",
            "commence_time": now + timedelta(hours=2),
            "sport_key": "basketball_nba",
            "live_boundary_at": now + timedelta(hours=2),
            "period": None,
            "state_changed_at": None,
        }
    ]
    db = _NoSavepointDB()
    out = await cpp.read_card_projected_pairs_bounded(
        db,
        cards,
        timeout_ms=1500,
        preloaded_snapshots_by_event=preloaded,
    )
    assert db.savepoints == 0
    assert 42 in out


@pytest.mark.asyncio
async def test_unified_game_read_uses_4_chunks_at_80_plus_ids(monkeypatch):
    from app.utils import unified_game_read as ugr

    chunk_sizes: list[int] = []

    class _FakeSessionCtx:
        def __init__(self, *, bind=None, expire_on_commit=False):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    async def _fake_fetch(session, chunk_ids, _query_fn, *, single_event=False):
        chunk_sizes.append(len(chunk_ids))
        return []

    monkeypatch.setattr(ugr, "AsyncSession", _FakeSessionCtx)
    monkeypatch.setattr(ugr, "_fetch_odds_snapshots", _fake_fetch)
    monkeypatch.setattr(ugr, "parallel_pool_headroom_ok", lambda _e, **_kw: True)
    monkeypatch.setattr(ugr._CachedOddsSnapshot, "from_orm", staticmethod(lambda r: r))

    ids = list(range(1, 85))
    fake_engine = SimpleNamespace(pool=SimpleNamespace(size=lambda: 15, checkedout=lambda: 1))
    await ugr._fetch_odds_snapshots_parallel(object(), ids, lambda *a: None, async_engine=fake_engine)
    assert len(chunk_sizes) == 4
    assert sum(chunk_sizes) == 84

    # Also test _prefetch_page_odds 4-chunk branch at >= 80 db misses.
    chunk_sizes.clear()
    prefetched, _hits, _keys = await ugr._prefetch_page_odds(
        async_engine=fake_engine,
        ev_list=[SimpleNamespace(id=i) for i in ids],
        initial_page_ids=ids,
        clock_now=datetime(2025, 1, 15, 19, 0, tzinfo=timezone.utc),
        bind_token=1,
        use_odds_cache=False,
        default_query_fn=lambda *a: None,
    )
    assert len(chunk_sizes) == 4
    assert sum(chunk_sizes) == 84
    assert len(prefetched) == 84
