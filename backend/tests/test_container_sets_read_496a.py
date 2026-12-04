"""Tests for GET /api/containers/sets (496: A — lightweight Browse sets read)."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.services import get_db
from app.utils import roundup_containers as rc


class _FakeAsyncSession(AsyncSession):
    """Minimal AsyncSession double that asserts zero unexpected SQL statements."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        self.statements.append(str(statement))
        raise AssertionError(f"Unexpected DB execute on warm sets read: {statement}")

    async def rollback(self) -> None:
        return None


def _make_bundle(
    slug: str,
    *,
    title: str,
    kicker: str = "ODD · ELON MUSK",
    category: str = "culture",
    score: float = 90.0,
    market_count: int = 3,
    image_url: str | None = "https://example.com/set.jpg",
) -> dict[str, Any]:
    items = [
        {
            "type": "futures",
            "score": score,
            "data": {
                "id": 1000 + i,
                "name": f"Market {i} in {title}",
                "category": category,
                "probability": 0.45,
                "image_url": image_url if i == 0 else None,
            },
        }
        for i in range(market_count)
    ]
    return {
        "type": "bundle",
        "score": score,
        "reason": title,
        "headline": title,
        "data": {
            "id": f"roundup:{slug}",
            "title": title,
            "kind": "roundup",
            "story_key": f"roundup:{slug}",
            "item_count": market_count,
            "items": items,
            "collection_ref": {
                "slug": slug,
                "href": f"/collections/{slug}",
                "name": title,
                "revision": 1,
                "collection_count": market_count,
            },
            "roundup": {
                "kicker": kicker,
                "tag": category.upper(),
                "rows": [{"label": "Outcome A", "probability": 0.45}],
            },
            "image_url": image_url,
            "image_presentation": "photo" if image_url else None,
        },
    }


def _make_payload(slug: str, title: str, category: str = "culture") -> dict[str, Any]:
    return {
        "state": "published",
        "slug": slug,
        "revision": 1,
        "container": {"slug": slug, "name": title, "category": category, "kind": "roundup"},
        "sections": [{"name": "Markets", "members": [{"id": 1}]}],
        "member_count": 3,
    }


def _register_test_producer(
    slug: str,
    *,
    title: str,
    kicker: str = "ODD · SIDE QUESTS",
    category: str = "culture",
    stage: str = "public",
    enabled: Any = None,
    valid_from: str | None = None,
    valid_until: str | None = None,
    produce: Any = None,
) -> rc.RoundupProducer:
    async def _default_produce(_db: Any) -> rc.RoundupMembers:
        return rc.RoundupMembers(members=[])

    rule: dict[str, Any] = {}
    if valid_from is not None:
        rule["valid_from"] = valid_from
    if valid_until is not None:
        rule["valid_until"] = valid_until

    prod = rc.RoundupProducer(
        slug=slug,
        name=title,
        kind="roundup",
        category=category,
        section_title=title,
        footer="Public set",
        produce=produce or _default_produce,
        kicker=kicker,
        stage=stage,
        enabled=enabled,
        rule=rule or None,
    )
    rc.ROUNDUP_PRODUCERS[slug] = prod
    return prod


