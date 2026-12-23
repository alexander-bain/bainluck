"""Read-only behavioral feedback exporter for the #16311 offline ablation.

Reads three player-feedback streams and folds them into per-market aggregate
counts keyed by the database market id (``futures_markets.id``), the same id
``market_atoms.market_id`` carries in the research warehouse:

1. Card thumbs and the five down-reasons (``guess_card_ratings``), joined to a
   market only through ``guess_rodeo_cards`` (``card_id = 'srv-<id>'``).
2. Discover interactions (``discover_interactions``) with
   ``item_type = 'futures'`` and a numeric ``item_id``. Only
   ``provenance = 'user'`` survives; ``unknown`` is never promoted to ``user``.
3. Taste Arena duels (``ranking_grades`` with ``surface = 'taste_arena_duel'``).
   Attention checks, duels whose card is not a real market (fixture cards),
   rows without an attributable player and ``expert`` rows are excluded.

Grader inputs stay separate from the labels they are scored against: every
stream drops feedback from accounts whose ``access_level`` is in the excluded
set (default ``labeler``, ``admin``, ``owner``). Card thumbs are an aggregate
table, so those accounts' own per-account votes are subtracted from it.

The SQL runs in one ``REPEATABLE READ READ ONLY`` transaction that ends in
``ROLLBACK``. It returns aggregate rows only: no user id, session, email or
title leaves the database. The output file still names market ids, so it is
private research data and must never be posted.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

EXPORT_SCHEMA = "behavioral_export_v1"
CARD_SNAPSHOT_SCHEMA = "card_ratings_snapshot_v1"
PT_ZONE = ZoneInfo("America/Los_Angeles")
ACCESS_LEVELS = ("reader", "labeler", "admin", "owner")
DEFAULT_EXCLUDED_ACCESS_LEVELS = ("labeler", "admin", "owner")
DOWN_REASONS = (
    "unknown_subject",
    "too_hard",
    "too_obvious",
    "confusing",
    "not_interesting",
)
ARENA_VERDICTS = frozenset({"a_better", "b_better", "both_great", "both_dull"})
_MARKET_ID_RE = re.compile(r"^[0-9]{1,12}$")
_RODEO_CARD_RE = re.compile(r"^srv-([0-9]{1,12})$")

CARD_FILE = "cards.csv"
DISCOVER_FILE = "discover.csv"
ARENA_FILE = "arena.csv"


# ---------------------------------------------------------------------------
# SQL (aggregate-only, read-only)
# ---------------------------------------------------------------------------


def _as_of_literal(as_of: datetime) -> str:
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    return as_of.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S+00")


def _levels_literal(levels: Iterable[str]) -> str:
    chosen = sorted(set(levels))
    if not chosen or any(level not in ACCESS_LEVELS for level in chosen):
        raise ValueError(f"access levels must be a nonempty subset of {ACCESS_LEVELS}")
    # Allowlisted constants only, so the literal can never carry input text.
    return ",".join(f"'{level}'" for level in chosen)


def card_sql(frozen_at: datetime, excluded_levels: Iterable[str]) -> str:
    ts, levels = _as_of_literal(frozen_at), _levels_literal(excluded_levels)
    grader_reasons = ", ".join(
        f"count(*) FILTER (WHERE v.vote = 'down' AND v.reason = '{r}') AS grader_down_{r}"
        for r in DOWN_REASONS
    )
    agg_cols = ", ".join(f"a.down_{r}" for r in DOWN_REASONS)
    grader_cols = ", ".join(f"g.grader_down_{r}" for r in DOWN_REASONS)
    return f"""
