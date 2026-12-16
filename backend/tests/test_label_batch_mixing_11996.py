"""Unit tests for 506: A + 507: B batch mixing and unified labeling catalog (#11996)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from pathlib import Path

import httpx
from httpx import ASGITransport
import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session

from app.main import app
from app.models.models import RankingGrade
from app.services.database import get_db, get_db_rw
from app.utils.label_batch_mixing import (
    compute_peer_agreement,
    is_signed_in_grader,
    mix_batch_items,
    score_labeler_checks,
    strip_check_answers,
)
from app.utils.unified_labeling import (
    LABEL_SURFACES,
    SURFACE_FROM_DB_MAP,
    SURFACE_TO_DB_MAP,
    UNIFIED_LABEL_BATCHES,
    build_batch_payload,
    decode_label_grade,
    get_mixed_batch_items,
    summarize_batch_rows,
)


def test_mix_batch_items_is_deterministic_spreads_checks_and_keeps_first_slot_real() -> None:
    real = [{"item_key": f"real:{i}", "title": f"Real {i}"} for i in range(8)]
    planted = [{"item_key": f"planted:{i}", "expected_answer": "false"} for i in range(2)]
    clean = [{"item_key": f"clean:{i}", "expected_answer": "true"} for i in range(2)]

    first = mix_batch_items(real, planted_items=planted, known_clean_items=clean, seed="seed-a")
    second = mix_batch_items(real, planted_items=planted, known_clean_items=clean, seed="seed-a")

    assert first == second
    assert [item["position"] for item in first] == list(range(1, 13))
    # First card is reserved for a real item so checks don't sit at position 1.
    assert first[0].get("check_kind") is None

    check_positions = [item["position"] for item in first if item.get("check_kind") is not None]
    assert len(check_positions) == 4
    # Planted & known-clean items are spread across the deck, not clumped consecutively.
    assert max(check_positions) - min(check_positions) >= 6
    assert any(b - a > 1 for a, b in zip(check_positions, check_positions[1:]))


def test_strip_check_answers_hides_server_only_check_fields() -> None:
    mixed = get_mixed_batch_items("label-claim-v1")
    assert any(item.get("check_kind") == "planted" for item in mixed)
    assert any(item.get("check_kind") == "known_clean" for item in mixed)

    stripped = strip_check_answers(mixed)
    assert len(stripped) == len(mixed)
    forbidden = {
        "check_kind",
        "expected_answer",
        "accepted_catch_answers",
        "false_alarm_answers",
        "check_explanation",
    }
    for row in stripped:
        assert not (forbidden & set(row.keys()))
    raw_json = json.dumps(stripped).lower()
    assert "planted" not in raw_json
    assert "known_clean" not in raw_json


def test_score_labeler_checks_computes_catch_rate_and_false_alarm_rate() -> None:
    checks = {
        "p1": {"check_kind": "planted", "expected_answer": "false", "accepted_catch_answers": ("false",)},
        "p2": {"check_kind": "planted", "expected_answer": "false", "accepted_catch_answers": ("false",)},
        "c1": {"check_kind": "known_clean", "expected_answer": "true", "false_alarm_answers": ("false",)},
        "c2": {"check_kind": "known_clean", "expected_answer": "true", "false_alarm_answers": ("false",)},
    }
    answers = {
        "p1": "false",   # caught
        "p2": "true",    # missed
        "c1": "true",    # clean ok
        "c2": "false",   # false alarm
    }
    metrics = score_labeler_checks(answers, checks)
    assert metrics["planted_seen"] == 2
    assert metrics["planted_caught"] == 1
    assert metrics["catch_rate"] == 0.5
    assert metrics["known_clean_seen"] == 2
    assert metrics["false_alarms"] == 1
    assert metrics["false_alarm_rate"] == 0.5
    assert metrics["known_total"] == 4
    assert metrics["known_exact_matches"] == 2
    assert metrics["known_accuracy"] == 0.5


def test_compute_peer_agreement_returns_none_with_no_overlap_and_exact_rate_with_peers() -> None:
    solo = [{"grader": "user:101", "item_key": "k1", "grade": "true"}]
    solo_stats = compute_peer_agreement("user:101", solo)
    assert solo_stats["done_count"] == 1
    assert solo_stats["peer_overlap_items"] == 0
    assert solo_stats["peer_agreement_rate"] is None

    paired = [
        {"grader": "user:101", "item_key": "k1", "grade": "true"},
        {"grader": "user:101", "item_key": "k2", "grade": "false"},
        {"grader": "user:202", "item_key": "k1", "grade": "true"},
        {"grader": "user:202", "item_key": "k2", "grade": "true"},
    ]
    paired_stats = compute_peer_agreement("user:101", paired)
    assert paired_stats["done_count"] == 2
    assert paired_stats["peer_overlap_items"] == 2
    assert paired_stats["peer_matched_items"] == 1
    assert paired_stats["peer_agreement_rate"] == 0.5


def test_call120_peer_agreement_counts_signed_in_accounts_only_never_double_counting_legacy_keys() -> None:
    assert is_signed_in_grader("user:364") is True
    assert is_signed_in_grader(" user:42 ") is True
    assert is_signed_in_grader("Alex") is False
    assert is_signed_in_grader("user:0") is False
    assert is_signed_in_grader("user:abc") is False
    assert is_signed_in_grader("") is False

    # Same person labeled once under legacy typed name and again under signed-in user:<id>:
    # must NEVER count as two peers agreeing in either direction.
    same_person_two_keys = [
        {"grader": "Alex", "item_key": "k1", "grade": "true"},
        {"grader": "Alex", "item_key": "k2", "grade": "false"},
        {"grader": "user:364", "item_key": "k1", "grade": "true"},
        {"grader": "user:364", "item_key": "k2", "grade": "false"},
    ]
    signed_stats = compute_peer_agreement("user:364", same_person_two_keys)
    assert signed_stats["done_count"] == 2
    assert signed_stats["peer_overlap_items"] == 0
    assert signed_stats["peer_matched_items"] == 0
    assert signed_stats["peer_agreement_rate"] is None
    assert signed_stats["other_labeler_count"] == 0

    legacy_stats = compute_peer_agreement("Alex", same_person_two_keys)
    assert legacy_stats["done_count"] == 2
    assert legacy_stats["peer_overlap_items"] == 0
    assert legacy_stats["peer_matched_items"] == 0
    assert legacy_stats["peer_agreement_rate"] is None
    assert legacy_stats["other_labeler_count"] == 0

    # Two legacy typed-name labelers also never compute peer agreement against each other.
    two_legacy = [
        {"grader": "Alex", "item_key": "k1", "grade": "true"},
        {"grader": "Fable Helper", "item_key": "k1", "grade": "true"},
    ]
    assert compute_peer_agreement("Alex", two_legacy)["peer_agreement_rate"] is None
    assert compute_peer_agreement("Fable Helper", two_legacy)["peer_overlap_items"] == 0

    # When two distinct signed-in accounts disagree, a legacy typed-name row on the
    # same item cannot swing or tie-break peer agreement.
    signed_disagree_with_legacy = [
        {"grader": "user:364", "item_key": "k1", "grade": "true"},
        {"grader": "user:901", "item_key": "k1", "grade": "false"},
        {"grader": "Alex", "item_key": "k1", "grade": "true"},
    ]
    disagree_stats = compute_peer_agreement("user:364", signed_disagree_with_legacy)
    assert disagree_stats["peer_overlap_items"] == 1
    assert disagree_stats["peer_matched_items"] == 0
    assert disagree_stats["peer_agreement_rate"] == 0.0
    assert disagree_stats["other_labeler_count"] == 1


def test_unified_batches_satisfy_506a_five_examples_three_question_kinds_and_clean_probs() -> None:
    expected_kinds = {"claim_truth", "compare_pair", "keep_fix_drop", "discover_single"}
    assert {spec["question_kind"] for spec in UNIFIED_LABEL_BATCHES.values()} == expected_kinds
    assert set(LABEL_SURFACES) == {spec["surface"] for spec in UNIFIED_LABEL_BATCHES.values()}

    for batch_id, spec in UNIFIED_LABEL_BATCHES.items():
        # 5 choices (Great/Keep/Fix/Dull/Drop) for keep_fix_drop per Call 387; 3 otherwise.
        # Discover batches have 5 worked examples; owner-graded Rodeo has none (Call 369).
        expected_choices = 5 if spec["question_kind"] == "keep_fix_drop" else 3
        assert len(spec["choices"]) == expected_choices
        if batch_id.startswith("label-rodeo-pair-"):
            assert spec["examples"] == []
        else:
            assert len(spec["examples"]) == 5
        valid_values = {c["value"] for c in spec["choices"]}
        for ex in spec["examples"]:
            ex_valid = {c["value"] for c in ex.get("choices") or spec["choices"]}
            assert ex["correct_answer"] in ex_valid
            assert ex["explanation"].strip()
            assert ex["rule_tip"].strip()

        # Lossless bijection onto RankingGrade check values ('shareable', 'interesting', 'neither', 'dull').
        surface = spec["surface"]
        db_map = SURFACE_TO_DB_MAP[surface]
        assert valid_values <= set(db_map.keys())
        assert set(db_map.values()) <= {"shareable", "interesting", "neither", "dull", "great"}
        assert set(SURFACE_FROM_DB_MAP[surface].keys()) == set(db_map.values())
        for ans in valid_values:
            assert decode_label_grade(surface, db_map[ans]) == ans

        # Client payload has real + mixed checks (with check metadata stripped) and non-empty inline guidance.
        payload = build_batch_payload(batch_id)
        assert payload["total_items"] >= 10
        assert len(payload["items"]) == payload["total_items"]
        assert payload["instructions"]
        for item in payload["items"]:
            assert item["prompt"].strip()
            assert item["card"]["what_to_check"]


def test_summarize_batch_rows_keeps_non_expert_helpers_apart_from_expert_gold() -> None:
    mixed = get_mixed_batch_items("label-claim-v1")
    first_real = next(i for i in mixed if i.get("check_kind") is None)["item_key"]
    planted = next(i for i in mixed if i.get("check_kind") == "planted")
    clean = next(i for i in mixed if i.get("check_kind") == "known_clean")

    rows = [
        {"grader": "user:202", "expert": False, "item_key": first_real, "grade": "true"},
        {"grader": "user:202", "expert": False, "item_key": planted["item_key"], "grade": planted["expected_answer"]},
        {"grader": "user:202", "expert": False, "item_key": clean["item_key"], "grade": clean["expected_answer"]},
        {"grader": "user:101", "expert": True, "item_key": first_real, "grade": "true"},
    ]
    summary = summarize_batch_rows("label-claim-v1", rows, grader="user:202")
    assert summary["helper_rows_kept_apart"] is True
    assert summary["grader_pool"] == "helper_separate"
    assert summary["grader_expert"] is False
    assert summary["expert_labeler_count"] == 1
    assert summary["helper_labeler_count"] == 1
    assert summary["peer_overlap_items"] == 1
    assert summary["peer_agreement_rate"] == 1.0
    assert summary["check_performance"]["planted_caught"] == 1
    assert summary["check_performance"]["false_alarms"] == 0


def test_summarize_batch_rows_preserves_legacy_rows_untouched_while_isolating_peer_agreement() -> None:
    mixed = get_mixed_batch_items("label-claim-v1")
    first_real = next(i for i in mixed if i.get("check_kind") is None)["item_key"]

    rows = [
        {"grader": "Alex", "expert": True, "item_key": first_real, "grade": "true"},
        {"grader": "user:364", "expert": True, "item_key": first_real, "grade": "true"},
    ]
    summary_signed = summarize_batch_rows("label-claim-v1", rows, grader="user:364")
    # Both rows stay preserved in completion counts / labeler roster.
    assert {row["grader"]: row["done_count"] for row in summary_signed["labelers"]} == {
        "Alex": 1,
        "user:364": 1,
    }
    assert summary_signed["expert_labeler_count"] == 2
    # But Alex (legacy typed name) + user:364 (signed-in) never count as peers agreeing.
    assert summary_signed["peer_overlap_items"] == 0
    assert summary_signed["peer_agreement_rate"] is None
    assert summary_signed["other_labeler_count"] == 0

    # A signed-in user who has not labeled any row yet counts only signed-in peers.
    unstarted = summarize_batch_rows("label-claim-v1", rows, grader="user:999")
    assert unstarted["other_labeler_count"] == 1
    unstarted_legacy = summarize_batch_rows("label-claim-v1", rows, grader="Legacy Name")
    assert unstarted_legacy["other_labeler_count"] == 0


def test_claim_examples_are_grounded_in_shipped_eval_markets() -> None:
    dev_path = Path(__file__).resolve().parents[1] / "data" / "evals" / "cu_dev_200_v1.json"
    dev_ids = {int(m["market_id"]) for m in json.loads(dev_path.read_text())["markets"]}
    claim_batch = UNIFIED_LABEL_BATCHES["label-claim-v1"]
    real_and_check = claim_batch["real_items"] + claim_batch["planted_items"] + claim_batch["known_clean_items"]
    for item in real_and_check:
        assert int(item["market_id"]) in dev_ids
        # No accidental American odds strings in any 506: A claim item.
        text_blob = json.dumps(item)
        assert not re.search(r"[+-]\d{3}\b", text_blob)


def _sqlite_ranking_grades_engine():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "ranking_slates_12095.py"
    )
    mig_text = mig_path.read_text(encoding="utf-8")
    for allowed in ("shareable", "interesting", "neither"):
        assert f"'{allowed}'" in mig_text

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE ranking_grades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slate_id VARCHAR(64) NOT NULL,
                    surface VARCHAR(32) NOT NULL,
                    grader VARCHAR(40) NOT NULL,
                    expert BOOLEAN NOT NULL,
                    position INTEGER NOT NULL,
                    item_key VARCHAR(120) NOT NULL,
                    grade VARCHAR(16) NOT NULL,
                    note VARCHAR(300),
                    served_card_json JSON,
                    graded_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                    CONSTRAINT ck_ranking_grades_grade CHECK (
                        grade IN ('shareable', 'interesting', 'neither')
                    )
                )
                """
            )
        )
    return engine


