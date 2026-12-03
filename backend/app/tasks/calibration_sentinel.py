"""Calibration Sentinel — self-serve detection → diagnosis → issue filing (#1054).

Alex-directed 2026-07-09 (plan of record: .claude/handoff/design_calibration_sentinel.md).
Goal: remove the human from the DETECTION loop. New market formats (Olympics,
Oscars, playoff structures) WILL break calibration again; this task catches the
break, builds the standard evidence census the humans kept doing by hand, and
files ONE deduped GitHub issue per cohort fingerprint. Alex's eyeball stays the
SHIP gate (D5), never the smoke detector.

Four pillars (design doc §1-§4):
  1. Cohort mining across MULTIPLE dimensions (category × source × series-family ×
     structure × TABLE PROVENANCE — the r127 wrong-table lesson as a hard field),
     n-weighted MCE per cohort, on the RAW (un-excluded) population so a break is
     visible even where a read-side exclusion currently hides it from the curve.
  2. New-format early-warning tier: series first-seen <30d get a lower floor and a
     wider threshold, so a broken new format is caught at n=500 not n=50,000.
  3. Auto evidence pack: per-bucket cp-vs-winrate (both sides), sample rows, table
     provenance, and OVERLAP vs the season's known classes (placeholder / both-false
     / sign-flip / draw-mass / normalization / esports-bundle / void / heuristic).
  4. Filing + routing: one deduped issue per cohort fingerprint (alert-intake +
     area:calibration + needs-agent + severity). The sentinel NEVER writes market
     data (gotcha #21) — it files work.

Design intent — TWO modes:
  * Live run (file_issues=True, suppress_known=True): mine, SUPPRESS cohorts whose
    miscalibration is already explained by a SHIPPED exclusion (so it doesn't
    re-file known work), file the rest (accepted residuals + genuinely new).
  * Backtest run (file_issues=False, suppress_known=False): report EVERY flagged
    cohort tagged with which known class it maps to — the honest test that the
    detector can rediscover the season's known cohorts unaided.

Marker-vs-DB note (r134 lesson): the sentinel reads live DB rows for both the
cohort MCE and the evidence census — it never trusts a cached curve marker to
decide whether a cohort is broken; the published-curve exclusion counters are
used only to *explain/suppress*, never to *detect*.
"""

import asyncio
import hashlib
import logging
import time as _time
from typing import Any, Callable

from sqlalchemy import text

from app.tasks.base import get_task_session
from app.tasks.precompute_calibration import (
    SOURCE_LIQUIDITY_EXCLUSIONS,
    _compute_horizon_mce,
    binary_is_malformed,
    kalshi_prop_threshold_exclude_sql,
    market_is_esports_multi_bundle,
    market_needs_mex_normalization,
)
# #12421: the round-market pattern the curve's `golf_round_price_unanchored`
# gate withholds on. The curve writes it as a literal (its fingerprint covers
# it); the repair rail owns the constant and a test pins the two equal.
from app.tasks.repair_golf_round_closing_line import ROUND_SERIES_PATTERN
from app.utils.calibration_provability import (
    PROVABILITY_NOT_PROVABLE,
    provability_from_share,
)
# #1011: the soccer three-way contract, bound into the events scan so the
# sentinel admits exactly the matches the curve grades three-way.
from app.utils.soccer_three_way import SOCCER_THREE_WAY_PARAMS

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tunable thresholds (mirrors precompute_calibration's Redis-tunable pattern —
# override at runtime via the Redis keys below, no deploy).
# ---------------------------------------------------------------------------
SENTINEL_N_FLOOR = 1000            # calibration:sentinel_n_floor
SENTINEL_MCE_THRESHOLD = 5.0       # calibration:sentinel_mce_threshold (pp)
# New-format early-warning tier: looser so a broken new format is caught early.
SENTINEL_NEW_N_FLOOR = 300         # calibration:sentinel_new_n_floor
SENTINEL_NEW_MCE_THRESHOLD = 3.0   # calibration:sentinel_new_mce_threshold (pp)
SENTINEL_NEW_FORMAT_DAYS = 30
# A cohort whose flagged outcomes are >= this fraction explained by a shipped
# exclusion is "already covered" and is suppressed in a live run.
SENTINEL_COVERAGE_THRESHOLD = 0.40  # calibration:sentinel_coverage_threshold
# #1905 — a cohort whose coverage LOWER bound sits within this many points under
# the threshold is PARTIALLY explained: it still files (the threshold and the
# lower-bound decision are unchanged), but the body must not call it a candidate
# NEW break. #1896 was filed as one at 39.6% vs 40.0%.
SENTINEL_COVERAGE_MARGIN = 0.05

# The known-class vocabulary, in ONE place. Everything that walks the overlap
# classes — the fold, the coverage decision, the issue renderer — reads this
# tuple. #1904 happened because the renderer carried its OWN hard-coded tuple of
# six names and `kalshi_prop_threshold` was added to the diagnosis without being
# added there, so on #1142/#1143 the single class that explains the cell was the
# one class the reader could not see. A vocabulary duplicated at N sites drifts
# at N-1 of them; this is the fix for the class, not just the instance.
KNOWN_CLASS_KEYS: tuple[str, ...] = (
    "poly_placeholder",
    "esports_multi_bundle",
    "malformed_binary",
    "mex_normalization",
    "kalshi_prop_threshold",
    "void",
    "heuristic",
    # #1011: counted per outcome by the events scan (a soccer moneyline row NOT
    # graded three-way), no longer a structural shortcut keyed on the category.
    "soccer_2way",
    # #12421: the curve's #938 gate (every Kalshi golf ROUND market). Without it
    # the sentinel filed #12421/#12426 as unexplained P1 breaks over rows the
    # published curve never shows.
    "golf_round_price_unanchored",
)

# Exact union of the SCAN-COUNTED known classes, computed in SQL on the same pass
# (#1905). Not a class itself — it never names a playbook branch and is skipped
# when picking the dominant class. `poly_placeholder` is absent from it by
# construction: it comes from a bounded snapshot sample, not the mining scan.
_UNION_KEY = "__any_known__"

# #1057 — the placeholder-price SUB-COHORT. `poly_placeholder` was the one known
# class the backtest could not rediscover: a placeholder break lives only in the
# near-0.50 band, and every other view mixes that band with the rest of the
# source, so the band's error was diluted under the flag threshold. The band is
# the curve's own (POLY_PLACEHOLDER_EXCLUDE: polymarket, cp in [0.45, 0.55],
# inclusive), restated as numbers because the curve writes it as SQL text, and
# pinned against that text by test_calibration_sentinel_placeholder_band_1057.py.
#
# The band is a CANDIDATE, never a verdict: a near-0.50 price does not prove
# nobody traded. Confirmation is the existing bounded snapshot census
# (`_placeholder_fraction`) restricted to the band, inside the same evidence
# budget. A band cohort that census did not read is UNKNOWN, not a placeholder.
POLY_PLACEHOLDER_BAND: tuple[float, float] = (0.45, 0.55)
PRICE_BAND_PLACEHOLDER: str = SOURCE_LIQUIDITY_EXCLUSIONS["polymarket"]["never_traded_excluded"]
# Only Polymarket's curve exclusion is band-scoped. Kalshi's liquidity filter is
# all-bands, so a mid-band Kalshi cohort is not this class.
_PLACEHOLDER_BAND_SOURCES: tuple[str, ...] = ("polymarket",)
# Bound the number of flagged cohorts we build a (snapshot-touching) evidence
# census for, so a pathological run can't grind the snapshot table.
SENTINEL_MAX_EVIDENCE_COHORTS = 40
# A live run files AT MOST this many issues (highest-severity first, after
# cross-view dedup) so one run can't spam the board with 100+ near-duplicate
# cards. The rest are visible in the cached findings for the next run.
SENTINEL_MAX_ISSUES_PER_RUN = 6  # calibration:sentinel_max_issues_per_run

# Capture-mass / pass-rate cohort axis (2026-08-03 addendum): the cross-sport
# capture census runs every sweep so a MISSING or STARVED market class is
# flagged the same day, exactly like a miscalibrated cohort. Window is the
# resolved-games lookback; the cap bounds how many capture issues a run files.
SENTINEL_CAPTURE_WINDOW_DAYS = 30   # calibration:sentinel_capture_window_days
SENTINEL_CAPTURE_MAX_ISSUES = 4     # calibration:sentinel_capture_max_issues
_CAPTURE_BASELINE_REDIS_KEY = "bainluck:calibration_sentinel:capture_baseline"

# Guess/terminal/void resolution sources folded into the "heuristic" overlap
# signal — mirrors the inline NOT IN (...) list the main calibration scan uses.
_HEURISTIC_SOURCES = (
    "pass2_guess",
    "pass2_loser",
    "all_losers",
    "pass3_threshold",
    "binary_higher_wins",
    "multi_max_prob",
    "no_pregame_trading",
)
_VOID_SOURCES = ("did_not_play", "withdrew")


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested)
# ---------------------------------------------------------------------------
def series_family(external_id: str | None) -> str:
    """Coarse series/ticker-prefix family key.

    Kalshi tickers are ``SERIES-EVENTSUFFIX`` (e.g. ``KXPGATOUR-THOC26``); the
    prefix before the first ``-`` is the series family. Polymarket external_ids
    are less structured — fall back to the leading alpha run. Used as one cohort
    dimension so a single broken series (a new Olympics/Oscars format) surfaces
    without being diluted into its whole category.
    """
    if not external_id:
        return "unknown"
    head = external_id.split("-", 1)[0]
    # Strip a trailing digit run so e.g. "KXNBA2026" and "KXNBA2025" fold together.
    i = len(head)
    while i > 0 and head[i - 1].isdigit():
        i -= 1
    return (head[:i] or head)[:60]


def structure_class(n_outcomes: int, mutually_exclusive: bool) -> str:
    """Market-structure dimension: binary / mex_multi / multi_nonmex / single."""
    if n_outcomes == 2:
        return "binary"
    if n_outcomes >= 3:
        return "mex_multi" if mutually_exclusive else "multi_nonmex"
    return "single"


def dedup_overlapping(cohorts: list[dict]) -> list[dict]:
    """Collapse cohorts that describe the SAME underlying break at different
    granularities.

    The cohort views intentionally re-slice the same rows (a poly-hockey break
    surfaces as `category=hockey`, `source=poly·category=hockey`,
    `category=hockey·structure=...` all at once). For FILING we want one issue per
    break, so — walking a severity-sorted list — drop any cohort whose dimension
    VALUE set is a subset/superset of one already kept (the same break family, a
    coarser/finer cut). The first (highest-severity) survivor wins. Cohorts with
    disjoint value sets are independent breaks and both survive.
    """
    kept: list[dict] = []
    kept_valuesets: list[frozenset] = []
    for c in cohorts:
        vals = frozenset(c["dims"].values())
        if any(vals <= ks or ks <= vals for ks in kept_valuesets):
            continue
        kept.append(c)
        kept_valuesets.append(vals)
    return kept


def cohort_fingerprint(cohort_key: tuple[tuple[str, str], ...]) -> str:
    """Stable 12-char fingerprint of a cohort's (dim, value) pairs.

    Two runs of the same cohort produce the same fingerprint, so a re-run
    accretes on / dedupes against the existing issue instead of filing a
    duplicate (design §4).
    """
    raw = "|".join(f"{d}={v}" for d, v in sorted(cohort_key))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def passes_flag(total_n: int, mce: float | None, is_new_format: bool) -> bool:
    """Flag rule (design §1/§2): n >= floor AND mce >= threshold, with a looser
    early-warning tier for new formats."""
    if mce is None:
        return False
    if is_new_format:
        return total_n >= SENTINEL_NEW_N_FLOOR and mce >= SENTINEL_NEW_MCE_THRESHOLD
    return total_n >= SENTINEL_N_FLOOR and mce >= SENTINEL_MCE_THRESHOLD


def severity_for(mce: float, is_new_format: bool) -> str:
    """P1 for a big established break, P2 for a moderate one, P3 for early-warning."""
    if is_new_format:
        return "P3"
    if mce >= 10.0:
        return "P1"
    return "P2"


# --- #1911: raw vs published ------------------------------------------------

#: Minimum surviving outcomes before a published MCE means anything. An
#: exclusion that leaves nine rows behind has not produced a well-calibrated
#: cell; it has produced a cell too small to judge, and reporting 0.0pp for it
#: would be the loudest possible false all-clear.
PUBLISHED_MIN_N = 200

#: The five dispositions. Named as verbs about the EXCLUSION, because that is
#: the thing whose behaviour the pair of numbers actually describes.
DISP_EXCLUSION_WORKING = "exclusion_working"
DISP_REAL_BREAK = "real_break"
DISP_EXCLUSION_HARMS = "exclusion_harms"
DISP_PUBLISHED_UNKNOWN = "published_unknown"
#: #12492 / #12611: the cohort has a canonical evaluation, and either it has
#: zero surviving rows on the published curve or its published cell sits under
#: `/calibration`'s minimum-outcome publish bar (default 1,000), so readers do
#: not see this cohort on `/calibration`.
DISP_UNPUBLISHED = "unpublished_below_publish_bar"
#: CAL-P067. Not a sibling of the dispositions above — a disposition that
#: OUTRANKS all of them, because it is about whether the pair of numbers means
#: anything, not about what the pair says.
DISP_NOT_PROVABLE = "not_provable_selection_biased"

#: #1911 parity (Root, 2026-10-15): WHAT the scan's complement is. The mining
#: scan counts a FINITE set of exclusion classes; the canonical published chain
#: (`_calibration_population_ctes`) applies many more — the Kalshi writer bar,
#: liquidity, opening timing, identity quarantine, field completeness. So the
#: survivors of the scan's own mask are the published population only where that
#: mask IS the curve's whole exclusion set. Root's Weather trace (two closed
#: questions, outcomes 218261839 and 222390511) is the specimen: both rejected by
#: the canonical chain at `is_below_writer_bar`, both counted by this scan as
#: PUBLISHED, raw_n = pub_n = 1. A mask survivor is labelled as one, and the
#: published number it cannot see is UNKNOWN — never filled in from the mask.
PUBLISHED_BASIS_CANONICAL = "canonical"
PUBLISHED_BASIS_LIMITED_MASK = "limited_mask"


def published_basis(provenance: str | None) -> str:
    """Whether a cohort's scan complement IS the published population.

    Events: the events scan builds its published aggregate from the curve's
    own ``events_sql`` admission — the soccer two-way exclusion AND the
    two-way branch's decided-game, price-inside-(0, 1) rule (CERT-4150 found
    the scan had only the first, so ties and terminal prices read as
    published). Its parity with the curve's SQL is executed, not asserted:
    ``tests/integration/test_calibration_sentinel_events_parity_1911_pg.py``.
    Futures: the scan's six classes are a strict subset of the canonical
    gates, so its survivors are a limited mask unless evaluated through
    ``_calibration_population_ctes()`` directly (#12492/#12611).
    """
    return (
        PUBLISHED_BASIS_CANONICAL
        if provenance == "events"
        else PUBLISHED_BASIS_LIMITED_MASK
    )


def should_file_cohort(cohort: dict, *, suppress_known: bool = True) -> bool:
    """Whether a flagged cohort should file a GitHub issue (#12492 / #12611).

    In live mode (``suppress_known=True``), only cohorts with a measured break
    on the published curve users actually see (``real_break`` or
    ``exclusion_harms``) file. Cohorts already covered by a shipped exclusion,
    cohorts absent or below the curve's publish bar (``unpublished_below_publish_bar``),
    unverified comparisons (``published_unknown``), and selection-biased cohorts
    (``not_provable_selection_biased``) stay visible in durable findings without
    filing broken-curve alerts for rows hidden from `/calibration`.
    """
    if not suppress_known:
        return True
    if bool(cohort.get("explained_by")):
        return False
    return cohort.get("disposition") in (DISP_REAL_BREAK, DISP_EXCLUSION_HARMS)


