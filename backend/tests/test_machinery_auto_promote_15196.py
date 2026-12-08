"""#15196 Slice 1 (Ruling 718: B / Call 239) — Auto-promotion gate & seat-share guards."""

from __future__ import annotations

import ast
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.tasks.precompute_category_pages import _publish_machinery_feed_from_prewarm_base
from app.utils.machinery_auto_promote import (
    FIRST_PAGE_GROUPING_CAP,
    enforce_first_page_grouping_cap,
    evaluate_machinery_promotion_gate,
    filter_machinery_groupings_by_gate,
    get_machinery_gate_refusal_counts,
    reset_machinery_gate_refusal_counts,
)
from app.utils.machinery_proposal_feedback import (
    MACHINERY_KILLED_SLUGS_KEY,
    MACHINERY_KILLED_STATE_KEY,
    load_killed_machinery_state_sync,
    sync_killed_machinery_grouping_slugs_cache,
)
from app.utils.roundup_containers import (
    ROUNDUP_PRODUCERS,
    RoundupMembers,
    RoundupProducer,
    _redis_cache_key,
    add_roundup_feed_items,
    reset_roundup_cache_for_tests,
)


def _make_machinery_card_bundle(
    slug: str = "machinery-good-grouping",
    *,
    title: str = "2026 Tech & Space Milestones",
    stage: str = "preview",
    member_ids: tuple[int, ...] = (1001, 1002, 1003, 1004),
    member_names: tuple[str, ...] | None = None,
    statuses: tuple[str, ...] | None = None,
    observed_ats: tuple[str | None, ...] | None = None,
    rows: list[dict] | None = None,
    form_id: str = "contender_spotlight",
    paired_metric_set: dict | None = None,
) -> dict:
    names = member_names or tuple(f"Distinct milestone market {i} for {slug}" for i in range(len(member_ids)))
    st_list = statuses or tuple("open" for _ in member_ids)
    obs_list = observed_ats or tuple(None for _ in member_ids)
    items = []
    for mid, name, status, obs in zip(member_ids, names, st_list, obs_list):
        mdata: dict = {"id": mid, "name": name, "status": status}
        if obs is not None:
            mdata["observed_at"] = obs
        items.append({"type": "futures", "data": mdata})

    card_rows = (
        rows
        if rows is not None
        else [{"label": names[i], "market_id": member_ids[i], "probability": 0.55 - i * 0.08} for i in range(min(3, len(member_ids)))]
    )
    roundup_payload: dict = {
        "machinery_card": {
            "slug": slug,
            "stage": stage,
            "title": title,
            "form_id": form_id,
            "rows": card_rows,
        }
    }
    if paired_metric_set is not None:
        roundup_payload["paired_metric_set"] = paired_metric_set

    return {
        "type": "bundle",
        "score": 60.0,
        "data": {
            "id": f"roundup:{slug}",
            "kind": "roundup",
            "title": title,
            "member_ids": list(member_ids),
            "items": items,
            "collection_ref": {"slug": slug, "href": f"/collections/{slug}", "name": title},
            "roundup": roundup_payload,
        },
    }


