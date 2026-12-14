"""Speed and correctness guards for /api/admin/ranking/label/batches (#14074).

Uses strictly made-up fictional cards and fictional names ("Sora Sato", "Niko Hale").
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import httpx
import pytest
from sqlalchemy import text

from app.main import app
from app.models.models import (
    Event,
    FuturesMarket,
    FuturesOutcome,
    GuessDailyEdition,
    GuessRodeoCard,
    RankingGrade,
    Sport,
)
from app.routes import admin_ranking_eval as are
from app.utils import daily_label_set, game_cards_label_batch as gcl, unified_labeling
from app.utils.daily_label_set import daily_triage_batch_id
from tests.test_daily_label_feedback_and_checks_14562 import _make_rich_cand, _seed_slate
from tests.test_daily_real_card_label_set_14562 import (
    _freeze_clock,
    _install_auth_and_db,
    _setup_db,
)


@pytest.fixture(autouse=True)
def _clean_label_l1_cache():
    are._reset_label_l1_caches_for_tests()
    yield
    are._reset_label_l1_caches_for_tests()


def _complete_day_answers(
    sync_db,
    *,
    day_iso: str,
    grader: str,
    cands: list[dict],
    kept: list[dict],
    prior_done: set[str],
) -> set[str]:
    batch_id = daily_triage_batch_id(day_iso)
    spec = daily_label_set.build_daily_triage_spec(
        {"candidates": cands, "served_order": [c["item_key"] for c in cands]},
        day_str=day_iso,
        today_str=day_iso,
        grader=grader,
        allowed_categories=["sports"],
        prior_answered_keys=prior_done,
        owner_kept_cards=kept,
    )
    items = unified_labeling.get_mixed_batch_items(
        batch_id, spec_override=spec, allowed_categories=["sports"]
    )
    added: set[str] = set()
    for it in items:
        sync_db.add(
            RankingGrade(
                slate_id=batch_id,
                surface="label_triage",
                grader=grader,
                expert=False,
                position=it["position"],
                item_key=it["item_key"],
                grade="shareable",
            )
        )
        added.add(it["item_key"])
    return added


@pytest.mark.asyncio
async def test_label_batches_streak_stops_at_gap_and_shares_slate_reads(monkeypatch):
    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    base = datetime(2025, 4, 1, 18, 0, tzinfo=timezone.utc)
    today_iso = (base + timedelta(days=10)).date().isoformat()
    _freeze_clock(monkeypatch, base + timedelta(days=10))

    cands_by_day: dict[str, list[dict]] = {}
    for offset in range(11):
        day_iso = (base + timedelta(days=offset)).date().isoformat()
        cands = [_make_rich_cand(offset * 30 + i, cat="sports") for i in range(1, 23)]
        cands_by_day[day_iso] = cands
        sync_db.add(_seed_slate(day_iso, cands))

    sync_db.add(
        RankingGrade(
            slate_id=daily_triage_batch_id((base + timedelta(days=9)).date().isoformat()),
            surface="label_triage",
            grader=f"user:{owner.id}",
            expert=True,
            position=1,
            item_key=cands_by_day[(base + timedelta(days=9)).date().isoformat()][-1]["item_key"],
            grade="shareable",
        )
    )
    kept = [
        c
        for c in (
            daily_label_set.feed_candidate_to_triage_card(
                cands_by_day[(base + timedelta(days=9)).date().isoformat()][-1]
            ),
        )
        if c is not None
    ]
    sync_db.execute(
        text("UPDATE users SET label_allowed_categories = :cats WHERE id = :uid"),
        {"cats": json.dumps(["sports"]), "uid": helper_a.id},
    )

    grader_str = f"user:{helper_a.id}"
    prior_done: set[str] = set()
    # Complete offsets 0..6 (older streak), SKIP offset 7 (gap!), complete offsets 8 and 9, leave today (10) open.
    for offset in (0, 1, 2, 3, 4, 5, 6, 8, 9):
        day_iso = (base + timedelta(days=offset)).date().isoformat()
        prior_done |= _complete_day_answers(
            sync_db,
            day_iso=day_iso,
            grader=grader_str,
            cands=cands_by_day[day_iso],
            kept=kept,
            prior_done=prior_done,
        )
    sync_db.commit()

    _install_auth_and_db(monkeypatch, sync_db, {"tok-helper": helper_a})

    orig_loader = are._load_discover_slate_for_day
    fetched_days: list[str | None] = []

    async def _tracked_loader(db, day_str=None, **kwargs):
        cache = kwargs.get("slate_cache")
        if cache is None or day_str not in cache:
            fetched_days.append(day_str)
        return await orig_loader(db, day_str, **kwargs)

    monkeypatch.setattr(are, "_load_discover_slate_for_day", _tracked_loader)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-helper"},
            )
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert payload["daily_streak"] == 2
        assert payload["batches"][0]["batch_id"] == daily_triage_batch_id(today_iso)
        for old_offset in range(7):
            old_iso = (base + timedelta(days=old_offset)).date().isoformat()
            assert old_iso not in fetched_days
        assert fetched_days == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_label_batches_l1_caches_reuse_immutable_slates_and_invalidate_on_stamp_change(
    monkeypatch,
):
    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    for tbl in (
        Sport.__table__,
        Event.__table__,
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        GuessDailyEdition.__table__,
        GuessRodeoCard.__table__,
    ):
        tbl.create(sync_db.bind, checkfirst=True)

    day_now = datetime(2025, 4, 15, 18, 0, tzinfo=timezone.utc)
    day_iso = day_now.date().isoformat()
    _freeze_clock(monkeypatch, day_now)

    class _FrozenGclDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return day_now.astimezone(tz) if tz is not None else day_now.replace(tzinfo=None)

    monkeypatch.setattr(gcl, "datetime", _FrozenGclDatetime)

    cands = [_make_rich_cand(i, cat="sports") for i in range(1, 22)]
    sync_db.add_all(
        [
            _seed_slate(day_iso, cands),
            RankingGrade(
                slate_id=daily_triage_batch_id(day_iso),
                surface="label_triage",
                grader=f"user:{owner.id}",
                expert=True,
                position=1,
                item_key=cands[-1]["item_key"],
                grade="shareable",
            ),
            FuturesMarket(
                id=9101,
                source="kalshi",
                external_id="TEST-9101",
                name="Will Team Falcon win the spring cup?",
                category="championship",
                status="open",
                mutually_exclusive=True,
                resolution_date=datetime(2025, 6, 1, tzinfo=timezone.utc),
            ),
            FuturesOutcome(
                id=9201,
                market_id=9101,
                external_id="TEST-9101-YES",
                name="Yes",
                current_probability=0.58,
            ),
            GuessRodeoCard(
                id=8101,
                card_kind="single_outcome",
                market_id=9101,
                outcome_id=9201,
                card_key="rodeo:8101",
                prompt="Team Falcon wins the spring cup",
                sub="Sample fictional team test card.",
                topic="Sports",
                tags={"source": "machine", "rejected_faults": ["weak_sub"]},
                active=False,
                version=1,
                created_at=day_now - timedelta(days=1),
                updated_at=day_now - timedelta(days=1),
            ),
        ]
    )
    sync_db.commit()

    monkeypatch.setattr(are, "_LABEL_L1_CACHE_OVERRIDE", True)
    _install_auth_and_db(monkeypatch, sync_db, {"tok-helper": helper_a})
    app.dependency_overrides[are.get_db_rw] = app.dependency_overrides[are.get_db]

    orig_game_loader = are.load_game_cards_triage_spec
    game_loader_calls = 0

    async def _counting_game_loader(db, **kwargs):
        nonlocal game_loader_calls
        game_loader_calls += 1
        return await orig_game_loader(db, **kwargs)

    monkeypatch.setattr(are, "load_game_cards_triage_spec", _counting_game_loader)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r1 = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r1.status_code == 200
            assert game_loader_calls == 1
            r1_batches = {b["batch_id"]: b for b in r1.json()["batches"]}
            assert r1_batches["label-game-cards-v1"]["total_items"] == 1
            assert r1_batches["label-game-cards-v1"]["completed_count"] == 0

            r2 = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r2.status_code == 200
            assert r2.json() == r1.json()
            assert game_loader_calls == 1

            r_batch = await client.get(
                "/api/admin/ranking/label/batch/label-game-cards-v1",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_batch.status_code == 200
            assert game_loader_calls == 1
            first_item = r_batch.json()["items"][0]
            r_ans = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer tok-helper"},
                json={
                    "batch_id": "label-game-cards-v1",
                    "position": first_item["position"],
                    "item_key": first_item["item_key"],
                    "answer": "keep",
                },
            )
            assert r_ans.status_code == 200
            assert game_loader_calls == 1

            r3 = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r3.status_code == 200
            assert game_loader_calls == 1
            r3_batches = {b["batch_id"]: b for b in r3.json()["batches"]}
            assert r3_batches["label-game-cards-v1"]["completed_count"] == 1

            sync_db.add_all(
                [
                    FuturesMarket(
                        id=9102,
                        source="kalshi",
                        external_id="TEST-9102",
                        name="Will Team Heron reach the finals?",
                        category="championship",
                        status="open",
                        mutually_exclusive=True,
                        resolution_date=datetime(2025, 6, 15, tzinfo=timezone.utc),
                    ),
                    FuturesOutcome(
                        id=9202,
                        market_id=9102,
                        external_id="TEST-9102-YES",
                        name="Yes",
                        current_probability=0.44,
                    ),
                    GuessRodeoCard(
                        id=8102,
                        card_kind="single_outcome",
                        market_id=9102,
                        outcome_id=9202,
                        card_key="rodeo:8102",
                        prompt="Team Heron reaches the finals",
                        sub="Second sample fictional team card.",
                        topic="Sports",
                        tags={"source": "machine", "rejected_faults": ["weak_sub"]},
                        active=False,
                        version=1,
                        created_at=day_now,
                        updated_at=day_now,
                    ),
                ]
            )
            sync_db.commit()

            r4 = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r4.status_code == 200
            assert game_loader_calls == 2
            r4_batches = {b["batch_id"]: b for b in r4.json()["batches"]}
            assert r4_batches["label-game-cards-v1"]["total_items"] == 2
            assert r4_batches["label-game-cards-v1"]["completed_count"] == 1
    finally:
        app.dependency_overrides.clear()