async def test_warm_local_cache_projects_sets_and_limits_count(monkeypatch):
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

    saved = dict(rc.ROUNDUP_PRODUCERS)
    rc.reset_roundup_cache_for_tests()
    try:
        rc.ROUNDUP_PRODUCERS.clear()
        p1 = _register_test_producer(
            "machinery-elon-musk-side-quests",
            title="Elon Musk's wildest side quests",
            kicker="ODD · ELON MUSK",
            category="culture",
        )
        p2 = _register_test_producer(
            "machinery-long-shots",
            title="Long Shots People Talk About",
            kicker="ODD · LONG SHOTS",
            category="culture",
        )
        p_preview = _register_test_producer(
            "machinery-hidden-preview",
            title="Hidden Preview Set",
            stage="preview",
        )
        p_non_mach = _register_test_producer(
            "roundup-closest-games-tonight",
            title="Standing Roundup",
        )

        now_ts = time.time()
        for prod, score, url in [
            (p1, 95.0, "https://example.com/elon.jpg"),
            (p2, 85.0, None),
            (p_preview, 99.0, "https://example.com/prev.jpg"),
            (p_non_mach, 99.0, "https://example.com/stand.jpg"),
        ]:
            bundle = _make_bundle(prod.slug, title=prod.name, kicker=prod.kicker, category=prod.category, score=score, image_url=url)
            payload = _make_payload(prod.slug, prod.name, prod.category)
            rc._roundup_local_cache[(prod.slug, "live")] = (now_ts, bundle, payload)

        db = _FakeAsyncSession()
        with patch.object(rc, "ensure_optional_roundup_candidates"):
            sets, total = await rc.list_public_sets(db, limit=1, now=now_ts, evaluate_uncached=False)
            assert total == 2
            assert len(sets) == 1
            assert sets[0]["slug"] == "machinery-elon-musk-side-quests"
            assert sets[0]["title"] == "Elon Musk's wildest side quests"
            assert sets[0]["kicker"] == "ODD · ELON MUSK"
            assert sets[0]["category"] == "culture"
            assert sets[0]["market_count"] == 3
            assert sets[0]["href"] == "/collections/machinery-elon-musk-side-quests"
            assert sets[0]["image_url"] == "https://example.com/elon.jpg"
            assert db.statements == []

            full_sets, full_total = await rc.list_public_sets(db, limit=10, now=now_ts, evaluate_uncached=False)
            assert full_total == 2
            assert len(full_sets) == 2
            by_slug = {s["slug"]: s for s in full_sets}
            # Image-less set still resolves deterministic image_monogram or domain image via image policy
            s2 = by_slug["machinery-long-shots"]
            assert s2["image_url"] is not None or s2["image_monogram"] is not None
    finally:
        rc.ROUNDUP_PRODUCERS.clear()
        rc.ROUNDUP_PRODUCERS.update(saved)
        rc.reset_roundup_cache_for_tests()


async def test_shared_redis_mget_skips_retired_clean_empty_and_out_of_window(monkeypatch):
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

    saved = dict(rc.ROUNDUP_PRODUCERS)
    rc.reset_roundup_cache_for_tests()
    try:
        rc.ROUNDUP_PRODUCERS.clear()
        now_ts = time.time()
        _register_test_producer("machinery-live-redis", title="Live Redis Set")
        _register_test_producer("machinery-clean-empty", title="Empty Set")
        _register_test_producer(
            "machinery-expired",
            title="Expired Set",
            valid_until="2020-01-01T00:00:00+00:00",
        )
        _register_test_producer("machinery-disabled", title="Disabled Set", enabled=lambda: False)

        raw_live = rc._encode_roundup_cache_entry(
            ts=now_ts,
            ttl_s=600.0,
            stale_ttl_s=3600.0,
            feed_item=_make_bundle("machinery-live-redis", title="Live Redis Set", score=80.0),
            container_payload=_make_payload("machinery-live-redis", "Live Redis Set"),
        )
        raw_clean = rc._encode_roundup_cache_entry(
            ts=now_ts,
            ttl_s=600.0,
            stale_ttl_s=3600.0,
            feed_item=None,
            container_payload=None,
            clean_empty=True,
            clean_empty_reason="all_members_settled",
        )

        class _FakeRedis:
            def __init__(self) -> None:
                self.mget_calls: list[list[str]] = []

            async def mget(self, keys: list[str]) -> list[str | None]:
                self.mget_calls.append(list(keys))
                mapping = {
                    rc._redis_cache_key("machinery-live-redis"): raw_live,
                    rc._redis_cache_key("machinery-clean-empty"): raw_clean,
                }
                return [mapping.get(k) for k in keys]

        fake_redis = _FakeRedis()
        db = _FakeAsyncSession()
        with (
            patch.object(rc, "ensure_optional_roundup_candidates"),
            patch("app.utils.request_cache.get_shared_async_redis", new=AsyncMock(return_value=fake_redis)),
        ):
            sets, total = await rc.list_public_sets(db, limit=10, now=now_ts, evaluate_uncached=False)

        assert total == 1
        assert [s["slug"] for s in sets] == ["machinery-live-redis"]
        assert len(fake_redis.mget_calls) == 1
        assert db.statements == []
    finally:
        rc.ROUNDUP_PRODUCERS.clear()
        rc.ROUNDUP_PRODUCERS.update(saved)
        rc.reset_roundup_cache_for_tests()