@pytest.mark.asyncio
async def test_unified_label_http_routes_auth_isolation_and_empty_peer_rate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_token = "test-11996-admin-token"
    monkeypatch.setenv("ADMIN_TOKEN", admin_token)
    now = datetime.now(timezone.utc)
    engine = _sqlite_ranking_grades_engine()
    sync_session = Session(engine, expire_on_commit=False)

    def _restore_utc(target, _context, _attrs=None) -> None:
        if target.graded_at is not None and target.graded_at.tzinfo is None:
            target.graded_at = target.graded_at.replace(tzinfo=timezone.utc)

    event.listen(RankingGrade, "load", _restore_utc)
    event.listen(RankingGrade, "refresh", _restore_utc)

    class _AsyncRankingGradeSession:
        def add(self, obj: RankingGrade) -> None:
            if getattr(obj, "graded_at", None) is None:
                obj.graded_at = now
            sync_session.add(obj)

        async def commit(self) -> None:
            sync_session.commit()

        async def execute(self, stmt):
            return sync_session.execute(stmt)

    # Seed one normal Discover grade to prove /api/admin/ranking/grades keeps it
    # while leaving out all unified labeling surfaces.
    sync_session.add(
        RankingGrade(
            slate_id="discover-control",
            surface="discover",
            grader="Alex",
            expert=True,
            position=1,
            item_key="futures:999",
            grade="shareable",
            graded_at=now,
        )
    )
    sync_session.commit()

    async_session = _AsyncRankingGradeSession()

    async def _db_override():
        yield async_session

    prior_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _db_override
    app.dependency_overrides[get_db_rw] = _db_override
    headers = {"Authorization": f"Bearer {admin_token}"}
    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            mixed_claim = get_mixed_batch_items("label-claim-v1")
            real_item = next(c for c in mixed_claim if c.get("check_kind") is None)
            planted_item = next(c for c in mixed_claim if c.get("check_kind") == "planted")
            clean_item = next(c for c in mixed_claim if c.get("check_kind") == "known_clean")

            # 1. Missing admin token is refused on every unified labeling route.
            assert (await client.get("/api/admin/ranking/label/batches")).status_code == 403
            assert (
                await client.get("/api/admin/ranking/label/batch/label-claim-v1")
            ).status_code == 403
            unauth_post = await client.post(
                "/api/admin/ranking/label/answers",
                json={
                    "batch_id": "label-claim-v1",
                    "grader": "Helper",
                    "position": real_item["position"],
                    "item_key": real_item["item_key"],
                    "answer": "true",
                },
            )
            assert unauth_post.status_code == 403
            assert (
                await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "label-claim-v1"},
                )
            ).status_code == 403

            # 2. Batches list + served items across all 3 surfaces leak no check fields.
            r_list = await client.get("/api/admin/ranking/label/batches", headers=headers)
            assert r_list.status_code == 200, r_list.text
            assert [b["batch_id"] for b in r_list.json()["batches"]] == [
                "label-claim-v1",
                "label-compare-v1",
                "label-triage-v1",
                "label-outside-test-100-v1",
                "label-rodeo-pair-v1",
                "label-rodeo-pair-v2",
            ]
            forbidden = {
                "check_kind",
                "expected_answer",
                "accepted_catch_answers",
                "false_alarm_answers",
                "check_explanation",
            }
            for bid in ("label-claim-v1", "label-compare-v1", "label-triage-v1"):
                r_batch = await client.get(
                    f"/api/admin/ranking/label/batch/{bid}",
                    headers={**headers, "X-Grader-Name": "Fable Helper"},
                )
                assert r_batch.status_code == 200, r_batch.text
                payload = r_batch.json()
                assert len(payload["examples"]) == 5
                for card in payload["items"]:
                    assert not (forbidden & set(card.keys()))
                raw_items = json.dumps(payload["items"]).lower()
                assert "planted" not in raw_items
                assert "known_clean" not in raw_items

            # 3. Unknown batch (404), invalid answer (422), and position mismatch (422) are rejected.
            assert (
                await client.get("/api/admin/ranking/label/batch/no-such-batch", headers=headers)
            ).status_code == 404
            assert (
                await client.post(
                    "/api/admin/ranking/label/answers",
                    headers=headers,
                    json={
                        "batch_id": "no-such-batch",
                        "grader": "Fable Helper",
                        "position": 1,
                        "item_key": real_item["item_key"],
                        "answer": "true",
                    },
                )
            ).status_code == 404
            assert (
                await client.get(
                    "/api/admin/ranking/label/summary",
                    params={"batch_id": "no-such-batch"},
                    headers=headers,
                )
            ).status_code == 404
            assert (
                await client.post(
                    "/api/admin/ranking/label/answers",
                    headers=headers,
                    json={
                        "batch_id": "label-claim-v1",
                        "grader": "Fable Helper",
                        "position": real_item["position"],
                        "item_key": real_item["item_key"],
                        "answer": "keep",
                    },
                )
            ).status_code == 422
            assert (
                await client.post(
                    "/api/admin/ranking/label/answers",
                    headers=headers,
                    json={
                        "batch_id": "label-claim-v1",
                        "grader": "Fable Helper",
                        "position": 99,
                        "item_key": real_item["item_key"],
                        "answer": "true",
                    },
                )
            ).status_code == 422

            # 4. Posting an answer saves once under its label surface with expert=False unless asked.
            r_save = await client.post(
                "/api/admin/ranking/label/answers",
                headers=headers,
                json={
                    "batch_id": "label-claim-v1",
                    "grader": "Fable Helper",
                    "position": real_item["position"],
                    "item_key": real_item["item_key"],
                    "answer": "true",
                },
            )
            assert r_save.status_code == 200, r_save.text
            saved_body = r_save.json()
            assert saved_body["surface"] == "label_claim"
            assert saved_body["expert"] is False
            stored_claim = sync_session.scalars(
                select(RankingGrade).where(RankingGrade.surface == "label_claim")
            ).all()
            assert len(stored_claim) == 1
            assert stored_claim[0].expert is False
            assert stored_claim[0].grade == "shareable"

            # Save one planted + one known-clean check as Fable Helper.
            for chk in (planted_item, clean_item):
                r_chk = await client.post(
                    "/api/admin/ranking/label/answers",
                    headers=headers,
                    json={
                        "batch_id": "label-claim-v1",
                        "grader": "Fable Helper",
                        "position": chk["position"],
                        "item_key": chk["item_key"],
                        "answer": chk["expected_answer"],
                    },
                )
                assert r_chk.status_code == 200, r_chk.text

            # Batch list and detail now reflect 3 done and skip them for Fable Helper.
            r_list_done = await client.get(
                "/api/admin/ranking/label/batches",
                headers={**headers, "X-Grader-Name": "Fable%20Helper"},
            )
            assert r_list_done.status_code == 200
            done_by_id = {b["batch_id"]: b["completed_count"] for b in r_list_done.json()["batches"]}
            assert done_by_id == {
                "label-claim-v1": 3,
                "label-compare-v1": 0,
                "label-triage-v1": 0,
                "label-outside-test-100-v1": 0,
                "label-rodeo-pair-v1": 0,
                "label-rodeo-pair-v2": 0,
            }

            r_rem = await client.get(
                "/api/admin/ranking/label/batch/label-claim-v1",
                headers={**headers, "X-Grader-Name": "Fable Helper"},
            )
            assert r_rem.status_code == 200
            assert r_rem.json()["already_completed"] == 3
            assert len(r_rem.json()["items"]) == 9

            # 5. Summary peer_agreement_rate is None (empty, not 0) before anyone else answers.
            r_solo = await client.get(
                "/api/admin/ranking/label/summary",
                params={"batch_id": "label-claim-v1"},
                headers={**headers, "X-Grader-Name": "Fable Helper"},
            )
            assert r_solo.status_code == 200, r_solo.text
            solo = r_solo.json()
            assert solo["done_count"] == 3
            assert solo["peer_overlap_items"] == 0
            assert solo["peer_matched_items"] == 0
            assert solo["peer_agreement_rate"] is None
            assert solo["check_performance"]["planted_caught"] == 1
            assert solo["check_performance"]["false_alarms"] == 0

            # 6. Call 120: legacy typed-name rows stay saved without computing peer agreement;
            # signed-in peers (user:<id>) compute peer agreement strictly among signed-in peers.
            assert (
                await client.post(
                    "/api/admin/ranking/label/answers",
                    headers=headers,
                    json={
                        "batch_id": "label-claim-v1",
                        "grader": "Alex",
                        "expert": True,
                        "position": real_item["position"],
                        "item_key": real_item["item_key"],
                        "answer": "true",
                    },
                )
            ).status_code == 200
            r_legacy_pair = await client.get(
                "/api/admin/ranking/label/summary",
                params={"batch_id": "label-claim-v1"},
                headers={**headers, "X-Grader-Name": "Fable Helper"},
            )
            assert r_legacy_pair.status_code == 200, r_legacy_pair.text
            legacy_pair = r_legacy_pair.json()
            assert legacy_pair["peer_overlap_items"] == 0
            assert legacy_pair["peer_matched_items"] == 0
            assert legacy_pair["peer_agreement_rate"] is None
            assert legacy_pair["helper_rows_kept_apart"] is True
            assert legacy_pair["expert_labeler_count"] == 1
            assert legacy_pair["helper_labeler_count"] == 1

            # Signed-in peers user:202 and user:101 agree without counting legacy rows.
            for g_key, is_exp in (("user:202", False), ("user:101", True)):
                assert (
                    await client.post(
                        "/api/admin/ranking/label/answers",
                        headers=headers,
                        json={
                            "batch_id": "label-claim-v1",
                            "grader": g_key,
                            "expert": is_exp,
                            "position": real_item["position"],
                            "item_key": real_item["item_key"],
                            "answer": "true",
                        },
                    )
                ).status_code == 200
            r_paired = await client.get(
                "/api/admin/ranking/label/summary",
                params={"batch_id": "label-claim-v1"},
                headers={**headers, "X-Grader-Name": "user:202"},
            )
            assert r_paired.status_code == 200, r_paired.text
            paired = r_paired.json()
            assert paired["peer_overlap_items"] == 1
            assert paired["peer_matched_items"] == 1
            assert paired["peer_agreement_rate"] == 1.0
            assert paired["other_labeler_count"] == 1

            # Save once on compare + triage too and verify /grades excludes all label surfaces.
            cmp_item = get_mixed_batch_items("label-compare-v1")[0]
            tri_item = get_mixed_batch_items("label-triage-v1")[0]
            assert (
                await client.post(
                    "/api/admin/ranking/label/answers",
                    headers=headers,
                    json={
                        "batch_id": "label-compare-v1",
                        "grader": "Fable Helper",
                        "position": cmp_item["position"],
                        "item_key": cmp_item["item_key"],
                        "answer": "a",
                    },
                )
            ).json()["surface"] == "label_compare"
            assert (
                await client.post(
                    "/api/admin/ranking/label/answers",
                    headers=headers,
                    json={
                        "batch_id": "label-triage-v1",
                        "grader": "Fable Helper",
                        "position": tri_item["position"],
                        "item_key": tri_item["item_key"],
                        "answer": "fix",
                    },
                )
            ).json()["surface"] == "label_triage"

            stored_cmp = sync_session.scalars(
                select(RankingGrade).where(RankingGrade.surface == "label_compare")
            ).all()
            stored_tri = sync_session.scalars(
                select(RankingGrade).where(RankingGrade.surface == "label_triage")
            ).all()
            assert len(stored_cmp) == 1 and stored_cmp[0].expert is False
            assert len(stored_tri) == 1 and stored_tri[0].expert is False
            alex_rows = sync_session.scalars(
                select(RankingGrade).where(
                    RankingGrade.grader == "Alex",
                    RankingGrade.surface == "label_claim",
                )
            ).all()
            assert len(alex_rows) == 1 and alex_rows[0].expert is True

            all_rows = sync_session.scalars(select(RankingGrade)).all()
            assert len(all_rows) == 9
            assert all(r.grade in ("shareable", "interesting", "neither") for r in all_rows)

            r_grades = await client.get("/api/admin/ranking/grades", headers=headers)
            assert r_grades.status_code == 200, r_grades.text
            grades = r_grades.json()["grades"]
            assert len(grades) == 1
            assert grades[0]["surface"] == "discover"
            assert all(g["surface"] not in LABEL_SURFACES for g in grades)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)
        event.remove(RankingGrade, "refresh", _restore_utc)
        event.remove(RankingGrade, "load", _restore_utc)
        sync_session.close()
        engine.dispose()


