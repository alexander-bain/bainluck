"""Unit tests for Bridge 1: non-practice, owner-isolated, canonically reconciled Arena signals."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.models.models import Base, FuturesMarket, RankingGrade
from app.routes import admin_utils
from app.utils import fun_flag, fun_label_batch, fun_pairs


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(element, compiler, **kw):
    return "JSON"


_DESIGNATED_OWNER_UID = 9001
_SECOND_EXPERT_UID = 9002
_UNSET = object()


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
    user_id: int | None = _DESIGNATED_OWNER_UID,
    grader: str | None = None,
    issue_tags: list[str] | None = None,
    pair_judgment: bool | None = None,
    is_practice: Any = False,
    deck_mode: str | None = "staged_wave",
) -> RankingGrade:
    served: dict = {
        "duel_id": duel_id,
        "card_a_id": card_a_id,
        "card_b_id": card_b_id,
    }
    if is_practice is not _UNSET:
        served["is_practice"] = is_practice
    if deck_mode is not None:
        served["deck_mode"] = deck_mode
    if user_id is not None:
        served["user_id"] = user_id
    if verdict is not None:
        served["verdict"] = verdict
    if issue_tags is not None:
        served["issue_tags"] = issue_tags
    if pair_judgment is not None:
        served["pair_judgment"] = pair_judgment
    grader_val = grader if grader is not None else (
        f"user:{user_id}" if (expert and user_id is not None) else "helper:test"
    )
    return RankingGrade(
        id=row_id,
        slate_id=duel_id,
        surface="taste_arena_duel",
        grader=grader_val,
        expert=expert,
        position=1,
        item_key=f"{card_a_id}:{card_b_id}",
        grade=grade,
        served_card_json=served,
        graded_at=graded_at,
    )


@pytest.mark.asyncio
async def test_fun_flag_arena_owner_isolation_practice_exclusion_and_canonical_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(admin_utils, "DEFAULT_ADMIN_USER_IDS", {_DESIGNATED_OWNER_UID})
    Session = _make_session()
    t0 = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)

    with Session() as s:
        s.add_all(
            [
                FuturesMarket(id=10, source="kalshi", external_id="SYNTH-LBL-REVOKED", name="Synthetic Revoked", status="open"),
                FuturesMarket(id=11, source="kalshi", external_id="SYNTH-LBL-KEPT", name="Synthetic Kept", status="open"),
                FuturesMarket(id=12, source="kalshi", external_id="SYNTH-ARENA-THEN-DULL", name="Synthetic Arena Then Dull", status="open"),
                FuturesMarket(id=13, source="kalshi", external_id="SYNTH-ARENA-THEN-KEEP", name="Synthetic Arena Then Keep", status="open"),
            ]
        )
        s.add_all(
            [
                # Classic positive on 10 (revoked later by Arena both_dull) and 11 (stays)
                RankingGrade(
                    id=1, slate_id="label-fun-or-not-v1", surface="label_triage",
                    grader="owner:test", expert=True, position=1,
                    item_key="fun:kalshi:SYNTH-LBL-REVOKED", grade="great", graded_at=t0,
                ),
                RankingGrade(
                    id=2, slate_id="label-fun-or-not-v1", surface="label_triage",
                    grader="owner:test", expert=True, position=2,
                    item_key="fun:kalshi:SYNTH-LBL-KEPT", grade="great", graded_at=t0,
                ),
                # Explicit non-practice both_great promotes 101 & 102
                _arena_row(3, "duel-bg", 101, 102, "both_great", grade="great", graded_at=t0 + timedelta(minutes=1)),
                # Relative preferences (a_better / b_better) MUST NOT promote
                _arena_row(4, "duel-ab", 103, 104, "a_better", grade="interesting", graded_at=t0 + timedelta(minutes=2)),
                _arena_row(5, "duel-bb", 105, 106, "b_better", grade="interesting", graded_at=t0 + timedelta(minutes=3)),
                # Newer non-practice Arena both_dull revokes earlier 102 AND Classic venue-ext 10
                _arena_row(6, "duel-bd", 102, 10, "both_dull", grade="dull", graded_at=t0 + timedelta(minutes=4)),
                # issue_tags block promotion on 107 & 108
                _arena_row(
                    7, "duel-tag1", 107, 108, "both_great",
                    grade="great", issue_tags=["confusing_wording"], graded_at=t0 + timedelta(minutes=5),
                ),
                # Second expert=True account ignored for promotion & revocation
                _arena_row(
                    8, "duel-other-exp-bg", 109, 110, "both_great",
                    grade="great", user_id=_SECOND_EXPERT_UID, graded_at=t0 + timedelta(minutes=6),
                ),
                _arena_row(
                    9, "duel-other-exp-bd", 101, 11, "both_dull",
                    grade="dull", user_id=_SECOND_EXPERT_UID, graded_at=t0 + timedelta(minutes=6),
                ),
                # Missing user_id ignored
                _arena_row(
                    10, "duel-no-uid", 111, 112, "both_great",
                    grade="great", user_id=None, grader="user:9001", graded_at=t0 + timedelta(minutes=7),
                ),
                # Mismatched user: grader prefix ignored
                _arena_row(
                    11, "duel-bad-grader", 115, 116, "both_great",
                    grade="great", user_id=_DESIGNATED_OWNER_UID, grader=f"user:{_SECOND_EXPERT_UID}",
                    graded_at=t0 + timedelta(minutes=7),
                ),
                # Synthetic staged & fallback deck IDs excluded
                _arena_row(12, "duel-syn", 800_000_001, 900005, "both_great", grade="great", graded_at=t0 + timedelta(minutes=8)),
                _arena_row(13, "duel-fb-edge", 900001, 900008, "both_great", grade="great", graded_at=t0 + timedelta(minutes=8)),
                # Non-expert row excluded
                _arena_row(14, "duel-nonexp", 117, 118, "both_great", grade="great", expert=False, graded_at=t0 + timedelta(minutes=9)),
                # Grade fallback when verdict omitted (non-practice staged_wave)
                _arena_row(15, "duel-fallback-g", 113, 114, None, grade="great", graded_at=t0 + timedelta(minutes=10)),
                # Practice-origin Arena rows MUST be excluded (is_practice=True, live_pool, missing is_practice)
                _arena_row(
                    16, "duel-prac-true", 120, 121, "both_great", grade="great",
                    is_practice=True, deck_mode="staged_wave", graded_at=t0 + timedelta(minutes=11),
                ),
                _arena_row(
                    17, "duel-prac-live", 122, 123, "both_great", grade="great",
                    is_practice=False, deck_mode="live_pool", graded_at=t0 + timedelta(minutes=11),
                ),
                _arena_row(
                    18, "duel-prac-missing", 124, 125, "both_great", grade="great",
                    is_practice=_UNSET, deck_mode=None, graded_at=t0 + timedelta(minutes=11),
                ),
                # Arena non-practice both_great on 12 & 13, THEN newer Classic venue-ext dull/keep -> CLEARED
                _arena_row(
                    19, "duel-arena-then-cls", 12, 13, "both_great", grade="great",
                    graded_at=t0 + timedelta(minutes=12),
                ),
                RankingGrade(
                    id=20, slate_id="label-fun-or-not-v1", surface="label_triage",
                    grader="owner:test", expert=True, position=3,
                    item_key="fun:kalshi:SYNTH-ARENA-THEN-DULL", grade="dull",
                    graded_at=t0 + timedelta(minutes=13),
                ),
                RankingGrade(
                    id=21, slate_id="label-fun-or-not-v1", surface="label_triage",
                    grader="owner:test", expert=True, position=4,
                    item_key="fun:kalshi:SYNTH-ARENA-THEN-KEEP", grade="interesting",
                    graded_at=t0 + timedelta(minutes=14),
                ),
            ]
        )
        s.commit()

        adb: AsyncSession = _SyncAsAsyncSession(s)  # type: ignore[assignment]
        flagged = await fun_flag.load_fun_flagged_market_ids(adb)
        assert flagged == {11, 101, 113, 114}


@pytest.mark.asyncio
async def test_fun_flag_mock_rows_and_ambiguous_owner_fail_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mock rows without surface still work; ambiguous DEFAULT_ADMIN_USER_IDS skips arena rows."""
    legacy_rows = [
        SimpleNamespace(item_key="fun:42", grade="great"),
        SimpleNamespace(item_key="fun:43", grade="dull"),
        SimpleNamespace(
            surface="taste_arena_duel",
            item_key="50:51",
            grade="great",
            grader=f"user:{_DESIGNATED_OWNER_UID}",
            served_card_json={
                "user_id": _DESIGNATED_OWNER_UID,
                "card_a_id": 50,
                "card_b_id": 51,
                "verdict": "both_great",
                "is_practice": False,
                "deck_mode": "staged_wave",
            },
        ),
    ]

    class _FakeRes:
        def all(self):
            return legacy_rows

    class _FakeDB:
        async def execute(self, _stmt):
            return _FakeRes()

    monkeypatch.setattr(admin_utils, "DEFAULT_ADMIN_USER_IDS", {_DESIGNATED_OWNER_UID, _SECOND_EXPERT_UID})
    assert await fun_flag.load_fun_flagged_market_ids(_FakeDB()) == {42}  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_fun_pairs_practice_exclusion_explicit_pair_and_canonical_reconciliation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(admin_utils, "DEFAULT_ADMIN_USER_IDS", {_DESIGNATED_OWNER_UID})
    manifest_pairs = {
        (("kalshi", "KX-P1"), ("kalshi", "KX-P2")): "rivals",
        (("kalshi", "KX-P3"), ("kalshi", "KX-P4")): "rivals",
    }
    monkeypatch.setattr(fun_label_batch, "fun_manifest", lambda: ({}, manifest_pairs))
    monkeypatch.setattr(fun_pairs, "fun_manifest", lambda: ({}, manifest_pairs))
    k_p1p2 = fun_label_batch.fun_item_key(("kalshi", "KX-P1"), ("kalshi", "KX-P2"))
    k_p3p4 = fun_label_batch.fun_item_key(("kalshi", "KX-P3"), ("kalshi", "KX-P4"))

    Session = _make_session()
    t0 = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)

    with Session() as s:
        s.add_all(
            [
                FuturesMarket(id=301, source="kalshi", external_id="KX-P1", name="P1", status="open"),
                FuturesMarket(id=302, source="kalshi", external_id="KX-P2", name="P2", status="open"),
                FuturesMarket(id=303, source="kalshi", external_id="KX-P3", name="P3", status="open"),
                FuturesMarket(id=304, source="kalshi", external_id="KX-P4", name="P4", status="open"),
            ]
        )
        s.add_all(
            [
                # Classic numeric pair
                RankingGrade(
                    id=1, slate_id="label-fun-pairs-v1", surface="label_triage",
                    grader="owner:test", expert=True, position=1,
                    item_key="fun:77:12", grade="great", graded_at=t0,
                ),
                # Explicit non-practice pair control -> ADMITTED
                _arena_row(
                    2, "duel-p1", 202, 201, "both_great",
                    grade="great", pair_judgment=True, graded_at=t0 + timedelta(minutes=1),
                ),
                # Singles without pair_judgment=True -> REJECTED
                _arena_row(
                    3, "duel-p-singles", 221, 222, "both_great",
                    grade="great", graded_at=t0 + timedelta(minutes=1),
                ),
                # Practice-origin pair rows (is_practice=True, live_pool, missing) -> REJECTED
                _arena_row(
                    4, "duel-p-prac-true", 241, 242, "both_great",
                    grade="great", pair_judgment=True, is_practice=True, graded_at=t0 + timedelta(minutes=1),
                ),
                _arena_row(
                    5, "duel-p-prac-live", 243, 244, "both_great",
                    grade="great", pair_judgment=True, is_practice=False, deck_mode="live_pool",
                    graded_at=t0 + timedelta(minutes=1),
                ),
                _arena_row(
                    6, "duel-p-prac-missing", 245, 246, "both_great",
                    grade="great", pair_judgment=True, is_practice=_UNSET, deck_mode=None,
                    graded_at=t0 + timedelta(minutes=1),
                ),
                # Older explicit Arena both_great superseded by newer explicit Arena both_dull -> REVOKED
                _arena_row(
                    7, "duel-p2-old", 203, 204, "both_great",
                    grade="great", pair_judgment=True, graded_at=t0 + timedelta(minutes=1),
                ),
                _arena_row(
                    8, "duel-p2-new", 204, 203, "both_dull",
                    grade="dull", pair_judgment=True, graded_at=t0 + timedelta(minutes=5),
                ),
                # Tagged both_great WITH pair_judgment=True -> NOT approved
                _arena_row(
                    9, "duel-p3", 205, 206, "both_great",
                    grade="great", pair_judgment=True, issue_tags=["forced_pairing"],
                    graded_at=t0 + timedelta(minutes=2),
                ),
                # Second expert=True account ignored for admission & revocation
                _arena_row(
                    10, "duel-p-other-exp", 209, 210, "both_great",
                    grade="great", pair_judgment=True, user_id=_SECOND_EXPERT_UID,
                    graded_at=t0 + timedelta(minutes=4),
                ),
                _arena_row(
                    11, "duel-p-other-revoke", 201, 202, "both_dull",
                    grade="dull", pair_judgment=True, user_id=_SECOND_EXPERT_UID,
                    graded_at=t0 + timedelta(minutes=9),
                ),
                # Synthetic & fallback excluded
                _arena_row(
                    12, "duel-p4", 800_000_005, 207, "both_great",
                    grade="great", pair_judgment=True, graded_at=t0 + timedelta(minutes=3),
                ),
                _arena_row(
                    13, "duel-p5", 900003, 208, "both_great",
                    grade="great", pair_judgment=True, graded_at=t0 + timedelta(minutes=3),
                ),
                # Relative preference ignored even with pair_judgment=True
                _arena_row(
                    14, "duel-p7", 211, 212, "a_better",
                    grade="interesting", pair_judgment=True, graded_at=t0 + timedelta(minutes=4),
                ),
                # Grade fallback with pair_judgment=True & non-practice -> ADMITTED
                _arena_row(
                    15, "duel-p8", 214, 213, None,
                    grade="great", pair_judgment=True, graded_at=t0 + timedelta(minutes=6),
                ),
                # Cross-surface conflict #1: Classic (301, 302) great, THEN newer Arena both_dull -> REVOKED
                RankingGrade(
                    id=16, slate_id="label-fun-pairs-v1", surface="label_triage",
                    grader="owner:test", expert=True, position=2,
                    item_key=k_p1p2, grade="great", graded_at=t0 + timedelta(minutes=1),
                ),
                _arena_row(
                    17, "duel-p-cls-then-dull", 302, 301, "both_dull",
                    grade="dull", pair_judgment=True, graded_at=t0 + timedelta(minutes=8),
                ),
                # Cross-surface conflict #2: Arena (303, 304) both_great, THEN newer Classic dull -> REVOKED
                _arena_row(
                    18, "duel-p-arena-then-dull", 303, 304, "both_great",
                    grade="great", pair_judgment=True, graded_at=t0 + timedelta(minutes=2),
                ),
                RankingGrade(
                    id=19, slate_id="label-fun-pairs-v1", surface="label_triage",
                    grader="owner:test", expert=True, position=3,
                    item_key=k_p3p4, grade="dull", graded_at=t0 + timedelta(minutes=10),
                ),
            ]
        )
        s.commit()

        adb: AsyncSession = _SyncAsAsyncSession(s)  # type: ignore[assignment]
        approved = await fun_pairs.load_owner_great_pairings(adb)
        assert approved == frozenset({(12, 77), (201, 202), (213, 214)})