def _seed_warm_set(
    slug: str,
    *,
    title: str,
    score: float = 90.0,
    market_count: int = 3,
    enabled: Any = None,
    valid_from: str | None = None,
    valid_until: str | None = None,
    now_ts: float | None = None,
) -> rc.RoundupProducer:
    prod = _register_test_producer(
        slug,
        title=title,
        enabled=enabled,
        valid_from=valid_from,
        valid_until=valid_until,
    )
    bundle = _make_bundle(slug, title=title, score=score, market_count=market_count)
    payload = _make_payload(slug, title)
    rc._roundup_local_cache[(slug, "live")] = (
        time.time() if now_ts is None else now_ts,
        bundle,
        payload,
    )
    return prod


async def _assert_flag_off_returns_empty_without_reading(
    monkeypatch: Any,
    *,
    containers_read: str,
    machinery_slice1: str,
) -> None:
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", containers_read)
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", machinery_slice1)
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

    saved = dict(rc.ROUNDUP_PRODUCERS)
    rc.reset_roundup_cache_for_tests()
    try:
        rc.ROUNDUP_PRODUCERS.clear()
        _seed_warm_set("machinery-warm-flag-check", title="Warm Set Under Flag")

        redis_mock = MagicMock()
        redis_mock.mget = AsyncMock(return_value=[])
        db = _FakeAsyncSession()

        with (
            patch.object(rc, "ensure_optional_roundup_candidates") as mock_ensure,
            patch(
                "app.utils.request_cache.get_shared_async_redis",
                new=AsyncMock(return_value=redis_mock),
            ) as mock_get_redis,
            patch.object(rc, "evaluate_roundup_producer", new=AsyncMock()) as mock_eval,
        ):
            sets, total = await rc.list_public_sets(db, limit=10, evaluate_uncached=True)

        assert (sets, total) == ([], 0)
        assert db.statements == []
        mock_ensure.assert_not_called()
        mock_get_redis.assert_not_awaited()
        redis_mock.mget.assert_not_awaited()
        mock_eval.assert_not_awaited()
    finally:
        rc.ROUNDUP_PRODUCERS.clear()
        rc.ROUNDUP_PRODUCERS.update(saved)
        rc.reset_roundup_cache_for_tests()


async def test_containers_read_flag_off_returns_empty_without_reading(monkeypatch):
    await _assert_flag_off_returns_empty_without_reading(
        monkeypatch,
        containers_read="false",
        machinery_slice1="true",
    )


async def test_machinery_slice_flag_off_returns_empty_without_reading(monkeypatch):
    # Under #14353 (groupings ON in code), CONTAINER_MACHINERY_SLICE1_ENABLED=false no longer
    # suppresses list_public_sets when CONTAINERS_READ_ENABLED=true.
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "false")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

    saved = dict(rc.ROUNDUP_PRODUCERS)
    rc.reset_roundup_cache_for_tests()
    try:
        rc.ROUNDUP_PRODUCERS.clear()
        _seed_warm_set("machinery-warm-flag-check", title="Warm Set Under Flag")
        redis_mock = MagicMock()
        redis_mock.mget = AsyncMock(return_value=[])
        db = _FakeAsyncSession()
        with (
            patch.object(rc, "ensure_optional_roundup_candidates"),
            patch("app.utils.request_cache.get_shared_async_redis", new=AsyncMock(return_value=redis_mock)),
        ):
            sets, total = await rc.list_public_sets(db, limit=10, evaluate_uncached=True)
        assert total == 1
        assert [s["slug"] for s in sets] == ["machinery-warm-flag-check"]
    finally:
        rc.ROUNDUP_PRODUCERS.clear()
        rc.ROUNDUP_PRODUCERS.update(saved)
        rc.reset_roundup_cache_for_tests()