def test_call372_all_batches_never_emit_empty_or_placeholder_cards() -> None:
    """Call 372 class guard: fixed and live labeling batches contain no item lacking words."""
    from app.utils.daily_label_set import build_daily_triage_spec
    from app.utils.unified_labeling import is_placeholder_card_text, item_lacks_card_words

    def _assert_item_has_words(batch_name: str, item: dict) -> None:
        card = item.get("card") or {}
        if "card_a" in card or "card_b" in card:
            for side_key in ("card_a", "card_b"):
                side = card[side_key]
                assert not (
                    is_placeholder_card_text(side.get("title"))
                    and is_placeholder_card_text(side.get("headline"))
                ), f"{batch_name} {item.get('item_key')} {side_key} lacks words"
        else:
            assert not item_lacks_card_words(item), (
                f"{batch_name} {item.get('item_key')} has empty/placeholder title and headline"
            )

    for batch_id in UNIFIED_LABEL_BATCHES:
        for item in get_mixed_batch_items(batch_id):
            _assert_item_has_words(batch_id, item)

    # Synthetic live Daily slate mixing real card and placeholder-only card drops the placeholder.
    slate = {
        "candidates": [
            {
                "item_key": "discover:real-1",
                "category": "Sports",
                "card": {
                    "type": "futures",
                    "headline": "Harbor Falcons reach playoffs",
                    "data": {"id": 1, "name": "Harbor Falcons playoffs", "top_outcomes": [{"name": "Yes", "rendered_percent": 61}]},
                },
            },
            {
                "item_key": "discover:placeholder-2",
                "category": "Sports",
                "card": {
                    "type": "futures",
                    "headline": "<empty>",
                    "data": {"id": 2, "name": "", "top_outcomes": [{"name": "Yes", "rendered_percent": 50}]},
                },
            },
        ],
        "served_order": ["discover:placeholder-2", "discover:real-1"],
    }
    daily_spec = build_daily_triage_spec(slate, day_str="2025-02-01", today_str="2025-02-01")
    daily_items = get_mixed_batch_items(daily_spec["batch_id"], spec_override=daily_spec)
    assert "discover:placeholder-2" not in {it["item_key"] for it in daily_items}
    assert "discover:real-1" in {it["item_key"] for it in daily_items}
    for item in daily_items:
        _assert_item_has_words(daily_spec["batch_id"], item)


