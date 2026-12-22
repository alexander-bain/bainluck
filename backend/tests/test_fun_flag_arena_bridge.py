"""Unit tests for Bridge 1: taste_arena_duel signals in fun_flag.py and fun_pairs.py."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.models.models import Base, FuturesMarket, RankingGrade
from app.utils import fun_flag, fun_pairs


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(element, compiler, **kw):
    return "JSON"


class _SyncAsAsyncSession:
    def __init__(self, sync_session):
        self._s = sync_session

    async def execute(self, stmt, *args, **kwargs):
        return self._s.execute(stmt, *args, **kwargs)

    async def scalars(self, stmt, *args, **kwargs):
        return self._s.scalars(stmt, *args, **kwargs)


def _make_session():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(
        engine,
        tables=[FuturesMarket.__table__, RankingGrade.__table__],
    )
    return sessionmaker(bind=engine, future=True)


def _arena_row(
    row_id: int,
    duel_id: str,
    card_a_id: int,
    card_b_id: int,
    verdict: str | None,
    *,
    grade: str,
    graded_at: datetime,
    expert: bool = True,
    issue_tags: list[str] | None = None,
) -> RankingGrade:
    served: dict = {
        "duel_id": duel_id,
        "card_a_id": card_a_id,
        "card_b_id": card_b_id,
    }
    if verdict is not None:
        served["verdict"] = verdict
    if issue_tags is not None:
        served["issue_tags"] = issue_tags
    return RankingGrade(
        id=row_id,
        slate_id=duel_id,
        surface="taste_arena_duel",
        grader="owner:alex" if expert else "helper:test",
        expert=expert,
        position=1,
        item_key=f"{card_a_id}:{card_b_id}",
        grade=grade,
        served_card_json=served,
        graded_at=graded_at,
    )


@pytest.mark.asyncio
async def test_fun_flag_arena_verdicts_revocation_tags_and_exclusions() -> None:
    Session = _make_session()
    t0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)

    with Session() as s:
        s.add(
            FuturesMarket(
                id=10,
                source="kalshi",
                external_id="SYNTH-LBL-REVOKED",
                name="Synthetic Revoked Market",
                status="open",
            )
        )
        s.add(
            FuturesMarket(
                id=11,
                source="kalshi",
                external_id="SYNTH-LBL-KEPT",
                name="Synthetic Kept Market",
                status="open",
            )
        )
        s.add_all(
            [
                # Existing label_triage rows (10 will be revoked by newer arena both_dull; 11 stays)
                RankingGrade(
                    id=1,
                    slate_id="label-fun-or-not-v1",
                    surface="label_triage",
                    grader="owner:alex",
                    expert=True,
                    position=1,
                    item_key="fun:kalshi:SYNTH-LBL-REVOKED",
                    grade="great",
                    graded_at=t0,
                ),
                RankingGrade(
                    id=2,
                    slate_id="label-fun-or-not-v1",
                    surface="label_triage",
                    grader="owner:alex",
                    expert=True,
                    position=2,
                    item_key="fun:kalshi:SYNTH-LBL-KEPT",
                    grade="great",
                    graded_at=t0,
                ),
                # both_great promotes both 101 & 102
                _arena_row(3, "duel-bg", 101, 102, "both_great", grade="great", graded_at=t0 + timedelta(minutes=1)),
                # a_better promotes only 103 (not 104)
                _arena_row(4, "duel-ab", 103, 104, "a_better", grade="interesting", graded_at=t0 + timedelta(minutes=2)),
                # b_better promotes only 106 (not 105)
                _arena_row(5, "duel-bb", 105, 106, "b_better", grade="interesting", graded_at=t0 + timedelta(minutes=3)),
                # both_dull revokes earlier both_great on 102 AND label_triage great on 10
                _arena_row(6, "duel-bd", 102, 10, "both_dull", grade="dull", graded_at=t0 + timedelta(minutes=4)),
                # issue_tags block promotion on 107 & 108 (both_great) and 109 (a_better)
                _arena_row(
                    7, "duel-tag1", 107, 108, "both_great",
                    grade="great", issue_tags=["confusing_wording"], graded_at=t0 + timedelta(minutes=5),
                ),
                _arena_row(
                    8, "duel-tag2", 109, 110, "a_better",
                    grade="interesting", issue_tags=["too_niche"], graded_at=t0 + timedelta(minutes=6),
                ),
                # Synthetic staged IDs >= 800_000_000 and fallback deck 900001..900008 excluded
                _arena_row(
                    9, "duel-syn", 800_000_001, 900005, "both_great",
                    grade="great", graded_at=t0 + timedelta(minutes=7),
                ),
                _arena_row(
                    10, "duel-fb-edge", 900001, 900008, "both_great",
                    grade="great", graded_at=t0 + timedelta(minutes=7),
                ),
                # Non-expert row excluded
                _arena_row(
                    11, "duel-nonexp", 111, 112, "both_great",
                    grade="great", expert=False, graded_at=t0 + timedelta(minutes=8),
                ),
                # Fallback to grade='great' when verdict omitted from served_card_json
                _arena_row(
                    12, "duel-fallback-g", 113, 114, None,
                    grade="great", graded_at=t0 + timedelta(minutes=9),
                ),
                # Fallback to grade='dull' revokes 103
                _arena_row(
                    13, "duel-fallback-d", 103, 115, None,
                    grade="dull", graded_at=t0 + timedelta(minutes=10),
                ),
            ]
        )
        s.commit()

        adb: AsyncSession = _SyncAsAsyncSession(s)  # type: ignore[assignment]
        flagged = await fun_flag.load_fun_flagged_market_ids(adb)
        assert flagged == {11, 101, 106, 113, 114}


@pytest.mark.asyncio
async def test_fun_flag_mock_rows_without_surface_or_served_card() -> None:
    """Backward compatibility: mock DB rows missing surface/served_card_json still work."""
    legacy_rows = [
        SimpleNamespace(item_key="fun:42", grade="great"),
        SimpleNamespace(item_key="fun:43", grade="dull"),
    ]

    class _FakeRes:
        def all(self):
            return legacy_rows

    class _FakeDB:
        async def execute(self, _stmt):
            return _FakeRes()

    assert await fun_flag.load_fun_flagged_market_ids(_FakeDB()) == {42}  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_fun_pairs_arena_approval_revocation_tags_and_exclusions() -> None:
    Session = _make_session()
    t0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)

    with Session() as s:
        s.add_all(
            [
                # Existing label_triage numeric pair
                RankingGrade(
                    id=1,
                    slate_id="label-fun-pairs-v1",
                    surface="label_triage",
                    grader="owner:alex",
                    expert=True,
                    position=1,
                    item_key="fun:77:12",
                    grade="great",
                    graded_at=t0,
                ),
                # Approved arena pair (reversed order canonicalizes to (201, 202))
                _arena_row(2, "duel-p1", 202, 201, "both_great", grade="great", graded_at=t0 + timedelta(minutes=1)),
                # Older both_great superseded by newer both_dull -> NOT approved
                _arena_row(3, "duel-p2-old", 203, 204, "both_great", grade="great", graded_at=t0 + timedelta(minutes=1)),
                _arena_row(4, "duel-p2-new", 204, 203, "both_dull", grade="dull", graded_at=t0 + timedelta(minutes=5)),
                # Tagged both_great -> NOT approved
                _arena_row(
                    5, "duel-p3", 205, 206, "both_great",
                    grade="great", issue_tags=["forced_pairing"], graded_at=t0 + timedelta(minutes=2),
                ),
                # Synthetic & fallback excluded
                _arena_row(6, "duel-p4", 800_000_005, 207, "both_great", grade="great", graded_at=t0 + timedelta(minutes=3)),
                _arena_row(7, "duel-p5", 900003, 208, "both_great", grade="great", graded_at=t0 + timedelta(minutes=3)),
                # Non-expert excluded
                _arena_row(8, "duel-p6", 209, 210, "both_great", grade="great", expert=False, graded_at=t0 + timedelta(minutes=4)),
                # a_better / b_better do NOT approve pair
                _arena_row(9, "duel-p7", 211, 212, "a_better", grade="interesting", graded_at=t0 + timedelta(minutes=4)),
                # Grade fallback approved
                _arena_row(10, "duel-p8", 214, 213, None, grade="great", graded_at=t0 + timedelta(minutes=6)),
            ]
        )
        s.commit()

        adb: AsyncSession = _SyncAsAsyncSession(s)  # type: ignore[assignment]
        approved = await fun_pairs.load_owner_great_pairings(adb)
        assert approved == frozenset({(12, 77), (201, 202), (213, 214)})
