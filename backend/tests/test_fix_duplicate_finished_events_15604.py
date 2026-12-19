"""Tests for the reversible 11-row #15604 correction script."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, delete, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.models import Event, Sport
from app.services.anchor_channel import duplicate_tag
from scripts.fix_duplicate_finished_events_15604 import (
    ALL_EVENT_IDS,
    ROW_SPECS,
    run_correction,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


def _setup_db():
    engine = create_engine("sqlite:///:memory:")
    Sport.__table__.create(bind=engine)
    Event.__table__.create(bind=engine)
    return engine


def _seed_all(session: Session) -> None:
    sport = Sport(key="basketball_ncaab", name="NCAAB")
    session.add(sport)
    session.flush()
    now = datetime(2025, 1, 15, 16, 0, tzinfo=timezone.utc)
    for spec in ROW_SPECS:
        session.add(
            Event(
                id=spec.dup_id,
                sport_id=sport.id,
                away_team_name=spec.away_team_name,
                home_team_name=spec.home_team_name,
                away_score=spec.away_score,
                home_score=spec.home_score,
                commence_time=now,
                status="completed",
                event_tags=["existing-tag"],
            )
        )
        session.add(
            Event(
                id=spec.kept_id,
                sport_id=sport.id,
                away_team_name=spec.kept_away_team_name,
                home_team_name=spec.kept_home_team_name,
                away_score=spec.kept_away_score,
                home_score=spec.kept_home_score,
                commence_time=now,
                status="completed",
                event_tags=[],
            )
        )
    session.commit()


def test_fix_duplicate_finished_events_dry_run_apply_idempotent_and_undo():
    engine = _setup_db()
    with Session(engine) as session:
        _seed_all(session)

        # 1. Dry-run does nothing and reports all 11 rows before & after.
        dry = run_correction(session, apply=False, undo=False)
        assert dry["mode"] == "dry-run"
        assert dry["changed_count"] == 11
        assert set(dry["before"].keys()) == set(ALL_EVENT_IDS)
        assert set(dry["after"].keys()) == set(ALL_EVENT_IDS)
        for spec in ROW_SPECS:
            ev = session.scalar(select(Event).where(Event.id == spec.dup_id))
            assert ev.event_tags == ["existing-tag"]
            assert ev.away_score == spec.away_score
            assert ev.home_score == spec.home_score

        # 2. Apply updates all 11 rows via Core update(), clearing score only on 15348584.
        applied = run_correction(session, apply=True, undo=False)
        assert applied["mode"] == "apply"
        assert applied["changed_count"] == 11
        for spec in ROW_SPECS:
            ev = session.scalar(select(Event).where(Event.id == spec.dup_id))
            assert ev.event_tags == ["existing-tag", duplicate_tag(spec.kept_id)]
            assert ev.away_team_name == spec.away_team_name
            assert ev.home_team_name == spec.home_team_name
            if spec.clear_score:
                assert ev.away_score is None and ev.home_score is None
            else:
                assert ev.away_score == spec.away_score
                assert ev.home_score == spec.home_score

        # 3. Second apply changes nothing and reports changed_count == 0.
        second = run_correction(session, apply=True, undo=False)
        assert second["mode"] == "apply"
        assert second["changed_count"] == 0

        # 4. Undo with no external file reverts all 11 rows to their original state.
        reverted = run_correction(session, apply=False, undo=True)
        assert reverted["mode"] == "undo"
        assert reverted["changed_count"] == 11
        for spec in ROW_SPECS:
            ev = session.scalar(select(Event).where(Event.id == spec.dup_id))
            assert ev.event_tags == ["existing-tag"]
            assert ev.away_score == spec.away_score
            assert ev.home_score == spec.home_score


def test_fix_duplicate_finished_events_refuses_missing_or_changed_rows():
    # Missing dup row.
    engine = _setup_db()
    with Session(engine) as session:
        _seed_all(session)
        session.execute(delete(Event).where(Event.id == 15348584))
        session.commit()
        with pytest.raises(ValueError, match="15348584"):
            run_correction(session, apply=True, undo=False)

    # Changed dup row (unexpected score).
    engine2 = _setup_db()
    with Session(engine2) as session:
        _seed_all(session)
        ev = session.scalar(select(Event).where(Event.id == 15348646))
        ev.away_score = 999
        session.commit()
        with pytest.raises(ValueError, match="15348646"):
            run_correction(session, apply=True, undo=False)

    # Kept row already carrying a duplicate tag.
    engine3 = _setup_db()
    with Session(engine3) as session:
        _seed_all(session)
        kept = session.scalar(select(Event).where(Event.id == 15355499))
        kept.event_tags = [duplicate_tag(999)]
        session.commit()
        with pytest.raises(ValueError, match="15355499"):
            run_correction(session, apply=True, undo=False)

    # Kept row teams/score mismatch.
    engine4 = _setup_db()
    with Session(engine4) as session:
        _seed_all(session)
        kept = session.scalar(select(Event).where(Event.id == 15360566))
        kept.home_score = 1
        session.commit()
        with pytest.raises(ValueError, match="15360566"):
            run_correction(session, apply=True, undo=False)
