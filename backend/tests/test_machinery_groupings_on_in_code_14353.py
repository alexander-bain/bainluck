"""Tests for #14353: groupings ON in code (no CONTAINER_MACHINERY_SLICE1_ENABLED gate)."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.models.models import RankingJudgment
from app.tasks.precompute_category_pages import (
    _prewarm_feed_shape,
    _publish_machinery_feed_from_prewarm_base,
)
from app.utils.container_machinery import container_machinery_enabled
from app.utils.machinery_proposal_feedback import (
    MACHINERY_KILLED_SLUGS_KEY,
    MACHINERY_KILLED_SLUGS_TTL_S,
    MACHINERY_PROPOSAL_SURFACE,
    killed_machinery_grouping_slugs_from_rows,
    load_killed_machinery_grouping_slugs,
    load_killed_machinery_grouping_slugs_sync,
    machinery_feed_item_has_percentage_title,
    store_killed_machinery_grouping_slugs_sync,
    sync_killed_machinery_grouping_slugs_cache,
)
from app.utils.roundup_containers import (
    ROUNDUP_PRODUCERS,
    RoundupMembers,
    RoundupProducer,
    _redis_cache_key,
    add_roundup_feed_items,
    ensure_optional_roundup_candidates,
    reset_roundup_cache_for_tests,
)


def _dummy_prod(slug: str, title: str, *, stage: str = "public") -> RoundupProducer:
    base_mid = (sum(ord(ch) for ch in slug) % 500) * 100 + 9001

    async def _produce(_db, *, now=None):
        obs_iso = datetime.now(timezone.utc).isoformat()
        return RoundupMembers(
            members=[
                {
                    "type": "market",
                    "id": base_mid + i,
                    "destination": f"/futures/{base_mid + i}",
                    "card": {
                        "id": base_mid + i,
                        "name": f"{slug} option {i}",
                        "status": "open",
                        "probability": 0.55 - i * 0.05,
                        "price_observed_at": obs_iso,
                    },
                }
                for i in range(3)
            ],
            rows=[
                {
                    "market_id": base_mid + i,
                    "outcome_id": i + 1,
                    "label": f"{slug} option {i}",
                    "probability": 0.55 - i * 0.05,
                    "rendered_percent": 55 - i * 5,
                }
                for i in range(3)
            ],
            title=title,
            kicker="GROUPING",
            destination_href=f"/collections/{slug}",
            machinery_card={
                "slug": slug,
                "stage": stage,
                "title": title,
                "rows": [
                    {"market_id": base_mid + i, "label": f"{slug} option {i}", "probability": 0.55 - i * 0.05}
                    for i in range(3)
                ],
            },
        )

    return RoundupProducer(
        slug=slug,
        name=title,
        kind="roundup",
        category="other",
        section_title=title,
        footer="",
        stage=stage,
        produce=_produce,
        membership="computed-produced",
        relations=("same_subject",),
        level="member",
        rule={"producer": "container_machinery"},
        enabled=lambda: True,
    )


def test_groupings_enabled_in_code_even_when_env_flag_false(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "false")
    assert container_machinery_enabled() is True

    monkeypatch.delenv("CONTAINER_MACHINERY_SLICE1_ENABLED", raising=False)
    assert container_machinery_enabled() is True

    with patch.dict(ROUNDUP_PRODUCERS, {}, clear=True):
        ensure_optional_roundup_candidates()
        assert any(slug.startswith("machinery-") for slug in ROUNDUP_PRODUCERS)


def test_killed_machinery_grouping_slugs_latest_verdict_wins() -> None:
    rows = [
        {"grouping_id": "roundup:machinery-alpha", "label": "kill", "review_day": "2025-06-01"},
        {"grouping_id": "roundup:machinery-alpha", "label": "keep", "review_day": "2025-06-02"},
        {"grouping_id": "roundup:machinery-beta", "label": "keep", "review_day": "2025-06-01"},
        {"grouping_id": "roundup:machinery-beta", "label": "kill", "review_day": "2025-06-02"},
    ]
    assert killed_machinery_grouping_slugs_from_rows(rows) == frozenset({"machinery-beta"})


def test_machinery_feed_item_has_percentage_title_detects_percent_and_word() -> None:
    assert machinery_feed_item_has_percentage_title(
        {"data": {"roundup": {"machinery_card": {"title": "Houston leads at 54%"}}}}
    )
    assert machinery_feed_item_has_percentage_title(
        {"data": {"roundup": {"machinery_card": {"title": "At 60 percent chance"}}}}
    )
    assert not machinery_feed_item_has_percentage_title(
        {"data": {"roundup": {"machinery_card": {"title": "2028 Presidential Race"}}}}
    )


@pytest.mark.asyncio
async def test_add_roundup_feed_items_includes_preview_excludes_killed_and_holds_percent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeExecDB:
        async def execute(self, _stmt):
            rows = [
                RankingJudgment(
                    surface=MACHINERY_PROPOSAL_SURFACE,
                    item_type="roundup",
                    market_name="roundup:machinery-killed",
                    label="kill",
                    label_metadata={"grouping_id": "roundup:machinery-killed", "review_day": "2025-06-02"},
                )
            ]
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))

    base = [{"type": "futures", "score": 80.0 - i, "data": {"id": 500 + i}} for i in range(15)]

    with patch.dict(ROUNDUP_PRODUCERS, {}, clear=True):
        monkeypatch.setattr("app.utils.roundup_containers.ensure_optional_roundup_candidates", lambda: None)
        reset_roundup_cache_for_tests()
        for slug, title, stage in (
            ("machinery-clean-public", "Clean Public Grouping", "public"),
            ("machinery-clean-preview", "Clean Preview Grouping", "preview"),
            ("machinery-killed", "Killed Grouping", "preview"),
            ("machinery-pct-held", "Title at 62%", "public"),
        ):
            ROUNDUP_PRODUCERS[slug] = _dummy_prod(slug, title, stage=stage)

        assert await load_killed_machinery_grouping_slugs(_FakeExecDB()) == frozenset({"machinery-killed"})

        # include_machinery=True + include_preview=True serves clean public + clean preview,
        # excludes Kill'ed grouping, and holds %-titled grouping under 572: C.
        out = await add_roundup_feed_items(
            _FakeExecDB(),
            list(base),
            page_window=20,
            include_machinery=True,
            machinery_only=True,
            include_preview=True,
        )
        slugs = {
            ((it.get("data") or {}).get("collection_ref") or {}).get("slug")
            for it in out
            if it.get("type") == "bundle"
        }
        assert "machinery-clean-public" in slugs
        assert "machinery-clean-preview" in slugs
        assert "machinery-killed" not in slugs
        assert "machinery-pct-held" not in slugs

        # Ruling 252: A preserved — iOS 1.0.6 base (include_machinery=False) gets zero machinery-* cards.
        out_106 = await add_roundup_feed_items(
            _FakeExecDB(),
            list(base),
            page_window=20,
            include_machinery=False,
        )
        assert not any(
            str(((it.get("data") or {}).get("collection_ref") or {}).get("slug") or "").startswith("machinery-")
            for it in out_106
        )


def test_prewarm_publish_includes_warm_preview_best_effort_excludes_killed_and_holds_pct(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time as _time

    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

    now_ts = _time.time()

    class _FakeSyncRedis:
        def __init__(self) -> None:
            self.store: dict[str, str] = {}

        def get(self, k: str):
            return self.store.get(k)

        def mget(self, keys: list[str]):
            return [self.store.get(k) for k in keys]

        def setex(self, k: str, _ttl: int, v: str):
            self.store[k] = v
            return True

        def set(self, k: str, v: str, ex: int | None = None):
            self.store[k] = v
            return True

    fake_rc = _FakeSyncRedis()

    def _snap(slug: str, title: str, stage: str) -> str:
        base_mid = (sum(ord(ch) for ch in slug) % 500) * 100 + 20000
        obs_iso = datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat()
        mems = [
            {
                "type": "futures",
                "data": {
                    "id": base_mid + i,
                    "name": f"{title} option {i}",
                    "status": "open",
                    "probability": 0.5 - i * 0.05,
                    "price_observed_at": obs_iso,
                },
            }
            for i in range(3)
        ]
        rows = [{"label": f"{title} option {i}", "probability": 0.5 - i * 0.05} for i in range(3)]
        return json.dumps(
            {
                "built_at": now_ts,
                "feed_item": {
                    "type": "bundle",
                    "score": 0.0,
                    "data": {
                        "id": f"roundup:{slug}",
                        "kind": "roundup",
                        "title": title,
                        "member_ids": [base_mid + i for i in range(3)],
                        "items": mems,
                        "collection_ref": {"slug": slug, "href": f"/collections/{slug}", "name": title},
                        "roundup": {"machinery_card": {"slug": slug, "stage": stage, "title": title, "rows": rows}},
                    },
                },
                "container_payload": {"slug": slug, "sections": []},
            }
        )

    fake_rc.store[_redis_cache_key("machinery-public-ok")] = _snap("machinery-public-ok", "Public Ok", "public")
    fake_rc.store[_redis_cache_key("machinery-preview-warm")] = _snap("machinery-preview-warm", "Preview Warm", "preview")
    fake_rc.store[_redis_cache_key("machinery-killed-warm")] = _snap("machinery-killed-warm", "Killed Warm", "preview")
    fake_rc.store[_redis_cache_key("machinery-pct-warm")] = _snap("machinery-pct-warm", "Leads at 70%", "public")

    with patch.dict(ROUNDUP_PRODUCERS, {}, clear=True):
        monkeypatch.setattr("app.utils.roundup_containers.ensure_optional_roundup_candidates", lambda: None)
        ROUNDUP_PRODUCERS["machinery-public-ok"] = _dummy_prod("machinery-public-ok", "Public Ok", stage="public")
        ROUNDUP_PRODUCERS["machinery-preview-warm"] = _dummy_prod("machinery-preview-warm", "Preview Warm", stage="preview")
        ROUNDUP_PRODUCERS["machinery-preview-cold"] = _dummy_prod("machinery-preview-cold", "Preview Cold", stage="preview")
        ROUNDUP_PRODUCERS["machinery-killed-warm"] = _dummy_prod("machinery-killed-warm", "Killed Warm", stage="preview")
        ROUNDUP_PRODUCERS["machinery-pct-warm"] = _dummy_prod("machinery-pct-warm", "Leads at 70%", stage="public")

        plain_items = [
            {"type": "futures", "score": 80.0 - i, "data": {"id": 5000 + i, "name": f"M{i}", "status": "open"}}
            for i in range(10)
        ]
        pub_res = _publish_machinery_feed_from_prewarm_base(
            fake_rc,
            mach_base={
                "page_base_body": {"items": plain_items, "total": len(plain_items)},
                "page_base_key": "feed:pagebase:v1:test",
                "age_origin": now_ts,
                "opening_seating": False,
                "limit": 20,
                "offset": 0,
                "cache_shape": {"limit": 20, "offset": 0, "event_pct": 0.15, "mode": "discover"},
            },
            label="test",
            killed_slugs=frozenset({"machinery-killed-warm"}),
        )
        assert pub_res["outcome"] == "ok"
        published_slugs = {
            ((it.get("data") or {}).get("collection_ref") or {}).get("slug")
            for it in json.loads(fake_rc.store[pub_res["cache_key"]])["items"]
            if it.get("type") == "bundle"
        }
        assert "machinery-public-ok" in published_slugs
        assert "machinery-preview-warm" in published_slugs
        assert "machinery-preview-cold" not in published_slugs
        assert "machinery-killed-warm" not in published_slugs
        assert "machinery-pct-warm" not in published_slugs


@pytest.mark.asyncio
async def test_prewarm_keeps_kill_dropped_eleven_minutes_after_last_grade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fable 572: C bugfix: 11 minutes past last Kill (no new grade), `_prewarm_feed_shape` still drops it."""
    import time as _time

    from app.routes.feed import (
        FEED_PREWARM_KEY_SCOPE_KEY,
        FEED_PREWARM_MACHINERY_BASE_SCOPE_KEY,
    )
    from app.utils.feed_cache import (
        feed_machinery_page_base_key,
        feed_page_base_cache_key,
        feed_response_cache_key,
    )

    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")
    assert MACHINERY_KILLED_SLUGS_TTL_S >= 3600

    clock = {"now": _time.time()}

    class _ClockedSyncRedis:
        def __init__(self) -> None:
            self.store: dict[str, tuple[str, float | None]] = {}
            self.hashes: dict[str, dict[str, str]] = {}

        def get(self, k: str):
            entry = self.store.get(k)
            if entry is None:
                return None
            val, exp = entry
            if exp is not None and clock["now"] >= exp:
                self.store.pop(k, None)
                return None
            return val

        def mget(self, keys: list[str]):
            return [self.get(k) for k in keys]

        def setex(self, k: str, ttl: int, v: str):
            self.store[k] = (v, clock["now"] + int(ttl))
            return True

        def set(self, k: str, v: str, ex: int | None = None):
            exp = (clock["now"] + int(ex)) if ex is not None else None
            self.store[k] = (v, exp)
            return True

        def hset(self, k: str, field: str, v: str):
            self.hashes.setdefault(k, {})[field] = v
            return 1

        def hdel(self, k: str, *fields: str):
            bucket = self.hashes.get(k) or {}
            for field in fields:
                bucket.pop(field, None)
            return 1

        def expire(self, _k: str, _ttl: int):
            return True

        def pipeline(self, transaction: bool = False):
            rc = self

            class _Pipe:
                def __init__(self) -> None:
                    self._ops: list[tuple[str, int, str]] = []

                def setex(self, k: str, ttl: int, v: str):
                    self._ops.append((k, ttl, v))
                    return self

                def execute(self):
                    return [rc.setex(k, ttl, v) for k, ttl, v in self._ops]

            return _Pipe()

    fake_rc = _ClockedSyncRedis()
    store_killed_machinery_grouping_slugs_sync(fake_rc, frozenset({"machinery-killed-warm"}))

    # 11 minutes after last grade: 24h TTL is still intact AND even if Redis evicted
    # the key, driving `_prewarm_feed_shape` directly must refresh it from DB and keep Kill out.
    clock["now"] += 660.0
    assert load_killed_machinery_grouping_slugs_sync(fake_rc) == frozenset({"machinery-killed-warm"})
    fake_rc.store.pop(MACHINERY_KILLED_SLUGS_KEY, None)

    class _TupleExecDB:
        async def execute(self, _stmt):
            rows = [
                (
                    "roundup:machinery-killed-warm",
                    "kill",
                    {"grouping_id": "roundup:machinery-killed-warm", "review_day": "2025-06-02"},
                    None,
                ),
            ]
            return SimpleNamespace(all=lambda: rows)

    @asynccontextmanager
    async def _fake_session(*_args, **_kwargs):
        yield _TupleExecDB()

    def _make_snap(slug: str, title: str) -> str:
        base_mid = (sum(ord(ch) for ch in slug) % 500) * 100 + 30000
        obs_iso = datetime.fromtimestamp(clock["now"], tz=timezone.utc).isoformat()
        mems = [
            {
                "type": "futures",
                "data": {
                    "id": base_mid + i,
                    "name": f"{title} option {i}",
                    "status": "open",
                    "probability": 0.5 - i * 0.05,
                    "price_observed_at": obs_iso,
                },
            }
            for i in range(3)
        ]
        rows = [{"label": f"{title} option {i}", "probability": 0.5 - i * 0.05} for i in range(3)]
        return json.dumps(
            {
                "built_at": clock["now"],
                "feed_item": {
                    "type": "bundle",
                    "score": 0.0,
                    "data": {
                        "id": f"roundup:{slug}",
                        "kind": "roundup",
                        "title": title,
                        "member_ids": [base_mid + i for i in range(3)],
                        "items": mems,
                        "collection_ref": {
                            "slug": slug,
                            "href": f"/collections/{slug}",
                            "name": title,
                        },
                        "roundup": {
                            "machinery_card": {
                                "slug": slug,
                                "stage": "public",
                                "title": title,
                                "rows": rows,
                            }
                        },
                    },
                },
                "container_payload": {"slug": slug, "sections": []},
            }
        )

    fake_rc.setex(_redis_cache_key("machinery-killed-warm"), 3600, _make_snap("machinery-killed-warm", "Killed After 11m"))
    fake_rc.setex(_redis_cache_key("machinery-public-ok"), 3600, _make_snap("machinery-public-ok", "Public Ok"))

    plain_items = [
        {"type": "futures", "score": 80.0 - i, "data": {"id": 6000 + i, "name": f"M{i}", "status": "open"}}
        for i in range(10)
    ]
    pb_params = {
        "sport": None,
        "limit": 50,
        "include_events": True,
        "include_futures": True,
        "tags": None,
        "event_pct": 0.15,
        "my_teams_only": False,
        "mode": None,
        "category": None,
        "collections": None,
        "opening_seating": False,
        "fun_admission": False,
    }
    pb_key = feed_page_base_cache_key(**pb_params)
    cache_shape = {**pb_params, "offset": 0, "edition": None, "machinery": False}
    ckey = feed_response_cache_key(user_id=None, session_id=None, **cache_shape)

    async def _fake_get_feed(**kwargs):
        req = kwargs["request"]
        req.scope[FEED_PREWARM_KEY_SCOPE_KEY] = ckey
        req.scope[FEED_PREWARM_MACHINERY_BASE_SCOPE_KEY] = {
            "page_base_body": {"items": plain_items, "total": len(plain_items)},
            "page_base_key": pb_key,
            "age_origin": clock["now"],
            "opening_seating": False,
            "edition_policy": None,
            "limit": 50,
            "offset": 0,
            "cache_shape": cache_shape,
        }
        return {
            "items": plain_items,
            "total": len(plain_items),
            "limit": 50,
            "offset": 0,
            "has_more": False,
            "cache": {"status": "miss", "built_at": clock["now"]},
        }

    shape = {
        "label": "discover_native",
        "limit": 50,
        "offset": 0,
        "include_events": True,
        "include_futures": True,
        "mode": None,
        "event_pct": 0.15,
    }

    with (
        patch.dict(ROUNDUP_PRODUCERS, {}, clear=True),
        patch("app.tasks.base.get_task_session", _fake_session),
        patch("app.routes.feed.get_feed", _fake_get_feed),
        patch("app.utils.feed_served_markets.record_served_market_ids"),
    ):
        monkeypatch.setattr("app.utils.roundup_containers.ensure_optional_roundup_candidates", lambda: None)
        ROUNDUP_PRODUCERS["machinery-public-ok"] = _dummy_prod("machinery-public-ok", "Public Ok", stage="public")
        ROUNDUP_PRODUCERS["machinery-killed-warm"] = _dummy_prod(
            "machinery-killed-warm", "Killed After 11m", stage="public"
        )
        res = await _prewarm_feed_shape(shape, fake_rc, deadline_s=10.0)

    assert res["outcome"] == "ok"
    assert load_killed_machinery_grouping_slugs_sync(fake_rc) == frozenset({"machinery-killed-warm"})
    mach_pb = fake_rc.get(feed_machinery_page_base_key(pb_key))
    assert mach_pb is not None
    published_slugs = {
        ((it.get("data") or {}).get("collection_ref") or {}).get("slug")
        for it in json.loads(mach_pb)["items"]
        if it.get("type") == "bundle"
    }
    assert "machinery-public-ok" in published_slugs
    assert "machinery-killed-warm" not in published_slugs


