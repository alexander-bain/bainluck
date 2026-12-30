"""
Kalshi API integration service.

Handles fetching prediction market data from Kalshi's trading API.
Kalshi markets provide bid/ask spreads and last traded prices.
"""

import asyncio as _asyncio
import logging
import os
import time as _time
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Optional, Sequence

import httpx

from app.services.base_api import BaseAPIClient
from app.utils.kalshi_candle_price import candle_yes_price
from app.utils.kalshi_event_envelope import kalshi_event_envelope
from app.utils.kalshi_resolution_window import venue_backstop
from pydantic import BaseModel

logger = logging.getLogger(__name__)

# #995 attempt-10: decode Kalshi responses with orjson when available. stdlib
# json.loads holds the GIL for the ENTIRE parse of a giant nested-markets page
# (~67s observed on a 200-event page), which freezes the asyncio event loop so
# no wait_for/deadline timer can fire — the confirmed mechanism behind the
# month-long creation freeze. orjson parses ~5-10x faster, so the GIL is held a
# fraction of the time. Import behind a guard: a missing wheel degrades to json
# (still correct, just slower), never crashes.
try:
    import orjson as _orjson

    def _decode_json(raw: bytes):
        return _orjson.loads(raw)

    _HAS_ORJSON = True
except ImportError:  # pragma: no cover - exercised only where orjson is absent
    import json as _json

    def _decode_json(raw: bytes):
        return _json.loads(raw)

    _HAS_ORJSON = False


class KalshiSeriesLookupError(Exception):
    """The venue could not be asked about a series — NOT a fact about the series.

    #5637 / CERT-2737. :meth:`KalshiAPIService.get_series_metadata` returns
    ``None`` for a 404 and only a 404. Every other way the read can end — a 429
    that outlived its backoff, a 5xx, a timeout, a dropped connection — raises
    this instead, so no caller can write "this series has no sport tag" down on
    the strength of a request that never got an answer (gotchas #36 and #53).
    """


class KalshiArchiveResponseMalformed(ValueError):
    """A 200 from ``/historical/*`` whose body is not the documented shape. (#683)

    It is NOT an empty archive. A valid empty answer carries the list key with
    ``[]``. A body that is not a dict, lacks the list key, holds a non-list
    there, or holds a row that is not a market cannot say whether the market
    exists, so the caller must keep the outcome owed, never record absence
    (gotcha #53). ``reason`` names the shape and never echoes payload text: the
    trade rail's 429 detector falls back to ``"429" in str(exc)``.
    """

    def __init__(self, endpoint: str, reason: str):
        super().__init__(f"malformed_response:{endpoint}:{reason}")
        self.endpoint = endpoint
        self.reason = reason


class KalshiArchiveCandlePayload(BaseModel):
    """One ``/historical/markets/{ticker}/candlesticks`` answer and its lineage. (#683)

    ``echoed_ticker`` is the body's own ``ticker`` and always equals the ticker
    asked about. :meth:`from_body` refuses anything else, because candles filed
    under the wrong market are worse than no candles. ``raw_body`` is the exact
    response text and ``raw_sha256`` its SHA-256, so a stored row names its bytes
    and a carried window can be re-verified offline (:meth:`from_raw`).
    """

    candles: list
    echoed_ticker: str
    raw_body: str
    raw_sha256: str
    retrieved_at: str

    @classmethod
    def from_body(
        cls,
        data: object,
        *,
        requested_ticker: str,
        raw_body: str,
        raw_sha256: str,
        retrieved_at: str,
    ) -> "KalshiArchiveCandlePayload":
        if not isinstance(data, dict):
            raise KalshiArchiveResponseMalformed(
                "historical_candlesticks", f"body_{type(data).__name__}"
            )
        candles = data.get("candlesticks")
        if not isinstance(candles, list):
            raise KalshiArchiveResponseMalformed(
                "historical_candlesticks",
                (
                    "candlesticks_missing"
                    if candles is None
                    else f"candlesticks_{type(candles).__name__}"
                ),
            )
        echoed = data.get("ticker")
        if not isinstance(echoed, str) or not echoed:
            raise KalshiArchiveResponseMalformed(
                "historical_candlesticks", "ticker_missing"
            )
        if echoed != requested_ticker:
            raise KalshiArchiveResponseMalformed(
                "historical_candlesticks", "ticker_mismatch"
            )
        return cls(
            candles=candles,
            echoed_ticker=echoed,
            raw_body=raw_body,
            raw_sha256=raw_sha256,
            retrieved_at=retrieved_at,
        )

    @classmethod
    def from_text(
        cls, *, requested_ticker: str, raw_body: str, retrieved_at: str
    ) -> "KalshiArchiveCandlePayload":
        """A fresh response's text, hashed and parsed. Shared by every fetch path."""
        import hashlib
        import json as _json

        try:
            data = _json.loads(raw_body)
        except ValueError:
            raise KalshiArchiveResponseMalformed(
                "historical_candlesticks", "body_not_json"
            ) from None
        return cls.from_body(
            data,
            requested_ticker=requested_ticker,
            raw_body=raw_body,
            raw_sha256=hashlib.sha256(raw_body.encode("utf-8")).hexdigest(),
            retrieved_at=retrieved_at,
        )

    @classmethod
    def from_raw(
        cls,
        *,
        requested_ticker: str,
        raw_body: str,
        raw_sha256: str,
        retrieved_at: str,
    ) -> "KalshiArchiveCandlePayload":
        """Rebuild a carried window from its stored text. The digest must match."""
        import hashlib
        import json as _json

        if hashlib.sha256(raw_body.encode("utf-8")).hexdigest() != raw_sha256:
            raise KalshiArchiveResponseMalformed(
                "historical_candlesticks", "raw_sha256_mismatch"
            )
        try:
            data = _json.loads(raw_body)
        except ValueError:
            raise KalshiArchiveResponseMalformed(
                "historical_candlesticks", "body_not_json"
            ) from None
        return cls.from_body(
            data,
            requested_ticker=requested_ticker,
            raw_body=raw_body,
            raw_sha256=raw_sha256,
            retrieved_at=retrieved_at,
        )


def parse_historical_cutoff(data: object) -> dict:
    """A decoded ``/historical/cutoff`` body, or raise malformed. (#683)"""
    if not isinstance(data, dict):
        raise KalshiArchiveResponseMalformed(
            "historical_cutoff", f"body_{type(data).__name__}"
        )
    return data


def parse_historical_markets(data: object) -> tuple[list[dict], Optional[str]]:
    """A decoded ``/historical/markets`` page as ``(markets, next_cursor)``. (#683)

    Shared by :meth:`KalshiAPIService.get_historical_markets` and the archive
    rail's byte-bounded fetch, so both refuse exactly the same shapes.
    """
    if not isinstance(data, dict):
        raise KalshiArchiveResponseMalformed(
            "historical_markets", f"body_{type(data).__name__}"
        )
    markets = data.get("markets")
    if not isinstance(markets, list):
        raise KalshiArchiveResponseMalformed(
            "historical_markets",
            (
                "markets_missing"
                if markets is None
                else f"markets_{type(markets).__name__}"
            ),
        )
    for row in markets:
        if not isinstance(row, dict) or not isinstance(row.get("ticker"), str):
            raise KalshiArchiveResponseMalformed("historical_markets", "market_row")
    cursor = data.get("cursor")
    if cursor is not None and not isinstance(cursor, str):
        raise KalshiArchiveResponseMalformed(
            "historical_markets", f"cursor_{type(cursor).__name__}"
        )
    return markets, (cursor or None)


def historical_markets_params(
    *,
    event_ticker: Optional[str],
    series_ticker: Optional[str],
    limit: int,
    cursor: Optional[str],
) -> dict:
    """Query parameters for one ``/historical/markets`` page (limit clamped 1..200)."""
    params: dict = {"limit": max(1, min(int(limit), 200))}
    if event_ticker:
        params["event_ticker"] = event_ticker
    if series_ticker:
        params["series_ticker"] = series_ticker
    if cursor:
        params["cursor"] = cursor
    return params


def historical_candles_path(ticker: str) -> str:
    """The archive candle route for one exact ticker, path-quoted."""
    from urllib.parse import quote

    return f"/historical/markets/{quote(ticker, safe='')}/candlesticks"


class KalshiMarket(BaseModel):
    """Represents a single Kalshi market (binary outcome)."""
    ticker: str
    event_ticker: str
    title: str
    subtitle: Optional[str] = None
    yes_sub_title: Optional[str] = None
    no_sub_title: Optional[str] = None
    status: str  # 'active', 'closed', 'settled'

    # Timing
    open_time: Optional[datetime] = None
    close_time: Optional[datetime] = None
    expiration_time: Optional[datetime] = None
    # #2644 — the venue's own estimate of when this market will actually expire,
    # as opposed to `expiration_time`, which is the legal backstop it may never
    # exceed. On a tier-1 championship future the two differ by YEARS: `KXSB-27`
    # carries expiration 2029-02-13 and expected 2027-02-14 (venue-read
    # 2026-09-12), which is why the card said "resolves in 2029".
    #
    # It arrives on the same `?with_nested_markets=true` payload we already
    # fetch, and until now was read by zero lines of our code. It is a
    # PREDICTION, not a fact — see `kalshi_resolution_window`, which uses it
    # only where `close_time` is itself a pad and never in preference to a real
    # close (it scores 34/49 vs close_time's 39/49 on the settled cohort).
    expected_expiration_time: Optional[datetime] = None
    # When the thing being traded actually happens. Distinct from close_time,
    # which for a game market is a multi-day settlement backstop (+3d NFL,
    # +14d UFC/tennis) — see gotcha #14 and _is_kalshi_game_ticker's callers.
    occurrence_datetime: Optional[datetime] = None

    # Pricing (as decimals 0-1)
    yes_bid: Optional[float] = None
    yes_ask: Optional[float] = None
    no_bid: Optional[float] = None
    no_ask: Optional[float] = None
    last_price: Optional[float] = None

    # Volume
    volume: Optional[int] = None
    volume_24h: Optional[int] = None
    #: #8265. The same figure, un-floored and with zero kept apart from absent —
    #: :func:`venue_volume_24h` of the raw payload. ``volume_24h`` above floors
    #: ``"0.04"`` to 0 and turns ``"0.00"`` into ``None``, so it cannot answer
    #: "did anyone trade this leg today"; this can. ``None`` = the venue gave no
    #: readable figure.
    volume_24h_reading: Optional[float] = None
    open_interest: Optional[int] = None

    # Result (if settled)
    result: Optional[str] = None  # 'yes', 'no', None

    # #9383 — the venue's threshold shape. A single-leg market with a
    # `strike_type` and a numeric strike is asking "over/under N", and its
    # `yes_sub_title` is that sentence; see app/utils/kalshi_threshold_label.py.
    strike_type: Optional[str] = None
    floor_strike: Optional[float] = None
    cap_strike: Optional[float] = None


class KalshiEvent(BaseModel):
    """Represents a Kalshi event containing one or more markets."""
    event_ticker: str
    title: str
    subtitle: Optional[str] = None
    category: Optional[str] = None
    mutually_exclusive: bool = True

    #: The tournament this event belongs to, as the venue itself names it —
    #: "US Open Men Singles", "ATP Challenger Seville", "WTA 125K Montreux".
    #: Kalshi carries it in ``product_metadata.competition``; NOTHING else in
    #: the payload does. The series is generic year-round ("WTA Doubles Tennis
    #: Match") and the title/sub_title are just the two players, so a match
    #: market has no other tournament signal (#3508).
    competition: Optional[str] = None

    # Nested markets
    markets: list[KalshiMarket] = []


def _strike_number(value) -> Optional[float]:
    """A strike as a float, or ``None`` for absent/non-numeric (#9383).

    Never raises: this runs inside ``_parse_market``'s try, and one odd strike
    must not drop the whole market on the floor.
    """
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def venue_volume_24h(raw_market: dict) -> Optional[float]:
    """The venue's own 24-hour volume for ONE market, without flooring it (#7747).

    🔴 WHY THIS IS NOT ``KalshiMarket.volume_24h``, WHICH IS RIGHT THERE AND
    PARSED ALREADY. That field is built by
    ``parse_int_str(volume_24h_fp) or market_data.get("volume_24h")``, and both
    halves of that expression destroy the only distinction this ship turns on:

    * ``parse_int_str`` is ``int(float(val))``, so the venue's ``"0.04"`` becomes
      **0** — and 0 is not a rounding of 0.04 here, it is the exact value the
      consumer reads as "nobody is trading this leg". Congo Republic, one of the
      three legs CERT-3244 named, trades $0.04.
    * the ``or`` treats a parsed **0** as falsy and falls through to the legacy
      ``volume_24h`` key. Read from the venue 2026-09-21, the modern payload
      carries ONLY the ``_fp`` form, so a genuine zero becomes ``None`` — which
      this ship must read as "we never asked" and serve. The specimen itself
      publishes ``volume_24h_fp: '0.00'``, so the shipped field would have made
      Mensik unwithholdable and the whole ship inert.

    That expression is CORRECT for its own consumer — ``tasks/kalshi.py`` sums it
    into ``FuturesMarket.volume_24h``, a per-board BigInteger where sub-unit
    remainders and a None-for-zero are both immaterial (``sum(m.volume_24h or 0)``
    treats them identically). So it is deliberately left alone rather than
    "fixed": changing a shared parser under a live ranking consumer to serve one
    new caller is how a narrow ship becomes a wide regression.

    Reading the RAW dict is normally refused for prices —
    ``tasks/futures_price_refresh._fetch_kalshi_prices`` says so, because Kalshi
    quotes PRICES in two formats and re-deriving that is
    how ``95`` arrives where ``0.95`` belongs. That warning does not reach here:
    ``volume_24h_fp`` is a single unambiguous decimal string, the plain
    ``volume_24h`` fallback is the same figure as an integer, and neither can be
    confused for the other by a factor of a hundred.

    ABSENT AND ZERO ARE DIFFERENT ANSWERS and this is the function that keeps them
    apart (gotcha #53): a missing or unparseable key returns ``None`` ("we never
    asked"), while ``"0.00"`` returns ``0.0`` ("the venue says nobody traded it").

    WHY IT LIVES HERE (#8265): every writer that advances a leg's ``last_updated``
    must take this reading in the same UPDATE, or the consumer's row-relative
    freshness test (``volume_24h_at >= last_updated``) goes false and the leg
    reads as "never asked". The 2-hourly ``_poll_kalshi_markets`` re-touches
    every leg it sees and took no reading, so on 2026-10-03 the 2027 US Open
    men's board (25 legs, every one ``volume_24h_fp '0.00'``) went stale 15:07Z
    and served Mensik's 9/30 print at 47%. The parser stores the result as
    :attr:`KalshiMarket.volume_24h_reading` so that writer can carry it too.
    """
    for key in ("volume_24h_fp", "volume_24h"):
        raw = raw_market.get(key)
        if raw is None or raw == "":
            continue
        try:
            return float(raw)
        except (TypeError, ValueError):
            # A key we cannot read is not a zero. Fall through to the next
            # spelling, and to None if neither parses.
            continue
    return None


def event_series_ticker(event_ticker: str) -> str:
    """The series prefix of a Kalshi event ticker.

    ``KXMLBGAME-26AUG26BOSMIA`` → ``KXMLBGAME``. Split on the first ``-`` rather
    than testing ``startswith`` against the series list: ``KXMLBGAME-…`` also
    starts with ``KXMLB`` (a DIFFERENT series, the AL/NL championship futures,
    which keeps its nested markets), so a prefix test silently conflates the two.
    """
    return (event_ticker or "").split("-", 1)[0].upper()


def _event_competition(event_data: dict) -> Optional[str]:
    """The tournament named by Kalshi's own ``product_metadata.competition``.

    Returns ``None`` — never a guess — whenever the venue does not say. The key
    is absent on most non-sport series, and ``product_metadata`` has been
    observed as ``null`` as well as missing, so this tolerates both rather than
    letting a ``NoneType`` escape into ``_parse_event``'s except and drop the
    whole event.

    Deliberately NOT derived from the ticker. ``KXATPCHALLENGERMATCH`` implies a
    tour level but names no tournament, and the main-tour families
    (``KXATPMATCH``, ``KXWTADOUBLES``, …) are generic year-round series that
    carry US Open and non-US-Open events alike — so a ticker-derived label would
    be inventing the one fact the reader is asking for (#3508).
    """
    product_metadata = event_data.get("product_metadata")
    if not isinstance(product_metadata, dict):
        return None
    competition = product_metadata.get("competition")
    if not isinstance(competition, str):
        return None
    return competition.strip() or None


def order_market_backfill_candidates(
    events,
    stripped_series: set,
    now: Optional[datetime] = None,
) -> list:
    """Order the empty-event market backfill so a bounded budget spends it well.

    The backfill can only ever reach a few dozen events per beat, so its ORDER
    is the whole of its behaviour — gotcha #41: ask what the ordering starts on.
    Left in fetch order it starts on whatever the main scan paged first, and the
    game-level series it exists to serve sit at the very end (the supplementary
    loop appends them, and golf is deliberately fetched before them).

    Two keys, in order:

    1. **Events whose series was deliberately stripped of nested markets first.**
       Those are the ones the ``_HEAVY_TOKENS`` decision emptied on an explicit
       promise that this backfill would fill them; everything else in the list
       is empty by accident of the upstream listing. Serving the accident before
       the promise is how the promise stayed unkept.
    2. **Within those, the soonest game that has not already happened.** These
       tickers embed their own game date, and the supplementary fetch is
       unfiltered by status, so the candidate list is mostly SETTLED games going
       back months. A settled game's markets cannot light up a live card. Games
       from yesterday onward sort ascending (tonight before next week); anything
       older sorts last, newest-first, so the ordering has BOTH bounds rather
       than starting on the dead tail.

    Pure and total: unparseable tickers sort last within their group rather than
    raising, because a fetch must never fail on a telemetry-shaped concern.
    """
    from app.utils.prediction_market_matching import extract_game_date_from_ticker

    _now = now or datetime.now(timezone.utc)
    # A game that started yesterday can still be settling, so the floor is -1d
    # rather than "now" — a hard `now` floor drops in-progress late games.
    _floor = _now - timedelta(days=1)

    def _key(event):
        stripped = event_series_ticker(event.event_ticker) in stripped_series
        try:
            game_date = extract_game_date_from_ticker(event.event_ticker)
        except Exception:
            game_date = None
        if game_date is None:
            # Undated: after every dated sibling in the same group, but still
            # ahead of the other group.
            return (0 if stripped else 1, 2, 0.0)
        delta = (game_date - _now).total_seconds()
        if game_date >= _floor:
            return (0 if stripped else 1, 0, delta)      # soonest first
        return (0 if stripped else 1, 1, -delta)         # most recent past first

    return sorted(events, key=_key)


