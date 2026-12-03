"""Tests for #14353: groupings ON in code (no CONTAINER_MACHINERY_SLICE1_ENABLED gate)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.models.models import RankingJudgment
from app.tasks.precompute_category_pages import _publish_machinery_feed_from_prewarm_base
from app.utils.container_machinery import container_machinery_enabled
from app.utils.machinery_proposal_feedback import (
    MACHINERY_PROPOSAL_SURFACE,
    killed_machinery_grouping_slugs_from_rows,
    load_killed_machinery_grouping_slugs,
    machinery_feed_item_has_percentage_title,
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
    async def _produce(_db, *, now=None):
        return RoundupMembers(
            members=[
                {
                    "type": "market",
                    "id": 9001,
                    "destination": "/futures/9001",
                    "card": {"id": 9001, "name": slug, "status": "open"},
                }
            ],
            rows=[
                {
                    "market_id": 9001,
                    "outcome_id": 1,
                    "label": slug,
                    "probability": 0.55,
                    "rendered_percent": 55,
                }
            ],
            title=title,
            kicker="GROUPING",
            destination_href=f"/collections/{slug}",
            machinery_card={
                "slug": slug,
                "stage": stage,
                "title": title,
                "rows": [],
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
                        "collection_ref": {"slug": slug, "href": f"/collections/{slug}", "name": title},
                        "roundup": {"machinery_card": {"slug": slug, "stage": stage, "title": title, "rows": []}},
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
