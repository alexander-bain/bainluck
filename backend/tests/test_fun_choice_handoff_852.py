"""Offline and local database boundaries for tomorrow's comparison queue."""

from datetime import datetime, timedelta, timezone
from itertools import count, islice
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

from scripts import stage_fun_comparisons_852 as subject
from app.services import fun_choices
from app.models.models import RankingGrade
from app.utils.fun_label_batch import FUN_SINGLES
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE
from tests.test_daily_real_card_label_set_14562 import _setup_db, _AsyncSessionAdapter

NOW = datetime(2025, 3, 9, 3, tzinfo=timezone.utc)
TODAY = "2025-03-08"
TOMORROW = "2025-03-09"
KEYS = list(
    islice((k for i in count() if subject.practice_key(k := f"fun:paper:lark{i}")), 6)
)
A, B, C, D, E, F = KEYS


def test_reject_a_changed_day_or_more_than_id_pairs():
    raw = dict(day=TOMORROW, pairs=[[A, B], [C, D]])
    assert subject.validate(raw, NOW) == {A, B, C, D}
    hidden = next(
        k for i in count() if not subject.practice_key(k := f"fun:paper:light{i}")
    )
    for bad in [
        dict(day=TODAY),
        dict(title="Oak"),
        dict(answer="keep"),
        dict(pairs=[]),
        dict(pairs=[[A, B], [A, D]]),
        dict(pairs=[[A, A]]),
        dict(pairs=[[A, hidden]]),
        dict(pairs=[[A, B, C]]),
        dict(pairs=[[False, B]]),
    ]:
        with pytest.raises(ValueError):
            subject.validate({**raw, **bad}, NOW)


@pytest.fixture
def store(monkeypatch):
    db, owner, _, _ = _setup_db()
    monkeypatch.setattr(subject, "utc_now", lambda: NOW)
    for i, k in enumerate(KEYS[:-1]):
        db.add(
            RankingGrade(
                slate_id=FUN_SINGLES,
                surface=SURFACE_LABEL_TRIAGE,
                grader=f"user:{owner.id}",
                expert=True,
                position=i + 1,
                item_key=k,
                grade="interesting",
                graded_at=NOW - timedelta(days=2),
            )
        )
    db.commit()
    reader = AsyncMock(return_value=SimpleNamespace(missing=True))
    writer = AsyncMock(return_value={"status": "ok"})
    monkeypatch.setattr(subject, "read_snapshot", reader)
    monkeypatch.setattr(fun_choices, "read_snapshot", reader)
    monkeypatch.setattr(subject, "publish_cas_snapshot", writer)
    try:
        yield _AsyncSessionAdapter(db), reader, writer
    finally:
        db.close()


@pytest.mark.asyncio
async def test_staging_preserves_the_current_queue_and_protects_against_replacement(
    store,
):
    db, reader, writer = store
    before = dict(day=TODAY, pairs=[[C, D]])
    after = dict(day=TOMORROW, pairs=[[A, B]])
    old = SimpleNamespace(identity="fun-choice-rank:1", generation=12, payload=before)
    reader.return_value = SimpleNamespace(missing=False, ok=True, envelope=old)
    assert await subject.stage(db, after) == "staged"
    assert writer.await_args.kwargs == dict(expected_generation=12)
    envelope = writer.await_args.args[1]
    assert envelope.payload == {**after, "previous": before}
    reader.return_value = SimpleNamespace(missing=False, ok=True, envelope=envelope)
    assert await fun_choices._uncertain(db, 1, TODAY) == [(C, D)]
    assert await fun_choices._uncertain(db, 1, TOMORROW) == [(A, B)]
    assert await fun_choices._uncertain(db, 2, TOMORROW) == []
    assert await subject.stage(db, after) == "unchanged"
    with pytest.raises(ValueError):
        await subject.stage(db, {**after, "pairs": [[D, A]]})
    writer.assert_awaited_once()


@pytest.mark.asyncio
async def test_missing_old_snapshot_and_colliding_publish(store, monkeypatch):
    db, reader, writer = store
    data = dict(day=TOMORROW, pairs=[[A, B]])
    with pytest.raises(ValueError):
        await subject.stage(db, dict(day=TOMORROW, pairs=[[A, F]]))
    reader.return_value = SimpleNamespace(missing=False, ok=False)
    with pytest.raises(ValueError):
        await subject.stage(db, data)
    writer.assert_not_awaited()
    reader.return_value = SimpleNamespace(missing=True)
    writer.return_value = {"status": "cas-miss"}
    with pytest.raises(ValueError):
        await subject.stage(db, data)
    assert writer.await_args.kwargs == {"expected_generation": None}
    monkeypatch.setattr(subject, "utc_now", lambda: NOW - timedelta(hours=8))
    with pytest.raises(ValueError):
        await subject.stage(db, data)
    writer.assert_awaited_once()
