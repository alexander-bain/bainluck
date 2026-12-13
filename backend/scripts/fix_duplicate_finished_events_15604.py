"""One-off reversible correction script for the 11 finished-event rows in #15604.

Does nothing unless `--apply` or `--undo` is passed. Refuses if any expected
before/after dup row or kept row is missing, already tagged as a duplicate, or
differs from the recorded production state. Uses Core `update()` (gotcha 4) in
one transaction, re-reads from the database after commit, and undoes from the
same written values (no `/tmp` file). Do NOT run without owner approval.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.models.models import Event  # noqa: E402
from app.services.anchor_channel import DUPLICATE_TAG_PREFIX, duplicate_tag  # noqa: E402


@dataclass(frozen=True)
class RowCorrectionSpec:
    dup_id: int
    kept_id: int
    away_team_name: str
    home_team_name: str
    away_score: int
    home_score: int
    kept_away_team_name: str
    kept_home_team_name: str
    kept_away_score: int
    kept_home_score: int
    clear_score: bool = False


ROW_SPECS: tuple[RowCorrectionSpec, ...] = (
    RowCorrectionSpec(
        15360567, 15360566,
        "Appalachian St Mountaineers", "Virginia Tech Hokies", 50, 96,
        "App State Mountaineers", "Virginia Tech Hokies", 50, 96,
    ),
    RowCorrectionSpec(
        15353055, 15355059,
        "Inter Milan", "Frosinone", 4, 4,
        "Internazionale", "Frosinone", 4, 4,
    ),
    RowCorrectionSpec(
        15359028, 15357395,
        "UMass Lowell River Hawks", "Stonehill Skyhawks", 62, 43,
        "Massachusetts-Lowell River Hawks", "Stonehill Skyhawks", 62, 43,
    ),
    RowCorrectionSpec(
        15356657, 15349762,
        "Mt. St. Mary's Mountaineers", "Maryland-Eastern Shore Hawks", 68, 63,
        "Mount St. Mary's Mountaineers", "Maryland Eastern Shore Hawks", 68, 63,
    ),
    RowCorrectionSpec(
        15342157, 15344759,
        "Inter Milan", "Atalanta BC", 4, 4,
        "Internazionale", "Atalanta", 4, 4,
    ),
    RowCorrectionSpec(
        15357001, 15319417,
        "Crawley Town", "Walsall", 2, 0,
        "Crawley Town", "Walsall", 2, 0,
    ),
    RowCorrectionSpec(
        15355006, 15348053,
        "Akron Zips", "Louisville Cardinals", 48, 92,
        "Akron Zips", "Louisville Cardinals", 48, 92,
    ),
    RowCorrectionSpec(
        15356706, 15349765,
        "Dartmouth Big Green", "New Haven Chargers", 55, 47,
        "Dartmouth Big Green", "New Haven Chargers", 55, 47,
    ),
    RowCorrectionSpec(
        15356658, 15349766,
        "Old Dominion Monarchs", "Navy Midshipmen", 79, 83,
        "Old Dominion Monarchs", "Navy Midshipmen", 79, 83,
    ),
    RowCorrectionSpec(
        15348646, 15355720,
        "Villanova Wildcats", "Kansas State Wildcats", 61, 69,
        "Villanova Wildcats", "Kansas St Wildcats", 69, 61,
    ),
    RowCorrectionSpec(
        15348584, 15355499,
        "South Dakota State Jackrabbits", "Kentucky Wildcats", 68, 70,
        "South Dakota State Jackrabbits", "Kentucky Wildcats", 60, 92,
        clear_score=True,
    ),
)

ALL_EVENT_IDS: tuple[int, ...] = tuple(spec.dup_id for spec in ROW_SPECS)
ALL_KEPT_IDS: tuple[int, ...] = tuple(spec.kept_id for spec in ROW_SPECS)


def _snapshot_event(ev: Event) -> dict[str, Any]:
    return {
        "id": int(ev.id),
        "away_team_name": ev.away_team_name,
        "home_team_name": ev.home_team_name,
        "away_score": ev.away_score,
        "home_score": ev.home_score,
        "event_tags": list(ev.event_tags or []),
    }


def _has_any_dup_tag(tags: list[str]) -> bool:
    return any(isinstance(t, str) and t.startswith(DUPLICATE_TAG_PREFIX) for t in tags)


def _matches_before(ev: Event, spec: RowCorrectionSpec) -> bool:
    return (
        ev.away_team_name == spec.away_team_name
        and ev.home_team_name == spec.home_team_name
        and ev.away_score == spec.away_score
        and ev.home_score == spec.home_score
    )


def _matches_kept(ev: Event, spec: RowCorrectionSpec) -> bool:
    return (
        ev.away_team_name == spec.kept_away_team_name
        and ev.home_team_name == spec.kept_home_team_name
        and ev.away_score == spec.kept_away_score
        and ev.home_score == spec.kept_home_score
    )


def _matches_after(ev: Event, spec: RowCorrectionSpec) -> bool:
    tags = list(ev.event_tags or [])
    expected_away = None if spec.clear_score else spec.away_score
    expected_home = None if spec.clear_score else spec.home_score
    return (
        ev.away_team_name == spec.away_team_name
        and ev.home_team_name == spec.home_team_name
        and ev.away_score == expected_away
        and ev.home_score == expected_home
        and duplicate_tag(spec.kept_id) in tags
    )


def run_correction(
    session: Session,
    *,
    apply: bool = False,
    undo: bool = False,
) -> dict[str, Any]:
    """Plan, apply, or undo the 11-row #15604 correction using Core update()."""
    if apply and undo:
        raise ValueError("Pass at most one of --apply and --undo.")

    all_ids = ALL_EVENT_IDS + ALL_KEPT_IDS
    events_by_id = {
        int(ev.id): ev
        for ev in session.scalars(select(Event).where(Event.id.in_(all_ids))).all()
    }

    # Validate every dup row and kept row (teams, score, tags) before writing anything.
    for spec in ROW_SPECS:
        kept = events_by_id.get(spec.kept_id)
        if kept is None:
            raise ValueError(f"Refusing: kept event {spec.kept_id} is missing.")
        if _has_any_dup_tag(list(kept.event_tags or [])):
            raise ValueError(
                f"Refusing: kept event {spec.kept_id} already carries a duplicate tag."
            )
        if not _matches_kept(kept, spec):
            raise ValueError(
                f"Refusing: kept event {spec.kept_id} does not match expected state "
                f"({spec.kept_away_team_name} @ {spec.kept_home_team_name}, "
                f"{spec.kept_away_score}-{spec.kept_home_score})."
            )

        ev = events_by_id.get(spec.dup_id)
        if ev is None:
            raise ValueError(f"Refusing: target event {spec.dup_id} is missing.")

        tags = list(ev.event_tags or [])
        tag = duplicate_tag(spec.kept_id)
        if undo:
            if not (_matches_after(ev, spec) or (_matches_before(ev, spec) and tag not in tags)):
                raise ValueError(
                    f"Refusing: event {spec.dup_id} does not match expected applied or original state."
                )
        else:
            if not (_matches_before(ev, spec) or _matches_after(ev, spec)):
                raise ValueError(
                    f"Refusing: event {spec.dup_id} does not match expected before state "
                    f"({spec.away_team_name} @ {spec.home_team_name}, {spec.away_score}-{spec.home_score})."
                )
            other_dup_tags = [
                t
                for t in tags
                if isinstance(t, str) and t.startswith(DUPLICATE_TAG_PREFIX) and t != tag
            ]
            if other_dup_tags:
                raise ValueError(
                    f"Refusing: event {spec.dup_id} already carries another duplicate tag {other_dup_tags}."
                )

    before: dict[int, dict[str, Any]] = {}
    planned_after: dict[int, dict[str, Any]] = {}
    updates: list[tuple[int, dict[str, Any]]] = []

    for spec in ROW_SPECS:
        ev = events_by_id[spec.dup_id]
        snap = _snapshot_event(ev)
        before[spec.dup_id] = snap
        tags = list(ev.event_tags or [])
        tag = duplicate_tag(spec.kept_id)

        if undo:
            new_tags = [t for t in tags if t != tag]
            new_away_score = spec.away_score
            new_home_score = spec.home_score
        else:
            new_tags = tags if tag in tags else tags + [tag]
            new_away_score = None if spec.clear_score else spec.away_score
            new_home_score = None if spec.clear_score else spec.home_score

        changed = (
            new_tags != tags
            or ev.away_score != new_away_score
            or ev.home_score != new_home_score
        )
        planned = {
            **snap,
            "away_score": new_away_score,
            "home_score": new_home_score,
            "event_tags": new_tags,
        }
        planned_after[spec.dup_id] = planned
        if changed:
            values: dict[str, Any] = {"event_tags": new_tags}
            if spec.clear_score:
                values["away_score"] = new_away_score
                values["home_score"] = new_home_score
            updates.append((spec.dup_id, values))

    if (apply or undo) and updates:
        for eid, values in updates:
            session.execute(update(Event).where(Event.id == eid).values(**values))
        session.commit()
        session.expire_all()

        fresh_by_id = {
            int(ev.id): ev
            for ev in session.scalars(select(Event).where(Event.id.in_(ALL_EVENT_IDS))).all()
        }
        after: dict[int, dict[str, Any]] = {}
        for spec in ROW_SPECS:
            fresh = fresh_by_id.get(spec.dup_id)
            if fresh is None:
                raise RuntimeError(f"Post-commit verification failed: {spec.dup_id} missing.")
            fresh_snap = _snapshot_event(fresh)
            if fresh_snap != planned_after[spec.dup_id]:
                raise RuntimeError(
                    f"Post-commit verification failed for {spec.dup_id}: "
                    f"got {fresh_snap}, expected {planned_after[spec.dup_id]}"
                )
            after[spec.dup_id] = fresh_snap
    else:
        after = planned_after

    return {
        "mode": "undo" if undo else ("apply" if apply else "dry-run"),
        "changed_count": len(updates),
        "before": before,
        "after": after,
    }


def _print_report(result: dict[str, Any]) -> None:
    print(f"Mode: {result['mode']} (changed={result['changed_count']})")
    for spec in ROW_SPECS:
        b = result["before"].get(spec.dup_id)
        a = result["after"].get(spec.dup_id)
        print(f"Event {spec.dup_id} (kept={spec.kept_id}):")
        print(f"  BEFORE: {json.dumps(b, sort_keys=True)}")
        print(f"  AFTER:  {json.dumps(a, sort_keys=True)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Write the 11-row correction.")
    parser.add_argument("--undo", action="store_true", help="Undo the 11-row correction.")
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

    engine = create_engine(db_url)
    with Session(engine) as session:
        result = run_correction(session, apply=args.apply, undo=args.undo)
    _print_report(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
