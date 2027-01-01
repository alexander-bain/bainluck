"""Write the private market snapshot that derived-card review reads (#16813, #14077).

Run from backend. From the database DATABASE_URL names, which is told to refuse writes:

  python scripts/export_derived_cu_snapshot.py --database --ask-venues \\
    --output /private/snapshot.json --rows-output /private/rows.json

Or offline, from the rows file such a run wrote. Prices age with the clock, and --as-of
with the as_of of the first receipt makes the first snapshot again:

  python scripts/export_derived_cu_snapshot.py --from-json /private/rows.json \\
    --output /private/again.json

The snapshot holds open one-winner markets, and the receipt counts why each other market
was left out. Each probability and percent is the one the market's own page prints, and so
is the name of each option with a price. A price the page hides is marked withheld,
whatever book the venue gives later. Behind a wide book the page goes by the last trade,
which is read together with the prices. A market whose trades are not known is held back
(no_trade_evidence), and so is one whose page prints more than its own row (joined_page).
Beside the numbers go the bid, the ask, the hours since a poll last confirmed the price,
the total before the site scaled the field to 100, and how many options have no price. A
poor book is exported as it is: staging refuses it by name.

The database does not say what the rules of an option are, or when its bid and ask were
read. A trade moves the price and its time and leaves those two as they were. So both come
from the venues' public APIs, asked by --ask-venues after the prices were read. A market
without that answer is held back (no_venue_answer). So is one where any option's rules are
missing, or settle a shared win in a way staging has no words for (unread_tie_rule).

The venue also says who the contenders are. A market is held back when we lack one of them
(partial_field) or hold one that is not open (option_not_open). By the owner's ruling two
kinds of option are no contender, and neither is ever listed as one: a reserve slot that
never opened, and an option the venue has settled as No. A Yes holds the market back
(graded_option). So does every option that is less clear: paused, disputed, split, closed
without a result, or impossible to read. The rows file keeps the answers, and a replay
asks nobody.

Names decide three things. A condition at Polymarket is one option when its labels are
"Yes" and "No", and two when they are two names. Under any other labels there can be a
contender nobody can read, and the market is held back. So it is when a "No" side at
Kalshi is blank, or names a contender that has no option there. A slot is empty only under
a name that nobody can have, so a "Team GB" or a "Driver 44" we lack holds the market
back. And an option is whoever the venue says it is today. An "Other" of ours that is a
club there counts as a contender without a price, and a price stored under a name the
venue does not give today holds the market back (option_name_differs).

Both files hold real titles and prices. They are created once, readable by their owner
only, and never inside a git checkout. The terminal gets counts, and titles with
--show-titles. The exit code is 1 when the export was refused or held nothing. A database
is not read in busy hours (app/utils/busy_db_defer.py). On a private copy,
BUSY_DB_DEFER_HOURS_UTC=0-0 says there are none. Nothing here writes to a database,
serves, publishes or schedules.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any, Literal

REPO = Path(__file__).resolve().parents[2]
if __name__ == "__main__":
    sys.path.insert(0, str(REPO / "backend"))

import httpx
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationError,
)
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.models.models import FuturesMarket, FuturesOutcome
from app.routes.futures import _format_market_detail
from app.services.kalshi_api import KalshiAPIService
from app.services.polymarket_api import PolymarketAPIService
from app.tasks.polymarket_open_contracts import contract_key
from app.tasks.venue_poll_pm_clob import CLOB_TOKENS_PER_REQUEST
from app.utils.busy_db_defer import in_busy_window
from app.utils.duplicate_condition_outcomes import drop_duplicate_legs
from app.utils.event_awards import is_grammy_general_field_market
from app.utils.futures_dated_trades import TRADE_OUTCOMES, marked_trade_outcome_ids
from app.utils.futures_liveness import VENUE_SETTLED_KEY
from app.utils.futures_price_screen import (
    _closest_trade_by_outcome,
    _newest_venue_trade_rows,
    _refuted_midpoint_candidates,
    _refuted_midpoint_verdicts,
    _unlocated_in_broken_field_outcome_ids,
    _unsupported_head_outcome_ids,
    _unsupported_price_candidates,
    _unsupported_price_verdicts,
    free_per_leg_withheld_outcome_ids,
)
from app.utils.futures_unsupported_price import (
    market_is_proved_exclusive_field,
    row_carries_a_verdict,
)
from app.utils.futures_verified_title import MarketFacts, question_for
from app.utils.graded_card import rendered_percent
from app.utils.grid_out_division_legs import division_of_champion_season
from app.utils.kalshi_market_status import gradeable_winner
from app.utils.kalshi_threshold_label import THRESHOLD_LABEL_KEY
from app.utils.ladder_monotonicity import cumulative_outcome_ladder
from app.utils.market_shape import (
    REL_COMPETITORS,
    REL_COMPLEMENTS,
    REL_RANGES,
    REL_UNKNOWN,
    venue_leg_count,
)
from app.utils.migration_lock_budget import psycopg2_url
from app.utils.outcome_display import (
    is_placeholder_outcome_name,
    is_unbacked_leg,
)
from app.utils.polymarket_settlement_scan import venue_terminal_leg_result
from app.utils.registered_futures_pairs import get_registered_futures_pair
from app.utils.superseded_name_twins import drop_superseded_name_twins
from app.utils.venue_competition import POLYMARKET_EVENT_SLUG_KEY

ROWS_SCHEMA = "derived-cu-rows/4"
_MARKETS_PER_READ = 200
_POLYMARKET_BATCH = 20
#: What a refused call raises, and what an answer of some other shape does.
_NO_ANSWER = (httpx.HTTPError, ValueError, TypeError, LookupError, AttributeError)
#: A venue that fails this many calls in a row is not asked again.
_FAILURES_IN_A_ROW = 3
#: The only parts of a market's metadata read here. The rest can be long and stays behind.
_METADATA = (
    "shape",
    "event_title",
    "market_count",
    POLYMARKET_EVENT_SLUG_KEY,
    VENUE_SETTLED_KEY,
    THRESHOLD_LABEL_KEY,
    TRADE_OUTCOMES,
)
#: One side of a Polymarket condition wins when the other loses.
_OTHER_SIDE = {"won": "lost", "lost": "won"}
#: How each database is told to refuse writes, how it confirms that, and how it is undone.
_READ_ONLY = {
    "postgresql": (
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
        ("SHOW transaction_read_only", "on"),
        None,
    ),
    "sqlite": (
        "PRAGMA query_only = ON",
        ("PRAGMA query_only", 1),
        "PRAGMA query_only = OFF",
    ),
}
#: A quote stamped this far ahead of our clock is new. Further ahead, nobody knows its age.
_CLOCK_SKEW_HOURS = 5 / 60
#: How a market's options relate when one of them wins, or when nobody has said.
_ONE_WINNER = {REL_COMPETITORS, REL_COMPLEMENTS, REL_RANGES, REL_UNKNOWN}
#: The site's own mark on a field that lacks options its venue lists, and how many those are.
_LISTED = re.compile(r"partial_field:\d+of(\d{1,6})\b")
_POLITICAL = re.compile(r"politic|election|government")


class Excluded(ValueError):
    """One market stays out of the snapshot. The message is the reason the receipt counts."""


class ExportRefused(ValueError):
    """The whole export stops. The message names no market, price or address."""


# --- rows as the database holds them -----------------------------------------------

_Price = Annotated[float | None, Field(ge=0, le=1)]


class _Exact(BaseModel):
    """Only a time is converted, and a key nobody here knows is refused."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class OptionRow(_Exact):
    id: Annotated[int, Field(gt=0)]
    external_id: str | None
    name: str
    current_probability: _Price
    current_yes_bid: _Price
    current_yes_ask: _Price
    is_winner: bool | None
    resolution_source: str | None
    #: When a poll last confirmed the price, moved or not.
    last_updated: Annotated[AwareDatetime | None, Field(strict=False)]
    #: What was traded in a day, and when the venue said so.
    volume_24h: Annotated[float | None, Field(ge=0)]
    volume_24h_at: Annotated[AwareDatetime | None, Field(strict=False)]
    #: The last trade in the newest capture from this venue, or one of each when several
    #: share that moment. The page reads it behind a wide book only. ``None``: not read.
    newest_trades: list[_Price] | None