def raw_vs_published(
    raw_mce: float | None,
    published_mce: float | None,
    published_n: int,
    threshold: float,
    graded_share: float | None = None,
    *,
    basis: str = PUBLISHED_BASIS_CANONICAL,
    mask_mce: float | None = None,
    mask_n: int = 0,
    publish_bar: int | None = None,
    published_cell_n: int | None = None,
) -> tuple[str, str]:
    """``(disposition, why)`` from the RAW and PUBLISHED miscalibration pair.

    #1911. The sentinel mines the raw, un-excluded population — its own
    docstring says so — and had no view of the curve users see. So a cohort a
    shipped exclusion ALREADY FIXES filed at full raw severity: #1142 went in
    as a P1 at 21.33pp against a published 3.69pp, under a 5.0pp threshold.

    Why no threshold tuning fixes that, since it is the first thing anyone
    tries: coverage counts EXCLUDED rows, and the disposition depends on what
    the REMAINING rows do. #1142's exclusion drops 23.0% of the cohort and
    takes it from 21.33pp to 3.69pp — because the rows it drops are the
    miscalibrated ones. A cell can be 5%-covered and fully fixed, or
    60%-covered and still broken. Coverage cannot answer the question.

    The third case is the one worth the build. An exclusion that removes GOOD
    rows and leaves the curve WORSE than the raw population is invisible to
    every instrument we have — coverage rises, the raw number looks fine, and
    the published number nobody computed is the only place it shows. Nothing
    looks for this today.

    **CAL-P067 puts one check in front of all four (Fable ruling).** If under
    half of the cell's resolved outcomes are graded, neither number means
    anything about the population, and the four dispositions above are all
    statements about the graded subset. ``exclusion_working`` is the dangerous
    one: the exclusion may well be working on the quarter we can see, and that
    licenses nothing about the three-quarters we cannot. So this short-circuits
    rather than being weighed alongside — a false all-clear averaged with a true
    finding is still a false all-clear.
    """
    if graded_share is not None:
        verdict, share, why = provability_from_share(graded_share)
        if verdict == PROVABILITY_NOT_PROVABLE:
            return DISP_NOT_PROVABLE, why
    if raw_mce is None:
        return DISP_PUBLISHED_UNKNOWN, "raw MCE unavailable"
    if basis != PUBLISHED_BASIS_CANONICAL:
        # #1911 parity: no published number exists here to compare against. The
        # raw alarm stands as raw, and the mask is named as a mask.
        mask = (
            f"{mask_mce:.2f}pp over {mask_n} limited-mask survivors"
            if mask_mce is not None
            else f"{mask_n} limited-mask survivors, too few for an MCE"
        )
        return (
            DISP_PUBLISHED_UNKNOWN,
            f"the published curve is not measured by this scan — UNKNOWN, so the "
            f"raw {raw_mce:.2f}pp is the only number that stands up. The scan's "
            f"own limited exclusion mask leaves {mask}; that is not what users see "
            f"(the published curve applies further gates the scan does not count)",
        )
    if publish_bar is not None:
        cell_n = published_cell_n if published_cell_n is not None else published_n
        if published_n == 0 or cell_n < publish_bar or published_n < PUBLISHED_MIN_N:
            return (
                DISP_UNPUBLISHED,
                f"no published cell clears the {publish_bar}-outcome publish bar "
                f"(cohort canonical n={published_n}, cell n={cell_n}) — readers "
                f"do not see this cohort on /calibration",
            )
    if published_mce is None:
        return (
            DISP_PUBLISHED_UNKNOWN,
            f"only {published_n} outcomes survive the shipped exclusions "
            f"(floor {PUBLISHED_MIN_N}) — too few to judge the published curve, "
            f"so the raw {raw_mce:.2f}pp is the only number that stands up",
        )

    raw_over = raw_mce >= threshold
    pub_over = published_mce >= threshold

    if raw_over and not pub_over:
        return (
            DISP_EXCLUSION_WORKING,
            f"raw {raw_mce:.2f}pp is over the {threshold:.1f}pp threshold but the "
            f"published curve is {published_mce:.2f}pp (n={published_n}) — the "
            f"shipped exclusion is doing its job and users are not seeing this",
        )
    if raw_over and pub_over:
        return (
            DISP_REAL_BREAK,
            f"raw {raw_mce:.2f}pp AND published {published_mce:.2f}pp "
            f"(n={published_n}) are both over {threshold:.1f}pp — the exclusion "
            f"does not reach this, and users see it",
        )
    if not raw_over and pub_over:
        return (
            DISP_EXCLUSION_HARMS,
            f"raw {raw_mce:.2f}pp is UNDER the {threshold:.1f}pp threshold but the "
            f"published curve is {published_mce:.2f}pp (n={published_n}) — an "
            f"exclusion is removing good rows and making the curve WORSE. Nothing "
            f"else looks for this",
        )
    return (
        DISP_EXCLUSION_WORKING,
        f"raw {raw_mce:.2f}pp and published {published_mce:.2f}pp are both under "
        f"{threshold:.1f}pp",
    )


def hook_signature(buckets: list[dict]) -> bool:
    """True if the cohort shows the high-cp-low-winrate 'hook' (the sign-flip /
    placeholder signature): the top confidence bands (cp >= 0.7) resolve well
    below their predicted rate. This is the shape both the poly-Under sign class
    and the placeholder class leave behind."""
    top_n = 0
    top_win = 0
    top_cp = 0.0
    for b in buckets:
        if b["n"] == 0:
            continue
        avg_cp = b["sum_prob"] / b["n"]
        if avg_cp >= 0.7:
            top_n += b["n"]
            top_win += b["winners"]
            top_cp += b["sum_prob"]
    if top_n < 50:
        return False
    winrate = top_win / top_n
    pred = top_cp / top_n
    return (pred - winrate) >= 0.15


def classify_coverage(
    overlap_fractions: dict[str, float],
    category: str | None,
    provenance: str,
) -> tuple[str | None, float]:
    """Decide whether a flagged cohort's miscalibration is already explained by a
    SHIPPED exclusion. Returns (explained_by, coverage_fraction).

    ``overlap_fractions`` maps a known-class key to the fraction of the cohort's
    outcomes it covers (esports_multi_bundle / malformed_binary / mex_normalization
    / void / heuristic / poly_placeholder / kalshi_prop_threshold /
    golf_round_price_unanchored). The vocabulary
    must stay a SUPERSET of what the curve actually excludes: any exclusion the
    curve ships but this cannot name reads as a fully unexplained break and files
    a P1 against a cohort that is already handled (CAL-P013 — six such issues were
    open at once).

    #1011 — ``soccer_2way`` is a COUNTED class like the rest. It used to be a
    structural shortcut: every events-table soccer cohort returned
    ``('soccer_2way', 1.0)``. Once the curve admits soccer graded three-way
    (matches since the v4636 capture that keep the draw and ended at full
    time), that shortcut would mark a newly broken three-way cohort fully
    EXPLAINED and hide the very regression #1011 must surface. The events scan
    now counts, per outcome, only the rows the curve still excludes, and grades
    the admitted ones three-way under their own ``structure=three_way`` cohort,
    where no shipped exclusion applies.

    #1905 — COVERAGE IS THE UNION, NOT THE MAX. This used to pick the single
    largest class and compare *that* to the threshold, so a cohort two shipped
    exclusions cover 30% + 14% scored 0.30 and filed as a fully UNEXPLAINED P1.
    Two of the six calibration cells on the 2026-08-17 red list exist only
    because of it, and one by a rounding margin:

      #1896 tennis/binary  malformed_binary 39.6%  vs 40.0% -> filed by 0.4pp
      #1144 poly/politics  mex_normalization 37.6% vs 40.0% -> filed by 2.4pp
      #1895 poly/mma       malformed 30.2% + poly_placeholder 14.0% -> union
                           <=44.2% would have cleared

    The classes are NOT disjoint (one outcome can be both void and malformed),
    so summing the fractions overstates. The exact union is counted in SQL on the
    same scan and arrives as ``_UNION_KEY``; use it when present. ``poly_placeholder``
    is estimated post-hoc from a bounded snapshot SAMPLE and so cannot join that
    exact union — the honest combination is therefore ``max(exact_union,
    poly_placeholder)``, which is still a strict LOWER bound on the true union and
    strictly better than the old max-over-singletons.

    The RETURNED NAME stays the dominant class, because that is what selects the
    playbook branch a reader follows. Only the number being thresholded changes.
    """
    best_key = None
    best_frac = 0.0
    for key, frac in overlap_fractions.items():
        if key == _UNION_KEY:
            continue
        if frac > best_frac:
            best_frac = frac
            best_key = key

    # Coverage judged on the union; naming still by the dominant class. The
    # AUTOMATIC decision uses the LOWER bound, because suppressing a real break
    # ships miscalibration to users while over-filing only makes noise. Where the
    # bounds straddle the threshold the cell still files, but the body says so
    # out loud rather than claiming "UNEXPLAINED" — see coverage_bounds.
    lower, _upper = coverage_bounds(overlap_fractions)
    if lower >= SENTINEL_COVERAGE_THRESHOLD:
        return best_key, lower
    return None, lower


def coverage_bounds(overlap_fractions: dict[str, float]) -> tuple[float, float]:
    """(lower, upper) bounds on the fraction of a cohort explained by shipped
    exclusions.

    Two kinds of number arrive here and they cannot be combined exactly:

    * the SCAN-COUNTED classes, whose true union is counted in SQL on the mining
      pass and is therefore exact (``_UNION_KEY``); and
    * ``poly_placeholder``, estimated from a bounded snapshot SAMPLE, which
      cannot join that union because the sample does not carry the other classes'
      flags.

    So the honest answer is an interval, not a point:

        lower = max(exact_union, poly_placeholder)   # they might fully overlap
        upper = min(1.0, exact_union + poly_placeholder)  # or be disjoint

    #1895 is exactly this shape: malformed_binary 30.2% + poly_placeholder 14.0%
    => somewhere in [30.2%, 44.2%], and the 40% threshold sits INSIDE that
    interval. Neither "explained" nor "unexplained" is a true statement about it.
    Reporting a single number there — in either direction — invents a fact, which
    is the gotcha #53 move this file keeps having to unlearn.
    """
    exact = overlap_fractions.get(_UNION_KEY, 0.0)
    placeholder = overlap_fractions.get("poly_placeholder", 0.0)
    singles = [f for k, f in overlap_fractions.items() if k != _UNION_KEY]
    # Guard older cached findings that predate the exact union column: fall back
    # to the largest single class so they keep their previous reading instead of
    # collapsing to 0% coverage and re-filing everything.
    lower = max([exact, placeholder] + (singles or [0.0]))
    upper = max(lower, min(1.0, exact + placeholder))
    return lower, upper


COVERAGE_EXPLAINED = "explained"
COVERAGE_AMBIGUOUS = "ambiguous"
COVERAGE_PARTIAL = "partial"
COVERAGE_UNEXPLAINED = "unexplained"


def coverage_band(overlap_fractions: dict[str, float]) -> str:
    """Which diagnosis a cohort's coverage supports. Reads the same bounds the
    automatic decision does and never changes it: only ``explained`` is
    suppressed; the other three all file and differ only in what the body says.

    * ``ambiguous`` — the threshold falls INSIDE [lower, upper] (#1895's shape).
    * ``partial`` — #1905's second sub-defect. Even an exact union is a hand-set
      cliff: 39.6% vs 40.0% must not read the same as 0%. A lower bound within
      ``SENTINEL_COVERAGE_MARGIN`` under the threshold is partially explained.
    * ``unexplained`` — everything below the band: a candidate NEW break.
    """
    lower, upper = coverage_bounds(overlap_fractions)
    if lower >= SENTINEL_COVERAGE_THRESHOLD:
        return COVERAGE_EXPLAINED
    if upper >= SENTINEL_COVERAGE_THRESHOLD:
        return COVERAGE_AMBIGUOUS
    # Rounded: 0.40 - 0.05 is 0.35000000000000003 in floats, which would push
    # an exact 35.0% out of its own band.
    if lower >= round(SENTINEL_COVERAGE_THRESHOLD - SENTINEL_COVERAGE_MARGIN, 9):
        return COVERAGE_PARTIAL
    return COVERAGE_UNEXPLAINED


PLACEHOLDER_ARTIFACT = "placeholder_artifact"
PLACEHOLDER_PARTIAL = "placeholder_partial"
PLACEHOLDER_NOT_PLACEHOLDER = "not_placeholder"
PLACEHOLDER_UNKNOWN = "evidence_unavailable"


def placeholder_band_diagnosis(
    dims: dict, overlap_fractions: dict[str, float], evidence: str
) -> dict | None:
    """#1057 — what a flagged placeholder-band cohort's evidence supports.

    ``None`` for any cohort not keyed by ``price_band``. Otherwise the verdict
    reads ONLY the snapshot census's no-bid/no-trade fraction, judged with the
    same threshold and margin as every other coverage decision (no number of its
    own):

    * ``placeholder_artifact`` — at least the coverage threshold of a bounded
      sample of the band never showed a bid or trade: the explanation policy's
      bar is met. A policy label, not an all-cohort finding — the traded
      remainder's error and the published curve are not measured by it.
    * ``placeholder_partial`` — within the margin under it.
    * ``not_placeholder`` — below the margin: missing trading evidence does not
      meet the bar to explain the miss, though a nonzero fraction is still a
      measurement. It does NOT by itself call the cohort a forecast failure:
      the overall diagnosis (other classes, published curve) still decides that.
    * ``evidence_unavailable`` — the census did not read this band (``evidence``
      says why). Price alone is never promoted to a placeholder verdict.
    """
    if "price_band" not in dims:
        return None
    ph = overlap_fractions.get("poly_placeholder")
    if ph is None:
        verdict = PLACEHOLDER_UNKNOWN
    else:
        verdict = {
            COVERAGE_EXPLAINED: PLACEHOLDER_ARTIFACT,
            COVERAGE_PARTIAL: PLACEHOLDER_PARTIAL,
        }.get(coverage_band({"poly_placeholder": ph}), PLACEHOLDER_NOT_PLACEHOLDER)
    return {
        "band": dims["price_band"],
        "verdict": verdict,
        "no_bid_fraction": ph,
        "evidence": evidence,
    }


# The cohort "views" — each maps a fine-grained scan row to a cohort key, or None
# to skip. Mining folds the fine rows into every view so a break is caught at
# whatever granularity it lives (a whole source, a single series, a structure ×
# category combo). Provenance is carried in every key (the r127 hard field).
def _cohort_views(row: dict) -> list[tuple[tuple[str, str], ...]]:
    src = row["source"]
    cat = row["category"]
    fam = row["series_family"]
    struct = row["structure_class"]
    prov = row["provenance"]
    views = [
        (("provenance", prov), ("source", src)),
        (("provenance", prov), ("category", cat)),
        (("provenance", prov), ("source", src), ("category", cat)),
        (("provenance", prov), ("source", src), ("structure", struct)),
        (("provenance", prov), ("category", cat), ("structure", struct)),
        (("provenance", prov), ("source", src), ("series", fam)),
    ]
    # #1057: one source-level view per eligible source, so the band costs one
    # cohort per source rather than one per category of the evidence budget.
    band = row.get("price_band")
    if band and src in _PLACEHOLDER_BAND_SOURCES:
        views.append((("provenance", prov), ("source", src), ("price_band", band)))
    return views


