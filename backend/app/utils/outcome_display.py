"""Shared outcome-display rules for answer surfaces (search, typeahead, futures
detail). ONE source of truth so the surfaces can't diverge.

#993: the futures DETAIL page showed "Other 100%" while search showed the real
leader ("Cleveland Cavaliers 31%") because each surface had its OWN copy of the
placeholder/normalization/leader-pick logic (search fixed, detail not). A third
divergent copy is exactly how that recurs — so these primitives live here and
both surfaces call them.

Rules:
- placeholder filtering  — anonymized reserved slots ("Team C", "Person B", ...)
- #23 normalization      — independent candidate binaries can sum >100%
- leader-pick            — a generic "Other/Field" outcome never headlines
"""

from __future__ import annotations

import re
from decimal import Decimal
from functools import lru_cache
from math import nextafter
from typing import Any, Callable, Collection, Mapping, Sequence, TypeVar

from app.utils.futures_unsupported_price import row_carries_a_verdict
from app.utils.graded_card import rendered_percent
from app.utils.ladder_monotonicity import DEC, cumulative_outcome_ladder

_T = TypeVar("_T")
_DIVISOR_UNSET = object()
_DEFAULT_CUMULATIVE_OUTCOME_LADDER = cumulative_outcome_ladder


@lru_cache(maxsize=4096)
def _cached_cumulative_ladder_truthy(
    names: tuple[str, ...],
    question: str | None,
) -> bool:
    return (
        cumulative_outcome_ladder(
            [{"name": name} for name in names],
            dates=True,
            question=question,
        )
        is not None
    )


def _is_cumulative_ladder_outcomes(
    outcomes: Sequence[Mapping[str, Any]],
    question: str | None = None,
) -> bool:
    """Return True when ``outcomes`` form a cumulative date/value ladder (cached)."""
    names = tuple(
        o.get("name", o.get("outcome_name", o.get("label", ""))) for o in outcomes
    )
    if cumulative_outcome_ladder is _DEFAULT_CUMULATIVE_OUTCOME_LADDER:
        try:
            return _cached_cumulative_ladder_truthy(names, question)
        except TypeError:
            pass
    return (
        cumulative_outcome_ladder(
            [{"name": name} for name in names],
            dates=True,
            question=question,
        )
        is not None
    )

# Anonymized reserved-slot outcomes. "Team X" only at SINGLE letter — "Team GB"/
# "Team USA" (2+ letters) are real Olympic entrants.
#
# UX-P126/F5 (#1696 display half): `Party`, `Manager`, `Driver` and `Coach` were in
# NO placeholder regex, so 69 markets ranked an enumerated slot as their answer. The
# role list is the ONLY thing that was missing — the letter shape was already right.
#
# The letter bound is A-Z + AA-ZZ, NOT a truncated A-L. Measured in production
# 2026-08-24: the runs go the full distance and then some — Party A..Z plus AA..AF,
# Manager A..Z plus AA..AD, Coach A..T, Driver A..J. A bound that stops at L leaves
# "Coach N" and "Party X" ranking, which is the defect, not a narrower version of the
# fix. ("Coach K" is a real nickname elsewhere; here it is n=2 inside an unbroken
# Coach A..T enumeration, so it is a slot like its 19 siblings.)
_PLACEHOLDER_FAMILY_RE = re.compile(
    r"^(Player|Person|Candidate|Movie|Nominee|Party|Manager|Driver|Coach)"
    r"\s+[A-Z]{1,2}$"
)
_PLACEHOLDER_TEAM_RE = re.compile(r"^Team\s+[A-Z]$")
# Party and Leader also enumerate NUMERICALLY (measured: "Party 2".."Party 40" in one
# 40-way coalition ladder; "Leader 1".."Leader 40" on "Venezuela leader end of 2026?",
# #14561 / LIVE 147). Deliberately NOT generalized to Driver/Player: "Driver 44" is a
# real identity, whereas a numbered party/leader slot is not.
_PLACEHOLDER_NUMBERED_PARTY_RE = re.compile(r"^(?:Party|Leader)\s+\d{1,3}$")
# Legacy Polymarket garbage ("player AB", "player ABC") — case-insensitive, up to 3.
_LEGACY_PLAYER_RE = re.compile(r"^player\s+[A-Z]{1,3}$", re.IGNORECASE)
# #993 L2-43: bare 1-2 uppercase-letter opaque codes ("AR", "BF", "W") — the
# Ballon d'Or market is fully anonymized this way (real names not yet ingested,
# Lane-1 #125). ALL-CAPS required so "No"/"Yes" (mixed case) are never caught.
_BARE_CODE_RE = re.compile(r"^[A-Z]{1,2}$")

_FIELD_OUTCOME_RE = re.compile(
    r"^(other|others|the field|field|none( of the above)?|no one( else)?|"
    r"neither|any other|someone else|another|tbd)$",
    re.IGNORECASE,
)

# #1200: independent-binary overround ceiling. A field whose raw YES prices sum
# FAR past 100% is a set of INDEPENDENT candidate binaries (a Kalshi 184-way Tour
# de France GC field sums ~2.8x), NOT a coherent mutually-exclusive field — even
# when it is mis-flagged ``mutually_exclusive=True`` upstream. Above this ceiling
# the raw per-outcome YES price IS the honest win probability and must never be
# squeezed to sum ~100%. Mirrors the event_cycling concept-adapter guard so the
# raw /api/futures/{id} + search surfaces match it (gotcha #23).
_FIELD_SUM_MAX = 1.60

# #8595: Kalshi's one-cent floor. A long shot with no bid under the one-cent ask
# (bid 0 / ask 0.01) is stored at EXACTLY 0.01, and that 0.01 means "at most 1%",
# an upper bound, not a price. It is kept out of the one-winner squeeze's divisor
# (see `display_divisor_mass`). EXACTLY, not "at or below": a de-vigged sportsbook
# long shot at 0.0066 or a Polymarket leg at 0.004 (tick 0.001) is a real price.
_VENUE_FLOOR_PRICE = 0.01


def is_venue_floor_price(p) -> bool:
    """True for a leg stored at exactly the one-cent venue floor (#8595)."""
    return p is not None and abs(float(p) - _VENUE_FLOOR_PRICE) < 1e-9


def open_kalshi_yes_bid(market: Any, outcome: Any) -> Decimal | float | None:
    """Return the recorded bid for an ungraded outcome in an open Kalshi book."""
    if (
        getattr(market, "source", None) != "kalshi"
        or getattr(market, "status", None) not in {"open", "active"}
        or row_carries_a_verdict(getattr(outcome, "resolution_source", None))
        or getattr(outcome, "is_winner", None) is True
    ):
        return None
    return getattr(outcome, "current_yes_bid", None)


def mark_kalshi_ask_ceilings(
    market: Any, rows: list[dict], source_outcomes: Mapping[int, Any], *,
    stale_outcome_ids: Collection[int] = (),
) -> None:
    """Attach source-book evidence before allocating a complete field."""
    if getattr(market, "source", None) != "kalshi":
        return
    for row in rows:
        source = source_outcomes.get(row["id"])
        bid = open_kalshi_yes_bid(market, source)
        if bid is None or row["id"] in stale_outcome_ids:
            continue
        row["kalshi_no_bid"] = bid == 0
        if row["kalshi_no_bid"]:
            ask = getattr(source, "current_yes_ask", None)
            row["ask_ceiling"] = float(ask) if ask is not None and 0 < ask <= 1 else None


def fresh_kalshi_no_bid_outcome_ids(
    market: Any,
    outcomes: Sequence[Any],
    *,
    stale_outcome_ids: Collection[int] = (),
) -> set[int]:
    """Open ungraded Kalshi outcomes with a fresh zero-bid book (no share of 100%)."""
    if getattr(market, "source", None) != "kalshi":
        return set()
    stale = set(stale_outcome_ids)
    return {
        oid
        for o in outcomes
        if (oid := getattr(o, "id", None)) is not None
        and oid not in stale
        and open_kalshi_yes_bid(market, o) == 0
    }


def display_field_is_complete(
    market: Any,
    outcomes: Sequence[Any],
    *,
    withheld_ids: Collection[int],
    stale_outcome_ids: Collection[int] = (),
) -> bool:
    """Shared completeness rule for page and chart: fresh Kalshi zero-bids carry zero share."""
    if not withheld_ids:
        return True
    withheld = set(withheld_ids)
    no_bid_ids = fresh_kalshi_no_bid_outcome_ids(
        market, outcomes, stale_outcome_ids=stale_outcome_ids
    )
    return not any(
        (oid := getattr(o, "id", None)) in withheld and oid not in no_bid_ids
        for o in outcomes
    )


