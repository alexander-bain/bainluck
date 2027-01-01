"""#698 — what a settled detail row may SAY about its own result.

A read-only display contract, served beside `is_winner` / `resolution_source`
on `/api/futures/{id}` outcomes. It writes nothing and changes no stored flag,
price, opening/calibration field, source tier, market shape or filter.

## Why the two existing fields are not enough

`/futures/62134744` (*Marchi vs. Lokoli: Match O/U 21.5*, Polymarket, resolved)
stores BOTH legs as `current_probability 0.500000, is_winner false,
resolution_source 'clob_authoritative'`. The renderer's verdict rule
(`OutcomeRow.outcomeRowVerdict`) reads only the grade and the source, so a
resolved market with a sourced `false` printed **Lost · 0% · Settled** on both
rows — a literal 0% the stored data never contained, over a price that says
nothing was decided. A tier-3 source name is provenance, not a statement that
this exact token received a definite binary payout: `false` is also the column
DEFAULT (#4788), and a 50/50 last price is what a void, a refund, an unconfirmed
call or a stale book can all look like. Whether this match voided is UNKNOWN —
the venue read stopped on a 403 and was not retried — and this module does not
decide it.

So the contract states only what the STORED row supports:

- a finite stored price strictly between 0 and 1 is never a result, whatever the
  grade or source says (`nonterminal_stored_price`) — no rounding threshold, so
  0.001 / 0.999 are unknown too;
- exact 1 + `true`, or exact 0 + `false`, with a recognised grade source and no
  retraction, is a result (`stored_terminal_agreement`). That is two stored
  fields agreeing, NOT independent venue verification, and the basis says so;
- anything missing, unrecognised, retracted, invalid or disagreeing is unknown,
  with a basis naming which. A missing value is never read as zero.

Every outcome is judged on its own row. There is deliberately NO pair or field
rule: a genuinely independent field (`12194657`, ten candidates at 0/false)
can settle with no affirmative winner, so all-losses is not a contradiction,
and this serializer carries no existing explicit complementary-pair identity to
build a pair rule on. Generalising quantity/field/duel boards into pairs would
be the guess this contract exists to stop making.

## Scope

Resolved Polymarket markets only (`applies_to_market`). Every outcome on a
targeted payload carries the object, so a client can tell "this server says
unknown" from "this server predates the field". Other sources' graded-priceless
contracts (#10066 / #10964) are untouched because they are not targeted.

One more market is covered, by its own function: a Kalshi market the venue
itself VOIDED (`voided_market_display`, #12656). There the venue's word is
stored, so the row does not say unknown. It says void.

Pure module: imports only `resolution_authority` and the void's names from
`kalshi_resolution_window`, no DB or network.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from app.utils.kalshi_resolution_window import (
    KALSHI_MARKET_SOURCE,
    KALSHI_RESOLVED_STATUS,
    VENUE_VOIDED_METADATA_KEY,
)
from app.utils.resolution_authority import KNOWN_SOURCES, is_authoritative

# Mirror of `RETRACTION_SOURCE` in `app/utils/kalshi_fabricated_loss.py` and of
# `RETRACTED_RESOLUTION_SOURCE` in `frontend/components/futures/OutcomeRow.tsx`.
RETRACTED_SOURCE = "ungradeable_result"

VERDICT_WON = "won"
VERDICT_LOST = "lost"
VERDICT_UNKNOWN = "unknown"
VERDICT_VOID = "void"

BASIS_TERMINAL_AGREEMENT = "stored_terminal_agreement"
BASIS_NONTERMINAL_PRICE = "nonterminal_stored_price"
BASIS_CONFLICTING = "conflicting_stored_evidence"
BASIS_RETRACTED = "retracted_grade"
BASIS_MISSING_SOURCE = "missing_grade_source"
BASIS_UNRECOGNIZED_SOURCE = "unrecognized_grade_source"
BASIS_MISSING_GRADE = "missing_grade"
BASIS_MISSING_PRICE = "missing_stored_price"
BASIS_INVALID_PRICE = "invalid_stored_price"
BASIS_VENUE_VOIDED = "venue_voided"
BASIS_STEPPED_PAYOUT = "stepped_payout_series"

TARGETED_SOURCES: frozenset[str] = frozenset({"polymarket"})


def applies_to_market(market: Any) -> bool:
    """True when this market's detail outcomes carry `settlement_display`."""
    return (
        getattr(market, "source", None) in TARGETED_SOURCES
        and getattr(market, "status", None) == "resolved"
    )


#: Kalshi's Ladder and Escalator series pay in steps, so a result that names no
#: side may be their normal payout and not a void. Nobody has checked (#12656),
#: so these stay "unknown".
STEPPED_PAYOUT_WORDS = ("ESCALATOR", "LADDER")


def voided_market_display(
    market: Any, outcomes: Iterable[Any]
) -> dict[str, str] | None:
    """The one verdict EVERY row of a voided market carries, or None (#12656, 175: A).

    What a reader saw: a match the venue called off was served as settled with
    47% on one side and no word about the void. `market_metadata.venue_voided` is
    the venue's own answer, written by `kalshi_resolution_sweep` once every leg
    was final and none named a winner.

    A leg the venue has graded since then is newer than that note, so the note is
    dropped and the rows keep their grades. A grade of our own (a score, a price)
    does not count: it says who won the game, not what the market paid.
    """
    if (
        getattr(market, "source", None) != KALSHI_MARKET_SOURCE
        or getattr(market, "status", None) != KALSHI_RESOLVED_STATUS
    ):
        return None
    metadata = getattr(market, "market_metadata", None)
    if (
        not isinstance(metadata, Mapping)
        or metadata.get(VENUE_VOIDED_METADATA_KEY) is not True
    ):
        return None
    if any(is_authoritative(getattr(o, "resolution_source", None)) for o in outcomes):
        return None
    series = str(getattr(market, "external_id", None) or "").upper().split("-")[0]
    if any(word in series for word in STEPPED_PAYOUT_WORDS):
        return {"verdict": VERDICT_UNKNOWN, "basis": BASIS_STEPPED_PAYOUT}
    return {"verdict": VERDICT_VOID, "basis": BASIS_VENUE_VOIDED}