def test_call371_every_batch_declares_used_for_and_has_no_market_repeats_within_12_cards() -> None:
    """Call 371 item 5: walk every set in UNIFIED_LABEL_BATCHES for `used_for` and 12-card market spacing."""
    from app.utils.label_batch_mixing import (
        find_market_repeat_conflicts,
    )
    from app.utils.unified_labeling import build_batch_payload, list_batches_payload

    picker = {b["batch_id"]: b for b in list_batches_payload()}
    assert set(picker) == set(UNIFIED_LABEL_BATCHES)

    for batch_id, spec in UNIFIED_LABEL_BATCHES.items():
        used_for = str(spec.get("used_for") or "").strip()
        assert used_for, f"{batch_id} must define non-empty `used_for`"
        assert used_for[0].isupper() and used_for.endswith("."), (
            f"{batch_id} `used_for` should be one plain sentence: {used_for!r}"
        )
        assert picker[batch_id]["used_for"] == used_for

        payload = build_batch_payload(batch_id)
        assert payload["used_for"] == used_for
        assert used_for.startswith("Your "), f"{batch_id} `used_for` should use second person: {used_for!r}"
        low_used = used_for.lower()
        for jargon in ("benchmarks", "captured feeds", "card ranker", "sharpens", "teaches", "trains", "automated"):
            assert jargon not in low_used, f"{batch_id} `used_for` has jargon {jargon!r}: {used_for!r}"
        if batch_id == "label-rodeo-pair-v1":
            assert "—" not in str(payload.get("intro") or "")

        conflicts = find_market_repeat_conflicts(payload["items"])
        if spec.get("allow_market_repeats"):
            intro_low = str(payload.get("intro") or "").lower()
            assert "twice" in intro_low or "same market" in intro_low or "repeat" in intro_low, (
                f"{batch_id} repeats markets within 12 cards without disclosing it in `intro`"
            )
        else:
            assert conflicts == [], (
                f"{batch_id} shows the same market twice within 12 cards: {conflicts}"
            )


