"""Public calibration endpoint — no auth required, cached for 1 hour."""

import asyncio
from contextvars import ContextVar
import hashlib as _hashlib
import json
import logging
import random
import time
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.routes.admin_utils import _check_admin_secret
from app.services import get_db, get_db_rw
from app.utils import calibration_scoring as _scoring
from app.utils.calibration_provability import (
    CELL_POPULATION,
    MIN_GRADED_SHARE,
    UNIT_OUTCOMES,
    GradedShareCensus,
    annotate_cells,
)
from app.utils.calibration_source_labels import (
    SOURCE_LABELS_FIELD,
    source_label_map as _source_label_map,
)

# Queue #257 Item 1: the in-request calibration fallback used to re-implement the
# whole CTE chain + wilson_ci / bootstrap_mce_ci / _compute_horizon_mce here (a
# drifting second copy). It now delegates to the ONE shared
# app.tasks.precompute_calibration.compute_calibration_payload, so those local
# stats helpers (and their math/random/select/func imports) are gone.

logger = logging.getLogger(__name__)

router = APIRouter()

#: ``source`` is the FINGERPRINT of the exact ``main`` bytes this payload was
#: decoded from — the memo's link back to the shared store, added by the
#: CERT-2299 repair. Only the main tier sets it; every other writer stores a
#: stale-marked copy, which tier 1 refuses on its own account.
_cache: dict = {"data": None, "timestamp": 0, "source": None}

#: THE TIER-1 MEMO NO LONGER HAS A CLOCK, and the absence is the fix (#4072).
#:
#: There were two, and both were the same mistake. ``CACHE_TTL = 3600`` bounded
#: the memo by an hour of WALL CLOCK from whenever this process happened to seed
#: — two equal periods with an arbitrary phase offset, so a dyno that memoised
#: the 20:16 artifact at 20:30 served it until 21:30 and missed the 21:16
#: publish by 14 minutes (measured twice in consecutive hours, no release in
#: either window). Keying the bound to the artifact's own age instead removed
#: the offset, and CERT-2299 showed it was still not enough: builds are not all
#: the same length, so a successor can publish while the incumbent is 3,599 s
#: old, and for that interval a warm dyno and a cold one serve different curves.
#:
#: CERT-2308 closed the last of it. **The quantity being bounded was never time.
#: It is whether somebody else has published**, and no constant derived from a
#: clock can answer that — only the shared store can. So the memo asks it, every
#: request, and answers only on a positive match (``_memo_may_answer``). A
#: number here would be a fourth guess at a question that now has an answer.
#:
#: What a memo miss costs, for whoever re-reads this: one ``GET`` of a bounded
#: key. Not the multi-CTE aggregation the 3600 was originally sized against —
#: that compute left the request path in Queue 300B.

#: #2007 / CAL-P076. The staged bank's as-of + drift, memoised per dyno. The two
#: durable rows behind it are primary-key reads of bounded payloads, but tier 1
#: of ``/api/calibration`` answers from process memory with NO database work at
#: all, and the disclosure must appear on that answer too — so it is cached
#: rather than paid per request. 120 s against an artifact that moves hourly is a
#: lag nothing can observe; it is not a freshness claim, and the block carries its
#: own ``staged_at`` so a stale read cannot make the disclosure look current.
_staged_cache: dict = {"data": None, "timestamp": 0.0}
STAGED_DISCLOSURE_TTL_S = 120.0

#: CAL-P1216 — the out-of-band coverage census, memoised beside the staged
#: disclosure and on the same clock. Read here rather than inside ``_serve``
#: because every tier ends in ``_serve``, including the process-memory memo whose
#: defining property is that it does no network work; a Redis GET per request
#: would quietly spend that. ``data`` is the published census or ``None``, and
#: ``None`` is a real cached answer (the census is absent most of the time) —
#: which is why freshness is carried by ``timestamp`` and not by truthiness.
_coverage_cache: dict = {"data": None, "timestamp": 0.0, "read": False}
COVERAGE_CENSUS_TTL_S = 120.0

#: CAL-P1191 (#997) — WHAT A REFUSAL IS ALLOWED TO PROMISE DEPENDS ON WHICH
#: REFUSAL IT IS. The 503 used to carry one sentence and one number for both
#: reasons: *"It is rebuilt hourly — please retry shortly"* with
#: ``Retry-After: 30``. That is true of ``route_budget_exhausted`` — this
#: request ran out of its own time budget, a snapshot may well exist, and
#: coming back in half a minute is exactly the right advice. It is false of
#: ``no_trustworthy_snapshot``, which is reached only after the over-age
#: durable tier has already declined: NOTHING servable exists at ANY age, so
#: the wait is however long the next full rebuild takes to publish — hours,
#: after a population-version rollover. Measured on production 2026-09-13: the
#: page told a reader to retry in 30 seconds for the fourth consecutive hour
#: while the rebuild banked 65 of 128 units.
#:
#: So the transient reason keeps the short promise and every other reason gets
#: copy that promises no timing at all. The DEFAULT is the cautious half on
#: purpose — a reason added later that nobody maps here says "check back
#: later", which is never a lie, rather than inheriting "shortly", which is the
#: lie this exists to stop. 900 s is not a publication forecast: it is the
#: smallest interval at which advising a machine client to come back is not
#: itself misleading, and it keeps a well-behaved crawler from re-asking 120
#: times an hour for a page that cannot change that fast. The reader's own
#: "Try again" button is unaffected — it is a page reload, not this header.
#:
#: THE SENTENCE STOPS AT "not ready yet" BECAUSE RULING 142 SAYS SO — a surface
#: states what it IS, not what it WILL be. The first draft ended "Please check
#: back later" and `frontend/lib/copyBans.ts` refused it (`check-back`). That
#: refusal only fired on the page's own FALLBACK literal, which is compiled
#: into the bundle the scan reads; the sentence here is composed at runtime and
#: reaches the same reader's screen where no bundle scan can see it. So the
#: guard suite re-states those phrases on this side, and the button below the
#: sentence is what tells a reader they may come back.
#:
#: THE NOUN IS "ACCURACY DATA", NOT "CALIBRATION DATA" (#7765). #7738 moved the
#: footer's only link to this page from "Calibration" to "Accuracy" and moved
#: the tab title with it, so a reader arrives here having been shown one word
#: and nothing else. These two sentences render when the page has NO content —
#: there is no Calibration Table, no "what's a calibration curve?", nothing on
#: screen that defines the term. The word the reader was given is the word they
#: get back. (The rendering page keeps "calibration" in all eight of its
#: in-context technical uses; the fence is the empty state, not the vocabulary.)
#:
#: And these two are the LIVE sentences, not `page.tsx`'s literal — that one is
#: only the fallback for a body that did not say. The paragraph above is the
#: reason this matters twice: a frontend-only sweep of this wording would scan
#: clean against the production bundle and change nothing a reader actually
#: meets, because these strings are composed here at runtime.
UNAVAILABLE_ADVICE: dict = {
    "route_budget_exhausted": (
        30,
        "Accuracy data is temporarily unavailable. Please retry shortly.",
    ),
}
UNAVAILABLE_ADVICE_DEFAULT = (
    900,
    "Accuracy data is being rebuilt and is not ready yet.",
)


def unavailable_advice(reason: str) -> tuple:
    """``(retry_after_s, message)`` for a refusal reason.

    A named function rather than an inline ``.get`` so the unknown-reason
    branch — the one a future reason falls into, and the one no end-to-end
    request can reach while only two call sites exist — is reachable by a test
    without re-implementing the lookup in it.
    """
    return UNAVAILABLE_ADVICE.get(reason, UNAVAILABLE_ADVICE_DEFAULT)


def main_artifact_fingerprint(raw: Any) -> Optional[str]:
    """Identity of a published ``main`` artifact, from its RAW bytes.

    Deliberately over the bytes rather than over a decoded field: the point of
    the memo is to skip the decode (gotcha #38 — ``json.loads`` holds the GIL
    for the whole C-level parse, and this payload is big), so the check that
    guards it must not require one. Two publishes are the same artifact exactly
    when the publisher wrote the same bytes, which is the strongest identity
    available to a reader and needs nothing from the writer.

    ``None`` for anything that is not a readable value — an absent key, a
    non-string. ``None`` never matches ``None`` at the call site; a fingerprint
    we could not take is not evidence of agreement.
    """
    if isinstance(raw, (bytes, bytearray)):
        return _hashlib.sha256(bytes(raw)).hexdigest()
    if isinstance(raw, str):
        return _hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()
    return None


def _memo_may_answer(
    payload: Any,
    *,
    current_fingerprint: Optional[str],
    memo_fingerprint: Optional[str],
) -> bool:
    """May tier 1 answer from process memory, or must the request read on?

    ONE RULE, and it is a positive proof: the memo may answer exactly when the
    bytes it was decoded from are still the bytes the shared store holds.

    That is a total answer — it cannot be early, late, or racy — and it costs
    one ``GET`` of a bounded key, never a decode, because the fingerprint is
    taken over the raw value (gotcha #38: the decode is the expensive part, and
    a check that guards it must not require one).

    Everything that is NOT a match is a miss: an absent key, a superseded
    artifact, an unreadable store. The tiers below know how to say so honestly,
    and every one of them discloses what it served.
    """
    if not isinstance(payload, dict):
        return False

    # Unchanged (Queue #284 Item 3): a stale-marked copy is deliberately NOT
    # served from here. It stays honestly marked on every response, and every
    # request re-attempts Redis main so a later fresh-main read replaces it
    # promptly.
    if payload.get("cache", {}).get("status") == "stale":
        return False

    # CERT-2308, THE REPAIR: ``4072-REDIS-FAILURE-CANNOT-REANIMATE-SUPERSEDED-MEMO``.
    #
    # There used to be a second branch here, taken when the store could not be
    # read, which fell back to bounding the memo by the artifact's age. Its
    # justification was written down and it was FALSE:
    #
    #     "The store could not be reached, so there is no successor to be
    #      superseded BY — nothing published while we cannot read is visible to
    #      any other dyno either."
    #
    # A Redis failure is per-CONNECTION, not global. One dyno timing out says
    # nothing about the others, and the cert's falsifier is the proof: with the
    # local read failing, the warm process served 1,000,000 while a cold one
    # served 2,000,000 — the same two same-instant curves and backward refreshes
    # this ship exists to end, reached by a different door.
    #
    # The generalisation, and the reason no third guess belongs here: a fallback
    # is only honest when it is a WEAKER ANSWER TO THE SAME QUESTION. The
    # question is "has somebody else published?", and a clock cannot answer it at
    # all — it answers "how old is this?", which is a different question whose
    # answer happens to correlate. Gotcha #53: unreadable is not "no", and the
    # reassuring reading of an absent signal is the one that must never be free.
    #
    # Refusing costs nothing a reader loses. The request falls to the durable
    # substrate (one indexed primary-key read) or to this process's own copy
    # stamped ``redis_unavailable`` — the SAME numbers, disclosed instead of
    # asserted. There is no cold compute left below to be afraid of; Queue 300B
    # removed it.
    return (
        memo_fingerprint is not None
        and current_fingerprint is not None
        and memo_fingerprint == current_fingerprint
    )


def _score_payload(payload: dict) -> dict:
    """Score the payload being served, or say plainly that it could not be.

    CAL-P998 / D46. The scoring itself lives in
    :mod:`app.utils.calibration_scoring`, which imports nothing from the app and
    is the ONE definition of the bars — ``backend/scripts/calibration_scorecard.py``
    imports the same constants rather than restating them, so the served field
    and the script can no longer disagree about what "at bar" means.

    CAL-P1002 / D62 = A. The scorecard now also reads the committed
    measured-sigma ledger (``app/data/calibration_measured_sigma.json``) and
    lets it DECIDE which cells are queued. The route passes nothing extra: the
    load is inside :func:`~app.utils.calibration_scoring.scorecard`, memoised
    per process against a file that only changes on deploy, so tier 1 — which
    answers from process memory with no database work at all — pays one read
    per dyno and never a per-request one. A ledger that cannot be read degrades
    the score to the row estimate and publishes the reason on
    ``scorecard.sigma_overlay``; it never raises here, because the try/except
    below is about the CURVE and a silent basis change would be a worse failure
    than a loud one.

    The try/except is not defensive decoration. This runs on the ONE exit every
    ``/api/calibration`` answer passes through, including the dated fallback
    tiers whose whole purpose is that the page does not go dark (ruling CAL-P017).
    A malformed ``buckets`` array in some six-day-old last-good copy must cost
    the reader a scorecard, never the curve — so a failure degrades to an
    explicit ``unavailable`` block with its reason, which is louder than an
    absent key and can never be read as zero (gotcha #53).
    """
    try:
        return _scoring.scorecard(payload)
    except Exception as exc:  # noqa: BLE001 — a score must never take the page down
        logger.warning("calibration: scorecard could not be computed: %r", exc)
        return _scoring.unavailable(f"score_failed: {type(exc).__name__}")


