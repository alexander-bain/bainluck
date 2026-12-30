"""Source Intelligence endpoint — public, cached for 6 hours.

Analyzes cross-source probability disagreements for completed sports events
and determines which source was closest to the actual outcome.

Only considers "well-covered" events: those with 20+ snapshots from at
least 2 sources during live play. Events with thin coverage are excluded
entirely — if a Tier 1 event lacks dense multi-source data, that's a
pipeline bug to fix, not sparse data to analyze.

A source's live series must also be non-flat (STDDEV_POP >= FLAT_EPSILON) to
count as a live opinion: a dead/stuck feed (e.g. ESPN's frequently-flatlined
MLB win-prob line) is excluded so that both parties to every counted
divergence are actually alive (Queue #204 Item 2).
"""

import json
import logging
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes.admin_utils import _check_admin_secret
from app.services import get_db, get_db_rw
from app.services.anchor_channel import invalidate_scalar_anchor
from app.utils.match_receipts import (
    ACTOR_ADMIN_REPAIR,
    PHASE_ADMIN_REPAIR,
    record_link_losses,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_cache: dict = {"data": None, "timestamp": 0}
CACHE_TTL = 50 * 3600  # 215-B: the precompute is daily; one missed night still serves

# L2-129 / #206: the Measure page reads a PRECOMPUTED Redis snapshot (warmed every
# 6h by app.tasks.precompute_source_intelligence — the fair-fight pattern) so the 4
# heavy corpus queries never run on the request path in the common case. The stale
# key is the serve-stale fallback when a fresh (inline) build degrades.
_REDIS_KEY = "bainluck:source_intelligence"
_REDIS_STALE_KEY = "bainluck:source_intelligence:stale"
# 7-day stale window: long enough that a multi-cycle precompute outage still serves
# the last good snapshot rather than a blank page.
_REDIS_STALE_TTL = 7 * 86400

# Empty-fallback shapes for a query that times out / errors. Named so the route, the
# precompute task, and the guard test agree on exactly what "degraded" looks like.
_EMPTY_COVERAGE = {
    "total_events": 0, "multi_source_events": 0,
    "by_source_count": [], "by_sport": [],
}
_EMPTY_DISAGREEMENTS = {
    "total_comparisons": 0, "rate_5pp": 0, "rate_10pp": 0, "rate_20pp": 0,
    "by_sport": [], "pairwise": [],
}


def _is_degenerate_si(coverage, accuracy, disagreements, case_studies) -> bool:
    """True when a Source-Intelligence payload is entirely empty — the exact shape a
    timeout/exception produces via the empty fallbacks. Such a payload must NEVER be
    persisted (the L2-129 cache-poisoning bug: one empty build blanked the page for
    6h). A genuinely-empty DB is indistinguishable from a total timeout here, so we
    treat both the same: don't cache, retry next request, serve stale if present."""
    return (
        (coverage or {}).get("total_events", 0) == 0
        and not accuracy
        and (disagreements or {}).get("total_comparisons", 0) == 0
        and not case_studies
    )

_RECENCY = "e.commence_time > NOW() - INTERVAL '3 months'"

_BASE_FILTER = f"""
    e.status IN ('completed', 'closed')
    AND e.home_score IS NOT NULL AND e.away_score IS NOT NULL
    AND e.home_score != e.away_score
    AND {_RECENCY}
"""

# Minimum snapshots per source per event to consider the source "present".
# Below this threshold, the data is too thin to draw conclusions from.
MIN_SNAPS = 20

# Minimum in-game standard deviation for a source's live series to count as a
# LIVE opinion. A source whose win-prob line never moves (STDDEV_POP below this
# floor) across 20+ snapshots is a dead/stuck feed, not a live opinion — and a
# divergence measured against a dead line is not a disagreement (Queue #204
# Item 2). ESPN's MLB win-prob feed flatlines near zero on ~36% of games it
# covers (14-day census: 23/64 events sd<0.02, all stuck mean<0.10), while
# mlb/stat_model run avg_sd ~0.14 with ~0% flat. Excluding flat lines from the
# "rich source" bar means both parties to every counted divergence are alive.
# A real MLB game's win prob always moves more than 2pp over its course, so this
# floor only removes genuinely dead feeds, never legitimately steady games.
FLAT_EPSILON = 0.02

# CTE fragment: for each (event, source) pair, count live-game snapshots
# and take the closing probability. Only sources with >= MIN_SNAPS qualify.
# For Kalshi, excludes prop snapshots (spread, total, overtime, player stats,
# half winners) that were incorrectly written as game-winner probabilities.
_KALSHI_PROP_FILTER = """
    AND NOT (
        wp.source = 'kalshi'
        AND wp.game_state->>'market_name' IS NOT NULL
        AND (
            wp.game_state->>'market_name' ILIKE '%spread%'
            OR wp.game_state->>'market_name' ILIKE '%total%'
            OR wp.game_state->>'market_name' ILIKE '%overtime%'
            OR wp.game_state->>'market_name' ILIKE '%half winner%'
            OR wp.game_state->>'market_name' ILIKE '%half total%'
            OR wp.game_state->>'market_name' ILIKE '%half spread%'
            OR wp.game_state->>'market_name' ILIKE '% points%'
            OR wp.game_state->>'market_name' ILIKE '% rebounds%'
            OR wp.game_state->>'market_name' ILIKE '% assists%'
            OR wp.game_state->>'market_name' ILIKE '% steals%'
            OR wp.game_state->>'market_name' ILIKE '% blocks%'
            OR wp.game_state->>'market_name' ILIKE '%three pointer%'
            OR wp.game_state->>'market_name' ILIKE '%double double%'
            OR wp.game_state->>'market_name' ILIKE '%triple double%'
            OR wp.game_state->>'market_name' ILIKE '%leader%'
            OR wp.game_state->>'market_name' ILIKE '%strikeout%'
            OR wp.game_state->>'market_name' ILIKE '%home run%'
        )
    )
"""

_RICH_SOURCES_CTE = f"""
    rich_sources AS (
        SELECT
            wp.event_id,
            wp.source,
            COUNT(*) AS snap_count
        FROM win_prob_snapshots wp
        JOIN events e ON e.id = wp.event_id
        WHERE {_BASE_FILTER}
          AND wp.home_win_probability IS NOT NULL
          AND wp.home_win_probability > 0
          AND wp.home_win_probability < 1
          AND wp.captured_at >= e.commence_time
          AND wp.captured_at <= COALESCE(
              e.completed_at,
              e.commence_time + INTERVAL '4 hours'
          )
          {_KALSHI_PROP_FILTER}
        GROUP BY wp.event_id, wp.source
        HAVING COUNT(*) >= {MIN_SNAPS}
           AND STDDEV_POP(wp.home_win_probability) >= {FLAT_EPSILON}
    ),
    rich_events AS (
        SELECT event_id
        FROM rich_sources
        GROUP BY event_id
        HAVING COUNT(DISTINCT source) >= 2
    )
"""


# Shared CTE for betting closing lines.
# win_probability_sources->'betting' can be a plain float or a dict
# with a "value" key. Compute the probability once in a subquery,
# then filter in the outer query.
_BETTING_CTE = """
    betting_closing AS (
        SELECT event_id, home_win_probability
        FROM (
            SELECT re.event_id,
                CASE
                    WHEN jsonb_typeof(e.win_probability_sources->'betting') = 'number'
                    THEN (e.win_probability_sources->>'betting')::float
                    WHEN jsonb_typeof(e.win_probability_sources->'betting') = 'object'
                    THEN (e.win_probability_sources->'betting'->>'value')::float
                END AS home_win_probability
            FROM rich_events re
            JOIN events e ON e.id = re.event_id
            WHERE e.win_probability_sources->'betting' IS NOT NULL
        ) sub
        WHERE home_win_probability IS NOT NULL
          AND home_win_probability > 0
          AND home_win_probability < 1
    )
"""


async def _set_timeout(db: AsyncSession) -> None:
    await db.execute(text("SET LOCAL statement_timeout = '25s'"))


async def _query_coverage(db: AsyncSession) -> dict:
    """Query 1: Source coverage — events with rich multi-source data."""

    by_source_sql = text(f"""
        WITH {_RICH_SOURCES_CTE}
        SELECT
            s.key AS sport,
            COUNT(DISTINCT e.id) AS total,
            COUNT(DISTINCT e.id) FILTER (
                WHERE e.win_probability_sources->'betting' IS NOT NULL
            ) AS betting,
            COUNT(DISTINCT e.id) FILTER (WHERE rs.source = 'espn') AS espn,
            COUNT(DISTINCT e.id) FILTER (WHERE rs.source = 'stat_model') AS stat_model,
            COUNT(DISTINCT e.id) FILTER (WHERE rs.source = 'kalshi') AS kalshi,
            COUNT(DISTINCT e.id) FILTER (WHERE rs.source = 'polymarket') AS polymarket,
            COUNT(DISTINCT e.id) FILTER (WHERE rs.source = 'mlb') AS mlb
        FROM rich_events re
        JOIN events e ON e.id = re.event_id
        JOIN sports s ON s.id = e.sport_id
        LEFT JOIN rich_sources rs ON rs.event_id = e.id
        GROUP BY s.key
        ORDER BY COUNT(DISTINCT e.id) DESC
    """)

    overlap_sql = text(f"""
        WITH {_RICH_SOURCES_CTE}
        SELECT source_count AS sources, COUNT(*) AS events
        FROM (
            SELECT re.event_id,
                COUNT(DISTINCT rs.source)
                + CASE WHEN e.win_probability_sources->'betting' IS NOT NULL THEN 1 ELSE 0 END
                AS source_count
            FROM rich_events re
            JOIN events e ON e.id = re.event_id
            LEFT JOIN rich_sources rs ON rs.event_id = re.event_id
            GROUP BY re.event_id, e.win_probability_sources
        ) sub
        GROUP BY source_count
        ORDER BY source_count
    """)

    by_source_result = await db.execute(by_source_sql)
    overlap_result = await db.execute(overlap_sql)

    by_sport = []
    total_events = 0
    for r in by_source_result.all():
        total_events += r.total
        by_sport.append({
            "sport": r.sport, "total": r.total,
            "betting": r.betting, "espn": r.espn,
            "stat_model": r.stat_model, "kalshi": r.kalshi,
            "polymarket": r.polymarket, "mlb": r.mlb,
        })

    overlap = [{"sources": r.sources, "events": r.events}
               for r in overlap_result.all()]
    multi = sum(o["events"] for o in overlap if o["sources"] >= 2)

    return {
        "total_events": total_events,
        "multi_source_events": multi,
        "by_source_count": overlap,
        "by_sport": by_sport,
    }


async def _query_source_accuracy(db: AsyncSession) -> list:
    """Query 2: Per-source closing accuracy — only well-covered events."""

    sql = text(f"""
        WITH {_RICH_SOURCES_CTE},
        wp_closing AS (
            SELECT DISTINCT ON (wp.event_id, wp.source)
                wp.event_id, wp.source, wp.home_win_probability
            FROM win_prob_snapshots wp
            JOIN rich_sources rs
                ON rs.event_id = wp.event_id AND rs.source = wp.source
            JOIN rich_events re ON re.event_id = wp.event_id
            WHERE wp.home_win_probability IS NOT NULL
              AND wp.home_win_probability > 0
              AND wp.home_win_probability < 1
              {_KALSHI_PROP_FILTER}
            ORDER BY wp.event_id, wp.source, wp.captured_at DESC
        ),
        {_BETTING_CTE},
        all_closing AS (
            SELECT event_id, source, home_win_probability FROM wp_closing
            UNION ALL
            SELECT event_id, 'betting', home_win_probability FROM betting_closing
        )
        SELECT
            c.source,
            LEAST(FLOOR(c.home_win_probability * 10)::int, 9) AS idx,
            COUNT(*) AS n,
            AVG(c.home_win_probability::float) AS avg_prob,
            SUM(CASE WHEN e.home_score > e.away_score THEN 1 ELSE 0 END) AS winners,
            AVG(ABS(c.home_win_probability::float
                - CASE WHEN e.home_score > e.away_score THEN 1.0 ELSE 0.0 END)) AS mae,
            AVG((c.home_win_probability::float
                - CASE WHEN e.home_score > e.away_score THEN 1.0 ELSE 0.0 END)^2) AS brier,
            VARIANCE((c.home_win_probability::float
                - CASE WHEN e.home_score > e.away_score THEN 1.0 ELSE 0.0 END)^2) AS brier_var
        FROM all_closing c
        JOIN events e ON e.id = c.event_id
        GROUP BY c.source, idx
        ORDER BY c.source, idx
    """)

    result = await db.execute(sql)
    rows = result.all()

    import math

    sources: dict = {}
    for r in rows:
        src = r.source
        if src not in sources:
            sources[src] = {"source": src, "observations": 0,
                            "total_brier_num": 0.0, "total_mae_num": 0.0,
                            "sq_errs": [], "buckets": []}
        sources[src]["observations"] += r.n
        sources[src]["total_brier_num"] += float(r.brier) * r.n
        sources[src]["total_mae_num"] += float(r.mae) * r.n
        # Collect per-bucket variance for pooled CI
        if r.brier_var is not None and r.n > 1:
            sources[src]["sq_errs"].append((r.n, float(r.brier), float(r.brier_var)))
        sources[src]["buckets"].append({
            "idx": r.idx, "n": r.n,
            "avg_prob": round(float(r.avg_prob), 4),
            "actual": round(r.winners / r.n, 4) if r.n else 0,
        })

    out = []
    for s in sources.values():
        obs = s["observations"]
        brier = s["total_brier_num"] / obs if obs else 0
        # Pooled standard error: SE = sqrt(pooled_variance / n)
        # Pooled variance = weighted average of per-bucket variances
        pooled_var = 0.0
        total_n = 0
        for n, _mean, var in s["sq_errs"]:
            pooled_var += var * (n - 1)
            total_n += n - 1
        se = math.sqrt(pooled_var / total_n / obs) if total_n > 0 and obs > 0 else 0
        out.append({
            "source": s["source"],
            "observations": obs,
            "brier": round(brier, 4),
            "brier_ci": round(1.96 * se, 4),
            "mae": round(s["total_mae_num"] / obs, 4) if obs else 0,
            "buckets": s["buckets"],
        })
    return sorted(out, key=lambda x: x["brier"])


async def _query_disagreements(db: AsyncSession) -> dict:
    """Queries 3+4: Pairwise disagreement — only well-covered events."""

    sql = text(f"""
        WITH {_RICH_SOURCES_CTE},
        wp_closing AS (
            SELECT DISTINCT ON (wp.event_id, wp.source)
                wp.event_id, wp.source, wp.home_win_probability
            FROM win_prob_snapshots wp
            JOIN rich_sources rs
                ON rs.event_id = wp.event_id AND rs.source = wp.source
            JOIN rich_events re ON re.event_id = wp.event_id
            WHERE wp.home_win_probability IS NOT NULL
              AND wp.home_win_probability > 0
              AND wp.home_win_probability < 1
              {_KALSHI_PROP_FILTER}
            ORDER BY wp.event_id, wp.source, wp.captured_at DESC
        ),
        {_BETTING_CTE},
        closing AS (
            SELECT event_id, source, home_win_probability FROM wp_closing
            UNION ALL
            SELECT event_id, 'betting', home_win_probability FROM betting_closing
        ),
        pairs AS (
            SELECT
                c1.event_id,
                c1.source AS source_a,
                c2.source AS source_b,
                c1.home_win_probability AS prob_a,
                c2.home_win_probability AS prob_b,
                ABS(c1.home_win_probability - c2.home_win_probability) AS divergence
            FROM closing c1
            JOIN closing c2
                ON c1.event_id = c2.event_id
                AND c1.source < c2.source
        ),
        with_outcome AS (
            SELECT
                p.*,
                (e.home_score > e.away_score) AS home_won,
                s.key AS sport
            FROM pairs p
            JOIN events e ON e.id = p.event_id
            JOIN sports s ON s.id = e.sport_id
        )
        SELECT
            source_a, source_b, sport,
            COUNT(*) AS comparisons,
            COUNT(*) FILTER (WHERE divergence > 0.05) AS disagree_5pp,
            COUNT(*) FILTER (WHERE divergence > 0.10) AS disagree_10pp,
            COUNT(*) FILTER (WHERE divergence > 0.20) AS disagree_20pp,
            AVG(divergence) FILTER (WHERE divergence > 0.05) AS avg_divergence,
            SUM(CASE WHEN divergence > 0.05
                      AND ABS(prob_a - CASE WHEN home_won THEN 1.0 ELSE 0.0 END)
                        < ABS(prob_b - CASE WHEN home_won THEN 1.0 ELSE 0.0 END)
                 THEN 1 ELSE 0 END) AS a_closer,
            SUM(CASE WHEN divergence > 0.05
                      AND ABS(prob_b - CASE WHEN home_won THEN 1.0 ELSE 0.0 END)
                        < ABS(prob_a - CASE WHEN home_won THEN 1.0 ELSE 0.0 END)
                 THEN 1 ELSE 0 END) AS b_closer
        FROM with_outcome
        GROUP BY source_a, source_b, sport
        ORDER BY source_a, source_b, sport
    """)

    result = await db.execute(sql)
    rows = result.all()

    total_comparisons = 0
    total_5pp = 0
    total_10pp = 0
    total_20pp = 0

    sport_agg: dict = {}
    pairwise: dict = {}

    for r in rows:
        total_comparisons += r.comparisons
        total_5pp += r.disagree_5pp
        total_10pp += r.disagree_10pp
        total_20pp += r.disagree_20pp

        if r.sport not in sport_agg:
            sport_agg[r.sport] = {"sport": r.sport, "comparisons": 0, "disagree_5pp": 0}
        sport_agg[r.sport]["comparisons"] += r.comparisons
        sport_agg[r.sport]["disagree_5pp"] += r.disagree_5pp

        pair_key = f"{r.source_a}|{r.source_b}"
        if pair_key not in pairwise:
            pairwise[pair_key] = {
                "source_a": r.source_a, "source_b": r.source_b,
                "count": 0, "divergence_sum": 0.0,
                "a_closer": 0, "b_closer": 0,
                "by_phase": {}, "by_sport": {},
            }
        pw = pairwise[pair_key]
        pw["count"] += r.disagree_5pp
        if r.avg_divergence and r.disagree_5pp:
            pw["divergence_sum"] += float(r.avg_divergence) * r.disagree_5pp
        pw["a_closer"] += r.a_closer
        pw["b_closer"] += r.b_closer

        if r.sport not in pw["by_sport"]:
            pw["by_sport"][r.sport] = {"comparisons": 0, "a_closer": 0, "b_closer": 0}
        pw["by_sport"][r.sport]["comparisons"] += r.disagree_5pp
        pw["by_sport"][r.sport]["a_closer"] += r.a_closer
        pw["by_sport"][r.sport]["b_closer"] += r.b_closer

    pairwise_list = []
    for pw in pairwise.values():
        count = pw["count"]
        if count < 10:
            continue
        total_closer = pw["a_closer"] + pw["b_closer"]
        pairwise_list.append({
            "source_a": pw["source_a"],
            "source_b": pw["source_b"],
            "count": count,
            "avg_divergence": round(pw["divergence_sum"] / count, 4) if count else 0,
            "a_closer_pct": round(pw["a_closer"] / total_closer, 4) if total_closer else 0.5,
            "by_phase": {},
            "by_sport": {
                sport: {
                    "comparisons": v["comparisons"],
                    "a_closer_pct": round(
                        v["a_closer"] / (v["a_closer"] + v["b_closer"]), 4
                    ) if (v["a_closer"] + v["b_closer"]) else 0.5,
                }
                for sport, v in pw["by_sport"].items()
                if v["comparisons"] >= 10
            },
        })

    by_sport = []
    for s in sport_agg.values():
        if s["comparisons"] >= 20:
            by_sport.append({
                "sport": s["sport"],
                "comparisons": s["comparisons"],
                "rate_5pp": round(s["disagree_5pp"] / s["comparisons"], 4)
                if s["comparisons"] else 0,
            })
    by_sport.sort(key=lambda x: x["rate_5pp"], reverse=True)

    return {
        "total_comparisons": total_comparisons,
        "rate_5pp": round(total_5pp / total_comparisons, 4) if total_comparisons else 0,
        "rate_10pp": round(total_10pp / total_comparisons, 4) if total_comparisons else 0,
        "rate_20pp": round(total_20pp / total_comparisons, 4) if total_comparisons else 0,
        "by_sport": by_sport,
        "pairwise": sorted(pairwise_list,
                           key=lambda x: x["count"], reverse=True),
    }


async def _query_case_studies(db: AsyncSession) -> list:
    """Query 5: Top sustained disagreements from well-covered events.

    Uses median probability per source (robust to transient spikes).
    Only considers live-game snapshots with 20+ readings per source.
    """

    peak_sql = text(f"""
        WITH {_RICH_SOURCES_CTE},
        live_snaps AS (
            SELECT
                wp.event_id, wp.source, wp.home_win_probability
            FROM win_prob_snapshots wp
            JOIN rich_sources rs
                ON rs.event_id = wp.event_id AND rs.source = wp.source
            JOIN rich_events re ON re.event_id = wp.event_id
            JOIN events e ON e.id = wp.event_id
            WHERE wp.home_win_probability IS NOT NULL
              AND wp.home_win_probability > 0.05
              AND wp.home_win_probability < 0.95
              AND wp.captured_at >= e.commence_time
              AND wp.captured_at <= COALESCE(
                  e.completed_at,
                  e.commence_time + INTERVAL '4 hours'
              )
        ),
        source_medians AS (
            SELECT
                event_id, source,
                PERCENTILE_CONT(0.5) WITHIN GROUP (
                    ORDER BY home_win_probability
                ) AS median_prob,
                COUNT(*) AS snap_count
            FROM live_snaps
            GROUP BY event_id, source
        ),
        event_divergence AS (
            SELECT
                s1.event_id,
                MAX(ABS(s1.median_prob - s2.median_prob)) AS max_div,
                COUNT(DISTINCT s1.source) + COUNT(DISTINCT s2.source) AS pair_sources,
                MAX(LEAST(s1.snap_count, s2.snap_count)) AS min_pair_snaps
            FROM source_medians s1
            JOIN source_medians s2
                ON s1.event_id = s2.event_id
                AND s1.source < s2.source
            GROUP BY s1.event_id
            HAVING MAX(ABS(s1.median_prob - s2.median_prob)) > 0.05
        )
        SELECT
            ed.event_id,
            ed.max_div,
            ed.min_pair_snaps,
            e.home_team_name,
            e.away_team_name,
            s.key AS sport,
            e.home_score,
            e.away_score,
            e.commence_time,
            e.completed_at
        FROM event_divergence ed
        JOIN events e ON e.id = ed.event_id
        JOIN sports s ON s.id = e.sport_id
        ORDER BY ed.max_div DESC
        LIMIT 10
    """)

    peak_result = await db.execute(peak_sql)
    peaks = peak_result.all()

    case_studies = []
    for p in peaks:
        if len(case_studies) >= 5:
            break

        game_end = p.completed_at or (
            p.commence_time + timedelta(hours=4)
        ) if p.commence_time else None
        if not p.commence_time or not game_end:
            continue

        ts_sql = text(f"""
            SELECT source, captured_at, home_win_probability
            FROM win_prob_snapshots wp
            WHERE event_id = :eid
              AND home_win_probability IS NOT NULL
              AND captured_at >= :start
              AND captured_at <= :end
              {_KALSHI_PROP_FILTER}
            ORDER BY captured_at
        """)
        ts_result = await db.execute(ts_sql, {
            "eid": p.event_id,
            "start": p.commence_time,
            "end": game_end,
        })
        ts_rows = ts_result.all()

        series: dict = {}
        for tr in ts_rows:
            src = tr.source
            if src not in series:
                series[src] = []
            series[src].append({
                "t": tr.captured_at.isoformat(),
                "p": round(float(tr.home_win_probability), 4),
            })

        # Only keep sources with rich, non-oscillating data
        def _is_clean(pts: list) -> bool:
            if len(pts) < MIN_SNAPS:
                return False
            jumps = sum(1 for i in range(1, len(pts))
                        if abs(pts[i]["p"] - pts[i - 1]["p"]) > 0.15)
            return jumps <= len(pts) * 0.3
        series = {s: pts for s, pts in series.items() if _is_clean(pts)}
        if len(series) < 2:
            continue

        case_studies.append({
            "event_id": p.event_id,
            "home_team": p.home_team_name,
            "away_team": p.away_team_name,
            "sport": p.sport,
            "score": f"{p.home_score}-{p.away_score}",
            "home_won": p.home_score > p.away_score,
            "max_divergence": round(float(p.max_div), 4),
            "date": p.commence_time.isoformat() if p.commence_time else None,
            "series": series,
        })

    return case_studies


@router.get("/source-intelligence/linked-markets")
async def linked_markets_audit(
    event_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Show all prediction markets linked to a given event.

    Returns market names, sources, tickers, tiers, and outcome data so
    we can verify whether the right markets are linked.
    """
    sql = text("""
        SELECT
            fm.id, fm.name, fm.source, fm.external_id, fm.market_tier,
            fm.category, fm.market_type, fm.group_id, fm.status,
            fm.commence_time::text AS fm_commence,
            e.home_team_name, e.away_team_name, e.commence_time::text AS ev_commence
        FROM futures_markets fm
        JOIN events e ON e.id = fm.event_id
        WHERE fm.event_id = :eid
        ORDER BY fm.source, fm.name
    """)
    result = await db.execute(sql, {"eid": event_id})
    markets = []
    for r in result.all():
        # Get outcomes for this market
        out_sql = text("""
            SELECT name, current_probability, opening_probability, is_winner
            FROM futures_outcomes
            WHERE market_id = :mid
            ORDER BY rank
        """)
        out_result = await db.execute(out_sql, {"mid": r.id})
        outcomes = [{
            "name": o.name,
            "prob": round(float(o.current_probability), 4) if o.current_probability else None,
            "opening": round(float(o.opening_probability), 4) if o.opening_probability else None,
        } for o in out_result.all()]

        markets.append({
            "id": r.id, "name": r.name, "source": r.source,
            "external_id": r.external_id, "tier": r.market_tier,
            "category": r.category, "market_type": r.market_type,
            "group_id": r.group_id, "status": r.status,
            "market_commence": r.fm_commence,
            "outcomes": outcomes,
        })

    # Also get the distinct market_name values from win_prob_snapshots
    gs_sql = text("""
        SELECT DISTINCT source, game_state->>'market_name' AS market_name,
            game_state->>'market_id' AS market_id
        FROM win_prob_snapshots
        WHERE event_id = :eid
          AND source IN ('kalshi', 'polymarket')
          AND game_state IS NOT NULL
    """)
    gs_result = await db.execute(gs_sql, {"eid": event_id})
    snapshot_sources = [{"source": r.source, "market_name": r.market_name,
                         "market_id": r.market_id} for r in gs_result.all()]

    return {
        "event_id": event_id,
        "linked_markets": markets,
        "snapshot_market_sources": snapshot_sources,
    }


@router.get("/source-intelligence/prop-snapshot-audit")
async def prop_snapshot_audit(db: AsyncSession = Depends(get_db)):
    """Find win_prob_snapshots written from non-moneyline Kalshi markets.

    These snapshots have prop/spread/total/overtime probabilities stored
    as if they were game-winner probabilities. Returns the scope of the
    problem and which events are affected.
    """
    await _set_timeout(db)

    # Find distinct market_name values from Kalshi snapshots
    market_names_sql = text("""
        SELECT
            game_state->>'market_name' AS market_name,
            COUNT(*) AS snap_count,
            COUNT(DISTINCT event_id) AS event_count
        FROM win_prob_snapshots
        WHERE source = 'kalshi'
          AND game_state->>'market_name' IS NOT NULL
        GROUP BY game_state->>'market_name'
        ORDER BY COUNT(*) DESC
    """)
    result = await db.execute(market_names_sql)
    rows = result.all()

    # Classify each market name as moneyline or prop
    moneyline_keywords = {"moneyline", "win", "game"}
    prop_indicators = {
        "spread", "total", "overtime", "points", "rebounds", "assists",
        "steals", "blocks", "three pointer", "double double", "triple double",
        "first half", "second half", "1h", "2h", "leader", "strikeout",
        "home run", "o/u", "over", "under",
    }

    moneyline_snaps = 0
    moneyline_events = 0
    prop_snaps = 0
    prop_events = 0
    prop_markets = []

    for r in rows:
        name = (r.market_name or "").lower()
        is_prop = any(kw in name for kw in prop_indicators)

        if is_prop:
            prop_snaps += r.snap_count
            prop_events += r.event_count
            prop_markets.append({
                "market_name": r.market_name,
                "snapshots": r.snap_count,
                "events": r.event_count,
            })
        else:
            moneyline_snaps += r.snap_count
            moneyline_events += r.event_count

    # Also check snapshots with no game_state (older writes)
    no_gs_sql = text("""
        SELECT COUNT(*) AS snap_count, COUNT(DISTINCT event_id) AS event_count
        FROM win_prob_snapshots
        WHERE source = 'kalshi'
          AND (game_state IS NULL OR game_state->>'market_name' IS NULL)
    """)
    no_gs_result = await db.execute(no_gs_sql)
    no_gs = no_gs_result.one()

    return {
        "moneyline_snapshots": moneyline_snaps,
        "moneyline_events": moneyline_events,
        "prop_snapshots": prop_snaps,
        "prop_events": prop_events,
        "no_game_state_snapshots": no_gs.snap_count,
        "no_game_state_events": no_gs.event_count,
        "prop_market_types": prop_markets[:20],
    }


@router.get("/source-intelligence/date-mismatch-audit")
async def date_mismatch_audit(db: AsyncSession = Depends(get_db)):
    """Find markets linked to events with mismatched game dates.

    For Kalshi markets, the ticker encodes the game date. If the ticker
    date doesn't match the event's commence_time (±36h), the market is
    linked to the wrong event — likely a different game in the same series.
    """
    await _set_timeout(db)

    sql = text("""
        SELECT
            fm.id AS market_id,
            fm.name AS market_name,
            fm.source,
            fm.external_id,
            fm.event_id,
            fm.commence_time AS market_commence,
            e.commence_time AS event_commence,
            e.home_team_name,
            e.away_team_name,
            s.key AS sport
        FROM futures_markets fm
        JOIN events e ON e.id = fm.event_id
        JOIN sports s ON s.id = e.sport_id
        WHERE fm.source = 'kalshi'
          AND fm.external_id IS NOT NULL
          AND fm.event_id IS NOT NULL
          AND e.commence_time IS NOT NULL
        ORDER BY e.commence_time DESC
    """)
    result = await db.execute(sql)
    rows = result.all()

    from app.utils.prediction_market_matching import extract_game_date_from_ticker

    mismatches = []
    checked = 0
    for r in rows:
        ticker_date = extract_game_date_from_ticker(r.external_id)
        if not ticker_date:
            continue
        checked += 1

        event_date = r.event_commence
        if event_date.tzinfo is None:
            from datetime import timezone as tz
            event_date = event_date.replace(tzinfo=tz.utc)
        if ticker_date.tzinfo is None:
            from datetime import timezone as tz
            ticker_date = ticker_date.replace(tzinfo=tz.utc)

        diff_hours = abs((ticker_date - event_date).total_seconds()) / 3600
        has_time = ticker_date.hour != 0 or ticker_date.minute != 0
        max_hours = 4 if has_time else 18
        if diff_hours > max_hours:
            mismatches.append({
                "market_id": r.market_id,
                "market_name": r.market_name,
                "external_id": r.external_id,
                "event_id": r.event_id,
                "event_teams": f"{r.away_team_name} @ {r.home_team_name}",
                "sport": r.sport,
                "ticker_date": ticker_date.isoformat(),
                "event_date": event_date.isoformat(),
                "diff_hours": round(diff_hours, 1),
            })

    return {
        "markets_checked": checked,
        "date_mismatches": len(mismatches),
        "mismatches": mismatches[:100],
    }


@router.post("/source-intelligence/fix-date-mismatches")
async def fix_date_mismatches(
    request: Request,
    secret: str = "",
    dry_run: bool = True,
    db: AsyncSession = Depends(get_db_rw),
):
    """Unlink Kalshi markets whose ticker date doesn't match the event date.

    These are markets from a different game (same teams, different date)
    that got linked to the wrong event. Unlinking (event_id = NULL) lets
    Phase 1 re-match them to the correct event on the next run.

    Pass ?dry_run=false to execute, with the admin token in the Authorization header.
    """
    _check_admin_secret(secret, request=request)

    await _set_timeout(db)

    from app.utils.prediction_market_matching import extract_game_date_from_ticker

    sql = text("""
        SELECT fm.id, fm.source, fm.name, fm.external_id, fm.event_id,
               e.commence_time AS event_commence
        FROM futures_markets fm
        JOIN events e ON e.id = fm.event_id
        WHERE fm.source = 'kalshi'
          AND fm.external_id IS NOT NULL
          AND fm.event_id IS NOT NULL
          AND e.commence_time IS NOT NULL
    """)
    result = await db.execute(sql)
    rows = result.all()

    unlinked = 0
    checked = 0
    by_sport_prefix: dict[str, int] = {}
    ids_to_unlink: list[int] = []
    # The markets about to lose their link, each carrying the event it is
    # coming OFF — collected here because the UPDATE below destroys that id and
    # this sweep scatters across hundreds of different events (LINKLOSS-03).
    losing_markets: list[dict] = []

    for r in rows:
        ticker_date = extract_game_date_from_ticker(r.external_id)
        if not ticker_date:
            continue
        checked += 1

        event_date = r.event_commence
        if event_date.tzinfo is None:
            event_date = event_date.replace(tzinfo=timezone.utc)
        if ticker_date.tzinfo is None:
            ticker_date = ticker_date.replace(tzinfo=timezone.utc)

        diff_hours = abs((ticker_date - event_date).total_seconds()) / 3600
        has_time = ticker_date.hour != 0 or ticker_date.minute != 0
        max_hours = 4 if has_time else 18
        if diff_hours > max_hours:
            prefix = r.external_id.lower().split("-")[0] if "-" in r.external_id else "unknown"
            by_sport_prefix[prefix] = by_sport_prefix.get(prefix, 0) + 1
            unlinked += 1
            ids_to_unlink.append(r.id)
            losing_markets.append({
                "id": r.id, "source": r.source, "external_id": r.external_id,
                "name": r.name, "event_id": r.event_id,
            })

    receipted = 0
    if not dry_run and ids_to_unlink:
        # Batch unlink in chunks of 1000
        for i in range(0, len(ids_to_unlink), 1000):
            chunk = ids_to_unlink[i:i + 1000]
            await db.execute(text("""
                UPDATE futures_markets SET event_id = NULL
                WHERE id = ANY(:ids)
            """), {"ids": chunk})
        await db.commit()

        # After the commit, on its own session, never fatal. Without this the
        # sweep can take a price off hundreds of cards and leave the link-loss
        # census reporting nothing at all (CERT-791).
        receipted = await record_link_losses(
            losing_markets, actor=ACTOR_ADMIN_REPAIR, phase=PHASE_ADMIN_REPAIR,
        )

    return {
        "dry_run": dry_run,
        "markets_checked": checked,
        "markets_unlinked": unlinked,
        "link_change_receipts": receipted,
        "by_ticker_prefix": dict(sorted(by_sport_prefix.items(),
                                        key=lambda x: -x[1])[:30]),
    }


@router.post("/source-intelligence/cleanup-orphaned-snapshots")
async def cleanup_orphaned_snapshots(
    request: Request,
    secret: str = "",
    dry_run: bool = True,
    db: AsyncSession = Depends(get_db_rw),
):
    """Delete win_prob_snapshots written by markets that are no longer linked.

    When we unlink a market (set event_id = NULL) because it was linked
    to the wrong event, the snapshots it already wrote remain in
    win_prob_snapshots pointing at the old event. These orphaned snapshots
    have the wrong game's probability data and contaminate the time-series.

    This endpoint finds snapshots where game_state->>'market_id' references
    a futures_market that currently has event_id = NULL (unlinked), and
    deletes them.
    """
    _check_admin_secret(secret, request=request)

    await _set_timeout(db)

    # Count orphaned snapshots — two types:
    # 1. Fully orphaned: no linked market of that source on the event
    # 2. Mixed orphaned: some linked markets remain, but snapshots exist
    #    from specific unlinked market IDs
    count_sql = text("""
        WITH fully_orphaned AS (
            SELECT wp.source, COUNT(*) AS n, COUNT(DISTINCT wp.event_id) AS e
            FROM win_prob_snapshots wp
            WHERE wp.source IN ('kalshi', 'polymarket')
              AND NOT EXISTS (
                  SELECT 1 FROM futures_markets fm
                  WHERE fm.event_id = wp.event_id AND fm.source = wp.source
              )
            GROUP BY wp.source
        ),
        mixed_orphaned AS (
            SELECT wp.source, COUNT(*) AS n, COUNT(DISTINCT wp.event_id) AS e
            FROM win_prob_snapshots wp
            WHERE wp.source IN ('kalshi', 'polymarket')
              AND wp.game_state->>'market_id' IS NOT NULL
              AND EXISTS (
                  SELECT 1 FROM futures_markets fm
                  WHERE fm.id = (wp.game_state->>'market_id')::int
                    AND fm.event_id IS NULL
              )
            GROUP BY wp.source
        )
        SELECT
            COALESCE(f.source, m.source) AS source,
            COALESCE(f.n, 0) + COALESCE(m.n, 0) AS snap_count,
            GREATEST(COALESCE(f.e, 0), COALESCE(m.e, 0)) AS event_count
        FROM fully_orphaned f
        FULL OUTER JOIN mixed_orphaned m ON f.source = m.source
    """)
    count_result = await db.execute(count_sql)
    counts = count_result.all()

    result = {
        "dry_run": dry_run,
        "by_source": {r.source: {"snapshots": r.snap_count, "events": r.event_count}
                      for r in counts},
        "total_snapshots": sum(r.snap_count for r in counts),
        "total_events": sum(r.event_count for r in counts),
    }

    if not dry_run and result["total_snapshots"] > 0:
        # Phase 1: Fully orphaned — events with no remaining linked market
        orphan_events_sql = text("""
            SELECT DISTINCT wp.event_id, wp.source
            FROM win_prob_snapshots wp
            WHERE wp.source IN ('kalshi', 'polymarket')
              AND NOT EXISTS (
                  SELECT 1 FROM futures_markets fm
                  WHERE fm.event_id = wp.event_id
                    AND fm.source = wp.source
              )
        """)
        orphan_result = await db.execute(orphan_events_sql)
        orphan_pairs = orphan_result.all()

        deleted_total = 0
        for event_id, source in orphan_pairs:
            del_result = await db.execute(text("""
                DELETE FROM win_prob_snapshots
                WHERE event_id = :eid AND source = :src
            """), {"eid": event_id, "src": source})
            deleted_total += del_result.rowcount
        if orphan_pairs:
            from app.services.finished_event_history import invalidate_finished_event_history
            await invalidate_finished_event_history(db, {eid for eid, _ in orphan_pairs})
        await db.commit()

        # Phase 2: Partially orphaned — events that still have a linked
        # market but ALSO have snapshots from unlinked markets. For each
        # such event, delete snapshots whose market_id is no longer linked.
        # This is slower (JSONB scan per event) but the set is small.
        mixed_sql = text("""
            SELECT DISTINCT wp.event_id, wp.source
            FROM win_prob_snapshots wp
            WHERE wp.source IN ('kalshi', 'polymarket')
              AND wp.game_state->>'market_id' IS NOT NULL
              AND EXISTS (
                  SELECT 1 FROM futures_markets fm
                  WHERE fm.event_id = wp.event_id AND fm.source = wp.source
              )
              AND EXISTS (
                  SELECT 1 FROM futures_markets fm2
                  WHERE fm2.id = (wp.game_state->>'market_id')::int
                    AND fm2.event_id IS NULL
              )
            LIMIT 500
        """)
        mixed_result = await db.execute(mixed_sql)
        mixed_pairs = mixed_result.all()

        for event_id, source in mixed_pairs:
            del_result = await db.execute(text("""
                DELETE FROM win_prob_snapshots
                WHERE event_id = :eid AND source = :src
                  AND game_state->>'market_id' IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM futures_markets fm
                      WHERE fm.id = (game_state->>'market_id')::int
                        AND fm.event_id = :eid
                  )
            """), {"eid": event_id, "src": source})
            deleted_total += del_result.rowcount
        if mixed_pairs:
            from app.services.finished_event_history import invalidate_finished_event_history
            await invalidate_finished_event_history(db, {eid for eid, _ in mixed_pairs})
        await db.commit()

        result["actually_deleted"] = deleted_total
        result["fully_orphaned_pairs"] = len(orphan_pairs)
        result["mixed_orphan_pairs"] = len(mixed_pairs)

    return result


@router.get("/source-intelligence/oscillation-audit")
async def oscillation_audit(db: AsyncSession = Depends(get_db)):
    """Find ALL events with stat_model oscillation — reverse matching eval.

    Returns every event where stat_model stddev > 0.25, with game_state
    data showing what scores were fed, so we can trace bad ESPN matches.
    """
    await _set_timeout(db)

    # Find all oscillating events (no time limit — full history)
    osc_sql = text("""
        SELECT
            wp.event_id,
            e.home_team_name,
            e.away_team_name,
            s.key AS sport,
            e.espn_id,
            e.home_score,
            e.away_score,
            e.commence_time::text,
            COUNT(*) AS snap_count,
            ROUND(STDDEV(wp.home_win_probability::float)::numeric, 4) AS std_dev,
            ROUND(MIN(wp.home_win_probability::float)::numeric, 4) AS min_prob,
            ROUND(MAX(wp.home_win_probability::float)::numeric, 4) AS max_prob
        FROM win_prob_snapshots wp
        JOIN events e ON e.id = wp.event_id
        JOIN sports s ON s.id = e.sport_id
        WHERE wp.source = 'stat_model'
          AND e.status IN ('completed', 'closed')
          AND wp.captured_at >= e.commence_time
          AND wp.home_win_probability IS NOT NULL
        GROUP BY wp.event_id, e.home_team_name, e.away_team_name, s.key,
                 e.espn_id, e.home_score, e.away_score, e.commence_time
        HAVING STDDEV(wp.home_win_probability::float) > 0.25
           AND COUNT(*) >= 10
        ORDER BY STDDEV(wp.home_win_probability::float) DESC
    """)
    result = await db.execute(osc_sql)
    rows = result.all()

    events = []
    for r in rows:
        # For each event, get a sample of game_state to show score progression
        gs_sql = text("""
            SELECT
                home_win_probability::float,
                game_state->>'home_score' AS gs_home,
                game_state->>'away_score' AS gs_away,
                game_state->>'clock' AS gs_clock,
                game_state->>'period' AS gs_period,
                game_state->>'time_source' AS gs_time_src
            FROM win_prob_snapshots
            WHERE event_id = :eid AND source = 'stat_model'
              AND game_state IS NOT NULL
            ORDER BY captured_at
        """)
        gs_result = await db.execute(gs_sql, {"eid": r.event_id})
        gs_rows = gs_result.all()

        # Detect score-backwards jumps
        prev_h, prev_a = None, None
        backwards = 0
        distinct_score_pairs = set()
        for gr in gs_rows:
            h, a = gr.gs_home, gr.gs_away
            if h is not None and a is not None:
                distinct_score_pairs.add((h, a))
                if prev_h is not None:
                    if int(h) < int(prev_h) or int(a) < int(prev_a):
                        backwards += 1
                prev_h, prev_a = h, a

        events.append({
            "event_id": r.event_id,
            "home_team": r.home_team_name,
            "away_team": r.away_team_name,
            "sport": r.sport,
            "espn_id": r.espn_id,
            "final_score": f"{r.home_score}-{r.away_score}",
            "date": r.commence_time[:10] if r.commence_time else None,
            "snap_count": r.snap_count,
            "std_dev": float(r.std_dev),
            "range": [float(r.min_prob), float(r.max_prob)],
            "score_backwards_jumps": backwards,
            "distinct_score_pairs": len(distinct_score_pairs),
            "sample_states": [
                {
                    "prob": round(gr[0], 3),
                    "score": f"{gr.gs_home}-{gr.gs_away}",
                    "clock": gr.gs_clock,
                    "period": gr.gs_period,
                    "time_src": gr.gs_time_src,
                }
                for gr in gs_rows[:8]
            ],
        })

    # Summary stats
    null_espn = sum(1 for e in events if e["espn_id"] is None)
    has_backwards = sum(1 for e in events if e["score_backwards_jumps"] > 0)
    sports = {}
    for e in events:
        sports[e["sport"]] = sports.get(e["sport"], 0) + 1

    return {
        "total_oscillating": len(events),
        "espn_id_null": null_espn,
        "espn_id_set": len(events) - null_espn,
        "with_score_backwards": has_backwards,
        "by_sport": sports,
        "events": events,
    }


@router.post("/source-intelligence/cleanup-oscillation")
async def cleanup_oscillation(
    request: Request,
    secret: str = "",
    dry_run: bool = True,
    db: AsyncSession = Depends(get_db_rw),
):
    """Delete contaminated stat_model/espn snapshots and fix ESPN ID collisions.

    Pass ?dry_run=false to execute, with the admin token in the Authorization header.
    Default is dry_run=true (report only).
    """
    _check_admin_secret(secret, request=request)

    await _set_timeout(db)

    results: dict = {
        "dry_run": dry_run,
        "oscillating_events": 0,
        "snapshots_deleted": 0,
        "espn_ids_cleared": 0,
        "espn_id_collisions_fixed": 0,
        #: Anchor rows deleted because the column they were copied from was
        #: cleared here. Reported rather than assumed — zero is the normal
        #: reading, and a silent zero looks the same as a step that never ran.
        "espn_anchors_invalidated": 0,
        "wps_cleaned": 0,
        "details": [],
    }

    # Step 1: Find all oscillating events (stat_model stddev > 0.25, 10+ snaps)
    osc_sql = text("""
        SELECT wp.event_id, STDDEV(wp.home_win_probability::float) AS sd
        FROM win_prob_snapshots wp
        JOIN events e ON e.id = wp.event_id
        WHERE wp.source = 'stat_model'
          AND e.status IN ('completed', 'closed')
          AND wp.captured_at >= e.commence_time
          AND wp.home_win_probability IS NOT NULL
        GROUP BY wp.event_id
        HAVING STDDEV(wp.home_win_probability::float) > 0.25
           AND COUNT(*) >= 10
    """)
    osc_result = await db.execute(osc_sql)
    osc_event_ids = [r.event_id for r in osc_result.all()]
    results["oscillating_events"] = len(osc_event_ids)

    if osc_event_ids:
        # Step 2: Delete stat_model and espn snapshots for these events
        count_sql = text("""
            SELECT COUNT(*) FROM win_prob_snapshots
            WHERE event_id = ANY(:ids)
              AND source IN ('stat_model', 'espn')
        """)
        count_result = await db.execute(count_sql, {"ids": osc_event_ids})
        snap_count = count_result.scalar()
        results["snapshots_deleted"] = snap_count

        if not dry_run:
            await db.execute(text("""
                DELETE FROM win_prob_snapshots
                WHERE event_id = ANY(:ids)
                  AND source IN ('stat_model', 'espn')
            """), {"ids": osc_event_ids})
            from app.services.finished_event_history import invalidate_finished_event_history
            await invalidate_finished_event_history(db, osc_event_ids)

        # Step 3: Clean stat_model/espn from win_probability_sources JSONB
        wps_sql = text("""
            SELECT id, win_probability_sources FROM events
            WHERE id = ANY(:ids)
              AND win_probability_sources IS NOT NULL
        """)
        wps_result = await db.execute(wps_sql, {"ids": osc_event_ids})
        wps_cleaned = 0
        for row in wps_result.all():
            wps = dict(row.win_probability_sources or {})
            changed = False
            for key in ("stat_model", "espn"):
                if key in wps:
                    del wps[key]
                    changed = True
            if changed:
                wps_cleaned += 1
                if not dry_run:
                    await db.execute(text("""
                        UPDATE events SET win_probability_sources = :wps
                        WHERE id = :eid
                    """), {"wps": json.dumps(wps), "eid": row.id})
        results["wps_cleaned"] = wps_cleaned

    # Step 4: Fix ESPN ID collisions — find espn_ids assigned to 2+ events
    collision_sql = text("""
        SELECT espn_id, COUNT(*) AS cnt,
               ARRAY_AGG(id ORDER BY id) AS event_ids
        FROM events
        WHERE espn_id IS NOT NULL
          AND status IN ('completed', 'closed', 'live', 'scheduled')
        GROUP BY espn_id
        HAVING COUNT(*) > 1
    """)
    collision_result = await db.execute(collision_sql)
    collisions = collision_result.all()

    for row in collisions:
        espn_id, cnt, event_ids_list = row.espn_id, row.cnt, row.event_ids
        results["espn_id_collisions_fixed"] += 1
        results["espn_ids_cleared"] += cnt

        results["details"].append({
            "espn_id": espn_id,
            "event_ids": event_ids_list,
            "action": "cleared espn_id on all — will re-match correctly",
        })

        if not dry_run:
            await db.execute(text("""
                UPDATE events SET espn_id = NULL
                WHERE espn_id = :eid
            """), {"eid": espn_id})
            # CERT-410 [P1]. An `espn:<espn_id> -> event` anchor was copied from
            # the column we have just cleared on every holder. Left behind, it
            # keeps resolving and keeps absorbing — an incoming claim carrying
            # this id would land on a row that no longer has any claim to it,
            # which is precisely the collision this sweep exists to undo.
            # Unscoped by event on purpose: after the UPDATE above NO event
            # holds this id, so there is no holder left to corroborate against.
            results["espn_anchors_invalidated"] += await invalidate_scalar_anchor(
                db, source="espn", source_id=espn_id
            )

    if not dry_run:
        await db.commit()

    return results


def _fair_fight_cache_is_current(payload) -> bool:
    """Queue #263 Item 3 — legacy/malformed fair-fight cache containment.

    A cached fair-fight payload may ONLY be served when it satisfies the current
    population/schema contract established by the #262/#263 containment:

      * it carries the CURRENT ``population_version`` (a q262-or-earlier payload
        predates this contract and must be treated as stale until the task rewrites
        the key),
      * the top-level comparison is UNAVAILABLE (``comparison_available`` is exactly
        ``False`` — the winner claim is withheld until the comparison is one-question-
        to-one-question with the headline metric), and
      * NO pair leaks winner grammar (``winner`` / ``advantage_pp`` / ``shared_markets``).

    Any other shape — a legacy winner payload, a version mismatch, or corrupt data —
    FAILS CLOSED (returns False) so the route degrades to "computing" rather than
    serving a source ranking the containment deliberately removed. Read-only.
    """
    from app.tasks.precompute_calibration import CALIBRATION_POPULATION_VERSION

    if not isinstance(payload, dict):
        return False
    if payload.get("population_version") != CALIBRATION_POPULATION_VERSION:
        return False
    if payload.get("comparison_available") is not False:
        return False
    pairs = payload.get("pairs")
    if not isinstance(pairs, list):
        return False
    _banned = ("winner", "advantage_pp", "shared_markets")
    for pair in pairs:
        if not isinstance(pair, dict):
            return False
        if any(key in pair for key in _banned):
            return False
    return True


@router.get("/source-intelligence/fair-fight")
async def fair_fight_comparison(
    db: AsyncSession = Depends(get_db),
):
    """Paired accuracy comparison controlling for market difficulty.

    For each pair of sources, finds markets they BOTH cover and computes
    MCE on only those shared markets. This eliminates the selection bias
    where a source that only covers easy markets looks artificially accurate.

    Precomputed by a Celery task every 6 hours; served from Redis cache. The
    winner claim is CONTAINED (Queue #262/#263 Item 3): the surface reports
    diagnostic per-source MCE only and is comparison-unavailable at the top level
    until a one-question-to-one-question rebuild with the headline metric lands.

    Queue #263 Item 3: the served cache is validated against that contract before
    it is returned. A legacy winner payload, a version mismatch, or malformed data
    fails closed to "computing" — a stale source ranking can never be served. (The
    previous ``refresh`` query param was a no-op — only the Celery task writes this
    key — and has been removed rather than left misleading.)
    """
    import json as _json

    # Serve from Redis cache (precomputed by compute_fair_fight_comparison task),
    # but ONLY when it satisfies the current containment contract.
    try:
        from app.tasks.redis_state import get_redis_client
        rc = get_redis_client()
        cached = rc.get("bainluck:calibration:fair_fight")
        if cached:
            payload = _json.loads(cached)
            if _fair_fight_cache_is_current(payload):
                return payload
    except Exception:
        pass

    # Not yet computed, or a legacy/malformed cache failed the contract — tell the
    # caller to check back once the task rewrites the key with the current shape.
    return {
        "status": "computing",
        "message": "Results being computed. Check back in 60 seconds.",
    }


@router.get("/source-intelligence")
async def source_intelligence(
    refresh: bool = False,
    db: AsyncSession = Depends(get_db),
):
    """Cross-source disagreement analysis for the /source-intelligence page.

    Serving order: precomputed Redis snapshot → warm process-local cache → inline
    build. The inline build is a cold-cache fallback only; crucially it NEVER caches a
    timeout/empty result (the L2-129 poisoning bug) — on a degraded build it serves the
    last good snapshot (stale) and leaves the caches untouched so the next request retries.
    """
    import json as _json

    # 1. Precomputed Redis snapshot (warmed by app.tasks.precompute_source_intelligence).
    if not refresh:
        try:
            from app.tasks.redis_state import get_redis_client

            rc = get_redis_client()
            cached = rc.get(_REDIS_KEY)
            if cached:
                return _json.loads(
                    cached.decode() if isinstance(cached, bytes) else cached
                )
        except Exception:
            logger.debug("source-intelligence: Redis read failed", exc_info=True)

    # 2. Warm process-local cache (a dyno that already built this window).
    now = time.time()
    if not refresh and _cache["data"] and (now - _cache["timestamp"]) < CACHE_TTL:
        return _cache["data"]

    # 3. Cold fallback — build inline, tracking whether any query degraded.
    await _set_timeout(db)
    degraded = False

    try:
        coverage = await _query_coverage(db)
    except Exception:
        logger.exception("source-intelligence: coverage query failed")
        coverage = dict(_EMPTY_COVERAGE)
        degraded = True

    try:
        accuracy = await _query_source_accuracy(db)
    except Exception:
        logger.exception("source-intelligence: accuracy query failed")
        accuracy = []
        degraded = True

    try:
        disagreements = await _query_disagreements(db)
    except Exception:
        logger.exception("source-intelligence: disagreements query failed")
        disagreements = dict(_EMPTY_DISAGREEMENTS)
        degraded = True

    try:
        case_studies = await _query_case_studies(db)
    except Exception:
        logger.exception("source-intelligence: case studies query failed")
        case_studies = []
        degraded = True

    response = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "coverage": coverage,
        "source_accuracy": accuracy,
        "disagreements": disagreements,
        "case_studies": case_studies,
    }

    # NEVER cache a timeout/empty result — that is the poisoning bug. A degraded OR
    # fully-empty payload leaves both caches untouched and, if we hold a prior good
    # snapshot, serves it stale rather than blanking the page for 6h.
    if degraded or _is_degenerate_si(coverage, accuracy, disagreements, case_studies):
        if _cache["data"]:
            stale = dict(_cache["data"])
            stale["stale"] = True
            return stale
        try:
            from app.tasks.redis_state import get_redis_client

            rc = get_redis_client()
            s = rc.get(_REDIS_STALE_KEY)
            if s:
                out = _json.loads(s.decode() if isinstance(s, bytes) else s)
                out["stale"] = True
                return out
        except Exception:
            logger.debug("source-intelligence: stale read failed", exc_info=True)
        response["degraded"] = True
        return response

    # Healthy build — warm both the process cache and Redis (primary + stale).
    _cache["data"] = response
    _cache["timestamp"] = now
    try:
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client()
        payload = _json.dumps(response, default=str)
        rc.set(_REDIS_KEY, payload, ex=CACHE_TTL)
        rc.set(_REDIS_STALE_KEY, payload, ex=_REDIS_STALE_TTL)
    except Exception:
        logger.debug("source-intelligence: Redis warm failed", exc_info=True)

    return response


# ---------------------------------------------------------------------------
# #847 — the saved-only reader behind ``GET /api/admin/source-intelligence/cached``
# (the route lives on the admin matching router so it carries admin auth).
#
# It reads the primary snapshot and, ONLY when the primary is missing, the
# retained ``:stale`` copy. That fallback is load-bearing, not cosmetic: the
# primary's 21600 s expiry equals the producer's 6-hour cadence, so the primary
# is absent for each build's duration, and for every cycle a degraded build
# refuses to write. Both writers (the producer and a healthy inline build of the
# public route) store the identical payload under both keys, so the copy is
# served whole, labelled ``served_from: "retained_stale"`` with its own
# ``generated_at`` — never presented as the current snapshot. A primary that is
# present but unreadable, oversized or malformed is reported as exactly that;
# the copy does not stand in for it. Nothing here builds, refreshes, warms or
# writes either key.
# ---------------------------------------------------------------------------

# Two sequential GETs at most, each under the client's 0.5 s socket bound, plus
# the transfer of a payload whose case-study series are not size-capped by the
# producer.
_SI_SAVED_READ_DEADLINE_S = 2.0
# A declared bound, not a measured one: the producer does not cap case-study
# series length. A payload past it is answered ``oversized`` and never trimmed.
_SI_SAVED_MAX_BYTES = 8 * 1024 * 1024
_SI_FRESHNESS_BASIS = "age_from_generated_at_stamped_when_the_build_returned"
_SI_SERVED_FROM = {_REDIS_KEY: "primary", _REDIS_STALE_KEY: "retained_stale"}


def _si_saved_now() -> datetime:
    return datetime.now(timezone.utc)


def _check_si_list(value, check) -> None:
    from app.utils.saved_snapshot_read import SavedPayloadInvalid

    if not isinstance(value, list):
        raise SavedPayloadInvalid("invalid_section")
    for item in value:
        if not isinstance(item, dict):
            raise SavedPayloadInvalid("invalid_row")
        check(item)


def _check_si_payload(payload) -> datetime:
    """Check a saved payload against what the Source Intelligence build writes.

    Every field the view reads is type-checked before use and the coverage
    denominators must reconcile; extra fields pass through untouched. Returns
    the parsed ``generated_at``.
    """
    from app.utils.saved_snapshot_read import (
        SavedPayloadInvalid,
        in_range,
        is_count,
        is_name,
        is_number,
        parse_aware_timestamp,
    )

    def need(ok: bool, reason: str) -> None:
        if not ok:
            raise SavedPayloadInvalid(reason)

    need(isinstance(payload, dict), "invalid_payload")
    generated_at = parse_aware_timestamp(payload.get("generated_at"))

    coverage = payload.get("coverage")
    need(isinstance(coverage, dict), "invalid_section")
    need(is_count(coverage.get("total_events")) and is_count(coverage.get("multi_source_events")),
         "invalid_count")
    sport_counts = ("total", "betting", "espn", "stat_model", "kalshi", "polymarket", "mlb")

    def coverage_sport(row):
        need(is_name(row.get("sport")), "invalid_row")
        need(all(is_count(row.get(k)) for k in sport_counts), "invalid_count")

    def overlap(row):
        need(is_count(row.get("sources")) and is_count(row.get("events")), "invalid_count")

    _check_si_list(coverage.get("by_sport"), coverage_sport)
    _check_si_list(coverage.get("by_source_count"), overlap)
    need(sum(r["total"] for r in coverage["by_sport"]) == coverage["total_events"],
         "counts_do_not_reconcile")
    need(sum(r["events"] for r in coverage["by_source_count"] if r["sources"] >= 2)
         == coverage["multi_source_events"], "counts_do_not_reconcile")

    def accuracy(row):
        need(is_name(row.get("source")), "invalid_row")
        need(is_count(row.get("observations")), "invalid_count")
        need(in_range(row.get("brier"), 0, 1) and in_range(row.get("mae"), 0, 1)
             and in_range(row.get("brier_ci"), 0, float("inf")), "invalid_number")

        def bucket(b):
            need(type(b.get("idx")) is int and 0 <= b["idx"] <= 9, "invalid_row")
            need(is_count(b.get("n")), "invalid_count")
            need(in_range(b.get("avg_prob"), 0, 1) and in_range(b.get("actual"), 0, 1),
                 "invalid_number")

        _check_si_list(row.get("buckets"), bucket)

    _check_si_list(payload.get("source_accuracy"), accuracy)

    disagreements = payload.get("disagreements")
    need(isinstance(disagreements, dict), "invalid_section")
    need(is_count(disagreements.get("total_comparisons")), "invalid_count")
    need(all(in_range(disagreements.get(k), 0, 1) for k in ("rate_5pp", "rate_10pp", "rate_20pp")),
         "invalid_number")

    def disagreement_sport(row):
        need(is_name(row.get("sport")), "invalid_row")
        need(is_count(row.get("comparisons")), "invalid_count")
        need(in_range(row.get("rate_5pp"), 0, 1), "invalid_number")

    def pair(row):
        need(is_name(row.get("source_a")) and is_name(row.get("source_b")), "invalid_row")
        need(is_count(row.get("count")), "invalid_count")
        need(in_range(row.get("avg_divergence"), 0, 1) and in_range(row.get("a_closer_pct"), 0, 1),
             "invalid_number")
        for split in ("by_phase", "by_sport"):
            cells = row.get(split)
            need(isinstance(cells, dict), "invalid_row")
            for cell in cells.values():
                need(isinstance(cell, dict), "invalid_row")
                need(is_count(cell.get("comparisons")), "invalid_count")
                need(in_range(cell.get("a_closer_pct"), 0, 1), "invalid_number")

    _check_si_list(disagreements.get("by_sport"), disagreement_sport)
    _check_si_list(disagreements.get("pairwise"), pair)

    def case_study(row):
        need(type(row.get("event_id")) is int, "invalid_row")
        need(is_name(row.get("sport")) and isinstance(row.get("score"), str)
             and isinstance(row.get("date"), str), "invalid_row")
        need(all(row.get(k) is None or isinstance(row.get(k), str) for k in ("home_team", "away_team")),
             "invalid_row")
        need(type(row.get("home_won")) is bool, "invalid_row")
        need(in_range(row.get("max_divergence"), 0, 1), "invalid_number")
        series = row.get("series")
        need(isinstance(series, dict), "invalid_series")
        for source, points in series.items():
            need(is_name(source) and isinstance(points, list), "invalid_series")
            for point in points:
                need(isinstance(point, dict) and isinstance(point.get("t"), str), "invalid_series")
                # A finite number, not a [0, 1] range: the series query filters
                # only ``IS NOT NULL``, so the producer passes stored values through
                # unbounded and one odd snapshot must not refuse the whole view.
                need(is_number(point.get("p")), "invalid_series")

    _check_si_list(payload.get("case_studies"), case_study)
    return generated_at


async def read_source_intelligence_saved() -> tuple[int, dict]:
    """The whole saved-only read: ``(http_status, body)``. Never builds.

    The request clock only ages the saved snapshot; nothing is written back.
    """
    from app.utils.saved_snapshot_read import (
        SavedPayloadInvalid,
        SavedReadError,
        read_first_saved,
        saved_reader_response,
        strict_loads,
    )

    def respond(status, state, reason, **kw):
        return saved_reader_response(
            status, state, reason,
            freshness_basis=_SI_FRESHNESS_BASIS, max_bytes=_SI_SAVED_MAX_BYTES, **kw,
        )

    try:
        found = await read_first_saved(
            (_REDIS_KEY, _REDIS_STALE_KEY), deadline_s=_SI_SAVED_READ_DEADLINE_S
        )
    except SavedReadError as exc:
        logger.warning("source-intelligence cached: cache read failed (%s)", exc.code)
        return respond(503, "error", exc.code)
    if found.key is None:
        return respond(202, "miss", "no_saved_snapshot_or_retained_copy")
    served = {
        "served_key": found.key,
        "served_from": _SI_SERVED_FROM[found.key],
        "saved_bytes": found.size,
    }
    if found.size > _SI_SAVED_MAX_BYTES:
        return respond(503, "oversized", "saved_snapshot_exceeds_read_bound", **served)
    try:
        payload = strict_loads(found.raw)
        generated_at = _check_si_payload(payload)
    except SavedPayloadInvalid as exc:
        return respond(503, "malformed", exc.reason, **served)

    age = (_si_saved_now() - generated_at).total_seconds()
    if age < 0:
        freshness, reason = "unknown", "generated_at_in_future"
    else:
        freshness = "unreviewed"
        reason = (
            "saved_snapshot" if served["served_from"] == "primary"
            else "primary_missing_served_retained_copy"
        )
    return respond(200, "hit", reason, payload=payload, age_seconds=age,
                   freshness=freshness, **served)
