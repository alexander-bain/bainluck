"""Guard tests for #16314 follow-up: append-only revisions preserve first-answer history.

Verifies Checker's single-card scenario (#16314#issuecomment-7961374045): when an owner
saves Keep in round one, finishes Second Look, and later revises round one from an open
summary via ``revise=True``, the original row stays immutable and the appended revision
wins in ``load_fun_flagged_market_ids``, ``latest_grades``, ``grades_for_label_scoring``,
and ``_round_one_keeps``. Uses strictly invented IDs and titles.
"""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

from app.main import app
from app.models.models import FuturesMarket, RankingGrade
from app.routes import admin_ranking_eval as routes
from app.utils import fun_label_batch as fun
from app.utils.fun_flag import load_fun_flagged_market_ids
from app.utils.fun_pairs import canonical_pair_key, load_owner_great_pairings
from app.utils.unified_labeling import encode_label_grade
from tests.test_daily_real_card_label_set_14562 import (
    _AsyncSessionAdapter,
    _install_auth_and_db,
    _setup_db,
)

ROOT = "/api/admin/ranking/label"


def _seed_fun_fixture(tmp_path, monkeypatch, *, count: int = 40):
    db, owner, helper, admin = _setup_db()
    admin.access_level = "admin"
    FuturesMarket.__table__.create(db.bind, checkfirst=True)
    singles = [["kalshi", f"harbor-{i}"] for i in range(count)]
    pair_left = ["kalshi", "harbor-pair-a"]
    pair_right = ["polymarket", "harbor-pair-b"]
    for i, (venue, key) in enumerate(singles):
        db.add(
            FuturesMarket(
                id=100 + i,
                source=venue,
                external_id=key,
                name=f"Will Harbor Squad {i} win the regional cup?",
            )
        )
    db.add(
        FuturesMarket(
            id=501,
            source=pair_left[0],
            external_id=pair_left[1],
            name="Will Beacon Club win the league title?",
        )
    )
    db.add(
        FuturesMarket(
            id=502,
            source=pair_right[0],
            external_id=pair_right[1],
            name="Will Harbor Club win the cup final?",
        )
    )
    db.commit()

    manifest = tmp_path / "fun_manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "S": singles,
                "D": singles,
                "pairs": [["Rivals", pair_left, pair_right]],
            }
        )
    )
    round_two = tmp_path / "round_two.json"
    round_two.write_text(json.dumps([]))
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps([]))
    monkeypatch.setattr(fun, "MANIFEST", manifest)
    monkeypatch.setattr(fun, "ROUND_TWO_MANIFEST", round_two)
    monkeypatch.setattr(fun, "BASELINE_MANIFEST", baseline)
    routes._reset_label_l1_caches_for_tests()
    _install_auth_and_db(monkeypatch, db, {"o": owner, "h": helper, "a": admin})
    return db, singles, (pair_left, pair_right)


