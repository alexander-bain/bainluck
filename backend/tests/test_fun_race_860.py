"""Synthetic, blind grading with a real SQL filter and the actual saved card envelope."""

from dataclasses import replace
from datetime import date, timedelta
from hashlib import sha256
import json

import pytest
from sqlalchemy import event

from app.services import fun_race
from app.services.fun_race import Pick, Race, score, evidence
from app.utils.fun_choices import practice_key
from app.utils.fresh_picks import closes
from app.utils.ranking_grade_card import build_ranking_grade
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE
from tests.test_daily_real_card_label_set_14562 import _setup_db, _AsyncSessionAdapter


@pytest.fixture
def db():
    with _setup_db()[0] as session:
        yield session


def title(key):
    return f"Will the petals of {key.rsplit(':', 1)[1]} open?"


def make(day="2025-03-09"):
    keys = tuple(k for i in range(250) if practice_key(k := f"fun:kalshi:bud{i}"))[:100]
    eligible = {
        key: Pick(i, sha256(title(key).encode()).hexdigest(), f"entity:{i}")
        for i, key in enumerate(keys, 1)
    }
    d = date.fromisoformat(day)
    return Race(
        d,
        closes((d - timedelta(days=1)).isoformat()) - timedelta(seconds=1),
        eligible,
        keys,
        keys[20:] + keys[:20],
    )


def grade(r, i, result="shareable", user=1, at=None):
    k = r.champion[i]
    p = r.eligible[k].position
    card = dict(item_key=k, kind="keep_fix_drop", position=p, card=dict(title=title(k)))
    return build_ranking_grade(
        slate_id=r.batch,
        surface=SURFACE_LABEL_TRIAGE,
        grader=f"user:{user}",
        expert=user == 1,
        item_key=k,
        position=p,
        grade=result,
        served_card=card,
        graded_at=at or r.frozen_at + timedelta(minutes=2),
    )


async def result(db, r, baseline=False):
    return await score(
        _AsyncSessionAdapter(db), r, now=closes(r.day.isoformat()), baseline=baseline
    )


@pytest.mark.asyncio
async def test_every_grader_one_voice_even_if_repeated_and_tied(db):
    r = make()
    db.add_all([grade(r, i) for i in range(100)])
    db.add_all([grade(r, i, "great", user=2) for i in range(20, 40)])
    db.add_all([grade(r, i, "great", user=3) for i in range(20, 30)])
    db.add_all([grade(r, 20, "dull", user=2) for _ in range(15)])
    db.add(grade(r, 0, "dull", user=2))
    db.commit()
    row = await result(db, r)
    assert row == dict(
        day="2025-03-09",
        area="fun",
        graded=100,
        eligible=100,
        decision="promote",
        champion=dict(great_20=0, great_or_keep_20=19, subjects_20=20),
        challenger=dict(great_20=10, great_or_keep_20=20, subjects_20=20),
    )
    assert (await result(db, r, True))["decision"] == "baseline"
    assert "user:" not in json.dumps(row) and "bud" not in json.dumps(row)
    assert row == await result(db, r)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "defect",
    [
        "title",
        "position",
        "snapshot",
        "late_freeze",
        "blank",
        "missing",
        "short",
        "quality",
        "variety",
        "margin",
    ],
)
async def test_no_promotion_for_damaged_partial_or_regressing_trial(db, defect):
    r = make()
    rows = [grade(r, i, "great" if 20 <= i < 30 else "shareable") for i in range(100)]
    if defect == "title":
        rows[21].served_card_json["card"]["title"] = "Different"
    elif defect == "position":
        rows[21].served_card_json["position"] = rows[21].position = 99
    elif defect == "snapshot":
        rows[21].served_card_json["snapshot"] = "rebuilt_at_answer"
    elif defect == "blank":
        rows[21].grader = " "
    elif defect == "late_freeze":
        r = replace(r, frozen_at=rows[21].graded_at)
    elif defect == "missing":
        rows.pop(21)
    elif defect == "short":
        rows.pop()
    elif defect == "quality":
        rows[39].grade = "dull"
    elif defect == "variety":
        r = replace(
            r,
            eligible={
                k: replace(p, subject="unresolved:bud") if p.position > 20 else p
                for k, p in r.eligible.items()
            },
        )
    elif defect == "margin":
        for row in rows[21:30]:
            row.grade = "shareable"
    db.add_all(rows)
    db.commit()
    report = await result(db, r)
    if defect in {"quality", "variety", "margin"}:
        assert report["decision"] == "hold"
    elif defect in {"missing", "short"}:
        assert report["decision"] == "incomplete"
        assert (report["challenger"] is None) == (defect == "missing")
    else:
        assert report["decision"] == "invalid"
        assert report["champion"] is report["challenger"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("day", "hours"), [("2025-03-09", 23), ("2025-11-02", 25)])