@router.get("/calibration/outcome-timeline")
async def calibration_outcome_timeline(
    request: Request,
    db: AsyncSession = Depends(get_db),
    secret: str = Query(""),
    market_ext_id: str = Query(...),
    source: str = Query("kalshi"),
):
    """Show snapshot timeline for all outcomes in a market."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(text("""
        SELECT fo.name AS outcome, fo.opening_probability, fo.calibration_probability,
            fo.current_probability, fm.commence_time,
            fos.probability, fos.captured_at
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        LEFT JOIN futures_odds_snapshots fos ON fos.outcome_id = fo.id
        WHERE fm.source = :source AND fm.external_id = :ext_id
        ORDER BY fo.name, fos.captured_at
    """), {"source": source, "ext_id": market_ext_id})

    by_outcome: dict = {}
    for r in result:
        name = r.outcome
        if name not in by_outcome:
            by_outcome[name] = {
                "outcome": name,
                "opening": float(r.opening_probability) if r.opening_probability else None,
                "calibration": float(r.calibration_probability) if r.calibration_probability else None,
                "current": float(r.current_probability) if r.current_probability else None,
                "commence_time": str(r.commence_time) if r.commence_time else None,
                "snapshots": [],
            }
        if r.probability is not None:
            by_outcome[name]["snapshots"].append({
                "t": str(r.captured_at),
                "p": round(float(r.probability), 4),
            })

    return {"market": market_ext_id, "outcomes": list(by_outcome.values())}


@router.get("/calibration/bucket-debug")
async def calibration_bucket_debug(
    request: Request,
    db: AsyncSession = Depends(get_db),
    secret: str = Query(""),
    category: str = Query("golf"),
    source: str = Query("kalshi"),
    bucket: int = Query(1),
):
    """Show specific outcomes in a calibration bucket for debugging.

    Queue #262 Item 2: samples from the CANONICAL published population (``deduped``)
    and reports the truth as ``is_winner`` — never terminal ``current_probability``.
    Every returned outcome is a row the published curve actually buckets, so the
    debug view matches what the point is built from (no eligibility drift).
    """
    _check_admin_secret(secret, request=request)

    from app.tasks.precompute_calibration import (
        CALIBRATION_POPULATION_VERSION,
        _calibration_population_ctes,
    )

    rows = (await db.execute(
        text("WITH " + _calibration_population_ctes() + """
        SELECT d.outcome_name, fm.name AS market_name,
            d.raw_cp AS opening,
            d.adj_opening_probability AS used_prob,
            d.is_winner AS is_winner,
            fm.external_id AS market_ext_id,
            fm.group_id, fm.commence_time,
            (SELECT COUNT(*) FROM futures_odds_snapshots fos WHERE fos.outcome_id = d.outcome_id) AS snap_count
        FROM deduped d
        JOIN futures_markets fm ON fm.id = d.market_id
        WHERE d.source = :source
          AND d.category = :category
          AND LEAST(FLOOR(d.adj_opening_probability * 10)::int, 9) = :bucket
        ORDER BY RANDOM()
        LIMIT 25
    """), {"source": source, "category": category, "bucket": bucket})).all()

    return {
        "population_version": CALIBRATION_POPULATION_VERSION,
        "source": source, "category": category, "bucket_idx": bucket,
        "outcomes": [
            {"outcome": r.outcome_name, "market": (r.market_name or "")[:80],
             "raw_price": float(r.opening) if r.opening is not None else None,
             "used_prob": float(r.used_prob) if r.used_prob is not None else None,
             "resolved": "winner" if r.is_winner else "loser",
             "market_ext_id": r.market_ext_id, "group_id": r.group_id,
             "snap_count": r.snap_count,
             "commence_time": str(r.commence_time) if r.commence_time else None}
            for r in rows
        ],
    }


@router.get("/calibration/snapshot-health")
async def calibration_snapshot_health(
    request: Request,
    db: AsyncSession = Depends(get_db),
    secret: str = Query(""),
):
    """How many calibration-eligible outcomes have 0 snapshots?

    Queue #262 Item 2: the "calibration-eligible" population is the CANONICAL
    published set (``deduped``) — not a terminal ``current_probability`` band proxy
    — so snapshot coverage is measured over the outcomes the curve is actually
    built from.
    """
    _check_admin_secret(secret, request=request)

    from app.tasks.precompute_calibration import (
        CALIBRATION_POPULATION_VERSION,
        _calibration_population_ctes,
    )

    result = await db.execute(text("WITH " + _calibration_population_ctes() + """
        SELECT d.source,
            d.category AS cat,
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE NOT EXISTS (
                SELECT 1 FROM futures_odds_snapshots fos WHERE fos.outcome_id = d.outcome_id
            )) AS zero_snap,
            COUNT(*) FILTER (WHERE fo.calibration_probability IS NOT NULL
                AND fo.calibration_probability = fo.opening_probability) AS price_stuck
        FROM deduped d
        JOIN futures_outcomes fo ON fo.id = d.outcome_id
        GROUP BY d.source, d.category
        HAVING COUNT(*) >= 50
        ORDER BY COUNT(*) DESC
    """))

    out = [
        {"source": r.source, "category": r.cat, "total": r.total,
         "zero_snap": r.zero_snap,
         "pct_zero": round(r.zero_snap * 100.0 / max(r.total, 1), 1),
         "price_stuck": r.price_stuck,
         "pct_stuck": round(r.price_stuck * 100.0 / max(r.total, 1), 1)}
        for r in result
    ]
    total_all = sum(r["total"] for r in out)
    total_zero = sum(r["zero_snap"] for r in out)
    total_stuck = sum(r["price_stuck"] for r in out)

    return {
        "population_version": CALIBRATION_POPULATION_VERSION,
        "total_outcomes": total_all,
        "zero_snapshots": total_zero,
        "pct_zero": round(total_zero * 100.0 / max(total_all, 1), 1),
        "price_stuck": total_stuck,
        "pct_stuck": round(total_stuck * 100.0 / max(total_all, 1), 1),
        "by_source_category": out,
    }


@router.get("/calibration/unchanged-samples")
async def calibration_unchanged_samples(
    request: Request,
    db: AsyncSession = Depends(get_db),
    secret: str = Query(""),
):
    """Show specific outcomes where calibration_probability = opening_probability."""
    _check_admin_secret(secret, request=request)

    # Sample of unchanged outcomes by category, with snapshot count and volume
    result = await db.execute(text("""
        SELECT fm.source, COALESCE(fm.llm_sport_category, 'uncategorized') AS cat,
            fm.name AS market_name, fo.name AS outcome_name,
            fo.opening_probability, fo.calibration_probability,
            fo.current_probability,
            fm.volume, fm.volume_24h, fm.liquidity,
            (SELECT COUNT(*) FROM futures_odds_snapshots fos WHERE fos.outcome_id = fo.id) AS snap_count,
            (SELECT ROUND(AVG(fos.probability)::numeric, 4)
             FROM futures_odds_snapshots fos WHERE fos.outcome_id = fo.id
             AND fos.probability > 0 AND fos.probability < 1) AS avg_snap_prob,
            (SELECT MIN(fos.probability)
             FROM futures_odds_snapshots fos WHERE fos.outcome_id = fo.id
             AND fos.probability > 0 AND fos.probability < 1) AS min_snap_prob,
            (SELECT MAX(fos.probability)
             FROM futures_odds_snapshots fos WHERE fos.outcome_id = fo.id
             AND fos.probability > 0 AND fos.probability < 1) AS max_snap_prob
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.status = 'resolved'
          AND fo.opening_probability IS NOT NULL
          AND fo.opening_probability > 0 AND fo.opening_probability < 1
          AND fo.calibration_probability = fo.opening_probability
          AND fo.current_probability IS NOT NULL
          AND (fo.current_probability >= 0.95 OR fo.current_probability <= 0.05)
        ORDER BY RANDOM()
        LIMIT 50
    """))
    samples = []
    for r in result:
        samples.append({
            "source": r.source, "category": r.cat,
            "market": r.market_name[:80], "outcome": r.outcome_name[:50],
            "opening": float(r.opening_probability),
            "calibration": float(r.calibration_probability),
            "resolved_to": "winner" if r.current_probability >= 0.95 else "loser",
            "volume": r.volume, "snap_count": r.snap_count,
            "snap_range": f"{float(r.min_snap_prob):.3f}-{float(r.max_snap_prob):.3f}" if r.min_snap_prob else "none",
            "avg_snap": float(r.avg_snap_prob) if r.avg_snap_prob else None,
        })

    # Summary by source + category
    summary = await db.execute(text("""
        SELECT fm.source, COALESCE(fm.llm_sport_category, 'uncategorized') AS cat,
            COUNT(*) AS n,
            COUNT(CASE WHEN fm.volume IS NULL THEN 1 END) AS vol_null,
            COUNT(CASE WHEN fm.volume > 0 THEN 1 END) AS vol_positive,
            ROUND(AVG(
                (SELECT COUNT(*) FROM futures_odds_snapshots fos WHERE fos.outcome_id = fo.id)
            )::numeric, 1) AS avg_snaps
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.status = 'resolved'
          AND fo.opening_probability IS NOT NULL
          AND fo.opening_probability > 0 AND fo.opening_probability < 1
          AND fo.calibration_probability = fo.opening_probability
          AND fo.current_probability IS NOT NULL
          AND (fo.current_probability >= 0.95 OR fo.current_probability <= 0.05)
        GROUP BY fm.source, cat
        HAVING COUNT(*) >= 50
        ORDER BY COUNT(*) DESC
        LIMIT 20
    """))
    cat_summary = [
        {"source": r.source, "category": r.cat, "n": r.n,
         "vol_null": r.vol_null, "vol_positive": r.vol_positive,
         "pct_vol_null": round(r.vol_null * 100.0 / max(r.n, 1), 1),
         "avg_snaps": float(r.avg_snaps)}
        for r in summary
    ]

    return {"summary": cat_summary, "samples": samples}


@router.get("/calibration/volume-samples")
async def calibration_volume_samples(
    request: Request,
    db: AsyncSession = Depends(get_db),
    secret: str = Query(""),
    category: str = Query("soccer"),
):
    """Sample resolved Polymarket markets with $0 volume to check if it's real."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(text("""
        SELECT fm.name, fm.external_id, fm.volume, fm.volume_24h,
            fm.liquidity, fm.volume_updated_at, fm.commence_time,
            fm.created_at, fm.updated_at, fm.status,
            COUNT(fo.id) AS outcome_count,
            (SELECT COUNT(*) FROM futures_odds_snapshots fos
             JOIN futures_outcomes fo2 ON fo2.id = fos.outcome_id
             WHERE fo2.market_id = fm.id) AS total_snapshots
        FROM futures_markets fm
        JOIN futures_outcomes fo ON fo.market_id = fm.id
        WHERE fm.source = 'polymarket'
          AND fm.status = 'resolved'
          AND COALESCE(fm.volume, 0) = 0
          AND COALESCE(fm.llm_sport_category, 'uncategorized') = :category
        GROUP BY fm.id
        ORDER BY fm.commence_time DESC NULLS LAST
        LIMIT 20
    """), {"category": category})
    zero_vol = [
        {"name": r.name, "external_id": r.external_id,
         "volume": r.volume, "volume_24h": r.volume_24h,
         "liquidity": float(r.liquidity) if r.liquidity else None,
         "volume_updated_at": str(r.volume_updated_at) if r.volume_updated_at else None,
         "commence_time": str(r.commence_time) if r.commence_time else None,
         "created_at": str(r.created_at) if r.created_at else None,
         "updated_at": str(r.updated_at) if r.updated_at else None,
         "outcome_count": r.outcome_count, "total_snapshots": r.total_snapshots}
        for r in result
    ]

    # Also get samples of markets WITH volume for comparison
    result2 = await db.execute(text("""
        SELECT fm.name, fm.external_id, fm.volume, fm.volume_24h,
            fm.liquidity, fm.volume_updated_at,
            COUNT(fo.id) AS outcome_count
        FROM futures_markets fm
        JOIN futures_outcomes fo ON fo.market_id = fm.id
        WHERE fm.source = 'polymarket'
          AND fm.status = 'resolved'
          AND fm.volume > 0
          AND COALESCE(fm.llm_sport_category, 'uncategorized') = :category
        GROUP BY fm.id
        ORDER BY fm.volume DESC
        LIMIT 10
    """), {"category": category})
    with_vol = [
        {"name": r.name, "volume": r.volume, "volume_24h": r.volume_24h,
         "liquidity": float(r.liquidity) if r.liquidity else None,
         "outcome_count": r.outcome_count}
        for r in result2
    ]

    # Count NULL vs 0
    null_vs_zero = await db.execute(text("""
        SELECT
            COUNT(CASE WHEN fm.volume IS NULL THEN 1 END) AS vol_null,
            COUNT(CASE WHEN fm.volume = 0 THEN 1 END) AS vol_zero,
            COUNT(CASE WHEN fm.volume > 0 THEN 1 END) AS vol_positive
        FROM futures_markets fm
        WHERE fm.source = 'polymarket'
          AND fm.status = 'resolved'
          AND COALESCE(fm.llm_sport_category, 'uncategorized') = :category
    """), {"category": category})
    nz = null_vs_zero.first()

    return {
        "category": category,
        "null_vs_zero": {"null": nz.vol_null, "zero": nz.vol_zero, "positive": nz.vol_positive},
        "zero_volume_samples": zero_vol,
        "high_volume_samples": with_vol,
    }


@router.get("/calibration/volume-distribution")
async def calibration_volume_distribution(
    request: Request,
    db: AsyncSession = Depends(get_db),
    secret: str = Query(""),
):
    """Volume distribution of outcomes in calibration, by source+category."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(text("""
        SELECT fm.source,
            COALESCE(fm.llm_sport_category, 'uncategorized') AS cat,
            COUNT(*) AS total,
            COUNT(CASE WHEN COALESCE(fm.volume, 0) = 0 THEN 1 END) AS vol_zero,
            COUNT(CASE WHEN fm.volume > 0 AND fm.volume < 1000 THEN 1 END) AS vol_lt_1k,
            COUNT(CASE WHEN fm.volume >= 1000 AND fm.volume < 10000 THEN 1 END) AS vol_1k_10k,
            COUNT(CASE WHEN fm.volume >= 10000 AND fm.volume < 100000 THEN 1 END) AS vol_10k_100k,
            COUNT(CASE WHEN fm.volume >= 100000 THEN 1 END) AS vol_100k_plus
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.status = 'resolved'
          AND fo.opening_probability IS NOT NULL
          AND fo.opening_probability > 0 AND fo.opening_probability < 1
          AND fm.source = 'polymarket'
        GROUP BY fm.source, cat
        HAVING COUNT(*) >= 500
        ORDER BY COUNT(*) DESC
    """))
    return [
        {"source": r.source, "category": r.cat, "total": r.total,
         "vol_zero": r.vol_zero, "pct_zero": round(r.vol_zero * 100.0 / max(r.total, 1), 1),
         "vol_lt_1k": r.vol_lt_1k, "vol_1k_10k": r.vol_1k_10k,
         "vol_10k_100k": r.vol_10k_100k, "vol_100k_plus": r.vol_100k_plus}
        for r in result
    ]


@router.get("/calibration/price-quality")
async def calibration_price_quality(
    request: Request,
    db: AsyncSession = Depends(get_db),
    secret: str = Query(""),
):
    """Lightweight: how many outcomes still use opening prices, by source+category."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(text("""
        SELECT fm.source,
            COALESCE(fm.llm_sport_category, 'uncategorized') AS cat,
            COUNT(*) AS total,
            COUNT(CASE WHEN fo.calibration_probability = fo.opening_probability THEN 1 END) AS same_as_open,
            COUNT(CASE WHEN fo.calibration_probability IS NOT NULL
                        AND fo.calibration_probability != fo.opening_probability THEN 1 END) AS price_moved,
            ROUND(AVG(ABS(COALESCE(fo.calibration_probability, 0)
                        - COALESCE(fo.opening_probability, 0)))::numeric, 4) AS avg_shift,
            ROUND(AVG(fm.volume)::numeric, 0) AS avg_volume,
            ROUND(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY COALESCE(fm.volume, 0))::numeric, 0) AS median_volume,
            ROUND(AVG(fm.volume_24h)::numeric, 0) AS avg_volume_24h
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.status = 'resolved'
          AND fo.opening_probability IS NOT NULL
          AND fo.opening_probability > 0 AND fo.opening_probability < 1
        GROUP BY fm.source, cat
        HAVING COUNT(*) >= 100
        ORDER BY fm.source, COUNT(*) DESC
    """))
    return [
        {"source": r.source, "category": r.cat, "total": r.total,
         "same_as_open": r.same_as_open,
         "pct_same": round(r.same_as_open * 100.0 / max(r.total, 1), 1),
         "price_moved": r.price_moved, "avg_shift": float(r.avg_shift),
         "avg_volume": int(r.avg_volume) if r.avg_volume else 0,
         "median_volume": int(r.median_volume) if r.median_volume else 0,
         "avg_volume_24h": int(r.avg_volume_24h) if r.avg_volume_24h else 0}
        for r in result
    ]


@router.get("/calibration/diagnostics")
async def calibration_diagnostics(
    request: Request,
    db: AsyncSession = Depends(get_db),
    secret: str = Query(""),
):
    """Diagnostic data for calibration debugging — admin only."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(text("""
        SELECT COALESCE(fm.llm_sport_category, 'uncategorized') AS cat,
            COUNT(*) AS total,
            COUNT(CASE WHEN fo.calibration_probability = fo.opening_probability THEN 1 END) AS cal_eq_open,
            COUNT(CASE WHEN fo.calibration_probability IS NOT NULL
                        AND fo.calibration_probability != fo.opening_probability THEN 1 END) AS cal_diff,
            ROUND(AVG(ABS(COALESCE(fo.calibration_probability, 0)
                        - COALESCE(fo.opening_probability, 0)))::numeric, 4) AS avg_shift,
            COUNT(CASE WHEN fm.commence_time IS NULL THEN 1 END) AS no_commence
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.status = 'resolved'
          AND fo.opening_probability IS NOT NULL
          AND fo.opening_probability > 0 AND fo.opening_probability < 1
        GROUP BY cat ORDER BY total DESC
    """))
    by_category = [
        {"category": r.cat, "total": r.total, "cal_eq_open": r.cal_eq_open,
         "pct_same": round(r.cal_eq_open * 100.0 / max(r.total, 1), 1),
         "cal_diff": r.cal_diff, "avg_shift": float(r.avg_shift),
         "no_commence": r.no_commence}
        for r in result
    ]

    problem_result = await db.execute(text("""
        SELECT COALESCE(fm.llm_sport_category, 'uncategorized') AS cat, fm.source,
            COUNT(*) AS n,
            COUNT(CASE WHEN ABS(COALESCE(fo.calibration_probability, fo.opening_probability) - 0.5) < 0.05 THEN 1 END) AS near_50,
            COUNT(CASE WHEN fo.calibration_probability = fo.opening_probability THEN 1 END) AS same_as_open,
            COUNT(CASE WHEN fm.commence_time IS NULL THEN 1 END) AS no_commence,
            AVG(ABS(COALESCE(fo.calibration_probability, fo.opening_probability)
                    - fo.opening_probability)) AS avg_cal_shift
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.status = 'resolved'
          AND fo.opening_probability > 0 AND fo.opening_probability < 1
          AND fo.current_probability IS NOT NULL
          AND (fo.current_probability >= 0.95 OR fo.current_probability <= 0.05)
          AND COALESCE(fm.llm_sport_category, 'uncategorized') IN
              ('economics', 'hockey', 'golf', 'tennis', 'weather', 'politics',
               'basketball', 'baseball', 'soccer', 'esports', 'entertainment',
               'football', 'cricket', 'mma', 'motorsports', 'geopolitics',
               'lacrosse', 'tech', 'olympics')
        GROUP BY cat, fm.source ORDER BY cat, fm.source
    """))
    problem_cats = [
        {"category": r.cat, "source": r.source, "n": r.n, "near_50": r.near_50,
         "pct_near_50": round(r.near_50 * 100.0 / max(r.n, 1), 1),
         "same_as_open": r.same_as_open,
         "pct_same": round(r.same_as_open * 100.0 / max(r.n, 1), 1),
         "no_commence": r.no_commence,
         "avg_cal_shift": round(float(r.avg_cal_shift or 0), 4)}
        for r in problem_result
    ]

    snapshot_result = await db.execute(text("""
        SELECT COALESCE(fm.llm_sport_category, 'uncategorized') AS cat, fm.source,
            ROUND(AVG(snap_count)::numeric, 1) AS avg_snaps,
            PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY snap_count) AS median_snaps,
            COUNT(*) AS n
        FROM (
            SELECT fo.id, fm.id AS fmid, fm.source,
                COALESCE(fm.llm_sport_category, 'uncategorized') AS fcat,
                (SELECT COUNT(*) FROM futures_odds_snapshots fos WHERE fos.outcome_id = fo.id) AS snap_count
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE fm.status = 'resolved'
              AND fo.opening_probability > 0 AND fo.opening_probability < 1
              AND ABS(COALESCE(fo.calibration_probability, fo.opening_probability) - 0.5) < 0.05
              AND fo.current_probability IS NOT NULL
              AND (fo.current_probability >= 0.95 OR fo.current_probability <= 0.05)
              AND COALESCE(fm.llm_sport_category, 'uncategorized') IN ('economics', 'hockey', 'golf')
            LIMIT 2000
        ) sub
        JOIN futures_markets fm ON fm.id = sub.fmid
        GROUP BY cat, fm.source ORDER BY cat, fm.source
    """))
    snap_info = [
        {"category": r.cat, "source": r.source, "n": r.n,
         "avg_snapshots": float(r.avg_snaps), "median_snapshots": float(r.median_snaps)}
        for r in snapshot_result
    ]

    # Check why Part C rescue failed: sample stuck Polymarket outcomes
    rescue_check = await db.execute(text("""
        SELECT fm.source,
            COUNT(*) AS stuck_total,
            COUNT(CASE WHEN snap_exists THEN 1 END) AS has_any_snap,
            COUNT(CASE WHEN snap_exists AND snap_prob != fo_open THEN 1 END) AS has_diff_snap
        FROM (
            SELECT fo.id AS foid, fo.opening_probability AS fo_open,
                fm.id AS fmid, fm.source, fm.commence_time,
                EXISTS(
                    SELECT 1 FROM futures_odds_snapshots fos
                    WHERE fos.outcome_id = fo.id
                      AND fos.probability > 0 AND fos.probability < 1
                ) AS snap_exists,
                (
                    SELECT fos.probability FROM futures_odds_snapshots fos
                    WHERE fos.outcome_id = fo.id
                      AND fos.probability > 0 AND fos.probability < 1
                    ORDER BY fos.captured_at DESC LIMIT 1
                ) AS snap_prob
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE fm.status = 'resolved'
              AND fo.calibration_probability IS NOT NULL
              AND fo.opening_probability IS NOT NULL
              AND fo.calibration_probability = fo.opening_probability
              AND fm.source = 'polymarket'
            LIMIT 5000
        ) sub
        JOIN futures_markets fm ON fm.id = sub.fmid
        JOIN futures_outcomes fo ON fo.id = sub.foid
        GROUP BY fm.source
    """))
    rescue_info = [
        {"source": r.source, "stuck_total": r.stuck_total,
         "has_any_snap": r.has_any_snap, "has_diff_snap": r.has_diff_snap}
        for r in rescue_check
    ]

    # Also check commence_time vs first snapshot timing
    timing_check = await db.execute(text("""
        SELECT
            COUNT(*) AS total,
            COUNT(CASE WHEN first_snap < commence_time THEN 1 END) AS snap_before_commence,
            COUNT(CASE WHEN first_snap >= commence_time THEN 1 END) AS snap_after_commence,
            ROUND(AVG(EXTRACT(EPOCH FROM (first_snap - commence_time)) / 3600)::numeric, 1) AS avg_hours_diff
        FROM (
            SELECT fm.commence_time,
                (SELECT MIN(fos.captured_at) FROM futures_odds_snapshots fos
                 WHERE fos.outcome_id = fo.id) AS first_snap
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE fm.status = 'resolved'
              AND fm.source = 'polymarket'
              AND fo.calibration_probability = fo.opening_probability
              AND fo.opening_probability IS NOT NULL
            LIMIT 2000
        ) sub
        WHERE first_snap IS NOT NULL
    """))
    timing_row = timing_check.first()
    timing_info = {
        "total": timing_row.total if timing_row else 0,
        "snap_before_commence": timing_row.snap_before_commence if timing_row else 0,
        "snap_after_commence": timing_row.snap_after_commence if timing_row else 0,
        "avg_hours_first_snap_minus_commence": float(timing_row.avg_hours_diff) if timing_row and timing_row.avg_hours_diff else None,
    } if timing_row else {}

    return {
        "by_category": by_category,
        "problem_categories_in_calibration": problem_cats,
        "near_50_snapshot_counts": snap_info,
        "polymarket_rescue_check": rescue_info,
        "polymarket_timing": timing_info,
    }


@router.get("/calibration/events-funnel")
async def calibration_events_funnel(
    request: Request,
    db: AsyncSession = Depends(get_db),
    secret: str = Query(""),
):
    """Per-sport filter funnel for odds_api calibration events — admin only."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(text("""
        SELECT s.key,
            COUNT(*) AS completed,
            COUNT(CASE WHEN e.opening_home_probability IS NOT NULL THEN 1 END) AS has_opening,
            COUNT(CASE WHEN e.closing_home_probability IS NOT NULL THEN 1 END) AS has_closing,
            COUNT(CASE WHEN COALESCE(e.closing_home_probability, e.opening_home_probability) IS NOT NULL THEN 1 END) AS has_any_prob,
            COUNT(CASE WHEN COALESCE(e.closing_home_probability, e.opening_home_probability) IS NOT NULL
                        AND COALESCE(e.closing_home_probability, e.opening_home_probability) > 0
                        AND COALESCE(e.closing_home_probability, e.opening_home_probability) < 1 THEN 1 END) AS prob_in_range,
            COUNT(CASE WHEN e.home_score IS NOT NULL AND e.away_score IS NOT NULL THEN 1 END) AS has_scores,
            COUNT(CASE WHEN e.home_score IS NOT NULL AND e.away_score IS NOT NULL
                        AND e.home_score != e.away_score THEN 1 END) AS no_ties,
            COUNT(CASE WHEN COALESCE(e.closing_home_probability, e.opening_home_probability) IS NOT NULL
                        AND COALESCE(e.closing_home_probability, e.opening_home_probability) > 0
                        AND COALESCE(e.closing_home_probability, e.opening_home_probability) < 1
                        AND e.home_score IS NOT NULL AND e.away_score IS NOT NULL
                        AND e.home_score != e.away_score THEN 1 END) AS passes_all_filters
        FROM events e
        JOIN sports s ON s.id = e.sport_id
        WHERE e.status IN ('completed', 'closed')
        GROUP BY s.key
        ORDER BY completed DESC
    """))
    per_sport = [
        {
            "sport_key": r.key, "completed": r.completed,
            "has_opening": r.has_opening, "has_closing": r.has_closing,
            "has_any_prob": r.has_any_prob, "prob_in_range": r.prob_in_range,
            "has_scores": r.has_scores, "no_ties": r.no_ties,
            "passes_all_filters": r.passes_all_filters,
            "pct_opening": round(r.has_opening * 100.0 / max(r.completed, 1), 1),
            "gap": r.completed - r.passes_all_filters,
        }
        for r in result
    ]

    # Monthly breakdown for key sports
    monthly = await db.execute(text("""
        SELECT s.key,
            DATE_TRUNC('month', e.commence_time)::date AS month,
            COUNT(*) AS completed,
            COUNT(CASE WHEN e.opening_home_probability IS NOT NULL THEN 1 END) AS has_opening,
            COUNT(CASE WHEN e.closing_home_probability IS NOT NULL THEN 1 END) AS has_closing
        FROM events e
        JOIN sports s ON s.id = e.sport_id
        WHERE e.status IN ('completed', 'closed')
          AND s.key IN ('baseball_mlb', 'basketball_nba', 'icehockey_nhl', 'baseball_mlb_preseason')
        GROUP BY s.key, month
        ORDER BY s.key, month
    """))
    monthly_data = [
        {"sport_key": r.key, "month": str(r.month), "completed": r.completed,
         "has_opening": r.has_opening, "has_closing": r.has_closing}
        for r in monthly
    ]

    # Events with scores but no probability at all
    no_prob = await db.execute(text("""
        SELECT s.key, COUNT(*) AS n
        FROM events e
        JOIN sports s ON s.id = e.sport_id
        WHERE e.status IN ('completed', 'closed')
          AND e.home_score IS NOT NULL AND e.away_score IS NOT NULL
          AND e.opening_home_probability IS NULL
          AND e.closing_home_probability IS NULL
        GROUP BY s.key
        ORDER BY n DESC
        LIMIT 20
    """))
    no_prob_data = [{"sport_key": r.key, "count": r.n} for r in no_prob]

    # All statuses for key sports
    status_dist = await db.execute(text("""
        SELECT s.key, e.status, COUNT(*) AS n
        FROM events e
        JOIN sports s ON s.id = e.sport_id
        WHERE s.key IN ('baseball_mlb', 'basketball_nba', 'icehockey_nhl',
                        'baseball_mlb_preseason', 'basketball_ncaab')
        GROUP BY s.key, e.status
        ORDER BY s.key, n DESC
    """))
    status_data = [
        {"sport_key": r.key, "status": r.status, "count": r.n}
        for r in status_dist
    ]

    # Check for non-completed MLB events that look like they should be completed
    stuck_mlb = await db.execute(text("""
        SELECT e.status, COUNT(*) AS n,
            MIN(e.commence_time)::date AS earliest,
            MAX(e.commence_time)::date AS latest,
            COUNT(CASE WHEN e.home_score IS NOT NULL THEN 1 END) AS has_scores
        FROM events e
        JOIN sports s ON s.id = e.sport_id
        WHERE s.key = 'baseball_mlb'
          AND e.status != 'completed'
          AND e.commence_time < NOW() - INTERVAL '1 day'
        GROUP BY e.status
        ORDER BY n DESC
    """))
    stuck_data = [
        {"status": r.status, "count": r.n,
         "earliest": str(r.earliest), "latest": str(r.latest),
         "has_scores": r.has_scores}
        for r in stuck_mlb
    ]

    return {
        "per_sport": per_sport,
        "monthly_key_sports": monthly_data,
        "no_prob_top20": no_prob_data,
        "status_distribution": status_data,
        "stuck_mlb_events": stuck_data,
    }


@router.post("/calibration/rescue")
async def calibration_rescue(
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
    secret: str = Query(""),
    limit: int = Query(50000),
):
    """Run Part C rescue directly — admin only.

    Executes the task's OWN Part C statement (``_part_c_calibration_sql``), so
    this route and the beat cannot disagree about what a calibration price is.

    It used to carry a private copy that had drifted from Part C in all three
    places that matter: no event link, no closing-line boundary, no source scope.
    It wrote the LAST snapshot ever recorded onto every resolved row whose price
    still equalled its opening — DataGolf model legs, elections, weather — so a
    DataGolf winner forecast at 0.10 before the tournament was rewritten to its
    final-round 0.95, and nothing downstream would ever revisit it, because the
    row no longer equals its opening. A price captured after the answer is not a
    forecast (ruling 103). Part C's docstring says why non-event markets are out:
    for them opening is the honest price and a later quote is the settlement.
    """
    _check_admin_secret(secret, request=request)

    from app.tasks.backfill_winners import _part_c_calibration_sql

    # Part C selects at most 2,000 stuck rows per statement and the beat loops
    # until a statement changes nothing; the route does the same, bounded by
    # ``limit`` instead of by the beat's wall clock.
    rescued = 0
    while rescued < limit:
        batch = await db.execute(text(_part_c_calibration_sql()))
        await db.commit()
        if batch.rowcount == 0:
            break
        rescued += batch.rowcount

    return {"rescued": rescued, "limit": limit}


async def _read_staged_disclosure(db: AsyncSession, *, now: float) -> dict:
    """#2007 — the ``staged`` block, read once per dyno per TTL.

    Two primary-key reads of ``durable_state_snapshots``: the staged futures
    cursor (for ``staged_at`` — the instant the futures bank last advanced) and
    the phase ledger (for the drift gauges). Both are bounded by
    ``read_snapshot``'s own ``statement_timeout``.

    **Every failure path returns a disclosure, never an exception and never an
    absence.** :func:`availability_floor` refuses ``fresh`` on an unmeasured
    block, so a read that breaks costs the page a word, not a number — which is
    the correct direction and the whole point of ruling (b).

    ``max_age_s`` is deliberately enormous. This is not a servability check: an
    ANCIENT bank is exactly the fact being disclosed, and refusing to read it
    past an age bound would hide the only case that matters.
    """
    from app.utils.calibration_staged_disclosure import build_disclosure, unmeasured

    cached = _staged_cache.get("data")
    if isinstance(cached, dict) and (now - _staged_cache["timestamp"]) < STAGED_DISCLOSURE_TTL_S:
        return cached

    # CAL-P1216. The cursor's IDENTITY (generation + roster digest) is captured
    # on this same read and stashed beside the disclosure, never fetched
    # separately: it is two fields of the envelope already in hand, and a second
    # read of the same row to get them would double this function's database
    # cost for nothing. Cleared first so a read that fails cannot leave the
    # previous generation's identity behind it — a stale identity is the one
    # input that could attach a census to the wrong build.
    _staged_cache["identity"] = None

    try:
        from app.services.durable_snapshots import read_snapshot
        from app.tasks.calibration_main_build import (
            LEDGER_IDENTITY,
            STAGED_FUTURES_IDENTITY,
        )
        from app.utils.calibration_coverage_consumer import (
            cursor_identity as _cursor_identity,
        )
        from app.utils.calibration_phase_ledger import PHASE_LEDGER_SCHEMA
        from app.utils.calibration_staged_futures import STAGED_FUTURES_SCHEMA

        _forever = 3650 * 86400
        bank = await read_snapshot(
            db,
            STAGED_FUTURES_IDENTITY,
            expected_version=STAGED_FUTURES_SCHEMA,
            max_age_s=_forever,
        )
        ledger = await read_snapshot(
            db, LEDGER_IDENTITY, expected_version=PHASE_LEDGER_SCHEMA, max_age_s=_forever
        )
        # ``ok``, not ``envelope is not None``. A ``wrong_version`` read still
        # carries an envelope (tier 3 below relies on exactly that), and taking
        # its ``generated_at`` would date this bank from some other artifact's
        # row. Version, checksum and completeness must all hold or the honest
        # answer is that the bank could not be read.
        if not bank.ok or bank.envelope is None:
            disclosure = unmeasured(f"staged_cursor_unreadable: {bank.status}")
        elif not ledger.ok or ledger.envelope is None or not isinstance(
            ledger.envelope.payload, dict
        ):
            disclosure = unmeasured(f"phase_ledger_unreadable: {ledger.status}")
        else:
            disclosure = build_disclosure(
                ledger_stages=ledger.envelope.payload.get("stages"),
                staged_generated_at=bank.envelope.generated_at,
            )
            # Only from a bank that passed the ``ok`` test above. A
            # ``wrong_version`` read still carries an envelope, and taking an
            # identity off one would name a generation from some other
            # artifact's row — the same trap the ``ok`` check exists for.
            _staged_cache["identity"] = _cursor_identity(bank.envelope.payload)
    except Exception as exc:  # noqa: BLE001 — reported, never swallowed (Q297)
        logger.warning("calibration: staged disclosure read failed", exc_info=True)
        disclosure = unmeasured(f"read_raised: {type(exc).__name__}")

    _staged_cache["data"] = disclosure
    _staged_cache["timestamp"] = now
    return disclosure


async def _read_published_coverage_census(*, now: float) -> Optional[dict]:
    """The out-of-band coverage census, memoised per dyno. Never raises (CAL-P1216).

    One bounded Redis GET at most every :data:`COVERAGE_CENSUS_TTL_S`, taken once
    per request at step 0 rather than inside ``_serve`` — see the note on
    :data:`_coverage_cache`.

    Async and bounded, through the same shared client the main tier uses: Queue
    271 removed synchronous ``get_redis_client().get()`` from this handler
    because it blocked the event loop for the whole read (gotcha #39), and a
    supporting census is the last thing entitled to put it back. The VALIDATION
    still belongs to the producer's own ``read_published`` — see
    :class:`~app.utils.calibration_coverage_consumer._PrefetchedRedis`.

    ``None`` is the expected answer, not a failure: the walk is operator-invoked
    (``POST /api/admin/repairs/coverage-rung-census``) and publishes only a
    COMPLETE roster-stamped pass, so for most of the census's life there is
    nothing here.
    """
    if _coverage_cache["read"] and (now - _coverage_cache["timestamp"]) < COVERAGE_CENSUS_TTL_S:
        return _coverage_cache["data"]

    published = None
    try:
        # The key from its own home — the module that publishes it — so the
        # reader and the writer cannot name two different keys.
        from app.tasks.census_coverage_rungs import PUBLISHED_KEY
        from app.utils import request_cache as _rc
        from app.utils.calibration_coverage_consumer import parse_published

        rc = await _rc.get_shared_async_redis()
        res = await _rc.bounded_redis_call(lambda: rc.get(PUBLISHED_KEY))
        # ``res.value`` unguarded, deliberately. A MISS and a FAILURE both carry
        # ``value=None`` and ``parse_published`` refuses ``None`` — so an
        # ``is_ok`` branch here is one no test can distinguish from its absence
        # (measured: the mutant survived). The validation lives in one place
        # rather than being half-restated as a status check.
        published = parse_published(res.value)
    except Exception as exc:  # noqa: BLE001 — a supporting census never breaks the page
        logger.warning("coverage census read failed: %s", exc)
        published = None

    _coverage_cache["data"] = published
    _coverage_cache["timestamp"] = now
    _coverage_cache["read"] = True
    return published


@router.get("/calibration")
async def public_calibration(
    db: AsyncSession = Depends(get_db),
):
    """Public calibration data for the /calibration page.

    Served from Redis (precomputed by precompute_calibration_main task every 1h).
    Falls back to in-process cache, the durable snapshot, and then a truthful
    dated last-good. There is no fifth tier: this handler NEVER builds.

    Queue 271 (#1459/#1197) hardening:
    * The Redis read is a *shared async* client + a hard-bounded op — no more
      SYNCHRONOUS ``get_redis_client().get()`` on the async event loop (gotcha
      #39), which blocked the loop for the whole read.
    * On a Redis *failure* (stall/error) a usable in-process/last-good payload is
      served instead of recomputing during flakiness.

    Queue 300B Item 0 — the request path is no longer a build authority:
    * ``compute_calibration_payload`` is the ~22-minute canonical futures CTE.
      A deadline around it bounded how long ONE request waited; it did not bound
      what the request STARTED. The abandoned backend kept running past the
      client, holding its xmin — which is the orphan/bloat shape #1479 records.
      An anonymous GET must never be able to launch that.
    * ``?bust=1`` is gone with it. It was an unauthenticated recompute trigger
      hiding behind ``include_in_schema=False``, and hidden is not authenticated.
      The recompute rail that survives is the admin-authenticated one
      (``/api/admin/calibration/mce?bust=true``), which QUEUES the heavy task and
      returns — it never runs the query inline.
    * So this endpoint has exactly three honest answers: fresh, dated-degraded,
      or the typed 503 + Retry-After. Concurrent requests start zero builds
      because there is no build to start.
    """
    import json as _json

    from app.utils import request_cache as _rc
    from app.utils.availability_envelope import (
        AVAILABILITY_DEGRADED,
        AVAILABILITY_EMPTY,
        AVAILABILITY_FIELD,
        AVAILABILITY_FRESH,
        AVAILABILITY_STALE,
        declare as _declare,
        never_stronger as _never_stronger,
    )
    from app.utils.calibration_coverage_bridge import ensure_census as _ensure_census
    from app.utils.calibration_coverage_consumer import attach_coverage_census
    from app.utils.calibration_publish_gate import (
        SERVE_MAX_AGE_S,
        payload_age_s,
        producer_stall,
        snapshot_verdict,
    )
    from app.utils.calibration_staged_disclosure import (
        STAGED_FIELD,
        availability_floor as _staged_floor,
        unmeasured as _staged_unmeasured,
    )

    _lg_key = "calibration:main"

    # #2007. Populated below, before any tier can answer. Until then it is an
    # explicit "not read", never an empty dict — an absent disclosure and a
    # healthy one must not look alike, and this value can reach ``_serve`` if a
    # tier is ever inserted above the read.
    staged_block: dict = _staged_unmeasured("not_read")

    # Queue 297 Item 1: ONE absolute budget for the whole handler. Each tier below
    # already had its own bound, but the reported failure was ~18s of opaque
    # spinning — two ~9s compute attempts, each individually legal. A whole-request
    # budget is the only thing that catches that shape.
    _started = time.monotonic()

    def _remaining_ms() -> float:
        return _rc.CALIBRATION_ROUTE_BUDGET_MS - (time.monotonic() - _started) * 1000

    def _expected_version():
        try:
            from app.tasks.precompute_calibration import CALIBRATION_POPULATION_VERSION

            return CALIBRATION_POPULATION_VERSION
        except Exception:  # noqa: BLE001 — a version we can't read isn't a mismatch
            return None

    def _compatible_versions() -> tuple[str, ...]:
        """The operator's explicit rollover declaration, or nothing.

        CAL-P070 / #1955. A version bump used to take this page DARK for the
        length of one build: the dyno boots expecting the new version, every
        cached artifact still carries the old one, all four tiers refuse in the
        same instant and the answer is a 503 (tried 2026-08-02, reverted the same
        hour). The ratified rollover contract has always said what should happen
        instead — ``deploy-before-candidate`` serves the predecessor as
        ``previous_degraded``: dated, provenanced, read-only — and no code
        implemented it, so the contract passed 26/26 while production went dark.
        This is the wire.

        Empty is the safe default and the honest one: an unreadable declaration
        is not a declaration, so the page refuses exactly as it does today.
        """
        try:
            from app.tasks.precompute_calibration import (
                COMPATIBLE_PREVIOUS_POPULATION_VERSIONS,
            )

            return tuple(COMPATIBLE_PREVIOUS_POPULATION_VERSIONS)
        except Exception:  # noqa: BLE001 — no declaration => no compatibility
            return ()

    def _serve(payload: dict, availability: str) -> dict:
        """The ONE exit for every payload this endpoint returns (#1680).

        Three things happen here and nowhere else, so no tier can forget any:

        1. **The producer declares itself.** ``producer`` carries the artifact's
           age, the beat cadence, how many publishes were missed and the named
           threshold — on every answer, not only the dated ones. A ``fresh``
           response that quietly means "under seven days" is exactly how a
           four-day publishing outage kept reading as healthy.
        2. **A stalled producer weakens the declaration.** ``fresh`` is bounded
           by ``SERVE_MAX_AGE_S`` (7d) because that is when the durable copy
           expires — a sensible bound for *serving*, and a nonsense one for a
           task that runs hourly. Past :data:`PRODUCER_STALL_AGE_S` the honest
           word is ``stale``, and ``never_stronger`` guarantees this can only
           ever move the claim down: a ``degraded`` payload stays ``degraded``.

        Not a 503. Ruling CAL-P017 (Alex, 2026-08-08) is standing and load-
        bearing here: every tier was once bounded by the same constant, they all
        refused in the same instant, and /calibration went dark. Stale-with-
        declaration beats dark. This adds a word, never a refusal — and the
        1-4 min post-release 503 (``_unavailable``) is a different path
        entirely, untouched.
        """
        out = dict(payload)
        stall = producer_stall(out)
        out["producer"] = stall
        if stall["stalled"]:
            availability = _never_stronger(availability, AVAILABILITY_STALE)
        # 3. **The ARTIFACT dates its own inputs** (#2007, CAL-P076). ``producer``
        #    above answers "is the publisher running"; it cannot answer "are the
        #    numbers it published re-read". Measured 2026-08-19: a curve whose
        #    futures bank had not advanced in six hours served ``fresh`` /
        #    ``beats_missed: 0`` / ``stalled: false`` on a two-minute-old
        #    ``generated_at``, because the staged bank is complete-forever and
        #    every beat re-serialises it. Publishing is not freshness. The
        #    ``staged`` block carries ``staged_at`` and ``units_drifted``, and a
        #    bank frozen over drift — or a disclosure that could not be read at
        #    all — cannot be called ``fresh``. Downgrade only: ``never_stronger``.
        out[STAGED_FIELD] = staged_block
        floor = _staged_floor(staged_block)
        if floor is not None:
            availability = _never_stronger(availability, floor)
        # 4. **The curve scores itself** (CAL-P998, D46 = A). ``cells at bar`` is
        #    the number this program is steered by, and until now it existed only
        #    while `backend/scripts/calibration_scorecard.py` was running — so the
        #    measurement bus read a different cut off `by_category` and the two
        #    figures looked like a contradiction. Both cuts are now computed here,
        #    from THIS payload, with the bars that produced them.
        #
        #    Computed at the exit rather than baked in by the producer for the
        #    same reason `producer` is: a score carried inside the artifact
        #    survives into the dated fallback tiers still describing whichever
        #    curve was current when it was baked. Derived from `out` means a
        #    stale copy is scored as the stale copy it is. Cost is ~2 ms against
        #    a ~470 KB serialisation (measured on the q269 payload, 2,134
        #    buckets); it declares no availability, because a score is a
        #    statement about the numbers, not about whether they arrived.
        out[_scoring.SCORECARD_FIELD] = _score_payload(out)
        # 5. **The payload names its own sources** (#3357, CAL-P1025). ``by_source``
        #    was keyed by an internal source key and carried no display name
        #    anywhere, so every surface kept its own hand-maintained translation
        #    map and each one fell behind the next time the data side added a
        #    source — ``datagolf`` reached readers as a raw lowercase database
        #    key, in the default view, for about three weeks.
        #
        #    The FIFTH envelope key, and it joins deliberately rather than by
        #    accident (the enumeration in `test_calibration_field_completeness_
        #    257.py` exists to force exactly that). It is a serve-time key for a
        #    different reason than its four siblings: not a claim about *now*,
        #    but a *vocabulary* — presentation, not measurement. Which is also
        #    why the rows themselves are left byte-identical: the route is a
        #    serving tier, not a second builder, and a display string has no
        #    business inside a measurement row.
        #
        #    At the exit rather than in the producer: `precompute_calibration`
        #    is frozen under D45, and a name baked into the artifact would ride
        #    into the dated fallback tiers unchanged — so this touches no
        #    fingerprint and forces no rebuild.
        out[SOURCE_LABELS_FIELD] = _source_label_map(out.get("by_source"))
        # 6. **The census the build could not take** (CAL-P1216, #1544/#997).
        #    `COVERAGE_CENSUS_ENABLED` is False and must stay False — flipping it
        #    fuses the rung columns into the staged unit statement whose TEXT
        #    `staged_unit_fingerprint()` hashes, invalidating every banked unit
        #    and freezing publication until all 128 rebuild (ruling 009). So the
        #    eleven rungs are walked out of band and reconciled onto the payload
        #    HERE, which is also where they belong on the merits: whether a
        #    published census may be attached depends on which tier answered and
        #    which generation its copy came from, and a builder knows neither.
        #
        #    The SIXTH key, and unlike its five siblings it is not a new one —
        #    it REPLACES a value the builder wrote. That is the stronger claim,
        #    so it carries the stronger guard: the replacement happens only when
        #    the builder's own census is the explicit `unavailable` placeholder
        #    AND `reconcile()` has proved the published walk describes this
        #    payload's generation and roster. Every other case returns the
        #    payload object unchanged, byte for byte. A payload that cannot be
        #    vouched for keeps saying so.
        out = attach_coverage_census(
            out, published=coverage_published, cursor=coverage_cursor
        )
        return _declare(out, _never_stronger(out.get(AVAILABILITY_FIELD), availability))

    def _degraded(
        payload: dict, reason: str, verdict=None, availability: str = AVAILABILITY_STALE
    ) -> dict:
        """A last-good copy, marked stale and dated so the page can say how old it is.

        Never presented as current: ``status`` is always ``stale`` and the age is
        explicit, so the banner can render "as of <time>" rather than implying the
        numbers are live.

        Ruling 025: every construction of this shape IS the act of serving a
        dated substitute, so it carries the ``availability`` declaration too. The
        default is ``stale`` because what these tiers serve is a WHOLE copy of
        the pool that is merely old; a caller serving something incomplete or
        unvalidated passes ``degraded`` explicitly. This is computed at the
        construction site of the response — it is NOT a map from ``cache.status``
        (clause 2 forbids exactly that), which is why the value is an argument
        the serving tier chooses rather than something read back off ``cache``.

        Q330 / B1 defect 1 — **a re-wrap may weaken a declaration, never heal
        one.** Some payloads reaching here have already been classified by the
        tier that admitted them: the process-local fallback below re-wraps
        whatever the main tier memoized, which may be a shape-unvalidated copy
        stamped ``degraded``. This function's own default is ``stale``, computed
        from the only thing IT knows (the copy is old) — so without the clamp an
        incomplete payload came out the far side promising a whole one. The
        content is identical either way; only the claim about it improved, which
        is the direction that turns a disclosure into a lie.
        """
        # Queue 300C: a last-good/durable copy can predate the coverage census.
        # Absent is not zero — mark it explicitly unavailable so the page cannot
        # read "no census" as "nothing was excluded".
        out = dict(_ensure_census(payload, reason="payload_predates_census"))
        cache = {"status": "stale", "reason": reason}
        if verdict is not None:
            if verdict.age_s is not None:
                cache["age_s"] = round(verdict.age_s)
            if verdict.generated_at:
                cache["generated_at"] = verdict.generated_at
            # A predecessor artifact must SAY it is one. Serving q267 numbers
            # while the build is labelled q268 and declaring only "stale" would
            # be a true statement standing in for the load-bearing one.
            if getattr(verdict, "is_previous_version", False):
                cache["population_version"] = verdict.population_version
                cache["expected_population_version"] = _expected_version()
                cache["version_relation"] = "previous"
        elif isinstance(payload.get("generated_at"), str):
            cache["generated_at"] = payload["generated_at"]
        out["cache"] = cache
        return _serve(out, availability)

    def _previous_version(payload: dict, verdict, reason: str) -> dict:
        """Serve a DECLARED-compatible predecessor: dated, degraded, read-only.

        ``read_only`` is the contract's word and it is the reason this is a
        function rather than three call sites. Every other dated tier ends with
        ``remember_last_good`` + a process-cache seed, which is right for a copy
        of the CURRENT population and wrong here: promoting a predecessor into
        the current version's caches is ``may_seed_current``, which the rollover
        contract forbids in every case that serves one. So this path persists
        NOTHING. The cost is one Redis GET per request while the first build
        under the new version runs; the alternative is the previous version
        outliving its own rollover window because we kept re-saving it.
        """
        logger.warning(
            "calibration: serving DECLARED-compatible predecessor %r (expected %r, "
            "reason=%s) — dated, degraded and read-only until the first build "
            "under the current version publishes",
            verdict.population_version, _expected_version(), reason,
        )
        return _degraded(payload, reason, verdict, availability=AVAILABILITY_DEGRADED)

    def _unavailable(reason: str) -> JSONResponse:
        """The typed unavailable response — honest, actionable, never opaque.

        Still a 503 (the semantics are right and Retry-After is meaningful), but
        the body is structured so the page renders a dated "temporarily
        unavailable, retry" state instead of a bare "Failed to load".

        Q330 / B1 defect 2 — **why this RETURNS a response instead of raising.**
        Ruling 025's promise is that a client reads ONE field across all five
        outcomes. Raising ``HTTPException(detail={...})`` cannot keep it: FastAPI
        serializes the detail nested, so the four served answers put
        ``availability`` at the top level of the body and the refusal put it at
        ``detail.availability``. A real HTTP client therefore had to special-case
        exactly the path that is hardest to reach and hardest to test — and a
        primitive with one exception is not a primitive. Composing the response
        here is what makes the wire path uniform; the default exception handler's
        envelope is not ours to reshape.

        ``detail`` is kept as a MIRROR of the same body, and that is deliberate
        rather than lazy: the shipped web page reads ``error.detail.status`` /
        ``.reason`` / ``.message`` to render its "temporarily unavailable" state
        (``frontend/app/calibration/page.tsx``), so dropping the key would take
        down the exact user-facing surface #1680 is about, on a queue whose whole
        point is that the page must not go dark. New readers use the top level;
        the mirror is compatibility, not a second contract.
        """
        # CAL-P1191 (#997): the advice is a property of the reason, not of the
        # status code. See ``UNAVAILABLE_ADVICE`` for why only the transient
        # reason is allowed to say "shortly".
        retry_after_s, message = unavailable_advice(reason)
        body = {
            "status": "unavailable",
            # Ruling 025: nothing was served, and the refusal says so in the
            # same vocabulary as every other answer this endpoint gives, so a
            # client has one field to read across all five outcomes instead
            # of a special case for the failure.
            "availability": AVAILABILITY_EMPTY,
            "reason": reason,
            "retry_after_s": retry_after_s,
            "message": message,
        }
        return JSONResponse(
            status_code=503,
            content={**body, "detail": dict(body)},
            # The header and the field are ONE number read twice — a client
            # that trusts the header and a client that reads the body must not
            # be told two different things.
            headers={"Retry-After": str(retry_after_s)},
        )

    now = time.time()

    # 0. #2007 — read the staged bank's as-of BEFORE any tier answers, because
    #    every tier ends in ``_serve`` and every answer must carry it. Memoised
    #    for STAGED_DISCLOSURE_TTL_S so tier 1 (process memory, no database work)
    #    keeps that property. Cannot raise; a failed read becomes an unmeasured
    #    disclosure, which refuses ``fresh``.
    staged_block = await _read_staged_disclosure(db, now=now)
    # 0a. CAL-P1216 — the coverage census and the cursor identity it must
    #     reconcile against, both read BEFORE any tier answers and for the same
    #     reason ``staged_block`` is: every tier ends in ``_serve``. The identity
    #     is a by-product of the read above, so this costs one memoised Redis GET
    #     and no extra database work.
    coverage_published = await _read_published_coverage_census(now=now)
    coverage_cursor = _staged_cache.get("identity")

    # 0b. The shared store's CURRENT ``main`` bytes, read ONCE and used twice:
    #     by the memo gate immediately below, and by the main tier at step 2.
    #
    #     CERT-2299 moved this read ABOVE the memo. The memo used to be a true
    #     short-circuit — it answered without consulting anything shared — and
    #     that is precisely why it could serve a superseded artifact: it had no
    #     way to learn that somebody had published. Reading first costs one GET
    #     of a bounded key; it does NOT cost a decode, which is the expensive
    #     part (gotcha #38) and is still skipped on a memo hit.
    #
    #     ``_redis_failed`` keeps its exact prior meaning — a genuine Redis
    #     failure, not a clean miss (Queue 300B) — because tier 2b reads it to
    #     decide whether the durable last-good is worth attempting.
    main_raw: Any = None
    _redis_failed = False
    try:
        rc = await _rc.get_shared_async_redis()
        res = await _rc.bounded_redis_call(lambda: rc.get("bainluck:calibration:main"))
        main_raw = res.value if res.is_ok else None
        _redis_failed = res.is_failure
    except Exception:
        _redis_failed = True

    # ``None`` when the key is absent AND when the read failed — the two are the
    # same thing to the memo (CERT-2308: neither is a positive read of the
    # current artifact), and ``_redis_failed`` still separates them for tier 2b,
    # which needs to know whether the durable last-good is worth attempting.
    current_fingerprint = main_artifact_fingerprint(main_raw)

    # 1. In-process cache (survives between requests on same dyno). Admission is
    #    ``_memo_may_answer``, and since CERT-2308 it is ONE positive rule: the
    #    memo answers only while the bytes it was decoded from are still the
    #    bytes the shared store holds. Stale-marked copies were already excluded
    #    (Queue #284 Item 3); the artifact-age bound (#4072) and the wall-clock
    #    TTL are both gone, because neither could answer the question that
    #    actually decides — has somebody else published? Compute behavior is
    #    unchanged.
    #
    #    Ruling 025: this tier re-derives the declaration from the CONTENT it is
    #    about to serve rather than replaying whatever the producing tier
    #    stamped. The memo can only hold an unmarked copy admitted by the main
    #    tier, and "it was fresh when I stored it" is a claim about the past.
    #    Age only — no shape re-check, for the reason recorded at the main tier
    #    below.
    memo_age = payload_age_s(_cache["data"])
    if _memo_may_answer(
        _cache["data"],
        current_fingerprint=current_fingerprint,
        memo_fingerprint=_cache.get("source"),
    ):
        if _cache["data"].get("availability") == AVAILABILITY_DEGRADED:
            # A memo cannot HEAL. The copy stored here was already declared
            # unvalidated by the tier that admitted it, and re-deriving purely
            # from age would silently upgrade it to "fresh" — an incomplete
            # payload with a recent timestamp is recent and still incomplete.
            # Only a new read of the primary pool can clear this.
            memo_state = AVAILABILITY_DEGRADED
        elif memo_age is None:
            # Unknown age is not zero (gotcha #53's shape): content this process
            # cannot date is not content it can call fresh.
            memo_state = AVAILABILITY_DEGRADED
        else:
            memo_state = (
                AVAILABILITY_FRESH if memo_age <= SERVE_MAX_AGE_S else AVAILABILITY_STALE
            )
        return _serve(_cache["data"], memo_state)

    # 2. Redis precomputed cache (survives deploys) — the bytes were fetched at
    #    step 0b with a hard-bounded op, so a Redis stall can never block the loop
    #    or the router, and the memo gate and this tier can never disagree about
    #    what the store holds: there is one read and they both use it.
    try:
        if main_raw is not None:
            # Queue 300B: a MALFORMED value is a miss, not a Redis failure.
            # Previously this decode ran bare inside the tier's outer try, so a
            # truncated/corrupt ``main`` (an eviction mid-write, a partial read)
            # set ``_redis_failed`` and skipped tier 2b — meaning one poisoned
            # key took the perfectly healthy ``last_good`` sibling down with it.
            # Nothing surfaced it before, because the request then fell through
            # to the cold compute and served a curve anyway.
            try:
                data = _json.loads(main_raw)
            except Exception:
                logger.warning(
                    "calibration: main key is not decodable JSON — treating as a "
                    "miss so the last-good tier still runs",
                )
                data = None
        else:
            data = None

        if isinstance(data, dict):
            # C111 P2: check the population contract at THIS tier too, not just on
            # last-good. Scope is deliberately narrow — only a version mismatch is
            # rejected here. ``main`` is written by our own publisher, which now
            # runs the stricter publish gate at WRITE time, and its 2h TTL bounds
            # its age; re-validating shape on read would mean a payload-shape
            # addition could reject a freshly published copy and degrade the page,
            # which is the exact failure this queue exists to end. The durable
            # last-good gets the full check because it can be ancient and written
            # under a different contract.
            main_verdict = snapshot_verdict(
                data,
                expected_version=_expected_version(),
                max_age_s=SERVE_MAX_AGE_S,
                compatible_versions=_compatible_versions(),
            )
            if main_verdict.is_previous_version:
                return _previous_version(
                    data, main_verdict, "population_version_superseded"
                )
            if main_verdict.status != "wrong_version":
                # Queue 324 / ruling 025 — THE HOLE THIS CLOSES. The condition
                # above accepts three verdicts, not one: ``ok``, ``too_old`` and
                # ``malformed``. Only ``ok`` is the primary pool answering; the
                # other two were served here **unmarked** — no ``cache`` block,
                # no provenance, indistinguishable from a current curve — and the
                # inline justification for that was *"its 2h TTL bounds its
                # age"*, an assumption the consumer held about the producer. The
                # producer stopping is precisely the failure mode in play
                # (#1680), so the assumption fails exactly when it matters.
                #
                # What does NOT change: none of these are rejected. Refusing on
                # shape at this tier is what Queue 300B deliberately ruled out —
                # a payload-shape addition would blank the page for a reason that
                # is not a data problem. Declaring is not refusing.
                if main_verdict.status == "too_old":
                    # A WHOLE copy of the pool, past the age bound. Stale is the
                    # honest word and the dated banner is the right rendering, so
                    # it goes through the same construction as every other dated
                    # tier rather than getting a bespoke one.
                    degraded = _degraded(data, "main_key_over_age", main_verdict)
                    _cache["data"] = degraded
                    _cache["timestamp"] = now
                    _cache["source"] = None
                    _rc.remember_last_good(_lg_key, degraded)
                    return degraded
                # Queue 300C: same guard as the stale tiers. A ``main`` key
                # written by the last pre-census build is fresh and correct for
                # the curve, but carries no census — say so explicitly.
                data = _ensure_census(data, reason="payload_predates_census")
                if main_verdict.status != "ok":
                    # Shape-unvalidated (``malformed``): possibly partial, and
                    # this build cannot vouch for it. Not old, so ``cache`` stays
                    # untouched — calling a fresh payload "stale" would be a
                    # second false statement, not a correction — but the envelope
                    # says plainly that what you are looking at is not a copy we
                    # could validate.
                    logger.warning(
                        "calibration: main key served UNVALIDATED and declared "
                        "degraded (%s: %s)",
                        main_verdict.status, main_verdict.reason,
                    )
                    data = _serve(data, AVAILABILITY_DEGRADED)
                else:
                    data = _serve(data, AVAILABILITY_FRESH)
                _cache["data"] = data
                _cache["timestamp"] = now
                # CERT-2299: the ONE memo write whose copy tier 1 can actually
                # serve, and therefore the one that must record where it came
                # from. Every other writer below stores a stale-marked copy,
                # which tier 1 refuses on its own account (Queue #284 Item 3).
                _cache["source"] = current_fingerprint
                _rc.remember_last_good(_lg_key, data)
                return data
            logger.warning(
                "calibration: main key rejected (%s: %s) — falling back to last-good",
                main_verdict.status, main_verdict.reason,
            )
    except Exception:
        # The bounded GET already happened at step 0b and set ``_redis_failed``;
        # anything raising here is decode/verdict work, which Queue 300B says is
        # a miss rather than a Redis failure. Do NOT reassign ``_redis_failed``:
        # doing so would take the healthy ``last_good`` sibling down with one
        # poisoned ``main``, which is the exact regression Queue 300B closed.
        logger.warning("calibration: main tier failed after the read", exc_info=True)

    # 2b. Clean miss of the FRESH key (Redis healthy, ``main`` key just absent —
    #     the observed failure: the hourly precompute timed out for >2h and the 2h
    #     TTL expired). Before paying a cold compute, serve the DURABLE last-good
    #     key the precompute writes on every successful publish (Queue 272 #1459).
    #     It is served ``stale`` with its own generated_at so freshness is honest,
    #     and cached in-process so subsequent same-dyno reads are instant. Queue
    #     300B: no caller can skip this tier any more — there is nothing below it
    #     to skip TO except the durable read and an honest 503.
    if not _redis_failed:
        try:
            rc = await _rc.get_shared_async_redis()
            lg = await _rc.bounded_redis_call(
                lambda: rc.get("bainluck:calibration:main:last_good")
            )
            if lg.is_ok:
                data = _json.loads(lg.value)
                # Queue 297 Item 1: only a TRUSTWORTHY last-good may be served. A
                # cross-process durable key can be malformed, written by an older
                # population version, or simply ancient — serving any of those as
                # "the calibration curve" is the dishonesty this item closes. A
                # rejected copy falls through to the cold compute below.
                verdict = snapshot_verdict(
                    data,
                    expected_version=_expected_version(),
                    max_age_s=SERVE_MAX_AGE_S,
                    compatible_versions=_compatible_versions(),
                )
                if verdict.is_previous_version:
                    return _previous_version(
                        data, verdict, "main_key_absent_version_superseded"
                    )
                if verdict.is_servable:
                    # Queue #284 Item 3: build the stale-marked copy BEFORE it is
                    # memoized, so a later same-dyno Tier-1 hit cannot serve an
                    # unmarked (falsely-fresh) copy. The process cache and the
                    # durable last-good both store the marked payload.
                    degraded = _degraded(data, "main_key_absent", verdict)
                    _cache["data"] = degraded
                    _cache["timestamp"] = now
                    _cache["source"] = None
                    _rc.remember_last_good(_lg_key, degraded)
                    return degraded
                logger.warning(
                    "calibration: durable last-good rejected (%s: %s)",
                    verdict.status, verdict.reason,
                )
        except Exception:
            # Falling through to the cold compute is the right behavior, but this
            # used to be a silent `pass` — which is how a NameError in the branch
            # above stayed invisible while quietly disabling the whole last-good
            # tier. Never swallow this without saying so.
            logger.warning("calibration: durable last-good read failed", exc_info=True)

    # 3. DURABLE substrate (Queue 298, #1512). Everything above this line is an
    #    accelerator living in one 50MB allkeys-lru Redis: on eviction, on a TLS
    #    failure, or on a fresh dyno, all of it is gone at once — which is how the
    #    public page reached "Failed to load" while a perfectly good snapshot had
    #    been computed hours earlier. This tier is the survivor, and it is
    #    deliberately ABOVE the process-local fallback: durable is the authority,
    #    process memory is only ever an accelerator.
    #
    #    It is cheap (one indexed primary-key read of a bounded payload, bounded
    #    by its own statement_timeout) and it is only paid when the fast tiers
    #    have already failed.
    #
    #    Queue 300B: this is now the ONLY database work the request path does,
    #    and it is a single primary-key read — not a population scan. The route
    #    budget still gates it, so a request that already burned its budget in
    #    Redis answers honestly instead of opening a connection it cannot use.
    if _remaining_ms() > 0:
        try:
            from app.services.durable_snapshots import read_snapshot

            durable = await read_snapshot(
                db,
                "calibration:main",
                expected_version=_expected_version(),
                max_age_s=SERVE_MAX_AGE_S,
            )
            # CAL-P070: a durable row the ENVELOPE refused on version may still
            # be a declared-compatible predecessor. Nothing is relaxed to find
            # out — the envelope's own check keeps biting, and this branch serves
            # only when the payload's ``population_version`` INDEPENDENTLY names
            # a declared predecessor. Two defences that must agree, because the
            # envelope's ``schema_version`` column and the payload's
            # ``population_version`` are written separately and CAN disagree
            # (300B's ``test_durable_wrong_version_does_not_fall_through_to_a_
            # build`` is exactly that row: ancient envelope, current payload) —
            # so a single relaxed check here would have served it.
            if (
                durable.status == "wrong_version"
                and durable.envelope is not None
                and isinstance(durable.envelope.payload, dict)
            ):
                payload = durable.envelope.payload
                verdict = snapshot_verdict(
                    payload,
                    expected_version=_expected_version(),
                    max_age_s=SERVE_MAX_AGE_S,
                    compatible_versions=_compatible_versions(),
                )
                if verdict.is_previous_version:
                    degraded = _previous_version(
                        payload, verdict, "durable_version_superseded"
                    )
                    degraded["provenance"] = durable.envelope.provenance(
                        served_from="durable"
                    )
                    return degraded
            if durable.ok and isinstance(durable.envelope.payload, dict):
                payload = durable.envelope.payload
                # The envelope already proved version, checksum, completeness and
                # age. The SHAPE still gets Q297's full check, because a durable
                # row can be ancient and written under an older payload contract —
                # the same reason the Redis last-good keeps it.
                verdict = snapshot_verdict(
                    payload,
                    expected_version=_expected_version(),
                    max_age_s=SERVE_MAX_AGE_S,
                    compatible_versions=_compatible_versions(),
                )
                if verdict.is_servable:
                    degraded = _degraded(
                        payload,
                        "redis_unavailable_durable" if _redis_failed else "main_key_absent_durable",
                        verdict,
                    )
                    # Additive provenance so an operator (and the page) can see
                    # WHICH tier answered and how old it is — never a silent
                    # substitution dressed up as current.
                    degraded["provenance"] = durable.envelope.provenance(
                        served_from="durable"
                    )
                    _cache["data"] = degraded
                    _cache["timestamp"] = now
                    _cache["source"] = None
                    _rc.remember_last_good(_lg_key, degraded)
                    return degraded
                logger.warning(
                    "calibration: durable snapshot rejected on shape (%s: %s)",
                    verdict.status, verdict.reason,
                )
            elif not durable.missing:
                logger.warning(
                    "calibration: durable snapshot unusable (%s: %s)",
                    durable.status, durable.error,
                )
        except Exception:
            # Never let the durable tier's own failure take down the request —
            # but never swallow it silently either (the Q297 lesson).
            logger.warning("calibration: durable snapshot read failed", exc_info=True)

    # 4. LAST tier: a truthful stale/last-good copy from this process.
    #    Before Queue 300B this only ran when Redis had *failed*, because a clean
    #    miss fell through to a cold compute that had its own last-good rescue in
    #    its except branch. With the compute gone, that rescue has to live here or
    #    a clean miss would 503 past a perfectly serviceable dated copy.
    stale = (
        _cache["data"]
        if isinstance(_cache["data"], dict)
        # Queue 297: age-bound the process-local copy too. Its SHAPE is not the
        # risk (this process served it earlier), but a long-lived dyno could
        # otherwise keep serving a week-old curve as though Redis were merely
        # blipping.
        else _rc.recall_last_good(_lg_key, max_age_s=SERVE_MAX_AGE_S)
    )
    if isinstance(stale, dict):
        return _degraded(stale, "redis_unavailable" if _redis_failed else "cache_miss")

    # 5. LAST RESORT: the newest durable snapshot at ANY age, dated and labelled.
    #
    #    CAL-P017 (Alex, 2026-08-08). Every tier above is bounded by the SAME
    #    constant — the durable read passes SERVE_MAX_AGE_S, snapshot_verdict
    #    re-checks it, and the process/Redis tier passes it again — so all four
    #    refuse in the same instant and the page went from "dated, disclosed and
    #    useful" straight to 503 with nothing in between. That is precisely what
    #    happened at 2026-08-09 03:23Z, seven days after the last publish, and it
    #    is the gap Alex named: SERVE_MAX_AGE_S alone decided when the page went
    #    dark.
    #
    #    The honest-service ruling says degrade to a dated last-known snapshot
    #    behind a banner rather than 503, and the banner already exists —
    #    ``_degraded`` stamps ``cache.status = "stale"`` with ``age_s`` and
    #    ``generated_at``, and the page renders "as of <time> (N ago)". It worked
    #    for the whole week. It just had nothing left to render.
    #
    #    WHAT IS AND IS NOT RELAXED. Only the AGE bound, and only because the age
    #    is disclosed in the same payload: a reader can see a month-old curve is a
    #    month old. The VERSION check stays — a payload built under a different
    #    population contract is not servable at any age, because its numbers do
    #    not mean what the current page says they mean, and no banner fixes that.
    #    Nor does this touch the publish gate: #1517's "a bad build must never
    #    replace a good one" governs what gets WRITTEN, and is untouched here.
    #
    #    CAL-P070 does not relax this tier either, and that is deliberate rather
    #    than an omission: ``compatible_versions`` is passed at the tiers ABOVE,
    #    all of which are bounded by SERVE_MAX_AGE_S, so a declared-compatible
    #    predecessor is servable for as long as an ordinary dated copy is and
    #    refused after — which is exactly the rollover contract's
    #    ``previous-expired-refused`` case. An over-age predecessor is the one
    #    combination nobody has declared anything about, so it stays refused.
    if _remaining_ms() > 0:
        try:
            from app.services.durable_snapshots import read_snapshot
            from app.utils.durable_state import SOURCE_DURABLE

            aged = await read_snapshot(
                db,
                "calibration:main",
                expected_version=_expected_version(),
                # NOT None: both read_snapshot and snapshot_verdict compare
                # ``age_s > max_age_s`` numerically, so None would raise a
                # TypeError, get swallowed by the except below, and quietly
                # reproduce the very 503 this tier exists to prevent. Infinity
                # lifts ONLY the ceiling — the ``age_s < 0`` / future-dated guard
                # and the version check both still bite.
                max_age_s=float("inf"),
            )
            if aged.ok and isinstance(aged.envelope.payload, dict):
                payload = aged.envelope.payload
                verdict = snapshot_verdict(
                    payload,
                    expected_version=_expected_version(),
                    max_age_s=float("inf"),
                )
                if verdict.is_servable:
                    degraded = _degraded(payload, "durable_over_age", verdict)
                    # served_from stays the canonical "durable", NOT a bespoke
                    # tier name: provenance() derives ``dated`` from it
                    # (``served_from in (SOURCE_DURABLE, SOURCE_PROCESS)``), so a
                    # custom value would publish ``dated: False`` for the most
                    # dated copy we ever serve — precisely inverted. The tier is
                    # distinguished where every other tier distinguishes itself,
                    # in the ``cache.reason`` above.
                    degraded["provenance"] = aged.envelope.provenance(
                        served_from=SOURCE_DURABLE
                    )
                    return degraded
                logger.warning(
                    "calibration: over-age durable snapshot still not servable (%s: %s)",
                    verdict.status, verdict.reason,
                )
        except Exception:
            logger.warning(
                "calibration: over-age durable read failed", exc_info=True
            )

    # 6. Nothing anywhere, at any age. There is deliberately no build tier below
    #    this line: the honest 503 IS the answer, and the hourly beat is what
    #    fixes it. See the docstring for why a request may not start the CTE.
    if _remaining_ms() <= 0:
        return _unavailable("route_budget_exhausted")
    return _unavailable("no_trustworthy_snapshot")


# ---------------------------------------------------------------------------
# L2-103 Item 2: per-bucket examples drill-in
# ---------------------------------------------------------------------------

_examples_cache: dict = {}
_EXAMPLES_TTL = 3600
_EXAMPLES_REDIS_TTL = 50 * 3600
_EXAMPLES_EMPTY_REDIS_TTL = 3600
_EXAMPLES_BYPASS_CACHE: ContextVar[bool] = ContextVar("_EXAMPLES_BYPASS_CACHE", default=False)
_PREWARM_LAST_FAILED: set[tuple[str, bool, int]] = set()
_FUTURES_EXAMPLE_SOURCES = {"kalshi", "polymarket", "datagolf"}

# #994: sources sampled from the canonical chain SCOPED to the source's own
# markets (``market_info_extra``), so the request evaluates ~400 markets instead
# of the whole resolved population. That scope is exact only while the source's
# markets are closed under the chain's one cross-source interaction:
# ``ROW_NUMBER() OVER (PARTITION BY cv.vm_id)``. ``vm_id`` is ``m:<market_id>``
# unless the market's group/event has >=3 SAME-source members, and the group and
# event sizes are themselves counted per source — so the only way a scoped run
# can differ from the global one is a ``g:``/``e:`` id shared with another
# source. :data:`_EXAMPLES_SCOPE_CLOSED_SQL` refuses that case before sampling.
# DataGolf on 2026-10-15: 395 resolved markets, 0 with a group_id, 0 with an
# event_id — every vm_id is ``m:``. Kalshi/Polymarket share event ids with each
# other, so they keep the unscoped chain.
_SOURCE_SCOPED_EXAMPLE_SOURCES = {"datagolf"}
_CANDIDATE_CHUNKED_EXAMPLE_SOURCES = {"kalshi", "polymarket"}
_EXAMPLES_FAST_CANDIDATE_MARKETS = 15
_EXAMPLES_CANDIDATE_MARKETS = 60
_EXAMPLES_MAX_VM_MARKETS = 80
_EXAMPLES_EARLY_STOP_MULTIPLIER = 2
_EXAMPLES_EARLY_STOP_MIN_ROWS = 10
_EXAMPLES_SCOPED_MARKET_INFO_EXTRA = "AND fm.source = :source"
# ONE request budget for the scoped branch, measured from handler entry — not a
# cap per statement. Two 20 s per-statement caps let the closure check and the
# sample run 20 s each and answer at ~40 s, past the 30 s Heroku router (Root's
# offline reproduction, 2026-10-15: both statements under their cap, route over
# its wall). So:
#
#   * every statement is armed with ``statement_timeout`` = what is LEFT of
#     ``_EXAMPLES_SCOPED_STATEMENT_WALL_S`` (re-armed before each one), so the
#     server-side work of the whole request sums to at most that wall;
#   * ``_EXAMPLES_SCOPED_DEADLINE_S`` is an event-loop backstop over the same
#     work for what ``statement_timeout`` cannot see — pool checkout (the
#     engine's ``pool_timeout`` defaults to the router's own 30 s), row fetch;
#   * after the backstop cancels, cleanup is waited on for at most
#     ``_EXAMPLES_SCOPED_CLEANUP_S``. 25 + 3 = 28 s, inside the router.
#
# A spent budget is an honest 503 the drill-in renders as "Couldn't load
# examples" — never a query that outlives its request.
_EXAMPLES_SCOPED_STATEMENT_WALL_S = 22.0
_EXAMPLES_SETTLED_SEED_CAP_S = 5.0
_EXAMPLES_SCOPED_DEADLINE_S = 25.0
_EXAMPLES_SCOPED_CLEANUP_S = 3.0
# A statement armed with less than this cannot do useful work; refuse instead.
_EXAMPLES_SCOPED_MIN_STATEMENT_MS = 100
# The clock the budget reads. A module attribute so the guards can drive it.
_examples_clock = time.monotonic
_EXAMPLES_SCOPE_CLOSED_SQL = """
    SELECT EXISTS (
        SELECT 1 FROM futures_markets d
        JOIN futures_markets o
          ON o.group_id = d.group_id AND o.source <> d.source
         AND o.status = 'resolved'
        WHERE d.source = :source AND d.status = 'resolved'
          AND d.group_id IS NOT NULL
    ) OR EXISTS (
        SELECT 1 FROM futures_markets d
        JOIN futures_markets o
          ON o.event_id = d.event_id AND o.source <> d.source
         AND o.status = 'resolved'
        WHERE d.source = :source AND d.status = 'resolved'
          AND d.event_id IS NOT NULL
    ) AS shares_identity
"""


# #994 cost (v5741 live 503 after 22.4 s): the scoped chain in ONE statement is
# QUADRATIC in the source's size. The planner estimates the materialised
# ``ranked_outcomes`` at ~2 rows (the retained production plan says so too), so
# it nests per-row loops over whole CTE scans — ``mode_prices`` re-aggregates all
# of ``normalized`` once per candidate row. On a local real-PG rig shaped like
# DataGolf (150 outcomes/market): 40 markets 0.49 s, 120 markets 4.65 s, 400
# markets did not finish in 120 s.
#
# The rebuild already solved this for the whole population: Stage A reads the
# virtual-question roster (cheap — nothing past ``virtual_market`` runs), and
# each chunk replays the SAME chain under ``frozen_vm_roster`` so its rows are
# exactly the global rows restricted to that chunk. The scoped branch does the
# same over its own source: read the roster, evaluate the bucket chunk by chunk
# (a virtual question never split), and draw the random sample from the union.
# Same chain text, same rows, same uniform sample; the work is linear. Each
# statement is still armed from the one request budget.
# 20, not 40: on the same rig at 400 markets a 40-market chunk answered in 4.1-7.5 s
# and a 20-market chunk in 1.8-3.9 s (the per-chunk work is still quadratic
# inside the chunk; 20 statements of fixed overhead are cheap beside it).
_EXAMPLES_CHUNK_MARKETS = 20


def _examples_roster_sql() -> str:
    """The scoped source's virtual-question roster, as the rebuild's Stage A reads it.

    ``group_sizes``/``event_sizes`` count per (id, source), so this source's
    scoped roster is the global roster restricted to the source.
    """
    from app.tasks.precompute_calibration import _calibration_population_ctes

    return (
        "WITH "
        + _calibration_population_ctes(
            market_info_extra=_EXAMPLES_SCOPED_MARKET_INFO_EXTRA
        )
        + """
            SELECT market_id, vm_id, is_grouped
            FROM virtual_market
            ORDER BY market_id
        """
    )


def _examples_roster_chunks(roster) -> list[list]:
    """Pack roster rows into chunks of about ``_EXAMPLES_CHUNK_MARKETS`` markets.

    A virtual question's markets always share a chunk — ``ROW_NUMBER() OVER
    (PARTITION BY vm_id)`` picks its representative across all of them — so a
    question larger than the cap is one chunk of its own, never split.
    """
    by_vm: dict[str, list] = {}
    for row in roster:
        by_vm.setdefault(row.vm_id, []).append(row)
    chunks: list[list] = []
    current: list = []
    for members in by_vm.values():
        if current and len(current) + len(members) > _EXAMPLES_CHUNK_MARKETS:
            chunks.append(current)
            current = []
        current.extend(members)
    if current:
        chunks.append(current)
    return chunks


def _examples_chunk_sql(wt: bool):
    """Every bucket member inside one frozen roster chunk — no sampling here.

    The SELECT is the single-statement sample's, minus ``ORDER BY RANDOM()
    LIMIT``: the sample is drawn once, uniformly, from the union of the chunks.
    """
    from app.tasks.precompute_calibration import (
        VM_ROSTER_MARKET_INFO_EXTRA,
        _calibration_population_ctes,
    )

    wt_clause = "AND d.price_moved = true" if wt else ""
    return text(
        "WITH "
        + _calibration_population_ctes(
            market_info_extra=VM_ROSTER_MARKET_INFO_EXTRA, frozen_vm_roster=True
        )
        + f"""
            SELECT d.market_id AS market_id, d.outcome_id AS outcome_id,
                fm.name AS market_name, d.outcome_name AS outcome_name,
                d.adj_opening_probability AS price,
                d.is_winner AS is_winner,
                COALESCE(fm.resolution_date, fm.commence_time, fm.updated_at) AS settle_date
            FROM deduped d
            JOIN futures_markets fm ON fm.id = d.market_id
            WHERE d.source = :source
              AND LEAST(FLOOR(d.adj_opening_probability * 10)::int, 9) = :bucket
              {wt_clause}
        """
    )


def _examples_redis_enabled(db: Any) -> bool:
    """Use shared Redis on real AsyncSession requests, never in fake-DB unit tests."""
    return isinstance(db, AsyncSession)


def _examples_redis_key(
    population_version: str, source: str, bucket: int, wt: bool
) -> str:
    return (
        f"bainluck:calibration:examples:v1:"
        f"{population_version}:{source}:{bucket}:{int(wt)}"
    )


async def _read_examples_redis(redis_key: str) -> dict | None:
    """Read cached calibration examples from shared async Redis; fail open."""
    from app.utils import request_cache as _rc

    try:
        client = await _rc.get_shared_async_redis()
        res = await _rc.bounded_redis_call(lambda: client.get(redis_key))
    except Exception:  # noqa: BLE001 — fail open to DB compute
        return None
    if res.status != _rc.OK or not res.value:
        return None
    try:
        parsed = json.loads(res.value)
    except Exception:  # noqa: BLE001 — corrupt cache entry is treated as miss
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("examples"), list):
        return None
    return parsed


async def _write_examples_redis(
    redis_key: str,
    payload: dict,
    *,
    ttl_seconds: int | None = None,
) -> None:
    """Persist a 200 examples payload in shared async Redis; fail open."""
    from app.utils import request_cache as _rc

    ttl = (
        ttl_seconds
        if ttl_seconds is not None
        else (_EXAMPLES_REDIS_TTL if payload.get("examples") else _EXAMPLES_EMPTY_REDIS_TTL)
    )
    try:
        client = await _rc.get_shared_async_redis()
        encoded = json.dumps(payload)
        await _rc.bounded_redis_call(
            lambda: client.set(redis_key, encoded, ex=ttl)
        )
    except Exception:  # noqa: BLE001 — cache write never fails a served response
        return


def _examples_candidate_seeds_sql(wt: bool, *, use_settled_at: bool = True) -> str:
    """Select bounded resolved seed market ids matching source/bucket cleanly."""
    from app.utils.resolution_authority import CALIBRATION_TRUTH_ELIGIBLE_SOURCES_SQL

    settled_clause = "AND fm.settled_at IS NOT NULL" if use_settled_at else ""
    order_col = "fm.settled_at DESC" if use_settled_at else "fm.id DESC"
    wt_prefilter = (
        "AND fo.calibration_probability IS NOT NULL "
        "AND fo.calibration_probability <> fo.opening_probability"
        if wt
        else ""
    )
    return f"""
        SELECT fm.id AS market_id, fm.group_id, fm.event_id
        FROM futures_markets fm
        WHERE fm.source = :source
          AND fm.status = 'resolved'
          {settled_clause}
          AND EXISTS (
              SELECT 1
              FROM futures_outcomes fo
              WHERE fo.market_id = fm.id
                AND fo.opening_probability IS NOT NULL
                AND fo.opening_probability > 0
                AND fo.opening_probability < 1
                AND fo.is_winner IS NOT NULL
                AND fo.resolution_source IN {CALIBRATION_TRUTH_ELIGIBLE_SOURCES_SQL}
                AND LEAST(
                    FLOOR(COALESCE(fo.calibration_probability, fo.opening_probability) * 10)::int,
                    9
                ) = :bucket
                {wt_prefilter}
          )
        ORDER BY {order_col}
        LIMIT :candidate_limit
    """


def _examples_candidate_roster_sql() -> str:
    """Expand seed markets to full same-source virtual questions matching virtual_market."""
    return """
        WITH seed_pool AS (
            SELECT fm.id AS market_id, fm.source, fm.group_id, fm.event_id
            FROM futures_markets fm
            WHERE fm.source = :source
              AND fm.status = 'resolved'
              AND (
                  fm.id = ANY(CAST(:seed_ids AS bigint[]))
                  OR (fm.group_id IS NOT NULL AND fm.group_id = ANY(CAST(:group_ids AS text[])))
                  OR (fm.event_id IS NOT NULL AND fm.event_id = ANY(CAST(:event_ids AS bigint[])))
              )
        ),
        group_sizes AS (
            SELECT group_id, COUNT(*) AS group_size
            FROM seed_pool
            WHERE group_id IS NOT NULL
            GROUP BY group_id
        ),
        event_sizes AS (
            SELECT event_id, COUNT(*) AS event_size
            FROM seed_pool
            WHERE event_id IS NOT NULL
            GROUP BY event_id
        ),
        candidate_vm AS (
            SELECT
                sp.market_id,
                sp.event_id,
                COALESCE(es.event_size >= 3, false) AS event_grouped,
                COALESCE(gs.group_size >= 3, false) AS group_grouped,
                CASE WHEN gs.group_size >= 3
                     THEN 'g:' || sp.group_id
                     WHEN es.event_size >= 3
                     THEN 'e:' || sp.event_id::text
                     ELSE 'm:' || sp.market_id::text
                END AS vm_id,
                COALESCE(gs.group_size >= 3, false)
                  OR COALESCE(es.event_size >= 3, false) AS is_grouped
            FROM seed_pool sp
            LEFT JOIN group_sizes gs ON gs.group_id = sp.group_id
            LEFT JOIN event_sizes es ON es.event_id = sp.event_id
        )
        SELECT market_id, vm_id, is_grouped
        FROM candidate_vm cv
        WHERE NOT (
            cv.event_grouped
            AND NOT cv.group_grouped
            AND cv.event_id IS NOT NULL
            AND EXISTS (
                SELECT 1
                FROM futures_markets o
                WHERE o.event_id = cv.event_id
                  AND o.source <> :source
                  AND o.status = 'resolved'
            )
        )
        ORDER BY market_id
    """


def _examples_chunk_params(chunk: list, source: str, bucket: int) -> dict:
    from app.tasks.precompute_calibration import (
        VM_ROSTER_IS_GROUPED_PARAM,
        VM_ROSTER_MARKET_IDS_PARAM,
        VM_ROSTER_VM_IDS_PARAM,
    )

    return {
        "source": source,
        "bucket": bucket,
        VM_ROSTER_MARKET_IDS_PARAM: [int(r.market_id) for r in chunk],
        VM_ROSTER_VM_IDS_PARAM: [str(r.vm_id) for r in chunk],
        VM_ROSTER_IS_GROUPED_PARAM: [bool(r.is_grouped) for r in chunk],
    }


class _ExamplesBudgetSpent(Exception):
    """The shared request budget has too little left to start a statement."""


class _ExamplesDeadline(Exception):
    """The event-loop backstop fired before the scoped sample finished."""


async def _arm_remaining_statement_budget(
    db: AsyncSession, started: float, *, cap_ms: int | None = None
) -> int:
    """Arm the next statement with what is LEFT of the request's one budget."""
    remaining_ms = int(
        (started + _EXAMPLES_SCOPED_STATEMENT_WALL_S - _examples_clock()) * 1000
    )
    if cap_ms is not None:
        remaining_ms = min(remaining_ms, cap_ms)
    if remaining_ms < _EXAMPLES_SCOPED_MIN_STATEMENT_MS:
        raise _ExamplesBudgetSpent(remaining_ms)
    await db.execute(text(f"SET LOCAL statement_timeout = {remaining_ms}"))
    return remaining_ms


# Every scoped-sample task, from creation until it is done. The event loop holds
# tasks only weakly, so a task cancelled past the cleanup bound needs a strong
# reference until it finishes unwinding its own session.
_examples_inflight: set[asyncio.Task] = set()


class _BorrowedExamplesSession:
    """Async context-manager adapter when ``db`` is a non-engine test stub."""

    def __init__(self, db: Any) -> None:
        self._db = db

    async def __aenter__(self) -> Any:
        return self._db

    async def __aexit__(self, *_exc: object) -> bool:
        return False


def _owned_examples_session(db: Any):
    """A session the scoped sample OWNS, on the request session's own engine.

    The sample can outlive the request: by up to ``_EXAMPLES_SCOPED_CLEANUP_S``
    after a cancel, and past it if its cleanup overruns. Work that outlives the
    request must never hold the REQUEST's session — the dependency closes that
    one at teardown, underneath it. This session is opened inside the task and
    closed by the task's own ``async with`` as the cancellation unwinds it, so
    the request's ``db`` is never touched by the scoped branch at all.
    """
    bind = getattr(db, "bind", None)
    if isinstance(db, AsyncSession) and isinstance(
        bind, (AsyncEngine, AsyncConnection, Engine, Connection)
    ):
        return AsyncSession(bind=bind, expire_on_commit=False)
    return _BorrowedExamplesSession(db)


def _retrieve_outcome(t: asyncio.Future) -> None:
    if not t.cancelled():
        t.exception()


async def _cancel_owned_work(task: asyncio.Task) -> None:
    """Cancel the sample and wait for its cleanup — for a bounded time only.

    ``asyncio.wait_for`` would wait out the cleanup however long it took, which
    is the unbounded tail this exists to remove. A task still unwinding after
    ``_EXAMPLES_SCOPED_CLEANUP_S`` stays referenced in ``_examples_inflight``
    and finishes on its own session; its statement is capped server-side by the
    armed budget.
    """
    task.cancel()
    await asyncio.wait({task}, timeout=_EXAMPLES_SCOPED_CLEANUP_S)
    if not task.done():
        logger.warning(
            "calibration examples: sample still unwinding after %.1f s; "
            "left to close its own session", _EXAMPLES_SCOPED_CLEANUP_S,
        )


async def _within_examples_deadline(work, started: float):
    """Run ``work()`` under the backstop; EVERY way out cancels it.

    Three exits, one rule. The sample finished: return it. The backstop fired:
    cancel the sample, bounded cleanup, :class:`_ExamplesDeadline`. The REQUEST
    was cancelled while waiting (client gone, worker shutdown): cancel the
    sample under the same bound and re-raise — the request may not leave
    owned work running behind it (Root's parent-cancel control, 2026-10-15).
    """
    task = asyncio.ensure_future(work())
    _examples_inflight.add(task)
    task.add_done_callback(_examples_inflight.discard)
    task.add_done_callback(_retrieve_outcome)
    try:
        remaining = started + _EXAMPLES_SCOPED_DEADLINE_S - _examples_clock()
        done, _ = await asyncio.wait({task}, timeout=max(0.0, remaining))
    except BaseException:
        await _cancel_owned_work(task)
        raise
    if task in done:
        return task.result()
    await _cancel_owned_work(task)
    raise _ExamplesDeadline()


@router.get("/calibration/examples")
async def calibration_examples(
    db: AsyncSession = Depends(get_db),
    source: str = Query(...),
    bucket: int = Query(..., ge=0, le=9),
    well_traded: int = Query(1),
    limit: int = Query(5, ge=1, le=10),
):
    """A representative sample of the real outcomes inside one calibration bucket.

    Reader-trust feature: the /calibration By Source chart lets a skeptic click any
    point (source × 10-pt probability bucket) and see 3-5 concrete outcomes —
    market name, outcome, predicted price, settled result, settle date — so the
    bucket is verifiable, not a black box. Read-only; mirrors the published curve's
    core exclusions so the sample reflects what the bucket is actually built from.
    Cached in-process for 1h. Never mutates anything.
    """
    # #994: the scoped branch's one request budget starts here, at entry.
    from app.tasks.precompute_calibration import CALIBRATION_POPULATION_VERSION

    started = _examples_clock()
    source = (source or "").strip()
    wt = str(well_traded) not in ("0", "false", "False", "")
    cache_key = f"{source}|{bucket}|{int(wt)}|{limit}"
    now = time.time()
    bypass_cache = _EXAMPLES_BYPASS_CACHE.get()
    if not bypass_cache:
        hit = _examples_cache.get(cache_key)
        if hit and (now - hit[1]) < _EXAMPLES_TTL:
            return hit[0]

    redis_enabled = _examples_redis_enabled(db)
    redis_key = _examples_redis_key(CALIBRATION_POPULATION_VERSION, source, bucket, wt)
    if redis_enabled and not bypass_cache:
        redis_hit = await _read_examples_redis(redis_key)
        if redis_hit is not None:
            cached_examples = redis_hit.get("examples") or []
            cached_sampling = redis_hit.get("sampling")
            cached_limit = (
                int(cached_sampling.get("limit") or 0)
                if isinstance(cached_sampling, dict)
                else 0
            )
            if len(cached_examples) >= limit or cached_limit >= limit or not cached_examples:
                served = dict(redis_hit)
                if len(cached_examples) > limit:
                    served["examples"] = list(cached_examples[:limit])
                    if isinstance(cached_sampling, dict):
                        served["sampling"] = {**cached_sampling, "limit": limit}
                _examples_cache[cache_key] = (served, now)
                return served

    examples: list[dict] = []
    note: str | None = None
    sampling: dict | None = None

    def _fmt_dt(dt) -> str | None:
        return dt.isoformat() if dt is not None else None

    if source in _FUTURES_EXAMPLE_SOURCES:
        # Queue #262 Item 2: sample DIRECTLY from the canonical published population
        # (``deduped`` from _calibration_population_ctes) instead of re-implementing
        # eligibility. This guarantees every returned example is ACTUALLY in the
        # requested published bucket (bucketed on the SAME adj_opening_probability +
        # is_winner the curve uses), and that NULL/price-derived truth + every
        # artifact exclusion (liquidity, poly/golf placeholder, malformed binary,
        # esports bundle, prop threshold, weather wide spread, incomplete field) are
        # absent BY CONSTRUCTION — not a hand-maintained subset that drifts. Read-
        # only (gotcha #21). Heavy CTE, but the endpoint is cached 1h in-process.
        #
        # #994: DataGolf used to fall through to "No examples available for this
        # source", so its drill-in was empty whatever the bucket held. It takes
        # this same branch with ``market_info`` narrowed to its own markets (see
        # _SOURCE_SCOPED_EXAMPLE_SOURCES); every DataGolf exclusion — opening
        # timing #5355, recovery residual/unverified, void did_not_play/withdrew
        # #762, field normalization — lives inside the chain and is untouched.
        from app.tasks.precompute_calibration import _calibration_population_ctes
        from app.utils.db_cancellation import is_query_canceled

        scoped = source in _SOURCE_SCOPED_EXAMPLE_SOURCES
        candidate_chunked = source in _CANDIDATE_CHUNKED_EXAMPLE_SOURCES
        # Well-traded cohort for futures = the price actually moved off its open
        # (matches the page's price_moved !== false default) — the canonical flag.
        wt_clause = "AND d.price_moved = true" if wt else ""
        # The scoped and candidate-chunked branches evaluate `_examples_chunk_sql`
        # under the shared request budget; only fallback sources run it whole.
        sql = None if (scoped or candidate_chunked) else text(
            "WITH " + _calibration_population_ctes() + f"""
            SELECT d.market_id AS market_id, d.outcome_id AS outcome_id,
                fm.name AS market_name, d.outcome_name AS outcome_name,
                d.adj_opening_probability AS price,
                d.is_winner AS is_winner,
                COALESCE(fm.resolution_date, fm.commence_time, fm.updated_at) AS settle_date
            FROM deduped d
            JOIN futures_markets fm ON fm.id = d.market_id
            WHERE d.source = :source
              AND LEAST(FLOOR(d.adj_opening_probability * 10)::int, 9) = :bucket
              {wt_clause}
            ORDER BY RANDOM()
            LIMIT :limit
        """)
        params = {"source": source, "bucket": bucket, "limit": limit}
        if scoped or candidate_chunked:
            sample_target = max(
                limit * _EXAMPLES_EARLY_STOP_MULTIPLIER, _EXAMPLES_EARLY_STOP_MIN_ROWS
            )

            async def _scoped_sample():
                # Its own session: this task may outlive the request (see
                # _owned_examples_session). Rows are materialised before the
                # session closes.
                async with _owned_examples_session(db) as owned:
                    await _arm_remaining_statement_budget(owned, started)
                    shares_identity = (await owned.execute(
                        text(_EXAMPLES_SCOPE_CLOSED_SQL), {"source": source}
                    )).scalar()
                    if shares_identity is True:
                        return None
                    # Re-armed before EVERY statement: each gets what the ones
                    # before it LEFT, so together they never exceed the one wall.
                    await _arm_remaining_statement_budget(owned, started)
                    roster = (await owned.execute(
                        text(_examples_roster_sql()), {"source": source}
                    )).all()
                    chunk_sql = _examples_chunk_sql(wt)
                    members: list = []
                    for chunk in _examples_roster_chunks(roster):
                        await _arm_remaining_statement_budget(owned, started)
                        members.extend((await owned.execute(
                            chunk_sql, _examples_chunk_params(chunk, source, bucket)
                        )).all())
                        if len(members) >= sample_target:
                            break
                    # The single statement's ORDER BY RANDOM() LIMIT, drawn once
                    # over the collected bucket members: uniform, without replacement.
                    return random.sample(members, min(limit, len(members)))

            candidate_seed_limit = min(_EXAMPLES_FAST_CANDIDATE_MARKETS, _EXAMPLES_CANDIDATE_MARKETS)

            async def _evaluate_seed_batch(
                owned,
                batch_seeds: list,
                chunk_sql,
                seen_vm_ids: set[str],
                members: list,
            ) -> None:
                if not batch_seeds:
                    return
                seed_ids = sorted({int(s.market_id) for s in batch_seeds})
                group_ids = sorted({str(s.group_id) for s in batch_seeds if s.group_id})
                event_ids = sorted({int(s.event_id) for s in batch_seeds if s.event_id is not None})
                await _arm_remaining_statement_budget(owned, started)
                roster = (await owned.execute(
                    text(_examples_candidate_roster_sql()),
                    {
                        "source": source,
                        "seed_ids": seed_ids,
                        "group_ids": group_ids,
                        "event_ids": event_ids,
                    },
                )).all()
                unseen_roster = [r for r in roster if str(r.vm_id) not in seen_vm_ids]
                seen_vm_ids.update(str(r.vm_id) for r in unseen_roster)
                if not unseen_roster:
                    return
                chunks = _examples_roster_chunks(unseen_roster)
                small_chunks = [c for c in chunks if len(c) <= _EXAMPLES_MAX_VM_MARKETS]
                run_chunks = small_chunks or chunks
                for chunk in run_chunks:
                    await _arm_remaining_statement_budget(owned, started)
                    members.extend((await owned.execute(
                        chunk_sql, _examples_chunk_params(chunk, source, bucket)
                    )).all())
                    if len(members) >= sample_target:
                        break

            async def _run_settled_seed_query(owned, seed_limit: int) -> list:
                import inspect

                seed_params = {
                    "source": source,
                    "bucket": bucket,
                    "candidate_limit": seed_limit,
                }
                seed_stmt = text(_examples_candidate_seeds_sql(wt, use_settled_at=True))
                nested_fn = getattr(owned, "begin_nested", None)
                nested_cm = nested_fn() if callable(nested_fn) else None
                if nested_cm is None or not (
                    hasattr(nested_cm, "__aenter__") and hasattr(nested_cm, "__aexit__")
                ):
                    if inspect.iscoroutine(nested_cm):
                        nested_cm.close()
                    await _arm_remaining_statement_budget(owned, started)
                    return list((await owned.execute(seed_stmt, seed_params)).all())
                cap_ms = int(_EXAMPLES_SETTLED_SEED_CAP_S * 1000)
                try:
                    async with nested_cm:
                        await _arm_remaining_statement_budget(
                            owned, started, cap_ms=cap_ms
                        )
                        return list((await owned.execute(seed_stmt, seed_params)).all())
                except Exception as exc:
                    if not is_query_canceled(exc):
                        raise
                    logger.warning(
                        "calibration examples: settled_at seed scan timed out "
                        "within %ss cap; falling back to id order",
                        _EXAMPLES_SETTLED_SEED_CAP_S,
                    )
                    return []

            async def _candidate_sample():
                nonlocal candidate_seed_limit
                async with _owned_examples_session(db) as owned:
                    fast_limit = min(_EXAMPLES_FAST_CANDIDATE_MARKETS, _EXAMPLES_CANDIDATE_MARKETS)
                    candidate_seed_limit = fast_limit
                    wave1_seeds = await _run_settled_seed_query(owned, fast_limit)

                    seeds = list(wave1_seeds)
                    seen_ids = {int(s.market_id) for s in seeds}
                    if len(seeds) < limit:
                        await _arm_remaining_statement_budget(owned, started)
                        fallback_seeds = (await owned.execute(
                            text(_examples_candidate_seeds_sql(wt, use_settled_at=False)),
                            {
                                "source": source,
                                "bucket": bucket,
                                "candidate_limit": _EXAMPLES_CANDIDATE_MARKETS,
                            },
                        )).all()
                        for row in fallback_seeds:
                            mid = int(row.market_id)
                            if mid not in seen_ids:
                                seeds.append(row)
                                seen_ids.add(mid)
                                if len(seeds) >= _EXAMPLES_CANDIDATE_MARKETS:
                                    break

                    chunk_sql = _examples_chunk_sql(wt)
                    members: list = []
                    seen_vm_ids: set[str] = set()
                    await _evaluate_seed_batch(owned, seeds, chunk_sql, seen_vm_ids, members)
                    if len(members) >= limit:
                        return random.sample(members, limit)

                    # Sparse-bucket escalation: keep fast 15-seed latency when enough rows exist,
                    # and widen to _EXAMPLES_CANDIDATE_MARKETS only when Wave 1 yielded < limit rows.
                    wave1_ids = set(seen_ids)
                    if len(wave1_seeds) >= fast_limit and _EXAMPLES_CANDIDATE_MARKETS > fast_limit:
                        candidate_seed_limit = _EXAMPLES_CANDIDATE_MARKETS
                        wave2_seeds = await _run_settled_seed_query(
                            owned, _EXAMPLES_CANDIDATE_MARKETS
                        )
                        for row in wave2_seeds:
                            mid = int(row.market_id)
                            if mid not in seen_ids:
                                seeds.append(row)
                                seen_ids.add(mid)
                        if len(seeds) < limit:
                            await _arm_remaining_statement_budget(owned, started)
                            fallback_seeds = (await owned.execute(
                                text(_examples_candidate_seeds_sql(wt, use_settled_at=False)),
                                {
                                    "source": source,
                                    "bucket": bucket,
                                    "candidate_limit": _EXAMPLES_CANDIDATE_MARKETS,
                                },
                            )).all()
                            for row in fallback_seeds:
                                mid = int(row.market_id)
                                if mid not in seen_ids:
                                    seeds.append(row)
                                    seen_ids.add(mid)
                                    if len(seeds) >= _EXAMPLES_CANDIDATE_MARKETS:
                                        break
                        extra_seeds = [s for s in seeds if int(s.market_id) not in wave1_ids]
                        await _evaluate_seed_batch(owned, extra_seeds, chunk_sql, seen_vm_ids, members)
                    if not members:
                        return []
                    return random.sample(members, min(limit, len(members)))

            sample_fn = _scoped_sample if scoped else _candidate_sample
            try:
                rows = await _within_examples_deadline(sample_fn, started)
            except (_ExamplesBudgetSpent, _ExamplesDeadline) as exc:
                reason = (
                    "examples_deadline"
                    if isinstance(exc, _ExamplesDeadline)
                    else "examples_query_timeout"
                )
                # #994: no request-derived value in the log line (CodeQL
                # py/log-injection); `reason` is one of two literals above.
                logger.warning(
                    "calibration examples: a source-scoped bucket spent its "
                    "request budget (%s)", reason,
                )
                return JSONResponse(status_code=503, content={
                    "source": source, "bucket_idx": bucket, "reason": reason,
                })
            except Exception as exc:
                if not is_query_canceled(exc):
                    raise
                logger.warning(
                    "calibration examples: a source-scoped bucket hit its "
                    "statement budget"
                )
                return JSONResponse(status_code=503, content={
                    "source": source, "bucket_idx": bucket,
                    "reason": "examples_query_timeout",
                })
            if rows is None:
                # The scoped chain could pick a different representative than
                # the published one; refuse rather than show rows from a shape
                # the reader did not click. Not cached: the data can change.
                logger.warning(
                    "calibration examples: a source-scoped sample shares a "
                    "group/event id with another source; refused"
                )
                return JSONResponse(status_code=503, content={
                    "source": source, "bucket_idx": bucket,
                    "reason": "examples_scope_not_closed",
                })
        else:
            rows = (await db.execute(sql, params)).all()
        examples = [
            {
                "market_name": r.market_name or "—",
                "outcome_name": r.outcome_name or "—",
                "price": round(float(r.price), 4),
                "result": "Yes" if r.is_winner else "No",
                "settle_date": _fmt_dt(r.settle_date),
                # #994: stable audit ids so a sampled row can be traced to its
                # outcome; the drill-in renders the readable columns above only.
                "market_id": r.market_id,
                "outcome_id": r.outcome_id,
            }
            for r in rows
        ]
        sampling = {
            # Rows are evaluated NOW under the current population code. The
            # curve on the page can be an older durable generation, and nothing
            # here proves a row was a member of THAT generation.
            "basis": "live_canonical_population",
            "scope": (
                "source_markets"
                if scoped
                else ("candidate_chunks" if candidate_chunked else "full_population")
            ),
            "cohort": "price_moved" if wt else "all",
            "bucket_rule": "LEAST(FLOOR(adj_opening_probability * 10), 9)",
            "truth": "is_winner",
            "order": "random",
            "limit": limit,
            "sampled_at": datetime.now(timezone.utc).isoformat(),
            "published_generation_membership": "unverified",
            **(
                {
                    "seed_rule": "recent_settled_at_desc",
                    "seed_limit": candidate_seed_limit,
                }
                if candidate_chunked
                else {}
            ),
        }
    elif source in ("odds_api", "odds_api_spreads", "odds_api_totals"):
        # Event-sourced markets: reconstruct the same outcome rows the curve buckets.
        from app.tasks.precompute_calibration import score_unit_mismatch_sql

        # #1010: the curve drops tennis/MMA spreads and totals (the stored score
        # cannot settle a games/rounds line), so their samples must not either.
        score_unit_ok = f"NOT ({score_unit_mismatch_sql('s.key')})"
        if source == "odds_api":
            sql = text("""
                SELECT market_name, outcome_name, price, won AS is_winner, settle_date FROM (
                    SELECT (home_team_name || ' vs ' || away_team_name) AS market_name,
                        home_team_name AS outcome_name,
                        COALESCE(closing_home_probability, opening_home_probability) AS price,
                        (home_score > away_score) AS won,
                        COALESCE(completed_at, commence_time) AS settle_date, sport_id,
                        FALSE AS three_way
                    FROM events
                    WHERE status IN ('completed','closed')
                      AND COALESCE(closing_home_probability, opening_home_probability) > 0
                      AND COALESCE(closing_home_probability, opening_home_probability) < 1
                      AND home_score IS NOT NULL AND away_score IS NOT NULL AND home_score != away_score
                    UNION ALL
                    SELECT (home_team_name || ' vs ' || away_team_name) AS market_name,
                        away_team_name AS outcome_name,
                        COALESCE(closing_away_probability, opening_away_probability) AS price,
                        (away_score > home_score) AS won,
                        COALESCE(completed_at, commence_time) AS settle_date, sport_id,
                        FALSE AS three_way
                    FROM events
                    WHERE status IN ('completed','closed')
                      AND COALESCE(closing_away_probability, opening_away_probability) > 0
                      AND COALESCE(closing_away_probability, opening_away_probability) < 1
                      AND home_score IS NOT NULL AND away_score IS NOT NULL AND home_score != away_score
                    UNION ALL
                    -- #1011: the curve's soccer three-way branch, row for row
                    -- (precompute_calibration events_sql), so a soccer sample is
                    -- drawn from the rows the bucket is built from — Draw included.
                    SELECT (ev.home_team_name || ' vs ' || ev.away_team_name) AS market_name,
                        tw.outcome_name, tw.price, tw.won,
                        COALESCE(ev.completed_at, ev.commence_time) AS settle_date, ev.sport_id,
                        TRUE AS three_way
                    FROM events ev
                    CROSS JOIN LATERAL (VALUES
                        (ev.home_team_name, ev.opening_home_probability::float,
                         ev.home_score > ev.away_score),
                        (ev.away_team_name, ev.opening_away_probability::float,
                         ev.away_score > ev.home_score),
                        ('Draw', 1.0 - ev.opening_home_probability::float
                                     - ev.opening_away_probability::float,
                         ev.home_score = ev.away_score)
                    ) AS tw(outcome_name, price, won)
                    WHERE ev.status IN ('completed','closed')
                      AND ev.sport_id IN (SELECT id FROM sports WHERE key LIKE 'soccer_%')
                      AND ev.commence_time >= :soccer_three_way_since
                      AND ev.home_score IS NOT NULL AND ev.away_score IS NOT NULL
                      AND (ev.period = :soccer_regulation_period
                           OR ev.box_score_data->'provider_box_evidence'
                                  ->'provider_status'->>'name'
                              = :soccer_regulation_status)
                      AND ev.opening_home_probability > 0
                      AND ev.opening_away_probability > 0
                      AND 1.0 - ev.opening_home_probability::float
                              - ev.opening_away_probability::float
                          >= :soccer_draw_residual_min
                ) o
                JOIN sports s ON s.id = o.sport_id
                WHERE (s.key NOT LIKE 'soccer_%' OR o.three_way)
                  AND LEAST(FLOOR(price * 10)::int, 9) = :bucket
                ORDER BY RANDOM()
                LIMIT :limit
            """)
        elif source == "odds_api_spreads":
            sql = text(f"""
                SELECT market_name, outcome_name, price, won AS is_winner, settle_date FROM (
                    SELECT (home_team_name || ' vs ' || away_team_name) AS market_name,
                        (home_team_name || ' ' ||
                         CASE WHEN closing_home_spread > 0 THEN '+' ELSE '' END ||
                         closing_home_spread::text) AS outcome_name,
                        (CASE WHEN closing_home_spread_odds < 0
                              THEN ABS(closing_home_spread_odds)::numeric / (ABS(closing_home_spread_odds) + 100.0)
                              ELSE 100.0 / (closing_home_spread_odds + 100.0) END)
                        /
                        ((CASE WHEN closing_home_spread_odds < 0
                               THEN ABS(closing_home_spread_odds)::numeric / (ABS(closing_home_spread_odds) + 100.0)
                               ELSE 100.0 / (closing_home_spread_odds + 100.0) END)
                         +
                         (CASE WHEN closing_away_spread_odds < 0
                               THEN ABS(closing_away_spread_odds)::numeric / (ABS(closing_away_spread_odds) + 100.0)
                               ELSE 100.0 / (closing_away_spread_odds + 100.0) END)) AS price,
                        ((home_score - away_score) + closing_home_spread > 0) AS won,
                        COALESCE(completed_at, commence_time) AS settle_date, sport_id
                    FROM events
                    WHERE status IN ('completed','closed')
                      AND closing_home_spread IS NOT NULL
                      AND closing_home_spread_odds IS NOT NULL AND closing_away_spread_odds IS NOT NULL
                      AND home_score IS NOT NULL AND away_score IS NOT NULL
                      AND (home_score - away_score) + closing_home_spread != 0
                ) o
                JOIN sports s ON s.id = o.sport_id
                WHERE price > 0 AND price < 1
                  AND {score_unit_ok}
                  AND LEAST(FLOOR(price * 10)::int, 9) = :bucket
                ORDER BY RANDOM()
                LIMIT :limit
            """)
        else:  # odds_api_totals
            sql = text(f"""
                SELECT market_name, outcome_name, price, won AS is_winner, settle_date FROM (
                    SELECT (home_team_name || ' vs ' || away_team_name) AS market_name,
                        ('Over ' || closing_over_under::text) AS outcome_name,
                        (CASE WHEN closing_over_odds < 0
                              THEN ABS(closing_over_odds)::numeric / (ABS(closing_over_odds) + 100.0)
                              ELSE 100.0 / (closing_over_odds + 100.0) END)
                        /
                        ((CASE WHEN closing_over_odds < 0
                               THEN ABS(closing_over_odds)::numeric / (ABS(closing_over_odds) + 100.0)
                               ELSE 100.0 / (closing_over_odds + 100.0) END)
                         +
                         (CASE WHEN closing_under_odds < 0
                               THEN ABS(closing_under_odds)::numeric / (ABS(closing_under_odds) + 100.0)
                               ELSE 100.0 / (closing_under_odds + 100.0) END)) AS price,
                        ((home_score + away_score) > closing_over_under) AS won,
                        COALESCE(completed_at, commence_time) AS settle_date, sport_id
                    FROM events
                    WHERE status IN ('completed','closed')
                      AND closing_over_under IS NOT NULL
                      AND closing_over_odds IS NOT NULL AND closing_under_odds IS NOT NULL
                      AND home_score IS NOT NULL AND away_score IS NOT NULL
                      AND (home_score + away_score) != closing_over_under
                ) o
                JOIN sports s ON s.id = o.sport_id
                WHERE price > 0 AND price < 1
                  AND {score_unit_ok}
                  AND LEAST(FLOOR(price * 10)::int, 9) = :bucket
                ORDER BY RANDOM()
                LIMIT :limit
            """)
        params = {"bucket": bucket, "limit": limit}
        if source == "odds_api":
            from app.utils.soccer_three_way import SOCCER_THREE_WAY_PARAMS

            params.update(SOCCER_THREE_WAY_PARAMS)
        rows = (await db.execute(sql, params)).all()
        examples = [
            {
                "market_name": r.market_name or "—",
                "outcome_name": r.outcome_name or "—",
                "price": round(float(r.price), 4),
                "result": "Yes" if r.is_winner else "No",
                "settle_date": _fmt_dt(r.settle_date),
            }
            for r in rows
        ]

    elif source == "odds_api_bookmaker":
        note = (
            "Per-sportsbook closing lines are aggregated from odds snapshots — "
            "individual rows aren't sampled here. See the moneyline (Odds API) "
            "examples for representative games."
        )
    else:
        note = "No examples available for this source."

    if not examples and note is None:
        note = "No examples matched this bucket for the current view."

    result = {
        "source": source,
        "bucket_idx": bucket,
        "examples": examples,
        "note": note,
        # Queue #262 Item 2: name the population so future drift is visible. For
        # futures sources the examples are sampled from this exact population.
        "population_version": CALIBRATION_POPULATION_VERSION,
        # #994: how the futures sample was drawn (``None`` for the event-sourced
        # and unsupported branches, whose rows are not the canonical chain).
        "sampling": sampling,
    }
    _examples_cache[cache_key] = (result, now)
    if redis_enabled:
        await _write_examples_redis(redis_key, result)
    return result


_PREWARM_EXAMPLE_SOURCES: tuple[str, ...] = (
    "kalshi",
    "polymarket",
    "datagolf",
    "odds_api",
    "odds_api_spreads",
    "odds_api_totals",
)


async def prewarm_calibration_examples(
    db_factory=None,
    *,
    sources: Sequence[str] | None = None,
    buckets: Sequence[int] = tuple(range(10)),
    well_traded_values: Sequence[bool] = (True,),
    limit: int = 5,
    budget_seconds: float = 120.0,
    skip_warm: bool = True,
) -> dict[str, Any]:
    """Best-effort prewarmer filling Redis for tapped calibration curve buckets (#11527)."""
    from app.services.database import async_session_maker
    from app.tasks.precompute_calibration import CALIBRATION_POPULATION_VERSION

    factory = db_factory or async_session_maker
    target_sources = tuple(sources) if sources is not None else _PREWARM_EXAMPLE_SOURCES
    started = time.monotonic()
    warmed = 0
    skipped = 0
    failed = 0
    budget_exhausted = False

    target_keys = [
        (source, bool(wt), bucket)
        for source in target_sources
        for wt in well_traded_values
        for bucket in buckets
    ]
    ordered_keys = [k for k in target_keys if k not in _PREWARM_LAST_FAILED] + [
        k for k in target_keys if k in _PREWARM_LAST_FAILED
    ]

    for source, wt_bool, bucket in ordered_keys:
        if (time.monotonic() - started) >= budget_seconds:
            budget_exhausted = True
            break
        redis_key = _examples_redis_key(
            CALIBRATION_POPULATION_VERSION, source, bucket, wt_bool
        )
        if skip_warm and await _read_examples_redis(redis_key) is not None:
            skipped += 1
            continue
        cache_key = f"{source}|{bucket}|{int(wt_bool)}|{limit}"
        if not skip_warm:
            _examples_cache.pop(cache_key, None)
        token = _EXAMPLES_BYPASS_CACHE.set(not skip_warm)
        try:
            async with factory() as session:
                res = await calibration_examples(
                    db=session,
                    source=source,
                    bucket=bucket,
                    well_traded=int(wt_bool),
                    limit=limit,
                )
            if isinstance(res, dict) and getattr(res, "status_code", 200) < 400:
                _PREWARM_LAST_FAILED.discard((source, wt_bool, bucket))
                warmed += 1
            else:
                _PREWARM_LAST_FAILED.add((source, wt_bool, bucket))
                failed += 1
        except Exception as exc:  # noqa: BLE001 — per-bucket errors must not abort prewarm
            _PREWARM_LAST_FAILED.add((source, wt_bool, bucket))
            failed += 1
            logger.warning(
                "calibration examples prewarm failed (%s/%s): %s",
                source,
                bucket,
                exc,
            )
        finally:
            _EXAMPLES_BYPASS_CACHE.reset(token)

    return {
        "warmed": warmed,
        "skipped": skipped,
        "failed": failed,
        "budget_exhausted": budget_exhausted,
        "elapsed_s": round(time.monotonic() - started, 2),
    }


# ---------------------------------------------------------------------------
# Time-horizon calibration for non-event markets
# ---------------------------------------------------------------------------

_th_cache: dict = {"data": None, "timestamp": 0}

# Horizons: (label, days_before_resolution)
_HORIZONS = [
    ("T-30", 30),
    ("T-7", 7),
    ("T-1", 1),
    ("T-0", 0),
]

# Minimum outcomes per horizon to include it in the response
_MIN_OUTCOMES_PER_HORIZON = 50


#: CAL-P067 item 4. Per-category ``resolved outcomes`` denominators for the
#: selection-bias rule, keyed by ``llm_sport_category``.
#:
#: EMPTY, and deliberately so. The numerator (graded outcomes) is the ``n``
#: already on every published cell; the denominator is a
#: ``futures_outcomes x futures_markets`` aggregate, which is the exact query
#: class CAL-P066 documented as planner-hostile — every such join drives from a
#: Seq Scan on ``futures_outcomes``, so a category filter does not restrict it.
#: Measured this window: a single-category count hit ``statement_timeout``.
#: Obtaining it needs CAL-P066's recursive id-range bisection, which is a
#: measurement task rather than a rendering one.
#:
#: In-process override, for tests and for a hand-supplied census. Normally EMPTY
#: — the live denominator comes from the durable artifact the census rail writes
#: (:func:`load_provability_census`), because a constant in code is stale by
#: construction and this population grows continuously.
PROVABILITY_CENSUS: dict[str, int] = {}


def load_provability_census() -> dict[str, int]:
    """Per-category resolved-outcome denominators from the census rail, or ``{}``.

    CAL-P068 item 2 — what makes the selection-bias rule live rather than inert.
    Reads the artifact ``app.tasks.calibration_graded_share`` publishes, and
    returns ``{}`` for every failure mode, because ``{}`` renders as
    "graded share not measured" and that is the honest reading of a census we
    could not load.

    Crucially it also returns ``{}`` for a census that loaded fine but did NOT
    cover the whole population. ``census_from_payload`` enforces that, and the
    reason is one-directional: a denominator missing part of its own population
    is too small, every graded share computed from it is too large, and cells
    would flip from NOT-PROVABLE to provable. Of the two ways to be wrong, only
    one silently un-protects the page.
    """
    if PROVABILITY_CENSUS:
        return dict(PROVABILITY_CENSUS)
    try:
        from app.tasks.calibration_graded_share import census_from_payload
        from app.tasks.redis_state import get_redis_client

        raw = get_redis_client().get(GRADED_SHARE_CACHE_KEY)
        if not raw:
            return {}
        census = census_from_payload(json.loads(raw))
        return dict(census.by_key) if census is not None else {}
    except Exception as exc:  # noqa: BLE001 — never the reason the page is down
        logger.warning("graded-share census read failed: %s", exc)
        return {}


#: Where the census rail publishes, and the route reads.
GRADED_SHARE_CACHE_KEY = "bainluck:calibration:graded_share_census"

#: Why the census is absent, stated ONCE in the payload rather than as fifteen
#: "unmeasured" badges in the UI. The discipline is the same one CAL-P067's
#: ruling-075 fix enforces — a check that did not run must say so — but the
#: honest place to say it once is the payload, not once per row on a public page.
PROVABILITY_CENSUS_ABSENT_REASON = (
    "per-category resolved-outcome denominators are not measured yet: the "
    "futures_outcomes x futures_markets aggregate times out (CAL-P066's Seq Scan "
    "finding) and needs recursive id-range bisection. Until then no cell's graded "
    "share is known, so no cell is asserted provable."
)


def provability_payload_fields(
    cells: list[dict], *, census: Optional[dict[str, int]] = None
) -> dict[str, Any]:
    """The selection-bias annotation, ready for **the BUILDER** to merge.

    Deliberately NOT called from ``_serve``, and that is the whole design note.

    CAL-P067 first wired this into the route and
    ``test_route_serves_the_shared_compute_payload_unaltered`` refused it —
    correctly. That test enumerates its envelope keys rather than prefix-matching
    them precisely so a third cannot "join them by accident and quietly widen
    what unaltered excuses", and the criterion for joining is that the key is a
    **serve-time** fact the builder could not know: ``availability`` (which tier
    answered) and ``producer`` (how many beats since build) qualify.

    Provability does not. Whether a cell's graded share clears 50% is a fact
    about the DATA, not about which tier served it, and a builder writing it
    would be stating a measurement rather than a tautology. So its home is
    ``compute_calibration_payload`` and the route stays what Queue 300B made it:
    not a second builder.

    It cannot move there this window — that function is inside
    ``_main_input_fingerprint``'s digest and editing it resets the in-flight
    staged cursor (ruling 009). So the logic lives here, tested and callable,
    and the one-line call site is owed to the queue that lands after the
    producer publishes.

    Returns ``{"by_category": [...], "provability_census": {...}}``. With no
    census the cells come back untouched and the census block says ``measured:
    false`` with a reason — stating "we cannot check this" once, machine-
    readably, rather than stamping it on fifteen public rows.
    """
    if not isinstance(cells, list):
        return {}
    census = census if census is not None else load_provability_census()
    if not census:
        return {
            "by_category": cells,
            "provability_census": {
                "measured": False,
                "reason": PROVABILITY_CENSUS_ABSENT_REASON,
                "min_graded_share": MIN_GRADED_SHARE,
            },
        }
    return {
        "by_category": annotate_cells(
            cells,
            census=GradedShareCensus(
                by_key=census,
                unit=UNIT_OUTCOMES,
                population=CELL_POPULATION,
            ),
        ),
        "provability_census": {
            "measured": True,
            "categories": len(census),
            "min_graded_share": MIN_GRADED_SHARE,
            "unit": UNIT_OUTCOMES,
            "population": CELL_POPULATION,
        },
    }


def _compute_horizon_mce(buckets: list[dict]) -> float | None:
    """Compute MCE from a list of bucket dicts with keys n, winners, sum_prob."""
    if not buckets:
        return None
    total_abs_err = 0.0
    count = 0
    for b in buckets:
        if b["n"] == 0:
            continue
        avg_prob = b["sum_prob"] / b["n"]
        actual = b["winners"] / b["n"]
        total_abs_err += abs(actual - avg_prob)
        count += 1
    if count == 0:
        return None
    return round(total_abs_err / count * 100, 2)


@router.get("/calibration/time-horizon")
async def calibration_time_horizon(
    db: AsyncSession = Depends(get_db),
    bust: int = Query(0, include_in_schema=False),
    source: str | None = Query(None, description="Filter by source (kalshi, polymarket)"),
    category: str | None = Query(None, description="Filter by llm_sport_category"),
):
    """Time-horizon calibration for non-event markets.

    Returns calibration buckets at T-30, T-7, T-1, and T-0 days before
    resolution. Only includes non-event markets (elections, economics, etc.)
    that have resolution_date set and sufficient snapshot history.

    Precomputed by a Celery task every 6 hours; served from Redis cache.
    """
    import json as _json

    # Serve from Redis cache (precomputed by compute_time_horizon_calibration task)
    try:
        from app.tasks.redis_state import get_redis_client
        rc = get_redis_client()
        cached = rc.get("bainluck:calibration:time_horizon")
        if cached:
            return _json.loads(cached)
    except Exception:
        pass

    # Not yet computed — tell caller to check back
    return {
        "status": "computing",
        "message": "Results being computed. Check back in 60 seconds.",
    }