def mark_independent_one_cent_kalshi_bounds(detail: dict) -> None:
    """Label the fresh ask ceiling without publishing a probability (#14521)."""
    if (
        detail.get("source") != "kalshi"
        or detail.get("status") not in {"open", "active"}
        or detail.get("mutually_exclusive") is not False
    ):
        return
    for row in detail.get("outcomes") or ():
        ask = row.get("ask_ceiling")
        if (
            row.get("probability") is None
            and row.get("kalshi_no_bid")
            and row.get("last_updated")
            and not row.get("is_out")
            and ask is not None
            and 0 < ask <= _VENUE_FLOOR_PRICE
        ):
            row["probability_bound"] = "<1%"


def encode_one_cent_kalshi_bounds(
    market: Any, outcomes: list[dict], source_outcomes: Mapping[int, Any]
) -> None:
    """Keep an open no-bid ask below the existing clients' 1% display threshold."""
    if (
        getattr(market, "source", None) != "kalshi"
        or getattr(market, "status", None) not in {"open", "active"}
        or getattr(market, "mutually_exclusive", None) is not True
    ):
        return
    for row in outcomes:
        if row.get("probability") != _VENUE_FLOOR_PRICE:
            continue
        mark = row.get("source_mark") or {}
        sources = mark.get("sources") or ()
        source = source_outcomes.get(row["id"])
        marked_legacy_ask = (
            row.get("kalshi_no_bid")
            and getattr(source, "current_probability", None) is None
        )
        if not marked_legacy_ask and (
            mark.get("state") != "single" or len(sources) != 1
            or sources[0].get("key") != "kalshi"
        ):
            continue
        if (
            getattr(source, "current_yes_bid", None) == 0
            and is_venue_floor_price(getattr(source, "current_yes_ask", None))
            and (
                getattr(source, "current_probability", None) is None
                or is_venue_floor_price(getattr(source, "current_probability", None))
            )
            and not row_carries_a_verdict(getattr(source, "resolution_source", None))
        ):
            # Native reads the probability boundary. The web uses the whole
            # allocation to distinguish a bound from a genuine 1% quote.
            row["probability"] = nextafter(_VENUE_FLOOR_PRICE, 0.0)
            row["rendered_percent"] = 0


# UX-P126/F5: a field outcome at or above this DISPLAYED probability is never a real
# answer — it is an untraded midpoint or a no-bid ask (gotcha #17/#19), and it must not
# occupy a leader or top-N slot. Evaluated AFTER `normalize_display_probs` so the
# number judged is the number rendered. Deliberately high: a field that genuinely
# carries most of the probability mass (a wide-open 12-way race where "Other" is 55%)
# is INFORMATION and keeps its rank.
_FIELD_DOMINANT_MIN = 0.9


@lru_cache(maxsize=8192)
def is_placeholder_outcome_name(name: str | None) -> bool:
    """True for anonymized reserved-slot outcomes that must not display."""
    n = (name or "").strip()
    return bool(
        _PLACEHOLDER_FAMILY_RE.match(n)
        or _PLACEHOLDER_TEAM_RE.match(n)
        or _PLACEHOLDER_NUMBERED_PARTY_RE.match(n)
        or _LEGACY_PLAYER_RE.match(n)
        or _BARE_CODE_RE.match(n)
    )


@lru_cache(maxsize=8192)
def is_field_outcome(name: str | None) -> bool:
    """True for generic catch-all outcomes ("Other", "The Field", "None of the
    above") that shouldn't headline an answer even at plurality."""
    return bool(_FIELD_OUTCOME_RE.match((name or "").strip()))


def drop_incoherent_near_certain(
    items: Sequence[_T],
    prob_of: Callable[[_T], float | None],
    *,
    mutually_exclusive: bool,
    market_is_open: bool,
    is_winner_of: Callable[[_T], bool | None] | None = None,
) -> list[_T]:
    """Remove every leg of a single-winner field that is at/above the NEAR-CERTAINTY
    bar when MORE THAN ONE of them is — because then none of them is a real price.

    #4253. The rule is not a new one: ``winner_field_coherence.field_is_incoherent``
    already states it, and capture and grading already obey it. Display is the third
    site, and it never adopted it — which is verbatim the drift this module and that
    one both exist to prevent. The bar and the predicate are IMPORTED, never
    re-derived here, so the three sites cannot disagree about what the defect is.

    NAME-BLIND, and that is the whole difference from
    :func:`drop_dominant_field_outcomes`. That guard is gated on
    ``is_field_outcome(name)``, so it only ever removes a row *called* "Other" or
    "The Field". Measured live 2026-09-09, the rows doing the damage carry perfectly
    real names and walk straight through it:

    * ``/api/futures/12764689`` (*Dancing with the Stars*) — ``Contestant 22 1.0 ·
      Contestant 16 1.0 · Contestant 33 1.0 · Contestant 43 1.0 · Contestant 45 1.0``
    * ``/api/futures/114045`` (*Lead Bank in SpaceX's IPO?*) — ``Goldman Sachs 1.0``
      heading four more banks at 1.0
    * ``/api/futures/113419`` (*Next CEO of Apple?*) — ``John Ternus 1.0``

    Five different candidates, each certain to win the same single-winner prize.

    APPLY THIS TO THE WHOLE FIELD, BEFORE THE SORT AND THE ``[:N]`` SLICE. Both
    failure modes below were measured on the specimens above, and each on its own is
    enough to make a post-slice call do nothing at all:

    * **It under-detects.** ``113419`` holds 22 outcomes of which 19 are frozen at
      1.0, but only ONE survives into the displayed four — so a slice-local count
      sees a single near-certain leg, which is exactly what an honest settled market
      looks like, and the predicate correctly declines to fire.
    * **It self-cancels.** ``12764689`` sorts 50 junk 1.0s above its 2 real legs, so
      every row in the ``[:5]`` slice is junk; dropping them all would empty the
      list, ``NEVER EMPTIES`` returns the input unchanged, and the reader still sees
      five contestants at 100%.

    Judging the RAW price rather than the rendered one is deliberate, and is the
    opposite placement from ``_FIELD_DOMINANT_MIN`` (which is documented as judging
    the number rendered). These legs are why the rendered number is wrong:
    :func:`normalize_display_probs` bails out above ``_FIELD_SUM_MAX`` (#1200), and a
    run of frozen 1.0s pushes the sum there by itself — 12764689's field sums past
    50 — so the whole market renders raw and there is no "rendered" number to judge
    that the junk has not already corrupted. Removing them first is what lets the
    #23 squeeze see a coherent field again, the same reasoning #1201 applies to a run
    of untraded 0.5 midpoints.

    NEVER EMPTIES, matching :func:`drop_dominant_field_outcomes` and
    :func:`display_rank_order`: if every leg is near-certain the input is returned
    unchanged, because an honest-empty decision belongs to the surface and a silent
    zero-outcome card is a worse artifact than a labelled one. Seven markets (100
    rows) are wholly frozen and stay wholly frozen under this rule; they need the
    ingest half, not the display half.

    Non-mutually-exclusive families are never judged, for the reason gotcha #23 and
    #199 give: golf make-cut / top-N legs are simultaneously true and several of them
    are legitimately near-certain at once. The one card on `/api/feed` 2026-09-09
    holding two legs at 0.95 is *Pylon: First Week Pure Album Sales* — ``Above 5K`` /
    ``Above 12K`` / ``Above 20K``, a nested threshold ladder that is flagged
    ``mutually_exclusive = false`` and is correctly refused here.

    TWO EXEMPTIONS, both measured, both load-bearing:

    * **A CROWNED LEG IS NEVER DROPPED.** ``is_winner`` is a settlement, not a quote
      — the same reason ``_retire_unpriced_legs`` (#4000) refuses to touch one. 397
      resolved Polymarket markets and 239 resolved Kalshi markets hold a crowned
      winner at >= 0.95 *beside* another near-certain leg and still have survivors
      below the bar, so a rule without this exemption would delete the actual result
      from every one of them and leave the losers on the page. That is the standing
      "settled means settled" ruling broken by a display helper.
    * **OPEN MARKETS ONLY.** A resolved market that shows several 1.0s and never got
      a winner stamped is the #1527 GRADING defect, which belongs to the grader that
      owns ``winners_are_incoherent`` — not to a display drop that would paper over
      it. 131 resolved markets are in that state and are deliberately left alone.

    Note the asymmetry: a crowned leg still COUNTS toward incoherence detection (one
    real winner plus four frozen 1.0s is exactly the field this is for) but is exempt
    from removal. Detection and suppression are different questions.
    """
    from app.utils.winner_field_coherence import NEAR_CERTAIN_PROB, field_is_incoherent

    kept_all = list(items)
    if not market_is_open:
        return kept_all
    if not field_is_incoherent(
        (prob_of(i) for i in kept_all), mutually_exclusive=mutually_exclusive
    ):
        return kept_all

    def _drop(i: _T) -> bool:
        p = prob_of(i)
        if p is None or float(p) < NEAR_CERTAIN_PROB:
            return False
        return not (is_winner_of(i) if is_winner_of is not None else False)

    kept = [i for i in kept_all if not _drop(i)]
    return kept if kept else kept_all


