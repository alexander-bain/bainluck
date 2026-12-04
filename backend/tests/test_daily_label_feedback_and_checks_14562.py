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
    sync_db, owner, helper_a, _helper_b = _setup_db(add_categories_column=True)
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
                prompt_hint = " ".join(row["card"].get("what_to_check") or []).lower()
                is_planted = "finishes its sentence" in prompt_hint or "agrees with the row" in prompt_hint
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
                prompt_hint = " ".join(row["card"].get("what_to_check") or []).lower()
                is_planted = "finishes its sentence" in prompt_hint or "agrees with the row" in prompt_hint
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
                        caught_seen += 1
                    else:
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
