"""Tests for #14562 renewable dynamic checks and Item 2 helper feedback, check score, and streak."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import httpx
import pytest
from sqlalchemy import text

from app.main import app
from app.models.models import RankingGrade, RankingSlateSnapshot
from app.services import get_db
from app.utils import daily_label_set
from tests.test_daily_real_card_label_set_14562 import (
    _freeze_clock,
    _install_auth_and_db,
    _setup_db,
)


def _make_rich_cand(idx: int, *, cat: str) -> dict:
    item_key = f"futures:{5000 + idx}"
    return {
        "item_key": item_key,
        "type": "futures",
        "title": f"Will Contender {idx} win the {cat.title()} Championship?",
        "category": cat,
        "score": float(100 - idx),
        "card": {
            "type": "futures",
            "headline": f"Contender {idx} holds at 62 percent in {cat} markets right now",
            "data": {
                "id": 5000 + idx,
                "name": f"Will Contender {idx} win the {cat.title()} Championship?",
                "llm_sport_category": cat,
                "sport_name": cat.title(),
                "sources": ["kalshi", "polymarket"],
                "resolution_date": "2025-06-30",
                "top_outcomes": [
                    {"name": "Contender", "probability": 0.62, "rendered_percent": 62},
                    {"name": "Field", "probability": 0.38, "rendered_percent": 38},
                ],
            },
        },
    }


def _seed_slate(day_iso: str, cands: list[dict]) -> RankingSlateSnapshot:
    return RankingSlateSnapshot(
        id=f"slate-row-{day_iso}",
        surface="discover",
        slate_id=f"slate-{day_iso}",
        captured_at=datetime.strptime(day_iso, "%Y-%m-%d").replace(hour=15, tzinfo=timezone.utc),
        ranker_version="v1",
        served_order=[c["item_key"] for c in cands],
        candidates=cands,
        summary={"served_count": len(cands), "candidate_count": len(cands)},
    )


def test_dynamic_checks_never_exhaust_for_single_category_helper_over_many_days():
    cands = [_make_rich_cand(i, cat="sports") for i in range(1, 25)]
    kept = [
        card
        for c in cands[-4:]
        if (card := daily_label_set.feed_candidate_to_triage_card(c)) is not None
    ]
    prior_done: set[str] = set()
    base_day = datetime(2025, 3, 1, tzinfo=timezone.utc)

    for offset in range(10):
        day_str = (base_day + timedelta(days=offset)).date().isoformat()
        spec = daily_label_set.build_daily_triage_spec(
            {"candidates": cands, "served_order": [c["item_key"] for c in cands]},
            day_str=day_str,
            today_str=day_str,
            grader="user:77",
            allowed_categories=["sports"],
            prior_answered_keys=prior_done,
            owner_kept_cards=kept,
        )
        assert len(spec["planted_items"]) == 2
        assert len(spec["known_clean_items"]) == 2
        all_checks = spec["planted_items"] + spec["known_clean_items"]
        for chk in all_checks:
            key_lower = chk["item_key"].lower()
            for leaky in ("chk", "check", "planted", "clean", "cut", "mistake", "dyn"):
                assert leaky not in key_lower
            assert chk["item_key"] not in prior_done
            prior_done.add(chk["item_key"])


@pytest.mark.asyncio
async def test_immediate_check_feedback_score_streak_and_owner_results(monkeypatch):
    from unittest.mock import AsyncMock

    from app.routes import admin_ranking_eval as routes

    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    monkeypatch.setattr(routes.cu_inbox_service, "option", AsyncMock(return_value=None))
    day_prev = "2025-03-09"
    day_curr = "2025-03-10"
    _freeze_clock(monkeypatch, datetime(2025, 3, 10, 18, 0, tzinfo=timezone.utc))

    day_prev_cands = [_make_rich_cand(i, cat="sports") for i in range(1, 22)]
    day_curr_cands = [_make_rich_cand(i, cat="sports") for i in range(30, 52)]
    sync_db.add_all([
        _seed_slate(day_prev, day_prev_cands),
        _seed_slate(day_curr, day_curr_cands),
        RankingGrade(
            slate_id=f"label-triage-daily-{day_prev}",
            surface="label_triage",
            grader=f"user:{owner.id}",
            expert=True,
            position=1,
            item_key=day_prev_cands[-1]["item_key"],
            grade="shareable",
        ),
        RankingGrade(
            slate_id=f"label-triage-daily-{day_prev}",
            surface="label_triage",
            grader=f"user:{owner.id}",
            expert=True,
            position=2,
            item_key=day_prev_cands[-2]["item_key"],
            grade="shareable",
        ),
    ])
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
            r_prev_batch = await client.get(
                f"/api/admin/ranking/label/batch/label-triage-daily-{day_prev}",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_prev_batch.status_code == 200
            prev_items = r_prev_batch.json()["items"]
            for row in prev_items:
                raw_json = json.dumps(row).lower()
                for forbidden_key in (
                    "check_kind",
                    "expected_answer",
                    "accepted_catch_answers",
                    "false_alarm_answers",
                    "check_explanation",
                ):
                    assert forbidden_key not in row
                for leaky in ("chk", "planted", "known_clean", "dyn-"):
                    assert leaky not in raw_json

            for row in prev_items:
                assert row["card"]["what_to_check"] == [
                    daily_label_set.REAL_CARD_WHAT_TO_CHECK_FUTURES
                ]
                hl = str(row["card"].get("headline") or "")
                is_planted = not hl.endswith("right now") or "62 percent" not in hl
                r_ans = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer tok-helper"},
                    json={
                        "batch_id": f"label-triage-daily-{day_prev}",
                        "position": row["position"],
                        "item_key": row["item_key"],
                        "answer": "fix" if is_planted else "keep",
                    },
                )
                assert r_ans.status_code == 200

            r_batches = await client.get(
                "/api/admin/ranking/label/batches",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_batches.status_code == 200
            assert r_batches.json()["daily_streak"] == 1

            r_curr_batch = await client.get(
                f"/api/admin/ranking/label/batch/label-triage-daily-{day_curr}",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_curr_batch.status_code == 200
            curr_items = r_curr_batch.json()["items"]
            for row in curr_items:
                key_lower = row["item_key"].lower()
                for leaky in ("chk", "check", "planted", "clean", "cut", "mistake", "dyn"):
                    assert leaky not in key_lower

            caught_seen = 0
            clean_seen = 0
            real_seen = 0
            for row in curr_items:
                assert row["card"]["what_to_check"] == [
                    daily_label_set.REAL_CARD_WHAT_TO_CHECK_FUTURES
                ]
                hl = str(row["card"].get("headline") or "")
                is_planted = not hl.endswith("right now") or "62 percent" not in hl
                ans = "fix" if is_planted else "keep"
                r_ans = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer tok-helper"},
                    json={
                        "batch_id": f"label-triage-daily-{day_curr}",
                        "position": row["position"],
                        "item_key": row["item_key"],
                        "answer": ans,
                    },
                )
                assert r_ans.status_code == 200
                body = r_ans.json()
                fb = body["check_feedback"]
                if fb["is_check"]:
                    assert fb["caught"] is True
                    assert isinstance(fb["line"], str) and len(fb["line"]) > 10
                    if fb["check_kind"] == "planted":
                        assert fb["line"].startswith("You caught a planted mistake. Good eye.")
                        caught_seen += 1
                    else:
                        assert fb["line"] == "This card was fine, and you kept it."
                        clean_seen += 1
                else:
                    real_seen += 1
                    assert list(fb.keys()) == ["is_check"]

                assert body["check_score"]["checks_total"] == caught_seen + clean_seen
                assert body["check_score"]["checks_correct"] == caught_seen + clean_seen

            assert caught_seen == 2
            assert clean_seen == 2
            assert real_seen > 0

            r_summary = await client.get(
                f"/api/admin/ranking/label/summary?batch_id=label-triage-daily-{day_curr}",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_summary.status_code == 200
            summary = r_summary.json()
            assert summary["daily_streak"] == 2
            assert summary["check_score"] == {
                "checks_correct": 4,
                "checks_total": 4,
                "accuracy_pct": 100,
            }

            async def daily_row(actor, query):
                response = await client.get(
                    "/api/admin/ranking/label/batches" + query,
                    headers={"Authorization": f"Bearer {actor}"},
                )
                assert response.status_code == 200
                return next(row for row in response.json()["batches"] if row["batch_id"] == summary["batch_id"])

            finished = await daily_row("tok-helper", "?cu_inbox=1")
            assert finished["check_score"] == summary["check_score"]
            assert not {"items", "check_kind", "expected_answer"} & finished.keys()
            assert "check_score" not in await daily_row("tok-helper", "")
            # This SQLite fixture has no PostgreSQL judgment store.
            from unittest.mock import AsyncMock

            monkeypatch.setattr("app.services.discover_round.answered_between", AsyncMock(return_value=False))
            impersonation = f"?cu_inbox=1&grader=user:{helper_a.id}"
            assert "check_score" not in await daily_row("tok-owner", impersonation)
            monkeypatch.setenv("ADMIN_TOKEN", "local-fixture")
            assert "check_score" not in await daily_row("local-fixture", impersonation)

            r_owner = await client.get(
                "/api/admin/ranking/label/results",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_owner.status_code == 200
            batches_by_id = {b["batch_id"]: b for b in r_owner.json()["batches"]}
            curr_res = batches_by_id[f"label-triage-daily-{day_curr}"]
            check_cards = [c for c in curr_res["cards"] if c["is_check"]]
            assert len(check_cards) == 4
    finally:
        app.dependency_overrides.clear()
        sync_db.close()


def test_finished_checks_respect_mixed_choices_scope_and_first_answer(monkeypatch):
    from app.routes import admin_ranking_eval as routes
    from app.utils import unified_labeling as labels

    mixed = dict(
        batch_id="sample", surface=labels.SURFACE_LABEL_OUTSIDE_100, custom_mixer="outside_100",
        real_items=[dict(item_key="regular", card={"title": "Island fog", "category": "weather"})],
        planted_items=[
            dict(item_key="check", kind="compare_pair", accepted_catch_answers=["b"],
                 card={"title": "Morning fog", "category": "weather"}),
            dict(item_key="hidden", accepted_catch_answers=["drop"],
                 card={"title": "Town match", "category": "sports"}),
        ],
    )
    extra = dict(
        batch_id="extra", surface=labels.SURFACE_LABEL_TRIAGE,
        known_clean_items=[dict(item_key="check", false_alarm_answers=["drop"],
                                card={"title": "Rainfall", "category": "weather"})],
    )
    monkeypatch.setattr(labels, "UNIFIED_LABEL_BATCHES", {"sample": mixed})

    def answer(batch, index, code, key="check"):
        return RankingGrade(
            id=index, surface=batch["surface"], slate_id=batch["batch_id"], grader="user:1",
            expert=False, position=1, item_key=key, grade=code,
            graded_at=datetime(2025, 3, 10, tzinfo=timezone.utc),
        )

    def score(batch, total, grades, done=None):
        row = dict(batch_id=batch["batch_id"], surface=batch["surface"],
                   total_items=total, completed_count=total if done is None else done)
        routes._add_finished_check_scores(
            [row], grades, dynamic_specs={"extra": extra}, allowed_categories=["weather"]
        )
        return row.get("check_score")

    grades = [
        answer(mixed, 1, "neither"),  # B in the comparison, Drop on a triage card.
        answer(mixed, 2, "shareable"),  # Retry.
        answer(mixed, 3, "shareable", "hidden"),
        answer(extra, 4, "neither"),
    ]
    assert score(mixed, 2, grades, done=1) is None
    grades.append(answer(mixed, 5, "shareable", "regular"))
    assert score(mixed, 2, grades) == {"checks_total": 1, "checks_correct": 1, "accuracy_pct": 100}
    assert score(extra, 1, grades) == {"checks_total": 1, "checks_correct": 0, "accuracy_pct": 0}
    assert score(extra, 1, [answer(extra, 0, "unknown"), *grades]) is None
    assert score(extra, 1, []) is None
    extra["known_clean_items"] = []
    assert score(extra, 1, grades) is None


def test_every_fixed_and_generated_check_uses_real_card_what_to_check_sentence():
    for chk in (
        *daily_label_set.DAILY_TRIAGE_PLANTED_CHECKS,
        *daily_label_set.DAILY_TRIAGE_CLEAN_CHECKS,
    ):
        assert chk["card"]["what_to_check"] == [daily_label_set.REAL_CARD_WHAT_TO_CHECK_FUTURES]

    cands = [_make_rich_cand(i, cat="sports") for i in range(1, 22)]
    kept = [
        card
        for c in cands[-2:]
        if (card := daily_label_set.feed_candidate_to_triage_card(c)) is not None
    ]
    spec = daily_label_set.build_daily_triage_spec(
        {"candidates": cands, "served_order": [c["item_key"] for c in cands]},
        day_str="2025-03-10",
        today_str="2025-03-10",
        grader="user:77",
        allowed_categories=["sports"],
        owner_kept_cards=kept,
    )
    for chk in (*spec["planted_items"], *spec["known_clean_items"]):
        assert chk["card"]["what_to_check"] == [daily_label_set.REAL_CARD_WHAT_TO_CHECK_FUTURES]


def test_number_disagrees_preserves_headline_form_or_skips():
    real_with_pct = daily_label_set.feed_candidate_to_triage_card(_make_rich_cand(5, cat="sports"))
    assert real_with_pct is not None
    mutated = daily_label_set.plant_number_disagrees_mistake(real_with_pct, day_str="2025-03-10")
    assert mutated is not None
    assert (
        mutated["card"]["headline"]
        == "Contender 5 holds at 14 percent in sports markets right now"
    )
    assert "leads at" not in mutated["card"]["headline"]
    assert mutated["card"]["what_to_check"] == real_with_pct["card"]["what_to_check"]

    no_pct_cand = _make_rich_cand(6, cat="sports")
    no_pct_cand["card"]["headline"] = "Contender 6 moves ahead in sports championship market"
    real_without_pct = daily_label_set.feed_candidate_to_triage_card(no_pct_cand)
    assert real_without_pct is not None
    assert (
        daily_label_set.plant_number_disagrees_mistake(real_without_pct, day_str="2025-03-10")
        is None
    )


def test_gap_day_without_set_does_not_break_streak_and_offered_miss_does():
    # Monday done, Tuesday had NO set offered, Wednesday done -> streak 2.
    assert (
        daily_label_set.compute_daily_completion_streak(
            ["2025-03-10", "2025-03-12"],
            today_str="2025-03-12",
            offered_days=["2025-03-10", "2025-03-12"],
        )
        == 2
    )
    # Monday done, Tuesday offered and missed, Wednesday done -> streak 1.
    assert (
        daily_label_set.compute_daily_completion_streak(
            ["2025-03-10", "2025-03-12"],
            today_str="2025-03-12",
            offered_days=["2025-03-10", "2025-03-11", "2025-03-12"],
        )
        == 1
    )


def test_unified_check_feedback_wording_defaults():
    from app.utils.label_batch_mixing import evaluate_single_check_answer

    planted_item = {
        "check_kind": "planted",
        "expected_answer": "fix",
        "accepted_catch_answers": ("fix", "drop"),
        "check_explanation": "Planted mistake: headline says 14%, while the row below shows 62%.",
    }
    clean_item = {
        "check_kind": "known_clean",
        "expected_answer": "keep",
        "false_alarm_answers": ("fix", "drop"),
        "check_explanation": "Known clean: previously kept by the owner.",
    }

    caught = evaluate_single_check_answer(planted_item, "fix")
    assert caught["line"].startswith("You caught a planted mistake. Good eye.")
    assert "Planted mistake" not in caught["line"]

    missed = evaluate_single_check_answer(planted_item, "keep")
    assert missed["line"].startswith("This one had a planted mistake.")

    clean_kept = evaluate_single_check_answer(clean_item, "keep")
    assert clean_kept["line"] == "This card was fine, and you kept it."

    clean_flagged = evaluate_single_check_answer(clean_item, "drop")
    assert clean_flagged["line"] == "This card was fine."


@pytest.mark.parametrize(
    ("expected", "alarms", "answer", "caught"),
    [
        ("keep", ("fix", "drop"), "keep", True),
        ("keep", ("fix", "drop"), "dull", True),
        ("keep", ("fix", "drop"), "fix", False),
        ("true", ("false",), "cant_tell", True),
        ("true", ("false",), "true", True),
        ("tie", ("a", "b"), "tie", True),
    ],
)
def test_clean_feedback_only_says_kept_for_a_keep_vote(expected, alarms, answer, caught):
    from app.utils.label_batch_mixing import evaluate_single_check_answer

    item = {
        "check_kind": "known_clean",
        "expected_answer": expected,
        "false_alarm_answers": alarms,
    }
    feedback = evaluate_single_check_answer(item, answer)
    assert feedback["caught"] is caught
    assert feedback["line"] == (
        "This card was fine, and you kept it." if answer == "keep" else "This card was fine."
    )


@pytest.mark.asyncio
async def test_first_answer_locks_check_score_and_gap_day_streak_http(monkeypatch):
    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    mon_day = "2025-03-10"
    wed_day = "2025-03-12"  # Tuesday 2025-03-11 has no slate offered.
    _freeze_clock(monkeypatch, datetime(2025, 3, 10, 18, 0, tzinfo=timezone.utc))

    mon_cands = [_make_rich_cand(i, cat="sports") for i in range(1, 20)]
    wed_cands = [_make_rich_cand(i, cat="sports") for i in range(30, 50)]
    sync_db.add_all([
        _seed_slate(mon_day, mon_cands),
        _seed_slate(wed_day, wed_cands),
        RankingGrade(
            slate_id=f"label-triage-daily-{mon_day}",
            surface="label_triage",
            grader=f"user:{owner.id}",
            expert=True,
            position=1,
            item_key=mon_cands[-1]["item_key"],
            grade="shareable",
        ),
        RankingGrade(
            slate_id=f"label-triage-daily-{mon_day}",
            surface="label_triage",
            grader=f"user:{owner.id}",
            expert=True,
            position=2,
            item_key=mon_cands[-2]["item_key"],
            grade="shareable",
        ),
    ])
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
            r_mon = await client.get(
                f"/api/admin/ranking/label/batch/label-triage-daily-{mon_day}",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_mon.status_code == 200
            for row in r_mon.json()["items"]:
                hl = str(row["card"].get("headline") or "")
                is_planted = not hl.endswith("right now") or "62 percent" not in hl
                await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer tok-helper"},
                    json={
                        "batch_id": f"label-triage-daily-{mon_day}",
                        "position": row["position"],
                        "item_key": row["item_key"],
                        "answer": "fix" if is_planted else "keep",
                    },
                )

            _freeze_clock(monkeypatch, datetime(2025, 3, 12, 18, 0, tzinfo=timezone.utc))
            r_wed = await client.get(
                f"/api/admin/ranking/label/batch/label-triage-daily-{wed_day}",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_wed.status_code == 200
            wed_items = r_wed.json()["items"]
            assert r_wed.json()["daily_streak"] == 1

            planted_row = next(
                row
                for row in wed_items
                if not str(row["card"].get("headline") or "").endswith("right now")
                or "62 percent" not in str(row["card"].get("headline") or "")
            )
            # First answer WRONG ("keep" on a planted card) -> score 0/1 and locked.
            r_wrong = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer tok-helper"},
                json={
                    "batch_id": f"label-triage-daily-{wed_day}",
                    "position": planted_row["position"],
                    "item_key": planted_row["item_key"],
                    "answer": "keep",
                },
            )
            assert r_wrong.status_code == 200
            assert r_wrong.json()["check_feedback"]["caught"] is False
            assert r_wrong.json()["check_feedback"]["line"].startswith(
                "This one had a planted mistake."
            )
            assert r_wrong.json()["check_score"] == {
                "checks_correct": 0,
                "checks_total": 1,
                "accuracy_pct": 0,
            }

            # Re-POST "fix" after seeing feedback -> score MUST stay 0/1.
            r_retry = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer tok-helper"},
                json={
                    "batch_id": f"label-triage-daily-{wed_day}",
                    "position": planted_row["position"],
                    "item_key": planted_row["item_key"],
                    "answer": "fix",
                },
            )
            assert r_retry.status_code == 200
            assert r_retry.json()["check_feedback"]["caught"] is False
            assert r_retry.json()["check_score"] == {
                "checks_correct": 0,
                "checks_total": 1,
                "accuracy_pct": 0,
            }

            # Finish remaining cards on Wednesday -> streak becomes 2 across Tuesday's empty gap.
            for row in wed_items:
                if row["item_key"] == planted_row["item_key"]:
                    continue
                hl = str(row["card"].get("headline") or "")
                is_planted = not hl.endswith("right now") or "62 percent" not in hl
                await client.post(
                    "/api/admin/ranking/label/answers",
                    headers={"Authorization": "Bearer tok-helper"},
                    json={
                        "batch_id": f"label-triage-daily-{wed_day}",
                        "position": row["position"],
                        "item_key": row["item_key"],
                        "answer": "fix" if is_planted else "keep",
                    },
                )

            r_summary = await client.get(
                f"/api/admin/ranking/label/summary?batch_id=label-triage-daily-{wed_day}",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_summary.status_code == 200
            assert r_summary.json()["daily_streak"] == 2
            assert r_summary.json()["check_score"]["checks_correct"] == 3
            assert r_summary.json()["check_score"]["checks_total"] == 4
            assert r_summary.json()["check_score"]["accuracy_pct"] == 75
    finally:
        app.dependency_overrides.clear()
        sync_db.close()


def test_daily_checks_recheck_market_key_union_for_standalone_and_roundup():
    """Checker 12:59 PM (#14562): standalone + roundup sharing a market cannot both be checks."""
    from app.utils.label_batch_mixing import (
        extract_item_market_keys,
        find_market_repeat_conflicts,
    )

    cands = [_make_rich_cand(i, cat="sports") for i in range(1, 21)]
    roundup_cand = {
        "item_key": "bundle:custom_sports_roundup",
        "type": "bundle",
        "title": "Fictional Sports Roundup",
        "category": "sports",
        "score": 80.0,
        "card": {
            "type": "bundle",
            "title": "Fictional Sports Roundup",
            "headline": "Three regional league stories moved today",
            "data": {
                "title": "Fictional Sports Roundup",
                "items": [
                    {
                        "type": "futures",
                        "data": {
                            "id": 5021,
                            "name": "Contender 21 wins title",
                            "llm_sport_category": "sports",
                            "top_outcomes": [{"name": "Yes", "probability": 0.62, "rendered_percent": 62}],
                        },
                    },
                    {
                        "type": "futures",
                        "data": {
                            "id": 5022,
                            "name": "Contender 22 wins title",
                            "llm_sport_category": "sports",
                            "top_outcomes": [{"name": "Yes", "probability": 0.41, "rendered_percent": 41}],
                        },
                    },
                ],
            },
        },
    }
    standalone_21 = daily_label_set.feed_candidate_to_triage_card(_make_rich_cand(21, cat="sports"))
    roundup_card = daily_label_set.feed_candidate_to_triage_card(roundup_cand)
    assert standalone_21 is not None and roundup_card is not None
    assert {"mid:5021", "mid:5022"} <= extract_item_market_keys(roundup_card)

    # When both checks share market 5021 inside owner_kept_cards, only one can be chosen.
    spec = daily_label_set.build_daily_triage_spec(
        {"candidates": cands, "served_order": [c["item_key"] for c in cands]},
        day_str="2025-03-11",
        today_str="2025-03-11",
        grader="user:77",
        allowed_categories=["sports"],
        owner_kept_cards=[standalone_21, roundup_card],
    )
    all_checks = [*spec["planted_items"], *spec["known_clean_items"]]
    seen_mid_5021 = [
        chk["item_key"] for chk in all_checks if "mid:5021" in extract_item_market_keys(chk)
    ]
    assert len(seen_mid_5021) == 1
    assert find_market_repeat_conflicts(daily_label_set.mix_spec_items(spec)) == []

    # Also test donor_pool check selection where both standalone 21 and roundup are spare donors.
    cand_21 = _make_rich_cand(21, cat="sports")
    spec_donor = daily_label_set.build_daily_triage_spec(
        {
            "candidates": [*cands, cand_21, roundup_cand],
            "served_order": [c["item_key"] for c in [*cands, cand_21, roundup_cand]],
        },
        day_str="2025-03-12",
        today_str="2025-03-12",
        grader="user:77",
        allowed_categories=["sports"],
        owner_kept_cards=[],
        real_limit=20,
    )
    donor_checks = [*spec_donor["planted_items"], *spec_donor["known_clean_items"]]
    seen_donor_5021 = [
        chk["item_key"] for chk in donor_checks if "mid:5021" in extract_item_market_keys(chk)
    ]
    assert len(seen_donor_5021) == 1
    assert find_market_repeat_conflicts(daily_label_set.mix_spec_items(spec_donor)) == []


def test_roundup_with_missing_or_nonnumeric_member_id_survives_and_blocks_repeat():
    """Checker 3:01 PM (#14562): empty/non-numeric member ids must not crash set; key ids merge."""
    from app.utils.label_batch_mixing import (
        extract_bundle_key_market_ids,
        extract_item_market_keys,
        find_market_repeat_conflicts,
    )

    cands = [_make_rich_cand(i, cat="sports") for i in range(1, 21)]
    # Member 1 has numeric id 5021; member 2 has unusable id ("" / "bad" / bool / None) while
    # the structured roundup key carries both 5021 and 5022.
    for bad_id in ("", "   ", "not-an-id", True, None):
        partial_roundup = {
            "item_key": "bundle:theme:sports:5021-5022",
            "type": "bundle",
            "title": "Harbor League Doubleheader",
            "category": "sports",
            "score": 88.0,
            "card": {
                "type": "bundle",
                "title": "Harbor League Doubleheader",
                "headline": "Harbor Owls up 12 points",
                "data": {
                    "title": "Harbor League Doubleheader",
                    "items": [
                        {
                            "type": "futures",
                            "data": {
                                "id": 5021,
                                "name": "Harbor Owls win division",
                                "llm_sport_category": "sports",
                                "top_outcomes": [{"name": "Yes", "probability": 0.62, "rendered_percent": 62}],
                            },
                        },
                        {
                            "type": "futures",
                            "data": {
                                **({"id": bad_id} if bad_id is not None else {}),
                                "name": "Metro Falcons make playoffs",
                                "llm_sport_category": "sports",
                                "top_outcomes": [{"name": "Yes", "probability": 0.44, "rendered_percent": 44}],
                            },
                        },
                    ],
                },
            },
        }
        card = daily_label_set.feed_candidate_to_triage_card(partial_roundup)
        assert card is not None
        assert extract_item_market_keys(card) >= {"mid:5021", "mid:5022"}

    # An incomplete roundup key with an empty slot skips the empty piece and keeps valid IDs;
    # ordinary prose slugs containing years never fabricate market IDs.
    assert extract_bundle_key_market_ids("bundle:theme:sports:5021--5022") == {"mid:5021", "mid:5022"}
    assert extract_bundle_key_market_ids("bundle:roundup:machinery-2026-summed-up") == set()

    # Healthy cards survive even with an unusable member ID inside the roundup, and standalone
    # market 5022 cannot repeat beside that roundup.
    standalone_22 = _make_rich_cand(22, cat="sports")
    broken_roundup = {
        "item_key": "bundle:theme:sports:5021-5022",
        "type": "bundle",
        "title": "Harbor League Doubleheader",
        "category": "sports",
        "score": 88.0,
        "card": {
            "type": "bundle",
            "title": "Harbor League Doubleheader",
            "headline": "Harbor Owls up 12 points",
            "data": {
                "title": "Harbor League Doubleheader",
                "items": [
                    {
                        "type": "futures",
                        "data": {
                            "id": 5021,
                            "name": "Harbor Owls win division",
                            "llm_sport_category": "sports",
                            "top_outcomes": [{"name": "Yes", "probability": 0.62, "rendered_percent": 62}],
                        },
                    },
                    {
                        "type": "futures",
                        "data": {
                            "id": "invalid-member",
                            "name": "Metro Falcons make playoffs",
                            "llm_sport_category": "sports",
                            "top_outcomes": [{"name": "Yes", "probability": 0.44, "rendered_percent": 44}],
                        },
                    },
                ],
            },
        },
    }
    all_cands = [broken_roundup, standalone_22, *cands]
    spec = daily_label_set.build_daily_triage_spec(
        {"candidates": all_cands, "served_order": [c["item_key"] for c in all_cands]},
        day_str="2025-03-13",
        today_str="2025-03-13",
        grader="user:77",
        allowed_categories=["sports"],
        owner_kept_cards=[],
        real_limit=15,
    )
    mixed = daily_label_set.mix_spec_items(spec)
    assert len(spec["real_items"]) == 15
    assert find_market_repeat_conflicts(mixed) == []
    assert [it["item_key"] for it in mixed if "mid:5022" in extract_item_market_keys(it)] in (
        ["bundle:theme:sports:5021-5022"],
        ["futures:5022"],
    )


@pytest.mark.asyncio
async def test_existing_check_duplicates_agree_on_first_locked_answer_note_and_export(
    monkeypatch,
):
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
                f"/api/admin/ranking/label/batch/{batch_id}",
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
            grader_key = f"user:{helper_a.id}"
            # Seed two conflicting historical rows on the same check card (first="keep", later="fix").
            first_row = RankingGrade(
                slate_id=batch_id,
                surface="label_triage",
                grader=grader_key,
                expert=False,
                position=planted_row["position"],
                item_key=planted_row["item_key"],
                grade="shareable",  # decodes to "keep" on label_triage
                note="Original note",
                graded_at=datetime(2025, 3, 14, 18, 0, 1, tzinfo=timezone.utc),
            )
            later_row = RankingGrade(
                slate_id=batch_id,
                surface="label_triage",
                grader=grader_key,
                expert=False,
                position=planted_row["position"],
                item_key=planted_row["item_key"],
                grade="interesting",  # decodes to "fix" on label_triage
                note="Later dup note",
                graded_at=datetime(2025, 3, 14, 18, 0, 9, tzinfo=timezone.utc),
            )
            sync_db.add_all([first_row, later_row])
            sync_db.commit()

            # Retry with a different answer/note: MUST return first locked answer, first note, and feedback for first answer.
            r_retry = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"Authorization": "Bearer tok-helper"},
                json={
                    "batch_id": batch_id,
                    "position": planted_row["position"],
                    "item_key": planted_row["item_key"],
                    "answer": "drop",
                    "note": "Retry unsaved note",
                },
            )
            assert r_retry.status_code == 200
            retry_body = r_retry.json()
            assert retry_body["answer"] == "keep"
            assert retry_body["note"] == "Original note"
            assert retry_body["check_feedback"]["caught"] is False
            assert retry_body["check_score"] == {
                "checks_correct": 0,
                "checks_total": 1,
                "accuracy_pct": 0,
            }

            # Summary MUST agree on first locked answer (0/1).
            r_summary = await client.get(
                f"/api/admin/ranking/label/summary?batch_id={batch_id}",
                headers={"Authorization": "Bearer tok-helper"},
            )
            assert r_summary.status_code == 200
            assert r_summary.json()["check_score"] == {
                "checks_correct": 0,
                "checks_total": 1,
                "accuracy_pct": 0,
            }

            # Export for the batch MUST return 1 effective row using first locked answer + note.
            r_export = await client.get(
                f"/api/admin/ranking/label/answers-export?batch_id={batch_id}&grader={grader_key}",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_export.status_code == 200
            export_rows = r_export.json()["rows"]
            assert len(export_rows) == 1
            assert export_rows[0]["item_key"] == planted_row["item_key"]
            assert export_rows[0]["answer"] == "keep"
            assert export_rows[0]["note"] == "Original note"

            # Both historical rows remain intact in DB.
            remaining = (
                sync_db.query(RankingGrade)
                .filter(
                    RankingGrade.slate_id == batch_id,
                    RankingGrade.grader == grader_key,
                    RankingGrade.item_key == planted_row["item_key"],
                )
                .all()
            )
            assert len(remaining) == 2
    finally:
        app.dependency_overrides.clear()
        sync_db.close()


@pytest.mark.asyncio
async def test_ordinary_triage_prefix_uses_latest_and_runtime_check_snapshot_uses_first(
    monkeypatch,
):
    from app.routes.admin_ranking_eval import grades_for_label_scoring

    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    batch_id = "label-triage-daily-2025-03-15"
    grader_key = f"user:{helper_a.id}"
    ord_key = "triage:ordinary-card-1"
    str_false_key = "ordinary-str-false-flag-1"
    chk_key = "runtime-check-no-prefix-1"

    sync_db.add_all([
        RankingGrade(
            slate_id=batch_id,
            surface="label_triage",
            grader=grader_key,
            expert=False,
            position=1,
            item_key=ord_key,
            grade="shareable",  # "keep"
            note="First ordinary",
            graded_at=datetime(2025, 3, 15, 10, 0, 1, tzinfo=timezone.utc),
            served_card_json=json.dumps({"item_key": ord_key, "is_check": False}),
        ),
        RankingGrade(
            slate_id=batch_id,
            surface="label_triage",
            grader=grader_key,
            expert=False,
            position=1,
            item_key=ord_key,
            grade="neither",  # "drop"
            note="Latest ordinary",
            graded_at=datetime(2025, 3, 15, 10, 0, 9, tzinfo=timezone.utc),
            served_card_json=json.dumps({"item_key": ord_key, "is_check": False}),
        ),
        RankingGrade(
            slate_id=batch_id,
            surface="label_triage",
            grader=grader_key,
            expert=False,
            position=3,
            item_key=str_false_key,
            grade="shareable",  # "keep"
            note="First str false",
            graded_at=datetime(2025, 3, 15, 10, 0, 3, tzinfo=timezone.utc),
            served_card_json=json.dumps({"item_key": str_false_key, "is_check": "false"}),
        ),
        RankingGrade(
            slate_id=batch_id,
            surface="label_triage",
            grader=grader_key,
            expert=False,
            position=3,
            item_key=str_false_key,
            grade="neither",  # "drop"
            note="Latest str false",
            graded_at=datetime(2025, 3, 15, 10, 0, 11, tzinfo=timezone.utc),
            served_card_json=json.dumps({"item_key": str_false_key, "is_check": "false"}),
        ),
        RankingGrade(
            slate_id=batch_id,
            surface="label_triage",
            grader=grader_key,
            expert=False,
            position=2,
            item_key=chk_key,
            grade="shareable",  # "keep"
            note="First check",
            graded_at=datetime(2025, 3, 15, 10, 0, 2, tzinfo=timezone.utc),
            served_card_json=json.dumps({"item_key": chk_key, "check_kind": "planted"}),
        ),
        RankingGrade(
            slate_id=batch_id,
            surface="label_triage",
            grader=grader_key,
            expert=False,
            position=2,
            item_key=chk_key,
            grade="interesting",  # "fix"
            note="Later check missing snapshot",
            graded_at=datetime(2025, 3, 15, 10, 0, 10, tzinfo=timezone.utc),
            served_card_json=None,
        ),
    ])
    sync_db.commit()

    all_rows = sync_db.query(RankingGrade).filter(RankingGrade.slate_id == batch_id).all()
    scored = {g["item_key"]: g["grade"] for g in grades_for_label_scoring(all_rows)}
    assert scored[ord_key] == "drop"
    assert scored[str_false_key] == "drop"
    assert scored[chk_key] == "keep"

    _install_auth_and_db(monkeypatch, sync_db, {"tok-owner": owner, "tok-helper": helper_a})
    monkeypatch.setattr("app.routes.admin.get_db_rw", get_db)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_export = await client.get(
                f"/api/admin/ranking/label/answers-export?batch_id={batch_id}&grader={grader_key}",
                headers={"Authorization": "Bearer tok-owner"},
            )
            assert r_export.status_code == 200
            by_key = {row["item_key"]: row for row in r_export.json()["rows"]}
            assert by_key[ord_key]["answer"] == "drop"
            assert by_key[ord_key]["note"] == "Latest ordinary"
            assert by_key[str_false_key]["answer"] == "drop"
            assert by_key[str_false_key]["note"] == "Latest str false"
            assert by_key[chk_key]["answer"] == "keep"
            assert by_key[chk_key]["note"] == "First check"
    finally:
        app.dependency_overrides.clear()
        sync_db.close()


@pytest.mark.asyncio
async def test_export_daily_slate_fallback_logs_privacy_safe_warning(monkeypatch, caplog):
    import logging
    from app.routes import admin_ranking_eval

    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
    batch_id = "label-triage-daily-2025-03-16"
    grader_key = f"user:{helper_a.id}"
    sync_db.add(
        RankingGrade(
            slate_id=batch_id,
            surface="label_triage",
            grader=grader_key,
            expert=False,
            position=1,
            item_key="chk-export-warn-1",
            grade="shareable",
            note=None,
            graded_at=datetime(2025, 3, 16, 10, 0, 1, tzinfo=timezone.utc),
            served_card_json=json.dumps({"item_key": "chk-export-warn-1", "is_check": True}),
        )
    )
    sync_db.commit()

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("sentinel-secret-text")

    monkeypatch.setattr(admin_ranking_eval, "_resolve_label_batch_spec", _boom)
    _install_auth_and_db(monkeypatch, sync_db, {"tok-owner": owner, "tok-helper": helper_a})
    monkeypatch.setattr("app.routes.admin.get_db_rw", get_db)
    try:
        with caplog.at_level(logging.WARNING, logger="app.routes.admin_ranking_eval"):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                r_export = await client.get(
                    f"/api/admin/ranking/label/answers-export?batch_id={batch_id}&grader={grader_key}",
                    headers={"Authorization": "Bearer tok-owner"},
                )
        assert r_export.status_code == 200
        warnings = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.WARNING]
        assert any(
            batch_id in msg
            and "RuntimeError" in msg
            and "sentinel-secret-text" not in msg
            for msg in warnings
        )
    finally:
        app.dependency_overrides.clear()
        sync_db.close()
