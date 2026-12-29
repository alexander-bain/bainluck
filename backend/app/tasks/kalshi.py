"""
Kalshi prediction market polling task.
"""

import json
import logging
import statistics
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

import httpx
import sentry_sdk
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import case, func, or_, delete as sa_delete, select, text, update as sa_update
from sqlalchemy.exc import SQLAlchemyError

from app.tasks.base import (
    get_task_session,
    open_task_session_with_idle_timeout,
)

logger = logging.getLogger(__name__)


# ── Kalshi game ticker detection ─────────────────────────────────────────────

# Map Kalshi game ticker prefixes to sport labels.
# Used to detect game-level events and construct better market names.
from app.utils.sport_keys import (  # noqa: E402
    KALSHI_TICKER_TO_DISPLAY_LABEL as _KALSHI_GAME_TICKERS,
    NON_SPORT_LLM_CATEGORIES,  # #7012 — the house predicate, not a local copy
    kalshi_futures_prefix_len as _kalshi_futures_prefix_len,
)
from app.utils.editorial_patterns import (
    matches_editorial_recall as _matches_editorial_recall,
)  # noqa: E402
from app.utils.kalshi_empty_book import ask_with_zero_bid, book_refutes_price  # noqa: E402
from app.utils.kalshi_market_status import (  # noqa: E402
    all_terminal,
    graded_columns,
    gradeable_winner,
)
from app.utils.kalshi_resolution_window import (  # noqa: E402  # CAL-P989 #2660
    derive_resolution_window,
)
from app.utils.event_completion import (  # noqa: E402  # #3544
    DERIVED_COMMENCE_SOURCES,
    KALSHI_OCCURRENCE_COMMENCE_SOURCE,
)
from app.utils.kalshi_occurrence_start import (  # noqa: E402  # CERT-3342/3344 #3565
    kalshi_derivative_series_excess,
    kalshi_occurrence_hour_is_recoverable,
)
from app.utils.datagolf_ids import pick_edition  # #13985
from app.utils.price_change_stamp import price_changed_at_value  # #2024
from app.utils.futures_rank import rerank_market_field_stmt  # #6598
from app.utils.settled_price import (  # noqa: E402  # #5246
    SETTLED_NO_PRICE,
    SETTLED_YES_PRICE,
    settled_price_set_sql,
    settled_price_values,
)
from app.utils.futures_liveness import (  # noqa: E402  # #2222, then #5896
    LIVE_MARKET_SQL,
    preserve_venue_settled,
    venue_answered,
)
# #2927: imports nothing but stdlib (same rule as sport_keys.py), so it is safe
# at module scope — the alarm below needs it outside the task body.
from app.utils.kalshi_series_selection import (  # noqa: E402
    discovery_dead_series,
)
from app.utils.kalshi_threshold_label import (  # noqa: E402  # #9383
    THRESHOLD_LABEL_KEY,
    single_leg_threshold_label,
)


def _is_kalshi_game_ticker(event_ticker: str) -> Optional[str]:
    """
    Check if a Kalshi event ticker indicates a game-level market.

    Returns the sport label (e.g., "NBA") if it's a game ticker, or None.
    Kalshi game tickers look like "KXNBAGAME-26FEB19BOSGSW".

    Longest prefix wins (Q440, #2231). This was the third predicate answering
    "is this a game", over a third key set, with the same bare-`startswith` bug
    the other two had: the eight futures prefixes that strictly EXTEND a display
    label's prefix were labelled games, and a truthy return here sends the event
    through ``_build_game_market_name``, which renames a season question as a
    matchup. It does NOT delegate to ``is_kalshi_game_level_ticker`` — that
    predicate is built on ``KALSHI_GAME_TICKER_PREFIXES``, and four leagues here
    (AHL, DEL, KHL, Dimayor) are deliberately absent from it because this repo
    does not ingest their events. Delegating would silently strip their names.
    The shared part is the RULE, not the key set.
    """
    if not event_ticker:
        return None
    ticker_lower = event_ticker.lower()
    best_len, best_label = 0, None
    for prefix, sport in _KALSHI_GAME_TICKERS.items():
        if ticker_lower.startswith(prefix) and len(prefix) > best_len:
            best_len, best_label = len(prefix), sport
    if not best_len:
        return None
    if best_len <= _kalshi_futures_prefix_len(event_ticker):
        return None
    return best_label


def _kalshi_commence_time(markets, *, is_game: bool, is_dated_fixture: bool = False):
    """The start time to store for a Kalshi event's markets.

    #3433. Gotcha #14 says a Kalshi market's ``commence_time`` is often its
    CLOSE time, not the start — and for a game market that close time is a
    multi-day settlement backstop, not an approximation of kick-off. Measured
    at the venue 2026-09-06 (``/series?category=Sports`` -> every ticker, then
    ``/markets?series_ticker=...``): NFL +3d, MLB +4d, UFC and tennis +14d.
    ``KXUFCFIGHT-26SEP08LOUNAT`` — a fight on Sep 8 — closes 2026-09-22T23:00Z,
    and that is what we stored on the market and, through the auto-create
    fallback in ``prediction_market_matching``, on the event we minted for it.
    A user searching the fighter saw "Sep 22 7:00 PM".

    The same payload already carries ``occurrence_datetime`` (== the venue's
    ``expected_expiration_time``): when the thing actually happens. It was read
    by zero lines of our code.

    Deliberately scoped to tickers whose occurrence we can read as a start.
    ``occurrence_datetime`` is populated on outrights too, where it means
    something else and is not always earlier than close —
    ``KXHONEYDEUCE-01JAN27`` has occurrence 15:00Z against a 04:59Z close — so
    preferring it everywhere would re-time markets that are not broken. The
    ``occ <= close`` check is the second bound: an occurrence AFTER its own
    settlement backstop is not an occurrence we understand, so we keep the
    close time rather than guess.

    TWO gates open that preference, and they are separate on purpose:

    * ``is_game`` — ``_is_kalshi_game_ticker``'s verdict, the repo's own
      definition of a game. It also arms ``_build_game_market_name`` at the
      call site, which RENAMES the market.
    * ``is_dated_fixture`` — #3488, widened by #3562.
      ``_is_dated_fixture_ticker``: one contest on a day the ticker names —
      tennis, the 16 non-tennis series wearing the MATCH/DOUBLES shape, and
      since #3562 the league fixtures and the props written ON a dated fixture
      (``GAME``/``ADVANCE``/``BTTS``/``SPREAD``/``TOTAL``/``TD``/``RACE``/
      ``1Q``-``4Q``). See that function; the reach is measured and pinned, not
      incidental. Classification only; it opens this preference and nothing
      else. ITF (``KXITFMATCH``, ``KXITFWMATCH``, the DOUBLES variants) is
      deliberately absent from ``_KALSHI_GAME_TICKERS`` — we do not ingest ITF
      events — so ``is_game`` is False for 138 open ITF match markets and
      every one of them kept Kalshi's +14d settlement close. The
      fix is NOT to call them games: that would send a satellite-tour market
      through the matchup renamer and arm auto-create, which is the shape
      CERT-2043 blocked. It is to say the narrower true thing — this ticker's
      occurrence IS its start — which is the same split CERT-2060 made for
      soccer cup props (``is_classification_only_soccer_prop_ticker``).

    Note what this does NOT do: no ticker parsing. ``extract_game_date_from_ticker``
    backtracks its 1-2 digit day (``KXATP1RANK-26DEC31`` -> Dec 3), which is why
    #3403's tennis fix needed a series allowlist. A venue-supplied instant needs
    no allowlist and carries an hour, not a midnight.

    Pure: no DB, no clock. Returns the earliest start across ``markets``.
    """
    starts = []
    for m in markets:
        close = getattr(m, "close_time", None)
        occ = getattr(m, "occurrence_datetime", None)
        if (is_game or is_dated_fixture) and occ is not None and (
            close is None or occ <= close
        ):
            starts.append(occ)
        elif close is not None:
            starts.append(close)
    return min(starts) if starts else None


def _build_game_market_name(
    event_title: str,
    event_ticker: str,
    market_title: Optional[str],
    yes_sub_title: Optional[str],
    no_sub_title: Optional[str],
    sport_label: str,
) -> str:
    """
    Build the best possible market name for a Kalshi game-level event.

    Kalshi game events often have generic titles like "Professional Basketball Game"
    as the series title. Team names may be in market sub-titles, individual market
    title, or the event subtitle.

    Priority:
    1. Event title if it already contains a matchup pattern (e.g., "Celtics at Warriors")
    2. Constructed from yes_sub_title/no_sub_title (e.g., "Boston Celtics at Golden State Warriors")
    3. Individual market title if different from event title
    4. Original event title (fallback)
    """
    from app.utils.prediction_market_matching import (
        _check_game_level,
        _strip_category_prefix,
    )

    # Check if event title already has a usable matchup
    stripped = _strip_category_prefix(event_title)
    if _check_game_level(stripped) or _check_game_level(event_title):
        return event_title

    # Construct from sub-titles (most reliable for TEAM game markets, where the
    # two sub-titles are the two teams). Combat sports (#173/#1024) break this:
    # each KXUFCFIGHT market is ONE competitor, so yes/no sub_titles are the SAME
    # fighter → "Benoit Saint-Denis at Benoit Saint-Denis". Guard on inequality
    # and fall through to the event title, which carries the real matchup
    # ("329: Saint-Denis vs Pimblett").
    if yes_sub_title and no_sub_title and yes_sub_title != no_sub_title:
        return f"{yes_sub_title} at {no_sub_title}"

    # Try market title if it's different and has a matchup
    if market_title and market_title != event_title:
        mstripped = _strip_category_prefix(market_title)
        if _check_game_level(mstripped) or _check_game_level(market_title):
            return market_title

    # Fallback to original event title
    return event_title


def _parse_kalshi_ticker_name(ticker: str) -> str:
    """Extract a human-readable name from a Kalshi market ticker.

    Kalshi tickers look like 'KXCOTY-24-BELICHICK' or 'NBACHAMP-BOS'.
    We take the last segment that isn't purely numeric and title-case it.
    """
    if not ticker:
        return "Unknown"
    parts = ticker.split("-")
    # Walk backwards to find the last non-numeric segment
    for part in reversed(parts):
        if part and not part.isdigit():
            # Title-case and return (e.g. "BELICHICK" -> "Belichick")
            return part.title()
    return ticker


import re as _re

# A PLACEHOLDER SUFFIX IS A SINGLE LETTER OR A RUN OF DIGITS — NEVER A WORD
# (#4246). These patterns exist to catch Kalshi's obfuscated labels ("Team A",
# "Option 1"), and they are matched IGNORECASE, so the old `[A-Z0-9]+` arm
# swallowed any single word after one of the nouns. Measured on production
# 2026-09-09: `yes_sub_title` "Team USA", "Team Europe" and "Team World" were
# all read as placeholders, and so was the fighter **Song Yadong** — "Song" is
# one of the nouns. Each rejection fell through to `_kalshi_outcome_name` step
# 4, which handed back the market's own QUESTION, so "2027 Ryder Cup Winner"
# ranked "Will Team Europe win the Ryder Cup?" at 54% as if it were a
# contender. 373 outcome rows on 55 open `field` markets carried a question as
# their name that morning.
#
# `_PLACEHOLDER_SUFFIX` keeps every case the old arm was written for ("Team 1",
# "Team A", "Option 12", "Song A") and stops it eating real names. The four
# nouns that were already letter-only (Ticker/App/Movie/Show) are left exactly
# as they were — widening them would newly swallow the film "Movie 43".
_PLACEHOLDER_SUFFIX = r"(?:[A-Z]|[0-9]+)"

_GENERIC_OUTCOME_PATTERNS = _re.compile(
    r"^(?:"
    r"Ticker [A-Z]"  # "Ticker D", "Ticker H"
    rf"|Option {_PLACEHOLDER_SUFFIX}"  # "Option 1", "Option A"
    rf"|Choice {_PLACEHOLDER_SUFFIX}"  # "Choice 1"
    rf"|Person {_PLACEHOLDER_SUFFIX}"  # "Person B", "Person G"
    rf"|Team {_PLACEHOLDER_SUFFIX}"  # "Team 1", "Team A" — NOT "Team USA"
    rf"|Player {_PLACEHOLDER_SUFFIX}"  # "Player 1"
    rf"|Candidate {_PLACEHOLDER_SUFFIX}"  # "Candidate 1"
    r"|App [A-Z]"  # "App H", "App C"
    rf"|Song {_PLACEHOLDER_SUFFIX}"  # "Song A", "Song 1" — NOT "Song Yadong"
    r"|Movie [A-Z]"  # "Movie B"
    r"|Show [A-Z]"  # "Show C"
    r"|[A-Z]$"  # Single letters only (not "Yes"/"No")
    r"|[0-9]+$"  # Pure numbers
    r")$",
    _re.IGNORECASE,
)


def _is_generic_outcome_name(name: str) -> bool:
    """Check if an outcome name is generic/obfuscated and should be skipped.

    Returns True for names like "Ticker D", "Option 1", single letters, etc.
    These indicate Kalshi hasn't provided a real outcome label.
    """
    if not name:
        return True
    return bool(_GENERIC_OUTCOME_PATTERNS.match(name.strip()))


# The `-E<n>` leg of a Kalshi COUNT ticker — "exactly n" — as in
# `KXDSENATESEATS-29-E52`, `KXHOUSEWINSTATE-AZD-E6`, `KXNUMREDISTRICTING-26NOV03-E5`.
_EXACT_COUNT_LEG_RE = _re.compile(r"-E([0-9]+)$")


def _exact_count_label(market) -> Optional[str]:
    """The venue's bare-number label when the ticker's own leg corroborates it.

    🔴 ON A COUNT MARKET THE BARE NUMBER IS THE ANSWER, NOT A PLACEHOLDER
    (#7429). ``_GENERIC_OUTCOME_PATTERNS`` ends with a standalone ``[0-9]+$``
    arm, written for Kalshi's obfuscated labels. But Kalshi obfuscates as
    ``noun + suffix`` ("Option 1", "Team A", "Player 1") and every one of those
    has its own arm; a label that is *only* digits arrives on questions that ask
    for a count, where it is the whole answer. So step 2 rejected
    ``yes_sub_title='52'``, step 3 found no subtitle, step 4 refused the title
    for being a question (#4246), and step 5 handed back the ticker: **12 of the
    13 rows on "How many Senate seats will Republicans hold after the Midterms?"
    read `E48`, `E49`, `E50` …**, chart legend included, with ``Below 45`` —
    which reached step 2 intact because it is not only digits — sitting legibly
    at rank 7. 114 rows on 24 open markets, every one a count question.

    THE PREDICATE IS ONE EQUALITY: the venue has to say the same number twice,
    in two independently-authored fields — the ``-E<n>`` leg of the ticker and
    the label itself. That is the same two-signal shape as
    ``outcome_display_names`` (#4151), and it is what makes this unable to
    assert anything the venue did not. Neither half alone would do: a bare ``1``
    the ticker does not corroborate could still be an obfuscated ordinal, and
    the ticker leg on its own is the string already on the screen.

    Written as a single comparison on purpose. An ``isdigit()`` pre-check reads
    like a second lock and is not one — ``leg.group(1)`` is ``[0-9]+``, so the
    equality already implies the label is only digits. Its mutant survived the
    whole suite; a branch no test can kill is a branch that documents a
    guarantee it is not providing.

    The failure direction is one-way, so nothing that reads correctly today can
    regress: a shape this does not recognise falls through to the ladder
    unchanged. That is why the older bare-number ticker format is left alone —
    `KXHOUSEWINSTATE-FLD-7-7` already reaches the screen as ``7`` through step
    5, and widening this to match it would buy nothing and risk something.

    Returned VERBATIM, never re-typeset as "Exactly 52": the venue's own
    ``yes_sub_title`` is ``52``, and beneath a question that asks *how many*, a
    bare number is what a person would say back.
    """
    label = (market.yes_sub_title or "").strip()
    leg = _EXACT_COUNT_LEG_RE.search(market.ticker or "")
    if leg is None or leg.group(1) != label:
        return None
    return label


def _is_question_title(title: str) -> bool:
    """A name that ends in a question mark can never be a contender (#4246).

    Step 4 of the ladder below hands back the MARKET's own title, and on a
    Kalshi field event that title is a QUESTION ("Will Team Europe win the
    Ryder Cup?", "Who will be the Bantamweight Title Holder on Dec 31, 2026?").
    Printed as an outcome it becomes a row on the card that already asks it —
    the same reader-visible harm #4223 banned one layer out, where a ``?`` in a
    container fold's differing span is refused for exactly this reason.

    Deliberately just the trailing ``?``: it is the predicate the issue's
    standing guard asserts against the served payload, it needs no parsing, and
    it cannot cut inside a proper noun the way an affix snap can.
    """
    return title.rstrip().endswith("?")


def _kalshi_outcome_name(event_title, market, market_count: int) -> str:
    """Display name for one Kalshi market as an outcome of its event.

    Hoisted out of ``_poll_kalshi_markets``' first pass (#3518) because the
    UNPRICED branch now needs it too. It used to be computed only after the
    ``prob is None`` skip, so a market with an unreadable book never got a name
    — which was fine when such a market produced no row at all, and is exactly
    what has to change: ``name`` is NOT NULL, so a placeholder row cannot be
    written without this.

    Priority:
      1. single-market event -> "Yes"
      2. a bare-number label the ticker's own ``-E<n>`` leg corroborates
      3. ``yes_sub_title`` (the player/team name) if not generic/obfuscated
      4. ``subtitle`` if not generic
      5. ``title`` when it differs from the event title AND is not a question
      6. the parsed ticker, as a last resort

    Step 5's question clause is #4246, step 2 is #7429. Everything else is the
    original ladder.
    """
    if market_count == 1:
        return "Yes"
    exact_count = _exact_count_label(market)
    if exact_count is not None:
        return exact_count
    sub = market.yes_sub_title
    if sub and not _is_generic_outcome_name(sub):
        return sub
    if market.subtitle and not _is_generic_outcome_name(market.subtitle):
        return market.subtitle
    if (
        market.title
        and market.title != event_title
        and not _is_question_title(market.title)
    ):
        return market.title
    return _parse_kalshi_ticker_name(market.ticker)


def _ticker_leg(ticker: str) -> str:
    """The last segment of a Kalshi ticker — the part that varies per leg.

    Deliberately NOT ``_parse_kalshi_ticker_name``, which walks backwards past
    every purely-numeric segment. That skip is why a numbered field event
    collapses: ``KXTRUMPAGCOUNT-29-5`` steps over ``5`` and ``29`` and lands on
    the SERIES, which every leg shares (#4316).
    """
    return (ticker or "").rsplit("-", 1)[-1].strip()


def _distinguishing_candidates(event_title, market) -> tuple[str, ...]:
    """The ways to tell one leg of an event from another, best read first.

    Each is taken VERBATIM — the placeholder and question filters are
    deliberately not applied. This ladder only ever runs on names that have
    already collided, and a label that tells two rows apart beats one that does
    not, even when it is a bare number or a question.
    """
    return (
        (market.yes_sub_title or "").strip(),
        (market.subtitle or "").strip(),
        (market.title or "").strip() if market.title != event_title else "",
        _ticker_leg(market.ticker),
    )


def kalshi_outcome_names(event_title, markets) -> dict[str, str]:
    """Ticker -> display name for every market of ONE Kalshi event.

    #4316. ``_kalshi_outcome_name`` decides each leg in isolation, so nothing
    stopped it returning the SAME string for every leg of an event — and on a
    numbered field market ("How many Attorneys General will Trump have?") that
    is exactly what it did: five outcomes at 54.5% / 23% / 3.2% / 3.2% / 1.05%,
    all five reading ``Kxtrumpagcount``, on an open tier-2 market. The hero, all
    three chart legend entries and the movement caption printed that one string.

    Two different routes reach it, which is why the repair belongs here and not
    in another ladder rung:

    * the leg's ``title`` EQUALS the event title, so step 4 never applied and
      the ladder fell to the shared series ticker. Long-standing; the AG market
      above.
    * the leg's ``title`` is a QUESTION, so #4246's guard refuses it and the
      ladder falls to the same shared ticker. Introduced by #4246 and latent:
      ``KXAKSENATEROUND-26``, ``KXHOUSEWINSTATE-OHD``,
      ``KXTRUMPENDORSELOSS-26SEP16`` and ``KXNUMREDISTRICTING-26NOV03`` still
      held their distinct questions and would collapse on their next poll.

    The invariant this establishes: **a name that cannot tell two rows apart is
    not a name.** Legs keep whatever the ordinary ladder gave them; only a
    collided group is re-derived, and only from a candidate that resolves the
    whole group distinctly. If nothing does, the ladder's answer stands — a
    duplicate name is still better than a fabricated one.

    #9173: a WITHDRAWN leg (``_is_withdrawn_leg``) is not a sibling, so it never
    joins a collision group. Kalshi withdrew ``KXMIFEPRISTONEMAIL-26-27`` and
    re-listed it as ``…-27JAN``; both carry ``yes_sub_title='Before 2027'``, the
    group resolved on the ticker rung, and the one live leg read ``27JAN`` in
    the hero, the legend and the movement caption. #4356 read the same shape
    (a withdrawn ``LARNONE`` beside a live ``NONE``) and ruled that separating
    them "would have invented a distinction the venue explicitly denies".
    """
    markets = list(markets)
    names = {
        m.ticker: _kalshi_outcome_name(event_title, m, len(markets)) for m in markets
    }

    collided: dict[str, list] = {}
    for m in markets:
        if _is_withdrawn_leg(getattr(m, "status", None)):
            continue
        collided.setdefault(names[m.ticker], []).append(m)

    for group in collided.values():
        if len(group) < 2:
            continue
        for rung in range(len(_distinguishing_candidates(event_title, group[0]))):
            proposed = [
                (m.ticker, _distinguishing_candidates(event_title, m)[rung])
                for m in group
            ]
            values = [v for _, v in proposed]
            # Measured against ``len(group)``, NOT against the length of a
            # ticker-keyed dict: two markets of one event can carry the SAME
            # ticker, and keying the proposal by ticker collapsed them to a
            # single pair that then satisfied "all distinct" trivially. A tie
            # the venue gives us no way to break must stay a tie.
            if all(values) and len(set(values)) == len(group):
                names.update(proposed)
                break

    return names


# Spread threshold (decimal probability) below which a two-sided Kalshi book is
# considered TIGHT enough for its midpoint to be real price discovery. Mirrors
# the Polymarket has_real_trading rule (gotcha #19) and the has_real_trading
# gate later in this module (both use 0.50).
_KALSHI_TIGHT_SPREAD_MAX = 0.50

# #14528: Below 0.50 is wide enough for a midpoint-vs-last_price cliff when a
# standing market maker's bid hovers near ``ask - 0.50`` (e.g. Napa Rain
# ``0.15..0.20 / 0.65`` with ``last_price = 0.62`` flips 20.5 pp every few
# seconds between ``0.425`` and ``0.62``). Midpoint only outranks an unrefuted
# trade when the book is genuinely tight (< 0.10, bounding any transition to
# <= 5 pp); moderate two-sided books (< 0.50) still fall back to midpoint when
# no unrefuted trade exists.
_KALSHI_MIDPOINT_PREFERRED_SPREAD_MAX = 0.10

# #6532 moved the book-refutation rule out to `app.utils.kalshi_empty_book`,
# unchanged, because the serve layer must ask the identical question of a stored
# price and a price policy that exists twice drifts. The write-side call below is
# the one #5121 shipped; the read-side callers are in
# `app.utils.futures_unsupported_price`.


def _kalshi_yes_probability(
    yes_bid: Optional[float],
    yes_ask: Optional[float],
    last_price: Optional[float],
) -> Optional[float]:
    """Resolve the Yes-side probability for a Kalshi outcome (0-1) or None to skip.

    Spread guard (Queue #182, mirroring gotcha #19's Polymarket blowout rule): a
    bid/ask MIDPOINT is only reliable when the book is TIGHT. A WIDE spread
    (e.g. bid=0.05 / ask=0.95) has no real price discovery at the midpoint — it
    is NOT a genuine 50/50, so averaging bid+ask fabricates a ~0.50 quote. On
    illiquid weather/tech threshold markets these fabricated midpoints were
    captured as closing lines and inflated calibration MCE (#181). Priority:

      1. genuinely tight two-sided book (both > 0 AND ask-bid < 0.10) -> midpoint
      2. else a real trade the LIVE BOOK DOES NOT REFUTE -> last_price
         (trade evidence beats a moderate/wide book, but never a book that
         moved past it — see :func:`app.utils.kalshi_empty_book.book_refutes_price`,
         #5121; #14528 avoids a 20+ pp cliff at the 0.50 boundary)
      3. else moderate two-sided book (both > 0 AND ask-bid < 0.50) -> midpoint
      4. else None. An ask alone supplies a ceiling.

    All inputs are decimal probabilities (0-1), matching kalshi_api parsing.
    """
    has_two_sided_book = (
        yes_bid is not None
        and yes_bid > 0
        and yes_ask is not None
        and yes_ask > 0
    )
    spread = (yes_ask - yes_bid) if has_two_sided_book else None
    if spread is not None and spread < _KALSHI_MIDPOINT_PREFERRED_SPREAD_MAX:
        return (yes_bid + yes_ask) / 2
    if (
        last_price is not None
        and last_price > 0
        and not book_refutes_price(yes_bid, yes_ask, last_price)
    ):
        return last_price
    if spread is not None and spread < _KALSHI_TIGHT_SPREAD_MAX:
        return (yes_bid + yes_ask) / 2
    return None


async def record_kalshi_ask_ceilings(
    session, market_id: int, asks_by_ticker: dict[str, float | None], *,
    observed_at: datetime,
    preserve_previous_price: bool = False,
    poll_fetched_at: datetime | None = None,
    changed_only: bool = False,
    skip_locked: bool = False,
    locked_outcome_ids: set[int] | None = None,
) -> dict[int, datetime]:
    """Record positive evidence of a zero bid without writing a price snapshot."""
    if not asks_by_ticker:
        return {}
    from app.models import FuturesOutcome
    from app.utils.price_change_stamp import price_changed_at_value

    ask = case(asks_by_ticker, value=FuturesOutcome.external_id).cast(
        FuturesOutcome.current_yes_ask.type
    )
    book_changed = or_(
        FuturesOutcome.current_yes_bid.is_distinct_from(0),
        FuturesOutcome.current_yes_ask.is_distinct_from(ask),
    )
    statement = (
        sa_update(FuturesOutcome)
        .where(
            FuturesOutcome.market_id == market_id,
            FuturesOutcome.external_id.in_(asks_by_ticker),
            FuturesOutcome.is_winner.is_not(True),
            FuturesOutcome.resolution_source.is_(None),
            FuturesOutcome.calibration_probability.is_(None),
            FuturesOutcome.last_updated <= observed_at,
        )
        .values(current_yes_bid=0, current_yes_ask=ask)
    )
    if poll_fetched_at is not None:
        lockable = FuturesOutcome.__table__.alias("ask_ceiling_lockable")
        statement = statement.where(
            or_(
                FuturesOutcome.last_updated.is_(None),
                FuturesOutcome.last_updated < poll_fetched_at,
            ),
            or_(
                FuturesOutcome.price_changed_at.is_(None),
                FuturesOutcome.price_changed_at < poll_fetched_at,
            ),
            FuturesOutcome.id.in_(
                select(lockable.c.id)
                .where(
                    lockable.c.market_id == market_id,
                    lockable.c.external_id.in_(asks_by_ticker),
                )
                .order_by(lockable.c.id)
                .with_for_update(skip_locked=True, key_share=True)
            ),
        )
    elif skip_locked:
        # #14651 / #14744: lock only unlocked rows in deterministic id order so
        # ask-ceiling writes yield to stream price writes and report exactly
        # which rows were locked (written or already unchanged).
        locked_rows = await session.execute(
            select(FuturesOutcome.id)
            .where(
                FuturesOutcome.market_id == market_id,
                FuturesOutcome.external_id.in_(asks_by_ticker),
            )
            .order_by(FuturesOutcome.id)
            .with_for_update(skip_locked=True)
        )
        acquired_ids = [row[0] for row in locked_rows.all()]
        if locked_outcome_ids is not None:
            locked_outcome_ids.update(acquired_ids)
        if not acquired_ids:
            return {}
        statement = statement.where(FuturesOutcome.id.in_(acquired_ids))
    if preserve_previous_price:
        # The existing price keeps its own observation time until it expires.
        statement = statement.where(book_changed)
    else:
        changes = [book_changed, FuturesOutcome.current_probability.is_not(None)]
        if not changed_only:
            changes.append(FuturesOutcome.last_updated < observed_at)
        statement = statement.where(or_(*changes)).values(
            current_probability=None,
            current_american_odds=None,
            probability_change_24h=None,
            last_updated=observed_at,
            price_changed_at=price_changed_at_value(
                FuturesOutcome.current_probability, FuturesOutcome.price_changed_at, None
            ),
        )
    if poll_fetched_at is None and not changed_only:
        await session.execute(statement)
        return {}
    result = await session.execute(
        statement.returning(FuturesOutcome.id, FuturesOutcome.last_updated)
    )
    return dict(result.all())


#: The venue status of a leg Kalshi has WITHDRAWN. Not a lifecycle state the
#: way ``closed``/``settled``/``finalized`` are — those are how a market ends,
#: and their last price is the answer. ``inactive`` is how a market is taken
#: back: the venue stops quoting it and the leg never resolves.
_KALSHI_WITHDRAWN_STATUS = "inactive"


def _is_withdrawn_leg(status: Optional[str]) -> bool:
    """Has the venue withdrawn this leg?

    #4356. Kalshi listed ``KXNFLFIRSTTD-26SEP10SFLAR-LARNONE`` at 23:15Z on
    2026-09-02, then opened ``…-NONE`` 35 minutes later and marked the first
    ``inactive``. The two carry byte-identical ``rules_primary``,
    ``rules_secondary`` AND ``custom_strike`` (same ``football_player`` and
    ``football_team`` UUIDs) — the venue's own listing says they are ONE
    outcome it duplicated and took back, not two outcomes.

    We kept quoting the withdrawn one at 0.390 from its last readable book, so
    the First Touchdown card opened with "No Touchdown 39%" above every real
    player while the live leg said 2%. It looked freshly updated because
    ``_refresh_linked_game_books`` fetches ``status=None`` and repriced it every
    pass; ``_poll_kalshi_markets`` fetches ``status="open"`` (gotcha #33) and so
    could neither correct it nor clear it.

    Deliberately ONE status and not "anything that is not ``active``": a
    ``closed``/``settled``/``finalized`` leg's final price is data we must keep
    (gotcha #21), and clearing those would wipe the closing lines calibration
    reads. Measured against the venue 2026-09-09 over 3,898 legs of six linked
    game series: ``active`` 663, ``finalized`` 3,234, ``inactive`` **1** — this
    one. It is an anomaly, not a lifecycle stage.
    """
    return (status or "").strip().lower() == _KALSHI_WITHDRAWN_STATUS


def _event_offers_nothing(markets) -> bool:
    """Does the venue list legs for this event and offer none of them? (#13916)

    "US GDP growth in Q4 2026?" was listed eight months early with six legs, all
    ``inactive``. An event with NO legs answers False: that is an unread payload,
    not a withdrawn one (gotcha #53).
    """
    legs = [getattr(m, "status", None) for m in markets or ()]
    return bool(legs) and all(_is_withdrawn_leg(status) for status in legs)


def _kalshi_category_to_internal(kalshi_category: Optional[str]) -> str:
    """Map Kalshi category to internal category."""
    if not kalshi_category:
        return "other"

    category_lower = kalshi_category.lower()

    # Sports categories
    if any(
        s in category_lower
        for s in [
            "sports",
            "golf",
            "football",
            "basketball",
            "baseball",
            "hockey",
            "soccer",
            "tennis",
        ]
    ):
        return "championship"

    # Olympics
    if "olympic" in category_lower:
        return "championship"

    # Other categories
    if "politic" in category_lower or "election" in category_lower:
        return "politics"
    if (
        "econom" in category_lower
        or "fed" in category_lower
        or "inflation" in category_lower
    ):
        return "economics"
    if (
        "entertainment" in category_lower
        or "movie" in category_lower
        or "award" in category_lower
    ):
        return "entertainment"
    if "crypto" in category_lower:
        return "crypto"
    if "tech" in category_lower:
        return "tech"
    if "weather" in category_lower or "climate" in category_lower:
        return "weather"
    if "health" in category_lower or "pandemic" in category_lower:
        return "health"
    if "legal" in category_lower or "court" in category_lower:
        return "legal"
    if "science" in category_lower or "space" in category_lower:
        return "tech"
    if "financ" in category_lower:
        return "economics"

    return "other"


#: Series ticker → the venue's sport tag (or ``None`` when the venue answered
#: and it has none), for #5637. Plain strings only, never ORM rows — a
#: module-global that outlives a session must hold data, not objects (gotcha
#: #6). A venue-confirmed absence IS cached: "this series carries no tag" is a
#: fact, and not caching it would re-fetch the same untagged series on every
#: event in the beat.
#:
#: 🔴 CERT-2737: a lookup that FAILED is never cached. It used to be, and one
#: sick request therefore froze a whole series into name-guessed classification
#: until the dyno restarted — hours of fresh wrong-sport rows bought by a single
#: timeout. Only :class:`SeriesTagResult` with ``resolved=True`` reaches here.
_SERIES_TAG_CACHE: dict[str, Optional[str]] = {}

#: Series are a bounded catalogue (~3,800 across all Kalshi sports), and only
#: the UNMAPPED ones ever reach the cache, so this ceiling is a safety net
#: against a pathological ticker parse rather than an expected bound.
_SERIES_TAG_CACHE_MAX = 5000

#: #7012. Series ticker → the venue's CATEGORY for that series, filled from the
#: same response as the tag. A second dict rather than a wider value in
#: `_SERIES_TAG_CACHE`, because that cache's membership test (`in`) is the
#: "have we asked?" predicate in three places and widening its value type is a
#: change to all of them for no gain. Bounded by the same ceiling and written on
#: the same line, so the two never disagree about whether a series was answered.
_SERIES_CATEGORY_CACHE: dict[str, Optional[str]] = {}

#: Series ticker → the monotonic clock reading after which a FAILED lookup may
#: be retried. Separate from `_SERIES_TAG_CACHE` on purpose: that one holds the
#: venue's answers and is permanent, this one holds our own inability to ask and
#: expires by itself.
#:
#: 🔴 The first cut of #5637 had only the permanent cache and wrote failures into
#: it, which is what CERT-2737 blocked: one timeout froze a series into
#: name-guessed classification until the dyno restarted. Deleting the caching
#: outright is the obvious fix and it is the wrong one — a sick series would then
#: cost one 3-attempt call PER EVENT in the beat, and
#: `test_a_sick_series_is_only_looked_up_once_per_beat` was written against that
#: real hazard. The honest answer is that a failure is cacheable but PERISHABLE.
_SERIES_TAG_FAILURE_UNTIL: dict[str, float] = {}

#: How long a failed lookup suppresses a retry. Sized to cover one beat and no
#: more: `poll_kalshi_markets` runs every 2h and bounds itself at 540s after the
#: fetch, so 600s means a sick series costs exactly one call within any single
#: beat, and every later beat asks again. The recovery is automatic and needs no
#: restart, which is the whole of CERT-2737's second finding.
_SERIES_TAG_FAILURE_TTL_SECONDS = 600.0


def _series_tag_clock() -> float:
    """The monotonic reading the failure TTL is measured against.

    A function rather than a bare `time.monotonic()` call so a test can travel
    past the TTL without sleeping through it and without monkeypatching
    `time.monotonic` itself — patching the stdlib clock globally reaches pytest,
    asyncio and every other thing in the process, which is a wide blast radius
    for a 600-second assertion. `time` is imported inside it because this module
    imports `time` function-locally throughout (gotcha #7: a module-level name
    plus a function-local `import time` is exactly the shadowing shape that
    raises `UnboundLocalError`, and several functions here do the latter).
    """
    import time

    return time.monotonic()


@dataclass(frozen=True)
class SeriesTagResult:
    """What the venue said about a series — and whether it said anything at all.

    #5637 / CERT-2737. ``tag`` alone cannot carry this: ``None`` has to mean
    both "the venue lists this series and it has no sport tag" and "we could
    not reach the venue", and those two demand opposite handling. Collapsing
    them is what let one transient failure be cached as a verdict.

    * ``resolved=True,  tag='Football'`` — the venue's word. Cacheable, and
      strong enough for the repair rail to write on.
    * ``resolved=True,  tag=None`` — asked and answered: no tag, or no such
      series (404). Cacheable; the caller falls through to the name rules.
    * ``resolved=False, tag=None`` — INDETERMINATE. Not cached, never written,
      counted by the repair rail and retried on the next pass.

    ``not_asked`` marks the third shape apart from the second for a reader of
    the counters: a mapped ticker short-circuits before any call, and a pass
    whose rows were all mapped should not read as a pass the venue answered.
    """

    tag: Optional[str] = None
    #: #7012. The venue's category for the SERIES, carried back from the same
    #: `/series/{ticker}` response the tag comes from — so it costs nothing
    #: extra, and is available for exactly the population that reaches it (an
    #: unmapped ticker; a mapped one short-circuits before the call). It is not
    #: always the EVENT's category and that is the point: `109341`'s event says
    #: `Companies`, which no mapper here models, while its series says
    #: `Financials`, which `economics` has been one rule away from all along.
    category: Optional[str] = None
    resolved: bool = True
    not_asked: bool = False
    #: True only when this result cost an actual `/series/{ticker}` request.
    #: False for a mapped ticker, a cache hit and a TTL-suppressed retry — all
    #: three answer without touching the venue. The repair rail meters its
    #: budget on this rather than on distinct series, because a field called
    #: "series we asked the venue about" that counts cache hits is a field that
    #: says something the code does not do.
    called: bool = False


async def _resolve_series_tag_result(
    service, event_ticker: Optional[str]
) -> SeriesTagResult:
    """The venue's sport tag for this event's series, when we need it (#5637).

    Makes NO network call — and reports ``not_asked`` — when the ticker already
    has a mapping in `sport_keys.py`, because step 1 of the cascade wins there
    and the tag could only agree with it or be less specific. The fetch happens
    only for the tickers that would otherwise be name-guessed, which is the
    population this ship is about.
    """
    if not event_ticker:
        return SeriesTagResult(not_asked=True)

    from app.utils.sport_keys import get_sport_key_from_ticker

    if get_sport_key_from_ticker(event_ticker):
        return SeriesTagResult(not_asked=True)

    from app.services.kalshi_api import event_series_ticker

    series = event_series_ticker(event_ticker)
    if not series:
        return SeriesTagResult(not_asked=True)
    if series in _SERIES_TAG_CACHE:
        return SeriesTagResult(
            tag=_SERIES_TAG_CACHE[series],
            category=_SERIES_CATEGORY_CACHE.get(series),
        )

    # A recent failure suppresses the retry, but only until it expires — and it
    # still reports UNRESOLVED, never "no tag", so nothing downstream can write
    # on it. Suppressing the call and lying about the answer are two different
    # things, and the first cut of this ship did both.
    retry_after = _SERIES_TAG_FAILURE_UNTIL.get(series)
    if retry_after is not None:
        if _series_tag_clock() < retry_after:
            return SeriesTagResult(resolved=False)
        del _SERIES_TAG_FAILURE_UNTIL[series]

    # The tag is an ENRICHMENT and ingestion is critical, so a failure here
    # degrades to the pre-#5637 cascade instead of taking the beat down. Found
    # the hard way: the first CI run of this ship reported
    # "Kalshi poll processed 0/1 events — ingestion may be broken" because one
    # raise inside this resolve aborted the whole poll at the top level.
    #
    # Narrow on purpose — it wraps the single service call and nothing else —
    # and LOUD, not silent (gotcha #53): the warning names the series.
    #
    # 🔴 What CERT-2737 corrected is the LINE AFTER the log. This branch used to
    # fall through to the same cache write as a success, so the degrade was not
    # "for this beat" at all — it was permanent. A failure now returns
    # unresolved and caches nothing, so the next beat asks again.
    try:
        data = await service.get_series_metadata(series)
    except Exception as exc:
        logger.warning(
            "#5637: could not resolve the Kalshi series tag for %s (%s) — "
            "creation writers FAIL CLOSED to 'other' for this series rather "
            "than persisting a name-derived sport (#7012/CERT-3089), and we "
            "retry in %.0fs; the miss is NOT recorded as an answer",
            series,
            exc,
            _SERIES_TAG_FAILURE_TTL_SECONDS,
        )
        _SERIES_TAG_FAILURE_UNTIL[series] = (
            _series_tag_clock() + _SERIES_TAG_FAILURE_TTL_SECONDS
        )
        return SeriesTagResult(resolved=False, called=True)

    tags = (data or {}).get("tags") or []
    tag = _pick_series_tag(tags)
    venue_category = (data or {}).get("category")
    if len(_SERIES_TAG_CACHE) < _SERIES_TAG_CACHE_MAX:
        _SERIES_TAG_CACHE[series] = tag
        _SERIES_CATEGORY_CACHE[series] = venue_category
    # An answer retires the failure record. Leaving it would be harmless today
    # (the permanent cache is consulted first) and a trap the moment anything
    # reads the failure map on its own.
    _SERIES_TAG_FAILURE_UNTIL.pop(series, None)
    return SeriesTagResult(tag=tag, category=venue_category, called=True)


def _pick_series_tag(tags) -> Optional[str]:
    """The tag step 1b should read, out of every tag the venue published.

    #7012. This used to be ``tags[0]``, which throws away the venue's own answer
    whenever the sport tag is not listed first. ``KXPERFORMSUPERBOWL`` is tagged
    ``['Live Music', 'Football']``: the first tag resolves to nothing, step 1b
    correctly declines, and the row is classified ``football`` by the NAME rules
    reading "Pro Football Championship" — the right answer for the wrong reason,
    with the venue's own ``Football`` tag sitting unread one element along.

    #5637's census measured 95.6% of sports series carrying exactly one tag, so
    this is the other 4.4%: series where the venue IS carrying the sport and the
    rail cannot see it. It matters more than 4.4% suggests, because #7012's step
    2 rule demotes a bare name guess to the venue's topic — and a row whose sport
    tag went unread would be demoted on a topic the venue itself contradicts.
    Reading every tag is what makes that rule safe rather than merely narrow.

    Order within the mapping tags is the venue's, not ours: the FIRST tag that
    maps to a sport wins, so a two-sport tagging is resolved the way the venue
    listed it. Falls back to ``tags[0]`` when nothing maps, which is exactly
    today's behaviour — the fall-through is unchanged for every series that has
    no sport tag at all, and that is the overwhelming majority.
    """
    if not tags:
        return None
    for candidate in tags:
        if series_tag_to_category(candidate):
            return candidate
    return tags[0]


async def _resolve_series_tag(service, event_ticker: Optional[str]) -> Optional[str]:
    """:func:`_resolve_series_tag_result`'s tag, for the poller.

    The poller's handling of "no tag" and "could not ask" is identical — fall
    through to the cascade below step 1b — so it takes the simple shape. The
    distinction still matters to it, but it matters in the CACHE, which
    :func:`_resolve_series_tag_result` owns. The repair rail
    (`repair_kalshi_series_tag_category`) needs the distinction at the call
    site, because it decides whether to WRITE, and takes the result form.
    """
    return (await _resolve_series_tag_result(service, event_ticker)).tag


def series_tag_to_category(tag: Optional[str]) -> Optional[str]:
    """Our sport category for a Kalshi SERIES tag, or ``None``.

    #5637. Kalshi tags each series with its sport — measured 2026-09-12 against
    ``/series?category=Sports``: 3,600 of 3,766 sports series (95.6%) carry
    exactly one tag, from a small closed vocabulary (Soccer 1406, Football 557,
    Basketball 535, Baseball 214, Tennis 141, Golf 119 …).

    THIS TRANSLATION IS DERIVED, NOT WRITTEN, and that is the whole point. #5628
    proposed closing the unmapped-ticker hole with a hand-written token
    allowlist; censusing the live population (#5637) found four series it would
    have missed, and the follow-up idea — derive the token from a sibling key
    already in the ticker maps — is worse than the gap: of the five live
    families two have no sibling at all, and ``kxargpremdivgame`` (Argentina
    Primera División, soccer) would derive from ``kxarglnbgame`` (Argentina LNB,
    **basketball**) and return a confident wrong answer.

    So this reads the venue's own word through the maps we already maintain:
    the tag lowercased is either one of our categories or one of our sport
    prefixes. No per-series literals, nothing to edit when Kalshi adds a series.
    Measured coverage of that rule over the same census: 3,394 of 3,660 tag
    instances resolve, including ``Motorsport`` → ``motorsports`` and
    ``Aussie Rules`` → ``aussierules`` via the prefix map.

    Returns ``None`` — deliberately, so the caller falls through to today's
    behaviour — for every tag that is not a sport we model: ``Olympics``,
    ``Television``, ``Movies``, ``Music``, ``Trump``, ``Fed``, and genuine
    sports with no prefix of ours (``Table Tennis``, ``Cycling``, ``Rowing``).
    A fall-through is the safe failure here; a guess is not.
    """
    from app.utils.sport_keys import SPORT_PREFIX_TO_LLM_CATEGORY

    if not tag:
        return None
    normalized = tag.strip().lower().replace(" ", "")
    if not normalized:
        return None
    # `soccer`, `tennis`, `football` … are categories AND prefixes; `hockey` and
    # `motorsports` are categories whose prefix differs (`icehockey`,
    # `motorsport`), so the category check has to come first.
    if normalized in set(SPORT_PREFIX_TO_LLM_CATEGORY.values()):
        return normalized
    return SPORT_PREFIX_TO_LLM_CATEGORY.get(normalized)


def _categorize_kalshi_market(
    market_name: str,
    kalshi_category: Optional[str],
    event_ticker: Optional[str] = None,
    series_tag: Optional[str] = None,
    series_category: Optional[str] = None,
    series_evidence_unresolved: bool = False,
) -> str:
    """
    Determine llm_sport_category for a Kalshi market using pattern matching.

    Classification cascade (first match wins):
    0. IPO check on market name (overrides ticker — "Kraken IPO" is economics, not hockey)
    1. Ticker prefix → sport key (authoritative — KXNHL is always hockey)
    1b. The SERIES TAG the venue itself carries (#5637) — structural evidence,
        so it outranks every guess made from the market's NAME below it
    2. Rules engine on market name — but a SPORT answer here yields to the
       venue's own non-sport topic, because at this depth it rests on a name
       token alone and those collide with the ordinary world (#7012)
    3. League detection → sport inference
    4. Kalshi's own category as fallback

    ``series_category`` is the venue's category for the SERIES, which is not
    always the event's: ``109341``'s event says ``Companies`` (modelled by
    nothing here) while its series says ``Financials`` (``economics``). Optional
    everywhere, so every existing caller keeps today's answer.

    Always returns a category (never None) — defaults to "other".
    """
    from app.utils.futures_categorization import (
        categorize_by_rules,
        detect_league,
        football_evidence_is_generic_only,
        infer_sport_from_league,
    )

    # 0. IPO check — must come BEFORE ticker prefix so "Kraken IPO" is
    # classified as economics, not hockey (Kraken = NHL team AND crypto exchange)
    if market_name and _re.search(r"\bIPO\b", market_name, _re.IGNORECASE):
        return "economics"

    # 1. Ticker prefix → sport category (AUTHORITATIVE — ticker never lies.
    # Must come first because ambiguous names like "Eastern Conference" match
    # multiple sports but the ticker disambiguates: KXNHLEAST = hockey)
    if event_ticker:
        from app.utils.sport_keys import (
            get_sport_key_from_ticker,
            SPORT_PREFIX_TO_LLM_CATEGORY,
        )

        sport_key = get_sport_key_from_ticker(event_ticker)
        if sport_key:
            prefix = sport_key.split("_")[0] if sport_key else None
            if prefix and prefix in SPORT_PREFIX_TO_LLM_CATEGORY:
                return SPORT_PREFIX_TO_LLM_CATEGORY[prefix]

    # 1b. The series tag (#5637). An UNMAPPED ticker used to fall straight
    # through to the name rules below, which read club names that happen to be
    # sport words: AFC Wimbledon → tennis, Racing Club/Avellaneda/Louisville →
    # motorsports, "Fantasy Points" → basketball (#5621). Each wrong guess then
    # minted a wrong-sport duplicate a reader hits by searching their own club.
    #
    # The venue already knows: KXEFLL1GAME is tagged `Soccer`, KXCFLTOTAL
    # `Football`. This sits ABOVE the name rules because a tag the venue
    # publishes is structural evidence and a name rule is a guess — notice 40's
    # "the venue's own structure first", applied to sport rather than membership.
    #
    # It sits BELOW the ticker map because that map is more specific: it names
    # the LEAGUE (`soccer_england_efl_cup`), while the tag names only the sport.
    category_from_tag = series_tag_to_category(series_tag)
    if category_from_tag:
        return category_from_tag

    # 2. Pattern matching on market name
    #
    # #7012. A name rule that answers a SPORT is only ever a guess about a
    # token, and the tokens collide with the ordinary world: "Bills" is
    # legislation, "PGA" is the Producers Guild, "Williams" is Williams-Sonoma,
    # "Open" is open weights, "NBA YoungBoy" is a rapper, "Kraken" is an
    # exchange. Reaching this line already means the two structural rails above
    # declined — the ticker is unmapped and no tag the venue published maps to a
    # sport — so a sport answer here rests on the name and nothing else.
    #
    # This is notice 40's doctrine ("the venue's own structure first; a title
    # match alone is only a CANDIDATE, and enters only when a second independent
    # signal agrees") applied one step lower than step 1b applies it. When the
    # venue's category says a non-sport TOPIC and no venue signal anywhere says
    # a sport, the topic is evidence and the name is a coincidence.
    #
    # 🔴 WHY THIS IS NOT "the venue's category beats the name rules". That wider
    # form was the first draft and the live population refused it. Measured
    # 2026-09-18 against Kalshi's own /series for all 29 open rows in the
    # disagreement: `KXMLBCBA` is filed under `Entertainment` but TAGGED
    # `Baseball`, and `KXPERFORMSUPERBOWL` under `Entertainment` tagged
    # `['Live Music', 'Football']`. Both of our sport verdicts agree with the
    # venue's own tag and disagree only with its category, so the wider rule
    # would have overruled the venue using the venue. Those two are exactly the
    # rows the tag rail must keep, which is why `_pick_series_tag` reading EVERY
    # tag is this rule's prerequisite and not a tidy-up beside it: with it, both
    # are answered at step 1b and never arrive here. 27 corrected, 2 untouched,
    # and the 2 are chosen by the venue rather than by an exception list.
    result = categorize_by_rules(market_name)
    # 🔴 #1109 — "playoff spot", "coach of the year", "wins total", "draft
    # pick" answer football inside the rules because the NFL is the commonest
    # case, not because the phrase names it. Here the ticker is unmapped and
    # the venue published no sport tag, so that phrase would be the ONLY
    # evidence, and #1888's coalesce upsert keeps the first non-`other` label
    # for good: a Hawks playoff market stamped football stays football. Treat
    # the generic answer as no answer and let league detection and the venue's
    # own category speak; with neither, `other` is the one value a later poll
    # may upgrade. Any specific football word (team, NFL, bowl, passing yards)
    # keeps the football answer.
    if result == "football" and football_evidence_is_generic_only(market_name):
        result = None
    if result:
        if result not in NON_SPORT_LLM_CATEGORIES:
            topic = _venue_topic(kalshi_category, series_category)
            if topic:
                return topic
            # 🔴 #7012 / CERT-3089 — FAIL CLOSED ON UNRESOLVED EVIDENCE.
            #
            # Reaching here with `series_evidence_unresolved` means the venue
            # did not answer (429/5xx/timeout) and we are about to persist a
            # SPORT derived from the market's NAME alone — the exact guess this
            # whole issue exists to stop. `SeriesTagResult`'s own docstring
            # already says `resolved=False` is "never written"; both writers
            # read `.tag`/`.category` and ignored `.resolved`, so a single
            # transient failure minted a name-guessed sport.
            #
            # It is not self-correcting, and that is what makes it a defect
            # rather than a blip: #1888's upsert is
            # `coalesce(nullif(existing,'other'), new)`, so the wrong label is
            # protected from every future poll the moment it lands. One rate
            # limit buys a permanently mis-badged row — CERT-2737's shape, one
            # layer along.
            #
            # `other` is the correct fallback precisely BECAUSE #1888 exempts
            # it: it is the one value a later poll is allowed to upgrade. So
            # this trades a confident wrong answer for an honest blank that
            # repairs itself on the next pass with evidence.
            if series_evidence_unresolved:
                return "other"
        return result

    # 3. League detection → sport inference
    league = detect_league(market_name)
    if league:
        sport = infer_sport_from_league(league)
        if sport:
            # Same fail-closed rule as step 2, and for the same reason: a
            # league detected from the NAME is a guess, and without the venue's
            # answer there is no second signal to confirm it. Guarded here too
            # rather than only at step 2, because a rule that fails closed on
            # one name-derived path and open on the next one down is not a
            # rule — it is a gap with a comment.
            if series_evidence_unresolved:
                return "other"
            return sport

    # 4. Fall back to Kalshi's own category as a hint
    return _kalshi_category_to_llm_category(kalshi_category) or "other"


def _kalshi_category_to_llm_category(kalshi_category: Optional[str]) -> Optional[str]:
    """Kalshi's own category word → our ``llm_sport_category``, or ``None``.

    Hoisted verbatim out of :func:`_categorize_kalshi_market` step 4 by #7012,
    which needs the same translation at step 2 — the only behaviour change is
    that the "nothing matched" case is now a returnable ``None`` instead of
    falling off the end into ``"other"``, so a caller can tell "the venue said a
    word we do not model" from "the venue said nothing". Step 4 restores the
    old answer with ``or "other"`` and is byte-equivalent for every input.

    Distinct from the sibling :func:`_kalshi_category_to_internal`, which
    answers a different question (the ``category`` column: ``championship`` /
    ``game_prop`` / a topic) off the same word. Two mappings, two columns; this
    one is the sport-category half.
    """
    if not kalshi_category:
        return None

    cat_lower = kalshi_category.lower()
    # Map Kalshi categories directly to sport categories where unambiguous
    kalshi_to_sport = {
        "golf": "golf",
        "tennis": "tennis",
        "soccer": "soccer",
        "hockey": "hockey",
        "baseball": "baseball",
        "basketball": "basketball",
        "football": "football",
    }
    for keyword, sport in kalshi_to_sport.items():
        if keyword in cat_lower:
            return sport
    if "olympic" in cat_lower:
        return "olympics"
    if "politic" in cat_lower or "election" in cat_lower:
        return "politics"
    if "entertainment" in cat_lower:
        return "entertainment"
    if "econom" in cat_lower or "fed" in cat_lower or "inflation" in cat_lower:
        return "economics"
    if "tech" in cat_lower or "crypto" in cat_lower:
        return "tech" if "tech" in cat_lower else "crypto"
    if "weather" in cat_lower or "climate" in cat_lower:
        return "weather"
    if "health" in cat_lower:
        return "health"
    if "legal" in cat_lower or "court" in cat_lower:
        return "legal"
    if "science" in cat_lower or "space" in cat_lower:
        return "tech"
    if "financ" in cat_lower:
        return "economics"

    return None


#: The topics a #7012 demotion may land on. ``NON_SPORT_LLM_CATEGORIES`` minus
#: two that must never be a DESTINATION:
#:
#: * ``crypto`` — the poller DROPS a crypto verdict (``continue``, both call
#:   sites), so demoting into it does not reclassify a market, it deletes one.
#:   A wrongly-badged row is a discovery defect; a missing row is a hole, and
#:   the two are not the same size. The venue saying "Crypto" over a name rule
#:   saying "hockey" may well be right, but being right is not enough to earn a
#:   one-way action from a rule whose whole warrant is that it is conservative.
#: * ``other`` — not a topic, it is the absence of one. Demoting a confident
#:   wrong sport to ``other`` trades a bad answer for no answer.
_VENUE_TOPIC_DEMOTION_TARGETS: frozenset = frozenset(
    NON_SPORT_LLM_CATEGORIES - {"crypto", "other"}
)


def _venue_topic(
    kalshi_category: Optional[str], series_category: Optional[str]
) -> Optional[str]:
    """The non-sport topic the VENUE's own category implies, or ``None``.

    Asks the event's category first and the series' second, because the event is
    the more specific of the two — but the series is what rescues the #7012
    headline specimen. ``109341`` ("Which bank will take Kraken public before
    2027?") carries the EVENT category ``Companies``, a word neither of this
    module's two mappers models, so it fell to ``other``; its SERIES category is
    ``Financials``, which the ``"financ"`` rule above has mapped to
    ``economics`` all along. The answer was one door over.
    """
    for word in (kalshi_category, series_category):
        mapped = _kalshi_category_to_llm_category(word)
        if mapped in _VENUE_TOPIC_DEMOTION_TARGETS:
            return mapped
    return None


#: #9460 — how many per-event failures one beat logs at WARNING. The first names
#: the statement that failed; past a handful, a log line per event is just noise.
_LOGGED_EVENT_ERRORS = 5


async def _recover_event_savepoint(session, event_sp, *, sql_failed: bool) -> None:
    """Leave the session usable after one event's caught failure (#9460).

    ``event_sp`` is the SAVEPOINT the event opened at its first write, or
    ``None`` if it failed before writing anything.

    * A SQL failure rolls back to the savepoint. On Postgres the failed
      statement has aborted the transaction, and without this every later event
      in the beat raises at once (measured 9/28: 6,253 of them).
    * A non-SQL failure (HTTP, ``ValueError``, ``KeyError``) leaves the
      transaction healthy, so the savepoint is RELEASED and the event keeps what
      it had already written, which is what it did before this savepoint existed.
    * A SQL failure with no savepoint can only be cleared by rolling back the
      whole transaction. That costs the uncommitted batch, but the rest of the
      beat still runs. So does a savepoint that cannot be resolved.
    """
    try:
        if event_sp is not None and event_sp.is_active:
            if sql_failed:
                await event_sp.rollback()
            else:
                await event_sp.commit()
            return
    except SQLAlchemyError:
        logger.warning("poll_kalshi: event savepoint could not be resolved; "
                       "rolling back the batch", exc_info=True)
        await session.rollback()
        return
    if sql_failed:
        await session.rollback()


def _partition_new_events_first(events, existing_tickers):
    """#995: split fetched Kalshi events so ones whose ``event_ticker`` is NOT
    already in the DB (``existing_tickers``) come first.

    Kalshi's /events listing is ordered expiry-DESC, so brand-new short-dated
    events sit at the tail and were dropped by the processing deadline —
    freezing market creation. Processing new events first guarantees a
    truncated run still creates everything new it fetched. Relative order within
    each partition is preserved. Returns ``(new_events, existing_events)``."""
    new_events = [e for e in events if e.event_ticker not in existing_tickers]
    existing_events = [e for e in events if e.event_ticker in existing_tickers]
    return new_events, existing_events


def _least_recently_polled_first(existing_events, last_polled):
    """#9543: upsert the existing events this poll wrote LONGEST ago first.

    ``last_polled`` maps ``event_ticker`` → the row's ``volume_updated_at``,
    which for a Kalshi row only this poll writes, so it is "when the discovery
    poll last reached this row". A row with no stamp sorts first.

    The loop breaks on a deadline every beat, and it used to walk the existing
    partition in the venue's listing order — the same order every beat — so the
    SAME tail was cut off every beat and never reached. Measured on the scan
    report 2026-09-29: three straight beats `starved`, 9,436–17,579 existing
    events unreached per beat; 60481264 (Pokemon Up/Down) unwritten since
    06:57Z 9/28, so #9383's threshold label never reached it. Oldest-first
    turns the cut into a rotation: each beat's unreached rows are the next
    beat's first. Prices do not ride on this order — tier-1 futures have their
    own hourly refresh (#2199) and live prices the websocket and live poll.
    Stable: ties keep their listing order."""
    _never = datetime.min.replace(tzinfo=timezone.utc)

    def _age_key(event):
        stamp = last_polled.get(event.event_ticker)
        if stamp is None:
            return _never
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp

    return sorted(existing_events, key=_age_key)


_RECENT_CLOSE_WINDOW = timedelta(days=7)
_POLL_KALSHI_CADENCE_HOURS = 2.0


def _coerce_utc_dt(value: Any) -> Optional[datetime]:
    """Normalize a datetime or ISO-8601 string to UTC, or return None."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _is_open_future_or_recent_close_event(
    event: Any,
    *,
    now: datetime,
    resolved_tickers: Optional[set[str]] = None,
    recent_close_window: timedelta = _RECENT_CLOSE_WINDOW,
) -> bool:
    """True when an event is open with a future close or unresolved & closed <= 7d ago (#15432).

    A recently-closed event (all markets closed within ``recent_close_window``, none
    with a future close) only counts while our DB row is NOT yet resolved
    (``event.event_ticker not in resolved_tickers``); an event with any market
    closing in the future always counts.
    """
    markets = list(getattr(event, "markets", None) or ())
    if not markets:
        return False
    now_utc = _coerce_utc_dt(now) or now.replace(tzinfo=timezone.utc)
    recent_cutoff = now_utc - recent_close_window
    closes: list[datetime] = []
    for market in markets:
        close_dt = _coerce_utc_dt(getattr(market, "close_time", None))
        if close_dt is not None:
            if close_dt > now_utc:
                return True
            closes.append(close_dt)
        elif not all_terminal([getattr(market, "status", None)]):
            return True
    if resolved_tickers and getattr(event, "event_ticker", None) in resolved_tickers:
        return False
    return len(closes) == len(markets) and all(dt >= recent_cutoff for dt in closes)


def _prioritize_open_future_events(
    existing_events: list[Any],
    *,
    now: datetime,
    resolved_tickers: Optional[set[str]] = None,
) -> list[Any]:
    """Keep open-future / unresolved 7d-closed events ahead of older or resolved rows (#15432).

    Preserves the existing least-recently-polled order within each partition.
    """
    priority: list[Any] = []
    rest: list[Any] = []
    for event in existing_events:
        if _is_open_future_or_recent_close_event(
            event, now=now, resolved_tickers=resolved_tickers
        ):
            priority.append(event)
        else:
            rest.append(event)
    return priority + rest


def _estimate_full_pass_hours(
    existing_total: int,
    existing_reached: int,
    *,
    cadence_hours: float = _POLL_KALSHI_CADENCE_HOURS,
) -> Optional[float]:
    """Estimate hours for one full pass across ``existing_total`` at ``cadence_hours`` per run."""
    if existing_total <= 0:
        return 0.0
    if existing_reached <= 0:
        return None
    return round(cadence_hours * max(1.0, existing_total / existing_reached), 1)


def _settled_rows_last(events, resolved_tickers):
    """#9543: an event whose row is already ``resolved`` AND whose fetched
    markets are all terminal goes behind everything else.

    Rewriting such a row writes back the status it already has. The floor
    series' fetch returns months of settled games (KXMLBGAME from July,
    KXLOLGAME, KXATPMATCH…), and oldest-first ordering put them at the front:
    measured on the first two beats after heavy v116 (10:45Z and 12:47Z,
    2026-09-29), 6,685 of 7,361 rewrites were settled floor rows, only 140
    open non-floor rows were reached, and 60481264 was still unreached.

    Both sides must agree. A ``resolved`` row the venue lists as active (#8586:
    closed on the start date, then reopened) keeps its place, because that
    rewrite turns the row back to ``open``. An event with no fetched markets is
    not terminal (``all_terminal([])`` is False), so it is never demoted here.
    The loop skips it anyway. Stable within both groups."""
    if not resolved_tickers:
        return events
    live, settled = [], []
    for e in events:
        if e.event_ticker in resolved_tickers and all_terminal(
            m.status for m in (e.markets or [])
        ):
            settled.append(e)
        else:
            live.append(e)
    return live + settled


def _floor_series_first(events):
    """#8586: the guaranteed-floor series (``_ALWAYS_FETCH_SERIES``) are
    upserted before everything else, new events included.

    The floor exists so a daily-turnover row is rewritten from the venue EVERY
    beat, but the fetch only guarantees they are FETCHED — the upsert loop
    still ran them in the existing partition, behind every new event. Measured
    2026-09-26 02:45Z, heavy v96: the beat fetched 4,813 new events (midterm
    county / turnout markets), processed 3,694 before the loop deadline, and
    so reached ZERO existing rows (`scan_verdict: frozen`). All 5 open
    `KXATPEXACTMATCH` rows kept the scheduled start as `resolution_date`, the 3
    closed on the start date stayed `resolved` while Kalshi listed them
    `active`, and `KXATPMATCH` / `KXRAIN` went unwritten for two beats.

    The floor is ~285 open events; the new events it displaces are still new
    next beat and go first then, so creation is delayed a beat, never lost.
    Relative order within each group is preserved.

    Tonight's spread, total and player events and the Grammy fields join
    the floor while any of their markets is still trading. Without priority,
    they arrive behind ~4,800 new history events, and the loop's deadline cut
    the new partition short on 20 of 24 beats in the ring. A settled event from
    those series keeps its place, so the floor-series' history does not ride
    along."""
    from app.services.kalshi_api import (
        _ALWAYS_FETCH_SERIES,
        _OPEN_DERIVATIVE_SERIES_TICKERS,
        _OPEN_GRAMMY_SERIES_TICKERS,
        event_series_ticker,
    )

    open_series = set(_OPEN_DERIVATIVE_SERIES_TICKERS) | set(_OPEN_GRAMMY_SERIES_TICKERS)

    def _is_floor(e) -> bool:
        series = event_series_ticker(e.event_ticker)
        if series in _ALWAYS_FETCH_SERIES:
            return True
        return (
            series in open_series
            and bool(e.markets)
            and not all_terminal(m.status for m in e.markets)
        )

    floor, rest = [], []
    for e in events:
        (floor if _is_floor(e) else rest).append(e)
    return floor + rest


def _alarm_on_series_discovery(series_discovery, stats: dict) -> list:
    """#2927 / gotcha #53: an empty discovery yield is a response shape, not an
    absence. Copy the receipt's headline into ``stats`` and page when a selected
    series came back with nothing.

    Asked PER SERIES (CERT-953) — a dead ``KXATPDOUBLES`` must not hide behind a
    live ``KXWTADOUBLES``, and a healthy series whose events the main scan
    already held must not alarm. Both are aggregate failures; ``returned`` is
    per series and is the venue's own answer for that ticker.

    Lives at module level, and not inline in ``_poll_kalshi_markets``, so the
    branch can be EXECUTED by a test. Inline it was reachable only by driving
    the whole task, and it sits inside the scan-report ``try/except`` — so any
    raise in here degraded a per-draw coverage outage into a one-line
    "scan report failed" warning. Returns the dead series it named.
    """
    _disc = series_discovery if isinstance(series_discovery, dict) else {}
    stats["discovery_source"] = _disc.get("source")
    stats["discovery_events_added"] = _disc.get("events_added")
    _dead = discovery_dead_series(_disc)
    stats["discovery_dead_series"] = _dead
    if _dead:
        # No type guard here on purpose: a mutation proved one unreachable.
        # `discovery_dead_series` only names tickers it read out of a Mapping,
        # so a non-empty `_dead` already means `series_results` is one — and
        # narrowing it to `dict` would silently drop the detail for any Mapping
        # that is not literally a dict, which is worse than the raise it was
        # meant to prevent.
        _results = _disc.get("series_results") or {}
        logger.error(
            "poll_kalshi series discovery: %d SELECTED SERIES RETURNED "
            "NOTHING — %s (source=%s). Each was chosen off a census "
            "that said it holds open events; the venue then handed back "
            "none. Treat as a per-draw coverage outage, not a quiet "
            "night. Detail: %s",
            len(_dead), ", ".join(_dead), _disc.get("source"),
            {t: _results.get(t) for t in _dead[:10]},
        )
    elif _disc.get("source") in ("failed", "unsummarizable"):
        logger.error(
            "poll_kalshi series discovery: stage did not resolve "
            "(source=%s, error=%s). The rescue list is the hand list "
            "alone this beat.",
            _disc.get("source"), _disc.get("error"),
        )
    return _dead


def _validate_exact_kalshi_game_event_ticker(event_ticker: str) -> None:
    """An exact, supported full-game winner event; no series, leg or pattern."""
    from app.utils.prediction_market_matching import feeds_win_prob_blend

    if (
        not isinstance(event_ticker, str)
        or not _re.fullmatch(r"KX[A-Z0-9]+-[A-Z0-9]+", event_ticker)
        or not _is_kalshi_game_ticker(event_ticker)
        or not feeds_win_prob_blend(event_ticker)
    ):
        raise ValueError("event_ticker must name one supported full-game winner event")


async def _fetch_exact_kalshi_game_event(service, event_ticker: str):
    """Fetch one provider contract and fail closed before any database writes."""
    import asyncio

    _validate_exact_kalshi_game_event_ticker(event_ticker)
    raw = await asyncio.wait_for(
        service.get_event(event_ticker, with_nested_markets=True), timeout=30.0
    )
    if (
        not isinstance(raw, dict)
        or raw.get("event_ticker") != event_ticker
        or not isinstance(raw.get("markets"), list)
        or not raw["markets"]
        or any(
            not isinstance(leg, dict)
            or leg.get("event_ticker") != event_ticker
            or not isinstance(leg.get("ticker"), str)
            or not leg["ticker"].startswith(event_ticker + "-")
            for leg in raw["markets"]
        )
    ):
        raise ValueError("Exact Kalshi event missing, empty or mismatched")
    event = service._parse_event(raw)
    if (
        event is None
        or event.event_ticker != event_ticker
        or len(event.markets) != len(raw["markets"])
    ):
        raise ValueError("Exact Kalshi event could not be fully parsed")
    return [event]


def _summarize_skipped_ages(
    timestamps: Iterable[Optional[datetime]],
    *,
    now: Optional[datetime] = None,
) -> dict[str, Optional[float] | int]:
    """Compute oldest age, median age, and >1d count in hours from in-memory timestamps."""
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)

    ages_h: list[float] = []
    never_written = 0
    for ts in timestamps:
        if ts is None:
            never_written += 1
            continue
        ts_utc = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)
        ages_h.append(max(0.0, (now_utc - ts_utc).total_seconds() / 3600.0))

    if not ages_h:
        return {
            "oldest_age_h": None,
            "median_age_h": None,
            "older_than_1d": 0,
            "never_written": never_written,
        }

    ages_h.sort()
    return {
        "oldest_age_h": round(ages_h[-1], 1),
        "median_age_h": round(statistics.median(ages_h), 1),
        "older_than_1d": sum(1 for age in ages_h if age > 24.0),
        "never_written": never_written,
    }


def _format_skipped_age_summary(summary: dict[str, Optional[float] | int]) -> str:
    oldest = summary.get("oldest_age_h")
    median = summary.get("median_age_h")
    gt_1d = int(summary.get("older_than_1d") or 0)
    never = int(summary.get("never_written") or 0)
    if oldest is None or median is None:
        base = "oldest=- median=- >1d=0"
    else:
        base = f"oldest={oldest:.1f}h median={median:.1f}h >1d={gt_1d}"
    if never > 0:
        return f"{base} never_written={never}"
    return base


def _warn_if_existing_events_skipped(
    skipped_count: int,
    *,
    total_known: int,
    reason: str,
    phase: str = "poll_kalshi",
    skipped_timestamps: Optional[Iterable[Optional[datetime]]] = None,
    now: Optional[datetime] = None,
) -> int:
    """Emit a loud warning when a Kalshi pass stops before reaching known events.

    Gotcha #53: "it returned" is not "it worked". A partial pass must report
    the exact count of known events left unreached, why, and their age spread.
    """
    if skipped_count > 0:
        wait_suffix = ""
        if skipped_timestamps is not None:
            wait_suffix = f" | unreached wait: {_format_skipped_age_summary(_summarize_skipped_ages(skipped_timestamps, now=now))}"
        logger.warning(
            "%s: stopped early — %d/%d known Kalshi event(s) skipped (%s)%s",
            phase,
            skipped_count,
            total_known,
            reason,
            wait_suffix,
        )
    return skipped_count


_KNOWN_OPTION_SYNC_MAX_EVENTS = 60
_KNOWN_OPTION_SYNC_DEADLINE_S = 30.0
_KNOWN_OPTION_SYNC_IMMINENT_DAYS = 35
_KNOWN_OPTION_SYNC_POOL_LIMIT = 500
_KNOWN_OPTION_SYNC_HISTORY_TTL_S = 30 * 86400
# Hash entries store only Unix timestamps per market id and expire via the 30d TTL at current pool sizes.
_KNOWN_OPTION_SYNC_CHECKED_AT_KEY = "bainluck:kalshi:option_sync_checked_at"


def _load_option_sync_checked_at(market_ids: list[int]) -> dict[int, float]:
    """Return last-checked Unix timestamp per pool market id from Redis."""
    if not market_ids:
        return {}
    try:
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client(socket_timeout=2.0, socket_connect_timeout=2.0)
        vals = rc.hmget(_KNOWN_OPTION_SYNC_CHECKED_AT_KEY, [str(mid) for mid in market_ids])
    except Exception:
        return {}
    out: dict[int, float] = {}
    for mid, raw_val in zip(market_ids, vals or ()):
        if raw_val is None:
            continue
        try:
            text_val = raw_val.decode() if isinstance(raw_val, bytes) else str(raw_val)
            out[mid] = float(text_val)
        except (TypeError, ValueError):
            continue
    return out


def _mark_option_sync_checked(
    market_ids: list[int],
    *,
    checked_at: Optional[datetime] = None,
) -> None:
    """Persist last-checked order timestamps so rotation visits the full pool (#15432)."""
    if not market_ids:
        return
    try:
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client(socket_timeout=2.0, socket_connect_timeout=2.0)
        if checked_at is not None:
            aware_ts = (
                checked_at
                if checked_at.tzinfo is not None
                else checked_at.replace(tzinfo=timezone.utc)
            )
            base_ts = aware_ts.timestamp()
        else:
            base_ts = time.time()
        mapping = {
            str(mid): f"{base_ts + idx * 1e-6:.6f}"
            for idx, mid in enumerate(market_ids)
        }
        pipe = rc.pipeline()
        pipe.hset(_KNOWN_OPTION_SYNC_CHECKED_AT_KEY, mapping=mapping)
        pipe.expire(_KNOWN_OPTION_SYNC_CHECKED_AT_KEY, _KNOWN_OPTION_SYNC_HISTORY_TTL_S)
        pipe.execute()
    except Exception as exc:
        logger.warning(
            "kalshi option_sync_checked stamp failed for %d event(s) (%s)",
            len(market_ids),
            type(exc).__name__,
        )


async def _sync_added_options_for_event(
    session,
    market_id: int,
    event_title: str,
    venue_markets,
    *,
    now: Optional[datetime] = None,
) -> dict[str, int]:
    """Insert newly listed Kalshi option rows onto an existing FuturesMarket (#15343).

    Additive only: pre-existing option rows are never updated, renamed, or
    re-ranked here so a single new option creates one row and touches no other.
    """
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.models import FuturesOddsSnapshot, FuturesOutcome
    from app.utils.odds_math import probability_to_american

    ts = now or datetime.now(timezone.utc)
    existing_tickers = {
        row[0]
        for row in (
            await session.execute(
                select(FuturesOutcome.external_id).where(
                    FuturesOutcome.market_id == market_id,
                    FuturesOutcome.external_id.isnot(None),
                )
            )
        ).fetchall()
        if row[0]
    }
    initial_existing = len(existing_tickers)
    counts = {
        "created": 0,
        "created_priced": 0,
        "created_unpriced": 0,
        "withdrawn_skipped": 0,
        "existing_unchanged": initial_existing,
    }
    if not venue_markets:
        return counts

    outcome_names = kalshi_outcome_names(event_title, venue_markets)
    offset = 0
    for market in venue_markets:
        ticker = getattr(market, "ticker", None)
        if not ticker or ticker in existing_tickers:
            continue
        if _is_withdrawn_leg(getattr(market, "status", None)):
            counts["withdrawn_skipped"] += 1
            continue

        offset += 1
        outcome_name = outcome_names.get(ticker) or getattr(market, "yes_sub_title", None) or ticker
        prob = _kalshi_yes_probability(
            market.yes_bid, market.yes_ask, market.last_price
        )
        graded_cols = graded_columns(market.status, market.result)
        settled_price = (
            settled_price_values(graded_cols["is_winner"])
            if graded_cols
            else {}
        )
        american = (
            probability_to_american(prob)
            if prob is not None and 0 < prob < 1
            else None
        )
        has_real_trading = (
            prob is not None
            and market.yes_bid is not None
            and market.yes_bid > 0
            and market.yes_ask is not None
            and (market.yes_ask - market.yes_bid) < 0.50
        )

        stmt = (
            pg_insert(FuturesOutcome)
            .values(
                market_id=market_id,
                external_id=ticker,
                name=outcome_name,
                current_probability=settled_price.get("current_probability", prob),
                current_american_odds=settled_price.get("current_american_odds", american),
                current_yes_bid=market.yes_bid,
                current_yes_ask=market.yes_ask,
                opening_probability=prob if has_real_trading else None,
                opening_american_odds=american if has_real_trading else None,
                opening_captured_at=ts if has_real_trading else None,
                opening_source="bid_ask_midpoint" if has_real_trading else None,
                rank=initial_existing + offset,
                is_winner=graded_cols.get("is_winner"),
                resolution_source=graded_cols.get("resolution_source"),
                volume_24h=getattr(market, "volume_24h_reading", None),
                volume_24h_at=(
                    func.now()
                    if getattr(market, "volume_24h_reading", None) is not None
                    else None
                ),
            )
            .on_conflict_do_nothing(index_elements=["market_id", "external_id"])
            .returning(FuturesOutcome.id)
        )
        inserted_id = (await session.execute(stmt)).scalar_one_or_none()
        if inserted_id is None:
            continue

        existing_tickers.add(ticker)
        counts["created"] += 1
        if prob is not None and not settled_price:
            counts["created_priced"] += 1
            await session.execute(
                pg_insert(FuturesOddsSnapshot).values(
                    outcome_id=inserted_id,
                    bookmaker="kalshi",
                    probability=prob,
                    american_odds=american,
                    yes_bid=market.yes_bid,
                    yes_ask=market.yes_ask,
                    last_price=market.last_price,
                    captured_at=ts,
                )
            )
        else:
            counts["created_unpriced"] += 1

    return counts


async def _sync_known_kalshi_event_options(
    service,
    *,
    already_processed_tickers: set[str] | frozenset[str] = frozenset(),
    deadline_s: float = _KNOWN_OPTION_SYNC_DEADLINE_S,
    max_events: int = _KNOWN_OPTION_SYNC_MAX_EVENTS,
    sleep_s: float = 0.1,
    now: Optional[datetime] = None,
) -> dict:
    """Re-read known live Kalshi futures events to pick up newly added options (#15343, #15432)."""
    import asyncio
    import time as _time

    started = _time.monotonic()
    sync_stats = {
        "pool_selected": 0,
        "eligible_events": 0,
        "events_checked": 0,
        "events_skipped": 0,
        "events_unreadable": 0,
        "options_created": 0,
        "options_created_priced": 0,
        "options_created_unpriced": 0,
        "deadline_hit": False,
        "skipped_oldest_age_h": None,
        "skipped_median_age_h": None,
        "skipped_older_than_1d": 0,
        "skipped_never_written": 0,
        "errors": [],
    }
    select_sql = text(
        f"""
        SELECT fm.id, fm.external_id, fm.name, fm.volume_updated_at
        FROM futures_markets fm
        WHERE fm.source = 'kalshi'
          AND fm.event_id IS NULL
          AND fm.external_id IS NOT NULL
          AND {LIVE_MARKET_SQL}
        ORDER BY
          CASE WHEN fm.resolution_date IS NOT NULL
                AND fm.resolution_date <= NOW() + make_interval(days => :imminent_days)
               THEN 0 ELSE 1 END,
          fm.volume_updated_at ASC NULLS FIRST,
          fm.id ASC
        LIMIT :pool_limit
        """
    )

    checked_ids: list[int] = []
    reached_ids: set[int] = set()
    eligible: list = []
    async with get_task_session(statement_timeout_ms=30_000, lock_timeout_ms=10_000) as session:
        rows = (
            await session.execute(
                select_sql,
                {
                    "imminent_days": _KNOWN_OPTION_SYNC_IMMINENT_DAYS,
                    "pool_limit": _KNOWN_OPTION_SYNC_POOL_LIMIT,
                },
            )
        ).fetchall()
        sync_stats["pool_selected"] = len(rows)
        unprocessed = [r for r in rows if r.external_id not in already_processed_tickers]
        checked_at_map = _load_option_sync_checked_at([r.id for r in unprocessed])
        eligible = [
            row
            for _, row in sorted(
                enumerate(unprocessed),
                key=lambda pair: (
                    0 if pair[1].id not in checked_at_map else 1,
                    checked_at_map.get(pair[1].id, 0.0),
                    pair[0],
                ),
            )
        ]
        sync_stats["eligible_events"] = len(eligible)

        for idx, row in enumerate(eligible):
            if idx >= max_events:
                break
            if _time.monotonic() - started >= deadline_s:
                sync_stats["deadline_hit"] = True
                break

            reached_ids.add(row.id)
            try:
                raw = await asyncio.wait_for(
                    service.get_event(row.external_id, with_nested_markets=True),
                    timeout=10.0,
                )
            except Exception as exc:  # noqa: BLE001
                checked_ids.append(row.id)
                sync_stats["events_unreadable"] += 1
                sync_stats["errors"].append(f"{row.external_id}: {str(exc)[:160]}")
                continue

            sync_stats["events_checked"] += 1
            checked_ids.append(row.id)
            if not isinstance(raw, dict):
                sync_stats["events_unreadable"] += 1
                continue

            event = service._parse_event(raw)
            if not event or not event.markets:
                continue

            try:
                res = await _sync_added_options_for_event(
                    session,
                    row.id,
                    event.title or row.name or "",
                    event.markets,
                )
                await session.commit()
            except Exception as exc:  # noqa: BLE001
                await session.rollback()
                sync_stats["errors"].append(f"{row.external_id}: {str(exc)[:160]}")
            else:
                sync_stats["options_created"] += res["created"]
                sync_stats["options_created_priced"] += res["created_priced"]
                sync_stats["options_created_unpriced"] += res["created_unpriced"]

            if sleep_s > 0:
                await asyncio.sleep(sleep_s)

    if now is not None:
        _mark_option_sync_checked(checked_ids, checked_at=now)
    else:
        _mark_option_sync_checked(checked_ids)
    skipped_rows = [r for r in eligible if r.id not in reached_ids]
    skipped = len(skipped_rows)
    skipped_timestamps = [getattr(r, "volume_updated_at", None) for r in skipped_rows]
    wait_summary = _summarize_skipped_ages(skipped_timestamps, now=now)
    sync_stats["events_skipped"] = skipped
    sync_stats["skipped_oldest_age_h"] = wait_summary["oldest_age_h"]
    sync_stats["skipped_median_age_h"] = wait_summary["median_age_h"]
    sync_stats["skipped_older_than_1d"] = wait_summary["older_than_1d"]
    sync_stats["skipped_never_written"] = wait_summary["never_written"]
    logger.info(
        "poll_kalshi_known_option_sync: pool=%d eligible=%d checked=%d skipped=%d "
        "options_created=%d (priced=%d unpriced=%d) | unreached wait: %s",
        sync_stats["pool_selected"],
        sync_stats["eligible_events"],
        sync_stats["events_checked"],
        skipped,
        sync_stats["options_created"],
        sync_stats["options_created_priced"],
        sync_stats["options_created_unpriced"],
        _format_skipped_age_summary(wait_summary),
    )
    if skipped > 0:
        _warn_if_existing_events_skipped(
            skipped,
            total_known=len(eligible),
            reason="deadline_hit" if sync_stats["deadline_hit"] else "budget_limit",
            phase="poll_kalshi_known_option_sync",
            skipped_timestamps=skipped_timestamps,
            now=now,
        )
    return sync_stats


async def _poll_kalshi_markets(event_ticker: Optional[str] = None):
    """Async implementation of Kalshi polling."""
    import asyncio
    import time

    from app.models import FuturesMarket, FuturesOutcome, FuturesOddsSnapshot
    from app.services.kalshi_api import KalshiAPIService
    from app.utils.odds_math import probability_to_american
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    import os

    if event_ticker is not None:
        _validate_exact_kalshi_game_event_ticker(event_ticker)

    # Check if Kalshi API key is configured
    if not os.getenv("KALSHI_API_KEY"):
        return {"status": "skipped", "reason": "KALSHI_API_KEY not configured"}

    # The whole event loop historically committed ONCE at the very end. When the
    # task ran long (the supplementary-fetch expansion in early June 2026 pushed
    # it past the 660s hard time_limit), Celery SIGKILLed it before that commit
    # and EVERY new market was lost — silently, because kalshi_ws + backfill keep
    # existing rows' updated_at fresh. Result: zero new Kalshi markets created for
    # 17 days. We now commit incrementally and stop cleanly before the hard limit,
    # so partial progress always persists and successive runs drain the backlog.
    _task_started = time.monotonic()
    _LOOP_DEADLINE_S = 480.0  # stop ingesting ~2min before soft_time_limit=600
    # #3192: the last moment a post-loop commence_time repair may START.
    #
    # This used to be `_LOOP_DEADLINE_S` as well, and one constant gating both
    # was the bug: `_task_started` is assigned once and `time.monotonic()` never
    # decreases, so tripping the ingest deadline closed the repair block
    # DETERMINISTICALLY — not usually, not probabilistically. Any beat that
    # reached 480s dropped every commence_time fix, at 14% of beats (7 of the
    # last 50 measured on 2026-09-06). Ingest kept writing rows dated by a ~14d
    # settlement backstop while the phase that re-dates them never ran, so open
    # tennis rows dated >10d out went UP across such a poll (425 -> 463) and a
    # WTA match played 2026-09-06 stayed filed as 2026-09-20.
    #
    # The ingest budget and the repair budget were never the same question. The
    # loop yields to the deadline because there is always more to ingest and the
    # next beat resumes from a cursor; the repairs are cheap, idempotent, and
    # have nothing to resume from except another beat that happens to come in
    # under budget. Starving them is the worse trade, and there was ~120s of
    # unused margin below `soft_time_limit=600` to pay for it.
    #
    # 540 leaves 60s to the soft limit and 120s to the 660s hard limit for the
    # last fix-up to finish. That is a TIGHTER worst case than it looks next to
    # the old 480, because the old gate was checked ONCE, before the first of
    # five sequential repairs, and never again: a beat entering the block at
    # 479s could legitimately start its fifth repair well past 540 with no check
    # at all. Every call site below now re-checks, so the interior gating is new
    # safety that did not exist before, and it is what makes raising the entry
    # bound the smaller half of this change rather than the risky one.
    _POST_LOOP_DEADLINE_S = 540.0
    # #995: the FETCH itself was uncapped and blew the 660s hard limit → SIGKILL
    # before the create loop → a month of zero market creation. Bound the fetch
    # to the first ~240s so the create/process loop (and its incremental commits)
    # always gets the remaining budget. Leaves ample margin under soft=600.
    _FETCH_DEADLINE_S = 240.0

    service = KalshiAPIService()
    stats = {
        "events_processed": 0,
        # #8586: existing rows the loop reached, counted directly — the floor
        # runs ahead of the new partition, so `processed - new` no longer is.
        "existing_events_processed": 0,
        "markets_processed": 0,
        "outcomes_updated": 0,
        "snapshots_created": 0,
        # #3518. Deliberately its OWN counter and not folded into
        # `outcomes_updated`: the steady state is a market whose book reads fine
        # and needs none of these, so a shared counter could never distinguish
        # "the placeholder write ran and found nothing to do" from "the
        # placeholder write is not reached at all". Its first non-zero read in
        # production is the honest proof this shipped.
        "unpriced_outcomes_recorded": 0,
        # #9173: legs the venue withdrew (#4356), neither priced nor created.
        "withdrawn_legs_skipped": 0,
        # #13916: new events with no offered leg, left uncreated until one opens.
        "events_with_nothing_offered_skipped": 0,
        "errors": [],
        "by_category": {},
        "crypto_skipped": 0,
        "total_api_events": 0,
    }

    # #995 attempt-4 (observability-first): a Redis phase marker records which
    # stage the poll is in. This task SIGKILLs before recording any metric
    # (no_data), so the ONLY way to locate the kill without heroku logs is a
    # marker that survives the kill — the next run reads the phase that was live
    # when the worker died. Ship this WITH the fix so even a miss is diagnosable.
    _PHASE_KEY = "bainluck:poll_kalshi:phase"
    if event_ticker is not None:
        _PHASE_KEY = f"bainluck:poll_kalshi:exact:{event_ticker}:phase"
    _PHASE_OWNER_KEY = _PHASE_KEY + ":owner"  # #1280 Item 3
    _phase_boot_id = ""
    try:
        from app.tasks.redis_state import (
            get_redis_client as _get_rc,
            get_worker_boot_id as _get_boot_id,
        )
        # #995 attempt-9: BOUND the phase-marker client. This setex runs INSIDE
        # the asyncio fetch loop (via progress_cb) — an unbounded sync client on
        # a hanging Redis freezes the event loop, so no wait_for/deadline could
        # ever fire (the residual sync block that survived attempts 5-8). Short
        # socket timeouts make a hung setex fail fast (swallowed below) instead of
        # owning the loop forever. A dropped marker is acceptable; a frozen poll
        # is not.
        _phase_rc = _get_rc(socket_timeout=2.0, socket_connect_timeout=2.0)
        _phase_boot_id = _get_boot_id()
    except Exception:
        _phase_rc = None

    def _mark_phase(phase: str):
        if _phase_rc is None:
            return
        try:
            elapsed = time.monotonic() - _task_started
            _phase_rc.setex(_PHASE_KEY, 7200, f"{phase}@{elapsed:.0f}s")
            # #1280 Item 3: stamp the marker's owning worker generation so the
            # watchdog can distinguish a live wedge (owner still alive → RED) from
            # a marker orphaned by a deploy/restart (owner gone → reconcile, no
            # false page). Same bounded client + best-effort as the marker itself.
            _phase_rc.setex(_PHASE_OWNER_KEY, 7200, _phase_boot_id)
        except Exception:
            pass

    try:
        _mark_phase("fetch")
        # Fetch ALL open Kalshi events (no category filter).
        # This captures sports (including Olympics subcategories like curling,
        # figure skating, etc.) + non-sports markets (politics, economics,
        # entertainment) as the site expands beyond sports.
        #
        # #995 attempt-5: attempt-4's phase marker proved the task SIGKILLs INSIDE
        # the fetch phase (`fetch@0s`) — the internal deadline (checked only
        # BETWEEN pages) can't interrupt a single hung HTTP call, and #125's
        # deadline never fired. asyncio.wait_for CANCELS a hung await, so the
        # whole fetch phase is hard-capped regardless of where it stalls; the
        # sub-phase progress marker names the exact page/endpoint in flight.
        _FETCH_WALL_S = 300.0  # > _FETCH_DEADLINE_S so a healthy fetch returns
                               # partial before the cancel fires.

        # #995 attempt-10: resumable main-scan cursor. With smaller pages the
        # deadline truncates the scan mid-listing; a resumable cursor makes
        # successive beats page THROUGH the full listing (drains the tail) and a
        # SIGKILL/wall loses nothing. Bounded client (socket_timeout) so the
        # save, which runs inside the async fetch, can never freeze the loop.
        _MAIN_CURSOR_KEY = "bainluck:kalshi:main_scan_cursor"
        _start_cursor = None
        if event_ticker is None and _phase_rc is not None:
            try:
                _c = _phase_rc.get(_MAIN_CURSOR_KEY)
                if _c:
                    _start_cursor = _c.decode() if isinstance(_c, bytes) else _c
            except Exception:
                _start_cursor = None

        def _save_main_cursor(cursor):
            if event_ticker is not None or _phase_rc is None:
                return
            try:
                if cursor:
                    _phase_rc.setex(_MAIN_CURSOR_KEY, 86400, str(cursor))
                else:
                    # listing exhausted → clear so the next run wraps to the head
                    _phase_rc.delete(_MAIN_CURSOR_KEY)
            except Exception:
                pass

        # #2927: the DISCOVERED half of the supplementary rescue list, cached
        # across beats. Same ownership split as the cursor above — the service
        # measures, the caller persists — so the fetch stays network-pure and the
        # TTL is a scheduling decision, made here.
        #
        # 3h, chosen against what the measurement actually is: a list of which
        # tennis series carry open events. That population turns over with the
        # tournament calendar, not with the match clock — the census run
        # 2026-09-04 would have been valid all day. Paying its ~20s every 2h beat
        # would buy nothing, and the failure it replaces was a hand list that had
        # been stale for months, so 3h of staleness is not the risk here.
        _DISCOVERY_KEY = "bainluck:kalshi:rescue_series:v1"
        _DISCOVERY_TTL_S = 10800
        _discovery_cache = None
        if event_ticker is None and _phase_rc is not None:
            try:
                _raw = _phase_rc.get(_DISCOVERY_KEY)
                if _raw:
                    _discovery_cache = json.loads(
                        _raw.decode() if isinstance(_raw, bytes) else _raw
                    )
            except Exception:
                # A stale or unreadable entry means re-measure, never fail.
                _discovery_cache = None

        def _save_discovery(payload):
            if event_ticker is not None or _phase_rc is None:
                return
            try:
                _phase_rc.setex(
                    _DISCOVERY_KEY, _DISCOVERY_TTL_S, json.dumps(payload)
                )
            except Exception:
                # Best-effort, like the main-scan cursor above: a Redis blip
                # means the next beat re-measures, never that the poll dies.
                pass

        # #1586/#1845: main-scan telemetry. Filled by the fetch, completed after
        # the upsert loop, persisted at the end. Read-only — it changes nothing
        # about how the scan behaves.
        _scan_tel: dict = {}
        _scan_started_at = datetime.now(timezone.utc).isoformat()

        try:
            if event_ticker is not None:
                events = await _fetch_exact_kalshi_game_event(service, event_ticker)
            else:
                events = await asyncio.wait_for(
                    service.get_all_events(
                        categories=None,
                        deadline=_task_started + _FETCH_DEADLINE_S,
                        progress_cb=_mark_phase,
                        start_cursor=_start_cursor,
                        save_cursor=_save_main_cursor,
                        telemetry=_scan_tel,
                        discovery_cache=_discovery_cache,
                        save_discovery=_save_discovery,
                    ),
                    timeout=_FETCH_WALL_S,
                )
        except asyncio.TimeoutError:
            _mark_phase("fetch_walltime_exceeded")
            logger.error(
                "poll_kalshi: fetch exceeded the %.0fs hard wall — cancelled. "
                "The phase marker names the hung call. Proceeding with 0 events "
                "this cycle; the next cycle resumes.", _FETCH_WALL_S,
            )
            events = []
            stats["fetch_walltime_exceeded"] = True
            # Queue 355 (#1845): a CANCELLED fetch left the telemetry's default
            # `max_pages` in place, so the report claimed a scan that stopped at
            # a page ceiling — a run that never finished, reported as one that
            # ran. Name it, so it is also excluded from the reconciliation check
            # rather than being mistaken for a broken counter.
            _scan_tel["stop_reason"] = "fetch_wall"
        stats["total_api_events"] = len(events)
        stats["fetch_deadline_hit"] = (
            time.monotonic() - _task_started >= _FETCH_DEADLINE_S
        )

        # #995 attempt-4: bound the LONGEST single uninterrupted DB op
        # (budget-guard-inner-op). poll_kalshi set NO timeouts, so the pre-loop
        # orphan-cleanup DELETE below could hang on a row lock held by the live
        # prediction-market poller (gotcha #6/#13 per-market commits) all the way
        # to the 660s hard wall → SIGKILL before any market is created. A
        # loop-boundary guard can't interrupt a hung statement; only a DB timeout
        # can. Mirrors kalshi_settled's fix. statement_timeout raises → caught by
        # the outer try → graceful return; the next run retries (orphan cleanup +
        # upserts are idempotent).
        #
        # 🔴 #4482 — THIS LINE USED TO SAY "SET (not SET LOCAL) persists across
        # the incremental commits on this one connection". True while it IS one
        # connection, and nothing made it one: `commit()` returns the connection
        # to the pool, and `pool_recycle=1800` / `pool_pre_ping` hand back a
        # fresh, unarmed one. This task's own budget is what that costs — 90 s
        # reverting to the resting 30 min and 20 s of lock wait to unbounded,
        # with no error and no log line. Armed on the connection instead.
        async with get_task_session(
            statement_timeout_ms=90_000, lock_timeout_ms=20_000
        ) as session:
            now = datetime.now(timezone.utc)

            if event_ticker is None:
                _mark_phase("orphan_cleanup")
                # One-time bulk cleanup: delete ALL orphan outcomes with NULL
                # external_id across all Kalshi markets.  These were created by
                # an older code path and can never match the upsert ON CONFLICT
                # (market_id, external_id) since NULL != NULL in SQL.
                orphan_sub = select(FuturesOutcome.id).where(
                    FuturesOutcome.external_id.is_(None),
                    FuturesOutcome.market_id.in_(
                        select(FuturesMarket.id).where(FuturesMarket.source == "kalshi")
                    ),
                )
                orphan_ids = (await session.execute(orphan_sub)).scalars().all()
                if orphan_ids:
                    logger.info(
                        "Bulk cleanup: deleting %d orphan outcomes with NULL external_id",
                        len(orphan_ids),
                    )
                    from app.services.futures_chart_cache import (
                        mark_futures_chart_cache_dirty,
                    )

                    await mark_futures_chart_cache_dirty(
                        session, orphan_ids, earliest_ts=None
                    )
                    await session.execute(
                        sa_delete(FuturesOddsSnapshot).where(
                            FuturesOddsSnapshot.outcome_id.in_(orphan_ids)
                        )
                    )
                    await session.execute(
                        sa_delete(FuturesOutcome).where(FuturesOutcome.id.in_(orphan_ids))
                    )
                    await session.commit()
                    logger.info("Bulk orphan cleanup complete")

            # Process-new-first ordering (#995). Kalshi's /events listing is
            # ordered by strike/expiry DESC — far-future events first, soonest-
            # resolving last — and the total (>28K) far exceeds our fetch window
            # (max_pages=50 ≈ 10K events) and the 480s processing deadline. New
            # event_tickers are almost always short-dated dailies rolled forward
            # each day, so they land at the TAIL of the fetched list and were
            # never reached before the deadline fired — CREATION froze for ~a
            # month (source='kalshi' had zero new rows 2026-06-09 → 2026-07-06,
            # confirmed against the live Kalshi API + prod DB). Reorder so any
            # event whose event_ticker is NOT already in the DB is upserted
            # FIRST; a deadline-truncated run then still creates every new market
            # it fetched.
            #
            # This comment used to end "Existing rows are only updates (kalshi_ws
            # + live poll keep them fresh anyway), so deferring them is safe."
            # That justification is FALSE and #2199 measured it: 900 of 907
            # tier-1 high-value futures were price-dark, some for 32 days,
            # because price capture rode on a bounded discovery scan rather than
            # on a channel that covers every existing row. The reordering is
            # still right — a truncated run must not lose CREATES — but it is
            # right on its own terms, and deferred updates are a real cost paid,
            # not a free lunch some other channel picks up.
            fetched_tickers = [e.event_ticker for e in events if e.event_ticker]
            existing_tickers: set = set()
            # #9543: when this poll last reached each existing row.
            last_polled: dict = {}
            # #9543: rows already resolved, for `_settled_rows_last`.
            resolved_tickers: set = set()
            if fetched_tickers and event_ticker is None:
                _rows = await session.execute(
                    text(
                        "SELECT external_id, volume_updated_at, status "
                        "FROM futures_markets "
                        "WHERE source='kalshi' AND external_id = ANY(:tks)"
                    ),
                    {"tks": fetched_tickers},
                )
                for _ext_id, _polled_at, _row_status in _rows:
                    existing_tickers.add(_ext_id)
                    last_polled[_ext_id] = _polled_at
                    if _row_status == "resolved":
                        resolved_tickers.add(_ext_id)
            new_events, existing_events = _partition_new_events_first(
                events, existing_tickers
            )
            existing_events = _least_recently_polled_first(
                existing_events, last_polled
            )
            existing_events = _prioritize_open_future_events(
                existing_events, now=now, resolved_tickers=resolved_tickers
            )
            events = _floor_series_first(new_events + existing_events)
            events = _settled_rows_last(events, resolved_tickers)
            stats["new_events_fetched"] = len(new_events)
            stats["existing_events_fetched"] = len(existing_events)
            if new_events:
                logger.info(
                    "poll_kalshi: process-new-first — %d NEW event_tickers "
                    "(of %d fetched) will be upserted before the deadline",
                    len(new_events), len(events),
                )

            _mark_phase("upsert_loop")
            processed_tickers: set[str] = set()
            for event in events:
                # #150: PER-EVENT budget check (it once ran only at the 200-event
                # commit boundaries). A slow cycle that processed < 200 events
                # never re-checked the deadline and ran into the soft
                # limit (ops r120: SoftTimeLimitExceeded @437.8s = the #38/#995
                # create-starvation signature). Commit what we have and exit
                # cleanly so a slow cycle degrades to PARTIAL progress, never to a
                # silent create-freeze. The resumable main-scan cursor (saved
                # during fetch) + process-new-first ordering make the re-run
                # idempotent.
                if time.monotonic() - _task_started > _LOOP_DEADLINE_S:
                    await session.commit()
                    stats["deadline_hit"] = True
                    logger.warning(
                        "poll_kalshi: per-event loop deadline after %d/%d events "
                        "(%.0fs) — committed partial progress, exiting cleanly",
                        stats["events_processed"], len(events),
                        time.monotonic() - _task_started,
                    )
                    break
                # #9460: this event's SAVEPOINT, opened at its first write.
                _event_sp = None
                try:
                    # Each Kalshi event can have multiple markets
                    # For multivariate events, we create one FuturesMarket per event
                    # with outcomes for each market within

                    if not event.markets:
                        continue

                    # #13916: every leg is listed but none is offered, so there
                    # is no option to show. The parent used to be written "open"
                    # here and every leg skipped below, which left a market page
                    # with nothing on it. The poll that first sees a leg open
                    # creates the market. A row we already hold keeps its status:
                    # an event offering nothing is no reason to call it open.
                    nothing_offered = _event_offers_nothing(event.markets)
                    if (
                        nothing_offered
                        and event_ticker is None
                        and event.event_ticker not in existing_tickers
                    ):
                        stats["events_with_nothing_offered_skipped"] += 1
                        continue

                    # Determine category and sport classification
                    category = _kalshi_category_to_internal(event.category)
                    # #5637: one cached read per UNMAPPED series, so a club
                    # whose name is a sport word ("AFC Wimbledon", "Racing
                    # Club") is sorted by the venue's tag instead of by the
                    # name rules. Mapped tickers make no call at all.
                    # #7012: the result form, not `_resolve_series_tag`'s bare
                    # tag, because the same cached response also carries the
                    # venue's SERIES category — which is the only signal that
                    # reaches `109341`, whose EVENT category (`Companies`) no
                    # mapper here models. One call, two answers, no extra spend.
                    series_meta = await _resolve_series_tag_result(
                        service, event.event_ticker
                    )
                    sport_category = _categorize_kalshi_market(
                        event.title,
                        event.category,
                        event.event_ticker,
                        series_tag=series_meta.tag,
                        series_category=series_meta.category,
                        # CERT-3089: `resolved=False` means the venue did not
                        # answer. Passing it is what stops one rate limit from
                        # minting a name-guessed sport that #1888 then protects
                        # forever.
                        series_evidence_unresolved=not series_meta.resolved,
                    )

                    # Skip crypto markets entirely — they consume DB space
                    # without providing value to users
                    if sport_category == "crypto" or category == "crypto":
                        stats["crypto_skipped"] += 1
                        continue
                    stats["by_category"][sport_category] = (
                        stats["by_category"].get(sport_category, 0) + 1
                    )

                    # For events with multiple markets (multivariate), create one FuturesMarket
                    # For single-market events, use the market directly
                    game_sport = _is_kalshi_game_ticker(event.event_ticker)

                    # CAL-P989 (#2660/#1818): `resolution_date` is max(close_time) —
                    # when trading actually stops — and the legal backstop
                    # max(expiration_time) is preserved in its own column. It used to
                    # be the other way round, which put 0 of 49 venue-finalized
                    # markets in the past and so hid every one of them from
                    # `past resolution_date`. Derivation + the measurement that chose
                    # the field: app/utils/kalshi_resolution_window.py.
                    # #8586: a single contest keeps the pad — Kalshi's estimate
                    # for a match is its START, not its end.
                    _window = derive_resolution_window(
                        event.markets,
                        single_contest=bool(game_sport)
                        or _is_dated_fixture_ticker(event.event_ticker),
                    )
                    resolution_date = _window.resolution_date
                    expiration_time = _window.expiration_time

                    if len(event.markets) == 1:
                        market = event.markets[0]
                        commence_time = _kalshi_commence_time(
                            [market],
                            is_game=bool(game_sport),
                            is_dated_fixture=_is_dated_fixture_ticker(
                                event.event_ticker
                            ),
                        )

                        # For game-level events, construct the best possible name
                        # from sub-titles (team names) since event title may be generic
                        # (e.g., "Professional Basketball Game" instead of "Celtics at Warriors")
                        if game_sport:
                            market_name = _build_game_market_name(
                                event_title=event.title,
                                event_ticker=event.event_ticker,
                                market_title=market.title,
                                yes_sub_title=market.yes_sub_title,
                                no_sub_title=market.no_sub_title,
                                sport_label=game_sport,
                            )
                        else:
                            market_name = event.title
                    else:
                        market_name = event.title
                        # Use the earliest start across the event's markets
                        commence_time = _kalshi_commence_time(
                            event.markets,
                            is_game=bool(game_sport),
                            is_dated_fixture=_is_dated_fixture_ticker(
                                event.event_ticker
                            ),
                        )

                    # Compute market tier for relevance ranking
                    from app.utils.market_label_normalization import compute_market_tier
                    from app.utils.futures_categorization import (
                        detect_league,
                        detect_season,
                        compute_canonical_market_key,
                        detect_market_type,
                        extract_olympic_discipline,
                        generate_category_tags,
                        is_game_prop,
                    )

                    # Check for game props BEFORE computing tier —
                    # game props must be tier 5, not inherit from category
                    if is_game_prop(market_name):
                        category = "game_prop"

                    market_tier = compute_market_tier(
                        market_name,
                        category,
                        sport_category=sport_category,
                    )
                    # Force tier 5 for game props regardless of name patterns
                    if category == "game_prop":
                        market_tier = 5

                    # Detect league and season for cross-source matching
                    league = detect_league(market_name, sport_category=sport_category)
                    # #3047: the season is read from `resolution_date` — when
                    # the question is decided — never from `expiration_time`,
                    # the legal backstop CAL-P989 moved into its own column.
                    # KXMLB-26 (World Series, closes 2026-11-01) and KXWNBA-26
                    # carry a 2028 backstop, so they keyed season 2028 and no
                    # other source's key could ever meet theirs.
                    season = detect_season(
                        market_name,
                        league,
                        resolution_date,
                    )
                    canon_category = detect_market_type(market_name)
                    if sport_category == "olympics":
                        discipline = extract_olympic_discipline(market_name)
                        if discipline:
                            canon_category = discipline
                    # #10776: a head-to-head match is not its sport's title race.
                    canon_category = (
                        _kalshi_match_market_type(event.event_ticker)
                        or canon_category
                    )
                    canonical_key = compute_canonical_market_key(
                        sport_category,
                        league,
                        canon_category,
                        season,
                    )

                    # Generate category tags
                    tags = generate_category_tags(
                        market_name,
                        sport_category,
                        league,
                        category,
                    )

                    # Always assign group_id for calibration, feed dedup, and
                    # category page grouping.
                    kalshi_group_id = f"kalshi:{event.event_ticker}"
                    if len(event.markets) > 1 or event.mutually_exclusive:
                        kalshi_group_type = "kalshi_event"
                    else:
                        kalshi_group_type = "kalshi_single"

                    # Build market_metadata with event-level context
                    kalshi_metadata: dict = {}
                    if event.event_ticker:
                        kalshi_metadata["kalshi_event_ticker"] = event.event_ticker
                    if event.title:
                        kalshi_metadata["event_title"] = event.title
                    # #3508: the tournament, as the venue names it. Rides the
                    # ordinary poll — `update_set` rewrites market_metadata every
                    # cycle, so open rows pick it up on the next pass and no
                    # backfill is needed. Absent stays absent: a card that cannot
                    # name its tournament prints nothing rather than a guess.
                    if event.competition:
                        kalshi_metadata["competition"] = event.competition
                    if len(event.markets) > 1:
                        kalshi_metadata["market_count"] = len(event.markets)
                    # #9383: a lone threshold leg keeps its stored name `Yes`
                    # (29 consumers key on it); the question's number rides
                    # here and the served-name sites print it instead.
                    _threshold = single_leg_threshold_label(event.markets)
                    if _threshold:
                        kalshi_metadata[THRESHOLD_LABEL_KEY] = _threshold

                    # Aggregate volume across all markets in this event
                    total_volume = sum(m.volume or 0 for m in event.markets) or None
                    total_volume_24h = (
                        sum(m.volume_24h or 0 for m in event.markets) or None
                    )
                    total_open_interest = (
                        sum(m.open_interest or 0 for m in event.markets) or None
                    )

                    # Derive market status from Kalshi API data.
                    # A market is "resolved" only when ALL sub-markets in the
                    # event are terminal. This unblocks backfill_winners which
                    # only processes status='resolved' rows.
                    #
                    # CAL-P049 ROOT CAUSE (#1818) — NAMED HERE because #1192
                    # diagnosed the same symptom as rotation starvation and
                    # shipped a de-starvation boost that could not have helped.
                    # This line read ``m.status in ("closed", "settled")``. A
                    # live probe of ~2,000 nested Kalshi markets on 2026-08-13
                    # (table in app/utils/kalshi_market_status.py) found that
                    # ``settled`` does not exist as a market status, and that
                    # ``finalized``/``determined`` — the ONLY two statuses that
                    # ever carry a ``result`` — were both absent from the tuple.
                    # Because this UPSERT rewrites ``status`` on EVERY poll, an
                    # all-``finalized`` event was forced back to 'open' every
                    # ~2h, overwriting whatever _backfill_from_settled_events
                    # had just repaired. So the population never converged: a
                    # REVERT LOOP, not starvation. The measurement that tells
                    # them apart is ``futures_markets.updated_at`` — all 159
                    # stuck golf/mma markets had been touched within 6 hours,
                    # which no starved scan can produce.
                    all_settled = all_terminal(m.status for m in event.markets)
                    market_status = "resolved" if all_settled else "open"

                    # Upsert the FuturesMarket
                    _editorial = _matches_editorial_recall(market_name)
                    upsert_values = {
                        "source": "kalshi",
                        "external_id": event.event_ticker,
                        "name": market_name,
                        "category": category,
                        "llm_sport_category": sport_category,
                        "market_tier": market_tier,
                        "mutually_exclusive": event.mutually_exclusive,
                        "commence_time": commence_time,
                        "resolution_date": resolution_date,
                        "expiration_time": expiration_time,
                        "status": market_status,
                        # LINKLOSS-02: the stamp is coupled to the status in the
                        # SAME statement. This upsert rewrites `status` on every
                        # poll and can flip a market back to 'open', so a stamp
                        # written anywhere else would survive the reopen and
                        # count an open market as one that left the population.
                        "settled_at": (
                            func.now() if market_status == "resolved" else None
                        ),
                        "category_tags": tags,
                        "group_id": kalshi_group_id,
                        "group_type": kalshi_group_type,
                        "group_position": 0,
                        "market_metadata": kalshi_metadata if kalshi_metadata else None,
                        "volume": total_volume,
                        "volume_24h": total_volume_24h,
                        "open_interest": total_open_interest,
                        "volume_updated_at": func.now(),
                        "is_editorial_recall": _editorial,
                    }
                    update_set = {
                        "name": market_name,
                        "category": category,
                        "market_tier": market_tier,
                        "status": market_status,
                        # Resolved keeps the FIRST observation (this poll runs
                        # every ~2h over the same settled rows); reopened clears
                        # it, because a market that is open again did not settle.
                        "settled_at": (
                            func.coalesce(FuturesMarket.settled_at, func.now())
                            if market_status == "resolved" else None
                        ),
                        "commence_time": commence_time,
                        "resolution_date": resolution_date,
                        "expiration_time": expiration_time,
                        "category_tags": tags,
                        "group_id": kalshi_group_id,
                        "group_type": kalshi_group_type,
                        "group_position": 0,
                        # #2222: a REPLACE, so any key this poll does not know
                        # about is deleted. Merge the venue-settled stamp back —
                        # without this the bound survives only for as long as
                        # this poll fails to reach the market, which is the very
                        # starvation #2199 exists to fix.
                        "market_metadata": preserve_venue_settled(
                            kalshi_metadata if kalshi_metadata else None,
                            FuturesMarket.market_metadata,
                        ),
                        "updated_at": func.now(),
                        "volume": total_volume,
                        "volume_24h": total_volume_24h,
                        "open_interest": total_open_interest,
                        "volume_updated_at": func.now(),
                        "is_editorial_recall": _editorial,
                    }
                    if nothing_offered:
                        update_set.pop("status")
                        update_set.pop("settled_at")
                    # A sport tag is written ONCE, by evidence, or not at all
                    # (#1888, Alex ruling 2026-08-15 — "honest-empty").
                    #
                    # This line used to read `update_set["llm_sport_category"] =
                    # sport_category` unconditionally, which made the tag MIGRATE:
                    # `_seasonal_sport_for_college_matchup()` answered from the
                    # current month, so an unmapped bare-matchup row created in
                    # July as "baseball" was re-stamped "football" on its next
                    # August poll, with no code change and no new information. The
                    # same market therefore held four different sports over a year.
                    # That is also why a repair backfill run against still-open
                    # rows is self-undoing: the poll simply re-guesses on top of it.
                    #
                    # The guesser now returns None, so this rail can no longer
                    # carry a guess — but the two fixes are deliberately
                    # independent. Overwrite-with-a-fresh-answer is wrong on its
                    # own terms whatever the answer's provenance, and a future
                    # classifier that reintroduces a clock (or any other
                    # non-evidence signal) must not be able to reopen the defect
                    # by editing one file.
                    #
                    # `nullif(..., "other")` is what keeps the door open in the
                    # one direction that should stay open: "other" IS the
                    # honest-empty landing state, not a tag, so real evidence
                    # arriving later — the ticker map growing a prefix, as it did
                    # for ITF — still upgrades the row. An existing REAL tag is
                    # never overwritten.
                    if sport_category and sport_category != "other":
                        update_set["llm_sport_category"] = func.coalesce(
                            func.nullif(FuturesMarket.llm_sport_category, "other"),
                            sport_category,
                        )
                    # Set league and canonical key
                    if league:
                        upsert_values["llm_league"] = league
                        update_set["llm_league"] = league
                    if canonical_key:
                        upsert_values["canonical_market_key"] = canonical_key
                        update_set["canonical_market_key"] = canonical_key

                    market_stmt = (
                        pg_insert(FuturesMarket)
                        .values(**upsert_values)
                        .on_conflict_do_update(
                            index_elements=["source", "external_id"],
                            set_=update_set,
                        )
                        .returning(FuturesMarket.id)
                    )

                    # #9460: every write this event makes runs inside its own
                    # SAVEPOINT. The per-event `except` below swallows a failure,
                    # and on Postgres a failed statement aborts the transaction:
                    # measured 9/28 20:51Z, one failed event made the other 6,253
                    # events of the beat raise at once. Nothing more was committed
                    # after that, and every existing market (processed after the
                    # new ones) went unrefreshed. Rolled back to here, a failed
                    # event costs only itself.
                    _event_sp = await session.begin_nested()
                    result = await session.execute(market_stmt)
                    futures_market_id = result.scalar_one()
                    stats["events_processed"] += 1
                    if event.event_ticker:
                        processed_tickers.add(event.event_ticker)
                    if event.event_ticker in existing_tickers:
                        stats["existing_events_processed"] += 1

                    # First pass: compute probabilities and names for all outcomes
                    outcome_data = []
                    # #3518: markets the venue listed but whose book we could not
                    # read THIS pass. They used to be dropped on the floor here;
                    # they are now carried to the placeholder write below.
                    unpriced_data = []
                    # #4316: named as a SET, so no two legs of this event can
                    # end up sharing one string. Per-market naming cannot see
                    # the collision it is creating.
                    outcome_names = kalshi_outcome_names(event.title, event.markets)
                    for market in event.markets:
                        outcome_name = outcome_names[market.ticker]

                        # #9173, #4356's rule on this path. `status="open"`
                        # filters EVENTS, not their nested legs, so a leg the
                        # venue withdrew arrives here beside its re-listing. It
                        # is neither priced nor born as a placeholder; it stays
                        # in `all_tickers` below, so a price we already hold
                        # for it is cleared by the null-out block (which still
                        # protects a graded row).
                        if _is_withdrawn_leg(market.status):
                            stats["withdrawn_legs_skipped"] += 1
                            continue

                        # Calculate probability from bid/ask midpoint or last price.
                        # The spread guard lives in _kalshi_yes_probability so it is
                        # unit-testable (Queue #182 capture-rule guard test).
                        prob = _kalshi_yes_probability(
                            market.yes_bid, market.yes_ask, market.last_price
                        )
                        if prob is None:
                            # Still don't fabricate a PRICE — but do record that the
                            # outcome EXISTS (#3518). Those are different claims, and
                            # conflating them is what stranded 240 linked markets with
                            # zero rows: the main scan reaches no existing event on any
                            # beat (scan-report verdict `frozen`, 24/24), and every
                            # other channel is UPDATE-only — `futures_price_refresh`
                            # says so in its own docstring, and the 2-minute poller
                            # looks up an outcome it cannot create. So a row skipped
                            # here is not retried later; it is skipped forever.
                            unpriced_data.append(
                                {"market": market, "outcome_name": outcome_name}
                            )
                            continue

                        american = (
                            probability_to_american(prob) if prob and prob > 0 else None
                        )

                        outcome_data.append(
                            {
                                "market": market,
                                "prob": prob,
                                "american": american,
                                "outcome_name": outcome_name,
                            }
                        )

                    # Null out stale outcomes: if an outcome exists in the DB but
                    # Kalshi returns no pricing (bid/ask/last all NULL), its probability
                    # is stale from a previous poll. Clear it to prevent phantom data
                    # (e.g., Game 2's 1H total pricing showing on Game 3's page).
                    #
                    # BUT never wipe a RESOLVED/closed outcome: a settled Kalshi market
                    # stops returning bid/ask (gotcha #33: it also stays status='open'
                    # in our DB) and aged-out markets return empty pricing (gotcha #35),
                    # so without this guard every settled market's final price gets
                    # nulled on re-poll — corrupting resolved state and masking the
                    # #898 backlog metric (gotcha #21: never clear resolved data). An
                    # outcome with is_winner set OR a captured closing line
                    # (calibration_probability) is past resolution — preserve its price.
                    priced_tickers = {od["market"].ticker for od in outcome_data}
                    all_tickers = {m.ticker for m in event.markets}
                    ask_ceilings = {
                        row["market"].ticker: row["market"].yes_ask
                        for row in unpriced_data
                        if row["market"].yes_bid == 0
                        and not all_terminal([row["market"].status])
                    }
                    unpriced_tickers = all_tickers - priced_tickers - ask_ceilings.keys()
                    if unpriced_tickers:
                        await session.execute(
                            sa_update(FuturesOutcome)
                            .where(
                                FuturesOutcome.market_id == futures_market_id,
                                FuturesOutcome.external_id.in_(list(unpriced_tickers)),
                                FuturesOutcome.is_winner.is_(None),
                                FuturesOutcome.calibration_probability.is_(None),
                            )
                            .values(
                                current_probability=None,
                                current_american_odds=None,
                                current_yes_bid=None,
                                current_yes_ask=None,
                                last_updated=func.now(),
                                # #2024. A price GOING AWAY is a price change,
                                # and the only one this write can make.
                                price_changed_at=price_changed_at_value(
                                    FuturesOutcome.current_probability,
                                    FuturesOutcome.price_changed_at,
                                    None,
                                ),
                            )
                        )

                    # Sort by probability descending to compute ranks (1 = highest)
                    outcome_data.sort(key=lambda x: x["prob"], reverse=True)

                    # Second pass: upsert outcomes with correct probability-based ranks
                    for rank, od in enumerate(outcome_data, 1):
                        market = od["market"]
                        prob = od["prob"]
                        american = od["american"]
                        outcome_name = od["outcome_name"]
                        stats["markets_processed"] += 1

                        # Only set opening_probability when there's real trading
                        # activity. A wide bid-ask spread or zero volume means the
                        # price is a placeholder, not a real market signal.
                        has_real_trading = (
                            market.yes_bid is not None
                            and market.yes_bid > 0
                            and market.yes_ask is not None
                            and (market.yes_ask - market.yes_bid) < 0.50
                        )
                        opening_prob = prob if has_real_trading else None
                        opening_american = american if has_real_trading else None
                        opening_at = now if has_real_trading else None

                        # Forward capture: set is_winner when Kalshi has
                        # settlement data, so we don't rely on backfill.
                        #
                        # CAL-P1004 (#1852 forward half). This read used to be
                        # `if market.result is not None: is_winner = result == "yes"`,
                        # and `result` is `""` on every ACTIVE market — so an empty
                        # string is not None, `"" == "yes"` is False, and this line
                        # stamped a LOSS the venue never declared onto the top
                        # authority rung (`api_settlement`, which
                        # `resolution_authority.is_downgrade` then protects from any
                        # later correction). CAL-P053 shipped `gradeable_winner` for
                        # exactly this and `backfill_winners` adopted it in August;
                        # this call site never did, so the forward leak stayed open
                        # while the backward repair drained behind it.
                        #
                        # MEASURED against the venue 2026-09-04 (public Kalshi
                        # `/markets?tickers=…`, 120 legs our DB graded
                        # `is_winner=false / api_settlement` on tier<=2 OPEN markets):
                        # 111 `status=active result=""` — still trading, never graded;
                        # 8 `status=finalized result="yes"` — the venue says they WON;
                        # 0 real losses. Not one of the 120 was a true loss.
                        #
                        # Three-state on purpose: an unanswered venue yields an
                        # EMPTY mapping, so a poll can never erase a grade a real
                        # settlement already established.
                        graded_cols = graded_columns(market.status, market.result)

                        # #5246 / CERT-2641. FOUND BY THE WIDENED CENSUS, not by
                        # the block, and it is the biggest of the three: this is
                        # the 2-hourly poll, the bulk writer of Kalshi outcome
                        # rows. It grades through `graded_columns` — so the
                        # literal `api_settlement` never appears here and the
                        # old census could not see it — and in the SAME
                        # statement writes `current_probability = prob`, the
                        # last price the poll derived. For a leg the venue has
                        # just resolved that price is not merely stale: Kalshi
                        # stops quoting a `finalized` market, so it is the final
                        # ghost of a live quote, frozen onto a settled row.
                        # When the venue has answered, the price IS the answer.
                        settled_price = (
                            settled_price_values(graded_cols["is_winner"])
                            if graded_cols
                            else {}
                        )

                        # Upsert outcome
                        update_set: dict = {
                            "name": outcome_name,
                            "current_probability": prob,
                            "current_american_odds": american,
                            "current_yes_bid": market.yes_bid,
                            "current_yes_ask": market.yes_ask,
                            "rank": rank,
                            "probability_change_24h": prob
                            - FuturesOutcome.current_probability,
                            "rank_change_24h": FuturesOutcome.rank - rank,
                            "last_updated": func.now(),
                            # #2024. `last_updated` still records that the poll
                            # RAN — `routes/playoffs.py` gates liveness on it.
                            # This records that the price MOVED.
                            "price_changed_at": price_changed_at_value(
                                FuturesOutcome.current_probability,
                                FuturesOutcome.price_changed_at,
                                prob,
                            ),
                        }
                        # #8265 — THIS POLL ADVANCES `last_updated` ON EVERY LEG IT
                        # SEES, SO IT MUST TAKE THE VOLUME READING IN THE SAME
                        # UPDATE. The consumer
                        # (`futures_unsupported_price.venue_reports_no_recent_trading`)
                        # trusts a zero only if `volume_24h_at >= last_updated`.
                        # Before this, the hourly price refresh wrote the reading
                        # and this poll then re-touched the row without one, which
                        # left every zero stale until the next refresh. Production
                        # 2026-10-03: the 2027 US Open men's board, all 25 legs
                        # `volume_24h_fp '0.00'`, read 14:07Z volume against a
                        # 15:07Z touch, so #8265's arm withheld nothing and Mensik's
                        # 9/30 print headed Discover at 47%.
                        #
                        # Same shape as `futures_price_refresh._write_prices`.
                        # OMITTED, NEVER NULLED, when the venue gave no readable
                        # figure, so a real reading is never erased. Both stamps
                        # are `func.now()`, which makes the consumer's `>=` exact.
                        if market.volume_24h_reading is not None:
                            update_set["volume_24h"] = market.volume_24h_reading
                            update_set["volume_24h_at"] = func.now()
                        update_set.update(graded_cols)
                        if settled_price:
                            # The price columns are REPLACED, not added to: the
                            # dict above already set `current_probability` to
                            # the live quote. `price_changed_at` is recomputed
                            # against the terminal value through the one
                            # maintained copy of the #2024 predicate, so a leg
                            # already sitting at settlement is graded without
                            # being advertised as freshly moved.
                            update_set.update(settled_price)
                            update_set["price_changed_at"] = price_changed_at_value(
                                FuturesOutcome.current_probability,
                                FuturesOutcome.price_changed_at,
                                settled_price["current_probability"],
                            )
                        # Backfill opening_probability if it was NULL (market had
                        # no trading on first capture) and now has real trading
                        if has_real_trading:
                            update_set["opening_probability"] = func.coalesce(
                                FuturesOutcome.opening_probability, prob
                            )
                            update_set["opening_american_odds"] = func.coalesce(
                                FuturesOutcome.opening_american_odds, american
                            )
                            update_set["opening_captured_at"] = func.coalesce(
                                FuturesOutcome.opening_captured_at, now
                            )
                            update_set["opening_source"] = func.coalesce(
                                FuturesOutcome.opening_source, "bid_ask_midpoint"
                            )

                        outcome_stmt = (
                            pg_insert(FuturesOutcome)
                            .values(
                                market_id=futures_market_id,
                                external_id=market.ticker,
                                name=outcome_name,
                                # #5246 / CERT-2641, and the INSERT arm needs it
                                # for CAL-P1004R's own reason: this is the bulk
                                # CREATOR of outcome rows, so a leg already
                                # settled the first time the poll sees it would
                                # otherwise be BORN holding a live quote.
                                # `opening_probability` below is deliberately
                                # left on `prob` — that is calibration truth
                                # (gotcha #144) and settlement does not move it.
                                current_probability=settled_price.get(
                                    "current_probability", prob
                                ),
                                current_american_odds=settled_price.get(
                                    "current_american_odds", american
                                ),
                                current_yes_bid=market.yes_bid,
                                current_yes_ask=market.yes_ask,
                                opening_probability=opening_prob,
                                opening_american_odds=opening_american,
                                opening_captured_at=opening_at,
                                # #5401, and the same defect CAL-P1004R found one
                                # column over: the CONFLICT arm records the basis
                                # (`update_set["opening_source"]`, a few lines
                                # above) and the INSERT arm did not. So a leg
                                # whose opening was captured on the poller's FIRST
                                # sighting — the common case for a 150-runner golf
                                # field, where most legs are seen once and never
                                # re-polled while tradeable — was born carrying a
                                # real opening price and NO record of where it came
                                # from, indistinguishable from the untagged
                                # historical rows that predate this column.
                                #
                                # The conditional mirrors `opening_prob` exactly:
                                # the basis is written when, and only when, an
                                # opening is written. Same value the conflict arm
                                # uses, because it is the same measurement.
                                opening_source=(
                                    "bid_ask_midpoint" if has_real_trading else None
                                ),
                                rank=rank,
                                # CAL-P1004R (CERT-948, extended to this site).
                                # `graded_cols` reached only `update_set`, so the
                                # conflict arm was fixed and the INSERT arm was
                                # not — and this is the file's bulk CREATOR of
                                # outcome rows. Naming no `is_winner` means the
                                # column's `server_default false`, so every leg
                                # the poll saw for the FIRST time was born a
                                # declared loss, including one already
                                # `finalized`/`yes` at the venue. Explicit pair:
                                # the grade when Kalshi answered, SQL NULL when
                                # it has not.
                                is_winner=graded_cols.get("is_winner"),
                                resolution_source=graded_cols.get(
                                    "resolution_source"
                                ),
                                # #8265, the INSERT arm of the reading above. A
                                # row born here gets `last_updated` from the
                                # column's `server_default now()`, the same
                                # transaction timestamp, so the pair is fresh at
                                # birth. NULL/NULL when the venue gave no figure
                                # means "never asked", which fails open.
                                volume_24h=market.volume_24h_reading,
                                volume_24h_at=(
                                    func.now()
                                    if market.volume_24h_reading is not None
                                    else None
                                ),
                            )
                            .on_conflict_do_update(
                                index_elements=["market_id", "external_id"],
                                set_=update_set,
                            )
                            .returning(FuturesOutcome.id)
                        )

                        result = await session.execute(outcome_stmt)
                        outcome_id = result.scalar_one()
                        stats["outcomes_updated"] += 1

                        # #14528: Do not insert pre-settlement ``prob`` snapshots for an
                        # already-settled/graded leg (``settled_price`` set), otherwise every
                        # 2h poll re-injects stale ``last_price`` points on finalized losing
                        # legs (e.g. Grammy ``KXGRAMMY-BCCA69``) and inflates field normalization.
                        if not settled_price:
                            # Create snapshot with Kalshi-specific data
                            snapshot_stmt = pg_insert(FuturesOddsSnapshot).values(
                                outcome_id=outcome_id,
                                bookmaker="kalshi",
                                probability=prob,
                                american_odds=american,
                                yes_bid=market.yes_bid,
                                yes_ask=market.yes_ask,
                                last_price=market.last_price,
                                captured_at=now,
                            )
                            await session.execute(snapshot_stmt)
                            stats["snapshots_created"] += 1

                    # Third pass (#3518): record that the UNPRICED outcomes exist.
                    #
                    # An outcome row with `current_probability = NULL` is already a
                    # first-class state in this file — the null-out block above
                    # writes exactly that whenever a previously-priced market goes
                    # quiet. This writes the same state at BIRTH instead of only on
                    # the way down, so "the venue lists this leg" stops depending on
                    # whether its book happened to be readable the one time we
                    # looked.
                    #
                    # `on_conflict_do_nothing` and NOT `do_update`: if the row
                    # already exists, its price is the null-out block's business
                    # (which correctly protects a settled/graded row from being
                    # wiped, gotcha #21). This write must only ever ADD.
                    #
                    # `is_winner=None` is explicit and load-bearing. The column is
                    # `boolean NULL DEFAULT false`, so an INSERT that merely OMITS it
                    # stores an affirmative graded LOSS — the CAL-P1004R defect the
                    # priced INSERT above was repaired for. A placeholder is the
                    # least-graded row in the system; it must be born UNKNOWN.
                    #
                    # Ranks continue after the priced ones so an unpriced leg never
                    # outranks a priced one on a page that sorts by rank.
                    if unpriced_data:
                        _rank_base = len(outcome_data)
                        for _offset, _ud in enumerate(unpriced_data, 1):
                            await session.execute(
                                pg_insert(FuturesOutcome)
                                .values(
                                    market_id=futures_market_id,
                                    external_id=_ud["market"].ticker,
                                    name=_ud["outcome_name"],
                                    current_probability=None,
                                    current_american_odds=None,
                                    current_yes_bid=0 if _ud["market"].ticker in ask_ceilings else None,
                                    current_yes_ask=ask_ceilings.get(_ud["market"].ticker),
                                    rank=_rank_base + _offset,
                                    is_winner=None,
                                    resolution_source=None,
                                )
                                .on_conflict_do_nothing(
                                    index_elements=["market_id", "external_id"]
                                )
                            )
                        stats["unpriced_outcomes_recorded"] += len(unpriced_data)
                    await record_kalshi_ask_ceilings(
                        session, futures_market_id, ask_ceilings, observed_at=now
                    )

                    # #6598. The three passes above each numbered their OWN
                    # population: the priced upsert ranked `outcome_data` 1..N,
                    # the null-out block withdrew prices from legs it never
                    # renumbered, and this placeholder pass continues from
                    # `len(outcome_data)` but writes `on_conflict_do_nothing`,
                    # so an already-present unpriced leg keeps whatever number
                    # an older, differently-sized field gave it. Re-derive
                    # across the market's whole field, after all three, which is
                    # also the only place the "an unpriced leg never outranks a
                    # priced one" intent stated just above becomes true for the
                    # legs this pass did not insert.
                    _reranked = (
                        await session.execute(
                            rerank_market_field_stmt(futures_market_id)
                        )
                    ).rowcount
                    if _reranked:
                        stats["ranks_rederived"] = (
                            stats.get("ranks_rederived", 0) + _reranked
                        )
                    await _event_sp.commit()
                    # #10732: releasing the SAVEPOINT releases no row lock. The
                    # outer transaction kept every row this event wrote locked
                    # until the next 200-event commit, so the NEXT event's series
                    # metadata call (a venue round trip) ran with them held, and
                    # the live socket's price UPDATE on those rows waited out its
                    # lock budget and rolled back (reproduced on real Postgres,
                    # CATALOG-ROOT-ACCEPTANCE-91688). Commit here, after the
                    # event's market, outcomes, snapshots and whole-field rerank
                    # are all written, so the event lands as one unit and holds
                    # nothing across the next provider call. Inside the try on
                    # purpose: a soft limit here is the handler below, and a
                    # failed COMMIT is this event's SQL failure — rolled back,
                    # reported in `errors`, never replayed. `events_processed`
                    # counted the ATTEMPT above and is no proof of this commit.
                    await session.commit()

                except SoftTimeLimitExceeded:
                    # #150: the soft limit fired DURING this event's processing.
                    # The per-event `except` tuple below does NOT catch it (it's
                    # not an HTTP/SQL error), so uncommitted upserts since the last
                    # commit would roll back — the #38/#995 create-starvation
                    # mechanism. Commit the partial batch and exit cleanly; the
                    # hard limit (660s) still has 60s of headroom for this commit.
                    stats["soft_limit_hit"] = True
                    try:
                        await session.commit()
                    except Exception:
                        pass
                    logger.warning(
                        "poll_kalshi: SoftTimeLimitExceeded mid-loop after %d events "
                        "— committed partial progress and exiting",
                        stats["events_processed"],
                    )
                    break
                except (httpx.HTTPError, ValueError, KeyError, SQLAlchemyError) as e:
                    await _recover_event_savepoint(
                        session, _event_sp, sql_failed=isinstance(e, SQLAlchemyError)
                    )
                    # #9460: the list rides the task result; a SQLAlchemy message
                    # carries the whole statement and its params, so bound it.
                    stats["errors"].append(f"{event.event_ticker}: {str(e)[:300]}")
                    if len(stats["errors"]) <= _LOGGED_EVENT_ERRORS:
                        # These were never logged, so a beat could lose 6,253
                        # events without saying one word about why (#9460).
                        logger.warning(
                            "poll_kalshi: event %s failed (%s): %s",
                            event.event_ticker, type(e).__name__, str(e)[:300],
                        )
                    # #10732: the failed event's tail, resolved before the next
                    # event's provider call like a healthy one. A non-SQL failure
                    # RELEASED its savepoint and keeps what it wrote (#9460), and
                    # those rows stay locked until committed; after a SQL failure
                    # the rollback left nothing, so this commit is empty. Outside
                    # the per-event try on purpose: if THIS commit fails the
                    # session is not trusted for another event, so it ends the
                    # beat through the top-level error and the session's own
                    # rollback. A soft limit here keeps the handler above's stop.
                    try:
                        await session.commit()
                    except SoftTimeLimitExceeded:
                        stats["soft_limit_hit"] = True
                        try:
                            await session.commit()
                        except Exception:
                            pass
                        logger.warning(
                            "poll_kalshi: SoftTimeLimitExceeded mid-loop after %d "
                            "events — committed partial progress and exiting",
                            stats["events_processed"],
                        )
                        break
                    continue

                # #150's second deadline read. Every event now commits as it
                # finishes (#10732), so there is no batch left to commit here;
                # this only stops the loop before the next event's provider call.
                if time.monotonic() - _task_started > _LOOP_DEADLINE_S:
                    stats["deadline_hit"] = True
                    logger.warning(
                        "poll_kalshi: loop deadline reached after %d/%d events "
                        "(%.0fs) — progress committed, exiting cleanly",
                        stats["events_processed"], len(events),
                        time.monotonic() - _task_started,
                    )
                    break

            await session.commit()
            if event_ticker is None:
                _unreached_existing_events = [
                    ev
                    for ev in existing_events
                    if ev.event_ticker not in processed_tickers
                ]
                _unreached_existing = max(
                    0, len(existing_events) - int(stats.get("existing_events_processed") or 0)
                )
                _unreached_timestamps = [
                    last_polled.get(ev.event_ticker)
                    for ev in _unreached_existing_events
                ]
                _unreached_wait = _summarize_skipped_ages(_unreached_timestamps, now=now)
                _unreached_open_future_events = [
                    ev
                    for ev in _unreached_existing_events
                    if _is_open_future_or_recent_close_event(
                        ev, now=now, resolved_tickers=resolved_tickers
                    )
                ]
                _unreached_open_future = len(_unreached_open_future_events)
                _unreached_open_future_wait = _summarize_skipped_ages(
                    [last_polled.get(ev.event_ticker) for ev in _unreached_open_future_events],
                    now=now,
                )
                _est_full_pass_h = _estimate_full_pass_hours(
                    len(existing_events),
                    int(stats.get("existing_events_processed") or 0),
                )
                stats["unreached_existing"] = _unreached_existing
                stats["unreached_open_future"] = _unreached_open_future
                stats["unreached_open_future_oldest_age_h"] = _unreached_open_future_wait[
                    "oldest_age_h"
                ]
                stats["estimated_full_pass_hours"] = _est_full_pass_h
                stats["unreached_oldest_age_h"] = _unreached_wait["oldest_age_h"]
                stats["unreached_median_age_h"] = _unreached_wait["median_age_h"]
                stats["unreached_older_than_1d"] = _unreached_wait["older_than_1d"]
                stats["unreached_never_written"] = _unreached_wait["never_written"]
                if _unreached_existing > 0:
                    _skip_reason = (
                        "soft_limit_hit"
                        if stats.get("soft_limit_hit")
                        else "loop_deadline_hit"
                        if stats.get("deadline_hit")
                        else "unreached_tail"
                    )
                    _warn_if_existing_events_skipped(
                        _unreached_existing,
                        total_known=len(existing_events),
                        reason=_skip_reason,
                        phase="poll_kalshi",
                        skipped_timestamps=_unreached_timestamps,
                        now=now,
                    )

        if event_ticker is not None:
            stats["event_ticker"] = event_ticker
            stats["selection"] = "exact_event"
            # With the broad preload skipped, no claim of new/existing status.
            stats.pop("new_events_fetched", None)
            stats.pop("existing_events_fetched", None)
            _mark_phase("exact_done")
            return stats

        # #1586/#1845: complete and persist the main-scan report.
        #
        # This is the half no existing counter captures. The upsert loop
        # processes NEW event tickers FIRST (#995's creation fix) and breaks
        # on a per-event deadline. That ordering is right for creation, and
        # by construction it starves UPDATES: every event the deadline cuts
        # off sits in the EXISTING tail — which is exactly the population
        # that renders on the site and goes stale (KXMLBPLAYOFFS-26 last
        # updated 2026-07-24). `unreached_existing` is the number that
        # confirms or refutes that reading, per beat.
        # #3192: bound BEFORE the try that assigns it. The post-loop block below
        # rewrites this report's ring entry, and everything in here is
        # best-effort by design (its own `except` only warns) — so without this
        # line a failure anywhere above leaves `_report` unbound and the later
        # reference raises UnboundLocalError inside the beat's own telemetry,
        # turning a warned-about instrument failure into a real one.
        _report = None
        try:
            from app.utils.kalshi_scan_report import (
                KalshiScanReport,
                save_scan_report,
            )
            # `discovery_dead_series` is imported at module scope — the alarm
            # that calls it lives there too (`_alarm_on_series_discovery`).
            from app.utils.kalshi_series_selection import (
                summarize_discovery_receipt,
            )

            _n_new = int(stats.get("new_events_fetched") or 0)
            _n_existing = int(stats.get("existing_events_fetched") or 0)
            _processed = int(stats.get("events_processed") or 0)
            _total = _n_new + _n_existing
            _reached_existing = int(stats.get("existing_events_processed") or 0)
            _report = KalshiScanReport(
                started_at=_scan_started_at,
                finished_at=datetime.now(timezone.utc).isoformat(),
                resumed=bool(_scan_tel.get("resumed")),
                start_cursor_fp=_scan_tel.get("start_cursor_fp"),
                end_cursor_fp=_scan_tel.get("end_cursor_fp"),
                wrapped=bool(_scan_tel.get("wrapped")),
                stop_reason=_scan_tel.get("stop_reason") or "not_run",
                pages_fetched=int(_scan_tel.get("pages_fetched") or 0),
                pages_skipped=int(_scan_tel.get("pages_skipped") or 0),
                skip_reasons=dict(_scan_tel.get("skip_reasons") or {}),
                events_fetched=int(_scan_tel.get("events_fetched") or 0),
                main_scan_events=int(_scan_tel.get("main_scan_events") or 0),
                supplementary_events=int(
                    _scan_tel.get("supplementary_events") or 0
                ),
                events_new=_n_new,
                events_existing=_n_existing,
                events_processed=_processed,
                events_unreached=max(0, _total - _processed),
                unreached_existing=max(0, _n_existing - _reached_existing),
                unreached_open_future=int(stats.get("unreached_open_future") or 0),
                unreached_open_future_oldest_age_h=stats.get(
                    "unreached_open_future_oldest_age_h"
                ),
                estimated_full_pass_hours=stats.get("estimated_full_pass_hours"),
                loop_deadline_hit=bool(stats.get("deadline_hit")),
                # #2214: the fetch has computed these all along and nobody
                # carried them across. They are the counters that distinguish
                # "the loop ran out of time" (loop_deadline_hit) from "the loop
                # finished and had nothing to do" — the actual disease.
                events_without_markets=int(
                    _scan_tel.get("events_without_markets") or 0
                ),
                market_backfill_candidates=int(
                    _scan_tel.get("market_backfill_candidates") or 0
                ),
                # #3190: carried in the same commit that computes it. The
                # surviving candidate count drops by two thirds this beat, and a
                # report that shows only the drop cannot say whether that is the
                # relief we shipped or the inventory going dark.
                market_backfill_dead_candidates=int(
                    _scan_tel.get("market_backfill_dead_candidates") or 0
                ),
                market_backfill_stripped_candidates=int(
                    _scan_tel.get("market_backfill_stripped_candidates") or 0
                ),
                market_backfill_skipped_past_deadline=bool(
                    _scan_tel.get("market_backfill_skipped_past_deadline")
                ),
                market_backfill_filled=int(
                    _scan_tel.get("market_backfill_filled") or 0
                ),
                # Nullable ON PURPOSE: `or 0` here would turn "worked the whole
                # list" into "was cut off at candidate zero", which is the
                # loudest possible reading of the healthiest possible beat.
                market_backfill_truncated_after=(
                    None
                    if _scan_tel.get("market_backfill_truncated_after") is None
                    else int(_scan_tel["market_backfill_truncated_after"])
                ),
                # #3149: what the series-batched shape cost, and whether it
                # served every candidate it asked the venue for. Carried here
                # in the same commit that computes them — the omission this
                # module records three times over is not repeated a fourth.
                market_backfill_series_worked=int(
                    _scan_tel.get("market_backfill_series_worked") or 0
                ),
                market_backfill_requests=int(
                    _scan_tel.get("market_backfill_requests") or 0
                ),
                market_backfill_unmatched=int(
                    _scan_tel.get("market_backfill_unmatched") or 0
                ),
                # #2927: the discovery receipt, carried to the artifact. Same
                # omission as the market_backfill_* block above and the same
                # fix — the fetch measured it, nobody copied it, so it reached
                # no reader. Bounded here because the ring keeps 48 of these.
                series_discovery=summarize_discovery_receipt(
                    _scan_tel.get("series_discovery")
                ),
                duration_s=round(time.monotonic() - _task_started, 1),
            )
            save_scan_report(_report)
            stats["scan_verdict"] = _report.verdict()
            _recon = _report.reconciliation()
            stats["scan_reconciles"] = bool(_recon["ok"])
            _est_pass_str = (
                "unknown"
                if _report.estimated_full_pass_hours is None
                else f"{_report.estimated_full_pass_hours:.1f}"
            )
            logger.info(
                "poll_kalshi scan report: verdict=%s stop=%s pages=%d "
                "wrapped=%s cursor %s->%s processed=%d/%d "
                "unreached_existing=%d unreached_open_future=%d est_full_pass_h=%s | unreached wait: %s",
                _report.verdict(), _report.stop_reason,
                _report.pages_fetched, _report.wrapped,
                _report.start_cursor_fp, _report.end_cursor_fp,
                _processed, _total, _report.unreached_existing,
                _report.unreached_open_future or 0, _est_pass_str,
                _format_skipped_age_summary(
                    {
                        "oldest_age_h": stats.get("unreached_oldest_age_h"),
                        "median_age_h": stats.get("unreached_median_age_h"),
                        "older_than_1d": stats.get("unreached_older_than_1d", 0),
                        "never_written": stats.get("unreached_never_written", 0),
                    }
                ),
            )
            # Queue 355 (#1845): loud when the instrument disagrees with itself.
            # The whole failure mode was a legible verdict printed above numbers
            # that could not both be true, with nothing anywhere saying so.
            if not _recon["ok"]:
                logger.error(
                    "poll_kalshi scan report: ARITHMETIC DOES NOT CLOSE — "
                    "new+existing=%d (delta %+d), main+supp=%d (delta %+d), "
                    "events_fetched=%d. Verdict forced to instrument_broken; "
                    "do not read a mechanism off this beat.",
                    _recon["new_plus_existing"],
                    _recon["new_plus_existing_delta"],
                    _recon["main_plus_supplementary"],
                    _recon["main_plus_supplementary_delta"],
                    _recon["events_fetched"],
                )
            # #2927: the per-draw alarm. Module-level so a test can execute the
            # branch — see `_alarm_on_series_discovery`. Asked of the PERSISTED
            # receipt, which is what a reader gets.
            _alarm_on_series_discovery(_report.series_discovery, stats)
        except Exception as exc:
            logger.warning("poll_kalshi: scan report failed: %s", exc)

        # #15343: additive option sync for known live events the main scan skipped.
        _sync_remaining = _POST_LOOP_DEADLINE_S - (time.monotonic() - _task_started)
        if _sync_remaining > 5.0:
            try:
                _mark_phase("known_option_sync")
                stats["known_option_sync"] = await _sync_known_kalshi_event_options(
                    service,
                    already_processed_tickers=processed_tickers,
                    deadline_s=min(_KNOWN_OPTION_SYNC_DEADLINE_S, _sync_remaining - 5.0),
                )
            except Exception as exc:
                logger.warning("poll_kalshi: known option sync failed: %s", exc)
                stats["known_option_sync"] = {"error": str(exc)[:200]}
        else:
            stats["known_option_sync"] = {"skipped_for_post_loop_deadline": True}
            logger.warning(
                "poll_kalshi: skipped known-event option sync (remaining post-loop budget %.1fs)",
                _sync_remaining,
            )

        # Post-commit: fix commence_time for golf and hockey markets.
        # Kalshi sets commence_time = market close_time (resolution date), but
        # calibration and feed need the actual event start date.
        # #995 attempt-4: these open their OWN sessions (no statement_timeout)
        # and run AFTER the create commit — deadline-guard them so a slow fix-up
        # can't push the task into the 660s wall. New markets are already
        # persisted; a skipped fix-up resumes next run.
        # The order is load-bearing and is the order of this table:
        #   * #1088's round-leader fix is deliberately separate from the
        #     tournament-start fix above it (it targets OPEN round markets).
        #   * #3403's tennis fix is the same class as golf/hockey — an OPEN
        #     tennis match market's close_time is a ~14-day settlement backstop,
        #     so its date is two weeks out until it settles.
        #   * #3544's refinement is LAST on purpose: the market now holds the
        #     venue's published hour but the page renders the EVENT, so it must
        #     read markets that are already on their honest hour.
        # Being last is also what makes the two tail entries the first casualties
        # of a tight beat, which is why `post_loop_fixups_skipped` records names
        # in order rather than a count.
        # NAMES ONLY, never function references. Each fix-up below is called
        # DIRECTLY and by name, and it has to stay that way: #3403's and #3544's
        # wiring guards prove they are reached by AST-scanning this function for
        # a call to each one, which is what catches "the repair is defined and
        # nothing invokes it". Folding these five into a table of callables and
        # looping `await _fix_fn()` passes every test of this function's
        # BEHAVIOUR while making all four of those guards blind — the calls
        # disappear from the AST and only `_fix_fn` remains. This tuple is the
        # skip list for the never-entered case and nothing more.
        _POST_LOOP_FIXUP_KEYS = (
            "golf_commence_fixed",
            "golf_round_dates_fixed",
            "hockey_commence_fixed",
            "tennis_commence_fixed",
            "stand_in_event_starts_refined",
        )
        _post_loop_ran: dict = {}
        _post_loop_skipped: list = []
        _post_loop_failed: list = []
        _post_loop_dry_run: dict = {}
        # #3956: fix-up name -> per-tier breakdown of that mode's count.
        _post_loop_ran_detail: dict = {}
        _post_loop_dry_run_detail: dict = {}
        # #3984: fix-up name -> exception class -> rows it could not evaluate.
        # A fix-up that RAN and dropped rows; a name lands here only when it
        # dropped at least one, so absence is zero (the maps above prove the
        # run happened).
        _post_loop_row_errors: dict = {}

        def _no_post_loop_budget(_key: str) -> bool:
            """True when `_key` must be skipped, recording it as a casualty."""
            if time.monotonic() - _task_started >= _POST_LOOP_DEADLINE_S:
                _post_loop_skipped.append(_key)
                return True
            return False

        # Post-commit: fix commence_time for golf, hockey and tennis markets.
        # Kalshi sets commence_time = market close_time (resolution date), but
        # calibration and feed need the actual event start date.
        # #995 attempt-4: these open their OWN sessions (no statement_timeout)
        # and run AFTER the create commit — deadline-guard them so a slow fix-up
        # can't push the task into the 660s wall. New markets are already
        # persisted; a skipped fix-up resumes next run.
        # #3192: the guard is `_POST_LOOP_DEADLINE_S`, not the ingest deadline,
        # and it is re-checked before EVERY call rather than once at the top.
        if time.monotonic() - _task_started < _POST_LOOP_DEADLINE_S:
            _mark_phase("post_loop")
            # Each block re-checks the budget and names itself when it is out of
            # it, so the receipt lists EVERY casualty rather than only the first.
            if not _no_post_loop_budget("golf_commence_fixed"):
                try:
                    # #3952: this repair alone is behind Queue #189's
                    # verify-before-enable kill switch, and its `fixed += 1` is
                    # OUTSIDE the write branch, so in dry-run it returns a
                    # rehearsal total. Read the switch HERE and pass it in,
                    # rather than letting the repair read Redis and the receipt
                    # read it a second time: two reads can disagree, and a
                    # receipt naming a mode the repair did not run in is the
                    # same bug one level up. The count is routed by mode below.
                    golf_dry_run = not _golf_commence_fix_enabled()
                    # #3956: the per-tier breakdown of the markets the count
                    # covers. Queue #189 cannot be decided from the count alone
                    # — "3,287 would move" is only actionable next to "and N of
                    # them are a 4.5-day guess". It went to logger.info, and
                    # `heroku logs` is EPERM from the agent sandbox (notice 7),
                    # so in practice the number did not exist for the operator
                    # who has to make the call.
                    golf_detail: dict[str, int] = {}
                    # #3984: rows the repair could not evaluate. Not a mode
                    # split like the detail above — this is not a breakdown OF
                    # the count, it is a separate population counted in neither
                    # the count nor the tiers, so there is no other-mode number
                    # for a reader to misread it against.
                    golf_unevaluable: dict[str, int] = {}
                    golf_fixed = await _fix_golf_commence_times(
                        dry_run=golf_dry_run,
                        detail=golf_detail,
                        unevaluable=golf_unevaluable,
                    )
                    if golf_unevaluable:
                        _post_loop_row_errors["golf_commence_fixed"] = golf_unevaluable
                    stats["golf_commence_fixed"] = golf_fixed
                    stats["golf_commence_dry_run"] = golf_dry_run
                    # A dry run repaired NOTHING, and `post_loop_fixups_ran` is
                    # documented as "rows it repaired" — so it gets the 0 (which
                    # still says the repair RAN, unlike an absent key) and the
                    # rehearsal total goes to the field that names the mode.
                    # The detail follows the count into the SAME mode's map, so
                    # a breakdown can never be read against the other mode's
                    # number (#3952's lesson, one field along).
                    if golf_dry_run:
                        _post_loop_ran["golf_commence_fixed"] = 0
                        _post_loop_dry_run["golf_commence_fixed"] = golf_fixed
                        _post_loop_dry_run_detail["golf_commence_fixed"] = golf_detail
                    else:
                        _post_loop_ran["golf_commence_fixed"] = golf_fixed
                        _post_loop_ran_detail["golf_commence_fixed"] = golf_detail
                except Exception as e:
                    logger.warning("Golf commence_time fix failed: %s", e)
                    stats["golf_commence_fixed"] = 0
                    _post_loop_failed.append("golf_commence_fixed")

            # #1088: per-round dates for round-leader/round-top markets (separate
            # from the tournament-start fix above; OPEN markets only).
            if not _no_post_loop_budget("golf_round_dates_fixed"):
                try:
                    golf_round_fixed = await _fix_golf_round_leader_dates()
                    stats["golf_round_dates_fixed"] = golf_round_fixed
                    _post_loop_ran["golf_round_dates_fixed"] = golf_round_fixed
                except Exception as e:
                    logger.warning("Golf round-leader date fix failed: %s", e)
                    stats["golf_round_dates_fixed"] = 0
                    _post_loop_failed.append("golf_round_dates_fixed")

            if not _no_post_loop_budget("hockey_commence_fixed"):
                try:
                    hockey_fixed = await _fix_hockey_commence_times()
                    stats["hockey_commence_fixed"] = hockey_fixed
                    _post_loop_ran["hockey_commence_fixed"] = hockey_fixed
                except Exception as e:
                    logger.warning("Hockey commence_time fix failed: %s", e)
                    stats["hockey_commence_fixed"] = 0
                    _post_loop_failed.append("hockey_commence_fixed")

            # #3403: same class as the golf/hockey fix-ups above — an OPEN
            # tennis match market's close_time is a ~14-day settlement
            # backstop, so its date is two weeks out until it settles.
            if not _no_post_loop_budget("tennis_commence_fixed"):
                try:
                    tennis_fixed = await _fix_tennis_commence_times()
                    stats["tennis_commence_fixed"] = tennis_fixed
                    _post_loop_ran["tennis_commence_fixed"] = tennis_fixed
                except Exception as e:
                    logger.warning("Tennis commence_time fix failed: %s", e)
                    stats["tennis_commence_fixed"] = 0
                    _post_loop_failed.append("tennis_commence_fixed")

            # #3544: the market now holds the venue's published hour, but the
            # page renders the EVENT. Ordered AFTER the tennis fix-up on
            # purpose — it must read markets already on their honest hour.
            if not _no_post_loop_budget("stand_in_event_starts_refined"):
                try:
                    starts_refined = await _refine_stand_in_event_starts()
                    stats["stand_in_event_starts_refined"] = starts_refined
                    _post_loop_ran["stand_in_event_starts_refined"] = starts_refined
                except Exception as e:
                    logger.warning("Stand-in event start refinement failed: %s", e)
                    stats["stand_in_event_starts_refined"] = 0
                    _post_loop_failed.append("stand_in_event_starts_refined")
        else:
            stats["post_loop_skipped_deadline"] = True
            _post_loop_skipped = list(_POST_LOOP_FIXUP_KEYS)

        # #3192: carry the phase's outcome onto the receipt. The report was
        # saved above for durability (it must survive a SIGKILL taken during
        # exactly the phase that just ran), so this is an in-place head rewrite
        # and NOT a second `save_scan_report` — that one ends in `lpush` and
        # would put two ring entries in for one beat, halving every per-beat
        # rate a reader computes off the history.
        if _report is not None:
            try:
                from app.utils.kalshi_scan_report import update_scan_report_head

                _report.post_loop_skipped_deadline = bool(
                    stats.get("post_loop_skipped_deadline")
                )
                _report.post_loop_fixups_ran = dict(_post_loop_ran)
                _report.post_loop_fixups_skipped = list(_post_loop_skipped)
                _report.post_loop_fixups_failed = list(_post_loop_failed)
                _report.post_loop_fixups_dry_run = dict(_post_loop_dry_run)
                _report.post_loop_fixups_ran_detail = dict(_post_loop_ran_detail)
                _report.post_loop_fixups_dry_run_detail = dict(
                    _post_loop_dry_run_detail
                )
                _report.post_loop_fixups_row_errors = dict(_post_loop_row_errors)
                update_scan_report_head(_report)
            except Exception as exc:
                logger.warning(
                    "poll_kalshi: post-loop receipt update failed: %s", exc
                )

        _mark_phase("done")

    except Exception as e:
        stats["errors"].append(f"Top-level error: {str(e)}")

    finally:
        await service.close()

    # Zero-events heartbeat: alert if we fetched events but processed none
    if stats.get("events_processed", 0) == 0 and stats.get("total_api_events", 0) > 0:
        logger.critical(
            "Kalshi poll processed 0/%d events — ingestion may be broken",
            stats["total_api_events"],
        )
        sentry_sdk.capture_message(
            f"Kalshi ingestion failure: 0/{stats['total_api_events']} events processed",
            level="error",
        )

    logger.info(
        "Kalshi poll: %d API events → %d processed, %d markets, %d outcomes, %d snapshots, %d crypto skipped, %d errors | by_category: %s",
        stats["total_api_events"],
        stats["events_processed"],
        stats["markets_processed"],
        stats["outcomes_updated"],
        stats["snapshots_created"],
        stats["crypto_skipped"],
        len(stats["errors"]),
        stats["by_category"],
    )
    return stats


def _golf_commence_fix_enabled() -> bool:
    """Runtime kill switch for the golf commence_time fix (Queue #189).

    Default OFF. The fix moves commence_time off Kalshi's close date and NULLs the
    affected calibration_probability rows; the Tier-3 heuristic alone can rewrite
    ~every resolved golf market (~1.7K markets / ~15.5K cal_prob outcomes), so it
    must NOT blind-enable on deploy. It stays in dry-run until an operator sets
    ``golf_commence_fix:enabled=1`` in Redis (gotcha #21, verify-before-enable).
    """
    try:
        from app.tasks.redis_state import get_redis_client

        val = get_redis_client().get("golf_commence_fix:enabled")
        if isinstance(val, bytes):
            val = val.decode()
        return val == "1"
    except Exception:
        return False


async def _fix_golf_commence_times(
    dry_run: bool | None = None,
    detail: dict[str, int] | None = None,
    unevaluable: dict[str, int] | None = None,
) -> int:
    """Fix commence_time on Kalshi golf markets using DataGolf DB data.

    ``detail``, when passed, is an OUT parameter: it is cleared and filled with
    the per-tier breakdown of the markets counted in the return value, so a
    caller can publish "how many of these are DataGolf truth vs a 4.5-day
    guess" (#3956). It is opt-in rather than part of the return type because
    the other two callers (`backfill_winners`, the admin endpoint) want only the
    count, and widening the return would churn them for nothing.

    ``unevaluable`` is the same kind of out-param, counting the ROWS this pass
    could not evaluate, keyed by exception class name (#3984). It is a separate
    dict rather than a key in ``detail`` precisely so the invariant below keeps
    holding: a skipped row has no tier and is counted in neither the breakdown
    nor the return value.

    The invariant worth keeping: ``sum(detail.values()) == <return value>``.
    The breakdown describes the markets this repair reports, never the wider
    set it merely considered.

    Kalshi sets commence_time = market close_time (= resolution date, typically
    Sunday evening). For calibration, we need commence_time to be the eve of
    Round 1 so the closing line captures pre-tournament prices.

    Three-tier lookup (all DB-only, no API calls in the hot path):
      1. DataGolf DB markets — DataGolf polling stores correct commence_time
         from the schedule's start_date. Cross-reference via normalized
         tournament name.
      2. DataGolf live schedule — covers current-season tournaments (API call
         but cached in-process for 1 hour by _get_golf_schedule).
      3. Heuristic fallback — close_time - 4.5 days (approximate).

    #13985: the name is the same every year, so tiers 1 and 2 only date a market from
    the year its own stored date falls in (`pick_edition`). A market whose tournament
    they know from other years only is left alone.
    """
    from datetime import timedelta

    from app.routes.golf import _normalize_tournament

    # Verify-before-enable gate (Queue #189, gotcha #21). An explicit dry_run arg
    # (admin endpoint) always wins; otherwise the Redis flag decides, defaulting to
    # DRY-RUN so a deploy never blind-rewrites commence_times / resets cal_probs.
    if dry_run is None:
        dry_run = not _golf_commence_fix_enabled()

    # ── Tier 1: Build lookup from DataGolf markets already in the DB ────────
    # DataGolf markets have correct commence_time set from the schedule's
    # start_date (see datagolf.py lines 135-140). We only need "win" markets
    # (one per tournament and year) to avoid duplicates.
    dg_starts_by_key: dict[str, list[tuple[datetime, datetime]]] = {}

    async with get_task_session() as session:
        # Bind the LIKE pattern — a literal ':win' inside text() is parsed as a
        # bind parameter (asyncpg :param gotcha), which raised "value required for
        # bind parameter 'win'" on every call, so this fix had NEVER run (#189).
        dg_result = await session.execute(
            text(
                "SELECT name, commence_time FROM futures_markets "
                "WHERE source = 'datagolf' AND llm_sport_category = 'golf' "
                "AND commence_time IS NOT NULL AND external_id LIKE :win_suffix"
            ),
            {"win_suffix": "%:win"},
        )
        for row in dg_result.fetchall():
            key = _normalize_tournament(row.name)
            if key != "other" and row.commence_time:
                dg_starts_by_key.setdefault(key, []).append(
                    (row.commence_time, row.commence_time)
                )

    logger.info(
        "Golf commence_time fix: %d DataGolf tournament keys loaded from DB",
        len(dg_starts_by_key),
    )

    # ── Tier 2: DataGolf live schedule (current season, cached) ─────────────
    try:
        from app.routes.golf import _get_golf_schedule

        schedule = await _get_golf_schedule()
    except Exception:
        schedule = None

    schedule_by_key: dict[str, str] = {}
    if schedule:
        for s in schedule:
            if s.get("key") and s.get("start_date"):
                schedule_by_key[s["key"]] = s["start_date"]

    # ── Fix Kalshi golf markets ─────────────────────────────────────────────
    async with get_task_session() as session:
        result = await session.execute(text("""
                SELECT id, name, commence_time
                FROM futures_markets
                WHERE source = 'kalshi'
                  AND llm_sport_category = 'golf'
                  AND commence_time IS NOT NULL
                  AND status = 'resolved'
            """))
        markets = result.fetchall()
        logger.info(
            "Golf commence_time fix: %d resolved Kalshi golf markets, "
            "%d DataGolf DB keys, schedule=%s",
            len(markets),
            len(dg_starts_by_key),
            "available" if schedule else "UNAVAILABLE",
        )

        fixed = 0
        fixed_ids = []
        sample: list[tuple] = []  # bounded dry-run evidence: (id, name, old, new)
        # Two breakdowns, and the difference between them is the whole point of
        # #3956. `source_counts` counts every market a tier was RESOLVED for —
        # which is all of them, since the query requires a non-NULL
        # commence_time and Tier 3 therefore always catches (all but the ones left
        # alone because only another year is known, #13985). `fixed_source_counts`
        # counts only the markets that then cross the >1h threshold and are
        # actually reported as fixed.
        #
        # They differ (3,393 vs 3,287 on 2026-09-08), and only the second one
        # answers the operator question Queue #189 turns on: "of the markets this
        # would touch, how many get DataGolf truth and how many get a 4.5-day
        # guess?" Publishing the first beside the reported count would be a tier
        # split that silently describes 106 markets the repair leaves alone —
        # and those are the ones already within an hour of correct, i.e. skewed
        # toward Tier 1, so it would UNDER-state the heuristic share and make
        # enabling look safer than it is. That is the same over-claiming shape
        # #3952 removed from the count itself.
        source_counts = {"datagolf_db": 0, "schedule": 0, "heuristic": 0}
        fixed_source_counts = {"datagolf_db": 0, "schedule": 0, "heuristic": 0}
        # #3984: rows this pass could not evaluate, by exception class name.
        row_errors: dict[str, int] = {}
        error_sample: list[tuple] = []
        for m in markets:
            # #3984: resolve and judge ONE market inside a guard (gotcha #42 —
            # one bad item must never wipe a pass). This loop runs over ~3,400
            # rows, and before the guard the first one that raised propagated
            # out of the function, so the caller filed the whole repair into
            # `post_loop_fixups_failed`: one bad row cost 3,287 good ones.
            #
            # The guard wraps the RESOLUTION and the threshold decision only.
            # The UPDATE below stays outside it deliberately: a failed write
            # poisons the transaction, so every later row would fail too and
            # the final commit could not succeed — swallowing that per-row
            # would turn one real fault into a receipt reporting a tidy handful
            # of skips. A computation fault is per-row; a DB fault is not.
            try:
                target_dt = None
                tier: str | None = None

                # Normalize this Kalshi market's name to a tournament key
                tourn_key = _normalize_tournament(m.name, schedule)

                # Tier 1: DataGolf DB commence_time (most accurate — actual
                # tournament start date stored during polling).
                dg_ct = pick_edition(
                    dg_starts_by_key.get(tourn_key, ()), m.commence_time
                )
                other_year = dg_ct is None and tourn_key in dg_starts_by_key
                if dg_ct is not None:
                    # DataGolf commence_time is midnight UTC on Round 1.
                    # Back up 18h to the eve of Round 1 (same convention
                    # as the old schedule path).
                    target_dt = dg_ct - timedelta(hours=18)
                    tier = "datagolf_db"
                    source_counts[tier] += 1

                # Tier 2: DataGolf live schedule (current season)
                if (
                    target_dt is None
                    and tourn_key != "other"
                    and tourn_key in schedule_by_key
                ):
                    try:
                        # #3984: `_as_utc` is what makes this arithmetic safe,
                        # and it is here — at the parse — rather than at the
                        # comparison below, because this is where the naive
                        # value is created and where the semantic decision
                        # lives: a bare date from the schedule means midnight
                        # UTC, exactly what the offset form spells out.
                        #
                        # It is load-bearing, not belt-and-braces. The string
                        # comes from `_get_golf_schedule` in `routes/golf.py`,
                        # which emits `f"{t.start_date}T00:00:00+00:00"` — an
                        # offset suffix produced in ANOTHER module that this
                        # module's arithmetic silently depends on. Drop the
                        # suffix there and `fromisoformat` returns a naive
                        # datetime, while `futures_markets.commence_time` is
                        # `DateTime(timezone=True)` and therefore aware. The
                        # `>1h` comparison then raises TypeError — and it is
                        # OUTSIDE this `except`, so this `except` never sees it.
                        start = _as_utc(
                            datetime.fromisoformat(schedule_by_key[tourn_key])
                        )
                        if pick_edition([(start, start)], m.commence_time):
                            target_dt = start - timedelta(hours=18)
                            tier = "schedule"
                            source_counts[tier] += 1
                        else:
                            other_year = True
                    except (ValueError, TypeError):
                        # Unparseable schedule date: leave `target_dt` None and
                        # fall through to Tier 3's heuristic, which is the whole
                        # point of having a tier below this one. Deliberately
                        # not counted as a row error — the market IS evaluated,
                        # just on a lower tier, and the receipt already says so
                        # by counting it under `heuristic`.
                        pass

                if target_dt is None and other_year:
                    continue

                # Tier 3: Heuristic fallback — close_time - 4.5 days
                if target_dt is None and m.commence_time:
                    target_dt = m.commence_time - timedelta(days=4, hours=12)
                    tier = "heuristic"
                    source_counts[tier] += 1

                needs_fix = bool(
                    target_dt
                    and m.commence_time
                    and abs((m.commence_time - target_dt).total_seconds()) > 3600
                )
            except Exception as exc:
                # Counted by class, because the class IS the diagnosis: a
                # TypeError here means the tz contract above has drifted.
                cls = type(exc).__name__
                row_errors[cls] = row_errors.get(cls, 0) + 1
                if len(error_sample) < 10:
                    error_sample.append((m.id, cls, str(exc)[:120]))
                continue

            if needs_fix:
                if not dry_run:
                    await session.execute(
                        text(
                            "UPDATE futures_markets SET commence_time = :start WHERE id = :id"
                        ),
                        {"start": target_dt, "id": m.id},
                    )
                fixed += 1
                fixed_ids.append(m.id)
                if tier:
                    fixed_source_counts[tier] += 1
                if len(sample) < 20:
                    sample.append((m.id, m.name, m.commence_time, target_dt))

        if row_errors:
            # WARNING, not info: the pass completed, but it completed over a
            # smaller population than it was asked to, and the receipt field is
            # a count — the sample is the only place the actual rows are named.
            logger.warning(
                "Golf commence_time fix skipped %d/%d markets it could not "
                "evaluate: %s. Sample (id, error, detail): %s",
                sum(row_errors.values()),
                len(markets),
                row_errors,
                error_sample,
            )

        if fixed_ids and not dry_run:
            await session.execute(
                text("""
                    UPDATE futures_outcomes fo
                    SET calibration_probability = NULL
                    WHERE fo.market_id = ANY(:ids)
                      AND fo.calibration_probability IS NOT NULL
                """),
                {"ids": fixed_ids},
            )
            await session.commit()
            logger.info(
                "Fixed commence_time for %d Kalshi golf markets "
                "(sources of the fixed: %s; tiers considered across all %d: %s; "
                "reset cal_probs on %d markets)",
                fixed,
                fixed_source_counts,
                len(markets),
                source_counts,
                len(fixed_ids),
            )
        elif dry_run:
            logger.info(
                "[DRY-RUN] golf commence fix would update %d/%d resolved markets "
                "(sources of those %d: %s; tiers considered across all %d: %s); "
                "would NULL cal_prob on their %d markets. "
                "Set golf_commence_fix:enabled=1 in Redis to apply. "
                "Sample (id, name, old -> new): %s",
                fixed,
                len(markets),
                fixed,
                fixed_source_counts,
                len(markets),
                source_counts,
                len(fixed_ids),
                [(s[0], s[1], str(s[2]), str(s[3])) for s in sample],
            )

        # Fill the OUT parameter last, from the fixed-set counters only, so the
        # published breakdown can never describe a wider population than the
        # number it sits beside. Cleared first: a caller that reuses a dict
        # across beats must not accumulate.
        if detail is not None:
            detail.clear()
            detail.update(fixed_source_counts)
        # Same clear-then-fill contract, for the same reason: a caller that
        # reuses the dict across beats must publish this beat, not a running
        # total that only ever grows.
        if unevaluable is not None:
            unevaluable.clear()
            unevaluable.update(row_errors)

        return fixed


# #1088: matches "End of Round 1 Leader", "Round 2 Top 10", etc. Round-leader and
# round-top markets are round-SPECIFIC, so they need a per-round date rather than
# the tournament-start date _fix_golf_commence_times computes.
_GOLF_ROUND_RE = _re.compile(r"\bround\s+(\d+)\b", _re.I)

# Strips the round-specific tail ("End of Round 2 Leader", "Round 2 Top 10 …") so
# the remaining base name normalizes to the SAME tournament key as the DataGolf
# "…- Winner" market. _normalize_tournament's own round-stripper is dash-anchored,
# but Kalshi names carry no dash before the round tail, so without this strip a
# round-leader name slugifies WITH the round suffix and never matches the winner
# key (the reason the collapse looked tournament-specific — #1088).
_GOLF_ROUND_STRIP_RE = _re.compile(r"\s*(?:end\s+of\s+)?round\s+\d+.*$", _re.I)


async def _fix_golf_round_leader_dates() -> int:
    """Give Kalshi golf round-leader/round-top markets a per-ROUND commence_time.

    A still-open tournament's round markets all arrive stamped with the same
    Kalshi list/close date (gotcha #14) — The Open's R1/R2/R3 leader markets were
    all dated 2026-07-13 instead of Jul-16/17/18 (#1088). Kalshi encodes the round
    only in the ticker (``KXPGAR{N}LEAD``) / name ("Round N"), never in a per-round
    date, and DataGolf never creates round markets — so the honest per-round date
    is: DataGolf tournament start + (round - 1) days.

    Scope is OPEN markets only. RESOLVED round markets already carry distinct
    per-round Kalshi close dates (e.g. BMW International R1/R2/R3 = Jul-2/3/4), and
    touching them would disturb settled golf calibration (gotcha #21). This runs
    each poll, self-healing new tournaments while they are still open.

    Deliberately separate from ``_fix_golf_commence_times`` (which targets the
    tournament start / eve-of-Round-1 for closing-line capture — the WRONG date
    for a round-specific market).

    #13985: Kalshi lists a round market before DataGolf's row for this year exists, so
    the newest start under the name can be LAST year's. A market is dated only from the
    year its own date falls in, and otherwise keeps the date it has.
    """
    from datetime import timedelta

    from app.routes.golf import _normalize_tournament

    async with get_task_session() as session:
        # Tournament-start lookup from DataGolf "…:win" markets (commence_time is
        # midnight UTC on Round 1). Bind the LIKE pattern — a literal ':win' inside
        # text() is parsed as a bind parameter (asyncpg :param gotcha).
        starts_by_key: dict[str, list[tuple[datetime, datetime]]] = {}
        dg_result = await session.execute(
            text(
                "SELECT name, commence_time FROM futures_markets "
                "WHERE source = 'datagolf' AND llm_sport_category = 'golf' "
                "AND commence_time IS NOT NULL AND external_id LIKE :win_suffix"
            ),
            {"win_suffix": "%:win"},
        )
        for row in dg_result.fetchall():
            key = _normalize_tournament(row.name)
            if key != "other" and row.commence_time:
                starts_by_key.setdefault(key, []).append(
                    (row.commence_time, row.commence_time)
                )

        # Fall back to the live DataGolf schedule for tournaments not yet in the DB.
        # After the stored starts, so a year held in both is dated from the DB.
        try:
            from app.routes.golf import _get_golf_schedule

            schedule = await _get_golf_schedule()
        except Exception:
            schedule = None
        if schedule:
            for s in schedule:
                key, start_date = s.get("key"), s.get("start_date")
                if key and key != "other" and start_date:
                    try:
                        start = _as_utc(datetime.fromisoformat(start_date))
                    except (ValueError, TypeError):
                        continue
                    starts_by_key.setdefault(key, []).append((start, start))

        # OPEN golf markets; round-market filtering happens in Python to avoid a
        # POSIX regex in text() (the '[:space:]' class trips the :param scanner).
        result = await session.execute(
            text(
                "SELECT id, name, commence_time FROM futures_markets "
                "WHERE source = 'kalshi' AND llm_sport_category = 'golf' "
                "AND status = 'open'"
            )
        )
        markets = result.fetchall()

        fixed = 0
        fixed_ids: list[int] = []
        for m in markets:
            rnd_m = _GOLF_ROUND_RE.search(m.name or "")
            if not rnd_m:
                continue
            rnd = int(rnd_m.group(1))
            # Normalize the BASE tournament name (round tail removed) so it keys
            # to the same tournament as the DataGolf winner market.
            base_name = _GOLF_ROUND_STRIP_RE.sub("", m.name or "").strip()
            key = _normalize_tournament(base_name, schedule) if base_name else "other"
            start = pick_edition(starts_by_key.get(key, ()), m.commence_time)
            if not start:
                continue
            # DataGolf start is midnight UTC on Round 1; round N is +(N-1) days.
            target_dt = start + timedelta(days=rnd - 1)
            if abs((m.commence_time - target_dt).total_seconds()) > 86400:
                await session.execute(
                    text(
                        "UPDATE futures_markets SET commence_time = :ct WHERE id = :id"
                    ),
                    {"ct": target_dt, "id": m.id},
                )
                fixed += 1
                fixed_ids.append(m.id)

        if fixed_ids:
            await session.commit()
            logger.info(
                "Fixed commence_time for %d Kalshi golf round markets "
                "(round-aware, ticker/name-derived)",
                fixed,
            )
        return fixed


async def _fix_hockey_commence_times() -> int:
    """Fix commence_time on Kalshi hockey markets using linked Event data.

    For hockey game markets WITH event_id: copy commence_time from the Event.
    For markets WITHOUT event_id: derive game date from ticker via
    extract_game_date_from_ticker(). Resets calibration_probability on
    affected outcomes so the backfill recomputes with correct closing lines.
    """
    from app.utils.prediction_market_matching import extract_game_date_from_ticker

    async with get_task_session() as session:
        # Pass 1: Markets linked to an Event — copy Event.commence_time
        result1 = await session.execute(text("""
                UPDATE futures_markets fm
                SET commence_time = e.commence_time
                FROM events e
                WHERE fm.event_id = e.id
                  AND fm.source = 'kalshi'
                  AND fm.llm_sport_category = 'hockey'
                  AND fm.external_id LIKE 'KXNHL%'
                  AND e.commence_time IS NOT NULL
                  AND (fm.commence_time IS NULL
                       OR ABS(EXTRACT(EPOCH FROM fm.commence_time - e.commence_time)) > 1800)
                RETURNING fm.id
            """))
        linked_ids = [r[0] for r in result1.fetchall()]
        linked_fixed = len(linked_ids)

        # Pass 2: Unlinked markets — derive from ticker
        result2 = await session.execute(text("""
                SELECT id, name, commence_time,
                       market_metadata->>'ticker' AS ticker,
                       external_id
                FROM futures_markets
                WHERE source = 'kalshi'
                  AND llm_sport_category = 'hockey'
                  AND external_id LIKE 'KXNHL%%'
                  AND event_id IS NULL
                  AND commence_time IS NOT NULL
            """))
        unlinked = result2.fetchall()
        ticker_fixed = 0
        ticker_ids = []
        for m in unlinked:
            ticker = m.ticker or m.external_id or ""
            game_date = extract_game_date_from_ticker(ticker)
            if game_date and m.commence_time:
                if abs((m.commence_time - game_date).total_seconds()) > 1800:
                    await session.execute(
                        text(
                            "UPDATE futures_markets SET commence_time = :dt WHERE id = :id"
                        ),
                        {"dt": game_date, "id": m.id},
                    )
                    ticker_fixed += 1
                    ticker_ids.append(m.id)

        fixed_ids = linked_ids + ticker_ids
        if fixed_ids:
            await session.execute(
                text("""
                    UPDATE futures_outcomes fo
                    SET calibration_probability = NULL
                    WHERE fo.market_id = ANY(:ids)
                      AND fo.calibration_probability IS NOT NULL
                """),
                {"ids": fixed_ids},
            )
            await session.commit()
            logger.info(
                "Fixed commence_time for %d Kalshi hockey markets "
                "(linked=%d, ticker=%d, reset %d market cal_probs)",
                len(fixed_ids),
                linked_fixed,
                ticker_fixed,
                len(fixed_ids),
            )

        return linked_fixed + ticker_fixed


# #3403 (gotcha #14): a Kalshi tennis match market is stamped with its
# close_time, and while the market is OPEN that close_time is a ~14-day
# settlement backstop, not the match start — Kalshi's own API gives
# KXWTAMATCH-26SEP07OSARYB a close_time of 2026-09-21T15:00Z. Measured
# 2026-09-06: 408/408 open tennis markets carrying a ticker date were dated
# +14/+15 days, every series, no exceptions. It heals on settlement (Kalshi
# collapses close_time to the real settlement instant), so only matches a user
# could actually watch ever showed the wrong date, and the history looked fine
# afterwards. The honest start is the date Kalshi encodes in the ticker,
# refined to the true kick-off when a linked Event agrees on the day.
_TENNIS_EVENT_AGREEMENT_WINDOW = timedelta(hours=36)

# An ALLOWLIST of per-match series, deliberately not a denylist: a series we
# have not seen keeps its close_time (the status quo), where a denylist would
# re-date whatever nobody thought of. Two outright tickers prove why the shape
# alone cannot be trusted — `KXATP1RANK-26DEC31` ("ATP #1 on Dec 31") has no
# team tail, so extract_game_date_from_ticker BACKTRACKS its `\d{1,2}` day and
# reads "26DEC3" + rest "1", silently re-dating a year-end outright to Dec 3.
# Requiring both a match/doubles series AND a full 2-digit day closes that.
_TENNIS_MATCH_SERIES_RE = _re.compile(
    r"^KX[A-Z]*(?:MATCH|DOUBLES)-\d{2}[A-Z]{3}\d{2}[A-Z]", _re.I
)

#: #3562. The market-type token a dated fixture series ENDS with. This is the
#: vocabulary of a Kalshi sports series name, not a league list, and that is the
#: whole design: a league we have never heard of arrives already covered, while
#: the token itself is a closed set somebody has to widen on purpose.
#:
#: 🔴 DO NOT REPLACE THIS WITH THE BARE DATE SHAPE. Dropping the vocabulary and
#: keeping only ``^KX[A-Z0-9]+-\d{2}[A-Z]{3}\d{2}...`` was measured on
#: 2026-09-06 and REFUTED: it reaches 178 distinct series / 1,927 open rows
#: where ~96 series / 896 rows are wanted, swallowing
#: ``KXBBCHARTPOSITIONALBUM``, ``KXBBCHARTPOSITIONSONG``, ``KXNCAAFCFPPOLL``,
#: ``KXNCAAFTOPCFPPOLL``, ``KXJOINCLUB`` and ``KXVOTESAXANH``. A Billboard chart
#: position is not a fixture and its ``occurrence_datetime`` is not a kick-off.
#: The tempting rescue — matchup tails are 5-6 characters — dies on
#: ``KXJOINCLUB-26OCT02AGORDON`` at 7, inside the matchup band. Evidence: #3562.
_DATED_FIXTURE_MARKET_TYPES = (
    "MATCH", "DOUBLES",              # #3488: one contest, one day
    "GAME",                          # a league fixture's moneyline
    "ADVANCE",                       # a dated cup tie's "who goes through"
    "BTTS", "SPREAD", "TOTAL", "TD", "RACE",   # props ON a dated fixture
    "1Q", "2Q", "3Q", "4Q",          # quarter props on a dated fixture
)

#: Built from the vocabulary so there is ONE definition of it. A strict superset
#: of ``_TENNIS_MATCH_SERIES_RE`` by construction (its two tokens are the first
#: two here and ``[A-Z0-9]* ⊇ [A-Z]*``), pinned by a test: the tennis half of
#: #3488 can never be narrowed by widening this.
_DATED_FIXTURE_SERIES_RE = _re.compile(
    r"^KX[A-Z0-9]*(?:"
    + "|".join(_DATED_FIXTURE_MARKET_TYPES)
    + r")-\d{2}[A-Z]{3}\d{2}[A-Z]",
    _re.I,
)


def _kalshi_match_market_type(event_ticker: Optional[str]) -> Optional[str]:
    """#10776. ``match_<ticker>`` for a dated head-to-head ticker, else ``None``.

    ``detect_market_type`` finds no competition in "Bayerlova vs Kupres" and
    returns its ``championship`` default, so every Kalshi match keyed
    ``tennis::championship:2026`` — the key of "2026 Men's US Open Winner".
    My Stuff read that type as the "Champion" stage, and the feed's canonical
    dedupe folded Polymarket's set handicap for the same match into the match
    winner (same default key, same two names). Each match is its own question,
    so its type carries the match, as #9113 does for a player's destination.

    Gated on the venue's MATCH/DOUBLES series — the shape
    ``_TENNIS_MATCH_SERIES_RE`` already trusts — never on the name. KEY ONLY:
    it admits no event, infers no start or state, and leaves ``category``
    alone (``is_game_level_market`` reads it).
    """
    if not event_ticker or not _TENNIS_MATCH_SERIES_RE.match(event_ticker):
        return None
    return "match_" + _re.sub(r"[^a-z0-9]+", "_", event_ticker.lower()).strip("_")


def _is_dated_fixture_ticker(event_ticker: Optional[str]) -> bool:
    """#3488, widened by #3562. One contest, on a day the ticker names?

    CLASSIFICATION ONLY. It answers "does this ticker's occurrence_datetime
    mean the start of the thing" and feeds exactly one decision —
    ``_kalshi_commence_time``'s occurrence preference — plus the event-side
    repair that copies that stored hour onto a stand-in start. It is NOT a game
    verdict: it never renames a market and never arms auto-create. Same split
    CERT-2060 made for soccer cup props, for the same reason, and the reason
    ``KALSHI_TICKER_TO_DISPLAY_LABEL`` is the wrong home for this — that map
    arms ``_build_game_market_name``, which is the shape CERT-2043 blocked.
    ``KXNFLRACE`` is a race-to-N-points PROP and must never become a game
    ticker; it still needs its kick-off.

    WHAT #3562 ADDED, measured rather than guessed. #3488 shipped the
    MATCH/DOUBLES half and left every other dated fixture on Kalshi's
    settlement close, so a user opening Pumas UNAM v León or Angers v Rennes
    read the wrong DAY. Both gates missed them for the same reason::

        KXLIGUE1GAME-26SEP20OLMPSG    is_game=None   dated_match=False
        KXLIGAMXGAME-26SEP19AMECDG    is_game=None   dated_match=False
        KXNFLRACE-26SEP14DENKC-35     is_game=None   dated_match=False
        KXNFLGAME-26SEP07KCPHI        is_game=NFL    (already correct)
        KXATPMATCH-26SEP07ZVEDAR      dated_match=True   (#3488)

    Reach on production 2026-09-06: the widened shape adds **96 series / 896
    open rows**, of which **16 series / 366 rows are already game tickers** and
    change nothing. The real behaviour change is **80 series / 530 open rows**,
    reaching **104 stand-in events** (29 of them still in the future). Every one
    of the 80 was then read at the VENUE (notice 26, Kalshi ``/markets``
    ``status=open`` per series): **2,348 open markets, all date-shaped, all
    carrying an occurrence, ZERO with occ > close, offsets +9.00h..+30.00h from
    their own ticker midnight and none negative** — inside the 36h window this
    pipeline already uses, with 6h of margin.

    The bound that keeps it safe is still the ``occ <= close`` check in
    ``_kalshi_commence_time``, not the sport: it is what refuses
    ``KXHONEYDEUCE``. The vocabulary is what refuses a Billboard chart.

    The reach is pinned by a test so it stays a decision and never becomes an
    accident: a series joining the shape is a test failure, not a silent
    re-timing.
    """
    return bool(event_ticker) and bool(_DATED_FIXTURE_SERIES_RE.match(event_ticker))


def _tennis_commence_target(
    external_id: str,
    event_commence: datetime | None,
    current_commence: datetime | None = None,
) -> datetime | None:
    """The honest commence_time for a Kalshi tennis market, or None to leave it.

    Returns None for anything that is not a dated per-match ticker — outrights
    such as ``KXWTA-26USO``, ``KXATPADVANCE-26USOSEMI`` or
    ``KXATP1RANK-26DEC31``, whose close_time IS their horizon and must never be
    re-dated to a match day.

    When a linked Event lands within a day-and-a-half of the ticker date its
    kick-off is preferred (ESPN/odds_api know the hour; the ticker only knows
    the day). The window is what stops a poisoned Event date — one itself
    derived from the same +14d close_time — being copied back onto the market.
    """
    from app.utils.prediction_market_matching import extract_game_date_from_ticker

    if not external_id or not _TENNIS_MATCH_SERIES_RE.match(external_id):
        return None

    ticker_date = extract_game_date_from_ticker(external_id)
    if ticker_date is None:
        return None
    # #3488. This fix-up exists to move a market OFF the +14d settlement
    # backstop. A market already dated on its own ticker day is not on the
    # backstop, and re-dating it can only LOSE information: since #3433 the
    # poll stores the venue's own `occurrence_datetime` — a real kick-off hour
    # — and the ticker knows nothing finer than the day, so every such rewrite
    # replaced 18:00Z with 00:00Z. Measured 2026-09-06, that is what had
    # happened to 426 of 471 open tennis match markets, KXATPMATCH-26SEP07ZVEDAR
    # (Zverev vs Darderi, a US Open match the venue times at 18:00Z) among them:
    # the page read "Sep 6, 8:00 PM EDT" for a match starting Sep 7 at 2:00 PM.
    # Checked BEFORE the linked-event branch because the event is the weaker
    # authority here and was itself poisoned to midnight by this same rewrite —
    # a loop that re-confirmed its own bad answer every poll.
    if (
        current_commence is not None
        and abs(current_commence - ticker_date) <= _TENNIS_EVENT_AGREEMENT_WINDOW
    ):
        return None
    if (
        event_commence is not None
        and abs(event_commence - ticker_date) <= _TENNIS_EVENT_AGREEMENT_WINDOW
    ):
        return event_commence
    return ticker_date


async def _fix_tennis_commence_times() -> int:
    """Re-date OPEN Kalshi tennis markets off the ticker, not the close_time.

    Scoped to open markets: a resolved row's close_time has already collapsed
    to its real settlement instant, and re-dating it would invalidate closing
    lines that calibration has already banked. Mirrors the hockey fix-up, and
    like it resets calibration_probability on the outcomes it moves.
    """
    async with get_task_session() as session:
        result = await session.execute(text("""
                SELECT fm.id,
                       fm.external_id,
                       fm.commence_time,
                       e.commence_time AS event_commence
                FROM futures_markets fm
                LEFT JOIN events e ON e.id = fm.event_id
                WHERE fm.source = 'kalshi'
                  AND fm.llm_sport_category = 'tennis'
                  AND fm.status = 'open'
                  AND fm.commence_time IS NOT NULL
            """))
        rows = result.fetchall()

        fixed_ids = []
        for m in rows:
            target = _tennis_commence_target(
                m.external_id, m.event_commence, m.commence_time
            )
            if target is None:
                continue
            if abs((m.commence_time - target).total_seconds()) <= 1800:
                continue
            await session.execute(
                text("UPDATE futures_markets SET commence_time = :dt WHERE id = :id"),
                {"dt": target, "id": m.id},
            )
            fixed_ids.append(m.id)

        if fixed_ids:
            await session.execute(
                text("""
                    UPDATE futures_outcomes fo
                    SET calibration_probability = NULL
                    WHERE fo.market_id = ANY(:ids)
                      AND fo.calibration_probability IS NOT NULL
                """),
                {"ids": fixed_ids},
            )
            await session.commit()
            logger.info(
                "Fixed commence_time for %d open Kalshi tennis markets "
                "(of %d scanned)",
                len(fixed_ids),
                len(rows),
            )

        return len(fixed_ids)


#: How far FORWARD of a derived midnight stand-in a published start may sit and
#: still be the same fixture. Two independent bounds, neither a taste call:
#:
#: (a) MEASURED AT THE VENUE (notice 26), 2026-09-06, Kalshi `/markets`
#:     `status=open` across KXATPMATCH / KXWTAMATCH / KXITFMATCH / KXITFWMATCH /
#:     KXRUGBYNRLMATCH / KXSQUASHMATCH — 212 dated-match markets carrying an
#:     `occurrence_datetime`. Every one sits between **+9h and +34h** of its own
#:     ticker-day midnight UTC and **none is negative**: a stand-in IS midnight,
#:     so a real start on that fixture cannot precede it. The tail past +24h is
#:     not noise — it is the Asian ITF morning draw (`KXITFMATCH-26SEP06STOISH`
#:     occurs 2026-09-07T09:30Z), so a "same UTC day" rule would refuse 56 of
#:     the 212 and was rejected on this evidence.
#:
#: (b) BOUNDED BY THE LINKAGE GUARD, which is the property that must actually
#:     hold. `prediction_market_matching._ticker_date_conflicts_with_event`
#:     refuses a date-only ticker at >=2 EASTERN days. A stand-in at midnight
#:     UTC of ticker-day D is D-1 20:00 ET; +36h is D+1 08:00 ET — one ET day
#:     from the ticker, still accepted; the guard does not refuse until ~+52h.
#:     So a write inside this window provably cannot manufacture a link this
#:     pipeline's own guard would then refuse, which is the #2020 loop and the
#:     entire reason that guard exists. 16h of margin over the observed max.
#:
#: A single measured maximum would not justify a bound on its own — the next
#: sample refutes it. (b) is what makes 36h safe; (a) is what makes it enough.
_STAND_IN_REFINEMENT_MAX = timedelta(hours=36)

#: Below this, the move is not worth a write (matches the market-side fix-up).
_STAND_IN_REFINEMENT_MIN_MOVE = timedelta(minutes=30)


#: Why a market had nothing to write. `ADOPT` carries a target; the other two
#: are both "target is None" and the rail MUST NOT conflate them (#3565):
#:
#: * `AGREES` — every gate passed. This market is an authoritative speaker for
#:   the event and it is saying the hour already stored is right. It ends the
#:   event's turn: that is the anti-flap control.
#: * `INELIGIBLE` — a gate refused (wrong provenance, not a dated ticker, hour
#:   outside the ticker day). This market is not a speaker at all, so it must
#:   NOT end the event's turn — silence is not agreement.
_REFINE_ADOPT = "adopt"
_REFINE_AGREES = "agrees"
_REFINE_INELIGIBLE = "ineligible"


def _stand_in_refinement_target(
    external_id: Optional[str],
    event_commence: datetime | None,
    event_commence_source: Optional[str],
    market_commence: datetime | None,
    *,
    sport_key: Optional[str],
):
    """The published start to write onto a linked Event, or None to leave it.

    The value half of `_stand_in_refinement_decision`; see that function for
    why the None half is not one answer but two.

    #3544, and the second half of #3488. Pure: no DB, no clock.

    `_kalshi_commence_time` now stores the venue's published hour on the MARKET
    for a dated per-match ticker. The user does not read the market — the event
    page renders ``events.commence_time`` — and for 185 tennis events that
    field is a midnight stand-in that nothing existing will ever correct:

    * the auto-create path is the only writer that offers this event a Kalshi
      claim, and it runs ONLY for an UNLINKED market (gotcha #15). These
      markets are linked, so `find_or_create_event` is never called for them
      again and no amount of authority-rule loosening would reach them;
    * `commence_time_write_authorized` refuses `kalshi` over `kalshi_ticker`
      anyway — both rank 0 and a tie loses — and even the q066b same-record
      revision clause misses, because it compares source STRINGS and Kalshi
      writes itself under two names. Only `odds_api`/`espn` outrank, and tennis
      has no ESPN anchor. So the stand-in is permanent by construction.

    THE GATES, all required:

    0. **A same-provider REVISION additionally needs the hour to be
       RECOVERABLE as a start** (`kalshi_occurrence_hour_is_recoverable`,
       CERT-3342). Kalshi's occurrence IS its expected expiration, so it is a
       kick-off nowhere and a recoverable instant only where the pad has been
       measured exact — soccer. Tennis has no measurement, so a restated tennis
       occurrence is refused rather than persisted as a start. The stand-in arm
       below is NOT gated on this: that is master's behaviour since #3544 and
       changing it is its own ship. Fails closed on an unknown sport.
    1. **The event's start must be a derived stand-in — or the venue's own
       earlier hour.** This is the non-overwrite control and it fails CLOSED:
       only the named `DERIVED_COMMENCE_SOURCES` provenance qualifies, plus
       `kalshi_occurrence` as a SAME-PROVIDER REVISION (#3565, the q066b
       vocabulary: a provider restating its own record is not two authorities
       disagreeing). An `espn`, `odds_api`, `statpal`, `mlb_schedule_repair`
       or unknown/None start is never touched — including None, which is most
       of the table.
    2. **The ticker must be a dated fixture ticker** (`_is_dated_fixture_ticker`
       — the same pinned predicate that armed the market-side write). This is
       what keeps gotcha #14 out: for any OTHER Kalshi ticker the market's
       `commence_time` is still a +14d settlement close, and copying that onto
       an event would replace a right-day midnight with a fortnight-out date —
       strictly worse than the bug being fixed. #3562 widens this gate and the
       event side comes free: the 104 non-tennis stand-ins it reaches are
       repaired by exactly the rail below, unchanged.
    3. **The move must be FORWARD and within `_STAND_IN_REFINEMENT_MAX`.** See
       that constant: it is what proves this write cannot re-open #2020.
       For a same-provider revision the window is measured against the TICKER
       DAY, not against the previously written value — so repeated restatements
       cannot walk a row forward one window at a time — and either direction
       counts, because an order-of-play reshuffle moves matches earlier too.

    Returns the market's own published start. It never invents a value. A
    stand-in is never moved earlier (a real start on the fixture's day cannot
    precede its own midnight); a revision may move either way inside the
    ticker-day window.
    """
    return _stand_in_refinement_decision(
        external_id, event_commence, event_commence_source, market_commence,
        sport_key=sport_key,
    )[0]


def _stand_in_refinement_decision(
    external_id: Optional[str],
    event_commence: datetime | None,
    event_commence_source: Optional[str],
    market_commence: datetime | None,
    *,
    sport_key: Optional[str],
):
    """`(target, reason)` — the gates above, plus WHY a None is a None.

    #3565. `_stand_in_refinement_target` answers "what should I write", which
    is the only question the stand-in arm ever had: there, a market with
    nothing to say is just skipped and the next one is asked.

    The revision arm needs a second question, because it carries an ANTI-FLAP
    control: once an event holds `kalshi_occurrence`, two eligible markets that
    disagree would hand it back and forth forever (adopt AAA's hour; next run
    AAA agrees and BBB is the first to differ; adopt BBB's; repeat). The
    control that stops it is "the first market to speak ends the event's turn".

    The trap this function exists to close: **silence is not agreement.** A
    market whose hour falls outside its own ticker day, or whose ticker is not
    dated at all, is not an authoritative speaker — it is not entitled to end
    the turn on behalf of a later sibling that IS. Reading its None as "the
    stored hour is confirmed" freezes exactly the restatement this rail was
    built to adopt: with the join ordered by `fm.external_id`, one ineligible
    market sorting first is enough to make the event permanently unreachable.

    So the two Nones are separated at the source rather than re-derived by the
    caller: `AGREES` is returned only after every gate has passed, and it is
    the only None that may end an event's turn.
    """
    revision = event_commence_source == KALSHI_OCCURRENCE_COMMENCE_SOURCE
    if event_commence_source not in DERIVED_COMMENCE_SOURCES and not revision:
        return None, _REFINE_INELIGIBLE
    if not _is_dated_fixture_ticker(external_id):
        return None, _REFINE_INELIGIBLE
    if event_commence is None or market_commence is None:
        return None, _REFINE_INELIGIBLE

    ec = _as_utc(event_commence)
    # 🔴 EVERY CANDIDATE IS PUT ON THE GAME SERIES' CLOCK BEFORE IT IS COMPARED
    # OR WRITTEN (CERT-3344). One soccer fixture carries several Kalshi series,
    # and they do not share an occurrence: #6715 measured GAME at 22:30Z against
    # BTTS/SPREAD/TOTAL at 23:30Z on the same event, 117/117 derivative pairs at
    # GAME+60m. The candidate join is `ORDER BY fm.external_id`, so `KXLIGUE1BTTS`
    # sorts ahead of `KXLIGUE1GAME`, and the first-eligible anti-flap rail would
    # end the event's turn on the DERIVATIVE's hour. Its 60 minutes of venue
    # excess then survive the 180-minute pad and the page serves 20:30Z for a
    # fixture that kicks off at 19:30Z — a correct page moved an hour late, which
    # is the ship inverted.
    #
    # `kalshi_derivative_series_excess` is the existing measurement and the only
    # thing consulted: a zero timedelta for every non-derivative ticker, so a
    # GAME row, a tennis row and an unmeasured series each cost one subtraction
    # of nothing. Series membership is tested by EQUALITY, so `KXEPLTOTALCORNERS`
    # is a miss and is left alone.
    #
    # NORMALISING THE VALUE, NOT THE POPULATION: the same rows are still
    # considered, and the market keeps its own honest occurrence — a derivative's
    # `commence_time` is the venue's truth for that series and other readers are
    # entitled to it (`kalshi_game_scale_commence`'s docstring is the authority).
    # What may never become the fixture's kick-off is that series' clock.
    #
    # Applied to BOTH arms on purpose. Leaving the stand-in arm unnormalised
    # would mint the event an hour late on run 1 and let the revision arm "fix"
    # it on run 2 — a write the venue never asked for, and precisely the flap the
    # anti-flap control exists to prevent. Normalised, the siblings AGREE: the
    # first market to speak still ends the turn, but every sibling now speaks the
    # same hour, so the outcome no longer depends on `external_id` ordering.
    mc = _as_utc(market_commence) - kalshi_derivative_series_excess(external_id)
    if not revision:
        delta = mc - ec
        if delta < timedelta(0) or delta > _STAND_IN_REFINEMENT_MAX:
            return None, _REFINE_INELIGIBLE
        if delta < _STAND_IN_REFINEMENT_MIN_MOVE:
            return None, _REFINE_AGREES
        return mc, _REFINE_ADOPT

    # #3565, the revision arm. Same provider, same row, later reading — the
    # q066b `same_record_revision` shape, which the string-equality clause in
    # `commence_time_write_authorized` cannot express because Kalshi writes
    # itself under two names (`kalshi_ticker` -> `kalshi_occurrence`).
    #
    # 🔴 GATE 0, AND IT COMES FIRST: THE HOUR MUST BE RECOVERABLE AS A START.
    # CERT-3342. Kalshi's `occurrence_datetime` is byte-identical to
    # `expected_expiration_time` (venue-read, #5905) — it is never a kick-off,
    # only sometimes convertible into one. Soccer has an exact measured pad
    # (180 min, 11/11 anchored); tennis has NO measurement, and the specimen
    # 15317314 stored 09:10Z for play in the 07:00Z hour. Adopting a restated
    # occurrence for such a sport would persist a SECOND expiration and stamp
    # it `kalshi_occurrence`, i.e. assert the venue published it as the start.
    #
    # Gated HERE, on the revision arm only, and deliberately not on the SELECT:
    # narrowing the query would strand this refusal with nothing to refuse and
    # make its control vacuous. The stand-in arm above is untouched — that is
    # master's behaviour since #3544 and widening this repair into it would
    # re-date the 104 non-tennis stand-ins #3562 reaches, which is a different
    # ship (see the issue). What this SHA adds, this SHA gates.
    #
    # Fails CLOSED: an unknown or unloaded `sport_key` is not recoverable, so a
    # caller that cannot say what sport it holds gets a refusal, never a write.
    # `_REFINE_INELIGIBLE` (not `_REFINE_AGREES`) is the right None: this market
    # has not spoken, so it must not end the event's turn on a later sibling's
    # behalf — though in practice every market on an event shares its sport, so
    # the whole event is refused either way.
    if not kalshi_occurrence_hour_is_recoverable(sport_key):
        return None, _REFINE_INELIGIBLE

    from app.utils.prediction_market_matching import extract_game_date_from_ticker

    ticker_day = extract_game_date_from_ticker(external_id)
    if ticker_day is None:
        return None, _REFINE_INELIGIBLE
    floor = _as_utc(ticker_day).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    if mc < floor or mc > floor + _STAND_IN_REFINEMENT_MAX:
        return None, _REFINE_INELIGIBLE
    if abs(mc - ec) < _STAND_IN_REFINEMENT_MIN_MOVE:
        return None, _REFINE_AGREES
    return mc, _REFINE_ADOPT


def _as_utc(dt: datetime) -> datetime:
    """Coerce to tz-aware UTC (naive -> assume UTC), so the window arithmetic
    cannot raise on a driver that hands back a naive column."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def _refine_stand_in_event_starts() -> int:
    """Give every stand-in Event the published hour its own Kalshi market holds.

    #3544. The rail for `_stand_in_refinement_target`, which carries the rules
    and the evidence. Runs beside the market-side fix-ups in the same post-loop
    block, AFTER `_fix_tennis_commence_times`, so it reads markets that are
    already on their honest hour rather than racing the writer that puts them
    there — the composition hazard #3532 was filed for.

    Scoped to OPEN markets: a settled market's `close_time` has collapsed to its
    real settlement instant (gotcha, `_fix_tennis_commence_times`), and a
    finished match's start is not worth re-dating. `status` is deliberately NOT
    touched — whether a row with a now-correct start may be promoted to live is
    the promotion gate's question, asked of a real time instead of a midnight.

    ONE WRITE PER EVENT. An event can hold more than one open Kalshi market
    (production 2026-09-06: **200** open markets across **185** tennis stand-in
    events), and two markets can disagree about the hour. Writing per ROW would
    make the surviving value depend on the order the server happened to return
    — so the join is ordered and the first market to yield a target wins, once.
    The count returned is therefore events moved, not rows examined.

    #3565: the SELECT admits `kalshi_occurrence` rows as same-provider
    revisions (the venue restating its own hour), and the UPDATE is
    compare-and-set on the values the decision was read against — a row that
    moved under us (ESPN sync, the odds poller, a repair rail landing a
    stronger provenance between the SELECT and the UPDATE) is skipped rather
    than clobbered, and not counted.
    """
    async with get_task_session() as session:
        result = await session.execute(text("""
                SELECT e.id            AS event_id,
                       e.commence_time AS event_commence,
                       e.commence_time_source AS event_source,
                       s.key           AS sport_key,
                       fm.external_id,
                       fm.commence_time AS market_commence
                FROM events e
                JOIN futures_markets fm ON fm.event_id = e.id
                LEFT JOIN sports s ON s.id = e.sport_id
                WHERE (e.commence_time_source = ANY(:derived)
                       OR e.commence_time_source = :occurrence)
                  AND fm.source = 'kalshi'
                  AND fm.status = 'open'
                  AND fm.commence_time IS NOT NULL
                ORDER BY e.id, fm.external_id
            """), {
            "derived": sorted(DERIVED_COMMENCE_SOURCES),
            "occurrence": KALSHI_OCCURRENCE_COMMENCE_SOURCE,
        })
        rows = result.fetchall()

        moved = 0
        seen: set = set()
        for r in rows:
            if r.event_id in seen:
                continue
            target, reason = _stand_in_refinement_decision(
                r.external_id, r.event_commence, r.event_source, r.market_commence,
                sport_key=r.sport_key,
            )
            if target is None:
                if (
                    r.event_source == KALSHI_OCCURRENCE_COMMENCE_SOURCE
                    and reason == _REFINE_AGREES
                ):
                    # #3565, the anti-flap control: a revision is decided by
                    # the first ELIGIBLE market and no other. Consulting the
                    # rest would hand the event back and forth between two
                    # disagreeing hours forever — after adopting AAA's, AAA
                    # agrees and BBB becomes the first to differ, so the next
                    # run adopts BBB's. An eligible market that agrees has
                    # spoken, and ends the event's turn.
                    #
                    # `_REFINE_INELIGIBLE` deliberately does NOT end it. That
                    # market is not a speaker (undated ticker, or an hour
                    # outside its own ticker day), and the join is ordered by
                    # `external_id`, so letting its silence stand for the
                    # event would freeze every later sibling out permanently —
                    # including the valid restatement this rail exists to
                    # adopt. Skipping it does not weaken the control: the
                    # order is stable, so "the first eligible market wins,
                    # once" picks the same market on every run.
                    seen.add(r.event_id)
                continue
            seen.add(r.event_id)
            written = await session.execute(
                text("""
                    UPDATE events
                    SET commence_time = :dt,
                        commence_time_source = :src
                    WHERE id = :id
                      AND commence_time = :read_commence
                      AND commence_time_source IS NOT DISTINCT FROM :read_source
                """),
                {
                    "dt": target,
                    "src": KALSHI_OCCURRENCE_COMMENCE_SOURCE,
                    "id": r.event_id,
                    "read_commence": r.event_commence,
                    "read_source": r.event_source,
                },
            )
            if written.rowcount:
                moved += 1

        if moved:
            await session.commit()
            logger.info(
                "Refined commence_time for %d stand-in events off their own "
                "Kalshi market's published start (of %d scanned)",
                moved, len(rows),
            )
        return moved


# --- #3518 / #3569: the books of the games we have already LINKED ------------

#: How far ahead a linked event counts as "coming up". Seven days is the venue's
#: own listing horizon for game series and, measured 2026-09-06, the population
#: it defines is small and flat: **415 open linked Kalshi markets across 62
#: series**, of which 66 held ZERO outcome rows and 255 had received no snapshot
#: in six hours. Widening it buys championship fields that
#: ``futures_price_refresh`` already owns; narrowing it re-opens the gap this
#: pass exists to close.
LINKED_BOOK_HORIZON_DAYS = 7

#: A game that has already started is still worth reading — it is live, and the
#: 2-minute poll only reaches it if the event row says ``live``.
LINKED_BOOK_LOOKBACK_HOURS = 6

#: 🔴 SERIES, NOT EVENTS, AND THAT IS THE WHOLE BOUND (#3149).
#:
#: ``get_markets`` takes ``series_ticker`` and returns every market of every
#: event in that series — measured against the live endpoint 2026-09-05,
#: ``KXMLBGAME`` with no status filter is 1,826 markets over 2 pages in 1.0s.
#: So the cost of this pass scales with the number of LEAGUES in play (62), not
#: with the number of games (415), and it stays flat on a busy Saturday.
#:
#: The cap is above today's 62 on purpose: it is a ceiling against a pathological
#: fan-out, not a rationing device. Series are walked STALEST FIRST, so a series
#: the cap or the deadline drops only rises up the order next run — an ordering
#: with both bounds (gotcha #41), not a head-of-list that starves its tail.
_LINKED_SERIES_PER_RUN = 90
_LINKED_BOOK_DEADLINE_S = 240.0
_LINKED_BOOK_PAGE_LIMIT = 1000
_LINKED_BOOK_MAX_PAGES = 3

#: The markets this pass owns: OPEN Kalshi markets we have already linked to an
#: event that is live or about to be. Ordered by how long it has been since any
#: of the market's outcomes was priced, NULLS FIRST — a market that has never
#: been priced at all is the top of the queue, which is exactly #3518's
#: population.
_LINKED_GAME_BOOKS_SQL = text(
    """
    SELECT fm.id,
           fm.external_id,
           fm.name,
           fm.event_id,
           split_part(fm.external_id, '-', 1) AS series,
           -- #5896. The selector's window spans both sides of kick-off (see
           -- `LINKED_BOOK_LOOKBACK_HOURS`), and the settled-book branch below
           -- may only act on ONE of them: a contest that has not started. Read
           -- here rather than derived in Python from `commence_time`, because
           -- the two withdrawal statements this branch runs carry the same two
           -- clauses in their own WHERE and a second copy computed against a
           -- different clock would be a third opinion on one question.
           (e.status = 'scheduled' AND e.commence_time > NOW()) AS pre_kickoff,
           (SELECT MAX(fo.last_updated)
              FROM futures_outcomes fo
             WHERE fo.market_id = fm.id) AS newest_price
      FROM futures_markets fm
      JOIN events e ON e.id = fm.event_id
     WHERE fm.source = 'kalshi'
       AND fm.status = 'open'
       AND fm.external_id LIKE 'KX%'
       AND (
             e.status = 'live'
          OR (
                e.status = 'scheduled'
                AND e.commence_time > NOW() - make_interval(hours => :lookback_hours)
                AND e.commence_time <= NOW() + make_interval(days => :horizon_days)
             )
           )
     ORDER BY newest_price ASC NULLS FIRST, fm.id
    """
)


def _linked_book_series_order(rows) -> list[str]:
    """Series to walk, stalest first.

    A series is as stale as its stalest market, and a market that has never been
    priced (``newest_price IS NULL``) is infinitely stale. Ordering on the
    series rather than on the market is what makes one request per series a
    complete answer for that series instead of a partial one.
    """
    worst: dict[str, tuple[int, object]] = {}
    for row in rows:
        # (0, None) sorts ahead of (1, timestamp): never-priced first, then
        # oldest-priced. A bare `min` over mixed None/datetime cannot compare.
        key = (0, None) if row.newest_price is None else (1, row.newest_price)
        current = worst.get(row.series)
        if current is None or key < current:
            worst[row.series] = key
    return [s for s, _ in sorted(worst.items(), key=lambda kv: kv[1])]


async def _fetch_series_books(service, series: str) -> dict[str, list]:
    """Every market of one Kalshi series, PARSED, grouped by its event ticker.

    Goes through ``parse_markets`` and never reads the raw dicts. ``get_markets``
    returns the venue's own JSON, and the venue stopped emitting the cent-based
    ``yes_bid``/``yes_ask``/``last_price`` keys entirely (#3569, measured
    2026-09-06) — a reader that helps itself to those dicts sees no prices at
    all, which is exactly how the 2-minute poll went dark without one error.

    Keyed by each market's OWN ``event_ticker``, never by request order: the
    venue does not promise either order or length.
    """
    books: dict[str, list] = {}
    cursor = None
    for _page in range(_LINKED_BOOK_MAX_PAGES):
        raw, cursor = await service.get_markets(
            series_ticker=series,
            status=None,
            limit=_LINKED_BOOK_PAGE_LIMIT,
            cursor=cursor,
        )
        for market in service.parse_markets(raw):
            if market.event_ticker and market.ticker:
                books.setdefault(market.event_ticker, []).append(market)
        if not cursor or not raw:
            break
    return books


async def _refresh_linked_game_books(deadline_s: float | None = None) -> dict:
    """Read the book of every Kalshi game we have LINKED to a live/imminent event.

    ## the hole this fills, and why nothing else could

    #3518 made ``_poll_kalshi_markets`` record an outcome row for a leg whose
    book it could not read, instead of writing nothing. That fixes every leg the
    poll INGESTS from now on — and the poll ingests almost nothing that already
    exists. Measured 2026-09-06 (``/api/admin/kalshi/scan-report``): the main
    scan's verdict was ``frozen`` on **24 of 24** runs,
    ``unreached_existing == events_existing`` (12,396 of 12,396 on the latest),
    ``wraps: 0``, with the deadline firing while still inside the NEW events.
    So a market already in the table is never re-read by the poll, and:

    * ``futures_price_refresh`` (#2199) states in its own docstring that it
      "deliberately does NOT create markets, **create outcomes**" — a price
      arriving for an id we do not hold is counted as ``unknown_outcomes`` and
      dropped, by design;
    * ``_poll_live_prediction_market_prices`` is UPDATE-only *and* scoped to
      live-or-within-3h events.

    Between them, a linked game more than three hours out with a missing or
    stale outcome row had no path back. 415 open linked markets across 62
    series on 2026-09-06; **66 with zero outcome rows** and **255 with no
    snapshot in six hours**, on games inside a week.

    ## what it does, and the three things it refuses

    One request per SERIES (not per event — see :data:`_LINKED_SERIES_PER_RUN`),
    parsed through the service, priced with ``_kalshi_yes_probability``. Then,
    per linked market: a missing outcome row is CREATED, a readable price is
    written, and a snapshot lands for the chart.

    * **It never invents a price.** An unreadable book creates the row with
      ``current_probability = NULL`` — #3518's state exactly — and updates
      nothing on an existing row.
    * **It never quotes a leg the venue has withdrawn** (#4356). A
      ``status="inactive"`` leg is not an unreadable book: the venue has taken
      the outcome back. Its stored price is CLEARED rather than left frozen,
      and a withdrawn leg we do not already hold is not created. This is the
      one case where the pass writes a price DOWN, and it exists because
      declining to write is what froze a withdrawn leg at 39% on the top row of
      a live NFL card. ``_poll_kalshi_markets`` cannot do this job: it fetches
      ``status="open"`` (gotcha #33) and never sees a withdrawn leg at all.
    * **It never quotes a contest the venue has already answered on a game
      that has not kicked off** (#5896). ``result`` is the venue's own verdict
      (``venue_answered``), and a market whose whole book carries one is not a
      price — it is a settlement artifact wearing the shape of a price, which
      ``_kalshi_yes_probability`` reads out of the last trade. Before kick-off
      the stored rows are WITHDRAWN through #5771's own two statements and the
      leg loop is skipped entirely; after kick-off this is inert and the
      closing line is written exactly as before. This is the second case where
      the pass writes a price DOWN, and it exists because #5771 fixed the
      refusal in a task that structurally cannot reach these rows: its batch
      needs six hours of price silence, and this pass re-prices them hourly.
    * **It never overwrites a graded row.** Both writes carry
      ``is_winner IS NOT TRUE`` (gotcha #21, and ``IS NOT TRUE`` rather than
      ``IS NULL`` because unsettled is stored as FALSE — #2199's first live
      failure).
    * **It never touches identity.** No ``event_id``, no ``commence_time``, no
      tier, no category. Two writers on one column is #3532's whole story; this
      pass writes prices and outcome rows and nothing else.

    The reading reaches the event hero on its own: the 15-minute matcher is the
    writer that stamps ``Event.win_probability_sources`` for scheduled events
    (see ``_persist_source_reading``), and it reads these outcome rows. It had
    nothing to read while they were missing or NULL.
    """
    import asyncio
    import time as _time

    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.models.models import FuturesOddsSnapshot, FuturesOutcome
    from app.services.kalshi_api import KalshiAPIService
    from app.utils.odds_math import probability_to_american
    from app.utils.price_change_stamp import price_changed_at_value

    started = _time.monotonic()
    # One capture time for the whole pass, as every other snapshot writer does:
    # a chart reads these as one observation of the slate, not as 62 staggered
    # ones. The outcome's own `last_updated` is `func.now()` — server clock —
    # because that column is a freshness gate other code compares against NOW().
    now = datetime.now(timezone.utc)
    budget = _LINKED_BOOK_DEADLINE_S if deadline_s is None else deadline_s

    stats = {
        "markets_selected": 0,
        "series_selected": 0,
        "series_read": 0,
        "series_unreadable": 0,
        "markets_reached": 0,
        "markets_absent_at_venue": 0,
        "outcomes_created_priced": 0,
        "outcomes_created_unpriced": 0,
        "outcomes_repriced": 0,
        # #4356. Kept apart from `books_unreadable`: a withdrawn leg is a fact
        # about the LISTING, an unreadable book is a fact about the QUOTE.
        "outcomes_withdrawn_cleared": 0,
        "outcomes_withdrawn_skipped": 0,
        # #5896. Unconditional, like #5771's pair in `futures_price_refresh`
        # and for the same reason: a key that only appears when the branch
        # fires cannot tell "this pass withdrew nothing" from "this pass was
        # built without the branch", and that ambiguity is exactly what let
        # the 10:50Z run report `terminal: complete` over four wrong pages.
        # `markets` counts the decision, `quotes`/`heroes` count the rows.
        "pre_kickoff_settled_markets": 0,
        "pre_kickoff_quotes_withdrawn": 0,
        "pre_kickoff_heroes_cleared": 0,
        "pre_kickoff_settled_mixed": 0,
        # `skipped` is the decision (we declined to price an answered leg),
        # `withdrawn` is the row (its stored artifact actually went). Kept
        # apart for the reason the pair above is: collapsing them reports a
        # decision as an effect, which is the reading that made #5771 look
        # done while four pages still served 99%.
        "pre_kickoff_settled_legs_skipped": 0,
        "pre_kickoff_settled_legs_withdrawn": 0,
        "snapshots_written": 0,
        "books_unreadable": 0,
        "deadline_hit": False,
        "errors": [],
    }

    async with get_task_session() as session:
        rows = (
            await session.execute(
                _LINKED_GAME_BOOKS_SQL,
                {
                    "lookback_hours": LINKED_BOOK_LOOKBACK_HOURS,
                    "horizon_days": LINKED_BOOK_HORIZON_DAYS,
                },
            )
        ).fetchall()

        stats["markets_selected"] = len(rows)
        if not rows:
            # Gotcha #53: an empty result is a SHAPE. "No game is coming up" and
            # "the selector is broken" produce the same empty list, so the
            # terminal says which question was asked.
            stats["terminal"] = "no_linked_games_in_window"
            return stats

        by_series: dict[str, list] = {}
        for row in rows:
            by_series.setdefault(row.series, []).append(row)

        series_order = _linked_book_series_order(rows)[:_LINKED_SERIES_PER_RUN]
        stats["series_selected"] = len(series_order)

        service = KalshiAPIService()
        try:
            for series in series_order:
                if _time.monotonic() - started > budget:
                    stats["deadline_hit"] = True
                    break

                try:
                    books = await _fetch_series_books(service, series)
                except Exception as exc:  # noqa: BLE001 — one series may not end the run
                    stats["series_unreadable"] += 1
                    stats["errors"].append(f"{series}: {str(exc)[:120]}")
                    continue
                stats["series_read"] += 1

                for row in by_series.get(series, []):
                    venue_markets = books.get(row.external_id) or []
                    if not venue_markets:
                        # The venue lists no book for a ticker we hold. Recorded,
                        # never acted on: a market row is not retired on the
                        # strength of one absent read (gotcha #53, and #2222's
                        # venue-settled confirmation window is the place that
                        # judgement belongs).
                        stats["markets_absent_at_venue"] += 1
                        continue
                    stats["markets_reached"] += 1

                    # #5896. The venue has answered a contest our event row
                    # says has not started, and THIS pass is the writer that
                    # keeps the answer on the page.
                    #
                    # #5771 taught `futures_price_refresh` to refuse the
                    # settlement artifact and to withdraw the row it had
                    # already written. It could not finish the job: its batch
                    # rides a six-hour price-silence anti-join, and every
                    # market below is re-priced by THIS pass at :20 every hour,
                    # so it never goes six hours silent and never enters that
                    # batch. Measured on the four La Liga / Brasileirão pages
                    # of #5896 — `pre_kickoff_quotes_withdrawn: 0` on the
                    # 10:50Z run while the pages kept serving 99% — and the
                    # rows carry this pass's fingerprint: `last_updated`
                    # 12:21:16Z against a 12:20:00Z snapshot, one minute after
                    # its own beat. Both writers have to agree, which is the
                    # same conclusion `_poll_live_prediction_market_prices`
                    # reached about #4356.
                    #
                    # The two statements are IMPORTED, not re-written: they
                    # carry their own scope (`e.status = 'scheduled' AND
                    # e.commence_time > NOW()`), so a second copy here would be
                    # a second opinion about when withdrawing a quote is safe.
                    answered = [
                        vm for vm in venue_markets if venue_answered(vm.result)
                    ]
                    if row.pre_kickoff and len(answered) == len(venue_markets):
                        from app.tasks.futures_price_refresh import (
                            _KALSHI_WITHDRAW_EVENT_HERO_SQL,
                            _KALSHI_WITHDRAW_PRE_KICKOFF_SQL,
                        )

                        stats["pre_kickoff_settled_markets"] += 1
                        # Quote first, then the hero, in one transaction — the
                        # order is CERT-2772's argument and is not cosmetic:
                        # the hero statement asks whether any Kalshi price is
                        # still standing on this event, and that answer must
                        # already exclude the legs withdrawn one line above.
                        withdrawn = (
                            await session.execute(
                                _KALSHI_WITHDRAW_PRE_KICKOFF_SQL,
                                {"market_id": row.id},
                            )
                        ).fetchall()
                        heroes = (
                            await session.execute(
                                _KALSHI_WITHDRAW_EVENT_HERO_SQL,
                                {"market_id": row.id},
                            )
                        ).fetchall()
                        stats["pre_kickoff_quotes_withdrawn"] += len(withdrawn)
                        stats["pre_kickoff_heroes_cleared"] += len(heroes)
                        if withdrawn or heroes:
                            logger.info(
                                "refresh_linked_game_books: withdrew %s settled "
                                "Kalshi quote(s) and %s hero key(s) on market %s "
                                "(%s) — the venue answered a contest that has "
                                "not started (#5896, #5771)",
                                len(withdrawn), len(heroes), row.id,
                                row.external_id,
                            )
                        # The withdrawal owns its own transaction
                        # (`5896-COMMIT-WHOLE-BOOK-WITHDRAWAL-BEFORE-EARLY-CONTINUE`,
                        # CERT-2933's named follow-up). The per-market commit
                        # is the LAST statement of this loop's body and the
                        # `continue` below jumps over it, so without this the
                        # two UPDATEs above sit uncommitted in a session shared
                        # with every later market: dropped outright when this
                        # is the last market the run reaches, rolled back with
                        # a later market whose own commit raises, or carried by
                        # a transaction that is not theirs — which is the exact
                        # coupling the per-market commit exists to prevent
                        # (gotcha #13 / #42). Reported the same way as that
                        # commit, because a deadlock here must cost one market
                        # and not the pass.
                        try:
                            await session.commit()
                        except Exception as exc:  # noqa: BLE001
                            await session.rollback()
                            stats["errors"].append(
                                f"{row.external_id}: {str(exc)[:120]}"
                            )
                        # Never fall through to the price loop: writing the
                        # artifact back is the defect, and a `continue` here
                        # is what makes the withdrawal hold for longer than
                        # one hour.
                        continue
                    if row.pre_kickoff and answered:
                        # A MIXED book before kick-off. Kalshi settles a game's
                        # legs together, so this is rare — one of the 36
                        # candidates read at 12:32Z on 2026-09-13
                        # (`KXEREDIVISIETOTAL-26SEP13EXCFCU`, finalized rungs
                        # beside an `inactive` one). The MARKET-grain
                        # withdrawal above is never spent here: it would take
                        # the trading legs' real prices down with the settled
                        # one. Each answered leg is skipped by the price loop
                        # and withdrawn LEG-grain instead, one statement per
                        # leg, so the siblings are never touched.
                        stats["pre_kickoff_settled_mixed"] += 1

                    existing = {
                        e[0]: e[1]
                        for e in (
                            await session.execute(
                                select(
                                    FuturesOutcome.external_id,
                                    FuturesOutcome.is_winner,
                                ).where(FuturesOutcome.market_id == row.id)
                            )
                        ).all()
                    }
                    rank_base = len(existing)
                    # #6598: what this market's field looked like before the
                    # loop, so the re-rank below can tell "this pass changed the
                    # field" from "this pass wrote nothing". An unreadable book
                    # writes nothing and must stay that way (#3518's control).
                    _wrote_before = (
                        stats["outcomes_created_priced"]
                        + stats["outcomes_created_unpriced"]
                        + stats["outcomes_withdrawn_cleared"]
                        + stats["outcomes_repriced"]
                    )
                    # #4316, same reason as the main poll: name the legs as a
                    # set so this backfill cannot mint the collision either.
                    venue_names = kalshi_outcome_names(row.name, venue_markets)

                    for offset, venue_market in enumerate(venue_markets, 1):
                        # #4356. A leg the venue has WITHDRAWN never carries a
                        # price, whatever its last book said. Read BEFORE the
                        # book so a withdrawn leg cannot be counted as an
                        # unreadable one: those are different facts, and
                        # `books_unreadable` is the gauge that says the venue
                        # went quiet on us.
                        # #5896, the mixed book's answered leg. Only reachable
                        # when SOME of this market's legs are answered — the
                        # all-answered case never gets here — and only before
                        # kick-off, where re-writing a settlement as a price is
                        # the defect. After kick-off this is inert and the leg
                        # is priced exactly as before: settled means settled,
                        # and a finished game's closing line is calibration's
                        # evidence (gotcha #21).
                        if row.pre_kickoff and venue_answered(venue_market.result):
                            stats["pre_kickoff_settled_legs_skipped"] += 1
                            # Skipping is only half of it. The artifact an
                            # EARLIER hour wrote is still on the row, and the
                            # row is what the ladder renders — the same
                            # half-fix #5031, #5273 and #5771 each paid for.
                            # So take it back, LEG-grain: the market-grain
                            # statement two branches up would withdraw this
                            # market's trading rungs as well
                            # (`5896-CLEAR-ANSWERED-LEGS-IN-MIXED-BOOKS-WITHOUT-HARMING-LIVE-SIBLINGS`).
                            #
                            # Only for a leg we actually hold: there is no
                            # artifact to take back on one we have never
                            # stored, and the statement is not run to discover
                            # that. Imported, not re-written, for the reason
                            # its sibling is — the scope is the safety.
                            if venue_market.ticker in existing:
                                from app.tasks.futures_price_refresh import (
                                    _KALSHI_WITHDRAW_PRE_KICKOFF_LEG_SQL,
                                )

                                cleared = (
                                    await session.execute(
                                        _KALSHI_WITHDRAW_PRE_KICKOFF_LEG_SQL,
                                        {
                                            "market_id": row.id,
                                            "external_id": venue_market.ticker,
                                        },
                                    )
                                ).fetchall()
                                stats["pre_kickoff_settled_legs_withdrawn"] += len(
                                    cleared
                                )
                                if cleared:
                                    logger.info(
                                        "refresh_linked_game_books: withdrew the "
                                        "stored quote on settled leg %s of mixed "
                                        "book %s (market %s) — the venue answered "
                                        "this contract on a game that has not "
                                        "started (#5896)",
                                        venue_market.ticker,
                                        row.external_id,
                                        row.id,
                                    )
                            # The event's Kalshi hero is NOT touched here. Its
                            # statement is market-grain too and its first arm
                            # keys on `eligibility.market_id` alone, so on a
                            # mixed book it cannot tell this leg's stamp from a
                            # trading leg's and would delete a live speaker
                            # from the event. Named residual, not an omission.
                            continue

                        withdrawn = _is_withdrawn_leg(venue_market.status)
                        prob = (
                            None
                            if withdrawn
                            else _kalshi_yes_probability(
                                venue_market.yes_bid,
                                venue_market.yes_ask,
                                venue_market.last_price,
                            )
                        )
                        if prob is None and not withdrawn:
                            stats["books_unreadable"] += 1
                            ask_ceiling = ask_with_zero_bid(venue_market.yes_bid, venue_market.yes_ask)
                            if ask_ceiling is not None and venue_market.ticker in existing:
                                observations = await record_kalshi_ask_ceilings(
                                    session, row.id, {venue_market.ticker: ask_ceiling},
                                    observed_at=now, changed_only=True,
                                )
                                stats["outcomes_repriced"] += len(observations)
                                continue
                        american = (
                            probability_to_american(prob)
                            if prob is not None and 0 < prob < 1
                            else None
                        )

                        if withdrawn and venue_market.ticker not in existing:
                            # #4356. Never MINT a row for a leg the venue has
                            # taken back: it can never be priced and can never
                            # resolve, so it would be a permanent priceless row
                            # on the card. Not a retirement (nothing is deleted,
                            # gotcha #53) — simply declining to start.
                            stats["outcomes_withdrawn_skipped"] += 1
                            continue

                        if venue_market.ticker not in existing:
                            # `row.name` is our stored name for the EVENT, which
                            # is what `_kalshi_outcome_name` wants it for — its
                            # only use is the "is this market's title just the
                            # event's title?" test. Every other branch reads the
                            # venue market itself.
                            name = venue_names[venue_market.ticker]
                            await session.execute(
                                pg_insert(FuturesOutcome)
                                .values(
                                    market_id=row.id,
                                    external_id=venue_market.ticker,
                                    name=name,
                                    current_probability=prob,
                                    current_american_odds=american,
                                    current_yes_bid=venue_market.yes_bid,
                                    current_yes_ask=venue_market.yes_ask,
                                    rank=rank_base + offset,
                                    # Explicit, and load-bearing: the column is
                                    # `boolean NULL DEFAULT false`, so an INSERT
                                    # that omits it stores an affirmative graded
                                    # LOSS (CAL-P1004R) on a leg nobody called.
                                    is_winner=None,
                                    resolution_source=None,
                                )
                                .on_conflict_do_nothing(
                                    index_elements=["market_id", "external_id"]
                                )
                            )
                            if prob is None:
                                stats["outcomes_created_unpriced"] += 1
                            else:
                                stats["outcomes_created_priced"] += 1
                        elif withdrawn:
                            # #4356. CLEAR, not "decline to write". Declining
                            # freezes the old value, which is the whole defect:
                            # the stale 0.390 survived every pass precisely
                            # because this loop only ever wrote a price UP.
                            #
                            # Same two guards as the main poll's null-out block,
                            # for the same two reasons: never wipe a graded row
                            # (gotcha #21) and never wipe a captured closing
                            # line, which is calibration's evidence.
                            result = await session.execute(
                                sa_update(FuturesOutcome)
                                .where(
                                    FuturesOutcome.market_id == row.id,
                                    FuturesOutcome.external_id == venue_market.ticker,
                                    FuturesOutcome.is_winner.isnot(True),
                                    FuturesOutcome.calibration_probability.is_(None),
                                    # Idempotent: once cleared, stop restamping
                                    # `last_updated` every pass — that column is
                                    # a freshness gate other code reads.
                                    FuturesOutcome.current_probability.isnot(None),
                                )
                                .values(
                                    current_probability=None,
                                    current_american_odds=None,
                                    current_yes_bid=None,
                                    current_yes_ask=None,
                                    # Found by re-running #2024's consumer audit
                                    # for this new stamp site, not guessed:
                                    # `update_max_movement` only nulls this for
                                    # rows whose stamp has gone STALE, and the
                                    # fresh stamp below spares the row — so a
                                    # withdrawn leg would keep a 24h delta
                                    # describing a price that no longer exists.
                                    probability_change_24h=None,
                                    last_updated=func.now(),
                                    # #2024. A price GOING AWAY is a price
                                    # change, and the only one this write makes.
                                    price_changed_at=price_changed_at_value(
                                        FuturesOutcome.current_probability,
                                        FuturesOutcome.price_changed_at,
                                        None,
                                    ),
                                )
                            )
                            if result.rowcount:
                                stats["outcomes_withdrawn_cleared"] += 1
                            continue
                        elif prob is not None:
                            result = await session.execute(
                                sa_update(FuturesOutcome)
                                .where(
                                    FuturesOutcome.market_id == row.id,
                                    FuturesOutcome.external_id == venue_market.ticker,
                                    # Gotcha #21. `IS NOT TRUE`, not `IS NULL`:
                                    # unsettled is stored as FALSE, so a NULL
                                    # test would match almost nothing and this
                                    # would silently write no prices at all.
                                    FuturesOutcome.is_winner.isnot(True),
                                )
                                .values(
                                    current_probability=prob,
                                    current_american_odds=american,
                                    current_yes_bid=venue_market.yes_bid,
                                    current_yes_ask=venue_market.yes_ask,
                                    last_updated=func.now(),
                                    # #2024: `last_updated` says a pass RAN;
                                    # this says the price MOVED. Written the
                                    # same way `futures_price_refresh` writes
                                    # it, so the two price paths cannot leave
                                    # the movement signal meaning two things.
                                    price_changed_at=price_changed_at_value(
                                        FuturesOutcome.current_probability,
                                        FuturesOutcome.price_changed_at,
                                        prob,
                                    ),
                                )
                            )
                            if not result.rowcount:
                                continue
                            stats["outcomes_repriced"] += 1
                        else:
                            continue

                        if prob is None:
                            continue

                        outcome_id = (
                            await session.execute(
                                select(FuturesOutcome.id).where(
                                    FuturesOutcome.market_id == row.id,
                                    FuturesOutcome.external_id == venue_market.ticker,
                                )
                            )
                        ).scalar()
                        if outcome_id is None:
                            continue
                        await session.execute(
                            pg_insert(FuturesOddsSnapshot).values(
                                outcome_id=outcome_id,
                                bookmaker="kalshi",
                                probability=prob,
                                american_odds=american,
                                yes_bid=venue_market.yes_bid,
                                yes_ask=venue_market.yes_ask,
                                last_price=venue_market.last_price,
                                captured_at=now,
                            )
                        )
                        stats["snapshots_written"] += 1

                    # #6598: this pass mints legs at `rank_base + offset` and
                    # clears withdrawn ones without renumbering anybody, so it
                    # leaves the market carrying numbers from two fields. Last,
                    # before the commit, re-derive across the whole field —
                    # but only when this pass actually moved the field. A market
                    # whose books were all unreadable wrote nothing, and "wrote
                    # nothing" is a state #3518's control asserts on.
                    _wrote_now = (
                        stats["outcomes_created_priced"]
                        + stats["outcomes_created_unpriced"]
                        + stats["outcomes_withdrawn_cleared"]
                        + stats["outcomes_repriced"]
                    )
                    if _wrote_now > _wrote_before:
                        await session.execute(rerank_market_field_stmt(row.id))

                    # Per-market commit: one bad market may not roll back a whole
                    # series' worth of prices (gotcha #13 / #42).
                    try:
                        await session.commit()
                    except Exception as exc:  # noqa: BLE001
                        await session.rollback()
                        stats["errors"].append(f"{row.external_id}: {str(exc)[:120]}")

                await asyncio.sleep(0.2)
        finally:
            await service.close()

    stats["elapsed_s"] = round(_time.monotonic() - started, 1)
    stats["terminal"] = "deadline" if stats["deadline_hit"] else "complete"
    return stats


# ---------------------------------------------------------------------------
# #3562 / CERT-2087 — the refresh that reaches the rows ALREADY in the table
# ---------------------------------------------------------------------------

#: How many Kalshi SERIES one refresh run may read from the venue. Bounded on
#: purpose: `get_markets` is the one paged reader in the client with no 429
#: retry, and this task must never become a second thing that can run long.
#: 25 series x ~1s measured against the live endpoint = well under the soft
#: limit, and the ordering below makes the budget a rotation rather than a cap
#: that starves the tail (gotcha #41: oldest-first WITHIN a floor, both bounds).
_DATED_FIXTURE_REFRESH_SERIES_BUDGET = 25

#: Only fixtures whose ticker day is within this many days of now. The floor
#: half of gotcha #41: without it an oldest-first sweep over a population that
#: keeps growing spends its whole budget on last season's rows, which no user
#: is looking at, and never reaches the fixture on tomorrow's page.
_DATED_FIXTURE_REFRESH_HORIZON = timedelta(days=21)


async def _dated_fixture_refresh_candidates(session, budget: int) -> list[str]:
    """The series to re-read, most-stale first, inside the horizon.

    Returns series tickers, not markets: one `get_markets(series_ticker=...)`
    call returns every open market of a series with its own `event_ticker` and
    `occurrence_datetime`, so a series is both the cheapest unit of work and the
    unit the venue is happy to serve (#3149).

    #3565: an ALREADY-REPAIRED fixture stays in the rotation. Admitting only
    `DERIVED_COMMENCE_SOURCES` made the task converge by going blind — the
    moment an event was stamped `kalshi_occurrence` its series left the
    candidate set, so the venue was never re-read for it and a later
    RESTATEMENT of the same fixture's hour could not be observed at all. The
    refine rail runs off STORED market values, so a restatement nothing fetches
    is a restatement nothing can adopt: the whole revision arm was unreachable
    in production behind this one predicate. Re-reading is bounded the same way
    it always was — `LIMIT :budget`, most-stale-first, inside the horizon — so
    this widens WHICH series rotate, never how many run per pass.
    """
    result = await session.execute(text("""
            SELECT split_part(fm.external_id, '-', 1) AS series,
                   min(fm.volume_updated_at)          AS oldest_touch
            FROM futures_markets fm
            JOIN events e ON e.id = fm.event_id
            WHERE fm.source = 'kalshi'
              AND fm.status = 'open'
              AND fm.commence_time IS NOT NULL
              AND (e.commence_time_source = ANY(:derived)
                   OR e.commence_time_source = :occurrence)
              AND e.commence_time >= :floor
              AND e.commence_time <= :ceiling
            GROUP BY 1
            ORDER BY min(fm.volume_updated_at) ASC NULLS FIRST, 1
            LIMIT :budget
        """), {
        "derived": sorted(DERIVED_COMMENCE_SOURCES),
        "occurrence": KALSHI_OCCURRENCE_COMMENCE_SOURCE,
        "floor": datetime.now(timezone.utc) - _DATED_FIXTURE_REFRESH_HORIZON,
        "ceiling": datetime.now(timezone.utc) + _DATED_FIXTURE_REFRESH_HORIZON,
        "budget": budget,
    })
    return [r.series for r in result.fetchall() if _is_dated_fixture_ticker(
        f"{r.series}-26SEP07AAAAAA"
    )]


async def _refresh_dated_fixture_starts(
    budget: int = _DATED_FIXTURE_REFRESH_SERIES_BUDGET,
) -> dict:
    """Give ALREADY-INGESTED dated fixtures the venue's published start.

    #3562 / the repair CERT-2087 named, and the difference between a correct
    change and a shipped one.

    **Why the poll cannot do this.** `_kalshi_commence_time` stores the venue's
    occurrence on every market the discovery loop writes — but that loop is
    new-first and deadline-guarded, and production receipts (#3518) show it
    reaching **zero existing events on 24 of 24 beats**. Measured here
    2026-09-06: one complete run re-ingested **199 of 8,940 open Kalshi rows,
    58 of 3,445 series, 0 existing tennis rows**. So for a row already in the
    table the market keeps its settlement close, and
    `_refine_stand_in_event_starts` — which lives in that same post-loop
    remainder — then correctly REFUSES it, because a close sits >=60h past its
    own ticker midnight and the event window is 36h. Both halves behave exactly
    as designed and the user still reads the wrong day. That is the whole bug.

    **So this is a separate scheduled task**, on `background`, not a step in
    the poll: it must not inherit the tail the poll never reaches, nor the
    deadline that drops the poll's post-loop remainder.

    It writes nothing the poll would not have written:

    1. the MARKET gets `occurrence_datetime`, subject to the same ``occ <=
       close`` bound `_kalshi_commence_time` applies — an occurrence after its
       own settlement is not an occurrence we understand;
    2. the derived stand-in EVENT then gets that value through
       `_stand_in_refinement_target`, gates and all — the same pure predicate,
       not a second opinion about when a fixture starts.

    Convergent, but NOT by going blind (#3565). (2) rewrites
    `commence_time_source` to `kalshi_occurrence`, and the event half below
    refuses any source outside `DERIVED_COMMENCE_SOURCES`, so a repaired event
    is never re-written by this task. What it no longer does is drop the
    fixture from the rotation: the series keeps being re-read and the MARKET
    keeps taking the venue's current hour, because that stored value is the
    only thing `_refine_stand_in_event_starts` has to read when the venue
    RESTATES a start. Converging by ceasing to look made the restatement
    unobservable, which left the revision arm dead in production.

    A 429 is a SKIP, never a verdict: the series keeps its stale stamp and is
    first in line next run. Recording "no occurrence" on a refused read is how
    a rate limit becomes permanent data loss.
    """
    from app.services.kalshi_api import KalshiAPIService

    stats: dict = {
        "series_read": 0, "series_failed": 0,
        "markets_moved": 0, "events_moved": 0,
    }

    async with get_task_session() as session:
        series_list = await _dated_fixture_refresh_candidates(session, budget)

    if not series_list:
        return stats

    svc = KalshiAPIService()
    published: dict[str, datetime] = {}

    for series in series_list:
        try:
            raw, _ = await svc.get_markets(
                status="open", series_ticker=series, limit=1000
            )
        except Exception as exc:
            # Includes 429. Skip, keep the stale stamp, retry next run.
            stats["series_failed"] += 1
            logger.warning("dated-fixture refresh: %s: %s", series, exc)
            continue
        stats["series_read"] += 1
        # THROUGH `parse_markets`, never the raw dicts — the same rule
        # `_fetch_series_books` follows for the same reason (#3569): `get_markets`
        # alone hands back the venue's own JSON, its key set moves under us, and
        # a reader that helps itself to those dicts goes dark without an error.
        # It also gives us parsed datetimes instead of a bespoke ISO reader.
        for m in svc.parse_markets(raw):
            occ = m.occurrence_datetime
            if not m.event_ticker or occ is None:
                continue
            occ = _as_utc(occ)
            close = _as_utc(m.close_time) if m.close_time else None
            if close is not None and occ > close:
                continue
            best = published.get(m.event_ticker)
            if best is None or occ < best:
                published[m.event_ticker] = occ

    if not published:
        return stats

    async with get_task_session() as session:
        # #3565: THE TWO HALVES HAVE DIFFERENT ELIGIBILITY, so the SELECT
        # filters on neither and each half states its own.
        #
        # The MARKET half must reach every ticker the venue answered, repaired
        # or not — the refine rail decides revisions off STORED market values,
        # so a market this task stops refreshing is a fixture whose restatement
        # nothing can ever adopt. Filtering the SELECT to derived-only sources
        # (as the first cut of this change did) reads as a narrowing of the
        # EVENT write, but it silently takes the market write with it and makes
        # the revision arm unreachable in production.
        #
        # The EVENT half stays stand-in-only, guarded explicitly below. It must
        # not adopt same-provider revisions HERE: `_stand_in_refinement_decision`
        # derives `revision` from the source it is handed, so an occurrence-
        # stamped row reaching it would take the revision arm — without the
        # anti-flap control, which lives in `_refine_stand_in_event_starts`'s
        # ordered loop and cannot be expressed in this one. Two writers of the
        # same revision, one of them unguarded, is the flap that control exists
        # to prevent.
        rows = (await session.execute(text("""
                SELECT fm.id                   AS market_id,
                       fm.external_id          AS external_id,
                       fm.commence_time        AS market_commence,
                       e.id                    AS event_id,
                       e.commence_time         AS event_commence,
                       e.commence_time_source  AS event_source,
                       s.key                   AS sport_key
                FROM futures_markets fm
                JOIN events e ON e.id = fm.event_id
                LEFT JOIN sports s ON s.id = e.sport_id
                WHERE fm.source = 'kalshi'
                  AND fm.status = 'open'
                  AND fm.external_id = ANY(:tickers)
                ORDER BY e.id, fm.external_id
            """), {"tickers": sorted(published)})).fetchall()

        moved_events: set = set()
        for r in rows:
            target = published.get(r.external_id)
            if target is None:
                continue

            # 1. the market
            if (
                r.market_commence is None
                or abs((_as_utc(r.market_commence) - target).total_seconds()) > 1800
            ):
                await session.execute(
                    text(
                        "UPDATE futures_markets SET commence_time = :dt "
                        "WHERE id = :id"
                    ),
                    {"dt": target, "id": r.market_id},
                )
                stats["markets_moved"] += 1

            # 2. the event, read against the value the market NOW holds — the
            #    composition #3532 was filed for, made explicit rather than
            #    left to statement order.
            #
            #    STAND-INS ONLY. This is the eligibility split described above:
            #    the market write ran for this row regardless of provenance,
            #    but a same-provider REVISION is adopted only by
            #    `_refine_stand_in_event_starts`, which carries the anti-flap
            #    control. Convergence is preserved here — a repaired event is
            #    still never re-written by this task — but it is now a stated
            #    guard rather than a side effect of the candidate query going
            #    blind to the row.
            if r.event_source not in DERIVED_COMMENCE_SOURCES:
                continue
            if r.event_id in moved_events:
                continue
            event_target = _stand_in_refinement_target(
                r.external_id, r.event_commence, r.event_source, target,
                sport_key=r.sport_key,
            )
            if event_target is None:
                continue
            moved_events.add(r.event_id)
            await session.execute(
                text("""
                    UPDATE events
                    SET commence_time = :dt,
                        commence_time_source = :src
                    WHERE id = :id
                """),
                {
                    "dt": event_target,
                    "src": KALSHI_OCCURRENCE_COMMENCE_SOURCE,
                    "id": r.event_id,
                },
            )
            stats["events_moved"] += 1

        if stats["markets_moved"] or stats["events_moved"]:
            await session.commit()
            logger.info(
                "Dated-fixture refresh: %d series read, %d markets and %d "
                "events moved onto the venue's published start",
                stats["series_read"], stats["markets_moved"],
                stats["events_moved"],
            )

    return stats


#: Leagues whose Kalshi prop tickers share a game key with a ``KX<LEAGUE>GAME``
#: market. That game ticker is the provider's own event id, so a prop linked
#: through it rests on an id-anchored correspondence (ruling 048 / gotcha #32),
#: never on a name-and-time guess.
_KALSHI_GAME_LEAGUES = ("NHL", "NBA", "MLB", "NFL")

#: Log/stat label per game family. Only used for reporting.
_KALSHI_SPORT_BY_GAME_PREFIX = {
    "KXNHLGAME": "hockey",
    "KXNBAGAME": "basketball",
    "KXMLBGAME": "baseball",
    "KXNFLGAME": "football",
}


def _kalshi_game_ticker_prefix(prop_prefix: str) -> Optional[str]:
    """``KXMLBINNINGWIN`` -> ``KXMLBGAME``, or None when there is no parent.

    #6898. Derived from the league token rather than an enumerated family map.
    The map this replaced named 21 families and was wrong in both directions:
    its five ``KXMLB*`` entries were unreachable behind a ``^KX(NHL|NBA)``
    scan — in the map, and a silent no-op — while the live NFL/MLB prop
    universe is 80+ families, so an enumeration is stale the week it is
    written.

    Eligibility is deliberately NOT decided here. The caller links only where a
    game market carrying the SAME game key already holds an ``event_id``, and
    that id-anchor is what refuses the season-long families: measured on
    production, every draft, HR-derby, All-Star, attendance, trade and
    season-wins family finds no sibling and is skipped. Widening the scan
    cannot therefore reach a market that has no game to belong to.
    """
    for league in _KALSHI_GAME_LEAGUES:
        if prop_prefix.startswith(f"KX{league}"):
            game_prefix = f"KX{league}GAME"
            # The game family itself has no parent to borrow an event from.
            return None if prop_prefix == game_prefix else game_prefix
    return None


def _kalshi_game_key(external_id: str) -> Optional[str]:
    """The date+teams segment a prop shares with its game market.

    ``KXNHLPTS-26MAR31CARCBJ``             -> ``26MAR31CARCBJ``
    ``KXMLBINNINGWIN-26AUG231335STLPHI-1`` -> ``26AUG231335STLPHI``

    #6898: the second form is why this reads ONE segment rather than
    "everything after the first dash". MLB inning and period props carry a
    third segment, so the whole-tail reading looked for
    ``KXMLBGAME-26AUG231335STLPHI-1`` and could never match anything.

    Inert on the population that already links: for a two-segment ticker the
    two readings are the same string, no linked game ticker in the four
    leagues carries a third segment (0 of 3,312 measured), and of the 64
    three-segment NHL/NBA props this newly parses, 0 gain a sibling — they are
    all season-long families.
    """
    _, _, tail = external_id.partition("-")
    if not tail:
        return None
    return tail.split("-", 1)[0] or None


async def _link_sports_props_to_events() -> dict:
    """Link Kalshi sports prop markets to their parent game events.

    Props share the date+teams game key of the corresponding game market. For
    example:
        KXNHLPTS-26MAR31CARCBJ             →  KXNHLGAME-26MAR31CARCBJ
        KXMLBINNINGWIN-26AUG231335STLPHI-1 →  KXMLBGAME-26AUG231335STLPHI

    Linking props to events enables Part A calibration (uses authoritative
    Event commence_time instead of ticker-derived timestamps) and is the
    primary fix for hockey's 19.6pp MCE.

    #6898: it is also the only LIVE path that links a market after it has
    settled. Every pass in ``prediction_market_matching`` filters
    ``status == 'open'``, and the one settled-market linker that had no status
    gate — ``_resolve_winners_only``'s Phase 0c — has not been dispatched since
    its beat was retired on 2026-07-06 (#991), the same class as #5111. So a
    Kalshi market graded before it was linked is stranded, and its results are
    invisible on the game page they belong to, until this rail reaches it.

    Returns dict with linking stats per sport.
    """
    stats: dict = {
        "total_linked": 0,
        "cal_prob_reset": 0,
        # #6898: a phase that runs and reports nothing is indistinguishable
        # from a phase that never ran (#4658), which is how five unreachable
        # map entries went unnoticed. These say how much of the population the
        # rail saw and WHY it declined the rest, so the next family Kalshi
        # mints surfaces as a number rather than as silence.
        "candidates": 0,
        "no_game_sibling": 0,
        "no_parent_family": 0,
        "errors": [],
    }
    sport_stats: dict[str, int] = {}

    try:
        async with get_task_session() as session:
            # Find all resolved Kalshi prop markets with no event_id
            result = await session.execute(text("""
                    SELECT id, external_id
                    FROM futures_markets
                    WHERE source = 'kalshi'
                      AND event_id IS NULL
                      AND status = 'resolved'
                      AND external_id ~ '^KX(NHL|NBA|MLB|NFL)'
                """))
            unlinked = result.fetchall()
            stats["candidates"] = len(unlinked)

            if not unlinked:
                logger.info("Link sports props: nothing to do (0 unlinked)")
                return stats

            # #6898: one read of the game families instead of one query per
            # candidate. The old per-row lookup was `LIKE '<prefix>-<key>%'`,
            # and the trailing wildcard is inert — 0 of 3,312 linked game
            # tickers across these four leagues carry a third segment — so an
            # exact-ticker dict is the same answer in one round trip rather
            # than ~15,000.
            game_rows = await session.execute(text("""
                    SELECT external_id, event_id
                    FROM futures_markets
                    WHERE source = 'kalshi'
                      AND event_id IS NOT NULL
                      AND external_id ~ '^KX(NHL|NBA|MLB|NFL)GAME-'
                """))
            event_by_game_ticker = {
                r.external_id: r.event_id for r in game_rows.fetchall()
            }

            linked_ids: list[int] = []
            pending: list[tuple[int, int]] = []

            for row in unlinked:
                ext_id: str = row.external_id or ""
                prefix, _, _ = ext_id.partition("-")
                game_key = _kalshi_game_key(ext_id)
                if not prefix or not game_key:
                    continue  # Non-standard format, skip

                game_prefix = _kalshi_game_ticker_prefix(prefix)
                if not game_prefix:
                    stats["no_parent_family"] += 1
                    continue

                # The parent is the game market carrying the SAME game key.
                # No sibling means no id-anchored correspondence, so the row is
                # left alone rather than matched on its name.
                event_id = event_by_game_ticker.get(f"{game_prefix}-{game_key}")
                if event_id is None:
                    stats["no_game_sibling"] += 1
                    continue

                pending.append((int(row.id), int(event_id)))
                linked_ids.append(int(row.id))

                # Track per-sport stats
                sport = _KALSHI_SPORT_BY_GAME_PREFIX.get(game_prefix, "other")
                sport_stats[sport] = sport_stats.get(sport, 0) + 1

            # #6898: write in batches. The first pass over the widened scan has
            # ~11K rows to link, and one UPDATE per row is that many round
            # trips inside a phase that other phases' budget gates sit below.
            # The `event_id IS NULL` guard is preserved per row, so a market
            # another writer linked in the meantime is never repointed.
            for start in range(0, len(pending), 1000):
                chunk = pending[start : start + 1000]
                written = await session.execute(
                    text("""
                        UPDATE futures_markets fm
                        SET event_id = v.eid
                        FROM (
                            SELECT UNNEST(CAST(:mids AS bigint[])) AS mid,
                                   UNNEST(CAST(:eids AS bigint[])) AS eid
                        ) v
                        WHERE fm.id = v.mid AND fm.event_id IS NULL
                    """),
                    {
                        "mids": [mid for mid, _ in chunk],
                        "eids": [eid for _, eid in chunk],
                    },
                )
                stats["total_linked"] += written.rowcount

            # Reset calibration_probability on affected outcomes so Part A
            # recomputes with the correct Event commence_time
            if linked_ids:
                reset_result = await session.execute(
                    text("""
                        UPDATE futures_outcomes fo
                        SET calibration_probability = NULL
                        WHERE fo.market_id = ANY(:ids)
                          AND fo.calibration_probability IS NOT NULL
                    """),
                    {"ids": linked_ids},
                )
                stats["cal_prob_reset"] = reset_result.rowcount
                await session.commit()

            stats["by_sport"] = sport_stats
            # `planned` counts the pairs this pass resolved to an event;
            # `total_linked` counts the rows the write actually changed. They
            # differ only when another writer linked a row between the scan and
            # the UPDATE — i.e. when the `event_id IS NULL` guard held — so
            # `by_sport`, which counts planned pairs, is read against `planned`.
            stats["planned"] = len(pending)
            logger.info(
                "Link sports props: %d/%d markets linked (%s) from %d candidates; "
                "%d no game sibling, %d no parent family, %d cal_probs reset",
                stats["total_linked"],
                stats["planned"],
                sport_stats,
                stats["candidates"],
                stats["no_game_sibling"],
                stats["no_parent_family"],
                stats["cal_prob_reset"],
            )

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Link sports props error: %s", e)

    return stats


async def _backfill_volume_only():
    """Volume-only backfill — processes 3 series per run to stay under 200MB.

    Uses a Redis cursor to rotate through all series. Each run processes
    3 series fully (all pages), then saves the cursor for the next run.
    Call repeatedly to cover all series.
    """
    import asyncio
    import gc
    import time as _time

    stats = {"series": 0, "pages": 0, "tickers": 0, "rows_updated": 0, "errors": []}

    try:
        from app.tasks.redis_state import get_redis_client

        _rc = get_redis_client()
        _start = _time.monotonic()

        async with get_task_session() as session:
            sr = await session.execute(text("""
                    SELECT DISTINCT regexp_replace(external_id, '-.*', '') AS prefix
                    FROM futures_markets
                    WHERE source = 'kalshi' AND status = 'resolved' AND external_id ~ '^KX'
                    ORDER BY 1
                """))
            all_series = [r[0] for r in sr.fetchall()]

        # Priority sports series first, then alphabetical
        priority = [
            "KXNHLGOAL",
            "KXNHLPTS",
            "KXNHLAST",
            "KXNHLFIRSTGOAL",
            "KXNHLSAVES",
            "KXNHLANYGOAL",
            "KXNHLGAME",
            "KXNBAPTS",
            "KXNBAGAME",
            "KXNBAREB",
            "KXNBAAST",
            "KXMLBTB",
            "KXMLBHIT",
            "KXMLBHR",
            "KXMLBKS",
            "KXMLBHRR",
            "KXMLBSTGAME",
            "KXNFLGAME",
        ]
        prio_in = [s for s in priority if s in all_series]
        rest = [s for s in all_series if s not in priority]
        ordered = prio_in + rest

        cursor_key = "bainluck:volume_backfill_v2"
        pos = int(_rc.get(cursor_key) or 0)
        BATCH = 5
        series_batch = ordered[pos : pos + BATCH]
        next_pos = (pos + BATCH) % max(len(ordered), 1)
        _rc.setex(cursor_key, 86400 * 7, str(next_pos))

        logger.info(
            "Volume backfill: processing %d series (pos %d/%d): %s",
            len(series_batch),
            pos,
            len(all_series),
            series_batch,
        )

        for series in series_batch:
            if (_time.monotonic() - _start) > 480:
                break
            stats["series"] += 1

            from app.services.kalshi_api import KalshiAPIService

            svc = KalshiAPIService()
            cursor = None

            for page in range(50):
                try:
                    events, cursor = await svc.get_events(
                        status="settled",
                        series_ticker=series,
                        with_nested_markets=True,
                        limit=200,
                        cursor=cursor,
                    )
                except Exception as e:
                    if "429" in str(e):
                        await asyncio.sleep(5)
                        continue
                    stats["errors"].append(f"{series}: {e}")
                    break

                if not events:
                    break
                stats["pages"] += 1

                vol_tickers = []
                vol_values = []
                for ev in events:
                    for mkt in ev.get("markets") or []:
                        ticker = mkt.get("ticker", "")
                        vol_raw = mkt.get("volume_fp")
                        if ticker and vol_raw is not None:
                            try:
                                vol_tickers.append(ticker)
                                vol_values.append(int(float(vol_raw)))
                            except (ValueError, TypeError):
                                pass

                if vol_tickers:
                    stats["tickers"] += len(vol_tickers)
                    if stats["pages"] <= 2:
                        logger.info(
                            "Volume: %s page %d: %d tickers (sample: %s)",
                            series,
                            page,
                            len(vol_tickers),
                            vol_tickers[:2],
                        )
                    async with get_task_session() as session:
                        vr = await session.execute(
                            text("""
                                UPDATE futures_outcomes fo
                                SET volume = v.vol
                                FROM unnest(CAST(:tickers AS text[]), CAST(:volumes AS int[])) AS v(tk, vol)
                                WHERE fo.external_id = v.tk
                            """),
                            {"tickers": vol_tickers, "volumes": vol_values},
                        )
                        stats["rows_updated"] += vr.rowcount
                        if vr.rowcount > 0:
                            logger.info(
                                "Volume: %s page %d: %d rows updated",
                                series,
                                page,
                                vr.rowcount,
                            )
                        await session.commit()

                del events
                if not cursor:
                    break
                await asyncio.sleep(0.1)

            await svc.close()
            del svc
            gc.collect()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Volume backfill error: %s", e)

    logger.info(
        "Volume backfill: %d series, %d pages, %d tickers, %d rows updated, %d errors",
        stats["series"],
        stats["pages"],
        stats["tickers"],
        stats["rows_updated"],
        len(stats["errors"]),
    )
    return stats


async def _fetch_kalshi_trade_pages(
    service,
    ticker: str,
    *,
    per_page: int = 100,
    max_pages: int = 10,
) -> list[dict]:
    """Fetch paginated Kalshi trade history for a market ticker."""
    trades: list[dict] = []
    cursor = None
    for _ in range(max_pages):
        page, cursor = await service.get_market_trades(
            ticker,
            limit=per_page,
            cursor=cursor,
        )
        trades.extend(page)
        if not cursor or not page:
            break
    return trades


def _split_kalshi_trades_by_commence(
    outcome_id: int,
    trades: list[dict],
    commence,
) -> tuple[list[tuple[int, float, object]], bool, bool]:
    """Return valid pregame snapshots plus trade/commence availability flags."""
    from dateutil.parser import parse as _dt_parse

    pregame = []
    has_any_trade = False
    has_commence = commence is not None

    for trade in trades:
        has_any_trade = True
        try:
            price = float(trade.get("yes_price_dollars", 0))
            ts = _dt_parse(trade["created_time"])
        except Exception:
            continue
        if price <= 0 or price >= 1:
            continue
        if has_commence and ts < commence:
            pregame.append((outcome_id, price, ts))

    return pregame, has_any_trade, has_commence


def _trade_backfill_terminal(stats: dict) -> str:
    """Classify a trade-backfill run for the honest-verdict rail (#1515).

    CAL-P008 (#683). The run measured on 2026-08-07 fetched 500 markets, got 500
    empty responses, created 0 snapshots and was recorded as a SUCCESS, because
    the summary carried no terminal at all — so the classifier fell through to the
    legacy "it returned, so it ran" path. It had been doing that every six hours
    since May while a P0 stayed open on the number it was supposed to move.

    A run whose entire yield is empty responses is the signature of a window that
    no longer holds data. That is a FAILURE of this task's purpose even though
    nothing raised, and it must be able to go red on its own.
    """
    candidates = stats.get("candidates", 0)
    fetched = stats.get("fetched", 0)
    if not candidates:
        return "complete"
    if not fetched:
        # Budget or deadline stopped the run before it reached the API.
        return "partial"
    if stats.get("pregame_snaps", 0) == 0 and stats.get("api_empty", 0) >= fetched:
        return "failed"
    if fetched < candidates:
        return "partial"
    return "complete"


#: #683: outcome ids whose trade read got a 429 and is owed a retry. The cursor
#: walks past them, so without this carry a rate-limited candidate was skipped
#: until the next wrap — weeks later, inside a window that purges at 86 days.
_TRADE_BACKFILL_RETRY_KEY = "bainluck:trade_backfill_retry"
#: Ceiling on the carry so a long rate-limit storm cannot grow the key without
#: bound. Never enforced by dropping an id: when the carry is full, a refused
#: cursor candidate stops the run with the cursor held BEFORE it (resumable).
_TRADE_BACKFILL_RETRY_MAX = 5000
#: The pre-#683 fixed sleep, kept as the wait when Kalshi sends no Retry-After.
_TRADE_429_DEFAULT_WAIT_S = 5.0
#: The longest cooldown a run will wait out in place. A longer Retry-After is
#: honored by NOT asking again this run: the candidate is carried and the run
#: stops, so nothing is re-asked before the provider's cooldown ends.
_TRADE_429_MAX_WAIT_S = 30.0
#: Wall-clock epoch seconds before which no trade request may be sent. Kalshi's
#: Retry-After binds the NEXT trade request, whichever outcome it is for and
#: whichever caller sends it (`backfill_kalshi_trades` and backfill_winners
#: Phase 0 both run this function), so it is shared state, not a local sleep.
_TRADE_BACKFILL_COOLDOWN_KEY = "bainluck:trade_backfill_cooldown_until"


def _trade_cooldown_clock() -> float:
    """Wall clock for the shared cooldown (a seam so tests can move it)."""
    return datetime.now(timezone.utc).timestamp()


def _kalshi_trade_429_wait(exc: BaseException) -> float | None:
    """The cooldown Kalshi asked for after a 429, in seconds; ``None`` if not a 429.

    Reads ``Retry-After`` in both of its forms (delta-seconds and HTTP-date) and
    returns it UNCLAMPED above (floored at 0): whether the run can afford to
    wait is the caller's decision, and shortening the provider's cooldown would
    re-ask early. A 429 with no usable header gets the old fixed 5 s. An
    exception with no response object falls back to the old ``"429" in str(e)``
    test so nothing that read as a 429 before stops reading as one.
    """
    import math
    from email.utils import parsedate_to_datetime

    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status is None:
        return _TRADE_429_DEFAULT_WAIT_S if "429" in str(exc) else None
    if status != 429:
        return None

    raw = (response.headers.get("Retry-After") or "").strip()
    wait = _TRADE_429_DEFAULT_WAIT_S
    if raw:
        try:
            wait = float(raw)
        except ValueError:
            try:
                when = parsedate_to_datetime(raw)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                wait = (when - datetime.now(timezone.utc)).total_seconds()
            except (TypeError, ValueError, IndexError):
                wait = _TRADE_429_DEFAULT_WAIT_S
    if not math.isfinite(wait):
        wait = _TRADE_429_DEFAULT_WAIT_S
    return max(wait, 0.0)


def _load_trade_retry_ids(rc) -> list[int]:
    """The carried 429 ids, ascending. Unreadable carry reads as empty."""
    try:
        raw = rc.get(_TRADE_BACKFILL_RETRY_KEY)
        if not raw:
            return []
        return sorted({int(i) for i in json.loads(raw)})
    except Exception as e:
        logger.warning("Trade backfill: unreadable retry carry (%s), ignoring", e)
        return []


async def _backfill_trade_history(limit: int = 100, deadline: float | None = None):
    """Backfill trade history and tag outcomes with proven zero pre-game trading.

    Uses a Redis cursor to resume across runs, so successive 6h runs clear the
    329K backlog incrementally instead of restarting from scratch each time.

    #107: ``deadline`` (a ``time.monotonic()`` from the caller's cycle budget) makes
    the batch loop early-return at the cycle wall, not just at the local 480s cap —
    so a long run can't bust the soft limit mid-flight (resumable via the cursor).

    #683: the cursor only ever passes candidates this run actually ATTEMPTED, and
    is saved after each batch rather than once, up front, before any HTTP. A 429
    is waited out once (``Retry-After``, bounded by the remaining budget); a
    candidate still refused is carried in ``_TRADE_BACKFILL_RETRY_KEY`` and asked
    first next run, through the same in-window predicate. A 429 the run cannot
    wait out in place ends the HTTP pass and records the provider's cooldown in
    ``_TRADE_BACKFILL_COOLDOWN_KEY``; an invocation that starts inside it sends
    no trade request and moves neither the cursor nor the carry. A 429 is never
    counted as fetched, empty or no-pregame.
    """
    import asyncio
    from app.tasks.redis_state import get_redis_client

    from app.utils.kalshi_retention import (
        AT_RISK_AGE_DAYS,
        PROVABLY_PURGED_AGE_DAYS,
        is_at_risk,
    )
    # The canonical overwritable set: guess-family plus the soft/terminal winner
    # sources. Reused rather than redefined so this write cannot drift from the
    # ladder. It is strictly more conservative than `not is_downgrade(...)` for a
    # tier-1 write, which is the right direction for a capture-side observation.
    from app.utils.resolution_authority import OVERWRITABLE_WINNER_SOURCES_SQL

    stats = {
        "candidates": 0,
        "fetched": 0,
        "pregame_snaps": 0,
        "snapshots_skipped_duplicate": 0,
        "no_pregame": 0,
        "api_empty": 0,
        "missing_commence": 0,
        "trade_pages": 0,
        "expiring_soon": 0,
        "window_days": PROVABLY_PURGED_AGE_DAYS,
        "rate_limited": 0,
        "rate_limit_waits": 0,
        "retry_carried": 0,
        "errors": [],
    }

    _rc = get_redis_client()
    try:
        _cooldown_left = float(_rc.get(_TRADE_BACKFILL_COOLDOWN_KEY) or 0) - (
            _trade_cooldown_clock()
        )
    except (TypeError, ValueError):
        _cooldown_left = 0.0
    if _cooldown_left > 0:
        # Kalshi asked us not to send a trade request yet. Not one is sent, and
        # the cursor and the carry are left exactly as they are. Not green:
        # nothing was done, and the run says so.
        stats["cooldown_remaining_s"] = round(_cooldown_left, 1)
        stats["terminal"] = "partial"
        logger.info("Trade backfill: provider cooldown, %.0fs left; no requests", _cooldown_left)
        return stats

    _cursor_key = "bainluck:trade_backfill_cursor"
    _last_id = int(_rc.get(_cursor_key) or 0)
    _carried = _load_trade_retry_ids(_rc)
    # At most half the batch, so a long storm of carried 429s can never stall
    # the cursor walk; the rest stay carried for the run after.
    _retry_ask = _carried[: max(1, limit // 2)]

    try:
        async with get_task_session() as session:
            # CAL-P008 (#683): the candidate set is bounded to settlements Kalshi
            # can still answer for. Before this bound the walk ran oldest-id-first
            # through ~150K permanently-purged March rows, so every run spent its
            # whole budget on markets the API had dropped — measured 2026-08-07:
            # 500 candidates, 500 fetched, 500 empty, 0 snapshots, reported healthy.
            # Nothing tags a purged row, so it stayed a candidate forever and the
            # cursor wrapped straight back onto it. The recoverable window, which
            # is the only part with a deadline, was never reached.
            #
            # Fail-open on both edges: a NULL settlement time is still attempted,
            # and the bound is the UPPER observed purge age, so the uncertain
            # 74-86 day band is tried rather than written off.
            #
            # #683: one predicate, asked twice — once for carried 429 retries by
            # id, once for the cursor walk — so the two can never drift apart.
            candidate_sql = """
                    SELECT fo.id, fo.external_id,
                           COALESCE(e.commence_time, fm.commence_time),
                           COALESCE(fm.resolution_date, e.commence_time, fm.commence_time)
                    FROM futures_outcomes fo
                    JOIN futures_markets fm ON fm.id = fo.market_id
                    LEFT JOIN events e ON e.id = fm.event_id
                    WHERE fm.status = 'resolved'
                      AND fm.source = 'kalshi'
                      AND fo.external_id LIKE 'KX%%-%%-%%'
                      AND {id_clause}
                      AND COALESCE(fo.resolution_source, '') NOT IN
                          ('no_pregame_trading', 'did_not_play', 'withdrew')
                      AND (
                           COALESCE(fm.resolution_date, e.commence_time, fm.commence_time)
                               IS NULL
                           OR COALESCE(fm.resolution_date, e.commence_time, fm.commence_time)
                               >= now() - make_interval(days => :purge_days))
                      AND (
                           NOT EXISTS (
                               SELECT 1 FROM futures_odds_snapshots fos
                               WHERE fos.outcome_id = fo.id
                           )
                           OR fo.opening_probability IS NULL
                           OR fo.calibration_probability IS NULL
                           OR (fo.calibration_probability = fo.opening_probability
                               AND (fo.opening_probability >= 0.90
                                    OR fo.opening_probability <= 0.10)))
                    ORDER BY fo.id ASC
                    LIMIT :lim
                """

            async def _select(id_clause: str, params: dict, lim: int):
                if lim <= 0:
                    return []
                result = await session.execute(
                    text(candidate_sql.replace("{id_clause}", id_clause)),
                    {"lim": lim, "purge_days": PROVABLY_PURGED_AGE_DAYS, **params},
                )
                return result.fetchall()

            # Carried 429s first, re-checked against the same predicate: one that
            # aged past the window or got tagged since simply does not come back.
            retry_rows = (
                await _select("fo.id = ANY(:retry_ids)", {"retry_ids": _retry_ask}, limit)
                if _retry_ask
                else []
            )
            _retried = {r[0] for r in retry_rows}
            walk_rows = await _select(
                "fo.id > :last_id", {"last_id": _last_id}, limit - len(retry_rows)
            )
            # The walk has ended only when the cursor query itself came back
            # empty, not when every row it returned was already a carried retry.
            _walk_ended = len(retry_rows) < limit and not walk_rows
            cursor_rows = [r for r in walk_rows if r[0] not in _retried]
            rows = list(retry_rows) + cursor_rows
            candidates = [(r[0], r[1], r[2], False) for r in retry_rows] + [
                (r[0], r[1], r[2], True) for r in cursor_rows
            ]
            # Early warning: how much of this batch is about to become permanently
            # unrecoverable. A backfill that stalls turns this number into loss,
            # so it is reported every run rather than discovered ten weeks later.
            stats["expiring_soon"] = sum(1 for r in rows if is_at_risk(r[3]))
            stats["at_risk_days"] = AT_RISK_AGE_DAYS

        stats["candidates"] = len(candidates)
        stats["retry_carried"] = len(retry_rows)
        # Still owed after this run: every carried id not asked this run, plus the
        # asked ones the predicate returned (each is discarded once attempted).
        # An asked id the predicate dropped is no longer a candidate at all.
        pending_retry = (set(_carried) - set(_retry_ask)) | _retried
        deferred: set[int] = set()
        attempted_cursor_max = _last_id

        def _persist_progress() -> None:
            # Carry FIRST, cursor second. If the carry write fails the cursor has
            # not moved, so a refused id is still ahead of it; if the cursor write
            # fails after the carry landed, the id is asked twice — harmless, as
            # every write is idempotent. The other order loses the id.
            # Bounded by construction (a full carry stops the run instead of
            # deferring), so it is never sliced: slicing would drop an owed id.
            carry = sorted(pending_retry | deferred)
            if carry:
                _rc.setex(_TRADE_BACKFILL_RETRY_KEY, 86400 * 7, json.dumps(carry))
            else:
                _rc.delete(_TRADE_BACKFILL_RETRY_KEY)
            if attempted_cursor_max > _last_id:
                _rc.setex(_cursor_key, 86400 * 7, str(attempted_cursor_max))

        if _walk_ended:
            _rc.delete(_cursor_key)
            logger.info("Trade backfill: wrapped around, reset cursor")
        if not candidates:
            _persist_progress()
            # Nothing recoverable left to fetch IS this task's finished state, not
            # an idle no-op: the backlog inside the retention window is drained.
            stats["terminal"] = "complete"
            return stats

        logger.info(
            "Trade backfill: %d candidates (%d carried 429 retries, cursor from %d)",
            len(candidates),
            len(retry_rows),
            _last_id,
        )

        import gc
        import time as _time

        _start = _time.monotonic()
        BATCH = 10

        def _budget_left() -> float:
            if deadline and _time.monotonic() >= deadline:
                return 0.0
            now = _time.monotonic()
            left = 480 - (now - _start)
            if deadline:
                left = min(left, deadline - now)
            return left

        stopped = False
        for batch_start in range(0, len(candidates), BATCH):
            if _budget_left() <= 0:
                logger.info(
                    "Trade backfill: budget/deadline at %d/%d",
                    stats["fetched"],
                    len(candidates),
                )
                break

            batch = candidates[batch_start : batch_start + BATCH]

            # Fresh HTTP client per batch — prevents memory accumulation
            from app.services.kalshi_api import KalshiAPIService

            svc = KalshiAPIService()
            pregame_ids: list[int] = []
            no_pregame_ids: list[int] = []

            for oid, ticker, commence, from_cursor in batch:
                # A candidate never reached is never passed: the cursor and the
                # carry only move for ones attempted below.
                if _budget_left() <= 0:
                    stopped = True
                    break
                trades = None
                refused = False
                for _attempt in range(2):
                    try:
                        trades = await _fetch_kalshi_trade_pages(svc, ticker)
                        break
                    except Exception as e:
                        wait = _kalshi_trade_429_wait(e)
                        if wait is None:
                            stats["errors"].append(str(e)[:80])
                            break
                        can_wait = wait <= _TRADE_429_MAX_WAIT_S and wait < _budget_left()
                        if _attempt == 0 and can_wait:
                            stats["rate_limit_waits"] += 1
                            await asyncio.sleep(wait)
                            continue
                        # Still refused, or a cooldown this run cannot honor in
                        # place: owed, never empty. The cooldown binds the NEXT
                        # trade request for ANY outcome and from either caller, so
                        # it is recorded and the HTTP pass ends here.
                        refused = True
                        stats["rate_limited"] += 1
                        stats["errors"].append(str(e)[:80])
                        _rc.setex(
                            _TRADE_BACKFILL_COOLDOWN_KEY,
                            int(wait) + 2,
                            str(_trade_cooldown_clock() + wait),
                        )
                        stats["stopped_on_cooldown_s"] = wait
                        stopped = True
                        break
                if from_cursor:
                    if refused:
                        if len(pending_retry | deferred) >= _TRADE_BACKFILL_RETRY_MAX:
                            # Carry full: hold the cursor BEFORE this id and stop.
                            stats["retry_carry_full"] = True
                            stopped = True
                            break
                        deferred.add(oid)
                    attempted_cursor_max = max(attempted_cursor_max, oid)
                elif not refused:
                    pending_retry.discard(oid)
                if stopped:
                    break
                if trades is None:
                    continue
                stats["fetched"] += 1
                stats["trade_pages"] += max(1, (len(trades) + 99) // 100)

                if not trades:
                    stats["api_empty"] += 1
                    continue

                pregame, has_any, has_commence = _split_kalshi_trades_by_commence(
                    oid,
                    trades,
                    commence,
                )

                if pregame:
                    pregame_ids.append(oid)
                    inserted_pregame = 0
                    async with get_task_session() as session:
                        for snap_oid, price, ts in pregame:
                            res = await session.execute(
                                text("""
                                    INSERT INTO futures_odds_snapshots
                                        (outcome_id, bookmaker, probability, last_price, captured_at)
                                    SELECT CAST(:oid AS bigint), 'kalshi', :prob, :price, :ts
                                    WHERE NOT EXISTS (
                                        SELECT 1
                                        FROM futures_odds_snapshots fos
                                        WHERE fos.outcome_id = :oid
                                          AND fos.bookmaker = 'kalshi'
                                          AND fos.captured_at = :ts
                                    )
                                """),
                                {
                                    "oid": snap_oid,
                                    "prob": round(price, 6),
                                    "price": round(price, 4),
                                    "ts": ts,
                                },
                            )
                            rc = getattr(res, "rowcount", None)
                            inserted_pregame += rc if isinstance(rc, int) and rc >= 0 else 1
                        if inserted_pregame > 0:
                            from app.services.futures_chart_cache import (
                                mark_futures_chart_cache_dirty,
                            )

                            await mark_futures_chart_cache_dirty(
                                session,
                                [snap_oid for snap_oid, _, _ in pregame],
                                earliest_ts=min(ts for _, _, ts in pregame),
                            )
                        await session.commit()
                    stats["pregame_snaps"] += inserted_pregame
                    stats["snapshots_skipped_duplicate"] += max(
                        0, len(pregame) - inserted_pregame
                    )

                elif has_any and has_commence:
                    no_pregame_ids.append(oid)
                    stats["no_pregame"] += 1
                elif has_any:
                    stats["missing_commence"] += 1

            await svc.close()
            del svc

            # Batch DB updates
            if no_pregame_ids or pregame_ids:
                async with get_task_session() as session:
                    if no_pregame_ids:
                        # `no_pregame_trading` is a tier-1 TERMINAL source. Writing
                        # it over a tier-2/3 row (api_settlement, box_score, ...)
                        # is an authority DOWNGRADE that destroys a cited
                        # settlement to record a capture-side observation. The
                        # candidate predicate only excludes the three marker
                        # sources, so every authoritative row was reachable here.
                        # Guard at the write, per the resolution-authority ladder.
                        await session.execute(
                            text(f"""
                                UPDATE futures_outcomes
                                SET resolution_source = 'no_pregame_trading'
                                WHERE id = ANY(:ids)
                                  AND (resolution_source IS NULL
                                       OR resolution_source IN
                                          {OVERWRITABLE_WINNER_SOURCES_SQL})
                            """),
                            {"ids": no_pregame_ids},
                        )
                    if pregame_ids:
                        await session.execute(
                            text(
                                "UPDATE futures_outcomes SET calibration_probability = NULL WHERE id = ANY(:ids)"
                            ),
                            {"ids": pregame_ids},
                        )
                    await session.commit()

            # After the batch's writes, so a failed write leaves its candidates
            # ahead of the cursor to be asked again (every write is idempotent).
            _persist_progress()
            gc.collect()
            if stopped:
                logger.info(
                    "Trade backfill: budget/deadline at %d/%d",
                    stats["fetched"],
                    len(candidates),
                )
                break
            await asyncio.sleep(1)

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Trade backfill error: %s", e)

    stats.setdefault("terminal", _trade_backfill_terminal(stats))

    logger.info(
        "Trade backfill: %d candidates, %d fetched, %d pages, "
        "%d pregame_snaps, %d skipped_dup, %d no_pregame, %d missing_commence, "
        "%d api_empty, %d rate_limited (carried), %d errors",
        stats["candidates"],
        stats["fetched"],
        stats["trade_pages"],
        stats["pregame_snaps"],
        stats["snapshots_skipped_duplicate"],
        stats["no_pregame"],
        stats["missing_commence"],
        stats["api_empty"],
        stats["rate_limited"],
        len(stats["errors"]),
    )
    return stats


def _previous_price_stamp(mkt: dict, now: datetime) -> datetime | None:
    """When a settled market's ``previous_price_dollars`` is drawn (#12512).

    That price is read after trading ended, so it is stamped at the venue's
    close (else settlement) time, never ``open_time``. None means skip the row:
    a time still ahead of ``now`` is not a close, and clamping it to ``now``
    would add a new row on every run.
    """
    from dateutil.parser import parse as dt_parse

    for key in ("close_time", "settlement_ts"):
        raw = mkt.get(key)
        if not raw:
            continue
        try:
            stamp = dt_parse(raw)
        except (ValueError, TypeError, OverflowError):
            continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        if stamp <= now:
            return stamp
    return None


async def _backfill_candlestick_snapshots(limit: int = 5000, deadline: float | None = None):
    """Backfill previous_price snapshots for ALL settled Kalshi series.

    #107: ``deadline`` is an optional ``time.monotonic()`` timestamp (the CALLER's
    cycle budget). The internal 540s budget is absolute and ignores time already
    spent by the cycle, so a single long run busts the 840s soft limit mid-flight.
    When ``deadline`` is set, the series AND inner page loops early-return at it,
    so the budget guard actually fires (the work is resumable next cycle).

    Fetches settled events from the Kalshi API and creates snapshots from
    previous_price_dollars (the last real trade price before settlement).
    Unlike the regular settled events backfill which rotates through series
    with a cursor, this processes ALL series with unprocessed outcomes in
    one pass — designed for one-time catch-up.
    """
    import asyncio

    stats = {
        "series": 0,
        "events": 0,
        "snaps": 0,
        "snapshots_skipped_duplicate": 0,
        "winners": 0,
        "errors": [],
    }

    try:
        from app.services.kalshi_api import KalshiAPIService

        # CAL-P009 (#651): one measured horizon for every Kalshi recovery rail,
        # so they cannot disagree about when upstream data dies.
        from app.utils.kalshi_retention import PROVABLY_PURGED_AGE_DAYS

        service = KalshiAPIService()

        _IDLE_IN_TX_TIMEOUT_MS = 30_000
        async with open_task_session_with_idle_timeout(
            get_task_session,
            idle_in_transaction_session_timeout_ms=_IDLE_IN_TX_TIMEOUT_MS,
        ) as session:
            # Find series that still have outcomes needing better calibration
            sr = await session.execute(text("""
                    SELECT DISTINCT regexp_replace(fm.external_id, '-.*', '') AS prefix
                    FROM futures_markets fm
                    JOIN futures_outcomes fo ON fo.market_id = fm.id
                    WHERE fm.source = 'kalshi'
                      AND fm.status = 'resolved'
                      AND fm.external_id ~ '^KX'
                      -- CAL-P009 (#651): a series whose only remaining work is
                      -- provably purged is not "a series that needs work" — it is
                      -- the api_empty cohort the cursor comment below already
                      -- blames for starving later series. The rotation made the
                      -- starvation survivable; this stops it being generated.
                      -- Fail-open on a NULL settlement date.
                      AND (fm.resolution_date IS NULL
                           OR fm.resolution_date
                              >= now() - make_interval(days => :purge_days))
                      AND (
                          -- original: has an opening but missing/unmoved cal price
                          (fo.opening_probability IS NOT NULL
                           AND (fo.calibration_probability IS NULL
                                OR fo.calibration_probability = fo.opening_probability))
                          -- #138/#995 freeze-gap: resolved outcomes with NO snapshot
                          -- and NO opening (the gap-created markets) — Phase B fills
                          -- them by ticker regardless of opening, but the old series
                          -- filter (opening NOT NULL) skipped their series entirely.
                          OR (fo.calibration_probability IS NULL
                              AND NOT EXISTS (
                                  SELECT 1 FROM futures_odds_snapshots fos
                                  WHERE fos.outcome_id = fo.id
                              ))
                      )
                    ORDER BY 1
                """), {"purge_days": PROVABLY_PURGED_AGE_DAYS})
            series_list = [r[0] for r in sr.fetchall()]
            stats["series"] = len(series_list)

        # #16877: the read session above is now committed and closed so no
        # backend_xmin snapshot is held across Redis reads, Kalshi HTTP calls,
        # or backoff sleeps.
        _cursor_key = "kalshi:candlestick:series_cursor"
        try:
            from app.tasks.redis_state import get_redis_client
            _rc = get_redis_client()
            _cur = _rc.get(_cursor_key)
            if isinstance(_cur, bytes):
                _cur = _cur.decode()
        except Exception:
            _rc = None
            _cur = None
        if _cur and _cur in series_list:
            _i = series_list.index(_cur)
            series_list = series_list[_i + 1:] + series_list[: _i + 1]
        logger.info(
            "Previous-price backfill: %d series to process (resume after %s)",
            len(series_list), _cur or "<start>",
        )

        import time as _time

        _start = _time.monotonic()

        for series in series_list:
            # #107: stop at the cycle deadline (caller's budget) OR the local
            # 540s cap, whichever comes first — so this never busts the soft wall.
            if (deadline and _time.monotonic() >= deadline) or (
                _time.monotonic() - _start
            ) > 540:
                logger.info(
                    "Previous-price backfill: budget/deadline after %d series",
                    series_list.index(series),
                )
                break

            cursor = None
            for page in range(50):
                # #107 + #156: finer in-operation check against BOTH the
                # caller deadline and the local 540s cap — a single deep
                # series can paginate past the wall between series checks.
                if (deadline and _time.monotonic() >= deadline) or (
                    _time.monotonic() - _start
                ) > 540:
                    break
                try:
                    # #156 (gotcha #38): limit 200 -> 50. A 200-event nested-
                    # markets page holds the GIL ~67s inside orjson/json (the
                    # C decoder never releases it), freezing the event loop so
                    # the deadline timer can't fire -> SIGKILL/SoftTimeLimit
                    # before anything commits. A 50-event page decodes sub-
                    # second, so the budget checks above actually get to run.
                    events, cursor = await service.get_events(
                        status="settled",
                        series_ticker=series,
                        with_nested_markets=True,
                        limit=50,
                        cursor=cursor,
                    )
                except Exception as e:
                    if "429" in str(e):
                        await asyncio.sleep(5)
                        continue
                    stats["errors"].append(f"{series}: {e}")
                    break

                if not events:
                    break

                if (deadline and _time.monotonic() >= deadline) or (
                    _time.monotonic() - _start
                ) > 540:
                    break

                # Short write-only transaction per fetched page (#16877).
                _page_deadline_hit = False
                async with open_task_session_with_idle_timeout(
                    get_task_session,
                    idle_in_transaction_session_timeout_ms=_IDLE_IN_TX_TIMEOUT_MS,
                ) as session:
                    for ev in events:
                        if (deadline and _time.monotonic() >= deadline) or (
                            _time.monotonic() - _start
                        ) > 540:
                            _page_deadline_hit = True
                            break
                        stats["events"] += 1
                        for mkt in ev.get("markets") or []:
                            ticker = mkt.get("ticker", "")
                            result_val = mkt.get("result")
                            prev_str = mkt.get("previous_price_dollars")
                            vol = float(mkt.get("volume_fp") or 0)

                            # Phase A: resolve is_winner
                            #
                            # CAL-P1004: `result_val is not None` let `""` (still
                            # trading) and `"scalar"` (settles on a number) both
                            # through as `is_w = False`, onto `api_settlement`.
                            # Same defect as the two forward-capture writes, third
                            # copy in this file. The SQL is unchanged; only the
                            # decision that reaches it is.
                            is_w = gradeable_winner(mkt.get("status"), result_val)
                            if ticker and is_w is not None:
                                wr = await session.execute(
                                    text("""
                                        UPDATE futures_outcomes
                                        SET is_winner = :w, resolution_source = 'api_settlement',
                                            -- #5246 / CERT-2637. The grade is a BIND
                                            -- PARAM here, so the price has to follow the
                                            -- same param rather than a literal: two
                                            -- statements keyed off one `:w` cannot
                                            -- disagree, a literal could.
                                            current_probability = CASE WHEN :w THEN 1.0 ELSE 0.0 END,
                                            current_american_odds = NULL,
                                            price_changed_at = CASE
                                                WHEN current_probability IS DISTINCT FROM
                                                     CAST(CASE WHEN :w THEN 1.0 ELSE 0.0 END
                                                          AS numeric(7,6))
                                                THEN NOW() ELSE price_changed_at END
                                        WHERE external_id = :t
                                          AND (resolution_source IS NULL
                                               OR resolution_source IN
                                                   ('pass2_guess','binary_higher_wins','multi_max_prob'))
                                    """),
                                    {"w": is_w, "t": ticker},
                                )
                                stats["winners"] += wr.rowcount

                            # Phase B: create previous_price snapshot
                            if not prev_str or vol <= 0:
                                continue
                            try:
                                prev_p = float(prev_str)
                            except (ValueError, TypeError):
                                continue
                            if prev_p <= 0 or prev_p >= 1:
                                continue
                            snap_t = _previous_price_stamp(
                                mkt, datetime.now(timezone.utc)
                            )
                            if not snap_t:
                                continue

                            res = await session.execute(
                                text("""
                                    INSERT INTO futures_odds_snapshots
                                        (outcome_id, bookmaker, probability, last_price, captured_at)
                                    SELECT fo.id, 'kalshi', :prob, :price, :ts
                                    FROM futures_outcomes fo
                                    WHERE fo.external_id = :ticker
                                      AND NOT EXISTS (
                                          SELECT 1
                                          FROM futures_odds_snapshots fos
                                          WHERE fos.outcome_id = fo.id
                                            AND fos.bookmaker = 'kalshi'
                                            AND fos.captured_at = :ts
                                      )
                                """),
                                {
                                    "prob": round(prev_p, 6),
                                    "price": round(prev_p, 4),
                                    "ts": snap_t,
                                    "ticker": ticker,
                                },
                            )
                            rc = getattr(res, "rowcount", None)
                            inserted = rc if isinstance(rc, int) and rc >= 0 else 1
                            stats["snaps"] += inserted
                            stats["snapshots_skipped_duplicate"] += max(0, 1 - inserted)
                            if inserted > 0:
                                from app.services.futures_chart_cache import (
                                    mark_futures_chart_cache_dirty,
                                )

                                _oid_rows = (
                                    await session.execute(
                                        text(
                                            "SELECT id FROM futures_outcomes WHERE external_id = :ticker"
                                        ),
                                        {"ticker": ticker},
                                    )
                                ).all()
                                if _oid_rows:
                                    await mark_futures_chart_cache_dirty(
                                        session,
                                        [int(r[0]) for r in _oid_rows if r and r[0] is not None],
                                        earliest_ts=snap_t,
                                    )

                    await session.commit()

                if _page_deadline_hit or not cursor:
                    break
                await asyncio.sleep(0.5)

            # #156: advance the resumable cursor only when this series drained
            # within budget. If we ran out of time mid-series, leave the cursor
            # where it was so the next run resumes HERE rather than skipping the
            # series' remaining pages until a full rotation later.
            _within_budget = not (
                (deadline and _time.monotonic() >= deadline)
                or (_time.monotonic() - _start) > 540
            )
            if _rc is not None and _within_budget:
                try:
                    _rc.set(_cursor_key, series, ex=7 * 86400)
                except Exception:
                    # Best-effort cursor update: if Redis is unavailable, leave
                    # the previous cursor in place so the series retries next run
                    # without aborting committed backfill progress.
                    pass

        # Reset cal_prob for outcomes that got new data (short standalone tx, #16877).
        async with open_task_session_with_idle_timeout(
            get_task_session,
            idle_in_transaction_session_timeout_ms=_IDLE_IN_TX_TIMEOUT_MS,
        ) as session:
            await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET calibration_probability = NULL
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.source = 'kalshi'
                      AND fm.status = 'resolved'
                      AND fo.calibration_probability = fo.opening_probability
                      AND fo.opening_probability IS NOT NULL
                """))
            await session.commit()

    except SoftTimeLimitExceeded:
        # #156: per-page commits already banked partial progress and the cursor
        # was advanced per fully-drained series — so a soft-limit hit is a clean
        # partial run, not a failure. Return the stats gathered so far.
        stats["errors"].append("soft_time_limit — partial progress committed")
        logger.warning(
            "Previous-price backfill hit soft_time_limit; partial progress committed"
        )
    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Previous-price backfill error: %s", e)

    logger.info(
        "Previous-price backfill: %d series, %d events, %d snaps, %d skipped_dup, %d winners, %d errors",
        stats["series"],
        stats["events"],
        stats["snaps"],
        stats["snapshots_skipped_duplicate"],
        stats["winners"],
        len(stats["errors"]),
    )
    return stats


def _order_settled_scan_list(
    priority: list[str],
    all_series: list[str],
    partial_settled: set[str],
    cursor_pos: int,
    window: int = 100,
    boost_cap: int = 40,
) -> tuple[list[str], int]:
    """Build the scheduled settled-events scan order (Queue #230 de-starvation).

    Order: priority series first, then actively-settling non-priority series
    ("partial-settled" = a series carrying BOTH resolved and open kalshi markets)
    boosted ahead of the rotation window, then the cursor-rotated remainder.

    A partial-settled series is one where a just-concluded event is likely
    waiting to be finished — e.g. a major whose winner market is stuck
    ``status='open'`` (gotcha #33) while its sibling markets already resolved.
    Boosting these means they settle within one run instead of waiting up to the
    full ~38-run rotation (the THOC26 / "won't settle" class). The signal is
    DB-truth (our own resolved/open mix), so it is immune to Kalshi's unreliable
    future-dated ``resolution_date``/``commence_time`` (gotcha #14) that would
    defeat a date-based heuristic.

    ``boost_cap`` bounds the front-load so peak-season mixed-state series cannot
    consume the whole time budget; the cursor still advances every run, so cold
    (never-settled) series are not starved. Returns ``(check_list, next_pos)``.
    """
    priority_set = set(priority)
    non_priority = [s for s in all_series if s not in priority_set]
    rotated = non_priority[cursor_pos:] + non_priority[:cursor_pos]
    next_pos = (cursor_pos + window) % max(len(non_priority), 1)
    boost = [s for s in non_priority if s in partial_settled][:boost_cap]
    boost_set = set(boost)
    win = [s for s in rotated if s not in boost_set][:window]
    return list(priority) + boost + win, next_pos


_FUTURES_OUTCOMES_EXTERNAL_ID_IDX_FLAG = "bainluck:idx:futures_outcomes_external_id"


async def _ensure_futures_outcomes_external_id_index():
    """Best-effort: build the missing btree index on ``futures_outcomes(external_id)``.

    The settled-events backfill runs several UPDATEs per page filtering
    ``futures_outcomes.external_id = ANY(:tickers)``. ``futures_outcomes`` has
    ~1.23M rows and had NO index on ``external_id`` (only PK, ``market_id``, the
    composite unique ``(market_id, external_id)`` — which cannot serve an
    ``external_id``-only lookup — and a trigram on ``name``). Every such UPDATE
    seq-scanned 1.23M rows and tripped the 90s ``statement_timeout``. This index
    lets the existing ``external_id = ANY(...)`` predicate use an index scan.

    gotcha #31: we do NOT create this index in an Alembic migration. Heroku's
    release phase has a ~5min timeout and ``CREATE INDEX CONCURRENTLY`` on a
    large table hangs it → full outage. A Celery worker has no release timeout,
    so we build it here at task runtime. ``CONCURRENTLY`` also cannot run inside
    a transaction block, so we use a SEPARATE autocommit connection (never the
    task's transactional session).

    #1197/#39: the guard flag goes through the bounded ``get_redis_client()`` so
    a hung Redis can't freeze this async task. A failure anywhere here only means
    the seq scan persists this run; we log and return — it must NEVER raise into
    the backfill.
    """
    from app.tasks.base import _get_task_engine
    from app.tasks.redis_state import get_redis_client

    _rc = None
    try:
        _rc = get_redis_client()
        if _rc is not None and _rc.get(_FUTURES_OUTCOMES_EXTERNAL_ID_IDX_FLAG):
            # Already built on a prior run — skip instantly.
            return
    except Exception:
        # Redis unavailable → fall through and attempt the build best-effort.
        _rc = None

    engine = _get_task_engine()
    try:
        # CONCURRENTLY must run outside a transaction → AUTOCOMMIT connection.
        async with engine.connect() as conn:
            conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
            await conn.execute(text(
                "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
                "ix_futures_outcomes_external_id ON futures_outcomes (external_id)"
            ))
        logger.info("futures_outcomes(external_id) index ensured (settled backfill)")
        # Long TTL (30 days) so subsequent runs skip the DDL round-trip entirely.
        if _rc is not None:
            try:
                _rc.setex(_FUTURES_OUTCOMES_EXTERNAL_ID_IDX_FLAG, 30 * 24 * 3600, "1")
            except Exception:
                pass
    except Exception as exc:
        # Never let index-build failure break the backfill (gotcha #31 rationale).
        logger.warning(
            "Could not ensure futures_outcomes(external_id) index; "
            "settled backfill may seq-scan this run: %s", exc,
        )
    finally:
        try:
            await engine.dispose()
        except Exception:
            pass


# #12042: events per settled page. Each event arrives with every nested market,
# so a 200-event page of a dense prop series is tens of thousands of market dicts
# held at once, plus the per-page ticker lists built from them, on a worker whose
# two children share a 512 MB quota. Since the Nov 11 switch (144-A) the worker
# was killed (R15) at every scheduled slot of this task while it was in flight,
# and it logged no success in three days. A smaller page bounds that peak; the
# page cap and the empty-page exit scale with it, so one run still reads each
# series as deep as before.
_SETTLED_PAGE_EVENTS = 25
_SETTLED_PAGES_PER_SERIES = 200 * 200 // _SETTLED_PAGE_EVENTS
_SETTLED_EMPTY_PAGE_EXIT = 5 * 200 // _SETTLED_PAGE_EVENTS


async def _backfill_from_settled_events(limit: int = 5000, only_series: list[str] | None = None):
    """Recover historical prices and fix market status from Kalshi settled events.

    Two-phase approach:
    Phase 1 (status resolution): Scan ALL series and update market status
      to 'resolved' for any Kalshi market appearing in the settled events API.
      This runs unconditionally — no limit, no early exit. Ensures the
      calibration pipeline, is_winner backfill, and candlestick backfill
      can process these markets.
    Phase 2 (snapshot backfill): Create closing-price snapshots for outcomes
      that have no snapshots at all. Respects the limit parameter.

    ``only_series`` (Queue #227 Item 2, gotcha #33/#35): a targeted trigger can
    pin the scan to specific series prefixes (e.g. the Open's ``KXPGA*``) to
    settle an already-concluded event NOW — within the ~2-3mo capture window —
    instead of waiting for the ~38-run rotation to reach it. Matches by
    case-insensitive prefix so ``["KXPGA"]`` catches KXPGAR1LEAD/KXPGATOP5/… .
    Bypasses the rotating cursor; scheduled runs (only_series=None) are unchanged.
    """
    import asyncio
    from app.models.models import FuturesOddsSnapshot, FuturesOutcome

    stats = {
        "events_scanned": 0,
        "markets_matched": 0,
        "snapshots_created": 0,
        "snapshots_skipped_duplicate": 0,
        "opening_set": 0,
        "markets_resolved": 0,
        "api_pages": 0,
        "api_empty": 0,
        "errors": [],
    }

    # #969 CRITICAL (consec=5, 0 completions/24h): INSTRUMENT-FIRST. The task
    # busts its 900s soft limit but the guards (statement_timeout, _MAX_SECONDS,
    # fetch deadline) are all present — so the op eating the budget is UNKNOWN.
    # This phase marker (same play that cracked #995) records the sub-phase live
    # at the SoftTimeLimit raise; the next run names the exact culprit before any
    # fix. Do NOT assume fetch (#128 already bounded the shared HTTP client).
    import time as _ks_time
    _ks_started = _ks_time.monotonic()
    _KS_PHASE_KEY = "bainluck:kalshi_settled:phase"
    _KS_PHASE_OWNER_KEY = _KS_PHASE_KEY + ":owner"  # #1280 Item 3
    _ks_boot_id = ""
    try:
        from app.tasks.redis_state import (
            get_redis_client as _ks_get_rc,
            get_worker_boot_id as _ks_get_boot_id,
        )
        _ks_rc = _ks_get_rc()
        _ks_boot_id = _ks_get_boot_id()
    except Exception:
        _ks_rc = None

    def _mark_ks(phase: str):
        if _ks_rc is None:
            return
        try:
            _ks_rc.setex(
                _KS_PHASE_KEY, 7200,
                f"{phase}@{_ks_time.monotonic() - _ks_started:.0f}s",
            )
            # #1280 Item 3: stamp the owning worker generation (see poll_kalshi).
            _ks_rc.setex(_KS_PHASE_OWNER_KEY, 7200, _ks_boot_id)
        except Exception:
            pass

    # Ensure the futures_outcomes(external_id) index exists BEFORE any of the
    # per-page UPDATEs (which filter external_id = ANY(:tickers)) run. Done on a
    # SEPARATE autocommit connection so it is not itself killed by the 90s
    # statement_timeout set below, and never fails the backfill (gotcha #31).
    await _ensure_futures_outcomes_external_id_index()

    _mark_ks("series_discovery")
    # Dynamically discover all Kalshi series with unresolved markets
    # instead of a hardcoded list that misses esports, baseball HR, soccer BTTS, etc.
    async with get_task_session() as session:
        series_result = await session.execute(text("""
                SELECT regexp_replace(external_id, '-.*', '') AS series_prefix,
                       bool_or(status = 'resolved') AS has_resolved,
                       bool_or(status = 'open') AS has_open
                FROM futures_markets
                WHERE source = 'kalshi'
                  AND status IN ('open', 'resolved')
                  AND external_id ~ '^KX'
                GROUP BY 1
                ORDER BY 1
            """))
        _series_rows = series_result.all()
        SERIES_PREFIXES = [r[0] for r in _series_rows]
        # #230 de-starvation: series carrying BOTH resolved and open kalshi
        # markets are actively settling — a just-concluded event (e.g. a major
        # whose winner market is stuck status='open', gotcha #33) is likely
        # waiting inside. These get boosted ahead of the scheduled rotation.
        _partial_settled = {r[0] for r in _series_rows if r[1] and r[2]}
    # #227 Item 2: a targeted trigger pins the scan to specific series prefixes
    # (case-insensitive prefix match) so an already-settled event is recovered
    # NOW rather than on the rotation. Scheduled runs pass nothing → unchanged.
    if only_series:
        _wanted = tuple(s.strip().upper() for s in only_series if s and s.strip())
        if _wanted:
            SERIES_PREFIXES = [s for s in SERIES_PREFIXES if s.upper().startswith(_wanted)]
            logger.info(
                "Settled events: only_series=%s → %d matching prefixes",
                list(_wanted), len(SERIES_PREFIXES),
            )
    logger.info("Settled events: discovered %d series prefixes", len(SERIES_PREFIXES))

    try:
        from app.services.kalshi_api import KalshiAPIService
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        service = KalshiAPIService()
        try:
            # #969-Q109b: bound the longest single uninterrupted DB op. The
            # _MAX_SECONDS loop guard + the get_events deadline were NOT enough —
            # the task still busted the 900s wall in the trigger test (run
            # b03a6be8 SoftTimeLimit @ 18:17Z). Fetches are capped at the 30s HTTP
            # timeout, so the only thing that can run uninterrupted for the
            # observed ~285-480s past the guard is a single SQL statement/commit
            # blocking on a lock held by the live Kalshi poller (gotcha #6/#13:
            # per-market commits to dodge deadlocks). A loop-boundary guard cannot
            # interrupt a hung DB op; only a DB timeout can. statement_timeout
            # caps any single statement and lock_timeout fails a blocked commit
            # fast, so the work stays under the loop guard instead of into the
            # soft wall. A timeout raises -> caught below -> graceful return +
            # cursor resume.
            #
            # #4482: on the connection, so the per-market commits below cannot
            # lose it — this is the task whose measured overrun was 285-480s.
            async with get_task_session(
                statement_timeout_ms=90_000, lock_timeout_ms=20_000
            ) as session:
                total_snapshots = 0

                # Process priority series first, then rotate through all others
                # using a Redis-persisted cursor (full coverage every ~38 runs).
                import time as _time

                _start_time = _time.monotonic()
                # Budget under the 900s soft limit. History: 720 (#107) -> 600
                # (#969 inner page-loop guard) -> 420. The #969-Queue109 trigger
                # test PROVED the deadline-bounded fetch keeps the task under the
                # wall (885s, success, no SoftTimeLimit — outage broken), but the
                # 600s budget left only a ~15s margin: a catch-up run does ~61
                # sequential Kalshi fetches whose accumulated latency overran the
                # guard by ~285s before the loops broke. The deadline bounds each
                # fetch's RETRY span, but the per-page work past the guard isn't
                # individually bounded, so widen the margin to absorb it (420 +
                # ~285 overhang ~= 705s, ~195s under the wall). Drains a little
                # less per cycle; the per-series cursor resumes next run.
                _MAX_SECONDS = 420

                from app.tasks.redis_state import get_redis_client

                _rc = get_redis_client()

                _PRIORITY_SERIES = [
                    # Ordered by remaining pass2_guess count (June 3)
                    "KXNCAAMBTOTAL",
                    "KXNCAAMBSPREAD",
                    "KXNCAABBGAME",
                    "KXNBATEAMTOTAL",
                    "KXNBAREB",
                    "KXNBAPTS",
                    "KXNBAAST",
                    "KXNBATOTAL",
                    "KXMLBHRR",
                    "KXMLBTB",
                    "KXNBAGAME",
                    "KXNBASPREAD",
                    "KXNBA3PT",
                    "KXNBA2HWINNER",
                    "KXNHLPTS",
                    "KXNHLGOAL",
                    "KXNHLAST",
                    "KXNHLGAME",
                    "KXMLBSTGAME",
                    "KXMLBSTSPREAD",
                    "KXMLBSTTOTAL",
                    "KXMLBHIT",
                    "KXMLBHR",
                    "KXMLBKS",
                    "KXNCAAMBGAME",
                    "KXNCAAMB1HTOTAL",
                    "KXNCAAMB1HWINNER",
                    "KXNCAAMB1HSPREAD",
                    "KXNCAAWBGAME",
                    "KXNHLSAVES",
                    "KXNHLANYGOAL",
                    "KXNHLFIRSTGOAL",
                    "KXNFLGAME",
                    "KXNFLSPREAD",
                    "KXNFLTOTAL",
                    "KXATPCHALLENGERMATCH",
                    "KXATPSETWINNER",
                    "KXCS2MAP",
                    "KXCS2GAME",
                    "KXNASDAQ100U",
                    "KXINXU",
                ]

                if only_series:
                    # #227 Item 2: a targeted trigger scans ONLY the filtered
                    # series — bypass the priority list + rotating cursor so the
                    # whole budget goes to the requested event (e.g. the Open's
                    # KXPGA* props), not the hardcoded NBA/NHL priority set.
                    check_list = list(SERIES_PREFIXES)
                else:
                    _series_cursor_key = "bainluck:settled_series_cursor"
                    _cursor_pos = int(_rc.get(_series_cursor_key) or 0)
                    # #230: boost actively-settling ('partial-settled') non-
                    # priority series ahead of the rotation window so overdue
                    # settlements (the THOC26 stuck-open class) are captured
                    # within one run, not after the full ~38-run rotation.
                    check_list, _next_pos = _order_settled_scan_list(
                        _PRIORITY_SERIES, SERIES_PREFIXES, _partial_settled, _cursor_pos
                    )
                    _rc.setex(_series_cursor_key, 86400 * 14, str(_next_pos))

                # Just use the check_list directly — the early exit per series
                # handles the case where a series has no work. Avoids the slow
                # regexp + correlated subquery that was causing SoftTimeLimitExceeded.
                series_needing_work = list(check_list)

                logger.info(
                    "Settled events: %d series need work (checked %d of %d): %s",
                    len(series_needing_work),
                    len(check_list),
                    len(SERIES_PREFIXES),
                    series_needing_work[:5],
                )

                if not series_needing_work:
                    return stats

                _needs_work_tickers = None  # disabled — batch UPDATEs filter in SQL

                for series in series_needing_work:
                    if (_time.monotonic() - _start_time) > _MAX_SECONDS:
                        logger.info(
                            "Settled events: time budget exhausted after %d series",
                            series_needing_work.index(series),
                        )
                        break

                    # Resume pagination from where last run left off
                    _cursor_key = f"bainluck:settled_cursor:{series}"
                    cursor = _rc.get(_cursor_key)
                    if cursor:
                        cursor = (
                            cursor.decode() if isinstance(cursor, bytes) else cursor
                        )
                    series_resolved = 0
                    series_snapshots = 0
                    _empty_pages = 0

                    for page_num in range(_SETTLED_PAGES_PER_SERIES):
                        _page_t0 = _time.monotonic()  # #969 diag: per-page timing
                        # #969: inner time-budget guard. The outer per-series
                        # check (above) wasn't enough — a single deep series can
                        # paginate (up to 200 pages) past the 900s soft wall
                        # mid-loop, which is what kept this task in a ~5.5-day
                        # SoftTimeLimitExceeded outage. The per-series cursor is
                        # already persisted each page (below), so break here and
                        # the next cron resumes this series mid-pagination; the
                        # top-of-series check then breaks the series loop too.
                        if (_time.monotonic() - _start_time) > _MAX_SECONDS:
                            logger.info(
                                "Settled events: time budget hit mid-series %s at "
                                "page %d (cursor persisted, resumes next cron)",
                                series,
                                page_num,
                            )
                            break
                        # #969: pass the budget deadline INTO the fetch and
                        # remember THIS page's cursor. The page-top guard only
                        # bounds BETWEEN pages — the fetch span itself (network +
                        # 429 backoff, caller-3 × internal-4 retries) could burn
                        # ~165s and overrun the 900s wall. Bounding it here is the
                        # inner-op fix (margin-widening alone already failed).
                        _deadline = _start_time + _MAX_SECONDS
                        _page_cursor = cursor
                        _mark_ks(f"fetch:{series}:p{page_num}")
                        for _retry in range(3):
                            if (_time.monotonic() - _start_time) > _MAX_SECONDS:
                                break
                            try:
                                events, cursor = await service.get_events(
                                    status="settled",
                                    series_ticker=series,
                                    with_nested_markets=True,
                                    limit=_SETTLED_PAGE_EVENTS,
                                    cursor=cursor,
                                    deadline=_deadline,
                                )
                                break
                            except Exception as api_err:
                                if "429" in str(api_err):
                                    _rem = _deadline - _time.monotonic()
                                    if _rem <= 0:
                                        break
                                    await asyncio.sleep(min(5 * (_retry + 1), 10, _rem))
                                    continue
                                raise
                        stats["api_pages"] += 1
                        _fetch_dur = _time.monotonic() - _page_t0  # #969 diag

                        # #969: if the fetch consumed the budget, persist THIS
                        # page's cursor (re-fetch+reprocess is idempotent — all
                        # writes are UPSERT/ON CONFLICT/status-guarded) and stop
                        # BEFORE the heavy per-page SQL, which has no internal
                        # guard and would push this iteration past the hard wall.
                        if (_time.monotonic() - _start_time) > _MAX_SECONDS:
                            if _page_cursor:
                                _rc.setex(_cursor_key, 86400 * 7, _page_cursor)
                            logger.info(
                                "Settled events: budget consumed during fetch of "
                                "%s page %d (cursor persisted, resumes next cron)",
                                series,
                                page_num,
                            )
                            break

                        if not events:
                            break

                        page_tickers = []
                        for event_data in events:
                            stats["events_scanned"] += 1
                            for mkt in event_data.get("markets") or []:
                                ticker = mkt.get("ticker", "")
                                if ticker:
                                    page_tickers.append(ticker)

                        if not page_tickers:
                            if not cursor:
                                break
                            continue

                        _mark_ks(f"sql:{series}:p{page_num}")
                        # --- Phase 1: Always resolve market status ---
                        resolve_result = await session.execute(
                            text("""
                                UPDATE futures_markets
                                SET status = 'resolved',
                                    settled_at = COALESCE(settled_at, NOW())
                                WHERE source = 'kalshi'
                                  AND status != 'resolved'
                                  AND id IN (
                                      SELECT fo.market_id
                                      FROM futures_outcomes fo
                                      WHERE fo.external_id = ANY(:tickers)
                                  )
                            """),
                            {"tickers": page_tickers},
                        )
                        if resolve_result.rowcount > 0:
                            series_resolved += resolve_result.rowcount
                            stats["markets_resolved"] += resolve_result.rowcount

                        # --- Phase 1.5: Batch resolve is_winner from settlement ---
                        #
                        # CAL-P1004 — THE BULK FABRICATOR. This partition read
                        # `if result_val is None: continue` and then sent
                        # EVERYTHING that was not the literal "yes" to
                        # `no_tickers`, so `""` (still trading at the venue) and
                        # `"scalar"` (settles on a number, not a side) were batch
                        # UPDATEd to `is_winner = false, resolution_source =
                        # 'api_settlement'` — the top authority rung, thousands of
                        # tickers per run, which `is_downgrade` then protects from
                        # any later correction. The venue probe of 2026-09-04 found
                        # 111 of 120 sampled losing legs still `status=active
                        # result=""` and 8 more `finalized result="yes"`; zero were
                        # real losses. `gradeable_winner` is three-state, and its
                        # None means this ticker joins NEITHER list.
                        yes_tickers = []
                        no_tickers = []
                        for event_data in events:
                            for mkt in event_data.get("markets") or []:
                                ticker = mkt.get("ticker", "")
                                won = gradeable_winner(
                                    mkt.get("status"), mkt.get("result")
                                )
                                if not ticker or won is None:
                                    continue
                                (yes_tickers if won else no_tickers).append(ticker)

                        page_resolved = 0
                        if yes_tickers:
                            r_yes = await session.execute(
                                text("""
                                    UPDATE futures_outcomes fo
                                    SET is_winner = true, resolution_source = 'api_settlement',
                                        """ + settled_price_set_sql(SETTLED_YES_PRICE) + """
                                    FROM futures_markets fm
                                    WHERE fo.market_id = fm.id AND fm.source = 'kalshi'
                                      AND fo.external_id = ANY(:tickers)
                                      AND (fo.resolution_source IS NULL
                                           OR fo.resolution_source IN
                                               ('pass2_guess', 'binary_higher_wins',
                                                'multi_max_prob', 'clean_resolution',
                                                'pass2_loser', 'pass3_threshold'))
                                """),
                                {"tickers": yes_tickers},
                            )
                            page_resolved += r_yes.rowcount

                        if no_tickers:
                            r_no = await session.execute(
                                text("""
                                    UPDATE futures_outcomes fo
                                    SET is_winner = false, resolution_source = 'api_settlement',
                                        """ + settled_price_set_sql(SETTLED_NO_PRICE) + """
                                    FROM futures_markets fm
                                    WHERE fo.market_id = fm.id AND fm.source = 'kalshi'
                                      AND fo.external_id = ANY(:tickers)
                                      AND (fo.resolution_source IS NULL
                                           OR fo.resolution_source IN
                                               ('pass2_guess', 'binary_higher_wins',
                                                'multi_max_prob', 'clean_resolution',
                                                'pass2_loser', 'pass3_threshold'))
                                """),
                                {"tickers": no_tickers},
                            )
                            page_resolved += r_no.rowcount

                        stats["is_winner_resolved"] = (
                            stats.get("is_winner_resolved", 0) + page_resolved
                        )
                        # --- Phase 1.6: Store per-outcome volume ---
                        vol_tickers = []
                        vol_values = []
                        vol_rows = 0
                        for event_data in events:
                            for mkt in event_data.get("markets") or []:
                                ticker = mkt.get("ticker", "")
                                vol_raw = mkt.get("volume_fp")
                                if ticker and vol_raw is not None:
                                    try:
                                        vol_tickers.append(ticker)
                                        vol_values.append(int(float(vol_raw)))
                                    except (ValueError, TypeError):
                                        pass
                        if vol_tickers:
                            # Batch UPDATE using unnest for performance
                            # (10K+ individual UPDATEs per page was too slow)
                            vr = await session.execute(
                                text("""
                                    UPDATE futures_outcomes fo
                                    SET volume = v.vol
                                    FROM unnest(CAST(:tickers AS text[]), CAST(:volumes AS int[])) AS v(tk, vol)
                                    WHERE fo.external_id = v.tk
                                """),
                                {"tickers": vol_tickers, "volumes": vol_values},
                            )
                            vol_rows = vr.rowcount
                            await session.commit()
                            stats["volume_set"] = stats.get("volume_set", 0) + vol_rows
                            if vol_rows > 0 and stats.get("volume_set", 0) <= vol_rows:
                                logger.info(
                                    "Phase 1.6: set volume on %d outcomes (attempted %d tickers)",
                                    vol_rows,
                                    len(vol_tickers),
                                )

                        # --- Phase 2: Snapshot backfill (respects limit) ---
                        if total_snapshots < limit:
                            matched = await session.execute(
                                text("""
                                    SELECT fo.id, fo.external_id,
                                           fo.opening_probability
                                    FROM futures_outcomes fo
                                    JOIN futures_markets fm ON fo.market_id = fm.id
                                    WHERE fo.external_id = ANY(:tickers)
                                      AND fm.source = 'kalshi'
                                      AND fo.calibration_probability IS NULL
                                      AND NOT EXISTS (
                                          SELECT 1 FROM futures_odds_snapshots fos
                                          WHERE fos.outcome_id = fo.id
                                      )
                                """),
                                {"tickers": page_tickers},
                            )
                            needs_snap = {r.external_id: r for r in matched.fetchall()}

                            # #969: BATCH the per-page snapshot writes. The old
                            # code issued one single-row INSERT + one single-row
                            # UPDATE per market — hundreds/thousands of sequential
                            # round-trips per page. statement_timeout=90s never
                            # tripped (each was fast) but the LOOP ran ~847s on a
                            # deep series (KXMLBHRR:p0), busting the 900s wall →
                            # consec=5 CRITICAL. Collect the rows, then issue
                            # chunked multi-row INSERT + one unnest UPDATE so a
                            # page costs a handful of round-trips, not thousands.
                            from dateutil.parser import parse as dt_parse

                            from app.utils.latest_observation import (
                                clamp_capture_stamp,
                            )

                            _remaining = limit - total_snapshots
                            snap_rows = []
                            opening_rows = []  # (id, price, ts)
                            for event_data in events:
                                if len(snap_rows) >= _remaining:
                                    break
                                for mkt in event_data.get("markets") or []:
                                    if len(snap_rows) >= _remaining:
                                        break
                                    ticker = mkt.get("ticker", "")
                                    if ticker not in needs_snap:
                                        continue

                                    row = needs_snap[ticker]
                                    last_price_str = mkt.get("last_price_dollars")
                                    close_time_str = mkt.get("close_time") or mkt.get(
                                        "expiration_time"
                                    )

                                    if not last_price_str:
                                        stats["api_empty"] += 1
                                        continue

                                    try:
                                        price = float(last_price_str)
                                    except (ValueError, TypeError):
                                        continue

                                    if price <= 0 or price >= 1:
                                        continue

                                    # #5511: `close_time` is absent often enough
                                    # that the `expiration_time` fallback above
                                    # fires, and that field is the LATEST
                                    # POSSIBLE expiry — a settled market can
                                    # carry one days out. Three production rows
                                    # were stamped 14.4h into the FUTURE this
                                    # way, which wins the `observed_at` max and
                                    # renders as maximally fresh. Clamp; never
                                    # post-date an observation.
                                    _now = datetime.now(timezone.utc)
                                    try:
                                        captured = clamp_capture_stamp(
                                            dt_parse(close_time_str)
                                            if close_time_str
                                            else None,
                                            _now,
                                        )
                                    except Exception:
                                        captured = _now

                                    snap_rows.append(
                                        {
                                            "outcome_id": row.id,
                                            "bookmaker": "kalshi",
                                            "probability": round(price, 6),
                                            "last_price": round(price, 4),
                                            "captured_at": captured,
                                        }
                                    )
                                    if row.opening_probability is None:
                                        opening_rows.append((row.id, price, captured))

                            from app.utils.futures_snapshot_dedup import filter_new_snapshot_rows

                            # Filter out exact `(outcome_id, bookmaker, captured_at)` copies (#14164)
                            # before chunked multi-row insert (~500 rows/stmt keeps well
                            # under the ~65k bind-param ceiling: 5 cols × 500).
                            new_snap_rows = await filter_new_snapshot_rows(session, snap_rows)
                            for _ci in range(0, len(new_snap_rows), 500):
                                _chunk = new_snap_rows[_ci:_ci + 500]
                                await session.execute(
                                    pg_insert(FuturesOddsSnapshot)
                                    .values(_chunk)
                                    .on_conflict_do_nothing()
                                )
                            _n_snaps = len(new_snap_rows)
                            stats["snapshots_created"] += _n_snaps
                            stats["snapshots_skipped_duplicate"] += (
                                len(snap_rows) - _n_snaps
                            )
                            series_snapshots += _n_snaps
                            total_snapshots += _n_snaps
                            if new_snap_rows:
                                from app.services.futures_chart_cache import (
                                    mark_futures_chart_cache_dirty,
                                )

                                await mark_futures_chart_cache_dirty(
                                    session,
                                    [r["outcome_id"] for r in new_snap_rows],
                                    earliest_ts=min(r["captured_at"] for r in new_snap_rows),
                                )

                            # One unnest UPDATE for opening_probability (only rows
                            # still NULL) instead of a single-row UPDATE each.
                            if opening_rows:
                                await session.execute(
                                    text("""
                                        UPDATE futures_outcomes fo
                                        SET opening_probability = v.price,
                                            opening_captured_at = v.ts
                                        FROM unnest(
                                            CAST(:ids AS bigint[]),
                                            CAST(:prices AS double precision[]),
                                            CAST(:ts AS timestamptz[])
                                        ) AS v(id, price, ts)
                                        WHERE fo.id = v.id
                                          AND fo.opening_probability IS NULL
                                    """),
                                    {
                                        "ids": [r[0] for r in opening_rows],
                                        "prices": [r[1] for r in opening_rows],
                                        "ts": [r[2] for r in opening_rows],
                                    },
                                )
                                stats["opening_set"] += len(opening_rows)

                        # --- Phase 2.5: previous_price snapshot backfill ---
                        # Settled markets have previous_price_dollars — the last
                        # real trade price before settlement. Much better than
                        # opening (extreme placeholder) or last_price (settlement).
                        # #12512: stamped at the close, not open_time, which drew
                        # a post-close price before the market had traded.
                        prev_inserts = []
                        for event_data in events:
                            for mkt in event_data.get("markets") or []:
                                ticker = mkt.get("ticker", "")
                                prev_str = mkt.get("previous_price_dollars")
                                vol = float(mkt.get("volume_fp") or 0)
                                if not ticker or not prev_str or vol <= 0:
                                    continue
                                try:
                                    prev_p = float(prev_str)
                                except (ValueError, TypeError):
                                    continue
                                if prev_p <= 0 or prev_p >= 1:
                                    continue
                                prev_inserts.append((ticker, prev_p, mkt))

                        if prev_inserts:
                            # #969: batch the prev-price inserts into ONE
                            # unnest-joined INSERT...SELECT instead of one INSERT
                            # per ticker (the second sequential loop that, with
                            # Phase 2 above, ran the page to ~847s). Parse
                            # timestamps first; skip rows with no usable close.
                            _pv_tickers, _pv_probs, _pv_prices, _pv_ts = [], [], [], []
                            for ticker, prev_p, mkt in prev_inserts:
                                snap_t = _previous_price_stamp(
                                    mkt, datetime.now(timezone.utc)
                                )
                                if not snap_t:
                                    continue
                                _pv_tickers.append(ticker)
                                _pv_probs.append(round(prev_p, 6))
                                _pv_prices.append(round(prev_p, 4))
                                _pv_ts.append(snap_t)
                            if _pv_tickers:
                                res_pv = await session.execute(
                                    text("""
                                        INSERT INTO futures_odds_snapshots
                                            (outcome_id, bookmaker, probability,
                                             last_price, captured_at)
                                        SELECT DISTINCT ON (fo.id, v.ts)
                                            fo.id, 'kalshi', v.prob, v.price, v.ts
                                        FROM unnest(
                                            CAST(:tickers AS text[]),
                                            CAST(:probs AS double precision[]),
                                            CAST(:prices AS double precision[]),
                                            CAST(:ts AS timestamptz[])
                                        ) AS v(tk, prob, price, ts)
                                        JOIN futures_outcomes fo
                                          ON fo.external_id = v.tk
                                        WHERE NOT EXISTS (
                                            SELECT 1
                                            FROM futures_odds_snapshots fos
                                            WHERE fos.outcome_id = fo.id
                                              AND fos.bookmaker = 'kalshi'
                                              AND fos.captured_at = v.ts
                                        )
                                    """),
                                    {
                                        "tickers": _pv_tickers,
                                        "probs": _pv_probs,
                                        "prices": _pv_prices,
                                        "ts": _pv_ts,
                                    },
                                )
                                pv_rc = getattr(res_pv, "rowcount", None)
                                pv_inserted = (
                                    pv_rc
                                    if isinstance(pv_rc, int) and pv_rc >= 0
                                    else len(_pv_tickers)
                                )
                                stats["prev_price_snaps"] = (
                                    stats.get("prev_price_snaps", 0) + pv_inserted
                                )
                                stats["snapshots_skipped_duplicate"] += max(
                                    0, len(_pv_tickers) - pv_inserted
                                )
                                if pv_inserted > 0:
                                    from app.services.futures_chart_cache import (
                                        mark_futures_chart_cache_dirty,
                                    )

                                    pv_oid_rows = (
                                        await session.execute(
                                            text(
                                                "SELECT id FROM futures_outcomes WHERE external_id = ANY(:tickers)"
                                            ),
                                            {"tickers": _pv_tickers},
                                        )
                                    ).all()
                                    await mark_futures_chart_cache_dirty(
                                        session,
                                        [int(r[0]) for r in pv_oid_rows if r and r[0] is not None],
                                        earliest_ts=min(_pv_ts),
                                    )
                            else:
                                stats["prev_price_snaps"] = stats.get(
                                    "prev_price_snaps", 0
                                )
                            # Reset cal_prob so Part A recomputes with new data
                            prev_tickers = [t for t, _, _ in prev_inserts]
                            await session.execute(
                                text("""
                                    UPDATE futures_outcomes
                                    SET calibration_probability = NULL
                                    WHERE external_id = ANY(:tickers)
                                      AND calibration_probability IS NOT NULL
                                """),
                                {"tickers": prev_tickers},
                            )

                        # Phase 3 merged into Phase 1.5 above (same batch UPDATEs)
                        winners_set = page_resolved
                        stats.setdefault("winners_resolved", 0)
                        stats["winners_resolved"] += winners_set

                        await session.commit()

                        # #969 diag: per-page timing so a single log pull shows
                        # WHERE the ~900s goes (fetch vs SQL) and whether the
                        # _MAX_SECONDS guard is firing. Remove once #969 closes.
                        _now = _time.monotonic()
                        logger.info(
                            "settled-diag s=%s p=%d elapsed=%.0f fetch=%.1f "
                            "page_total=%.1f sql=%.1f ev=%d resolved=%d snaps=%d",
                            series, page_num, _now - _start_time, _fetch_dur,
                            _now - _page_t0, (_now - _page_t0) - _fetch_dur,
                            len(events), page_resolved, series_snapshots,
                        )

                        # Track consecutive empty pages for early exit
                        page_useful = (
                            page_resolved > 0
                            or resolve_result.rowcount > 0
                            or winners_set > 0
                            or vol_rows > 0
                        )
                        if page_useful:
                            _empty_pages = 0
                        else:
                            _empty_pages += 1

                        if not cursor:
                            _rc.delete(_cursor_key)
                            break
                        # Early exit: 5 consecutive pages with 0 results
                        if _empty_pages >= _SETTLED_EMPTY_PAGE_EXIT:
                            logger.info(
                                "Settled events: %s early exit after %d empty pages at page %d",
                                series,
                                _empty_pages,
                                page_num,
                            )
                            _rc.setex(_cursor_key, 86400 * 7, cursor)
                            break
                        _rc.setex(_cursor_key, 86400 * 7, cursor)
                        # #12042: the pause scales with the page, so a series
                        # pauses as long per 200 events as it did before.
                        await asyncio.sleep(0.1 * _SETTLED_PAGE_EVENTS / 200)

                    if (
                        series_resolved > 0
                        or series_snapshots > 0
                        or stats.get("winners_resolved", 0) > 0
                    ):
                        logger.info(
                            "Settled events: series=%s resolved=%d snapshots=%d winners=%d",
                            series,
                            series_resolved,
                            series_snapshots,
                            stats.get("winners_resolved", 0),
                        )

                _mark_ks("done")

        finally:
            await service.close()

    except Exception as e:
        logger.error("Settled events backfill error: %s", e)
        stats["errors"].append(f"task_error: {str(e)[:200]}")

    return stats


# #138/#995: the creation freeze ran 2026-06-09 → 2026-07-08 (gotcha #38, the
# 29-day #995 freeze). Markets that opened AND settled inside it were never
# created by the frozen open-poll, and _backfill_from_settled_events only UPDATES
# existing markets — so ~10K settled markets (incl. Wimbledon early rounds) are
# invisible. This targeted pass CREATES them from the settled-events API.
from datetime import datetime as _dt, timezone as _tz

_GAP_CREATE_START = _dt(2026, 6, 9, tzinfo=_tz.utc)


async def _backfill_settled_gap_creation(
    limit: int = 1500, deadline: float | None = None,
    only_series: list[str] | None = None,
):
    """Create Kalshi markets that opened+settled during the creation-freeze gap.

    Iterates settled events per series (newest-first, own resumable cursor) and,
    for any event whose close_time is in/after the freeze window AND whose
    event_ticker has no FuturesMarket yet, creates the market + outcomes with
    status='resolved', is_winner from the settlement `result`, last price, and
    volume. calibration_probability + price snapshots are left for the existing
    Phase-2 / candlestick / calibration passes, which require the market to EXIST
    (gotcha #33).

    Isolated from the budget-fragile #969 settled task on purpose. Bounded
    (per-run creation cap `limit` + time budget), resumable (per-series cursor),
    idempotent (ON CONFLICT DO NOTHING on the market — never disturbs an existing
    row). gotchas #33/#34/#35/#36.
    """
    import asyncio
    import time as _time
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.utils.market_label_normalization import compute_market_tier
    from app.services.kalshi_api import KalshiAPIService
    from app.tasks.redis_state import get_redis_client

    stats = {
        "series_scanned": 0,
        "events_seen": 0,
        "markets_created": 0,
        "outcomes_created": 0,
        "skipped_pre_gap": 0,
        "skipped_existing": 0,
        "api_pages": 0,
        "errors": [],
    }

    _start = _time.monotonic()
    _MAX_SECONDS = 300  # well under any beat soft limit; resumes via cursor
    _rc = get_redis_client()

    # Discover Kalshi series. DB-derived is the base, but a category NEVER once
    # ingested has ZERO rows here → invisible → zero-by-omission (the "hand-built
    # net has holes" class, #174 Item 2). So UNION the SOURCE's own full series
    # listing (`get_series`, crypto-excluded) so gap-creation can create series
    # with no prior DB rows. Bounded (≤8 listing pages, cheap non-nested responses)
    # and fallback-safe: any enumeration failure keeps the DB-only set unchanged.
    async with get_task_session() as session:
        series_rows = await session.execute(text("""
            SELECT DISTINCT regexp_replace(external_id, '-.*', '') AS series_prefix
            FROM futures_markets
            WHERE source = 'kalshi' AND external_id ~ '^KX'
            ORDER BY 1
        """))
        all_series = [r[0] for r in series_rows.all()]

    _db_series_count = len(all_series)
    try:
        from app.services.kalshi_api import KalshiAPIService as _KAS
        from app.utils.settled_recovery import extract_series_tickers

        _enum_service = _KAS()
        _source_rows: list[dict] = []
        _cursor = None
        for _pg in range(8):  # ≤1600 series; series listing is tiny (no nested)
            if (_time.monotonic() - _start) > (_MAX_SECONDS * 0.4):
                break  # never let enumeration eat the creation budget
            _rows, _cursor = await _enum_service.get_series(cursor=_cursor)
            _source_rows.extend(_rows or [])
            if not _cursor:
                break
        _source_series = extract_series_tickers(_source_rows)
        if _source_series:
            _existing = set(all_series)
            all_series = all_series + [s for s in _source_series if s not in _existing]
            logger.info(
                "Gap-creation series: %d DB-derived + %d new from source listing "
                "= %d total (category-agnostic)",
                _db_series_count, len(all_series) - _db_series_count, len(all_series),
            )
    except Exception as _enum_err:
        logger.warning(
            "Gap-creation source enumeration failed (%s) — using %d DB-derived series",
            _enum_err, _db_series_count,
        )

    if not all_series:
        return stats

    # #173/#1024: a targeted trigger can pin the scan to specific series (e.g.
    # KXUFCFIGHT/KXBOXING) to recover an already-settled card NOW instead of
    # waiting for the rotation to reach it. Bypasses the rotating cursor entirely
    # (idempotent ON CONFLICT DO NOTHING makes a re-scan cheap).
    if only_series:
        _wanted = {s.strip().upper() for s in only_series if s and s.strip()}
        check_list = [s for s in all_series if s.upper() in _wanted]
    else:
        # Rotate through series across runs with a dedicated cursor.
        _cur_key = "bainluck:gap_create_series_cursor"
        _pos = int(_rc.get(_cur_key) or 0) % max(len(all_series), 1)
        rotated = all_series[_pos:] + all_series[:_pos]
        check_list = rotated[:120]
        _rc.setex(_cur_key, 86400 * 14, str((_pos + 120) % max(len(all_series), 1)))

    service = KalshiAPIService()
    try:
        # #4482: on the connection — the series loop below commits as it creates.
        async with get_task_session(
            statement_timeout_ms=60_000, lock_timeout_ms=15_000
        ) as session:

            for series in check_list:
                if (_time.monotonic() - _start) > _MAX_SECONDS:
                    break
                if stats["markets_created"] >= limit:
                    break
                stats["series_scanned"] += 1

                _series_cur_key = f"bainluck:gap_create_cursor:{series}"
                cursor = _rc.get(_series_cur_key)
                if isinstance(cursor, bytes):
                    cursor = cursor.decode()

                for _page in range(50):
                    if (_time.monotonic() - _start) > _MAX_SECONDS:
                        break
                    if stats["markets_created"] >= limit:
                        break
                    _dl = _start + _MAX_SECONDS
                    _page_cursor = cursor
                    try:
                        events, cursor = await service.get_events(
                            status="settled",
                            series_ticker=series,
                            with_nested_markets=True,
                            limit=200,
                            cursor=cursor,
                            deadline=_dl,
                        )
                    except Exception as api_err:
                        if "429" in str(api_err):
                            await asyncio.sleep(3)
                            continue
                        stats["errors"].append(f"{series}: {str(api_err)[:120]}")
                        break
                    stats["api_pages"] += 1
                    if not events:
                        break

                    # Which event_tickers on this page already exist?
                    page_ets = [e.get("event_ticker") for e in events if e.get("event_ticker")]
                    existing = set()
                    if page_ets:
                        ex = await session.execute(text("""
                            SELECT external_id FROM futures_markets
                            WHERE source = 'kalshi' AND external_id = ANY(:ets)
                        """), {"ets": page_ets})
                        existing = {r[0] for r in ex.all()}

                    _reached_old = False
                    for event_data in events:
                        stats["events_seen"] += 1
                        et = event_data.get("event_ticker")
                        if not et or et in existing:
                            stats["skipped_existing"] += 1
                            continue
                        try:
                            created = await _create_settled_market(
                                session, service, event_data, pg_insert,
                                FuturesMarket, FuturesOutcome, compute_market_tier,
                                stats,
                            )
                            if created == "pre_gap":
                                stats["skipped_pre_gap"] += 1
                        except Exception as ce:
                            stats["errors"].append(f"{et}: {str(ce)[:120]}")
                        if stats["markets_created"] >= limit:
                            break

                    await session.commit()
                    # Persist cursor after each committed page (resume-safe).
                    if cursor:
                        _rc.setex(_series_cur_key, 86400 * 7, cursor)
                    else:
                        _rc.delete(_series_cur_key)
                        break

        if stats["markets_created"]:
            logger.info(
                "Gap-creation: created %d markets / %d outcomes across %d series "
                "(pre_gap skipped %d, existing %d)",
                stats["markets_created"], stats["outcomes_created"],
                stats["series_scanned"], stats["skipped_pre_gap"],
                stats["skipped_existing"],
            )
    except Exception as e:
        logger.error("Gap-creation backfill error: %s", e)
        stats["errors"].append(f"task_error: {str(e)[:200]}")
    finally:
        await service.close()

    return stats


async def _create_settled_market(
    session, service, event_data, pg_insert,
    FuturesMarket, FuturesOutcome, compute_market_tier, stats,
):
    """Create one settled Kalshi event as a resolved FuturesMarket + outcomes.

    Returns "created", "pre_gap" (settled before the freeze window — skipped), or
    "skip". Idempotent: ON CONFLICT DO NOTHING on the market.
    """
    from app.utils.odds_math import probability_to_american

    event = service._parse_event(event_data)
    if not event or not event.markets:
        return "skip"

    # Only recover markets that settled in/after the freeze window — the gap
    # cohort. Older settled history is out of scope (and largely already present).
    close_times = [m.close_time for m in event.markets if m.close_time]
    max_close = max(close_times) if close_times else None
    if max_close is None or max_close < _GAP_CREATE_START:
        return "pre_gap"

    category = _kalshi_category_to_internal(event.category)
    # #7012, CERT-3087. THE SECOND WRITER, and the reason this line is not just
    # the poller's line copied. `backfill_settled_gap_creation` is beat-scheduled
    # and active, and it INSERTS `llm_sport_category` — so a classifier repaired
    # only at the poll site leaves a live path minting exactly the rows the ship
    # claims to have stopped. Measured on the headline specimen at the writer
    # level: without this, `KXKRAKENBANKPUBLIC-27JAN01` is created `hockey`.
    #
    # The evidence is free here for the same reason it is free there — the tag
    # lookup is cached per series and short-circuits without a call for a mapped
    # ticker, which is most of this backfill's population.
    series_meta = await _resolve_series_tag_result(service, event.event_ticker)
    sport_category = _categorize_kalshi_market(
        event.title,
        event.category,
        event.event_ticker,
        series_tag=series_meta.tag,
        series_category=series_meta.category,
        # CERT-3089: the SECOND writer. Wired here as well as at the poll site
        # because this one INSERTS too — a fail-closed rule applied at one of
        # two creation paths is not a fail-closed rule.
        series_evidence_unresolved=not series_meta.resolved,
    )
    if sport_category == "crypto" or category == "crypto":
        return "skip"

    game_sport = _is_kalshi_game_ticker(event.event_ticker)
    if game_sport and len(event.markets) >= 1:
        m0 = event.markets[0]
        market_name = _build_game_market_name(
            event_title=event.title,
            event_ticker=event.event_ticker,
            market_title=m0.title,
            yes_sub_title=m0.yes_sub_title,
            no_sub_title=m0.no_sub_title,
            sport_label=game_sport,
        )
    else:
        market_name = event.title

    # #3511: the THIRD commence writer, and the last one still deriving its own
    # date. #3433 replaced exactly this `min(close_times)` in both poll branches
    # with `_kalshi_commence_time`, which prefers the venue's own
    # `occurrence_datetime` — when the thing happens — bounded by `occ <= close`.
    # Gap-create kept the old shape, so every settled row it minted was dated by
    # when Kalshi PAID OUT. Measured at the venue 2026-09-06 (notice 26a:
    # `/events?status=settled&series_ticker=…&with_nested_markets=true`, which
    # carries `occurrence_datetime` on every nested market), over a random 24-row
    # sample of this path's own recent output: 8 move earlier, by 9 minutes to
    # **32.7 hours**, and none move later — `KXATPEXACTMATCH-26AUG24NARCIN` is
    # stored at Aug 26 01:40Z for a match the venue times at Aug 24 17:00Z, two
    # days wrong. It reaches the reader because 260 of the 1,488 linked
    # gap-created rows have an Event carrying this exact instant as its own
    # commence_time.
    #
    # The `occ <= close` bound is doing real work on settled events, not just
    # outrights: a settled market's close_time has COLLAPSED to its settlement
    # instant while `occurrence_datetime` has not, so an occurrence can land
    # AFTER its own close (`KXLOLGAME-26AUG231900FLYDIG`: occ 03:00Z, close
    # 00:19Z). Those keep the close, unchanged from today.
    commence_time = _kalshi_commence_time(
        event.markets,
        is_game=bool(game_sport),
        is_dated_fixture=_is_dated_fixture_ticker(event.event_ticker),
    )
    # CAL-P989 (#2660/#1818): the SECOND writer. This gap-create path had its own
    # copy of `max(expiration_time)`, so fixing only the poller would have left the
    # codebase with two derivations — one reading the venue's legal backstop and one
    # reading when trading stopped — and every row this path creates carrying the
    # wrong date. Same pure function as the poller, deliberately.
    _gap_window = derive_resolution_window(
        event.markets,
        single_contest=bool(game_sport)
        or _is_dated_fixture_ticker(event.event_ticker),
    )
    resolution_date = _gap_window.resolution_date
    expiration_time = _gap_window.expiration_time

    try:
        market_tier = compute_market_tier(
            market_name, category, sport_category=sport_category
        )
    except Exception:
        market_tier = None

    total_volume = sum(m.volume or 0 for m in event.markets) or None
    metadata = {"kalshi_event_ticker": event.event_ticker, "gap_created": True}
    if event.title:
        metadata["event_title"] = event.title
    # #9383: same label as the poller, so a settled threshold row reads
    # "Over 2.5 maps — won", not "Yes — won".
    _threshold = single_leg_threshold_label(event.markets)
    if _threshold:
        metadata[THRESHOLD_LABEL_KEY] = _threshold

    market_stmt = (
        pg_insert(FuturesMarket)
        .values(
            source="kalshi",
            external_id=event.event_ticker,
            name=market_name[:300],
            category=category,
            llm_sport_category=sport_category,
            market_tier=market_tier,
            mutually_exclusive=event.mutually_exclusive,
            commence_time=commence_time,
            resolution_date=resolution_date,
            expiration_time=expiration_time,
            status="resolved",
            group_id=f"kalshi:{event.event_ticker}",
            volume=total_volume,
            market_metadata=metadata,
        )
        .on_conflict_do_nothing(index_elements=["source", "external_id"])
        .returning(FuturesMarket.id)
    )
    res = await session.execute(market_stmt)
    market_id = res.scalar_one_or_none()
    if market_id is None:
        # Lost a race with the poll — the market now exists; leave it alone.
        return "skip"
    stats["markets_created"] += 1

    # #4246: this was a second, hand-inlined copy of `_kalshi_outcome_name`'s
    # ladder, so a ban added to the helper was not a ban — the settled-events
    # backfill would keep minting the names the poll had just stopped minting.
    # One helper, one ladder. #4316 makes that one helper the SET-level one, so
    # a settled card cannot show one string against five different results.
    settled_names = kalshi_outcome_names(event.title, event.markets)
    for m in event.markets:
        outcome_name = settled_names[m.ticker]
        prob = m.last_price if (m.last_price and 0 < m.last_price < 1) else None
        american = probability_to_american(prob) if prob else None
        # CAL-P1004 (#1852 forward half) — the same fabricated loss as the poll's
        # forward capture, one rung worse: `is_winner = m.result == "yes"` was
        # UNCONDITIONAL, so `result=""` (active) and `result="scalar"`
        # (ungradeable) both landed as a declared LOSS. `""` landed it with a NULL
        # `resolution_source` and `"scalar"` landed it with `api_settlement`, which
        # is why the population splits the way production measures it
        # (47,795 `api_settlement` + 15,834 NULL-source losing legs on OPEN markets,
        # 2026-09-04). `gradeable_winner` is three-state: None means the venue has
        # not answered, and neither column is written at all.
        graded_cols = graded_columns(m.status, m.result)
        # CAL-P1004R (CERT-948). The INSERT arm must name the pair EXPLICITLY,
        # because `**graded_cols` contributes nothing when the venue is silent
        # and `futures_outcomes.is_winner` carries both `default=False` and
        # `server_default=text("false")` (models.py). An omitted column is not
        # an absent grade — it is the column default, so the row being born was
        # still recorded as a declared LOSS while `on_conflict_do_nothing`
        # correctly protected every row that already existed. Ungraded now
        # stores SQL NULL on both columns: "the venue has not answered" is a
        # value we write, not a value we decline to write.
        # #5246 / CERT-2637. This path CREATES rows that are already graded, so
        # it can mint the defect rather than merely fail to fix it: without this,
        # a settled leg is born holding `last_price` — the last number anyone
        # paid for a contract that is over — and no poll can ever correct it.
        # When the venue has answered, the price IS the answer.
        if graded_cols:
            prob = 1.0 if graded_cols["is_winner"] else 0.0
            american = None
        base_stmt = pg_insert(FuturesOutcome).values(
            market_id=market_id,
            external_id=m.ticker,
            name=(outcome_name or m.ticker)[:300],
            current_probability=prob,
            current_american_odds=american,
            volume=int(m.volume) if m.volume is not None else None,
            is_winner=graded_cols.get("is_winner"),
            resolution_source=graded_cols.get("resolution_source"),
        )
        # The conflict path is a RESOLUTION write or it is nothing. Splatting an
        # empty `graded_cols` into `set_` would have left `last_updated =
        # func.now()` standing alone — a bare touch-stamp on a row where nothing
        # changed, which is #2024's exact surface, and
        # `tests/test_futures_stamp_semantics.py` caught it in CI: its census of
        # poll touch-stamps went 5 -> 6 because this block stopped naming
        # `resolution_source`. The census was right, so the semantics are fixed
        # rather than the count bumped. An ungraded re-run now touches the row
        # not at all, so it cannot refresh the staleness gate `routes/playoffs.py`
        # drops outcomes on either.
        if graded_cols:
            out_stmt = base_stmt.on_conflict_do_update(
                index_elements=["market_id", "external_id"],
                set_={
                    "is_winner": graded_cols["is_winner"],
                    "resolution_source": graded_cols["resolution_source"],
                    "last_updated": func.now(),
                    # #5246: the conflict path is a RESOLUTION write, so it
                    # carries the resolved price too. `price_changed_at` goes
                    # through the shared #2024 predicate rather than a second
                    # copy of it.
                    "current_probability": prob,
                    "current_american_odds": None,
                    "price_changed_at": price_changed_at_value(
                        FuturesOutcome.current_probability,
                        FuturesOutcome.price_changed_at,
                        prob,
                    ),
                },
            )
        else:
            out_stmt = base_stmt.on_conflict_do_nothing(
                index_elements=["market_id", "external_id"]
            )
        await session.execute(out_stmt)
        stats["outcomes_created"] += 1

    return "created"


KALSHI_HISTORY_CONSECUTIVE_FETCH_ERROR_STOP = 3
KALSHI_HISTORY_BUDGET_S = 720.0


async def _backfill_kalshi_price_history(
    limit: int = 500,
    mode: str = "resolved_zero",
):
    """Backfill historical price data for Kalshi outcomes.

    Modes:
      resolved_zero — resolved markets with zero snapshots (calibration).
      open_sparse   — open/active feed-visible markets with no snapshots
                      in the last 7 days (chart quality for Discover).
      pregame_gap   — #5612: markets we first saw AFTER first pitch, whose
                      "opened at" is therefore blank or itself an in-play
                      price. Delegated to
                      :func:`_backfill_kalshi_pregame_openings`, which asks a
                      different question of the same API and is kept separate
                      so the two calibration modes above are untouched.

    Uses the Kalshi batch candlesticks API (GET /markets/candlesticks)
    to fetch hourly price history.  The old per-market endpoint
    (GET /markets/{ticker}/candlesticks) was deprecated and returns 404.
    """
    if mode == "pregame_gap":
        return await _backfill_kalshi_pregame_openings(limit=limit)

    import asyncio
    from app.models.models import FuturesOddsSnapshot

    stats = {
        "mode": mode,
        "outcomes_processed": 0,
        "outcomes_skipped": 0,
        "snapshots_created": 0,
        "snapshots_skipped_duplicate": 0,
        "api_empty": 0,
        "errors": [],
    }

    try:
        # CAL-P009 (#651): one measured horizon for every Kalshi recovery rail,
        # so they cannot disagree about when upstream data dies.
        from app.utils.kalshi_retention import PROVABLY_PURGED_AGE_DAYS
        from app.services.kalshi_api import KalshiAPIService

        async with get_task_session() as session:
            if mode == "open_sparse":
                result = await session.execute(
                    text("""
                        SELECT fo.id AS outcome_id, fo.external_id AS ticker,
                               fm.external_id AS event_ticker
                        FROM futures_outcomes fo
                        JOIN futures_markets fm ON fo.market_id = fm.id
                        WHERE fm.source = 'kalshi'
                          AND fm.status IN ('open', 'active')
                          AND (fm.image_url IS NOT NULL
                               OR fm.hook_description IS NOT NULL)
                          AND NOT EXISTS (
                              SELECT 1 FROM futures_odds_snapshots fos
                              WHERE fos.outcome_id = fo.id
                                AND fos.captured_at > NOW() - INTERVAL '7 days'
                          )
                        ORDER BY fm.updated_at DESC
                        LIMIT :limit
                    """),
                    {"limit": limit},
                )
            else:
                result = await session.execute(
                    text("""
                        SELECT fo.id AS outcome_id, fo.external_id AS ticker,
                               fm.external_id AS event_ticker
                        FROM futures_outcomes fo
                        JOIN futures_markets fm ON fo.market_id = fm.id
                        WHERE fm.source = 'kalshi'
                          AND fm.status = 'resolved'
                          AND (
                              NOT EXISTS (
                                  SELECT 1 FROM futures_odds_snapshots fos
                                  WHERE fos.outcome_id = fo.id
                              )
                              OR fo.opening_probability IS NULL
                          )
                          -- CAL-P009 (#651): the FLOOR that #152's sort was
                          -- missing. Oldest-first was chosen to reach the edge
                          -- cohort before it expires (comment below), but with no
                          -- lower bound it starts at rows that crossed the cliff
                          -- MONTHS ago and never arrives at the edge at all —
                          -- measured 2026-08-07, every probed market settled
                          -- before ~2026-05-20 returns 200 with zero candles.
                          -- Ordering was never the bug; the missing floor was.
                          -- Fail-open: NULL settlement dates stay candidates.
                          AND (fm.resolution_date IS NULL
                               OR fm.resolution_date
                                  >= now() - make_interval(days => :purge_days))
                        -- #152 Item 2 (Queue #151 flag): oldest-resolved FIRST so
                        -- the drain harvests the 2-3mo EDGE cohort before it crosses
                        -- the ~2-3mo candlestick cliff (gotcha #35 — Kalshi MARKET
                        -- data is permanently lost after that window). DESC kept
                        -- re-harvesting the freshest (safe) cohort and never reached
                        -- the edge before it expired. Correct, and now bounded: with
                        -- the floor above, "oldest" means oldest STILL-RECOVERABLE.
                        ORDER BY fm.resolution_date ASC NULLS LAST
                        LIMIT :limit
                    """),
                    {"limit": limit, "purge_days": PROVABLY_PURGED_AGE_DAYS},
                )
            outcomes = result.fetchall()

            if not outcomes:
                return {**stats, "status": "nothing_to_backfill"}

            logger.info("Kalshi price history backfill: %d outcomes", len(outcomes))
            # #10090: no transaction spans a network call. The roster rows are
            # plain tuples, so end the read before the first candle request.
            await session.commit()

            service = KalshiAPIService()
            loop_deadline = time.monotonic() + KALSHI_HISTORY_BUDGET_S
            consecutive_fetch_errors = 0
            try:
                from sqlalchemy.dialects.postgresql import insert as pg_insert

                for row in outcomes:
                    if time.monotonic() >= loop_deadline:
                        stats["stopped_reason"] = "deadline"
                        break
                    try:
                        candles = await service.get_market_candlesticks(
                            ticker=row.ticker,
                            period_interval=60,
                        )
                    except Exception as e:
                        stats["errors"].append(f"{row.ticker}: {str(e)[:80]}")
                        consecutive_fetch_errors += 1
                        if consecutive_fetch_errors >= KALSHI_HISTORY_CONSECUTIVE_FETCH_ERROR_STOP:
                            stats["stopped_reason"] = "consecutive_fetch_errors"
                            break
                        continue
                    consecutive_fetch_errors = 0

                    if not candles:
                        stats["api_empty"] += 1
                        continue

                    batch_values = []
                    for c in candles:
                        ts = c.get("t")
                        prob = c.get("yes_price")
                        if ts is None or prob is None:
                            continue
                        prob = float(prob)
                        if prob <= 0 or prob >= 1:
                            continue
                        captured = datetime.fromtimestamp(ts, tz=timezone.utc)
                        batch_values.append(
                            {
                                "outcome_id": row.outcome_id,
                                "bookmaker": "kalshi",
                                "probability": round(prob, 6),
                                "last_price": round(prob, 4),
                                "captured_at": captured,
                            }
                        )

                    if batch_values:
                        # #10090: this outcome's writes commit before the next
                        # candle request. Committing every 50 outcomes held the
                        # opening UPDATEs' row locks across 50 HTTP round
                        # trips. A failed write rolls back this outcome alone;
                        # its siblings stand (Hot List #42).
                        try:
                            from app.utils.futures_snapshot_dedup import filter_new_snapshot_rows

                            new_batch_values = await filter_new_snapshot_rows(session, batch_values)
                            for i in range(0, len(new_batch_values), 100):
                                stmt = pg_insert(FuturesOddsSnapshot).values(
                                    new_batch_values[i : i + 100]
                                )
                                await session.execute(stmt.on_conflict_do_nothing())

                            # Set opening_probability from earliest snapshot if not already set
                            earliest = batch_values[0]  # candles are sorted chronologically
                            await session.execute(
                                text("""
                                    UPDATE futures_outcomes
                                    SET opening_probability = :prob,
                                        opening_captured_at = :ts
                                    WHERE id = :id AND opening_probability IS NULL
                                """),
                                {
                                    "prob": earliest["probability"],
                                    "ts": earliest["captured_at"],
                                    "id": row.outcome_id,
                                },
                            )
                            if new_batch_values:
                                from app.services.futures_chart_cache import (
                                    mark_futures_chart_cache_dirty,
                                )

                                await mark_futures_chart_cache_dirty(
                                    session,
                                    [row.outcome_id],
                                    earliest_ts=min(v["captured_at"] for v in new_batch_values),
                                )
                            await session.commit()
                        except Exception as e:
                            await session.rollback()
                            stats["errors"].append(f"{row.ticker}: write: {str(e)[:80]}")
                            await asyncio.sleep(0.05)
                            continue
                        stats["snapshots_created"] += len(new_batch_values)
                        stats["snapshots_skipped_duplicate"] += (
                            len(batch_values) - len(new_batch_values)
                        )

                    stats["outcomes_processed"] += 1
                    if stats["outcomes_processed"] % 50 == 0:
                        logger.info(
                            "Kalshi history: %d/%d outcomes, %d snapshots, %d skipped_dup, %d empty",
                            stats["outcomes_processed"],
                            len(outcomes),
                            stats["snapshots_created"],
                            stats["snapshots_skipped_duplicate"],
                            stats["api_empty"],
                        )
                    await asyncio.sleep(0.05)
            finally:
                await service.close()

    except Exception as e:
        logger.error("Kalshi price history backfill error: %s", e)
        stats["errors"].append(f"task_error: {str(e)[:200]}")

    return stats


#: #5612: the provenance this rail stamps on every opening it writes. Fits
#: ``futures_outcomes.opening_source`` (String(30)). It exists because the
#: column could not answer "who wrote this?" when the ship was scoped:
#: production carried 32,130 Polymarket and 13,712 Kalshi openings in one
#: 7-day window and EVERY one of them had ``opening_source IS NULL``, so the
#: in-play openings could not be attributed to a writer. An unattributable
#: number is exactly what #5509 was about not printing.
KALSHI_PREGAME_OPENING_SOURCE = "kalshi_candles_pregame"

#: How far back of first pitch we are willing to call a price "the opening".
#: Hourly candles (``period_interval=60``) are what this endpoint is cheap at,
#: so the number we write is at most this stale relative to first pitch — and
#: ``opening_captured_at`` records the candle's OWN timestamp, so a reader is
#: never told the price is fresher than it is.
PREGAME_LOOKBACK_DAYS = 30


async def _backfill_kalshi_pregame_openings(limit: int = 500):
    """#5612 — give a late-listed Kalshi prop a genuinely pregame "opened at".

    ## the reader's defect

    A prop whose market we first saw after first pitch shows either a blank
    where "opened at" belongs, or an "opened at" that is itself an in-play
    price from deep in the game. #5509 stopped the page *fabricating* a
    pregame number from a late pin, and falls back to
    ``futures_outcomes.opening_probability`` — but for these markets that
    column is empty or is itself in-play, because the live poller only ever
    sees a market once it is linked and inside its window. No choice among
    the columns we hold can produce a price we never captured.

    ## why this is not the existing rail with a wider WHERE

    ``_backfill_kalshi_price_history`` already fetches candles and already
    writes an opening — but it writes ``batch_values[0]``, **the earliest
    candle in a 90-day window**, guarded on ``opening_probability IS NULL``.
    For a market first listed mid-game the earliest candle IS mid-game, so
    that rule cannot produce a pregame number for this population; it is a
    plausible source of the in-play openings the issue measured. This rail
    asks the opposite question: not "what is the oldest price you have?" but
    **"what was the price at first pitch?"**

    So the window is closed AT first pitch (``end_ts=commence``) rather than
    filtered afterwards. Every candle the venue returns is then pregame by
    construction, and the LAST one is the pregame closing line — the number a
    reader means by "opened at".

    ## the honesty screen is inherited, not restated

    Prices come back through :func:`~app.utils.kalshi_candle_price.candle_yes_price`
    (inside ``get_market_candlesticks``), which already refuses the 0.00/1.00
    shell an untraded book leaves and returns ``None`` instead. That matters
    here: the go/no-go sample for this ship found Kalshi legs quoted but never
    traded pregame, several of them on exactly that shell, whose naive
    midpoint is a fabricated 0.50. This rail therefore adds **no** second
    price policy — ``kalshi_candle_price`` warns in its own docstring that a
    price policy existing twice drifts, and a third variant here would be that
    drift.

    ## what is written, and what is refused

        a pregame candle exists  -> opening_probability := its price,
                                    opening_captured_at := its OWN timestamp,
                                    opening_source := the provenance constant
        no pregame candle        -> nothing is written, counted as
                                    `unrecoverable`

    The refusal is the point, and it is the sibling rail's rule
    (``repair_kalshi_empty_book_openings``): a market the venue itself first
    listed mid-game has no pregame price for anyone, and a blank is honest
    where a fabricated number is not. Writing 0.50 there would trade a blank
    for a lie — the exact trade #5509 exists to refuse.

    ## the overwrite clause, and its provenance guard

    Unlike the rails above this one may overwrite a non-null opening, because
    half this population's defect IS a non-null number. It is bounded by the
    same provenance principle the empty-book repair used: the UPDATE re-states
    ``opening_captured_at > commence_time`` in its own WHERE, so the only
    number this rail can overwrite is one the database still agrees is
    in-play. A genuinely pregame opening is never touched, and a row that
    moved under us between SELECT and UPDATE (a postponement re-stamping
    ``commence_time``) fails the clause and is left alone.

    Bounded at BOTH ends (gotcha #41): oldest-first so the expiring edge is
    reached before it crosses Kalshi's candlestick cliff, INSIDE a floor at
    the measured retention bound so the run does not spend itself on markets
    whose data is provably gone.

    ## 🔴 THE HEAD MUST NOT STARVE THE TAIL (CERT-2746)

    The first version of this rail paired that oldest-first sort with a plain
    ``LIMIT`` and no cursor. An honest refusal writes NOTHING — that is the
    whole point of the withdrawal rule above — so a row the venue has no
    pregame price for **stays eligible forever**. The next pass therefore
    selects the same head rows, spends the same calls, refuses them again, and
    **never reaches the recoverable tail**. The grader reproduced it exactly:
    200 unrecoverable head rows plus a recoverable 201st, two passes, 400 calls
    all spent on the head and the tail never called once.

    That is gotcha #34 and this repo's "repairing early starves late" lesson in
    a new place, and it is not survivable by waiting — the starvation is
    permanent and total, not a slow drain.

    The fix is a durable keyset rotation over the sort key. The cursor is
    ``(commence_time, outcome_id)`` — the ORDER BY, plus the id to break ties,
    so it is a true keyset and cannot skip or repeat a row within a cycle. Each
    pass resumes strictly after the last row it processed and wraps to the top
    when it runs out, so every candidate is reached within one cycle regardless
    of how many unrecoverable rows sit at the head.

    **Transport failures stay retryable, and that is why a terminal marker was
    NOT used instead.** Marking a row "no price here" would drain faster, but it
    cannot distinguish "the venue answered and had nothing" from "the request
    failed" without inventing a second state, and it has nowhere honest to
    write for the sub-population whose ``opening_probability`` is already a
    non-null in-play number (its ``opening_source`` belongs to the writer that
    set it — overwriting that with our marker would be a provenance lie, the
    very thing this ship added provenance to stop). A rotation needs neither:
    a row that failed on transport simply comes round again next cycle.

    The cursor is advisory. A Redis miss, a decode failure or a malformed value
    starts from the top — the same None-safe rule as the sibling drain — which
    costs one cycle's ordering and can never wedge the rail.
    """
    import asyncio

    from app.utils.kalshi_retention import PROVABLY_PURGED_AGE_DAYS
    from app.services.kalshi_api import KalshiAPIService

    stats = {
        "mode": "pregame_gap",
        "outcomes_processed": 0,
        "openings_written": 0,
        "openings_overwritten": 0,
        "unrecoverable": 0,
        "api_empty": 0,
        "wrapped": False,
        "errors": [],
    }

    # CERT-2746: the rotation cursor. Advisory and None-safe at every step — a
    # missing client, a missing key, a bad decode or a malformed pair all fall
    # through to "start from the top", which costs one cycle's ordering and can
    # never wedge the rail.
    cursor_key = "kalshi:pregame_openings:keyset_cursor"
    cursor_ct = cursor_id = None
    rc = None
    try:
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client()
        raw = rc.get(cursor_key)
        if isinstance(raw, bytes):
            raw = raw.decode()
        if raw:
            ct_s, _, id_s = str(raw).partition("|")
            cursor_ct = datetime.fromisoformat(ct_s)
            cursor_id = int(id_s)
    except Exception:
        rc = rc if rc is not None else None
        cursor_ct = cursor_id = None

    try:
        async with get_task_session() as session:
            # The candidate set, written once and run twice: after the cursor,
            # then — only if that is exhausted — from the top. The two passes
            # are the wrap, and `:after` is what distinguishes them, so the
            # predicate can never drift between them.
            candidate_sql = """
                    SELECT fo.id AS outcome_id,
                           fo.external_id AS ticker,
                           e.commence_time AS commence_time,
                           fo.opening_probability AS existing_opening,
                           fo.opening_captured_at AS existing_opening_at
                    FROM futures_outcomes fo
                    JOIN futures_markets fm ON fo.market_id = fm.id
                    JOIN events e ON fm.event_id = e.id
                    WHERE fm.source = 'kalshi'
                      AND e.commence_time IS NOT NULL
                      -- The gap is only knowable once first pitch has passed:
                      -- before it, an absent opening is simply a market we have
                      -- not polled yet, not a market we missed.
                      AND e.commence_time < NOW()
                      AND (
                          fo.opening_probability IS NULL
                          OR fo.opening_captured_at IS NULL
                          OR fo.opening_captured_at > e.commence_time
                      )
                      -- CERT-2746, the rotation: resume strictly AFTER the last
                      -- row the previous pass processed. Keyset on the full sort
                      -- key (commence_time, id) so ties cannot skip or repeat.
                      -- `:after = false` is the wrap pass over the whole set.
                      AND (
                          NOT :after
                          OR (e.commence_time, fo.id) > (:cursor_ct, :cursor_id)
                      )
                      -- gotcha #41, the floor half: inside the measured
                      -- retention bound, or the oldest-first sort below spends
                      -- the whole run on markets Kalshi has already purged.
                      AND e.commence_time
                          >= now() - make_interval(days => :purge_days)
                    -- gotcha #41, the sort half: oldest STILL-RECOVERABLE
                    -- first, so the at-risk edge is harvested before it expires.
                    -- `fo.id` joins it as the keyset tiebreak above.
                    ORDER BY e.commence_time ASC, fo.id ASC
                    LIMIT :limit
            """

            async def _candidates(after: bool):
                res = await session.execute(
                    text(candidate_sql),
                    {
                        "limit": limit,
                        "purge_days": PROVABLY_PURGED_AGE_DAYS,
                        "after": after,
                        # Bound even on the wrap pass: a NULL bind on an unused
                        # branch still has to type-check on the server.
                        "cursor_ct": cursor_ct or datetime(1970, 1, 1, tzinfo=timezone.utc),
                        "cursor_id": cursor_id or 0,
                    },
                )
                return res.fetchall()

            have_cursor = cursor_ct is not None and cursor_id is not None
            rows = await _candidates(after=have_cursor)
            if not rows and have_cursor:
                # The cycle is finished. Wrap to the top rather than idling
                # forever on an exhausted tail — without this the cursor is a
                # one-way door of its own.
                stats["wrapped"] = True
                cursor_ct = cursor_id = None
                rows = await _candidates(after=False)

            if not rows:
                return {**stats, "status": "nothing_to_backfill"}

            logger.info(
                "Kalshi pregame-opening backfill: %d outcomes in scope", len(rows)
            )
            # #10090: no transaction spans a network call. These candidates are
            # games already under way — the rows the live socket writes — and
            # `rows` are plain tuples, so end the read before the first request.
            await session.commit()

            service = KalshiAPIService()
            loop_deadline = time.monotonic() + KALSHI_HISTORY_BUDGET_S
            consecutive_fetch_errors = 0
            had_fetch_error = False
            last_cursor_row = None
            try:
                for row in rows:
                    if time.monotonic() >= loop_deadline:
                        stats["stopped_reason"] = "deadline"
                        break
                    commence = row.commence_time
                    if commence.tzinfo is None:
                        commence = commence.replace(tzinfo=timezone.utc)
                    end_ts = int(commence.timestamp())
                    start_ts = end_ts - PREGAME_LOOKBACK_DAYS * 86400

                    try:
                        candles = await service.get_market_candlesticks(
                            ticker=row.ticker,
                            period_interval=60,
                            start_ts=start_ts,
                            end_ts=end_ts,
                        )
                    except Exception as e:
                        stats["errors"].append(f"{row.ticker}: {str(e)[:80]}")
                        had_fetch_error = True
                        consecutive_fetch_errors += 1
                        if consecutive_fetch_errors >= KALSHI_HISTORY_CONSECUTIVE_FETCH_ERROR_STOP:
                            stats["stopped_reason"] = "consecutive_fetch_errors"
                            break
                        continue

                    consecutive_fetch_errors = 0
                    if not had_fetch_error:
                        last_cursor_row = row

                    stats["outcomes_processed"] += 1

                    if not candles:
                        # The venue holds no pregame price either. Honest blank.
                        stats["api_empty"] += 1
                        stats["unrecoverable"] += 1
                        continue

                    # The window already ends at first pitch, so every candle
                    # here is pregame. Defend the boundary anyway rather than
                    # trust the endpoint's inclusivity: the whole ship is the
                    # claim that this timestamp precedes commence.
                    pregame = [
                        c
                        for c in candles
                        if c.get("t") is not None
                        and c.get("yes_price") is not None
                        and int(c["t"]) <= end_ts
                    ]
                    if not pregame:
                        stats["unrecoverable"] += 1
                        continue

                    last = max(pregame, key=lambda c: int(c["t"]))
                    price = float(last["yes_price"])
                    if not (0.0 < price < 1.0):
                        # candle_yes_price already refuses the 0.00/1.00 shell;
                        # this is the belt on that brace, not a second policy.
                        stats["unrecoverable"] += 1
                        continue

                    captured = datetime.fromtimestamp(
                        int(last["t"]), tz=timezone.utc
                    )

                    # #10090: this outcome's UPDATE commits before the next
                    # candle request. Committing every 50 outcomes held its row
                    # lock across 50 HTTP round trips. A failed write rolls back
                    # this outcome alone; its siblings stand (Hot List #42).
                    try:
                        upd = await session.execute(
                            text("""
                                UPDATE futures_outcomes fo
                                SET opening_probability = :prob,
                                    opening_captured_at = :ts,
                                    opening_source = :src
                                FROM futures_markets fm, events e
                                WHERE fo.id = :id
                                  AND fo.market_id = fm.id
                                  AND fm.event_id = e.id
                                  -- PROVENANCE: re-stated here, not inherited from
                                  -- the SELECT. The only opening this rail may
                                  -- overwrite is one the row itself still says is
                                  -- in-play (or absent). A postponement that moved
                                  -- commence_time under us fails this and is left.
                                  AND (
                                      fo.opening_probability IS NULL
                                      OR fo.opening_captured_at IS NULL
                                      OR fo.opening_captured_at > e.commence_time
                                  )
                            """),
                            {
                                "prob": round(price, 6),
                                "ts": captured,
                                "src": KALSHI_PREGAME_OPENING_SOURCE,
                                "id": row.outcome_id,
                            },
                        )
                        await session.commit()
                    except Exception as e:
                        await session.rollback()
                        stats["errors"].append(f"{row.ticker}: write: {str(e)[:80]}")
                        await asyncio.sleep(0.05)
                        continue
                    if upd.rowcount:
                        stats["openings_written"] += 1
                        if row.existing_opening is not None:
                            stats["openings_overwritten"] += 1

                    if stats["outcomes_processed"] % 50 == 0:
                        logger.info(
                            "Kalshi pregame openings: %d/%d processed, "
                            "%d written (%d overwritten), %d unrecoverable",
                            stats["outcomes_processed"],
                            len(rows),
                            stats["openings_written"],
                            stats["openings_overwritten"],
                            stats["unrecoverable"],
                        )
                    await asyncio.sleep(0.05)
            finally:
                await service.close()

            # CERT-2746: advance the cursor past EVERY row this pass examined,
            # including the ones it honestly refused. Advancing only on a
            # successful write is the starvation bug wearing a cursor: the
            # unrecoverable head would still be re-selected forever.
            #
            # `rows` is ordered by the keyset, so the last element is the
            # high-water mark. Written after the commit, and a failure to write
            # it is survivable — the next pass simply repeats this window.
            if rc is not None and last_cursor_row is not None:
                last_ct = last_cursor_row.commence_time
                if last_ct.tzinfo is None:
                    last_ct = last_ct.replace(tzinfo=timezone.utc)
                try:
                    rc.set(cursor_key, f"{last_ct.isoformat()}|{last_cursor_row.outcome_id}")
                except Exception:
                    logger.warning(
                        "pregame-opening cursor not persisted; next pass repeats "
                        "this window"
                    )

    except Exception as e:
        logger.error("Kalshi pregame-opening backfill error: %s", e)
        stats["errors"].append(f"task_error: {str(e)[:200]}")

    return stats