def is_unbacked_leg(external_id: str | None) -> bool:
    """A leg carrying no venue id at all. Decidable from the row, no lookup. #6524."""
    return not (external_id or "").strip()


def drop_unbacked_legs(
    items: Sequence[_T],
    external_id_of: Callable[[_T], str | None],
    *,
    market_is_open: bool,
    is_winner_of: Callable[[_T], bool | None] | None = None,
) -> list[_T]:
    """Remove every leg of an OPEN board that carries no venue id — because a row
    with nothing to dereference at the venue is not a quote.

    #6524. Split out of #6508 by the desk ("a row with no venue id at all is a
    different defect with a different owner") and it is the harder half: #6508's
    repair suppresses a leg the venue has already CLOSED, and on both of the
    boards that issue names it is the *priced* sibling that is closed — so
    applying it alone leaves a lone unbacked row reading 100%.

    PRICE IS NOT THE PREDICATE, and that is the whole difference from
    :func:`drop_incoherent_near_certain`, which is the natural owner of these rows
    and is inert on every one of them — **disarmed by a scope field, not by its
    predicate**. Measured on the whole open population 2026-09-16: all six boards
    holding an unbacked leg are ``mutually_exclusive = false``, because they are
    cumulative "by DATE?" ladders where several legs near 1.0 are legitimately
    simultaneous, and #199 correctly refuses to judge a non-ME family. The sibling
    also needs TWO near-certain legs before it fires, and the defect here is ONE
    fabricated certainty sitting in an otherwise ordinary field:

    * ``/api/futures/113545`` (*Will Russia enter Borova by…?*) — ``May 31 1.0``
      above ``September 30 0.08``, and a SECOND, id-anchored ``May 31`` at 0.02.
    * ``/api/futures/114237`` (*New "Stranger Things" episode released by…?*) —
      ``May 31 1.0`` above eleven legs priced 0.03 and below.
    * ``/api/futures/3821229`` (*GPT-5.5 released by…?*) — ``April 8 1.0`` at
      **rank 1**, so this one leads the card.

    A reader is told a war advance and a TV release are certain, at the strongest
    confidence the product can express, on the strength of no market at all.

    THE ROW REFUTES ITSELF AND NEEDS NO GROUND TRUTH. Polymarket's writer sets
    ``external_id = market.condition_id`` and the upsert keys on
    ``(market_id, external_id)``, so a row whose id is ``''`` can never be matched
    by a later pass: it is frozen at whatever minted it (four of the six have not
    moved since April). #4000's ``_retire_unpriced_legs`` cannot reach it either —
    that works off the condition ids the venue SERVED, and there is no id to serve.
    Nor can the poll's own orphan cleanup, which tests ``external_id.is_(None)``
    while every one of these is the empty string.

    Measured population, whole table, no sampling: **152 rows, every one
    Polymarket, every one priced at exactly 1.000000 over a maximum-spread
    (``bid 0.0000 / ask 1.0000``) book** — the reserved-slot signature
    ``_is_placeholder_outcome`` already rejects at ingest. No other source has a
    blank outcome id at all. The price and the dead book are stated here because
    the next reader deserves the coincidence, NOT because the rule reads them: the
    id is the structural fact, the 1.0 is the symptom, and a rule keyed on the
    symptom would let through the first unbacked leg that happens to price at 0.4.

    THREE EXEMPTIONS, the same three as the sibling, and the middle one is the one
    that would do damage:

    * **A CROWNED LEG IS NEVER DROPPED.** ``is_winner`` is a settlement, not a
      quote — the same reason ``_retire_unpriced_legs`` refuses to touch one.
      **139 of the 146 resolved unbacked rows are crowned**, so a rule without this
      exemption deletes the displayed result from 139 settled boards and leaves the
      losers on the page: "settled means settled", broken by a display helper.
    * **OPEN MARKETS ONLY.** Those 146 resolved rows are a GRADING question — a
      fabricated 1.0 stamped a winner — and belong to whoever owns that, not to a
      display drop that would paper over it.
    * **NEVER EMPTIES**, matching :func:`drop_incoherent_near_certain` and
      :func:`drop_dominant_field_outcomes`: an honest-empty decision belongs to the
      surface. It does not fire today — all six boards keep between 3 and 13 backed
      legs — and the test pins that the surface is still a surface, because a rule
      that REMOVES passes every refusal assertion on an empty list.

    REMOVING A LEG CANNOT MOVE ANY OTHER PRINTED NUMBER, measured rather than
    assumed. All six boards are non-ME, so :func:`normalize_display_probs` returns
    early and serves raw prices; and even on an ME board the #23 squeeze only fires
    ABOVE a field sum of 105%, which dropping a leg can only move away from. So
    this cannot squeeze a 0.08 longshot up into a false contender — the failure
    mode that would make the repair worse than the defect.

    Returns a new list; the input is never mutated.
    """
    kept_all = list(items)
    if not market_is_open:
        return kept_all

    def _drop(i: _T) -> bool:
        if not is_unbacked_leg(external_id_of(i)):
            return False
        return not (is_winner_of(i) if is_winner_of is not None else False)

    kept = [i for i in kept_all if not _drop(i)]
    return kept if kept else kept_all


def display_divisor_mass(probs) -> float:
    """Priced field mass, including overflow but excluding one-cent bounds (#8595)."""

    return sum(float(p) for p in probs if p is not None and not is_venue_floor_price(p))


def _field_has_result(outcomes: list[dict]) -> bool:
    return any(
        o.get("is_winner") is True
        and o.get("resolution_source") not in (None, "ungradeable_result")
        for o in outcomes
    )


def _eligible_field_values(
    outcomes: list[dict],
    key: str = "probability",
    mutually_exclusive: bool | None = True,
    *,
    field_complete: bool = True,
    question: str | None = None,
) -> tuple[list, float] | None:
    """Validate field eligibility and return ``(priced_values, raw_mass)`` or ``None``."""
    import math

    if _field_has_result(outcomes):
        return None  # a declared result is no longer an uncertain distribution
    if mutually_exclusive is False or not field_complete or len(outcomes) < 2:
        return None
    if _is_cumulative_ladder_outcomes(outcomes, question=question):
        return None
    values = [o.get(key) for o in outcomes if not o.get("kalshi_no_bid")]
    if len(values) < 2:
        return None
    if any(
        p is None or not math.isfinite(float(p)) or not 0 <= float(p) <= 1
        for p in values
    ):
        return None
    return values, math.fsum(float(p) for p in values)


def is_over_field_sum_cap(
    outcomes: list[dict],
    key: str = "probability",
    mutually_exclusive: bool | None = True,
    *,
    field_complete: bool = True,
    question: str | None = None,
) -> bool:
    """Return True when a one-winner field exceeds ``_FIELD_SUM_MAX`` (160%, #14043)."""
    eligible = _eligible_field_values(
        outcomes,
        key,
        mutually_exclusive,
        field_complete=field_complete,
        question=question,
    )
    if eligible is None:
        return False
    _, raw_mass = eligible
    return raw_mass > _FIELD_SUM_MAX


def board_display_divisor(
    market: Any,
    outcomes: Sequence[Any],
    *,
    withheld_ids: Collection[int],
    stale_outcome_ids: Collection[int] = (),
    no_bid_ids: Collection[int] = (),
) -> float | None:
    """Return the current board's ``display_probability_divisor``, or ``None`` if raw."""
    del no_bid_ids  # derived uniformly through mark_kalshi_ask_ceilings
    field_complete = display_field_is_complete(
        market,
        outcomes,
        withheld_ids=withheld_ids,
        stale_outcome_ids=stale_outcome_ids,
    )
    withheld = set(withheld_ids)
    rows: list[dict] = []
    source_by_id: dict[int, Any] = {}
    for o in outcomes:
        oid = getattr(o, "id", None)
        if oid is None:
            continue
        source_by_id[oid] = o
        prob = None if oid in withheld else getattr(o, "current_probability", None)
        rows.append(
            {
                "id": oid,
                "name": getattr(o, "name", "") or "",
                "probability": float(prob) if prob is not None else None,
                "is_winner": getattr(o, "is_winner", None),
                "resolution_source": getattr(o, "resolution_source", None),
            }
        )
    mark_kalshi_ask_ceilings(
        market,
        rows,
        source_by_id,
        stale_outcome_ids=stale_outcome_ids,
    )
    return display_probability_divisor(
        rows,
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        field_complete=field_complete,
        question=getattr(market, "name", None),
    )