class VenueLeg(_Exact):
    """What the venue itself says about one option."""

    name: str | None
    #: ``unclear`` is every state that is none of the others: paused, disputed, split, or
    #: closed without a result.
    state: Literal["open", "never_opened", "lost", "won", "unclear"]
    #: Its text on how the option settles, or ``None`` when the option came without one.
    rules: str | None
    bid: _Price
    ask: _Price


class VenueAnswer(_Exact):
    #: Taken before the venue was asked, so every bid and ask is at least this new.
    read_at: Annotated[AwareDatetime, Field(strict=False)]
    #: Each option the venue lists, by its id there, whether or not we hold it.
    legs: dict[str, VenueLeg]
    #: What ``legs`` lacks: options in its raw list that could not be read or told apart,
    #: and whoever else can stand on the other side of one.
    unread: Annotated[int, Field(ge=0)]


class MarketRow(_Exact):
    id: Annotated[int, Field(gt=0)]
    source: str
    #: The venue's own id for the event.
    external_id: str
    group_type: str | None
    name: str
    category: str | None
    llm_sport_category: str | None
    category_tags: list[JsonValue] | None
    market_type: str | None
    #: Our own name for what the market asks, where several markets ask the same.
    canonical_market_key: str | None
    market_metadata: dict[str, JsonValue] | None
    mutually_exclusive: bool | None
    status: str
    #: The database has no rules text and no time for a bid or an ask. A row read there
    #: starts with ``None``: the venue has not been asked.
    venue: VenueAnswer | None
    #: ``None`` when the market's own row already rules it out: its options are not read.
    outcomes: list[OptionRow] | None


def _joined_page(market: MarketRow) -> bool:
    """Its page prints more than its own row: one number made from several venues, another
    venue's list, or a list the playoff grid has shortened.
    """
    facts = MarketFacts(
        market_id=market.id,
        source=market.source,
        external_id=market.external_id,
        status=market.status,
        mutually_exclusive=market.mutually_exclusive,
        resolution_date=None,
        metadata=market.market_metadata or {},
    )
    return bool(
        question_for(facts)
        or get_registered_futures_pair(market.id)
        or is_grammy_general_field_market(market)
        or division_of_champion_season(market)
    )


def ruled_out(market: MarketRow) -> str | None:
    """Why this market can never be exported, judged without its options."""
    meta = market.market_metadata or {}
    if market.status != "open" or meta.get(VENUE_SETTLED_KEY):
        return "not_open"
    if market.group_type == "polymarket_sub_market":
        return "sub_market"
    shape = meta.get("shape") or {}
    if not isinstance(shape, dict):
        return "unusable_row"
    if (
        # The column defaults to true, so the shape is asked as well.
        market.mutually_exclusive is not True
        or str(shape.get("expected_winners") or 1).strip() != "1"
        or str(shape.get("outcome_relation") or REL_UNKNOWN) not in _ONE_WINNER
    ):
        return "not_mutually_exclusive"
    if _joined_page(market):
        return "joined_page"
    # The venue can say what the options we lack are, and a readable mark how many.
    marked = str(shape.get("evidence"))
    short = shape.get("exhaustive") is False or "partial_field:" in marked
    return "partial_field" if short and not _LISTED.search(marked) else None


# --- how a shared win counts -------------------------------------------------------

