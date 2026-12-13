"""Tests for the reversible 11-row #15604 correction script."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.models import Event, Sport, Team
from scripts.fix_duplicate_finished_events_15604 import (
    ALL_EVENT_IDS,
    DUPLICATE_TAG_PAIRS,
    WRONG_TEAM_EVENT_ID,
    WRONG_TEAM_TARGET_AWAY,
    WRONG_TEAM_TARGET_HOME,
    run_correction,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


def _setup_db():
    engine = create_engine("sqlite:///:memory:")
    Sport.__table__.create(bind=engine)
    Team.__table__.create(bind=engine)
    Event.__table__.create(bind=engine)
    return engine


def test_fix_duplicate_finished_events_dry_run_apply_and_undo():
    engine = _setup_db()
    with Session(engine) as session:
        sport = Sport(key="basketball_ncaab", name="NCAAB")
        session.add(sport)
        session.flush()

        t_sdsu = Team(sport_id=sport.id, name="South Dakota State Jackrabbits")
        t_uk = Team(sport_id=sport.id, name="Kentucky Wildcats")
        t_usd = Team(sport_id=sport.id, name="South Dakota Coyotes")
        t_acu = Team(sport_id=sport.id, name="Abilene Christian Wildcats")
        session.add_all([t_sdsu, t_uk, t_usd, t_acu])
        session.flush()

        now = datetime(2025, 1, 15, 16, 0, tzinfo=timezone.utc)
        for dup_id, _kept_id in DUPLICATE_TAG_PAIRS:
            session.add(
                Event(
                    id=dup_id,
                    sport_id=sport.id,
                    away_team_name="Away",
                    home_team_name="Home",
                    commence_time=now,
                    status="completed",
                    event_tags=["existing-tag"],
                )
            )
        session.add(
            Event(
                id=WRONG_TEAM_EVENT_ID,
                sport_id=sport.id,
                away_team_name="South Dakota State Jackrabbits",
                home_team_name="Kentucky Wildcats",
                away_team_id=t_sdsu.id,
                home_team_id=t_uk.id,
                away_score=68,
                home_score=70,
                commence_time=now,
                status="completed",
                event_tags=[],
            )
        )
        session.commit()

        # 1. Dry-run does nothing and reports all 11 rows before & after.
        dry = run_correction(session, apply=False, undo=False)
        assert dry["mode"] == "dry-run"
        assert set(dry["before"].keys()) == set(ALL_EVENT_IDS)
        assert set(dry["after"].keys()) == set(ALL_EVENT_IDS)
        for dup_id, kept_id in DUPLICATE_TAG_PAIRS:
            ev = session.scalar(select(Event).where(Event.id == dup_id))
            assert ev.event_tags == ["existing-tag"]
            assert f"provenance:duplicate-of:{kept_id}" in dry["after"][dup_id]["event_tags"]
        wt = session.scalar(select(Event).where(Event.id == WRONG_TEAM_EVENT_ID))
        assert wt.away_team_name == "South Dakota State Jackrabbits"
        assert wt.home_team_name == "Kentucky Wildcats"

        # 2. Apply updates all 11 rows and captures undo state.
        applied = run_correction(session, apply=True, undo=False)
        assert applied["mode"] == "apply"
        for dup_id, kept_id in DUPLICATE_TAG_PAIRS:
            ev = session.scalar(select(Event).where(Event.id == dup_id))
            assert ev.event_tags == ["existing-tag", f"provenance:duplicate-of:{kept_id}"]
        wt = session.scalar(select(Event).where(Event.id == WRONG_TEAM_EVENT_ID))
        assert wt.away_team_name == WRONG_TEAM_TARGET_AWAY
        assert wt.home_team_name == WRONG_TEAM_TARGET_HOME
        assert wt.away_team_id == t_usd.id
        assert wt.home_team_id == t_acu.id

        # 3. Undo reverts all 11 rows to their original state.
        reverted = run_correction(
            session, apply=False, undo=True, undo_state=applied["undo_state"]
        )
        assert reverted["mode"] == "undo"
        for dup_id, _kept_id in DUPLICATE_TAG_PAIRS:
            ev = session.scalar(select(Event).where(Event.id == dup_id))
            assert ev.event_tags == ["existing-tag"]
        wt = session.scalar(select(Event).where(Event.id == WRONG_TEAM_EVENT_ID))
        assert wt.away_team_name == "South Dakota State Jackrabbits"
        assert wt.home_team_name == "Kentucky Wildcats"
        assert wt.away_team_id == t_sdsu.id
        assert wt.home_team_id == t_uk.id