def board_uses_scaled_display(
    market: Any,
    outcomes: Sequence[Any],
    *,
    withheld_ids: Collection[int],
    stale_outcome_ids: Collection[int] = (),
    no_bid_ids: Collection[int] = (),
) -> bool:
    """Return True when the market's current displayed board is scaled via ``normalize_display_probs``."""
    return (
        board_display_divisor(
            market,
            outcomes,
            withheld_ids=withheld_ids,
            stale_outcome_ids=stale_outcome_ids,
            no_bid_ids=no_bid_ids,
        )
        is not None
    )


def _finite_priced_rows(outcomes: list[dict], key: str = "probability") -> list[dict]:
    """Return non-no-bid rows whose ``key`` is a finite probability in ``[0, 1]``."""
    import math

    return [
        o
        for o in outcomes
        if not o.get("kalshi_no_bid")
        and o.get(key) is not None
        and math.isfinite(float(o.get(key)))
        and 0 <= float(o.get(key)) <= 1
    ]


def _divisor_from_values(
    values: Sequence[Any],
    *,
    total_count: int,
    raw_mass: float,
    mutually_exclusive: bool | None,
    book_backed: bool,
    floor_mass: float | None = None,
    any_floor: bool | None = None,
) -> float | None:
    """Compute normalization divisor from already-validated priced field values."""
    if mutually_exclusive and book_backed:
        has_no_bid = len(values) < total_count
        if raw_mass > _FIELD_SUM_MAX or (has_no_bid and raw_mass < 1):
            return None
        return raw_mass or None
    mass = (
        raw_mass
        if mutually_exclusive is None
        else (floor_mass if floor_mass is not None else display_divisor_mass(values))
    )
    if mutually_exclusive and raw_mass > _FIELD_SUM_MAX:
        return None
    has_floor = any_floor if any_floor is not None else any(is_venue_floor_price(p) for p in values)
    if mutually_exclusive and mass < 1 and has_floor:
        return None
    threshold = 1.01 if sum(bool(p) for p in values[:3]) == 2 else 1.05
    if mutually_exclusive is None and not threshold < mass <= 2:
        return None
    return mass or None


def display_probability_divisor(
    outcomes: list[dict],
    key: str = "probability",
    mutually_exclusive: bool = True,
    *,
    field_complete: bool = True,
    question: str | None = None,
    cap_over_100: bool = True,
) -> float | None:
    """One venue-blind served-number rule; never turn unknown mass into zero.

    Alex's clarification: normalize a healthy, complete one-winner field to
    100%, using the full field before slicing a preview. A recorded Kalshi
    zero bid gives the ask no share. A field with a no-bid row can only scale
    down, and an unpriced row without book evidence keeps the field incomplete.
    A raw sum above 160% refuses conversion without identifying a stale leg.
    Legacy one-cent upper bounds retain their existing exclusion.
    A cumulative ladder is refused even if its stored exclusivity flag is wrong.
    """
    eligible = _eligible_field_values(
        outcomes,
        key,
        mutually_exclusive,
        field_complete=field_complete,
        question=question,
    )
    if eligible is None:
        import math

        if (
            cap_over_100
            and mutually_exclusive is True
            and not _field_has_result(outcomes)
            and not _is_cumulative_ladder_outcomes(outcomes, question=question)
        ):
            over_rows = _finite_priced_rows(outcomes, key)
            if len(over_rows) >= 2:
                over_mass = math.fsum(float(o.get(key)) for o in over_rows)
                if 1.0 < over_mass <= _FIELD_SUM_MAX:
                    return over_mass
        return None
    values, raw_mass = eligible
    book_backed = any("kalshi_no_bid" in row for row in outcomes)
    return _divisor_from_values(
        values,
        total_count=len(outcomes),
        raw_mass=raw_mass,
        mutually_exclusive=mutually_exclusive,
        book_backed=book_backed,
    )


def _allocate_whole_percents(
    priced_rows: list[dict],
    exact: list[float],
    floors: list[bool],
    target_total: int,
    *,
    prefer_larger_on_tie: bool = False,
) -> list[int]:
    """Allocate whole percentages by largest remainder up to ``target_total``."""
    import math

    whole = [math.floor(p + 1e-10) for p in exact]
    order = sorted(
        (i for i in range(len(priced_rows)) if not floors[i]),
        key=lambda i: (
            -round(exact[i] - whole[i], 10),
            -round(exact[i], 10) if prefer_larger_on_tie else 0.0,
            str(
                priced_rows[i].get(
                    "name",
                    priced_rows[i].get("outcome_name", priced_rows[i].get("label", "")),
                )
            ).casefold(),
            str(priced_rows[i].get("id", "")),
        ),
    )
    extra = max(0, target_total - sum(whole))
    for i in order[:extra]:
        whole[i] += 1
    return whole


def normalize_display_probs(
    outcomes: list[dict],
    key: str = "probability",
    mutually_exclusive: bool = True,
    *,
    field_complete: bool = True,
    question: str | None = None,
    allocate_whole: bool = True,
    cap_over_100: bool = True,
    precomputed_divisor: Any = _DIVISOR_UNSET,
) -> bool:
    """Serve a one-winner distribution and its whole percentages (#11995).

    Keep the precise normalized probability for charts/decimal displays. Allocate
    whole percentages over the full field by largest remainder, with stable
    magnitude/name/id ties, so clients do not round a preview into a different
    distribution. When an open book-backed one-winner field stays unscaled
    because no-bid ceilings keep supported mass below 100%, allocate whole
    percents to ``floor(raw_mass * 100)`` without scaling probabilities.
    Unknown/withheld prices and non-exclusive or cumulative sets stay raw.
    Return whether prices were scaled, for raw-history comparison suppression;
    the one-ULP encoding of an open bound is not a different historical basis.
    """
    import math

    if mutually_exclusive is not True or _field_has_result(outcomes):
        return False
    shrunk = False
    # Existing untraded midpoint refusal; this is membership cleanup, not vig.
    if mutually_exclusive:
        halves = sum(o.get(key) == 0.5 for o in outcomes)
        if halves >= 10 and sum(o.get(key) or 0 for o in outcomes) > 3:
            kept = [o for o in outcomes if o.get(key) != 0.5]
            if kept:
                outcomes[:] = kept
                shrunk = True
    if precomputed_divisor is not _DIVISOR_UNSET and not shrunk:
        divisor = precomputed_divisor
    else:
        divisor = display_probability_divisor(
            outcomes,
            key,
            mutually_exclusive,
            field_complete=field_complete,
            question=question,
            cap_over_100=cap_over_100,
        )
    priced_rows = [o for o in outcomes if not o.get("kalshi_no_bid")]
    before = [o.get(key) for o in priced_rows]
    book_backed = any("kalshi_no_bid" in row for row in outcomes)
    if divisor is None:
        has_no_bid = len(priced_rows) < len(outcomes)
        if (
            not field_complete
            or len(outcomes) < 2
            or not book_backed
            or not has_no_bid
            or len(priced_rows) < 2
            or _is_cumulative_ladder_outcomes(outcomes, question=question)
            or any(
                p is None or not math.isfinite(float(p)) or not 0 <= float(p) <= 1
                for p in before
            )
            or any(
                "kalshi_no_bid" not in row and is_venue_floor_price(row.get(key))
                for row in priced_rows
            )
        ):
            return False
        raw_mass = math.fsum(float(p) for p in before)
        if not 0 < raw_mass < 1:
            return False
        if not allocate_whole:
            return False
        exact = [float(p) * 100 for p in before]
        target_total = math.floor(raw_mass * 100 + 1e-10)
        whole = _allocate_whole_percents(
            priced_rows,
            exact,
            [False] * len(priced_rows),
            target_total,
            prefer_larger_on_tie=True,
        )
        for o, percent in zip(priced_rows, whole):
            o["rendered_percent"] = percent
        return False
    priced_rows = _finite_priced_rows(priced_rows, key)
    before = [o.get(key) for o in priced_rows]
    floors = [not book_backed and is_venue_floor_price(p) for p in before]
    normalized = [round(float(p) / divisor, 8) for p in before]
    scaled = any(
        (_VENUE_FLOOR_PRICE if floor else p) != value
        for p, floor, value in zip(before, floors, normalized)
    )
    if not allocate_whole:
        for o, value, floor in zip(priced_rows, normalized, floors):
            o[key] = min(value, math.nextafter(_VENUE_FLOOR_PRICE, 0.0)) if floor else value
        return scaled
    exact = [0.0 if floor else float(p) / divisor * 100 for p, floor in zip(before, floors)]
    whole = _allocate_whole_percents(priced_rows, exact, floors, 100)
    for o, value, floor, percent in zip(priced_rows, normalized, floors, whole):
        o[key] = min(value, math.nextafter(_VENUE_FLOOR_PRICE, 0.0)) if floor else value
        o["rendered_percent"] = percent
    return scaled