#: Any of these can mean two names at the top, or a prize in parts.
_SHARED_WIN = re.compile(
    r"\b(?:ties?|tied|tying|tie-?break\w*|dead[- ]?heats?|draws?|drawn|level|co-\w+|joint\w*|"
    r"shar(?:e|es|ed|ing)|split\w*|equal\w*|alphabet\w*|multiple|several|both|each|two|three|"
    r"more than one|or more|winners|(?-i:champions)|single|sole|outright|alongside|together|"
    r"simultaneous\w*|half|halves|fraction\w*|pro[- ]?rat\w*|proportion\w*|partial\w*|divid\w*|"
    r"pays?|paid|payouts?|refund\w*|void\w*|(?:last|family) names?|surnames?)\b|"
    r"50 ?[-/%]|(?<![\d.])0?\.50?\b",
    re.IGNORECASE,
)
_CONDITION = re.compile(
    r"\b(?:if|unless|should|when|whenever|where|while|until|except|provided|otherwise|"
    r"in (?:the )?(?:event|case))\b",
    re.IGNORECASE,
)
#: The conditions every market has: the option wins, loses early, or nobody wins at all.
_ORDINARY = re.compile(
    r'(?:This|The) market (?:will resolve|resolves) to "?Yes"? if .+|'
    r'If .+ (?:this|the) market (?:will resolve|resolves) to "?Yes"?\.|'
    r'Otherwise, (?:it|this market) will resolve to "?No"?\.|'
    r"If,? .*\b(?:cancell?ed|postponed|no winner is declared)\b.*, "
    r'this market will resolve to "?(?:Other|No)"?\.|'
    r"If .*\b(?:becomes impossible|is not officially nominated)\b.*, "
    r'the corresponding market will (?:immediately )?resolve to "?No"?\.'
)
_IF_SHARED = (
    r"(?:In (?:case|the event) of a tie(?: for the winner)?|If still tied|If a tie still persists|"
    r"If multiple \w+ are (?:announced|declared winners?)|"
    r"If two or more \w+ share the same ranking),?(?: then)?"
)
_TITLED = r"(?:[A-Z0-9][\w.'-]*|da|de|of|the|and)"
_OFFICIAL_RESULT = re.compile(
    rf"{_IF_SHARED} (?:this market will resolve according to the official winner as determined by "
    rf"{_TITLED}(?: {_TITLED})* rules|ties will be broken according to the official tie-breaking "
    rf"procedures of {_TITLED}(?: {_TITLED})*)\."
)
#: The whole name as the market lists it. By last name is another order, and another rule.
_FIRST_BY_NAME = re.compile(
    rf"{_IF_SHARED} (?:this market will resolve (?:to|in favor of) the (?:nominated |tied )?\w+ "
    r"whose listed (?:name|title) comes first (?:alphabetically|in alphabetical order)|"
    r"ties will be broken alphabetically by the \w+'s name as listed in this market)\."
)
_PLAIN_QUOTES = str.maketrans({"\u2019": "'", "\u201c": '"', "\u201d": '"'})


def _sentences(text: str) -> list[str]:
    parts = re.split(
        r"\n+|(?<=[.!?])\s+|(?<=[.!?][\"')])\s+", text.translate(_PLAIN_QUOTES)
    )
    return [" ".join(part.split()) for part in parts if part.strip()]


def shared_win(rules: str) -> str | None:
    """How a win that two names share counts, in the words staging knows.

    ``None``: the market has no rule of its own and follows the official result. A sentence
    that could say otherwise, and is not one of the forms above, holds the market back.
    """
    by_name = False
    for sentence in _sentences(rules):
        if _FIRST_BY_NAME.fullmatch(sentence):
            by_name = True
        elif not _OFFICIAL_RESULT.fullmatch(sentence) and (
            _SHARED_WIN.search(sentence)
            or (_CONDITION.search(sentence) and not _ORDINARY.fullmatch(sentence))
        ):
            raise Excluded("unread_tie_rule")
    return "first_alphabetically" if by_name else None


def _rule_of_every_option(
    options: Sequence[OptionRow], legs: Mapping[str, VenueLeg]
) -> str | None:
    """The one answer every option's own text gives. An option without text has none."""
    texts = {leg.rules if (leg := legs.get(o.external_id)) else None for o in options}
    if not all(text and text.strip() for text in texts):
        raise Excluded("unread_tie_rule")
    readings = {shared_win(text) for text in texts}
    if len(readings) != 1:
        raise Excluded("unread_tie_rule")
    return readings.pop()


# --- the venue's list against ours --------------------------------------------------


#: Everybody else. "No One" and "Another" are not here, because a song can be called that.
_THE_REST = re.compile(
    r"(?i:others?|any other|someone else|the field|none of the above)"
)
#: What a venue calls a slot nobody has filled. With these words one is enough.
_NOBODY = re.compile(
    r"(?i:player|person|candidate|nominee) [A-Z]{1,2}|"
    r"(?i:tbd|placeholder \w+ - tbd \w+)"
)
#: With these words one is not enough, because "Team GB" is somebody. The venue has to have
#: a row of them, lettered in order.
_LETTERED = re.compile(
    r"((?i:participant|team|party|country|company|movie|film|song|artist|actor|actress|"
    r"director|fighter|goalie|coach|manager|driver)) ([A-Z]{1,2})"
)
#: The place of "AA" in such a row. Codes of two letters begin later ("Team CL").
_AA = 27


def _plain_name(name: str | None) -> str:
    return " ".join((name or "").split())


def _folded(name: str | None) -> str:
    return _plain_name(name).casefold()


def _same_name(option: OptionRow, leg: VenueLeg) -> bool:
    return _folded(option.name) == _folded(leg.name)


def _place(letters: str) -> int:
    """A is 1, Z is 26 and AB is 28."""
    place = 0
    for letter in letters:
        place = 26 * place + ord(letter) - ord("A") + 1
    return place


def _no_contenders(ours: Iterable[OptionRow], legs: Mapping[str, VenueLeg]) -> set[str]:
    """The options settled as No, and the reserve slots that never opened. By the owner's
    ruling neither is a contender, whether we hold it or not.

    A slot is told by its name, so the name has to leave no doubt: one of ``_THE_REST`` or
    ``_NOBODY``, or a place in an unbroken row of ``_LETTERED`` slots that never opened. Two
    make a row from A on, and three from a later letter, where the first ones are filled.
    One that we hold has to have the same name here.
    """
    found = {i for i, leg in legs.items() if leg.state == "lost"}
    renamed = {
        o.external_id
        for o in ours
        if (leg := legs.get(o.external_id)) and not _same_name(o, leg)
    }
    rows: dict[str, dict[int, set[str]]] = defaultdict(lambda: defaultdict(set))
    for i, leg in legs.items():
        quoted = leg.bid or leg.ask not in (None, 0, 1)
        if leg.state != "never_opened" or quoted or i in renamed:
            continue
        name = _plain_name(leg.name)
        if _THE_REST.fullmatch(name) or _NOBODY.fullmatch(name):
            found.add(i)
        elif lettered := _LETTERED.fullmatch(name):
            rows[lettered[1].lower()][_place(lettered[2])].add(i)
    for row in rows.values():
        for place, slots in row.items():
            first = last = place
            while first - 1 in row:
                first -= 1
            while last + 1 in row:
                last += 1
            if first <= _AA and last - first >= (1 if first == 1 else 2):
                found |= slots
    return found


