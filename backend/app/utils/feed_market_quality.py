"""Market quality classification for Discover feed futures.

This module is intentionally pure: no database access, no side effects. Its
only app import is ``app.utils.card_integrity``, which is pure on the same
terms — a shared predicate is imported rather than restated, because Discover
and the labeling sampler suppressing *slightly different* sets of unreadable
cards is worse than either importing the other (#1872).

It identifies markets that are liquid or timely but poor feed material,
especially repetitive range/bucket ladders.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from typing import Callable, Iterable, Literal, Optional, Sequence

from app.utils.card_integrity import is_anonymized_market
from app.utils.congress_control_story import (
    US_CONGRESS_CONTROL_STORY_PREFIX,
    congress_control_story_key_for_market,
    has_congress_control_story_prefix,
    is_congress_control_story_key,
)
from app.utils.feed_reasons import RESOLVING_WITHIN_MONTH_HEADLINE

# #921: a market needs a real, showable price to earn a Discover card. Below
# this floor the top outcome rounds to 0% in the UI — the "0% probability on
# active markets" junk Manus kept flagging (e.g. "Korea K League 1 Champion" with
# no meaningful line). 0.5% is the display-rounding boundary; genuine even-odds
# (50%) and real longshot-leader races sit far above it.
FEED_MIN_REAL_PROBABILITY = 0.005


def has_no_real_price(outcome_probabilities: "list[float | None]") -> bool:
    """True if a futures market has no meaningful price to surface (#921).

    No real price means EITHER every outcome is null/zero (a dead market) OR even
    the top outcome is below the display floor (rounds to 0%). Inputs are the
    per-outcome ``current_probability`` values (0.0-1.0); ``None``/``0`` mean "no
    price". False-positive-safe: 50% even-odds and real longshot-leader races
    (leader well above 0.5%) return False and stay eligible.
    """
    real = [float(p) for p in outcome_probabilities if p]
    if not real:
        return True
    return max(real) < FEED_MIN_REAL_PROBABILITY


# #8363: the two ENDS of a range ladder. A ladder has exactly one bottom range
# ("<26m", "Under 25", "47°F or below") and one top range ("32m+", "125 or
# more", "68°F or higher"), so these two shapes are all the rule needs to read —
# no range widths, no units.
_LADDER_BOTTOM_RANGE = re.compile(
    r"^\s*[<≤]|^\s*(under|below|less than|fewer than)\b|\bor (below|less|fewer|lower)\s*$",
    re.IGNORECASE,
)
_LADDER_TOP_RANGE = re.compile(
    r"\+\s*$|^\s*[>≥]|^\s*(over|above|more than)\b|\bor (more|higher|above|greater)\s*$",
    re.IGNORECASE,
)


def range_ladder_missing_middle(
    outcome_names: "Iterable[str | None]", venue_leg_count: "object"
) -> bool:
    """True if a one-winner range ladder is held with ranges missing IN THE MIDDLE (#8363).

    ``venue_leg_count`` is what the venue lists (Polymarket's
    ``market_metadata['market_count']``); ``outcome_names`` are the legs we hold.
    Holding the bottom range AND the top range but fewer legs than the venue
    lists means every missing leg sits between them — a hole a reader reads as
    0%. Production 2026-09-24: `"Resident Evil" 2nd Weekend Box Office` held
    `<26m` .66 and `32m+` .50 of Polymarket's four (26-29m and 29-32m carry no
    trade), and the card divided the pair by 1.16 to print "<26m 57% / 32m+ 43%"
    with "More likely than not: <26m".

    A field missing only a TAIL is not this rule (one end is absent, so the
    missing legs cannot be located), nor is a candidate race whose unheld names
    are untraded longshots (no range ends at all). An absent or unreadable count
    answers False: no count, no claim.
    """
    try:
        listed = int(venue_leg_count)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return False
    names = [n for n in outcome_names if n]
    if len(names) >= listed:
        return False
    return any(_LADDER_BOTTOM_RANGE.search(n) for n in names) and any(
        _LADDER_TOP_RANGE.search(n) for n in names
    )


# #1574 (UX-P011): a price nobody will trade at is not a price. `current_probability`
# is the book midpoint. When the book is 1c-bid / 99c-ask, that midpoint is an artifact
# of an EMPTY book, not a belief — the "never-traded illiquid placeholder" phantom of
# standing ruling 8, and gotcha #19 applied to Polymarket ladders.
#
# The threshold is MEASURED, not tuned. Across the 40 distribution cards on the
# 2026-08-07 production feed (~600 outcomes) the spread distribution is bimodal with an
# empty middle: healthy outcomes top out at 0.079, phantoms start at 0.44, and exactly
# THREE outcomes sit anywhere in between. Any value in [0.16, 0.43] gives identical
# results on that population. If a future population narrows that band, that is a new
# measurement to record — not a knob to turn.
#
# Why 0.20 and not the 0.50 used by kalshi.py `_KALSHI_TIGHT_SPREAD_MAX`: that constant
# picks a price SOURCE (midpoint vs last trade) at ingest; this one decides whether a
# stored number may be shown at all. 0.50 would let the measured 0.44 phantoms through.
# The closest sibling is the Polymarket live poll's 0.15 spread test
# (prediction_market_matching.py), which is the same source and the same idea.
FEED_PHANTOM_MIN_SPREAD = 0.20

# The second half of the test, and the reason this is safe across sources. A wide spread
# alone does NOT mean a fabricated price: Kalshi's ingest guard already falls back to
# last_price on a wide book, so a wide-spread Kalshi outcome usually carries a REAL
# traded price. Verified on production 2026-08-07 — every wide-spread Kalshi outcome on
# the feed (FaZe Media CEO, aliens ladder, SDNY confirmation) failed this equality test
# and is correctly spared. Only a probability that IS the midpoint of a wide book was
# manufactured by averaging a spread nobody will trade inside.
_PHANTOM_MIDPOINT_TOLERANCE = 0.0005


def is_fabricated_midpoint(
    probability: "float | None",
    yes_bid: "float | None",
    yes_ask: "float | None",
) -> bool:
    """True if this outcome's price was manufactured from an untradeable book (#1574).

    Two conditions, both required:
      1. the bid/ask spread is at least ``FEED_PHANTOM_MIN_SPREAD`` wide, and
      2. the stored probability IS that book's midpoint.

    A missing side is the widest possible quote on that side (no bid = 0.0, no ask =
    1.0), because "nobody will buy this at any price" is a wide book, not a missing one.
    That is what catches Netflix's ``$100-$110`` bucket: bid NULL / ask 0.93 -> 0.465.

    ``bid`` and ``ask`` BOTH null means there is no order book at all — a model price
    (DataGolf, odds_api) or a derived complement. Those return False and pass through
    untouched, which is why the golf and futures-champion controls survive by
    construction rather than by exemption.
    """
    if probability is None:
        return False
    if yes_bid is None and yes_ask is None:
        return False
    bid = 0.0 if yes_bid is None else float(yes_bid)
    ask = 1.0 if yes_ask is None else float(yes_ask)
    if ask - bid < FEED_PHANTOM_MIN_SPREAD:
        return False
    return abs(float(probability) - (bid + ask) / 2) < _PHANTOM_MIDPOINT_TOLERANCE


def fabricated_midpoint_sql(probability: str, yes_bid: str, yes_ask: str) -> str:
    """The SQL mirror of :func:`is_fabricated_midpoint`, over three column references.

    Q436 needed this predicate inside a set-based UPDATE (``backfill_winners``'s
    calibration closing-line selection reads ``futures_odds_snapshots`` in a
    LATERAL, one seek per outcome — pulling rows into Python to call the function
    above is not an option at that scale). It is generated here, from the same
    constants, rather than restated at the call site, because "untradeable" has to
    keep meaning exactly one thing in this codebase — the same reason
    ``polymarket.py`` imports the function instead of copying its threshold.

    ``tests/test_calibration_closing_line_q436.py`` runs a case table through BOTH
    this string and the Python function and asserts they agree, so the mirror
    cannot drift. Every clause below has a counterpart above, in order:

    - ``(bid IS NOT NULL OR ask IS NOT NULL)`` is the both-null passthrough. It is
      load-bearing, not defensive: without it ``COALESCE`` manufactures a 0.0/1.0
      book for model-priced rows (DataGolf, derived complements) that have no book
      at all, and every one of them priced at exactly 0.50 would be rejected as a
      fabrication. The Python returns False for those; so must this.
    - a missing side is the widest quote on that side (no bid = 0, no ask = 1).
    - the spread test, then the "the price IS that book's midpoint" equality.

    NULL-safety: the caller applies this under ``NOT (...)`` inside a WHERE, so a
    NULL result would drop the row. ``probability`` is already constrained
    non-NULL by every call site (``probability > 0 AND probability < 1``), and the
    bid/ask arms are COALESCEd, so no clause here can evaluate to NULL.

    Args:
        probability: SQL expression for the stored/candidate probability.
        yes_bid: SQL expression for the YES bid (may be NULL).
        yes_ask: SQL expression for the YES ask (may be NULL).

    Returns:
        A parenthesised boolean SQL expression — TRUE when the price is fabricated.
    """
    return (
        f"(({yes_bid} IS NOT NULL OR {yes_ask} IS NOT NULL)"
        f" AND (COALESCE({yes_ask}, 1.0) - COALESCE({yes_bid}, 0.0))"
        f" >= {FEED_PHANTOM_MIN_SPREAD}"
        f" AND ABS({probability}"
        f" - (COALESCE({yes_bid}, 0.0) + COALESCE({yes_ask}, 1.0)) / 2)"
        f" < {_PHANTOM_MIDPOINT_TOLERANCE})"
    )


# #5247: the EVENT PAGE's half of the same idea, and it is deliberately much narrower
# than `is_fabricated_midpoint` above. That predicate's 0.20 spread was measured on the
# FEED's 40 distribution cards; this population is different and the difference is not
# academic. On the 2026-09-11 production window (events -1d..+3d) the 0.20 rule matches
# 3,657 Kalshi outcomes across 159 events — and the samples are REAL LINES, not
# phantoms: "Auburn over 19.5 points scored" quotes 0.79 bid / 0.99 ask, and a bid at
# 79c is a buyer, not an empty book. Blanking those would have emptied a weekend of NFL
# and CFB prop cards to fix one tennis card.
#
# What actually makes a midpoint meaningless is that BOTH sides sit at the extremes:
# nobody will buy above ~2c and nobody will sell below ~98c, so the quote spans the
# whole 0-1 range and its midpoint is arithmetic on "we have no idea". The specimen is
# Zverev-Khachanov "Not Completed" — 0.02 / 0.99 -> 0.505, rendered to a reader as a
# 50% coin flip on a semifinal actually being played. The same window holds
# "Waterford FC 50% / Dundalk FC 50% / Draw 50%" — three legs of one question each at
# 50%, summing to 150%, which is the tell that no book priced any of them.
#
# Contrast the rows this must NOT touch, both measured in that same window:
#   - a real bid, wide book   0.79 / 0.99 -> 0.89   ("Auburn over 19.5")  KEPT
#   - a real ask, no bid      0.01 / 0.36 -> 0.185  ("Cowboys 2H by 9.5+") KEPT
#   - a settled/degenerate    0.00 / 1.00 -> 0.99   (price is NOT the midpoint) KEPT
# The last line is why the midpoint equality is still required and not implied: an
# empty book whose stored price is 0.99 got that number from somewhere else (a trade,
# a stale capture) and is a different defect family (#4845), not this one.
#
# The midpoint test is LOAD-BEARING and is what makes the both-extremes test safe. A
# both-extremes book whose price is NOT its midpoint got that price from somewhere real
# — Kalshi's ingest falls back to `last_price` on a wide book, so "Aaron Rodgers: 17+
# passing completions" quotes 0.00 / 0.98 and carries a traded 0.76. Measured: dropping
# the midpoint clause and keeping only "both extremes + a mid-range price" pulls in 305
# outcomes including that whole class of real lines. Keep both halves.
#
# THE TOLERANCES ARE MEASURED, AND THE FIRST VERSION OF THIS SHIPPED TOO TIGHT (#5247).
# The first cut used ask >= 0.98 and reused `_PHANTOM_MIDPOINT_TOLERANCE` (0.0005). It
# went live at 19:39Z on 2026-09-11 and the specimen ESCAPED IT TWENTY MINUTES LATER:
# the book moved to 0.01 / 0.97 carrying 0.495, so the ask missed the floor by one cent
# and the price missed the midpoint by half of one. The card stayed on the page. An
# empty book is not less empty at 97c than at 98c, and a venue's own mid is not obliged
# to be the exact arithmetic mean of the two sides it reports.
#
# WHY WIDENING IS SAFE — the argument is geometric, not statistical, so it does not
# decay as the population turns over. The three bounds together CONFINE this predicate
# to near-coin-flips and nothing else:
#
#     bid <= 0.05 and ask >= 0.95   =>  midpoint in [0.475, 0.525]
#     |price - midpoint| <= 0.01    =>  price    in [0.465, 0.535]
#
# A row outside that band is UNREACHABLE by this function no matter how the market
# moves. Every honest line the ship is afraid of — Rodgers at 0.76, Herbert at 0.72,
# the settled 0.00/1.00 -> 0.99 rows of the #4845 family, "Auburn over 19.5" at 0.89 —
# sits outside it by construction, not by luck. That is the guarantee `test_the_reach_
# is_confined_to_the_coin_flip_band` pins, and it is why the ask could move 3c without
# re-litigating the whole population.
#
# The distribution corroborates it. |price - midpoint| over the both-extreme books is
# bimodal with a wide empty band: a spike at 0.000 and 0.005, then NOTHING until the
# real-price tail an order of magnitude away. Any cut inside that gap is equivalent;
# 0.01 sits in it with room on both sides. (Exact bucket counts move hour to hour and
# are deliberately not quoted here — two reads of the same 2026-09-11 window five hours
# apart gave 64/149 and 30/140. Re-measure, don't trust a number in a comment.)
#
# This is a SEPARATE constant from `_PHANTOM_MIDPOINT_TOLERANCE` on purpose — that one
# is shared with `fabricated_midpoint_sql`, the calibration closing line and the
# Polymarket ingest, and widening it there would move populations this ship never
# measured.
#
# THE BID BOUND MOVED 0.02 -> 0.05 ON ITS OWN MEASUREMENT (#5333, 2026-09-17). The
# under-reach #5247 named and left open: a two-leg market can have BOTH legs on empty
# books with one leg's bid a cent or two over 0.02, so the phantom leg dropped and its
# equally-phantom complement survived alone reading "Under 51%". Re-measured on
# production against open markets, the cohort the move newly reaches:
#
#     bid cent   both-extreme rows   of those, ON their midpoint
#       0.03            898                  824
#       0.04            239                  200
#       0.05            125                   95
#                                    -----------
#                                          1,119   price range 0.490 - 0.525
#
# Inside the derived band [0.465, 0.535] with 1c of headroom on the high side, so the
# move cannot reach an honest line for the same geometric reason the ask move could not.
# The tolerance still does the discriminating work inside the cohort: 74 of the 898 3c
# rows sit OFF their midpoint and are kept.
#
# The stop is at 0.05 because that is the constant #5333 measured and argued; the decay
# past it (45 rows at 6c, 17 at 7c, 9 at 8c) is smooth, with no empty band to cut in, so
# any further widening would be a knob and not a measurement. One measured constant at a
# time is the discipline #5247's first cut broke by guessing two.
#
# 🔴 WHAT THIS COSTS, MEASURED AND NOT ASSERTED — AND THE LIMIT NOBODY MAY OVERSTATE.
# 42 of the 1,119 rows carry any trade evidence at all (a non-null `volume` or a
# `price_changed_at`). Triaged one by one against Gamma rather than inferred from the
# stored row (the stored `volume` column is Gamma's LIFETIME `volume`, not `volume24hr`,
# so it is not evidence that the price being served was traded): on 29 of them the last
# trade is FAR from the number we print — "Bryce Harper on the cover of MLB The Show 27"
# last traded at 0.07 while we serve 0.500, the Joe Rogan "Tesla" market at 0.031 while
# we serve 0.515 — so refusing those is the fix working, not collateral. TWO rows are a
# genuinely traded 0.500 on a now-empty book (Kovalova Daria vs Dronova Uliana, both
# legs, Gamma `lastTradePrice` 0.500 on $93.70 of 24h volume) and this predicate
# WITHDRAWS THEM. That is 2 of 1,119, named, and it is the honest cost.
#
# It is consistent with what this function claims and with nothing more. The claim is
# "no current quote supports the value being SERVED" — the Kovalova book is 0.03/0.97
# right now, so the claim holds on those two rows too. What may NOT be said, on a page,
# in a PR or to a reader, is that a genuine traded 50% is always preserved here. It is
# not, and it cannot be: this is a pure function of three columns, and the serve path
# has no provenance column to read. The WRITER knows — `_resolve_market_probability_
# with_source` returns "last_trade_price" vs "outcome_prices" and its volume-gated
# exception keeps a traded 50% on purpose — but that label is consumed by
# `classify_pair_opening` and never persisted on `futures_outcomes`, so the reader
# cannot see it. Closing that is a provenance rail (a new column, a migration and every
# writer), not a constant, and it is not in this ship.
#
# No trade check is needed and none is done — deliberately, so this stays a pure
# function on three columns the serve path already holds and adds no query to a hot
# endpoint. The midpoint proximity is strong evidence of no trade rather than proof of
# it: every ingest path that HAS a trade price prefers it over the midpoint on a wide
# book (gotcha #19, `polymarket.py` `has_real_trading`), so a price still sitting on an
# empty book's midpoint is one no trade informed. A historical trade can exist without
# having moved the stored price, so this predicate claims only what it can see — that
# the value being SERVED is unsupported by any current quote.
EMPTY_BOOK_MAX_BID = 0.05
EMPTY_BOOK_MIN_ASK = 0.95
EMPTY_BOOK_MIDPOINT_TOLERANCE = 0.01

# ---------------------------------------------------------------------------
# #6727: THE TWO BOUNDS ARE ONE STATEMENT ABOUT THE SPREAD, AND SAYING IT THAT
# WAY IS WHAT CLOSES THE REMAINDER. Not a widening — a change of shape.
#
# The reader who forced this: "Milwaukee Bucks 48% to be Steph Curry's next team",
# photographed on production at 390px on 2026-09-17 immediately after #6676's search
# half went live. Its book was 0.01 / 0.94 — one cent under `EMPTY_BOOK_MIN_ASK`, the
# mirror image of the 3c bid #5333 had just closed. On the same card, four legs at
# 0.01/0.95 were correctly refused and this one survived, so the page printed exactly
# one manufactured coin flip beside four honest prices.
#
# WHY NOT MOVE THE ASK BOUND, which is what the defect looks like it asks for. The two
# bounds are not symmetric. Moving the BID bound barely moves the reachable price band
# (#5333 took it from [0.465, 0.535] to [0.465, 0.535] — the ask sets the floor, so the
# bid move only touched the ceiling). Moving the ASK bound drops the FLOOR, and fast:
# at `ask >= 0.85` the predicate reaches 0.415, which is honest longshot territory, and
# the measured decay above 0.85 has no gap to cut in (95, 42, 50, 22, 18, 23, 15, 10,
# 19, 14 on-midpoint rows per cent). Any cut inside that is a knob, which is what #5247
# and #5333 both refused to ship.
#
# THE SHAPE INSTEAD. What the pair of bounds is really asserting is that the quote
# bounds NOTHING — that the interval [bid, ask] is so wide it constrains no price
# inside it, so a value sitting at its centre was produced by arithmetic and not by
# anyone's belief. That is a statement about the WIDTH, and the width is one number:
#
#     bid <= 0.05 AND ask >= 0.95   ==>   ask - bid >= 0.90
#
# The spread form is a strict SUPERSET of the pair (measured below: 0 rows lost out of
# 132,550), and it adds exactly the rows where one side is a cent less extreme and the
# other side more than compensates — 0.01/0.94, 0.06/0.99, 0.00/0.91.
#
# 🔒 AND IT CANNOT DROP THE FLOOR, WHICH IS THE WHOLE REASON THIS SHAPE IS SAFE WHERE
# AN ASK MOVE IS NOT. The spread ties the two sides together, so with `bid >= 0` and
# `ask <= 1` the reachable midpoint is confined to [S/2, 1 - S/2] for spread bound S,
# whatever the ask does. At S = 0.90 that is [0.45, 0.55], and +/- the tolerance the
# band is [0.44, 0.56]. An ask-bound widening to 0.85 reaches 0.415; this shape cannot
# reach below 0.44 at any ask, because reaching a price p requires a bid of
# p - S/2, which for p = 0.28 (a #5247 kept control) is NEGATIVE and therefore
# unreachable. The safety argument is now readable directly off the constant — band
# = [S/2, 1 - S/2] — instead of being a joint property of two numbers that move
# independently. That is the actual gain here, and it is why this is worth a shape
# change rather than a third measured cent.
#
# THE CONSTANT IS DERIVED, NOT CHOSEN. `EMPTY_BOOK_MIN_SPREAD` is the subtraction of
# the two constants above, so this ship introduces NO new tuned number and the pair
# stays the single source of truth. Moving either one re-derives the spread and
# re-derives the band, and the band tests restate what it bought.
#
# 🪤 THE ROUNDING, AND EXACTLY WHAT IT IS AND IS NOT FOR. In IEEE754 `0.95 - 0.05` is
# 0.8999999999999999 while `0.99 - 0.09` is exactly 0.9. Measured over all 1,322,301
# 4dp books in the relevant corner: against the DERIVED bound the rounding changes
# nothing (0 disagreements) — both sides carry the same representation error, so it is
# defensive here, not load-bearing, and this comment says so rather than claiming a
# save it did not make. What it does buy is independence from how the bound is spelled:
# against a LITERAL `0.90` the unrounded compare disagrees on 234 of those books, every
# one a genuine 90c spread wrongly kept, including the exact-threshold 0.05/0.95 that
# the old pair accepted. A future edit that inlines `0.90` is the likely spelling, and
# rounding is what stops that from silently breaking the superset property.
# 4dp is exact for these columns: `current_yes_bid`/`current_yes_ask` are Numeric(5,4).
#
# 📏 MEASURED ON PRODUCTION, 2026-09-17, open markets, read-only db-query.
# 132,550 outcomes carrying a two-sided book:
#
#     rows matching the OLD pair                      10,538
#     rows matching the NEW spread form               10,829
#     LOST (old but not new)                               0   <- superset, measured
#     newly reached                                      291
#     of those, sitting ON their own midpoint            164   <- the class refused
#     their price range                        0.450 - 0.535   <- inside [0.44, 0.56]
#
# The 164 land on 110 markets, 71 of which keep no surviving two-sided-book leg at all
# — and that is the #5333 ship generalised, not a new cost: they are cards where EVERY
# priced leg is a phantom. "Alphabet's Market Cap end of September 2026?" serves seven
# mutually exclusive buckets at 0.470-0.480 that sum to ~3.3; SpaceX's identical ladder
# is ALREADY printing a gapped 3-of-7 today because the old pair catches its 0.01/0.95
# legs and leaves its 0.01/0.94 ones, which is the #1574 gapped-ladder defect caused by
# the bound being one cent short. `phantom_book_leaves_nothing_real` drops such a card
# rather than leaving the gap.
#
# 🔴 WHAT THIS COSTS, TRIAGED ROW BY ROW AGAINST GAMMA AND NOT INFERRED.
# 14 of the 164 carry any trade evidence (a non-null `volume` or a `price_changed_at`).
# All 14 were read against Gamma directly (curl — `urllib` gets 403 from gamma-api),
# and on every one the last trade is FAR from the number we print: Jade Kawamoto last
# traded 0.43 against our 0.490, the Big Brother "Veto" market 0.97 against our 0.490,
# Ben Johns 0.77 against our 0.525, Sabrina Carpenter 0.13 against our 0.465, Jazz
# Chisholm 0.02 against our 0.485. Two are worse than fabricated, they are STALE: a
# Rounds Handicap leg Gamma now prices at 0.9995 on $3,496 of 24h volume is stored here
# as 0.490, and an exact-score leg Gamma prices at 0.0385 is stored as 0.470.
# So: ZERO genuinely-traded rows are withdrawn by this cohort — a strictly better cost
# than #5333, which named two (Kovalova/Dronova) and withdrew them on purpose.
#
# That is a statement about THIS cohort and today's read, not a guarantee. The limit
# recorded above still binds and is not weakened here: this is a pure function of three
# columns, the serve path has no provenance column, and a genuine traded 50% on a book
# that has since emptied WOULD be withdrawn. #6727 names that rail as still unbuilt.
EMPTY_BOOK_MIN_SPREAD = round(EMPTY_BOOK_MIN_ASK - EMPTY_BOOK_MAX_BID, 4)

# The Numeric(5,4) precision the two book columns are stored at. Rounding both sides of
# the spread comparison to this is exact for every value the columns can hold.
_BOOK_PRICE_DECIMALS = 4

# 🪤 CONDITION 3 NEEDS THE SAME TREATMENT CONDITION 2 GOT, AND NOT HAVING IT WAS THE
# WHOLE OF #6676's FOURTH WRITER. `EMPTY_BOOK_MIDPOINT_TOLERANCE` is spelled `0.01` and
# the comparison was written `<=`, so the rule reads "within a cent of the midpoint
# counts as ON it". In IEEE754 a distance of exactly one cent is not always 0.01:
# `abs(0.51 - (0.00 + 1.00) / 2)` is `0.010000000000000009`, which is `> 0.01`. So the
# rows the tolerance was written to catch — the ones sitting EXACTLY on its boundary —
# were the rows it let through, and they are the emptiest books in the system.
#
# 📏 MEASURED ON PRODUCTION, 2026-09-17, open markets, read-only db-query, over both
# venues: 25 outcomes sit at a midpoint distance of exactly 0.01 on a spread >= 0.90.
# Replayed through this function as it stood, ALL 25 PASSED — served and writable —
# and all 25 are refused once the compare is rounded. "Price of NVIDIA B200 compute by
# Dec 31, 2026? / Above $5.57" printed 51% on a **0.0000 / 1.0000** book: no bid and no
# ask, the emptiest quote the column can hold. Market 61309451 printed both sides of
# the #6676 defect at once — "Completed Match" Yes 51% / No 49% on 0.01/0.99, the
# phantom coin flip the ship was opened for, still live.
#
# Triaged, not assumed: 11 of the 25 carry any trade evidence at all, and on every one
# it is MARKET-level `volume_24h` or our own `price_changed_at` (which our delta-blind
# writers move — see `futures_price_refresh`), never a leg-level quote. The Amgen Irish
# Open market has 24,360 of volume; the leg withdrawn here is "Grant Forrest" at 49% on
# a 0.0000/1.0000 book, which is where that volume is not.
#
# 6 DECIMALS, NOT `_BOOK_PRICE_DECIMALS`, AND THE DIFFERENCE IS WHETHER THIS WIDENS.
# Condition 2 rounds to 4dp because that is exact for the two Numeric(5,4) book columns.
# Condition 3's operands are not those: it subtracts a Numeric(6,6) probability from the
# midpoint of two Numeric(5,4) books, which is 5dp. 6dp is therefore exact for every
# value BOTH columns can hold, so rounding there recovers the exact decimal comparison
# and cannot move the boundary — whereas borrowing the 4dp constant would widen the
# tolerance by up to 0.00005 on a column it was never measured against. (On production
# today that widening is worth 0 rows, so this is a correctness choice rather than a
# measured one — but the 4dp constant's justification does not transfer, and a constant
# reused past its derivation is how the next reader inherits a number nobody measured.)
#
# 🔒 AND IT MAKES THE COMPLEMENT INVARIANCE TRUE. See this function's docstring: the
# claim that a leg and its twin always get the same verdict was measured over BOOKS
# with the price held fixed, so it could not see a condition-3 boundary at all. Swept
# over all 509,949 (bid, ask, price) integer-cent triples through `complementary_book`
# with the writer's own arithmetic: 10 disagreements unrounded, 0 rounded.
_MIDPOINT_DISTANCE_DECIMALS = 6


def book_bounds_nothing(
    yes_bid: "float | None",
    yes_ask: "float | None",
) -> bool:
    """True when a two-sided quote is so wide that no price inside it is constrained.

    Conditions 1 and 2 of :func:`is_empty_book_midpoint`, factored out for #7059
    so the second caller cannot restate them. This is the BOOK question only —
    "does this quote locate anything" — with no view on where the served price
    sits inside it. That judgement is condition 3, and it is the only part of the
    rule that differs between a standalone leg and a member of a broken
    single-winner field. The same split :func:`_is_ask_only_book` made for #6846,
    for the same reason.

    Behaviour is unchanged by the factoring: the rounding comment below moved here
    with the compare it explains, and :func:`is_empty_book_midpoint` now delegates.
    """
    if yes_bid is None or yes_ask is None:
        return False
    # Rounded so the compare does not depend on how the bound was spelled: against a
    # literal 0.90 an unrounded `>=` refuses 234 genuine 90c books including the
    # exact-threshold 0.05/0.95. 4dp is exact for these Numeric(5,4) columns.
    return (
        round(float(yes_ask) - float(yes_bid), _BOOK_PRICE_DECIMALS)
        >= EMPTY_BOOK_MIN_SPREAD
    )


def is_empty_book_midpoint(
    probability: "float | None",
    yes_bid: "float | None",
    yes_ask: "float | None",
) -> bool:
    """True if this price is the midpoint of a book with nothing in it (#5247).

    Three conditions, all required:
      1. a two-sided quote exists (both bid and ask present),
      2. the quote bounds NOTHING -- its spread is at least
         ``EMPTY_BOOK_MIN_SPREAD``, so no price inside it is constrained, and
      3. the stored probability sits ON that book's midpoint, within
         ``EMPTY_BOOK_MIDPOINT_TOLERANCE``.

    Condition 2 was written as two separate bounds (``yes_bid <= EMPTY_BOOK_MAX_BID``
    AND ``yes_ask >= EMPTY_BOOK_MIN_ASK``) until #6727. The spread form is what those
    two were jointly asserting, it is a strict superset of them (measured: 0 of 132,550
    rows lost), and it closes the case they could not see -- a book one cent less
    extreme on one side and more than compensated on the other, like the 0.01/0.94 that
    printed "Milwaukee Bucks 48%" beside four correctly-refused legs. See the constants
    above for why this is a shape change and not a widening, and for the reason it
    cannot drop the band's floor the way moving the ask bound would.

    Condition 3 is not decoration. A both-extremes book whose price is far from its
    midpoint got that price from a real trade (Kalshi falls back to ``last_price`` on a
    wide book), and those are honest lines -- see the constants above for the measured
    class this would otherwise destroy.

    Unlike :func:`is_fabricated_midpoint`, a MISSING side is not treated as the widest
    quote on that side. A one-sided book still carries information -- an ask at 36c
    says nobody will sell below 36c -- and on the measured population those rows are
    honest longshot lines. Both-null (a model price: DataGolf, odds_api, a derived
    complement) has no book at all and is passed through untouched.

    THIS HELPER IS NO LONGER READ-SIDE ONLY, and the prose saying so was stale from
    #6676 until CERT-3015 named it (follow-up
    ``6676-UPDATE-SHARED-PREDICATE-DOCSTRING-FOR-WRITER-CONSUMER``). There are SIX
    consumers in two classes, and they differ in what refusal MEANS:

      * READ side (3) -- ``routes/events.py`` at ``game-markets`` and at the search
        slice, and ``routes/futures.py`` for the grouped feed. These refuse to SERVE
        the outcome; nothing is rewritten and no stored price is mutated (gotcha #21).
      * WRITE side (3) -- ``tasks/polymarket.py`` at
        ``_resolve_market_probability_with_source`` and at ``_parent_outcome_data``,
        and ``tasks/futures_price_refresh.py`` at ``_write_prices`` (#6676's third
        writer, landed 2026-09-17). These DECLINE THE UPSERT, so the row is never
        written in the first place.

    ONE OF THE SIX RIDES THE HEAVY APP AND THE OTHER FIVE DO NOT, so notice 48 binds
    for part of a change here and not for the part a reader sees:

      * the 3 READ consumers are routes on the web dyno, and both Polymarket writers
        are reached from ``app.tasks.poll_polymarket_markets``, which is NOT in
        ``HEAVY_TASKS``. All five are live at the ordinary main-app release.
      * ``futures_price_refresh._write_prices`` is reached from
        ``app.tasks.refresh_stale_futures_prices``, which IS in ``HEAVY_TASKS``, so
        that writer does not change behaviour until ``bainluck-heavy`` carries the
        commit.

    MEASURE MEMBERSHIP AGAINST ``app.tasks.HEAVY_TASKS`` BY TASK NAME, NEVER BY
    GREPPING THE MODULE. The set is keyed on the registered Celery name in
    ``app/tasks/__init__.py`` -- ``app.tasks.refresh_stale_futures_prices`` -- which
    does not appear in ``futures_price_refresh.py`` at all; grepping that module for
    "heavy" returns only a boxing ticker and reads as a clean negative. An earlier
    revision of this docstring claimed all three writers were non-heavy on exactly
    that evidence, and it was wrong. Import the set and ask it.

    WHY THE REFRESH WRITER IS UNPAIRED while the two ingest ones pair this with
    :func:`is_fabricated_midpoint` (lane1b, #6676): it is shared by both venues, and
    the sibling is a WIDE-book test that also matches honest two-sided Kalshi lines
    whose price merely sits at their own midpoint. Pairing it there would freeze those
    as stale to catch a class this narrower predicate already reaches. It is a
    decision, not an omission to complete; the measured counts and the control that
    pins it live at that call site.

    ON A TWO-LEG MARKET THIS ANSWERS THE SAME FOR A LEG AND ITS TWIN, AND THAT IS A
    PROPERTY OF THE SHAPE RATHER THAN OF THE NUMBERS. The complement leg's book is
    ``(1 - ask, 1 - bid)``, whose spread is ``(1 - bid) - (1 - ask)`` = ``ask - bid``:
    identical, algebraically, for every book. Condition 3 is invariant the same way,
    the complement's midpoint distance being ``|(1 - p) - (1 - mid)|`` = ``|mid - p|``.
    So since #6727 a per-leg caller and a per-item caller agree.

    THAT INVARIANCE IS ALGEBRAIC, AND UNTIL #6676's FOURTH WRITER THE CODE DID NOT HAVE
    IT. The sweep this docstring used to cite -- "all 5,050 integer-cent books through
    ``complementary_book``: 0 disagreements" -- swept BOOKS with the price held fixed,
    so it never varied the one operand condition 3 is about and could not have found a
    condition-3 boundary. Swept properly, over all 509,949 (bid, ask, price) integer-cent
    TRIPLES with the writer's own arithmetic, the unrounded form disagreed on 10: four of
    them write a phantom complement the item-level caller passed. Rounding the distance
    (see ``_MIDPOINT_DISTANCE_DECIMALS``) takes that to 0, so the invariance is now the
    code's behaviour and not just the algebra's. A sweep that varies only the book will
    report 0 against either form and proves nothing -- vary the price.

    THAT WAS NOT TRUE OF THE TWO-BOUND FORM, WHICH IS WHY THE ITEM-LEVEL GUARD STAYS.
    Conditions 1-2 only survived the flip while ``EMPTY_BOOK_MAX_BID +
    EMPTY_BOOK_MIN_ASK == 1``, and summing to 1 *as written* did not save it: every
    caller derives the complement as ``1 - float(ask)`` with no rounding on the path,
    and ``1 - 0.95`` is ``0.050000000000000044`` -- above a 0.05 bid bound, escaping
    it. The same sweep finds 6 such legs at #5333's bounds and 3 at the pair before
    them, all at the boundary ask exactly. (A sweep that tidies the complement with
    ``round()`` reports that class as empty and is wrong; sweep with the writer's
    arithmetic.) Any return to two one-sided bounds reopens this, so callers keep
    asking the ITEM -- which is also the truer statement, since "this book is empty"
    is a fact about the market and not about which side of it you address.

    The consequence worth knowing before changing anything here: the write side is
    forward-only. Widening this predicate does not shrink the STORED class -- existing
    rows stay and go stale -- so an after-check that expects the stored count to fall
    is measuring the wrong thing. The read side is what a person sees change, and it
    changes the moment the release is live.
    """
    if probability is None:
        return False
    if not book_bounds_nothing(yes_bid, yes_ask):
        return False
    bid = float(yes_bid)
    ask = float(yes_ask)
    # Rounded for the same reason the spread compare above is, and at a precision that
    # is exact for BOTH operand columns rather than just the book's — see
    # `_MIDPOINT_DISTANCE_DECIMALS`. Unrounded, a distance of exactly one cent is
    # `0.010000000000000009` and the tolerance's own boundary rows escape it.
    distance = abs(float(probability) - (bid + ask) / 2)
    return (
        round(distance, _MIDPOINT_DISTANCE_DECIMALS) <= EMPTY_BOOK_MIDPOINT_TOLERANCE
    )


def is_bidless_empty_book_midpoint(
    probability: "float | None",
    yes_bid: "float | None",
    yes_ask: "float | None",
) -> bool:
    """:func:`is_empty_book_midpoint` for a book with NO bid recorded (#8916).

    The one-sided mirror, and deliberately a SEPARATE predicate: the six consumers
    of :func:`is_empty_book_midpoint` (three of them writers) keep its missing-side
    pass-through untouched. It mutates no stored price. Two callers: search (read
    side), and since 2026-10-04 the live poll's pregame pin, which declines to WRITE
    ``market_metadata.pregame_mark`` for such a leg and its twin (#9083, the Machado
    0.485 on NULL / 0.98) and leaves ``current_probability`` alone.

    Polymarket writes a bid-less leg's price as the midpoint of ``(0, ask)`` — on
    2026-09-26 every open ungraded bid-less leg with an ask sat on ``ask/2`` or was
    off it by a trade. So the missing bid IS the zero side of the book the price was
    computed from, and the question becomes #5247's own: does ``[0, ask]`` bound
    nothing, and is the price its centre? The same constants answer it — spread
    ``ask >= EMPTY_BOOK_MIN_SPREAD``, centre within ``EMPTY_BOOK_MIDPOINT_TOLERANCE``
    — so the reachable band is the lower half of #6727's, ``[0.44, 0.51]``, and a bid-less longshot
    (``ask 0.36 -> 0.18``, the lines #5247 kept) is unreachable by arithmetic.

    Specimen: market 61844344 *Ohio State vs. Iowa* served ``Spread -20.5 50%`` and
    ``Spread -5.5 50%`` on NULL / 0.99. Measured population: 243 legs, prices
    0.46-0.51, 23 with any trade evidence; of five checked on Gamma, one
    (Reds–Jays 1st-5 O/U 4.5, 0.51 on NULL/1.00) matches its last trade — a traded
    number whose book has since emptied is withdrawn, the same named cost #5333 took.
    """
    if yes_bid is not None or yes_ask is None:
        return False
    return is_empty_book_midpoint(probability, 0.0, yes_ask)


def bout_price_is_supported(sides: "Iterable[tuple]") -> bool:
    """May this two-sided bout show numbers at all? (#6777)

    WHAT A READER SAW. The **Power Slap 23** card on Discover led with
    *"Brandon Wilson 50% · Brian Ellis 49.5%"*. The two rows behind it, read on
    production 2026-09-17 (``futures_markets`` 61148613, source ``polymarket``,
    status open, both legs ungraded):

        outcome            served   bid / ask     last_updated
        Brandon Wilson     0.5000   0.02 / 0.99   2026-09-15 17:17Z
        Brian Ellis        0.4950   0.01 / 0.98   2026-09-15 17:17Z

    A 0.02/0.99 quote pair does not locate a price at 50%. What the row proves is
    exactly that and no more: whether this market has ever traded is UNKNOWN to us
    — ``volume`` is NULL and a NULL is not a zero (gotcha #53) — so nothing here
    reads volume, and "never traded" is not claimed anywhere in this function or
    its ship. The claim is the narrow one: *the book we hold does not support the
    number we display*.

    THE RULE IS NOT NEW AND IS NOT RE-DERIVED HERE. :func:`is_empty_book_midpoint`
    is #5247's shipped predicate with its own measured constants, already the
    single answer to this question at six call sites in two classes (see its
    docstring). This function is the CALL-SITE POLICY for a seventh shape — a
    BOUT — so the concept path consults the same predicate instead of growing a
    second parallel filter. No new threshold, no new constant, no new column: a
    wide spread alone does not refuse (condition 3 still demands the served price
    sit ON the midpoint) and a 50% alone does not refuse (condition 2 still
    demands the ≥ ``EMPTY_BOOK_MIN_SPREAD`` book).

    🔴 THE QUANTIFIER IS **ANY**, AND THAT IS THE WHOLE OF WHAT THIS ADDS. The
    six shipped call sites drop a LEG and let the container keep its honest rungs
    — right for a ladder, wrong for a bout. A bout is a two-sided question whose
    sides are one market's own pair; refusing Wilson and keeping Ellis leaves the
    card printing *"Brian Ellis 49.5%"* as its leader, which is #5333's defect
    ("the empty book's complement stops surviving alone at 51%") rebuilt one
    surface over, and #1860's before it. So one refused side refuses the pair.

    IT IS NOT MEASURED-INERT SAFETY THEATRE, THOUGH ON THE SPECIMEN IT IS INERT.
    #6727 proved the leg predicate answers the same for a leg and its algebraic
    complement, so a pair whose books are exact complements can never split — and
    the specimen's are (``1 − 0.99 = 0.01``, ``1 − 0.02 = 0.98``). But the two
    sides of a venue bout are two SEPARATE rows written by two upserts, not one
    row and its derived twin, so nothing guarantees they stay complementary. The
    ANY form is what makes the split case safe without anyone having to notice it.

    NO BLANKET DELETION, AND NO MANUFACTURED LEADER. A refusal here is a refusal
    to state numbers, never a refusal to state the bout: the caller keeps both
    fighters' names and drops only the two probabilities, which is the shape its
    own unpriced branch already produces (``[{"name": s, "probability": None}]``
    in ``event_combat._competitors``). A card does not lose its real bouts, and a
    card that can show no supported probability shows none — the existing
    ``_concept_can_render`` gate then does what it already does for the two UFC
    cards beside this one, which it suppresses correctly today.

    SETTLED MEANS SETTLED, BY CONSTRUCTION RATHER THAN BY EXEMPTION. A graded side
    carries 0 or 1, which is one whole midpoint-tolerance away from any book this
    predicate can reach, so condition 3 fails and the result is kept. The three
    arms of ``futures_unsupported_price`` need an explicit ``resolution_source``
    carve-out because they read a trade column; this reads three columns of one
    write and cannot see a settlement value as a quote.

    ``sides`` IS AN ITERABLE OF ``(probability, yes_bid, yes_ask)`` TRIPLES, in any
    order and of any length, because the caller's shape is not this module's
    business — a two-sided bout is two, and a caller holding one side has already
    failed its own "half a bout is not a bout" test. A side whose probability is
    NULL is not refused BY THIS RULE (the leg predicate returns False for it);
    whether an unpriced side makes the bout unrenderable is the caller's existing
    question and is deliberately left where it already lives, so the two causes
    stay separately measurable.

    🪤 WHERE THE EVIDENCE IS, WHICH DECIDES WHERE THE CALL GOES — the contract the
    concept path needs, stated rather than invented (#6777, Authority's half of
    codex's owner split; the integration half is Discover's):

    * ``event_combat._competitors`` and ``_fight_outcomes`` hold ORM
      ``FuturesOutcome`` rows, so ``current_yes_bid`` / ``current_yes_ask`` are
      already in hand. Refusing HERE is what makes the rest free: the envelope's
      ``primary.competitors``, its ``children`` rail and its ``evolution_market_id``
      are all derived from these two functions, so they inherit one refusal.
    * ``routes/feed._resolve_concept_leader`` and ``_bout_from_competitors`` are
      CACHE-ONLY by measurement (UX-P089/#1934) and the cached envelope carries no
      book columns at all. They therefore CANNOT ask this question themselves, and
      must not be given a DB read to do it — they inherit the refusal above, which
      is why the refusal must happen at the builder and not at the reader. Said
      plainly because the alternative contract (widen the envelope schema to carry
      bid/ask per competitor) is the one thing here that would be an invention.
    * ``event_combat._attach_headline_bouts`` is the ONE reader the envelope does
      not cover: it reads ``futures_outcomes`` directly and its ``headline_bout``
      WINS over the envelope pair at the gate. Its contract is two more columns in
      the SELECT it already runs — ``current_yes_bid``, ``current_yes_ask`` — which
      is not a second scan and does not touch LAT-P094's guard (that counts scans
      of ``futures_markets``; this reads the child table under an indexed
      ``market_id``).

    FORWARD-ONLY ON THE CACHE, AND THAT IS A COST WORTH ONE SENTENCE. Envelopes
    built before the release keep their unsupported number until they age out
    (5s fresh / 300s stale) or the warmer rebuilds them. No purge is needed and
    none is authorized; an after-check taken inside that window is measuring the
    cache, not the ship.

    READ-SIDE ONLY (gotcha #21). Nothing here mutates a stored price. The WRITER
    half of this class is #6676's, already live at three writers — which is
    precisely why this fossil survives: the guard that stops a new fabrication is
    what guarantees the old one is never overwritten.
    """
    for side in sides:
        probability, yes_bid, yes_ask = side
        if is_empty_book_midpoint(probability, yes_bid, yes_ask):
            return False
    return True


# A distribution over a MUTUALLY EXCLUSIVE field must still cover that field once the
# phantoms are gone. Alex's ruling (2026-08-07, on #1574): drop the card. A gapped
# exclusive ladder asserts something false by omission — Netflix keeping only its five
# edge buckets implies the stock will not close between $50 and $110, when the truth is
# that those buckets are merely unpriced.
#
# The band is definitional, not tuned: an exhaustive partition sums to 1. On the
# 2026-08-07 feed the nearest survivors were Oscars Best Casting at 0.600 (drops) and
# the Fed decision ladder at 1.02 (keeps), so any lower bound in (0.60, 1.02) is
# equivalent.
FEED_EXCLUSIVE_SUM_MIN = 0.75
FEED_EXCLUSIVE_SUM_MAX = 1.25

# A ladder needs at least two rungs to be a distribution. Amazon's week-of-Aug-3 card
# had 15 priced rungs, 14 of them phantom; one surviving rung is not a distribution.
_MIN_LADDER_REAL_OUTCOMES = 2


def phantom_book_leaves_nothing_real(
    *,
    book_outcomes: int,
    real_book_outcomes: int,
    is_exclusive: bool,
    survivor_probability_sum: "float | None",
) -> bool:
    """True if stripping fabricated midpoints leaves no honest card behind (#1574).

    Applies ONLY to markets that actually lost an outcome to a phantom — the caller
    checks that first, so a market with a healthy book is never judged here and a
    long-standing under-summing field is not newly suppressed.

    ``book_outcomes`` counts outcomes carrying any bid or ask; ``real_book_outcomes``
    counts those that survived. ``is_exclusive`` marks a mutually exclusive field
    (Polymarket negRisk), where the survivors must still sum to ~100%.
    """
    # Every tradeable price this market had was a phantom. Whatever remains is a
    # no-book complement ("No" at 0.5), which is not a price either.
    if real_book_outcomes == 0:
        return True
    # A multi-rung ladder reduced below two real rungs is no longer a distribution.
    if book_outcomes >= 3 and real_book_outcomes < _MIN_LADDER_REAL_OUTCOMES:
        return True
    # An exclusive field must still cover itself.
    if is_exclusive:
        if survivor_probability_sum is None:
            return True
        return not (
            FEED_EXCLUSIVE_SUM_MIN
            <= float(survivor_probability_sum)
            <= FEED_EXCLUSIVE_SUM_MAX
        )
    return False


def book_has_a_buyer(yes_bid: "float | None") -> bool:
    """True if somebody is bidding for this outcome above the empty-book floor.

    ``EMPTY_BOOK_MAX_BID`` is REUSED, not re-measured: a bid at or under 5c is the
    floor the venue quotes when there is no buyer, which is exactly what #5333
    measured for the event page's half of this idea. See
    :func:`classify_fabricated_book` for why this clause exists and why it lives
    there rather than in :func:`is_fabricated_midpoint`.
    """
    return yes_bid is not None and float(yes_bid) > EMPTY_BOOK_MAX_BID


def refuse_unbid_legs_that_outrank_a_bid_leg(
    outcomes: "list[tuple[float | None, float | None, float | None]]",
    already_refused: "list[bool]",
    *,
    field_is_mutually_exclusive: bool,
) -> "list[bool]":
    """Legs nobody is bidding for that outrank a leg somebody IS (#7808, half two).

    🔴 THE READER. `2027 US Open Men's Singles Winner`, photographed at 390px on
    2026-09-21, named **Jakub Mensik the 74% favourite** for a major two years out.
    The venue's own listing (read before any claim, notice 26/27: Kalshi
    `/events/KXATP-27USO?with_nested_markets=true`, 25 active markets) says what that
    number is: Mensik's book is **bid 4c / ask 74c**, his 0.74 is a single stale fill
    at the top of it, and the identical 74c ask sits on Zverev, Medvedev, Fritz, Fils,
    Jodar, Paul and Vacherot — one maker's blanket quote across the field, not a price
    per player. Sinner (bid 7c) and Alcaraz (bid 7c) are the only legs anyone is
    actually buying, at 31% and 27%. So the card named the one man nobody will pay 5c
    for and the field's own prices added up to 155%.

    THE CLAUSE, in one sentence: on a mutually exclusive field whose prices do not add
    up, a leg with no buyer may not outrank a leg that has one. It is the mirror of
    the #7808 clause directly above — that one says a leg with a real buyer is never
    ERASED, this one says a leg with no buyer is never PRINTED ABOVE one. Both turn on
    the same bid, which is the only number in these books that somebody stood behind.

    THREE GUARDS, AND EACH ONE IS A SPECIMEN THAT WOULD OTHERWISE BREAK:

    1. ``field_is_mutually_exclusive``. A FIELD WHOSE LEGS CAN ALL HAPPEN IS NOT A
       FIELD, and "this leg outranks one somebody is bidding for" means nothing on
       it. `Pro Football: 40+ Passing Touchdowns Season` is the case: ten
       quarterbacks, any number of whom can throw 40 in the same season, prices
       summing to 2.65, and Patrick Mahomes at 84% on a book that bids nothing.
       He is not a manufactured favourite — he is the likeliest of ten things that
       can all be true. Without this guard the card would tell a reader the man
       likeliest to throw 40 touchdowns is JARED GOFF, at 24%.

       MEASURED RATHER THAN ASSERTED, because on every cumulative specimen in the
       guard file — SpaceX summing to 8.00, NVIDIA to 3.31 — flipping this flag on
       changes NOTHING, and a guard whose stated defence is idle on every specimen
       it is tested against is not a guard. Over the 1,883 non-exclusive open
       fields that clear guard 2: 10 would have a leg hidden if this flag were
       ignored, on 6 of those this flag is the ONLY clause declining (guard 3
       catches the rest), and 4 of the 6 reach a reader's card — this one, `Which
       abortion-related measures will pass in 2026?`, DeVonta Smith's receiving
       yards and `Virslīga (Latvia): Teams relegated`. So it is load-bearing, and
       for six fields, not for the rung ladders an earlier draft of this comment
       claimed: a rung ladder reads as `numeric_outcome_ladder` and Discover
       suppresses that whole family before this function is ever asked.
    2. THE FIELD MUST ALREADY BE INCOHERENT (``sum > FEED_EXCLUSIVE_SUM_MAX``). A
       two-sided complement is the case: `Cam Skattebo: Rushing Yards O/U 29.5` serves
       Over 0.78 with NO bid and Under 0.22 bid-backed, so the bid test alone hides
       Over and leaves the card claiming "Under 22%" — the far-side landing this
       repo has been bitten by before. Over+Under = 1.00 exactly, so the field is
       coherent and this function returns before looking at a single leg.
    3. HIDING MUST REPAIR THE FIELD, OR NOTHING IS HIDDEN. The survivors must
       themselves land inside ``[FEED_EXCLUSIVE_SUM_MIN, FEED_EXCLUSIVE_SUM_MAX]``,
       the band this module already calls definitional. This is what makes the clause
       SELF-LIMITING rather than a knob: `New Orleans: Stage of Elimination` sums to
       1.41 and hiding "Regular Season" (0.61, no bid) leaves 0.80 — inside the band,
       so it IS repaired, and it is one of the three specimens below I am least sure of;
       `Carolina: Stage of Elimination` sums to 1.29, hiding its leader leaves 0.59,
       and the whole field is left exactly as it is. A field that cannot be made to
       add up is not a field this clause knows how to fix, so it does not touch it.

    MEASURED ON PRODUCTION 2026-09-21, over the 17,809 open markets priced in the last
    two days (`artifacts/d385-7808b/`). The first four rows are a SQL model of each
    successive guard, costed against the one before it; the last row is THIS FUNCTION,
    imported and run over the real rows of all 317 fields that reach its body, which
    is the only number the ship claims:

        bid test alone                     4,315 legs hidden, 283 cards dropped
        + exclusive fields only            2,292 legs hidden, 149 cards dropped
        + only legs outranking a bid leg     424 legs, 80 fields
        + field must be incoherent           395 legs, 51 fields
        + hiding must repair the field  ->  78 legs, 17 of 317 fields, 0 cards dropped

    ``verify_on_production_rows.py`` also runs eight controls — two NFL win-total
    ladders, two Polymarket O/U pairs, `California Attorney General winner?` (Bonta at
    99% on a 2c bid, a field that adds up and must keep its leader), `Carolina: Stage
    of Elimination`, `2027 Men's Rugby World Cup Winner`, `Koevermans vs. Akli` — and
    changes NOTHING on any of them.

    The 17 are named in `artifacts/d385-7808b/repairable_fields.txt`. Fourteen read as
    plain repairs — `Australian Open Women's Singles Winner` goes from Anisimova (no
    bid) to **Aryna Sabalenka**, `AFC #2 Seed` from the Jets to Buffalo, `NFC #7 Seed`
    from Philadelphia to San Francisco, `Top Fantasy D/ST` from the Vikings to the
    Texans. THREE I AM NOT SURE OF, named rather than buried: `New Orleans: Stage of
    Elimination` (Regular Season 61% → Wildcard Round — missing the playoffs may well
    be the true answer for that team), `Big 12: Passing Yards Leader` (Noah Fifita, a
    starting QB, → Scotty Fox Jr.) and `Lightweight Title on Dec 31, 2027?` (Makhachev
    → Tsarukyan). All three are fields whose own prices sum past 125%, so the card was
    not telling the truth before either; the claim here is that it tells it better,
    not that these three are certainly right.

    ``already_refused`` is the phantom mask this runs after, so both the incoherence
    test and the repair test are taken over the field as the card would ACTUALLY serve
    it. Returns a mask of ADDITIONAL refusals, all-False when it declines.
    """
    n = len(outcomes)
    declined = [False] * n
    if not field_is_mutually_exclusive:
        return declined

    def _p(i: int) -> "float | None":
        p = outcomes[i][0]
        return None if p is None else float(p)

    live = {
        i for i in range(n) if not already_refused[i] and _p(i) is not None
    }
    if sum(_p(i) for i in live) <= FEED_EXCLUSIVE_SUM_MAX:
        return declined

    bid_backed = [i for i in live if book_has_a_buyer(outcomes[i][1])]
    if not bid_backed:
        return declined
    best_bid_backed = max(_p(i) for i in bid_backed)

    def _outranks_a_buyer(i: int) -> bool:
        _p_i, bid, ask = outcomes[i]
        if bid is None and ask is None:
            # No order book at all — a model price (DataGolf, odds_api) or a derived
            # complement. Same pass-through :func:`is_fabricated_midpoint` gives it.
            return False
        spread = (1.0 if ask is None else float(ask)) - (
            0.0 if bid is None else float(bid)
        )
        if spread < FEED_PHANTOM_MIN_SPREAD:
            return False
        return not book_has_a_buyer(bid) and float(_p_i) > best_bid_backed

    mask = [i in live and _outranks_a_buyer(i) for i in range(n)]
    if not any(mask):
        return declined

    survivors = [i for i in live if not mask[i]]
    # Two surviving legs WITH a book is the same floor the drop arms in
    # :func:`phantom_book_leaves_nothing_real` use, so this clause can never be the
    # reason a card leaves the feed — it re-leads a card or it does nothing.
    if sum(1 for i in survivors if outcomes[i][1] is not None or outcomes[i][2] is not None) < 2:
        return declined
    if not (
        FEED_EXCLUSIVE_SUM_MIN
        <= sum(_p(i) for i in survivors)
        <= FEED_EXCLUSIVE_SUM_MAX
    ):
        return declined
    return mask


def classify_fabricated_book(
    outcomes: "list[tuple[float | None, float | None, float | None]]",
    *,
    is_exclusive: bool,
    field_is_mutually_exclusive: bool = False,
) -> "tuple[list[bool], bool]":
    """Decide a whole card's fate in one pure call (#1574).

    ``outcomes`` is ``[(probability, yes_bid, yes_ask), ...]``. Returns
    ``(keep_mask, drop_card)``: a per-outcome keep flag, and whether the card should
    be dropped from the feed entirely.

    Lives here rather than inline in ``routes/feed.py`` so the whole decision — not a
    re-implementation of it — is what the tests exercise.

    🔴 #7808: A LEG WITH A REAL BUYER IS NEVER ERASED FROM A CARD. The reader who
    forced this: `2027 US Open Men's Singles Winner`, photographed on production at
    390px on 2026-09-21, read "Jakub Mensik 74% · Casper Ruud 3% · Alexander Zverev
    1%" — Sinner (31%) and Alcaraz (27%), the field's 2nd and 3rd, were not on the
    card at all. Both quote a 7c bid; both prices sit on their book's midpoint, so
    :func:`is_fabricated_midpoint` removed them, while Ruud (bid 0.00, ask 0.57) and
    Zverev (bid 0.00, ask 0.74) — legs with NO buyer at any price — were kept, because
    their stored prices are last trades rather than midpoints. The rule was inverted
    in practice: it erased the two most tradeable legs and printed the two least.

    THE CLAUSE. An outcome is refused here only if the midpoint is fabricated AND
    nobody is bidding for it (:func:`book_has_a_buyer`). Strictly fewer refusals than
    before — the mask can only turn False→True, never True→False — so no card loses a
    leg it holds today.

    ⚠️ "AND THEREFORE NO CARD IS NEWLY DROPPED" DOES NOT FOLLOW, AND SAYING IT WOULD BE
    THE EASY LIE HERE. A wider mask raises ``survivor_probability_sum``, and on a
    MUTUALLY EXCLUSIVE field :func:`phantom_book_leaves_nothing_real` refuses a sum
    above ``FEED_EXCLUSIVE_SUM_MAX``. A spared leg can push a field from 1.20 to 1.51
    and drop a card that used to be served — ``test_a_spared_leg_can_still_drop_an_
    exclusive_card`` builds exactly that board, because a reachable path nobody has
    named is how the next defect gets called impossible. The other two drop arms
    (``real_book_outcomes == 0``, and a 3+ rung ladder left under two real rungs) can
    only relax. So the zero below is MEASURED, not structural — and the cohort it was
    measured over is not vacuous: of 3,075 open negRisk fields in the window, 20 are
    touched by this gate at all and 10 hold a leg this clause spares.

    MEASURED ON PRODUCTION 2026-09-21, over the 17,603 open markets priced in the last
    two days (`artifacts/d384-7808/population_diff.json`):

        outcomes hidden by this rule        2,047  ->  578
        markets where the card's favourite
          changes because of it               270  ->  0 hidden leaders with a buyer
        cards dropped whole, now kept         160
        cards newly dropped                     0

    The specimens behind those counts are not edge cases: "Lowest temperature in Cape
    Town on September 21?" named `11°C` (1.5%) as its favourite because the real 90%
    answer, `14°C`, was erased; the Copa Libertadores winner card was dropped whole.

    WHY THE BOUND IS 0.05 AND NOT MEASURED HERE. There is NO empty band in the bid
    dimension to cut in — the refused rows decay smoothly (48 rows at 0c, 184 at 1c,
    127, 105, 52, 62, 77, 49 … at 7c), so a bound picked off this population would be
    a knob. It is pinned instead from both sides by work already done: #1574's own
    acceptance specimens must stay refused, and their bids run 1c-4c (SpaceX 1c,
    Netflix 2c, the five Oscars phantoms 2-4c), which puts a floor under it; and
    ``EMPTY_BOOK_MAX_BID`` is the independently measured 5c bound #5333 argued for the
    event page's half of the same question. The two agree, so this ship introduces no
    new tuned number.

    WHY NOT IN :func:`is_fabricated_midpoint`. That predicate is shared with the
    Polymarket ingest, ``futures_unsupported_price`` and — through
    :func:`fabricated_midpoint_sql` — calibration's closing-line selection, none of
    which were measured here and none of which erase a row from a reader's field: they
    choose a price SOURCE, or withhold a number while keeping the leg. This function
    has exactly one caller, ``routes/feed.py``, and only its caller deletes the leg,
    so the clause belongs to the deletion, not to the definition of a midpoint.

    IT ALSO NARROWS A DISAGREEMENT BETWEEN TWO SURFACES (#7274). The detail page
    applies no such filter — `GET /api/futures/61308736` serves Sinner at 0.31 while
    the card printed a field he was not in — so a card that keeps him agrees with the
    page a tap away instead of contradicting it.
    """
    phantom = [
        is_fabricated_midpoint(p, b, a) and not book_has_a_buyer(b)
        for (p, b, a) in outcomes
    ]
    # #7808 half two: and a leg nobody is bidding for may not outrank one somebody is,
    # on a field whose prices do not add up. Runs AFTER the phantom mask and is handed
    # it, so its incoherence and repair tests see the field the card would serve.
    phantom = [
        ph or inverted
        for ph, inverted in zip(
            phantom,
            refuse_unbid_legs_that_outrank_a_bid_leg(
                outcomes,
                phantom,
                field_is_mutually_exclusive=field_is_mutually_exclusive,
            ),
        )
    ]
    keep_mask = [not x for x in phantom]
    if not any(phantom):
        # Untouched: a market with a healthy book is never judged, so a long-standing
        # under-summing field is not newly suppressed by this rule.
        return keep_mask, False

    def _has_book(idx: int) -> bool:
        return outcomes[idx][1] is not None or outcomes[idx][2] is not None

    drop = phantom_book_leaves_nothing_real(
        book_outcomes=sum(1 for i in range(len(outcomes)) if _has_book(i)),
        real_book_outcomes=sum(
            1 for i in range(len(outcomes)) if keep_mask[i] and _has_book(i)
        ),
        is_exclusive=is_exclusive,
        survivor_probability_sum=sum(
            float(outcomes[i][0])
            for i in range(len(outcomes))
            if keep_mask[i] and outcomes[i][0] is not None
        ),
    )
    return keep_mask, drop


# #8826: how many of a ladder card's leading rungs are read. Three is the card's
# printed arity — both serializers slice `[:3]` before `_apply_card_percents`, and a
# bundle row prints the first of those three.
TEMPLATED_LADDER_LEADING_RUNGS = 3


def is_templated_flat_ladder(
    outcomes: "Sequence[tuple[str, float | None, float | None, float | None]]",
    question: "str | None" = None,
) -> bool:
    """True if a ladder card's leading rungs are one copied, untraded quote (#8826).

    ``outcomes`` is ``[(name, probability, yes_bid, yes_ask), ...]`` in the order the
    card prints them (after the phantom, rank and incoherent-rung filters).

    The reader who forced this: page one's *Fed & Rates* bundle, 2026-09-26, printed
    ``Fed funds rate after Dec 2027 meeting? / Above 0.00% / 80%`` — a 20% chance of
    zero rates that no market states. Kalshi ``KXFED-27DEC`` quotes bid 0.60 / ask
    1.00 on every rung from 0.00% to 3.25%, 0 contracts in 24h: one market maker's
    standing quote copied down the ladder. We store its midpoint, 0.80, fourteen
    times, so the card's three legs read 80% / 80% / 80%.

    Every guard upstream is right on its own terms, which is why none caught it.
    :func:`classify_fabricated_book` spares a midpoint with a real buyer (#7808 — do
    not touch that clause; Sinner's 7c bid was a real leg), and the ladder law in
    ``ladder_monotonicity`` is non-strict (a flat run "is not a proof"). This asks
    the card-level question neither of them can: does anything the card shows come
    from a price somebody agreed on?

    ALL of these, or False:
      1. the outcome list is ONE cumulative ladder (``cumulative_outcome_ladder``) —
         a race whose top three tie is a different card and is not judged here;
      2. its leading ``TEMPLATED_LADDER_LEADING_RUNGS`` legs are all priced and
         print the SAME whole percent — the card shows no information;
      3. every one of those prices IS the midpoint of a wide book
         (:func:`is_fabricated_midpoint`) — nobody traded any of them.

    Two independent signals, deliberately. Flat alone would refuse a genuinely
    near-certain ladder (``Above 0% / 0.25% / 0.5%`` all traded at 99%); midpoint
    alone would re-open #7808. Together they describe a template, not a market.
    """
    from app.utils.graded_card import rendered_percent
    from app.utils.ladder_monotonicity import cumulative_outcome_ladder

    leading = list(outcomes[:TEMPLATED_LADDER_LEADING_RUNGS])
    if len(leading) < TEMPLATED_LADDER_LEADING_RUNGS:
        return False
    if any(probability is None for _, probability, _, _ in leading):
        return False
    if len({rendered_percent(probability) for _, probability, _, _ in leading}) != 1:
        return False
    if not all(
        is_fabricated_midpoint(probability, bid, ask)
        for _, probability, bid, ask in leading
    ):
        return False
    return (
        cumulative_outcome_ladder(
            [{"name": name or ""} for name, _, _, _ in outcomes],
            dates=True,
            question=question,
        )
        is not None
    )


def is_lone_midpoint_field(
    outcomes: "Sequence[tuple[float | None, float | None, float | None]]",
    mutually_exclusive: "bool | None",
) -> bool:
    """True if a one-winner field's ONLY price is the midpoint of a wide book (#8867).

    ``outcomes`` is ``[(probability, yes_bid, yes_ask), ...]`` for the legs the card
    would print (after every leg filter).

    The reader who forced this: page one, 2026-09-26, printed ``2027 Men's Rugby
    World Cup Winner / 80% South Africa / South Africa leads at 80%``. Kalshi
    ``KXRUGBYWC-27``: South Africa bid 0.60 / ask 0.99 on 312 contracts ever; the
    other 23 teams carry no bid at all, so we store no price for them. The 0.795
    is that one book's midpoint, and "leads" compares it with nothing.

    :func:`classify_fabricated_book` spares the leg on purpose — a 60c bid is a real
    buyer (#7808, do not touch that clause) — and a leg is all it can judge. This
    asks the card-level question: does the card show a field, or one quote?

    ALL of these, or False:
      1. the venue says exactly one leg can win (``mutually_exclusive`` is True) —
         unknown is not a claim;
      2. the card holds two or more legs and exactly ONE carries a price;
      3. that price IS the midpoint of a wide book (:func:`is_fabricated_midpoint`).

    A lone leg with a traded or tight price is spared (a real favourite quoted
    before the rest of the field is), and so is any field with a second price.
    """
    if mutually_exclusive is not True or len(outcomes) < 2:
        return False
    priced = [(p, bid, ask) for p, bid, ask in outcomes if p]
    if len(priced) != 1:
        return False
    return is_fabricated_midpoint(*priced[0])


def is_placeholder_flat_field(
    outcomes: "Sequence[tuple[float | None, float | None, float | None]]",
    mutually_exclusive: "bool | None",
) -> bool:
    """True when a mutually-exclusive field's leading three priced legs are identical
    unquoted placeholders whose probabilities sum above 100% (#11943).

    On 2026-11-03, ``TOTO Japan Classic Winner`` (``68977820``) printed three players
    at ``50%`` each (``150%`` across the top three) because Polymarket stored ``0.5``
    placeholders with ``current_yes_bid = None`` / ``current_yes_ask = None``. Genuine
    co-favorite fields (such as WTA Chennai at ``9.5%`` / ``9.5%`` / ``9.5%`` = ``28.5%``)
    or three-way fields with live order-book quotes are spared.
    """
    if mutually_exclusive is not True or len(outcomes) < 3:
        return False
    priced = [
        (float(p), bid, ask)
        for p, bid, ask in outcomes
        if p is not None and float(p) > 0
    ]
    if len(priced) < 3:
        return False
    leading = sorted(priced, key=lambda x: x[0], reverse=True)[:3]
    if len({round(p, 4) for p, _bid, _ask in leading}) != 1:
        return False
    if not all(bid is None and ask is None for _p, bid, ask in leading):
        return False
    return sum(p for p, _bid, _ask in leading) > 1.0


# #1004: unresolved markets whose leader is pinned at a dead extreme render as a
# lone "100%" (or "0%") card — the locked-near-certain junk class Manus flagged
# (split from #921; cf. gotcha #23). Suppress them UNLESS there's live interest:
# a genuine near-certain MOVER (a big 24h swing — e.g. it just jumped to 99% on
# news) or a high-volume market stays eligible.
FEED_LOCKED_CERTAIN_HIGH = 0.99  # leader rounds to 100%
FEED_LOCKED_CERTAIN_LOW = 0.01  # leader rounds to 0%
FEED_LOCKED_ALL_EXTREME_HIGH = 0.95  # #13093: every priced outcome >95% or <5%
FEED_LOCKED_ALL_EXTREME_LOW = 0.05
FEED_LOCKED_CERTAIN_KEEP_MOVE = 0.10  # >=10pt 24h swing = genuine mover
FEED_LOCKED_CERTAIN_KEEP_VOLUME = 25000.0  # live money = keep


def is_locked_near_certain(
    leader_probability: "float | None",
    max_abs_movement_24h: "float | None" = None,
    volume_24h: "float | None" = None,
    *,
    outcome_probabilities: "Sequence[float | None] | None" = None,
) -> bool:
    """True if an UNRESOLVED market is pinned at a dead-extreme price (#1004, #13093).

    Suppresses a market when EITHER:
      1. it has 2 or more priced outcomes and every priced outcome sits strictly
         outside ``[0.05, 0.95]`` (``> 0.95`` or ``< 0.05``, zero contested
         outcomes in ``[0.05, 0.95]``) unless it had a ``>= 10``-point 24h
         swing (#13093; one-outcome yes-or-no markets stay on rule 2), OR
      2. the leader alone sits at ``>= 0.99`` or ``<= 0.01`` with neither a ``>= 10``-pt
         24h swing nor high 24h volume (``>= 25,000``) (#1004).
    """
    is_genuine_mover = (
        max_abs_movement_24h is not None
        and abs(max_abs_movement_24h) >= FEED_LOCKED_CERTAIN_KEEP_MOVE
    )
    if outcome_probabilities is not None:
        priced = [float(p) for p in outcome_probabilities if p is not None]
        if len(priced) >= 2 and all(
            p > FEED_LOCKED_ALL_EXTREME_HIGH or p < FEED_LOCKED_ALL_EXTREME_LOW
            for p in priced
        ):
            return not is_genuine_mover

    if leader_probability is None:
        return False
    if not (
        leader_probability >= FEED_LOCKED_CERTAIN_HIGH
        or leader_probability <= FEED_LOCKED_CERTAIN_LOW
    ):
        return False
    # Genuine mover — a big recent swing is interesting even at a dead extreme.
    if is_genuine_mover:
        return False
    # Live money — high 24h volume means the market is actively traded.
    if volume_24h is not None and volume_24h >= FEED_LOCKED_CERTAIN_KEEP_VOLUME:
        return False
    return True


QualityClass = Literal["compelling", "normal", "low_quality", "suppress"]
EditorialArchetype = Literal[
    "world_event",
    "breaking_news",
    "tech_frontier",
    "macro_signal",
    "culture_moment",
    "health_weather_risk",
    "sports_story",
    "sports_drama",
    "big_public_company",
    "company_drama",
    "political_power",
    "big_name",
    "weird_news",
    "absurd_but_real",
    "other",
]


_MONTH_RE = (
    r"january|february|march|april|may|june|july|august|september|"
    r"october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec"
)

_NUMBER_RE = re.compile(r"[-+]?\$?\d+(?:,\d{3})*(?:\.\d+)?%?")

# Mapping for #N ranking placeholders — word form prevents the <num> pass
# from collapsing distinct rankings (e.g., #1 vs #2) into the same token.
_RANK_WORDS = {
    1: "one",
    2: "two",
    3: "three",
    4: "four",
    5: "five",
    6: "six",
    7: "seven",
    8: "eight",
    9: "nine",
    10: "ten",
}

_PRICE_BUCKET_RE = re.compile(
    r"\b("
    r"oil|crude|brent|wti|gas|natural gas|gold|silver|copper|"
    r"cattle|livestock|corn|wheat|soybeans?|coffee|cocoa|"
    r"s&p|s\s*&\s*p|nasdaq|dow|russell|stock|shares?|"
    r"treasury|yield|usd/jpy|eur/usd|gbp/usd|currency|forex|"
    r"bitcoin|btc|ethereum|eth|solana|sol|crypto|"
    r"cpi|inflation|fed funds|interest rate|mortgage rate"
    r")\b.*\b("
    r"between|range|close price|closing price|close above|close below|"
    r"at \d|above|below"
    r")\b",
    re.IGNORECASE,
)

_COMMODITY_DATED_PRICE_RE = re.compile(
    r"\b("
    r"oil|crude|brent|wti|natural gas|gasoline|cattle|livestock|"
    r"corn|wheat|soybeans?|coffee|cocoa|treasury|yield|"
    r"usd/jpy|eur/usd|gbp/usd"
    r")\b.*\b"
    r"(price|hit|close|settle)\b.*\b(on|in|this week|next week|by)\b",
    re.IGNORECASE,
)

_DATED_FINANCE_METRIC_RE = re.compile(
    r"\b(treasury|yield|inflation|cpi|ppi|usd/jpy|eur/usd|gbp/usd)\b"
    r".*\b(on|in|this week|next week|by)\b",
    re.IGNORECASE,
)

_DAILY_EQUITY_DIRECTION_RE = re.compile(
    r"\b("
    r"s&p\s*500|spx|spy|nasdaq|qqq|dow|russell|iwm|"
    r"nvidia|nvda|tesla|tsla|apple|aapl|microsoft|msft|"
    r"google|alphabet|googl|amazon|amzn|meta|netflix|nflx|"
    r"robinhood|hood|rocket lab|rklb|ewy|gme|gamestop"
    r")\b.*\b("
    r"up or down|closes? above|closes? below|close above|close below"
    r")\b.*\b("
    r"today|tomorrow|on|"
    rf"{_MONTH_RE}|"
    r"\d{1,2}/\d{1,2}"
    r")\b",
    re.IGNORECASE,
)

# #1579: the SAME filler family, matched by SHAPE instead of by asset roster.
#
# `_DAILY_EQUITY_DIRECTION_RE` above names its assets, so it only ever covers the
# slice of Polymarket's daily-direction product that somebody remembered to add.
# Measured on production 2026-08-07 it had drifted behind badly: of the open
# "Up or Down on <date>?" markets it missed every commodity (Gold XAUUSD, Silver
# XAGUSD, WTI, Natural Gas NG), every non-US index (DAX, FTSE 100 UKX, Hang Seng
# HSI, Nikkei 225 NIK, NYA) and a row of equities (COIN, MU, PLTR, ABNB, OPEN,
# MSTR). Four of the commodity ones reached the live feed at once, all printing
# exactly 50% — four identical coin flips, which is the duplicate-family and
# boring-rate target in one.
#
# The family's real signature is its TITLE SHAPE, which Polymarket generates
# uniformly: a parenthesised ticker, a direction phrase, and a date. Keying on
# that ends the drift — a new asset is covered the day it appears.
#
# It is deliberately NOT just "up or down + a date", which would over-fire. The
# parenthesised ticker is what excludes the neighbours measured on the same feed:
# "Berlin State Election: Turnout Up or Down?", "Canada's population Up or Down
# this year?" and the Pokemon-card family ("Charizard ex Up or Down: July") all
# lack one and are untouched here.
_TICKERED_DAILY_DIRECTION_RE = re.compile(
    r"\([A-Z0-9][A-Z0-9./&^-]{0,9}\)"  # (XAUUSD), (SPY), (EUR/USD), (NG)
    r".*?\b("
    r"up or down|closes? above|closes? below|close above|close below"
    r")\b.*\b("
    r"today|tomorrow|on|"
    rf"{_MONTH_RE}|"
    r"\d{1,2}/\d{1,2}"
    r")\b",
    re.IGNORECASE,
)

# #13645 follow-up: intraday asset price direction contracts on any asset
# (e.g. "WTI Crude Oil Up or Down - November 25, 1:15AM-1:30AM ET", BTC/ETH 15m,
# hourly asset Up or Down) — requires BOTH an "up or down" phrase and an intraday
# clock stamp/window or minute/hour window so election turnout / population / macro
# markets are untouched.
_INTRADAY_CLOCK_WINDOW_RE = re.compile(
    r"(?:"
    r"\b\d{1,2}:\d{2}\s*(?:AM|PM)?\s*(?:[-–—]\s*\d{1,2}:\d{2}\s*(?:AM|PM)?\s*)?"
    r"(?:ET|EST|EDT|PT|PST|PDT|CT|CST|CDT|MT|MST|MDT|UTC|GMT)?\b"
    r"|\b\d{1,2}\s*(?:AM|PM)\s*[-–—]\s*\d{1,2}(?::\d{2})?\s*(?:AM|PM)\b"
    r"|\b\d{1,2}\s*(?:AM|PM)\s*(?:ET|EST|EDT|PT|PST|PDT|CT|CST|CDT|MT|MST|MDT|UTC|GMT)\b"
    r"|\b(?:5|10|15|30|45|60)\s*(?:m|min|mins|minute|minutes)\b"
    r"|\b(?:1|2|4)\s*(?:h|hr|hrs|hour|hours)\b"
    r"|\b(?:fifteen|thirty)[-\s]+minute\b"
    r")",
    re.IGNORECASE,
)
_UP_OR_DOWN_PHRASE_RE = re.compile(r"\bup\s+or\s+down\b", re.IGNORECASE)
_DATED_DIRECTION_TAIL_RE = re.compile(
    rf"\b(?:today|tomorrow|on|{_MONTH_RE}|\d{{1,2}}/\d{{1,2}})\b",
    re.IGNORECASE,
)
_PARENTHESIZED_TICKER_RE = re.compile(r"\([A-Z0-9][A-Z0-9./&^-]{0,9}\)")
_INTRADAY_EXTRA_ASSET_RE = re.compile(
    r"\b("
    r"natural gas|gasoline|"
    r"bnb|binance coin|hyperliquid|hype|litecoin|ltc|sui|toncoin|ton|"
    r"avalanche|avax|chainlink|link|polkadot|dot|uniswap|uni|"
    r"usd/jpy|eur/usd|gbp/usd|usd/brl|usd/cad|aud/usd|usd/chf|"
    r"dax|ftse|nikkei|hang seng|palladium|platinum|aluminum"
    r")\b",
    re.IGNORECASE,
)


def is_intraday_asset_direction(name: "str | None") -> bool:
    """True if ``name`` is an intraday up-or-down price contract on an asset (#13645)."""
    if not name or _MACRO_EVENT_RE.search(name):
        return False
    if not (
        _UP_OR_DOWN_PHRASE_RE.search(name)
        and _INTRADAY_CLOCK_WINDOW_RE.search(name)
    ):
        return False
    return bool(
        _ASSET_CONTEXT_RE.search(name)
        or _INTRADAY_EXTRA_ASSET_RE.search(name)
        or _PARENTHESIZED_TICKER_RE.search(name)
    )


def is_daily_direction_filler(name: "str | None") -> bool:
    """True if ``name`` is a dated daily price-direction market (#1579).

    The union of the legacy asset roster and the shape rule, so callers get one
    answer and neither branch can be forgotten at a call site.
    """
    if not name:
        return False
    if (
        _DAILY_EQUITY_DIRECTION_RE.search(name)
        or _TICKERED_DAILY_DIRECTION_RE.search(name)
    ):
        return True
    return bool(
        not _MACRO_EVENT_RE.search(name)
        and _ASSET_CONTEXT_RE.search(name)
        and _UP_OR_DOWN_PHRASE_RE.search(name)
        and _DATED_DIRECTION_TAIL_RE.search(name)
    )


_WEATHER_BUCKET_RE = re.compile(
    r"\b("
    r"temperature|degrees?|rainfall|snowfall|precipitation|weather|"
    r"high temp|low temp|daily high|daily low"
    r")\b.*\b("
    r"between|above|below|over|under|at least|less than|more than|"
    rf"{_MONTH_RE}|\d{{1,2}}/\d{{1,2}}"
    r")\b",
    re.IGNORECASE,
)

_SOCIAL_FILLER_RE = re.compile(
    r"(# ?(posts|tweets|truths|views|likes|comments)"
    r"|photographed every"
    r"|(posts|tweets)\s+(" + _MONTH_RE + r")"
    r"|white house #"
    r"|what will .+ (say|post) (during|this week|on truth)"
    r"|will .+ (say|post) \".+\""
    r"|who will .+ (talk to|speak to)"
    r"|how many people will .+ endorse"
    r"|weekly streams"
    r"|runner-up .+ on spotify"
    r"|net worth on (" + _MONTH_RE + r")"
    r")",
    re.IGNORECASE,
)

_ENTERTAINMENT_METRIC_RE = re.compile(
    r"\b("
    r"streams up this week|weekly streams|album equivalent units|"
    r"weekly top (songs|albums)|"
    r"rank on the billboard|#[2-9]\d* on the billboard"
    r")\b",
    re.IGNORECASE,
)

# Kalshi alternative-data series: one market shell repeated per brand, where
# the subject is the ONLY token that varies. Matched against `_normalized_text`
# output (hence the literal `<month>` placeholder and the lowercase alphabet),
# not against the raw name.
#
# `family_key` defaults to the normalized name, so "costco credit card spend in
# <month>" and "sephora credit card spend in <month>" are two families of one
# and `exact_family_cap=1` never fires. Measured on production 2026-09-15
# through the web client's OWN query — `/api/feed?limit=20&offset=N&
# event_pct=0.15`, the pagination the page issues, `has_more=True` throughout —
# 14 of these cards were served: positions 37, 38, 60, 74, 75 (app downloads),
# 93, 95, 96, 101, 102, 105, 107 (credit card spend) and 115, 118 (AI
# adoption), adjacent at 37/38, 74/75, 95/96 and 101/102. 57 markets in the
# same three shells were `status='open'` at the time, so which brands surface
# is only a function of that hour's scores — the wall is structural rather than
# one bad afternoon. Keying on the metric phrase alone makes them one family
# each, and the cap then keeps the highest-scoring brand and drops the rest —
# the same move `_ENTERTAINMENT_METRIC_RE` already makes for streaming/chart
# metrics above.
#
# Three keys, not one: "credit card spend" and "app downloads" are different
# questions about different things, and `group(0)` yields one key per phrase.
_ALT_DATA_METRIC_RE = re.compile(
    r"\b(credit card spend|app downloads|ai adoption)\s+in\s+<month>"
)

# --- Alex interview 2026-06-15 rules (R2/R6/R8), audit-verifiable ----------
# R2: asset price-LEVEL markets are never interesting — "will <asset> close/
# trade/hit above/below $X" on stocks/crypto/commodities. Broader than the
# named-asset lists above (catches single tickers like META not listed there).
# A market must have BOTH an asset context AND a price threshold, and must NOT
# be a macro policy/EVENT market (those stay eligible per Alex).
_ASSET_CONTEXT_RE = re.compile(
    r"\b("
    r"stock|shares?|share price|etf|"
    r"bitcoin|btc|ethereum|eth|solana|sol|crypto|dogecoin|doge|xrp|cardano|ada|"
    r"oil|crude|brent|wti|gas|gold|silver|copper|cattle|livestock|corn|wheat|"
    r"soybeans?|coffee|cocoa|"
    r"s&p|s\s*&\s*p|spx|spy|nasdaq|qqq|dow|russell|iwm|"
    r"nvidia|nvda|tesla|tsla|apple|aapl|microsoft|msft|alphabet|googl|google|"
    r"amazon|amzn|meta|netflix|nflx|palantir|pltr|gamestop|gme|coinbase|coin|"
    r"microstrategy|mstr|robinhood|hood|rocket lab|rklb|strategy"
    r")\b",
    re.IGNORECASE,
)
_PRICE_THRESHOLD_RE = re.compile(
    r"(\$\s?\d[\d,]*(?:\.\d+)?\s?(?:k|m|bn|b|trillion|t)?\b"  # a $ amount
    r"|\b(above|below|over|under|past|exceeds?|reach(?:es)?|hit)\b\s+\$?\s?[\d,]+"  # 'above 6000'
    r"|\b(close|closing|trade|trading|finish|end|settle|reach|hit|be|stay|go|top)\b"
    r"[^?]{0,30}\b(above|below|over|under|past|at)\b[^?]{0,15}\d)",
    re.IGNORECASE,
)
# Macro policy/EVENT markets are a DIFFERENT category and stay eligible.
_MACRO_EVENT_RE = re.compile(
    r"\b("
    r"fed (rate|funds|decision|meeting|cut|hike|hold|chair)|"
    r"rate (cut|hike|decision|hold)|recession|soft landing|hard landing|"
    r"jobs report|unemployment rate|nonfarm|payrolls|gdp|"
    r"cpi (surprise|print|come|release|report)|inflation (surprise|print|report)|"
    r"debt ceiling|government shutdown|tariff|emergency rate"
    r")\b",
    re.IGNORECASE,
)


_NON_EQUITY_TICKER_ACRONYMS = frozenset(
    {
        "US",
        "UK",
        "EU",
        "UN",
        "NBA",
        "NFL",
        "NHL",
        "MLB",
        "UFC",
        "MLS",
        "EPL",
        "CFP",
        "GDP",
        "CPI",
        "PPI",
        "FOMC",
        "ECB",
        "BOJ",
        "BOE",
        "BOC",
        "RBA",
        "RBNZ",
        "LOW",
        "HIGH",
        "YOY",
        "QOQ",
        "MOM",
        "Q1",
        "Q2",
        "Q3",
        "Q4",
        "ET",
        "EDT",
        "EST",
        "PT",
        "PDT",
        "PST",
        "UTC",
        "CEO",
        "IPO",
        "AI",
        "EV",
        "GOP",
        "DNC",
        "PM",
        "AM",
        "PC",
        "TV",
        "NY",
        "LA",
        "DC",
        "WTO",
        "WHO",
        "DOJ",
        "SEC",
        "FCC",
        "FDA",
        "FTC",
        "FBI",
        "CIA",
        "IRS",
        "IMF",
        "NATO",
        "OPEC",
        "SPAC",
    }
)
_EQUITY_TICKER_PAREN_RE = re.compile(
    r"\b[A-Z][A-Za-z0-9.&',\-\s]{1,40}\s*\(([A-Z]{1,5})\)"
)
_EQUITY_TICKER_CATEGORIES = frozenset(
    {"economics", "finance", "business", "stocks", "markets"}
)
_EQUITY_PRICE_CONTEXT_RE = re.compile(
    r"(?:\b(?:stocks?|share\s+price|per\s+share|market\s+cap|earnings|revenue|eps|"
    r"valuation|price|closes?\s+(?:above|below|under|over|at|(?:the\s+)?week\s+of|\$)|"
    r"finish(?:es)?\s+(?:the\s+)?week\s+of)\b|\$\s*\d)",
    re.IGNORECASE,
)
_WEEKLY_STOCK_PRICE_RE = re.compile(
    r"(?:\bcloses?\s+(?:the\s+)?week\s+of\b"
    r"|\bfinish(?:es)?\s+the\s+week(?:\s+of)?\b"
    r"|\bhit\s+\((?:low|high)\)\s*\$\s?[\d,]+(?:\.\d+)?[^?]{0,40}\bweek\s+of\b"
    r"|\bweek\s+of\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}\b)",
    re.IGNORECASE,
)


def _equity_ticker_from_name(name: str, category: str | None = None) -> str | None:
    """Extract a parenthesized stock ticker like ``Micron (MU)`` (#13645).

    Restricted to finance/business categories or titles carrying an explicit
    price/stock context word so college/city tags like ``Miami (OH)`` or
    ``Georgia (UGA)`` never receive ``story:equity_ticker:*`` keys.
    """
    has_finance_category = (category or "").strip().lower() in _EQUITY_TICKER_CATEGORIES
    has_price_context = bool(_EQUITY_PRICE_CONTEXT_RE.search(name or ""))
    if not (has_finance_category or has_price_context):
        return None
    for match in _EQUITY_TICKER_PAREN_RE.finditer(name or ""):
        ticker = match.group(1)
        if ticker not in _NON_EQUITY_TICKER_ACRONYMS:
            return ticker
    return None


def _is_weekly_single_stock_price(name: str, category: str | None = None) -> bool:
    """Weekly single-stock price close/range/low-high cards (#13645, R2)."""
    if re.search(r"\bipo\b", name, re.IGNORECASE):
        return False
    if not _WEEKLY_STOCK_PRICE_RE.search(name):
        return False
    return bool(_equity_ticker_from_name(name, category) or _ASSET_CONTEXT_RE.search(name))


def _is_asset_price_level(name: str, category: str | None = None) -> bool:
    """R2 — asset price-LEVEL market (stocks/crypto/commodities ' above $X' or weekly stock ladders)."""
    if _MACRO_EVENT_RE.search(name):
        return False
    if _is_weekly_single_stock_price(name, category):
        return True
    return bool(_ASSET_CONTEXT_RE.search(name)) and bool(
        _PRICE_THRESHOLD_RE.search(name)
    )


# R8: "#1 yes, #2 no." A "will X be number one" market is eligible; runner-up /
# "#2" / non-winning-rank markets are downranked.
#
# ── #6949: THE ORDINAL-PLACE FORM IS THE ONE THE VENUES ACTUALLY WRITE ──
#
# R8 knew "second place" and "finish 2nd" but not the bare `<ordinal> Place`
# title Polymarket and Kalshi use ("Brazil Presidential Election First Round:
# 2nd Place"). Measured on production 2026-09-18 over the 228 open markets whose
# name carries an ordinal beside "place": the pre-#6949 pattern claimed 3 of
# them — the three that spell "second place" in words — and let the other 171
# non-#1 rows through as eligible. Two of those were the top of page one that
# morning (ids 129271 / 129272, served ranks 1 and 3, `compelling` +12 where R8
# intends -35), so a reader's first three cards were 1st, 2nd and 3rd place in
# one Brazilian election.
#
# "1st place" is a WINNER market and stays eligible, so the ordinal alternative
# is deliberately unguarded here and the exemption lives in `_NUMBER_ONE_RE`
# below — one guard for every alternative, and it covers a name that mentions
# both ("1st or 2nd place" is a top-2 market, not a runner-up). Both directions
# measured on the same 228 rows: 171 claimed, all genuinely non-#1; 0 of the 54
# rows naming 1st/first place claimed; 0 previously-claimed rows lost.
_NUMBER_ONE_RE = re.compile(
    r"(#\s?1\b|\bnumber one\b|\bno\.?\s?1\b|\btop of\b|\b(reach|hit|be|stay)\s+#?\s?1\b|"
    r"\b(1st|first)\s+(?:or\s+\d+(?:st|nd|rd|th)\s+)?place\b)",
    re.IGNORECASE,
)
_RUNNER_UP_RE = re.compile(
    r"(#\s?[2-9]\d*\b|\bnumber (two|three|four|five)\b|\bno\.?\s?[2-9]\b|"
    r"\brunner.?up\b|\bfinish (second|third|fourth|2nd|3rd|4th)\b|"
    r"\b(come|finish|place)\s+(in\s+)?(second|2nd)\b|\bsecond place\b|"
    r"\b\d+(st|nd|rd|th)\s+place\b|"
    r"\b(second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\s+place\b)",
    re.IGNORECASE,
)


_ARTWORK_LOT_SALE_RE = re.compile(
    r"\blot\s+[0-9a-z]+\b.*\bsale price\b",
    re.IGNORECASE,
)


def _is_runner_up_rank(name: str) -> bool:
    """R8 — non-#1 ranking market (runner-up / #2+); not a 'number one' market."""
    if _ARTWORK_LOT_SALE_RE.search(name):
        return False
    return bool(_RUNNER_UP_RE.search(name)) and not bool(_NUMBER_ONE_RE.search(name))


# R6: resolved SPORTS scores never surface (Alex gets them from ESPN). Needs the
# market/event status (threaded in from the scoring path).
_SPORTS_CATEGORIES = {
    "basketball",
    "football",
    "baseball",
    "hockey",
    "soccer",
    "golf",
    "tennis",
    "mma",
    "boxing",
    "cricket",
    "rugby",
    "motorsports",
    "esports",
    "lacrosse",
    "wrestling",
    "olympics",
    "cycling",
    "rodeo",
    "pickleball",
}


def _is_resolved_sports(status: str | None, category: str) -> bool:
    """R6 — a resolved/closed market in a sports category."""
    if (status or "").lower() not in ("resolved", "completed", "closed", "settled"):
        return False
    cat = (category or "").lower()
    return cat in _SPORTS_CATEGORIES or bool(_LOW_SIGNAL_SPORT_RE.search(cat))


# R3: novel sports framings — nationality / region / aggregate angles are
# interesting even when they aren't marquee games (Alex 2026-06-15, verbatim
# examples: "Will a Canadian team win the NHL Stanley Cup?", "Will a golfer from
# Europe or from Asia finish higher?"). These are NOT vanilla stat-line player
# props ("X scores 30+"). Gated on a sports category so it never matches non-
# sports ("a Canadian company"). A BOOST (→ compelling), never a suppression.
_SPORTS_NATIONALITY = (
    r"canadian|canada|american|european|europe|asian|asia|african|africa|"
    r"australian|british|britain|english|scottish|irish|mexican|japanese|"
    r"korean|chinese|international|foreign|non-?us|non-?american"
)
_SPORTS_NOVELTY_RE = re.compile(
    r"(?:"
    # "a/any <nationality> team|player|golfer|driver|... (to|will) win|finish|reach"
    r"\b(?:a|an|any)\s+(?:" + _SPORTS_NATIONALITY + r")\s+"
    r"(?:\w+\s+){0,2}?(?:team|nation|country|player|golfer|driver|"
    r"pitcher|rider|club|side|athlete)\b"
    r"|"
    # region-vs-region / "from Europe or Asia" aggregate framings
    r"\b(?:" + _SPORTS_NATIONALITY + r")\s+(?:or|vs\.?|versus)\s+"
    r"(?:" + _SPORTS_NATIONALITY + r")\b"
    r"|"
    r"\bfrom\s+(?:europe|asia|africa|north america|south america|"
    r"another (?:country|continent))\b"
    r")",
    re.IGNORECASE,
)


def _is_novel_sports_framing(name: str, category: str) -> bool:
    """R3 — novel sports framing (nationality/region/aggregate angle).

    A boost signal: these read as genuinely interesting even outside marquee
    games. Gated on a sports category to avoid matching non-sports nationality
    phrasing.
    """
    cat = (category or "").lower()
    if cat not in _SPORTS_CATEGORIES and not _LOW_SIGNAL_SPORT_RE.search(cat):
        return False
    return bool(_SPORTS_NOVELTY_RE.search(name))


_OBSCURE_PROCEDURAL_RE = re.compile(
    r"\b("
    r"reauthorize|committee|subcommittee|cloture|filibuster|"
    r"by-election|byelection|mayoral election|mayor election|mayor winner|"
    r"hackney|newham|lewisham|watford|doncaster|croydon|tower hamlets|"
    r"terrebone|chungche|andalusia|saxony|thuringia|hesse"
    r")\b",
    re.IGNORECASE,
)

# The 50 states + DC + PR, as ONE copy. #1885 needed this list a second time and
# the right move is a shared constant, not a paste: two enumerations of the same
# closed set drift, and the drift is invisible until a state goes missing from
# exactly one of them.
_US_STATE_ALT = (
    r"alabama|alaska|arizona|arkansas|california|colorado|connecticut|"
    r"delaware|florida|georgia|hawaii|idaho|illinois|indiana|iowa|kansas|"
    r"kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|"
    r"mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|"
    r"new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|"
    r"pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|"
    r"utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|"
    r"district of columbia|puerto rico"
)

_STATE_LEGISLATIVE_DISTRICT_RE = re.compile(
    rf"\b(?:(?:{_US_STATE_ALT})(?:['’]s)?\s+(?:state\s+)?|state\s+)"
    r"(?:house(?:\s+of\s+(?:delegates|representatives))?|senate|assembly)\s+"
    r"(?:district\b|\d+(?:st|nd|rd|th)?(?:\s+[\w'’-]+){0,3}\s+district\b"
    r"|[a-z][a-z'’.-]*(?:\s+[a-z][a-z'’.-]*){0,2}[-–]\d+\b)",
    re.IGNORECASE,
)


def is_us_state_legislative_district(title: str) -> bool:
    """Recognize state chamber districts from the office and district in the title."""
    return bool(_STATE_LEGISLATIVE_DISTRICT_RE.search(title))


_US_NAMED_ELECTION_OFFICE_RE = re.compile(
    rf"\b(?:{_US_STATE_ALT})(?:['’]s)?\s+(?:(?:state|u\.?s\.?|united states)\s+)?"
    r"(?:house|senate|assembly|governor|gubernatorial|lieutenant governor|"
    r"attorney general|secretary of state|mayor(?:al)?)\b"
    r"|\b(?:u\.?s\.?|united states)(?:['’]s)?\s+(?:(?:19|20)\d{2}\s+)?"
    r"(?:president(?:ial)?|house|senate|congress(?:ional)?)\b",
    re.IGNORECASE,
)


def names_us_election_office(title: str) -> bool:
    """Recognize a U.S. office from its jurisdiction and name."""
    return is_us_state_legislative_district(title) or bool(
        _US_NAMED_ELECTION_OFFICE_RE.search(title)
    )


# `AK-AL`, `TX-32` — a US congressional district, as ONE copy for the same
# reason `_US_STATE_ALT` above is one copy. #6936: this file carried the shape
# TWICE, and the second copy (the first alternative of
# `_REGIONAL_US_ELECTION_RE`) had drifted in both directions at once — it
# dropped the separator requirement AND sat inside an `re.IGNORECASE` block, so
# `[A-Z]{2}` matched lowercase and `[-\s]?` matched nothing. Any two letters
# beside a small number keyed as a congressional district.
#
# Measured over the 500 highest-volume open markets whose name can carry the
# shape: the loose copy claimed 91 rows, of which 64 are not districts —
# 59 esports fixtures (`BO1`/`BO3`/`BO5`: "Counter-Strike: MOUZ vs Natus Vincere
# (BO3)"), 4 dated commodity prices ("Brent crude oil price … at 5:00 PM EDT",
# which the `story:oil` arm twelve lines below would otherwise have claimed) and
# an AI benchmark ("… be 60% or higher"). The strict spelling claims 27 and all
# 27 are real district codes. Case-sensitivity ALONE does not do it: it removes
# the 5 lowercase hits and leaves all 59 `BO3`s, because those are already
# upper-case — the separator is what tells a district from a shorthand.
#
# The blast radius is not only the label a reader sees over a card group
# (#6936's specimen: four hurricane questions headed REGIONAL US ELECTIONS).
# `regional_election` forces `quality_class = "low_quality"` and the key carries
# a diversity cap of 1, so a mis-keyed esports or oil card spends the one slot a
# genuine local-election card should get.
#
# WHAT IS SHARED IS THE POSTAL CODE AND THE SEPARATOR, NOT THE WHOLE PATTERN,
# and the difference below is deliberate rather than the drift this repairs.
# The at-large arm (`AK-AL`) belongs to the SUB-NATIONAL key only: the regional
# arm runs first (`_story_key`, ~line 1990), so folding `AL` into it moves
# at-large seats out of `story:us_state_races`. CI said so —
# `test_us_congressional_districts` went red on exactly that, which is why the
# two suffixes are named separately here instead of collapsed into one.
_US_DISTRICT_CODE = r"\b[A-Z]{2}[-\s]"
_US_DISTRICT_NUMBERED_PATTERN = _US_DISTRICT_CODE + r"\d{1,2}\b"
_US_DISTRICT_PATTERN = _US_DISTRICT_CODE + r"(?:\d{1,2}|AL)\b"

_REGIONAL_US_ELECTION_RE = re.compile(
    r"("
    # Scoped `(?-i:…)` rather than dropping IGNORECASE from the whole pattern:
    # the office alternatives below are correct case-insensitively and must stay
    # that way. The two-letter postal code is what makes it a district rather
    # than a word, so only this alternative is case-sensitive.
    r"(?-i:" + _US_DISTRICT_NUMBERED_PATTERN + r")|"
    r"\b(state house|state senate|city council|county executive|school board)\b|"
    r"\b(republican|democratic|gop|dem)\s+(nominee|primary)\b|"
    r"\b(governor|senate|house)\s+(nominee|primary)\b|"
    r"\b(lieutenant governor|secretary of state)\b|"
    r"\b(state|" + _US_STATE_ALT + r")\s+attorney general\b"
    r")",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# #1885 — sub-national elections had NO story key, so the diversity cap could
# not see them as a family.
#
# The filed symptom was 11 of 30 cards on one page from the Taiwanese
# county-magistrate family. Re-measuring on 2026-08-17 found that family had
# rotated out and an identically-shaped one had taken its place (four Brazilian
# state governor/senate races on the same page) — which is the whole argument
# for keying on the OFFICE rather than on an enumerated place list. The existing
# `_OBSCURE_PROCEDURAL_RE` names Hackney, Saxony and Thuringia one by one; that
# is why nobody had heard of Taitung.
#
# Measured against 1,000 open election markets pulled from production
# (`futures_markets`, status=open, name ILIKE any of election/governor/
# magistrate/senate/mayor — TRUNCATED at the db-query 1,000-row cap and ordered
# by name, so the sample is alphabetically biased and is a design corpus, not a
# census): 566 of the 1,000 had NO story key at all.
#
# A uniform per-item penalty demotes such a family as a BLOCK; it does not break
# it up. Only a story key creates diversity, because only a key is something the
# cap can count.
_FOREIGN_SUBNATIONAL_OFFICE_RE = re.compile(
    r"\b(magistrate|prefectur\w*|provincial|chief minister|governador|"
    r"intendente|voivode|oblast|krai|prefect)\b",
    re.IGNORECASE,
)

_SUBNATIONAL_OFFICE_RE = re.compile(
    r"\b(governor|gubernatorial|senate|house|state assembly)\b", re.IGNORECASE
)

_ELECTION_EVENT_RE = re.compile(
    r"\b(election|winner|race|primary|runoff|nominee|matchup|advance|"
    r"1st place|2nd place|3rd place)\b",
    re.IGNORECASE,
)

_US_STATE_RE = re.compile(r"\b(" + _US_STATE_ALT + r")\b", re.IGNORECASE)

# `AK-AL`, `TX-32` — a US congressional district. Deliberately case-SENSITIVE:
# the two-letter postal code is what makes it a district rather than a word.
# Compiled from the shared `_US_DISTRICT_PATTERN` above, which is where that
# sentence is now enforced rather than merely stated (#6936).
_US_DISTRICT_RE = re.compile(_US_DISTRICT_PATTERN)

# Federal-level markers. A market carrying one is national, not sub-national, and
# must not be swept into either family. NOTE `federal` is deliberately ABSENT:
# "Federal District Governor Election Winner" is Brazil's Distrito Federal, and
# including the word misfiled it as American (caught while measuring, not after).
_US_FEDERAL_RE = re.compile(
    r"\b(u\.?s\.?|united states|congress|presidential|president|white house)\b",
    re.IGNORECASE,
)

# A capitalised place immediately before the office — "Amapá Governor",
# "Federal District Senate". The place must be capitalised (so "2028 Senate
# winner" is NOT read as a place named 2028) while the office is matched
# case-insensitively via a scoped inline flag (so "Ceará gubernatorial election"
# still lands). `[^\W\d_]` is a letter in any script, which is what carries the
# accented Brazilian and Mexican state names.
_PLACE_BEFORE_OFFICE_RE = re.compile(
    r"\b([A-Z][^\W\d_]+(?:\s+[A-Z][^\W\d_]+)?)\s+"
    r"(?i:governor|gubernatorial|senate|house|state assembly)\b"
)

# Central-bank governors are not elections. "Who will be the next Governor of
# the Bank of England?" satisfies office+event on the letter of it.
_BANK_GOVERNOR_RE = re.compile(
    r"\b(central bank|federal reserve|reserve bank|bank of)\b", re.IGNORECASE
)


def _subnational_election_story_key(name: str) -> str | None:
    """Story key for a sub-national election, or None if this is not one.

    Split out of `_story_key` so it is directly callable from tests — the #1885
    mechanism was PROVEN by calling `_story_key` in a REPL and reading `None`,
    and a fix for a defect found that way should keep the same probe available.
    """
    lower = name.lower()

    # A national presidential race is not a local election, however many
    # sub-national words its title carries ("Brazil Presidential Election First
    # Round: 1st Place in Acre" names a state and is still a national market).
    if "presidential" in lower:
        return None
    if _BANK_GOVERNOR_RE.search(name):
        return None

    # Arm A: offices that only exist sub-nationally and only outside the US.
    # This is the arm that catches the county-magistrate family #1885 filed,
    # and it caught the Russian oblast/krai families for free — which is the
    # point of keying on the office.
    if _FOREIGN_SUBNATIONAL_OFFICE_RE.search(name):
        return "story:foreign_local_elections"

    # Arm B: an office that exists in both, disambiguated by place. The US state
    # list is a CLOSED set and the world's first-level divisions are not, so the
    # closed set is the one enumerated and everything else falls out — the
    # inverse of the borough-by-borough list that missed Taitung.
    if _SUBNATIONAL_OFFICE_RE.search(name) and _ELECTION_EVENT_RE.search(name):
        if _US_STATE_RE.search(name) or _US_DISTRICT_RE.search(name):
            return "story:us_state_races"
        if _US_FEDERAL_RE.search(name):
            return None
        if _PLACE_BEFORE_OFFICE_RE.search(name):
            return "story:foreign_local_elections"

    return None



# #9877. One national presidential race, one story. Alex's September 30 feed
# (production, 390px) served "Brazil Presidential Election First Round Winner"
# at slot 7 and "Brazil Presidential Election" at slot 16, and he read the second
# as a duplicate of the first. Nothing counted them as one: the first computed no
# story key at all, and the second carried a PERSISTED single-member key
# (`story:brazil_presidential_election`) — the displacement the golf comment in
# `classify_market_quality` describes — so the story cap saw two unrelated
# families and the exact-family cap saw two different names. #4170's Kalshi /
# Polymarket pair ("Brazil Presidential election winner?" / "Brazil Presidential
# Election") is the same miss across venues.
#
# The key is the PLACE named directly before "presidential election", plus the
# edition year when the title states one. So Brazil and France never share a
# story, and an explicit edition never merges into another; a title that states
# no year ("Next French ...") keys without one, which can only fail to fold, never
# fold two editions together. The venues spell a country two ways (Kalshi
# "Bulgarian", Polymarket "Bulgaria"), so a demonym is mapped to its country; one
# the map does not know keys under itself, which again only fails to fold.
#
# Every arm above wins over this one — "Iranian presidential election" keeps
# `story:middle_east_conflict`, a Russian one `story:russia_ukraine`, a 2028 one
# `story:us_2028_election` — and US races are refused outright here, so the only
# markets this touches are ones that had no deterministic key before.
NATIONAL_PRESIDENTIAL_ELECTION_STORY_SUFFIX = "_presidential_election"

_PLACE_WORD = r"[A-Z](?:[^\W\d_]|\.)*(?:['’]s)?"
_NATIONAL_PRESIDENTIAL_ELECTION_RE = re.compile(
    r"(?:\b(?P<year>20\d\d)\s+)?"
    r"\b(?P<place>" + _PLACE_WORD + r"(?:\s+" + _PLACE_WORD + r"){0,2})"
    r"\s+(?i:presidential\s+elections?)\b"
)

# Capitalised words that can sit before the office without being a place.
_PRESIDENTIAL_PLACE_LEADERS = frozenset({"next", "the", "who", "will", "win"})

# Not a foreign national race: the US one, and the party labels of its primaries.
_PRESIDENTIAL_PLACE_REFUSED = frozenset(
    {
        "us",
        "u s",
        "usa",
        "united states",
        "america",
        "american",
        "democratic",
        "republican",
    }
)

_DEMONYM_TO_COUNTRY = {
    "argentine": "argentina",
    "argentinian": "argentina",
    "bolivian": "bolivia",
    "brazilian": "brazil",
    "bulgarian": "bulgaria",
    "cape verdean": "cape verde",
    "chilean": "chile",
    "colombian": "colombia",
    "costa rican": "costa rica",
    "ecuadorian": "ecuador",
    "french": "france",
    "gambian": "gambia",
    "ghanaian": "ghana",
    "kenyan": "kenya",
    "mexican": "mexico",
    "moldovan": "moldova",
    "mongolian": "mongolia",
    "nigerian": "nigeria",
    "peruvian": "peru",
    "philippine": "philippines",
    "polish": "poland",
    "portuguese": "portugal",
    "romanian": "romania",
    "russian": "russia",
    "serbian": "serbia",
    "south korean": "south korea",
    "korean": "south korea",
    "taiwanese": "taiwan",
    "turkish": "turkey",
    "ukrainian": "ukraine",
    "uruguayan": "uruguay",
    "venezuelan": "venezuela",
}


# #9877 after-check (production, 2026-10-01 05:21Z): with the venue pair folded,
# the opening feed still served Brazil's race twice — "Brazil Presidential
# Election First Round Winner" at slot 3 and "Will any presidential candidate win
# outright in the first round of the Brazil election?" at slot 15. The second
# never says "Brazil presidential election" as one phrase, so it keyed nothing.
# Over the 216 open titles that say "president" and "election" (05:3xZ) this
# shape is exactly two rows, Brazil and Bulgaria, both Polymarket. A first round
# is only ever a round of the race the title already calls presidential, so the
# place before "election" names that race.
_FIRST_ROUND_OF_ELECTION_RE = re.compile(
    r"\bfirst\s+round\s+of\s+(?i:the\s+)?"
    r"(?P<place>" + _PLACE_WORD + r"(?:\s+" + _PLACE_WORD + r"){0,2})"
    r"\s+(?i:elections?)\b"
)
_PRESIDENTIAL_WORD_RE = re.compile(r"\bpresidential\b", re.IGNORECASE)


def national_presidential_election_story_key(name: str) -> str | None:
    """``story:brazil_presidential_election`` for a non-US national presidential
    race, ``story:2027_france_presidential_election`` when the title names its
    edition, else ``None``."""
    match = _NATIONAL_PRESIDENTIAL_ELECTION_RE.search(name or "")
    if match is None and _PRESIDENTIAL_WORD_RE.search(name or ""):
        match = _FIRST_ROUND_OF_ELECTION_RE.search(name or "")
    if match is None:
        return None
    words = match.group("place").split()
    while words and words[0].lower() in _PRESIDENTIAL_PLACE_LEADERS:
        words.pop(0)
    if not words:
        return None
    place = re.sub(r"['’]s$", "", " ".join(words)).lower()
    if place.replace(".", " ").strip() in _PRESIDENTIAL_PLACE_REFUSED:
        return None
    place = _DEMONYM_TO_COUNTRY.get(place, place)
    slug = re.sub(r"[^\w]+", "_", place).strip("_")
    if not slug:
        return None
    year = match.groupdict().get("year")
    edition = f"{year}_" if year else ""
    return f"story:{edition}{slug}{NATIONAL_PRESIDENTIAL_ELECTION_STORY_SUFFIX}"


def is_national_presidential_election_story_key(story_key: str | None) -> bool:
    return bool(
        story_key
        and story_key.startswith("story:")
        and story_key.endswith(NATIONAL_PRESIDENTIAL_ELECTION_STORY_SUFFIX)
    )


# #10356 slice 1 (Alex, October 7). The #9877 cap seats ONE card per national
# presidential race, and it seated whichever member ranked highest — on the
# October 4 production build (r4 capture e93246d2) that was "Brazil Presidential
# Election First Round: 1st Place in Tocantins" (rank 106), one state's result,
# standing for the whole race while "Brazil Presidential Election First Round
# Winner" (104) and "Brazil Presidential Election" (91) waited in the overflow.
#
# Alex's rule: the overall-winner question represents the race; failing that, the
# first-round-winner question; failing both, today's choice exactly. These are
# the two kinds, and a title is one of them only by POSITIVE identification: the
# whole title is the race's own name plus nothing ("Brazil Presidential
# Election", "Brazil Presidential election winner?") or plus exactly "First Round
# Winner". A title that merely names no state is not national by that absence —
# "First Round: 3rd Place" and "win outright in the first round" are other
# propositions, and they keep competing exactly as before. The race is the story
# key the title itself computes, never `canonical_market_key` (every one of these
# rows carries `politics:US:championship:2026`, which identifies nothing).
NATIONAL_RACE_OVERALL_WINNER = "overall_winner"
NATIONAL_RACE_FIRST_ROUND_WINNER = "first_round_winner"

_NATIONAL_RACE_OVERALL_REST_RE = re.compile(r"(?:winner)?\s*\??", re.IGNORECASE)
_NATIONAL_RACE_FIRST_ROUND_REST_RE = re.compile(
    r"[:\-–—]?\s*first\s+round\s+winner\s*\??", re.IGNORECASE
)

#: Lower is preferred. A kind absent from this map is not a representative kind.
_NATIONAL_RACE_REPRESENTATIVE_ORDER = {
    NATIONAL_RACE_OVERALL_WINNER: 0,
    NATIONAL_RACE_FIRST_ROUND_WINNER: 1,
}


def national_race_representative_kind(
    name: str | None, story_key: str | None
) -> str | None:
    """Which national-race question ``name`` is, if it is the overall winner or
    the first-round winner of the race ``story_key`` names; else ``None``."""
    if not name or not is_national_presidential_election_story_key(story_key):
        return None
    # The title must name THIS race on its own — the same country and edition.
    if national_presidential_election_story_key(name) != story_key:
        return None
    match = _NATIONAL_PRESIDENTIAL_ELECTION_RE.search(name)
    if match is None or name[: match.start()].strip():
        return None
    rest = name[match.end() :].strip()
    if _NATIONAL_RACE_OVERALL_REST_RE.fullmatch(rest):
        return NATIONAL_RACE_OVERALL_WINNER
    if _NATIONAL_RACE_FIRST_ROUND_REST_RE.fullmatch(rest):
        return NATIONAL_RACE_FIRST_ROUND_WINNER
    return None


def _national_race_representatives(
    sorted_items: list[dict],
    *,
    exact_counts: dict[str, int],
    exact_family_cap: int = 1,
) -> dict[str, list[int]]:
    """``{story key: [id(item), ...]}`` — each national race's candidate
    representatives, most preferred first (#10356).

    Ordered by kind (overall winner before first-round winner), then by the
    cap's own rank order, so the first member of the most preferred kind leads.
    A race with no member of either kind has no entry and keeps today's choice.

    Only a family the caller's exact cap ALREADY refuses (``already_kept`` filled
    it) is left out here, because that refusal is certain. Whether an earlier
    item in this pool spends a family seat is NOT predicted: that item can itself
    be refused by its own full story, or held for its own race's representative,
    and then it spends nothing. ``diversify_quality_families`` runs the cap walk
    and moves a race to its next candidate only if the walk did not seat the one
    chosen.
    """
    ranked: dict[str, list[tuple[int, int, int]]] = {}
    for position, item in enumerate(sorted_items):
        family = item.get("_quality_family_key")
        if (
            family
            and exact_family_cap > 0
            and exact_counts.get(family, 0) >= exact_family_cap
        ):
            continue
        story = item.get("_quality_story_key")
        kind = national_race_representative_kind(
            (item.get("data") or {}).get("name"), story
        )
        if kind is None:
            continue
        ranked.setdefault(story, []).append(
            (_NATIONAL_RACE_REPRESENTATIVE_ORDER[kind], position, id(item))
        )
    return {
        story: [item_id for _order, _position, item_id in sorted(members)]
        for story, members in ranked.items()
    }


# Margin-of-victory + voter-turnout election markets — Alex product decision
# (2026-06-24). These two families flooded Discover: ~1,100 open variants, one
# per state/district (KXMIDTERMMOV-*, KXMIDTERMVOTETURN-*, ...), and Alex judged
# them "hard to imagine ever being interesting to any audience." They previously
# only got the weak -25 BORING_PENALTY (politics base 45 - 25 = 20 still cleared
# the 18.5 sports floor), so they survived and crowded the feed. Treatment: HARD
# EXCLUDE both families by default. The ONLY carve-out is US presidential turnout
# (see _is_us_presidential_turnout) — foreign presidential/parliamentary turnout
# (Zambia, Russia, New Zealand) stays suppressed.
#
# Margin: nearly all say "margin of victory" literally; the election-context
# branches catch variants ("LA mayoral primary: ... margin") while deliberately
# NOT matching finance margins ("Micron gross margin", "MicroStrategy margin
# called", "Sweetgreen profit margin"), which carry no election keyword.
_ELECTION_MARGIN_RE = re.compile(
    r"margin of victory"
    r"|\b(election|primary|runoff|midterm|senate|house|governor|gubernatorial"
    r"|presidential|congress(?:ional)?|district|electoral college|popular vote"
    r"|mayoral|parliament(?:ary)?|redistrict\w*)\b[^.]{0,40}\bmargin\b"
    r"|\bmargin\b[^.]{0,40}\b(election|primary|runoff|midterm|senate|house"
    r"|governor|gubernatorial|presidential|congress(?:ional)?|district)\b",
    re.IGNORECASE,
)
# "turnout" is election-specific in this catalog; plain word match is safe and
# catches the variants the old `voter turnout` literal missed ("U.S. House
# turnout?", "House Turnout", "Russia Parliamentary Election: Turnout").
_VOTER_TURNOUT_RE = re.compile(r"\bturnout\b", re.IGNORECASE)
# Belt-and-suspenders: the known margin/turnout ticker families. Name detection
# alone covers every current market, but tickers guard against future blank/odd
# names. Tokens chosen to avoid collisions (e.g. "MOVIE").
_MARGIN_TURNOUT_TICKER_RE = re.compile(
    r"(KXMOV|MIDTERMMOV|PRIMARYMOV|POPVOTEMOV|ECMOV|POPVOTEMARGIN"
    r"|VOTETURN|MIDTERMVOTETURN|PRIMARYTURNOUT|HOUSETURNOUT|TURNOUT)",
)


_PRES_TURNOUT_PRES_RE = re.compile(r"\bpresident")
_PRES_TURNOUT_US_RE = re.compile(r"\b(u\.?s\.?|united states|american)\b")


def _is_us_presidential_turnout(name: str) -> bool:
    """Carve-out: US presidential voter turnout may surface (Alex 2026-06-24).

    Must be US-specific so foreign presidential/parliamentary turnout
    (Zambia, Russia) stays suppressed.
    """
    low = (name or "").lower()
    if "turnout" not in low:
        return False
    if not _PRES_TURNOUT_PRES_RE.search(low):
        return False
    return bool(_PRES_TURNOUT_US_RE.search(low))


# Artist annual stream-count markets — Lane 2 Queue L2-2 (2026-06-24), the next
# over-represented mechanical family after margin/turnout (#968). ~60 open
# variants, one per artist (KXARTISTSTREAMS*): "Rihanna Streams in 2026", "Drake
# Streams in 2026", ... A number-guessing ladder of annual Spotify stream counts
# with no audience-facing story. The *weekly* variant was already suppressed by
# _ENTERTAINMENT_METRIC_RE; this is the same family, just the annual phrasing the
# regex missed, so entertainment base 40 survived (and big names like Drake even
# got the compelling boost). Hard-exclude, same as #968.
#
# Pattern is plural "streams in <year>" so it does NOT catch the legit carve-outs:
# awards ("Streamer of the Year", "Best ... Streamed Motion Picture"),
# competitions ("Most Watched Kick Streamer in June"), or industrial "comes on
# stream in <year>" idioms (singular "stream").
_STREAM_COUNT_RE = re.compile(r"\bstreams\s+in\s+\d{4}\b", re.IGNORECASE)
_STREAM_COUNT_TICKER_RE = re.compile(r"KXARTISTSTREAMS")

# Vote-percent ladders — Lane 2 Queue L2-3 (Alex 2026-06-24). "[Candidate] vote
# percent" per-candidate vote-share threshold markets (~54 open, ticker
# KXVOTEPRIMARY*) are the same mechanical ladder shape as margin-of-victory
# (#968): one row per candidate, no audience-facing story. Hard-exclude.
# False-positive-safe: requires the literal "vote percent / % of the vote /
# vote share" — does NOT catch approval ratings or poll shares of other things.
_VOTE_PERCENT_RE = re.compile(
    r"\bvote percent\b" r"|\bvote share\b" r"|\b(?:percent|%|\d+%)\s+of the vote\b",
    re.IGNORECASE,
)
_VOTE_PERCENT_TICKER_RE = re.compile(r"KXVOTEPRIMARY")

# Individual House-DISTRICT winner markets — Lane 2 Queue L2-3 (Alex 2026-06-24).
# "TN-09 House winner?" per-district races (~359 open, ticker KXHOUSERACE*) — one
# row per congressional district. Hard-exclude. The carve-out is by construction:
# the chamber-CONTROL market ("Which party will win the U.S. House?", ticker
# CONTROLH-*) carries no district code and no "House winner" phrasing, so it is
# NOT matched and stays eligible — likewise Senate/Governor/President major races.
_HOUSE_DISTRICT_RE = re.compile(
    r"\b[a-z]{2}-?\d{1,2}\b\s+house\s+winner",
    re.IGNORECASE,
)
_HOUSE_DISTRICT_TICKER_RE = re.compile(r"KXHOUSERACE")

# Nonfarm-payrolls jobs-number ladders — Lane 2 Queue L2-4 (Alex 2026-06-24:
# "GDP is potentially interesting. Payroll is not."). ~9 open monthly BLS jobs-
# number threshold markets (ticker KXPAYROLLS*). Hard-exclude. False-positive-
# safe: matches the unambiguous "nonfarm payroll(s)" metric (and the ticker),
# NOT "payroll tax" policy markets. GDP (KXGDPNOM*), Fed-rate, and CPI markets
# carry no "nonfarm payroll" text and a different ticker → stay eligible.
_PAYROLLS_RE = re.compile(r"\bnonfarm\s+payrolls?\b", re.IGNORECASE)
_PAYROLLS_TICKER_RE = re.compile(r"KXPAYROLLS")


def hard_excluded_family(
    market_name: str | None, external_id: str | None = None
) -> str | None:
    """Name the hard-excluded family this market belongs to, else ``None``.

    These are the five mechanical families Alex hard-excluded on 2026-06-24
    (#968, #971) — "hard to imagine a time when these would ever be interesting
    to any audience" — and they are the ``suppress`` arms above that are about
    the FAMILY rather than about legibility (anonymized outcomes) or settlement
    (resolved sports). Categorising by family is what lets a second surface ask
    the question without inheriting the rest of the ``suppress`` class.

    Why this exists next to ``classify_market_quality`` rather than inside it:
    the ruling was written against Discover's route, so ``/politics`` never
    inherited it and rendered 18 of its 60 cards from these families (#7321).
    The fix needs the FAMILY test alone — a category page must not also drop a
    market for being "obscure" or "low signal", which are Discover-ranking
    judgements, not statements that a card is unreadable.

    It reads the same compiled patterns the classifier reads, so the two cannot
    disagree about what a family IS.  ``TestHardExcludedFamilyAgreesWithClassifier``
    is what notices if the boolean composition ever drifts.

    Pure, name + ticker only: no outcomes needed, so a caller can gate a large
    pool without hydrating them.
    """
    name = market_name or ""
    ticker = external_id or ""

    margin_turnout = (
        bool(_ELECTION_MARGIN_RE.search(name))
        or bool(_VOTER_TURNOUT_RE.search(name))
        or bool(_MARGIN_TURNOUT_TICKER_RE.search(ticker))
    )
    if margin_turnout and not _is_us_presidential_turnout(name):
        return "margin_turnout_excluded"
    if _STREAM_COUNT_RE.search(name) or _STREAM_COUNT_TICKER_RE.search(ticker):
        return "stream_count_excluded"
    if _VOTE_PERCENT_RE.search(name) or _VOTE_PERCENT_TICKER_RE.search(ticker):
        return "vote_percent_excluded"
    if _HOUSE_DISTRICT_RE.search(name) or _HOUSE_DISTRICT_TICKER_RE.search(ticker):
        return "house_district_excluded"
    if _PAYROLLS_RE.search(name) or _PAYROLLS_TICKER_RE.search(ticker):
        return "payrolls_excluded"
    return None


_LOW_SIGNAL_SPORT_RE = re.compile(
    r"\b(table tennis|ping pong|wtt|badminton|snooker|darts|"
    r"esports|counter.?strike|cs2|csgo|valorant|league of legends|"
    r"dota|overwatch|call of duty|rocket league|blast slam)\b",
    re.IGNORECASE,
)

# ── ONE GOLF TOURNAMENT IS ONE STORY (#6423) ─────────────────────────────────
#
# A tour stop is sold by all three venues as the same tournament asked a dozen
# ways — winner, the cut, top-5/10/20, each round's leader, a hole-in-one, a
# playoff — so Discover dealt Biltmore Championship Asheville as SEVEN cards
# (three of them inside five slots) with `story_key = None` on every one. The
# only golf arm in this cascade named `truist championship`, which has 243
# markets and ZERO of them open: the one dial we had pointed at a tournament no
# reader can see, while two live floods (Biltmore 24 open, BMW PGA 15) ran
# uncapped.
#
# 🔴 THE KEY IS MINTED ON A GRAMMAR, NOT ON A NAME, AND THE MEASUREMENT IS WHY.
# Read all 81 open `llm_sport_category='golf'` markets by name: SEVEN of them
# are `PGA Award for Best Animated Theatrical Motion Picture?` and its
# siblings — Producers Guild awards misclassified as golf (the #4515 class) —
# plus `Will Anthropic sign the Open Weights ... letter?`. Any key that reaches
# for "PGA", or that derives a tournament by stripping a trailing phrase from
# whatever it is handed, folds four entertainment cards out of the feed FOR THE
# WRONG REASON and hides the misclassification instead of exposing it.
#
# So a key exists only where a tournament name is followed by a recognised golf
# QUESTION. Every Biltmore / BMW PGA / Nationwide / Amgen row carries one; no
# `PGA Award` row does, nor the Ryder Cup captains, nor the 3-Ball matchups,
# nor the "will X ever" novelties. The tournament name is shared verbatim
# across kalshi / polymarket / datagolf (only the separator and the tour prefix
# differ), which is what lets a name-derived key group a family cross-source.
_GOLF_TOUR_PREFIX_RE = re.compile(
    r"^(?:pga tour|dp world tour|liv golf|european tour|korn ferry tour)\s*:\s*",
    re.IGNORECASE,
)

_GOLF_QUESTION_SUFFIX_RE = re.compile(
    r"(?:\s*[:\-–]\s*|\s+)"
    r"(?:"
    r"winner"
    r"|(?:to\s+)?make the cut"
    r"|top\s+\d+(?:\s+finishers?|\s+finish)?"
    r"|end of round\s+\d+\s+leader"
    r"|(?:first|second|third|1st|2nd|3rd)\s+round\s+leader"
    r"|hole[-\s]?in[-\s]?one"
    r"|playoff"
    r"|albatross"
    r")"
    r"\s*\??\s*$",
    re.IGNORECASE,
)

# A remainder that opens like a question is a sentence, not a tournament
# ("Will Scottie Scheffler win the grand slam ...", "Golfers to win a Major").
_GOLF_NOT_A_TOURNAMENT_RE = re.compile(
    r"^(?:will|who|does|do|can|is|are|has|have|should|golfers?\b)\b",
    re.IGNORECASE,
)

#: Prefix for the per-tournament story keys minted below. Consumers key on the
#: PREFIX (the cap in `diversify_quality_families`, the label/question in
#: `discover_bundles`) because the tournament half is derived, so it can never
#: appear in a hand-written dict.
GOLF_TOURNAMENT_STORY_PREFIX = "story:golf_tournament:"


def golf_tournament_display_name(name: str) -> str | None:
    """The tournament VERBATIM from ``name``, or ``None`` if there is no golf question.

    Verbatim matters: this is what the bundle headline renders. The slug inside
    the story key cannot be un-slugified back into a name a reader recognises —
    `bmw_pga_championship` title-cases to "Bmw Pga Championship" and
    `nationwide_children_s_hospital_championship` to "Children S" — so the
    display name is cut from the venue's own string, apostrophes and acronyms
    intact, and never rebuilt from the key.
    """
    stripped = _GOLF_TOUR_PREFIX_RE.sub("", name or "").strip()
    tournament = _GOLF_QUESTION_SUFFIX_RE.sub("", stripped).strip(" :-–")
    if not tournament or tournament == stripped:
        return None
    if _GOLF_NOT_A_TOURNAMENT_RE.match(tournament):
        return None
    # One word is not a tournament name: it is whatever was left when the
    # question ate the rest ("Winner" -> ""), and grouping on it would put
    # unrelated stops in one family.
    if len([w for w in re.split(r"\s+", tournament) if w]) < 2:
        return None
    return tournament


def golf_tournament_story_key(name: str) -> str | None:
    """``story:golf_tournament:<slug>`` when ``name`` is "<tournament> <golf question>".

    Returns ``None`` — deliberately, and for most of the golf corpus — when the
    name carries no recognised golf question, which is the whole guard against
    the misclassified Producers Guild rows described above.
    """
    tournament = golf_tournament_display_name(name)
    if tournament is None:
        return None
    slug = re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", tournament.lower())).strip("_")
    return f"{GOLF_TOURNAMENT_STORY_PREFIX}{slug}" if slug else None


#: Prefix for the per-event UFC story keys minted below. Same shape, and for the
#: same reason, as `GOLF_TOURNAMENT_STORY_PREFIX`: the event number is DERIVED
#: from the market name, so it can never appear in a hand-written dict, and every
#: consumer (the cap in `diversify_quality_families`, the label/question in
#: `discover_bundles`) keys on the prefix instead.
#:
#: #2602/#6444. Before this, `\bufc\s+\d{3,}\b` matched "UFC 331" and then threw
#: the number away, returning one literal `story:ufc_events` for the whole
#: promotion. Two different real events — UFC 331 on September 19 and UFC 332 in
#: October — landed in one bucket headed "UFC" and asked "Who wins on the next
#: card?", which is not answerable about a set spanning two cards. Alex's
#: September 16 phone test read that as seven UFC cards with no event context.
#: The number the regex already matched IS the event identity; keeping it is the
#: whole fix.
UFC_EVENT_STORY_PREFIX = "story:ufc_event:"

#: Numbered UFC events only ("UFC 331"). A bare "UFC" with no number names no
#: single card — "Will Aljamain Sterling become UFC champion in 2026?" is a
#: season-long question, not a fight on a card — so those keep the generic
#: `story:ufc_events` key and are deliberately NOT folded into an event family.
#: Exactly three digits, and the trailing `\b` is load-bearing: the original
#: `\d{3,}` — and a `\d{3,4}` written while fixing it — both read the year in
#: "Will the UFC 2026 season sell out?" as card number 2026 and mint a story for
#: an event that does not exist. Three digits cannot match a year, because the
#: boundary after them fails against a fourth digit. Numbered UFC events are in
#: the 300s and arrive ~13 a year, so this holds until UFC 1000; a four-digit
#: card number needs a year exclusion here, not a wider quantifier.
_UFC_NUMBERED_EVENT_RE = re.compile(r"\bufc\s+(\d{3})\b", re.IGNORECASE)


def ufc_event_story_key(name: str) -> str | None:
    """``story:ufc_event:331`` when ``name`` names a numbered UFC event, else ``None``.

    Matches the fight rows ("UFC 331: Renato Moicano vs. Brian Ortega") and the
    off-card markets that name the same event ("Will Donald Trump attend UFC
    332?") alike — under notice 40 an off-card novelty belongs to its event's
    container, and the reader who taps "UFC 332" should find it there.
    """
    match = _UFC_NUMBERED_EVENT_RE.search(name or "")
    return f"{UFC_EVENT_STORY_PREFIX}{match.group(1)}" if match else None


def ufc_event_display_name(story_key: str) -> str | None:
    """``"UFC 331"`` for a per-event key, else ``None``.

    Unlike golf's slug — which cannot be un-slugified back into a name a reader
    recognises — a UFC event key carries only the number, so the display name is
    recovered losslessly here rather than stored twice. Minting and reading the
    key therefore stay in one module.
    """
    if not story_key.startswith(UFC_EVENT_STORY_PREFIX):
        return None
    number = story_key[len(UFC_EVENT_STORY_PREFIX) :]
    return f"UFC {number}" if number.isdigit() else None


_EPISODE_LEVEL_RE = re.compile(
    r"("
    r"S\d{1,2}E\d{1,2}"
    r"|season \d+.*(episode|elimination|eviction|week \d)"
    r"|episode \d+.*(elimination|eviction|winner)"
    r"|week \d+.*(?:elimination|eviction)"
    r")",
    re.IGNORECASE,
)

# Ticker-prefix suppression: numeric KPI/index threshold ladders
_SUPPRESS_TICKER_PREFIXES = (
    # Stock index ranges/levels
    "KXINX-",
    "KXINXY-",
    "KXNASDAQ100Y-",
    "KXINXU-",
    "KXINXMAXY-",
    "KXINXMINY-",
    # Company KPI thresholds
    "KXTSLA-",
    "KXMTN-",
    "KXFDX-",
    "KXF-",
    "KXMCD-",
    # Macro indicators
    "KXISMPMI-",
    "KXNOTE10-",
    "KXUSDM-",
    # Launch/production counts
    "KXSPACEXCOUNT-",
)

# Ticker-prefix boost: narrative-driven markets
_BOOST_TICKER_PREFIXES = (
    # IPO timing
    "KXWAYMO",
    "KXIPOANTHROPIC",
    "KXIPOSTARLINK",
    "KXIPO-",
    # CEO/leadership changes
    "KXAAPLCEOCHANGE",
    "KXTESLACEOCHANGE",
    "KXOPENAICEOCHANGE",
    "KXNEWROLEX",
    # M&A / acquisitions
    "KXTAKEOVERACQ",
    "KXACQUANNOUNCE",
    "KXACQANNOUNCE",
    "KXUSACOMPANYSTAKE",
    "KXCOMPANYSTAKE",
    # Product launches
    "KXIPHONERELEASE",
    "KXAPPLEFOLD",
    "KXPS6",
    # Cultural / fun
    "KXCOSTCOHOTDOG",
    "KXBEZELP",
    "KXNBAFINALSPRICE",
    "KXNFLXINCREASE",
    # AI milestones
    "KXAISTREAMSERIES",
    "KXOAIANTH",
    "KXLLM1",
)

_TOP_TIER_SOCCER_RE = re.compile(
    r"\b("
    r"premier league|epl|la liga|bundesliga|serie a|ligue 1|"
    r"champions league|ucl|europa league|mls|major league soccer|"
    r"world cup|copa america|copa libertadores|liga mx|"
    r"euro 20\d{2}|euros 20\d{2}|european championship"
    r")\b",
    re.IGNORECASE,
)

_SPORTS_PERSONNEL_RE = re.compile(
    r"\b("
    r"fired|fire|resign|resignation|step down|retire|retirement|"
    r"hired|hire|traded|suspended|suspension|benched|cut|released"
    r")\b",
    re.IGNORECASE,
)

_SPORTS_CONTEXT_RE = re.compile(
    r"\b("
    r"nba|wnba|nfl|mlb|nhl|ufc|pga|mls|epl|team|coach|player|manager|"
    r"next game|patriots|lakers|yankees|knicks|celtics|dodgers|cowboys"
    r")\b",
    re.IGNORECASE,
)

_OUTBREAK_RE = re.compile(
    r"\b("
    r"hantavirus|outbreak|pandemic|epidemic|bird flu|avian flu|h5n1|"
    r"covid|measles|ebola|mpox|fda|drug approval|vaccine"
    r")\b",
    re.IGNORECASE,
)

_COMPELLING_RE = re.compile(
    r"\b("
    r"war|invade|invasion|strike|ceasefire|peace deal|treaty|coup|"
    r"revolution|overthrow|regime|taiwan|ukraine|israel|iran|russia|china|"
    r"president|presidential|election|nominee|fed\s+(?:decision|rate|fund|cut|hike)|recession|rate cut|"
    r"hurricane|tornado|earthquake|wildfire|flood|"
    r"openai|gpt|claude|ai model|deepseek|gemini|ipo|bankrupt|earnings|"
    r"bitcoin|btc|ethereum|eth|crypto|"
    r"taylor swift|beyonce|drake|kardashian|musk|sam altman|pope|nobel|"
    r"super bowl|world cup|champions league|masters|olympics|"
    r"wimbledon|french open|australian open|us open|grand slam|"
    r"ufc \d{3,}|ufc.*(title|champion)|"
    r"nba finals?|wnba finals?|stanley cup|world series"
    r")\b",
    re.IGNORECASE,
)

_PUBLIC_COMPANY_RE = re.compile(
    r"\b("
    r"nvidia|nvda|tesla|tsla|apple|aapl|microsoft|msft|google|alphabet|googl|"
    r"amazon|amzn|meta|netflix|nflx|openai|anthropic|spacex|rocket lab|rklb|"
    r"wendy's|wen|fidelity national|fis|gamestop|gme|freeport|d-wave"
    r")\b",
    re.IGNORECASE,
)

_CULTURE_RE = re.compile(
    r"\b("
    r"super bowl|eurovision|survivor|academy|emmy|grammy|billboard|spotify|"
    r"album|song|movie|box office|oscars?|rott?en tomatoes|kimmel|taylor swift|"
    r"beyonce|drake|kardashian|iceman|pregnan(?:t|cy)|baby|bridesmaids?|"
    r"wedding|engaged|engagement|married|divorce"
    r")\b",
    re.IGNORECASE,
)

_WEIRD_NEWS_RE = re.compile(
    r"\b("
    r"apologize|arrested|aliens?|ufo|pope|nobel|jail|prison|pardon|"
    r"resign|fired|fire|scandal|banned"
    r")\b",
    re.IGNORECASE,
)

_ABSURD_BUT_REAL_RE = re.compile(
    r"\b("
    r"aliens?|ufo|extraterrestrial|bigfoot|loch ness|simulation|"
    r"will .+ apologize|will .+ say \"|what will .+ wear|"
    r"hot dog|nathan's|meme|memecoin|pregnan(?:t|cy)|"
    r"bridesmaids?|wedding|engaged|engagement|married|divorce"
    r")\b",
    re.IGNORECASE,
)

_BREAKING_NEWS_RE = re.compile(
    r"\b("
    r"diplomatic meeting|peace deal|nuclear deal|airspace|"
    r"ceasefire talks?|hostage deal|summit|visit china|surrender"
    r")\b",
    re.IGNORECASE,
)

_COMPANY_DRAMA_RE = re.compile(
    r"\b("
    r"lawsuit|case against|sue|sues|acquire|acquisition|merger|"
    r"bankrupt|bankruptcy|ipo|take a stake|antitrust|sec investigation"
    r")\b",
    re.IGNORECASE,
)

_BIG_NAME_RE = re.compile(
    r"\b("
    r"trump|biden|obama|musk|elon|sam altman|taylor swift|beyonce|"
    r"drake|kardashian|pope|putin|zelensky|xi jinping|netanyahu"
    r")\b",
    re.IGNORECASE,
)

_RUSSIA_WAR_TERRITORY_RE = re.compile(
    r"\b(russia|russian)\b.*\b("
    r"captur\w*|seiz\w*|occup\w*|annex\w*|advanc\w*|enter\w*|offensive|"
    r"territor\w*|frontline|oblast|donbas|donetsk|luhansk|kharkiv|sumy|"
    r"zaporizhzhia|zaporizhia|kherson|crimea|odesa|odessa|dnipro|pokrovsk|chasyv yar|kupiansk"
    r")\b",
    re.IGNORECASE,
)

# #7494 — the three halves of the `story:macro_rates` predicate, split out so the
# jurisdiction rule is readable at the call site (`_story_key`).
#
# The US central bank by name. Unambiguous, so it admits a market outright.
# `\bfed\b` does not match "feds" or "federal", which is why "federal" is absent:
# on this corpus it is student loans, federal courts and the federal government.
#
# DELIBERATELY NOT WIDENED, though the gap is real and measured: `fomc`,
# `federal reserve`, `pce` and `rate hikes?` would admit 14 more open markets
# (2026-09-20), and five of them are Fed-GOVERNANCE questions ("Will Trump end
# the Federal Reserve?") that would import a fresh caption mismatch — the very
# thing this change removes. Widening is additive and is its own ship; the claim
# here is one axis only, so that the before/after is a set of evictions and
# nothing else.
_US_CENTRAL_BANK_RE = re.compile(r"\bfed\b", re.IGNORECASE)

# The jurisdiction-blind price/rate vocabulary — unchanged from the single regex
# this replaced, except that `ecb` has moved to the exclusion list below, where a
# euro-area institution belongs. Every country on earth prints a CPI, so this may
# only admit a market once the negative test has passed.
_MACRO_PRICE_RATE_RE = re.compile(
    r"\b(rate cuts?|interest rates?|inflation|cpi|ppi)\b",
    re.IGNORECASE,
)

# Jurisdictions and central banks that are NOT the Fed. Drawn from the 206 open
# markets the predicate above actually matches on production (2026-09-20), not
# guessed: Argentina, Brazil, Canada, China, Colombia, the ECB/Euro Area,
# India, Japan, Mexico, Singapore, South Africa, South Korea and the UK all have
# live inflation or policy-rate markets. The rest of the list is the same class of
# publisher and costs nothing to name in advance. A market that says "US" as well
# as a foreign country ("Will US core inflation be above UK core inflation?") is a
# cross-country comparison, not an answer to "What does the Fed do next?", so it
# is excluded on purpose.
_NON_US_JURISDICTION_RE = re.compile(
    r"\b("
    r"ecb|european central bank|euro ?area|eurozone|lagarde|"
    r"boe|bank of england|bank of canada|boc|bank of japan|boj|"
    r"rbnz|reserve bank of (new zealand|australia|india)|rba|rbi|snb|riksbank|"
    r"pboc|people'?s bank of china|"
    r"argentina|argentine|brazil|brazilian|canada|canadian|chile|chilean|"
    r"china|chinese|colombia|colombian|egypt|france|french|germany|german|"
    r"greece|hungary|india|indian|indonesia|ireland|israel|italy|italian|"
    r"japan|japanese|kenya|malaysia|mexico|mexican|netherlands|new zealand|"
    r"nigeria|norway|pakistan|peru|philippines|poland|portugal|russia|russian|"
    r"saudi|singapore|south africa|south korea|korea|korean|spain|spanish|"
    r"sweden|switzerland|swiss|taiwan|thailand|turkey|t[uü]rkiye|"
    r"u\.?k\.?|uk|united kingdom|britain|british|england|scotland|"
    r"ukraine|venezuela|vietnam"
    r")\b",
    re.IGNORECASE,
)
_NON_US_CENTRAL_BANK_FULL_RE = re.compile(
    r"\b("
    r"bank of canada|reserve bank of (?:new zealand|australia|india)|"
    r"bank of england|bank of japan|european central bank|banxico|bank of mexico|"
    r"swiss national bank|riksbank|norges bank|people'?s bank of china|"
    r"central bank of (?:brazil|turkey|t[uü]rkiye|russia|chile|colombia|argentina|indonesia|korea)"
    r")\b",
    re.IGNORECASE,
)
_NON_US_CENTRAL_BANK_ACRONYM_RE = re.compile(
    r"\b(boc|rbnz|rba|rbi|boe|boj|ecb|snb|pboc)\b",
    re.IGNORECASE,
)
_CENTRAL_BANK_POLICY_CONTEXT_RE = re.compile(
    r"\b(rates?|interest\s+rates?|bps|basis\s+points?|cuts?|hikes?|holds?|"
    r"raises?|lowers?|policy|decisions?|meetings?|inflation|monetary)\b",
    re.IGNORECASE,
)


def _is_non_us_central_bank_policy(name: str) -> bool:
    """Match explicit foreign central banks, or bare acronyms beside policy words."""
    if _NON_US_CENTRAL_BANK_FULL_RE.search(name):
        return True
    return bool(_NON_US_CENTRAL_BANK_ACRONYM_RE.search(name)) and bool(
        _CENTRAL_BANK_POLICY_CONTEXT_RE.search(name)
    )


_MINOR_CONF_NAME_RE = re.compile(
    r"\b("
    r"sun belt|mid-american|mac|conference usa|c-?usa|mountain west|"
    r"american athletic|aac|missouri valley|big sky|colonial athletic|"
    r"swac|meac|ivy league|patriot league|southern conference|socon|"
    r"big south|ohio valley|southland|horizon league|summit league|"
    r"maac|america east|big west"
    r")\b",
    re.IGNORECASE,
)
_MINOR_CONF_TITLE_BERTH_PHRASE_RE = re.compile(
    r"\b(?:championship game|title game|conference championship|"
    r"(?:advance|qualify)\s+(?:to|for)\s+[^?]*championship)\b",
    re.IGNORECASE,
)
_POWER_CONF_OR_CFP_RE = re.compile(
    r"\b(college football playoff|cfp|national championship|"
    r"sec|big ten|big 10|big 12|big xii|acc|march madness|ncaa tournament)\b",
    re.IGNORECASE,
)
_REGIONAL_CONFLICT_TACTICAL_RE = re.compile(
    r"(?:"
    r"\bhouthis?\s+(?:enter|capture|seize|target|strike|attack|successfully\s+target)\b"
    r"|\benter\s+aden\b"
    r"|\btarget\s+shipping\b"
    r"|\bmilitary\s+action\s+against\s+yemen\b"
    r")",
    re.IGNORECASE,
)
_HEADLINE_CEASEFIRE_RE = re.compile(
    r"\b(ceasefire|peace deal|end (?:the )?war|regime falls?)\b",
    re.IGNORECASE,
)
EQUITY_TICKER_STORY_PREFIX = "story:equity_ticker:"
# Decision 408: A (Alex, 7:02 PM PT Tue Nov 24): all three weights ship on.
NON_US_MACRO_PENALTY = -20
MINOR_CONF_BERTH_PENALTY = -20
REGIONAL_CONFLICT_TACTICAL_PENALTY = -15

# #8742. `story:us_federal_power` is headed "Who holds power in Washington?", so
# its membership rule has to be about Washington — #7494's lesson, second family.
# The old arm was the bare vocabulary `attorney general|fbi director|save act|
# cabinet|supreme court|nomination|confirmed`, and on production (2026-09-25
# 23:23Z, Discover slot 10) it seated "Who will be the next to leave the Burnham
# Cabinet?" — the UK cabinet — under that sentence. Measured by running
# `_story_key` over every open market that evening: 96 members, of which the
# sentence was false of roughly half —
#
#   `confirmed` in any sense   Kylie Jenner / Rihanna / Nara Smith "confirmed
#                              pregnant", "Madison Beer and Justin Herbert
#                              confirmed married", "Adam Back confirmed to be
#                              Satoshi", "Ebola: new country confirmed", "Ren
#                              Zhengfei confirmed outside China", Epstein x4
#   a STATE office             Texas / Ohio / Wisconsin / Montana / Alabama /
#                              Washington-state Supreme Court seats, "Illinois
#                              Republican Attorney General nominee?"
#   another country            both Burnham Cabinet markets, Brazil's Supreme
#                              Court (de Moraes x2, Lula's nomination x2)
#
# So three narrowings, each keyed on what the sentence claims:
#   1. `confirmed` counts only in the Senate sense — next to an office ("confirmed
#      as FDA Commissioner", "Labor Secretary pick be confirmed", "federal judges
#      will be confirmed"). Every other `confirmed` in the corpus is gossip or news.
#   2. A state name directly before the court or AG office is a state office.
#      Directly before, not anywhere: "Will the Supreme Court hear Texas's case?"
#      is still a Washington question.
#   3. A foreign jurisdiction anywhere excludes (the #7494 negative test, same
#      list) — EXCEPT for an ambassador, who is named by the country they are sent
#      to ("U.S. Ambassador to Saudi Arabia" is a Senate confirmation). And a
#      cabinet named for a leader who is not a US one ("the Burnham Cabinet") is
#      another government's cabinet; the leader's name is the only jurisdiction
#      that market states.
#
# An excluded market keeps no story key here and falls through the cascade, as
# #7494's do. Measured over that same population: 41 of the 96 leave, every one of
# them wrongly seated, and all 41 fall through to `None` (the state court seats are
# not an office `_subnational_election_story_key` knows) — so each competes as its
# own card, still capped by `_quality_family_key`, and is re-homed into no sentence
# we have not written. The new arms can only evict: each still requires a word the
# old arm required, and nothing earlier in the cascade moved.
#
# 4. (CERT-3524's repair) "Will Lula announce nomination of a Supreme Court
#    minister by...?" states no country — only its siblings say Brazil — so arm 3
#    cannot see it. Its office can: Washington has no ministers. A justice is a
#    justice, a secretary a secretary; "minister" is the title of the office in
#    every government that is not the US one (Brazil's STF, every cabinet with a
#    prime minister). So the office word excludes, and a list of foreign leaders
#    (a second vocabulary to keep in step) is not needed. The US question of the
#    same shape — "Will Trump announce nomination of a Supreme Court justice" —
#    names a justice and stays. Over the 167 open markets the old vocabulary
#    matched (2026-09-26 00:1xZ) "minister" appears in exactly the three Lula
#    rows.
_FEDERAL_OFFICE_ALT = (
    r"secretary|ambassador|commissioner|director|attorney|judges?|justices?|"
    r"pick|nominee|chair|administrator"
)
_US_FEDERAL_POWER_RE = re.compile(
    r"\b(attorney general|fbi director|save act|cabinet|supreme court|nomination)\b"
    r"|\bconfirmed\s+as\b.{0,25}\b(" + _FEDERAL_OFFICE_ALT + r")\b"
    r"|\b(" + _FEDERAL_OFFICE_ALT + r")\b.{0,30}\bconfirmed\b",
    re.IGNORECASE,
)
_STATE_OFFICE_RE = re.compile(
    r"\b(" + _US_STATE_ALT + r")(['’]s)?\s+((republican|democratic)\s+)?"
    r"(supreme court|attorney general)\b",
    re.IGNORECASE,
)
#: Case-sensitive on purpose: the capital is what makes "Burnham" a name. The
#: leading `\s` keeps a title's first word (always capitalised) out of it.
_OTHER_LEADERS_CABINET_RE = re.compile(
    r"\s(?!(?:Trump|Vance|Biden|Harris|Obama)\b)[A-Z][a-z]+(?:['’]s)?\s+[Cc]abinet\b"
)
_AMBASSADOR_RE = re.compile(r"\bambassador\b", re.IGNORECASE)
_NON_US_OFFICE_RE = re.compile(r"\bministers?\b", re.IGNORECASE)
#: 5. A PARTY's nomination is a primary, not an office Washington fills: nobody
#: holds power by leading the Democratic field on October 31. The #8742
#: docstring names that row as a slot-10 defect and the first cut kept it; the
#: served page then showed its race twice — AOC at 53% under "Who holds power in
#: Washington?", Ossoff at 17% under "Who wins in 2028?". The party word must sit
#: directly before `nomination`, so "Trump's Supreme Court nomination" stays.
_PARTY_NOMINATION_RE = re.compile(
    r"\b(gop|republican|democratic|democrat|party|presidential)\s+"
    r"(presidential\s+)?nomination\b",
    re.IGNORECASE,
)


def _is_us_federal_power(name: str) -> bool:
    """Is this market an answer to "Who holds power in Washington?" (#8742)."""
    lower = name.lower()
    if not _US_FEDERAL_POWER_RE.search(lower):
        return False
    if _STATE_OFFICE_RE.search(name) or _OTHER_LEADERS_CABINET_RE.search(name):
        return False
    if _NON_US_OFFICE_RE.search(lower) or _PARTY_NOMINATION_RE.search(lower):
        return False
    if _NON_US_JURISDICTION_RE.search(lower) and not _AMBASSADOR_RE.search(lower):
        return False
    return True

_STOPWORDS = {
    "will",
    "the",
    "a",
    "an",
    "to",
    "of",
    "in",
    "on",
    "by",
    "at",
    "for",
    "be",
    "is",
    "are",
    "and",
    "or",
    "with",
    "between",
    "above",
    "below",
    "over",
    "under",
    "than",
    "next",
    "this",
    "month",
    "week",
    "day",
}

_GENERIC_HEADLINES = {
    None,
    "",
    "Big odds movement",
    "Odds moving",
    "Odds shifted",
    "Big shift from opening",
    "New favorite",
    "Resolving soon",
    # #4805: the 30d headline is imported, not spelled — see the note beside its
    # definition. The set MEMBERSHIP is unchanged by that ship: the string this
    # entry names is the same headline it named before, under its new wording.
    #
    # DELIBERATELY NOT ADDED: `RESOLVING_WITHIN_WEEK_HEADLINE`. The 7d headline
    # was never a member either, and adding it would newly mark a class of cards
    # generic — a ranking change riding a copy fix, which is the one thing that
    # makes the copy fix's own acceptance unmeasurable. Filed as the #4805
    # follow-up instead.
    RESOLVING_WITHIN_MONTH_HEADLINE,
    # (#4842 adds no entry, because it emits no headline: the two day rungs are
    # CAPTION rungs. Nothing this set classifies changes — which is the whole
    # design, for the reason the refusal above gives.)
    "Multi-source",
}

#: Headlines that are a state word and nothing else. Each is true, and none of
#: them is an explanation: "Live" tells a reader the game is on, not what the card
#: teaches them. A state word explains a card only when the copy underneath it
#: says something (#4169 — the blank hero of #4150 scored as explained because
#: `bool("Live" or "")` is True).
_STATUS_ONLY_HEADLINES = frozenset(
    {
        "live",
        "final",
        "upcoming",
        "scheduled",
        "in progress",
        "halftime",
        "postponed",
        "delayed",
        "tbd",
    }
)


@dataclass(frozen=True)
class MarketQuality:
    quality_class: QualityClass
    family_key: str
    story_key: str | None = None
    reasons: list[str] = field(default_factory=list)
    is_ladder_or_bucket: bool = False
    is_narrow_range: bool = False
    has_named_salient_entity: bool = False
    explanation_required: bool = False


_NORM_URL_RE = re.compile(r"https?://\S+")
_NORM_RANK_RE = re.compile(r"#(\d{1,2})\b")
_NORM_NUM_RE = re.compile(r"\$?\d+(?:,\d{3})*(?:\.\d+)?%?")
_NORM_MONTH_RE = re.compile(rf"\b({_MONTH_RE})\b")
_NORM_YEAR_RE = re.compile(r"\b\d{4}\b")
_NORM_NON_ALNUM_RE = re.compile(r"[^a-z0-9<>]+")
_NORM_WS_RE = re.compile(r"\s+")
_PROPER_TOKENS_RE = re.compile(r"\b[A-Z][a-z]{2,}\b")


def _replace_norm_rank(match: re.Match[str]) -> str:
    rank = int(match.group(1))
    return f"<rank{_RANK_WORDS[rank]}>" if rank in _RANK_WORDS else "<rankother>"


@lru_cache(maxsize=4096)
def _normalized_text(text: str) -> str:
    text = text.lower()
    text = _NORM_URL_RE.sub(" ", text)
    # Preserve #N ranking patterns (e.g., "#1 Netflix Show" vs "#2 Netflix
    # Show") so that different rankings get distinct family keys. Without
    # this, both collapse to "<num> netflix show" and dedup kills one.
    # Use a non-numeric placeholder so the subsequent <num> pass won't eat it.
    text = _NORM_RANK_RE.sub(_replace_norm_rank, text)
    text = _NORM_NUM_RE.sub("<num>", text)
    text = _NORM_MONTH_RE.sub("<month>", text)
    text = _NORM_YEAR_RE.sub("<year>", text)
    text = _NORM_NON_ALNUM_RE.sub(" ", text)
    return _NORM_WS_RE.sub(" ", text).strip()


def _numbers(text: str) -> list[float]:
    vals: list[float] = []
    for match in _NUMBER_RE.findall(text):
        cleaned = match.replace("$", "").replace(",", "").replace("%", "")
        try:
            vals.append(float(cleaned))
        except ValueError:
            continue
    return vals


def _is_narrow_range(text: str) -> bool:
    vals = _numbers(text)
    if len(vals) < 2:
        return False
    for a, b in zip(vals, vals[1:]):
        lo, hi = sorted((abs(a), abs(b)))
        if hi == 0:
            continue
        width = hi - lo
        if width <= 1.0 or width / hi <= 0.02:
            return True
    return False


# #1958 — the OFFICE is not an ENTITY. "Maine State Senate winner?" carries
# three proper-case tokens (Maine / State / Senate) and none of them names a
# person, team, company or place-as-subject: they name the seat being contested.
# The salience test was written for "people, teams, companies, places, and
# diseases" and these tokens are governmental boilerplate that happens to be
# title-cased, so it returns True on a card with no salient entity at all.
#
# Scoped deliberately to the regional-election path (`_has_named_salient_entity`
# keeps its full vocabulary everywhere else). A global stopword would also drop
# "Supreme Court", "Federal Reserve" and every other institution that IS the
# subject of its market — the defect here is not that office nouns are never
# salient, it is that in "<PLACE> <OFFICE> winner?" nothing else is present.
_OFFICE_NOUNS = frozenset(
    {
        "state",
        "senate",
        "house",
        "delegates",
        "governor",
        "mayor",
        "mayoral",
        "commission",
        "commissioner",
        "council",
        "assembly",
        "legislature",
        "legislative",
        "board",
        "district",
        "county",
        "committee",
        "seat",
        "election",
        "elections",
        "primary",
        "runoff",
        "winner",
        "race",
        "control",
        "chamber",
        "public",
        "service",
        "attorney",
        "general",
        "secretary",
        "treasurer",
        "auditor",
        "sheriff",
        "supervisor",
        "alderman",
        "selectman",
        "ward",
        "precinct",
        "city",
        "town",
    }
)


_STORY_MIDEAST_RE = re.compile(
    r"\b(iran|iranian|israel|hormuz|uranium|enrichment|nuclear deal|airspace|gaza|houthi|houthis|yemen|aden|red sea)\b"
)
_STORY_PUTIN_RE = re.compile(r"\b(putin|president|regime|fall|collapse)\b")
_STORY_2028_RE = re.compile(r"\b(president|presidential|nominee|election)\b")
_STORY_PRESIDENTIAL_RE = re.compile(r"\bpresidential\b")
_STORY_MAYORAL_RE = re.compile(r"\b((mayoral|mayor)\s+election|mayor\s+winner)\b")
_STORY_EARNINGS_1_RE = re.compile(r"\b(beat|miss|report|quarterly)\b.*\bearnings\b")
_STORY_EARNINGS_2_RE = re.compile(r"\bearnings\b.*\b(beat|miss|report|quarterly)\b")
_STORY_OIL_RE = re.compile(r"\b(wti|crude oil|brent oil|oil)\b")
_STORY_ALIENS_RE = re.compile(r"\b(aliens?|ufo|extraterrestrial)\b")
_STORY_SPACEX_IPO_RE = re.compile(r"\b(ipo|public|bank)\b")
_STORY_SPACEX_LAUNCH_RE = re.compile(r"\b(starship|launch|launches)\b")
_STORY_BB_HOT100_RE = re.compile(r"\bbillboard\s+hot\s+100\b")
_STORY_BB_200_RE = re.compile(r"\bbillboard\s+200\b")
_STORY_SPOTIFY_RE = re.compile(r"\bspotify\b")
_STORY_BB_RE = re.compile(r"\bbillboard\b")
_STORY_BASKETBALL_FINALS_RE = re.compile(r"\b(nba finals?|wnba finals?)\b")
_STORY_WORLD_CUP_RE = re.compile(r"\b(fifa\s+)?world cup\b")
_STORY_UFC_TITLE_RE = re.compile(r"\bufc\b.*\b(title|champion|main event)\b")
_STORY_TENNIS_SLAM_RE = re.compile(
    r"\b(wimbledon|french open|australian open|roland garros|grand slam)\b"
)
_STORY_US_OPEN_RE = re.compile(r"\bus open\b")
_STORY_AI_RE = re.compile(
    r"\b(openai|gpt|claude(?!\s+monet)|deepseek|gemini|ai model|best ai)\b"
)
_STORY_OSCARS_RE = re.compile(r"\b(oscars?|academy awards?)\b")
_STORY_GRAMMYS_RE = re.compile(r"\bgrammys?\b")
_STORY_EMMYS_RE = re.compile(r"\bemmys?\b")
_STORY_GOLDEN_GLOBES_RE = re.compile(r"\bgolden globes?\b")
_STORY_MET_GALA_RE = re.compile(r"\bmet gala\b")
_STORY_DRAKE_RE = re.compile(r"\b(drake|iceman)\b")
_STORY_GOV_STAKES_RE = re.compile(r"\bfederal government\b.*\btake a stake\b")
_FAMILY_MAYORAL_CI_RE = re.compile(
    r"\b((mayoral|mayor)\s+election|mayor\s+winner)\b", re.IGNORECASE
)
_FAMILY_PRES_EXCLUDE_RE = re.compile(
    r"\b(president|presidential|trump|biden|obama|2028)\b", re.IGNORECASE
)
_FAMILY_ENT_STREAM_RE = re.compile(
    r"streams up this week|weekly streams", re.IGNORECASE
)
_FAMILY_ENT_CHART_RE = re.compile(
    r"billboard|weekly top|spotify", re.IGNORECASE
)
_FAMILY_RANGE_RE = re.compile(r"<num>(?:\s*(?:to|and|-)\s*<num>)+")


def _has_named_salient_entity(name: str, *, ignore_office_nouns: bool = False) -> bool:
    # Proper-case words are a useful salience hint for people, teams, companies,
    # places, and diseases. Exclude title-case boilerplate by requiring either
    # multiple proper tokens or a known high-salience pattern.
    proper_tokens = _PROPER_TOKENS_RE.findall(name)
    stop = _STOPWORDS | _OFFICE_NOUNS if ignore_office_nouns else _STOPWORDS
    filtered = [t for t in proper_tokens if t.lower() not in stop]
    return len(filtered) >= 2 or bool(
        _COMPELLING_RE.search(name) or _OUTBREAK_RE.search(name)
    )


def _story_key(name: str, category: str) -> str | None:
    lower = name.lower()

    if _STORY_MIDEAST_RE.search(lower):
        return "story:middle_east_conflict"

    if ("russia" in lower and "ukraine" in lower) or _RUSSIA_WAR_TERRITORY_RE.search(
        name
    ):
        return "story:russia_ukraine"

    if "russia" in lower and _STORY_PUTIN_RE.search(lower):
        return "story:russia_ukraine"

    if "2028" in lower and _STORY_2028_RE.search(lower):
        return "story:us_2028_election"

    if _REGIONAL_US_ELECTION_RE.search(name) and not _STORY_PRESIDENTIAL_RE.search(
        lower
    ):
        return "story:regional_us_elections"

    if _STORY_MAYORAL_RE.search(lower):
        return "story:regional_us_elections"

    # #7494. TWO ARMS, because the container this key feeds is US-specific by
    # construction: `discover_bundles.py` titles it "Fed & Rates" and prints
    # "What does the Fed do next?" over the members. A bare `inflation`/`cpi`/
    # `ppi`/`interest rate` is jurisdiction-blind, so the membership rule was one
    # jurisdiction wider than the sentence the card puts above it, and Argentina's
    # monthly CPI sat third under a question it does not answer (production
    # 2026-09-20 13:29Z) — displacing a real Fed/US-rates row, because the story
    # cap is 3. `ecb` was inside the same alternation, so an ECB decision landed
    # there by the same route: the defect is the predicate, not the country.
    #
    # Arm 1 is the Fed itself, and it wins outright — "Will the Fed cut before the
    # ECB?" IS a Fed question. Arm 2 is the jurisdiction-blind price/rate
    # vocabulary, admitted only when no OTHER jurisdiction is named. Deliberately
    # a negative test and not a positive US anchor: the issue recommended
    # requiring `\bus\b`, but measured against the 206 open markets this predicate
    # actually sees, that would evict "Core CPI YoY - September 2026", "CPI core
    # in October" and ~30 more unprefixed US prints, which are the card's real
    # members. A foreign print is named; a US one usually is not.
    #
    # An excluded market keeps no story key and falls through the cascade. It is
    # not re-homed into a container we have not authored a sentence for, and it is
    # still capped as a card by `_quality_family_key`.
    if _US_CENTRAL_BANK_RE.search(lower):
        return "story:macro_rates"

    if _MACRO_PRICE_RATE_RE.search(lower) and not _NON_US_JURISDICTION_RE.search(lower):
        return "story:macro_rates"

    if is_intraday_asset_direction(name):
        return "story:daily_equity_direction"

    if _STORY_EARNINGS_1_RE.search(lower) or _STORY_EARNINGS_2_RE.search(lower):
        return "story:single_stock_earnings"

    if _STORY_OIL_RE.search(lower):
        return "story:oil"

    if _STORY_ALIENS_RE.search(lower):
        return "story:aliens_disclosure"

    if "spacex" in lower and _STORY_SPACEX_IPO_RE.search(lower):
        return "story:spacex_ipo"

    if "spacex" in lower and _STORY_SPACEX_LAUNCH_RE.search(lower):
        return "story:spacex_launches"

    if "ipo" in lower:
        return "story:ipo_markets"

    if _STORY_BB_HOT100_RE.search(lower):
        return "story:billboard_hot100"

    if _STORY_BB_200_RE.search(lower):
        return "story:billboard_200"

    if _STORY_SPOTIFY_RE.search(lower):
        return "story:spotify_charts"

    if _STORY_BB_RE.search(lower):
        return "story:music_charts"

    if is_daily_direction_filler(name):
        return "story:daily_equity_direction"

    if _STORY_BASKETBALL_FINALS_RE.search(lower):
        return "story:basketball_finals_path"

    if _STORY_WORLD_CUP_RE.search(lower):
        return "story:fifa_world_cup"

    ufc_event = ufc_event_story_key(name)
    if ufc_event is not None:
        return ufc_event

    if _STORY_UFC_TITLE_RE.search(lower):
        return "story:ufc_events"

    # #4554 — a Slam's NAME is tennis only when the MARKET is. "AFC Wimbledon vs.
    # Blackpool FC" is an EFL League One fixture, and the bare word filed it, its
    # O/U lines and its first-half total under "Grand Slam Tennis" on
    # `/search?q=wimbledon` (Nov 7). Measured over 400 days (read-only,
    # `109604098a09e9c3`): every real Slam market carries `llm_sport_category`
    # "tennis" (2,332 rows, none null), and every other match was a mis-filing:
    # 590 AFC Wimbledon soccer rows, golf's "career Grand Slam", a baseball grand
    # slam and esports' "ESL Grand Slam". The same gate as the US Open rule below.
    if category == "tennis" and _STORY_TENNIS_SLAM_RE.search(lower):
        return "story:grand_slam_tennis"

    # "US Open" is tennis when the category is tennis (not golf)
    if category == "tennis" and _STORY_US_OPEN_RE.search(lower):
        return "story:grand_slam_tennis"

    # #8742: "Claude Monet's artwork break auction record" is not about a model.
    if _STORY_AI_RE.search(lower):
        return "story:ai"

    if _STORY_OSCARS_RE.search(lower):
        return "story:oscars"

    if _STORY_GRAMMYS_RE.search(lower):
        return "story:grammys"

    if _STORY_EMMYS_RE.search(lower):
        return "story:emmys"

    if _STORY_GOLDEN_GLOBES_RE.search(lower):
        return "story:golden_globes"

    if _STORY_MET_GALA_RE.search(lower):
        return "story:met_gala"

    if _is_us_federal_power(name):
        return "story:us_federal_power"

    if category == "entertainment" and _STORY_DRAKE_RE.search(lower):
        return "story:drake_iceman"

    if _STORY_GOV_STAKES_RE.search(lower):
        return "story:us_government_stakes"

    if "truist championship" in lower:
        return "story:golf_truist_championship"

    # #6423. AFTER the truist arm on purpose — that key is the more specific of
    # the two, it is authored end to end (title, question, cap), and leaving it
    # first means this change cannot alter a single thing about the tournament
    # the product already had a dial for.
    if category == "golf":
        golf_tournament = golf_tournament_story_key(name)
        if golf_tournament is not None:
            return golf_tournament

    if _LOW_SIGNAL_SPORT_RE.search(name):
        return "story:niche_low_signal_sports"

    if category == "soccer" and not _TOP_TIER_SOCCER_RE.search(name):
        return "story:minor_soccer_leagues"

    # #1885 — LAST in the cascade on purpose. Every key above is more specific
    # than "this is a sub-national election", so a market that already belongs to
    # a named story (a 2028 presidential primary, a regional US race the existing
    # `_REGIONAL_US_ELECTION_RE` already claims) keeps the key it has. This arm
    # only ever converts a `None` into a family, so it cannot re-home an existing
    # one — which is what makes it safe to add to a cascade this long.
    subnational = _subnational_election_story_key(name)
    if subnational is not None:
        return subnational

    # #9877. After the sub-national arm, which returns None for any title that
    # says "presidential", so the order between the two changes nothing.
    national_presidential = national_presidential_election_story_key(name)
    if national_presidential is not None:
        return national_presidential

    equity_ticker = _equity_ticker_from_name(name, category)
    if equity_ticker is not None and not re.search(r"\bipo\b", lower):
        return f"{EQUITY_TICKER_STORY_PREFIX}{equity_ticker.lower()}"

    return None


def classify_market_quality(
    market_name: str | None,
    sport_category: str | None = None,
    outcome_names: list[str] | None = None,
    external_id: str | None = None,
    persisted_story_key: str | None = None,
    status: str | None = None,
) -> MarketQuality:
    """Classify whether a futures market is good generic Discover material."""
    name = market_name or ""
    category = (sport_category or "").lower()
    outcome_names = outcome_names or []
    reasons: list[str] = []
    ticker = (external_id or "").upper()

    normalized = _normalized_text(name)
    has_salient = _has_named_salient_entity(name)
    is_narrow = _is_narrow_range(name)

    ticker_suppress = (
        any(ticker.startswith(p) for p in _SUPPRESS_TICKER_PREFIXES)
        if ticker
        else False
    )
    ticker_boost = (
        any(ticker.startswith(p) for p in _BOOST_TICKER_PREFIXES) if ticker else False
    )
    if ticker_suppress:
        reasons.append("ticker_suppress")
    if ticker_boost:
        reasons.append("ticker_boost")

    asset_price_level = _is_asset_price_level(name, category)  # R2
    runner_up_rank = _is_runner_up_rank(name)  # R8
    resolved_sports = _is_resolved_sports(status, category)  # R6
    novel_sports = _is_novel_sports_framing(name, category)  # R3
    price_bucket = bool(
        _PRICE_BUCKET_RE.search(name)
        or _COMMODITY_DATED_PRICE_RE.search(name)
        or _DATED_FINANCE_METRIC_RE.search(name)
        or asset_price_level
    )
    weather_bucket = bool(_WEATHER_BUCKET_RE.search(name))
    intraday_asset_direction = is_intraday_asset_direction(name)
    if intraday_asset_direction:
        asset_price_level = True
    daily_equity_direction = is_daily_direction_filler(name) or intraday_asset_direction
    social_filler = bool(_SOCIAL_FILLER_RE.search(name))
    entertainment_metric = bool(_ENTERTAINMENT_METRIC_RE.search(name))
    obscure = bool(_OBSCURE_PROCEDURAL_RE.search(name))
    regional_election = (
        bool(_REGIONAL_US_ELECTION_RE.search(name))
        or bool(_FAMILY_MAYORAL_CI_RE.search(name))
    ) and not _FAMILY_PRES_EXCLUDE_RE.search(name)

    # ── #1958: ADMISSION DECISION for `regional_us_election + salient_entity` ──
    #
    # The Maine specimen. "Maine State Senate winner?" was the ONE card boring on
    # every day of the two-day census (2026-08-18/19) — standing, not rotation —
    # and it carried exactly these two reasons. Fable asked for a named decision
    # rather than letting it keep riding the story cap.
    #
    # DECIDED, in two parts:
    #
    # 1. **The pairing was never real.** `salient_entity` fires here on the
    #    OFFICE — Maine / State / Senate — and the same false positive covers
    #    "Virginia House of Delegates", "Georgia Public Service Commission",
    #    "New Jersey Governor". Re-tested without office nouns, the Maine card
    #    has no salient entity, so the specimen class dissolves rather than being
    #    adjudicated: it is a plain `regional_us_election`, which is already
    #    ruled low quality. A signal that mistakes the seat for the candidate
    #    would have re-proposed this card for admission every cycle.
    #
    # 2. **Salience alone does not admit a regional election.** Where a genuine
    #    named person IS present ("Will Zohran Mamdani win the NYC mayoral
    #    election?"), the card keeps `salient_entity` and its higher ceiling —
    #    but it stays `low_quality`, because a state-legislature race with a
    #    famous candidate is still a state-legislature race for a low-double-digit
    #    audience that mostly does not live there. What WOULD admit one is
    #    national consequence — chamber control, a major governorship — which is
    #    a different signal, already carried by `_MAJOR_ELECTION_RE`, and is not
    #    something a proper-noun count can stand in for.
    #
    # So this narrows a false positive; it does not open a new admission path.
    if regional_election:
        has_salient = _has_named_salient_entity(name, ignore_office_nouns=True)

    low_signal_sport = bool(_LOW_SIGNAL_SPORT_RE.search(name))
    episode_level = bool(_EPISODE_LEVEL_RE.search(name))
    non_us_macro_downrank = (
        _is_non_us_central_bank_policy(name) and not _US_CENTRAL_BANK_RE.search(name)
    ) or (
        bool(re.search(r"\bgdp\b", name, re.IGNORECASE))
        and bool(_NON_US_JURISDICTION_RE.search(name))
        and not bool(re.search(r"\b(?:u\.?s\.?|united states|american?)\b", name, re.IGNORECASE))
    )
    minor_conf_title_berth = (
        bool(_MINOR_CONF_NAME_RE.search(name))
        and bool(_MINOR_CONF_TITLE_BERTH_PHRASE_RE.search(name))
        and not bool(_POWER_CONF_OR_CFP_RE.search(name))
    )
    regional_conflict_operational = (
        bool(_REGIONAL_CONFLICT_TACTICAL_RE.search(name))
        and not bool(_HEADLINE_CEASEFIRE_RE.search(name))
    )

    # #1872: anonymized-at-source option sets ("Person B / Person K"). The
    # predicate is shared with the labeling sampler via `card_integrity` rather
    # than re-expressed here — the two surfaces must agree about what is
    # unreadable, or Discover suppresses a card the label queue still serves.
    anonymized_outcomes = is_anonymized_market(outcome_names)
    if anonymized_outcomes:
        reasons.append("anonymized_outcomes")

    # Margin-of-victory + voter-turnout: hard-exclude both families (Alex
    # 2026-06-24), carving out only US presidential turnout.
    margin_turnout = (
        bool(_ELECTION_MARGIN_RE.search(name))
        or bool(_VOTER_TURNOUT_RE.search(name))
        or bool(_MARGIN_TURNOUT_TICKER_RE.search(ticker))
    )
    margin_turnout_excluded = margin_turnout and not _is_us_presidential_turnout(name)
    if margin_turnout_excluded:
        reasons.append("margin_turnout_excluded")

    # Artist annual stream-count ladder: hard-exclude (Lane 2 L2-2, 2026-06-24).
    stream_count_excluded = bool(_STREAM_COUNT_RE.search(name)) or bool(
        _STREAM_COUNT_TICKER_RE.search(ticker)
    )
    if stream_count_excluded:
        reasons.append("stream_count_excluded")

    # Vote-percent ladders + individual House-district winners: hard-exclude
    # (Alex 2026-06-24, Lane 2 L2-3). Chamber-control / major races are NOT
    # matched (no district code / no "vote percent" / different ticker).
    vote_percent_excluded = bool(_VOTE_PERCENT_RE.search(name)) or bool(
        _VOTE_PERCENT_TICKER_RE.search(ticker)
    )
    if vote_percent_excluded:
        reasons.append("vote_percent_excluded")
    house_district_excluded = bool(_HOUSE_DISTRICT_RE.search(name)) or bool(
        _HOUSE_DISTRICT_TICKER_RE.search(ticker)
    )
    if house_district_excluded:
        reasons.append("house_district_excluded")

    # Nonfarm-payrolls jobs ladder: hard-exclude; GDP stays eligible (Alex
    # 2026-06-24, Lane 2 L2-4).
    payrolls_excluded = bool(_PAYROLLS_RE.search(name)) or bool(
        _PAYROLLS_TICKER_RE.search(ticker)
    )
    if payrolls_excluded:
        reasons.append("payrolls_excluded")

    ladder_or_bucket = price_bucket or weather_bucket
    if ladder_or_bucket:
        reasons.append("ladder_or_bucket")
    if is_narrow:
        reasons.append("narrow_range")
    if social_filler:
        reasons.append("social_filler")
    if intraday_asset_direction:
        reasons.append("intraday_asset_direction")
    if daily_equity_direction:
        reasons.append("daily_equity_direction")
    if entertainment_metric:
        reasons.append("entertainment_metric")
    if obscure:
        reasons.append("obscure_procedural")
    if regional_election:
        reasons.append("regional_us_election")
    if low_signal_sport:
        reasons.append("low_signal_sport")
    if episode_level:
        reasons.append("episode_level")
    if asset_price_level:
        reasons.append("asset_price_level")
    if runner_up_rank:
        reasons.append("runner_up_rank")
    if resolved_sports:
        reasons.append("resolved_sports")
    if novel_sports:
        reasons.append("novel_sports_framing")
    if non_us_macro_downrank:
        reasons.append("non_us_macro_downrank")
    if minor_conf_title_berth:
        reasons.append("minor_conf_title_berth")
    if regional_conflict_operational:
        reasons.append("regional_conflict_operational")

    compelling = bool(_COMPELLING_RE.search(name))
    personnel = _has_sports_personnel_context(name, category) and has_salient
    outbreak = bool(_OUTBREAK_RE.search(name))
    absurd_public_interest = bool(_ABSURD_BUT_REAL_RE.search(name))
    if compelling:
        reasons.append("compelling_topic")
    if personnel:
        reasons.append("sports_personnel_story")
    if outbreak:
        reasons.append("health_outbreak")
    if absurd_public_interest:
        reasons.append("absurd_but_real")
    if has_salient:
        reasons.append("salient_entity")

    # Outcome-only ladders: many numeric outcomes with the same market shell.
    numeric_outcomes = sum(1 for o in outcome_names if _NUMBER_RE.search(o or ""))
    if len(outcome_names) >= 4 and numeric_outcomes / max(len(outcome_names), 1) >= 0.7:
        ladder_or_bucket = True
        reasons.append("numeric_outcome_ladder")

    if anonymized_outcomes:
        # #1872 (queue 355): the options are named "Person B / Person K".
        # Measured against the upstream record, POLYMARKET serves the
        # anonymization itself — the CLOB API returns
        # "Will Person K be the next Secretary General of the United Nations?"
        # — so our pipeline is copying it faithfully and there is nothing to
        # un-collapse on our side. A card whose options carry no information
        # cannot be read, ranked against, or labelled, so it belongs with the
        # boring-rate suppressions until an enrichment source exists. First,
        # deliberately: this is a statement about whether the card is legible
        # at all, which outranks every judgement below about whether it is
        # interesting.
        quality: QualityClass = "suppress"
    elif social_filler or (obscure and not compelling) or resolved_sports:
        # R6: resolved sports never surface as live cards.
        quality = "suppress"
    elif margin_turnout_excluded:
        # Alex 2026-06-24: margin-of-victory + voter-turnout flood, hard-excluded.
        quality = "suppress"
    elif stream_count_excluded:
        # Lane 2 L2-2: artist annual stream-count ladder, hard-excluded.
        quality = "suppress"
    elif vote_percent_excluded or house_district_excluded:
        # Lane 2 L2-3 (Alex 2026-06-24): vote-percent ladders + individual
        # House-district winner markets, hard-excluded (chamber-control and
        # major races stay eligible — not matched here).
        quality = "suppress"
    elif payrolls_excluded:
        # Lane 2 L2-4 (Alex 2026-06-24): nonfarm-payrolls jobs ladder,
        # hard-excluded. GDP / Fed / CPI stay eligible (not matched here).
        quality = "suppress"
    elif intraday_asset_direction:
        # #13645 follow-up: 15-minute / intraday up-or-down price contracts on
        # any asset stay off Discover entirely.
        quality = "suppress"
    elif ticker_suppress:
        quality = "low_quality"
    elif (
        obscure
        or daily_equity_direction
        or entertainment_metric
        or regional_election
        or low_signal_sport
        or episode_level
        or asset_price_level  # R2: asset price-levels are never interesting
        or runner_up_rank  # R8: non-#1 ranking markets
    ):
        quality = "low_quality"
    elif (price_bucket or weather_bucket) and (is_narrow or not compelling):
        quality = "low_quality"
    elif (
        ticker_boost
        or personnel
        or outbreak
        or compelling
        or absurd_public_interest
        or novel_sports  # R3: novel nationality/region/aggregate sports framing
    ):
        quality = "compelling"
    else:
        quality = "normal"

    family_key = normalized
    if entertainment_metric:
        if _FAMILY_ENT_STREAM_RE.search(name):
            family_key = "entertainment:streaming_metric"
        elif _FAMILY_ENT_CHART_RE.search(name):
            family_key = "entertainment:chart_metric"
        else:
            family_key = "entertainment:metric"
    if ladder_or_bucket:
        family_key = _FAMILY_RANGE_RE.sub("<range>", normalized)
    alt_data_metric = _ALT_DATA_METRIC_RE.search(normalized)
    if alt_data_metric:
        # AFTER the ladder rewrite, deliberately. Every one of these markets
        # carries numeric threshold outcomes ("Above 67", "Above 58", ...), so
        # `ladder_or_bucket` is True for all of them and that branch reassigns
        # `family_key` from `normalized` — which still carries the brand.
        # Assigning before it would be silently inert.
        family_key = f"altdata:{alt_data_metric.group(0)}"
    if not family_key:
        family_key = "unknown"
    # ── #6423: THE PERSISTED KEY WINS IN GENERAL, BUT NOT OVER THIS GRAMMAR ──
    #
    # `futures_markets.story_key` has TWO writers and they speak different
    # vocabularies. `enrich_discover_llm_metadata` stores what `_story_key`
    # computed; `enrich_cu_v2_profiles` stores `raw["story_key"]` — free text
    # the MODEL invented — and measured on production 2026-09-15, ZERO of the
    # 425 open markets carrying a persisted key carry one this function could
    # produce. 406 of the 413 distinct persisted keys have exactly one member.
    #
    # A story whose family is one market can never fold anything. Its only
    # effect is to displace the deterministic key that would have — which is
    # why four golf rows (`story:biltmore_championship_asheville_winner` and
    # friends, each a slug of its own title) were about to walk straight
    # through the cap below and put the Winner card back beside the bundle.
    #
    # ⚠️ SCOPED TO THIS GRAMMAR ON PURPOSE. The general precedence is a real and
    # bigger defect — 131 open markets are exempt from authored caps this way,
    # including 24 US state races (cap 2) and 19 regional US elections (cap 1) —
    # but flipping it wholesale is NOT safe: the same measurement found rows
    # where the deterministic answer is itself wrong ("Brent crude oil price on
    # September 30" computes `story:regional_us_elections`), so the flip would
    # trade one wrong key for another. That needs its own measurement and its
    # own ship. Here the claim is narrow and checked by name: for a golf
    # tournament, the grammar above is the authority.
    #
    # #9877 widens the claim by exactly one grammar, on the same evidence: the
    # national-presidential key names its country, and the persisted keys it
    # displaced were each a slug of one title ("Brazil Presidential Election" →
    # `story:brazil_presidential_election`, "Brazil Presidential election
    # winner?" → `story:brazil_presidential_election_winner`), which is how one
    # race reached page one twice.
    congress_story_key = congress_control_story_key_for_market(
        market_name=name,
        external_id=external_id,
        outcome_names=outcome_names,
    )
    computed_story_key = congress_story_key or _story_key(name, category)
    if computed_story_key is not None and (
        computed_story_key.startswith(GOLF_TOURNAMENT_STORY_PREFIX)
        or computed_story_key.startswith(EQUITY_TICKER_STORY_PREFIX)
        or (computed_story_key == "story:middle_east_conflict" and regional_conflict_operational)
        or is_national_presidential_election_story_key(computed_story_key)
        or is_congress_control_story_key(computed_story_key)
    ):
        story_key = computed_story_key
    elif has_congress_control_story_prefix(persisted_story_key):
        story_key = computed_story_key
    else:
        story_key = persisted_story_key or computed_story_key

    return MarketQuality(
        quality_class=quality,
        family_key=family_key,
        story_key=story_key,
        reasons=reasons,
        is_ladder_or_bucket=ladder_or_bucket,
        is_narrow_range=is_narrow,
        has_named_salient_entity=has_salient,
        explanation_required=quality in ("compelling", "normal"),
    )


def quality_score_adjustment(quality: MarketQuality) -> int:
    """Score adjustment applied after highlight scoring."""
    downrank_penalty = 0
    if "non_us_macro_downrank" in quality.reasons:
        downrank_penalty += NON_US_MACRO_PENALTY
    if "minor_conf_title_berth" in quality.reasons:
        downrank_penalty += MINOR_CONF_BERTH_PENALTY
    if "regional_conflict_operational" in quality.reasons:
        downrank_penalty += REGIONAL_CONFLICT_TACTICAL_PENALTY

    if quality.quality_class == "compelling":
        boost = 12
        if "health_outbreak" in quality.reasons:
            boost += 12
        if "sports_personnel_story" in quality.reasons:
            boost += 10
        if "absurd_but_real" in quality.reasons:
            boost += 8
        return boost + downrank_penalty
    if quality.quality_class == "low_quality":
        penalty = -35
        if quality.is_narrow_range:
            penalty -= 15
        return penalty + downrank_penalty
    if quality.quality_class == "suppress":
        return -100
    return downrank_penalty


def editorial_archetype(
    market_name: str | None,
    sport_category: str | None = None,
) -> EditorialArchetype:
    """Classify a market into the editorial role it can play in Discover."""
    name = market_name or ""
    category = (sport_category or "").lower()
    text = f"{name} {category}"

    if _ABSURD_BUT_REAL_RE.search(text):
        return "absurd_but_real"
    if _OUTBREAK_RE.search(text) or re.search(
        r"\b(hurricane|tornado|earthquake|wildfire|flood|rain|snow)\b", text, re.I
    ):
        return "health_weather_risk"
    if _has_sports_personnel_context(name, category):
        return "sports_drama"
    if _BREAKING_NEWS_RE.search(text) and re.search(
        r"\b(iran|israel|russia|ukraine|china|trump|gaza|taiwan|nuclear)\b", text, re.I
    ):
        return "breaking_news"
    if re.search(
        r"\b(war|invade|invasion|ceasefire|peace|regime|taiwan|ukraine|israel|iran|russia|china|cuba|venezuela)\b",
        text,
        re.I,
    ):
        return "world_event"
    if _COMPANY_DRAMA_RE.search(text) and (
        _PUBLIC_COMPANY_RE.search(text)
        or re.search(
            r"\b(openai|spacex|anthropic|tesla|apple|google|meta|amazon|nvidia)\b",
            text,
            re.I,
        )
    ):
        return "company_drama"
    if re.search(
        r"\b(openai|anthropic|claude|gpt|ai model|frontiermath|deepseek|gemini|nvidia|compute)\b",
        text,
        re.I,
    ):
        return "tech_frontier"
    if re.search(
        r"\b(fed|rate cut|recession|inflation|cpi|ppi|earnings|oil|wti|treasury|yield)\b",
        text,
        re.I,
    ):
        return "macro_signal"
    if _CULTURE_RE.search(text) or category == "entertainment":
        return "culture_moment"
    if category in {
        "golf",
        "football",
        "basketball",
        "baseball",
        "hockey",
        "soccer",
        "tennis",
        "chess",
        "squash",
    }:
        return "sports_story"
    if re.search(
        r"\b(pga|tour|championship|top 20|world cup|champions league|nba|nfl|mlb|nhl|ufc|wimbledon|french open|australian open|us open|grand slam)\b",
        text,
        re.I,
    ):
        return "sports_story"
    if _PUBLIC_COMPANY_RE.search(text):
        return "big_public_company"
    if _BIG_NAME_RE.search(text) and category not in {"politics", "geopolitics"}:
        return "big_name"
    if category in {"politics", "geopolitics"} or re.search(
        r"\b(president|senate|house|governor|mayor|election|nominee|confirmed)\b",
        text,
        re.I,
    ):
        return "political_power"
    if _WEIRD_NEWS_RE.search(text):
        return "weird_news"
    return "other"


def _has_sports_personnel_context(name: str, category: str) -> bool:
    """Return true for personnel verbs only in sports contexts."""
    text = f"{name} {category}"
    if not _SPORTS_PERSONNEL_RE.search(text):
        return False
    return category in {
        "golf",
        "football",
        "basketball",
        "baseball",
        "hockey",
        "soccer",
        "tennis",
        "chess",
        "squash",
        "mma",
    } or bool(_SPORTS_CONTEXT_RE.search(text))


def _futures_supply_category(item: dict) -> str:
    """Return the normalized futures category string counted by audit metrics."""
    data = item.get("data") or {}
    return str(
        data.get("llm_sport_category")
        or data.get("sport_name")
        or data.get("sport")
        or "?"
    ).strip().lower()


def _discover_category_group(item: dict) -> str:
    data = item.get("data") or {}
    category = (
        data.get("llm_sport_category")
        or data.get("sport_name")
        or data.get("sport")
        or ""
    ).lower()
    if item.get("type") in ("event", "tournament", "concept"):
        # Golf tournament cards and UFC/F1 concept cards carry no
        # llm_sport_category / sport on their payload, so without this they fall
        # through to the "other" bucket and escape the sports first-page cap,
        # letting a single sport (e.g. golf during a major week) flood Discover
        # (#1087). Bucket them with sports the same way event cards are.
        return "sports_culture"
    if category in {"weather", "health"}:
        return "weather_health"
    if category in {"politics", "geopolitics", "economics", "tech", "entertainment"}:
        return category
    if category in {
        "golf",
        "football",
        "basketball",
        "baseball",
        "hockey",
        "soccer",
        "tennis",
        "chess",
        "squash",
        "mma",
        "cricket",
    }:
        return "sports_culture"
    return "other"


def _discover_event_sport_group(item: dict) -> str:
    """Return the broad sport bucket for a Discover event card."""
    data = item.get("data") or {}
    sport = (data.get("sport") or data.get("sport_name") or "").lower()
    if "soccer" in sport or sport.startswith(("epl", "mls")):
        return "soccer"
    if "baseball" in sport or sport.startswith("mlb"):
        return "baseball"
    if "basketball" in sport or sport.startswith(("nba", "wnba")):
        return "basketball"
    if "football" in sport or sport.startswith(("nfl", "ncaaf")):
        return "football"
    if "hockey" in sport or sport.startswith("nhl"):
        return "hockey"
    if "golf" in sport or sport.startswith("pga"):
        return "golf"
    if "tennis" in sport:
        return "tennis"
    if "mma" in sport or "ufc" in sport:
        return "mma"
    if "racing" in sport or "nascar" in sport or "f1" in sport:
        return "racing"
    if "cricket" in sport:
        return "cricket"
    return "other"


_DISCOVER_EVENT_SPORT_CAPS = {
    "soccer": 5,
    "baseball": 5,
    "basketball": 6,
    "football": 6,
    "hockey": 5,
    "golf": 4,
    "tennis": 3,
    "mma": 3,
    "racing": 3,
    "cricket": 2,
    "other": 3,
}


def balance_discover_event_category_mix(items: list[dict]) -> list[dict]:
    """Defer repetitive or low-scoring sports events behind futures in Discover.

    This is a pure reorder pass: scores and card data are unchanged. It keeps
    live/high-interest sports in the feed while preventing one event bucket
    from filling the long tail after first-page caps have done their work.
    """
    if not items:
        return items

    kept: list[dict] = []
    deferred_events: list[dict] = []
    event_counts: dict[str, int] = {}

    for item in items:
        if item.get("type") != "event":
            kept.append(item)
            continue

        sport_group = _discover_event_sport_group(item)
        cap = _DISCOVER_EVENT_SPORT_CAPS.get(sport_group, 3)
        score = float(item.get("score") or 0)
        if score < 50 or event_counts.get(sport_group, 0) >= cap:
            deferred_events.append(item)
            continue

        event_counts[sport_group] = event_counts.get(sport_group, 0) + 1
        kept.append(item)

    return kept + deferred_events


_DISCOVER_FIRST_PAGE_CATEGORY_CAPS = {
    "politics": 5,
    "geopolitics": 3,
    "economics": 4,
    "tech": 3,
    "entertainment": 3,
    "weather_health": 2,
    "sports_culture": 3,
    "other": 3,
}

_DISCOVER_FIRST_PAGE_ARCHETYPE_CAPS = {
    "world_event": 4,
    "breaking_news": 3,
    "political_power": 3,
    "macro_signal": 4,
    "culture_moment": 3,
    "health_weather_risk": 2,
    "sports_story": 3,
    "sports_drama": 2,
    "tech_frontier": 2,
    "big_public_company": 2,
    "company_drama": 2,
    "big_name": 2,
    "weird_news": 2,
    "absurd_but_real": 3,
    "other": 3,
}

_DISCOVER_REQUIRED_ARCHETYPES: tuple[EditorialArchetype, ...] = (
    "tech_frontier",
    "culture_moment",
    "health_weather_risk",
    "sports_story",
    "sports_drama",
    "weird_news",
    "absurd_but_real",
)

#: The score a card needs before ``_ensure_required_archetypes`` will insert it
#: for a missing texture, and before ``_ensure_category_hunger`` will insert it
#: for a missing category. Named so the offline promotion arms (#5105 D2) read
#: the same bars instead of restating them; the values are the served ones.
DISCOVER_REQUIRED_ARCHETYPE_MIN_SCORE = 90
DISCOVER_CATEGORY_HUNGER_THRESHOLDS: dict[str, int] = {
    "entertainment": 80,
    "tech": 90,
    "economics": 90,
    "weather_health": 90,
    "sports_culture": 90,
}

#: #5105 D2 — OFFLINE ARM HOOK ONLY. A variety promotion is a first-page seat a
#: card gets for a reason other than its rank: the cap walk seating it while a
#: higher-ranked card waits behind a cap, or a required-archetype, category-
#: hunger or strict-variety insertion. ``promotion_gate(card, slot=, mechanism=,
#: existing_bar=)`` returns ``(allowed, checks)``; a refused card is simply not
#: eligible for that promotion and the mechanism's own next candidate (or its
#: own fallback) applies. ``promotion_trace`` receives one dict per seat and per
#: promotion decision. Both default to ``None``, and with both ``None`` every
#: decision is the served one — no production caller passes either; they are
#: reached through ``discover_display_replay.replay_capture``'s ``stage_policy``.
PromotionGate = Callable[..., "tuple[bool, dict]"]


def _promotion_allowed(
    gate: Optional[PromotionGate],
    trace: Optional[list],
    card: dict,
    *,
    slot: int,
    mechanism: str,
    existing_bar: Optional[float],
    displaced: Optional[dict] = None,
    cause: Optional[str] = None,
) -> bool:
    if gate is None and trace is None:
        return True
    allowed, checks = (True, {}) if gate is None else gate(
        card, slot=slot, mechanism=mechanism, existing_bar=existing_bar
    )
    if trace is not None:
        trace.append(
            {
                "event": "promotion",
                "mechanism": mechanism,
                "slot": slot,
                "card": card,
                "displaced": displaced,
                "cause": cause,
                "existing_bar": existing_bar,
                "checks": checks,
                "allowed": bool(allowed),
            }
        )
    return bool(allowed)


#: #10356 / #5105 — how long the cold-start cap of 2 binds. ``SERVED`` is what
#: production does and stays the default: the cap holds until all eight
#: category groups have been seen, and the single forward walk never returns to
#: a card the temporary cap refused. ``FIRST_CARDS`` is the docstring's rule
#: (#850, "the first 8 cards"), and when that window closes the walk starts
#: again from the top so a stronger card the cap refused is reconsidered before
#: a weaker one further down. OFFLINE ARM ONLY: no production caller passes it;
#: it is reached through ``discover_display_replay.replay_capture``'s
#: ``stage_policy``. Measured on the r4 capture (e93246d2…): ``SERVED`` seats
#: cards scored 25–51 while cards scored 93–98 wait below the first page.
COLD_START_WINDOW_SERVED = "served"
COLD_START_WINDOW_FIRST_CARDS = "first_cards"
COLD_START_WINDOWS = frozenset({COLD_START_WINDOW_SERVED, COLD_START_WINDOW_FIRST_CARDS})
_COLD_START_CARDS = 8


def diversify_discover_first_page(
    items: list[dict],
    *,
    first_page_size: int = 20,
    cold_start: bool = False,
    cold_start_window: str = COLD_START_WINDOW_SERVED,
    promotion_gate: Optional[PromotionGate] = None,
    promotion_trace: Optional[list] = None,
) -> list[dict]:
    """Reorder the first Discover page so it feels curated, not clustered.

    When cold_start=True (empty personalization context), tighten category caps
    to 2 for the first 8 cards, ensuring >= 5 distinct category groups appear
    before any category repeats heavily. This makes the first page informative
    for new users without adding friction (#850).

    ``cold_start_window`` selects how that tightening is bounded; see
    :data:`COLD_START_WINDOW_SERVED`. The default is the served behaviour.
    ``promotion_gate`` / ``promotion_trace``: see :data:`PromotionGate`.
    """
    if cold_start_window not in COLD_START_WINDOWS:
        raise ValueError(f"unknown cold_start_window: {cold_start_window!r}")
    if first_page_size <= 0 or len(items) <= 1:
        return items

    target_size = min(first_page_size, len(items))
    category_counts: dict[str, int] = {}
    archetype_counts: dict[str, int] = {}
    story_counts: dict[str, int] = {}

    cold_start_cap = 2 if cold_start else None
    first_cards = cold_start_window == COLD_START_WINDOW_FIRST_CARDS

    def cold_start_binds() -> bool:
        if cold_start_cap is None:
            return False
        if first_cards:
            return len(selected) < _COLD_START_CARDS
        return len([s for s in category_counts.values()]) < 8

    def refusal(item: dict, *, enforce_archetype: bool, enforce_story: bool) -> Optional[str]:
        """The cap that refuses ``item`` here, or ``None`` when it may be seated."""
        group = _discover_category_group(item)
        cap = _DISCOVER_FIRST_PAGE_CATEGORY_CAPS.get(group, 3)
        cold = cold_start_binds()
        if cold:
            cap = min(cap, cold_start_cap)
        if category_counts.get(group, 0) >= cap:
            return "cold_start_category_cap" if cold else "category_cap"

        if enforce_archetype:
            archetype = _discover_archetype_group(item)
            if archetype_counts.get(
                archetype, 0
            ) >= _DISCOVER_FIRST_PAGE_ARCHETYPE_CAPS.get(archetype, 3):
                return "archetype_cap"

        if enforce_story:
            story_key = item.get("_quality_story_key")
            if story_key and story_counts.get(story_key, 0) >= 2:
                return "story_cap"

        return None

    instrumented = promotion_gate is not None or promotion_trace is not None

    def seat_allowed(item: dict, waiting: dict, *, mechanism: str) -> bool:
        """Rank-earned unless a higher-ranked card is waiting behind a cap."""
        if not instrumented:
            return True
        if not waiting:
            if promotion_trace is not None:
                promotion_trace.append(
                    {
                        "event": "seat",
                        "mechanism": mechanism,
                        "slot": len(selected),
                        "card": item,
                        "kind": "rank",
                    }
                )
            return True
        deferred, cause = next(iter(waiting.values()))
        allowed = _promotion_allowed(
            promotion_gate,
            promotion_trace,
            item,
            slot=len(selected),
            mechanism=mechanism,
            existing_bar=None,
            displaced=deferred,
            cause=cause,
        )
        if allowed and promotion_trace is not None:
            promotion_trace.append(
                {
                    "event": "seat",
                    "mechanism": mechanism,
                    "slot": len(selected),
                    "card": item,
                    "kind": "cap_promotion",
                    "deferred": deferred,
                    "cause": cause,
                }
            )
        return allowed

    def record(item: dict) -> None:
        group = _discover_category_group(item)
        archetype = _discover_archetype_group(item)
        story_key = item.get("_quality_story_key")
        category_counts[group] = category_counts.get(group, 0) + 1
        archetype_counts[archetype] = archetype_counts.get(archetype, 0) + 1
        if story_key:
            story_counts[story_key] = story_counts.get(story_key, 0) + 1

    selected: list[dict] = []
    selected_keys: set[tuple] = set()

    for enforce_archetype, enforce_story in (
        (True, True),
        (True, False),
        (False, False),
    ):
        rewalk = True
        while rewalk:
            rewalk = False
            waiting: dict[tuple, tuple[dict, str]] = {}
            for item in items:
                if len(selected) >= target_size:
                    break
                key = _feed_item_key(item)
                if key in selected_keys:
                    continue
                refused = refusal(
                    item, enforce_archetype=enforce_archetype, enforce_story=enforce_story
                )
                if refused is not None:
                    if instrumented:
                        waiting.setdefault(key, (item, refused))
                    continue
                if not seat_allowed(item, waiting, mechanism="cap_walk"):
                    continue
                selected.append(item)
                selected_keys.add(key)
                record(item)
                # FIRST_CARDS only: the cap just loosened, so the cards it
                # refused above this point are eligible again — walk from the
                # top. ``len`` reaches the window exactly once, so this ends.
                if (
                    first_cards
                    and cold_start_cap is not None
                    and len(selected) == _COLD_START_CARDS
                ):
                    rewalk = True
                    break
        if len(selected) >= target_size:
            break

    if len(selected) < target_size:
        # #1090: fill remaining first-page slots with PROGRESSIVE cap relaxation,
        # not a blind sorted append. On a thin/clustered slate (The Open golf week
        # + summer break) the old fallback dumped whatever sorted highest — golf,
        # re-boosted to the top for a golf-affinity user — straight into the first
        # page, wiping out category diversity. Relax the per-category cap in steps
        # (+2, +5, then unbounded) so one category can flood the page only as an
        # absolute last resort, keeping >=4 categories visible up top.
        for relaxed_extra in (2, 5, None):
            if len(selected) >= target_size:
                break
            waiting = {}
            for item in items:
                if len(selected) >= target_size:
                    break
                key = _feed_item_key(item)
                if key in selected_keys:
                    continue
                if relaxed_extra is not None:
                    group = _discover_category_group(item)
                    cap = (
                        _DISCOVER_FIRST_PAGE_CATEGORY_CAPS.get(group, 3) + relaxed_extra
                    )
                    if category_counts.get(group, 0) >= cap:
                        if instrumented:
                            cause = f"relaxed_category_cap+{relaxed_extra}"
                            waiting.setdefault(key, (item, cause))
                        continue
                # The unbounded pass refuses nothing, so ``waiting`` stays empty
                # and every seat it fills is rank order — the explicit fallback.
                if not seat_allowed(
                    item,
                    waiting,
                    mechanism=(
                        "fallback_rank_fill" if relaxed_extra is None
                        else f"relaxed_fill+{relaxed_extra}"
                    ),
                ):
                    continue
                selected.append(item)
                selected_keys.add(key)
                record(item)

    _ensure_required_archetypes(
        selected, items, gate=promotion_gate, trace=promotion_trace
    )
    _ensure_category_hunger(selected, items, gate=promotion_gate, trace=promotion_trace)
    _improve_strict_variety(selected, items, gate=promotion_gate, trace=promotion_trace)

    selected_keys = {_feed_item_key(item) for item in selected}
    remainder = [
        item
        for item in items
        if _feed_item_key(item) not in selected_keys and item not in selected
    ]
    return selected + remainder


def is_first_page_quality_offender(item: dict) -> bool:
    """Does this card count against `boring-rate@20` / `ladder-rate@20`?

    Keyed on the verdict the SERVER recorded at scoring time
    (``_quality_ladder_or_bucket`` / ``_quality_class``), not on a re-derivation
    from the served card. The audit's oracle re-runs ``classify_market_quality``
    over the rendered name, category and *displayed* outcomes — which has no
    ``external_id`` and a truncated outcome list, so the ticker-prefix and
    numeric-outcome-ladder arms can miss there and cannot miss here. Keying on
    the stronger verdict makes this control a superset of the metric it serves,
    which is the safe direction: it can never admit a card the audit would flag.
    """
    if item.get("_quality_ladder_or_bucket"):
        return True
    return item.get("_quality_class") in ("low_quality", "suppress")


#: Every place a DISCOVER card can print a sentence — and nowhere else.
#:
#: THE LIST IS THE RENDERER'S, NOT A GUESS AT IT. `feedContextSnippet` in
#: `frontend/components/discover/utils.ts` is the caption chain every Discover
#: futures card goes through, and its futures branch is exactly:
#:
#:     firstMeaningful([item.context_summary, item.headline, item.reason,
#:                      data.hook_description])
#:
#: Four doors. `DiscoverCard.tsx` -> `discover/FuturesCard.tsx` reads no other
#: text field, and iOS shares the chain (`DiscoverCaption.feedCaption`, #4265).
#:
#: WHY `card_sum_reason` IS NOT HERE (CERT-2473's BLOCK, and it was right).
#: It IS rendered as a sentence by `frontend/lib/cardSum.ts` — but only through
#: `FeedCard.tsx`, which serves `/sports`, `/my-stuff` and `/categories/[slug]`.
#: **Discover does not use that component.** Counting it as speech spared
#: `Russia x Ukraine ceasefire agreement by...?` at slot 9, whose
#: headline/reason/context/hook are all empty and whose only text is the machine
#: key `independent_prices` — a card that is silent to the reader on the page
#: this floor governs. A door that opens on another surface is not a door here.
#:
#: So the rule this list encodes: **speech is what THIS surface renders.** If a
#: fifth field ever reaches the Discover caption chain, it belongs here; a field
#: that only some other surface prints never does.
_CARD_TEXT_DOORS_TOP = ("headline", "reason", "context_summary")
_CARD_TEXT_DOORS_DATA = ("hook_description",)

_DISCOVER_TRUNCATED_HEAD_RE = re.compile(r"^(.{12,}?)\.\.\.(?=[\s:,;\u2013\u2014-]|$)")
_DISCOVER_HEAD_SEP_RE = re.compile(r"^[\s:,;?\u2013\u2014-]+")
_DISCOVER_TRAILING_QM_RE = re.compile(r"\s*\?\s*$")
_DISCOVER_RES_WINDOW = (
    r"resolv(?:es|ing) within (?:a day|two days|a week|a month)"
)
_DISCOVER_RES_ONLY_RE = re.compile(
    rf"^(?:{_DISCOVER_RES_WINDOW})\.?$", re.IGNORECASE
)
_DISCOVER_RES_TAIL_RE = re.compile(
    rf"\s*[;,]\s*(?:{_DISCOVER_RES_WINDOW})\.?\s*$", re.IGNORECASE
)
_DISCOVER_RES_HEAD_RE = re.compile(
    rf"^(?:{_DISCOVER_RES_WINDOW})\s*,\s*", re.IGNORECASE
)
_DISCOVER_NON_HERO_FORMATS = frozenset(
    {"outcome_distribution", "threshold_heatmap"}
)


def _strip_discover_title_head(text: str, heading: str) -> str:
    """Mirror `frontend/components/discover/utils.ts::stripCardTitleHead` (#6903)."""
    raw = text.strip()
    name = _DISCOVER_TRAILING_QM_RE.sub("", heading.strip())
    if not raw or not name:
        return raw

    cut = -1
    if raw.lower().startswith(name.lower()):
        cut = len(name)
    else:
        matched = _DISCOVER_TRUNCATED_HEAD_RE.match(raw)
        if matched and name.lower().startswith(matched.group(1).strip().lower()):
            cut = len(matched.group(0))
    if cut < 0:
        return raw

    rest = _DISCOVER_HEAD_SEP_RE.sub("", raw[cut:])
    if not rest:
        return ""
    return rest[0].upper() + rest[1:]


def _strip_discover_resolution_window(text: str) -> str:
    """Mirror `frontend/components/discover/utils.ts::stripResolutionWindowClause` (#7872)."""
    raw = text.strip()
    if not raw:
        return ""
    if _DISCOVER_RES_ONLY_RE.match(raw):
        return ""
    rest = _DISCOVER_RES_TAIL_RE.sub("", raw)
    rest = _DISCOVER_RES_HEAD_RE.sub("", rest).strip()
    if not rest:
        return ""
    return rest[0].upper() + rest[1:]


def _strip_discover_hero_percent(text: str, hero_percent: str) -> str:
    """Mirror `frontend/components/discover/utils.ts::stripHeroProbabilityRestatement` (#8151)."""
    raw = text.strip()
    hero = hero_percent.strip()
    if not raw or not hero:
        return raw
    escaped_answer = re.escape(f"{hero} chance")
    if re.match(rf"^{escaped_answer}\.?$", raw, re.IGNORECASE):
        return ""
    rest = re.sub(
        rf"\s*\u2014\s*now {escaped_answer}\.?\s*$",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    rest = re.sub(
        rf"^{escaped_answer}\s*,\s*",
        "",
        rest,
        flags=re.IGNORECASE,
    ).strip()
    if not rest:
        return ""
    return rest[0].upper() + rest[1:]


def _discover_binary_hero_percent(data: dict) -> Optional[str]:
    """Printed hero string (e.g. ``'7%'``, ``'<1%'``) when Web draws a binary hero."""
    discover_card = data.get("discover_card")
    if (
        isinstance(discover_card, dict)
        and discover_card.get("suggested_format") in _DISCOVER_NON_HERO_FORMATS
    ):
        return None
    outcomes = data.get("top_outcomes")
    if not isinstance(outcomes, list):
        return None
    from app.utils.feed_reasons import _display_pct, binary_affirmative_outcome

    affirmative = binary_affirmative_outcome(outcomes)
    if affirmative is None:
        return None
    try:
        prob = float(affirmative["probability"])
    except (KeyError, TypeError, ValueError):
        return None
    if not math.isfinite(prob):
        return None
    rendered = affirmative.get("rendered_percent")
    rendered_int = int(rendered) if isinstance(rendered, (int, float)) else None
    return f"{_display_pct(prob, rendered_int)}%"


def is_wholly_silent_card(item: dict) -> bool:
    """Does this card print no sentence at all? (#4695, repair of CERT-2470, extended #13093.)

    A hero percentage, a bar, a question — and nothing that says why any of it
    is on the screen. Distinct from `is_first_page_quality_offender`, which is
    about a card that should not LEAD; this is a card that does not SPEAK.

    **FUTURES CARDS ONLY, and that is not a convenience — the door list IS the
    futures branch of `feedContextSnippet` and means nothing off it.** A futures
    card with no caption really is wordless: a percentage, a question, and
    nothing else. Every other card type carries its own visible substance that
    no caption field holds. A game card renders two team names, two scores and
    two logos ("Seattle Seahawks 13, New England Patriots 10"); a concept card
    renders the matchup ("Van vs Pantoja"); a bundle renders its member rows,
    each with its own headline. None of them is silent to a reader for want of
    a caption sentence, and judging them by the futures chain is a category
    error.

    It is also a direct collision. #4681 and notice 27 say a finished marquee
    final REACHES page one; a settled game card frequently carries no caption
    (its story is the score), so an unscoped predicate demotes exactly the card
    another shipped ruling requires. `test_finished_marquee_on_discover_4681`
    caught this on the rebase — it passed on master and failed here — and it is
    the same lesson as gotcha #43: scope by card type, and assert both
    directions.

    **Absence of capture is not silence.** The check is skipped entirely unless
    the item carries at least one text-door KEY. The #1958 corpus fixture is
    reduced to the fields the audit's oracle reads and carries none of them, so
    a predicate that tested values alone would call all 49 of its cards silent
    and hand the floor a page with nothing clean to swap in. A served card
    always carries the keys — with ``None`` or ``""`` in them when it has
    nothing to say — so the real population is unaffected by the guard.

    **Stripped-to-empty on Web (#13093).** On a binary hero card carrying
    `resolution_date`, `feedContextSnippet` strips title heads (#6903),
    resolution-window clauses (#7872), and `{pct}% chance` restatements
    (#8151), so a card carrying only `"{pct}% chance, resolves within a month"`
    across its doors and `hook_description=None` renders empty on screen and
    must also yield its page-one slot.
    """
    if item.get("type") != "futures":
        return False

    data = item.get("data") if isinstance(item.get("data"), dict) else {}
    has_a_door = any(door in item for door in _CARD_TEXT_DOORS_TOP) or any(
        door in data for door in _CARD_TEXT_DOORS_DATA
    )
    if not has_a_door:
        return False

    spoken = [item.get(door) for door in _CARD_TEXT_DOORS_TOP]
    spoken += [data.get(door) for door in _CARD_TEXT_DOORS_DATA]
    if not any(str(text or "").strip() for text in spoken):
        return True

    if (
        data.get("status") == "open"
        and data.get("field_price_coverage_incomplete") is True
    ):
        return False

    has_resolution_date = bool(str(data.get("resolution_date") or "").strip())
    hero_percent = _discover_binary_hero_percent(data)
    if not has_resolution_date and hero_percent is None:
        return False

    heading = str(data.get("name") or "")
    for text in spoken:
        candidate = str(text or "").strip()
        if not candidate:
            continue
        if heading:
            candidate = _strip_discover_title_head(candidate, heading)
        if has_resolution_date and candidate:
            candidate = _strip_discover_resolution_window(candidate)
        if hero_percent is not None and candidate:
            candidate = _strip_discover_hero_percent(candidate, hero_percent)
        if candidate.strip():
            return False
    return True


#: Clause (d)'s window (#4080) — TEN served slots, not the twenty the ladder
#: and silence classes screen on, and the difference is the whole decision.
#: Measured over the live pool on 2026-09-10:
#:
#:     window 10 -> 6 offenders, 47 replacements, page one 40% futures
#:     window 20 -> 13 offenders, 38 replacements, page one 75% futures
#:
#: At twenty the swap drags the futures tail forward and page one becomes a
#: futures monoculture — exactly what the why-now oracle was written to prevent,
#: arriving through the WINDOW instead of through the oracle (gotcha #43, and
#: #1091's emptied Sports tab). The number is load-bearing, so
#: `test_the_why_now_window_is_ten_4080` fails if it silently widens.
FIRST_PAGE_WHY_NOW_WINDOW = 10

#: The card types clause (d) governs — and why every other type is exempt.
#:
#: SCOPED BY CARD TYPE, for the reason #4695 was blocked for missing (CERT-2481,
#: and gotcha #43): a page-one rule that does not state its scope collides with
#: another ship. A futures card and a bundle carry their reason for being here
#: in their COPY. The three things `NOT_A_WHY_NOW_MARKERS` refuses — "leads at",
#: "related markets", "across 2 sources" — are all futures copy, and stripped of
#: a caption such a card is a percentage and a question.
#:
#: Every other type carries substance no caption holds, and demoting it over a
#: missing phrase is a category error that fights a live ruling: a game card's
#: story is its score, and #4681 and notice 27 REQUIRE a finished marquee final
#: to reach page one; a concept card renders the matchup; a tournament card its
#: field.
#:
#: Measured, not assumed (2026-09-10 09:55Z, live page one): every card lacking
#: a why-now in the first ten was `futures` (3) or `bundle` (3), while every
#: concept and tournament card passed on "live" / "this week". So the scope
#: forfeits no offender and protects the ruling — both directions asserted in
#: `test_clause_d_why_now_floor_4080.py`.
_WHY_NOW_FLOOR_TYPES = frozenset({"futures", "bundle"})

#: The keys `_card_why_now` reads on the card itself. Used only for the
#: absence-of-capture guard below, never to re-derive the verdict.
_WHY_NOW_DOORS = ("headline", "context_summary", "reason")


def _is_reasonless(item: dict) -> bool:
    """Judgeable, and naming nothing that happened — WITHOUT the type scope.

    The type-agnostic core of clause (d). It exists because the scope means two
    different things on the two sides of a swap, and conflating them turned
    Discover into the scoreboard once already
    (`test_page_one_is_still_mostly_not_games` caught it):

      * deciding whether a card in the window is an OFFENDER is scoped by type,
        so a game card is never punished for a caption it was never going to
        have (#4681, notice 27);
      * deciding whether a card may be PROMOTED into a slot that was freed for
        naming no reason is not, because a card exempt from the test is not
        thereby a good answer to it. Filling the vacancy with another reasonless
        card is a swap that reports itself as a fix and changes nothing.

    Absence of capture still means "not judged" on both sides — see
    `lacks_a_why_now`.
    """
    data = item.get("data") if isinstance(item.get("data"), dict) else {}
    has_a_door = any(door in item for door in _WHY_NOW_DOORS) or bool(data.get("items"))
    if not has_a_door:
        return False

    # Deferred import: `feed_quality_debug` imports THIS module at module scope,
    # so importing it at the top here would close the cycle (gotcha #3's
    # neighbourhood). The call is a `sys.modules` lookup per card.
    from app.utils.feed_quality_debug import _card_why_now

    return _card_why_now(item) is None


def lacks_a_why_now(item: dict) -> bool:
    """Does this card fail to name something that HAPPENED? (#4080 clause (d).)

    The third and widest class the floor screens on. `is_wholly_silent_card`
    catches a card that says NOTHING; this catches one that speaks and still
    does not say why it is on the page this morning — "Los Angeles Dodgers leads
    at 29%" is a standing fact that reads the same today as it did last Tuesday.

    **The oracle is imported, never re-implemented.** `_card_why_now` is the
    metric (`why_now_coverage`, D1 #4066), and the control and the metric sharing
    one function is what makes them unable to drift — the third handshake failure
    in a week came from two halves agreeing on a vocabulary with nothing testing
    the join. `test_the_floor_and_the_metric_share_one_oracle_4080` asserts the
    identity, so a local copy cannot be introduced later.

    **Absence of capture is not absence of a reason** — the same trap
    `is_wholly_silent_card` documents. A reduced fixture that carries none of the
    oracle's keys would score `None` from it and be read as reasonless, which
    would make every card in the #1958 corpus an offender and hand the floor a
    page with nothing clean to swap in. A served card always carries the keys,
    with `None` in them when it has nothing to say, so the real population is
    unaffected by the guard.
    """
    if item.get("type") not in _WHY_NOW_FLOOR_TYPES:
        return False
    return _is_reasonless(item)


def _is_clean_replacement_for(
    candidate: dict, *, position: int, why_now_window: int
) -> bool:
    """May this tail card be swapped INTO first-page slot ``position``?

    Deliberately not the negation of `_offends_the_first_page`. The two bars
    differ on exactly one point — the why-now test is type-scoped when judging a
    card that is already on the page, and type-agnostic when choosing one to
    promote onto it. `_is_reasonless` says why.
    """
    if is_first_page_quality_offender(candidate) or is_wholly_silent_card(candidate):
        return False
    if position < why_now_window and _is_reasonless(candidate):
        return False
    return True


def _offends_the_first_page(
    item: dict,
    *,
    position: int | None = None,
    why_now_window: int = FIRST_PAGE_WHY_NOW_WINDOW,
) -> bool:
    """The union the floor screens on: should not lead, does not speak, or —
    inside the first `why_now_window` slots — does not say why it is here today.

    `position` is the FIRST-PAGE slot the card is being judged for, not the slot
    it currently occupies: a tail card is screened at the slot it would be
    swapped INTO. `None` means "judge the position-independent classes only",
    which is what a caller asking "is this card a ladder?" wants.
    """
    if is_first_page_quality_offender(item) or is_wholly_silent_card(item):
        return True
    if position is not None and position < why_now_window:
        return lacks_a_why_now(item)
    return False


def enforce_first_page_quality_floor(
    items: list[dict],
    *,
    first_page_size: int = 20,
    why_now_window: int = FIRST_PAGE_WHY_NOW_WINDOW,
) -> tuple[list[dict], dict]:
    """The ladder admission arm — #1958, Fable ruling (d) 2026-08-18.

    **The target and the mechanism used to be different shapes.** The audit
    targets ``boring-rate@20 = 0`` and ``ladder-rate@20 = 0``: aggregate counts
    over the first twenty served cards. The only aggregate control that existed
    was ``cap_low_quality_families(cap=1)`` — a cap PER FAMILY. A single equity
    ladder rung therefore had no sibling to be capped against and sailed onto the
    first page unopposed, which is exactly the #1958 episode: one card ("Will Meta
    (META) close above $540") produced BOTH failing metrics, with exactly one
    ``low_quality`` row in all 44 futures and zero ``suppress``. A per-family cap
    cannot enforce a per-page target no matter what number it is set to.

    So the control is stated in the target's own terms: **zero offenders in the
    first-page window.**

    **Two classes of offender, one mechanism** (#4695, the repair the CERT-2470
    BLOCK named). A ladder is a card that should not LEAD. A wholly silent card
    — no headline, no reason, no context, no hook, no sum note — is a card that
    does not SPEAK: a hero percentage and a question, and nothing saying why
    any of it is on the screen. #4695 restored the resolving-soon sentence for
    the cards that had one to say, which fixed three; the nine that remain have
    nothing true left to print, and manufacturing copy for them is closed off
    by #4056 and #4094. A card with nothing to say yields its slot instead —
    the same swap, on the same evidence, through the same loud shortfall.

    **The third class is clause (d) itself** (#4080). A card can speak and still
    not say why it is here THIS MORNING: "Los Angeles Dodgers leads at 29%" is a
    standing fact, true last Tuesday and true next month. So inside the first
    ``why_now_window`` slots a futures card or bundle that names nothing which
    HAPPENED yields its slot too — see `lacks_a_why_now` for the card-type scope
    and `FIRST_PAGE_WHY_NOW_WINDOW` for why the window is ten and not twenty.
    This class is the only position-dependent one: it governs the first ten
    slots, while the ladder and silence classes govern the whole first page.

    Screening happens here rather than in the copy generators deliberately
    (#4080): the generators must not be the thing that decides slots. A card with
    nothing true to say loses the slot; it never gets copy manufactured for it
    (#4056, #4094).

    **It demotes; it never drops.** Ruling (d) is explicit that named Alex
    exclusions remain the ONLY hard-drops — those are the ``suppress`` arms, each
    one a specific editorial call he made. A ladder is not on that list: it is a
    card that should not lead, which is a different claim from a card that should
    not exist. Each offender in the window is SWAPPED with the best clean card
    from beyond it, so the ladder keeps its place in the feed further down and
    the page keeps its length. Nothing is deleted and nothing is reordered except
    the swap itself, so ``compose_lead``'s prefix contract (C185) survives unless
    the lead card is itself an offender.

    **The shortfall is loud** (gotcha #53, "no silent caps"). When the pool has
    no clean replacement the offender STAYS — a short page is a worse failure
    than a boring one (#1091: a diversity cap emptied the Sports tab) — and the
    returned meta says how many stayed and why. A control that silently gave up
    would report the same green as one that worked.

    Returns:
        ``(items, meta)`` where meta carries ``offenders_in_window``,
        ``demoted``, ``unreplaced``, ``clean_replacements_available``,
        ``silent_in_window``, ``no_why_now_in_window`` and ``why_now_window``.
    """
    window_size = min(first_page_size, len(items))
    if window_size <= 0:
        return items, {
            "offenders_in_window": 0,
            "demoted": 0,
            "unreplaced": 0,
            "clean_replacements_available": 0,
            "silent_in_window": 0,
            "no_why_now_in_window": 0,
            "why_now_window": 0,
        }

    # The why-now window can never exceed the page it governs: at `limit=5` the
    # first page IS five cards, and a ten-slot clause would screen slots that do
    # not exist.
    effective_why_now_window = min(why_now_window, window_size)

    window = items[:window_size]
    tail = items[window_size:]
    offender_positions = [
        idx
        for idx, item in enumerate(window)
        if _offends_the_first_page(
            item, position=idx, why_now_window=effective_why_now_window
        )
    ]

    meta = {
        "offenders_in_window": len(offender_positions),
        "demoted": 0,
        "unreplaced": 0,
        # Supply is counted at the STRICTEST slot (position 0), because that is
        # the bar a page-one replacement has to clear. Counting it loosely would
        # report replacements that the pairing below then refuses.
        "clean_replacements_available": sum(
            1
            for cand in tail
            if _is_clean_replacement_for(
                cand, position=0, why_now_window=effective_why_now_window
            )
        ),
        # Reported separately so the three classes never hide each other: a page
        # that swapped three ladders reads the same in `demoted` as one that
        # swapped three silent cards, and they are different stories.
        "silent_in_window": sum(1 for item in window if is_wholly_silent_card(item)),
        "no_why_now_in_window": sum(
            1 for item in window[:effective_why_now_window] if lacks_a_why_now(item)
        ),
        "why_now_window": effective_why_now_window,
    }
    if not offender_positions:
        return items, meta

    new_window = list(window)
    new_tail: list[Optional[dict]] = list(tail)
    pushed_to_tail_front: list[dict] = []
    used: set[int] = set()
    stepped_fun_cards: list[dict] = []
    # Count non-anchor slots in [why_now_window, window_size) so we only defer
    # clean fun cards into the post-loop step when a landing slot exists.
    step_capacity = (
        sum(
            1
            for idx in range(effective_why_now_window, window_size)
            if not _spacing_is_anchor(window[idx])
        )
        if effective_why_now_window < window_size
        else 0
    )
    demoted = 0

    # A vacancy is filled FROM THE PAGE FIRST (#8797). The card beneath it that
    # is clean at that slot moves up, which opens ITS slot, and so on down; only
    # the last opening is filled from beyond the page. The old pairing put the
    # tail card straight into the offender's slot, so the best clean card from
    # past slot twenty outranked every clean card on page one: on 2026-09-26 a
    # 49-point esports LAN ("Chicken Coop 86%", one source, low confidence) and a
    # 45-point Obamacare card sat at slots 5-6 above three 95-point cards —
    # Brazil's election, China/Taiwan, the Iran ceasefire — that had done nothing
    # wrong. A card from the tail is the weakest clean card in the pool, so it
    # enters at the bottom of the page, where "never fill a slot with a weak
    # card" costs least.
    #
    # The bar stays position-dependent — a card with no why-now is a legal
    # occupant of slot 14 and not of slot 3 — so every step asks
    # `_is_clean_replacement_for` at the slot being filled, page and tail alike.
    # A card lifted from further down the page IS being promoted into a freed
    # slot, so it clears the same type-agnostic bar a tail card does (a game card
    # does not climb into a vacancy freed for naming no reason —
    # `_is_reasonless`). Anchors are never lifted: their slot is somebody else's
    # guarantee (`_spacing_is_anchor`). Offenders are never lifted either — none
    # of them is clean at a slot above its own — so offender positions hold still
    # while the chains run. Clean cards on the page keep their relative order
    # except where one climbs past a card that could not legally take the slot.
    for w_idx in offender_positions:
        moves: list[tuple[int, int]] = []  # (vacancy, lifted-from)
        vacancy = w_idx
        while True:
            lift = next(
                (
                    idx
                    for idx in range(vacancy + 1, window_size)
                    if not _spacing_is_anchor(new_window[idx])
                    and _is_clean_replacement_for(
                        new_window[idx],
                        position=vacancy,
                        why_now_window=effective_why_now_window,
                    )
                ),
                None,
            )
            if lift is None:
                break
            moves.append((vacancy, lift))
            vacancy = lift

        # The tail is already in served order, so "first available" IS "best".
        pick = next(
            (
                t_idx
                for t_idx, candidate in enumerate(new_tail)
                if t_idx not in used
                and _is_clean_replacement_for(
                    candidate, position=vacancy, why_now_window=effective_why_now_window
                )
            ),
            None,
        )
        if pick is None:
            # No clean card left for the last opening. The offender STAYS
            # (gotcha #53 — a short page is a worse failure than a boring one),
            # the page is left exactly as it was, and `unreplaced` says so.
            continue

        offender = new_window[w_idx]
        for to_idx, from_idx in moves:
            new_window[to_idx] = new_window[from_idx]
        new_window[vacancy] = new_tail[pick]

        # #13097 (TIME Person of the Year seating fix): a curated fun-admitted
        # card that is clean page-wide (not boring/ladder, not silent) and only
        # lacks a why-now phrase for the opening ten is legal at slots
        # [why_now_window, window_size). Queue it here and insert it AFTER the
        # offender loop finishes so seats 11..20 hold still while every later
        # offender (ladder/boring/silent) in `offender_positions` is evicted.
        is_fun_why_now_only = (
            w_idx < effective_why_now_window
            and bool(offender.get("_fun_tags"))
            and not is_first_page_quality_offender(offender)
            and not is_wholly_silent_card(offender)
        )
        if is_fun_why_now_only and len(stepped_fun_cards) < step_capacity:
            stepped_fun_cards.append(offender)
            new_tail[pick] = None
        else:
            new_tail[pick] = offender

        used.add(pick)
        demoted += 1

    # #13097: now that every offender in `offender_positions` has been evicted,
    # step each clean fun card cleanly into the top non-anchor slot of
    # [why_now_window, window_size), placing each card pushed off seat 20 at
    # seat 21 (preserving rank order).
    stepped_fun_slots: set[int] = set()
    for fun_card in stepped_fun_cards:
        landing_slots = [
            idx
            for idx in range(effective_why_now_window, window_size)
            if not _spacing_is_anchor(new_window[idx])
            and idx not in stepped_fun_slots
        ]
        if not landing_slots:
            pushed_to_tail_front.append(fun_card)
            continue
        displaced = new_window[landing_slots[-1]]
        for k in range(len(landing_slots) - 1, 0, -1):
            new_window[landing_slots[k]] = new_window[landing_slots[k - 1]]
        new_window[landing_slots[0]] = fun_card
        pushed_to_tail_front.insert(0, displaced)
        stepped_fun_slots.add(landing_slots[0])

    meta["demoted"] = demoted
    meta["unreplaced"] = len(offender_positions) - demoted

    final_tail = pushed_to_tail_front + [item for item in new_tail if item is not None]
    return new_window + final_tail, meta


DISCOVER_VISIBLE_REASON_FLOOR_WINDOW = 60

_DEADLINE_ONLY_HEATMAP_LINE_RE = re.compile(
    r"^(?:<\s*)?\d+(?:\.\d+)?\+?\s*% chance by .+",
    re.IGNORECASE,
)


def _is_deadline_only_heatmap_card(item: dict) -> bool:
    """True when a futures card prints only ``<pct>% chance by <date>`` (#13093)."""
    if item.get("type") != "futures":
        return False
    data = item.get("data") if isinstance(item.get("data"), dict) else {}
    if (
        item.get("status") == "open"
        or data.get("status") == "open"
    ) and data.get("field_price_coverage_incomplete") is True:
        return False
    if str(item.get("headline") or "").strip():
        return False
    if str(data.get("hook_description") or item.get("hook_description") or "").strip():
        return False
    spoken = [str(item.get(k) or "").strip() for k in ("context_summary", "reason")]
    non_empty = [text for text in spoken if text]
    return bool(non_empty) and all(
        _DEADLINE_ONLY_HEATMAP_LINE_RE.match(text) for text in non_empty
    )


def enforce_discover_scroll_reason_floor(
    items: list[dict],
    *,
    preserve_prefix: int = 20,
    window_size: int = DISCOVER_VISIBLE_REASON_FLOOR_WINDOW,
) -> tuple[list[dict], dict]:
    """Keep silent and deadline-only cards off Discover Pages 2–3 (#13093).

    Runs on the canonical Discover list right after
    :func:`enforce_first_page_quality_floor`, leaving ``items[:preserve_prefix]``
    untouched. Offenders in ``items[preserve_prefix:window_size]`` — cards that
    fail ``is_wholly_silent_card`` (including stripped-to-empty cards) or
    ``_is_deadline_only_heatmap_card`` — trade slots with clean cards from
    ``items[window_size:]``. Preserves card count and reports shortfalls loudly.
    """
    total = len(items)
    effective_prefix = max(0, min(preserve_prefix, total))
    effective_window = min(window_size, total)
    if effective_window <= effective_prefix:
        return list(items), {
            "offenders_in_window": 0,
            "silent_in_window": 0,
            "deadline_only_in_window": 0,
            "demoted": 0,
            "unreplaced": 0,
            "clean_replacements_available": 0,
            "window_size": effective_window,
            "preserve_prefix": effective_prefix,
        }

    scroll_slice = items[effective_prefix:effective_window]
    silent_flags = [is_wholly_silent_card(it) for it in scroll_slice]
    deadline_flags = [
        (not silent_flags[i]) and _is_deadline_only_heatmap_card(it)
        for i, it in enumerate(scroll_slice)
    ]
    offender_rel_indices = [
        i
        for i in range(len(scroll_slice))
        if silent_flags[i] or deadline_flags[i]
    ]

    tail = list(items[effective_window:])
    clean_tail_count = sum(
        1
        for cand in tail
        if not is_wholly_silent_card(cand)
        and not _is_deadline_only_heatmap_card(cand)
    )
    meta = {
        "offenders_in_window": len(offender_rel_indices),
        "silent_in_window": sum(1 for flag in silent_flags if flag),
        "deadline_only_in_window": sum(1 for flag in deadline_flags if flag),
        "demoted": 0,
        "unreplaced": 0,
        "clean_replacements_available": clean_tail_count,
        "window_size": effective_window,
        "preserve_prefix": effective_prefix,
    }
    if not offender_rel_indices:
        return list(items), meta

    new_scroll = list(scroll_slice)
    new_tail = list(tail)
    used_tail_indices: set[int] = set()
    demoted = 0

    for rel_idx in offender_rel_indices:
        pick: Optional[int] = None
        for t_idx, cand in enumerate(new_tail):
            if t_idx in used_tail_indices:
                continue
            if (
                not is_wholly_silent_card(cand)
                and not _is_deadline_only_heatmap_card(cand)
            ):
                pick = t_idx
                break
        if pick is None and silent_flags[rel_idx]:
            for t_idx, cand in enumerate(new_tail):
                if t_idx in used_tail_indices:
                    continue
                if not is_wholly_silent_card(cand):
                    pick = t_idx
                    break
        if pick is None:
            continue
        new_scroll[rel_idx], new_tail[pick] = new_tail[pick], new_scroll[rel_idx]
        used_tail_indices.add(pick)
        demoted += 1

    meta["demoted"] = demoted
    meta["unreplaced"] = len(offender_rel_indices) - demoted
    return list(items[:effective_prefix]) + new_scroll + new_tail, meta


def _is_political_category(item: dict) -> bool:
    return _discover_category_group(item) in {"politics", "geopolitics"}


def _preserves_discover_page_mix(
    items: list[dict],
    *,
    replace_pos: int,
    cand: dict,
    first_page_size: int = 20,
    why_now_window: int = FIRST_PAGE_WHY_NOW_WINDOW,
) -> bool:
    """Return True if swapping ``cand`` into ``replace_pos`` keeps page-1 invariants."""
    if replace_pos >= first_page_size:
        return True
    displaced = items[replace_pos]
    page = items[: min(first_page_size, len(items))]
    if _discover_archetype_group(cand) == "world_event" and _discover_archetype_group(
        displaced
    ) != "world_event":
        world_count = sum(
            1 for it in page if _discover_archetype_group(it) == "world_event"
        )
        if world_count >= 4:
            return False
    if replace_pos < why_now_window:
        top10 = items[: min(why_now_window, len(items))]
        if not _is_political_category(displaced) and _is_political_category(cand):
            non_pol = sum(1 for it in top10 if not _is_political_category(it))
            if non_pol <= 4:
                return False
    return True


def cap_futures_supply_category_window(
    items: list[dict],
    *,
    window_size: int = 20,
    max_per_category: int = 5,
    preserve_prefix: int = 3,
    why_now_window: int = FIRST_PAGE_WHY_NOW_WINDOW,
    scroll_reason_window: int = DISCOVER_VISIBLE_REASON_FLOOR_WINDOW,
) -> tuple[list[dict], dict]:
    """Keep any single futures category at ``<= max_per_category`` across top-20 futures supply.

    Runs inside ``apply_discover_display_chain`` after bundles, lead composition,
    and quality/reason floors so both served top 20 and the top-20 ``futures``
    supply window (what ``build_feed_quality_debug`` / ``audit_feed_quality``
    inspect when bundles compress page 1) respect ``top20_max_category<=5``
    without disturbing ``items[:preserve_prefix]`` (``MAX_LEAD``) or anchors.
    Swaps bottom-up across the top-20 futures positions, so excess futures sitting
    below slot 20 trade before anything on page 1 moves.
    """
    new_items = list(items)
    swapped = 0
    unswapped = 0
    over_cap_seen: list[str] = []

    def _category_counts(positions: list[int]) -> Counter[str]:
        return Counter(_futures_supply_category(new_items[pos]) for pos in positions)

    initial_positions = [
        idx for idx, it in enumerate(new_items) if it.get("type") == "futures"
    ][:window_size]
    initial_counts = _category_counts(initial_positions)
    max_before = max(initial_counts.values(), default=0)

    blocked_slots: set[int] = set()
    while True:
        futures_positions = [
            idx for idx, it in enumerate(new_items) if it.get("type") == "futures"
        ]
        top_positions = futures_positions[:window_size]
        tail_positions = futures_positions[window_size:]
        if not top_positions:
            break

        counts = _category_counts(top_positions)
        over_cats = {cat for cat, count in counts.items() if count > max_per_category}
        if not over_cats:
            break
        for cat in sorted(over_cats):
            if cat not in over_cap_seen:
                over_cap_seen.append(cat)

        if not tail_positions:
            unswapped = sum(
                max(0, count - max_per_category)
                for cat, count in counts.items()
                if cat in over_cats
            )
            break

        swapped_this_round = False
        for replace_pos in reversed(top_positions):
            if replace_pos in blocked_slots or replace_pos < preserve_prefix:
                continue
            displaced = new_items[replace_pos]
            if _futures_supply_category(displaced) not in over_cats:
                continue
            if _spacing_is_anchor(displaced) or displaced.get("_marquee_pin"):
                continue

            pick: Optional[int] = None
            for tail_pos in tail_positions:
                cand = new_items[tail_pos]
                cand_cat = _futures_supply_category(cand)
                if counts.get(cand_cat, 0) >= max_per_category:
                    continue
                if (
                    is_first_page_quality_offender(cand)
                    or is_wholly_silent_card(cand)
                    or _is_deadline_only_heatmap_card(cand)
                ):
                    continue
                if replace_pos < why_now_window and _is_reasonless(cand):
                    continue
                if (
                    window_size <= tail_pos < scroll_reason_window
                    and (
                        is_wholly_silent_card(displaced)
                        or _is_deadline_only_heatmap_card(displaced)
                    )
                ):
                    continue
                if not _preserves_discover_page_mix(
                    new_items,
                    replace_pos=replace_pos,
                    cand=cand,
                    first_page_size=window_size,
                    why_now_window=why_now_window,
                ):
                    continue
                pick = tail_pos
                break

            if pick is None:
                blocked_slots.add(replace_pos)
                continue

            new_items[replace_pos], new_items[pick] = (
                new_items[pick],
                new_items[replace_pos],
            )
            swapped += 1
            swapped_this_round = True
            break

        if not swapped_this_round:
            remaining_positions = [
                pos
                for pos in top_positions
                if _futures_supply_category(new_items[pos]) in over_cats
            ]
            unswapped = sum(
                max(0, count - max_per_category) for cat, count in counts.items() if cat in over_cats
            )
            del remaining_positions
            break

    final_positions = [
        idx for idx, it in enumerate(new_items) if it.get("type") == "futures"
    ][:window_size]
    max_after = max(_category_counts(final_positions).values(), default=0)
    return new_items, {
        "over_cap_categories": over_cap_seen,
        "swapped": swapped,
        "unswapped": unswapped,
        "max_category_before": max_before,
        "max_category_after": max_after,
    }


_DISCOVER_TAIL_RECALL_RULES: tuple[tuple[str, re.Pattern[str], float], ...] = (
    ("survivor", re.compile(r"\bsurvivor\b", re.IGNORECASE), 88),
    ("music_charts", re.compile(r"\b(spotify|billboard)\b", re.IGNORECASE), 88),
    ("film_tv_scores", re.compile(r"\brotten tomatoes\b", re.IGNORECASE), 88),
    ("macro_recession", re.compile(r"\brecession\b", re.IGNORECASE), 88),
    ("china_leadership", re.compile(r"\bxi\s+jinping\b", re.IGNORECASE), 88),
    (
        "us_2028_presidential",
        re.compile(
            r"\b2028\b.*\b(presidential|president|nominee|election)\b", re.IGNORECASE
        ),
        90,
    ),
    (
        "us_civic_power",
        re.compile(
            r"\b(2026\s+midterms|congress\s+balance|los angeles mayor|"
            r"virginia redistricting referendum)\b",
            re.IGNORECASE,
        ),
        90,
    ),
    ("major_entertainment_events", re.compile(r"\bmet gala\b", re.IGNORECASE), 88),
    ("ai_frontier", re.compile(r"\bbest ai\b", re.IGNORECASE), 88),
    (
        "spacex_launches",
        re.compile(r"\bspacex\b.*\b(starship|launch|launches)\b", re.IGNORECASE),
        88,
    ),
    (
        "federal_power",
        re.compile(
            r"\b(attorney general|fbi director|save act|cabinet|supreme court)\b",
            re.IGNORECASE,
        ),
        86,
    ),
    (
        "shareable_life_story",
        re.compile(
            r"\b("
            r"bridesmaids?|wedding|engaged|engagement|married|divorce|"
            r"pregnan(?:t|cy)|baby"
            r")\b",
            re.IGNORECASE,
        ),
        86,
    ),
    ("fifa_world_cup", re.compile(r"\b(fifa\s+)?world cup\b", re.IGNORECASE), 82),
    ("ufc_events", re.compile(r"\bufc\b", re.IGNORECASE), 82),
    (
        "grand_slam_tennis",
        re.compile(
            r"\b(wimbledon|french open|australian open|roland garros|grand slam|us open)\b",
            re.IGNORECASE,
        ),
        82,
    ),
)


def backfill_discover_editorial_tail(
    items: list[dict],
    *,
    window_size: int = 50,
    preserve_top: int = 20,
    max_insertions: int = 6,
) -> list[dict]:
    """Pull a few high-texture eligible stories into the top-50 tail.

    Discover scoring often saturates at 100, so good but slightly less timely
    culture/macro stories can sit at rank 100+ behind many same-score finance
    and politics cards. This pass leaves the first page untouched and only
    swaps a small number of strong recall candidates into positions 21-50.
    """
    if window_size <= preserve_top or max_insertions <= 0 or len(items) <= window_size:
        return items

    selected = list(items[:window_size])
    remainder = list(items[window_size:])
    insertions = 0

    def item_name(item: dict) -> str:
        return str((item.get("data") or {}).get("name") or "")

    def matches_rule(item: dict, pattern: re.Pattern[str]) -> bool:
        return bool(pattern.search(item_name(item)))

    def is_recall_item(item: dict) -> bool:
        name = item_name(item)
        return any(
            pattern.search(name) for _, pattern, _ in _DISCOVER_TAIL_RECALL_RULES
        )

    def can_replace(item: dict, candidate: dict) -> bool:
        if is_recall_item(item):
            return False
        if float(item.get("score") or 0) > float(candidate.get("score") or 0) + 15:
            return False
        return True

    for _, pattern, min_score in _DISCOVER_TAIL_RECALL_RULES:
        if insertions >= max_insertions:
            break
        if any(matches_rule(item, pattern) for item in selected):
            continue

        candidate_idx = next(
            (
                idx
                for idx, item in enumerate(remainder)
                if matches_rule(item, pattern)
                and item.get("_quality_class") not in {"low_quality", "suppress"}
                and float(item.get("score") or 0) >= min_score
            ),
            None,
        )
        if candidate_idx is None:
            continue
        candidate = remainder[candidate_idx]

        replacement_idx = next(
            (
                idx
                for idx in range(window_size - 1, preserve_top - 1, -1)
                if can_replace(selected[idx], candidate)
            ),
            None,
        )
        if replacement_idx is None:
            continue

        removed = selected[replacement_idx]
        selected[replacement_idx] = candidate
        remainder.pop(candidate_idx)
        remainder.append(removed)
        insertions += 1

    return selected + remainder



# --------------------------------------------------------------------------
# Discover: same-domain concept cards do not sit shoulder to shoulder (#2602)
# --------------------------------------------------------------------------
#
# EDITORIAL POLICY, NOT A TRUTH OR IDENTITY CORRECTION. Every card this pass
# touches is a real, eligible card and every one of them is still served: the
# pass reorders, it never drops, duplicates, rescores or re-keys. It exists
# because concept cards of one domain score off the same small formula
# (`_score_event_concept`), so they land on the same two or three score values
# and the score sort seats them as one block — four fight cards in a row at the
# tail of the saved 2026-09-17 page.

#: Slots at the head of the list this pass never reads or writes. It is the
#: composition window: the lead, the marquee seats, the first-page quota re-pick
#: and the first-page quality floor all write inside it, and none of them should
#: have to reason about one more writer. Passed in by the caller so the two
#: numbers cannot drift.
DISCOVER_SPACING_PROTECTED_PREFIX = 20

#: The most slots any single card may end up from where the score sort put it,
#: in EITHER direction. Four is the smallest bound that dissolves both saved
#: tails (2026-09-17 07:38Z run of five, 16:18Z run of four) as far as their own
#: candidate pool allows; one and two leave a run of three, three leaves a pair
#: mid-tail. It is a hard bound, asserted on the output, not a target.
DISCOVER_SPACING_MAX_DISPLACEMENT = 4

#: Concept domains a reader sees as the same kind of card. The key is the
#: adapter's stable ``data.domain`` — never ``sport_label`` or a title, which are
#: display strings and may be corrected. Absent from this map, a domain is its
#: own family.
_DISCOVER_SPACING_DOMAIN_FAMILY = {"ufc": "combat", "boxing": "combat"}

#: futures categories that read as the same subject as a concept family, so they
#: are not used as the separator between two of its cards. They are never moved
#: on their own account.
_DISCOVER_SPACING_FAMILY_CATEGORIES = {"combat": frozenset({"mma", "boxing"})}


def discover_spacing_family(item: dict) -> str | None:
    """The spacing family of a card, or ``None`` when the pass ignores it.

    Only ``concept`` cards have one. Everything else — futures, bundles, events,
    tournaments — is never deferred by this pass.
    """
    if item.get("type") != "concept":
        return None
    domain = ((item.get("data") or {}).get("domain") or "").strip().lower()
    if not domain:
        return None
    return "concept:" + _DISCOVER_SPACING_DOMAIN_FAMILY.get(domain, domain)


def _spacing_is_anchor(item: dict) -> bool:
    """Cards whose slot is somebody else's guarantee: never moved, never crossed."""
    data = item.get("data") or {}
    return bool(
        data.get("status") == "live"
        or data.get("is_marquee")
        or data.get("is_major")
        or data.get("discover_marquee_final")
        or data.get("marquee_whathit")
    )


def _spacing_separates(item: dict, family: str) -> bool:
    if discover_spacing_family(item) == family:
        return False
    data = item.get("data") or {}
    category = (data.get("llm_sport_category") or data.get("sport") or "").lower()
    related = _DISCOVER_SPACING_FAMILY_CATEGORIES.get(family.split(":", 1)[-1], ())
    return category not in related


def _spacing_run_is_at_its_share(
    family: str, run_length: int, pending: list[tuple[int, dict]]
) -> bool:
    """Has the run in hand already used up its share of the separators left?

    A separator is a SCARCE RESOURCE, and spending it is a choice about which
    run gets broken. Left-to-right greed always spends on the earliest pair,
    which is why the 2026-09-17 tail — six fight cards and two separators —
    came out ``F F S F F F F S`` -> ``F S F S F F F F``: both separators bought
    the two cheapest pairs at the top and the run of four survived intact, at
    the very END of the feed, which is the shape Alex actually complained about
    ("eight UFC cards, one golf, another UFC, then end").

    So ration instead. With ``R`` cards of the family still to place and ``K``
    usable separators still behind them, the evenest achievable grouping is
    ``ceil(R / (K + 1))`` per run; a run shorter than its share does not get to
    spend, and one that has reached its share does. On that same tail this
    yields ``F F S F F S F F`` — longest run 4 -> 2, the arithmetic optimum for
    six cards and two separators (three adjacent pairs is the floor either way).

    ``K`` counts every separator still pending rather than only those inside the
    displacement window: reachability shrinks as the pass advances, and
    OVER-counting is the safe direction — it lowers the share, spends earlier,
    and degrades toward the old greedy behaviour instead of hoarding a
    separator that the bound would never have let us reach.
    """
    remaining_family = 0
    remaining_separators = 0
    for _, candidate in pending:
        if discover_spacing_family(candidate) == family:
            remaining_family += 1
        elif not _spacing_is_anchor(candidate) and _spacing_separates(candidate, family):
            remaining_separators += 1
    if remaining_separators <= 0:
        # nothing left to ration; the run stands and is counted as unresolved.
        return False
    share = -(-(remaining_family + run_length) // (remaining_separators + 1))
    return run_length >= share


def space_discover_concept_families(
    items: list[dict],
    *,
    protected_prefix: int = DISCOVER_SPACING_PROTECTED_PREFIX,
    max_displacement: int = DISCOVER_SPACING_MAX_DISPLACEMENT,
) -> tuple[list[dict], dict]:
    """Defer a concept card that would directly follow one of its own family.

    One left-to-right pass over the canonical, already-composed order, BEFORE
    pagination. When the next card shares a spacing family with the card just
    placed, the nearest later card that separates them is served first and the
    concept card waits one slot. Rules, all asserted by the guard tests:

    * the multiset of cards is unchanged — nothing dropped, added or rescored;
    * ``items[:protected_prefix]`` is returned byte-for-byte;
    * no card ends more than ``max_displacement`` slots from its input index;
    * an anchor (live, marquee, major, kept final) keeps its exact index — it is
      never deferred and the search for a separator never crosses one;
    * when the pool has no separator left — an all-one-family list, or the last
      cards of the tail — the run is served as it stands and counted in
      ``unresolved_adjacent``. A run the pool cannot break is a fact about the
      pool (gotcha #53: it must not read the same as a clean pass);
    * it is a pure function of the input order: no clock, no request, no user,
      no ``limit``/``offset``, so every page size and every offset slices one
      and the same list.
    """
    meta = {
        "moved": 0,
        "max_displacement_seen": 0,
        "unresolved_adjacent": 0,
        "bound": max_displacement,
    }
    n = len(items)
    if n <= protected_prefix + 1 or max_displacement <= 0:
        return list(items), meta

    out: list[dict] = list(items[:protected_prefix])
    pending: list[tuple[int, dict]] = list(enumerate(items))[protected_prefix:]

    # How many of the family already sit shoulder to shoulder at the tail of
    # ``out``. Seeded from the protected prefix, then carried incrementally.
    run_length = 0
    if out:
        seed_family = discover_spacing_family(out[-1])
        if seed_family is not None:
            for placed in reversed(out):
                if discover_spacing_family(placed) != seed_family:
                    break
                run_length += 1

    while pending:
        slot = len(out)
        head_index, head = pending[0]
        family = discover_spacing_family(head)
        previous_family = discover_spacing_family(out[-1]) if out else None
        take = 0
        if (
            family is not None
            and family == previous_family
            and _spacing_run_is_at_its_share(family, run_length, pending)
            and not _spacing_is_anchor(head)
            # the head is always the most-delayed pending card, so bounding it
            # bounds every deferral. MEASURED (2026-09-17, 783 ladder shapes +
            # 2,000 random pools at 30-80% concept density): the delay this
            # clause reads never exceeds 3, so it never actually fires — the
            # binding constraint is the candidate-side break below. Kept as the
            # invariant's second half rather than deleted as dead: it is what
            # makes the bound true for any pool, not just the ones measured.
            # Its mutant `<=` is therefore EQUIVALENT and no test can kill it.
            and slot - head_index < max_displacement
        ):
            for offset_in_pending in range(1, len(pending)):
                cand_index, cand = pending[offset_in_pending]
                if cand_index - slot > max_displacement:
                    break
                if _spacing_is_anchor(cand):
                    break  # never pull a card across an anchor
                if _spacing_separates(cand, family):
                    take = offset_in_pending
                    break
        if (
            take == 0
            and family is not None
            and family == previous_family
        ):
            meta["unresolved_adjacent"] += 1
        index, item = pending.pop(take)
        if index != slot:
            meta["moved"] += 1
            meta["max_displacement_seen"] = max(
                meta["max_displacement_seen"], abs(index - slot)
            )
        out.append(item)
        placed_family = discover_spacing_family(item)
        run_length = (
            run_length + 1
            if placed_family is not None and placed_family == previous_family
            else (1 if placed_family is not None else 0)
        )
    return out, meta


def _ensure_category_hunger(
    selected: list[dict],
    all_items: list[dict],
    *,
    gate: Optional[PromotionGate] = None,
    trace: Optional[list] = None,
) -> None:
    """Give a strong missing category one first-page slot when possible."""
    if not selected:
        return

    selected_keys = {_feed_item_key(item) for item in selected}

    for target, min_score in DISCOVER_CATEGORY_HUNGER_THRESHOLDS.items():
        if any(_discover_category_group(item) == target for item in selected):
            continue

        candidates = (
            item
            for item in all_items
            if _feed_item_key(item) not in selected_keys
            and _discover_category_group(item) == target
            and item.get("score", 0) >= min_score
        )
        category_counts = Counter(_discover_category_group(item) for item in selected)
        archetype_counts = Counter(_discover_archetype_group(item) for item in selected)
        # The served rule takes the FIRST candidate and gives up on the target
        # when it has no slot. A gate-refused candidate (#5105 D2, offline only)
        # yields to the next one under that same rule.
        for candidate in candidates:
            replacement_idx = next(
                (
                    idx
                    for idx in range(len(selected) - 1, -1, -1)
                    if category_counts[_discover_category_group(selected[idx])] > 1
                    and not (
                        _discover_archetype_group(selected[idx])
                        in _DISCOVER_REQUIRED_ARCHETYPES
                        and archetype_counts[_discover_archetype_group(selected[idx])]
                        <= 1
                    )
                    and selected[idx].get("score", 0) <= candidate.get("score", 0) + 15
                ),
                None,
            )
            if replacement_idx is None:
                break
            if _promotion_allowed(
                gate, trace, candidate, slot=replacement_idx,
                mechanism="category_hunger", existing_bar=min_score,
                displaced=selected[replacement_idx], cause=f"missing category {target}",
            ):
                break
        else:
            continue
        if replacement_idx is None:
            continue

        removed = selected[replacement_idx]
        selected[replacement_idx] = candidate
        selected_keys.discard(_feed_item_key(removed))
        selected_keys.add(_feed_item_key(candidate))


def _ensure_required_archetypes(
    selected: list[dict],
    all_items: list[dict],
    *,
    gate: Optional[PromotionGate] = None,
    trace: Optional[list] = None,
) -> None:
    """Make room for at least one strong card from key first-page textures."""
    selected_keys = {_feed_item_key(item) for item in selected}

    for target in _DISCOVER_REQUIRED_ARCHETYPES:
        if any(_discover_archetype_group(item) == target for item in selected):
            continue

        candidates = [
            item
            for item in all_items
            if _feed_item_key(item) not in selected_keys
            and _discover_archetype_group(item) == target
            and item.get("score", 0) >= DISCOVER_REQUIRED_ARCHETYPE_MIN_SCORE
        ]
        if not candidates:
            continue

        archetype_counts = Counter(_discover_archetype_group(item) for item in selected)
        category_counts = Counter(_discover_category_group(item) for item in selected)
        replacement_idx = None
        for idx in range(len(selected) - 1, -1, -1):
            item = selected[idx]
            archetype = _discover_archetype_group(item)
            category = _discover_category_group(item)
            if (
                archetype in _DISCOVER_REQUIRED_ARCHETYPES
                and archetype_counts[archetype] <= 1
            ):
                continue
            if archetype_counts[archetype] <= 1 and category_counts[category] <= 1:
                continue
            replacement_idx = idx
            break

        if replacement_idx is None:
            continue

        # The slot does not depend on the candidate. The served rule takes the
        # first candidate; a gate-refused one (#5105 D2) yields to the next.
        candidate = next(
            (
                c
                for c in candidates
                if _promotion_allowed(
                    gate, trace, c, slot=replacement_idx,
                    mechanism="required_archetype",
                    existing_bar=DISCOVER_REQUIRED_ARCHETYPE_MIN_SCORE,
                    displaced=selected[replacement_idx],
                    cause=f"missing archetype {target}",
                )
            ),
            None,
        )
        if candidate is None:
            continue

        removed = selected[replacement_idx]
        selected[replacement_idx] = candidate
        selected_keys.discard(_feed_item_key(removed))
        selected_keys.add(_feed_item_key(candidate))


def _improve_strict_variety(
    selected: list[dict],
    all_items: list[dict],
    *,
    gate: Optional[PromotionGate] = None,
    trace: Optional[list] = None,
) -> None:
    """Repair strict first-page texture targets after the initial score pass."""
    if len(selected) <= 1:
        return

    first_page_size = min(20, len(selected))

    def swap_positions(a: int, b: int) -> None:
        selected[a], selected[b] = selected[b], selected[a]

    fun_archetypes = {
        "culture_moment",
        "weird_news",
        "absurd_but_real",
        "big_name",
        "sports_drama",
    }

    # Keep at least four non-politics/geopolitics cards in the top 10 when
    # already-selected cards can satisfy that without dropping stronger stories.
    top10_size = min(10, len(selected))
    while top10_size >= 4:
        top10 = selected[:top10_size]
        non_political_count = sum(
            1
            for item in top10
            if _discover_category_group(item) not in {"politics", "geopolitics"}
        )
        if non_political_count >= 4:
            break

        replacement_idx = next(
            (
                idx
                for idx in range(top10_size - 1, -1, -1)
                if _discover_category_group(selected[idx])
                in {"politics", "geopolitics"}
            ),
            None,
        )
        if replacement_idx is None:
            break
        candidate_idx = next(
            (
                idx
                for idx in range(top10_size, first_page_size)
                if _discover_category_group(selected[idx])
                not in {"politics", "geopolitics"}
                and selected[idx].get("score", 0) >= 90
                and _promotion_allowed(
                    gate, trace, selected[idx], slot=replacement_idx,
                    mechanism="strict_top10_non_political", existing_bar=90,
                    displaced=selected[replacement_idx],
                    cause="fewer than 4 non-politics cards in the top 10",
                )
            ),
            None,
        )
        if candidate_idx is None:
            break
        swap_positions(replacement_idx, candidate_idx)

    # Guarantee the opening screen has one genuinely social/fun card when a
    # strong candidate exists. Sports_story does not count here; this lane is
    # for culture, celebrity, weird news, or big-name drama.
    top10 = selected[:top10_size]
    if not any(_discover_archetype_group(item) in fun_archetypes for item in top10):
        # Depends only on the top ten, so it is the same slot whichever
        # candidate is chosen; computed first so a gate can judge that slot.
        swap_idx = next(
            (
                idx
                for idx in range(top10_size - 1, -1, -1)
                if _discover_archetype_group(selected[idx])
                not in {
                    "breaking_news",
                    "health_weather_risk",
                }
            ),
            top10_size - 1,
        )
        candidate_idx = next(
            (
                idx
                for idx in range(top10_size, first_page_size)
                if _discover_archetype_group(selected[idx]) in fun_archetypes
                and selected[idx].get("score", 0) >= 88
                and _promotion_allowed(
                    gate, trace, selected[idx], slot=swap_idx,
                    mechanism="strict_fun_card_swap", existing_bar=88,
                    displaced=selected[swap_idx],
                    cause="no social/fun card in the top 10",
                )
            ),
            None,
        )
        if candidate_idx is not None:
            swap_positions(swap_idx, candidate_idx)
        elif top10_size > 0:
            selected_keys = {_feed_item_key(item) for item in selected}
            replacement_idx = top10_size - 1
            candidate = next(
                (
                    item
                    for item in all_items
                    if _feed_item_key(item) not in selected_keys
                    and _discover_archetype_group(item) in fun_archetypes
                    and item.get("score", 0) >= 88
                    and _promotion_allowed(
                        gate, trace, item, slot=replacement_idx,
                        mechanism="strict_fun_card_insert", existing_bar=88,
                        displaced=selected[replacement_idx],
                        cause="no social/fun card in the top 10",
                    )
                ),
                None,
            )
            if candidate is not None:
                selected[replacement_idx] = candidate

    # Keep diplomatic clusters from exceeding the strict world-event cap in the
    # first 20. Prefer replacements already selected for the first page, then
    # pull a strong non-world candidate from the remainder if available.
    while True:
        first_page = selected[:first_page_size]
        world_count = sum(
            1 for item in first_page if _discover_archetype_group(item) == "world_event"
        )
        if world_count <= 4:
            break

        replacement_idx = next(
            (
                idx
                for idx in range(first_page_size - 1, -1, -1)
                if _discover_archetype_group(selected[idx]) == "world_event"
            ),
            None,
        )
        if replacement_idx is None:
            break

        selected_keys = {_feed_item_key(item) for item in selected}
        candidate_idx = next(
            (
                idx
                for idx in range(first_page_size, len(selected))
                if _discover_archetype_group(selected[idx]) != "world_event"
                and selected[idx].get("score", 0) >= 88
                and _promotion_allowed(
                    gate, trace, selected[idx], slot=replacement_idx,
                    mechanism="strict_world_event_cap_swap", existing_bar=88,
                    displaced=selected[replacement_idx],
                    cause="more than 4 world_event cards on the first page",
                )
            ),
            None,
        )
        if candidate_idx is not None:
            swap_positions(replacement_idx, candidate_idx)
            continue

        candidate = next(
            (
                item
                for item in all_items
                if _feed_item_key(item) not in selected_keys
                and _discover_archetype_group(item) != "world_event"
                and item.get("score", 0) >= 88
                and _promotion_allowed(
                    gate, trace, item, slot=replacement_idx,
                    mechanism="strict_world_event_cap_insert", existing_bar=88,
                    displaced=selected[replacement_idx],
                    cause="more than 4 world_event cards on the first page",
                )
            ),
            None,
        )
        if candidate is None:
            break
        selected[replacement_idx] = candidate

    # Keep any single futures category at <= 5 inside the first 20 (#14083 Skill 3).
    blocked_cat_slots: set[int] = set()
    while True:
        first_page = selected[:first_page_size]
        futures_in_page = [it for it in first_page if it.get("type") == "futures"]
        cat_counts = Counter(_futures_supply_category(it) for it in futures_in_page)
        over_cats = {cat for cat, count in cat_counts.items() if count > 5}
        if not over_cats:
            break

        swapped_cat_round = False
        for replacement_idx in range(first_page_size - 1, -1, -1):
            if replacement_idx in blocked_cat_slots:
                continue
            displaced = selected[replacement_idx]
            if displaced.get("type") != "futures":
                continue
            over_cat = _futures_supply_category(displaced)
            if over_cat not in over_cats:
                continue

            selected_keys = {_feed_item_key(item) for item in selected}

            def _cat_candidate_ok(cand: dict) -> bool:
                if cand.get("score", 0) < 88:
                    return False
                if cand.get("type") == "futures" and cat_counts.get(_futures_supply_category(cand), 0) >= 5:
                    return False
                if is_first_page_quality_offender(cand) or is_wholly_silent_card(cand):
                    return False
                if replacement_idx < FIRST_PAGE_WHY_NOW_WINDOW and _is_reasonless(cand):
                    return False
                if not _preserves_discover_page_mix(
                    selected,
                    replace_pos=replacement_idx,
                    cand=cand,
                    first_page_size=first_page_size,
                ):
                    return False
                if (
                    replacement_idx < top10_size
                    and _discover_archetype_group(displaced) in fun_archetypes
                    and _discover_archetype_group(cand) not in fun_archetypes
                ):
                    fun_in_top10 = sum(
                        1
                        for it in selected[:top10_size]
                        if _discover_archetype_group(it) in fun_archetypes
                    )
                    if fun_in_top10 <= 1:
                        return False
                return True

            candidate_idx = next(
                (
                    idx
                    for idx in range(first_page_size, len(selected))
                    if _cat_candidate_ok(selected[idx])
                    and _promotion_allowed(
                        gate,
                        trace,
                        selected[idx],
                        slot=replacement_idx,
                        mechanism="strict_category_cap_swap",
                        existing_bar=88,
                        displaced=displaced,
                        cause=f"more than 5 {over_cat} cards on the first page",
                    )
                ),
                None,
            )
            if candidate_idx is not None:
                swap_positions(replacement_idx, candidate_idx)
                swapped_cat_round = True
                break

            candidate = next(
                (
                    item
                    for item in all_items
                    if _feed_item_key(item) not in selected_keys
                    and _cat_candidate_ok(item)
                    and _promotion_allowed(
                        gate,
                        trace,
                        item,
                        slot=replacement_idx,
                        mechanism="strict_category_cap_insert",
                        existing_bar=88,
                        displaced=displaced,
                        cause=f"more than 5 {over_cat} cards on the first page",
                    )
                ),
                None,
            )
            if candidate is not None:
                selected[replacement_idx] = candidate
                swapped_cat_round = True
                break

            blocked_cat_slots.add(replacement_idx)

        if not swapped_cat_round:
            break


def _discover_archetype_group(item: dict) -> EditorialArchetype:
    if item.get("type") == "event":
        return "sports_story"
    data = item.get("data") or {}
    return editorial_archetype(
        data.get("name"),
        data.get("llm_sport_category") or data.get("sport_name") or data.get("sport"),
    )


def _feed_item_key(item: dict) -> tuple:
    data = item.get("data") or {}
    return (
        item.get("type"),
        data.get("id")
        or data.get("canonical_market_key")
        or data.get("name")
        or item.get("reason")
        or id(item),
    )


def apply_quality_score(raw_score: float, quality: MarketQuality) -> float:
    """Apply quality adjustment plus feed-facing score ceilings.

    The upstream futures scorer intentionally finds any market with a live
    signal, but many candidates saturate at 100. Discover needs more headroom:
    compelling stories can still max out, ordinary salient stories sit below
    them, and low-quality bucket families cannot tie the best cards.
    """
    if quality.quality_class == "suppress":
        return 0

    adjusted = max(0, raw_score + quality_score_adjustment(quality))

    if quality.quality_class == "compelling":
        return min(95, adjusted)

    if quality.quality_class == "low_quality":
        return min(65, adjusted)

    ceiling = 88 if quality.has_named_salient_entity else 82
    return min(ceiling, adjusted)


def has_strong_hook(hook_description: str | None) -> bool:
    """Return whether a hook is specific enough to improve a feed card."""
    hook = (hook_description or "").strip()
    if len(hook) < 48:
        return False
    words = re.findall(r"\b[\w'-]+\b", hook)
    if len(words) < 8:
        return False
    weak_phrases = (
        "this market is interesting",
        "this is interesting",
        "prediction market",
    )
    return not any(phrase in hook.lower() for phrase in weak_phrases)


def has_specific_explanation(
    *,
    hook_description: str | None,
    headline: str | None,
    quality: MarketQuality | None = None,
    reason: str | None = None,
) -> bool:
    """Return whether a card has enough explanation to stand on its own.

    `reason` is optional because the two kinds of caller stand at different
    points in the pipeline. The RANKING path scores a card to decide its order,
    before any reason line has been composed — it has no served copy to pass, so
    it passes none and this reads exactly as it always did. The MEASURING path
    (`feed_quality_debug`) reads a finished payload and must pass it: a card whose
    headline is a bare state word and whose reason is empty is a blank card, and
    a coverage metric that calls it explained can never fail (#4169).

    `quality` is optional for the same reason — an `event` card has no
    `MarketQuality`, and before this it was given a second, weaker definition of
    "explained" rather than this one.
    """
    if has_strong_hook(hook_description):
        return True
    if quality is not None and (
        "health_outbreak" in quality.reasons
        or "sports_personnel_story" in quality.reasons
    ):
        return True
    if reason is not None:
        served = reason.strip()
        if served and served.lower() not in _STATUS_ONLY_HEADLINES:
            return True
        if (headline or "").strip().lower() in _STATUS_ONLY_HEADLINES:
            return False
    return headline not in _GENERIC_HEADLINES


def apply_explanation_quality_score(
    raw_score: float,
    *,
    hook_description: str | None,
    headline: str | None,
    quality: MarketQuality,
) -> float:
    """Boost strong hooks and cap weakly explained cards.

    The market can still appear without a hook, but generic "Big movement" or
    "New favorite" labels should not tie richly contextualized cards unless the
    topic is self-explanatory enough to carry itself.
    """
    if has_strong_hook(hook_description):
        return min(98, raw_score + 3)

    if has_specific_explanation(
        hook_description=hook_description,
        headline=headline,
        quality=quality,
    ):
        return raw_score

    if quality.quality_class == "compelling":
        return min(93, raw_score)
    if quality.quality_class == "normal":
        return min(80, raw_score)
    return min(60, raw_score)


def quality_score_rank(raw_score: float, quality: MarketQuality) -> float:
    """Uncapped ORDERING counterpart to `apply_quality_score` (#141/Item 1).

    Applies the same additive quality adjustment used for display, but omits the
    per-class display ceilings (95/88/82/65). Those ceilings intentionally shape
    the 0-98 DISPLAY number, but for ORDERING they collapse distinct high-signal
    cards onto the same value, so the feed sort falls back to a recency tiebreak.
    Tier separation still holds via the additive adjustment (compelling +12,
    low_quality -35, suppress -100). Suppressed markets floor at 0 (they are
    filtered before this runs; the invariant is kept for safety).
    """
    if quality.quality_class == "suppress":
        return 0.0
    return max(0.0, raw_score + quality_score_adjustment(quality))


def explanation_score_rank(
    raw_score: float,
    *,
    hook_description: str | None,
    headline: str | None,
    quality: MarketQuality,
) -> float:
    """Uncapped ORDERING counterpart to `apply_explanation_quality_score`.

    Strong hooks add +3; specific explanations are neutral. Weakly explained
    cards keep the per-class demotion ceilings (93/80/60) because that is a
    genuine quality penalty (weak cards must not outrank contextualized ones),
    not display saturation. #141/Item 1.
    """
    if has_strong_hook(hook_description):
        return raw_score + 3
    if has_specific_explanation(
        hook_description=hook_description,
        headline=headline,
        quality=quality,
    ):
        return raw_score
    if quality.quality_class == "compelling":
        return min(93, raw_score)
    if quality.quality_class == "normal":
        return min(80, raw_score)
    return min(60, raw_score)


def cap_low_quality_families(items: list[dict], cap: int = 1) -> list[dict]:
    """Cap low-quality ladder/bucket/story families after scoring.

    Items are expected to be sorted later by the caller; this helper sorts by
    score first to keep the strongest representative per family.
    """
    sorted_items = sorted(
        items,
        # Keep the strongest representative per family under the de-saturated
        # ordering score, falling back to display score. #141/Item 1.
        key=lambda x: (
            x.get("_rank_score", x.get("score", 0)),
            x.get("_sort_time", 0),
        ),
        reverse=True,
    )
    counts: dict[str, int] = {}
    kept: list[dict] = []
    for item in sorted_items:
        qclass = item.get("_quality_class")
        family = item.get("_quality_story_key") or item.get("_quality_family_key")
        if qclass == "low_quality" and family:
            count = counts.get(family, 0)
            if count >= cap:
                continue
            counts[family] = count + 1
        kept.append(item)
    return kept


#: How many story-capped surplus items to carry per story (#7426). Sized to the
#: theme bundler's ``max_items_per_bundle`` (6): a bundle can never seat more
#: than that, so carrying more would be dead weight. These items are NEVER
#: served on their own — they exist only to top up a bundle that actually forms.
STORY_OVERFLOW_RESERVE = 6
_OSCARS_OVERFLOW_COLLECT_LIMIT = 48
_OSCARS_OVERFLOW_RESERVE = 12

_OSCARS_NON_WINNER_RE = re.compile(
    r"\b(nominees?|nominations?|be\s+nominated|odds\s+hit)\b",
    re.IGNORECASE,
)
_OSCARS_MAJOR_AWARD_PATTERNS: tuple[tuple[int, str, re.Pattern[str]], ...] = (
    (0, "best_picture", re.compile(r"\bbest\s+picture\b", re.IGNORECASE)),
    (1, "best_director", re.compile(r"\bbest\s+director\b", re.IGNORECASE)),
    (
        2,
        "best_actor",
        re.compile(r"\bbest\s+(?:lead(?:ing)?\s+)?actor\b", re.IGNORECASE),
    ),
    (
        3,
        "best_actress",
        re.compile(r"\bbest\s+(?:lead(?:ing)?\s+)?actress\b", re.IGNORECASE),
    ),
    (
        4,
        "best_supporting_actor",
        re.compile(r"\bbest\s+supporting\s+actor\b", re.IGNORECASE),
    ),
    (
        5,
        "best_supporting_actress",
        re.compile(r"\bbest\s+supporting\s+actress\b", re.IGNORECASE),
    ),
)
_OSCARS_SUPPORTING_RE = re.compile(r"\bsupporting\b", re.IGNORECASE)


def oscars_award_slot(market_name: str | None) -> tuple[int, str] | None:
    """Return ``(priority, canonical_slot)`` for major Oscars winner categories (#13100).

    Ruling 275: the Oscars card shows the most important awards first — Best Picture,
    then Best Director, Best Actor, and Best Actress where held — rather than letting
    craft categories or nominations crowd them out on tied static scores.
    """
    text = str(market_name or "").strip()
    if not text or _OSCARS_NON_WINNER_RE.search(text):
        return None
    for priority, slot, pattern in _OSCARS_MAJOR_AWARD_PATTERNS:
        if slot in ("best_actor", "best_actress") and _OSCARS_SUPPORTING_RE.search(text):
            continue
        if pattern.search(text):
            return (priority, slot)
    return None


def oscars_award_priority(market_name: str | None) -> int:
    """Sort key placing major Oscars winner races ahead of craft/other categories."""
    slot = oscars_award_slot(market_name)
    return slot[0] if slot is not None else 100


def _oscars_market_has_priced_outcomes(data: dict | None) -> bool:
    """True when a market payload carries at least one priced (non-withheld) outcome."""
    if not isinstance(data, dict):
        return False
    outcomes = data.get("top_outcomes") or data.get("outcomes") or ()
    for out in outcomes:
        if not isinstance(out, dict):
            continue
        p = out.get("probability")
        if isinstance(p, bool) or not isinstance(p, (int, float)):
            continue
        if math.isfinite(p) and 0.0 <= float(p) <= 1.0:
            return True
    return False


def _oscars_market_resolution_ts(data: dict | None) -> float:
    """Parse resolution_date / event_date to epoch seconds; missing returns -inf."""
    if not isinstance(data, dict):
        return float("-inf")
    raw = data.get("resolution_date") or data.get("event_date")
    if isinstance(raw, datetime):
        dt = raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    if isinstance(raw, str) and raw.strip():
        try:
            dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            return float("-inf")
    return float("-inf")


def oscars_market_rank_key(item: dict) -> tuple[int, int, float, float]:
    """Deterministic Oscars ranking & slot-dedup key (#13100, Fable 10:26 PM look).

    Order:
    1. Major award priority (Best Picture, Director, Actor, Actress, Supporting, craft).
    2. Priced outcomes first — never fold a priced market (e.g. 5869749) for an
       unpriced/withheld market (e.g. 109566) claiming the same slot.
    3. Later resolution date first (current ceremony over prior ceremony).
    4. Higher feed score.
    """
    data = item.get("data") if isinstance(item.get("data"), dict) else {}
    return (
        oscars_award_priority(data.get("name")),
        0 if _oscars_market_has_priced_outcomes(data) else 1,
        -_oscars_market_resolution_ts(data),
        -float(item.get("score") or 0),
    )


def diversify_quality_families(
    items: list[dict],
    *,
    exact_family_cap: int = 1,
    story_family_cap: int = 5,
    already_kept: list[dict] | None = None,
) -> list[dict]:
    """Cap repeated market/story families after scoring.

    This is intentionally separate from low-quality suppression: a hot story
    can still have several cards, but not enough near-duplicates to consume the
    whole first screen.

    THE STORY CAP IS A SLOT BUDGET, NOT A MEMBERSHIP BUDGET (#7426)
    ---------------------------------------------------------------
    Every per-story cap here was set when N same-story survivors meant N cards
    on the page. They no longer do: ``assemble_story_theme_bundles`` folds an
    eligible cluster into ONE card that seats up to six. So for a story that
    folds, this cap stopped protecting slots and started deleting distinct
    questions from a card that had room for them — measured on production
    2026-09-20, ``story:middle_east_conflict`` (cap 4) served a four-member
    "Middle East" bundle in one slot while ~25 distinct eligible questions
    competed for those four seats, including the cohort's second-highest-volume
    market (408,757 in 24h), which no Discover reader could reach at all.

    The fix is not a bigger dial. If the fold ever fails to form, a raised cap
    puts N same-story cards back on the page — the #1091 class. Instead the
    surplus is carried OUT OF BAND on the survivors under
    ``_story_overflow_members`` and spent only inside a bundle that actually
    forms. The returned list is unchanged, so no slot can move; a story that
    does not fold behaves exactly as it does today. Same shape as the
    ``_grouped_members`` reserve ``_dedupe_futures_by_group_id`` already keeps,
    and private keys are prefix-stripped before serving.

    Only the STORY cap feeds the reserve. An item the EXACT-family cap rejects is
    the same question in the same wording, which is what that cap exists to
    remove; reviving it into a bundle would put two phrasings of one question on
    one card.

    ``already_kept`` (#9877): cards that are ALREADY on the page and have spent
    their share of each cap. They are counted first and never returned, so a
    second pool merged in after them (#1090's broadened pass) gets only the room
    the first pool left. Without it the two pools were capped one at a time and
    then added together: Brazil's presidential race is capped at 1, and the strict
    pool kept the Polymarket card while the relaxed pool kept the Kalshi one, so
    the merged page had two.
    """
    sorted_items = sorted(
        items,
        # Keep the strongest representative per family under the de-saturated
        # ordering score, falling back to display score. #141/Item 1.
        key=lambda x: (
            x.get("_rank_score", x.get("score", 0)),
            x.get("_sort_time", 0),
        ),
        reverse=True,
    )
    exact_counts: dict[str, int] = {}
    story_counts: dict[str, int] = {}
    for placed in already_kept or ():
        placed_family = placed.get("_quality_family_key")
        placed_story = placed.get("_quality_story_key")
        if placed_family:
            exact_counts[placed_family] = exact_counts.get(placed_family, 0) + 1
        if placed_story:
            story_counts[placed_story] = story_counts.get(placed_story, 0) + 1
    per_story_caps = {
        "story:middle_east_conflict": 4,
        "story:russia_ukraine": 2,
        "story:us_2028_election": 2,
        "story:macro_rates": 3,
        "story:ai": 2,
        "story:aliens_disclosure": 2,
        "story:ipo_markets": 4,
        "story:spacex_launches": 3,
        "story:major_entertainment_events": 2,
        "story:oscars": 2,
        "story:grammys": 2,
        "story:emmys": 2,
        "story:golden_globes": 2,
        "story:met_gala": 1,
        "story:us_federal_power": 3,
        "story:drake_iceman": 1,
        "story:music_charts": 1,
        "story:billboard_hot100": 1,
        "story:billboard_200": 1,
        "story:spotify_charts": 1,
        "story:us_government_stakes": 2,
        "story:single_stock_earnings": 1,
        "story:golf_truist_championship": 3,
        "story:basketball_finals_path": 4,
        "story:fifa_world_cup": 3,
        "story:ufc_events": 3,
        "story:grand_slam_tennis": 3,
        "story:regional_us_elections": 1,
        "story:niche_low_signal_sports": 1,
        "story:minor_soccer_leagues": 1,
        # #1885. Two separate keys, deliberately, rather than folding both into
        # `story:regional_us_elections` (cap 1): that key's cap is an existing
        # Alex-set dial for school-board/city-council races, and quietly widening
        # its membership to every state Senate race would change a shipped
        # behaviour under cover of a bug fix. Separate keys mean the new families
        # are tunable without touching the old one.
        #
        # 1 for the foreign family: 11 of 30 cards was the filed symptom, and a
        # reader has no way to tell two Brazilian state races apart.
        # 2 for US state races: a competitive Senate midterm is a legitimately
        # national story, so the cap admits a pair rather than a single.
        "story:foreign_local_elections": 1,
        "story:us_state_races": 2,
    }
    # #6423. `per_story_caps` is a dict of literal keys, and a DERIVED key can
    # never be in it: one entry per golf tournament would have to be written by
    # hand before the tournament existed. Without this the whole family falls
    # through to `story_family_cap` (5), which is not a fix — it is Biltmore's
    # seven cards becoming five. Matched longest-prefix-first so a future
    # narrower prefix wins, the same way the truist arm outranks the derived
    # golf key upstream.
    prefix_story_caps = {
        GOLF_TOURNAMENT_STORY_PREFIX: 3,
        # Same 3 the literal `story:ufc_events` carried before the key was split
        # per event: the cap is a dial on how much of one card reaches a page,
        # and splitting the key must not quietly raise it to the default 5.
        UFC_EVENT_STORY_PREFIX: 3,
        US_CONGRESS_CONTROL_STORY_PREFIX: 2,
        # #13645: one-per-subject across weekly/single-stock templates for a ticker.
        EQUITY_TICKER_STORY_PREFIX: 1,
    }

    def _cap_for(story_key: str) -> int:
        exact = per_story_caps.get(story_key)
        if exact is not None:
            return exact
        # #9877: one card per national presidential race. The surplus rides the
        # #7426 overflow reserve, so a first-round question still reaches a reader
        # inside that race's bundle rather than as a second card beside it.
        if is_national_presidential_election_story_key(story_key):
            return 1
        for prefix, value in sorted(
            prefix_story_caps.items(), key=lambda kv: -len(kv[0])
        ):
            if story_key.startswith(prefix):
                return value
        return story_family_cap

    def _walk(
        national_representative: dict[str, int],
    ) -> tuple[list[dict], dict[str, list[dict]], dict[str, list[int]]]:
        walk_exact = dict(exact_counts)
        walk_story = dict(story_counts)
        pending = dict(national_representative)
        walk_kept: list[dict] = []
        story_overflow: dict[str, list[dict]] = {}
        # Positions in `kept`, NOT the survivor dicts themselves: the reserve is
        # written to a COPY at the end of this function (see below), so the
        # carrier has to be replaced in the list rather than mutated where it sits.
        story_kept_idx: dict[str, list[int]] = {}

        for item in sorted_items:
            family = item.get("_quality_family_key")
            story = item.get("_quality_story_key")

            if family and exact_family_cap > 0:
                count = walk_exact.get(family, 0)
                if count >= exact_family_cap:
                    continue

            if story and story_family_cap > 0:
                count = walk_story.get(story, 0)
                cap = min(story_family_cap, _cap_for(story))
                representative = pending.get(story)
                held_for_representative = (
                    representative is not None and representative != id(item)
                )
                if count >= cap or held_for_representative:
                    # #7426: the cap is a SLOT budget, and a story that folds into
                    # one theme bundle spends one slot however many members it
                    # carries. So the surplus is remembered rather than deleted —
                    # see STORY_OVERFLOW_RESERVE. It does NOT go back in `kept`:
                    # the returned list, and therefore every ranking, first-page
                    # and slot decision downstream, is byte-identical to before
                    # this block.
                    overflow = story_overflow.setdefault(story, [])
                    overflow_limit = (
                        _OSCARS_OVERFLOW_COLLECT_LIMIT
                        if story == "story:oscars"
                        else STORY_OVERFLOW_RESERVE
                    )
                    if len(overflow) < overflow_limit:
                        overflow.append(item)
                    continue

            if family:
                walk_exact[family] = walk_exact.get(family, 0) + 1
            if story:
                walk_story[story] = walk_story.get(story, 0) + 1
                story_kept_idx.setdefault(story, []).append(len(walk_kept))
                pending.pop(story, None)
            walk_kept.append(item)
        return walk_kept, story_overflow, story_kept_idx

    # #10356: a national race's card is its overall-winner question, else its
    # first-round-winner question, else (no entry) the top-ranked member as
    # before. Until that member is seated, the race's other members take the
    # overflow path the cap would have sent them down anyway — the cap is 1, so
    # exactly one member is seated either way, and nothing outside these races
    # is touched. A disabled story cap, or a race `already_kept` has filled,
    # gets no entry: no member can be held back or seated there either way.
    candidates = (
        {
            story: ids
            for story, ids in _national_race_representatives(
                sorted_items,
                exact_counts=exact_counts,
                exact_family_cap=exact_family_cap,
            ).items()
            if story_counts.get(story, 0) < min(story_family_cap, _cap_for(story))
        }
        if story_family_cap > 0
        else {}
    )
    # A candidate is kept only if the walk actually SEATS it. An earlier item
    # sharing its family can be refused by its own full story (or held for its
    # own race) and so spend no family seat — predicting that ahead of the walk
    # vetoed eligible overall questions. When the walk refuses a choice, holding
    # the race back left it with no card, so that race moves to its next
    # candidate and, when none remain, to today's top-ranked member. Every round
    # retires at least one candidate, so this ends; with no refusal (the normal
    # case) the walk runs once.
    next_candidate = {story: 0 for story in candidates}
    while True:
        national_representative = {
            story: ids[next_candidate[story]]
            for story, ids in candidates.items()
            if next_candidate[story] < len(ids)
        }
        kept, story_overflow, story_kept_idx = _walk(national_representative)
        seated = {id(item) for item in kept}
        refused = [
            story
            for story, item_id in national_representative.items()
            if item_id not in seated
        ]
        if not refused:
            break
        for story in refused:
            next_candidate[story] += 1

    # Attach each story's surplus to EVERY survivor of that story, sharing one
    # list object. Not just the top one: a later pass may drop any single item,
    # and hanging the reserve off one carrier would make its survival the thing
    # that decides whether the bundle is complete.
    #
    # THE RESERVE IS WRITTEN TO A COPY, NEVER IN PLACE (#7426 repair,
    # CERT-3162). The fused broaden pass (`FEED_FUSED_BROADEN_PASS`, default ON)
    # builds its strict and relaxed pools OVER THE SAME DICT OBJECTS and runs
    # this function once per pool, in turn. An in-place write here therefore
    # stamped the relaxed pool's surplus onto items the strict pool also holds,
    # and a strict bundle could seat relaxed-only members with the thin-pool
    # broadening gate shut. Writing to a shallow copy keeps each pass's reserve
    # pool-local: the carrier a reserve lands on is never a dict the other pool
    # holds. Only carriers that actually GET a reserve are copied, so identity is
    # unchanged for the rest of the list — and nothing downstream depends on the
    # identity of a carrier either way, because the pools are merged by item id
    # (`(it.get("data") or {}).get("id")`), never by object identity.
    for story, overflow in story_overflow.items():
        if story == "story:oscars" and overflow:
            overflow = sorted(
                overflow,
                key=oscars_market_rank_key,
            )[:_OSCARS_OVERFLOW_RESERVE]
        for idx in story_kept_idx.get(story, ()):
            kept[idx] = {**kept[idx], "_story_overflow_members": overflow}

    return kept


# --- #490: confidence signal (1-3 bars) -------------------------------------
# A data-driven "how much do we trust this probability" score, derived ONLY
# from signals a feed candidate already carries: how many independent sources
# priced it, whether it has recent movement (live interest), whether real money
# traded, and — when measurable — whether the sources agree. Rendered as a 1-3
# bar signal glyph (Alex ruling 2026-07-23; cell-signal metaphor). Pure, like
# the rest of this module: no DB, no app imports. The frontend maps tier -> bars
# and its tooltip names these inputs, so the glyph is never unexplained chrome.

# Tier thresholds (see #490). Kept as constants — data-driven inputs, fixed
# cut points — so a re-calibration is a one-line change with a guard test.
CONFIDENCE_TIER_HIGH = 0.70
CONFIDENCE_TIER_MODERATE = 0.40

ConfidenceTier = Literal["high", "moderate", "low"]

# Signal weights (#490). When a signal is unavailable (e.g. source-agreement is
# not computable on a single-source market) its weight is dropped and the score
# renormalizes over the signals we DO have — so a well-sourced, actively-traded
# market can still reach "high" without every input present.
_CONF_W_SOURCES = 0.45
_CONF_W_MOVEMENT = 0.25
_CONF_W_VOLUME = 0.15
_CONF_W_AGREE = 0.15

# Source count saturates at 3: one source is thin, three-plus is a full bar.
_CONF_SOURCE_SATURATION = 3

# Cross-source agreement: independent sources "agree" when their home-prob spread
# is within this band (10 points). Used to populate the calibration-ready
# ``sources_agree`` signal (L2-172) — see ``cross_source_agreement``.
_CONF_AGREE_SPREAD = 0.10


def cross_source_agreement(
    probabilities: "list[float] | None",
    *,
    spread_threshold: float = _CONF_AGREE_SPREAD,
) -> "bool | None":
    """Do independent sources agree on the probability?

    ``True``/``False`` when there are >=2 numeric readings (agree = spread within
    ``spread_threshold``); ``None`` when agreement isn't measurable (0-1 readings)
    so the confidence signal drops it rather than guessing. Pure, like the rest of
    this module — the frontend mirrors it in ``lib/confidence.ts``.
    """
    vals = [
        float(p)
        for p in (probabilities or [])
        if isinstance(p, (int, float)) and not isinstance(p, bool)
    ]
    if len(vals) < 2:
        return None
    return (max(vals) - min(vals)) <= spread_threshold


def compute_confidence_score(
    *,
    source_count: "int | None",
    has_recent_movement: bool = False,
    has_volume: bool = False,
    sources_agree: "bool | None" = None,
) -> float:
    """Confidence (0.0-1.0) in a feed probability, from signals already present.

    Inputs (all optional except source_count, which is the backbone):
      - ``source_count``      how many independent sources priced this question
      - ``has_recent_movement`` a non-trivial 24h price change (live interest)
      - ``has_volume``        real money traded in the last 24h
      - ``sources_agree``     ``True``/``False`` when a cross-source spread is
                               measurable; ``None`` when it isn't (its weight is
                               then dropped and the rest renormalize).

    Returns 0.0 when there is no signal at all (no sources, nothing else).
    """
    sc = max(0, int(source_count or 0))
    components: list[tuple[float, float]] = [
        (
            min(sc, _CONF_SOURCE_SATURATION) / float(_CONF_SOURCE_SATURATION),
            _CONF_W_SOURCES,
        ),
        (1.0 if has_recent_movement else 0.0, _CONF_W_MOVEMENT),
        (1.0 if has_volume else 0.0, _CONF_W_VOLUME),
    ]
    if sources_agree is not None:
        components.append((1.0 if sources_agree else 0.0, _CONF_W_AGREE))

    total_weight = sum(w for _, w in components)
    if total_weight <= 0:
        return 0.0
    score = sum(value * weight for value, weight in components) / total_weight
    return round(max(0.0, min(1.0, score)), 4)


def confidence_tier(score: float) -> ConfidenceTier:
    """Map a 0-1 confidence score to a tier (high/moderate/low)."""
    if score >= CONFIDENCE_TIER_HIGH:
        return "high"
    if score >= CONFIDENCE_TIER_MODERATE:
        return "moderate"
    return "low"


# tier -> number of filled signal bars (out of 3). Single source of truth on the
# backend; the frontend keeps an identical map for the client-computed event hero.
CONFIDENCE_TIER_BARS: dict[str, int] = {"high": 3, "moderate": 2, "low": 1}


def confidence_signal(
    *,
    source_count: "int | None",
    has_recent_movement: bool = False,
    has_volume: bool = False,
    sources_agree: "bool | None" = None,
    has_closing_line: "bool | None" = None,
) -> "dict | None":
    """Build the feed-card confidence payload, or ``None`` when there's no signal.

    Returns ``{"score", "tier", "bars"}`` (plus an optional ``"signals"`` sub-dict).
    ``None`` (glyph absent) when we can't even count a single source — the frontend
    renders nothing rather than a misleading empty bar (#490 "render only where
    present").

    ``sources_agree`` (cross-source spread) and ``has_closing_line`` are recorded
    raw under ``"signals"`` for later calibration against labeled outcomes (the
    interestingness posture, L2-172). They are intentionally NOT fed into the live
    weighted score yet: today's tier stays driven by the three signals #490
    shipped (source count, recent movement, real volume), so the shipped
    distribution is frozen — weights untouched, signals populated. A future
    calibration decides their weight.
    """
    if not source_count:
        return None
    score = compute_confidence_score(
        source_count=source_count,
        has_recent_movement=has_recent_movement,
        has_volume=has_volume,
    )
    tier = confidence_tier(score)
    payload: dict = {"score": score, "tier": tier, "bars": CONFIDENCE_TIER_BARS[tier]}
    signals: dict = {}
    if sources_agree is not None:
        signals["sources_agree"] = bool(sources_agree)
    if has_closing_line is not None:
        signals["has_closing_line"] = bool(has_closing_line)
    if signals:
        payload["signals"] = signals
    return payload