def drop_provably_purged_candidates(
    events,
    stripped_series: set,
    now: Optional[datetime] = None,
) -> tuple[list, list]:
    """Split backfill candidates into ones the venue can still answer for, and dead ones.

    #3190. **Kalshi EVENT data is permanent; MARKET data is purged** (gotcha
    #35). So the supplementary listing keeps handing back years of finished
    games with zero nested markets, forever, and the backfill keeps asking for
    them and keeps getting nothing. Measured on the 2026-09-05 10:45Z beat:
    ``market_backfill_candidates 11,538`` against ``market_backfill_unmatched
    7,722`` — two thirds of the list was a request budget spent on rows that
    have no answer and never will again.

    Cutting them is the one relief that takes nothing from a live consumer: it
    is not a re-carve of ``_BACKFILL_RESERVE_S`` and it does not narrow a tag.

    THE BOUND. :data:`~app.utils.kalshi_retention.PROVABLY_PURGED_AGE_DAYS` (86)
    is the only constant in that module permitted to STOP work — the others
    prioritise it. Never a day count written here; the module owns the number
    and the evidence for it.

    AND THE BOUND HOLDS ONLY INSIDE THE STRIPPED SET — measured, not assumed.
    All 34 series of ``_stripped_series`` were read at the venue on 2026-09-05
    (23,363 events listed, 4,052 still carrying markets, oldest 68.5 days):
    **zero** at or past 86 days still carried a market. Outside that set the
    premise is false, and CERT-1889 produced the counter-specimen —
    ``KXATPMATCH`` has three events at **244.5-245.5 days** whose markets are
    still retrievable, one quoting `last_price_dollars 0.3100`. Reproduced
    independently: 3 of 933. Age is a property of a series' retention, not of
    Kalshi, so a cut derived on one population may not be applied to another.

    THE AGE IS AN UPPER BOUND, AND THAT IS THE RISKY DIRECTION. What the ticker
    embeds is the GAME date, not ``settled_at``; a market settles at or after
    its game, so ``now - game_date >= now - settled_at``. Over-stating an age is
    exactly how a floor cuts a row that was still fillable, so it is checked
    against the venue rather than argued. Measured 2026-09-05 against Kalshi's
    own API over six game series (KXMLBGAME, KXMLBSPREAD, KXMLBTOTAL,
    KXNBAGAME, KXNHLGAME, KXNFLGAME):

        events listed              12,161
        events still with markets   2,773   oldest **68.5 days**
        events with no markets      9,388   youngest **69.5 days**
        with markets at >= 86d          0

    A sharp cliff at ~69 days, and the 86-day bound sits 17 days clear of it on
    the safe side. For the cut to be wrong, a game market would have to settle
    more than 17 days after its own game.

    THE CUT IS BOUNDED TO THE POPULATION THAT WAS MEASURED, and that bound is
    load-bearing rather than tidy. Only candidates of a **stripped game series**
    — the `_HEAVY_TOKENS` set the fetch itself emptied — are eligible. The reason
    is a real specimen, caught before this shipped:

        KXHONEYDEUCE-01JAN27  ->  extract_game_date_from_ticker  ->  2001-01-02

    Kalshi writes a GAME ticker as ``<SERIES>-YYMMMDD[HHMM]<TEAMS>`` and a
    FUTURES ticker as ``<SERIES>-DDMMMYY`` with nothing after it. The two are
    the same seven characters and the parser reads both as the first, so a live
    2027-expiry future reads as twenty-five years old and would have been cut —
    an outage, in the exact series #2927's discovery had just started ingesting
    (``KXATPADVANCE-15MAR27`` -> 2015-03-02 is the same shape). Stripped game
    series always carry the team suffix, so within them the reading is safe, and
    they are also where the whole 7,722 lives. The ambiguity itself belongs to
    the matcher (D39/D35): filed, not fixed here.

    FAIL-OPEN ON IGNORANCE. An unparseable or undated ticker is KEPT, matching
    :func:`~app.utils.kalshi_retention.is_provably_purged`, which answers False
    for an unknown settlement rather than writing the row off.

    BOTH BOUNDS, NOT ONE (gotcha #41). This is only the floor. The ordering in
    :func:`order_market_backfill_candidates` is untouched and still runs
    oldest-last *within* it, so what survives the cut is worked
    stripped-series-first and soonest-unplayed-first — a floorless sweep would
    process the dead first and a bare newest-first cut would starve the old
    tail. Neither half is safe alone.

    Returns ``(live, dead)``. Pure and total: it never raises on a candidate.
    """
    from app.utils.kalshi_retention import is_provably_purged
    from app.utils.prediction_market_matching import extract_game_date_from_ticker

    live: list = []
    dead: list = []
    for event in events:
        if event_series_ticker(event.event_ticker) not in stripped_series:
            live.append(event)
            continue
        try:
            game_date = extract_game_date_from_ticker(event.event_ticker)
        except Exception:
            game_date = None
        (dead if is_provably_purged(game_date, now) else live).append(event)
    return live, dead


# ---------------------------------------------------------------------------
# The guaranteed supplementary rescue net.
#
# Module level, not method local (Q426): these four constants ARE the policy
# for what this service can and cannot see, and every incident recorded in the
# comments below was a series being absent from them. A policy a guard test can
# only reach by scraping `inspect.getsource` is one that stays green when
# somebody comments the list out.
# ---------------------------------------------------------------------------
# Supplementary fetch: Kalshi neg-risk sports events can have
# status=None and may not appear in the first N pages of the
# unfiltered listing. Explicitly query key sports series tickers
# to guarantee we don't miss championship/conference markets.
_PRIMARY_SPORTS_SERIES_TICKERS = [
    # Championship / conference
    "KXNBA", "KXNBAEAST", "KXNBAWEST",
    "KXNHL", "KXNHLEAST", "KXNHLWEST",
    "KXMLB", "KXMLBAL", "KXMLBNL",
    "KXNFL", "KXNFLNFC", "KXNFLAFC",
    # Game winner (moneyline) — Kalshi retains settled events forever
    "KXNBAGAME", "KXNHLGAME", "KXMLBGAME", "KXNFLGAME",
]

_SPORTS_SERIES_TICKERS = _PRIMARY_SPORTS_SERIES_TICKERS + [
    # #15343: season/award single-event fields whose venue adds late finalists
    # or All-Tournament candidates (e.g., KXHEISMAN-27, KXNBACUP1STTEAM-26).
    # Small 1-event series with no _HEAVY_TOKENS so they fetch with nested markets.
    "KXHEISMAN", "KXNBACUP1STTEAM",
    # #10090: EuroLeague winner games are absent from the main scan and
    # discovery refuses GAME payloads. Use the existing stripped rescue and
    # market backfill; daily turnover also requires always-fetch membership.
    "KXEUROLEAGUEGAME",
    # #1898: the golf/combat/tennis gap, fourth occurrence — this time WNBA.
    # The capture sentinel had been filing `basketball_wnba/moneyline
    # starved_class` since CAL-P063 (0.80 → 0.96 winner markets per game, and a
    # game without a winner market is impossible). Two hypotheses were on the
    # issue — misclassification, and Polymarket fixtures leaking onto
    # `basketball_other` phantoms — and measurement rejected BOTH:
    #
    #   * every WNBA market we hold classifies `moneyline` correctly and is
    #     linked to a `basketball_wnba` event; there are no leaked siblings, and
    #     no Polymarket WNBA rows exist at all;
    #   * of 338 WNBA fixtures this season, 28 hold ZERO linked markets — not a
    #     wrong class, no row of any kind;
    #   * every `KXWNBA*` series stopped writing at the same instant,
    #     2026-09-19T18:49:29Z, while Kalshi ingest stayed healthy (NFL/NHL/MLB/
    #     tennis all writing within the hour);
    #   * measured at the venue 2026-09-22 (`/markets?series_ticker=KXWNBAGAME&
    #     status=open`): Kalshi carried 24 open markets over 12 games, six of
    #     them tipping within 48h and open since the 19th. We held `0` rows for
    #     any `KXWNBA*-26SEP2[2-9]` ticker.
    #
    # The mechanism is this list's absence, exactly as recorded for golf (#163),
    # combat (#173) and tennis (Q426): WNBA was never named here, so it depended
    # entirely on the deadline-bounded main scan reaching its pages — the walk
    # whose own report reads `wrapped: false`, `stop_reason: max_pages` on every
    # beat. And it cannot be rescued by series DISCOVERY either: `KXWNBAGAME`
    # carries the `GAME` heavy token, so `select_discovered_series` declines it
    # `heavy_payload_shape` by construction. The hand list is the only channel
    # this series has, which is why an omission here is total rather than
    # intermittent. Stripped fetch + per-event backfill, same as its four
    # siblings above; ~12 open events a night, nowhere near the #995 threshold.
    #
    # Scoped to the WINNER series on purpose. The ship is "every WNBA game page
    # shows its winner market", the 45s reserve is already fully subscribed, and
    # KXWNBASPREAD/TOTAL are the natural next widening once that headroom is
    # measured — not something to spend tonight's budget on unmeasured.
    "KXWNBAGAME",
    # #8569: the same omission, fifth occurrence — esports. Every esports
    # match winner stopped arriving after 2026-09-20 08:47Z while the venue kept
    # listing them (measured 2026-09-25 at `/events?series_ticker=…&status=open`:
    # KXCS2GAME 78, KXLOLGAME 27, KXDOTA2GAME 9, KXVALORANTGAME 6; we held 0
    # open rows). Our creation history is bursts — 9/5, 9/8–13, 9/19–20, dark
    # between — which is the resumable main-scan cursor passing over those
    # pages now and then, and nothing else: the four winner series carry `GAME`,
    # so discovery declines them `heavy_payload_shape` (and `_DISCOVERY_TAGS`
    # does not name Esports at all). Stripped fetch + per-event backfill like
    # the five above; ~120 open events across the four, far under #995's
    # threshold. Winner series only — the MAP/TOTALMAPS books are not what a
    # match page's price reads, and are the next widening once measured.
    "KXCS2GAME", "KXLOLGAME", "KXDOTA2GAME", "KXVALORANTGAME",
    # Game-level (neg-risk, status=None — missed by unfiltered pagination)
    "KXNBASPREAD", "KXNBATOTAL", "KXNBATEAMTOTAL",
    "KXNBA1HSPREAD", "KXNBA1HTOTAL", "KXNBA1HWINNER",
    "KXNBA2HSPREAD", "KXNBA2HTOTAL", "KXNBA2HWINNER",
    "KXNBASERIES",
    "KXNHLSPREAD", "KXNHLTOTAL", "KXNHLTEAMTOTAL",
    "KXNHL1HSPREAD", "KXNHL1HTOTAL", "KXNHLSERIES",
    "KXMLBSPREAD", "KXMLBTOTAL", "KXMLBTEAMTOTAL",
    "KXMLB1HSPREAD", "KXMLB1HTOTAL", "KXMLBSERIES",
    "KXNFLSPREAD", "KXNFLTOTAL", "KXNFLTEAMTOTAL",
    "KXNFL1HSPREAD", "KXNFL1HTOTAL", "KXNFL2HSPREAD", "KXNFL2HTOTAL",
    "KXNFLSERIES",
    # Announcer/broadcast mention props
    "KXNBAMENTION", "KXNHLMENTION", "KXMLBMENTION", "KXNFLMENTION",
    # Golf tournaments + props (Queue #163): the main unfiltered scan's
    # resumable cursor was not reaching the KXPGA* series pages, so
    # OPEN tournaments — incl. marquee majors like The Open Championship
    # (KXPGATOUR-THOC26, listed but 0 markets ingested) AND the current
    # week's Scottish Open / ISCO — surfaced with no cross-source
    # markets. Golf had no supplementary safety net (this list was
    # NBA/NHL/MLB/NFL only). None of these carry a _HEAVY_TOKEN, so they
    # fetch WITH nested markets; per-series open-event counts are tiny
    # (~4 events/series), well under the #995 monster-payload threshold.
    # NB: the highest-volume matchup series (KXPGAH2H ~724, KXPGA3BALL
    # ~677) are intentionally EXCLUDED — they open only during play and
    # their nested payloads are the largest, so we keep them off the
    # guaranteed rescue to avoid re-introducing #995 monster-page risk;
    # the pre-tournament futures below are what marquee readiness needs.
    "KXPGATOUR", "KXPGATOP5", "KXPGATOP10", "KXPGATOP20",
    "KXPGAMAKECUT", "KXPGAR1LEAD", "KXPGAR2LEAD", "KXPGAR3LEAD",
    "KXPGAHOLEINONE",
    # #171: KXPGAPLAYOFF was the single golf series missing from the
    # rescue net — the main scan carried its playoff market for 19
    # prior events but The Open (KXPGAPLAYOFF-THOC26, active on Kalshi
    # with 1 market) was never ingested. It carries no _HEAVY_TOKEN and
    # each event holds a single market (tiny nested payload), so it fits
    # the guaranteed rescue exactly like the other KXPGA* golf futures.
    "KXPGAPLAYOFF",
    "KXLPGATOUR", "KXLIVTOUR", "KXDPWORLDTOUR",
    # Combat sports (#173/#1024): KXUFCFIGHT / KXBOXING had NO
    # supplementary safety net — the golf-class gap applied to combat.
    # The fight-WINNER series depend entirely on the deadline-bounded
    # main unfiltered scan reaching their expiry-DESC tail page inside
    # the ~180s fetch budget; during the #995 create-freeze window (and
    # any slow beat) they never surfaced. Confirmed live: UFC 329
    # (KXUFCFIGHT-26JUL11*) had 15 fights on Kalshi but only 1 in our DB
    # (the McGregor headliner, ingested months early) — SAIPIM
    # (Saint-Denis vs Pimblett) and 13 siblings were never created, so
    # A5's combat cross-source blend had no fight to feed. These are the
    # win-prob-blend-critical markets. Each card is one event with
    # ~15 single-market fights (2 outcomes each) → tiny nested payload,
    # no _HEAVY_TOKEN, so they fetch WITH nested markets like the golf
    # futures — well under the #995 monster-page threshold. Fight-prop
    # series (KXUFCMOV/DISTANCE/VICROUND/MOF/ROUNDS, KXBOXING* props)
    # share the same events and already reach via the main scan; the
    # guaranteed rescue on the winner series is what fixes the class.
    "KXUFCFIGHT", "KXBOXING",
    # Tennis (Q426). The golf-class gap, third occurrence — and this
    # time it cost a whole Grand Slam. Measured 2026-08-28: Kalshi
    # carried 47 KXATPMATCH + 49 KXWTAMATCH events for the US Open main
    # draw (`KXATPMATCH-26AUG30YIBWAL`, Wu vs Walton, among them) and
    # our database held ZERO of them; the 15 tennis match rows we did
    # have were all created 2026-08-19 and long settled. Tennis had no
    # supplementary safety net, so — exactly like golf before #163 and
    # combat before #173 — it depended entirely on the deadline-bounded
    # main scan reaching its pages. That scan's own report says it never
    # does: 24 of 24 beats in the ring read `verdict: frozen`,
    # `wrapped: false`, `stop_reason: max_pages`, with ~21K events
    # fetched and a few hundred processed per beat. A series that is
    # only reachable by a walk that has never once completed is not
    # "low priority"; it is unreachable, and the register recorded the
    # consequence as 96 R128 matchups pinned to nothing.
    #
    # KXATPNATSTAGE / KXWTANATSTAGE are the nationality props ("US Open
    # Men's/Women's Singles: Americans to Reach Quarterfinals") — 5 open
    # events total, both draws. They are here for the same reason and
    # cost almost nothing: the whole series is one page of three rows.
    #
    # None of the four carries a _HEAVY_TOKEN, so they fetch WITH nested
    # markets; a match event holds a single two-outcome market, which is
    # the smallest nested payload on the exchange and nowhere near the
    # #995 monster-page threshold. Ordering measured before adding them
    # (gotcha #41 — ask what the ordering starts on): `status=None`
    # paginates expiry-DESC, so page 0 of KXATPMATCH opens on
    # `26AUG30ZVESON` and covers the entire main draw before it reaches
    # anything settled. The 5-page uniform cap is not in the way.
    "KXATPMATCH", "KXWTAMATCH",
    "KXATPNATSTAGE", "KXWTANATSTAGE",
    # #8586: the exact-score books ("Medvedev wins 2-0") on the same matches.
    # Measured 2026-09-25 20:40Z: every open `KXATPMATCH` row carried the close
    # pad within one poll of heavy v93, and all 5 open `KXATPEXACTMATCH` rows
    # still carried the scheduled START as `resolution_date`, their last poll
    # write 06:54Z — the main scan reached them once and not since. Nothing else
    # repairs them: the resolution sweep selects `resolution_date >=
    # expiration_time`, and a start date sits below that. So
    # `mark_resolved_futures` closed three of them on the start date while
    # Kalshi still listed all three `active` (MEDROY, HALSAF, CINMUL). Venue
    # read the same minute: 8 open ATP events / 32 markets, 0 WTA. No
    # _HEAVY_TOKEN — a four-leg nested payload per match.
    "KXATPEXACTMATCH", "KXWTAEXACTMATCH",
]