async def test_switched_off_set_is_not_listed_even_when_warm(monkeypatch):
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

    saved = dict(rc.ROUNDUP_PRODUCERS)
    rc.reset_roundup_cache_for_tests()
    try:
        rc.ROUNDUP_PRODUCERS.clear()
        now_ts = time.time()
        _seed_warm_set("machinery-enabled-warm", title="Enabled Warm Set", now_ts=now_ts)
        _seed_warm_set(
            "machinery-disabled-warm",
            title="Disabled Warm Set",
            enabled=lambda: False,
            now_ts=now_ts,
        )

        mget_keys: list[str] = []

        class _SpyRedis:
            async def mget(self, keys: list[str]) -> list[None]:
                mget_keys.extend(keys)
                return [None for _ in keys]

        async def _eval_if_cold(producer: rc.RoundupProducer, *_args: Any, **_kwargs: Any) -> tuple[Any, Any]:
            return (
                _make_bundle(producer.slug, title=producer.name, score=80.0),
                _make_payload(producer.slug, producer.name),
            )

        with (
            patch.object(rc, "ensure_optional_roundup_candidates"),
            patch("app.utils.request_cache.get_shared_async_redis", new=AsyncMock(return_value=_SpyRedis())),
            patch.object(rc, "evaluate_roundup_producer", side_effect=_eval_if_cold) as mock_eval,
        ):
            sets, total = await rc.list_public_sets(
                _FakeAsyncSession(),
                limit=10,
                now=now_ts,
                evaluate_uncached=True,
            )

        assert total == 1
        assert [s["slug"] for s in sets] == ["machinery-enabled-warm"]
        assert rc._redis_cache_key("machinery-disabled-warm") not in mget_keys
        mock_eval.assert_not_awaited()
    finally:
        rc.ROUNDUP_PRODUCERS.clear()
        rc.ROUNDUP_PRODUCERS.update(saved)
        rc.reset_roundup_cache_for_tests()


async def test_out_of_window_warm_sets_before_start_and_past_end_are_excluded(monkeypatch):
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

    saved = dict(rc.ROUNDUP_PRODUCERS)
    rc.reset_roundup_cache_for_tests()
    try:
        rc.ROUNDUP_PRODUCERS.clear()
        now_dt = datetime.now(timezone.utc)
        now_ts = now_dt.timestamp()
        _seed_warm_set(
            "machinery-in-window",
            title="In-Window Warm Set",
            valid_from=(now_dt - timedelta(days=2)).isoformat(),
            valid_until=(now_dt + timedelta(days=2)).isoformat(),
            now_ts=now_ts,
        )
        _seed_warm_set(
            "machinery-before-start",
            title="Before Start Set",
            valid_from=(now_dt + timedelta(days=2)).isoformat(),
            now_ts=now_ts,
        )
        _seed_warm_set(
            "machinery-past-end",
            title="Past End Set",
            valid_until=(now_dt - timedelta(days=2)).isoformat(),
            now_ts=now_ts,
        )

        mget_keys: list[str] = []

        class _SpyRedis:
            async def mget(self, keys: list[str]) -> list[None]:
                mget_keys.extend(keys)
                return [None for _ in keys]

        async def _eval_if_cold(producer: rc.RoundupProducer, *_args: Any, **_kwargs: Any) -> tuple[Any, Any]:
            return (
                _make_bundle(producer.slug, title=producer.name, score=80.0),
                _make_payload(producer.slug, producer.name),
            )

        with (
            patch.object(rc, "ensure_optional_roundup_candidates"),
            patch("app.utils.request_cache.get_shared_async_redis", new=AsyncMock(return_value=_SpyRedis())),
            patch.object(rc, "evaluate_roundup_producer", side_effect=_eval_if_cold) as mock_eval,
        ):
            sets, total = await rc.list_public_sets(
                _FakeAsyncSession(),
                limit=10,
                now=now_ts,
                evaluate_uncached=True,
            )

        assert total == 1
        assert [s["slug"] for s in sets] == ["machinery-in-window"]
        assert rc._redis_cache_key("machinery-before-start") not in mget_keys
        assert rc._redis_cache_key("machinery-past-end") not in mget_keys
        mock_eval.assert_not_awaited()
    finally:
        rc.ROUNDUP_PRODUCERS.clear()
        rc.ROUNDUP_PRODUCERS.update(saved)
        rc.reset_roundup_cache_for_tests()


async def test_warm_set_with_no_markets_is_not_listed(monkeypatch):
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

    saved = dict(rc.ROUNDUP_PRODUCERS)
    rc.reset_roundup_cache_for_tests()
    try:
        rc.ROUNDUP_PRODUCERS.clear()
        now_ts = time.time()
        _seed_warm_set("machinery-has-markets", title="Set With Markets", market_count=3, now_ts=now_ts)
        _seed_warm_set("machinery-zero-markets", title="Zero Market Set", market_count=0, now_ts=now_ts)

        with patch.object(rc, "ensure_optional_roundup_candidates"):
            sets, total = await rc.list_public_sets(
                _FakeAsyncSession(),
                limit=10,
                now=now_ts,
                evaluate_uncached=False,
            )

        assert total == 1
        assert [s["slug"] for s in sets] == ["machinery-has-markets"]
        zero_bundle = _make_bundle("machinery-zero-markets", title="Zero Market Set", market_count=0)
        assert rc._project_public_set_summary(zero_bundle) is None
    finally:
        rc.ROUNDUP_PRODUCERS.clear()
        rc.ROUNDUP_PRODUCERS.update(saved)
        rc.reset_roundup_cache_for_tests()


