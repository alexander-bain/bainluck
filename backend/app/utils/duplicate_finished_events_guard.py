"""Guard counting finished events that share league, both teams, and start <= 5 min (#15604)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Collection, Iterable

FINISHED_DUPLICATE_WINDOW_SECONDS = 300


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_tagged_duplicate(event: Any) -> bool:
    tags = getattr(event, "event_tags", None) or ()
    return any(isinstance(t, str) and t.startswith("provenance:duplicate-of:") for t in tags)


def _team_pair_key(event: Any) -> tuple[Any, Any] | None:
    hid = getattr(event, "home_team_id", None)
    aid = getattr(event, "away_team_id", None)
    if hid is not None and aid is not None:
        a, b = int(hid), int(aid)
        return (a, b) if a <= b else (b, a)
    hname = " ".join(str(getattr(event, "home_team", "") or "").casefold().split())
    aname = " ".join(str(getattr(event, "away_team", "") or "").casefold().split())
    if hname and aname:
        return (hname, aname) if hname <= aname else (aname, hname)
    return None


def find_duplicate_finished_event_pairs(events: Iterable[Any]) -> list[tuple[int, int]]:
    """Return sorted (id_a, id_b) pairs of finished events sharing league, teams, and start <= 5 min."""
    by_bucket: dict[tuple[Any, tuple[Any, Any]], list[tuple[int, datetime]]] = {}
    for ev in events:
        if getattr(ev, "status", None) != "completed":
            continue
        if _is_tagged_duplicate(ev):
            continue
        sport_key = getattr(ev, "sport_id", None)
        if sport_key is None:
            continue
        tpair = _team_pair_key(ev)
        ct = _utc(getattr(ev, "commence_time", None))
        eid = getattr(ev, "id", None)
        if tpair is None or ct is None or eid is None:
            continue
        by_bucket.setdefault((sport_key, tpair), []).append((int(eid), ct))

    pairs: list[tuple[int, int]] = []
    for rows in by_bucket.values():
        if len(rows) < 2:
            continue
        rows.sort(key=lambda item: item[0])
        for i, (id_a, ct_a) in enumerate(rows):
            for id_b, ct_b in rows[i + 1 :]:
                if abs((ct_a - ct_b).total_seconds()) <= FINISHED_DUPLICATE_WINDOW_SECONDS:
                    pairs.append((id_a, id_b))
    pairs.sort()
    return pairs


def check_no_new_duplicate_finished_events(
    events: Iterable[Any],
    *,
    allowlisted_pairs: Collection[tuple[int, int]] = (),
) -> tuple[int, list[tuple[int, int]]]:
    """Return (total_count, new_pairs) and raise AssertionError if any new pair exists."""
    all_pairs = find_duplicate_finished_event_pairs(events)
    allowed = {tuple(sorted(p)) for p in allowlisted_pairs}
    new_pairs = [p for p in all_pairs if p not in allowed]
    if new_pairs:
        raise AssertionError(
            f"Found {len(new_pairs)} new duplicate finished event pair(s) "
            f"(total={len(all_pairs)}): {new_pairs[:10]}"
        )
    return len(all_pairs), new_pairs


def duplicate_finished_events_sql() -> str:
    """Read-only SQL query for finished duplicate pairs sharing league, teams, and <= 5m start."""
    return """
        SELECT a.id AS id_a, b.id AS id_b
        FROM events a
        JOIN events b ON (
            a.sport_id = b.sport_id
            AND a.id < b.id
            AND a.status = 'completed'
            AND b.status = 'completed'
            AND a.home_team_id IS NOT NULL AND a.away_team_id IS NOT NULL
            AND b.home_team_id IS NOT NULL AND b.away_team_id IS NOT NULL
            AND (
                (a.home_team_id = b.home_team_id AND a.away_team_id = b.away_team_id)
                OR (a.home_team_id = b.away_team_id AND a.away_team_id = b.home_team_id)
            )
            AND ABS(EXTRACT(EPOCH FROM (a.commence_time - b.commence_time))) <= 300
            AND NOT COALESCE(a.event_tags::text, '') LIKE '%provenance:duplicate-of:%'
            AND NOT COALESCE(b.event_tags::text, '') LIKE '%provenance:duplicate-of:%'
        )
        ORDER BY a.id, b.id
    """