# ---------------------------------------------------------------------------
# SQL — the cheap mining scan (no snapshot join). Two populations, unioned by
# provenance so the r127 wrong-table split is a first-class dimension.
# ---------------------------------------------------------------------------
_FUTURES_MINING_SQL = """
WITH base AS (
    SELECT
        fm.source AS source,
        COALESCE(fm.llm_sport_category, 'unknown') AS category,
        -- Series-family is only meaningful for tickered sources (Kalshi/DataGolf
        -- tickers are SERIES-EVENT); Polymarket external_ids are unique slugs, so
        -- collapse those to the category to keep this dimension bounded.
        CASE WHEN fm.source IN ('kalshi', 'datagolf')
             THEN split_part(fm.external_id, '-', 1)
             ELSE COALESCE(fm.llm_sport_category, 'unknown')
        END AS ext_prefix,
        fm.mutually_exclusive AS mutually_exclusive,
        fm.created_at AS created_at,
        fo.is_winner AS is_winner,
        fo.resolution_source AS resolution_source,
        -- CAL-P013: the SHIPPED prop-threshold exclusion, rendered from the
        -- curve's own canonical predicate rather than re-typed here. Without it
        -- the sentinel cannot EXPLAIN a cohort the curve already drops, and
        -- files it as a fully unexplained P1 break.
        {prop_threshold} AS is_kalshi_prop_threshold,
        -- #12421: the curve's `golf_round_price_unanchored` gate (#938), keyed on
        -- the same structure: a Kalshi golf market whose ticker's first segment
        -- names a round. Never on the price or the outcome.
        {golf_round} AS is_golf_round_price_unanchored,
        COALESCE(fo.calibration_probability, fo.opening_probability) AS cp,
        COUNT(*) OVER (PARTITION BY fo.market_id) AS n_outcomes,
        SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) OVER (PARTITION BY fo.market_id) AS n_winners,
        SUM(COALESCE(fo.calibration_probability, fo.opening_probability)) OVER (PARTITION BY fo.market_id) AS cp_sum
    FROM futures_outcomes fo
    JOIN futures_markets fm ON fm.id = fo.market_id
    WHERE fm.status = 'resolved'
      AND COALESCE(fo.calibration_probability, fo.opening_probability) IS NOT NULL
)
SELECT
    'futures' AS provenance,
    source,
    category,
    ext_prefix AS series_family,
    CASE WHEN n_outcomes = 2 THEN 'binary'
         WHEN mutually_exclusive AND n_outcomes >= 3 THEN 'mex_multi'
         WHEN n_outcomes >= 3 THEN 'multi_nonmex'
         ELSE 'single' END AS structure_class,
    LEAST(FLOOR(cp * 10)::int, 9) AS bucket,
    -- #1057: the placeholder-band CANDIDATE, by price alone (no snapshot join
    -- here). NULL outside the band and for every other source, so it splits only
    -- the Polymarket rows of buckets 4 and 5.
    CASE WHEN source IN {band_sources} AND {band_predicate}
         THEN '{band_label}' END AS price_band,
    COUNT(*) AS n,
    SUM(CASE WHEN is_winner THEN 1 ELSE 0 END) AS winners,
    SUM(cp) AS sum_prob,
    SUM(CASE WHEN n_outcomes = 2 AND n_winners <> 1 THEN 1 ELSE 0 END) AS malformed_binary_n,
    SUM(CASE WHEN category = 'esports' AND n_outcomes >= 3 AND n_winners >= 2 THEN 1 ELSE 0 END) AS esports_bundle_n,
    SUM(CASE WHEN mutually_exclusive AND n_outcomes >= 3 AND n_winners = 1 AND cp_sum > 1.15 THEN 1 ELSE 0 END) AS mex_norm_n,
    SUM(CASE WHEN resolution_source IN {void_in} THEN 1 ELSE 0 END) AS void_n,
    SUM(CASE WHEN resolution_source IN {heuristic_in} THEN 1 ELSE 0 END) AS heuristic_n,
    SUM(CASE WHEN is_kalshi_prop_threshold THEN 1 ELSE 0 END) AS kalshi_prop_threshold_n,
    SUM(CASE WHEN is_golf_round_price_unanchored THEN 1 ELSE 0 END) AS golf_round_price_unanchored_n,
    -- #1905: the EXACT union of the five scan-counted known classes, on the same
    -- pass. The per-class SUMs above double-count any outcome in two classes (an
    -- outcome can be both void and malformed_binary), so they can neither be
    -- summed into a union nor maxed into one. Only an OR inside a single CASE
    -- gives the true union, and it costs nothing extra here.
    SUM(CASE WHEN {known_union} THEN 1 ELSE 0 END) AS any_known_n,
    -- #1911 (CAL-P065): THE PUBLISHED CURVE, on the same pass.
    --
    -- The three sums above this line describe the RAW population. These three
    -- describe what a user actually sees: the same rows with the shipped
    -- exclusions applied. It is the identical predicate, negated — which is
    -- why it is interpolated from one fragment rather than re-typed, so the
    -- raw and published views can never drift apart by an edit to one of them.
    --
    -- The sentinel filed #1142 at 21.33pp raw against 3.69pp published because
    -- it had no way to compute the second number. No coverage tuning could
    -- have fixed that: coverage counts EXCLUDED rows, and the disposition
    -- depends on what the REMAINING rows do. Those are not related by a
    -- fraction — #1142's exclusion drops 23.0% of the cohort and takes the
    -- cell from 21.33pp to 3.69pp precisely because the dropped rows are the
    -- miscalibrated ones.
    SUM(CASE WHEN {known_union} THEN 0 ELSE 1 END) AS pub_n,
    SUM(CASE WHEN {known_union} THEN 0 WHEN is_winner THEN 1 ELSE 0 END) AS pub_winners,
    SUM(CASE WHEN {known_union} THEN 0 ELSE cp END) AS pub_sum_prob,
    MIN(created_at) AS min_created_at
FROM base
GROUP BY 1, 2, 3, 4, 5, 6, 7
"""

#: The shipped-exclusion union, as ONE expression. Interpolated four times into
#: the mining scan — once to COUNT the excluded rows, three times to build the
#: published aggregate from their complement. Written once because a raw view
#: and a published view that disagree about what "excluded" means would produce
#: a confident comparison between two different populations.
_KNOWN_UNION_SQL = """(
                   (n_outcomes = 2 AND n_winners <> 1)
                   OR (category = 'esports' AND n_outcomes >= 3 AND n_winners >= 2)
                   OR (mutually_exclusive AND n_outcomes >= 3 AND n_winners = 1 AND cp_sum > 1.15)
                   OR resolution_source IN {void_in}
                   OR resolution_source IN {heuristic_in}
                   OR is_kalshi_prop_threshold
                   OR is_golf_round_price_unanchored
             )"""

# Events population: moneyline home/away split (2-way). Draws are intentionally
# LEFT IN as losses for both sides — that's exactly what surfaces the soccer
# draw-omission (soccer_2way) miscalibration. Events has no created_at column
# (schema drift), so new-format detection does not apply here.
#
# #1011 — a soccer match the curve grades THREE-WAY is graded the same way here:
# the last pre-kickoff consensus pair (which keeps the draw as 1 - home - away)
# yields home, away AND draw outcomes, drawn matches included, under its own
# ``structure_class = 'three_way'``. The admission test is the curve's own
# (``app/utils/soccer_three_way.py``, bound from SOCCER_THREE_WAY_PARAMS): kicked
# off since v4636, the pair keeps the draw, and the row says the match ended at
# full time. Every OTHER soccer row is the historical two-way exclusion and is
# counted per outcome as ``soccer_2way_n``, with the published view built from
# its complement — so an events/soccer cohort is explained only by the rows the
# curve actually drops, and a bad three-way cohort reads as a real break.
_EVENTS_MINING_SQL = """
WITH ev AS (
    SELECT split_part(s.key, '_', 1) AS category,
           s.key LIKE 'soccer_%' AS is_soccer,
           e.home_score, e.away_score,
           e.opening_home_probability, e.opening_away_probability,
           COALESCE(e.closing_home_probability, e.opening_home_probability) AS home_cp,
           COALESCE(e.closing_away_probability, e.opening_away_probability) AS away_cp,
           s.key LIKE 'soccer_%' AND COALESCE(
               e.commence_time >= :soccer_three_way_since
               AND (e.period = :soccer_regulation_period
                    OR e.box_score_data->'provider_box_evidence'
                           ->'provider_status'->>'name'
                       = :soccer_regulation_status)
               AND e.opening_home_probability > 0
               AND e.opening_away_probability > 0
               AND 1.0 - e.opening_home_probability::float
                       - e.opening_away_probability::float
                   >= :soccer_draw_residual_min,
               FALSE) AS three_way
    FROM events e
    JOIN sports s ON s.id = e.sport_id
    WHERE e.status IN ('completed', 'closed')
      AND e.home_score IS NOT NULL AND e.away_score IS NOT NULL
),
sides AS (
    SELECT category,
           'binary' AS structure_class,
           CASE WHEN home_score > away_score THEN 1 ELSE 0 END AS win,
           home_cp::float AS cp,
           is_soccer AS soccer_2way,
           -- #1911 parity (CERT-4150): the curve's two-way branch admits a side
           -- only on a decided game priced strictly inside (0, 1). A tie or a
           -- terminal 1.0/0.0 price is a RAW row here and never a published one.
           (home_score <> away_score AND home_cp > 0 AND home_cp < 1) AS curve_admits
    FROM ev
    WHERE NOT three_way AND home_cp IS NOT NULL
    UNION ALL
    SELECT category,
           'binary' AS structure_class,
           CASE WHEN away_score > home_score THEN 1 ELSE 0 END AS win,
           away_cp::float AS cp,
           is_soccer AS soccer_2way,
           (home_score <> away_score AND away_cp > 0 AND away_cp < 1) AS curve_admits
    FROM ev
    WHERE NOT three_way AND away_cp IS NOT NULL
    UNION ALL
    SELECT ev.category,
           'three_way' AS structure_class,
           tw.win,
           tw.cp,
           FALSE AS soccer_2way,
           -- The three-way branch's admission IS `three_way` (the curve's own).
           TRUE AS curve_admits
    FROM ev
    CROSS JOIN LATERAL (VALUES
        (ev.opening_home_probability::float,
         CASE WHEN ev.home_score > ev.away_score THEN 1 ELSE 0 END),
        (ev.opening_away_probability::float,
         CASE WHEN ev.away_score > ev.home_score THEN 1 ELSE 0 END),
        (1.0 - ev.opening_home_probability::float
             - ev.opening_away_probability::float,
         CASE WHEN ev.home_score = ev.away_score THEN 1 ELSE 0 END)
    ) AS tw(cp, win)
    WHERE ev.three_way
)
SELECT
    'events' AS provenance,
    'odds_api' AS source,
    category AS category,
    'events_moneyline' AS series_family,
    structure_class,
    LEAST(FLOOR(cp * 10)::int, 9) AS bucket,
    COUNT(*) AS n,
    SUM(win) AS winners,
    SUM(cp) AS sum_prob,
    0 AS malformed_binary_n,
    0 AS esports_bundle_n,
    0 AS mex_norm_n,
    0 AS void_n,
    0 AS heuristic_n,
    0 AS kalshi_prop_threshold_n,
    0 AS golf_round_price_unanchored_n,
    SUM(CASE WHEN soccer_2way THEN 1 ELSE 0 END) AS soccer_2way_n,
    -- soccer_2way is the only shipped exclusion on events, so it IS the union.
    SUM(CASE WHEN soccer_2way THEN 1 ELSE 0 END) AS any_known_n,
    -- #1911: the published population — what the curve's `events_sql` admits.
    -- Emitted explicitly rather than left to a default, so an events cohort
    -- reports a real published MCE instead of a missing number that reads as
    -- "under threshold". CERT-4150: the soccer two-way exclusion alone is NOT
    -- that population (ties and terminal prices were counted as published);
    -- `curve_admits` carries the curve's remaining admission rules, and
    -- `test_calibration_sentinel_events_parity_1911_pg.py` runs the curve's own
    -- SQL beside this one so the two cannot drift apart unseen.
    SUM(CASE WHEN soccer_2way OR NOT curve_admits THEN 0 ELSE 1 END) AS pub_n,
    SUM(CASE WHEN soccer_2way OR NOT curve_admits THEN 0 ELSE win END) AS pub_winners,
    SUM(CASE WHEN soccer_2way OR NOT curve_admits THEN 0 ELSE cp END) AS pub_sum_prob,
    NULL::timestamptz AS min_created_at
FROM sides
GROUP BY category, structure_class, bucket
"""

#: Bind parameters per mining scan. Only the events scan applies the #1011
#: contract; the futures scan has no bound parameters.
_MINING_SCAN_PARAMS: dict[str, dict] = {
    "futures": {},
    "events": SOCCER_THREE_WAY_PARAMS,
}


def _in_list(items: tuple[str, ...]) -> str:
    """SQL IN-list literal from trusted module constants (no user input)."""
    return "(" + ", ".join("'" + x.replace("'", "''") + "'" for x in items) + ")"


def _band_predicate(price_expr: str) -> str:
    """#1057: ``price_expr`` inside the placeholder band, inclusive at both ends
    as the curve writes it. Inline literals from the module constant, like
    ``_in_list``; the mining scan, the cohort WHERE and the census all use it."""
    lo, hi = POLY_PLACEHOLDER_BAND
    return f"{price_expr} BETWEEN {lo!r} AND {hi!r}"


# Bake the trusted resolution-source lists into the futures scan (inline literals,
# matching the main calibration scan's NOT IN (...) style — avoids asyncpg
# array-param type ambiguity).
_FUTURES_MINING_SQL = _FUTURES_MINING_SQL.format(
    void_in=_in_list(_VOID_SOURCES),
    heuristic_in=_in_list(_HEURISTIC_SOURCES),
    # #1911: rendered ONCE, substituted into all four sites. The raw and
    # published aggregates are the two sides of this single predicate.
    known_union=_KNOWN_UNION_SQL.format(
        void_in=_in_list(_VOID_SOURCES),
        heuristic_in=_in_list(_HEURISTIC_SOURCES),
    ),
    # CAL-P013: imported, never re-typed. If the curve's band or regex moves,
    # the sentinel's explanation moves with it in the same commit.
    prop_threshold=kalshi_prop_threshold_exclude_sql(
        source="fm.source",
        name="fo.name",
        category="COALESCE(fm.llm_sport_category, 'unknown')",
        calibration_probability="fo.calibration_probability",
        opening_probability="fo.opening_probability",
    ),
    golf_round=(
        "(fm.source = 'kalshi'"
        " AND COALESCE(fm.llm_sport_category, 'unknown') = 'golf'"
        f" AND split_part(fm.external_id, '-', 1) ~ '{ROUND_SERIES_PATTERN}')"
    ),
    band_sources=_in_list(_PLACEHOLDER_BAND_SOURCES),
    band_predicate=_band_predicate("cp"),
    band_label=PRICE_BAND_PLACEHOLDER,
)


def _empty_buckets() -> list[dict]:
    return [{"bucket": i, "n": 0, "winners": 0, "sum_prob": 0.0} for i in range(10)]


def _fold_row_into_cohort(cohort: dict, row: dict) -> None:
    """Accumulate one fine-grained scan row into a cohort aggregate."""
    b = cohort["buckets"][row["bucket"]]
    b["n"] += row["n"]
    b["winners"] += row["winners"]
    b["sum_prob"] += float(row["sum_prob"] or 0.0)
    cohort["total_n"] += row["n"]
    cohort["overlap_counts"]["malformed_binary"] += row["malformed_binary_n"]
    cohort["overlap_counts"]["esports_multi_bundle"] += row["esports_bundle_n"]
    cohort["overlap_counts"]["mex_normalization"] += row["mex_norm_n"]
    cohort["overlap_counts"]["void"] += row["void_n"]
    cohort["overlap_counts"]["heuristic"] += row["heuristic_n"]
    cohort["overlap_counts"]["kalshi_prop_threshold"] += row["kalshi_prop_threshold_n"]
    # #12421: `.get`, so a row from a scan that predates the column folds as 0.
    cohort["overlap_counts"]["golf_round_price_unanchored"] += (
        row.get("golf_round_price_unanchored_n") or 0
    )
    # #1011: emitted by the events scan only; a futures row folds as 0.
    cohort["overlap_counts"]["soccer_2way"] += row.get("soccer_2way_n") or 0
    # Exact per-scan-row union folds additively across rows: the mining scan
    # groups by (source, category, series, structure, bucket), so no OUTCOME is
    # counted by two rows and summing the per-row unions IS the cohort union.
    cohort["overlap_counts"][_UNION_KEY] += row.get("any_known_n") or 0
    # #1911: the scan's complement, accumulated in lockstep with the raw one.
    # It is the published curve only where `published_basis` says canonical;
    # `_finalize_cohort` decides which name it is reported under.
    pb = cohort["survivor_buckets"][row["bucket"]]
    pb["n"] += row.get("pub_n") or 0
    pb["winners"] += row.get("pub_winners") or 0
    pb["sum_prob"] += float(row.get("pub_sum_prob") or 0.0)
    cohort["survivor_n"] += row.get("pub_n") or 0
    mca = row.get("min_created_at")
    if mca is not None:
        cur = cohort["min_created_at"]
        cohort["min_created_at"] = mca if cur is None else min(cur, mca)


def _new_cohort(cohort_key: tuple[tuple[str, str], ...], sample_row: dict) -> dict:
    d = dict(cohort_key)
    return {
        "cohort_key": cohort_key,
        "fingerprint": cohort_fingerprint(cohort_key),
        "dims": d,
        "provenance": d.get("provenance", "?"),
        "category": d.get("category"),
        "buckets": _empty_buckets(),
        "total_n": 0,
        "survivor_buckets": _empty_buckets(),
        "survivor_n": 0,
        "overlap_counts": {
            "malformed_binary": 0,
            "esports_multi_bundle": 0,
            "mex_normalization": 0,
            "void": 0,
            "kalshi_prop_threshold": 0,
            "golf_round_price_unanchored": 0,
            "heuristic": 0,
            "soccer_2way": 0,
            _UNION_KEY: 0,
        },
        "min_created_at": None,
    }