async def test_clean_empty_cached_set_is_not_reevaluated_cold(monkeypatch):
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

    saved = dict(rc.ROUNDUP_PRODUCERS)
    rc.reset_roundup_cache_for_tests()
    try:
        rc.ROUNDUP_PRODUCERS.clear()
        now_ts = time.time()
        _register_test_producer("machinery-clean-empty-cold-check", title="Clean Empty Set")
        raw_clean = rc._encode_roundup_cache_entry(
            ts=now_ts,
            ttl_s=600.0,
            stale_ttl_s=3600.0,
            feed_item=None,
            container_payload=None,
            clean_empty=True,
            clean_empty_reason="all_members_settled",
        )

        class _FakeRedisClean:
            async def mget(self, keys: list[str]) -> list[str | None]:
                key = rc._redis_cache_key("machinery-clean-empty-cold-check")
                return [raw_clean if k == key else None for k in keys]

        with (
            patch.object(rc, "ensure_optional_roundup_candidates"),
            patch("app.utils.request_cache.get_shared_async_redis", new=AsyncMock(return_value=_FakeRedisClean())),
            patch.object(rc, "evaluate_roundup_producer", new=AsyncMock()) as mock_eval,
        ):
            sets, total = await rc.list_public_sets(
                _FakeAsyncSession(),
                limit=10,
                now=now_ts,
                evaluate_uncached=True,
            )

        assert (sets, total) == ([], 0)
        mock_eval.assert_not_awaited()
    finally:
        rc.ROUNDUP_PRODUCERS.clear()
        rc.ROUNDUP_PRODUCERS.update(saved)
        rc.reset_roundup_cache_for_tests()


async def test_dedups_duplicate_slug_rejects_non_machinery_and_applies_opening_mix(monkeypatch):
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

    non_mach = _make_bundle("roundup-non-machinery", title="Standing Roundup")
    assert rc._project_public_set_summary(non_mach) is None

    saved = dict(rc.ROUNDUP_PRODUCERS)
    rc.reset_roundup_cache_for_tests()
    try:
        rc.ROUNDUP_PRODUCERS.clear()
        now_ts = time.time()
        _seed_warm_set("machinery-set-a", title="Set A", score=95.0, now_ts=now_ts)
        _seed_warm_set("machinery-set-b", title="Set B", score=80.0, now_ts=now_ts)

        def _mix_with_duplicate(items: list[dict[str, Any]], **_kwargs: Any) -> list[dict[str, Any]]:
            # Reorder B before A and inject a duplicate B to exercise both mix order and slug dedup.
            return [items[1], items[1], items[0]]

        with (
            patch.object(rc, "ensure_optional_roundup_candidates"),
            patch(
                "app.utils.discover_opening_mix.apply_discover_opening_mix",
                side_effect=_mix_with_duplicate,
            ) as mock_mix,
        ):
            sets, total = await rc.list_public_sets(
                _FakeAsyncSession(),
                limit=10,
                now=now_ts,
                evaluate_uncached=False,
            )

        mock_mix.assert_called_once()
        assert total == 2
        assert [s["slug"] for s in sets] == ["machinery-set-b", "machinery-set-a"]
    finally:
        rc.ROUNDUP_PRODUCERS.clear()
        rc.ROUNDUP_PRODUCERS.update(saved)
        rc.reset_roundup_cache_for_tests()