def _conditions(market: MarketRow) -> list[OptionRow]:
    """Our options, one row for each condition."""
    return drop_duplicate_legs(market.outcomes, lambda o: o.external_id)


def _check_field(market: MarketRow, venue: VenueAnswer, no_contender: set[str]) -> None:
    """We hold every contender the venue lists, and none of them has won."""
    if any(leg.state == "won" for leg in venue.legs.values()):
        raise Excluded("graded_option")
    lacking = venue.legs.keys() - {o.external_id for o in market.outcomes}
    meta = market.market_metadata or {}
    marked = _LISTED.findall(str((meta.get("shape") or {}).get("evidence")))
    listed = max(venue_leg_count(meta, market.name, True) or 0, *map(int, marked), 0)
    if (
        venue.unread
        or len(_conditions(market)) + len(lacking) < listed
        or lacking - no_contender
    ):
        raise Excluded("partial_field")


def _is_out(option: OptionRow, venue: VenueAnswer | None) -> bool:
    """The venue settled this option of ours as No. Until it is asked, our grade will do."""
    if venue is None:
        graded = row_carries_a_verdict(option.resolution_source)
        return graded and option.is_winner is False
    leg = venue.legs.get(option.external_id)
    return leg is not None and leg.state == "lost"


# --- one market --------------------------------------------------------------------


def _as_stored(market: MarketRow) -> FuturesMarket:
    """The row as the app's own code takes it."""
    stored = FuturesMarket(**market.model_dump(exclude={"venue", "outcomes"}))
    stored.outcomes = [
        FuturesOutcome(**o.model_dump(exclude={"newest_trades"}))
        for o in market.outcomes
    ]
    return stored


def _trade_checks(stored: FuturesMarket) -> tuple[set[int], list, list]:
    """The prices the page hides for their book alone, and the options it reads trades for."""
    hidden = free_per_leg_withheld_outcome_ids(stored)
    unbacked, midpoints = (
        [o for o in candidates(stored) if o.id not in hidden]
        for candidates in (_unsupported_price_candidates, _refuted_midpoint_candidates)
    )
    return hidden, unbacked, midpoints


def _hidden_prices(market: MarketRow, stored: FuturesMarket) -> set[int]:
    """Every price the page hides, by its own checks (``_withheld_price_outcome_ids``).

    The book and the trades are those of the moment the price was read. A closer book the
    venue gives later does not bring a price back.
    """
    hidden, unbacked, midpoints = _trade_checks(stored)
    trades = {o.id: o.newest_trades for o in market.outcomes}
    if any(trades[o.id] is None for o in (*unbacked, *midpoints)):
        raise Excluded("no_trade_evidence")
    known = [(i, price) for i, prices in trades.items() for price in prices or ()]
    highest = {
        i: max((price for price in prices if price is not None), default=None)
        for i, prices in trades.items()
        if prices
    }
    nearest = _closest_trade_by_outcome(midpoints, known)
    hidden |= _unsupported_price_verdicts(stored, unbacked, highest)
    hidden |= _refuted_midpoint_verdicts(stored, midpoints, nearest)
    hidden |= _unlocated_in_broken_field_outcome_ids(stored, hidden)
    return hidden | _unsupported_head_outcome_ids(stored, hidden)


def _page_rows(market: MarketRow) -> list[dict[str, Any]]:
    """The options as the market's own page serves them.

    That is ``normalize_display_probs`` over the whole field, after every rule that takes
    an option or its price off the page.
    """
    stored = _as_stored(market)
    hidden = _hidden_prices(market, stored)
    page = _format_market_detail(stored, unsupported_price_outcome_ids=hidden)
    return page["outcomes"]


def _without_repeats(market: MarketRow) -> list[OptionRow]:
    """The options the page starts from: one row per condition, no replaced legs."""
    return drop_superseded_name_twins(
        _conditions(market),
        name_of=lambda o: o.name,
        external_id_of=lambda o: o.external_id,
        is_winner_of=lambda o: o.is_winner,
        resolution_source_of=lambda o: o.resolution_source,
    )


def _check_undecided(
    market: MarketRow, options: Sequence[OptionRow], out: set[int]
) -> None:
    if any(is_unbacked_leg(o.external_id) for o in options):
        raise Excluded("option_without_venue_id")
    graded = {o.id for o in options if row_carries_a_verdict(o.resolution_source)}
    if graded - out or any(o.is_winner for o in options):
        raise Excluded("graded_option")
    if any(o.resolution_source for o in options if o.id not in graded):
        raise Excluded("retracted_grade")
    if marked_trade_outcome_ids(market):
        raise Excluded("dated_trade_price")


def _topic(market: MarketRow) -> str:
    """The label staging checks a title against. A political one anywhere wins."""
    labels = [market.llm_sport_category, market.category, *(market.category_tags or ())]
    words = [str(label or "").strip().lower() for label in labels]
    for word in words:
        if _POLITICAL.search(word):
            return word
    # Our own two labels. A venue's tags name everything a market touches.
    topic = next((word for word in words[:2] if word and word != "other"), "other")
    # Our own word for the topic venues call "culture", which is the one staging knows.
    return "culture" if topic == "entertainment" else topic


def _age_hours(moment: datetime | None, as_of: datetime) -> float | None:
    if moment is None:
        return None
    age = (as_of - moment).total_seconds() / 3600
    if age < -_CLOCK_SKEW_HOURS:
        raise Excluded("future_quote_time")
    return round(max(age, 0.0), 6)