def _finalize_cohort(cohort: dict, now_ts: float) -> dict:
    buckets = cohort["buckets"]
    cohort["mce"] = _compute_horizon_mce(buckets, weighted=True)
    # #1911: the same metric over the same cohort with the scan's exclusions
    # applied. `None` when they leave too little behind to say anything — an
    # absent number, never a flattering zero (gotcha #54).
    survivor_mce = (
        _compute_horizon_mce(cohort["survivor_buckets"], weighted=True)
        if cohort.get("survivor_n", 0) >= PUBLISHED_MIN_N
        else None
    )
    # #1911 parity: reported as PUBLISHED only where the scan's complement is the
    # published population. Otherwise the published pair is UNKNOWN (None, None)
    # and the survivors ride under their own name.
    basis = published_basis(cohort.get("provenance"))
    cohort["published_basis"] = basis
    if basis == PUBLISHED_BASIS_CANONICAL:
        cohort["published_mce"] = survivor_mce
        cohort["published_n"] = cohort.get("survivor_n", 0)
    else:
        cohort["published_mce"] = None
        cohort["published_n"] = None
        cohort["mask_survivor_mce"] = survivor_mce
        cohort["mask_survivor_n"] = cohort.get("survivor_n", 0)
    mca = cohort["min_created_at"]
    is_new = False
    if mca is not None:
        try:
            age_days = (now_ts - mca.timestamp()) / 86400.0
            is_new = age_days <= SENTINEL_NEW_FORMAT_DAYS
        except Exception:
            is_new = False
    cohort["is_new_format"] = is_new
    cohort["hook_signature"] = hook_signature(buckets)
    # Overlap fractions vs total_n (poly_placeholder is added later by the census).
    fracs = {}
    for k, cnt in cohort["overlap_counts"].items():
        fracs[k] = round(cnt / cohort["total_n"], 4) if cohort["total_n"] else 0.0
    cohort["overlap_fractions"] = fracs
    return cohort


# ---------------------------------------------------------------------------
# Evidence census (per flagged cohort) — the snapshot-touching part, bounded to
# the flagged cohorts only.
# ---------------------------------------------------------------------------
# Series-family, rendered exactly as _FUTURES_MINING_SQL computes it. Kept as one
# expression so the evidence pack and the census can never disagree about what
# "series=KXNHLGOAL" means.
_SERIES_FAMILY_SQL = (
    "CASE WHEN fm.source IN ('kalshi', 'datagolf') "
    "THEN split_part(fm.external_id, '-', 1) "
    "ELSE COALESCE(fm.llm_sport_category, 'unknown') END"
)


def _cohort_where(dims: dict) -> tuple[str, dict]:
    """Build a WHERE clause + params restricting the futures scan to a cohort.

    Only futures cohorts get the snapshot census (events have no snapshot bid
    evidence and no placeholder class).

    #1903 — SERIES IS NOW ACTUALLY HONORED. This docstring used to promise
    "Series/structure dims are honored where present" while the body filtered on
    source and category alone, so for any cohort keyed by ``series`` the evidence
    pack was drawn from the WHOLE source or the WHOLE category. That is not a
    cosmetic mismatch: on #1142, titled ``series=KXNHLGOAL``, every sample row
    came back ``KXATPMATCH-*`` / ``KXMLBKS-*``, and every one of them read
    ``cp~0.995, winner=YES`` — the off-cohort rows looked HEALTHY and flatly
    contradicted the cohort census printed six lines above them. A reader who
    trusted the evidence pack was steered away from a real break.

    ``structure`` is NOT expressible here, because it depends on a per-market
    outcome COUNT rather than on any column of ``fm``. Putting a correlated count
    in this WHERE would run it over the whole category before the caller's LIMIT
    could bound anything. It is applied by ``_structure_predicate`` instead, after
    the candidate set is capped — see the callers.

    The census itself was never affected (it folds rows grouped by
    series_family/structure_class), which is why #1142's MCE reproduced exactly.
    Only the evidence pack leaked.
    """
    clauses = ["fm.status = 'resolved'"]
    params: dict[str, Any] = {}
    if "source" in dims:
        clauses.append("fm.source = :src")
        params["src"] = dims["source"]
    if "category" in dims:
        clauses.append("COALESCE(fm.llm_sport_category, 'unknown') = :cat")
        params["cat"] = dims["category"]
    if "series" in dims:
        clauses.append(f"{_SERIES_FAMILY_SQL} = :series")
        params["series"] = dims["series"]
    # #1057: a band cohort's evidence is the band. An unrecognised band refuses
    # (the caller records the evidence as unavailable) rather than silently
    # sampling the whole source, which is #1903 again.
    if "price_band" in dims:
        if dims["price_band"] != PRICE_BAND_PLACEHOLDER:
            raise ValueError(f"unknown price_band {dims['price_band']!r}")
        clauses.append(
            _band_predicate("COALESCE(fo.calibration_probability, fo.opening_probability)")
        )
    return " AND ".join(clauses), params


def _structure_predicate(dims: dict) -> str | None:
    """SQL predicate selecting the cohort's ``structure`` class, or None.

    Written against two columns the caller must expose on its bounded candidate
    set: ``n_out`` (count of cp-bearing outcomes on the market) and
    ``mutually_exclusive``. Mirrors the CASE in _FUTURES_MINING_SQL exactly.

    Separate from _cohort_where because it needs a per-market aggregate: applied
    in the WHERE it would force a correlated count over the full category ahead
    of any LIMIT, which is the runaway shape the :cap bounds exist to prevent.
    """
    structure = dims.get("structure")
    if structure == "binary":
        return "n_out = 2"
    if structure == "mex_multi":
        return "n_out >= 3 AND mutually_exclusive"
    if structure == "multi_nonmex":
        return "n_out >= 3 AND NOT COALESCE(mutually_exclusive, false)"
    if structure == "single":
        return "n_out <= 1"   # the mining CASE's ELSE branch
    return None


async def _placeholder_fraction(session, dims: dict) -> float | None:
    """Fraction of a poly cohort's outcomes that are no-bid ~0.50 placeholders.

    Uses SNAPSHOT bid provenance (the #151 discriminator) — the one known class
    the cheap mining scan can't see. Only meaningful for polymarket cohorts.
    """
    if dims.get("source") != "polymarket":
        return None
    where, params = _cohort_where(dims)
    params["cap"] = 3000
    # #1903: same post-cap structure filter as _sample_rows. Without it a
    # structure-keyed poly cohort's placeholder fraction was measured over the
    # whole category — and that fraction is one of the inputs to the
    # explained/unexplained decision, so the leak reached the verdict, not just
    # the prose.
    struct_pred = _structure_predicate(dims)
    struct_where = f"WHERE {struct_pred}" if struct_pred else ""
    # Bounded SAMPLE: the per-outcome NOT EXISTS over snapshots is the one op that
    # can run away over a whole category, so cap the candidate set first (a 3000-row
    # sample gives a fine fraction estimate) — the budget-guard "bound the inner op"
    # lesson (gotcha #38/#966).
    sql = text(f"""
        WITH sample AS (
            SELECT fo.id AS oid,
                   fo.market_id AS market_id,
                   COALESCE(fm.mutually_exclusive, false) AS mutually_exclusive,
                   COALESCE(fo.calibration_probability, fo.opening_probability) AS cp
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE {where}
              AND COALESCE(fo.calibration_probability, fo.opening_probability) IS NOT NULL
            LIMIT :cap
        ), sized AS (
            SELECT s.*, (
                SELECT COUNT(*) FROM futures_outcomes fo2
                WHERE fo2.market_id = s.market_id
                  AND COALESCE(fo2.calibration_probability, fo2.opening_probability) IS NOT NULL
            ) AS n_out
            FROM sample s
        ), cohort AS (
            SELECT * FROM sized {struct_where}
        )
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN {_band_predicate('cp')}
                      AND NOT EXISTS (
                          SELECT 1 FROM futures_odds_snapshots fos
                          WHERE fos.outcome_id = cohort.oid
                            AND (fos.yes_bid > 0 OR fos.last_price > 0))
                     THEN 1 ELSE 0 END) AS placeholder
        FROM cohort
    """)
    res = (await session.execute(sql, params)).first()
    if not res or not res.total:
        return None
    return round(res.placeholder / res.total, 4)


