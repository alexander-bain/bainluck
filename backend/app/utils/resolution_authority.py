"""Resolution authority ladder for is_winner / resolution_source writes (#845).

`is_winner` writes were governed by ~30 ad-hoc phases with scattered NOT-IN
guard lists. Nothing structurally prevented a heuristic guess from overwriting an
authoritative settlement — the root cause of the 71,896 guess-resolved outcomes
in #754.

This module is the SINGLE SOURCE OF TRUTH for:
  1. the authority ORDERING (`authority_tier` / `is_downgrade`) — used by the CI
     guard test to fail any change that would let a lower-authority source
     overwrite a higher one, or introduce a new guess-family write; and
  2. the canonical source SETS + SQL fragments the backfill phases interpolate,
     so the guess-family / overwritable lists live in ONE place instead of being
     copy-pasted (and silently drifting) across phases.

Pure module: no DB, no network, no imports from app code — safe to import from
tasks and tests alike (mirrors the sport_keys.py "pure shared data" pattern).

NOTE (2026-07-01 external comment on #845, MarkovianProtocol): the idea of
defining the top rung by *recomputability from cited public data* rather than a
source name is noted but NOT adopted here — it needs its own evaluation and would
require storing canonical inputs alongside every write. This module keeps the
name-based ladder the issue scopes; recomputability can layer on later.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Authority tiers (higher tier = more authoritative). A write must never lower
# the tier of an already-resolved outcome (see is_downgrade).
# ---------------------------------------------------------------------------

# Tier 3 — external settlement: the venue's OWN settled result (API/CLOB). The
# strongest authority; nothing may overwrite these.
#
# CAL-P003: `clob_never_graded` is the CLOB drain's NEVER-GRADED cohort — markets
# whose outcomes carry NO resolution_source at all (is_winner is still the column
# DEFAULT False, i.e. UNKNOWN truth, not a set of losses). Same CLOB authority and
# same binding mapper/guards as `clob_authoritative`; a DISTINCT name purely so
# this much larger cohort stays revertible in one predicate (binding spec line 25,
# the Amendment-1 precedent).
#
# CAL-P007: `clob_field_repair` is the attended repair of incoherent single-winner
# FIELDS (#1527) — markets whose every leg was crowned at 1.00. Same CLOB tier-3
# authority, but established per-LEG by condition_id rather than through the name
# mapper, so there is no matching step to be wrong. A DISTINCT name, again, purely
# so this cohort stays revertible in one predicate.
AUTHORITATIVE_SOURCES: frozenset[str] = frozenset({
    "api_settlement",
    "clob_authoritative",
    "clob_field_repair",
    "clob_never_graded",
    "clob_ordinal",
    "datagolf_settlement",
    "settlement_sync",
})

# Tier 2 — deterministic from cited public data (box score / game score / final
# leaderboard). Recomputes to the same winner; overwrites only guesses/soft.
#
# RULING 038 (2026-08-12, docs/rulings/038-circular-authority-is-never-tier-3.md):
# `poly_total_score` moved here from AUTHORITATIVE_SOURCES. It grades Polymarket
# full-game Over/Unders from `events.home_score + events.away_score` — OUR OWN
# columns — so it is circular: a grade computed from our data cannot carry a
# venue's unoverwritable authority. Its sibling `game_score` takes the same input
# and produces the same shape of grade and was already tier 2, so this is an
# inconsistency being closed, not a new judgment. The ruling's invariant — NO
# tier-3 member reads our own `events` columns — is guarded by
# tests/test_resolution_authority_038.py (EVENTS_DERIVED_SOURCES).
DETERMINISTIC_SOURCES: frozenset[str] = frozenset({
    "box_score",
    "box_score_bound",
    "scoring_plays",
    "game_score",
    "poly_total_score",
    "leaderboard",
    "datagolf_matchup",
    "datagolf_played_lost",
})

# Tier 1 — terminal/soft: structural losers/voids (deterministic, no winner) and
# the soft "clean" close-probability resolution. Overwritable by a hard result.
#
# `date_passed` grades an open "by <past-date>?" Polymarket binary whose deadline
# has lapsed and whose No side sits near-certain (>= 0.95): the event provably did
# NOT happen by the stated date, so No wins. It is deterministic-from-the-clock but
# NOT the venue's own settlement, so it lives in the terminal tier — a later
# authoritative Gamma/CLOB settlement (tier 3) may overwrite it.
#
# CAL-P056 (#1852): `ungradeable_result` is a RETRACTION, not a grade — the state
# of a leg whose stored `api_settlement` loss the venue never declared (a Kalshi
# `result` of "scalar" or ""). It asserts no winner, so it is structurally
# no-winner and calibration-truth INELIGIBLE, which is the whole point: it takes
# a fabricated loss OUT of the published curve instead of re-grading it.
#
# It lives at tier 1, deliberately BELOW the api_settlement it replaces, so the
# ordinary Kalshi graders overwrite it the moment the venue declares a real side
# — the retraction is reversible by evidence and by nothing else. Writing it over
# a tier-3 badge is therefore a downgrade by `is_downgrade`, and it is permitted
# in two places, per leg, licensed by the venue's own answer for that exact leg:
# `app/tasks/repair_kalshi_fabricated_loss.py`, and the Polymarket winner job's
# `_record_no_winner` (#11953: a one-leg loss the venue in fact voided). The same
# job writes the mark on a voided leg that nothing had graded (#6564).
#
# It is NOT in OVERWRITABLE_WINNER_SOURCES: the re-resolution HAVING guards ask
# "may a price-derived crowner supersede this?", and the answer for a row we have
# just declared unknowable is no.
TERMINAL_SOURCES: frozenset[str] = frozenset({
    "clean_resolution",
    "pass2_loser",
    "all_losers",
    "did_not_play",
    "withdrew",
    "no_pregame_trading",
    "date_passed",
    "ungradeable_result",
})

# Tier 0 — guess-family: heuristic inferences with no cited authority. These are
# the poison class (#754). They must NEVER overwrite a higher tier, and adding a
# new one must be a deliberate, test-visible act.
GUESS_FAMILY_SOURCES: frozenset[str] = frozenset({
    "pass2_guess",
    "binary_higher_wins",
    "multi_max_prob",
    "pass3_threshold",
})

_TIERS: tuple[tuple[int, frozenset[str]], ...] = (
    (3, AUTHORITATIVE_SOURCES),
    (2, DETERMINISTIC_SOURCES),
    (1, TERMINAL_SOURCES),
    (0, GUESS_FAMILY_SOURCES),
)

# Every resolution_source the codebase writes must be classified above so the
# guard can reason about it (the completeness test enforces this).
KNOWN_SOURCES: frozenset[str] = (
    AUTHORITATIVE_SOURCES | DETERMINISTIC_SOURCES | TERMINAL_SOURCES | GUESS_FAMILY_SOURCES
)

# Sentinel tier for an unclassified source: below everything, so an unknown write
# can never be treated as authoritative (fail-safe; the completeness test should
# catch it long before prod).
_UNKNOWN_TIER = -1


def authority_tier(source: str | None) -> int:
    """Return the authority tier of a resolution_source (higher = stronger).

    None/empty → -1 (treated as unresolved, below all real sources). An
    unclassified non-empty source also → -1 (fail-safe)."""
    if not source:
        return _UNKNOWN_TIER
    for tier, members in _TIERS:
        if source in members:
            return tier
    return _UNKNOWN_TIER


def is_guess_family(source: str | None) -> bool:
    """True if the source is a heuristic guess (tier 0, the poison class)."""
    return source in GUESS_FAMILY_SOURCES


def is_authoritative(source: str | None) -> bool:
    """True if the source is an external settlement (tier 3)."""
    return source in AUTHORITATIVE_SOURCES


def can_write_winner(market_status: str | None, source: str | None) -> bool:
    """True if `source` is allowed to assert is_winner on a market in this status.

    The invariant (#845 status-awareness): a winner may only stand on a market
    that has actually settled (`resolved`/`closed`) OR — regardless of market
    status — when written by an authoritative external settlement (tier 3), which
    is self-justifying (the venue said so). Every other write on a still-open
    market is premature and must be cleared (`_clear_premature_open_winners`).

    Fail-safe on unknown status: only an authoritative source may write when the
    market status is anything other than resolved/closed."""
    return (market_status in {"resolved", "closed"}) or is_authoritative(source)


def is_downgrade(existing: str | None, new: str | None) -> bool:
    """True if writing `new` over an already-resolved `existing` lowers authority.

    Writing over an unresolved outcome (existing None/empty) is never a downgrade.
    A same-tier rewrite is allowed (e.g. re-running api_settlement)."""
    if not existing:
        return False
    return authority_tier(new) < authority_tier(existing)


# ---------------------------------------------------------------------------
# Canonical SQL SETS + fragments — the backfill phases interpolate these so the
# "which sources are overwritable / are guesses" decision lives in ONE place.
# ---------------------------------------------------------------------------

# The set treated as "NOT an authoritative winner" in the re-resolution HAVING
# guards (a market may be re-resolved when its only winners come from these). It
# is the guess-family PLUS the soft/terminal winner-bearing sources that a hard
# result may supersede. Kept byte-for-byte equal to the tuple that was duplicated
# across the phases (the drift-scan test pins this).
OVERWRITABLE_WINNER_SOURCES: tuple[str, ...] = (
    "pass2_guess",
    "binary_higher_wins",
    "multi_max_prob",
    "clean_resolution",
    "pass2_loser",
    "pass3_threshold",
)


def _sql_in_list(sources: tuple[str, ...] | frozenset[str]) -> str:
    """Render a SQL IN-list fragment: ('a', 'b', ...) from a source set."""
    ordered = sources if isinstance(sources, tuple) else tuple(sorted(sources))
    return "(" + ", ".join(f"'{s}'" for s in ordered) + ")"


# SQL fragment (no surrounding IN/NOT IN keyword) for the overwritable set.
OVERWRITABLE_WINNER_SOURCES_SQL: str = _sql_in_list(OVERWRITABLE_WINNER_SOURCES)

# SQL fragment for the strict guess-family set (for guards that must protect ANY
# non-guess resolution, including deterministic/soft ones).
GUESS_FAMILY_SOURCES_SQL: str = _sql_in_list(GUESS_FAMILY_SOURCES)

# ---------------------------------------------------------------------------
# What a PRICE-DERIVED crowner may not overwrite (#8132).
#
# The sets above answer "may this market be re-resolved?" — a question about the
# MARKET, asked in a HAVING clause. This one answers "may this LEG be written?",
# and it exists because the three price-derived crowners in `backfill_winners`
# (`clean_resolution` x2, golf `settlement_sync`) guard the former and not the
# latter: their CTE decides the market is eligible, then the UPDATE rewrites
# every leg of it with no reference to what that leg's grade already says. A
# tier-1 price fallback stamping over a tier-3 venue settlement is a downgrade
# `is_downgrade` forbids, executed by SQL that never consults it.
#
# TWO MEMBERS, AND THE SECOND IS THE ONE WITH A HOLE ALREADY IN IT.
#
# `AUTHORITATIVE_SOURCES` — the venue's own declared result. A price fallback
# superseding it is the fabrication class by definition: #8132's 46
# `clean_resolution` rows are that exact write, made after Kalshi PURGED the
# per-leg results (`GET /events/{ticker}` answers 200 with an empty `markets`
# array at ~75 days, gotcha #35), leaving `is_winner = current_probability >=
# 0.95` as the only thing left saying anything. A leg that closed at 0.99 and
# lost then reads "Won" for ever.
#
# `ungradeable_result` — the #1852 retraction, and TERMINAL_SOURCES already
# states the intent in prose: "It is NOT in OVERWRITABLE_WINNER_SOURCES: the
# re-resolution HAVING guards ask 'may a price-derived crowner supersede this?',
# and the answer for a row we have just declared unknowable is no." That
# protection does not hold. The HAVING guards count only rows where
# `fo.is_winner` is TRUE, and a retraction is `is_winner = false` — it
# contributes 0 to the SUM and is invisible to the very guard named as its
# defence. This constant is where that sentence becomes true.
#
# Deliberately NOT included: `DETERMINISTIC_SOURCES` (tier 2). Blocking those
# would tighten beyond the ladder — a same-or-higher-tier rewrite of a
# box-score-derived grade is permitted by `is_downgrade` and nothing here has
# measured a reason to forbid it. The guard removes writes that are wrong by the
# ladder's own arithmetic, and no others.
#
# WIDENED FROM "PRICE" TO "DERIVED" (2026-09-23, #8132's +6h survival read). The
# name stays `PRICE_CROWN_*` because it is what the guard was built for and the
# rename buys a reader nothing; the SET is unchanged. What changed is who must
# carry it. Six hours after the 56-row repair landed, the 46 legs it stamped
# `api_settlement` / `ungradeable_result` over a `clean_resolution` held — and all
# 10 it stamped over a prior `game_score` were back at `game_score /
# is_winner = true`, rewritten whole-market by the SCORE crowners in
# `_resolve_kalshi_spread_total_from_scores`, which this guard did not reach.
#
# The route differs; the hole is identical. A score crowner's candidate scan is
# the same `HAVING SUM(CASE WHEN fo.is_winner AND fo.resolution_source NOT IN
# (overwritable) ...) = 0`, blind to a retraction for the same reason, and its
# UPDATE asks the leg nothing either. `game_score` is tier 2 and `api_settlement`
# is tier 3, so the write is the downgrade `is_downgrade` forbids. Whether the
# verdict came from a price or from our own `events.home_score` is not what makes
# it wrong — being DERIVED, and landing on a leg the venue itself graded, is.
#
# So the rule this constant states is: a crowner that derives its verdict may not
# write it onto a leg whose grade came from the venue, or onto a leg we have
# declared unknowable. `backfill_winners` has five such crowners today (two
# `clean_resolution`, one golf `settlement_sync`, and the two score-derived
# passes) and `tests/test_price_crown_protected_8132.py` pins that every one of
# them carries the clause in the statement it writes with.
PRICE_CROWN_PROTECTED_SOURCES: frozenset[str] = AUTHORITATIVE_SOURCES | {
    "ungradeable_result"
}

# SQL fragment for the price-crowner leg guard. Used as
# `AND COALESCE(fo.resolution_source, '') NOT IN ` + this.
PRICE_CROWN_PROTECTED_SOURCES_SQL: str = _sql_in_list(PRICE_CROWN_PROTECTED_SOURCES)


def price_crown_protected_sql(writer: str) -> str:
    """The protected-source IN-list for a crowner that stamps ``writer``.

    A source may always rewrite its OWN prior write: that is a same-tier rewrite,
    which :func:`is_downgrade` permits by name, and it is what keeps a sync pass
    idempotent. The golf pass stamps ``settlement_sync``, which is itself a
    member of :data:`AUTHORITATIVE_SOURCES` — so protecting the set wholesale
    would freeze that pass against its own rows and strand exactly the
    corrections it exists to make. Subtracting the writer is therefore not a
    softening of the guard; it is the difference between guarding a leg and
    disabling a pass.

    Raises on a writer the ladder does not know, so a typo'd source name can
    never silently widen the set it was meant to narrow.
    """
    if writer not in KNOWN_SOURCES:
        raise ValueError(
            f"unknown resolution_source {writer!r}: classify it in "
            "resolution_authority before using it as a crowner"
        )
    return _sql_in_list(PRICE_CROWN_PROTECTED_SOURCES - {writer})


# ---------------------------------------------------------------------------
# Calibration-truth eligibility (Queue #261) — ORTHOGONAL to overwrite authority.
#
# The tier ladder above answers "may this source's write STAND over another's?"
# (overwrite authority). Calibration-truth eligibility answers a DIFFERENT
# question: "may this source's resolved winner GRADE a published calibration
# forecast?". The two axes deliberately diverge:
#
#   * settlement_sync is tier-3 AUTHORITATIVE (its write may stand) yet is
#     price-derived (is_winner = current_probability >= 0.95), so it must NOT
#     grade a forecast — a terminal price that both defines the winner AND
#     grades the earlier/current price is self-grading leakage (C20/C21).
#   * clean_resolution is tier-1 TERMINAL and likewise price-derived.
#
# A source is calibration-truth-eligible iff its winner is established
# INDEPENDENTLY of the market's own price: external venue/API settlement, or
# deterministic recomputation from cited public data (box score / game score /
# leaderboard / clock). Guess-family (no cited authority), structural
# no-winner/void (no real prediction to grade), and price-derived truth are all
# ineligible. Unknown sources FAIL CLOSED (ineligible) — the completeness test
# forces every classified source into exactly one bucket before it can ship.
# ---------------------------------------------------------------------------

# Price-derived resolution: the winner is inferred from the market's OWN
# terminal/close price, not an independent authority. Operationally useful, but
# never independent of the forecast it would grade — ineligible regardless of
# overwrite tier (settlement_sync is tier 3; clean_resolution is tier 1).
PRICE_DERIVED_SOURCES: frozenset[str] = frozenset({
    "clean_resolution",
    "settlement_sync",
})

# Sources whose winner is established INDEPENDENTLY of the market's own price:
# venue/API settlement (minus the price-derived settlement_sync) + deterministic
# public-data resolution + date_passed (deterministic-from-the-clock, real
# winner). These — and only these — may grade a published calibration forecast.
CALIBRATION_TRUTH_ELIGIBLE_SOURCES: frozenset[str] = (
    (AUTHORITATIVE_SOURCES - PRICE_DERIVED_SOURCES)
    | DETERMINISTIC_SOURCES
    | frozenset({"date_passed"})
)

# The complement over KNOWN_SOURCES: guess-family, structural no-winner/void,
# and price-derived truth. Ineligible to grade a published forecast.
CALIBRATION_TRUTH_INELIGIBLE_SOURCES: frozenset[str] = (
    KNOWN_SOURCES - CALIBRATION_TRUTH_ELIGIBLE_SOURCES
)


# ---------------------------------------------------------------------------
# D112 (Fable-5, 2026-09-10) — truth-eligibility is source × MARKET SHAPE.
#
# The set above answers "may this SOURCE grade a forecast?" for every shape at
# once, and for one shape it answers wrongly. A LONE-CLAIM market — exactly one
# outcome, a single Yes/No question — has no other member whose price could be
# grading it, so "the close price says No" is not self-grading leakage: it is the
# venue's own answer to the only question asked. precompute_calibration's rung-1
# doctrine already says this in the other direction ("At ONE outcome 'nobody won'
# is the ordinary result of a claim that resolved No"), which is why the
# no-winner rung carries a deliberate ``>= 2`` floor. NOBODY WON IS NOT
# CANCELLED.
#
# THE PAIR IS ADMITTED TOGETHER OR NOT AT ALL, and the reason is measured, not
# aesthetic. ``all_losers`` can only ever stamp a LOSS; ``clean_resolution`` is
# the channel that can stamp the matching WIN. Admitting the loser-only channel
# by itself does not widen the population, it BIASES it:
#
#     all_losers alone ............  617 / 2,097 = 29.4%  against a ~50% forecast
#     both channels together ......  1,566 / 3,046 = 51.4%  against a ~50% forecast
#
# The 29.4% is not a badly-calibrated market, it is a censored sample — every row
# admitted was pre-selected to be a loss. `TestLoneClaimSymmetryGate` fails any
# future edit that admits one without the other, in either direction.
#
# NO LEAK INTO MULTI-OUTCOME. At >= 2 outcomes a sibling's price does grade the
# row, C20/C21 self-grading leakage is real again, and the rung-1 "all-loser
# market is UNKNOWN truth" census applies. Shape is therefore REQUIRED, and an
# unknown/absent shape fails closed exactly as an unknown source does.
LONE_CLAIM_TRUTH_ELIGIBLE_SOURCES: frozenset[str] = frozenset({
    "all_losers",
    "clean_resolution",
})

# The lone-claim shape: a market with exactly one captured outcome.
LONE_CLAIM_N_OUTCOMES: int = 1


def is_calibration_truth_eligible(
    source: str | None, *, n_outcomes: int | None = None
) -> bool:
    """True iff `source` may grade a published calibration forecast.

    Fail-closed: None/empty and any unclassified source return False (an unknown
    winner-writer can never leak into the published curve). Orthogonal to
    authority_tier — a tier-3 price-derived source (settlement_sync) is False.

    ``n_outcomes`` is the market's captured outcome count (D112). It is OPTIONAL
    and defaults to None so every existing shape-blind caller keeps its exact
    previous answer; supply it to admit the lone-claim pair
    (:data:`LONE_CLAIM_TRUTH_ELIGIBLE_SOURCES`). Any value other than
    :data:`LONE_CLAIM_N_OUTCOMES` — including None — leaves the answer unchanged,
    so the shape widens the population and can never narrow it."""
    if source in CALIBRATION_TRUTH_ELIGIBLE_SOURCES:
        return True
    return (
        n_outcomes == LONE_CLAIM_N_OUTCOMES
        and source in LONE_CLAIM_TRUTH_ELIGIBLE_SOURCES
    )


def calibration_truth_class(source: str | None) -> str:
    """Classify a resolution_source for calibration-truth reporting.

    One of: ``authoritative_independent`` (venue/API settlement, non-price),
    ``deterministic_independent`` (score/leaderboard/clock), ``price_derived``
    (self-grading — ineligible), ``structural_void`` (no-winner/void),
    ``guess`` (heuristic), ``missing`` (None/empty), or ``unknown``
    (a non-empty source not in KNOWN_SOURCES — fail-closed, and the completeness
    test fails)."""
    if source is None or str(source).strip() == "":
        return "missing"
    if source in PRICE_DERIVED_SOURCES:
        return "price_derived"
    if source in GUESS_FAMILY_SOURCES:
        return "guess"
    if source in (AUTHORITATIVE_SOURCES - PRICE_DERIVED_SOURCES):
        return "authoritative_independent"
    if source in DETERMINISTIC_SOURCES or source == "date_passed":
        return "deterministic_independent"
    if source in TERMINAL_SOURCES:  # remaining terminal = structural no-winner/void
        return "structural_void"
    return "unknown"


# SQL fragments (rendered from the frozensets above, sorted → deterministic).
CALIBRATION_TRUTH_ELIGIBLE_SOURCES_SQL: str = _sql_in_list(
    CALIBRATION_TRUTH_ELIGIBLE_SOURCES
)
CALIBRATION_TRUTH_INELIGIBLE_SOURCES_SQL: str = _sql_in_list(
    CALIBRATION_TRUTH_INELIGIBLE_SOURCES
)
PRICE_DERIVED_SOURCES_SQL: str = _sql_in_list(PRICE_DERIVED_SOURCES)

# D112. SQL fragment for the lone-claim pair. On its own it is NOT a predicate a
# call site may use — the shape half is what keeps it out of multi-outcome
# markets, so use :func:`calibration_truth_eligible_sql` and let it write both
# halves together. (The drift-scan test forbids a bare interpolation of this
# name into a WHERE clause for exactly that reason.)
LONE_CLAIM_TRUTH_ELIGIBLE_SOURCES_SQL: str = _sql_in_list(
    LONE_CLAIM_TRUTH_ELIGIBLE_SOURCES
)


def calibration_truth_eligible_sql(
    *,
    source_col: str = "fo.resolution_source",
    n_outcomes_col: str | None = None,
) -> str:
    """Render the full calibration-truth eligibility predicate (D112).

    The SQL mirror of :func:`is_calibration_truth_eligible`, and the ONLY
    sanctioned way to write the lone-claim half — the source list and the shape
    test are emitted as one parenthesised unit, so a call site cannot admit the
    pair while forgetting the ``= 1`` that confines it.

    ``n_outcomes_col`` is the SQL expression holding the market's captured
    outcome count (e.g. ``mrs.n_outcomes``). Omit it and the rendered predicate
    is byte-for-byte the shape-blind allowlist the call sites carried before
    D112, so a site that has no shape join in scope keeps its exact previous
    population rather than silently widening.

    THE SHAPE TERM IS ``COALESCE``-GUARDED, AND THAT IS NOT DEFENSIVE HABIT —
    it is what makes this predicate safe to NEGATE (CAL-P1138, found by wiring
    the coverage bridge). The shape column arrives through a LEFT JOIN, so it is
    NULL for a market with no shape row. Under a bare ``n = 1`` that NULL makes
    the whole expression three-valued:

        NOT (src IN (...) OR (NULL = 1 AND src IN (...)))   ->  NOT NULL  ->  NULL

    so an ineligible-source row whose market has no shape row stops satisfying
    its own ``NOT`` and falls through to whatever rung comes next — silently
    mislabelled, in the one place (``truth_ineligible_source``) where this
    predicate is used in the negative. ``COALESCE(n, 0)`` makes the shape term
    two-valued, which leaves every POSITIVE call site byte-identical in effect
    (a ``WHERE`` treats NULL and FALSE alike) and makes the negative one
    correct. Fail-closed is preserved either way: an absent shape is not a
    lone claim.

    Returns a self-contained boolean expression, already parenthesised — safe to
    drop straight after an ``AND``, or after a ``NOT``.
    """
    allowlist = f"{source_col} IN {CALIBRATION_TRUTH_ELIGIBLE_SOURCES_SQL}"
    if n_outcomes_col is None:
        return allowlist
    return (
        "("
        + allowlist
        + f" OR (COALESCE({n_outcomes_col}, 0) = {LONE_CLAIM_N_OUTCOMES}"
        + f" AND {source_col} IN {LONE_CLAIM_TRUTH_ELIGIBLE_SOURCES_SQL}))"
    )

# SQL fragment for the AUTHORITATIVE (tier-3) set. #845 batch 2: the phases that
# write api_settlement previously guarded only `!= 'api_settlement'`, so they
# could clobber a sibling authoritative source (clob_authoritative,
# datagolf_settlement, …). Routing those guards through this set protects the
# whole tier — strictly more conservative (an UPDATE skips MORE rows, never
# resolves more), so it can only prevent a downgrade, never cause one.
AUTHORITATIVE_SOURCES_SQL: str = _sql_in_list(AUTHORITATIVE_SOURCES)

# Guess-family sources that assert a SINGLE winner in a mutually-exclusive
# market (moneyline / set-winner / head-to-head). This is GUESS_FAMILY_SOURCES
# MINUS pass3_threshold: pass3_threshold grades cumulative-threshold ladders
# ("Over 3.5 maps" AND "Over 4.5 maps"), where multiple YES outcomes are
# LEGITIMATELY co-winners — flipping one there would corrupt a correct result.
# The both-winner correction (#997) flips ONLY these when a strictly-higher
# authority sibling already won; pass3_threshold is deliberately excluded so
# legit ladders are never touched. Kept in the ladder module so the drift-scan
# test (which forbids the inline 3-tuple literal in backfill_winners.py) stays
# the single source of truth for guess-family membership.
SINGLE_WINNER_GUESS_SOURCES: tuple[str, ...] = (
    "pass2_guess",
    "binary_higher_wins",
    "multi_max_prob",
)
SINGLE_WINNER_GUESS_SOURCES_SQL: str = _sql_in_list(SINGLE_WINNER_GUESS_SOURCES)