def scale_consensus_point(
    consensus: Mapping[int, float],
    *,
    no_bid_only_keys: Sequence[int] = (),
    kalshi_no_bid_map: Mapping[int, bool] | None = None,
    mutually_exclusive: bool = True,
    field_complete: bool = True,
    is_ladder_fn: Callable[[Sequence[int]], bool],
    omit_over_sum_cap: bool = False,
    incomplete_board_divisor: float | None = None,
) -> dict[int, float] | None:
    """Fast scalar equivalent of ``normalize_display_probs`` + ``is_over_field_sum_cap`` for history ticks.

    Returns ``None`` when ``omit_over_sum_cap`` refuses the tick.
    """
    import math

    kb_map = kalshi_no_bid_map or {}
    if mutually_exclusive is not True:
        if omit_over_sum_cap and mutually_exclusive is None and field_complete:
            total_non_exclusive = len(consensus) + len(no_bid_only_keys)
            if total_non_exclusive >= 2:
                priced_vals: list[float] = []
                valid_non_excl = True
                for key, val in consensus.items():
                    if kb_map.get(key):
                        continue
                    if val is None:
                        valid_non_excl = False
                        break
                    fv = float(val)
                    if not math.isfinite(fv) or not 0 <= fv <= 1:
                        valid_non_excl = False
                        break
                    priced_vals.append(fv)
                if valid_non_excl and len(priced_vals) >= 2:
                    active_non_excl = list(consensus.keys())
                    if no_bid_only_keys:
                        active_non_excl.extend(no_bid_only_keys)
                    if not is_ladder_fn(active_non_excl) and math.fsum(priced_vals) > _FIELD_SUM_MAX:
                        return None
        scale_incomplete = (
            not field_complete
            and incomplete_board_divisor is not None
            and incomplete_board_divisor > 1.0
        )
        return {
            key: (
                round(val / incomplete_board_divisor, 8)
                if scale_incomplete
                else val
            )
            for key, val in consensus.items()
            if val is not None and not kb_map.get(key)
        }

    items: list[tuple[int, float]] = list(consensus.items())
    if len(items) >= 10:
        halves = sum(v == 0.5 for _, v in items)
        if halves >= 10 and sum(v or 0 for _, v in items) > 3:
            kept = [(k, v) for k, v in items if v != 0.5]
            has_unpriced_other = bool(
                no_bid_only_keys and any(k not in consensus for k in no_bid_only_keys)
            )
            if kept or has_unpriced_other:
                items = kept

    # Decide book-backed AFTER stripping the 0.5 run so flags only inside
    # the stripped run do not turn a non-book field book-backed (#15768).
    remaining_has_kb = any(k in kb_map for k, _ in items) if kb_map else False
    if remaining_has_kb or no_bid_only_keys:
        book_backed = True
        priced_items = [(k, v) for k, v in items if not kb_map.get(k)]
        active_keys = [k for k, _ in items]
        if no_bid_only_keys:
            active_keys.extend(no_bid_only_keys)
        total_count = len(items) + len(no_bid_only_keys)
    else:
        book_backed = False
        priced_items = items
        active_keys = [k for k, _ in items]
        total_count = len(items)

    divisor: float | None = None
    if field_complete and total_count >= 2 and len(priced_items) >= 2:
        fvals: list[float] = []
        floor_sum = 0.0
        any_floor = False
        valid_vals = True
        for _, val in priced_items:
            if val is None:
                valid_vals = False
                break
            fv = float(val)
            if not math.isfinite(fv) or not 0 <= fv <= 1:
                valid_vals = False
                break
            fvals.append(fv)
            if not book_backed:
                if abs(fv - _VENUE_FLOOR_PRICE) < 1e-9:
                    any_floor = True
                else:
                    floor_sum += fv
        if valid_vals and not is_ladder_fn(active_keys):
            raw_mass = math.fsum(fvals)
            if omit_over_sum_cap and raw_mass > _FIELD_SUM_MAX:
                return None
            if book_backed:
                divisor = _divisor_from_values(
                    fvals,
                    total_count=total_count,
                    raw_mass=raw_mass,
                    mutually_exclusive=True,
                    book_backed=True,
                )
            else:
                divisor = _divisor_from_values(
                    fvals,
                    total_count=total_count,
                    raw_mass=raw_mass,
                    mutually_exclusive=True,
                    book_backed=False,
                    floor_mass=floor_sum,
                    any_floor=any_floor,
                )

    scale_incomplete = (
        not field_complete
        and incomplete_board_divisor is not None
        and incomplete_board_divisor > 1.0
    )
    out: dict[int, float] = {}
    if divisor is not None:
        floor_cap = nextafter(_VENUE_FLOOR_PRICE, 0.0)
        if book_backed:
            for (key, _), fv in zip(priced_items, fvals):
                scaled_val = round(fv / divisor, 8)
                out[key] = (
                    round(scaled_val / incomplete_board_divisor, 8)
                    if scale_incomplete
                    else scaled_val
                )
        else:
            for (key, _), fv in zip(priced_items, fvals):
                scaled_val = round(fv / divisor, 8)
                if abs(fv - _VENUE_FLOOR_PRICE) < 1e-9:
                    scaled_val = min(scaled_val, floor_cap)
                out[key] = (
                    round(scaled_val / incomplete_board_divisor, 8)
                    if scale_incomplete
                    else scaled_val
                )
    else:
        for key, val in priced_items:
            if val is None:
                continue
            out[key] = (
                round(val / incomplete_board_divisor, 8)
                if scale_incomplete
                else val
            )
    return out


def leader_pick_order(
    outcomes: list[dict],
    name_key: str = "name",
    prob_key: str = "probability",
    *,
    is_winner_of: Callable[[dict], bool | None] | None = None,
) -> list[dict]:
    """If a generic Field/Other outcome sorts first (holds plurality), demote it
    below the top NAMED outcome so the answer leads with a real name — the field's
    share stays visible in the list. In place; returns the list.

    UX-P126/F5: a one-slot demotion is not enough when the field outcome is priced
    at a DOMINANT ``>= _FIELD_DOMINANT_MIN``. Measured live 2026-08-24 on
    ``/api/futures/16631690`` ("2027 Pro Football Draft: 1st Overall Pick"): a real
    leader (Byrum Brown, 47.5%) headlined correctly, and "Other" at 100% sat one slot
    below it at served position 2 — inside every top-N the card renders. A field
    outcome at ~100% is an untraded/no-bid artifact, never a real answer, so it goes
    to the END of the list rather than one rung down.

    ``is_winner_of`` (#6110): a GRADED winner is neither demoted nor stepped over.
    BOTH clauses have to honour it or the carve-out is half a fix — the second one
    ("a field row must not headline") would quietly reinstate the first by pushing
    a settled champion below a rider who lost. On a finished race the field row IS
    the answer, and "Other · Won" leading the list is the venue's own verdict, not
    a plurality artifact.
    """
    demote_dominant_field(
        outcomes, name_key=name_key, prob_key=prob_key, is_winner_of=is_winner_of
    )
    if (
        outcomes
        and is_field_outcome(outcomes[0].get(name_key, ""))
        and not (is_winner_of(outcomes[0]) if is_winner_of else False)
    ):
        named_idx = next(
            (
                i
                for i, o in enumerate(outcomes)
                if not is_field_outcome(o.get(name_key, ""))
            ),
            None,
        )
        if named_idx is not None:
            outcomes.insert(0, outcomes.pop(named_idx))
    return outcomes


def prefer_in_doubt_leader(
    outcomes: list[dict],
    name_key: str = "name",
    prob_key: str = "probability",
    *,
    market_is_open: bool = True,
    mutually_exclusive: bool = False,
    is_graded_of: Callable[[dict], bool] | None = None,
) -> list[dict]:
    """Reorder an open browse card's outcomes so an in-doubt option leads when one exists.

    On an open multi-winner or ladder market holding reached/graded steps
    (``is_winner=True`` / ``api_settlement``) or rungs that already round to
    100% (``>= 0.995``), keep already-decided options behind options still in
    doubt, preserving relative order inside each bucket. On one-winner
    (``mutually_exclusive=True``) or non-open markets, or when every priced
    option is already decided, leave the order unchanged (in a one-winner field,
    a graded winner or 100% option means nothing else is in doubt).
    """
    if not market_is_open or mutually_exclusive or not outcomes:
        return list(outcomes)

    in_doubt: list[dict] = []
    decided: list[dict] = []
    zero_or_unpriced: list[dict] = []

    for row in outcomes:
        prob = row.get(prob_key)
        graded = bool(is_graded_of(row)) if is_graded_of is not None else False
        if prob is None or float(prob) <= 0.0:
            zero_or_unpriced.append(row)
            continue
        p = float(prob)
        pct = rendered_percent(p)
        row_decided = graded or (pct is not None and pct >= 100)
        if row_decided:
            decided.append(row)
        else:
            in_doubt.append(row)

    if in_doubt:
        leader_pick_order(in_doubt, name_key=name_key, prob_key=prob_key)
    return in_doubt + decided + zero_or_unpriced