WITH agg AS (
  SELECT day_pt, card_id, updated_at, card_up, card_down, {", ".join(f"down_{r}" for r in DOWN_REASONS)}
    FROM guess_card_ratings
   WHERE day_pt < (TIMESTAMPTZ '{ts}' AT TIME ZONE 'America/Los_Angeles')::date
     AND updated_at < TIMESTAMPTZ '{ts}'
     AND NOT EXISTS (
       SELECT 1
         FROM guess_card_user_ratings p
        WHERE p.day_pt = guess_card_ratings.day_pt
          AND p.card_id = guess_card_ratings.card_id
          AND p.target = 'card'
          AND p.created_at >= TIMESTAMPTZ '{ts}'
     )
),
graded AS (
  SELECT v.day_pt, v.card_id,
         count(*) FILTER (WHERE v.vote = 'up') AS grader_up,
         count(*) FILTER (WHERE v.vote = 'down') AS grader_down,
         {grader_reasons}
    FROM guess_card_user_ratings v
    JOIN users u ON u.id = v.user_id AND u.access_level IN ({levels})
   WHERE v.target = 'card'
     AND v.day_pt < (TIMESTAMPTZ '{ts}' AT TIME ZONE 'America/Los_Angeles')::date
     AND v.created_at < TIMESTAMPTZ '{ts}'
   GROUP BY v.day_pt, v.card_id
)
SELECT a.day_pt, a.card_id, r.market_id, a.updated_at, a.card_up, a.card_down, {agg_cols},
       g.grader_up, g.grader_down, {grader_cols}
  FROM agg a
  LEFT JOIN graded g ON g.day_pt = a.day_pt AND g.card_id = a.card_id
  LEFT JOIN guess_rodeo_cards r ON a.card_id = 'srv-' || r.id::text
"""


def discover_sql(as_of: datetime, excluded_levels: Iterable[str]) -> str:
    ts, levels = _as_of_literal(as_of), _levels_literal(excluded_levels)
    return f"""
WITH base AS (
  SELECT d.id, d.user_id, d.item_id, d.action, d.created_at,
         COALESCE(d.provenance::text, 'unknown') AS provenance,
         COALESCE(u.id IS NOT NULL, false) AS by_grader
    FROM discover_interactions d
    LEFT JOIN users u ON u.id = d.user_id AND u.access_level IN ({levels})
   WHERE d.item_type = 'futures'
     AND d.item_id ~ '^[0-9]{{1,12}}$'
     AND d.created_at < TIMESTAMPTZ '{ts}'
),
counts AS (
  SELECT item_id, provenance, by_grader,
         count(*) FILTER (WHERE action = 'impression') AS impressions,
         count(*) FILTER (WHERE action IN ('detail_click', 'open')) AS detail_clicks,
         count(DISTINCT user_id) FILTER (WHERE action IN ('dismiss', 'unlike')) AS dismiss_readers,
         count(*) FILTER (
           WHERE action IN ('like', 'like_undo')
             AND (provenance <> 'user' OR by_grader)
         ) AS excluded_like_events
    FROM base
   GROUP BY item_id, provenance, by_grader
),
latest_like AS (
  SELECT DISTINCT ON (user_id, item_id) item_id, provenance, by_grader, action
    FROM base
   WHERE action IN ('like', 'like_undo')
     AND user_id IS NOT NULL
     AND provenance = 'user'
     AND NOT by_grader
   ORDER BY user_id, item_id, created_at DESC, id DESC
),
likes AS (
  SELECT item_id, provenance, by_grader, count(*) AS active_like_readers
    FROM latest_like
   WHERE action = 'like'
   GROUP BY item_id, provenance, by_grader
)
SELECT COALESCE(c.item_id, l.item_id) AS market_id,
       COALESCE(c.provenance, l.provenance) AS provenance,
       COALESCE(c.by_grader, l.by_grader) AS by_grader,
       COALESCE(c.impressions, 0) AS impressions,
       COALESCE(c.detail_clicks, 0) AS detail_clicks,
       COALESCE(c.dismiss_readers, 0) AS dismiss_readers,
       COALESCE(l.active_like_readers, 0) AS active_like_readers,
       COALESCE(c.excluded_like_events, 0) AS excluded_like_events
  FROM counts c
  FULL OUTER JOIN likes l
    ON l.item_id = c.item_id AND l.provenance = c.provenance AND l.by_grader = c.by_grader
"""


def arena_sql(as_of: datetime, excluded_levels: Iterable[str]) -> str:
    ts, levels = _as_of_literal(as_of), _levels_literal(excluded_levels)
    return f"""
