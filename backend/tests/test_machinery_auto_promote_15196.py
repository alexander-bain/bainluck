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
from app.utils.container_machinery import produce_container_machinery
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
    compose_roundup_feed_item,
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
    obs_list = (
        observed_ats
        if observed_ats is not None
        else tuple(datetime.now(timezone.utc).isoformat() for _ in member_ids)
    )
    items = []
    for idx, (mid, name, status, obs) in enumerate(zip(member_ids, names, st_list, obs_list)):
        mdata: dict = {
            "id": mid,
            "name": name,
            "status": status,
            "probability": round(0.55 - idx * 0.05, 4),
        }
        if obs is not None:
            mdata["price_observed_at"] = obs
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
    now = datetime(2024, 6, 15, 20, 0, 0, tzinfo=timezone.utc)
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
        observed_ats=(fresh_iso, fresh_iso, fresh_iso),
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
        observed_ats=(fresh_iso, fresh_iso, fresh_iso),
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
            observed_ats=(fresh_iso, fresh_iso, fresh_iso, fresh_iso),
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
            observed_ats=(fresh_iso, fresh_iso, fresh_iso),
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
                observed_ats=(fresh_iso, fresh_iso, fresh_iso),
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
            observed_ats=(fresh_iso, fresh_iso, fresh_iso, fresh_iso),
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
                        "review_day": "2024-06-15",
                        "member_ids": [7101, 7102, 7103],
                    },
                    datetime(2024, 6, 15, 18, 0, tzinfo=timezone.utc),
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
        obs_iso = datetime.now(timezone.utc).isoformat()
        return RoundupMembers(
            members=[
                {
                    "type": "market",
                    "id": 8801 + i,
                    "card": {
                        "id": 8801 + i,
                        "name": f"Opt {i}",
                        "status": "open",
                        "probability": 0.5,
                        "price_observed_at": obs_iso,
                    },
                }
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


def test_check_1_real_shapes_newest_outcome_game_slate_missing_time_and_unpriced() -> None:
    now = datetime(2024, 6, 15, 20, 0, 0, tzinfo=timezone.utc)
    fresh_iso = (now - timedelta(hours=3)).isoformat()
    stale_30h_iso = (now - timedelta(hours=30)).isoformat()

    def _real_futures_member(mid: int, name: str, obs_iso: str | None, prob: float | None) -> dict:
        outcomes = (
            [{"id": mid * 10, "name": "Yes", "probability": prob, "rendered_percent": round(prob * 100), "last_updated": obs_iso}]
            if prob is not None
            else [{"id": mid * 10, "name": "Yes", "probability": None, "rendered_percent": None}]
        )
        member: dict = {
            "id": mid,
            "name": name,
            "status": "open",
            "top_outcomes": outcomes,
        }
        if obs_iso is not None:
            member["newest_outcome_updated_at"] = obs_iso
        return {"type": "futures", "data": member}

    # 1. Futures member 30h old (`newest_outcome_updated_at`) is dropped -> <3 remain.
    stale_bundle = _make_machinery_card_bundle("machinery-real-stale-futures", title="Macro Catalysts")
    stale_bundle["data"]["items"] = [
        _real_futures_member(3101, "Central bank cuts rates by September", fresh_iso, 0.62),
        _real_futures_member(3102, "Inflation prints under threshold", fresh_iso, 0.48),
        _real_futures_member(3103, "Trade tariff proposal advances", stale_30h_iso, 0.35),
    ]
    d_stale = evaluate_machinery_promotion_gate(stale_bundle, now=now)
    assert not d_stale.public
    assert d_stale.reason == "check_1_too_few_trading_members"
    assert "stale=1" in (d_stale.detail or "")

    # 2. Slate of 3 real-shaped game cards carrying hero_probability_observed_at within 24h stays public.
    slate_rows = [
        {"away_team": "Comets", "home_team": "Pilots", "away_pct": 44, "home_pct": 56},
        {"away_team": "Owls", "home_team": "Rovers", "away_pct": 52, "home_pct": 48},
        {"away_team": "Bears", "home_team": "Lynx", "away_pct": 39, "home_pct": 61},
    ]
    game_bundle = _make_machinery_card_bundle(
        "machinery-real-game-slate",
        title="Tonight on the Court",
        form_id="coin_flip_matchups",
        member_ids=(4101, 4102, 4103),
        rows=slate_rows,
    )
    game_bundle["data"]["items"] = [
        {
            "type": "event",
            "data": {
                "id": 4100 + idx,
                "home_team": row["home_team"],
                "away_team": row["away_team"],
                "status": "scheduled",
                "hero_probability": row["home_pct"] / 100.0,
                "hero_probability_away": row["away_pct"] / 100.0,
                "hero_probability_observed_at": fresh_iso,
            },
        }
        for idx, row in enumerate(slate_rows, start=1)
    ]
    d_games = evaluate_machinery_promotion_gate(game_bundle, now=now)
    assert d_games.public is True

    # 3. Member with no price-write timestamp is dropped and named in refusal detail (`missing_time`).
    missing_time_bundle = _make_machinery_card_bundle("machinery-real-missing-time", title="Policy Outlook")
    missing_time_bundle["data"]["items"] = [
        _real_futures_member(5101, "Budget bill clears committee", fresh_iso, 0.71),
        _real_futures_member(5102, "Energy rebate program expands", fresh_iso, 0.44),
        _real_futures_member(5103, "Rail corridor funding approved", None, 0.51),
    ]
    d_missing = evaluate_machinery_promotion_gate(missing_time_bundle, now=now)
    assert not d_missing.public
    assert d_missing.reason == "check_1_too_few_trading_members"
    assert "missing_time=1" in (d_missing.detail or "")

    # 4. Member with no number on any shown outcome is dropped (`unpriced`).
    unpriced_bundle = _make_machinery_card_bundle("machinery-real-unpriced", title="Science Outlook")
    unpriced_bundle["data"]["items"] = [
        _real_futures_member(6101, "Fusion milestone reaches ignition", fresh_iso, 0.34),
        _real_futures_member(6102, "Deep-sea rover completes dive", fresh_iso, 0.67),
        _real_futures_member(6103, "Lunar relay test launches", fresh_iso, None),
    ]
    d_unpriced = evaluate_machinery_promotion_gate(unpriced_bundle, now=now)
    assert not d_unpriced.public
    assert d_unpriced.reason == "check_1_too_few_trading_members"
    assert "unpriced=1" in (d_unpriced.detail or "")


    # 5. Wrapped compose_roundup_feed_item shape (`data.card` holding probabilities + timestamps) passes.
    wrapped_bundle = _make_machinery_card_bundle("machinery-real-wrapped-card", title="Weekend Slate")
    wrapped_bundle["data"]["items"] = [
        {"type": "futures", "data": {"type": "market", "id": item["data"]["id"], "card": dict(item["data"])}}
        for item in game_bundle["data"]["items"]
    ]
    assert evaluate_machinery_promotion_gate(wrapped_bundle, now=now).public is True


def test_check_3_reads_kicker_subtitle_footer_and_standing_betting_words() -> None:
    now = datetime(2024, 6, 15, 20, 0, 0, tzinfo=timezone.utc)
    fresh_iso = (now - timedelta(hours=1)).isoformat()

    for field_name, bad_val in (
        ("kicker", "KALSHI · PICKS"),
        ("subtitle", "Three market questions to watch"),
        ("footer", "Reaches QF next month"),
        ("title", "Best bets for tonight"),
        ("kicker", "Top wagers"),
        ("subtitle", "Popular gambling storylines"),
        ("footer", "Compare betting lines cleanly"),
    ):
        bundle = _make_machinery_card_bundle(
            f"machinery-lang-{field_name}",
            title="Clean Weekend Slate" if field_name != "title" else bad_val,
            observed_ats=(fresh_iso, fresh_iso, fresh_iso, fresh_iso),
        )
        if field_name != "title":
            bundle["data"]["roundup"]["machinery_card"][field_name] = bad_val
        res = evaluate_machinery_promotion_gate(bundle, now=now)
        assert not res.public
        assert res.reason == "check_3_language_rules", (field_name, bad_val, res)


def test_filter_emits_one_pass_summary_log_line(caplog: pytest.LogCaptureFixture) -> None:
    now = datetime(2024, 6, 15, 20, 0, 0, tzinfo=timezone.utc)
    fresh_iso = (now - timedelta(hours=1)).isoformat()
    good = _make_machinery_card_bundle(
        "machinery-summary-ok",
        stage="preview",
        member_ids=(7501, 7502, 7503),
        observed_ats=(fresh_iso, fresh_iso, fresh_iso),
    )
    near_copy = _make_machinery_card_bundle(
        "machinery-summary-dup",
        stage="preview",
        member_ids=(7501, 7502, 7599),
        observed_ats=(fresh_iso, fresh_iso, fresh_iso),
    )
    bad_lang = _make_machinery_card_bundle(
        "machinery-summary-lang",
        stage="preview",
        title="Clean Grouping",
        member_ids=(7601, 7602, 7603),
        observed_ats=(fresh_iso, fresh_iso, fresh_iso),
    )
    bad_lang["data"]["roundup"]["machinery_card"]["subtitle"] = "Best wager tonight"

    with caplog.at_level(logging.INFO, logger="app.utils.machinery_auto_promote"):
        accepted, _ = filter_machinery_groupings_by_gate([good, bad_lang, near_copy], now=now)

    assert len(accepted) == 1
    summary_lines = [
        rec.getMessage()
        for rec in caplog.records
        if "machinery_auto_promote_pass_summary" in rec.getMessage()
    ]
    assert len(summary_lines) == 1
    assert (
        summary_lines[0]
        == "machinery_auto_promote_pass_summary total=3 public=1 refused=2 by_reason=check_3_language_rules=1,check_4_near_copy=1"
    )


@pytest.mark.asyncio
async def test_real_container_machinery_event_producer_through_promotion_gate() -> None:
    now = datetime(2024, 6, 15, 20, 0, 0, tzinfo=timezone.utc)
    fresh_iso = (now - timedelta(hours=2)).isoformat()

    class _FakeResult:
        def __init__(self, rows: list[object]) -> None:
            self._rows = rows

        def scalars(self) -> SimpleNamespace:
            return SimpleNamespace(all=lambda: list(self._rows))

        def all(self) -> list[object]:
            return list(self._rows)

    class _FakeDB:
        def __init__(self, events: list[SimpleNamespace]) -> None:
            self._events = events
            self._calls = 0

        async def execute(self, stmt, *args, **kwargs) -> _FakeResult:
            self._calls += 1
            if self._calls == 1:
                return _FakeResult(self._events)
            return _FakeResult([])

    def _make_event(eid: int, away: str, home: str, hp: float, *, with_time: bool) -> SimpleNamespace:
        src: dict[str, object] = {"value": hp, "bookmaker_count": 4}
        if with_time:
            src["updated_at"] = fresh_iso
        return SimpleNamespace(
            id=eid,
            sport=SimpleNamespace(key="basketball_nba", name="NBA"),
            home_team=SimpleNamespace(name=home),
            away_team=SimpleNamespace(name=away),
            commence_time=now + timedelta(hours=3 + eid),
            status="scheduled",
            home_score=None,
            away_score=None,
            win_probability_sources={"betting": src},
            aggregate_win_prob_home=hp,
            aggregate_win_prob_away=round(1.0 - hp, 4),
            excitement_index=75.0,
            projected_home_score=110.0,
            projected_away_score=106.0,
            home_team_record="20-10",
            away_team_record="18-12",
        )

    defn = {
        "slug": "machinery-test-nba-slate",
        "membership": "computed-produced",
        "kind": "roundup",
        "relations": ["same_window"],
        "level": "member",
        "kicker": "NBA · THIS SLATE",
        "name": "NBA Slate",
        "category": "basketball",
        "tag": "NBA",
        "section_title": "Upcoming Matchups",
        "footer": "",
        "rule": {
            "producer": "container_machinery",
            "refusal": "all-or-nothing",
            "materialize": "read-time",
            "card_rows": 3,
            "sections": [
                {
                    "key": "night_slate",
                    "title": "Upcoming Matchups",
                    "note": "Projected scores and win chances in tipoff order.",
                    "atom_query": {
                        "kind": "events",
                        "sport_key": "basketball_nba",
                        "window_days_ahead": 4,
                        "order_by": "kickoff_asc",
                        "min_items": 3,
                        "max_items": 3,
                    },
                }
            ],
        },
    }

    async def _noop(*args, **kwargs) -> None:
        return None

    producer = RoundupProducer(
        slug="machinery-test-nba-slate",
        name="NBA Slate",
        kind="roundup",
        category="basketball",
        section_title="Upcoming Matchups",
        footer="",
        produce=_noop,
        kicker="NBA · THIS SLATE",
        tag="NBA",
    )

    events_with_time = [
        _make_event(1, "Comets", "Pilots", 0.56, with_time=True),
        _make_event(2, "Owls", "Rovers", 0.48, with_time=True),
        _make_event(3, "Bears", "Lynx", 0.61, with_time=True),
    ]
    produced_ok = await produce_container_machinery(_FakeDB(events_with_time), defn, now=now)
    feed_item_ok = compose_roundup_feed_item(producer, produced_ok)
    assert feed_item_ok is not None
    assert [
        item["data"].get("hero_probability_observed_at")
        for item in feed_item_ok["data"]["items"]
    ] == [fresh_iso, fresh_iso, fresh_iso]
    decision_ok = evaluate_machinery_promotion_gate(feed_item_ok, now=now)
    assert decision_ok.public is True
    assert decision_ok.stage == "public"

    events_without_time = [
        _make_event(1, "Comets", "Pilots", 0.56, with_time=False),
        _make_event(2, "Owls", "Rovers", 0.48, with_time=False),
        _make_event(3, "Bears", "Lynx", 0.61, with_time=False),
    ]
    produced_missing = await produce_container_machinery(_FakeDB(events_without_time), defn, now=now)
    feed_item_missing = compose_roundup_feed_item(producer, produced_missing)
    assert feed_item_missing is not None
    assert [
        item["data"].get("hero_probability_observed_at")
        for item in feed_item_missing["data"]["items"]
    ] == [None, None, None]
    decision_missing = evaluate_machinery_promotion_gate(feed_item_missing, now=now)
    assert decision_missing.public is False
    assert decision_missing.reason == "check_1_too_few_trading_members"
    assert "missing_time=3" in (decision_missing.detail or "")