def assign_display_ranks(
    outcomes: list[dict],
    rank_key: str = "rank",
    prob_key: str = "probability",
) -> int:
    """#2556: number the badges in the order the READER sees the rows. In place;
    returns how many badges moved (for a test or a probe — no caller serves it).

    ``rank`` is a STORED column (``futures_outcomes.rank``) written by fourteen
    sites across three ingest modules, and nothing keeps it a permutation of the
    board in price order:

      - ``_poll_futures_odds`` numbers THIS POLL'S RESPONSE (``enumerate(..., 1)``
        over ``outcome_odds``), so an outcome missing from one response keeps the
        number an earlier pass gave it over a different subset;
      - ``futures_price_refresh`` writes ``current_probability`` and never touches
        ``rank`` at all, so it moves a price out from under a number that stays;
      - the stale-zeroing branch sets a vanished leg to 0.0 and deliberately leaves
        its rank, so a settled-NO rung sits at 0.0 still wearing badge 5.

    The reader meets the result as a numbered list that cannot count: production
    2026-09-16, ``/api/futures/40533`` served 11 inverted adjacent pairs of 31 and
    ``/api/futures/113486`` served **badge 1 twice on five rows**.

    ⚠️ THE ORDER THE READER SEES IS NOT THE ARRAY ORDER, AND THAT IS THE WHOLE
    REASON THIS IS A SORT AND NOT AN ``enumerate``. ``_format_market_detail``
    serves outcomes in raw ``current_probability`` order and nulls a withheld price
    IN PLACE without re-sorting (its own ``reader_leader`` comment says so). The
    client then applies a stable sort on ``probability ?? 0`` descending
    (``sortFuturesOutcomes``, the page default), so a withheld row sinks to the
    bottom of the page while sitting mid-array on the wire. Numbering the array
    would fix the boards with no withheld price and leave the badge disagreeing
    with the page on exactly the rows #2556's last specimen is about.

    So this MIRRORS the client comparator instead: a stable sort on
    ``probability or 0``, descending. Stability is load-bearing in both languages
    and the two agree — Python's ``sorted(reverse=True)`` and JS's stable
    ``Array.sort`` with a negated comparator both keep the input order among equal
    keys — so tied rows are numbered in the order the page stacks them, which is
    what "deterministic tie handling" has to mean here. A tie-break of our own
    (id, name) would be deterministic and WRONG: it would renumber tied rows in an
    order the page does not render them in, which is this defect again.

    Not scoped to open markets, because it does not need to be: a settled board
    draws no badge at all (``OutcomeRow.printsRank = !isResolved``, #6325), and
    #6325's "do not renumber the settled rows by display position" is an argument
    about asserting a FINISH order nobody graded. On an open board the display
    position IS the price order, so numbering it asserts nothing new.

    ``rank_change_24h`` is deliberately untouched. It is a different column with a
    different writer (``old_rank - new_rank``, per poll), so it is neither repaired
    nor falsified by this — and blanking an arrow whose row's badge moved would
    have removed 23 of the 30 arrows live on #2556's six specimen boards on the
    strength of a coherence the reader cannot see.
    """
    moved = 0
    for position, outcome in enumerate(
        sorted(outcomes, key=lambda o: o.get(prob_key) or 0, reverse=True), 1
    ):
        if outcome.get(rank_key) != position:
            moved += 1
        outcome[rank_key] = position
    return moved


def demote_dominant_field(
    outcomes: list[dict],
    name_key: str = "name",
    prob_key: str = "probability",
    *,
    is_winner_of: Callable[[dict], bool | None] | None = None,
) -> list[dict]:
    """Move every field outcome priced ``>= _FIELD_DOMINANT_MIN`` to the END, in
    place. Dict-shaped wrapper over :func:`display_rank_order`, including its
    ``is_winner_of`` carve-out (#6110)."""
    outcomes[:] = display_rank_order(
        outcomes,
        lambda o: o.get(name_key, ""),
        lambda o: o.get(prob_key),
        drop_placeholders=False,
        is_winner_of=is_winner_of,
    )
    return outcomes


def drop_dominant_field_outcomes(
    items: Sequence[_T],
    name_of: Callable[[_T], str | None],
    prob_of: Callable[[_T], float | None],
    *,
    is_winner_of: Callable[[_T], bool | None] | None = None,
) -> list[_T]:
    """Remove field outcomes priced ``>= _FIELD_DOMINANT_MIN`` from a list that is
    about to be SLICED and SCALED into a card.

    UX-P163. :func:`display_rank_order` DEMOTES such a row to the end rather than
    deleting it, deliberately — "the field's share stays visible" is asserted by
    ``test_other_at_100_leaves_the_top_n`` and must not change. But demotion only
    keeps the row out of a top-N slot while the list is LONGER than N, and a card
    slices ``[:3]`` off a list the placeholder filter has already shortened. On
    ``/api/feed`` 2026-08-29, market 112903 ("Which party will win the House in
    2026?") reached this point as exactly three rows — ``Democratic Party 0.855``,
    ``Republican Party 0.145``, and a demoted ``Other 1.0`` — so "the end" was still
    inside the card, and this module's own stated rule ("must not occupy a leader or
    top-N slot") was not achieved by ordering alone.

    Worse than the wasted row: that ``Other`` is a no-bid ask (measured bid
    ``0.0000`` / ask ``1.0000``, gotcha #17/#19), and its 1.0 was still counted in
    ``_feed_display_scale``'s divisor. The three surviving rows summed to exactly
    2.0 — the inclusive top of the normalization band — so EVERY number the card
    printed was halved, and Discover rendered ``Democratic Party 43%`` against a
    book price of 85.5% that the market page was showing at the same moment.
    Removing the row that is "never a real answer" from the card is what makes the
    divisor honest; the halving is a symptom of counting it, not a separate bug.

    NEVER EMPTIES, for the same reason :func:`display_rank_order` does not: if every
    item is a dominant field outcome the input is returned unchanged, because an
    honest-empty decision belongs to the surface and a silent zero-outcome card is a
    worse artifact than a labelled one.

    🔴 A SETTLED WINNER IS NOT A NO-BID ASK (#6110, measured on production
    2026-09-15). Every justification above is about a market that is still BEING
    MADE: "Other 1.0" is an ask nobody is bidding against (gotcha #17/#19), so it
    is not an answer and it poisons the divisor. Once the venue settles the field,
    the same row is the RESULT — and on `/futures/58675941` (Vuelta a España 2026)
    this rule deleted it. The repaired data was correct in the database (31 legs,
    one winner, ``Other`` at 1.0, ``resolution_source='api_settlement'``) and the
    payload served **30 outcomes and no winner at all**, so a finished Grand Tour
    still showed thirty riders who lost and nobody who won.

    Pass ``is_winner_of`` and a row the caller vouches for as GRADED is kept.
    Optional and defaulting to ``None`` so no existing call site changes
    behaviour; the sibling :func:`drop_incoherent_near_certain` takes the same
    argument in the same shape, and for the same reason. What counts as "graded"
    is deliberately the CALLER's decision — ``is_winner`` is
    ``boolean NULL DEFAULT false``, so a bare `True` means more on a payload that
    also carries ``resolution_source`` than on one that does not (#4788).

    CALL SITES NOT YET PASSING IT, so nobody reads this carve-out as class-wide:
    `routes/futures.py` browse-list (~:908), `routes/events.py` (~:21172) and the
    two `routes/feed.py` card serializers (~:9447, ~:10910). Whether a settled
    field champion can reach those surfaces is the open question in the issue, not
    something this docstring should assert either way.
    """
    kept = [
        i
        for i in items
        if not (
            is_field_outcome(name_of(i))
            and (prob_of(i) or 0) >= _FIELD_DOMINANT_MIN
            and not (is_winner_of(i) if is_winner_of else False)
        )
    ]
    return kept if kept else list(items)


# ── CUMULATIVE LADDERS (#4610) ──
#
# A "cumulative" ladder is a set of outcomes on ONE nested condition: "Above 52",
# "Above 58", "Above 67" … Each rung's event CONTAINS the next one's, so
# ``P(Above 67) <= P(Above 58)`` is not a convention, it is arithmetic. A set
# that breaks it is telling the reader two things that cannot both be true.
#
# THE LAW AND ITS GRAMMAR ARE NOT REDEFINED HERE. Both live in
# :mod:`app.utils.ladder_monotonicity` (CAL-P134/136), which already owns the
# containment argument, the leg grammar, and the discriminator that keeps a
# mutually EXCLUSIVE band set ("29,900 to 29,999.99", "Exactly 3.64%") out of
# it — bands partition rather than nest and may be priced in any order, so a
# favorite is a real thing on a band set and a category error on a ladder. A
# second copy of that grammar in a display module is exactly the third-divergent-
# copy failure this module was created for (#993). What is added here is the two
# things a DISPLAY caller needs and a census does not: a tolerance, and an answer
# to "which rung is the wrong one".
_LADDER_MONOTONE_TOLERANCE = 0.02

