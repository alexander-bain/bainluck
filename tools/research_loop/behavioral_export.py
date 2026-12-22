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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EXPORT_SCHEMA = "behavioral_export_v1"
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


def card_sql(as_of: datetime, excluded_levels: Iterable[str]) -> str:
    ts, levels = _as_of_literal(as_of), _levels_literal(excluded_levels)
    reason_sums = ", ".join(
        f"sum(down_{r}) AS down_{r}" for r in DOWN_REASONS
    )
    grader_reasons = ", ".join(
        f"count(*) FILTER (WHERE v.vote = 'down' AND v.reason = '{r}') AS grader_down_{r}"
        for r in DOWN_REASONS
    )
    agg_cols = ", ".join(f"a.down_{r}" for r in DOWN_REASONS)
    grader_cols = ", ".join(f"g.grader_down_{r}" for r in DOWN_REASONS)
    return f"""
WITH agg AS (
  SELECT card_id, sum(card_up) AS card_up, sum(card_down) AS card_down, {reason_sums}
    FROM guess_card_ratings
   WHERE day_pt < (TIMESTAMPTZ '{ts}' AT TIME ZONE 'America/Los_Angeles')::date
   GROUP BY card_id
),
graded AS (
  SELECT v.card_id,
         count(*) FILTER (WHERE v.vote = 'up') AS grader_up,
         count(*) FILTER (WHERE v.vote = 'down') AS grader_down,
         {grader_reasons}
    FROM guess_card_user_ratings v
    JOIN users u ON u.id = v.user_id AND u.access_level IN ({levels})
   WHERE v.target = 'card'
     AND v.day_pt < (TIMESTAMPTZ '{ts}' AT TIME ZONE 'America/Los_Angeles')::date
   GROUP BY v.card_id
)
SELECT a.card_id, r.market_id, a.card_up, a.card_down, {agg_cols},
       g.grader_up, g.grader_down, {grader_cols}
  FROM agg a
  LEFT JOIN graded g ON g.card_id = a.card_id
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
         count(DISTINCT user_id) FILTER (WHERE action IN ('dismiss', 'unlike')) AS dismiss_readers
    FROM base
   GROUP BY item_id, provenance, by_grader
),
latest_like AS (
  SELECT DISTINCT ON (user_id, item_id) item_id, provenance, by_grader, action
    FROM base
   WHERE action IN ('like', 'like_undo') AND user_id IS NOT NULL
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
       COALESCE(l.active_like_readers, 0) AS active_like_readers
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


def psql_program(as_of: datetime, excluded_levels: Iterable[str]) -> str:
    levels = tuple(excluded_levels)
    copies = "".join(
        f"\\copy ({_one_line(sql)}) TO '{name}' WITH (FORMAT csv, HEADER true, NULL '')\n"
        for name, sql in (
            (CARD_FILE, card_sql(as_of, levels)),
            (DISCOVER_FILE, discover_sql(as_of, levels)),
            (ARENA_FILE, arena_sql(as_of, levels)),
        )
    )
    return (
        "\\set ON_ERROR_STOP on\n"
        "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
        "SET LOCAL lock_timeout = '3s';\n"
        "SET LOCAL statement_timeout = '120s';\n"
        "SET LOCAL TIME ZONE 'UTC';\n"
        f"{copies}"
        "ROLLBACK;\n"
    )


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


@dataclass
class BehavioralExport:
    """Per-market aggregate counts plus the excluded mass for each stream."""

    as_of: str
    excluded_access_levels: tuple[str, ...]
    cards: dict[str, dict[str, int]] = field(default_factory=dict)
    discover: dict[str, dict[str, int]] = field(default_factory=dict)
    arena_edges: list[dict[str, Any]] = field(default_factory=list)
    exclusions: dict[str, dict[str, int]] = field(default_factory=dict)
    schema: str = EXPORT_SCHEMA

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["excluded_access_levels"] = list(self.excluded_access_levels)
        return data

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> BehavioralExport:
        if data.get("schema") != EXPORT_SCHEMA:
            raise ValueError(f"expected schema {EXPORT_SCHEMA}")
        return cls(
            as_of=str(data["as_of"]),
            excluded_access_levels=tuple(data["excluded_access_levels"]),
            cards={str(k): dict(v) for k, v in data.get("cards", {}).items()},
            discover={str(k): dict(v) for k, v in data.get("discover", {}).items()},
            arena_edges=[dict(e) for e in data.get("arena_edges", [])],
            exclusions={k: dict(v) for k, v in data.get("exclusions", {}).items()},
        )


def fold_card_rows(rows: Iterable[Mapping[str, Any]]) -> tuple[dict[str, dict[str, int]], Counter]:
    """Subtract excluded accounts' votes, then sum per market id."""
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
        mass = sum(counts.values())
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
) -> BehavioralExport:
    levels = tuple(sorted(set(excluded_levels)))
    _levels_literal(levels)
    cards, card_ex = fold_card_rows(card_rows)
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


def run_export(as_of: datetime, levels: tuple[str, ...], *, app: str) -> BehavioralExport:
    if not shutil.which("heroku") or not shutil.which("psql"):
        raise RuntimeError("Install the Heroku CLI and the PostgreSQL client (psql) first.")
    with tempfile.TemporaryDirectory(prefix="behavioral-export-") as tmp:
        work = Path(tmp)
        (work / "read.sql").write_text(psql_program(as_of, levels), encoding="utf-8")
        result = subprocess.run(
            ["heroku", "pg:psql", "--app", app, "--file", "read.sql"],
            cwd=work,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=600,
            check=False,
        )
        missing = [n for n in (CARD_FILE, DISCOVER_FILE, ARENA_FILE) if not (work / n).exists()]
        if result.returncode or missing:
            # The server's message can quote values; report the shape only.
            raise RuntimeError(
                f"read-only export failed (exit {result.returncode}, missing {missing})"
            )
        return fold_export(
            _read_csv(work / CARD_FILE),
            _read_csv(work / DISCOVER_FILE),
            _read_csv(work / ARENA_FILE),
            as_of=as_of,
            excluded_levels=levels,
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
    parser.add_argument("--print-sql", action="store_true",
                        help="print the read-only program and exit without connecting")
    args = parser.parse_args(argv)
    levels = tuple(x.strip() for x in args.exclude_access_levels.split(",") if x.strip())
    if args.print_sql:
        print(psql_program(args.as_of, levels))
        return 0
    if args.as_of > datetime.now(UTC):
        parser.error("--as-of is in the future")
    export = run_export(args.as_of, levels, app=args.app)
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(export.to_json(), handle, sort_keys=True)
    print(json.dumps(summarize(export), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "BehavioralExport",
    "fold_export",
    "psql_program",
    "summarize",
]
