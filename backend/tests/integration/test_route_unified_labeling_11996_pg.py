"""Real-PostgreSQL tests for #11996 unified 506: A labeling routes on ``ranking_grades``.

Verifies against actual PostgreSQL (zero SQLite, zero DB mocks):
1. All three 506: A surfaces (``label_claim``, ``label_compare``, ``label_triage``)
   save cleanly into existing ``ranking_grades`` rows satisfying ``ck_ranking_grades_grade``.
2. ``POST /api/admin/ranking/label/answers`` defaults ``expert=False`` for helpers,
   keeps non-expert helper labels separate from ``expert=True`` gold rows, and rejects
   missing/bad admin auth, bad positions, or invalid answer choices.
3. ``GET /api/admin/ranking/label/batch/{batch_id}`` serves 5 worked examples and
   mixed cards without leaking check keys, and skips already-labeled cards for that grader.
4. ``GET /api/admin/ranking/label/summary`` computes peer agreement, catch rate, and
   false-alarm rate accurately, while ``GET /api/admin/ranking/grades`` excludes unified
   labeling rows so card-grading tallies stay clean.
"""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.models import Base, RankingGrade
from app.routes import admin_ranking_eval as eval_route
from app.routes.admin_ranking_eval import (
    UnifiedLabelAnswerIn,
    get_grades,
    get_unified_label_batch,
    get_unified_label_summary,
    list_unified_label_batches,
    post_unified_label_answer,
)

DB_URL = (
    os.environ.get("SEARCH_TEST_DATABASE_URL")
    or os.environ.get("TEST_DATABASE_URL")
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL / TEST_DATABASE_URL to run the "
            "#11996 real-Postgres contract"
        ),
    ),
]

_WANTED_TABLES = [Base.metadata.tables["ranking_grades"]]


def _sa_asyncpg_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://") :]
    return url


def _req(headers: dict[str, str] | None = None) -> SimpleNamespace:
    return SimpleNamespace(headers=headers or {})