def test_call372_drops_zero_width_punctuation_multi_token_and_empty_examples() -> None:
    """Checker walk follow-up: U+200B, punctuation-only, stacked tokens, and empty examples drop."""
    from app.utils.unified_labeling import build_batch_payload, is_placeholder_card_text

    for bad in ("\u200b", "\u200b \u200c\ufeff", "...", "— ?!", "<empty> <skipped>", "<tbd> / <na>"):
        assert is_placeholder_card_text(bad), f"expected placeholder refusal for {bad!r}"
    for good in ("Harbor Falcons win 2026 Cup", "Will <team> reach the finals?", "Game 7", "Élan"):
        assert not is_placeholder_card_text(good), f"expected real card kept for {good!r}"

    base_spec = dict(UNIFIED_LABEL_BATCHES["label-triage-v1"])
    base_spec["planted_items"] = []
    base_spec["known_clean_items"] = []
    base_spec["real_items"] = [
        {"item_key": "zwsp", "card": {"title": "\u200b", "headline": "", "category": "Sports"}},
        {"item_key": "punct", "card": {"title": "...", "headline": "?!", "category": "Sports"}},
        {"item_key": "stacked", "card": {"title": "<empty> <skipped>", "headline": None, "category": "Sports"}},
        {"item_key": "real", "card": {"title": "Metro FC makes the playoff", "headline": None, "category": "Sports"}},
    ]
    base_spec["examples"] = [
        {"item_key": "ex-bad", "card": {"title": "\u200b", "headline": "...", "category": "Sports"}},
        {"item_key": "ex-good", "card": {"title": "Northside transit opens on time", "headline": None, "category": "Politics"}},
    ]
    payload = build_batch_payload("label-triage-v1", spec_override=base_spec)
    assert [it["item_key"] for it in payload["items"]] == ["real"]
    assert [ex["item_key"] for ex in payload["examples"]] == ["ex-good"]