async def _item_position(client, batch_id: str, item_key: str) -> int:
    resp = await client.get(
        f"{ROOT}/batch/{batch_id}",
        params={"include_completed": "true"},
        headers={"Authorization": "Bearer o"},
    )
    assert resp.status_code == 200, resp.text
    for item in resp.json()["items"]:
        if item["item_key"] == item_key:
            return int(item["position"])
    raise AssertionError(f"item_key {item_key!r} not found in {batch_id}")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sl_answer,revise_answer,expect_flagged",
    [
        ("great", "dull", False),
        ("dull", "great", True),
    ],
)
async def test_round_one_revision_after_second_look_preserves_history_and_wins_40_trials(
    tmp_path, monkeypatch, sl_answer: str, revise_answer: str, expect_flagged: bool
):
    """40/40 matrix (20 great->dull + 20 dull->great) from #16314#issuecomment-7961374045."""
    count = 20
    db, singles, _pair = _seed_fun_fixture(tmp_path, monkeypatch, count=count)
    adb = _AsyncSessionAdapter(db)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r1_batch = await client.get(
                f"{ROOT}/batch/{fun.FUN_SINGLES}",
                headers={"Authorization": "Bearer o"},
            )
            assert r1_batch.status_code == 200
            r1_pos = {it["item_key"]: int(it["position"]) for it in r1_batch.json()["items"]}

            # 1) Save Keep for all 20 items in round one.
            original_snapshots: dict[str, tuple[int, str, str, object]] = {}
            for i in range(count):
                item_key = fun.fun_item_key(tuple(singles[i]))
                resp = await client.post(
                    f"{ROOT}/answers",
                    headers={"Authorization": "Bearer o"},
                    json={
                        "batch_id": fun.FUN_SINGLES,
                        "position": r1_pos[item_key],
                        "item_key": item_key,
                        "answer": "keep",
                    },
                )
                assert resp.status_code == 200, resp.text

            for row in db.execute(
                select(RankingGrade).where(RankingGrade.slate_id == fun.FUN_SINGLES)
            ).scalars().all():
                original_snapshots[row.item_key] = (
                    row.id,
                    row.grade,
                    row.note,
                    row.graded_at,
                )
            assert len(original_snapshots) == count

            # 2) Finish Second Look with sl_answer.
            sl_batch = await client.get(
                f"{ROOT}/batch/{fun.FUN_SECOND_LOOK}",
                headers={"Authorization": "Bearer o"},
            )
            assert sl_batch.status_code == 200
            sl_pos = {it["item_key"]: int(it["position"]) for it in sl_batch.json()["items"]}
            assert len(sl_pos) == count

            for i in range(count):
                item_key = fun.fun_item_key(tuple(singles[i]))
                resp = await client.post(
                    f"{ROOT}/answers",
                    headers={"Authorization": "Bearer o"},
                    json={
                        "batch_id": fun.FUN_SECOND_LOOK,
                        "position": sl_pos[item_key],
                        "item_key": item_key,
                        "answer": sl_answer,
                    },
                )
                assert resp.status_code == 200, resp.text

            # 3) Revise round one from the open first summary to the opposite choice.
            expected_flagged = {100 + i for i in range(count)} if expect_flagged else set()
            for i in range(count):
                item_key = fun.fun_item_key(tuple(singles[i]))
                resp = await client.post(
                    f"{ROOT}/answers",
                    headers={"Authorization": "Bearer o"},
                    json={
                        "batch_id": fun.FUN_SINGLES,
                        "position": r1_pos[item_key],
                        "item_key": item_key,
                        "answer": revise_answer,
                        "note": f"Revised after review {i}",
                        "revise": True,
                    },
                )
                assert resp.status_code == 200, resp.text

            # First-answer rows remain intact; each item now has 2 round-one rows.
            r1_rows = (
                db.execute(
                    select(RankingGrade)
                    .where(RankingGrade.slate_id == fun.FUN_SINGLES)
                    .order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
                )
                .scalars()
                .all()
            )
            assert len(r1_rows) == count * 2
            for i in range(count):
                item_key = fun.fun_item_key(tuple(singles[i]))
                item_rows = [r for r in r1_rows if r.item_key == item_key]
                assert len(item_rows) == 2
                orig_id, orig_grade, orig_note, orig_ts = original_snapshots[item_key]
                assert item_rows[0].id == orig_id
                assert item_rows[0].grade == orig_grade == encode_label_grade("label_triage", "keep")
                assert item_rows[0].note == orig_note
                assert item_rows[0].graded_at == orig_ts
                assert item_rows[1].grade == encode_label_grade("label_triage", revise_answer)
                assert item_rows[1].note == f"Revised after review {i}"

            # first_grades preserves Keep; latest_grades & scoring return revised answer.
            first_map = {r["item_key"]: r["grade"] for r in routes.first_grades(r1_rows)}
            latest_map = {r["item_key"]: r["grade"] for r in routes.latest_grades(r1_rows)}
            scored_map = {
                r["item_key"]: r["grade"] for r in routes.grades_for_label_scoring(r1_rows)
            }
            for i in range(count):
                item_key = fun.fun_item_key(tuple(singles[i]))
                assert first_map[item_key] == "keep"
                assert latest_map[item_key] == revise_answer
                assert scored_map[item_key] == revise_answer

            # Rebuilt Second Look set is empty because round one is no longer Keep.
            rebuilt = await fun.load_fun_specs(adb, owner_grader="user:1")
            assert rebuilt[fun.FUN_SECOND_LOOK]["real_items"] == []

            # load_fun_flagged_market_ids matches the last effective edit in every trial.
            actual_flagged = await load_fun_flagged_market_ids(adb)
            false_positives = actual_flagged - expected_flagged
            false_negatives = expected_flagged - actual_flagged
            assert false_positives == set()
            assert false_negatives == set()
            assert actual_flagged == expected_flagged
    finally:
        app.dependency_overrides.clear()
        routes._reset_label_l1_caches_for_tests()
        db.close()