async def _sample_rows(session, dims: dict, limit: int = 12) -> list[dict]:
    """Pull a few concrete rows from a flagged FUTURES cohort's high-cp band for
    the evidence pack (the row-trace protocol's starting point).

    #10516: high-cp NON-winners sort first. The band a break lives in is the
    one where high prices did not win; ``ORDER BY cp DESC`` alone printed twelve
    0.995 winners for a band resolving at 49.9% — positive controls only, and no
    id anyone could trace the defect from. ``is_winner`` stays tri-state (NULL
    is "not graded", never a loss) and the numeric ids ride along so the rows
    are a usable driver, not just a picture."""
    if dims.get("provenance") != "futures":
        return []
    where, params = _cohort_where(dims)
    params["lim"] = limit
    params["cap"] = 5000
    # #1903: structure is applied AFTER the candidate cap, via a correlated count
    # over the (<= :cap) sampled rows — each one an index lookup on
    # futures_outcomes(market_id). In the WHERE it would count outcomes for every
    # market in the category before any LIMIT applied, which is exactly the
    # runaway the cap exists to prevent.
    struct_pred = _structure_predicate(dims)
    struct_where = f"WHERE {struct_pred}" if struct_pred else ""
    # #1057: a band cohort's rows sit in [0.45, 0.55] (its WHERE says so); the
    # high-cp floor would leave it with no sample at all.
    price_floor = (
        "" if "price_band" in dims
        else "AND COALESCE(fo.calibration_probability, fo.opening_probability) >= 0.6"
    )
    # Bound the candidate set before the top-N sort so a huge cohort can't force a
    # full-category sort (same inner-op-bounding discipline as the placeholder census).
    sql = text(f"""
        WITH sample AS (
            SELECT fm.source AS source, fm.external_id AS external_id, fo.name AS outcome,
                   COALESCE(fo.calibration_probability, fo.opening_probability) AS cp,
                   fo.is_winner AS is_winner, fo.resolution_source AS resolution_source,
                   fo.id AS outcome_id, fo.market_id AS market_id,
                   COALESCE(fm.mutually_exclusive, false) AS mutually_exclusive
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE {where}
              {price_floor}
            LIMIT :cap
        ), sized AS (
            SELECT s.*, (
                SELECT COUNT(*) FROM futures_outcomes fo2
                WHERE fo2.market_id = s.market_id
                  AND COALESCE(fo2.calibration_probability, fo2.opening_probability) IS NOT NULL
            ) AS n_out
            FROM sample s
        )
        SELECT source, external_id, outcome, cp, is_winner, resolution_source,
               outcome_id, market_id
        FROM sized
        {struct_where}
        ORDER BY (is_winner IS TRUE), cp DESC, outcome_id
        LIMIT :lim
    """)
    rows = (await session.execute(sql, params)).all()
    return [
        {
            "source": r.source,
            "market": r.external_id,
            "outcome": r.outcome,
            "cp": round(float(r.cp), 3),
            "is_winner": None if r.is_winner is None else bool(r.is_winner),
            "resolution_source": r.resolution_source,
            "outcome_id": r.outcome_id,
            "market_id": r.market_id,
        }
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Evidence-pack rendering (the GitHub issue body)
# ---------------------------------------------------------------------------
_PLAYBOOK_BRANCHES = {
    "poly_placeholder": "curve-exclusion (no-bid ~0.50 placeholder; #151) — read-side, no regrade",
    "malformed_binary": "curve-exclusion (winner-count != 1; L2-79) — read-side, no regrade",
    "esports_multi_bundle": "curve-exclusion (cumulative ladder, >=2 winners; #159) — read-side, no regrade",
    "mex_normalization": "normalize per-market cp sum (mex >=3, 1 winner; #157) — read-side, no regrade",
    "void": "denominator fix (did_not_play/withdrew; #762) — read-side, no regrade",
    "heuristic": "curve-exclude then authoritative re-resolve (guess-family poison; #754/gotcha #21)",
    "soccer_2way": "3-way capture (draw column; #1011) — historical rows excluded, no regrade",
    # #1904: the class was counted in the diagnosis but had no branch here, so
    # even once it is printed the reader is sent to the playbook index rather
    # than to the exclusion that already handles the cell.
    "kalshi_prop_threshold": (
        "curve-exclusion (Kalshi 'Player: N+' prop-threshold ladder; CAL-P013) — "
        "read-side, no regrade. The published curve ALREADY drops these rows, so "
        "compare the cell's RAW MCE against the published one before treating it "
        "as a break: on #1142 that was 21.33pp raw vs 3.69pp published"
    ),
    "golf_round_price_unanchored": (
        "curve-exclusion (Kalshi golf ROUND market: its only start time is the "
        "round's close, so no price can be placed before the round; #938) — "
        "read-side, no regrade. The published curve ALREADY withholds every such "
        "market (see `golf_round_timing_filter` in /api/calibration)"
    ),
}


def _bucket_table(buckets: list[dict]) -> str:
    lines = [
        "| cp band | n | pred | actual | gap (pp) |",
        "|--------:|--:|-----:|-------:|---------:|",
    ]
    for i, b in enumerate(buckets):
        if b["n"] == 0:
            continue
        pred = b["sum_prob"] / b["n"]
        actual = b["winners"] / b["n"]
        gap = (actual - pred) * 100
        lines.append(
            f"| {i*10}-{i*10+10}% | {b['n']} | {pred*100:.1f}% | {actual*100:.1f}% | {gap:+.1f} |"
        )
    return "\n".join(lines)


def build_issue_title(cohort: dict) -> str:
    dims = cohort["dims"]
    label = " · ".join(f"{d}={dims[d]}" for d in dims if d != "provenance")
    tag = "new-format" if cohort["is_new_format"] else "calibration"
    title = f"[Calibration Sentinel] {tag} break: {label} (MCE {cohort['mce']:.1f}pp, n={cohort['total_n']})"
    return title[:256]


def sample_rows_section(samples: list[dict], heading: str = "high-cp") -> list[str]:
    """The sample-row table, shared by the filed body and every re-observation.

    #10516: non-winners first (see ``_sample_rows``), ``winner`` three-valued —
    ✓ won, ✗ lost, ``—`` not graded — and the outcome/market ids printed, so the
    table is a driver a row-level read can start from. Rows cached before the ids
    existed print ``—`` for them rather than failing the body."""
    if not samples:
        return []
    lines = [
        "",
        f"### Sample {heading} rows (non-winners first)",
        "| source | market | outcome | cp | winner | resolution_source | outcome_id | market_id |",
        "|--------|--------|---------|---:|:------:|-------------------|-----------:|----------:|",
    ]
    for s in samples:
        w = s.get("is_winner")
        mark = "—" if w is None else ("✓" if w else "✗")
        lines.append(
            f"| {s['source']} | `{s['market']}` | {(s.get('outcome') or '')[:40]} | "
            f"{s['cp']} | {mark} | {s.get('resolution_source') or '—'} | "
            f"{s.get('outcome_id') if s.get('outcome_id') is not None else '—'} | "
            f"{s.get('market_id') if s.get('market_id') is not None else '—'} |"
        )
    return lines


def _published_statement(cohort: dict) -> tuple[str, str | None]:
    """``(published, mask)`` for a body or a recurrence — #1911 parity.

    ``published`` is what follows the "PUBLISHED (what users see)" label. Where
    the scan's complement IS the published population (``canonical``) it is
    that number. Otherwise it is UNKNOWN, said in so many words, and ``mask``
    names the survivors of the scan's limited mask on a line of their own that
    cannot be read as what users see.
    """
    # Fails closed: a cohort that does not SAY its complement is canonical is
    # not reported as what users see.
    if cohort.get("published_basis") != PUBLISHED_BASIS_CANONICAL:
        mask_mce = cohort.get("mask_survivor_mce")
        mask_n = cohort.get("mask_survivor_n") or 0
        mask = (
            f"{mask_mce:.2f}pp over {mask_n} outcomes"
            if mask_mce is not None
            else f"{mask_n} outcomes, too few for an MCE (floor {PUBLISHED_MIN_N})"
        )
        return (
            "UNKNOWN — this scan does not measure the published curve, which "
            "applies gates the scan does not count.",
            mask,
        )
    published_mce = cohort.get("published_mce")
    if published_mce is not None:
        return (
            f"{published_mce:.2f}pp over {cohort.get('published_n', 0)} outcomes "
            f"surviving the shipped exclusions",
            None,
        )
    if (
        cohort.get("disposition") == DISP_UNPUBLISHED
        and cohort.get("published_cell_n") is not None
        and cohort.get("publish_bar") is not None
    ):
        return (
            f"not published on /calibration — {cohort.get('published_n', 0)} "
            f"canonical outcomes in this cohort, {cohort.get('published_cell_n', 0)} "
            f"in its published cell (publish bar {cohort.get('publish_bar')}). "
            f"An ABSENT number, not a clean one.",
            None,
        )
    return (
        f"not computable — only {cohort.get('published_n', 0)} outcomes survive the "
        f"shipped exclusions (floor {PUBLISHED_MIN_N}). An ABSENT number, not a "
        f"clean one.",
        None,
    )


def _sample_heading(cohort: dict) -> str:
    # #1057: a band cohort's sample is drawn from the band, not the high-cp tail.
    return "placeholder-band" if "price_band" in cohort.get("dims", {}) else "high-cp"


def placeholder_band_lines(cohort: dict) -> list[str]:
    """#1057 — the placeholder-price check, for a body or a recurrence.

    Empty for a cohort that is not a placeholder-band sub-cohort. Says where the
    bounded sample's no-bid fraction sits against the explanation threshold, and
    never lets a price-band candidate read as a confirmed placeholder.

    The census answers ONE question: what fraction of a bounded sample lacked
    trading evidence. It does not measure the error of the rows that traded, nor
    the published curve, so no state here clears the cohort of a forecast
    failure (or convicts it of one): meeting the threshold names its fraction and
    leaves the traded remainder and the published error unresolved, and falling
    below it keeps its measured nonzero no-bid fraction."""
    diag = cohort.get("placeholder_band")
    if not diag:
        return []
    lo, hi = POLY_PLACEHOLDER_BAND
    ph = diag.get("no_bid_fraction")
    pct = f"{ph*100:.1f}%" if ph is not None else None
    rest = f"{(1 - ph)*100:.1f}%" if ph is not None else None
    bar = f"{SENTINEL_COVERAGE_THRESHOLD*100:.0f}%"
    unresolved = (
        f"The other {rest} of the sample did show a bid or a trade; this check "
        f"does not measure whether those rows missed, and it does not measure the "
        f"published curve's error (see Disposition). Both stay unresolved unless "
        f"separately measured."
    )
    verdict = diag.get("verdict")
    if verdict == PLACEHOLDER_ARTIFACT:
        head = f"no-bid fraction MEETS the {bar} explanation threshold ({pct} of a bounded sample)"
        why = (
            f"{pct} of a bounded sample of this band's outcomes never showed a bid "
            f"or a trade in any snapshot (#151's rule), meeting the {bar} explanation "
            f"threshold. The published curve already excludes those rows. {unresolved}"
        )
    elif verdict == PLACEHOLDER_PARTIAL:
        head = f"no-bid fraction NEAR the {bar} explanation threshold ({pct} of a bounded sample)"
        why = (
            f"{pct} of a bounded sample never showed a bid or a trade, within "
            f"{SENTINEL_COVERAGE_MARGIN*100:.0f} points under the {bar} threshold. "
            f"{unresolved}"
        )
    elif verdict == PLACEHOLDER_NOT_PLACEHOLDER:
        head = f"no-bid fraction BELOW the {bar} explanation threshold ({pct} of a bounded sample)"
        why = (
            f"{pct} of a bounded sample never showed a bid or a trade — measured, "
            f"and below the {bar} threshold, so missing trading evidence does not "
            f"meet the bar to explain this miss. {unresolved} The diagnosis below "
            f"decides whether another class does."
        )
    else:
        head = "UNKNOWN — trading evidence was not read"
        why = (
            f"The snapshot census did not read this band "
            f"(`{diag.get('evidence', 'unknown')}`). The cohort is selected by price "
            f"alone; a near-0.50 price does not prove nobody traded, so it is not "
            f"reported as a placeholder artifact and is not suppressed."
        )
    return [
        f"### Placeholder-price check (Polymarket, cp in [{lo}, {hi}]): {head}",
        why,
        "",
    ]


#: The mask line's label: it says what it is NOT, so it cannot be misread.
_MASK_LABEL = "Limited-mask survivors (the scan's own counted exclusions only — NOT the published curve)"


def build_reobservation_comment(cohort: dict) -> str:
    """The recurrence comment on an ALREADY-OPEN cohort issue.

    #1911 made the filed BODY carry the raw and published numbers together,
    "always with their n", and left this path alone. So the body of a
    long-open issue states the pair once, on the day it was filed, and every
    recurrence after that restated the RAW number by itself — which is the
    precise line #1911 deleted, reintroduced monthly.

    #1145 is the specimen. Its body predates #1911 and reads "n-weighted MCE:
    17.42pp"; the 2026-08-31 and 2026-09-07 recurrences read 18.96pp and
    19.04pp. A triager reading the newest comment sees a P1 whose number is
    climbing and cannot tell whether users see any of it — while the sweep
    that wrote the comment had already computed that they do (published
    18.35pp over n=4,445, disposition ``real_break``) and dropped it on the
    floor. The dict passed here has carried those fields since #1911; nothing
    needed measuring to print them.

    The disposition rides every recurrence rather than only the alarming ones:
    a cohort whose raw number is flat while its published number moved is the
    thing a reader most needs to see, and it is invisible in a one-number line.
    """
    fp = cohort["fingerprint"]
    # Mirrors the body: an ABSENT or UNKNOWN number, never a flattering zero.
    published, mask = _published_statement(cohort)
    return "\n".join([
        f"Sentinel re-observed this cohort (fingerprint `{fp}`). Still open.",
        "",
        f"- **RAW (un-excluded):** {cohort['mce']:.2f}pp over "
        f"{cohort['total_n']} resolved outcomes",
        f"- **PUBLISHED (what users see):** {published}",
        *([f"- **{_MASK_LABEL}:** {mask}"] if mask else []),
        f"- **Disposition:** `{cohort.get('disposition', DISP_PUBLISHED_UNKNOWN)}` — "
        f"{cohort.get('disposition_why', 'not evaluated')}",
        *(["", *placeholder_band_lines(cohort)] if cohort.get("placeholder_band") else []),
        # #10516: the body's sample table was printed once, at filing, and never
        # again — so a cohort whose filing-day sample held only winners never got
        # a traceable row. Each sweep's fresh sample rides its recurrence.
        *sample_rows_section(cohort.get("sample_rows") or [], _sample_heading(cohort)),
    ])


def _published_body_lines(cohort: dict) -> list[str]:
    published, mask = _published_statement(cohort)
    lines = [f"**n-weighted MCE (PUBLISHED — what users see):** {published}  "]
    if mask:
        lines.append(f"**n-weighted MCE ({_MASK_LABEL}):** {mask}  ")
    return lines


def build_issue_body(cohort: dict, explained_by: str | None, coverage: float) -> str:
    dims = cohort["dims"]
    fp = cohort["fingerprint"]
    parts = [
        "## Calibration Sentinel finding",
        "",
        f"`sentinel-fingerprint:{fp}`  (dedupe key — do not remove)",
        "",
        "**Cohort dimensions:**",
    ]
    for d, v in sorted(cohort["cohort_key"]):
        parts.append(f"- `{d}` = `{v}`")
    parts += [
        "",
        # #1911 — RAW and PUBLISHED, always together, always with their n.
        # These were one line reading "n-weighted MCE", which is the RAW,
        # un-excluded population. #1142 was filed as a P1 on that line at
        # 21.33pp while users were looking at 3.69pp. A reader of the old body
        # had no way to notice, because the body did not contain the number
        # that would have contradicted it.
        f"**n-weighted MCE (RAW, un-excluded):** {cohort['mce']:.2f}pp "
        f"over {cohort['total_n']} resolved outcomes  ",
        *_published_body_lines(cohort),
        f"**Disposition:** `{cohort.get('disposition', DISP_PUBLISHED_UNKNOWN)}` — "
        f"{cohort.get('disposition_why', 'not evaluated')}  ",
        f"**Sample size:** {cohort['total_n']} resolved outcomes  ",
        f"**Population/table provenance:** `{cohort['provenance']}` "
        f"({'events ground-truth (scores)' if cohort['provenance']=='events' else 'futures_outcomes'})  ",
        f"**Tier:** {'NEW-FORMAT early-warning (series first seen <30d)' if cohort['is_new_format'] else 'established'}  ",
        f"**Hook / sign-flip signature (high-cp band under-resolving):** {'YES' if cohort['hook_signature'] else 'no'}",
        "",
        "### Per-bucket census (cp vs actual)",
        _bucket_table(cohort["buckets"]),
        "",
        "### Overlap vs known classes",
    ]
    fracs = cohort["overlap_fractions"]
    # #1904: iterate the SHARED vocabulary, never a local copy of it.
    for k in KNOWN_CLASS_KEYS:
        if k in fracs:
            parts.append(f"- {k}: {fracs[k]*100:.1f}% of outcomes")
    if _UNION_KEY in fracs:
        # #1905: the number the threshold is actually applied to. Printing only
        # the per-class rows let a reader reconstruct a max and reach a different
        # verdict than the sentinel did.
        parts.append(
            f"- **union of the above (exact, excl. poly_placeholder): "
            f"{fracs[_UNION_KEY]*100:.1f}% of outcomes** — this is the figure "
            f"compared against the {SENTINEL_COVERAGE_THRESHOLD*100:.0f}% coverage threshold"
        )
    parts.append("")
    parts += placeholder_band_lines(cohort)

    if cohort.get("disposition") == DISP_EXCLUSION_HARMS:
        parts += [
            "### ⚠️ A SHIPPED EXCLUSION IS MAKING THIS CURVE WORSE",
            "",
            cohort.get("disposition_why", ""),
            "",
            "This is the class #1911 was built to expose, and it is the reason "
            "the published view exists. The raw population is UNDER threshold; "
            "applying the shipped exclusions pushes it OVER. That means the "
            "exclusion is not removing miscalibrated rows — it is removing "
            "well-calibrated ones, and the curve users read is worse than the "
            "data we hold.",
            "",
            "Do not tune coverage. Find which exclusion class is responsible "
            "(the overlap table above) and check what it is dropping.",
            "",
        ]

    if explained_by:
        branch = _PLAYBOOK_BRANCHES.get(explained_by, "see docs/calibration-diagnosis-playbooks.md")
        parts += [
            f"### Diagnosis: likely the **{explained_by}** class ({coverage*100:.0f}% coverage)",
            f"Playbook branch: {branch}.",
            "",
            "This overlaps a class with a shipped read-side exclusion — verify the "
            "exclusion still covers this cohort (it may be a new series/source the "
            "existing guard misses). If already covered, close with the exclusion "
            "reference.",
        ]
    else:
        lower, upper = coverage_bounds(fracs)
        band = coverage_band(fracs)
        if band == COVERAGE_AMBIGUOUS:
            # #1905: the threshold sits INSIDE the coverage interval, so neither
            # "explained" nor "unexplained" is a true statement. #1895 is exactly
            # this: malformed_binary 30.2% + poly_placeholder 14.0% => [30.2%,
            # 44.2%]. It files (the lower bound governs the automatic decision,
            # because a suppressed real break is the worse error) but it must NOT
            # claim to be a new break.
            parts += [
                "### Diagnosis: AMBIGUOUS — shipped exclusions may already cover this",
                f"Coverage by shipped exclusions is **between {lower*100:.1f}% and "
                f"{upper*100:.1f}%**, and the {SENTINEL_COVERAGE_THRESHOLD*100:.0f}% "
                f"threshold falls inside that interval. The bound is wide because "
                f"`poly_placeholder` is estimated from a bounded snapshot SAMPLE and "
                f"cannot join the exact SQL-counted union of the other classes, so we "
                f"do not know how much the two overlap.",
                "",
                "**Resolve the bound before treating this as a new break.** Measure the "
                "true overlap on this cohort (are the ~0.50 no-bid placeholders the "
                "same rows as the winner-count != 1 markets, or different ones?). If "
                "the union clears the threshold, close with the exclusion reference "
                "rather than opening an investigation.",
            ]
        elif band == COVERAGE_PARTIAL:
            # #1905: #1896 filed as a candidate NEW break at 39.6% vs 40.0%. It
            # still files — the threshold is unchanged and the lower bound still
            # governs — but a cohort a shipped exclusion covers just under the
            # line is sent to that exclusion first, not to a new-break hunt.
            dominant = max(
                (k for k in fracs if k != _UNION_KEY), key=lambda k: fracs[k], default=None
            )
            branch = _PLAYBOOK_BRANCHES.get(dominant, "see docs/calibration-diagnosis-playbooks.md")
            # Only the counted union itself, unwidened by a sampled class, is a
            # measured point. A missing union (absent key, or a scan row with no
            # any_known_n, which folds as 0) leaves the largest class: a floor.
            exact = lower == upper == fracs.get(_UNION_KEY)
            parts += [
                "### Diagnosis: PARTIALLY EXPLAINED — verify the exclusion covers this cohort",
                f"Shipped exclusions cover {'' if exact else 'at least '}"
                f"**{lower*100:.1f}%** of outcomes"
                + ("" if exact else " (a lower bound — no exact union for this cohort)")
                + f", within "
                f"{SENTINEL_COVERAGE_MARGIN*100:.0f} points of the "
                f"{SENTINEL_COVERAGE_THRESHOLD*100:.0f}% threshold"
                + (f"; the dominant class is **{dominant}**" if dominant else "")
                + ".",
                f"Playbook branch: {branch}.",
                "",
                "Check whether that exclusion reaches the rest of this cohort (a new "
                "series/source the guard misses) before opening an investigation. If it "
                "does, close with the exclusion reference.",
            ]
        else:
            parts += [
                "### Diagnosis: UNEXPLAINED by any shipped exclusion",
                f"No known class covers this break above threshold (union "
                f"{lower*100:.1f}%) — this is a candidate "
                "NEW break. Follow the row-trace protocol in "
                "`docs/calibration-diagnosis-playbooks.md` (Step 2) before any fix, and "
                "assume-our-bug + verify-before-regrade (gotcha #21).",
            ]

    parts += sample_rows_section(cohort.get("sample_rows") or [], _sample_heading(cohort))

    parts += [
        "",
        "---",
        "*Auto-filed by the Calibration Sentinel (#1054). Read-only detection — the "
        "sentinel never writes market data (gotcha #21). "
        "[Calibration](https://bainluck.com/calibration)*",
    ]
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Filing + dedup (reuses the bug_report_github httpx client)
# ---------------------------------------------------------------------------
def _find_open_issue_by_fingerprint(fingerprint: str) -> int | None:
    """Search open issues for an existing finding with this fingerprint."""
    import httpx
    from app.tasks.bug_report_github import GITHUB_TOKEN, REPO

    if not GITHUB_TOKEN:
        return None
    q = f'repo:{REPO} in:body "sentinel-fingerprint:{fingerprint}" state:open'
    try:
        resp = httpx.get(
            "https://api.github.com/search/issues",
            headers={
                "Authorization": f"Bearer {GITHUB_TOKEN}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            params={"q": q},
            timeout=30,
        )
        resp.raise_for_status()
        items = resp.json().get("items", [])
        return items[0]["number"] if items else None
    except Exception as exc:
        logger.warning("Sentinel dedup search failed for %s: %s", fingerprint, exc)
        return None


def file_cohort_issue(cohort: dict, explained_by: str | None, coverage: float) -> dict:
    """File OR update one issue for a cohort fingerprint. Returns an action dict."""
    from app.tasks.bug_report_github import (
        GITHUB_TOKEN,
        add_to_project_board,
        comment_on_issue,
        create_github_issue,
    )

    fp = cohort["fingerprint"]
    if not GITHUB_TOKEN:
        return {"fingerprint": fp, "action": "skipped_no_token"}

    existing = _find_open_issue_by_fingerprint(fp)
    if existing:
        try:
            comment_on_issue(existing, build_reobservation_comment(cohort))
        except Exception as exc:
            logger.warning("Sentinel comment failed on #%d: %s", existing, exc)
        return {"fingerprint": fp, "action": "commented", "issue": existing}

    severity = severity_for(cohort["mce"], cohort["is_new_format"])
    labels = [
        "alert-intake",
        "area:calibration",
        "needs-agent",
        f"priority:{severity.lower()}",
    ]
    title = build_issue_title(cohort)
    body = build_issue_body(cohort, explained_by, coverage)
    try:
        number, node_id = create_github_issue(title, body, labels)
    except Exception as exc:
        logger.error("Sentinel issue creation failed (%s): %s", fp, exc)
        return {"fingerprint": fp, "action": "error", "error": str(exc)[:200]}
    try:
        add_to_project_board(node_id)
    except Exception:
        logger.warning("Sentinel: add issue #%d to board failed (non-fatal)", number, exc_info=True)
    return {"fingerprint": fp, "action": "filed", "issue": number, "severity": severity}


# ---------------------------------------------------------------------------
# Capture-mass / pass-rate cohort axis (2026-08-03 addendum)
# ---------------------------------------------------------------------------
_CAPTURE_KIND_LABELS = {
    "starved_class": "starved / missing market class",
    "classifier_leak": "classifier leak (over-large 'other')",
    "passrate_outlier": "well-traded pass-rate outlier",
    "drift": "capture drift vs last sweep",
}


def _capture_fingerprint(finding) -> str:
    """Stable dedup key reusing the sentinel-fingerprint marker path."""
    raw = f"capture|{finding.kind}|{finding.cohort}"
    return "cap-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def build_capture_issue_title(finding) -> str:
    label = _CAPTURE_KIND_LABELS.get(finding.kind, finding.kind)
    return f"[Calibration Sentinel] capture: {label} — {finding.cohort}"[:256]


def build_capture_issue_body(finding, fp: str) -> str:
    return "\n".join([
        "## Calibration Sentinel — capture-mass finding",
        "",
        f"`sentinel-fingerprint:{fp}`  (dedupe key — do not remove)",
        "",
        f"**Cohort:** `{finding.cohort}`  ",
        f"**Kind:** `{finding.kind}`  ",
        f"**Severity:** {finding.severity}",
        "",
        finding.detail,
        "",
        "### Why this is a capture finding, not a calibration one",
        "The capture axis measures whether we INGEST the markets a sport should "
        "have (moneyline/spread/total per game) and whether a source's outcomes "
        "were genuinely well-traded (source-reported `FuturesOutcome.volume`), "
        "not whether prices were well-calibrated. A missing or starved class is a "
        "matching/ingestion/classification bug (assume-our-bug first), surfaced "
        "the same day as a miscalibrated cohort.",
        "",
        "Market class is computed by the shared classifier "
        "`app/utils/game_market_class.py`; the census by `app/utils/capture_census.py`. "
        "Reproduce with `scripts/capture_census.py --window "
        f"{SENTINEL_CAPTURE_WINDOW_DAYS}`.",
        "",
        "---",
        "*Auto-filed by the Calibration Sentinel capture axis (#1054). Read-only "
        "detection — the sentinel never writes market data (gotcha #21).*",
    ])


def capture_filing_split(findings) -> tuple[list, dict[str, int]]:
    """(the findings that FILE, the run payload's per-verdict counts).

    Only REAL files. EXPLAINED (#1906) is a shortfall a season calendar proves
    is an artifact — the grid sentinel's word for the same verdict — and WATCH is
    one too thin, or without a settled expectation, to file on. Both stay in the
    payload's ``findings`` with their reason in ``detail``; neither ever files.
    """
    real = [f for f in findings if f.severity == "REAL"]
    explained = sum(1 for f in findings if f.severity == "EXPLAINED")
    return real, {
        "real_count": len(real),
        "explained_count": explained,
        "watch_count": len(findings) - len(real) - explained,
    }


def file_capture_finding(finding) -> dict:
    """File OR update one capture finding, reusing the sentinel dedup path."""
    from app.tasks.bug_report_github import (
        GITHUB_TOKEN,
        add_to_project_board,
        comment_on_issue,
        create_github_issue,
    )

    fp = _capture_fingerprint(finding)
    if not GITHUB_TOKEN:
        return {"fingerprint": fp, "action": "skipped_no_token"}
    existing = _find_open_issue_by_fingerprint(fp)
    if existing:
        try:
            comment_on_issue(
                existing,
                f"Sentinel re-observed this capture cohort (`{finding.cohort}`, "
                f"{finding.kind}). {finding.detail} Still open.",
            )
        except Exception as exc:
            logger.warning("Capture sentinel comment failed on #%d: %s", existing, exc)
        return {"fingerprint": fp, "action": "commented", "issue": existing}

    labels = ["alert-intake", "area:calibration", "needs-agent", "priority:p2"]
    try:
        number, node_id = create_github_issue(
            build_capture_issue_title(finding),
            build_capture_issue_body(finding, fp),
            labels,
        )
    except Exception as exc:
        logger.error("Capture sentinel issue creation failed (%s): %s", fp, exc)
        return {"fingerprint": fp, "action": "error", "error": str(exc)[:200]}
    try:
        add_to_project_board(node_id)
    except Exception:
        logger.warning("Capture sentinel: add #%d to board failed", number, exc_info=True)
    return {"fingerprint": fp, "action": "filed", "issue": number}


def _read_capture_baseline() -> dict | None:
    try:
        import json

        from app.tasks.redis_state import get_redis_client

        raw = get_redis_client().get(_CAPTURE_BASELINE_REDIS_KEY)
        if raw:
            return json.loads(raw)
    except Exception as exc:
        logger.info("Capture baseline read failed (no drift this run): %s", exc)
    return None


def _write_capture_baseline(snapshot: dict) -> None:
    try:
        import json

        from app.tasks.redis_state import get_redis_client

        get_redis_client().set(
            _CAPTURE_BASELINE_REDIS_KEY, json.dumps(snapshot), ex=45 * 86400
        )
    except Exception as exc:
        logger.info("Capture baseline write failed (drift resets next run): %s", exc)


async def _mine_capture_cohorts(session, prev_baseline: dict | None) -> dict:
    """Run the cross-sport capture census this sweep and return findings + a
    fresh baseline snapshot. Pure aggregation/alarms live in capture_census."""
    from app.utils import capture_census as cc

    window = SENTINEL_CAPTURE_WINDOW_DAYS
    games_rows = (await session.execute(text(cc.games_sql(window)))).all()
    games = {r[0]: r[1] for r in games_rows}
    market_rows = (await session.execute(text(cc.market_rows_sql(window)))).all()
    source_rows = (await session.execute(text(cc.source_split_sql(window)))).all()
    # #1906: per-fixture days, so a banded or dated league's alarm grades only the
    # window fixtures played in its regular season/postseason (a September NFL
    # window still holds August preseason games; Ligue 1's August 6 is a friendly).
    day_rows = (await session.execute(text(cc.fixture_days_sql(window)))).all()

    by_sc, other_names = cc.tally_market_rows(market_rows)
    by_src = cc.tally_source_split(source_rows)
    snapshot = cc.snapshot_for_baseline(window, games, by_sc, by_src)
    season = cc.season_cohort(day_rows, market_rows)

    findings = cc.capture_findings(games, by_sc, by_src, season=season)
    findings += cc.drift_findings(prev_baseline, snapshot)

    # A compact per-cohort mass table for the run payload (expected-vs-actual).
    mass = {}
    for sport, classes in by_sc.items():
        g = max(games.get(sport, 0), 1)
        mass[sport] = {
            "games": games.get(sport, 0),
            "per_game": {cls: round(mc.markets / g, 2) for cls, mc in classes.items()},
        }
    return {
        "window_days": window,
        "games_by_sport": games,
        "in_season_games_by_sport": season.games_by_sport,
        "mass_per_game": mass,
        "findings": [
            {"kind": f.kind, "cohort": f.cohort, "severity": f.severity,
             "detail": f.detail, "fingerprint": _capture_fingerprint(f)}
            for f in findings
        ],
        "snapshot": snapshot,
        "_findings_objs": findings,
    }


# ---------------------------------------------------------------------------
# Canonical published population helpers (#12492 / #12611)
# ---------------------------------------------------------------------------
# Sized to fit comfortably inside the chunk timeout and 240s wall (#12492/#12611):
# Recorded in-repo rebuild timings on production-sized data:
# - Stage-A roster (`read:futures_generation`, same `_calibration_population_ctes()`):
#   18,784–25,919 ms (~19–26s) in `calibration_main_build.py` (Queue 300E);
#   `time_horizon` grants `_HORIZON_ROSTER_TIMEOUT_S = 120`s.
# - Frozen-vm chunks (`frozen_vm_roster=True`, `read:futures_unit`):
#   ~225–231 markets/chunk completed in ~9.6s in `#13518` (`precompute_calibration.py:1417-1418`,
#   where 462+ markets hit 45s `_HORIZON_STMT_TIMEOUT_S`); ~860 markets/unit ran 62.6s–80s
#   in `precompute_calibration.py` / `CALIBRATION-EXIT-EXAM.md`.
# At ~225 markets/chunk (~10s/chunk) after a ~26s roster read, a 240s wall covers
# ~21 chunks (~4,725–4,950 markets) cleanly under Celery's 840s soft limit. Larger sweeps
# evaluate smaller scopes first and return completed scopes with `terminal="partial"`.
CANONICAL_CHUNK_MARKETS = 225
CANONICAL_DEADLINE_SECONDS = 240.0
CANONICAL_ROSTER_TIMEOUT_SECONDS = 90.0
CANONICAL_CHUNK_TIMEOUT_SECONDS = 45.0


class CanonicalDeadlineError(TimeoutError):
    """Raised when canonical published-curve evaluation hits its wall budget."""


SNAPSHOT_FUTURES_SOURCES: frozenset[str] = frozenset({"kalshi", "polymarket", "datagolf"})
_CANONICAL_SNAPSHOT_KEYS: tuple[str, ...] = (
    "bainluck:calibration:main",
    "bainluck:calibration:main:last_good",
)


def _cohort_needs_canonical_db(dims: dict[str, Any]) -> bool:
    """Return True when a futures cohort carries sub-snapshot dimensions."""
    return any(k in dims for k in ("series", "structure", "price_band"))


def _load_published_calibration_snapshot() -> dict[str, Any] | None:
    """Load the cached `/calibration` payload from Redis (`calibration:main`)."""
    try:
        import json as _json
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client()
        if rc is None:
            return None
        for key in _CANONICAL_SNAPSHOT_KEYS:
            raw = rc.get(key)
            if not raw:
                continue
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.decode("utf-8")
            data = _json.loads(raw)
            if isinstance(data, dict) and isinstance(data.get("buckets"), list):
                return data
    except Exception as exc:
        logger.debug("Snapshot calibration load skipped: %s", exc)
    return None


def fold_snapshot_published_futures(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Fold `calibration:main['buckets']` into futures cohort buckets + publish totals."""
    by_cohort_key: dict[tuple, dict[str, Any]] = {}
    category_n: dict[str, int] = {}
    source_n: dict[str, int] = {}

    for raw in snapshot.get("buckets") or ():
        if not isinstance(raw, dict):
            continue
        src = raw.get("source")
        if not src:
            continue
        raw_cat = raw.get("category")
        cat = "unknown" if raw_cat in (None, "", "uncategorized") else str(raw_cat)
        n = int(raw.get("n") or 0)
        if n <= 0:
            continue
        category_n[cat] = category_n.get(cat, 0) + n
        source_n[src] = source_n.get(src, 0) + n
        if src not in SNAPSHOT_FUTURES_SOURCES:
            continue
        try:
            bucket_idx = int(raw["bucket_idx"])
        except (KeyError, TypeError, ValueError):
            continue
        if not 0 <= bucket_idx <= 9:
            continue
        winners = int(raw.get("winners") or 0)
        sum_prob = float(raw.get("sum_prob") or 0.0)
        for ck in (
            (("provenance", "futures"), ("category", cat)),
            (("provenance", "futures"), ("source", src)),
            (("provenance", "futures"), ("source", src), ("category", cat)),
        ):
            entry = by_cohort_key.get(ck)
            if entry is None:
                entry = {"buckets": _empty_buckets(), "pub_n": 0}
                by_cohort_key[ck] = entry
            b = entry["buckets"][bucket_idx]
            b["n"] += n
            b["winners"] += winners
            b["sum_prob"] += sum_prob
            entry["pub_n"] += n

    return {
        "by_cohort_key": by_cohort_key,
        "category_n": category_n,
        "source_n": source_n,
    }


def _resolve_publish_bar() -> int:
    """Resolve `/calibration`'s category minimum-outcome publish bar."""
    from app.tasks.precompute_calibration import (
        _DEFAULT_MIN_CATEGORY_OUTCOMES,
        _get_min_category_outcomes,
    )

    try:
        from app.tasks.redis_state import get_redis_client

        return _get_min_category_outcomes(get_redis_client())
    except Exception:
        return _DEFAULT_MIN_CATEGORY_OUTCOMES


def build_canonical_futures_roster_sql(*, filter_sources: bool = False) -> str:
    """Build Stage A roster query over `_calibration_population_ctes()` verbatim."""
    from app.tasks.precompute_calibration import _calibration_population_ctes

    where_clause = (
        "\n        WHERE vm.source = ANY(CAST(:sources AS text[]))"
        if filter_sources
        else ""
    )
    return (
        "WITH "
        + _calibration_population_ctes()
        + f"""
        SELECT
            vm.market_id,
            vm.source,
            vm.vm_id,
            vm.is_grouped,
            COALESCE(fm.llm_sport_category, 'unknown') AS category,
            CASE WHEN vm.source IN ('kalshi', 'datagolf')
                 THEN split_part(fm.external_id, '-', 1)
                 ELSE COALESCE(fm.llm_sport_category, 'unknown')
            END AS ext_prefix
        FROM virtual_market vm
        JOIN futures_markets fm ON fm.id = vm.market_id{where_clause}
        ORDER BY vm.market_id
        """
    )


def build_canonical_futures_chunk_sql() -> str:
    """Build frozen-vm chunk query over `_calibration_population_ctes()` verbatim."""
    from app.tasks.precompute_calibration import (
        VM_ROSTER_MARKET_INFO_EXTRA,
        _calibration_population_ctes,
    )

    ctes = _calibration_population_ctes(
        market_info_extra=VM_ROSTER_MARKET_INFO_EXTRA,
        frozen_vm_roster=True,
    )
    band_sources = _in_list(_PLACEHOLDER_BAND_SOURCES)
    band_predicate = _band_predicate("d.adj_opening_probability")
    return (
        "WITH "
        + ctes
        + f""",
        deduped_outcome_counts AS (
            SELECT fo2.market_id, COUNT(*) AS n_outcomes
            FROM futures_outcomes fo2
            WHERE fo2.market_id IN (SELECT DISTINCT market_id FROM deduped)
            GROUP BY fo2.market_id
        )
        SELECT
            'futures' AS provenance,
            d.source AS source,
            COALESCE(fm.llm_sport_category, 'unknown') AS category,
            CASE WHEN d.source IN ('kalshi', 'datagolf')
                 THEN split_part(fm.external_id, '-', 1)
                 ELSE COALESCE(fm.llm_sport_category, 'unknown')
            END AS series_family,
            CASE WHEN oc.n_outcomes = 2 THEN 'binary'
                 WHEN fm.mutually_exclusive AND oc.n_outcomes >= 3 THEN 'mex_multi'
                 WHEN oc.n_outcomes >= 3 THEN 'multi_nonmex'
                 ELSE 'single' END AS structure_class,
            LEAST(FLOOR(d.adj_opening_probability * 10)::int, 9) AS bucket,
            CASE WHEN d.source IN {band_sources} AND {band_predicate}
                 THEN '{PRICE_BAND_PLACEHOLDER}' END AS price_band,
            COUNT(*) AS pub_n,
            SUM(CASE WHEN d.is_winner THEN 1 ELSE 0 END) AS pub_winners,
            SUM(d.adj_opening_probability::float) AS pub_sum_prob
        FROM deduped d
        JOIN futures_markets fm ON fm.id = d.market_id
        JOIN deduped_outcome_counts oc ON oc.market_id = d.market_id
        GROUP BY 1, 2, 3, 4, 5, 6, 7
        """
    )


def _partition_vm_chunks(
    roster_rows: list[dict], chunk_markets: int = CANONICAL_CHUNK_MARKETS
) -> list[list[dict]]:
    """Group roster rows by `vm_id` and pack whole `vm_id` groups into chunks."""
    by_vm: dict[str, list[dict]] = {}
    for r in roster_rows:
        by_vm.setdefault(str(r["vm_id"]), []).append(r)

    chunks: list[list[dict]] = []
    cur: list[dict] = []
    for vm_id in sorted(by_vm):
        group = by_vm[vm_id]
        if cur and len(cur) + len(group) > chunk_markets:
            chunks.append(cur)
            cur = []
        cur.extend(group)
    if cur:
        chunks.append(cur)
    return chunks


def fold_canonical_published_rows(rows: list[dict]) -> dict[str, Any]:
    """Fold canonical chunk rows into cohort buckets plus category/source totals."""
    by_cohort_key: dict[tuple, dict[str, Any]] = {}
    category_n: dict[str, int] = {}
    source_n: dict[str, int] = {}
    series_categories: dict[tuple[str, str], set[str]] = {}

    for raw in rows:
        src = raw["source"]
        cat = raw["category"]
        fam = series_family(raw["series_family"])
        pub_n = int(raw.get("pub_n") or 0)
        pub_w = int(raw.get("pub_winners") or 0)
        pub_p = float(raw.get("pub_sum_prob") or 0.0)
        bucket_idx = int(raw["bucket"])

        row_view = dict(raw)
        row_view["provenance"] = "futures"
        row_view["series_family"] = fam

        if pub_n > 0:
            category_n[cat] = category_n.get(cat, 0) + pub_n
            source_n[src] = source_n.get(src, 0) + pub_n
            series_categories.setdefault((src, fam), set()).add(cat)

        for ck in _cohort_views(row_view):
            entry = by_cohort_key.get(ck)
            if entry is None:
                entry = {"buckets": _empty_buckets(), "pub_n": 0}
                by_cohort_key[ck] = entry
            b = entry["buckets"][bucket_idx]
            b["n"] += pub_n
            b["winners"] += pub_w
            b["sum_prob"] += pub_p
            entry["pub_n"] += pub_n

    return {
        "by_cohort_key": by_cohort_key,
        "category_n": category_n,
        "source_n": source_n,
        "series_categories": series_categories,
    }


async def _execute_canonical_query(
    session,
    stmt,
    params: dict[str, Any],
    *,
    deadline: float,
    max_timeout_s: float,
    stage: str,
    monotonic: Callable[[], float] | None = None,
):
    """Execute one canonical SQL query bounded by `deadline` and Postgres timeout."""
    clock = _time.monotonic if monotonic is None else monotonic
    remaining = deadline - clock()
    if remaining <= 0:
        raise CanonicalDeadlineError(
            f"canonical {stage} skipped: wall budget exhausted"
        )
    step_timeout = min(max_timeout_s, remaining)
    # Arm `SET LOCAL statement_timeout` on real PostgreSQL sessions only, so
    # lightweight stub sessions in unit tests keep exact statement counts.
    get_bind = getattr(session, "get_bind", None)
    dialect_name = (
        getattr(getattr(get_bind(), "dialect", None), "name", None)
        if callable(get_bind)
        else None
    )
    if dialect_name == "postgresql":
        timeout_ms = max(1, int(step_timeout * 1000))
        await session.execute(text(f"SET LOCAL statement_timeout = {timeout_ms}"))
    try:
        return await asyncio.wait_for(
            session.execute(stmt, params), timeout=step_timeout
        )
    except asyncio.TimeoutError as exc:
        raise CanonicalDeadlineError(
            f"canonical {stage} exceeded {step_timeout:.1f}s budget"
        ) from exc


async def _evaluate_canonical_published_futures(
    session,
    flagged_futures: list[dict],
    *,
    deadline_seconds: float | None = None,
    use_snapshot_category_totals: bool = False,
    monotonic: Callable[[], float] | None = None,
) -> dict[str, Any] | None:
    """Evaluate canonical published `/calibration` counts for flagged futures cohorts."""
    from app.tasks.precompute_calibration import (
        VM_ROSTER_IS_GROUPED_PARAM,
        VM_ROSTER_MARKET_IDS_PARAM,
        VM_ROSTER_VM_IDS_PARAM,
    )

    all_source_cohorts = {
        c["dims"]["source"]
        for c in flagged_futures
        if "source" in c["dims"]
        and "category" not in c["dims"]
        and not _cohort_needs_canonical_db(c["dims"])
    }
    needed_cats = {
        c["dims"]["category"] for c in flagged_futures if "category" in c["dims"]
    }
    needed_series = {
        (c["dims"].get("source"), c["dims"]["series"])
        for c in flagged_futures
        if "series" in c["dims"] and "source" in c["dims"]
    }
    needed_source_subcohorts = {
        c["dims"]["source"]
        for c in flagged_futures
        if "source" in c["dims"]
        and "category" not in c["dims"]
        and "series" not in c["dims"]
        and _cohort_needs_canonical_db(c["dims"])
    }

    if (
        not all_source_cohorts
        and not needed_cats
        and not needed_series
        and not needed_source_subcohorts
    ):
        return fold_canonical_published_rows([])

    clock = _time.monotonic if monotonic is None else monotonic
    effective_budget = (
        CANONICAL_DEADLINE_SECONDS if deadline_seconds is None else deadline_seconds
    )
    canonical_deadline = clock() + effective_budget

    source_only_pool = all_source_cohorts | needed_source_subcohorts
    filter_sources = bool(source_only_pool) and not needed_cats and not needed_series
    if filter_sources:
        roster_sql = build_canonical_futures_roster_sql(filter_sources=True)
        roster_params: dict[str, Any] = {"sources": sorted(source_only_pool)}
    else:
        roster_sql = build_canonical_futures_roster_sql(filter_sources=False)
        roster_params = {}

    roster_res = await _execute_canonical_query(
        session,
        text(roster_sql),
        roster_params,
        deadline=canonical_deadline,
        max_timeout_s=CANONICAL_ROSTER_TIMEOUT_SECONDS,
        stage="roster",
        monotonic=monotonic,
    )
    all_roster = [dict(r) for r in roster_res.mappings()]
    if not all_roster:
        return fold_canonical_published_rows([])

    # Group work into smallest-first scopes so a canonical wall stop still leaves
    # smaller cohorts evaluated cleanly as `partial`. When `use_snapshot_category_totals`
    # is set (`calibration:main` supplies category publish counts), `series` cohorts read
    # ONLY their own `vm_id` groups rather than the entire parent category.
    series_cat_map: dict[tuple[str | None, str], set[str]] = {}
    series_rows_map: dict[tuple[str | None, str], list[dict]] = {}
    series_vms: dict[tuple[str | None, str], set[str]] = {}
    for src, fam in needed_series:
        cats = set()
        vms = set()
        for r in all_roster:
            if r["source"] == src and series_family(r["ext_prefix"]) == fam:
                cats.add(r["category"])
                vms.add(str(r["vm_id"]))
        series_cat_map[(src, fam)] = cats
        series_vms[(src, fam)] = vms
        series_rows_map[(src, fam)] = [
            r for r in all_roster if str(r["vm_id"]) in vms
        ]

    cat_rows_map: dict[str, list[dict]] = {}
    src_rows_map: dict[str, list[dict]] = {}
    for r in all_roster:
        cat_rows_map.setdefault(r["category"], []).append(r)
        if r["source"] in source_only_pool:
            src_rows_map.setdefault(r["source"], []).append(r)

    if use_snapshot_category_totals:
        ordered_cats = sorted(
            needed_cats,
            key=lambda cat: len(cat_rows_map.get(cat, ())),
        )
        raw_scopes: list[tuple[str, Any, list[dict]]] = (
            [("series", pair, series_rows_map.get(pair, [])) for pair in needed_series]
            + [("category", cat, cat_rows_map.get(cat, [])) for cat in ordered_cats]
            + [("source", src, src_rows_map.get(src, [])) for src in source_only_pool]
        )
        raw_scopes.sort(key=lambda item: len(item[2]))
    else:
        ordered_cats = sorted(
            {cat for cats in series_cat_map.values() for cat in cats} | needed_cats,
            key=lambda cat: len(cat_rows_map.get(cat, ())),
        )
        ordered_sources = sorted(
            source_only_pool,
            key=lambda src: len(src_rows_map.get(src, ())),
        )
        raw_scopes = (
            [("category", cat, cat_rows_map.get(cat, [])) for cat in ordered_cats]
            + [("source", src, src_rows_map.get(src, [])) for src in ordered_sources]
        )

    planned_scopes: list[tuple[str, Any, list[list[dict]], int]] = []
    seen_vms: set[str] = set()
    total_markets = 0
    total_chunks = 0
    for kind, key, raw_rows in raw_scopes:
        scope_rows = [r for r in raw_rows if str(r["vm_id"]) not in seen_vms]
        scope_vms = {str(r["vm_id"]) for r in scope_rows}
        if not scope_rows:
            planned_scopes.append((kind, key, [], 0))
            continue
        seen_vms |= scope_vms
        scope_chunks = _partition_vm_chunks(scope_rows, CANONICAL_CHUNK_MARKETS)
        total_markets += len(scope_rows)
        total_chunks += len(scope_chunks)
        planned_scopes.append((kind, key, scope_chunks, len(scope_rows)))

    if total_chunks == 0:
        folded = fold_canonical_published_rows([])
        folded["partial"] = False
        folded["complete_categories"] = set(ordered_cats)
        folded["complete_sources"] = set(source_only_pool)
        folded["complete_series"] = set(needed_series)
        folded["evaluated_chunks"] = 0
        folded["total_chunks"] = 0
        folded["evaluated_markets"] = 0
        folded["unread_markets"] = 0
        folded["unread_chunks"] = 0
        return folded

    chunk_sql = text(build_canonical_futures_chunk_sql())
    all_chunk_rows: list[dict] = []
    complete_categories: set[str] = set()
    complete_sources: set[str] = set()
    complete_series_scopes: set[tuple[str | None, str]] = set()
    evaluated_chunks = 0
    evaluated_markets = 0
    hit_partial_wall = False

    for kind, key, scope_chunks, scope_market_count in planned_scopes:
        scope_done = True
        for chunk in scope_chunks:
            chunk_idx = evaluated_chunks + 1
            params = {
                VM_ROSTER_MARKET_IDS_PARAM: [int(r["market_id"]) for r in chunk],
                VM_ROSTER_VM_IDS_PARAM: [str(r["vm_id"]) for r in chunk],
                VM_ROSTER_IS_GROUPED_PARAM: [bool(r["is_grouped"]) for r in chunk],
            }
            try:
                res = await _execute_canonical_query(
                    session,
                    chunk_sql,
                    params,
                    deadline=canonical_deadline,
                    max_timeout_s=CANONICAL_CHUNK_TIMEOUT_SECONDS,
                    stage=f"chunk {chunk_idx}/{total_chunks}",
                    monotonic=monotonic,
                )
            except CanonicalDeadlineError:
                if evaluated_chunks == 0:
                    raise
                hit_partial_wall = True
                scope_done = False
                try:
                    await session.rollback()
                except Exception:
                    # Best-effort rollback after canonical wall timeout before returning partial results.
                    pass
                break
            all_chunk_rows.extend(dict(row) for row in res.mappings())
            evaluated_chunks += 1
            evaluated_markets += len(chunk)
        if hit_partial_wall:
            break
        if scope_done:
            if kind == "category":
                complete_categories.add(key)
            elif kind == "series":
                complete_series_scopes.add(key)
            else:
                complete_sources.add(key)

    if use_snapshot_category_totals:
        complete_series = complete_series_scopes
    else:
        complete_series = {
            pair
            for pair, cats in series_cat_map.items()
            if cats <= complete_categories
        }
    folded = fold_canonical_published_rows(all_chunk_rows)
    folded["partial"] = hit_partial_wall
    folded["complete_categories"] = complete_categories
    folded["complete_sources"] = complete_sources
    folded["complete_series"] = complete_series
    folded["evaluated_chunks"] = evaluated_chunks
    folded["total_chunks"] = total_chunks
    folded["evaluated_markets"] = evaluated_markets
    folded["unread_markets"] = max(0, total_markets - evaluated_markets)
    folded["unread_chunks"] = max(0, total_chunks - evaluated_chunks)
    return folded


# ---------------------------------------------------------------------------
# Runtime threshold overrides (Redis, no-deploy tuning)
# ---------------------------------------------------------------------------
def _load_overrides() -> None:
    global SENTINEL_N_FLOOR, SENTINEL_MCE_THRESHOLD, SENTINEL_NEW_N_FLOOR
    global SENTINEL_NEW_MCE_THRESHOLD, SENTINEL_COVERAGE_THRESHOLD, SENTINEL_MAX_ISSUES_PER_RUN
    global SENTINEL_CAPTURE_WINDOW_DAYS, SENTINEL_CAPTURE_MAX_ISSUES
    try:
        from app.tasks.redis_state import get_redis_client

        r = get_redis_client()
        for key, name, cast in (
            ("calibration:sentinel_n_floor", "SENTINEL_N_FLOOR", int),
            ("calibration:sentinel_mce_threshold", "SENTINEL_MCE_THRESHOLD", float),
            ("calibration:sentinel_new_n_floor", "SENTINEL_NEW_N_FLOOR", int),
            ("calibration:sentinel_new_mce_threshold", "SENTINEL_NEW_MCE_THRESHOLD", float),
            ("calibration:sentinel_coverage_threshold", "SENTINEL_COVERAGE_THRESHOLD", float),
            ("calibration:sentinel_max_issues_per_run", "SENTINEL_MAX_ISSUES_PER_RUN", int),
            ("calibration:sentinel_capture_window_days", "SENTINEL_CAPTURE_WINDOW_DAYS", int),
            ("calibration:sentinel_capture_max_issues", "SENTINEL_CAPTURE_MAX_ISSUES", int),
        ):
            v = r.get(key)
            if v is not None:
                globals()[name] = cast(v)
    except Exception as exc:
        logger.info("Sentinel threshold overrides not loaded (using defaults): %s", exc)


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------
async def _run_calibration_sentinel(
    file_issues: bool = True,
    suppress_known: bool = True,
    deadline_seconds: float = 600.0,
    publish_bar: int | None = None,
    canonical_deadline_seconds: float | None = None,
    monotonic: Callable[[], float] | None = None,
) -> dict[str, Any]:
    """Mine cohorts, build evidence packs, and (in a live run) file deduped issues.

    * Live run (defaults): suppress cohorts already covered by a shipped exclusion,
      file the rest.
    * Backtest run (file_issues=False, suppress_known=False): return every flagged
      cohort tagged with the known class it maps to — the honest rediscovery test.
    """
    _load_overrides()
    effective_publish_bar = (
        publish_bar if publish_bar is not None else _resolve_publish_bar()
    )
    clock = _time.monotonic if monotonic is None else monotonic
    start = clock()
    now_ts = _time.time()

    stats: dict[str, Any] = {
        "mode": "live" if (file_issues and suppress_known) else "backtest",
        "thresholds": {
            "n_floor": SENTINEL_N_FLOOR,
            "mce_threshold": SENTINEL_MCE_THRESHOLD,
            "new_n_floor": SENTINEL_NEW_N_FLOOR,
            "new_mce_threshold": SENTINEL_NEW_MCE_THRESHOLD,
            "coverage_threshold": SENTINEL_COVERAGE_THRESHOLD,
            "publish_bar": effective_publish_bar,
        },
        "fine_rows": 0,
        "cohorts_evaluated": 0,
        "flagged": 0,
        "explained": 0,
        "unpublished": 0,
        "unexplained": 0,
        "filed": [],
        "findings": [],
        "errors": [],
    }

    cohorts: dict[tuple, dict] = {}
    events_category_pub_n: dict[str, int] = {}
    events_source_pub_n: dict[str, int] = {}
    capture_findings_objs: list = []
    mining_failed = False
    canonical_failed = False

    async with get_task_session() as session:
        # --- Mining scan: fold both populations into every cohort view ---
        for label, sql in (("futures", _FUTURES_MINING_SQL), ("events", _EVENTS_MINING_SQL)):
            try:
                result = await session.execute(text(sql), _MINING_SCAN_PARAMS[label])
                for r in result.mappings():
                    row = dict(r)
                    # series_family / structure_class are computed in SQL (bounded
                    # cardinality); fold the season-digit suffix here so e.g.
                    # KXNBA2026 and KXNBA2025 collapse to one series.
                    row["series_family"] = series_family(row["series_family"])
                    stats["fine_rows"] += 1
                    if label == "events":
                        pub_n = int(row.get("pub_n") or 0)
                        if pub_n > 0:
                            cat = row["category"]
                            src = row["source"]
                            events_category_pub_n[cat] = (
                                events_category_pub_n.get(cat, 0) + pub_n
                            )
                            events_source_pub_n[src] = (
                                events_source_pub_n.get(src, 0) + pub_n
                            )
                    for ck in _cohort_views(row):
                        c = cohorts.get(ck)
                        if c is None:
                            c = _new_cohort(ck, row)
                            cohorts[ck] = c
                        _fold_row_into_cohort(c, row)
            except Exception as exc:
                mining_failed = True
                logger.error("Sentinel %s mining scan failed: %s", label, exc)
                stats["errors"].append({"scan": label, "error": str(exc)[:200]})
                try:
                    await session.rollback()
                except Exception:
                    pass

        # --- Finalize + flag ---
        flagged: list[dict] = []
        for c in cohorts.values():
            _finalize_cohort(c, now_ts)
            stats["cohorts_evaluated"] += 1
            if passes_flag(c["total_n"], c["mce"], c["is_new_format"]):
                flagged.append(c)
        flagged.sort(key=lambda c: (c["mce"] or 0) * (1 if not c["is_new_format"] else 1.5), reverse=True)
        stats["flagged"] = len(flagged)

        # --- Canonical `/calibration` evaluation BEFORE bounded evidence loop ---
        snapshot = _load_published_calibration_snapshot()
        snap_folded = (
            fold_snapshot_published_futures(snapshot)
            if snapshot is not None
            else None
        )
        canon: dict[str, Any] | None = None
        canonical_partial = False
        flagged_futures = [c for c in flagged if c.get("provenance") == "futures"]
        db_cohorts = [
            c
            for c in flagged_futures
            if snap_folded is None or _cohort_needs_canonical_db(c["dims"])
        ]
        if db_cohorts:
            try:
                canon_kwargs: dict[str, Any] = {}
                if canonical_deadline_seconds is not None:
                    canon_kwargs["deadline_seconds"] = canonical_deadline_seconds
                if snap_folded is not None:
                    canon_kwargs["use_snapshot_category_totals"] = True
                if monotonic is not None:
                    canon_kwargs["monotonic"] = monotonic
                canon = await _evaluate_canonical_published_futures(
                    session, db_cohorts, **canon_kwargs
                )
            except CanonicalDeadlineError as exc:
                canonical_failed = True
                logger.warning("Canonical futures evaluation timed out: %s", exc)
                stats["errors"].append(
                    {"scan": "canonical_futures", "deadline": str(exc)[:200]}
                )
                try:
                    await session.rollback()
                except Exception:
                    # Best-effort rollback after canonical timeout before reporting failure.
                    pass
                canon = None
            except Exception as exc:
                canonical_failed = True
                logger.warning("Canonical futures evaluation failed: %s", exc)
                stats["errors"].append(
                    {"scan": "canonical_futures", "error": str(exc)[:200]}
                )
                try:
                    await session.rollback()
                except Exception:
                    # Best-effort rollback after canonical failure before continuing cleanly.
                    pass
                canon = None
            else:
                if canon is None:
                    canonical_failed = True
                    stats["errors"].append(
                        {
                            "scan": "canonical_futures",
                            "error": "canonical evaluation returned unavailable",
                        }
                    )
                elif canon.get("partial"):
                    canonical_partial = True
                    unread_markets = int(canon.get("unread_markets") or 0)
                    unread_chunks = int(canon.get("unread_chunks") or 0)
                    stats["canonical_unread_markets"] = unread_markets
                    stats["canonical_unread_chunks"] = unread_chunks
                    stats["errors"].append(
                        {
                            "scan": "canonical_futures",
                            "partial": (
                                f"canonical evaluation hit wall after "
                                f"{canon.get('evaluated_chunks', 0)} of "
                                f"{canon.get('total_chunks', 0)} chunks; "
                                f"{unread_markets} markets ({unread_chunks} chunks) left unread"
                            ),
                        }
                    )

        # --- Evidence census (bounded) + classification (every flagged cohort) ---
        # #1911: the deadline bounds ONLY the snapshot-touching evidence census.
        # It used to `break` the whole loop, so every cohort past it kept no
        # disposition and no `explained_by` — `_suppressed()` then read it as
        # unexplained and it went to filing on its RAW number alone, the exact
        # #1142 error this loop exists to prevent. The organic run of
        # 2026-10-13 00:13Z stopped at 22 of 218 and sent one such cohort
        # (49032741c5d0) to filing. Coverage and disposition are pure arithmetic
        # over numbers the mining scan already produced, so they cost nothing
        # and are never skipped.
        evidence_stopped_at: int | None = None
        for i, c in enumerate(flagged):
            if evidence_stopped_at is None and clock() - start > deadline_seconds:
                evidence_stopped_at = i
                stats["errors"].append({
                    "deadline": (
                        f"evidence census stopped after {i} of {len(flagged)} flagged "
                        f"cohorts; every flagged cohort still carries its disposition"
                    )
                })
            # #1057: why the placeholder census did or did not read this cohort,
            # so an unread band is reported UNKNOWN with its reason.
            evidence = (
                "deadline" if evidence_stopped_at is not None
                else "outside_evidence_budget"
            )
            try:
                if i < SENTINEL_MAX_EVIDENCE_COHORTS and evidence_stopped_at is None:
                    evidence = "error"
                    ph = await _placeholder_fraction(session, c["dims"])
                    if ph is not None:
                        c["overlap_fractions"]["poly_placeholder"] = ph
                    evidence = "read" if ph is not None else "no_sample"
                    c["sample_rows"] = await _sample_rows(session, c["dims"])
            except Exception as exc:
                logger.warning("Sentinel evidence census failed (%s): %s", c["fingerprint"], exc)
                try:
                    await session.rollback()
                except Exception:
                    pass

            explained_by, coverage = classify_coverage(
                c["overlap_fractions"], c["category"], c["provenance"]
            )
            c["explained_by"] = explained_by
            c["coverage"] = coverage
            c["placeholder_band"] = placeholder_band_diagnosis(
                c["dims"], c["overlap_fractions"], evidence
            )

            # #12492 / #12611: populate canonical `/calibration` metrics and cell
            # publish-bar count when available so futures verdicts reflect what
            # `/calibration` actually publishes. Pure category/source cohorts read
            # directly from `calibration:main` (`snap_folded`) without DB scans.
            dims = c["dims"]
            published_cell_n: int | None = None
            canon_covered = False
            if c.get("provenance") == "futures" and snap_folded is not None and not _cohort_needs_canonical_db(dims):
                cb = snap_folded["by_cohort_key"].get(c["cohort_key"])
                pub_n = int(cb["pub_n"]) if cb is not None else 0
                c["published_basis"] = PUBLISHED_BASIS_CANONICAL
                c["published_n"] = pub_n
                c["published_mce"] = (
                    _compute_horizon_mce(cb["buckets"], weighted=True)
                    if cb is not None and pub_n >= PUBLISHED_MIN_N
                    else None
                )
                if "category" in dims:
                    published_cell_n = snap_folded["category_n"].get(dims["category"], 0)
                elif "source" in dims:
                    published_cell_n = snap_folded["source_n"].get(dims["source"], 0)
                else:
                    published_cell_n = pub_n
            else:
                if c.get("provenance") == "futures" and canon is not None:
                    if not canon.get("partial"):
                        canon_covered = True
                    elif "series" in dims:
                        canon_covered = (
                            dims.get("source"),
                            dims["series"],
                        ) in canon.get("complete_series", set())
                    elif "category" in dims:
                        canon_covered = dims["category"] in canon.get(
                            "complete_categories", set()
                        )
                    elif "source" in dims:
                        canon_covered = dims["source"] in canon.get(
                            "complete_sources", set()
                        )

                if c.get("provenance") == "futures" and canon is not None and canon_covered:
                    cb = canon["by_cohort_key"].get(c["cohort_key"])
                    pub_n = int(cb["pub_n"]) if cb is not None else 0
                    c["published_basis"] = PUBLISHED_BASIS_CANONICAL
                    c["published_n"] = pub_n
                    c["published_mce"] = (
                        _compute_horizon_mce(cb["buckets"], weighted=True)
                        if cb is not None and pub_n >= PUBLISHED_MIN_N
                        else None
                    )
                    if "category" in dims:
                        cat = dims["category"]
                        if snap_folded is not None and cat in snap_folded["category_n"]:
                            published_cell_n = snap_folded["category_n"][cat]
                        else:
                            published_cell_n = canon["category_n"].get(
                                cat, 0
                            ) + events_category_pub_n.get(cat, 0)
                    elif "series" in dims:
                        if pub_n == 0:
                            published_cell_n = 0
                        else:
                            cats = canon["series_categories"].get(
                                (dims.get("source"), dims["series"]), ()
                            )
                            published_cell_n = max(
                                (
                                    snap_folded["category_n"][cat]
                                    if snap_folded is not None
                                    and cat in snap_folded["category_n"]
                                    else canon["category_n"].get(cat, 0)
                                    + events_category_pub_n.get(cat, 0)
                                    for cat in cats
                                ),
                                default=pub_n,
                            )
                    elif "source" in dims:
                        src = dims["source"]
                        if snap_folded is not None and src in snap_folded["source_n"]:
                            published_cell_n = snap_folded["source_n"][src]
                        else:
                            published_cell_n = canon["source_n"].get(
                                src, 0
                            ) + events_source_pub_n.get(src, 0)
                    else:
                        published_cell_n = pub_n
                elif c.get("provenance") == "events":
                    if "category" in dims:
                        cat = dims["category"]
                        published_cell_n = events_category_pub_n.get(cat, 0) + (
                            canon["category_n"].get(cat, 0)
                            if canon is not None
                            else 0
                        )
                    else:
                        src = dims.get("source")
                        published_cell_n = (
                            events_source_pub_n.get(src, 0)
                            if src is not None
                            else (c.get("published_n") or 0)
                        )

            c["published_cell_n"] = published_cell_n
            c["publish_bar"] = effective_publish_bar

            # #1911 — the published curve, beside the raw number that flagged.
            # Deliberately computed AFTER classify_coverage and kept separate
            # from it: coverage is a statement about the rows removed, this is
            # a statement about the rows left, and conflating them is the exact
            # error that made #1142 unfixable by tuning.
            threshold = (
                SENTINEL_NEW_MCE_THRESHOLD if c["is_new_format"]
                else SENTINEL_MCE_THRESHOLD
            )
            disposition, disposition_why = raw_vs_published(
                c["mce"], c.get("published_mce"), c.get("published_n") or 0, threshold,
                basis=c.get("published_basis", PUBLISHED_BASIS_LIMITED_MASK),
                mask_mce=c.get("mask_survivor_mce"),
                mask_n=c.get("mask_survivor_n") or 0,
                publish_bar=effective_publish_bar,
                published_cell_n=published_cell_n,
            )
            c["disposition"] = disposition
            c["disposition_why"] = disposition_why
            if disposition == DISP_UNPUBLISHED:
                stats["unpublished"] += 1
                stats["explained"] += 1
            elif disposition == DISP_EXCLUSION_WORKING:
                stats["explained"] += 1
            else:
                stats["unexplained"] += 1
                if disposition == DISP_EXCLUSION_HARMS:
                    stats["exclusion_harms"] = stats.get("exclusion_harms", 0) + 1

            finding = {
                "fingerprint": c["fingerprint"],
                "dims": c["dims"],
                "mce": round(c["mce"], 2),
                "n": c["total_n"],
                # Both numbers ride EVERY finding, with their n — #1911's
                # acceptance. A body carrying one of them is a body that cannot
                # be argued with.
                "published_mce": (
                    round(c["published_mce"], 2)
                    if c.get("published_mce") is not None else None
                ),
                "published_n": c.get("published_n"),
                "published_cell_n": published_cell_n,
                "publish_bar": effective_publish_bar,
                # #1911 parity: what the pair above is, and the mask beside it.
                "published_basis": c.get("published_basis"),
                "mask_survivor_mce": (
                    round(c["mask_survivor_mce"], 2)
                    if c.get("mask_survivor_mce") is not None else None
                ),
                "mask_survivor_n": c.get("mask_survivor_n"),
                "disposition": disposition,
                "disposition_why": disposition_why,
                "provenance": c["provenance"],
                "is_new_format": c["is_new_format"],
                "hook_signature": c["hook_signature"],
                "explained_by": explained_by,
                "coverage": round(coverage, 3),
                "overlap_fractions": c["overlap_fractions"],
                # #1057: candidate-vs-confirmed for a placeholder-band cohort;
                # None on every other cohort.
                "placeholder_band": c["placeholder_band"],
                # #10516: the sampled rows (<= 12, ids included) ride the durable
                # evidence too, so a row-level driver is retained with the run's
                # own timestamp instead of living only in an issue body.
                "sample_rows": c.get("sample_rows") or [],
            }
            stats["findings"].append(finding)

        # --- Capture-mass / pass-rate cohort axis (2026-08-03 addendum) ---
        # Runs the cross-sport census every sweep so a missing/starved market
        # class or a pass-rate outlier is flagged the same day as a miscalibrated
        # cohort. Best-effort: a capture-axis failure must never break the MCE run.
        capture: dict[str, Any] = {"findings": []}
        try:
            prev_baseline = _read_capture_baseline()
            capture = await _mine_capture_cohorts(session, prev_baseline)
        except Exception as exc:
            logger.error("Capture cohort mining failed: %s", exc)
            stats["errors"].append({"scan": "capture", "error": str(exc)[:200]})
            try:
                await session.rollback()
            except Exception:
                pass
        capture_findings_objs = capture.pop("_findings_objs", [])
        stats["capture"] = capture

    # --- Filing (outside the session; httpx calls) ---
    # #12492 / #12611: only cohorts with a verified break on the published
    # `/calibration` curve (`real_break` or `exclusion_harms`) and not already
    # covered by a shipped exclusion file in live mode.
    candidates = [
        c for c in flagged if should_file_cohort(c, suppress_known=suppress_known)
    ]
    candidates.sort(
        key=lambda c: (
            # An exclusion that makes the curve WORSE outranks everything: it
            # is the only class here no other instrument can see. Note the
            # polarity — this list sorts `reverse=True`, so the HIGH value is
            # the one that files first (which is why "unexplained" is 1 below,
            # not 0).
            1 if c.get("disposition") == DISP_EXCLUSION_HARMS else 0,
            0 if c.get("explained_by") else 1,
            c["mce"] or 0,
        ),
        reverse=True,
    )
    candidates = dedup_overlapping(candidates)
    stats["file_candidates_deduped"] = len(candidates)
    stats["filing_capped"] = len(candidates) > SENTINEL_MAX_ISSUES_PER_RUN
    if file_issues:
        for c in candidates[:SENTINEL_MAX_ISSUES_PER_RUN]:
            action = file_cohort_issue(c, c.get("explained_by"), c.get("coverage", 0.0))
            stats["filed"].append(action)

    # --- Capture-axis filing: REAL findings file; EXPLAINED and WATCH only surface ---
    capture_stats = stats.get("capture", {})
    capture_real, counts = capture_filing_split(capture_findings_objs)
    capture_stats.update(counts)
    capture_stats["filed"] = []
    if file_issues:
        for f in capture_real[:SENTINEL_CAPTURE_MAX_ISSUES]:
            capture_stats["filed"].append(file_capture_finding(f))
    capture_stats["filing_capped"] = len(capture_real) > SENTINEL_CAPTURE_MAX_ISSUES
    # Persist this sweep's snapshot as the next sweep's expected baseline (drift).
    if capture_stats.get("snapshot"):
        _write_capture_baseline(capture_stats["snapshot"])

    stats["duration_seconds"] = round(clock() - start, 1)
    if canonical_failed or mining_failed:
        stats["terminal"] = "failed"
    elif canonical_partial:
        stats["terminal"] = "partial"
    else:
        stats["terminal"] = "complete"
    # #1202: stamp a run-level wall clock so /calibration-sentinel/last and the
    # cockpit can render age ("ran 6h ago") + apply the stale-RED silence check —
    # the same generated_at the flow/grid/settled sentinels already persist (#232).
    from datetime import datetime as _dt, timezone as _tz
    stats["generated_at"] = _dt.now(_tz.utc).isoformat()

    # Cache the full run so it's inspectable without re-scanning (the backtest /
    # ops read path) — findings can be large, so keep 14 days, not forever.
    # Queue 298 (#1512): durable row first, Redis as the accelerator. The
    # backtest run keeps its own separate identity, exactly as it keeps its own
    # Redis key — the two must never overwrite each other.
    from app.services.durable_snapshots import publish_sentinel_evidence
    from app.utils.durable_state import evaluate_publication

    _backtest = stats["mode"] == "backtest"
    stages = await publish_sentinel_evidence(
        identity="sentinel:calibration:backtest" if _backtest else "sentinel:calibration",
        redis_key=(
            "bainluck:calibration_sentinel:last_backtest"
            if _backtest
            else "bainluck:calibration_sentinel:last"
        ),
        stats=stats,
        source="calibration_sentinel",
    )
    stats["persistence"] = stages
    evaluate_publication(
        compute_complete=True,
        durable_write="ok" if stages["durable"] in ("ok", "superseded") else "error",
        volatile_write=stages.get("volatile", "not_attempted"),
        stages=stages,
    ).raise_if_failed("calibration sentinel evidence")

    logger.info(
        "Calibration sentinel (%s): %d cohorts, %d flagged (%d unexplained, %d explained), %d filed",
        stats["mode"],
        stats["cohorts_evaluated"],
        stats["flagged"],
        stats["unexplained"],
        stats["explained"],
        len(stats["filed"]),
    )
    return stats