def _stored_price(value: Any) -> tuple[Optional[Decimal], Optional[str]]:
    """The stored price as an exact Decimal, or the basis that refuses it."""
    if value is None:
        return None, BASIS_MISSING_PRICE
    if isinstance(value, bool):
        return None, BASIS_INVALID_PRICE
    try:
        price = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None, BASIS_INVALID_PRICE
    if not price.is_finite() or price < 0 or price > 1:
        return None, BASIS_INVALID_PRICE
    return price, None


def settlement_display(
    *,
    is_winner: Optional[bool],
    resolution_source: Optional[str],
    stored_probability: Any,
) -> dict[str, str]:
    """`{"verdict": won|lost|unknown, "basis": <stored evidence>}` for one row.

    Read from the STORED row (`current_probability`), never from the served
    number, which later display steps may normalise or withhold.
    """

    def unknown(basis: str) -> dict[str, str]:
        return {"verdict": VERDICT_UNKNOWN, "basis": basis}

    # The retraction is refused first and unconditionally, exactly as the
    # renderer's own rule does: a leg we declared unknowable is never a result.
    if resolution_source == RETRACTED_SOURCE:
        return unknown(BASIS_RETRACTED)
    if not resolution_source:
        return unknown(BASIS_MISSING_SOURCE)
    if resolution_source not in KNOWN_SOURCES:
        return unknown(BASIS_UNRECOGNIZED_SOURCE)
    if is_winner is None:
        return unknown(BASIS_MISSING_GRADE)
    price, refused = _stored_price(stored_probability)
    if price is None:
        return unknown(refused or BASIS_INVALID_PRICE)
    if 0 < price < 1:
        return unknown(BASIS_NONTERMINAL_PRICE)
    if price == 1 and is_winner is True:
        return {"verdict": VERDICT_WON, "basis": BASIS_TERMINAL_AGREEMENT}
    if price == 0 and is_winner is False:
        return {"verdict": VERDICT_LOST, "basis": BASIS_TERMINAL_AGREEMENT}
    return unknown(BASIS_CONFLICTING)


# ---------------------------------------------------------------------------
# The whole market: what kind of closed is it?
#
# `status` is one word for two different things. It is "resolved" when the venue
# named a winner, and it was also "resolved" when our own clock had closed a board
# on a wrong date with nobody graded. A reader saw "Final Results" over the second
# kind. `result_state` is the field that tells them apart; `status` keeps its words
# because the iPhone app and every list key off them.
# ---------------------------------------------------------------------------

#: Somebody is confirmed to have won. The only state that may be called final results.
RESULT_WINNER_CONFIRMED = "winner_confirmed"
#: Every listed option is confirmed to have lost.
RESULT_NONE_WON = "none_won"
#: The venue voided the market, so no side won.
RESULT_VOIDED = "voided"
#: The market is closed and nobody is confirmed to have won it.
RESULT_UNCONFIRMED = "unconfirmed"

RESULT_STATES: tuple[str, ...] = (
    RESULT_WINNER_CONFIRMED,
    RESULT_NONE_WON,
    RESULT_VOIDED,
    RESULT_UNCONFIRMED,
)


def _served_row_verdict(row: Mapping[str, Any]) -> str | None:
    """``won``, ``lost``, ``void``, or None for one SERVED row on a closed market.

    The rule the page prints a row by (`outcomeRowVerdict`), so the market's state
    can never disagree with the rows under it: a grade that was taken back says
    nothing, a served verdict is the answer, and `is_winner` counts only when its
    source is not a served null. An absent source is an older answer, not a null.
    """
    display = row.get("settlement_display") or {}
    if display.get("verdict") == VERDICT_VOID:
        return VERDICT_VOID
    if row.get("resolution_source") == RETRACTED_SOURCE:
        return None
    if display:
        verdict = display.get("verdict")
        return verdict if verdict in (VERDICT_WON, VERDICT_LOST) else None
    if "resolution_source" in row and row["resolution_source"] is None:
        return None
    if row.get("is_winner") is None:
        return None
    return VERDICT_WON if row["is_winner"] else VERDICT_LOST


def market_result_state(detail: Mapping[str, Any]) -> str | None:
    """One of :data:`RESULT_STATES` for a closed market's served answer, else None.

    None means the market is not closed (open, or withdrawn by the venue), so there
    is no result to describe. Two calls are deliberately cautious:

    * two winners on a market that says only one can win is a contradiction, and
      nothing here can say which one is wrong, so no winner is confirmed;
    * two options that both lost is the same contradiction on a two-sided market.

    The cases, one by one, are in ``contracts/futures_result_state.json``.
    """
    if detail.get("status") != "resolved":
        return None
    verdicts = [_served_row_verdict(row) for row in detail.get("outcomes") or ()]
    won = verdicts.count(VERDICT_WON)
    if won == 1 or (won > 1 and detail.get("mutually_exclusive") is not True):
        return RESULT_WINNER_CONFIRMED
    if verdicts and verdicts.count(VERDICT_VOID) == len(verdicts):
        return RESULT_VOIDED
    if (
        verdicts
        and len(verdicts) != 2
        and verdicts.count(VERDICT_LOST) == len(verdicts)
    ):
        return RESULT_NONE_WON
    return RESULT_UNCONFIRMED