WITH duels AS (
  SELECT g.expert,
         g.served_card_json->>'card_a_id' AS card_a,
         g.served_card_json->>'card_b_id' AS card_b,
         g.served_card_json->>'verdict' AS verdict,
         COALESCE(g.served_card_json->>'is_check', 'false') AS is_check,
         CASE WHEN g.served_card_json->>'user_id' ~ '^[0-9]{{1,12}}$'
              THEN (g.served_card_json->>'user_id')::bigint END AS player
    FROM ranking_grades g
   WHERE g.surface = 'taste_arena_duel'
     AND g.graded_at < TIMESTAMPTZ '{ts}'
)
SELECT d.card_a, d.card_b, d.verdict, d.is_check, d.expert,
       d.player IS NOT NULL AS has_player,
       COALESCE(u.id IS NOT NULL, false) AS by_grader,
       CASE WHEN d.card_a ~ '^[0-9]{{1,12}}$'
            THEN EXISTS (SELECT 1 FROM futures_markets m WHERE m.id = d.card_a::bigint)
            ELSE false END AS a_is_market,
       CASE WHEN d.card_b ~ '^[0-9]{{1,12}}$'
            THEN EXISTS (SELECT 1 FROM futures_markets m WHERE m.id = d.card_b::bigint)
            ELSE false END AS b_is_market,
       count(*) AS n
  FROM duels d
  LEFT JOIN users u ON u.id = d.player AND u.access_level IN ({levels})
 GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9