@pytest.mark.asyncio
async def test_revision_controls_and_idempotency(tmp_path, monkeypatch):
    """Covers pre-Second-Look revision, Second Look revision, idempotent retry, and check 422."""
    db, singles, _pair = _seed_fun_fixture(tmp_path, monkeypatch, count=2)
    adb = _AsyncSessionAdapter(db)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            key0 = fun.fun_item_key(tuple(singles[0]))
            key1 = fun.fun_item_key(tuple(singles[1]))
            pos0 = await _item_position(client, fun.FUN_SINGLES, key0)
            pos1 = await _item_position(client, fun.FUN_SINGLES, key1)

            # Control A: revise round one BEFORE Second Look -> Second Look wins.
            r = await client.post(
                f"{ROOT}/answers",
                headers={"Authorization": "Bearer o"},
                json={"batch_id": fun.FUN_SINGLES, "position": pos0, "item_key": key0, "answer": "dull"},
            )
            assert r.status_code == 200
            r = await client.post(
                f"{ROOT}/answers",
                headers={"Authorization": "Bearer o"},
                json={
                    "batch_id": fun.FUN_SINGLES,
                    "position": pos0,
                    "item_key": key0,
                    "answer": "keep",
                    "revise": True,
                },
            )
            assert r.status_code == 200
            # Idempotent identical revise=True appends no extra row.
            r = await client.post(
                f"{ROOT}/answers",
                headers={"Authorization": "Bearer o"},
                json={
                    "batch_id": fun.FUN_SINGLES,
                    "position": pos0,
                    "item_key": key0,
                    "answer": "keep",
                    "revise": True,
                },
            )
            assert r.status_code == 200
            rows_k0 = (
                db.execute(
                    select(RankingGrade).where(
                        RankingGrade.slate_id == fun.FUN_SINGLES,
                        RankingGrade.item_key == key0,
                    )
                )
                .scalars()
                .all()
            )
            assert len(rows_k0) == 2

            sl_pos0 = await _item_position(client, fun.FUN_SECOND_LOOK, key0)
            r = await client.post(
                f"{ROOT}/answers",
                headers={"Authorization": "Bearer o"},
                json={
                    "batch_id": fun.FUN_SECOND_LOOK,
                    "position": sl_pos0,
                    "item_key": key0,
                    "answer": "great",
                },
            )
            assert r.status_code == 200
            assert 100 in await load_fun_flagged_market_ids(adb)

            # Control B: revise Second Look itself from great -> dull (history preserved).
            r = await client.post(
                f"{ROOT}/answers",
                headers={"Authorization": "Bearer o"},
                json={
                    "batch_id": fun.FUN_SECOND_LOOK,
                    "position": sl_pos0,
                    "item_key": key0,
                    "answer": "dull",
                    "revise": True,
                },
            )
            assert r.status_code == 200
            sl_rows = (
                db.execute(
                    select(RankingGrade)
                    .where(
                        RankingGrade.slate_id == fun.FUN_SECOND_LOOK,
                        RankingGrade.item_key == key0,
                    )
                    .order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
                )
                .scalars()
                .all()
            )
            assert len(sl_rows) == 2
            assert sl_rows[0].grade == encode_label_grade("label_triage", "great")
            assert sl_rows[1].grade == encode_label_grade("label_triage", "dull")
            assert 100 not in await load_fun_flagged_market_ids(adb)

            # Control C: ungraded item revise=True returns 409.
            r = await client.post(
                f"{ROOT}/answers",
                headers={"Authorization": "Bearer o"},
                json={
                    "batch_id": fun.FUN_SINGLES,
                    "position": pos1,
                    "item_key": key1,
                    "answer": "great",
                    "revise": True,
                },
            )
            assert r.status_code == 409
    finally:
        app.dependency_overrides.clear()
        routes._reset_label_l1_caches_for_tests()
        db.close()