def test_call_239_each_of_six_checks_is_red_capable_and_counted(caplog: pytest.LogCaptureFixture) -> None:
    reset_machinery_gate_refusal_counts()
    now = datetime(2026, 12, 8, 20, 0, 0, tzinfo=timezone.utc)
    fresh_iso = (now - timedelta(hours=2)).isoformat()
    stale_iso = (now - timedelta(hours=30)).isoformat()

    # Passing baseline (notice stage='preview' -> promoted to 'public')
    good = _make_machinery_card_bundle(
        "machinery-good-preview",
        stage="preview",
        observed_ats=(fresh_iso, fresh_iso, fresh_iso, fresh_iso),
    )
    ok_res = evaluate_machinery_promotion_gate(good, now=now)
    assert ok_res.public is True
    assert ok_res.stage == "public"
    assert ok_res.reason is None

    # Passing matchup slate (away_team / home_team without row label/title/name) and paired_stage_bars
    matchup_good = _make_machinery_card_bundle(
        "machinery-nba-slate-test",
        title="NBA Slate",
        form_id="coin_flip_matchups",
        member_ids=(2101, 2102, 2103),
        member_names=("Knicks at Celtics", "Lakers at Suns", "Heat at Bucks"),
        rows=[
            {"away_team": "Knicks", "home_team": "Celtics", "away_pct": 48, "home_pct": 52},
            {"away_team": "Lakers", "home_team": "Suns", "away_pct": 51, "home_pct": 49},
            {"away_team": "Heat", "home_team": "Bucks", "away_pct": 44, "home_pct": 56},
        ],
    )
    assert evaluate_machinery_promotion_gate(matchup_good, now=now).public is True

    paired_good = _make_machinery_card_bundle(
        "machinery-awards-paired",
        title="Oscars Best Picture",
        form_id="paired_stage_bars",
        member_ids=(2201, 2202, 2203),
        rows=[],
        paired_metric_set={"rows": [{"name": "Film A", "stage_a": 0.4, "stage_b": 0.55}]},
    )
    assert evaluate_machinery_promotion_gate(paired_good, now=now).public is True

    with caplog.at_level(logging.INFO, logger="app.utils.machinery_auto_promote"):
        # Check 1a: <3 trading after settled dropped
        c1_settled = _make_machinery_card_bundle(
            "machinery-c1-settled",
            member_ids=(1, 2, 3, 4),
            statuses=("open", "settled", "resolved", "open"),
        )
        d1a = evaluate_machinery_promotion_gate(c1_settled, now=now)
        assert not d1a.public and d1a.stage == "preview" and d1a.reason == "check_1_too_few_trading_members"

        # Check 1b: >24h stale price writes dropped -> <3 remain
        c1_stale = _make_machinery_card_bundle(
            "machinery-c1-stale",
            member_ids=(11, 12, 13, 14),
            observed_ats=(fresh_iso, fresh_iso, stale_iso, stale_iso),
        )
        d1b = evaluate_machinery_promotion_gate(c1_stale, now=now)
        assert not d1b.public and d1b.reason == "check_1_too_few_trading_members"

        # Check 2: Lopsided (2 of 3 rows share one team not in title)
        c2_lopsided = _make_machinery_card_bundle(
            "machinery-c2-lopsided",
            title="Sports Odds Mix",
            member_ids=(21, 22, 23),
            member_names=(
                "Los Angeles Lakers win NBA Finals",
                "Los Angeles Lakers make Playoffs",
                "Boston Bruins make Stanley Cup",
            ),
        )
        d2 = evaluate_machinery_promotion_gate(c2_lopsided, now=now)
        assert not d2.public and d2.reason == "check_2_lopsided"

        # Check 3: Venue name, "question", %, and Call 237 round shorthand
        for idx, (bad_title, bad_row) in enumerate(
            [
                ("Kalshi Macro Picks", "Fed cuts rate in January"),
                ("Clean Title", "Polymarket says this happens"),
                ("Clean Title", "Three market questions to watch"),
                ("Inflation at 62%", "US CPI exceeds 3.0%"),
                ("Tennis Picks", "Alcaraz reaches QF in Paris"),
            ]
        ):
            c3 = _make_machinery_card_bundle(
                f"machinery-c3-{idx}",
                title=bad_title,
                member_ids=(30 + idx * 10, 31 + idx * 10, 32 + idx * 10),
                member_names=(bad_row, "Option B", "Option C"),
            )
            d3 = evaluate_machinery_promotion_gate(c3, now=now)
            assert not d3.public and d3.reason == "check_3_language_rules"

        # Check 4: Near-copy (>50% overlap with already public grouping)
        d4 = evaluate_machinery_promotion_gate(
            good,
            existing_public_member_sets=[{1001, 1002, 1003, 9999}],
            now=now,
        )
        assert not d4.public and d4.reason == "check_4_near_copy"

        # Check 5a: Killed by slug
        d5a = evaluate_machinery_promotion_gate(
            good,
            killed_slugs=frozenset({"machinery-good-preview"}),
            now=now,
        )
        assert not d5a.public and d5a.reason == "check_5_killed"

        # Check 5b: Killed grouping returning under another slug with same members
        renamed = _make_machinery_card_bundle(
            "machinery-renamed-comeback",
            member_ids=(1001, 1002, 1003, 1004),
        )
        d5b = evaluate_machinery_promotion_gate(
            renamed,
            killed_member_sets={"machinery-old-killed": frozenset({1001, 1002, 1003, 1004})},
            now=now,
        )
        assert not d5b.public and d5b.reason == "check_5_killed"

        # Check 5c: Fail closed when killed state is unavailable
        d5c = evaluate_machinery_promotion_gate(good, killed_state_ok=False, now=now)
        assert not d5c.public and d5c.reason == "check_5_killed_state_unavailable"

        # Check 6: Compose errors / empty rows
        c6_empty = _make_machinery_card_bundle("machinery-c6-empty", rows=[])
        d6a = evaluate_machinery_promotion_gate(c6_empty, now=now)
        assert not d6a.public and d6a.reason == "check_6_compose_failed"

        d6b = evaluate_machinery_promotion_gate(good, compose_error="build_boom", now=now)
        assert not d6b.public and d6b.reason == "check_6_compose_failed"

    counts = get_machinery_gate_refusal_counts()
    assert counts["check_1_too_few_trading_members"] == 2
    assert counts["check_2_lopsided"] == 1
    assert counts["check_3_language_rules"] == 5
    assert counts["check_4_near_copy"] == 1
    assert counts["check_5_killed"] == 2
    assert counts["check_5_killed_state_unavailable"] == 1
    assert counts["check_6_compose_failed"] == 2
    assert any("machinery_auto_promote_gate refused" in rec.getMessage() for rec in caplog.records)