def test_call377_item5_rejects_placeholder_words_and_unicode_fillers_across_23_cases() -> None:
    """Call 377 item 5: 13 blank/placeholder subjects rejected, 10 real subjects kept."""
    from app.utils.unified_labeling import build_batch_payload, is_placeholder_card_text

    blank_or_placeholder = (
        "",
        "   \t\n ",
        "<empty>",
        "<tbd> <na>",
        "\u200b\u200c\ufeff",
        "\u115f\u1160\u3164\uffa0",
        "... — ?!",
        "TBD",
        "  tba! ",
        "(N/A)",
        "None",
        "Lorem ipsum",
        "<draft> untitled.",
    )
    real_subjects = (
        "TBD vs Riverton",
        "None of the above teams",
        "Untitled Harbor Cup",
        "서울 마라톤 우승",
        "7",
        "Game 7",
        "Harbor Falcons win 2026 Cup",
        "Will <team> reach the finals?",
        "Élan",
        "Northside transit opens on time",
    )
    assert len(blank_or_placeholder) == 13
    assert len(real_subjects) == 10

    for text in blank_or_placeholder:
        assert is_placeholder_card_text(text), f"expected blank/placeholder refusal for {text!r}"
    for text in real_subjects:
        assert not is_placeholder_card_text(text), f"expected real subject kept for {text!r}"

    base_spec = dict(UNIFIED_LABEL_BATCHES["label-triage-v1"])
    base_spec["planted_items"] = []
    base_spec["known_clean_items"] = []
    base_spec["real_items"] = [
        {"item_key": "bad-tbd", "card": {"title": "TBD", "headline": None, "category": "Sports"}},
        {"item_key": "bad-filler", "card": {"title": "\u3164", "headline": "\u115f", "category": "Sports"}},
        {"item_key": "good-tbd-vs", "card": {"title": "TBD vs Riverton", "headline": None, "category": "Sports"}},
        {"item_key": "good-korean", "card": {"title": "서울 마라톤 우승", "headline": None, "category": "Sports"}},
    ]
    payload = build_batch_payload("label-triage-v1", spec_override=base_spec)
    assert [it["item_key"] for it in payload["items"]] == ["good-tbd-vs", "good-korean"]


def test_call371_thin_pool_drops_unspaceable_repeats_and_spaces_sequential_sets() -> None:
    """Call 371 item 5 review: un-spaceable thin-pool repeats drop; sequential sets enforce spacing."""
    from app.utils.label_batch_mixing import (
        find_market_repeat_conflicts,
        separate_market_repeats,
    )
    from app.utils.unified_labeling import build_batch_payload, list_batches_payload

    # 1. Two-card same-market pool drops the later repeat.
    two = [
        {"item_key": "futures:880001:a", "card": {"title": "Northside rail first", "market_id": 880001}},
        {"item_key": "futures:880001:b", "card": {"title": "Northside rail second", "market_id": 880001}},
    ]
    spaced_two = separate_market_repeats(two, keep_first_fixed=False)
    assert [it["item_key"] for it in spaced_two] == ["futures:880001:a"]
    assert find_market_repeat_conflicts(spaced_two) == []

    # 2. Thin pool: 8 cards across 4 markets cannot sit 12 apart; the 4 repeats drop.
    thin_eight = [
        {
            "item_key": f"m:{m_idx}:{slot}",
            "card": {"title": f"Fictional cup outcome {m_idx} variant {slot}"},
            "_market_keys": [f"mid:{890000 + m_idx}"],
        }
        for slot in (1, 2)
        for m_idx in range(4)
    ]
    spaced_thin = separate_market_repeats(thin_eight, keep_first_fixed=False)
    assert len(spaced_thin) == 4
    assert find_market_repeat_conflicts(spaced_thin) == []

    # 3. Sequential custom batch enforces spacing in build_batch_payload and strips _market_keys.
    seq_spec = {
        "batch_id": "label-seq-test-v1",
        "surface": "label_triage",
        "question_kind": "keep_fix_drop",
        "title": "Sequential check",
        "short_label": "Sequential",
        "used_for": "Your answers check card spacing.",
        "intro": "Pick keep, fix, or drop.",
        "instructions": ["Pick one."],
        "choices": [{"value": "keep", "label": "Keep", "hint": "Good"}],
        "custom_mixer": "sequential",
        "skip_category_filter": True,
        "real_items": thin_eight,
        "planted_items": [],
        "known_clean_items": [],
    }
    payload = build_batch_payload("label-seq-test-v1", spec_override=seq_spec)
    assert len(payload["items"]) == 4
    assert payload["total_items"] == 4
    assert all("_market_keys" not in it for it in payload["items"])
    assert find_market_repeat_conflicts(payload["items"]) == []

    picker_row = list_batches_payload(extra_specs=[seq_spec])[0]
    assert picker_row["total_items"] == 4
    assert picker_row["used_for"] == "Your answers check card spacing."


def test_call379_item1_matches_all_53_shared_cases() -> None:
    """Call 379 + Checker 63/65/66/69: server rule matches all 53 shared cases and keeps numeric thresholds."""
    import json
    from pathlib import Path

    from app.utils.daily_label_set import is_placeholder_card_text

    cases_path = (
        Path(__file__).resolve().parents[2]
        / "shared"
        / "text"
        / "no_words_cases_call379.json"
    )
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    assert len(cases) == 53
    for row in cases:
        got = is_placeholder_card_text(row["subject"])
        assert got is row["no_words"], (
            f"Call 379 case mismatch for {row['subject']!r}: expected {row['no_words']}, got {got}"
        )

    for extra_bad in ("<<title>>", "＜headline＞", "&lt;empty&gt;", "TBD/N/A"):
        assert is_placeholder_card_text(extra_bad), f"expected refusal for {extra_bad!r}"
    for numeric_keep in ("<2.5 goals", "&lt;3.5 goals", "<3.5>", "7/10", "50/50", "O/U 45.5"):
        assert not is_placeholder_card_text(numeric_keep), f"expected threshold kept for {numeric_keep!r}"