@pytest.mark.asyncio
async def test_pair_revision_preserves_original_row_and_updates_pair_lookup(
    tmp_path, monkeypatch
):
    """Revising a Fun pair preserves the first row and updates load_owner_great_pairings."""
    db, _singles, (pair_left, pair_right) = _seed_fun_fixture(tmp_path, monkeypatch, count=1)
    adb = _AsyncSessionAdapter(db)
    pair_key = fun.fun_item_key(tuple(pair_left), tuple(pair_right))
    canon = canonical_pair_key(501, 502)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            pos = await _item_position(client, fun.FUN_PAIRS, pair_key)
            r = await client.post(
                f"{ROOT}/answers",
                headers={"Authorization": "Bearer o"},
                json={"batch_id": fun.FUN_PAIRS, "position": pos, "item_key": pair_key, "answer": "keep"},
            )
            assert r.status_code == 200
            assert canon not in await load_owner_great_pairings(adb)

            r = await client.post(
                f"{ROOT}/answers",
                headers={"Authorization": "Bearer o"},
                json={
                    "batch_id": fun.FUN_PAIRS,
                    "position": pos,
                    "item_key": pair_key,
                    "answer": "great",
                    "revise": True,
                },
            )
            assert r.status_code == 200
            assert canon in await load_owner_great_pairings(adb)

            r = await client.post(
                f"{ROOT}/answers",
                headers={"Authorization": "Bearer o"},
                json={
                    "batch_id": fun.FUN_PAIRS,
                    "position": pos,
                    "item_key": pair_key,
                    "answer": "dull",
                    "revise": True,
                },
            )
            assert r.status_code == 200
            assert canon not in await load_owner_great_pairings(adb)

            rows = (
                db.execute(
                    select(RankingGrade)
                    .where(
                        RankingGrade.slate_id == fun.FUN_PAIRS,
                        RankingGrade.item_key == pair_key,
                    )
                    .order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
                )
                .scalars()
                .all()
            )
            assert [row.grade for row in rows] == [
                encode_label_grade("label_triage", "keep"),
                encode_label_grade("label_triage", "great"),
                encode_label_grade("label_triage", "dull"),
            ]
    finally:
        app.dependency_overrides.clear()
        routes._reset_label_l1_caches_for_tests()
        db.close()