def test_filter_promotes_passing_preview_and_isolates_bad_item() -> None:
    good = _make_machinery_card_bundle("machinery-clean-preview", stage="preview", member_ids=(501, 502, 503))
    dup = _make_machinery_card_bundle("machinery-near-dup", stage="preview", member_ids=(501, 502, 599))
    bad_broken = {"type": "bundle", "data": {"id": "roundup:machinery-broken", "roundup": {"machinery_card": None}}}

    accepted, decisions = filter_machinery_groupings_by_gate([good, bad_broken, dup])
    assert len(accepted) == 1
    assert accepted[0]["data"]["collection_ref"]["slug"] == "machinery-clean-preview"
    assert accepted[0]["data"]["roundup"]["machinery_card"]["stage"] == "public"
    assert [d.reason for d in decisions] == [None, "check_6_compose_failed", "check_4_near_copy"]


def test_filter_keeps_older_public_grouping_over_newer_preview_near_copy() -> None:
    newer_preview = _make_machinery_card_bundle(
        "machinery-engagements-and-weddings",
        stage="preview",
        member_ids=(601, 602, 603, 604),
    )
    older_public = _make_machinery_card_bundle(
        "machinery-who-gets-engaged",
        stage="public",
        member_ids=(601, 602, 603, 605),
    )
    # Even when newer preview appears earlier in input order, older public stays public.
    accepted, decisions = filter_machinery_groupings_by_gate([newer_preview, older_public])
    assert [it["data"]["collection_ref"]["slug"] for it in accepted] == ["machinery-who-gets-engaged"]
    assert decisions[0].slug == "machinery-engagements-and-weddings"
    assert decisions[0].reason == "check_4_near_copy"
    assert decisions[1].slug == "machinery-who-gets-engaged"
    assert decisions[1].public is True