async def test_cold_cache_timeout_fails_open(monkeypatch):
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

    saved = dict(rc.ROUNDUP_PRODUCERS)
    rc.reset_roundup_cache_for_tests()
    try:
        rc.ROUNDUP_PRODUCERS.clear()

        async def _slow_eval(producer: rc.RoundupProducer, *_args: Any, **_kwargs: Any) -> tuple[Any, Any]:
            if producer.slug == "machinery-slow":
                await asyncio.sleep(5.0)
            return (
                _make_bundle(producer.slug, title=producer.name, score=88.0),
                _make_payload(producer.slug, producer.name),
            )

        _register_test_producer("machinery-slow", title="Slow Set")
        _register_test_producer("machinery-fast", title="Fast Set")

        class _NoRedis:
            async def mget(self, keys: list[str]) -> list[None]:
                return [None for _ in keys]

        with (
            patch.object(rc, "ensure_optional_roundup_candidates"),
            patch("app.utils.request_cache.get_shared_async_redis", new=AsyncMock(return_value=_NoRedis())),
            patch.object(rc, "evaluate_roundup_producer", side_effect=_slow_eval),
        ):
            sets, total = await rc.list_public_sets(
                _FakeAsyncSession(),
                limit=10,
                budget_seconds=0.8,
                evaluate_uncached=True,
            )

        assert total == 1
        assert [s["slug"] for s in sets] == ["machinery-fast"]
    finally:
        rc.ROUNDUP_PRODUCERS.clear()
        rc.ROUNDUP_PRODUCERS.update(saved)
        rc.reset_roundup_cache_for_tests()


def test_get_container_sets_route_dispatches_ahead_of_slug(monkeypatch):
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "true")

    fake_sets = [
        {
            "slug": "machinery-elon-musk-side-quests",
            "title": "Elon Musk's wildest side quests",
            "kicker": "ODD · ELON MUSK",
            "category": "culture",
            "market_count": 4,
            "image_url": "https://example.com/elon.jpg",
            "image_presentation": "photo",
            "image_monogram": None,
            "href": "/collections/machinery-elon-musk-side-quests",
        }
    ]

    async def _fake_db():
        yield _FakeAsyncSession()

    app.dependency_overrides[get_db] = _fake_db
    try:
        with patch.object(
            rc,
            "list_public_sets",
            new=AsyncMock(return_value=(fake_sets, 12)),
        ) as mock_list:
            client = TestClient(app)
            resp = client.get("/api/containers/sets?limit=4")

        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "public, max-age=60, stale-while-revalidate=300"
        body = resp.json()
        assert body == {"sets": fake_sets, "total_count": 12}
        assert mock_list.await_args.kwargs["limit"] == 4
        assert mock_list.await_args.kwargs["offset"] == 0
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_get_container_sets_51_sets_paginates_50_plus_1_via_offset(monkeypatch):
    """#14143: 51 published sets return 50 on page 1 and 1 on page 2 with total_count=51."""
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

    saved = dict(rc.ROUNDUP_PRODUCERS)
    rc.reset_roundup_cache_for_tests()

    async def _fake_db():
        yield _FakeAsyncSession()

    app.dependency_overrides[get_db] = _fake_db
    try:
        rc.ROUNDUP_PRODUCERS.clear()
        now_ts = time.time()
        expected_slugs: set[str] = set()
        for idx in range(51):
            slug = f"machinery-page-set-{idx:02d}"
            title = f"Page Set {idx:02d}"
            expected_slugs.add(slug)
            _register_test_producer(slug, title=title, category="culture")
            bundle = _make_bundle(slug, title=title, score=100.0 - idx)
            payload = _make_payload(slug, title, "culture")
            rc._roundup_local_cache[(slug, "live")] = (now_ts, bundle, payload)

        with patch.object(rc, "ensure_optional_roundup_candidates"):
            client = TestClient(app)
            page1_resp = client.get("/api/containers/sets?limit=50&offset=0")
            page2_resp = client.get("/api/containers/sets?limit=50&offset=50")
            past_end_resp = client.get("/api/containers/sets?limit=50&offset=51")
            invalid_resp = client.get("/api/containers/sets?limit=50&offset=-1")

        assert page1_resp.status_code == 200
        assert page2_resp.status_code == 200
        assert past_end_resp.status_code == 200
        assert invalid_resp.status_code == 422

        page1 = page1_resp.json()
        page2 = page2_resp.json()
        past_end = past_end_resp.json()

        assert page1["total_count"] == 51
        assert page2["total_count"] == 51
        assert past_end == {"sets": [], "total_count": 51}

        assert len(page1["sets"]) == 50
        assert len(page2["sets"]) == 1

        slugs1 = [s["slug"] for s in page1["sets"]]
        slugs2 = [s["slug"] for s in page2["sets"]]
        assert len(set(slugs1)) == 50
        assert set(slugs1).isdisjoint(set(slugs2))
        assert set(slugs1) | set(slugs2) == expected_slugs
    finally:
        app.dependency_overrides.pop(get_db, None)
        rc.ROUNDUP_PRODUCERS.clear()
        rc.ROUNDUP_PRODUCERS.update(saved)
        rc.reset_roundup_cache_for_tests()