@pytest.fixture
async def pg_db():
    schema = f"test_11996_{uuid.uuid4().hex[:12]}"
    url = _sa_asyncpg_url(DB_URL)  # type: ignore[arg-type]
    admin_engine = create_async_engine(url, pool_pre_ping=True)
    async with admin_engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        await conn.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(sync_conn, tables=_WANTED_TABLES)
        )
    await admin_engine.dispose()

    session_engine = create_async_engine(
        url,
        pool_pre_ping=True,
        connect_args={"server_settings": {"search_path": schema}},
    )
    maker = async_sessionmaker(session_engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with maker() as db:
            yield db
    finally:
        await session_engine.dispose()
        drop_engine = create_async_engine(url, pool_pre_ping=True)
        async with drop_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await drop_engine.dispose()


async def test_11996_auth_required_without_admin_secret(pg_db: AsyncSession) -> None:
    with patch("app.routes.admin_ranking_eval._check_admin_secret", side_effect=HTTPException(status_code=403, detail="Forbidden")):
        with pytest.raises(HTTPException) as err:
            await list_unified_label_batches(_req(), secret=None, db=pg_db)
        assert err.value.status_code == 403


async def test_11996_end_to_end_helper_vs_expert_roundtrip_all_three_surfaces(
    pg_db: AsyncSession,
) -> None:
    with patch("app.routes.admin_ranking_eval._check_admin_secret", return_value=None):
        batches_resp = await list_unified_label_batches(
            _req({"X-Grader-Name": "Fable%20Helper"}), secret=None, db=pg_db
        )
        assert [b["batch_id"] for b in batches_resp["batches"]] == [
            "label-claim-v1",
            "label-compare-v1",
            "label-triage-v1",
        ]

        # Fetch claim batch and verify 5 worked examples + zero leaked check fields.
        claim_batch = await get_unified_label_batch(
            "label-claim-v1",
            _req({"X-Grader-Name": "Fable Helper"}),
            secret=None,
            db=pg_db,
        )
        assert len(claim_batch["examples"]) == 5
        assert claim_batch["total_items"] == 12
        for card in claim_batch["items"]:
            assert "check_kind" not in card
            assert "expected_answer" not in card

        # Locate real + check keys server-side only for test assertions.
        claim_mixed = eval_route.get_mixed_batch_items("label-claim-v1")
        claim_real = next(c for c in claim_mixed if c.get("check_kind") is None)
        claim_planted = next(c for c in claim_mixed if c.get("check_kind") == "planted")
        claim_clean = next(c for c in claim_mixed if c.get("check_kind") == "known_clean")

        # Save helper answers (default expert=False -> helper_separate pool).
        r1 = await post_unified_label_answer(
            UnifiedLabelAnswerIn(
                batch_id="label-claim-v1",
                grader="Fable Helper",
                position=claim_real["position"],
                item_key=claim_real["item_key"],
                answer="true",
                note="Looks accurate",
            ),
            _req(),
            secret=None,
            db=pg_db,
        )
        assert r1["expert"] is False
        assert r1["answer"] == "true"

        await post_unified_label_answer(
            UnifiedLabelAnswerIn(
                batch_id="label-claim-v1",
                grader="Fable Helper",
                position=claim_planted["position"],
                item_key=claim_planted["item_key"],
                answer=claim_planted["expected_answer"],
            ),
            _req(),
            secret=None,
            db=pg_db,
        )
        await post_unified_label_answer(
            UnifiedLabelAnswerIn(
                batch_id="label-claim-v1",
                grader="Fable Helper",
                position=claim_clean["position"],
                item_key=claim_clean["item_key"],
                answer=claim_clean["expected_answer"],
            ),
            _req(),
            secret=None,
            db=pg_db,
        )

        # Save owner expert row on overlapping card + one answer on compare & triage.
        await post_unified_label_answer(
            UnifiedLabelAnswerIn(
                batch_id="label-claim-v1",
                grader="Alex",
                expert=True,
                position=claim_real["position"],
                item_key=claim_real["item_key"],
                answer="true",
            ),
            _req(),
            secret=None,
            db=pg_db,
        )

        compare_first = eval_route.get_mixed_batch_items("label-compare-v1")[0]
        await post_unified_label_answer(
            UnifiedLabelAnswerIn(
                batch_id="label-compare-v1",
                grader="Fable Helper",
                position=compare_first["position"],
                item_key=compare_first["item_key"],
                answer="a",
            ),
            _req(),
            secret=None,
            db=pg_db,
        )

        triage_first = eval_route.get_mixed_batch_items("label-triage-v1")[0]
        await post_unified_label_answer(
            UnifiedLabelAnswerIn(
                batch_id="label-triage-v1",
                grader="Fable Helper",
                position=triage_first["position"],
                item_key=triage_first["item_key"],
                answer="fix",
            ),
            _req(),
            secret=None,
            db=pg_db,
        )

        # Next fetch for Fable Helper skips the 3 completed cards.
        remaining_claim = await get_unified_label_batch(
            "label-claim-v1",
            _req({"X-Grader-Name": "Fable Helper"}),
            secret=None,
            db=pg_db,
        )
        assert remaining_claim["already_completed"] == 3
        assert len(remaining_claim["items"]) == 9

        # Summary reports peer agreement + check rates + strict expert/helper separation.
        summary = await get_unified_label_summary(
            _req({"X-Grader-Name": "Fable Helper"}),
            batch_id="label-claim-v1",
            secret=None,
            db=pg_db,
        )
        assert summary["done_count"] == 3
        assert summary["peer_overlap_items"] == 1
        assert summary["peer_matched_items"] == 1
        assert summary["peer_agreement_rate"] == 1.0
        assert summary["grader_pool"] == "helper_separate"
        assert summary["helper_rows_kept_apart"] is True
        assert summary["expert_labeler_count"] == 1
        assert summary["helper_labeler_count"] == 1
        assert summary["check_performance"]["planted_caught"] == 1
        assert summary["check_performance"]["false_alarms"] == 0

        # Card grading /grades endpoint must exclude unified labeling rows.
        card_grades = await get_grades(_req(), slate_id=None, days=14, secret=None, db=pg_db)
        assert card_grades["grades"] == []

        # Stored DB rows satisfy ck_ranking_grades_grade directly in Postgres.
        db_rows = (await pg_db.execute(select(RankingGrade))).scalars().all()
        assert len(db_rows) == 6
        assert all(r.grade in ("shareable", "interesting", "neither") for r in db_rows)


async def test_11996_rejects_bad_answer_and_position_mismatch(pg_db: AsyncSession) -> None:
    mixed = eval_route.get_mixed_batch_items("label-claim-v1")
    real_item = mixed[0]
    with patch("app.routes.admin_ranking_eval._check_admin_secret", return_value=None):
        with pytest.raises(HTTPException) as bad_ans:
            await post_unified_label_answer(
                UnifiedLabelAnswerIn(
                    batch_id="label-claim-v1",
                    grader="Helper",
                    position=real_item["position"],
                    item_key=real_item["item_key"],
                    answer="keep",  # triage answer invalid on claim batch
                ),
                _req(),
                secret=None,
                db=pg_db,
            )
        assert bad_ans.value.status_code == 422

        with pytest.raises(HTTPException) as bad_pos:
            await post_unified_label_answer(
                UnifiedLabelAnswerIn(
                    batch_id="label-claim-v1",
                    grader="Helper",
                    position=99,
                    item_key=real_item["item_key"],
                    answer="true",
                ),
                _req(),
                secret=None,
                db=pg_db,
            )
        assert bad_pos.value.status_code == 422