def test_distinct_markets_sharing_footer_title_or_key_digits_are_never_dropped() -> None:
    """Fable/Checker (#14562): generic footers or 5-digit runs in unrelated keys never collide."""
    from app.utils.label_batch_mixing import extract_item_market_keys, separate_market_repeats

    two_distinct = [
        {
            "item_key": "batch12345:slotA",
            "card": {
                "title": "Fictional Cup Matchup",
                "footer_note": "Standard official league settlement rules.",
                "market_id": 71001,
            },
        },
        {
            "item_key": "group12345:slotB",
            "card": {
                "title": "Fictional Cup Matchup",
                "footer_note": "Standard official league settlement rules.",
                "market_id": 71002,
            },
        },
    ]
    assert extract_item_market_keys(two_distinct[0]) == {"mid:71001"}
    assert extract_item_market_keys(two_distinct[1]) == {"mid:71002"}
    assert len(separate_market_repeats(two_distinct, keep_first_fixed=False)) == 2

    # Even without explicit market_id, unrelated 5-digit key numbers and shared footers stay distinct.
    no_mid_two = [
        {
            "item_key": "group-54321-alpha",
            "card": {
                "title": "Harbor Falcons regular season wins",
                "footer_note": "Official league rules.",
            },
        },
        {
            "item_key": "other-54321-beta",
            "card": {
                "title": "Metro Owls regular season wins",
                "footer_note": "Official league rules.",
            },
        },
    ]
    assert extract_item_market_keys(no_mid_two[0]) != extract_item_market_keys(no_mid_two[1])
    assert len(separate_market_repeats(no_mid_two, keep_first_fixed=False)) == 2

    # Structured market keys without embedded card.market_id still link the same market.
    same_structured = [
        {"item_key": "futures:880001:v1", "card": {"title": "Northside rail first wording"}},
        {"item_key": "futures:880001:v2", "card": {"title": "Northside rail alternate wording"}},
    ]
    assert extract_item_market_keys(same_structured[0]) == {"mid:880001"}
    assert extract_item_market_keys(same_structured[1]) == {"mid:880001"}
    assert len(separate_market_repeats(same_structured, keep_first_fixed=False)) == 1


def test_resume_re_spaces_visible_cards_while_preserving_original_positions() -> None:
    """Fable 11:32 AM item 2 (#14562): answering middle cards must not collapse 2 and 15 together."""
    from app.utils.label_batch_mixing import find_market_repeat_conflicts
    from app.utils.unified_labeling import build_batch_payload, get_mixed_batch_items

    # Slots 1: Market 9001; slots 2 and 15: two wordings of Market 9002; slots 3..14 & 16..27: distinct.
    raw_items = [
        {"item_key": "futures:9001:only", "card": {"title": "Northside rail opener", "market_id": 9001}},
        {"item_key": "futures:9002:first", "card": {"title": "Harbor Cup phrasing A", "market_id": 9002}},
    ]
    for idx in range(3, 15):
        mid = 9100 + idx
        raw_items.append({"item_key": f"futures:{mid}:x", "card": {"title": f"Distinct club {idx}", "market_id": mid}})
    raw_items.append({"item_key": "futures:9002:second", "card": {"title": "Harbor Cup phrasing B", "market_id": 9002}})
    for idx in range(16, 28):
        mid = 9200 + idx
        raw_items.append({"item_key": f"futures:{mid}:x", "card": {"title": f"Distinct club {idx}", "market_id": mid}})

    seq_spec = {
        "batch_id": "label-resume-spacing-test-v1",
        "surface": "label_triage",
        "question_kind": "keep_fix_drop",
        "title": "Resume spacing check",
        "short_label": "Resume check",
        "used_for": "Your answers check resume card spacing.",
        "intro": "Judge each card.",
        "instructions": ["Pick one."],
        "choices": [{"value": "keep", "label": "Keep", "hint": "Good"}],
        "custom_mixer": "sequential",
        "skip_category_filter": True,
        "real_items": raw_items,
        "planted_items": [],
        "known_clean_items": [],
    }
    full_mixed = get_mixed_batch_items("label-resume-spacing-test-v1", spec_override=seq_spec)
    pos_by_key = {it["item_key"]: it["position"] for it in full_mixed}
    assert pos_by_key["futures:9002:first"] == 2
    assert pos_by_key["futures:9002:second"] == 15

    # Answering the 12 intervening items (3..14) would snap 2 and 15 to visible slots 2 and 3 without resume spacing.
    done_keys = {f"futures:{9100 + idx}:x" for idx in range(3, 15)}
    resumed = build_batch_payload(
        "label-resume-spacing-test-v1",
        completed_keys=done_keys,
        include_completed=False,
        spec_override=seq_spec,
    )
    resumed_items = resumed["items"]
    assert find_market_repeat_conflicts(resumed_items) == []
    vis_pos = [
        idx for idx, it in enumerate(resumed_items) if it["item_key"].startswith("futures:9002:")
    ]
    assert len(vis_pos) == 2
    assert abs(vis_pos[1] - vis_pos[0]) >= 12
    # Canonical positions from full_mixed are preserved so POST /label/answers validates cleanly.
    for it in resumed_items:
        assert it["position"] == pos_by_key[it["item_key"]]


def test_compare_slug_explicit_market_keys_and_event_key_isolation() -> None:
    """Fable #15882 follow-up: compare:<slug>_<id> carry mid:<id>; event:<id> uses own event key kind."""
    from app.utils.label_batch_mixing import extract_item_market_keys, separate_market_repeats
    from app.utils.unified_labeling import get_mixed_batch_items

    compare_items = {it["item_key"]: it for it in get_mixed_batch_items("label-compare-v1")}
    assert extract_item_market_keys(compare_items["compare:voice_season_30_70160372"]) == {"mid:70160372"}
    assert extract_item_market_keys(compare_items["compare:china_philippines_57017758"]) == {"mid:57017758"}
    assert extract_item_market_keys(compare_items["compare:spx_close_114285"]) == {"mid:114285"}

    ev_card_1 = {"item_key": "event:15345865", "card": {"title": "Metro FC at Harbor United"}}
    ev_card_2 = {"item_key": "outside:event:15345865", "card": {"title": "Metro FC at Harbor United (alt)"}}
    mkt_same_num = {"item_key": "claim:15345865", "card": {"title": "Unrelated futures contract"}}
    assert extract_item_market_keys(ev_card_1) == {"event:15345865"}
    assert extract_item_market_keys(ev_card_2) == {"event:15345865"}
    assert extract_item_market_keys(mkt_same_num) == {"mid:15345865"}
    assert len(separate_market_repeats([ev_card_1, mkt_same_num], keep_first_fixed=False)) == 2
    assert len(separate_market_repeats([ev_card_1, ev_card_2], keep_first_fixed=False)) == 1