def test_seat_cap_both_directions_caps_flood_and_keeps_small_set() -> None:
    singles = [{"type": "futures", "score": 40.0 - i, "data": {"id": 8000 + i}} for i in range(15)]

    # Direction 1: Flood (22 bundles ahead of 15 single markets) -> capped at FIRST_PAGE_GROUPING_CAP in top 20,
    # keeping >= (20 - FIRST_PAGE_GROUPING_CAP) single markets beside them.
    flood_bundles = [
        _make_machinery_card_bundle(f"machinery-flood-{i}", member_ids=(9000 + i * 3, 9001 + i * 3, 9002 + i * 3))
        for i in range(22)
    ]
    flood_deck = [*flood_bundles[:18], singles[0], flood_bundles[18], *flood_bundles[19:], *singles[1:]]
    capped = enforce_first_page_grouping_cap(flood_deck, page_window=20)
    first_20_bundles = sum(1 for it in capped[:20] if it.get("type") == "bundle")
    first_20_singles = sum(1 for it in capped[:20] if it.get("type") != "bundle")
    assert first_20_bundles == FIRST_PAGE_GROUPING_CAP
    assert first_20_singles == 20 - FIRST_PAGE_GROUPING_CAP
    assert len(capped) == len(flood_deck)

    # Direction 2: Small set (5 bundles + 15 singles) -> untouched order and counts
    small_deck = [*flood_bundles[:5], *singles]
    uncapped = enforce_first_page_grouping_cap(small_deck, page_window=20)
    assert uncapped == small_deck


@pytest.mark.asyncio
async def test_kill_persists_member_sets_and_blocks_comeback_under_new_slug_and_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time as _time

    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")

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

    class _FakeKillDB:
        async def execute(self, _stmt):
            rows = [
                (
                    "roundup:machinery-original-killed",
                    "kill",
                    {
                        "grouping_id": "roundup:machinery-original-killed",
                        "review_day": "2026-12-08",
                        "member_ids": [7101, 7102, 7103],
                    },
                    datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc),
                )
            ]
            return SimpleNamespace(all=lambda: rows)

    fake_rc = _FakeSyncRedis()
    refreshed = await sync_killed_machinery_grouping_slugs_cache(_FakeKillDB(), rc=fake_rc)
    assert refreshed == frozenset({"machinery-original-killed"})
    assert MACHINERY_KILLED_SLUGS_KEY in fake_rc.store
    assert MACHINERY_KILLED_STATE_KEY in fake_rc.store

    k_slugs, k_members, k_ok = load_killed_machinery_state_sync(fake_rc)
    assert k_ok is True
    assert k_slugs == frozenset({"machinery-original-killed"})
    assert k_members == {"machinery-original-killed": frozenset({7101, 7102, 7103})}

    now_ts = _time.time()
    comeback_snap = json.dumps(
        {
            "built_at": now_ts,
            "feed_item": _make_machinery_card_bundle(
                "machinery-renamed-comeback",
                stage="preview",
                member_ids=(7101, 7102, 7103),
            ),
            "container_payload": {"slug": "machinery-renamed-comeback", "sections": []},
        }
    )
    clean_snap = json.dumps(
        {
            "built_at": now_ts,
            "feed_item": _make_machinery_card_bundle(
                "machinery-clean-candidate",
                stage="preview",
                member_ids=(7201, 7202, 7203),
            ),
            "container_payload": {"slug": "machinery-clean-candidate", "sections": []},
        }
    )
    fake_rc.store[_redis_cache_key("machinery-renamed-comeback")] = comeback_snap
    fake_rc.store[_redis_cache_key("machinery-clean-candidate")] = clean_snap

    def _prod(slug: str) -> RoundupProducer:
        async def _p(_db, *, now=None):
            return RoundupMembers(members=(), rows=(), title=slug)

        return RoundupProducer(
            slug=slug,
            name=slug,
            kind="roundup",
            category="other",
            section_title=slug,
            footer="",
            stage="preview",
            produce=_p,
            membership="computed-produced",
            relations=("same_subject",),
            level="member",
            rule={"producer": "container_machinery"},
            enabled=lambda: True,
        )

    plain_items = [
        {"type": "futures", "score": 80.0 - i, "data": {"id": 9500 + i, "name": f"M{i}", "status": "open"}}
        for i in range(10)
    ]
    mach_base = {
        "page_base_body": {"items": plain_items, "total": len(plain_items)},
        "page_base_key": "feed:pagebase:v1:test15196",
        "age_origin": now_ts,
        "opening_seating": False,
        "limit": 20,
        "offset": 0,
        "cache_shape": {"limit": 20, "offset": 0, "event_pct": 0.15, "mode": "discover"},
    }

    with patch.dict(ROUNDUP_PRODUCERS, {}, clear=True):
        monkeypatch.setattr("app.utils.roundup_containers.ensure_optional_roundup_candidates", lambda: None)
        ROUNDUP_PRODUCERS["machinery-renamed-comeback"] = _prod("machinery-renamed-comeback")
        ROUNDUP_PRODUCERS["machinery-clean-candidate"] = _prod("machinery-clean-candidate")

        res = _publish_machinery_feed_from_prewarm_base(fake_rc, mach_base=mach_base, label="test")
        assert res["outcome"] == "ok"
        published_items = json.loads(fake_rc.store[res["cache_key"]])["items"]
        published_slugs = {
            ((it.get("data") or {}).get("collection_ref") or {}).get("slug")
            for it in published_items
            if it.get("type") == "bundle"
        }
        assert "machinery-clean-candidate" in published_slugs
        assert "machinery-renamed-comeback" not in published_slugs
        # Promoted grouping carries stage='public'
        promoted = next(
            it for it in published_items
            if ((it.get("data") or {}).get("collection_ref") or {}).get("slug") == "machinery-clean-candidate"
        )
        assert promoted["data"]["roundup"]["machinery_card"]["stage"] == "public"

        # Corrupted kill-state payload in Redis must fail CLOSED (emit zero groupings, never leak killed items)
        fake_rc.store[MACHINERY_KILLED_STATE_KEY] = "{not-valid-json"
        res_bad = _publish_machinery_feed_from_prewarm_base(fake_rc, mach_base=mach_base, label="test-corrupt")
        assert res_bad["outcome"] == "empty"