@pytest.mark.asyncio
async def test_check_card_revise_still_returns_422(monkeypatch):
    """Hidden check cards cannot be revised (422 preserved alongside append-only revisions)."""
    from datetime import datetime, timezone
    from sqlalchemy import text
    from app.services import get_db
    from tests.test_daily_label_feedback_and_checks_14562 import _make_rich_cand, _seed_slate
    from tests.test_daily_real_card_label_set_14562 import _freeze_clock

    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    day_str = "2025-03-14"
    batch_id = f"label-triage-daily-{day_str}"
    _freeze_clock(monkeypatch, datetime(2025, 3, 14, 18, 0, tzinfo=timezone.utc))
    cands = [_make_rich_cand(i, cat="sports") for i in range(1, 20)]
    sync_db.add(_seed_slate(day_str, cands))
    sync_db.execute(
        text("UPDATE users SET label_allowed_categories = :cats WHERE id = :uid"),
        {"cats": json.dumps(["sports"]), "uid": helper_a.id},
    )
    sync_db.commit()

    _install_auth_and_db(monkeypatch, sync_db, {"tok-owner": owner, "tok-helper": helper_a})
    monkeypatch.setattr("app.routes.admin.get_db_rw", get_db)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_batch = await client.get(
                f"{ROOT}/batch/{batch_id}",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_batch.status_code == 200
            planted_row = next(
                row
                for row in r_batch.json()["items"]
                if not str(row["card"].get("headline") or "").endswith("right now")
                or "62 percent" not in str(row["card"].get("headline") or "")
            )
            r_first = await client.post(
                f"{ROOT}/answers",
                headers={"Authorization": "Bearer tok-helper"},
                json={
                    "batch_id": batch_id,
                    "position": planted_row["position"],
                    "item_key": planted_row["item_key"],
                    "answer": "keep",
                },
            )
            assert r_first.status_code == 200
            r_rev = await client.post(
                f"{ROOT}/answers",
                headers={"Authorization": "Bearer tok-helper"},
                json={
                    "batch_id": batch_id,
                    "position": planted_row["position"],
                    "item_key": planted_row["item_key"],
                    "answer": "fix",
                    "revise": True,
                },
            )
            assert r_rev.status_code == 422
    finally:
        app.dependency_overrides.clear()
        routes._reset_label_l1_caches_for_tests()
        sync_db.close()


@pytest.mark.asyncio
async def test_withdrawn_keep_and_great_excluded_from_owner_kept_triage_cards_and_clean_checks(
    monkeypatch,
):
    """Checker #16347#issuecomment-7962790618 item 1: withdrawn Keep/Great never becomes a clean check."""
    from datetime import datetime, timezone
    from sqlalchemy import text
    from app.services import get_db
    from tests.test_daily_label_feedback_and_checks_14562 import _make_rich_cand, _seed_slate
    from tests.test_daily_real_card_label_set_14562 import _freeze_clock

    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    day_str = "2025-03-14"
    batch_id = f"label-triage-daily-{day_str}"
    _freeze_clock(monkeypatch, datetime(2025, 3, 14, 18, 0, tzinfo=timezone.utc))
    cands = [_make_rich_cand(i, cat="sports") for i in range(1, 20)]
    sync_db.add(_seed_slate(day_str, cands))
    sync_db.execute(
        text("UPDATE users SET label_allowed_categories = :cats WHERE id = :uid"),
        {"cats": json.dumps(["sports"]), "uid": helper_a.id},
    )
    sync_db.commit()

    _install_auth_and_db(monkeypatch, sync_db, {"tok-owner": owner, "tok-helper": helper_a})
    monkeypatch.setattr("app.routes.admin.get_db_rw", get_db)
    adb = _AsyncSessionAdapter(sync_db)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_batch = await client.get(
                f"{ROOT}/batch/{batch_id}",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_batch.status_code == 200
            items = [
                it
                for it in r_batch.json()["items"]
                if not str(it.get("item_key") or "").startswith("triage:")
            ]
            assert len(items) >= 5
            it_keep_drop, it_great_fix, it_drop_keep = items[0], items[1], items[2]
            it_keep_stay, it_great_stay = items[3], items[4]

            # Save initial choices: keep->drop, great->fix, drop->keep, unrevised keep, unrevised great.
            for it, ans in (
                (it_keep_drop, "keep"),
                (it_great_fix, "great"),
                (it_drop_keep, "drop"),
                (it_keep_stay, "keep"),
                (it_great_stay, "great"),
            ):
                r = await client.post(
                    f"{ROOT}/answers",
                    headers={"Authorization": "Bearer tok-owner"},
                    json={
                        "batch_id": batch_id,
                        "position": it["position"],
                        "item_key": it["item_key"],
                        "answer": ans,
                    },
                )
                assert r.status_code == 200, r.text

            # Revise: keep -> drop, great -> fix, drop -> keep.
            for it, ans in (
                (it_keep_drop, "drop"),
                (it_great_fix, "fix"),
                (it_drop_keep, "keep"),
            ):
                r = await client.post(
                    f"{ROOT}/answers",
                    headers={"Authorization": "Bearer tok-owner"},
                    json={
                        "batch_id": batch_id,
                        "position": it["position"],
                        "item_key": it["item_key"],
                        "answer": ans,
                        "revise": True,
                    },
                )
                assert r.status_code == 200, r.text

            kept_cards = await routes._load_owner_kept_triage_cards(adb)
            kept_keys = {str(c.get("item_key") or "") for c in kept_cards}
            assert it_keep_drop["item_key"] not in kept_keys
            assert it_great_fix["item_key"] not in kept_keys
            assert it_drop_keep["item_key"] in kept_keys
            assert it_keep_stay["item_key"] in kept_keys
            assert it_great_stay["item_key"] in kept_keys

            # Helper daily triage spec must never receive withdrawn cards as known_clean checks.
            helper_spec, _ = await routes._resolve_label_batch_spec(
                adb,
                batch_id,
                owner=False,
                clean_grader=f"user:{helper_a.id}",
                allowed_categories=["sports"],
                owner_kept_cards=kept_cards,
            )
            clean_keys = {
                str(c.get("item_key") or "")
                for c in (helper_spec.get("known_clean_items") or ())
            }
            assert it_keep_drop["item_key"] not in clean_keys
            assert it_great_fix["item_key"] not in clean_keys
    finally:
        app.dependency_overrides.clear()
        routes._reset_label_l1_caches_for_tests()
        sync_db.close()


@pytest.mark.asyncio
async def test_answers_export_deduplicates_across_all_filters_and_outside_100(monkeypatch):
    """Checker #16347#issuecomment-7962790618 item 2: 1 row per (surface, set, grader, item) in all export modes."""
    from datetime import datetime, timezone
    from sqlalchemy import text
    from app.services import get_db
    from tests.test_daily_label_feedback_and_checks_14562 import _make_rich_cand, _seed_slate
    from tests.test_daily_real_card_label_set_14562 import _freeze_clock

    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    day_str = "2025-03-14"
    batch_id = f"label-triage-daily-{day_str}"
    _freeze_clock(monkeypatch, datetime(2025, 3, 14, 18, 0, tzinfo=timezone.utc))
    cands = [_make_rich_cand(i, cat="sports") for i in range(1, 20)]
    sync_db.add(_seed_slate(day_str, cands))
    sync_db.execute(
        text("UPDATE users SET label_allowed_categories = :cats WHERE id = :uid"),
        {"cats": json.dumps(["sports"]), "uid": helper_a.id},
    )
    sync_db.commit()

    _install_auth_and_db(monkeypatch, sync_db, {"tok-owner": owner, "tok-helper": helper_a})
    monkeypatch.setattr("app.routes.admin.get_db_rw", get_db)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_batch = await client.get(
                f"{ROOT}/batch/{batch_id}",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_batch.status_code == 200
            items = r_batch.json()["items"]
            planted_row = next(
                row
                for row in items
                if not str(row["card"].get("headline") or "").endswith("right now")
                or "62 percent" not in str(row["card"].get("headline") or "")
            )
            ord_row = next(row for row in items if row["item_key"] != planted_row["item_key"])

            # Submit 1 locked check answer + 1 ordinary answer.
            for row, ans in ((planted_row, "keep"), (ord_row, "keep")):
                r = await client.post(
                    f"{ROOT}/answers",
                    headers={"Authorization": "Bearer tok-helper"},
                    json={
                        "batch_id": batch_id,
                        "position": row["position"],
                        "item_key": row["item_key"],
                        "answer": ans,
                    },
                )
                assert r.status_code == 200

            # Seed an earlier ordinary edit sequence (5 revisions total) + a duplicate check row.
            # History retains all rows in ranking_grades; answers-export returns 1 per item.
            rev_seq = ["drop", "fix", "dull", "keep", "drop"]
            for idx, ans in enumerate(rev_seq, start=1):
                r = await client.post(
                    f"{ROOT}/answers",
                    headers={"Authorization": "Bearer tok-helper"},
                    json={
                        "batch_id": batch_id,
                        "position": ord_row["position"],
                        "item_key": ord_row["item_key"],
                        "answer": ans,
                        "note": f"edit-{idx}",
                        "revise": True,
                    },
                )
                assert r.status_code == 200

            # Also seed an outside-100 ordinary card with 2 versions (historical row + edit).
            sync_db.add(
                RankingGrade(
                    slate_id="label-outside-test-100-v1",
                    surface="label_outside_100",
                    grader=f"user:{helper_a.id}",
                    expert=False,
                    position=1,
                    item_key="outside-ord-1",
                    grade="interesting",
                    note="orig",
                    graded_at=datetime(2025, 3, 14, 18, 0, 1, tzinfo=timezone.utc),
                )
            )
            sync_db.add(
                RankingGrade(
                    slate_id="label-outside-test-100-v1",
                    surface="label_outside_100",
                    grader=f"user:{helper_a.id}",
                    expert=False,
                    position=1,
                    item_key="outside-ord-1",
                    grade="dull",
                    note="rev",
                    graded_at=datetime(2025, 3, 14, 18, 0, 5, tzinfo=timezone.utc),
                )
            )
            sync_db.commit()

            # Underlying history table keeps all 6 ordinary rows + 1 check + 2 outside-100 rows.
            assert (
                sync_db.query(RankingGrade)
                .filter_by(slate_id=batch_id, item_key=ord_row["item_key"])
                .count()
                == 6
            )
            assert (
                sync_db.query(RankingGrade)
                .filter_by(slate_id="label-outside-test-100-v1", item_key="outside-ord-1")
                .count()
                == 2
            )

            # Batch-filtered daily export -> 2 rows (latest ordinary + check).
            r_exp_batch = await client.get(
                f"{ROOT}/answers-export?batch_id={batch_id}",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_exp_batch.status_code == 200
            exp_batch = r_exp_batch.json()
            assert exp_batch["count"] == 2
            by_k = {row["item_key"]: row for row in exp_batch["rows"]}
            assert by_k[ord_row["item_key"]]["answer"] == "drop"
            assert by_k[ord_row["item_key"]]["note"] == "edit-5"
            assert by_k[planted_row["item_key"]]["answer"] == "keep"

            # Grader-only and unfiltered exports -> 3 rows total (daily ordinary + check + outside-100).
            for url in (
                f"{ROOT}/answers-export?grader=user:{helper_a.id}",
                f"{ROOT}/answers-export",
            ):
                r_exp = await client.get(url, headers={"Authorization": "Bearer tok-owner"})
                assert r_exp.status_code == 200
                data = r_exp.json()
                assert data["count"] == 3, f"{url}: {data}"
                by_set_key = {(row["set"], row["item_key"]): row for row in data["rows"]}
                assert by_set_key[(batch_id, ord_row["item_key"])]["answer"] == "drop"
                assert by_set_key[(batch_id, ord_row["item_key"])]["note"] == "edit-5"
                assert by_set_key[(batch_id, planted_row["item_key"])]["answer"] == "keep"
                assert by_set_key[("label-outside-test-100-v1", "outside-ord-1")]["note"] == "rev"
                assert (
                    by_set_key[("label-outside-test-100-v1", "outside-ord-1")]["first_answered_at"]
                    == "2025-03-14T18:00:01+00:00"
                )
                assert (
                    by_set_key[("label-outside-test-100-v1", "outside-ord-1")]["answered_at"]
                    == "2025-03-14T18:00:05+00:00"
                )

            # Outside-100 batch-filtered export -> 1 row (revised).
            r_out = await client.get(
                f"{ROOT}/answers-export?batch_id=label-outside-test-100-v1",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_out.status_code == 200
            out_data = r_out.json()
            assert out_data["count"] == 1
            assert out_data["rows"][0]["note"] == "rev"
            assert out_data["rows"][0]["first_answered_at"] == "2025-03-14T18:00:01+00:00"
            assert out_data["rows"][0]["answered_at"] == "2025-03-14T18:00:05+00:00"
    finally:
        app.dependency_overrides.clear()
        routes._reset_label_l1_caches_for_tests()
        sync_db.close()