def _option(row: dict[str, Any], stored: OptionRow, as_of: datetime) -> dict[str, Any]:
    """What the page prints for one option, and how long ago its price was confirmed."""
    price, percent = row["probability"], None
    age = _age_hours(stored.last_updated, as_of)
    if price is not None:
        if age is None:
            raise Excluded("no_quote_time")
        percent = row.get("rendered_percent", rendered_percent(price))
    told = {
        "id": stored.id,
        "name": row["name"],
        "probability": price,
        "rendered_percent": percent,
    }
    if "kalshi_no_bid" in row:
        told["kalshi_no_bid"] = row["kalshi_no_bid"]
    hidden = price is None and stored.current_probability is not None
    if hidden and not row.get("kalshi_no_bid"):
        told["withheld"] = True
    return {**told, "quote_age_hours": age}


def _by_the_venue(
    row: dict[str, Any], stored: OptionRow, venue: VenueAnswer
) -> dict[str, Any]:
    """The bid and the ask the venue itself gave, after the price was recorded.

    The row's own two have no time. A trade moves the price and its time and leaves them
    as they were, so a new price can stand beside a book from the day before.

    Our name has no time either. An option without a price keeps its first one, so here it
    goes by the venue's. A price stored under another name waits for the next poll.
    """
    leg = venue.legs[stored.external_id]
    told = {"bid": leg.bid, "ask": leg.ask}
    renamed = not _same_name(stored, leg)
    if row["probability"] is None:
        name = _plain_name(leg.name) if renamed else ""
        return {**told, "name": name or row["name"]}
    if renamed:
        raise Excluded("option_name_differs")
    if leg.bid is None and leg.ask is None:
        raise Excluded("no_book")
    if venue.read_at < stored.last_updated:
        raise Excluded("book_behind_price")
    return told


def _empty_slot(row: dict[str, Any], stored: OptionRow, leg: VenueLeg | None) -> bool:
    """An "Other" nobody has priced or bid on: flagged, and never listed as a contender.

    The venue has to call it that too, or it is the contender the venue names. One whose
    price the page hides is not empty. It stays listed, and counts as unpriced.
    """
    return (
        _THE_REST.fullmatch(_plain_name(row["name"])) is not None
        and (stored.current_probability is None or bool(row.get("kalshi_no_bid")))
        and not stored.current_yes_bid
        and (leg is None or (_same_name(stored, leg) and not leg.bid))
    )


def build_market(row: Mapping[str, Any], *, as_of: datetime) -> dict[str, Any]:
    """One market in the format staging reads, or :class:`Excluded` with the reason."""
    try:
        market = MarketRow.model_validate(row)
    except ValidationError:
        raise Excluded("unusable_row") from None
    if reason := ruled_out(market):
        raise Excluded(reason)
    held = market.outcomes
    if held is None or len({o.id for o in held}) != len(held):
        raise Excluded("unusable_row")
    legs = market.venue.legs if market.venue else {}
    no_contender = _no_contenders(held, legs)
    if market.venue:
        _check_field(market, market.venue, no_contender)

    # Also those the page replaces with a live one of the same name. The venue may still
    # have them open.
    ours = _conditions(market)
    out = {o.id for o in ours if _is_out(o, market.venue)}
    _check_undecided(market, ours, out)
    options = _without_repeats(market)
    stored = {o.id: o for o in options if not is_placeholder_outcome_name(o.name)}
    try:
        page = _page_rows(market)
    except Excluded:
        raise
    except Exception as error:  # one market's page must not stop the others
        raise Excluded("page_failed") from error
    if cumulative_outcome_ladder(page, dates=True, question=market.name):
        raise Excluded("not_mutually_exclusive")
    if {r["id"] for r in page} != stored.keys():
        raise Excluded("option_not_on_page")
    if any(r["probability"] for r in page if r["id"] in out):
        raise Excluded("graded_option")

    running = [r for r in page if r["id"] not in out]
    shown = [
        r
        for r in running
        if not _empty_slot(r, stored[r["id"]], legs.get(stored[r["id"]].external_id))
    ]
    catchall = len(shown) < len(running)
    # The page gave out no percents over the whole field, so its prices do not add up. It
    # says so (``get_futures_market``) on a field alone, and it is as true of any other.
    independent = not any(r.get("rendered_percent") for r in page)
    raw = [
        stored[r["id"]].current_probability
        for r in shown
        if r["probability"] is not None
    ]
    if len(shown) < 2:
        raise Excluded("too_few_options")
    if not raw:
        raise Excluded("no_priced_option")
    outcomes = [_option(r, stored[r["id"]], as_of) for r in shown]

    # Asked last, so that this reason means the market lacks nothing else.
    if market.venue is None:
        raise Excluded("no_venue_answer")
    _age_hours(market.venue.read_at, as_of)  # refuses an answer from after this moment
    listed = {r["id"] for r in shown}
    counted = [
        o for o in options if o.id in listed or o.external_id not in no_contender
    ]
    shared = _rule_of_every_option(counted, legs)
    if any(legs[o.external_id].state != "open" for o in counted):
        raise Excluded("option_not_open")
    slots = [o for o in counted if o.id not in stored]
    for option in outcomes:
        option.update(_by_the_venue(option, stored[option["id"]], market.venue))
    return {
        "id": market.id,
        "name": market.name,
        "domain": _topic(market),
        "status": market.status,
        # Either of these alone makes staging refuse to add the prices up.
        "mutually_exclusive": not independent,
        "outcome_prices_are_independent": independent,
        "raw_mass": round(math.fsum(raw), 6),
        "unpriced_options": len(shown) - len(raw) + len(slots),
        "unpriced_catchall": catchall,
        "shared_win": shared,
        "outcomes": outcomes,
    }