@pytest.mark.asyncio
async def test_request_path_add_roundup_feed_items_fails_closed_on_real_db_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _BrokenRealDB:
        async def execute(self, _stmt):
            raise RuntimeError("db down")

    async def _p(_db, *, now=None):
        return RoundupMembers(
            members=[
                {"type": "market", "id": 8801 + i, "card": {"id": 8801 + i, "name": f"Opt {i}", "status": "open"}}
                for i in range(3)
            ],
            rows=[{"label": f"Opt {i}", "probability": 0.5} for i in range(3)],
            title="Clean Title",
            destination_href="/collections/machinery-clean-db-test",
            machinery_card={"slug": "machinery-clean-db-test", "stage": "preview", "title": "Clean Title", "rows": [{"label": f"Opt {i}"} for i in range(3)]},
        )

    prod = RoundupProducer(
        slug="machinery-clean-db-test",
        name="Clean Title",
        kind="roundup",
        category="other",
        section_title="Clean Title",
        footer="",
        stage="preview",
        produce=_p,
        membership="computed-produced",
        relations=("same_subject",),
        level="member",
        rule={"producer": "container_machinery"},
        enabled=lambda: True,
    )
    base = [{"type": "futures", "score": 80.0 - i, "data": {"id": 300 + i}} for i in range(12)]
    with patch.dict(ROUNDUP_PRODUCERS, {}, clear=True):
        monkeypatch.setattr("app.utils.roundup_containers.ensure_optional_roundup_candidates", lambda: None)
        reset_roundup_cache_for_tests()
        ROUNDUP_PRODUCERS[prod.slug] = prod
        out = await add_roundup_feed_items(
            _BrokenRealDB(),
            base,
            page_window=20,
            include_machinery=True,
            machinery_only=True,
            include_preview=True,
        )
        assert not any(it.get("type") == "bundle" for it in out)


def test_machinery_auto_promote_has_zero_llm_imports() -> None:
    path = Path(__file__).resolve().parents[1] / "app" / "utils" / "machinery_auto_promote.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    forbidden = ("openai", "anthropic", "llm_request", "llm_models")
    assert not any(any(bad in mod for bad in forbidden) for mod in imported)