# Weather (ux/1076). The golf-class gap, FIFTH occurrence — and the first one
# outside sport, on the surface whose own headline asks the question. /weather
# opens with "What are the odds it rains tomorrow?" and its Rain & rainfall
# section said "No live rainfall markets right now".
#
# Measured 2026-09-05 against Kalshi's own series API (notice 26 — the venue,
# not our mirror): KXRAIN carried 44 open markets across KXRAIN-26SEP05 and
# -26SEP06 (22 cities a day) and KXRAINWKND 22 for this weekend, while our
# database held ZERO September rain events of either series. The 40 KXRAIN rows
# we did have carry the fingerprint of this exact class: KXRAIN-26AUG20 was
# CREATED 2026-08-29, seven days AFTER it resolved on 08-22, and every sibling
# is the same shape. We do not fail to ingest daily rain — we ingest it a week
# late, which for "will it rain tomorrow" is the same as never.
#
# Neither carries a _HEAVY_TOKEN, so they fetch WITH nested markets; a rain
# event is one page of ~22 single two-outcome city markets, among the smallest
# nested payloads on the exchange and nowhere near the #995 monster-page
# threshold. Ordering measured before adding them (gotcha #41 — ask what the
# ordering starts on): `status=None` paginates expiry-DESC, so page 0 of
# KXRAIN opens on `KXRAIN-26SEP06` — tomorrow — and KXRAINWKND page 0 opens on
# `-26SEP05` and is the whole series in one page. The 5-page cap is not in the
# way.
#
# MONTHLY city rain (ux/1082, #3250). The paragraph that used to sit here said
# these series were deliberately excluded because "the main scan does reach
# them — 4 open KXRAINNYCM rows in our DB prove it". Both halves of that were
# wrong, and in the way this file has been wrong four times before: the four
# rows are the SELF-SEALING SHAPE, not the proof against it.
#
#   - They are four rows of ONE city. Measured at the venue 2026-09-05 by
#     series discovery (notice 26a — `/series?category=Climate and Weather`,
#     369 series), Kalshi lists ELEVEN monthly city-rain series. The main scan
#     reached one of them. "We have rain" is not "we have the cities", exactly
#     as `_ALWAYS_FETCH_SERIES` says two comments below.
#   - Reaching the EVENT is not reaching its MARKETS. All four NYC rows carry
#     ZERO outcomes, so `_open_weather_query()`'s priced-outcome predicate
#     correctly withholds every one and the card renders "No live rainfall
#     markets right now" — true of our tables, false of the world in ten
#     cities. That empty card is what #3250 is.
#
# What the venue actually had when this list was widened (one
# `/events?series_ticker=…&status=open&with_nested_markets=true` per series):
#
#     KXRAINNYCM 10 markets   KXRAINMIAM 16   KXRAINCHIM  7   KXRAINDALM  7
#     KXRAINHOUM  7           KXRAINSFOM  7   KXRAINSEAM  7   KXRAINLAXM  7
#     KXRAINAUSM  7           KXRAINDENM  7   KXRAINSTPM  0 (dormant)
#
# 82 nested markets, every one of them priced, across TEN live cities against a
# card whose subtitle promises "city by city". Cost of the whole set measured
# before adding it: ONE page per series, 1.9s wall clock for all eleven — the
# `_PRIORITY_RESCUE_PREFIXES` note below budgets the daily pair at 1-2s of the
# 60s reserve, so this is the same order and the contention argument the old
# paragraph made does not survive its own measurement.
#
# KXRAINSTPM is here at zero open events on purpose: the set is "the monthly
# city-rain series the venue lists", which is a rule, and dropping the dormant
# one would make it a snapshot of one afternoon that rots the month St
# Petersburg opens. It costs one page.
#
# None carries a _HEAVY_TOKEN, so all eleven fetch WITH nested markets and
# their outcomes arrive attached — which is the actual repair for the shells.
_WEATHER_MONTHLY_SERIES_TICKERS = [
    "KXRAINNYCM", "KXRAINCHIM", "KXRAINMIAM", "KXRAINDALM",
    "KXRAINHOUM", "KXRAINSFOM", "KXRAINSEAM", "KXRAINLAXM",
    "KXRAINAUSM", "KXRAINSTPM", "KXRAINDENM",
]

_WEATHER_SERIES_TICKERS = [
    "KXRAIN", "KXRAINWKND",
] + _WEATHER_MONTHLY_SERIES_TICKERS

# The main cursor can be deep in settled history when the nominees open.
# Fetch the active Grammy fields with their markets in the reserved pass.
# On Nov 20 the general series had 98 open events and 819 nested markets.
_OPEN_GRAMMY_SERIES_TICKERS = ["KXGRAMMY", "KXGRAMAOTY", "KXGRAMBNA"]

_RESCUE_SERIES_TICKERS = (
    _SPORTS_SERIES_TICKERS + _WEATHER_SERIES_TICKERS + _OPEN_GRAMMY_SERIES_TICKERS
)

#: Outcomes of merging one fetched event into the accumulator.
MERGE_ADDED = "added"        # the event was not held at all
MERGE_UPGRADED = "upgraded"  # held as a market-less shell, replaced with markets
MERGE_KEPT = "kept"          # already held with markets; the parse is redundant


def merge_fetched_event(all_events: dict, parsed_event) -> str:
    """Merge one parsed event into the fetch accumulator; say what happened.

    ux/1082 (#3250). Both rescue merges — the guaranteed series floor and the
    discovered half — used to read exactly `if ticker not in all_events`, which
    silently made the rescue UNABLE TO REPAIR THE ROW IT EXISTS FOR.

    The whole point of the supplementary fetch is that the main scan's coverage
    of a series is partial. But "partial" has two shapes, and that condition
    only handled one of them. When the main scan misses an event entirely the
    rescue adds it and works. When the main scan returns the event WITHOUT its
    nested markets — a market-less shell — the rescue re-fetches it properly,
    gets the markets, finds the ticker already present, and THROWS THE GOOD
    PARSE AWAY in favour of the empty one. The upsert loop's first statement is
    `if not event.markets: continue`, so the shell then ingests as nothing.

    That is what `KXRAINNYCM-26SEP` is: an event we hold, whose ten priced
    threshold markets we do not, on a card that therefore says there is nothing
    to show. Widening `_WEATHER_SERIES_TICKERS` alone would have fixed the nine
    cities we had never seen and left the one city we had — the visible half of
    #3250 — untouched, which is how this would have shipped looking fixed.

    So: a shell never wins over a parse that carries markets. The reverse is
    also guarded — a nested parse is never replaced by a later market-less one,
    which is the same bug pointed the other way.

    The return value is not decoration. `supplemented` is one half of an
    identity the fetch report checks every beat (main_scan + supplementary ==
    events_fetched, Queue 355 / #1845), and an UPGRADE adds no event — counting
    it would break that identity on exactly the beats where the repair worked.
    Callers increment on MERGE_ADDED only.
    """
    incumbent = all_events.get(parsed_event.event_ticker)
    if incumbent is None:
        all_events[parsed_event.event_ticker] = parsed_event
        return MERGE_ADDED
    if not incumbent.markets and parsed_event.markets:
        all_events[parsed_event.event_ticker] = parsed_event
        return MERGE_UPGRADED
    return MERGE_KEPT


def stripped_market_series() -> set:
    """The rescue series fetched WITHOUT nested markets — one derivation, one place.

    CERT-1893's follow-up (`L1B-047-GUARD-DERIVES-THE-WHOLE-RESCUE-SET`). This
    set decides two different things now: which empty events the backfill OWES
    (#2214) and, since #3190, which candidates the retention floor is allowed to
    CUT. The guard for the second was rebuilding the expression over
    `_SPORTS_SERIES_TICKERS` while the fetch built it over
    `_RESCUE_SERIES_TICKERS` — the same 34 series today, because neither weather
    ticker carries a heavy token, and silently different the day one does. A
    guard that reconstructs a production judgement instead of calling it is only
    accidentally testing production.

    So the expression lives here and both callers read it. Drift is not caught,
    it is unrepresentable.
    """
    return {
        st.upper()
        for st in _RESCUE_SERIES_TICKERS
        if any(tok in st.upper() for tok in _HEAVY_TOKENS)
    }


# Series whose supplementary fetch runs even when the main scan already
# produced an event with the same prefix.
#
# Q426: this set used to be the four game series, and the `any(...)`
# short-circuit below silently made partial coverage self-sealing for
# everything else. Tennis match series turn over DAILY — one stale
# KXATPMATCH event surviving in the listing is enough to satisfy
# `startswith` and skip the rescue for all 60 of today's, which is the
# shape our own data was already in (8 open KXATPMATCH rows, every one
# of them created 2026-08-19). "We have one of these" is not "we have
# these"; for a daily series it is the reverse.
#
# ux/1076: the rain series are here for the tennis reason, and our data was
# already in the self-sealing shape the paragraph above describes — 40 KXRAIN
# rows in the listing, not one of them open. `startswith` cannot tell "we have
# rain" from "we have today's rain", and for a series that mints a fresh event
# every morning those are opposites. Note also that "KXRAIN" is a prefix of
# "KXRAINWKND" and of every KXRAIN*M monthly series, so without this set a
# single stale weekend or monthly event would satisfy the short-circuit and
# skip the daily slate on its own.
#
# ux/1082: the MONTHLY series are here for a different reason from the daily
# ones, and it is worth naming because the short-circuit above is keyed on the
# series string (`st not in _ALWAYS_FETCH_SERIES`) and NOT on the prefix — so
# "KXRAIN" being in this set does nothing for "KXRAINNYCM". A monthly series
# mints one event a month and keeps its settled ones in the listing forever
# (36 KXRAINNYCM events at the venue, 26AUG finalized, 26SEP active), so
# `any(startswith)` is satisfied on every single beat by a dead row. Without
# membership here the monthly rescue would be skipped 100% of the time, which
# is the strongest form of the self-sealing bug on this list, not the weakest:
# a daily series at least fails intermittently.
_ALWAYS_FETCH_SERIES = {
    "KXHEISMAN", "KXNBACUP1STTEAM",
    "KXNBAGAME", "KXNHLGAME", "KXMLBGAME", "KXNFLGAME",
    "KXEUROLEAGUEGAME",
    # #1898: daily turnover, exactly like its four siblings above. Without
    # membership here one stale WNBA event surfacing in the main scan satisfies
    # the `any(startswith)` short-circuit and skips the whole slate — the
    # difference between "some" and "all" is every game page.
    "KXWNBAGAME",
    # #8569: esports matches turn over daily too — one stale match surfacing in
    # the main scan must not skip the rest of the day's slate.
    "KXCS2GAME", "KXLOLGAME", "KXDOTA2GAME", "KXVALORANTGAME",
    "KXATPMATCH", "KXWTAMATCH",
    "KXATPNATSTAGE", "KXWTANATSTAGE",
    # #8586: one exact-score event per match, so the same daily turnover.
    "KXATPEXACTMATCH", "KXWTAEXACTMATCH",
    "KXRAIN", "KXRAINWKND",
} | set(_WEATHER_MONTHLY_SERIES_TICKERS)

# #10719 (+ #10256): the per-game spread, total and player series, fetched as
# OPEN events with their markets attached, on every beat, before the floor.
#
# The golf-class gap again, and this time the main scan's own report names the
# mechanism. That scan walks `status=None` — every event Kalshi has ever listed,
# expiry-DESC — 5,000 events a beat on a resumable cursor, and 24 of 24 beats in
# the ring read `starved`, `never_wrapped`. Once the cursor passes the present
# it walks settled history and does not come back to today for weeks. Every
# series it alone reached stopped at that moment: MLB player series newest
# 09-28 06:56Z / 09-29 02:53Z, every WNBA spread/total/player series 09-28
# 06:56Z, NHL player series 07-17. Kalshi listed ~200 of them on the night's
# LAD@ATL and 95 on NY@ATL game 2 (2026-10-07); we held the winner only.
#
# KXMLBSPREAD/TOTAL/TEAMTOTAL were already on the floor and went dark anyway
# (newest 09-28 02:50Z), through the short-circuit above: the main scan is now
# paging through the regular season's settled MLB spreads, so "the scan already
# holds a KXMLBSPREAD event" was true on every beat and the rescue was skipped.
#
# Why `status="open"` and not the floor's `status=None`: the floor walks up to
# five 200-event pages of history per series (gotcha #41 — ask what the
# ordering starts on), which is affordable only stripped, and stripped means
# waiting on the bounded market backfill. Open-only is small enough to take
# nested. Measured at the venue 2026-10-07 ~00:30Z, one
# `/events?series_ticker=…&status=open&with_nested_markets=true&limit=200` per
# series: every one returned a single page of 0-13 events and at most 257
# markets (KXMLBHRR), in 0.11-0.18s. These rows only need their OPEN events
# from this pass; settled capture is `kalshi_settled`'s job (#995).
#
# Never short-circuited and upserted with the floor (`tasks/kalshi.py
# _floor_series_first`): they turn over nightly exactly like the winner series.
OPEN_NBA_PLAYER_SERIES = ("KXNBAPTS", "KXNBAREB", "KXNBAAST")

_OPEN_DERIVATIVE_SERIES_TICKERS = [
    # #14049: the standard NBA stats the game page can read today. The Nov 30
    # slate returned seven open events per series, 980 markets in three pages.
    *OPEN_NBA_PLAYER_SERIES,
    # MLB game-level and player series (#10719)
    "KXMLBSPREAD", "KXMLBTOTAL", "KXMLBTEAMTOTAL", "KXMLBF5", "KXMLBRFI",
    "KXMLBHIT", "KXMLBHR", "KXMLBTB", "KXMLBKS", "KXMLBRBI", "KXMLBHRR",
    "KXMLBSB",
    # WNBA spread, total and player series (#10719; #1898 left them out to
    # spend the backfill reserve on the winner only — this pass doesn't touch it)
    "KXWNBASPREAD", "KXWNBATOTAL", "KXWNBAPTS", "KXWNBAREB", "KXWNBAAST",
    "KXWNBA3PT",
    # NHL player series (#10256), dark since 2026-07-17
    "KXNHLPTS", "KXNHLGOAL", "KXNHLAST", "KXNHLSAVES",
]
#: Seconds the open pass may spend, carved from the main scan like every other
#: rescue reserve (its cursor is resumable). The three NBA pages took 0.88s
#: plus pacing and share the existing open-pass window.
_OPEN_DERIVATIVE_RESERVE_S = 15.0

# #995 attempt-8 (targeted): game-level series (GAME/SPREAD/TOTAL/1H/2H/
# WINNER/SERIES) explode into monster nested-markets payloads — the exact
# blobs whose sync parse froze the loop (KXMLBGAME, KXNBA1HSPREAD). Fetch
# them WITHOUT nested markets (tiny response); the empty-events backfill
# below fetches their markets per-event, lazily + bounded. Small
# championship series (KXNBA, KXNBAEAST, KXMLBAL…) keep nested.
_HEAVY_TOKENS = ("GAME", "SPREAD", "TOTAL", "1H", "2H", "WINNER", "SERIES")

#: Pages of `/markets?series_ticker=…` the empty-event backfill will walk for
#: one series before moving on (#3149). At `limit=1000` this is 10,000 markets;
#: the largest series measured at the venue on 2026-09-05 (`KXMLBGAME`, every
#: status) was 1,826 over 2 pages. The cap exists so one pathological series
#: cannot eat the whole reserve, not because any real one approaches it.
_BACKFILL_SERIES_MAX_PAGES = 10
# #999 / Queue #166: fetch the priority (golf) rescue tickers FIRST so
# they get first claim on the reserved supplementary window. Even with
# the main-scan cap, the earlier championship/game series could otherwise
# eat the whole reserve before the loop ever reached the golf entries at
# the tail of the list. `str.startswith` accepts a tuple; `sorted` is
# stable, so within each group the original order is preserved.
#
# ux/1076: the rain series join the priority group, on PERISHABILITY. Appending
# weather to `_RESCUE_SERIES_TICKERS` puts it at the tail of a ~60-series walk
# — precisely the position this constant exists because the deadline eats — and
# a rain event is the most perishable row on the exchange: KXRAIN-26SEP06 is
# worth something today and worthless on Sep 7, where a missed KXNBA beat costs
# nothing because the championship is still there in two hours. The two entries
# are one page each (~22 city markets, no _HEAVY_TOKEN), so they take ~1-2s of
# the 60s reserve. `sorted` is stable and the sports list is concatenated
# first, so golf keeps its first claim; what rain jumps is the ~50 non-priority
# sports series behind it.
_PRIORITY_RESCUE_PREFIXES = (
    "KXPGA", "KXLPGA", "KXLIV", "KXDPWORLD", "KXRAIN",
)


def _rescue_series_order(series: str) -> int:
    if series.startswith(_PRIORITY_RESCUE_PREFIXES):
        return 0
    # Keep the existing early series through the daily game moneylines.
    # Their event shells are inputs to the reserved market backfill.
    if series in _PRIMARY_SPORTS_SERIES_TICKERS:
        return 1
    if series in _OPEN_GRAMMY_SERIES_TICKERS:
        return 2
    return 3

# ---------------------------------------------------------------------------
# Series DISCOVERY (#2927 container principle, applied to series).
#
# The four constants above are a hand list, and `app/utils/kalshi_series_
# selection.py` carries the measurement that says why that is now the binding
# constraint rather than a safety net: Kalshi lists 140 tennis series, 39 of
# them carry open events, the hand list names 4 — and those 4 were the only
# tennis series in `futures_markets` whose newest row was from today. The US
# Open doubles draw (32 KXATPDOUBLES + 22 KXWTADOUBLES open events at the
# venue) was 0 open rows on our side, newest row five days cold.
#
# So membership becomes discovered. These constants are the BOUNDS on that
# discovery, not the membership itself.
# ---------------------------------------------------------------------------
#: Tags whose series are discovered. A tag goes in only once its open-event
#: population has been measured against the fetch budget. `Sports` in full is
#: ~4,073 series with open events across 13,946 open events — discovery scoped
#: to the whole category would need ~380s of paging against a 240s budget, so
#: "discover everything" is not a braver version of this, it is a beat that
#: finishes nothing.
#:
#: **Football added 2026-09-05 (lane1b/040).** Measured at the venue by tag
#: catalog + one exhausted open-listing census (70 pages, 13,946 events, 22s),
#: `scripts/census_sports_tag_coverage.py`, all nine SPORTS_TAGS:
#:
#:     tag              listed  live  openEv   UNCARRIED  selectable(openEv)
#:     Football            552   264    2874        2744          40 / 958
#:     Soccer             1403   580    3243        3243          40 / 390
#:     Baseball            214    98     883         794          40 / 351
#:     Basketball          534   138     321         315          40 / 199
#:     Tennis (today)      140    39     329         300          27 / 179
#:     Hockey               72    21      78          75          16 /  54
#:     Golf                118    19      22          21          18 /  21
#:     Olympics             46     0       0           0           0 /   0
#:     Winter Olympics       0     0       0           0           0 /   0
#:
#: Football is the darkest tag by a wide margin and the one in season: 2,744
#: open events the venue lists in series the hand list does not name. Soccer
#: holds more raw events but 2,526 of its 3,243 are `heavy_payload_shape`
#: (KXMLSGAME, KXLALIGAGAME…) — the #995 population — so its selectable yield is
#: 390 against Football's 958. Soccer is the natural next widening once the
#: market backfill's headroom is measured, not this one.
_DISCOVERY_TAGS = ("Tennis", "Football")
#: Hard cap on series one beat may ADD, across all tags, split per tag by
#: `_fair_shares`. Raised 40 → 60 on 2026-09-05, sized by replaying the shipped
#: per-series loop against the live venue rather than by arithmetic
#: (`scripts/probe_discovery_fetch_cost.py`). The cost is NOT proportional to
#: series count — football's nested pages carry 11,239 markets across 44 pages
#: where tennis's 27 pages carry 815 — so the whole selection was timed:
#:
#:     cap 60 (Tennis 27 + Football 33, 64 pages): 10 samples,
#:         median 16.7s, worst 22.3s, against `_DISCOVERY_RESERVE_S` = 25.0s
#:     cap 54 (27 + 27, 58 pages): median 16.1s, worst 17.5s
#:
#: So 60 fits with the worst observation still inside the reserve. The single
#: 22.3s outlier was a cold connection pool on the first run; the other nine
#: samples span 15.8-17.5s. Cost is dominated by the fixed `sleep(0.2)` per page
#: (12.8s of the 64-page total), which is why adding series is cheaper than the
#: series count suggests and why the page ceiling matters more than the cap.
#:
#: An overrun is survivable, not silent: the loop is deadline-checked per series
#: AND per page, so it truncates, reports `fetch_truncated_after`, and — because
#: the tags are interleaved — costs every tag its smallest series rather than one
#: tag its whole draw. It never eats the market backfill's 45s floor.
#:
#: 60 is also the number at which tennis loses nothing. Its selection is 27, so
#: on an equal split of 30 it releases 3 to Football, which takes 33. Measured:
#: `selected_per_tag = {'Football': 33, 'Tennis': 27}`, 0 tennis series lost
#: against the shipped tennis-only selection.
_DISCOVERY_MAX_SERIES = 60
#: Refuse a series holding more open events than one beat could drain.
_DISCOVERY_MAX_OPEN_EVENTS = 100
#: Events per page for a discovered series. `_MAIN_SCAN_PAGE_LIMIT`'s value and
#: for its reason (#995 attempt-10): a 200-event nested page decoded in ~67s
#: holding the GIL. Discovered series are fetched WITH nested markets, so they
#: take the page size that was measured safe for nested pages, not the 200 the
#: guaranteed floor uses for its mostly-stripped fetches.
_DISCOVERY_PAGE_LIMIT = 50
#: Per-series page ceiling, on top of the census-derived page count.
_DISCOVERY_MAX_PAGES = 3
#: Page ceiling for the census walk. Measured 2026-09-04: the whole open
#: listing is 72 pages of 200 at `with_nested_markets=false` and exhausts in
#: 17s. The ceiling is headroom over that, not a target.
_DISCOVERY_CENSUS_MAX_PAGES = 120