def build_snapshot(
    rows: Iterable[Mapping[str, Any]], *, as_of: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The snapshot and its receipt. The receipt holds counts only."""
    snapshot, receipt, _ = _build(rows, as_of)
    return snapshot, receipt


def _build(
    rows: Iterable[Mapping[str, Any]], as_of: datetime
) -> tuple[dict[str, Any], dict[str, Any], dict[str, list[Any]]]:
    markets: list[dict[str, Any]] = []
    excluded: Counter[str] = Counter()
    titles: dict[str, list[Any]] = defaultdict(list)
    noted = Counter(
        one_winner_proved=0,
        independent_prices=0,
        unpriced_catchall=0,
        unpriced_options=0,
        reserved_slots=0,
        shared_win_rule=0,
        slots_never_opened=0,
        contenders_out=0,
    )
    seen: set[Any] = set()
    read = 0
    for row in rows:
        read += 1
        try:
            market = build_market(row, as_of=as_of)
            if market["id"] in seen:
                raise Excluded("unusable_row")
        except Excluded as reason:
            excluded[str(reason)] += 1
            titles[str(reason)].append(row.get("name"))
            continue
        seen.add(market["id"])
        markets.append(market)
        titles["exported"].append(market["name"])
        noted["one_winner_proved"] += market_is_proved_exclusive_field(
            row["market_type"], row["market_metadata"]
        )
        noted["independent_prices"] += market["outcome_prices_are_independent"]
        noted["unpriced_catchall"] += market["unpriced_catchall"]
        noted["unpriced_options"] += market["unpriced_options"] > 0
        noted["shared_win_rule"] += market["shared_win"] is not None
        noted["reserved_slots"] += any(
            is_placeholder_outcome_name(o["name"]) for o in row["outcomes"]
        )
        states = {leg["state"] for leg in row["venue"]["legs"].values()}
        noted["slots_never_opened"] += "never_opened" in states
        noted["contenders_out"] += "lost" in states
    receipt = {
        "as_of": as_of.isoformat(),
        "markets_read": read,
        "exported": len(markets),
        "excluded": dict(sorted(excluded.items())),
        "exported_with": dict(noted),
    }
    return {"markets": markets}, receipt, dict(titles)


# --- reading a database ------------------------------------------------------------


@contextmanager
def read_only(session: Session) -> Iterator[None]:
    """One transaction the database itself refuses to write in, always rolled back."""
    # Unsaved objects open a transaction too.
    if session.in_transaction():
        raise ExportRefused("the session already holds work of its own")
    commands = _READ_ONLY.get(session.get_bind().dialect.name)
    if commands is None:
        raise ExportRefused("this kind of database has no read-only mode here")
    begin, (question, confirmed), undo = commands
    try:
        session.execute(text(begin))
        if session.scalar(text(question)) != confirmed:
            raise ExportRefused("the database did not confirm that it is read-only")
        yield
    finally:
        session.rollback()
        if undo:
            session.execute(text(undo))
            session.rollback()


def _plain(row: Mapping[str, Any]) -> dict[str, Any]:
    """A database row as JSON holds it. A time without a zone is UTC, as everywhere here."""
    plain = {}
    for key, value in row.items():
        if isinstance(value, Decimal):
            value = float(value)
        elif isinstance(value, datetime):
            value = (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
        elif key == "market_metadata" and isinstance(value, dict):
            value = {name: value[name] for name in _METADATA if name in value}
        plain[key] = value
    return plain


def read_rows(
    session: Session, *, stop: Callable[[], bool] = lambda: False
) -> list[dict[str, Any]]:
    """Every open market with its options, from one instant, in pages by id.

    A market its own row rules out comes back without options, so that it is counted and
    its options are never read. ``stop`` is asked before each page.
    """
    market_columns = [
        getattr(FuturesMarket, name)
        for name in MarketRow.model_fields
        if name not in ("venue", "outcomes")
    ]
    option_columns = [
        getattr(FuturesOutcome, name)
        for name in OptionRow.model_fields
        if name != "newest_trades"
    ]
    markets: list[dict[str, Any]] = []
    last = 0
    with read_only(session):
        if session.get_bind().dialect.name == "postgresql":
            session.execute(text("SET LOCAL statement_timeout = '15s'"))
        while True:
            if stop():
                raise ExportRefused("the database is busy at this hour")
            page = [
                {**_plain(row), "venue": None, "outcomes": None}
                for row in session.execute(
                    select(*market_columns)
                    .where(FuturesMarket.status == "open", FuturesMarket.id > last)
                    .order_by(FuturesMarket.id)
                    .limit(_MARKETS_PER_READ)
                ).mappings()
            ]
            if not page:
                return markets
            last = page[-1]["id"]
            wanted = {row["id"]: row for row in page if not _ruled_out(row)}
            for row in wanted.values():
                row["outcomes"] = []
            for option in session.execute(
                select(FuturesOutcome.market_id, *option_columns)
                .where(FuturesOutcome.market_id.in_(list(wanted)))
                .order_by(FuturesOutcome.market_id, FuturesOutcome.id)
            ).mappings():
                plain = {**_plain(option), "newest_trades": None}
                wanted[plain.pop("market_id")]["outcomes"].append(plain)
            _read_trades(session, wanted.values())
            markets.extend(page)


def _read_trades(session: Session, rows: Iterable[dict[str, Any]]) -> None:
    """Fill in the trades the markets' own pages read behind a wide book."""
    asked: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
    for row in rows:
        try:
            market = MarketRow.model_validate(row)
        except ValidationError:
            continue
        _, unbacked, midpoints = _trade_checks(_as_stored(market))
        options = {o["id"]: o for o in row["outcomes"]}
        for o in (*unbacked, *midpoints):
            asked[market.source.strip().lower()][o.id] = options[o.id]
    for venue, options in asked.items():
        found = defaultdict(list)
        for i, price in _page_read(
            session, _newest_venue_trade_rows, venue, list(options)
        ):
            found[i].append(None if price is None else float(price))
        for i, option in options.items():
            option["newest_trades"] = sorted(found[i], key=lambda p: (p is not None, p))


def _page_read(session: Session, read: Callable[..., Any], *args: Any) -> Any:
    """One of the page's own reads, which awaits nothing but the session it is given."""

    async def execute(statement: Any) -> Any:
        return session.execute(statement)

    reading = read(SimpleNamespace(execute=execute), *args)
    try:
        reading.send(None)
    except StopIteration as done:
        return done.value
    raise ExportRefused("the page's own read waits for more than the database")


async def read_rows_async(session: Any, **options: Any) -> list[dict[str, Any]]:
    """:func:`read_rows` for an ``AsyncSession``."""
    return await session.run_sync(read_rows, **options)


def _ruled_out(row: Mapping[str, Any]) -> bool:
    try:
        return ruled_out(MarketRow.model_validate(row)) is not None
    except ValidationError:
        return True


def _read_database() -> list[dict[str, Any]]:
    address = os.environ.get("DATABASE_URL", "").strip()
    if not address:
        raise ExportRefused("DATABASE_URL is not set")
    if in_busy_window():
        raise ExportRefused("the database is busy at this hour")
    url = make_url(psycopg2_url(address))
    options: dict[str, Any] = {}
    if url.get_backend_name() == "postgresql":
        options["connect_timeout"] = 10
        if url.host not in (None, "", "localhost", "127.0.0.1", "::1"):
            options["sslmode"] = "require"
    engine = create_engine(url, poolclass=NullPool, connect_args=options)
    try:
        with Session(engine) as session:
            return read_rows(session, stop=in_busy_window)
    finally:
        engine.dispose()


# --- asking the venues -------------------------------------------------------------


def _rules_text(own: Any, more: Any) -> str | None:
    """All the venue says about one option. ``None`` when the option's own part is missing."""
    if not isinstance(own, str) or not own.strip():
        return None
    return own if not isinstance(more, str) or more == own else f"{own}\n{more}"


def _first_text(*values: Any) -> str | None:
    return next((v for v in values if isinstance(v, str) and v.strip()), None)


def _never_traded(raw: Mapping[str, Any], *numbers: str, ask: str) -> bool:
    """Each of these numbers is there, and says that nobody has traded or quoted it."""
    try:
        return not any(float(raw[n]) for n in numbers) and float(raw[ask]) in (0, 1)
    except (KeyError, TypeError, ValueError):
        return False


def _polymarket_state(event: Mapping[str, Any], raw: Mapping[str, Any]) -> str:
    """Where Gamma says the first side of one option stands."""
    won = venue_terminal_leg_result(raw)
    if won is not None:
        return "won" if won else "lost"
    proposals = PolymarketAPIService._parse_json_string_array(
        raw.get("umaResolutionStatuses")
    )
    if (
        raw.get("umaResolutionStatus")
        or proposals
        or any(part.get("closed") is not False for part in (event, raw))
        or event.get("active") is not True
    ):
        return "unclear"
    if raw.get("active") is False and _never_traded(
        raw, "volume", "volumeNum", "lastTradePrice", "bestBid", ask="bestAsk"
    ):
        return "never_opened"
    shut = (
        raw.get("active") is not True
        or raw.get("acceptingOrders") is False
        or any(part.get("archived") for part in (event, raw))
    )
    return "unclear" if shut else "open"


def _kalshi_state(raw: Mapping[str, Any]) -> str:
    """Where Kalshi says one option stands. A result it can still change is no result."""
    status = raw.get("status")
    won = gradeable_winner(status, raw.get("result"))
    if won:
        return "won"
    if won is False and status == "finalized":
        return "lost"
    if raw.get("result"):
        return "unclear"
    if status == "active":
        return "open"
    if status in ("initialized", "inactive") and _never_traded(
        raw,
        "volume_fp",
        "open_interest_fp",
        "last_price_dollars",
        "yes_bid_dollars",
        ask="yes_ask_dollars",
    ):
        return "never_opened"
    return "unclear"


def _side_names(
    raw: Mapping[str, Any], labels: Sequence[str]
) -> tuple[str | None, str | None] | None:
    """Who the two sides of a condition are, or ``None`` when its labels do not say.

    "Yes" is the option itself, and its "No" is nobody, also when only that label is lost.
    Two names are two options. In any other pair there can be a contender nobody can read.
    """
    said = [_folded(label) for label in labels]
    if said[:1] == ["yes"] and said[1:] in ([], [""], ["no"]):
        return _first_text(raw.get("groupItemTitle"), raw.get("question")), None
    # A null comes out of the client as "None".
    if len({*said} - {"", "yes", "no", "none"}) == len(said) == 2:
        return labels[0], labels[1]
    return None


async def _ask_polymarket(
    api: PolymarketAPIService, rows: Mapping[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Each option's rules from Gamma, and its book from the order book itself.

    Gamma carries a book too, and it can be minutes behind.
    """
    answers: dict[str, dict[str, Any]] = {}
    of_token: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in await api.get_events_by_ids(list(rows)):
        event_id = str(event.get("id"))
        if event_id not in rows:
            continue
        held = defaultdict(list)
        for option in rows[event_id]["outcomes"]:
            held[contract_key(option["external_id"])].append(option["external_id"])
        legs: dict[str, dict[str, Any]] = {}
        read: set[str] = set()
        listed = event.get("markets") or ()
        for market in listed:
            condition = market.get("conditionId") if isinstance(market, dict) else None
            if not isinstance(condition, str):
                continue
            tokens, labels = (
                api._parse_json_string_array(market.get(key))
                for key in ("clobTokenIds", "outcomes")
            )
            names = _side_names(market, labels)
            if names is None:
                continue
            read.add(condition)
            state = _polymarket_state(event, market)
            rules = _rules_text(market.get("description"), event.get("description"))
            for side, suffix in enumerate(("", "_side1")):
                name = names[side]
                # A side we do not hold is an option all the same, when it is somebody.
                lacking = [condition + suffix] if name or not side else []
                for leg_id in held.get((condition, side), lacking):
                    legs[leg_id] = {
                        "name": name,
                        "state": _OTHER_SIDE.get(state, state) if side else state,
                        "rules": rules,
                        "bid": None,
                        "ask": None,
                    }
                    for token in tokens[side : side + 1]:
                        of_token[token].append(legs[leg_id])
        answers[event_id] = {"legs": legs, "unread": len(listed) - len(read)}
    tokens = list(of_token)
    for start in range(0, len(tokens), CLOB_TOKENS_PER_REQUEST):
        batch = tokens[start : start + CLOB_TOKENS_PER_REQUEST]
        for token, (bid, ask) in (await api.get_book_tops(batch)).items():
            for leg in of_token[token]:
                leg.update(bid=bid, ask=ask)
    return answers


async def _ask_kalshi(
    api: KalshiAPIService, rows: Mapping[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    (ticker,) = rows
    event = await api.get_event(ticker)
    if event is None:
        return {}
    legs: dict[str, dict[str, Any]] = {}
    names, opposite = set(), set()
    for raw in event["markets"]:
        for market in api.parse_markets([raw]):
            name = _first_text(raw.get("yes_sub_title"), raw.get("title"))
            names.add(_folded(name))
            opposite.add(_folded(_first_text(raw.get("no_sub_title"))))
            legs[market.ticker] = {
                "name": name,
                "state": _kalshi_state(raw),
                "rules": _rules_text(
                    raw.get("rules_primary"), raw.get("rules_secondary")
                ),
                "bid": market.yes_bid,
                "ask": market.yes_ask,
            }
    # The "No" side repeats the option's own name. Anybody else there is a contender too,
    # and has to have an option in the list. A blank can be somebody else.
    opposite -= {"no"} | (names - {""})
    # One it cannot parse is dropped there without a word, so the raw list is counted too.
    unread = len(event["markets"]) - len(legs) + len(opposite)
    return {ticker: {"legs": legs, "unread": unread}}


async def ask_venues(
    rows: Iterable[dict[str, Any]],
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, int]:
    """Fill in ``venue`` from the venues' public APIs, where a market lacks only that.

    A market whose venue has no answer keeps ``None`` and stays out of the snapshot.
    """
    lacking: dict[str, dict[str, dict[str, Any]]] = {"polymarket": {}, "kalshi": {}}
    for row in rows:
        try:
            build_market(row, as_of=clock())
        except Excluded as reason:
            if str(reason) == "no_venue_answer" and row["source"] in lacking:
                lacking[row["source"]][row["external_id"]] = row
    read = failed = 0
    for source, client, size, ask in (
        ("polymarket", PolymarketAPIService, _POLYMARKET_BATCH, _ask_polymarket),
        ("kalshi", KalshiAPIService, 1, _ask_kalshi),
    ):
        ids = sorted(lacking[source])
        in_a_row = 0
        api = client()
        try:
            for start in range(0, len(ids), size):
                batch = {i: lacking[source][i] for i in ids[start : start + size]}
                read_at = clock().isoformat()
                try:
                    answers = await ask(api, batch)
                except _NO_ANSWER:
                    failed += 1
                    in_a_row += 1
                    if in_a_row == _FAILURES_IN_A_ROW:
                        break
                    continue
                in_a_row = 0
                for event_id, told in answers.items():
                    answer = {"read_at": read_at, **told}
                    try:
                        VenueAnswer.model_validate(answer)
                    except ValidationError:
                        continue
                    batch[event_id]["venue"] = answer
                    read += 1
        finally:
            await api.close()
    needed = sum(len(events) for events in lacking.values())
    return {"needed": needed, "read": read, "failed_calls": failed}


# --- files -------------------------------------------------------------------------


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("duplicate key")
    return found


def _no_constant(name: str) -> None:
    raise ValueError(name)


def _read_file(path: Path) -> list[dict[str, Any]]:
    try:
        held = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_keys,
            parse_constant=_no_constant,
        )
    except (OSError, ValueError):
        raise ExportRefused("the rows file could not be read as JSON") from None
    if (
        not isinstance(held, dict)
        or held.keys() != {"schema", "markets"}
        or held["schema"] != ROWS_SCHEMA
        or not isinstance(held["markets"], list)
        or not all(isinstance(row, dict) for row in held["markets"])
    ):
        raise ExportRefused(f"the rows file is not in the {ROWS_SCHEMA} format")
    return held["markets"]


def _check_new_file(path: Path) -> None:
    folder = path.resolve().parent
    if any(p == REPO or (p / ".git").exists() for p in (folder, *folder.parents)):
        raise ExportRefused("the output must be outside every git checkout")
    if not folder.is_dir() or os.path.lexists(path):
        raise ExportRefused("the output must be a new file in a folder that exists")


def _write_private(path: Path, payload: Mapping[str, Any]) -> None:
    content = json.dumps(payload, indent=1, allow_nan=False)
    with open(
        path,
        "x",
        encoding="utf-8",
        opener=lambda name, flags: os.open(name, flags, 0o600),
    ) as out:
        out.write(content + "\n")


def _instant(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("no UTC offset")
    return moment


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--from-json", type=Path, metavar="ROWS")
    source.add_argument("--database", action="store_true", help="read DATABASE_URL")
    parser.add_argument(
        "--ask-venues",
        action="store_true",
        help="ask each venue's public API about the markets that lack only its answer",
    )
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--rows-output", type=Path, help="also write the rows read, for a replay"
    )
    parser.add_argument(
        "--as-of",
        type=_instant,
        help="measure the age of each price in a rows file at this instant and not now",
    )
    parser.add_argument("--show-titles", action="store_true")
    args = parser.parse_args(argv)
    if args.as_of and (args.database or args.ask_venues):
        parser.error("--as-of needs a rows file alone: the rest is read now")
    try:
        for path in filter(None, (args.output, args.rows_output)):
            _check_new_file(path)
        rows = _read_database() if args.database else _read_file(args.from_json)
        asked = asyncio.run(ask_venues(rows)) if args.ask_venues else None
        snapshot, receipt, titles = _build(rows, args.as_of or datetime.now(UTC))
        if args.rows_output:
            _write_private(args.rows_output, {"schema": ROWS_SCHEMA, "markets": rows})
        if snapshot["markets"]:
            _write_private(args.output, snapshot)
    except ExportRefused as reason:
        print(f"Export refused: {reason}.", file=sys.stderr)
        return 1
    except (SQLAlchemyError, OSError) as error:
        # A driver's message can hold the address, the account or a row.
        print(f"Export failed: {type(error).__name__}.", file=sys.stderr)
        return 1
    receipt["clock"] = "fixed" if args.as_of else "now"
    if asked is not None:
        receipt["venues"] = asked
    if args.show_titles:
        receipt["titles"] = titles
    print(json.dumps(receipt, indent=1))
    return 0 if snapshot["markets"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
