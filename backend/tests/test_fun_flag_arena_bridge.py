"""Unit tests for Bridge 1: owner-isolated taste_arena_duel signals in fun_flag.py and fun_pairs.py."""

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
from app.routes import admin_utils
from app.utils import fun_flag, fun_pairs


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(element, compiler, **kw):
    return "JSON"


_DESIGNATED_OWNER_UID = 9001
_SECOND_EXPERT_UID = 9002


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
) -> RankingGrade:
    served: dict = {
        "duel_id": duel_id,
        "card_a_id": card_a_id,
        "card_b_id": card_b_id,
    }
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
async def test_fun_flag_arena_owner_isolation_explicit_great_only_and_revocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(admin_utils, "DEFAULT_ADMIN_USER_IDS", {_DESIGNATED_OWNER_UID})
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
                # Existing label_triage rows (10 revoked by newer owner arena both_dull; 11 stays)
                RankingGrade(
                    id=1,
                    slate_id="label-fun-or-not-v1",
                    surface="label_triage",
                    grader="owner:test",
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
                    grader="owner:test",
                    expert=True,
                    position=2,
                    item_key="fun:kalshi:SYNTH-LBL-KEPT",
                    grade="great",
                    graded_at=t0,
                ),
                # Explicit both_great from designated owner promotes 101 & 102
                _arena_row(3, "duel-bg", 101, 102, "both_great", grade="great", graded_at=t0 + timedelta(minutes=1)),
                # Relative preferences (a_better / b_better) from owner MUST NOT promote
                _arena_row(4, "duel-ab", 103, 104, "a_better", grade="interesting", graded_at=t0 + timedelta(minutes=2)),
                _arena_row(5, "duel-bb", 105, 106, "b_better", grade="interesting", graded_at=t0 + timedelta(minutes=3)),
                # both_dull from designated owner revokes earlier both_great on 102 AND label_triage 10
                _arena_row(6, "duel-bd", 102, 10, "both_dull", grade="dull", graded_at=t0 + timedelta(minutes=4)),
                # issue_tags block promotion on 107 & 108
                _arena_row(
                    7, "duel-tag1", 107, 108, "both_great",
                    grade="great", issue_tags=["confusing_wording"], graded_at=t0 + timedelta(minutes=5),
                ),
                # Second expert=True account MUST be ignored for both promotion and revocation
                _arena_row(
                    8, "duel-other-exp-bg", 109, 110, "both_great",
                    grade="great", user_id=_SECOND_EXPERT_UID, graded_at=t0 + timedelta(minutes=6),
                ),
                _arena_row(
                    9, "duel-other-exp-bd", 101, 11, "both_dull",
                    grade="dull", user_id=_SECOND_EXPERT_UID, graded_at=t0 + timedelta(minutes=6),
                ),
                # Missing user_id MUST be ignored
                _arena_row(
                    10, "duel-no-uid", 111, 112, "both_great",
                    grade="great", user_id=None, grader="user:9001", graded_at=t0 + timedelta(minutes=7),
                ),
                # Mismatched user: grader prefix MUST be ignored
                _arena_row(
                    11, "duel-bad-grader", 115, 116, "both_great",
                    grade="great", user_id=_DESIGNATED_OWNER_UID, grader=f"user:{_SECOND_EXPERT_UID}",
                    graded_at=t0 + timedelta(minutes=7),
                ),
                # Synthetic staged IDs >= 800_000_000 and fallback deck 900001..900008 excluded
                _arena_row(
                    12, "duel-syn", 800_000_001, 900005, "both_great",
                    grade="great", graded_at=t0 + timedelta(minutes=8),
                ),
                _arena_row(
                    13, "duel-fb-edge", 900001, 900008, "both_great",
                    grade="great", graded_at=t0 + timedelta(minutes=8),
                ),
                # Non-expert row excluded
                _arena_row(
                    14, "duel-nonexp", 117, 118, "both_great",
                    grade="great", expert=False, graded_at=t0 + timedelta(minutes=9),
                ),
                # Fallback to grade='great' when verdict omitted from served_card_json
                _arena_row(
                    15, "duel-fallback-g", 113, 114, None,
                    grade="great", graded_at=t0 + timedelta(minutes=10),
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
            served_card_json={"user_id": _DESIGNATED_OWNER_UID, "card_a_id": 50, "card_b_id": 51, "verdict": "both_great"},
        ),
    ]

    class _FakeRes:
        def all(self):
            return legacy_rows

    class _FakeDB:
        async def execute(self, _stmt):
            return _FakeRes()

    # Ambiguous owner set (len != 1) skips arena rows safely
    monkeypatch.setattr(admin_utils, "DEFAULT_ADMIN_USER_IDS", {_DESIGNATED_OWNER_UID, _SECOND_EXPERT_UID})
    assert await fun_flag.load_fun_flagged_market_ids(_FakeDB()) == {42}  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_fun_pairs_requires_owner_isolation_and_explicit_pair_judgment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(admin_utils, "DEFAULT_ADMIN_USER_IDS", {_DESIGNATED_OWNER_UID})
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
                    grader="owner:test",
                    expert=True,
                    position=1,
                    item_key="fun:77:12",
                    grade="great",
                    graded_at=t0,
                ),
                # Explicit pair control: both_great WITH pair_judgment=True from owner -> ADMITTED
                _arena_row(
                    2, "duel-p1", 202, 201, "both_great",
                    grade="great", pair_judgment=True, graded_at=t0 + timedelta(minutes=1),
                ),
                # Two favorable singles (both_great WITHOUT pair_judgment=True) -> MUST NOT admit
                _arena_row(
                    3, "duel-p-singles", 221, 222, "both_great",
                    grade="great", graded_at=t0 + timedelta(minutes=1),
                ),
                # Explicit pair_judgment=False -> MUST NOT admit
                _arena_row(
                    4, "duel-p-false", 223, 224, "both_great",
                    grade="great", pair_judgment=False, graded_at=t0 + timedelta(minutes=1),
                ),
                # Older explicit pair_judgment=True both_great superseded by newer explicit both_dull -> REVOKED
                _arena_row(
                    5, "duel-p2-old", 203, 204, "both_great",
                    grade="great", pair_judgment=True, graded_at=t0 + timedelta(minutes=1),
                ),
                _arena_row(
                    6, "duel-p2-new", 204, 203, "both_dull",
                    grade="dull", pair_judgment=True, graded_at=t0 + timedelta(minutes=5),
                ),
                # Newer both_dull WITHOUT pair_judgment=True does NOT revoke explicit pair judgment
                _arena_row(
                    7, "duel-p-keep-old", 230, 231, "both_great",
                    grade="great", pair_judgment=True, graded_at=t0 + timedelta(minutes=2),
                ),
                _arena_row(
                    8, "duel-p-keep-nonpair-dull", 231, 230, "both_dull",
                    grade="dull", graded_at=t0 + timedelta(minutes=6),
                ),
                # Tagged both_great WITH pair_judgment=True -> NOT approved
                _arena_row(
                    9, "duel-p3", 205, 206, "both_great",
                    grade="great", pair_judgment=True, issue_tags=["forced_pairing"],
                    graded_at=t0 + timedelta(minutes=2),
                ),
                # Second expert=True account WITH pair_judgment=True -> IGNORED
                _arena_row(
                    10, "duel-p-other-exp", 209, 210, "both_great",
                    grade="great", pair_judgment=True, user_id=_SECOND_EXPERT_UID,
                    graded_at=t0 + timedelta(minutes=4),
                ),
                # Second expert=True account cannot revoke owner's explicit pair
                _arena_row(
                    11, "duel-p-other-revoke", 201, 202, "both_dull",
                    grade="dull", pair_judgment=True, user_id=_SECOND_EXPERT_UID,
                    graded_at=t0 + timedelta(minutes=9),
                ),
                # Synthetic & fallback excluded even with pair_judgment=True
                _arena_row(
                    12, "duel-p4", 800_000_005, 207, "both_great",
                    grade="great", pair_judgment=True, graded_at=t0 + timedelta(minutes=3),
                ),
                _arena_row(
                    13, "duel-p5", 900003, 208, "both_great",
                    grade="great", pair_judgment=True, graded_at=t0 + timedelta(minutes=3),
                ),
                # Relative preferences (a_better / b_better) even with pair_judgment=True -> NOT approved
                _arena_row(
                    14, "duel-p7", 211, 212, "a_better",
                    grade="interesting", pair_judgment=True, graded_at=t0 + timedelta(minutes=4),
                ),
                # Grade fallback with pair_judgment=True -> ADMITTED
                _arena_row(
                    15, "duel-p8", 214, 213, None,
                    grade="great", pair_judgment=True, graded_at=t0 + timedelta(minutes=6),
                ),
            ]
        )
        s.commit()

        adb: AsyncSession = _SyncAsAsyncSession(s)  # type: ignore[assignment]
        approved = await fun_pairs.load_owner_great_pairings(adb)
        assert approved == frozenset({(12, 77), (201, 202), (213, 214), (230, 231)})