class KalshiAPIService(BaseAPIClient):
    """Service for interacting with Kalshi's Trading API."""

    BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"

    SPORTS_CATEGORIES = ["Sports"]
    SPORTS_TAGS = ["Olympics", "Winter Olympics", "Football", "Basketball", "Baseball", "Hockey", "Golf", "Tennis", "Soccer"]

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.getenv("KALSHI_API_KEY")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        # #995 attempt-5: EXPLICIT per-phase timeouts. The plain `timeout=30.0`
        # left the poll stuck in the FETCH phase to the 660s SIGKILL (attempt-4
        # phase marker read `fetch@0s`). A generic scalar timeout resets its read
        # window on every received byte, so a huge nested-markets response that
        # trickles never trips it. An explicit read timeout + short connect
        # timeout bounds each call hard; the wall-time cap in poll_kalshi is the
        # backstop for anything that still slips through.
        super().__init__(
            timeout=httpx.Timeout(connect=10.0, read=25.0, write=10.0, pool=10.0),
            headers=headers,
        )

    async def get_events(
        self,
        status: Optional[str] = "open",
        series_ticker: Optional[str] = None,
        with_nested_markets: bool = True,
        limit: int = 200,
        cursor: Optional[str] = None,
        deadline: Optional[float] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> tuple[list[dict], Optional[str]]:
        """
        Get events from Kalshi.

        Note: The events endpoint does NOT support category filtering.
        Use series_ticker to filter events by series instead.

        Args:
            status: Filter by status ('open', 'closed', 'settled')
            series_ticker: Filter to events in a specific series
            with_nested_markets: Include nested market data
            limit: Max results per page (1-200)
            cursor: Pagination cursor
            deadline: Optional time.monotonic() deadline. The retry/backoff span
                is bounded by it — once reached, return ([], cursor) instead of
                sleeping/retrying. #969: a settled-backfill page must not let the
                429-backoff retry span overrun the caller's time budget (the
                nested caller-3 × internal-4 retries could burn ~165s of sleeps
                and push the task past its 900s soft wall). Returns the INPUT
                cursor so the caller resumes/re-fetches this same page next run.

        Returns:
            Tuple of (events list, next cursor or None)
        """
        params = {
            "limit": min(limit, 200),
            "with_nested_markets": str(with_nested_markets).lower(),
        }
        if status:
            params["status"] = status
        if series_ticker:
            params["series_ticker"] = series_ticker
        if cursor:
            params["cursor"] = cursor

        import asyncio as _asyncio
        import time as _time

        def _tick(sub: str) -> None:
            # #995 attempt-9: fine-grained markers INSIDE get_events. attempt-8's
            # trigger-proof showed the loop freezes on a small nested=False page
            # even after decode moved off-thread — so the residual block is one of
            # these exact ops. If the poll still freezes, the marker names WHICH
            # (client.get vs decode) for attempt-10. Safe now that the marker
            # client is socket-timeout-bounded (can't itself freeze the loop).
            if progress_cb is not None:
                try:
                    progress_cb(sub)
                except Exception:
                    pass

        for _attempt in range(4):
            # #969: never start another attempt past the deadline.
            if deadline is not None and _time.monotonic() >= deadline:
                return [], cursor
            _tick(f"get_events:req:a{_attempt}")
            response = await self.client.get(
                f"{self.BASE_URL}/events",
                params=params,
            )
            _tick(f"get_events:resp:{response.status_code}")
            if response.status_code == 429:
                # #969: cap the backoff (was 5/10/15/20 = up to 50s) and never
                # sleep past the deadline.
                _backoff = min(5 * (_attempt + 1), 10)
                if deadline is not None:
                    _backoff = min(_backoff, max(0.0, deadline - _time.monotonic()))
                    if _backoff <= 0:
                        return [], cursor
                await _asyncio.sleep(_backoff)
                continue
            response.raise_for_status()
            # #995 attempt-8→10: decode the nested-markets payload with orjson.
            # attempt-8 moved response.json() to a thread believing that freed the
            # loop, but the C json parser NEVER releases the GIL — so a 200-event
            # nested page held the GIL ~67s inside the thread, freezing the loop
            # anyway (marker pinned at `get_events:decode:done@67s`, past the
            # wait_for(45s) bound it could never fire). orjson decodes the same
            # payload ~5-10x faster (sub-second GIL hold at limit=50), so wait_for/
            # deadline timers actually run between pages. to_thread still wraps it
            # as belt-and-suspenders for the rare huge page.
            _tick("get_events:decode:start")
            data = await _asyncio.to_thread(_decode_json, response.content)
            _tick("get_events:decode:done")

            events = data.get("events") or []
            next_cursor = data.get("cursor")

            return events, next_cursor

        response.raise_for_status()
        return [], None

    async def get_event(
        self,
        event_ticker: str,
        with_nested_markets: bool = True,
    ) -> Optional[dict]:
        """Get an identity-checked event with its native markets; only 404 is None."""
        import asyncio as _asyncio
        params = {"with_nested_markets": str(with_nested_markets).lower()}
        for _attempt in range(3):
            try:
                response = await self.client.get(
                    f"{self.BASE_URL}/events/{event_ticker}",
                    params=params,
                )
                if response.status_code == 404:
                    return None
                if response.status_code == 429 and _attempt < 2:
                    await _asyncio.sleep(3 * (_attempt + 1))
                    continue
                response.raise_for_status()
                return kalshi_event_envelope(
                    response.json(), event_ticker, require_markets=with_nested_markets
                )
            except httpx.HTTPError:
                if _attempt < 2:
                    await _asyncio.sleep(1)
                    continue
                raise
        raise RuntimeError("Kalshi event retry budget exhausted")

    async def get_series_metadata(self, series_ticker: str) -> Optional[dict]:
        """Get a single series by ticker. Returns None only for 404.

        #5637. The sport tag lives on the SERIES — nothing in the `/events`
        payload carries it — so an unmapped ticker needs this one read to be
        classified by the venue's own word instead of by guessing at the
        market's name. Fetched per SERIES and cached by the caller, never per
        market: the whole sports catalogue is ~3,800 series and only the
        handful with no ticker mapping ever reach here.

        Shaped after `get_event` above, and for the same reason (gotcha #36):
        `None` means "this series does not exist", 404 and nothing else.

        🔴 CERT-2737 found this docstring describing a contract the body did not
        keep. Every other exit — a 429 that outlived its retries, a 5xx, a
        timeout, a transport error — also `return None`, so "the venue has no
        such series" and "we could not ask the venue" arrived at the caller as
        the same value. The caller then cached that answer for the life of the
        process, which is gotcha #53 exactly: an empty result is a response
        SHAPE, not an absence.

        So a persistent failure now RAISES :class:`KalshiSeriesLookupError`. The
        caller decides — the poller degrades to the old cascade for this beat
        and declines to cache, the repair rail counts the row `indeterminate`
        and writes nothing. Neither can any longer mistake a sick request for a
        verdict about the series.
        """
        import asyncio as _asyncio
        last_error: Optional[str] = None
        for _attempt in range(3):
            try:
                response = await self.client.get(
                    f"{self.BASE_URL}/series/{series_ticker}",
                )
                if response.status_code == 404:
                    return None
                if response.status_code == 429:
                    last_error = "429 from the venue"
                    await _asyncio.sleep(3 * (_attempt + 1))
                    continue
                response.raise_for_status()
                return response.json().get("series")
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if _attempt < 2:
                    await _asyncio.sleep(1)
                    continue
                break
        raise KalshiSeriesLookupError(
            f"could not read Kalshi series {series_ticker} after 3 attempts "
            f"({last_error or 'no response'})"
        )

    async def get_series(
        self,
        category: Optional[str] = None,
        tags: Optional[str] = None,
        limit: int = 200,
        cursor: Optional[str] = None,
    ) -> tuple[list[dict], Optional[str]]:
        """
        Get series from Kalshi. Series support category and tags filtering.

        Args:
            category: Filter by category (e.g., "Sports")
            tags: Comma-separated tags to filter by (e.g., "Olympics,Winter Olympics")
            limit: Max results per page
            cursor: Pagination cursor

        Returns:
            Tuple of (series list, next cursor or None)
        """
        params = {"limit": min(limit, 200)}
        if category:
            params["category"] = category
        if tags:
            params["tags"] = tags
        if cursor:
            params["cursor"] = cursor

        response = await self.client.get(
            f"{self.BASE_URL}/series",
            params=params,
        )
        response.raise_for_status()
        data = response.json()

        series = data.get("series") or []
        next_cursor = data.get("cursor")

        return series, next_cursor

    async def get_tags_by_categories(self) -> dict:
        """
        Get tags organized by series categories from Kalshi's search API.

        Returns a mapping of category names to their associated tags.
        This reveals subcategories like Olympics under Sports.
        """
        response = await self.client.get(
            f"{self.BASE_URL}/search/tags_by_categories",
        )
        response.raise_for_status()
        return response.json()

    async def get_market(self, ticker: str) -> Optional[dict]:
        """Get a single market by ticker. Returns None only for 404."""
        import asyncio as _asyncio
        for _attempt in range(3):
            try:
                response = await self.client.get(
                    f"{self.BASE_URL}/markets/{ticker}",
                )
                if response.status_code == 404:
                    return None
                if response.status_code == 429:
                    await _asyncio.sleep(3 * (_attempt + 1))
                    continue
                response.raise_for_status()
                return response.json().get("market")
            except Exception:
                if _attempt < 2:
                    await _asyncio.sleep(1)
                    continue
                return None
        return None

    async def market_exists(self, ticker: str) -> Optional[bool]:
        """Does the venue still serve this market? ``True`` / ``False`` / ``None``.

        Three returns because there are three facts, and :meth:`get_market`
        cannot tell two of them apart. That method is documented "None only for
        404", but its own ``except Exception`` arm also returns ``None`` after
        three attempts — so a DNS blip, a timeout and a genuine 404 arrive as the
        same value (gotcha #36). Reading that ``None`` as "the venue delisted it"
        is how a network wobble would withdraw prices from live markets.

        * ``False`` — a 404 was actually observed. Kalshi keeps EVENT rows
          forever and purges MARKET rows (gotcha #35), so a 404 here is the
          venue saying this contract is gone and no number will return from it.
        * ``True`` — a 2xx was observed. The contract is still listed, whatever
          its status; ``finalized`` markets answer 200 and must not be retired.
        * ``None`` — we could not tell. Every caller must treat this as "no
          evidence", never as an absence.

        Measured against the live venue 2026-09-09 on the #4253 cohort: all 41
        stored legs that are absent from their event's nested book answered 404,
        and three controls still in the book answered 200 — including
        ``KXIPOSTARLINK-26SEP01``, which is ``finalized`` with ``result=no`` and
        is exactly the row a status-blind rule would have retired.
        """
        import asyncio as _asyncio
        for _attempt in range(3):
            try:
                response = await self.client.get(
                    f"{self.BASE_URL}/markets/{ticker}",
                )
                if response.status_code == 404:
                    return False
                if response.status_code == 429:
                    await _asyncio.sleep(3 * (_attempt + 1))
                    continue
                response.raise_for_status()
                return True
            except Exception:
                if _attempt < 2:
                    await _asyncio.sleep(1)
                    continue
                return None
        return None

    async def get_markets(
        self,
        status: Optional[str] = "open",
        event_ticker: Optional[str] = None,
        limit: int = 1000,
        cursor: Optional[str] = None,
        series_ticker: Optional[str] = None,
        min_settled_ts: Optional[int] = None,
        max_settled_ts: Optional[int] = None,
        mve_filter: Optional[str] = None,
        tickers: Optional[list[str]] = None,
    ) -> tuple[list[dict], Optional[str]]:
        """
        Get markets from Kalshi.

        Args:
            status: Filter by status ('open', 'closed', 'settled')
            event_ticker: Filter to specific event
            limit: Max results per page (1-1000)
            cursor: Pagination cursor
            series_ticker: Filter to every event of one series (#3149). The
                venue has always supported this; we only ever asked one event
                at a time. Measured 2026-09-05 against the live endpoint:
                `KXMLBGAME` with no status filter is 1,826 markets over 2 pages
                in 1.0s, spanning every event of the series and each market
                carrying its own `event_ticker`. The empty-event backfill was
                paying one request plus a mandatory 0.3s sleep PER EVENT for
                the same data.
            min_settled_ts / max_settled_ts: Unix-second bounds on the
                market's own ``settlement_ts`` (#2722). Read live 2026-10-14:
                both bounds are honoured and pages come newest-first, so a
                window is walked to its end by following the cursor. Only the
                settled-feed arm passes them; every other caller sends the
                params it always sent.
            mve_filter: ``"exclude"`` drops multivariate combo markets, which
                we never ingest and which dominate the settled volume.
            tickers: Named market tickers, sent as the venue's comma-separated
                ``tickers`` filter (#10090 30-second poll): many markets in one
                read. A ticker the venue does not return is absent from the
                list, never an error; callers key by ``ticker``.

        Returns:
            Tuple of (RAW markets list, next cursor or None). 🔴 The dicts are
            the venue's own JSON, **unparsed** — a caller that reads prices off
            them must go through :meth:`parse_markets`, because the live
            endpoint no longer emits the cent-based `yes_bid`/`yes_ask`/
            `last_price` keys AT ALL (measured 2026-09-06; see #3569).
        """
        params = {
            "limit": min(limit, 1000),
        }
        if status:
            params["status"] = status
        if event_ticker:
            params["event_ticker"] = event_ticker
        if series_ticker:
            params["series_ticker"] = series_ticker
        if min_settled_ts is not None:
            params["min_settled_ts"] = int(min_settled_ts)
        if max_settled_ts is not None:
            params["max_settled_ts"] = int(max_settled_ts)
        if mve_filter:
            params["mve_filter"] = mve_filter
        if tickers:
            params["tickers"] = ",".join(tickers)
        if cursor:
            params["cursor"] = cursor

        response = await self.client.get(
            f"{self.BASE_URL}/markets",
            params=params,
        )
        response.raise_for_status()
        data = response.json()

        markets = data.get("markets") or []
        next_cursor = data.get("cursor")

        return markets, next_cursor

    def parse_markets(self, raw_markets: list[dict]) -> list[KalshiMarket]:
        """Parse raw :meth:`get_markets` dicts into :class:`KalshiMarket` objects.

        The public face of ``_parse_market`` (#3569). Every other Kalshi
        surface reaches the venue through ``get_events``/``get_event``, which
        parse on the way out; ``get_markets`` alone hands back the venue's raw
        JSON, and the one caller that read prices off it
        (``_poll_live_prediction_market_prices``, the 2-minute live poll) read
        ``yes_bid``/``yes_ask``/``last_price`` — keys the venue **no longer
        returns at all**. Measured against the live endpoint 2026-09-06: an
        open ATP match market carries `yes_bid_dollars` `'0.6100'`,
        `yes_ask_dollars` `'0.6200'`, `last_price_dollars` `'0.6200'`,
        `volume_fp`, and no cent-based key of any name. So the branch skipped
        every market, silently, on every beat.

        Prices come back as DECIMAL probabilities (0-1) — ``'0.6200'`` is
        ``0.62``, not ``62``. A caller that "converts cents" by dividing the
        result by 100 gets 0.0062, which is still inside ``0 < p < 1`` and so
        is stored and charted without ever raising.

        A dict the parser cannot read is dropped (it logs), so the returned
        list may be shorter than the input — key results by each object's own
        ``ticker``, never by position.
        """
        parsed: list[KalshiMarket] = []
        for market_data in raw_markets or []:
            market = self._parse_market(market_data)
            if market:
                parsed.append(market)
        return parsed

    @staticmethod
    def _candlesticks_retry_delay(
        response: object,
        attempt: int,
        *,
        base_delay: float = 1.0,
        max_delay: float = 10.0,
    ) -> float:
        """Pause seconds before retrying a 429 candlestick response."""
        headers = getattr(response, "headers", None)
        raw = None
        if headers is not None:
            raw = headers.get("Retry-After") or headers.get("retry-after")
        if raw is not None:
            try:
                return max(0.1, min(float(raw), max_delay))
            except (TypeError, ValueError):
                pass
        return min(base_delay * (2**attempt), max_delay)

    @staticmethod
    def _normalize_candle_list(raw_candles: list[dict]) -> list[dict]:
        """Reduce raw Kalshi candles via candle_yes_price."""
        normalized = []
        for c in raw_candles or []:
            ts = c.get("end_period_ts")
            if ts is None:
                continue
            price = candle_yes_price(c)
            if price is None:
                continue
            normalized.append({"t": ts, "yes_price": price})
        return normalized

    async def _request_candlesticks(
        self,
        *,
        tickers: Sequence[str],
        period_interval: int,
        start_ts: int | None,
        end_ts: int | None,
        max_retries: int = 3,
        deadline: float | None = None,
    ) -> dict:
        """Call GET /markets/candlesticks, retrying HTTP 429 with Retry-After/backoff."""
        if start_ts is None:
            start_ts = int(_time.time()) - 90 * 86400
        if end_ts is None:
            end_ts = int(_time.time())
        url = f"{self.BASE_URL}/markets/candlesticks"
        params = {
            "market_tickers": ",".join(tickers),
            "period_interval": period_interval,
            "start_ts": start_ts,
            "end_ts": end_ts,
        }
        for attempt in range(max_retries + 1):
            response = await self.client.get(url, params=params)
            if getattr(response, "status_code", 200) == 429 and attempt < max_retries:
                delay = self._candlesticks_retry_delay(response, attempt)
                if deadline is not None:
                    remaining = deadline - _time.monotonic()
                    if remaining <= 0 or delay >= remaining:
                        response.raise_for_status()
                        return response.json()  # pragma: no cover
                await _asyncio.sleep(delay)
                continue
            response.raise_for_status()
            return response.json()
        return {}  # pragma: no cover - unreachable

    async def get_markets_candlesticks_raw(
        self,
        tickers: list[str],
        period_interval: int = 60,
        start_ts: int | None = None,
        end_ts: int | None = None,
        *,
        max_retries: int = 3,
        deadline: float | None = None,
    ) -> dict[str, list[dict]]:
        """Raw candlesticks for MANY tickers in one request, keyed by ticker.

        Added for live/059. `GET /markets/candlesticks` has always taken a
        `market_tickers` LIST; :meth:`get_market_candlesticks_raw` throws that
        away by reading `markets[0]`, which is correct for its one caller and
        wasteful for a caller that wants a whole winner field. Drawing the top
        twelve outcomes of the US Open men's title at three granularities is 36
        requests one at a time and 3 batched.

        🔴 **THE RESPONSE IS NOT IN REQUEST ORDER AND IS NOT THE SAME LENGTH.**
        Measured against the live endpoint 2026-09-04: asking for
        `ALC,NOSUCHXYZ,SHE` returns TWO entries, ordered `SHE, ALC`. A caller
        that zips the response against its own ticker list therefore mislabels
        every series after the first gap — Shelton's 9% curve drawn as Alcaraz's
        43% one, silently, with no error anywhere. The only safe key is each
        entry's own `market_ticker` field, which is what this returns, and a
        ticker the venue omitted is simply absent from the dict rather than
        present and empty (an omission and an empty series are different facts —
        gotcha #53).

        Raises on transport/HTTP failure rather than swallowing, so a chunked
        caller can count the window it lost instead of recording it as "no data".
        """
        if not tickers:
            return {}
        data = await self._request_candlesticks(
            tickers=tickers,
            period_interval=period_interval,
            start_ts=start_ts,
            end_ts=end_ts,
            max_retries=max_retries,
            deadline=deadline,
        )
        out: dict[str, list[dict]] = {}
        for entry in data.get("markets") or []:
            ticker = entry.get("market_ticker")
            if not ticker:
                continue
            out[ticker] = entry.get("candlesticks") or []
        return out

    async def get_market_candlesticks_raw(
        self,
        ticker: str,
        period_interval: int = 60,
        start_ts: int | None = None,
        end_ts: int | None = None,
        *,
        max_retries: int = 3,
        deadline: float | None = None,
    ) -> list[dict]:
        """The UNNORMALIZED candlesticks for one market ticker.

        Added for live/035. :meth:`get_market_candlesticks` reduces each candle
        to one number before the caller sees it, and its reduction is wrong at
        settlement (see the note on that method). A caller that needs to make
        its own price decision — because it is drawing a chart a person reads,
        not filling a calibration bucket — needs the whole candle: both sides of
        the book AND the last traded price.

        Raises on transport/HTTP failure rather than swallowing, so a chunked
        caller can count the window it lost instead of recording it as "no data"
        (gotcha #53).
        """
        data = await self._request_candlesticks(
            tickers=[ticker],
            period_interval=period_interval,
            start_ts=start_ts,
            end_ts=end_ts,
            max_retries=max_retries,
            deadline=deadline,
        )
        raw_markets = data.get("markets", [])
        if not raw_markets:
            return []
        return raw_markets[0].get("candlesticks", []) or []

    async def get_market_candlesticks(
        self,
        ticker: str,
        period_interval: int = 60,
        start_ts: int | None = None,
        end_ts: int | None = None,
        *,
        max_retries: int = 3,
        deadline: float | None = None,
    ) -> list[dict]:
        """Get historical candlestick data for a market.

        Uses the batch endpoint GET /markets/candlesticks (the old per-market
        endpoint /markets/{ticker}/candlesticks was deprecated).

        THE FLAW live/035 NAMED HERE IS FIXED (CAL-P1084, #4730). The old
        reduction was ``(bid+ask)/2`` falling back to whichever side was
        non-zero, and it never read the trade price sitting in the same candle:
        at settlement a losing market's book is bid 0.00 / ask 1.00, so a loser
        normalized to the ask. live/035 left it because its two consumers
        (``kalshi_cliff``, ``_backfill_kalshi_price_history``) fill calibration
        buckets that were not that queue's to change; the calibration lane
        measured the cost and changed them. On Kalshi's own candles for
        ``KXPGAR2TOP10-TOC26`` the old rule published Sam Burns (lost) at 0.88
        against a 0.05 trade and Matt Fitzpatrick (won) at 0.535 against 0.95.

        The reduction now lives in :mod:`app.utils.kalshi_candle_price`, which
        carries the policy and the evidence. A caller that wants the whole
        candle — both sides of the book AND the trade — still uses
        :meth:`get_market_candlesticks_raw`.

        Raises on HTTP/transport failure (after bounded 429 retries honoring
        ``Retry-After``) rather than returning ``[]`` (gotchas #36 and #53).
        """
        data = await self._request_candlesticks(
            tickers=[ticker],
            period_interval=period_interval,
            start_ts=start_ts,
            end_ts=end_ts,
            max_retries=max_retries,
            deadline=deadline,
        )
        raw_markets = data.get("markets", [])
        if not raw_markets:
            return []
        return self._normalize_candle_list(raw_markets[0].get("candlesticks", []))

    async def get_market_trades(
        self,
        ticker: str,
        limit: int = 100,
        cursor: str | None = None,
    ) -> tuple[list[dict], str | None]:
        """Get trade history for a market.

        Returns list of trades with created_time, yes_price_dollars, count_fp.
        Works for settled markets (unlike candlesticks) but Kalshi purges
        older trade data — returns empty for old markets.
        """
        params: dict = {"ticker": ticker, "limit": min(limit, 100)}
        if cursor:
            params["cursor"] = cursor

        response = await self.client.get(
            f"{self.BASE_URL}/markets/trades",
            params=params,
        )
        response.raise_for_status()
        data = response.json()
        return data.get("trades", []), data.get("cursor") or None

    # ── #683: the historical (archive) tier ─────────────────────────────────
    #
    # Kalshi moves a market settled before ``market_settled_ts`` out of the live
    # ``/markets`` family and into ``/historical/*``. The live candlestick and
    # trade reads above then answer 200-empty for it, which is the shape
    # ``kalshi_retention`` measured as "purged" — the archive is where it went.
    # All three methods RAISE on HTTP failure (gotcha #36: a 429 must re-raise,
    # never read as "nothing there") AND on a malformed 200, and none clamps or
    # invents a parameter.
    # Callers: ``app.services.kalshi_archive_recovery`` (the read-only planner;
    # the payload method's bytes travel in its plan to the attended import).

    async def get_historical_cutoff(self) -> dict:
        """``GET /historical/cutoff`` — the provider's own tier boundaries.

        Read fresh every run: ``market_settled_ts`` advances about daily
        (2026-08-14, -15, -16 on three consecutive reads), so a stored copy is a
        wrong routing rule within a day.
        """
        response = await self.client.get(f"{self.BASE_URL}/historical/cutoff")
        response.raise_for_status()
        return parse_historical_cutoff(response.json())

    async def get_historical_markets(
        self,
        *,
        event_ticker: Optional[str] = None,
        series_ticker: Optional[str] = None,
        limit: int = 100,
        cursor: Optional[str] = None,
    ) -> tuple[list[dict], Optional[str]]:
        """One page of ``GET /historical/markets``; ``(markets, next_cursor)``.

        An empty page with an empty cursor is a response SHAPE, not proof the
        market never existed (gotcha #53) — the KXNCAAMB listing returned
        exactly that on 2026-10-15 while its sibling series were archived. An
        empty page WITH a cursor is not the end of the listing at all. A body
        that is not that shape raises :class:`KalshiArchiveResponseMalformed`
        rather than reading as an empty page.
        """
        params = historical_markets_params(
            event_ticker=event_ticker,
            series_ticker=series_ticker,
            limit=limit,
            cursor=cursor,
        )
        response = await self.client.get(
            f"{self.BASE_URL}/historical/markets", params=params
        )
        response.raise_for_status()
        return parse_historical_markets(response.json())

    async def get_historical_market_candlesticks_payload(
        self,
        ticker: str,
        *,
        period_interval: int,
        start_ts: int,
        end_ts: int,
    ) -> "KalshiArchiveCandlePayload":
        """One archive candle response WITH its lineage, for a stored import. (#683)

        The documented body is ``{"ticker": …, "candlesticks": […]}``. The echoed
        ``ticker`` is the provider's own statement of which market these candles
        belong to, so it is kept and checked, never dropped: a body that names a
        different market, or names none, raises
        :class:`KalshiArchiveResponseMalformed` (``ticker_mismatch`` /
        ``ticker_missing``) instead of being filed under the ticker we asked
        about. ``raw_body`` is the exact response text and ``raw_sha256`` its
        digest, so a stored interval can name the bytes it came from and a later
        run can re-verify carried windows without asking again.
        """
        response = await self.client.get(
            f"{self.BASE_URL}{historical_candles_path(ticker)}",
            params={
                "period_interval": int(period_interval),
                "start_ts": int(start_ts),
                "end_ts": int(end_ts),
            },
        )
        response.raise_for_status()
        return KalshiArchiveCandlePayload.from_text(
            requested_ticker=ticker,
            raw_body=response.text,
            retrieved_at=datetime.now(timezone.utc).isoformat(),
        )

    async def get_historical_market_candlesticks_raw(
        self,
        ticker: str,
        *,
        period_interval: int,
        start_ts: int,
        end_ts: int,
    ) -> list[dict]:
        """UNNORMALIZED archive candles for one exact market ticker.

        ``GET /historical/markets/{ticker}/candlesticks``. Archive candles spell
        their prices WITHOUT the ``_dollars`` suffix the live endpoint uses
        (``price.close``, ``yes_bid.close``), so they must not be fed to
        :func:`candle_yes_price` as-is — it would see no price at all. The
        reduction lives in :mod:`app.utils.kalshi_archive_history`. The window
        is required: an archive read has no honest default span. A body without
        a ``candlesticks`` list raises :class:`KalshiArchiveResponseMalformed`;
        only a real ``[]`` is an empty answer.
        """
        from urllib.parse import quote

        response = await self.client.get(
            f"{self.BASE_URL}/historical/markets/{quote(ticker, safe='')}/candlesticks",
            params={
                "period_interval": int(period_interval),
                "start_ts": int(start_ts),
                "end_ts": int(end_ts),
            },
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise KalshiArchiveResponseMalformed(
                "historical_candlesticks", f"body_{type(data).__name__}"
            )
        candles = data.get("candlesticks")
        if not isinstance(candles, list):
            raise KalshiArchiveResponseMalformed(
                "historical_candlesticks",
                (
                    "candlesticks_missing"
                    if candles is None
                    else f"candlesticks_{type(candles).__name__}"
                ),
            )
        return candles

    async def get_market_candlesticks_batch(
        self,
        tickers: list[str],
        period_interval: int = 60,
        start_ts: int | None = None,
        end_ts: int | None = None,
        *,
        max_retries: int = 3,
        deadline: float | None = None,
    ) -> dict[str, list[dict]]:
        """Get normalized candlestick data for multiple markets in one API call.

        Reduces each candle through the SAME
        :func:`app.utils.kalshi_candle_price.candle_yes_price` as
        :meth:`get_market_candlesticks`, and raises on HTTP/transport failure
        (after bounded 429 retries) instead of returning ``{}`` (gotchas #36/#53).
        """
        if not tickers:
            return {}
        data = await self._request_candlesticks(
            tickers=tickers,
            period_interval=period_interval,
            start_ts=start_ts,
            end_ts=end_ts,
            max_retries=max_retries,
            deadline=deadline,
        )
        results: dict[str, list[dict]] = {}
        for market in data.get("markets", []):
            ticker = market.get("market_ticker", "")
            if not ticker:
                continue
            results[ticker] = self._normalize_candle_list(
                market.get("candlesticks", [])
            )
        return results

    async def _discover_series_tickers(
        self,
        categories: list[str],
        tags: Optional[list[str]] = None,
    ) -> list[str]:
        """
        Discover all series tickers for the given categories and tags.

        Strategy:
        1. Query each category (e.g., "Sports") to get all series
        2. Also query each tag within the primary category to find
           subcategory series (e.g., Olympics under Sports)

        Args:
            categories: List of Kalshi category names
            tags: Optional list of tags to search within categories

        Returns:
            Deduplicated list of series tickers
        """
        import asyncio

        tickers: set[str] = set()
        request_count = 0

        # Phase 1: Discover series by category
        for category in categories:
            cursor = None
            page_count = 0
            max_pages = 10
            category_tickers = set()

            try:
                while page_count < max_pages:
                    if request_count > 0:
                        await asyncio.sleep(0.5)

                    series_list, cursor = await self.get_series(
                        category=category,
                        cursor=cursor,
                    )
                    request_count += 1

                    for s in series_list:
                        ticker = s.get("ticker")
                        if ticker:
                            tickers.add(ticker)
                            category_tickers.add(ticker)

                    page_count += 1
                    if not cursor:
                        break

            except Exception as e:
                logger.warning("Error fetching Kalshi series for category %s: %s", category, e)
                continue

            if category_tickers:
                logger.info(
                    "Category '%s': found %d series tickers: %s",
                    category, len(category_tickers),
                    sorted(category_tickers)[:20],
                )
            else:
                logger.info("Category '%s': no series found (empty or null response)", category)

        # Phase 2: Discover additional series by tags (subcategories)
        if tags:
            primary_category = categories[0] if categories else None
            for tag in tags:
                cursor = None
                page_count = 0
                max_pages = 5
                tag_tickers = set()

                try:
                    while page_count < max_pages:
                        if request_count > 0:
                            await asyncio.sleep(0.5)

                        series_list, cursor = await self.get_series(
                            category=primary_category,
                            tags=tag,
                            cursor=cursor,
                        )
                        request_count += 1

                        for s in series_list:
                            ticker = s.get("ticker")
                            if ticker and ticker not in tickers:
                                tag_tickers.add(ticker)
                                tickers.add(ticker)

                        page_count += 1
                        if not cursor:
                            break

                except Exception as e:
                    logger.warning("Error fetching Kalshi series for tag '%s': %s", tag, e)
                    continue

                if tag_tickers:
                    logger.info(
                        "Tag '%s': found %d NEW series tickers: %s",
                        tag, len(tag_tickers), sorted(tag_tickers)[:20],
                    )

        logger.info("Discovered %d unique series tickers total (%d API requests)", len(tickers), request_count)
        return sorted(tickers)

    async def census_open_series(
        self,
        deadline: Optional[float] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> tuple[dict[str, int], dict]:
        """Count OPEN events per series across the entire exchange listing.

        This is the measurement that makes series discovery affordable. The
        catalog says what EXISTS (3,648 sports series); this says what is
        actually live right now (1,263 of them), which is the only population a
        rescue loop can be sized against.

        It is cheap for one reason: ``with_nested_markets=false``. The main scan
        pages the same listing at 50/page WITH nested markets and has never once
        walked it to the end — 24 of 24 beats in the ring read ``stop_reason:
        max_pages``. Stripped of markets the same listing is 200/page and
        exhausts in **72 pages / 17s measured 2026-09-04**, because the cost was
        never the pagination, it was decoding nested markets we then throw away.
        We are counting tickers here, so we ask for none.

        Returns ``(counts, receipt)`` where ``counts`` maps a series prefix (the
        ticker up to the first ``-``) to its open-event count. ``receipt``
        carries ``exhausted`` — **the caller must not cache a census that is
        False**. A truncated walk under-counts, and every series it never
        reached looks dormant rather than missed; caching that would freeze the
        exact gap this exists to find for the whole TTL.

        Never raises: a census is a bounded improvement to the rescue, and a
        rescue must not fail because an optimisation did.
        """
        import asyncio
        import time as _time

        counts: dict[str, int] = {}
        cursor: Optional[str] = None
        pages = 0
        events_seen = 0
        exhausted = False
        error: Optional[str] = None
        _t0 = _time.monotonic()

        def _tick(sub: str) -> None:
            if progress_cb is not None:
                try:
                    progress_cb(sub)
                except Exception:
                    # A dropped phase marker is acceptable; a census that fails
                    # because its own telemetry failed is not (#995 attempt-9).
                    pass

        try:
            while pages < _DISCOVERY_CENSUS_MAX_PAGES:
                if deadline is not None and _time.monotonic() >= deadline:
                    break
                if pages:
                    await asyncio.sleep(0.1)
                _tick(f"fetch:census:p{pages}")
                # A hung page is caught here rather than by the try below: the
                # except only catches raises, not hangs (#995 attempt-7).
                raw_events, cursor = await asyncio.wait_for(
                    self.get_events(
                        status="open",
                        with_nested_markets=False,
                        limit=200,
                        cursor=cursor,
                        deadline=deadline,
                        progress_cb=progress_cb,
                    ),
                    timeout=30.0,
                )
                for ed in raw_events:
                    prefix = event_series_ticker(ed.get("event_ticker") or "")
                    if prefix:
                        counts[prefix] = counts.get(prefix, 0) + 1
                        events_seen += 1
                pages += 1
                if not cursor or not raw_events:
                    exhausted = True
                    break
        except Exception as e:  # noqa: BLE001 — see docstring
            error = f"{type(e).__name__}: {e}"
            logger.warning("Kalshi open-series census stopped early: %s", error)

        receipt = {
            "pages": pages,
            "events": events_seen,
            "series": len(counts),
            "exhausted": exhausted,
            "elapsed_s": round(_time.monotonic() - _t0, 1),
        }
        if error:
            receipt["error"] = error
        logger.info("Kalshi open-series census: %s", receipt)
        return counts, receipt

    async def discover_series_for_tags(
        self,
        tags: Sequence[str],
        deadline: Optional[float] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> tuple[list[str], dict]:
        """Every series ticker the venue lists for these tags.

        Asks the venue what exists rather than reading it off our own ingest
        tables — notice 26's rule, and the reason yesterday's "0 US Open doubles
        markets on Kalshi" census was wrong: it measured our mirror. The answer
        here is the venue's own catalog, so a series we have never held is
        exactly as visible as one we have.

        The receipt carries ``by_tag`` — the tickers themselves, per tag, not
        just a count. Selection needs to know which tag a ticker came from,
        because the cap is split per tag rather than shared (lane1b/040): a flat
        list cannot express "tennis keeps its 27", and ranked flat against
        Football's catalog tennis drops to 3. ``by_tag`` lives in the catalog
        sub-receipt, which ``summarize_discovery_receipt`` drops, so it costs the
        persisted ring nothing.

        Never raises, for the same reason as the census.
        """
        import asyncio
        import time as _time

        tickers: list[str] = []
        seen: set[str] = set()
        per_tag: dict[str, int] = {}
        by_tag: dict[str, list[str]] = {}
        requests = 0
        error: Optional[str] = None
        # CERT-963's repair. Completeness is PER TAG because the failure is per
        # tag: this loop swallows a tag's exception and carries on, so a catalog
        # where Tennis raised and Football answered is indistinguishable, from
        # the outside, from a catalog where Kalshi genuinely lists no tennis
        # series. Cached under the second reading, that evicts the US Open
        # doubles draw for the full three-hour TTL — the exact eviction the
        # Football widening promised not to cause.
        #
        # A tag is complete only if its walk ended because the venue said there
        # was no more. Three ways it does not: the request raised, the deadline
        # cut the walk, or the 5-page cap was hit with a cursor still live.
        complete: dict[str, bool] = {}
        errors: dict[str, str] = {}

        for tag in tags:
            cursor: Optional[str] = None
            page = 0
            tag_complete = False
            try:
                while page < 5:
                    if deadline is not None and _time.monotonic() >= deadline:
                        break
                    if requests:
                        await asyncio.sleep(0.2)
                    if progress_cb is not None:
                        try:
                            progress_cb(f"fetch:discover:{tag}:p{page}")
                        except Exception:
                            # Telemetry must never fail the fetch it observes.
                            pass
                    series_list, cursor = await asyncio.wait_for(
                        self.get_series(
                            category=self.SPORTS_CATEGORIES[0],
                            tags=tag,
                            limit=200,
                            cursor=cursor,
                        ),
                        timeout=30.0,
                    )
                    requests += 1
                    for s in series_list:
                        t = (s.get("ticker") or "").strip().upper()
                        if t and t not in seen:
                            seen.add(t)
                            tickers.append(t)
                            by_tag.setdefault(tag, []).append(t)
                            per_tag[tag] = per_tag.get(tag, 0) + 1
                    page += 1
                    if not cursor:
                        # The venue said that is all of them. The ONLY way a
                        # tag's catalog is known to be whole.
                        tag_complete = True
                        break
            except Exception as e:  # noqa: BLE001 — see docstring
                errors[tag] = f"{type(e).__name__}: {e}"
                error = f"{tag}: {type(e).__name__}: {e}"
                logger.warning("Kalshi series discovery failed for tag %s: %s", tag, e)
            complete[tag] = tag_complete

        incomplete = sorted(t for t, ok in complete.items() if not ok)
        if incomplete:
            logger.warning(
                "Kalshi series discovery: catalog INCOMPLETE for %s — this "
                "measurement must not be cached, or the tags that did answer "
                "evict the ones that did not for the whole TTL.",
                ", ".join(incomplete),
            )
        receipt = {
            "tags": list(tags),
            "per_tag": per_tag,
            "by_tag": by_tag,
            "requests": requests,
            "complete": complete,
            "incomplete_tags": incomplete,
        }
        if errors:
            receipt["errors"] = errors
        if error:
            receipt["error"] = error
        return tickers, receipt

    async def resolve_discovered_series(
        self,
        cached: Optional[dict] = None,
        save: Optional[Callable[[dict], None]] = None,
        deadline: Optional[float] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> tuple[list[tuple[str, int]], dict]:
        """The discovered half of the rescue list, cached across beats.

        On a cache hit this costs one Redis read and the beat spends its whole
        budget fetching. On a miss it pays ~20s for a catalog read plus the
        census walk, out of a reserve carved for exactly that (the #999/#2214
        trade, made a third time): the main scan gives up the seconds, and its
        cursor is resumable, so they are deferred rather than lost.

        A partial census is used but never saved — see ``census_open_series``.

        Returns ``(selected, receipt)`` with ``selected`` a list of
        ``(series_ticker, pages)``.
        """
        from app.utils.kalshi_series_selection import select_discovered_series

        if cached:
            try:
                sel = [
                    (str(t).upper(), int(p))
                    for t, p in (cached.get("selected") or [])
                    if t
                ]
                if sel:
                    receipt = dict(cached.get("receipt") or {})
                    receipt["source"] = "cache"
                    return sel, receipt
            except Exception:
                # A malformed cache entry is a reason to re-measure, never a
                # reason to fail the fetch.
                logger.warning("Kalshi discovery cache unreadable; re-measuring")

        discovered, disc_receipt = await self.discover_series_for_tags(
            _DISCOVERY_TAGS, deadline=deadline, progress_cb=progress_cb,
        )
        if not discovered:
            return [], {"source": "live", "discovered": 0, "catalog": disc_receipt}

        counts, census_receipt = await self.census_open_series(
            deadline=deadline, progress_cb=progress_cb,
        )

        # Tagged when the catalog said which tag each ticker came from, so the
        # cap splits per tag instead of letting the biggest catalog take it all
        # (lane1b/040). Falls back to the flat list if `by_tag` is missing — a
        # degraded catalog must still select something.
        _by_tag = disc_receipt.get("by_tag")
        selected, receipt = select_discovered_series(
            discovered=_by_tag if _by_tag else discovered,
            open_counts=counts,
            guaranteed=_RESCUE_SERIES_TICKERS,
            heavy_tokens=_HEAVY_TOKENS,
            max_series=_DISCOVERY_MAX_SERIES,
            max_open_events=_DISCOVERY_MAX_OPEN_EVENTS,
            page_limit=_DISCOVERY_PAGE_LIMIT,
            max_pages=_DISCOVERY_MAX_PAGES,
        )
        receipt["source"] = "live"
        receipt["catalog"] = disc_receipt
        receipt["census"] = census_receipt

        # CERT-963's repair. The save gate used to ask only whether the CENSUS
        # was whole. A partial census cannot evict anything — it undercounts
        # open events, and selection still sees every series. A partial CATALOG
        # can: a tag whose `/series` call raised contributes no tickers at all,
        # so the saved entry is "these are the series that exist" for three
        # hours, and every beat in that window skips the tag outright. Tennis
        # failing beside a healthy Football is precisely that, and it takes the
        # US Open doubles draw and Honey Deuce off the site until the TTL runs.
        #
        # Not caching costs the next beat ~20s to re-measure. Caching a partial
        # catalog costs three hours of a missing draw. The trade is not close.
        _incomplete = list(disc_receipt.get("incomplete_tags") or [])
        if not census_receipt.get("exhausted"):
            receipt["not_cached"] = "census_partial"
        elif _incomplete:
            receipt["not_cached"] = "catalog_partial:" + ",".join(_incomplete)
        elif save is not None and selected:
            try:
                save({"selected": [list(s) for s in selected], "receipt": receipt})
            except Exception:
                # A cache write is an optimisation. Failing to persist the
                # measurement costs the next beat ~20s to re-measure; raising
                # here would cost it the whole fetch.
                pass

        return selected, receipt

    async def get_all_events(
        self,
        categories: Optional[list[str]] = None,
        deadline: Optional[float] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
        start_cursor: Optional[str] = None,
        save_cursor: Optional[Callable[[Optional[str]], None]] = None,
        telemetry: Optional[dict] = None,
        discovery_cache: Optional[dict] = None,
        save_discovery: Optional[Callable[[dict], None]] = None,
    ) -> list[KalshiEvent]:
        """
        Fetch all open events across specified categories.

        Strategy: The events endpoint does NOT support category filtering.
        Instead, we first discover series tickers via the series endpoint
        (which does support category), then fetch events per series_ticker.

        Args:
            categories: List of Kalshi category names to fetch, or None for all
            deadline: Optional time.monotonic() budget. When set, fetching stops
                and returns whatever has been collected so far once reached, so
                the caller (poll_kalshi) never SIGKILLs mid-fetch and always has
                time left to process+commit (#995). Checked before each page —
                the LONGEST single uninterrupted op is one page fetch.

        Returns:
            List of KalshiEvent objects (deduplicated by event_ticker)
        """
        import asyncio

        # If no categories specified, fetch all events without filtering
        if not categories:
            return await self._fetch_all_events_unfiltered(
                deadline=deadline, progress_cb=progress_cb,
                start_cursor=start_cursor, save_cursor=save_cursor,
                telemetry=telemetry,
                discovery_cache=discovery_cache, save_discovery=save_discovery,
            )

        # Step 1: Discover series tickers for these categories + tags
        # Tags find subcategory series (e.g., Olympics under Sports)
        series_tickers = await self._discover_series_tickers(
            categories, tags=self.SPORTS_TAGS
        )

        if not series_tickers:
            logger.warning("No series tickers found for categories: %s", categories)
            return []

        # Step 2: Fetch events per series_ticker
        all_events: dict[str, KalshiEvent] = {}  # Dedup by event_ticker
        request_count = 0
        max_pages_per_series = 5

        for series_ticker in series_tickers:
            cursor = None
            page_count = 0

            try:
                while page_count < max_pages_per_series:
                    if request_count > 0:
                        await asyncio.sleep(0.5)

                    events, cursor = await self.get_events(
                        status="open",
                        series_ticker=series_ticker,
                        with_nested_markets=True,
                        cursor=cursor,
                    )
                    request_count += 1

                    for event_data in events:
                        parsed_event = self._parse_event(event_data)
                        if parsed_event:
                            all_events[parsed_event.event_ticker] = parsed_event

                    page_count += 1
                    if not cursor:
                        break

            except Exception as e:
                logger.warning("Error fetching Kalshi events for series %s: %s", series_ticker, e)
                continue

        logger.info(
            "Fetched %d unique events from %d series (%d API requests)",
            len(all_events), len(series_tickers), request_count,
        )
        return list(all_events.values())

    # #995 attempt-10: smaller nested pages. A 200-event nested-markets page
    # decoded in ~67s (GIL-held) and froze the loop. 50 events/page keeps each
    # decode sub-second (with orjson) so wait_for/deadline timers stay live.
    _MAIN_SCAN_PAGE_LIMIT = 50

    async def _fetch_all_events_unfiltered(
        self,
        deadline: Optional[float] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
        start_cursor: Optional[str] = None,
        save_cursor: Optional[Callable[[Optional[str]], None]] = None,
        telemetry: Optional[dict] = None,
        discovery_cache: Optional[dict] = None,
        save_discovery: Optional[Callable[[dict], None]] = None,
    ) -> list[KalshiEvent]:
        """Fetch all events from Kalshi without category filtering (paginated).

        Kalshi neg-risk events (championships, conferences) can have
        status=None even when they have open markets. Omitting the status
        filter ensures we discover them.

        ``deadline`` (time.monotonic()) bounds total fetch time (#995): this
        method is otherwise uncapped (main scan + a supplementary series
        loop) and blew poll_kalshi's 660s hard limit → SIGKILL mid-fetch → a
        month of zero market creation. The deadline is checked BEFORE every page
        (a page is the longest single uninterrupted op — budget-guard-inner-op),
        so we always return what we have with time left for the caller to
        process+commit.

        ``start_cursor`` / ``save_cursor`` (#995 attempt-10): a RESUMABLE main-scan
        cursor. With smaller pages the deadline truncates the scan mid-listing;
        without resume the next run would re-scan the same head pages forever and
        never reach the long tail. The caller persists ``save_cursor(cursor)`` in
        Redis and feeds it back as ``start_cursor`` next run, so successive beats
        page THROUGH the full listing (draining the backlog) and a SIGKILL/wall
        loses nothing — the next beat continues where this one stopped. When the
        listing is exhausted the saved cursor is None, so the scan wraps to the
        head next run.

        ``discovery_cache`` / ``save_discovery`` (#2927): the same
        caller-owns-Redis pattern for the DISCOVERED half of the rescue list.
        The service stays network-pure and the caller decides the TTL, exactly
        as it already does for the main-scan cursor. On a cache hit the whole
        discovery stage costs one Redis read; on a miss it pays a catalog read
        plus the census walk out of a reserve carved for it. See
        ``app/utils/kalshi_series_selection.py`` for what discovery is FOR — in
        one line, the hand list below names 4 tennis series and the venue
        carries 39 live ones, so the US Open doubles draw was never fetchable.
        """
        import asyncio
        import time as _time

        # #999 / Queue #166: reserve a floor of the total fetch budget for the
        # guaranteed supplementary rescue (golf majors, championship series).
        # The main unfiltered scan will happily drain the ENTIRE deadline paging
        # the backlog; the supplementary loop's first `_past_deadline()` check
        # then fires immediately and breaks with ZERO series fetched — a
        # deterministic 0-golf poll on the exact weeks a marquee tournament
        # (e.g. The Open, KXPGATOUR-THOC26) opens with only a handful of markets.
        # Capping the main scan at `deadline - reserve` guarantees the rescue
        # always gets its floor. The main scan's resumable cursor means the 60s
        # it gives up is not lost — the next beat continues the tail from where
        # this one stopped, so the backlog still drains, just one page slower.
        _RESCUE_RESERVE_S = 60.0
        # #2214: the SAME failure as #999, one stage further down the function.
        # The empty-event market backfill at the bottom of this method is the
        # promise `_HEAVY_TOKENS` makes: the game-level series (KXMLBGAME and
        # friends) are deliberately fetched WITHOUT nested markets, on the
        # stated undertaking that the backfill picks their markets up per-event.
        # That undertaking was never kept, for the identical structural reason
        # #999 fixed here: the step is LAST and had no reserve of its own, so
        # `_past_deadline()` is already true when control reaches it and the
        # step does ZERO work, every beat, deterministically.
        #
        # Measured on production 2026-08-26 before this change: 1,940
        # `KXMLBGAME` rows in `futures_markets`, ALL `resolved`, newest created
        # 2026-08-19 — no game market created for a week. The scan report agrees
        # and is not ambiguous: `events_fetched 16,340`, `events_processed 389`,
        # `loop_deadline_hit false` on all 12 beats in the ring, `verdict frozen`
        # on all 12. The upsert loop did not run out of time; it reached every
        # event and dropped 15,951 of them on `if not event.markets: continue`
        # (`tasks/kalshi.py:645`), because the backfill that was supposed to put
        # markets IN them never ran.
        #
        # Carving this out of the main scan is the same trade #999 already made
        # and justified: the main scan's cursor is RESUMABLE, so the seconds it
        # gives up are deferred, not lost — the next beat continues the tail.
        # The backfill's seconds are not deferrable in the same way, because a
        # market-less event is dropped outright rather than resumed.
        _BACKFILL_RESERVE_S = 45.0
        # Series discovery, the same carve for the third time. Discovery is a
        # strictly LATER stage than the guaranteed floor, so without a reserve
        # of its own it inherits #999's and #2214's failure exactly: the floor
        # expands to fill the rescue window, discovery's first deadline check
        # fires immediately, and every beat adds zero discovered series —
        # deterministically, while reporting a healthy fetch. Two carves:
        #
        #   _DISCOVERY_MEASURE_CAP_S  the catalog read + census walk. Paid only
        #                             on a cache miss (~20s measured); on a hit
        #                             it is handed straight back to the main
        #                             scan, which is why the deadlines below are
        #                             computed AFTER discovery has run.
        #   _DISCOVERY_RESERVE_S      fetching the selected series. Collapses to
        #                             zero when nothing was selected, so a tag
        #                             with no live series costs the floor nothing.
        _DISCOVERY_MEASURE_CAP_S = 35.0
        _DISCOVERY_RESERVE_S = 25.0

        def _progress(sub: str) -> None:
            # #995 attempt-5 sub-phase marker: names the exact fetch call in
            # flight, so if the poll still SIGKILLs the next run pinpoints the
            # hanging page/endpoint (not just "fetch").
            if progress_cb is not None:
                try:
                    progress_cb(sub)
                except Exception:
                    pass

        # Resolve the discovered half of the rescue list BEFORE the main scan,
        # so the seconds it does not spend are seconds the main scan gets.
        _discovered_series: list[tuple[str, int]] = []
        _discovery_receipt: dict = {"source": "disabled"}
        # Opt-in at the call site, on the caller's cache handles. Discovery
        # costs venue calls (a catalog read plus the census walk), and a caller
        # with nowhere to persist the result would pay them every single beat
        # and throw the answer away — so "no cache handles" means "this caller
        # did not ask for discovery", not "measure it anyway". It also keeps the
        # change additive for every existing caller and test: without the
        # handles the fetch issues exactly the calls it always did.
        _discovery_wired = discovery_cache is not None or save_discovery is not None
        if _DISCOVERY_TAGS and not _discovery_wired:
            _discovery_receipt = {"source": "not_wired"}
        elif _DISCOVERY_TAGS:
            _measure_deadline = None
            if deadline is not None:
                _measure_deadline = min(
                    _time.monotonic() + _DISCOVERY_MEASURE_CAP_S,
                    deadline
                    - _RESCUE_RESERVE_S
                    - _DISCOVERY_RESERVE_S
                    - _BACKFILL_RESERVE_S,
                )
            try:
                _discovered_series, _discovery_receipt = await asyncio.wait_for(
                    self.resolve_discovered_series(
                        cached=discovery_cache,
                        save=save_discovery,
                        deadline=_measure_deadline,
                        progress_cb=_progress,
                    ),
                    # Belt to the deadline's braces: the deadline is checked
                    # between pages and cannot interrupt one hung call.
                    timeout=_DISCOVERY_MEASURE_CAP_S + 15.0,
                )
            except Exception as e:  # noqa: BLE001
                _discovery_receipt = {
                    "source": "failed", "error": f"{type(e).__name__}: {e}",
                }
                logger.warning("Kalshi series discovery failed: %s", e)

        # CERT-953: the census count per selected series, used below to say what
        # each one was SUPPOSED to bring. A cached receipt carries it too, so a
        # cache-served beat alarms on the same evidence as a live one.
        _disc_expected: dict = {}
        try:
            _disc_expected = dict(_discovery_receipt.get("selected_expected") or {})
        except Exception:  # noqa: BLE001 — telemetry never breaks the fetch
            _disc_expected = {}

        # main scan → guaranteed floor → discovered → market backfill, each
        # stopping where the next one's floor begins. The arithmetic is a pure
        # function because #999 and #2214 were both the same off-by-one-stage
        # mistake and neither was visible in a test.
        from app.utils.kalshi_series_selection import fetch_stage_deadlines

        (
            _main_scan_deadline,
            _supp_deadline,
            _disc_fetch_deadline,
        ) = fetch_stage_deadlines(
            deadline,
            has_discovered=bool(_discovered_series),
            # #10719: the open derivative pass runs at the head of the
            # guaranteed window, so its seconds are added to that window's
            # carve rather than taken from the floor's 60.
            rescue_reserve_s=_RESCUE_RESERVE_S + _OPEN_DERIVATIVE_RESERVE_S,
            discovery_reserve_s=_DISCOVERY_RESERVE_S,
            backfill_reserve_s=_BACKFILL_RESERVE_S,
        )

        def _past_deadline() -> bool:
            return deadline is not None and _time.monotonic() >= deadline

        def _past_main_scan_deadline() -> bool:
            # The main scan stops early so the guaranteed rescue keeps its floor.
            return (
                _main_scan_deadline is not None
                and _time.monotonic() >= _main_scan_deadline
            )

        def _past_supp_deadline() -> bool:
            # The supplementary rescue stops early so the empty-event market
            # backfill keeps ITS floor. Without this the rescue simply expands
            # to fill the whole remaining budget and the backfill inherits none.
            return (
                _supp_deadline is not None
                and _time.monotonic() >= _supp_deadline
            )

        def _past_disc_fetch_deadline() -> bool:
            return (
                _disc_fetch_deadline is not None
                and _time.monotonic() >= _disc_fetch_deadline
            )

        all_events: dict[str, KalshiEvent] = {}  # Dedup by event_ticker
        cursor = start_cursor or None
        page_count = 0
        max_pages = 100
        categories_seen: dict[str, int] = {}

        # #1586/#1845 instrumentation. Read-only: records where the walk starts,
        # where it ends, what it drops, and why it stops, so the freeze's
        # mechanism is a measurement rather than a hypothesis. `stop_reason`
        # starts as the ceiling case and is overwritten by whichever branch
        # actually breaks the loop.
        from app.utils.kalshi_scan_report import cursor_fingerprint

        _tel = telemetry if telemetry is not None else {}
        _tel["resumed"] = bool(start_cursor)
        _tel["start_cursor_fp"] = cursor_fingerprint(start_cursor)
        _tel["stop_reason"] = "max_pages"
        _tel["pages_skipped"] = 0
        _tel.setdefault("skip_reasons", {})

        def _skip(reason: str) -> None:
            _tel["pages_skipped"] = int(_tel.get("pages_skipped") or 0) + 1
            reasons = _tel.setdefault("skip_reasons", {})
            reasons[reason] = reasons.get(reason, 0) + 1

        while page_count < max_pages:
            _progress(f"fetch:unfiltered:p{page_count}")
            if _past_main_scan_deadline():
                logger.warning(
                    "Kalshi main scan hit its capped deadline at page %d "
                    "(%d events so far) — stopping early to reserve %.0fs for the "
                    "guaranteed supplementary rescue; cursor resumes next beat.",
                    page_count, len(all_events), _RESCUE_RESERVE_S,
                )
                _tel["stop_reason"] = "main_scan_deadline"
                break
            if page_count > 0:
                await asyncio.sleep(0.5)

            # #995 attempt-6: the poll consistently froze at `fetch:unfiltered:p26`
            # — 26 pages fine, then this call never returns. #128's httpx read
            # timeout (25s) bounds a network stall, but NOT a huge-response
            # download/parse. Wrap each page in a hard per-page wait_for so ONE
            # bad page can't hang the whole scan; on timeout/error, mark it and
            # STOP the scan, returning the pages we DID get so the caller reaches
            # the create step (process-new-first) instead of SIGKILLing. Bounds
            # the fetch op the finer marker fingered — does not touch create/dedup.
            try:
                events, cursor = await asyncio.wait_for(
                    self.get_events(
                        status=None,
                        with_nested_markets=True,
                        limit=self._MAIN_SCAN_PAGE_LIMIT,
                        cursor=cursor,
                        deadline=_main_scan_deadline,
                        progress_cb=_progress,
                    ),
                    timeout=45.0,
                )
            except Exception as e:  # asyncio.TimeoutError is an Exception subclass
                _progress(f"fetch:unfiltered:p{page_count}:err")
                logger.error(
                    "Kalshi main-scan page %d failed/timed out (%s) — stopping "
                    "scan with %d events collected so the poll reaches create.",
                    page_count, type(e).__name__, len(all_events),
                )
                _tel["stop_reason"] = "page_error"
                _skip(f"page_error:{type(e).__name__}")
                break
            _progress(f"fetch:unfiltered:p{page_count}:recv{len(events)}")

            # #995 attempt-9b (live-proof pinpoint): the marker froze EXACTLY at
            # `fetch:unfiltered:pN:recv200` — get_events returned (decode fine,
            # attempt-8 holds) but the PARSE never finished. The per-page
            # wait_for(45s) bounds the fetch/decode but NOT this parse, so a
            # monster nested-markets page (200 events × thousands of markets,
            # minutes of pure-Python object construction) had no time bound and
            # ran the task into the 300s Celery SIGKILL before the create step —
            # the actual cause of the month-long creation freeze. Bound the parse
            # too (off-loop + wait_for); on timeout skip THIS page's events but
            # keep paginating so creation is never starved by one fat page.
            try:
                parsed_events = await asyncio.wait_for(
                    self._parse_events_offloaded(events), timeout=60.0
                )
            except Exception as e:
                _progress(f"fetch:unfiltered:p{page_count}:parse_timeout")
                logger.error(
                    "Kalshi main-scan page %d parse exceeded 60s (%s) — likely a "
                    "monster nested-markets page; skipping its events and "
                    "continuing so the poll still reaches create.",
                    page_count, type(e).__name__,
                )
                # A dropped page is invisible in a coverage curve; count it.
                _skip(f"parse_timeout:{type(e).__name__}")
                parsed_events = []
            for parsed_event in parsed_events:
                if parsed_event:
                    all_events[parsed_event.event_ticker] = parsed_event
                    cat = parsed_event.category or "unknown"
                    categories_seen[cat] = categories_seen.get(cat, 0) + 1

            page_count += 1
            if not cursor:
                # Listing walked to the end. This is the ONLY stop reason under
                # which the tail is actually revisited next beat.
                _tel["stop_reason"] = "exhausted"
                break

        _tel["pages_fetched"] = page_count
        # Queue 355 / #1845: this is the MAIN SCAN's population, and only that.
        # It used to be written to `events_fetched`, which the report then
        # compared against `events_new + events_existing` — counters derived
        # from the list this method RETURNS, i.e. main scan PLUS the
        # supplementary rescue below. The two are different populations, so the
        # pair could never be a partition of the whole, and beat 1 duly read
        # `5,335 + 5,075 = 10,410` against `events_fetched 5,000`. A mechanism
        # named by a counter that cannot add up is not named. `events_fetched`
        # is now written ONCE, at the return, over the population it claims.
        _tel["main_scan_events"] = len(all_events)
        _tel["end_cursor_fp"] = cursor_fingerprint(cursor)
        _tel["wrapped"] = not cursor

        # #995 attempt-10: persist the resume point. If the loop ended because the
        # listing was exhausted (`not cursor`), save None so the next run wraps to
        # the head. Otherwise (deadline / max_pages / a page error left `cursor`
        # set) save it so the next beat continues the tail — draining the full
        # listing across runs instead of re-scanning the same head every time.
        if save_cursor is not None:
            try:
                save_cursor(cursor or None)
            except Exception:
                pass

        _progress(f"fetch:unfiltered:done:{page_count}pages")
        logger.info(
            "Fetched %d unique events across %d pages (start_cursor=%s → next=%s). "
            "Categories: %s",
            len(all_events), page_count, bool(start_cursor), bool(cursor),
            dict(sorted(categories_seen.items())),
        )

        supplemented = 0
        # ux/1082 (#3250): shells the rescue REPAIRED. Kept apart from
        # `supplemented` because it is not an event count (see
        # merge_fetched_event), and reported because a silent repair is
        # indistinguishable from a repair that never ran — the shape that let
        # `KXRAINNYCM-26SEP` sit market-less through every beat.
        _supp_upgraded = 0
        # #10719: tonight's spread, total and player events, before the floor.
        # See `_OPEN_DERIVATIVE_SERIES_TICKERS` for why these need their own
        # pass. Bounded by its own reserve so the floor keeps all of its 60s.
        _open_pass_deadline = None
        if _supp_deadline is not None:
            _open_pass_deadline = min(
                _supp_deadline, _time.monotonic() + _OPEN_DERIVATIVE_RESERVE_S
            )
        _open_added = 0
        _open_series_fetched = 0
        _tel["open_derivative_truncated_after"] = None
        for st in _OPEN_DERIVATIVE_SERIES_TICKERS:
            if (
                _open_pass_deadline is not None
                and _time.monotonic() >= _open_pass_deadline
            ):
                _tel["open_derivative_truncated_after"] = _open_series_fetched
                logger.warning(
                    "Kalshi open derivative pass hit its %.0fs reserve after "
                    "%d of %d series", _OPEN_DERIVATIVE_RESERVE_S,
                    _open_series_fetched, len(_OPEN_DERIVATIVE_SERIES_TICKERS),
                )
                break
            _progress(f"fetch:open:{st}")
            try:
                await asyncio.sleep(0.3)
                events_page, next_cursor = await asyncio.wait_for(
                    self.get_events(
                        status="open",
                        series_ticker=st,
                        with_nested_markets=True,
                        limit=200,
                        deadline=_open_pass_deadline,
                        progress_cb=_progress,
                    ),
                    timeout=20.0,
                )
                parsed_page = await asyncio.wait_for(
                    self._parse_events_offloaded(events_page), timeout=30.0
                )
            except Exception as e:
                logger.debug("Open derivative fetch for %s failed: %s", st, e)
                continue
            _open_series_fetched += 1
            if st in OPEN_NBA_PLAYER_SERIES:
                logger.info(
                    "Kalshi NBA player lines requested for %s: %s (more_pages=%s)",
                    st,
                    {e.event_ticker: len(e.markets) for e in parsed_page if e},
                    bool(next_cursor),
                )
            for parsed_event in parsed_page:
                if not parsed_event:
                    continue
                _verdict = merge_fetched_event(all_events, parsed_event)
                if _verdict == MERGE_ADDED:
                    supplemented += 1
                    _open_added += 1
                elif _verdict == MERGE_UPGRADED:
                    _supp_upgraded += 1
        _tel["open_derivative_series_fetched"] = _open_series_fetched
        _tel["open_derivative_events_added"] = _open_added

        _ordered_series = sorted(_RESCUE_SERIES_TICKERS, key=_rescue_series_order)
        for st in _ordered_series:
            open_grammy_series = st in _OPEN_GRAMMY_SERIES_TICKERS
            _supp_nested = not any(tok in st.upper() for tok in _HEAVY_TOKENS)
            _progress(f"fetch:supp:{st}")
            if _past_supp_deadline():
                logger.warning(
                    "Kalshi fetch deadline hit before supplementary series %s "
                    "(%d events so far) — returning partial", st, len(all_events),
                )
                break
            # Daily-turnover series always need the supplementary fetch — the
            # main scan finds SOME of their open events and misses the rest, and
            # for these the difference between "some" and "all" is the whole
            # slate. Everything else may short-circuit on presence.
            #
            # #10719: keyed on the event's SERIES, not a string prefix. "KXMLB"
            # (the championship) is a prefix of every MLB series, so once the
            # open pass above holds tonight's KXMLBHIT events, a prefix test
            # would skip the World Series rescue on every game day.
            if not (open_grammy_series or st in _ALWAYS_FETCH_SERIES) and any(
                event_series_ticker(e.event_ticker) == st.upper()
                for e in all_events.values()
            ):
                continue
            try:
                # #995: OPEN events only. The settled-game-series fetch
                # ([None,"settled"] x 25 pages for 4 game series ~= 200 nested
                # pages) is what blew the 660s budget → SIGKILL before the create
                # loop, freezing creation. Settled capture is `kalshi_settled`'s
                # job, not the create/update poll's. Uniform 5-page open scan.
                series_cursor = None
                for _sp in range(5):
                    if _past_supp_deadline():
                        break
                    await asyncio.sleep(0.3)
                    _progress(f"fetch:supp:{st}:p{_sp}")
                    # #995 attempt-7: same per-page hard bound as the main scan.
                    # attempt-6 got the poll PAST the unfiltered scan, and the
                    # marker then fingered the supplementary loop (fetch:supp:
                    # KXMLBGAME) as the next stall — a hung get_events here isn't
                    # caught by the series try/except (that only catches raises,
                    # not hangs). wait_for turns a hang into a TimeoutError the
                    # except below swallows → skip to the next series.
                    events_page, series_cursor = await asyncio.wait_for(
                        self.get_events(
                            status="open" if open_grammy_series else None,
                            series_ticker=st,
                            with_nested_markets=_supp_nested,
                            limit=200,
                            cursor=series_cursor,
                            # #2214: bound the PAGE by the supplementary
                            # deadline, not the full one. `get_events` uses this
                            # to cap its own 429 retry/backoff span, so a page
                            # handed the full deadline can sleep straight
                            # through the backfill's reserve. A floor that is
                            # only checked BETWEEN pages is not a floor.
                            deadline=_supp_deadline,
                            progress_cb=_progress,
                        ),
                        timeout=45.0,
                    )
                    # #995 attempt-9b: bound the parse here too (see main scan).
                    try:
                        parsed_page = await asyncio.wait_for(
                            self._parse_events_offloaded(events_page), timeout=60.0
                        )
                    except Exception:
                        _progress(f"fetch:supp:{st}:p{_sp}:parse_timeout")
                        parsed_page = []
                    for parsed_event in parsed_page:
                        if not parsed_event:
                            continue
                        # ux/1082: an UPGRADE (shell → markets) is the repair
                        # this fetch exists for and adds no event, so it does
                        # not touch `supplemented`. See merge_fetched_event.
                        _verdict = merge_fetched_event(all_events, parsed_event)
                        if _verdict == MERGE_ADDED:
                            supplemented += 1
                        elif _verdict == MERGE_UPGRADED:
                            _supp_upgraded += 1
                    if not series_cursor:
                        break
            except Exception as e:
                logger.debug("Supplementary fetch for %s failed: %s", st, e)
        # ---- The DISCOVERED half of the rescue --------------------------
        # Runs after the guaranteed floor and on a reserve the floor cannot
        # touch, so a full floor never means zero discovered series.
        #
        # `status="open"` rather than the floor's `status=None`, and the two are
        # not interchangeable here (gotcha #41 — ask what the ordering starts
        # on). These series were SELECTED on a census of open events, and their
        # page counts derive from that census: `KXATPDOUBLES` is 32 open events,
        # one page. Unfiltered it is 255 events paginating expiry-DESC, so a
        # one-page `status=None` fetch would spend its page on settled rows from
        # August and return none of today's draw — a series that reads as
        # covered and is empty.
        _disc_added = 0
        _disc_series_fetched = 0
        # CERT-953: per-SERIES results, because the aggregate cannot carry the
        # ship. `events_added` sums every selected series AND counts only events
        # the main/supplementary scan had not already mapped, so it fails in
        # both directions: a dead KXATPDOUBLES hides behind a live sibling that
        # added events, and a perfectly healthy doubles fetch whose events the
        # main scan already held reports zero unique additions and would alarm.
        # `returned` is the number the VENUE handed back for this series — the
        # only one of the three that answers "did this draw arrive".
        _disc_series: dict[str, dict] = {}
        for _dst, _dpages in _discovered_series:
            if _past_disc_fetch_deadline():
                _discovery_receipt["fetch_truncated_after"] = _disc_series_fetched
                # Series never attempted are NOT zero-return series; recording
                # them as such would alarm on the reserve running out, which
                # `fetch_truncated_after` already says precisely.
                logger.warning(
                    "Kalshi discovery reserve spent after %d/%d series",
                    _disc_series_fetched, len(_discovered_series),
                )
                break
            _progress(f"fetch:disc:{_dst}")
            _dsr = _disc_series.setdefault(
                _dst,
                {"expected": int(_disc_expected.get(_dst) or 0),
                 "returned": 0, "unique_added": 0, "truncated": False},
            )
            try:
                _dcursor = None
                for _dp in range(_dpages):
                    if _past_disc_fetch_deadline():
                        _dsr["truncated"] = True
                        break
                    await asyncio.sleep(0.2)
                    _progress(f"fetch:disc:{_dst}:p{_dp}")
                    _dpage, _dcursor = await asyncio.wait_for(
                        self.get_events(
                            status="open",
                            series_ticker=_dst,
                            with_nested_markets=True,
                            limit=_DISCOVERY_PAGE_LIMIT,
                            cursor=_dcursor,
                            deadline=_disc_fetch_deadline,
                            progress_cb=_progress,
                        ),
                        timeout=45.0,
                    )
                    try:
                        _dparsed = await asyncio.wait_for(
                            self._parse_events_offloaded(_dpage), timeout=60.0
                        )
                    except Exception:
                        _progress(f"fetch:disc:{_dst}:p{_dp}:parse_timeout")
                        _dsr["parse_failed"] = True
                        _dparsed = []
                    for parsed_event in _dparsed:
                        if not parsed_event:
                            continue
                        # Counted BEFORE the dedup check: this is what the venue
                        # listed for this series, which is the question the
                        # alarm asks. Whether we already had the event is our
                        # bookkeeping, not the draw's existence.
                        _dsr["returned"] += 1
                        # ux/1082: same rule as the guaranteed floor above —
                        # a market-less incumbent is upgraded, not preferred.
                        _dverdict = merge_fetched_event(all_events, parsed_event)
                        if _dverdict == MERGE_UPGRADED:
                            _dsr["upgraded"] = _dsr.get("upgraded", 0) + 1
                            _supp_upgraded += 1
                        if _dverdict == MERGE_ADDED:
                            _dsr["unique_added"] += 1
                            _disc_added += 1
                            # Queue 355 / #1845: `supplementary_events` is one
                            # half of an identity the report CHECKS every beat
                            # (main_scan + supplementary == events_fetched). A
                            # third source of additions that did not roll into
                            # it would break that identity on every beat that
                            # discovered anything — the fetch would look wrong
                            # precisely when it worked.
                            supplemented += 1
                    if not _dcursor:
                        break
                _disc_series_fetched += 1
            except Exception as e:
                _dsr["error"] = f"{type(e).__name__}: {e}"
                logger.debug("Discovered-series fetch for %s failed: %s", _dst, e)

        _discovery_receipt["series_fetched"] = _disc_series_fetched
        _discovery_receipt["events_added"] = _disc_added
        _discovery_receipt["series_results"] = _disc_series
        _tel["series_discovery"] = _discovery_receipt
        if _disc_added:
            logger.info(
                "Kalshi series discovery added %d events from %d discovered "
                "series (%s)", _disc_added, _disc_series_fetched,
                ", ".join(t for t, _ in _discovered_series[:10]),
            )

        if supplemented:
            logger.info("Supplementary series fetch added %d events", supplemented)
        if _supp_upgraded:
            logger.info(
                "Rescue upgraded %d market-less event shells to their nested "
                "markets (ux/1082) — these are repairs, not additions, and are "
                "NOT counted in the %d supplementary events above",
                _supp_upgraded, supplemented,
            )

        # Backfill: for events with 0 nested markets (Kalshi sometimes omits
        # them from the listing for large multivariate events), fetch markets
        # separately via the /markets endpoint.
        import asyncio

        # #2214: the series this method deliberately fetched WITHOUT nested
        # markets. Derived from the same two constants the fetch branched on, so
        # the two decisions cannot drift — the population the backfill owes is
        # by definition the population `_HEAVY_TOKENS` emptied.
        _stripped_series = stripped_market_series()
        empty_events = [
            e for e in all_events.values()
            if not e.markets
            and (
                (e.category and "sport" in (e.category or "").lower())
                # #2214: a stripped game series qualifies on its ticker alone.
                # The `sport` category test was the second way the promise could
                # be broken: these events are fetched with `with_nested_markets=
                # False`, and an event that arrives with a missing or unexpected
                # `category` was silently not a candidate at all — for exactly
                # the rows this step exists to serve. The ticker is ours to
                # reason about; the category is Kalshi's to change.
                or event_series_ticker(e.event_ticker) in _stripped_series
            )
        ]
        # #3190: cut the rows the venue can no longer answer for BEFORE the
        # ordering runs. Two thirds of the list (7,722 of 11,538 on 2026-09-05)
        # are events whose markets Kalshi purged months ago; asking again is a
        # request and a page of budget spent on a guaranteed empty answer.
        empty_events, _dead_candidates = drop_provably_purged_candidates(
            empty_events, _stripped_series
        )
        empty_events = order_market_backfill_candidates(
            empty_events, _stripped_series
        )
        # Queue 359 (#1586): how many of the events this method is about to
        # hand back cannot possibly be ingested. The upsert loop's very first
        # statement is `if not event.markets: continue`, so a market-less event
        # is fetched, parsed, deduped, returned, counted — and dropped.
        #
        # This is the number that explains the capture gap, and nothing was
        # recording it. Measured on the 2026-08-17 14:45 beat: 13,513 events
        # fetched, **356 processed**. The scan report's `unreached_existing`
        # (6,315 that beat, and always exactly `events_existing`) reads as if
        # the loop ran out of time before the tail; `loop_deadline_hit` is
        # False on all 24 beats in the ring and the loop in fact reached every
        # event. It did not run out of budget. 97.4% of what it was handed had
        # nothing in it to upsert.
        #
        # `_HEAVY_TOKENS` above is the deliberate half of that: those series are
        # fetched WITHOUT nested markets on the stated promise that the backfill
        # below picks their markets up per-event.
        #
        # #2214 (2026-08-26): the promise is now KEPT, and the two ways it was
        # broken are both closed above — `_BACKFILL_RESERVE_S` gives this step a
        # floor of the fetch budget instead of leaving it structurally last with
        # nothing left, and the candidate rule no longer lets a missing Kalshi
        # `category` exclude a stripped game series. `market_backfill_*` below is
        # the proof: it reaches the scan report now, so "the backfill ran" is a
        # reading rather than an assumption, and a future regression shows up as
        # `market_backfill_filled: 0` instead of as a silent week of no games.
        _tel["events_without_markets"] = sum(
            1 for e in all_events.values() if not e.markets
        )
        _tel["market_backfill_candidates"] = len(empty_events)
        # #3190: the cut, reported beside what survived it. Without this field a
        # reader watching `market_backfill_candidates` fall from 11,538 to a few
        # thousand cannot tell relief from an inventory outage — the two look
        # identical from the surviving number alone, and one of them is a P1.
        _tel["market_backfill_dead_candidates"] = len(_dead_candidates)
        # #2214: the sub-count that says whether the reserve is being spent on
        # the population it was reserved FOR. `candidates` alone cannot: a beat
        # that fills 45 accidental non-game events reads identically to one that
        # fills tonight's slate, and only the second one lights up a card.
        _tel["market_backfill_stripped_candidates"] = sum(
            1
            for e in empty_events
            if event_series_ticker(e.event_ticker) in _stripped_series
        )
        _tel["market_backfill_skipped_past_deadline"] = bool(
            empty_events and _past_deadline()
        )
        _tel["market_backfill_filled"] = 0
        # #3149: what the batched shape cost and whether it served everyone it
        # asked for. Initialised here, not only inside the branch, so a beat
        # that never runs the step reports zeroes rather than absence.
        _tel["market_backfill_series_worked"] = 0
        _tel["market_backfill_requests"] = 0
        _tel["market_backfill_unmatched"] = 0
        # None means "worked the whole list". Anything else is the count it had
        # ATTEMPTED when the deadline cut it off — the number that was missing.
        _tel["market_backfill_truncated_after"] = None
        if empty_events and _past_deadline():
            logger.warning(
                "Kalshi fetch: the empty-event market backfill was SKIPPED "
                "entirely — %d of %d fetched events carry zero markets and the "
                "fetch deadline was already spent before this step. Every one "
                "of them will be dropped by `if not event.markets: continue`. "
                "Its %.0fs reserve was consumed by an earlier phase, which is a "
                "budget bug, not the structural starvation #2214 fixed.",
                _tel["events_without_markets"], len(all_events),
                _BACKFILL_RESERVE_S,
            )
        if empty_events and not _past_deadline():
            logger.info(
                "Backfilling markets for %d sports events with 0 nested "
                "markets (%d more skipped: past Kalshi's market-retention "
                "bound, so the venue has nothing left to give)",
                len(empty_events), len(_dead_candidates),
            )
            # #3149: ask the venue once per SERIES, not once per event.
            #
            # The loop this replaces spent one request plus a mandatory 0.3s
            # sleep on every candidate. Against the 10,901-candidate list of
            # 2026-09-05 that is 3,270s of sleep alone, inside beats that finish
            # in 327s, which is why `filled` sat at 367-496 while candidates
            # climbed past 10,000 — a correlation of -0.869, supply falling as
            # demand rose. No reserve can fix a per-item cost that exceeds the
            # whole beat; the cost per item is the bug.
            #
            # `/markets?series_ticker=…` returns the markets of EVERY event in a
            # series, each carrying its own `event_ticker`. Measured directly
            # against the venue on 2026-09-05: `KXMLBGAME` with no status filter
            # is 1,826 markets over 2 pages in 1.0s — the whole MLB game series,
            # for the price the old loop paid for three events.
            #
            # Grouping preserves `order_market_backfill_candidates`' priority:
            # groups are keyed in first-appearance order, so the stripped game
            # series it promotes stay at the front and a cut still lands on the
            # accidental tail.
            _groups: Dict[str, list] = {}
            for _e in empty_events:
                _groups.setdefault(event_series_ticker(_e.event_ticker), []).append(_e)

            backfilled = 0
            _attempted = 0
            _requests = 0
            _series_worked = 0
            #: Candidates whose series answered but whose own event_ticker was
            #: in none of the markets returned. An aggregate `filled` cannot
            #: show this: a batch that quietly serves 9 of 10 events reads the
            #: same as one that serves 9 events. It is the per-item outage the
            #: batching could introduce and the per-event loop could not.
            _unmatched = 0
            for _series, _members in _groups.items():
                if _past_deadline():
                    # #2214 follow-up: record the cut, do not just log it. This
                    # break is how the backfill ends on every beat in the ring,
                    # and it wrote nothing to telemetry — so the report's only
                    # deadline field (`skipped_past_deadline`, which covers the
                    # step never starting) said False and the beat read as if
                    # the reserved floor were holding with room to spare.
                    _tel["market_backfill_truncated_after"] = _attempted
                    logger.warning(
                        "Kalshi fetch deadline hit during empty-event backfill "
                        "— attempted %d of %d candidates over %d series in %d "
                        "requests, filled %d. The remaining %d events keep zero "
                        "markets and are dropped by `if not event.markets: "
                        "continue` this beat.",
                        _attempted, len(empty_events), _series_worked,
                        _requests, backfilled, len(empty_events) - _attempted,
                    )
                    break
                _progress(f"fetch:markets_backfill:{_attempted}")
                if not _series:
                    # An event with no parseable ticker cannot be asked for by
                    # either shape. Counted as attempted so the cutoff stays a
                    # true position in the list.
                    _attempted += len(_members)
                    continue
                _wanted = {(_e.event_ticker or "").upper() for _e in _members}
                _by_event: Dict[str, list] = {}
                try:
                    _cursor = None
                    for _page in range(_BACKFILL_SERIES_MAX_PAGES):
                        await asyncio.sleep(0.3)
                        # #995 attempt-7: bound this fetch too (same hang class).
                        raw_markets, _cursor = await asyncio.wait_for(
                            self.get_markets(
                                status=None,
                                series_ticker=_series,
                                limit=1000,
                                cursor=_cursor,
                            ),
                            timeout=45.0,
                        )
                        _requests += 1
                        for _m in raw_markets or []:
                            _et = (_m.get("event_ticker") or "").upper()
                            if _et in _wanted:
                                _by_event.setdefault(_et, []).append(_m)
                        if not _cursor or not raw_markets:
                            break
                        # Every candidate in this series is served; the rest of
                        # the series is somebody else's history.
                        if _wanted <= set(_by_event):
                            break
                        if _past_deadline():
                            break
                except Exception as e:
                    logger.warning(
                        "Failed to backfill markets for series %s (%d events): "
                        "%s", _series, len(_members), e,
                    )
                for _e in _members:
                    _raws = _by_event.get((_e.event_ticker or "").upper())
                    if not _raws:
                        _unmatched += 1
                        continue
                    parsed = [self._parse_market(_m) for _m in _raws]
                    _e.markets = [m for m in parsed if m is not None]
                    if _e.markets:
                        backfilled += 1
                _attempted += len(_members)
                _series_worked += 1
            logger.info(
                "Backfilled markets for %d events across %d series in %d "
                "requests (%d candidates attempted, %d unmatched)",
                backfilled, _series_worked, _requests, _attempted, _unmatched,
            )
            _tel["market_backfill_filled"] = backfilled
            _tel["market_backfill_series_worked"] = _series_worked
            _tel["market_backfill_requests"] = _requests
            _tel["market_backfill_unmatched"] = _unmatched
            # Re-count: the backfill's whole job is to move events OUT of this
            # bucket, so reporting the pre-backfill number would credit it with
            # work it did not do.
            _tel["events_without_markets"] = sum(
                1 for e in all_events.values() if not e.markets
            )

        # Queue 355 / #1845: close the arithmetic. `supplemented` counts only
        # dedup-guarded ADDITIONS, so main_scan_events + supplementary_events ==
        # len(all_events) exactly, and len(all_events) is the list the caller
        # partitions into new/existing. The report's reconciliation invariant
        # checks that identity every beat rather than trusting this comment.
        # ux/1082: an upgrade REPLACES a key rather than adding one, so it moves
        # neither term of that identity and is reported on its own line.
        _tel["supplementary_events"] = supplemented
        _tel["shells_upgraded"] = _supp_upgraded
        _tel["events_fetched"] = len(all_events)

        return list(all_events.values())

    async def _parse_events_offloaded(
        self, events: list[dict]
    ) -> list[Optional["KalshiEvent"]]:
        """Parse a page of raw event dicts into KalshiEvent objects.

        #995 attempt-9: ``_parse_event`` (and its nested ``_parse_market`` loop)
        is pure CPU but can be heavy for large nested-markets pages. Run inline it
        blocks the event loop, so a page that arrives fine still starves the
        wait_for/deadline timers during parse. For a large page we offload the
        whole page to a worker thread (the functions touch no shared mutable
        state, so this is safe); tiny pages parse inline to avoid thread-pool
        overhead.
        """
        import asyncio as _asyncio

        if not events:
            return []
        if len(events) < 10:
            return [self._parse_event(ed) for ed in events]
        return await _asyncio.to_thread(
            lambda evs=events: [self._parse_event(ed) for ed in evs]
        )

    def _parse_event(self, event_data: dict) -> Optional[KalshiEvent]:
        """Parse raw event data into KalshiEvent object."""
        try:
            markets = []
            for market_data in event_data.get("markets", []):
                market = self._parse_market(market_data)
                if market:
                    markets.append(market)

            return KalshiEvent(
                event_ticker=event_data.get("event_ticker", ""),
                title=event_data.get("title", ""),
                subtitle=event_data.get("sub_title"),
                category=event_data.get("category"),
                mutually_exclusive=event_data.get("mutually_exclusive", True),
                markets=markets,
                competition=_event_competition(event_data),
            )
        except Exception as e:
            logger.warning("Error parsing Kalshi event: %s", e)
            return None

    def _parse_market(self, market_data: dict) -> Optional[KalshiMarket]:
        """Parse raw market data into KalshiMarket object."""
        try:
            # Parse timestamps
            open_time = self._parse_timestamp(market_data.get("open_time"))
            close_time = self._parse_timestamp(market_data.get("close_time"))
            expiration_time = self._parse_timestamp(venue_backstop(market_data))
            # #2644. Absent on some series, so it stays Optional and the
            # derivation treats absence as "no opinion", never as a date.
            expected_expiration_time = self._parse_timestamp(
                market_data.get("expected_expiration_time")
            )
            occurrence_datetime = self._parse_timestamp(
                market_data.get("occurrence_datetime")
            )

            # Kalshi API v2 returns prices in two possible formats:
            # - Old format: yes_bid, yes_ask, last_price as integers in cents (0-100)
            # - New format: yes_bid_dollars, yes_ask_dollars, last_price_dollars as
            #   string dollar amounts ("0.0100" = 1 cent = 1% probability)
            # We try the new dollar fields first, falling back to old cent fields.
            def to_decimal(val):
                """Convert a cents-based integer (0-100) to decimal (0-1)."""
                if val is None:
                    return None
                if isinstance(val, float) and val <= 1:
                    return val
                return val / 100.0

            def parse_dollar_str(val) -> Optional[float]:
                """Parse a dollar string ('0.0100') to decimal probability.

                Returns 0.0 for '0.0000' — a $0.00 bid is a valid data point
                (no one is bidding), not missing data. Consumers (grids, display)
                handle noise filtering at their level.
                """
                if val is None or val == "":
                    return None
                try:
                    return float(val)
                except (ValueError, TypeError):
                    return None

            # Prefer new *_dollars fields, fall back to old cent-based fields.
            # Use explicit None checks — 0.0 is a valid value (no bid placed).
            def _prefer_dollars(dollars_key: str, cents_key: str) -> Optional[float]:
                v = parse_dollar_str(market_data.get(dollars_key))
                if v is not None:
                    return v
                return to_decimal(market_data.get(cents_key))

            yes_bid = _prefer_dollars("yes_bid_dollars", "yes_bid")
            yes_ask = _prefer_dollars("yes_ask_dollars", "yes_ask")
            no_bid = _prefer_dollars("no_bid_dollars", "no_bid")
            no_ask = _prefer_dollars("no_ask_dollars", "no_ask")
            last_price = _prefer_dollars("last_price_dollars", "last_price")

            # Volume/open_interest also have new *_fp string fields
            def parse_int_str(val) -> Optional[int]:
                if val is None or val == "":
                    return None
                try:
                    return int(float(val))
                except (ValueError, TypeError):
                    return None

            volume = parse_int_str(market_data.get("volume_fp")) or market_data.get("volume")
            volume_24h = parse_int_str(market_data.get("volume_24h_fp")) or market_data.get("volume_24h")
            open_interest = parse_int_str(market_data.get("open_interest_fp")) or market_data.get("open_interest")

            return KalshiMarket(
                ticker=market_data.get("ticker", ""),
                event_ticker=market_data.get("event_ticker", ""),
                title=market_data.get("title", ""),
                subtitle=market_data.get("subtitle"),
                yes_sub_title=market_data.get("yes_sub_title"),
                no_sub_title=market_data.get("no_sub_title"),
                status=market_data.get("status", ""),
                open_time=open_time,
                close_time=close_time,
                expiration_time=expiration_time,
                expected_expiration_time=expected_expiration_time,
                occurrence_datetime=occurrence_datetime,
                yes_bid=yes_bid,
                yes_ask=yes_ask,
                no_bid=no_bid,
                no_ask=no_ask,
                last_price=last_price,
                volume=volume,
                volume_24h=volume_24h,
                volume_24h_reading=venue_volume_24h(market_data),
                open_interest=open_interest,
                result=market_data.get("result"),
                strike_type=market_data.get("strike_type"),
                floor_strike=_strike_number(market_data.get("floor_strike")),
                cap_strike=_strike_number(market_data.get("cap_strike")),
            )
        except Exception as e:
            logger.warning("Error parsing Kalshi market: %s", e)
            return None

    def _parse_timestamp(self, ts: Optional[str]) -> Optional[datetime]:
        """Parse ISO timestamp string to datetime."""
        if not ts:
            return None
        try:
            # Handle both formats: with and without Z suffix
            if ts.endswith("Z"):
                ts = ts[:-1] + "+00:00"
            return datetime.fromisoformat(ts)
        except Exception:
            return None


# Convenience function for one-off fetches
async def fetch_kalshi_events(categories: Optional[list[str]] = None) -> list[KalshiEvent]:
    """Fetch Kalshi events for specified categories."""
    service = KalshiAPIService()
    try:
        return await service.get_all_events(categories=categories)
    finally:
        await service.close()