async def test_pacific_boundaries_sql_and_no_reserved_values(db, day, hours):
    r = make(day)
    start = r.frozen_at + timedelta(seconds=1)
    end = closes(day)
    assert (end - start) == timedelta(hours=hours)
    db.add_all(
        [
            grade(r, i, at=t)
            for i, t in enumerate(
                (start - timedelta(seconds=1), start, end - timedelta(seconds=1), end)
            )
        ]
    )
    reserved = next(
        key for i in range(100) if not practice_key(key := f"fun:kalshi:lily{i}")
    )
    hidden = grade(r, 2)
    hidden.item_key = reserved
    wrong_set = grade(r, 5)
    wrong_set.slate_id = "another"
    wrong_surface = grade(r, 6)
    wrong_surface.surface = "other"
    db.add_all([hidden, wrong_set, wrong_surface])
    db.commit()
    db.expunge_all()
    statements = []
    event.listen(
        db.bind,
        "before_cursor_execute",
        lambda conn, cur, s, p, *args: statements.append((s, p)),
    )
    assert (await result(db, r))["graded"] == 2
    assert len(statements) == 1
    sql, params = statements[0]
    assert (
        "item_key IN" in sql
        and reserved not in params
        and set(r.eligible) <= set(params)
    )
    with pytest.raises(ValueError):
        await score(
            _AsyncSessionAdapter(db), r, now=end - timedelta(seconds=1), baseline=False
        )


def test_exact_tail_and_identical_top_lists():
    a = set(range(20))
    b = set(range(3, 23))
    assert evidence(a, b, b)
    assert not evidence(a, set(range(4, 24)), b)
    assert not evidence(a, a, a)


def _complete_day(db, r, first, stop):
    db.add_all(
        grade(r, i, "great" if first <= i < stop else "shareable")
        for i in range(len(r.eligible))
    )
    db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("gain,decision", [(1, "hold"), (2, "promote")])
async def test_margin_independent_of_significance(db, monkeypatch, gain, decision):
    # A one- or two-pick advantage alone cannot clear the exact tail. Fix that
    # independent gate here only, and exercise it without a stub below.
    monkeypatch.setattr(fun_race, "evidence", lambda a, b, great: True)
    r = make()
    _complete_day(db, r, 20, 20 + gain)
    report = await result(db, r)
    assert report["champion"] == dict(great_20=0, great_or_keep_20=20, subjects_20=20)
    assert report["challenger"] == dict(
        great_20=gain, great_or_keep_20=20, subjects_20=20
    )
    assert report["decision"] == decision


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "prior,current,extra,decision",
    [
        (15, 15, None, "hold"),
        (16, 16, None, "promote"),
        (17, 16, None, "hold"),
        (15, 15, "team:0", "hold"),
        (15, 15, "entity:01", "hold"),
        (15, 15, "entity:7x", "hold"),
        (15, 15, "unresolved:8", "hold"),
    ],
)
async def test_subject_floor_and_no_loss_are_separate(
    db, prior, current, extra, decision
):
    r = make()
    picks = dict(r.eligible)
    for offset, distinct in ((0, prior), (20, current)):
        for j in range(20):
            k = r.champion[offset + j]
            ref = f"team:{1 + j % distinct}"
            if offset and extra and j == 19:
                ref = extra
            picks[k] = replace(picks[k], subject=ref)
    r = replace(r, eligible=picks)
    _complete_day(db, r, 20, 30)
    report = await result(db, r)
    assert report["champion"] == dict(
        great_20=0, great_or_keep_20=20, subjects_20=prior
    )
    assert report["challenger"] == dict(
        great_20=10, great_or_keep_20=20, subjects_20=current
    )
    assert report["decision"] == decision


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "differing,hits,decision",
    [(8, 3, "hold"), (8, 4, "promote"), (4, 3, "hold"), (3, 3, "promote")],
)
async def test_exact_tail_controls_actual_promotion(db, differing, hits, decision):
    # With eight unique slots per side, three wins give 56/560, four give
    # 70/1820. With three slots each, three give exactly 1/20.
    r = make()
    keys = r.champion
    r = replace(r, challenger=keys[differing:] + keys[:differing])
    _complete_day(db, r, 20, 20 + hits)
    report = await result(db, r)
    assert report["challenger"] == dict(
        great_20=hits, great_or_keep_20=20, subjects_20=20
    )
    assert report["champion"] == dict(great_20=0, great_or_keep_20=20, subjects_20=20)
    assert report["decision"] == decision


def test_duplicate_or_unmatched_picks_rejected():
    r = make()
    with pytest.raises(ValueError):
        replace(r, champion=(r.champion[0],) * 100)
    with pytest.raises(ValueError):
        replace(r, challenger=r.challenger[1:])
    with pytest.raises(ValueError):
        replace(r, eligible=dict.fromkeys(r.eligible, next(iter(r.eligible.values()))))
