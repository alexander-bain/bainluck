"""One-off reversible correction script for the 11 finished-event rows in #15604.

Does nothing unless `--apply` or `--undo` is passed. Prints each of the 11
named rows before and after. Do NOT run without owner approval.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.models.models import Event, Team  # noqa: E402

DUPLICATE_TAG_PAIRS: tuple[tuple[int, int], ...] = (
    (15360566, 15360567),
    (15355059, 15353055),
    (15357395, 15359028),
    (15349762, 15356657),
    (15344759, 15342157),
    (15357001, 15319417),
    (15348053, 15355006),
    (15349765, 15356706),
    (15349766, 15356658),
    (15348646, 15355720),
)

WRONG_TEAM_EVENT_ID = 15348584
WRONG_TEAM_TARGET_AWAY = "South Dakota Coyotes"
WRONG_TEAM_TARGET_HOME = "Abilene Christian Wildcats"

ALL_EVENT_IDS: tuple[int, ...] = tuple(dup for dup, _ in DUPLICATE_TAG_PAIRS) + (
    WRONG_TEAM_EVENT_ID,
)


def _dup_tag(kept_id: int) -> str:
    return f"provenance:duplicate-of:{kept_id}"


def _snapshot_event(ev: Event) -> dict[str, Any]:
    return {
        "id": int(ev.id),
        "away_team_name": ev.away_team_name,
        "home_team_name": ev.home_team_name,
        "away_team_id": ev.away_team_id,
        "home_team_id": ev.home_team_id,
        "away_score": ev.away_score,
        "home_score": ev.home_score,
        "event_tags": list(ev.event_tags or []),
    }


def _find_team_id(session: Session, name: str, sport_id: int | None) -> int | None:
    stmt = select(Team.id).where(Team.name == name)
    if sport_id is not None:
        row = session.execute(stmt.where(Team.sport_id == sport_id)).first()
        if row is not None:
            return int(row[0])
    row = session.execute(stmt).first()
    return int(row[0]) if row is not None else None


def run_correction(
    session: Session,
    *,
    apply: bool = False,
    undo: bool = False,
    undo_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Plan, apply, or undo the 11-row #15604 correction and return before/after rows."""
    if apply and undo:
        raise ValueError("Pass at most one of --apply and --undo.")

    events_by_id = {
        int(ev.id): ev
        for ev in session.scalars(select(Event).where(Event.id.in_(ALL_EVENT_IDS))).all()
    }
    before: dict[int, dict[str, Any]] = {}
    after: dict[int, dict[str, Any]] = {}
    saved_undo: dict[str, Any] = {"wrong_team": None}

    for dup_id, kept_id in DUPLICATE_TAG_PAIRS:
        ev = events_by_id.get(dup_id)
        if ev is None:
            continue
        snap = _snapshot_event(ev)
        before[dup_id] = snap
        tag = _dup_tag(kept_id)
        tags = list(ev.event_tags or [])
        if undo:
            new_tags = [t for t in tags if t != tag]
        else:
            new_tags = tags if tag in tags else tags + [tag]
        if apply or undo:
            ev.event_tags = new_tags
        after[dup_id] = {**snap, "event_tags": new_tags}

    wt_ev = events_by_id.get(WRONG_TEAM_EVENT_ID)
    if wt_ev is not None:
        snap = _snapshot_event(wt_ev)
        before[WRONG_TEAM_EVENT_ID] = snap
        if undo:
            prev = (undo_state or {}).get("wrong_team") or {}
            new_away = prev.get("away_team_name", wt_ev.away_team_name)
            new_home = prev.get("home_team_name", wt_ev.home_team_name)
            new_away_id = prev.get("away_team_id", wt_ev.away_team_id)
            new_home_id = prev.get("home_team_id", wt_ev.home_team_id)
        else:
            saved_undo["wrong_team"] = {
                "away_team_name": wt_ev.away_team_name,
                "home_team_name": wt_ev.home_team_name,
                "away_team_id": wt_ev.away_team_id,
                "home_team_id": wt_ev.home_team_id,
            }
            new_away = WRONG_TEAM_TARGET_AWAY
            new_home = WRONG_TEAM_TARGET_HOME
            new_away_id = _find_team_id(session, WRONG_TEAM_TARGET_AWAY, wt_ev.sport_id)
            new_home_id = _find_team_id(session, WRONG_TEAM_TARGET_HOME, wt_ev.sport_id)
        if apply or undo:
            wt_ev.away_team_name = new_away
            wt_ev.home_team_name = new_home
            wt_ev.away_team_id = new_away_id
            wt_ev.home_team_id = new_home_id
        after[WRONG_TEAM_EVENT_ID] = {
            **snap,
            "away_team_name": new_away,
            "home_team_name": new_home,
            "away_team_id": new_away_id,
            "home_team_id": new_home_id,
        }

    if apply or undo:
        session.commit()

    return {
        "mode": "undo" if undo else ("apply" if apply else "dry-run"),
        "before": before,
        "after": after,
        "undo_state": saved_undo,
    }


def _print_report(result: dict[str, Any]) -> None:
    print(f"Mode: {result['mode']}")
    for eid in ALL_EVENT_IDS:
        b = result["before"].get(eid)
        a = result["after"].get(eid)
        print(f"Event {eid}:")
        print(f"  BEFORE: {json.dumps(b, sort_keys=True)}")
        print(f"  AFTER:  {json.dumps(a, sort_keys=True)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Write the 11-row correction.")
    parser.add_argument("--undo", action="store_true", help="Undo the 11-row correction.")
    parser.add_argument(
        "--undo-file",
        default="/tmp/fix_duplicate_finished_events_15604_undo.json",
        help="Path to save/read prior team fields for event 15348584.",
    )
    args = parser.parse_args(argv)
    if args.apply and args.undo:
        parser.error("Use either --apply or --undo, not both.")

    db_url = os.environ.get("DATABASE_URL") or ""
    if not db_url:
        raise RuntimeError("DATABASE_URL environment variable is required.")
    if db_url.startswith("postgres://"):
        db_url = db_url.replace("postgres://", "postgresql+psycopg2://", 1)
    elif db_url.startswith("postgresql://") and "+psycopg2" not in db_url:
        db_url = db_url.replace("postgresql://", "postgresql+psycopg2://", 1)

    undo_state = None
    undo_path = Path(args.undo_file)
    if args.undo and undo_path.exists():
        undo_state = json.loads(undo_path.read_text())

    engine = create_engine(db_url)
    with Session(engine) as session:
        result = run_correction(
            session,
            apply=args.apply,
            undo=args.undo,
            undo_state=undo_state,
        )
    if args.apply and result["undo_state"].get("wrong_team") is not None:
        undo_path.write_text(json.dumps(result["undo_state"], indent=2))
    _print_report(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