# WHY A DISPLAY FILTER REFUSES LESS THAN THE LAW. `monotonicity_violations` is
# strict: any reversal is a reversal, which is correct for a census counting
# contradictions. A card is a different question — it drops a bar the reader was
# going to be shown, and a rung that dips half a cent under its neighbour is
# bid/ask noise, not something a reader can see is impossible. Measured on
# production 2026-09-09 across the 12 cumulative ladders served in
# `GET /api/feed?limit=100`: the reader-visible breaks run 6 to 57 points
# (Netflix "Above 67" 94% over an 80.5% floor, Hulu "Above 79" 95.5% over 38%),
# while the smallest strict reversal in the same population is 0.5 of a point
# ("Qwen market share", 16.0% -> 16.5%). Two points refuses every break a reader
# could catch and keeps every rounding artifact on the card.

# Below this many priced rungs, nothing is dropped. With two rungs a reversal is
# real but UNATTRIBUTABLE — either price could be the wrong one — and dropping
# the arbitrary half of a contradiction is worse than showing both.
_LADDER_MIN_PRICED_RUNGS = 3


def incoherent_ladder_verdict(
    items: Sequence[_T],
    name_of: Callable[[_T], str | None],
    prob_of: Callable[[_T], float | None],
    question: str | None = None,
) -> tuple[set[int], int]:
    """``(positions to drop, how many priced rungs the ladder had)``.

    The second half is the part a caller that filters UPSTREAM cannot recover
    afterwards, and CERT-2451 is the cost of not returning it: once the drop has
    happened the survivors are coherent by construction, so nothing downstream
    can tell a two-rung ladder from the one rung left of a six-rung one. See
    :func:`ladder_treatment_collapsed`.

    Everything else about the verdict is documented on
    :func:`incoherent_ladder_indexes`, which is this function's first half.
    """
    # The rows handed to the law are throwaway dicts carrying the caller's
    # POSITION, not its label: a leg is identified by where it sits in `items`,
    # never by its name, which two rows of one list are free to repeat.
    # `dates=True` (#7650): a date ladder's rungs nest as hard as a magnitude
    # ladder's, so a rung priced above a looser one is the same impossible
    # arithmetic and is not evidence either. MEASURED before wiring, on the 110
    # futures cards of the deployed feed 2026-09-21 02:37Z: the widening flips 5
    # fields to ladders and changes the drawn bars on 0 of them, collapsing none
    # (`artifacts/d352-7650/sibling-census.py`). This is a defensive path
    # reaching a new shape, not a population being filtered.
    ladder = cumulative_outcome_ladder(
        [
            {"name": name_of(item) or "", "index": index}
            for index, item in enumerate(items)
        ],
        dates=True,
        question=question,
    )
    if ladder is None:
        return set(), 0
    legs, direction = ladder

    ordered: list[tuple[float, float, int]] = []
    for value, leg in legs:
        index = int(leg["index"])  # type: ignore[call-overload]
        probability = prob_of(items[index])
        if probability is None:
            continue
        ordered.append((value, float(probability), index))
    ordered.sort(key=lambda rung: rung[0])

    if len(ordered) < _LADDER_MIN_PRICED_RUNGS:
        return set(), len(ordered)

    # Longest coherent run. `bound` is the run's running EXTREME rather than its
    # previous element: compared pairwise only, a run could drift by the
    # tolerance at every step and end up contradicting its own first rung.
    #
    # WHY A FRONTIER AND NOT ONE STATE PER ENDPOINT (#4680, filed by CERT-2451
    # while grading #4610). The tolerance is NOT transitive, so "longer" and
    # "still joinable" are two different axes and neither implies the other. A
    # single `(best_length[i], bound[i])` per endpoint has to choose between
    # them, and choosing length throws away the bound a later rung needed:
    # priced `.10 / .115 / .13 / .125 / .12`, the one-state form ends rung 1 on
    # the run `0->1`, whose running min is .10, so rung 2 at .13 does not fit
    # (.13 > .12) and the answer is a run of three that names rungs 0 AND 1
    # impossible — though 1-4 are a coherent run of four and only rung 0
    # contradicts anything. So keep every state that is not dominated on BOTH
    # axes, and let each later rung pick the one it can actually join.
    #
    # Cost: a frontier holds at most one state per distinct length, so this is
    # O(n^3) in the worst case rather than O(n^2) — stated honestly rather than
    # rounded down. A ladder's n is its market's outcome count (single digits to
    # low tens in the served population), which is what makes that affordable;
    # it is not affordable for an arbitrary n and nothing here should be reused
    # as if it were.
    falling = direction == DEC

    def more_permissive(left: float, right: float) -> bool:
        """Is a run bounded at ``left`` joinable by strictly more rungs?"""
        # Falling runs admit anything at or under `bound + tolerance`, so the
        # HIGHER running minimum is the looser one; rising runs invert it.
        return left > right if falling else left < right

    # Per endpoint, the Pareto frontier of `(length, bound, back-reference)`,
    # sorted longest-first. The back-reference is `(endpoint, slot)` because a
    # predecessor endpoint now carries several states and the slot says which.
    states: list[list[tuple[int, float, tuple[int, int] | None]]] = []
    for i in range(len(ordered)):
        probability = ordered[i][1]
        # The rung standing alone is always available and is bounded by its own
        # price — the seed the old `best_length = 1` encoded implicitly.
        candidates: list[tuple[int, float, tuple[int, int] | None]] = [
            (1, probability, None)
        ]
        for j in range(i):
            for slot, (length, bound, _) in enumerate(states[j]):
                if falling:
                    fits = probability <= bound + _LADDER_MONOTONE_TOLERANCE
                    carried = min(bound, probability)
                else:
                    fits = probability >= bound - _LADDER_MONOTONE_TOLERANCE
                    carried = max(bound, probability)
                if fits:
                    candidates.append((length + 1, carried, (j, slot)))

        # Longest first, and among equal lengths the most permissive bound
        # first — the old tie-break, now a SORT rather than a discard, so the
        # shorter-but-looser states survive beside the longer ones.
        candidates.sort(
            key=lambda state: (-state[0], -state[1] if falling else state[1])
        )
        frontier: list[tuple[int, float, tuple[int, int] | None]] = []
        for candidate in candidates:
            # Everything already kept is at least as long, so a candidate earns
            # its place only by being strictly looser than all of them. That
            # single test is what makes the list a frontier and keeps it short.
            if all(more_permissive(candidate[1], kept[1]) for kept in frontier):
                frontier.append(candidate)
        states.append(frontier)

    # Longest overall, EARLIEST endpoint winning ties — the behaviour of the
    # `max(range(...), key=...)` this replaces, preserved so that ladders the
    # frontier does not rescue keep naming exactly the rungs they named before.
    end: tuple[int, int] | None = None
    longest = 0
    for i, frontier in enumerate(states):
        if frontier and frontier[0][0] > longest:
            longest = frontier[0][0]
            end = (i, 0)

    coherent: set[int] = set()
    cursor = end
    while cursor is not None:
        endpoint, slot = cursor
        coherent.add(ordered[endpoint][2])
        cursor = states[endpoint][slot][2]

    return (
        {index for _, _, index in ordered if index not in coherent},
        len(ordered),
    )


def incoherent_ladder_indexes(
    items: Sequence[_T],
    name_of: Callable[[_T], str | None],
    prob_of: Callable[[_T], float | None],
    question: str | None = None,
) -> set[int]:
    """Positions in ``items`` whose price contradicts their own cumulative ladder.

    Returns an EMPTY set unless
    :func:`app.utils.ladder_monotonicity.cumulative_outcome_ladder` says the
    outcomes are one nested ladder, so a band set, a mixed set, a two-tail set
    and a set with no comparator legs all come back untouched.

    Which rungs are named is not "everything that dips": the answer is the
    complement of the LONGEST run that IS coherent. Take a ladder priced 93.5% /
    73% / 37% / 2% / 24% / 8.5% / 3.5% up its rungs. A scan that flags every rung
    sitting above its predecessors' floor blames the last three — three prices
    that agree with each other and with everything below them — and leaves the
    one broken rung (the 2%) standing as the ladder's own definition of the
    truth. Keeping the longest coherent run names the 2%, and on the two
    production cards this was written for it names "Above 67" (Netflix) and
    "Above 94.609" (USDINR): the rungs those cards were headlined by.
    """
    return incoherent_ladder_verdict(items, name_of, prob_of, question)[0]