"""


def _one_line(query: str) -> str:
    return " ".join(line.strip() for line in query.strip().splitlines() if line.strip())


def _read_only_program(copies: str) -> str:
    return (
        "\\set ON_ERROR_STOP on\n"
        "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
        "SET LOCAL lock_timeout = '3s';\n"
        "SET LOCAL statement_timeout = '120s';\n"
        "SET LOCAL TIME ZONE 'UTC';\n"
        f"{copies}"
        "ROLLBACK;\n"
    )


def card_freeze_psql_program(frozen_at: datetime, excluded_levels: Iterable[str]) -> str:
    """Point-in-time read-only snapshot program for mutable guess_card_ratings."""
    levels = tuple(excluded_levels)
    copy = (
        f"\\copy ({_one_line(card_sql(frozen_at, levels))}) "
        f"TO '{CARD_FILE}' WITH (FORMAT csv, HEADER true, NULL '')\n"
    )
    return _read_only_program(copy)


def psql_program(as_of: datetime, excluded_levels: Iterable[str]) -> str:
    """Read-only export of event-timestamped Discover and Arena streams only.

    Mutable aggregate ``guess_card_ratings`` rows are exported separately via
    :func:`card_freeze_psql_program` at the cutoff instant and passed in with
    ``--frozen-cards``; without a frozen snapshot, card thumbs are withheld.
    """
    levels = tuple(excluded_levels)
    copies = "".join(
        f"\\copy ({_one_line(sql)}) TO '{name}' WITH (FORMAT csv, HEADER true, NULL '')\n"
        for name, sql in (
            (DISCOVER_FILE, discover_sql(as_of, levels)),
            (ARENA_FILE, arena_sql(as_of, levels)),
        )
    )
    return _read_only_program(copies)


# ---------------------------------------------------------------------------
# Pure folding of the aggregate rows
# ---------------------------------------------------------------------------


def _count(value: Any) -> int:
    if value is None or value == "":
        return 0
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"invalid aggregate count {value!r}")
    return int(number)


def _flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in {"t", "true", "1"}:
        return True
    if text in {"", "f", "false", "0"}:
        return False
    raise ValueError(f"invalid boolean {value!r}")


def _parse_iso_tz(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip())
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt


def _parse_iso_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def has_qualifying_card_freeze(
    as_of: Any,
    cards_status: Any,
    cards_frozen_at: Any,
) -> bool:
    """Return True iff card ratings carry a timezone-aware freeze timestamp <= as_of."""
    if str(cards_status or "") != "frozen_snapshot":
        return False
    as_of_dt = _parse_iso_tz(as_of)
    frozen_dt = _parse_iso_tz(cards_frozen_at)
    if as_of_dt is None or frozen_dt is None:
        return False
    return frozen_dt <= as_of_dt


@dataclass
class CardRatingsSnapshot:
    """Point-in-time snapshot of ``guess_card_ratings`` frozen at or before cutoff."""

    frozen_at: str
    excluded_access_levels: tuple[str, ...]
    rows: list[dict[str, Any]] = field(default_factory=list)
    schema: str = CARD_SNAPSHOT_SCHEMA

    def __post_init__(self) -> None:
        self.excluded_access_levels = tuple(sorted(set(self.excluded_access_levels)))

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "frozen_at": self.frozen_at,
            "excluded_access_levels": list(self.excluded_access_levels),
            "rows": [dict(r) for r in self.rows],
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> CardRatingsSnapshot:
        if data.get("schema") != CARD_SNAPSHOT_SCHEMA:
            raise ValueError(f"expected schema {CARD_SNAPSHOT_SCHEMA}")
        frozen_dt = _parse_iso_tz(data.get("frozen_at"))
        if frozen_dt is None:
            raise ValueError("card snapshot frozen_at must be a timezone-aware timestamp")
        levels = tuple(sorted(set(data["excluded_access_levels"])))
        _levels_literal(levels)
        return cls(
            frozen_at=_as_of_literal(frozen_dt),
            excluded_access_levels=levels,
            rows=[dict(r) for r in data.get("rows", [])],
        )


@dataclass
class BehavioralExport:
    """Per-market aggregate counts plus the excluded mass for each stream."""

    as_of: str
    excluded_access_levels: tuple[str, ...]
    cards: dict[str, dict[str, int]] = field(default_factory=dict)
    discover: dict[str, dict[str, int]] = field(default_factory=dict)
    arena_edges: list[dict[str, Any]] = field(default_factory=list)
    exclusions: dict[str, dict[str, int]] = field(default_factory=dict)
    cards_status: str = "withheld_unfrozen"
    cards_frozen_at: str | None = None
    schema: str = EXPORT_SCHEMA

    def __post_init__(self) -> None:
        self.excluded_access_levels = tuple(sorted(set(self.excluded_access_levels)))

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["excluded_access_levels"] = list(self.excluded_access_levels)
        return data

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> BehavioralExport:
        if data.get("schema") != EXPORT_SCHEMA:
            raise ValueError(f"expected schema {EXPORT_SCHEMA}")
        as_of_raw = data.get("as_of")
        if _parse_iso_tz(as_of_raw) is None:
            raise ValueError("as_of must be a timezone-aware timestamp")
        raw_cards = {str(k): dict(v) for k, v in data.get("cards", {}).items()}
        raw_status = str(data.get("cards_status", "withheld_unfrozen"))
        raw_frozen_at = (
            None if data.get("cards_frozen_at") is None else str(data["cards_frozen_at"])
        )
        exclusions = {k: dict(v) for k, v in data.get("exclusions", {}).items()}
        if has_qualifying_card_freeze(as_of_raw, raw_status, raw_frozen_at):
            cards = raw_cards
            cards_status = "frozen_snapshot"
            frozen_dt = _parse_iso_tz(raw_frozen_at)
            assert frozen_dt is not None
            cards_frozen_at: str | None = _as_of_literal(frozen_dt)
        elif raw_status == "frozen_snapshot":
            raise ValueError("frozen_snapshot requires timezone-aware cards_frozen_at <= as_of")
        else:
            withheld_votes = sum(
                max(0, _count(v.get("up")) + _count(v.get("down")))
                for v in raw_cards.values()
            )
            if withheld_votes > 0 or raw_cards:
                card_ex = dict(exclusions.get("cards", {}))
                card_ex["withheld_unfrozen_card_votes"] = (
                    int(card_ex.get("withheld_unfrozen_card_votes", 0)) + withheld_votes
                )
                exclusions["cards"] = card_ex
            cards = {}
            cards_status = "withheld_unfrozen"
            cards_frozen_at = None
        return cls(
            as_of=str(as_of_raw),
            excluded_access_levels=tuple(data["excluded_access_levels"]),
            cards=cards,
            discover={str(k): dict(v) for k, v in data.get("discover", {}).items()},
            arena_edges=[dict(e) for e in data.get("arena_edges", [])],
            exclusions=exclusions,
            cards_status=cards_status,
            cards_frozen_at=cards_frozen_at,
        )


def fold_card_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    as_of: datetime | None = None,
) -> tuple[dict[str, dict[str, int]], Counter]:
    """Subtract excluded accounts' votes, then sum per market id.

    When ``as_of`` is supplied, every row must prove ``day_pt`` is strictly
    before the PT date of ``as_of`` and ``updated_at`` is timezone-aware and
    strictly before ``as_of``; otherwise its votes are excluded as unverifiable.
    """
    if as_of is not None and as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    cutoff_day_pt = as_of.astimezone(PT_ZONE).date() if as_of is not None else None
    out: dict[str, dict[str, int]] = {}
    excluded: Counter = Counter()
    fields = ("up", "down", *DOWN_REASONS)
    for row in rows:
        card_id = str(row.get("card_id") or "")
        totals = {
            "up": _count(row.get("card_up")),
            "down": _count(row.get("card_down")),
            **{r: _count(row.get(f"down_{r}")) for r in DOWN_REASONS},
        }
        if as_of is not None:
            row_updated_at = _parse_iso_tz(row.get("updated_at"))
            row_day_pt = _parse_iso_date(row.get("day_pt"))
            if (
                row_updated_at is None
                or row_updated_at >= as_of
                or row_day_pt is None
                or row_day_pt >= cutoff_day_pt
            ):
                excluded["post_cutoff_or_unverifiable_card_votes"] += max(
                    0, totals["up"] + totals["down"]
                )
                continue
        graders = {
            "up": _count(row.get("grader_up")),
            "down": _count(row.get("grader_down")),
            **{r: _count(row.get(f"grader_down_{r}")) for r in DOWN_REASONS},
        }
        excluded["grader_votes"] += graders["up"] + graders["down"]
        market_id = str(row.get("market_id") or "").strip()
        if not _RODEO_CARD_RE.match(card_id) or not _MARKET_ID_RE.match(market_id):
            excluded["unmapped_card_votes"] += max(0, totals["up"] + totals["down"])
            continue
        kept = {k: max(0, totals[k] - graders[k]) for k in fields}
        bucket = out.setdefault(market_id, dict.fromkeys(fields, 0))
        for k in fields:
            bucket[k] += kept[k]
    return out, excluded


def fold_discover_rows(
    rows: Iterable[Mapping[str, Any]],
) -> tuple[dict[str, dict[str, int]], Counter]:
    """Keep only ``provenance = 'user'`` rows from non-excluded accounts."""
    out: dict[str, dict[str, int]] = {}
    excluded: Counter = Counter()
    fields = ("impressions", "detail_clicks", "dismiss_readers", "active_like_readers")
    for row in rows:
        market_id = str(row.get("market_id") or "").strip()
        counts = {k: _count(row.get(k)) for k in fields}
        mass = sum(counts.values()) + _count(row.get("excluded_like_events"))
        provenance = str(row.get("provenance") or "unknown")
        if not _MARKET_ID_RE.match(market_id):
            excluded["non_market_rows"] += mass
        elif provenance != "user":
            excluded[f"provenance_{provenance if provenance.isidentifier() else 'other'}"] += mass
        elif _flag(row.get("by_grader")):
            excluded["grader_rows"] += mass
        else:
            bucket = out.setdefault(market_id, dict.fromkeys(fields, 0))
            for k in fields:
                bucket[k] += counts[k]
    return out, excluded


def fold_arena_rows(
    rows: Iterable[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], Counter]:
    """Keep attributable, non-check, non-expert duels between two real markets."""
    weights: Counter = Counter()
    excluded: Counter = Counter()
    for row in rows:
        n = _count(row.get("n"))
        a, b = str(row.get("card_a") or "").strip(), str(row.get("card_b") or "").strip()
        verdict = str(row.get("verdict") or "").strip()
        if _flag(row.get("is_check")):
            excluded["attention_checks"] += n
        elif _flag(row.get("expert")) or _flag(row.get("by_grader")):
            excluded["grader_duels"] += n
        elif not _flag(row.get("has_player")):
            excluded["unattributed_duels"] += n
        elif not (_flag(row.get("a_is_market")) and _flag(row.get("b_is_market"))):
            excluded["non_market_cards"] += n
        elif verdict not in ARENA_VERDICTS or a == b:
            excluded["malformed_duels"] += n
        elif not (_MARKET_ID_RE.match(a) and _MARKET_ID_RE.match(b)):
            excluded["non_market_cards"] += n
        else:
            weights[(a, b, verdict)] += n
    edges = [
        {"item_a": a, "item_b": b, "outcome": verdict, "weight": n}
        for (a, b, verdict), n in sorted(weights.items())
        if n > 0
    ]
    return edges, excluded


def fold_export(
    card_rows: Iterable[Mapping[str, Any]],
    discover_rows: Iterable[Mapping[str, Any]],
    arena_rows: Iterable[Mapping[str, Any]],
    *,
    as_of: datetime,
    excluded_levels: Iterable[str] = DEFAULT_EXCLUDED_ACCESS_LEVELS,
    cards_frozen_at: datetime | None = None,
) -> BehavioralExport:
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    levels = tuple(sorted(set(excluded_levels)))
    _levels_literal(levels)
    if cards_frozen_at is None:
        cards: dict[str, dict[str, int]] = {}
        card_ex: Counter = Counter()
        withheld = sum(
            max(0, _count(r.get("card_up")) + _count(r.get("card_down")))
            for r in card_rows
        )
        if withheld:
            card_ex["withheld_unfrozen_card_votes"] = withheld
        cards_status = "withheld_unfrozen"
        frozen_literal: str | None = None
    else:
        if cards_frozen_at.tzinfo is None:
            raise ValueError("cards_frozen_at must be timezone-aware")
        if cards_frozen_at > as_of:
            raise ValueError("cards_frozen_at cannot be after as_of")
        cards, card_ex = fold_card_rows(card_rows, as_of=cards_frozen_at)
        cards_status = "frozen_snapshot"
        frozen_literal = _as_of_literal(cards_frozen_at)
    discover, disc_ex = fold_discover_rows(discover_rows)
    edges, arena_ex = fold_arena_rows(arena_rows)
    return BehavioralExport(
        as_of=_as_of_literal(as_of),
        excluded_access_levels=levels,
        cards=dict(sorted(cards.items())),
        discover=dict(sorted(discover.items())),
        arena_edges=edges,
        exclusions={
            "cards": dict(sorted(card_ex.items())),
            "discover": dict(sorted(disc_ex.items())),
            "arena": dict(sorted(arena_ex.items())),
        },
        cards_status=cards_status,
        cards_frozen_at=frozen_literal,
    )


def summarize(export: BehavioralExport) -> dict[str, Any]:
    """Aggregate-only receipt: counts, never market ids."""
    arena_markets = {e["item_a"] for e in export.arena_edges} | {
        e["item_b"] for e in export.arena_edges
    }
    return {
        "schema": export.schema,
        "as_of": export.as_of,
        "excluded_access_levels": list(export.excluded_access_levels),
        "cards_status": export.cards_status,
        "cards_frozen_at": export.cards_frozen_at,
        "card_markets": len(export.cards),
        "card_votes": sum(v["up"] + v["down"] for v in export.cards.values()),
        "discover_markets": len(export.discover),
        "discover_impressions": sum(v["impressions"] for v in export.discover.values()),
        "arena_markets": len(arena_markets),
        "arena_duels": sum(e["weight"] for e in export.arena_edges),
        "excluded": export.exclusions,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def run_freeze_cards(
    frozen_at: datetime, levels: tuple[str, ...], *, app: str
) -> CardRatingsSnapshot:
    if not shutil.which("heroku") or not shutil.which("psql"):
        raise RuntimeError("Install the Heroku CLI and the PostgreSQL client (psql) first.")
    clean_levels = tuple(sorted(set(levels)))
    _levels_literal(clean_levels)
    with tempfile.TemporaryDirectory(prefix="card-snapshot-") as tmp:
        work = Path(tmp)
        (work / "freeze_cards.sql").write_text(
            card_freeze_psql_program(frozen_at, clean_levels), encoding="utf-8"
        )
        result = subprocess.run(
            ["heroku", "pg:psql", "--app", app, "--file", "freeze_cards.sql"],
            cwd=work,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=600,
            check=False,
        )
        if result.returncode or not (work / CARD_FILE).exists():
            raise RuntimeError(f"read-only card snapshot failed (exit {result.returncode})")
        return CardRatingsSnapshot(
            frozen_at=_as_of_literal(frozen_at),
            excluded_access_levels=clean_levels,
            rows=_read_csv(work / CARD_FILE),
        )


def run_export(
    as_of: datetime,
    levels: tuple[str, ...],
    *,
    app: str,
    frozen_cards: CardRatingsSnapshot | None = None,
) -> BehavioralExport:
    if not shutil.which("heroku") or not shutil.which("psql"):
        raise RuntimeError("Install the Heroku CLI and the PostgreSQL client (psql) first.")
    clean_levels = tuple(sorted(set(levels)))
    _levels_literal(clean_levels)
    card_rows: list[dict[str, Any]] = []
    cards_frozen_at: datetime | None = None
    if frozen_cards is not None:
        if frozen_cards.excluded_access_levels != clean_levels:
            raise ValueError("frozen card snapshot excluded_access_levels do not match export")
        cards_frozen_at = _parse_iso_tz(frozen_cards.frozen_at)
        if cards_frozen_at is None or cards_frozen_at > as_of:
            raise ValueError("frozen card snapshot frozen_at must be <= as_of")
        card_rows = frozen_cards.rows
    with tempfile.TemporaryDirectory(prefix="behavioral-export-") as tmp:
        work = Path(tmp)
        (work / "read.sql").write_text(psql_program(as_of, clean_levels), encoding="utf-8")
        result = subprocess.run(
            ["heroku", "pg:psql", "--app", app, "--file", "read.sql"],
            cwd=work,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=600,
            check=False,
        )
        missing = [n for n in (DISCOVER_FILE, ARENA_FILE) if not (work / n).exists()]
        if result.returncode or missing:
            # The server's message can quote values; report the shape only.
            raise RuntimeError(
                f"read-only export failed (exit {result.returncode}, missing {missing})"
            )
        return fold_export(
            card_rows,
            _read_csv(work / DISCOVER_FILE),
            _read_csv(work / ARENA_FILE),
            as_of=as_of,
            excluded_levels=clean_levels,
            cards_frozen_at=cards_frozen_at,
        )


def _parse_as_of(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    if isinstance(value, datetime) and value.tzinfo is None:
        raise argparse.ArgumentTypeError("--as-of needs a timezone, e.g. 2026-12-01T00:00:00+00:00")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--as-of", type=_parse_as_of, required=True,
                        help="only feedback strictly before this instant (timezone required)")
    parser.add_argument("--out", type=Path, required=True,
                        help="private JSON output; never overwritten, never posted")
    parser.add_argument("--app", default="bainluck")
    parser.add_argument("--exclude-access-levels", default=",".join(DEFAULT_EXCLUDED_ACCESS_LEVELS))
    parser.add_argument("--frozen-cards", type=Path,
                        help="optional point-in-time CardRatingsSnapshot JSON frozen at <= --as-of")
    parser.add_argument("--freeze-cards-only", action="store_true",
                        help="write a point-in-time CardRatingsSnapshot JSON at --as-of and exit")
    parser.add_argument("--print-sql", action="store_true",
                        help="print the read-only program and exit without connecting")
    args = parser.parse_args(argv)
    levels = tuple(x.strip() for x in args.exclude_access_levels.split(",") if x.strip())
    if args.print_sql:
        program = (
            card_freeze_psql_program(args.as_of, levels)
            if args.freeze_cards_only
            else psql_program(args.as_of, levels)
        )
        print(program)
        return 0
    if args.as_of > datetime.now(UTC):
        parser.error("--as-of is in the future")
    if args.freeze_cards_only:
        snapshot = run_freeze_cards(args.as_of, levels, app=args.app)
        with args.out.open("x", encoding="utf-8") as handle:
            json.dump(snapshot.to_json(), handle, sort_keys=True)
        print(json.dumps({
            "schema": snapshot.schema,
            "frozen_at": snapshot.frozen_at,
            "excluded_access_levels": list(snapshot.excluded_access_levels),
            "card_bucket_rows": len(snapshot.rows),
        }, sort_keys=True))
        return 0
    frozen_cards = (
        CardRatingsSnapshot.from_json(json.loads(args.frozen_cards.read_text(encoding="utf-8")))
        if args.frozen_cards is not None
        else None
    )
    export = run_export(args.as_of, levels, app=args.app, frozen_cards=frozen_cards)
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(export.to_json(), handle, sort_keys=True)
    print(json.dumps(summarize(export), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "BehavioralExport",
    "CardRatingsSnapshot",
    "card_freeze_psql_program",
    "fold_export",
    "has_qualifying_card_freeze",
    "psql_program",
    "summarize",
]