@pytest.mark.asyncio
async def test_killed_loaders_log_warning_with_count_on_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _BrokenDB:
        async def execute(self, _stmt):
            raise RuntimeError("db unavailable")

    class _CoroutineAllDB:
        async def execute(self, _stmt):
            async def _coro():
                return []

            return SimpleNamespace(all=lambda: _coro())

    class _BrokenRedis:
        def get(self, _k: str):
            raise RuntimeError("redis unavailable")

    class _KeepRedis:
        def __init__(self) -> None:
            self.store: dict[str, str] = {}

        def get(self, k: str):
            return self.store.get(k)

        def setex(self, k: str, _ttl: int, v: str):
            self.store[k] = v
            return True

    keep_rc = _KeepRedis()
    store_killed_machinery_grouping_slugs_sync(keep_rc, frozenset({"machinery-still-killed"}))

    with caplog.at_level(logging.WARNING, logger="app.utils.machinery_proposal_feedback"):
        assert await load_killed_machinery_grouping_slugs(_BrokenDB()) == frozenset()
        assert await load_killed_machinery_grouping_slugs(_CoroutineAllDB()) == frozenset()
        assert load_killed_machinery_grouping_slugs_sync(_BrokenRedis()) == frozenset()
        # DB error during sync refresh must not overwrite cached Redis kill list.
        assert await sync_killed_machinery_grouping_slugs_cache(_BrokenDB(), rc=keep_rc) is None

    assert load_killed_machinery_grouping_slugs_sync(keep_rc) == frozenset({"machinery-still-killed"})
    warnings = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.WARNING]
    assert sum("load_killed_machinery_grouping_slugs failed open" in m and "fail_count=" in m for m in warnings) >= 2
    assert any(
        "load_killed_machinery_grouping_slugs_sync failed open" in m and "fail_count=" in m for m in warnings
    )