# How many rows the reader's card needs to show a FIELD rather than an answer.
# Not a display taste: `FuturesCard.tsx` draws the heatmap only on
# `heatmapRows.length >= 2` and falls through past the distribution branch to a
# plain leader card below it, so a one-rung "ladder" is not a smaller ladder —
# it is a card with its field deleted (the UX-P008 failure).
#
# PUBLIC because it is the same number at three sites and they must not drift
# (CERT-2456): the refusal here, the classifier's decision to serve the refused
# ladder as `outcome_distribution` instead, and that format's leaf gate in
# `FuturesCard.tsx`. A refusal that the renderer will not honour hides the field
# just as completely as the heatmap it refused.
LADDER_MIN_DRAWN_RUNGS = 2


def ladder_rungs_out_of_order(
    items: Sequence[_T],
    name_of: Callable[[_T], str | None],
    prob_of: Callable[[_T], float | None],
    question: str | None = None,
) -> bool:
    """True when a cumulative ladder's priced rungs reverse beyond whole-number rounding (#11942)."""
    rows = [
        {"name": name_of(item) or "", "index": index}
        for index, item in enumerate(items)
    ]
    ladder = cumulative_outcome_ladder(
        rows,
        dates=True,
        question=question,
    )
    if ladder is None and len(rows) >= 2:
        probs = [float(p) for item in items if (p := prob_of(item)) is not None]
        if sum(probs) > _FIELD_SUM_MAX and not re.search(
            r"\bon\b", question or "", re.I
        ):
            ladder = cumulative_outcome_ladder(
                rows,
                dates=True,
                question=f"{(question or '').rstrip('? ').strip()} by...?",
            )
    if ladder is None:
        return False
    legs, direction = ladder
    ordered: list[tuple[float, int]] = []
    for value, leg in legs:
        index = int(leg["index"])  # type: ignore[call-overload]
        probability = prob_of(items[index])
        if probability is None:
            continue
        pct = rendered_percent(float(probability))
        if pct is None:
            continue
        ordered.append((value, pct))
    ordered.sort(key=lambda rung: rung[0])
    if len(ordered) < 2:
        return False
    falling = direction == DEC
    running = ordered[0][1]
    for _, curr_pct in ordered[1:]:
        if falling:
            if curr_pct > running:
                return True
            running = min(running, curr_pct)
        else:
            if curr_pct < running:
                return True
            running = max(running, curr_pct)
    return False


def ladder_treatment_collapsed(
    items: Sequence[_T],
    name_of: Callable[[_T], str | None],
    prob_of: Callable[[_T], float | None],
    question: str | None = None,
) -> bool:
    """True when dropping the incoherent rungs leaves too few to draw a ladder.

    CERT-2451. :func:`drop_incoherent_ladder_outcomes` deliberately never
    empties, so a serializer that filters and hands the survivors on presents
    the classifier with a coherent ladder of one rung — indistinguishable from a
    market that only ever had one. The classifier then re-emits
    ``threshold_heatmap`` (a group or canonical key is enough), the frontend
    needs two rows, finds one, and the whole field disappears.

    So the caller that owns the drop asks this question BEFORE it drops, and
    carries the answer to the classifier. Measured on the grader's specimen —
    ``Above 10`` .20 / ``Above 20`` .90 / ``Above 30`` .95 — the coherent run is
    ``Above 10`` alone, and this returns True.
    """
    incoherent, priced_rungs = incoherent_ladder_verdict(
        items, name_of, prob_of, question
    )
    if not incoherent:
        if priced_rungs < _LADDER_MIN_PRICED_RUNGS:
            return ladder_rungs_out_of_order(items, name_of, prob_of, question)
        return False
    return priced_rungs - len(incoherent) < LADDER_MIN_DRAWN_RUNGS


def drop_incoherent_ladder_outcomes(
    items: Sequence[_T],
    name_of: Callable[[_T], str | None],
    prob_of: Callable[[_T], float | None],
    question: str | None = None,
) -> list[_T]:
    """Remove the rungs :func:`incoherent_ladder_indexes` names.

    #4610. A price that cannot be true is not evidence: it may not be a card's
    leader, its mover, its surprise, or a bar the reader is asked to read. On
    production 2026-09-09 the Discover card "Netflix App Downloads in September"
    served ``P(Above 67) = 94%`` over ``P(Above 58) = 88%``, and that single rung
    generated all four of the card's reasons (``major_movement_24h``,
    ``leader_change``, ``rank_shakeup``, ``major_surprise``), its headline "New
    favorite: Above 67 (94%)", its caption, and the score that put it on page
    one at position 20 of 100.

    NEVER EMPTIES, matching :func:`drop_dominant_field_outcomes`: an
    honest-empty decision belongs to the surface, not to a filter.

    AND NEVER ATTRIBUTES WHAT IT CANNOT ATTRIBUTE (CERT-2451). If removing the
    incoherent rungs would leave fewer than two, every priced rung contradicts
    every other one and "which rung is the wrong one" has no answer — the
    surviving rung is whichever the longest-run tie-break happened to reach.
    That is the same argument ``_LADDER_MIN_PRICED_RUNGS`` already makes for a
    two-rung reversal, one step further out, so it gets the same answer: drop
    NOTHING and let the caller refuse the ladder TREATMENT via
    :func:`ladder_treatment_collapsed`. The field the reader was going to be
    shown survives; only the bars, which are where the contradiction is legible,
    do not. Measured 2026-09-09 on `GET /api/feed?limit=250`: of the 11 served
    cumulative ladders, 2 lose a rung and **0** collapse — this is a defensive
    path, not a population.
    """
    incoherent, priced_rungs = incoherent_ladder_verdict(
        items, name_of, prob_of, question
    )
    if not incoherent:
        return list(items)
    if priced_rungs - len(incoherent) < LADDER_MIN_DRAWN_RUNGS:
        return list(items)
    kept = [item for index, item in enumerate(items) if index not in incoherent]
    return kept if kept else list(items)


def chance_order_key(outcome: Any) -> tuple[float, int]:
    """Sort key: highest chance first, and options at the same chance in id order (#16369).

    The same tie-break the stored-copy writers read by (`rank ASC, id ASC` in
    `tasks/enrich_markets.py`). Options at one price share a rank on purpose
    (`futures_rank.py`) and the database hands them back in any order, so without
    it the option a card leads with could change between two loads, and a hook
    written about one tied option was hidden (`is_hook_stale`) whenever the card
    happened to pick the other. A missing or zero price sorts last.
    """
    chance = outcome.current_probability
    return (-float(chance) if chance else 0.0, getattr(outcome, "id", None) or 0)


def display_rank_order(
    items: Sequence[_T],
    name_of: Callable[[_T], str | None],
    prob_of: Callable[[_T], float | None],
    drop_placeholders: bool = True,
    *,
    is_winner_of: Callable[[_T], bool | None] | None = None,
) -> list[_T]:
    """Order any outcome-shaped sequence so nothing UNRANKABLE holds a leader or
    top-N slot: anonymized placeholders are dropped, and a field outcome priced
    ``>= _FIELD_DOMINANT_MIN`` is pushed to the end.

    Accessor-based rather than key-based so the FEED can call it on ORM rows — the
    feed builds ``top_outcomes`` off raw ``sorted_outcomes`` and never went through
    this module, which is exactly the third-divergent-copy failure #993 was about.

    NEVER EMPTIES and never reorders into nothing: if every item is a placeholder,
    or every item is a dominant field outcome, the input order is returned unchanged.
    An honest-empty decision belongs to the surface, not to a sort helper — and a
    silent zero-outcome card is a worse artifact than a labelled one.

    ``is_winner_of`` (#6110, optional, default-off so no existing caller moves):
    a row the caller vouches for as the venue's GRADED winner is not demoted. The
    demote-not-delete contract above is about a live artifact — "a field outcome
    at ~100% is an untraded/no-bid artifact, never a real answer" — and that
    sentence stops being true the moment the field settles. Demoting the winner of
    a finished race to the end of a 31-row list puts the only row that answers the
    question behind the page's fold.
    """
    kept = list(items)
    if drop_placeholders:
        real = [i for i in kept if not is_placeholder_outcome_name(name_of(i))]
        if real:
            kept = real

    dominant = {
        n
        for n, i in enumerate(kept)
        if is_field_outcome(name_of(i))
        and (prob_of(i) or 0) >= _FIELD_DOMINANT_MIN
        and not (is_winner_of(i) if is_winner_of else False)
    }
    if not dominant or len(dominant) == len(kept):
        return kept
    return [i for n, i in enumerate(kept) if n not in dominant] + [
        kept[n] for n in sorted(dominant)
    ]