def test_short_resume_eligible_count_and_reopen_consistency() -> None:
    """Checker 4:06 PM (#14562): remaining count, finish, and reopen use one eligible list."""
    from app.utils.label_batch_mixing import find_market_repeat_conflicts, separate_market_repeats
    from app.utils.unified_labeling import (
        build_batch_payload,
        get_mixed_batch_items,
        list_batches_payload,
    )

    # 20-card batch: slot 2 and slot 15 share market 9002; remaining 18 cards have distinct markets.
    raw_items = [
        {"item_key": "futures:9001:only", "card": {"title": "Northside rail opener", "market_id": 9001}},
        {"item_key": "futures:9002:first", "card": {"title": "Harbor Cup phrasing A", "market_id": 9002}},
    ]
    for idx in range(3, 15):
        mid = 9100 + idx
        raw_items.append({"item_key": f"futures:{mid}:x", "card": {"title": f"Distinct club {idx}", "market_id": mid}})
    raw_items.append({"item_key": "futures:9002:second", "card": {"title": "Harbor Cup phrasing B", "market_id": 9002}})
    for idx in range(16, 21):
        mid = 9200 + idx
        raw_items.append({"item_key": f"futures:{mid}:x", "card": {"title": f"Distinct club {idx}", "market_id": mid}})

    seq_spec = {
        "batch_id": "label-short-resume-consistency-test-v1",
        "surface": "label_triage",
        "question_kind": "keep_fix_drop",
        "title": "Short resume check",
        "short_label": "Short resume",
        "used_for": "Your answers check short resume counts.",
        "intro": "Judge each card.",
        "instructions": ["Pick one."],
        "choices": [{"value": "keep", "label": "Keep", "hint": "Good"}],
        "custom_mixer": "sequential",
        "skip_category_filter": True,
        "real_items": raw_items,
        "planted_items": [],
        "known_clean_items": [],
    }
    full_mixed = get_mixed_batch_items(seq_spec["batch_id"], spec_override=seq_spec)
    assert len(full_mixed) == 20

    # 1. Start with all 18 distinct cards answered, leaving only the two versions of market 9002.
    distinct_order = [it["item_key"] for it in full_mixed if not it["item_key"].startswith("futures:9002:")]
    done_18 = set(distinct_order)
    p1 = build_batch_payload(
        seq_spec["batch_id"],
        completed_keys=done_18,
        spec_override=seq_spec,
        completed_order=distinct_order,
    )
    assert len(p1["items"]) == 1
    assert p1["already_completed"] == 18
    assert p1["total_items"] == 19  # 18 done + 1 eligible remaining, not 20

    opts1 = list_batches_payload(
        {("label_triage", seq_spec["batch_id"]): done_18},
        extra_specs=[seq_spec],
        completed_order_by_surface_slate={("label_triage", seq_spec["batch_id"]): distinct_order},
    )
    opt1 = next(o for o in opts1 if o["batch_id"] == seq_spec["batch_id"])
    assert opt1["completed_count"] == 18
    assert opt1["total_items"] == 19

    # 2. Answering that 1 offered card finishes the set at 19/19; reopening offers 0 cards (no repeat).
    answered_key = p1["items"][0]["item_key"]
    done_19 = done_18 | {answered_key}
    order_19 = [*distinct_order, answered_key]
    p2 = build_batch_payload(
        seq_spec["batch_id"],
        completed_keys=done_19,
        spec_override=seq_spec,
        completed_order=order_19,
    )
    assert p2["items"] == []
    assert p2["already_completed"] == 19
    assert p2["total_items"] == 19

    opts2 = list_batches_payload(
        {("label_triage", seq_spec["batch_id"]): done_19},
        extra_specs=[seq_spec],
        completed_order_by_surface_slate={("label_triage", seq_spec["batch_id"]): order_19},
    )
    opt2 = next(o for o in opts2 if o["batch_id"] == seq_spec["batch_id"])
    assert opt2["completed_count"] == 19
    assert opt2["total_items"] == 19

    # 3. Also test keep_first_fixed=True when prefix_items conflicts with slot 0 of the resume slice.
    conflict_prefix = [{"item_key": "futures:9002:first", "card": {"market_id": 9002}}]
    too_short_tail = [
        {"item_key": "futures:9002:second", "card": {"market_id": 9002}},
        *[{"item_key": f"futures:{9500 + k}", "card": {"market_id": 9500 + k}} for k in range(5)],
    ]
    spaced_short = separate_market_repeats(too_short_tail, keep_first_fixed=True, prefix_items=conflict_prefix)
    assert all(it["item_key"] != "futures:9002:second" for it in spaced_short)
    assert len(spaced_short) == 5

    # When >= 12 other items are left, slot 0 conflicting with prefix moves past the repeat window.
    long_tail = [
        {"item_key": "futures:9002:second", "card": {"market_id": 9002}},
        *[{"item_key": f"futures:{9600 + k}", "card": {"market_id": 9600 + k}} for k in range(13)],
    ]
    spaced_long = separate_market_repeats(long_tail, keep_first_fixed=True, prefix_items=conflict_prefix)
    assert len(spaced_long) == 14
    assert spaced_long[0]["item_key"] != "futures:9002:second"
    idx_second = next(idx for idx, it in enumerate(spaced_long) if it["item_key"] == "futures:9002:second")
    assert idx_second >= 12
    assert find_market_repeat_conflicts([*conflict_prefix, *spaced_long]) == []


def test_roundup_merges_key_ids_when_one_member_id_is_missing_or_bad() -> None:
    """Checker 3:01 PM (#14562): finding one member id must not skip ids in the roundup key."""
    from app.utils.label_batch_mixing import (
        extract_item_market_keys,
        find_market_repeat_conflicts,
        separate_market_repeats,
    )

    partial_roundup = {
        "item_key": "bundle:theme:sports:61001-61002",
        "card": {
            "title": "Fictional Cup Roundup",
            "data": {
                "items": [
                    {"type": "futures", "data": {"id": 61001, "name": "Owls win East"}},
                    {"type": "futures", "data": {"id": "", "name": "Falcons win West"}},
                ]
            },
        },
    }
    standalone_second = {
        "item_key": "futures:61002",
        "card": {"title": "Falcons win West", "market_id": 61002},
    }
    healthy_third = {
        "item_key": "futures:61003",
        "card": {"title": "Otters win South", "market_id": 61003},
    }
    assert extract_item_market_keys(partial_roundup) == {"mid:61001", "mid:61002"}
    kept = separate_market_repeats([partial_roundup, standalone_second, healthy_third], keep_first_fixed=False)
    assert [it["item_key"] for it in kept] == ["bundle:theme:sports:61001-61002", "futures:61003"]
    assert find_market_repeat_conflicts(kept) == []
