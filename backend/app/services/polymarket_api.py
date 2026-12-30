"""
Polymarket API integration service.

Handles fetching prediction market data from Polymarket's public APIs.
No API key required for read-only access.

Two APIs used:
- Gamma API (gamma-api.polymarket.com): Market discovery, metadata, tags, sports
- CLOB API (clob.polymarket.com): Prices, order book, price history
"""

import json
import logging
import math
import time
from datetime import datetime
from typing import Optional

import httpx
from pydantic import BaseModel

from app.utils.polymarket_settlement_scan import GAMMA_MAX_IDS_PER_REQUEST

logger = logging.getLogger(__name__)


class PolymarketHistoryUnavailable(RuntimeError):
    """The venue could not be ASKED — transport, HTTP status, or unreadable body.

    🔴 This exists because the alternative is the disease of gotcha #53: an empty
    list is a real, meaningful answer from `/prices-history` ("this token has no
    series"), and returning that same empty list for a timeout, a 429 or a 502
    makes a failure indistinguishable from an absence. Every consumer that
    counted `api_empty` was therefore counting outages as data gaps, and the
    30-day drain used that count to advance a permanent checkpoint past events it
    had never actually fetched. A caller that wants the old lenient behaviour must
    now write the `except` itself, in the open, where the count can be kept.
    """


class PolymarketMarket(BaseModel):
    """A single Polymarket market (binary outcome within an event)."""

    condition_id: str
    question: str
    slug: Optional[str] = None

    # Outcome data (parsed from stringified JSON arrays)
    outcomes: list[str] = []  # ["Yes", "No"]
    outcome_prices: list[float] = []  # [0.65, 0.35]
    clob_token_ids: list[str] = []  # token IDs for CLOB API price queries

    # Status
    active: bool = True
    closed: bool = False
    accepting_orders: bool = True

    # Pricing
    last_trade_price: Optional[float] = None
    best_bid: Optional[float] = None
    best_ask: Optional[float] = None

    # Volume / liquidity
    volume: Optional[float] = None
    volume_24h: Optional[float] = None
    liquidity: Optional[float] = None

    # NegRisk (multi-outcome event markets)
    neg_risk: bool = False

    # Group item title (e.g., "33°F or below" for weather markets)
    group_item_title: Optional[str] = None

    #: #8466 — THIS market's own ``endDate``, which is not its event's. A
    #: date ladder is one event whose legs each end on the date they ask
    #: about: event 1038648's "…continues through September 30?" leg ends
    #: 09-30 while the event ends 10-31, and its Nov 30 / Dec 31 legs end
    #: AFTER the event. None when Gamma omits it; the writer falls back to
    #: the event's date then.
    end_date: Optional[datetime] = None

    # ── Venue-authored semantic fields (CU-1 clause (4), #5273) ─────────────
    # Gamma publishes its OWN classification of what a market asks. We kept
    # none of it, so every consumer re-derived the question's shape from the
    # title — which is how a derivative got published as the match winner
    # (#5432, #5311). These four are retained so a deterministic classifier
    # has an INDEPENDENT signal to be confirmed by or contradicted against
    # (standing notice 40: a title match alone is only a candidate).
    #
    # Measured against Gamma itself, 100 markets, 2026-09-12 ~12:18Z
    # (`/markets?limit=500&closed=false&order=volume&ascending=false`):
    #
    # `sports_market_type` — an OPEN SET, 13 distinct values in 100 markets,
    #   and ABSENT on 21 of them (0 were present-but-empty). So it can
    #   corroborate and it can quarantine, but it may NEVER gate: requiring
    #   it fails closed on a fifth of the population. Fail closed on a value
    #   you have not seen, never on a value that is missing.
    #   🔴 `moneyline` is the full-contest winner. `child_moneyline` is NOT —
    #   the observed row is `… Nemiga vs Just Players - Map 1 Winner`. Any
    #   SUBSTRING test on "moneyline" admits map and period winners into the
    #   winner slot, which is the exact defect CU-1 exists to stop. Compare
    #   with `is_full_contest_winner_type()` below, never with `in`.
    #   Absent and null both arrive as None, and that is correct rather than
    #   lossy: neither can corroborate, so the consumer owes them the same
    #   answer. A sentinel would be two states with one meaning.
    #
    # `line` — arrives as a STRING (`"-1.5"`, `"1.5"`). Coerced explicitly
    #   here because `"0"` is a legitimate line: test `is not None`, never
    #   truthiness, or every pick'em silently reads as "no line".
    #
    # `description` / `resolution_source` — an empty string is preserved as
    #   an empty string and absence as None. They are not the same claim
    #   (the venue said nothing vs the venue published a blank), and
    #   collapsing them would destroy a signal quarantine may need.
    sports_market_type: Optional[str] = None
    line: Optional[float] = None
    description: Optional[str] = None
    resolution_source: Optional[str] = None

    #: #5343 — Gamma's ``umaResolutionStatus``: where the UMA oracle stands on
    #: this market's result. ``closed`` alone cannot tell a settled leg from one
    #: whose result is still proposed or disputed; event 106884's six closed
    #: legs all read ``"resolved"`` beside ``outcomePrices ["0","1"]``. Parse
    #: only: a string is kept stripped, anything else (absent, null, a number)
    #: is None, and None never admits anything.
    uma_resolution_status: Optional[str] = None


#: The ONLY `sportsMarketType` value that denotes a full-contest winner.
#: Deliberately a one-element frozenset rather than a string, so that widening
#: it later is an explicit edit to a named set with a test beside it, and so
#: that no caller can reach for `startswith`/`in` on a bare constant.
GAMMA_FULL_CONTEST_WINNER_TYPES = frozenset({"moneyline"})


def is_full_contest_winner_type(sports_market_type: Optional[str]) -> bool:
    """Does Gamma's own label say this market prices who wins the whole contest?

    🔴 EXACT MATCH, AND THAT IS THE WHOLE POINT.  `child_moneyline` is
    winner-SHAPED and is not a full-contest winner — the observed row is a
    Counter-Strike `Map 1 Winner`.  `"moneyline" in "child_moneyline"` is
    True, so a containment test hands a map winner to the winner slot: the
    same defect class as #5432 and #5311, where a derivative's price was
    published as the match result.

    Returns False for a missing label.  That is a refusal to corroborate, NOT
    a claim that the market is a derivative — the field is absent on 21% of
    markets (measured, see `PolymarketMarket`), so a caller must never read
    False here as evidence against a market.  Ask this only to CONFIRM a
    winner a deterministic classifier already proposed, or to contradict one.
    """
    if sports_market_type is None:
        return False
    return sports_market_type in GAMMA_FULL_CONTEST_WINNER_TYPES


class PolymarketEvent(BaseModel):
    """A Polymarket event containing one or more markets."""

    id: str
    title: str
    slug: Optional[str] = None
    description: Optional[str] = None

    # Status
    active: bool = True
    closed: bool = False
    archived: bool = False

    # Tags for categorization (e.g., ["Sports", "NBA", "Basketball"])
    tags: list[str] = []

    # Timing
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    creation_date: Optional[datetime] = None

    #: #4965 — THE FIXTURE INSTANT, which ``start_date`` is not.
    #:
    #: Gamma's ``startDate`` is when the market was LISTED, not when the game is
    #: played: measured 2026-09-10, the three consecutive Rangers/Mariners
    #: fixtures carried ``startDate`` 2026-09-02/03/04T13:00Z — the daily 13:15Z
    #: ingest, three identical stamps a week before any of the games. We store
    #: that value as ``FuturesMarket.commence_time``, so the matcher's only date
    #: signal for a Polymarket game market names the wrong day, and three dates
    #: of one series linked to a single event row.
    #:
    #: ``startTime`` (event) / ``gameStartTime`` (market) is the real thing and
    #: is an unambiguous UTC instant, which is why it is preferred over the
    #: ``slug``: the slug carries a LOCAL calendar date, and for
    #: ``mlb-tex-sea-2026-09-08`` the true start is 2026-09-09T01:40Z — a
    #: different UTC day. Using the slug would have required inferring each
    #: league's timezone convention; this needs no timezone reasoning at all.
    game_start_time: Optional[datetime] = None

    # Multi-outcome flag
    neg_risk: bool = False

    # Nested markets
    markets: list[PolymarketMarket] = []

    # Volume (event-level)
    volume: Optional[float] = None
    liquidity: Optional[float] = None


class PolymarketSport(BaseModel):
    """A sport/league from Polymarket's /sports endpoint."""

    label: str
    slug: str
    tag_id: Optional[str] = None
    series_id: Optional[str] = None
    image: Optional[str] = None


def _book_side(raw) -> Optional[float]:
    """One side of a CLOB ``/prices`` answer: a price in (0, 1), else no quote."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and 0 < value < 1 else None


#: Trades asked for in one request; a page this long can have more behind it.
TRADES_PAGE = 100


async def fetch_market_trades(client: httpx.AsyncClient, condition_id: str) -> list[dict]:
    """The one request for a market's trades, newest first, one page (#14516, #15227)."""
    response = await client.get(
        f"{PolymarketAPIService.DATA_BASE_URL}/v2/trades",
        params={"condition": condition_id, "limit": TRADES_PAGE},
        timeout=8.0,
    )
    response.raise_for_status()
    payload = response.json()
    trades = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(trades, list):
        raise ValueError("Polymarket v2 trade response is missing its data list")
    return trades


class PolymarketAPIService:
    """Service for interacting with Polymarket's public APIs."""

    GAMMA_BASE_URL = "https://gamma-api.polymarket.com"
    CLOB_BASE_URL = "https://clob.polymarket.com"
    DATA_BASE_URL = "https://data-api.polymarket.com"

    # Note: We fetch ALL active events (no tag filtering). Categorization
    # happens in the polling task via tag-to-category mapping.

    def __init__(self):
        """Initialize with no auth (Polymarket read API is fully public)."""
        self.gamma_client = httpx.AsyncClient(
            base_url=self.GAMMA_BASE_URL,
            timeout=30.0,
            headers={
                "Accept": "application/json",
            },
        )
        self.clob_client = httpx.AsyncClient(
            base_url=self.CLOB_BASE_URL,
            timeout=30.0,
            headers={
                "Accept": "application/json",
            },
        )
        self.data_client = httpx.AsyncClient(
            base_url=self.DATA_BASE_URL,
            timeout=30.0,
            headers={
                "Accept": "application/json",
            },
        )

    async def close(self):
        """Close HTTP clients."""
        await self.gamma_client.aclose()
        await self.clob_client.aclose()
        await self.data_client.aclose()

    # =========================================================================
    # Gamma API — Market Discovery
    # =========================================================================

    async def get_events(
        self,
        active: Optional[bool] = True,
        closed: Optional[bool] = False,
        tag_id: Optional[str] = None,
        tag_slug: Optional[str] = None,
        series_id: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
        order: Optional[str] = None,
        ascending: bool = False,
    ) -> list[dict]:
        """
        Get events from Gamma API.

        Args:
            active: Filter active events
            closed: Filter closed events
            tag_id: Filter by tag ID
            tag_slug: Filter by tag slug (e.g., "baseball", "basketball")
            series_id: Filter by series/league ID
            limit: Max results per page
            offset: Pagination offset
            order: Sort field (e.g., "volume", "liquidity", "startDate")
            ascending: Sort direction

        Returns:
            List of raw event dicts
        """
        params: dict = {"limit": min(limit, 100), "offset": offset}
        if active is not None:
            params["active"] = str(active).lower()
        if closed is not None:
            params["closed"] = str(closed).lower()
        if tag_id:
            params["tag_id"] = tag_id
        if tag_slug:
            params["tag_slug"] = tag_slug
        if series_id:
            params["series_id"] = series_id
        if order:
            params["order"] = order
            params["ascending"] = str(ascending).lower()

        response = await self.gamma_client.get("/events", params=params)
        response.raise_for_status()
        return response.json()

    async def get_events_keyset(
        self,
        *,
        active: Optional[bool] = True,
        closed: Optional[bool] = False,
        limit: int = 100,
        after_cursor: Optional[str] = None,
    ) -> tuple[list[dict], Optional[str]]:
        """One page of ``/events/keyset``: ``(events, next_cursor)``.

        #219E: Gamma caps ``/events`` offset paging at 2,000, so an offset scan
        can never reach an older active event. The keyset endpoint has no cap: it
        pages in id order and returns ``next_cursor`` (``None``/empty at the end),
        which is passed back as ``after_cursor``. Measured Nov 13: ``cursor`` and
        ``next_cursor`` are ignored as parameters (they return page one again);
        only ``after_cursor`` advances.
        """
        params: dict = {"limit": min(limit, 100)}
        if active is not None:
            params["active"] = str(active).lower()
        if closed is not None:
            params["closed"] = str(closed).lower()
        if after_cursor:
            params["after_cursor"] = after_cursor
        response = await self.gamma_client.get("/events/keyset", params=params)
        response.raise_for_status()
        body = response.json() or {}
        return list(body.get("events") or []), (body.get("next_cursor") or None)

    async def get_event_by_id(self, event_id: str) -> Optional[dict]:
        """
        Get a single event by its Polymarket event ID (includes all markets
        with clobTokenIds needed for price history).

        Returns None only for 404 (not found). Re-raises rate limits and
        server errors so callers can back off instead of silently skipping.
        """
        import httpx

        try:
            response = await self.gamma_client.get(f"/events/{event_id}")
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return None
            raise
        except httpx.TimeoutException:
            raise

    async def get_events_by_ids(self, event_ids: list[str]) -> list[dict]:
        """
        Get several events in one Gamma call via repeated ``id`` params.

        #2199: the discovery poll can only reach the newest ~2000 events by
        startDate, so refreshing a known market's price cannot go through
        pagination at all — it has to address the market directly. Fetching them
        one at a time would be ~500 calls per sweep; repeated ``id`` params
        return the full nested-markets payload for each event in one response
        (verified against the live API 2026-08-25).

        Returns the events Gamma knows about. Ids it does not recognise are
        simply absent from the response — callers must key by id rather than
        assuming the list lines up with the request.

        **The explicit ``limit`` is load-bearing (#2637, measured 2026-09-02).**
        Gamma's default page size is 20, and it applies to an id-addressed
        request too: asking for 100 ids without ``limit`` returned **20** events
        with a 200 and no warning. Under the contract above, a truncated page is
        indistinguishable from 80 unrecognised ids — the caller would record
        them as "Gamma does not have these" and move on (gotcha #53: an empty
        200 is a response shape, not an absence). This request was safe only
        because its one caller happened to batch at exactly 20; raising that
        constant would have silently dropped most of every batch.

        Over ``GAMMA_MAX_IDS_PER_REQUEST`` raises rather than truncating: Gamma
        answers 101 ids with HTTP 422 ``expected array length <= 100``, so
        chunking is the caller's decision to make visibly, not this method's to
        paper over.
        """
        if not event_ids:
            return []
        if len(event_ids) > GAMMA_MAX_IDS_PER_REQUEST:
            raise ValueError(
                f"get_events_by_ids: {len(event_ids)} ids exceeds Gamma's limit "
                f"of {GAMMA_MAX_IDS_PER_REQUEST} per request (it answers 422); "
                f"chunk the batch at the call site"
            )
        params = [("id", str(eid)) for eid in event_ids]
        params.append(("limit", str(len(event_ids))))
        response = await self.gamma_client.get("/events", params=params)
        response.raise_for_status()
        payload = response.json()
        return payload if isinstance(payload, list) else []

    async def get_sports(self) -> list[dict]:
        """
        Get supported sports/leagues from Gamma API.

        Returns metadata including tag_id and series_id for each sport,
        which can be used to filter events by league.
        """
        response = await self.gamma_client.get("/sports")
        response.raise_for_status()
        return response.json()

    async def get_markets(
        self,
        active: Optional[bool] = True,
        closed: Optional[bool] = False,
        tag_id: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
        order: Optional[str] = None,
        ascending: Optional[bool] = None,
    ) -> list[dict]:
        """Get markets from Gamma API.

        ``order`` (e.g. "volume") + ``ascending`` let callers fetch
        high-volume markets first — used by the per-outcome volume backfill so
        the meaningful-volume markets (which overlap our traded cohort) are
        filled before the long tail.
        """
        params: dict = {"limit": min(limit, 100), "offset": offset}
        if active is not None:
            params["active"] = str(active).lower()
        if closed is not None:
            params["closed"] = str(closed).lower()
        if tag_id:
            params["tag_id"] = tag_id
        if order:
            params["order"] = order
        if ascending is not None:
            params["ascending"] = str(ascending).lower()

        response = await self.gamma_client.get("/markets", params=params)
        response.raise_for_status()
        return response.json()

    async def get_tags(self, limit: int = 100) -> list[dict]:
        """Get all available tags/categories."""
        response = await self.gamma_client.get("/tags", params={"limit": limit})
        response.raise_for_status()
        return response.json()

    async def get_market_by_condition(self, condition_id: str) -> Optional[dict]:
        """Fetch a single market by condition_id from Gamma API.

        Returns None only for 404. Re-raises rate limits and server errors.
        """
        import httpx

        try:
            response = await self.gamma_client.get(f"/markets/{condition_id}")
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return None
            raise
        except httpx.TimeoutException:
            raise

    async def get_closed_gamma_market_raw(self, condition_id: str) -> Optional[dict]:
        """The RAW Gamma record of one CLOSED market, by condition id (#9418).

        ``/markets/{id}`` takes Gamma's numeric id and answers a condition id
        with 422, so the by-condition read is the list form with
        ``closed=true`` — required, because the list's default filter is
        ``closed=false`` and drops exactly the settled market being asked about
        (see ``get_markets_by_conditions``). Raw because the caller reads
        ``umaResolutionStatus``, ``outcomePrices`` and ``clobTokenIds``, which
        the parsed model does not keep. ``None`` when Gamma lists no closed
        market for the id; rate limits and server errors re-raise (gotcha #36).
        """
        response = await self.gamma_client.get(
            "/markets", params={"condition_ids": condition_id, "closed": "true"}
        )
        response.raise_for_status()
        rows = response.json()
        if not isinstance(rows, list):
            return None
        for row in rows:
            if isinstance(row, dict) and row.get("conditionId") == condition_id:
                return row
        return None

    async def get_markets_by_conditions(
        self,
        condition_ids: list[str],
        *,
        batch_size: int = 40,
        include_closed: bool = False,
    ) -> list["PolymarketMarket"]:
        """Fetch specific markets by condition id, in batches (UX-P139).

        WHY THIS EXISTS.  ``/markets?condition_ids=a&condition_ids=b`` is the
        only Gamma read that is not subject to the offset-2000 pagination cap
        (gotcha: "Poly creation freeze (Gamma offset cap)"), because it does not
        paginate at all — it asks for named markets.  The scanning poll rotates
        a 20-page window over ~2,000 events, so any given event is re-priced
        only when the cursor happens to land on it.  Measured 2026-08-26: the
        336 US Open round-advancement markets were last observed 2026-08-25
        20:21 UTC, 27 hours earlier, while Polymarket snapshots overall were
        current to the minute.  Those 336 markets are the entire content of the
        playoff grid.

        A register pins exactly which markets a page renders, so a page can ask
        for exactly those and never depend on a rotation reaching it.

        Batched because a URL with 336 repeated query parameters is a 414 in
        waiting; 40 keeps each request comfortably short.  Rate-limit and
        server errors re-raise (gotcha #36) — a throttled fetch that returned
        an empty list would read as "these markets are gone".

        🔴 ``include_closed`` EXISTS BECAUSE THE DEFAULT READ IS NOT A READ OF
        THE MARKETS YOU NAMED.  Measured against production Gamma 2026-09-01
        (Q499): ``/markets?condition_ids=…`` applies a ``closed=false`` filter
        the caller never asked for, so a named market whose venue event has
        closed comes back as an EMPTY list — indistinguishable from "that id
        does not exist".  On a 40-id sample drawn from the Q499 cohort the
        default call returned **7 of 40**; the same 40 ids with
        ``closed=true`` returned the other **33**, and the union covered all
        40 with nothing missing.  ``closed`` is a strict filter, not an
        include-toggle — asking with ``closed=true`` DROPS the open markets —
        so covering a mixed cohort costs two requests per batch, which is what
        this flag buys.

        Default ``False`` keeps every existing caller byte-identical: the
        register (UX-P139) and the token top-up pin markets a live page is
        rendering, and neither has evidence about closed rows.  Whether they
        should also pass it is a real question and a separate one — see
        `PARKED-MEASUREMENTS.md`, "the register cannot see a venue-closed
        market".
        """
        import httpx

        out: list[PolymarketMarket] = []
        # Two query shapes per batch when closed markets are wanted, because
        # `closed` filters rather than widens. Ordered open-first so that in the
        # ordinary case the first response is the one that usually answers.
        filters: list[list[tuple[str, str]]] = [[]]
        if include_closed:
            filters.append([("closed", "true")])
        for start in range(0, len(condition_ids), batch_size):
            batch = condition_ids[start : start + batch_size]
            if not batch:
                continue
            for extra in filters:
                try:
                    # `limit` is REQUIRED, not decorative: Gamma's default page
                    # size for `/markets` is 20, so a 40-id batch silently
                    # returns the first 20 and the other half reads as "these
                    # markets are gone". Measured 2026-08-26 — the first version
                    # of this method lost half of every batch to exactly that.
                    response = await self.gamma_client.get(
                        "/markets",
                        params=[("condition_ids", cid) for cid in batch]
                        + [("limit", str(len(batch)))]
                        + extra,
                    )
                    response.raise_for_status()
                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 404:
                        continue
                    raise
                payload = response.json()
                for market_data in payload if isinstance(payload, list) else []:
                    parsed = self._parse_market(market_data)
                    if parsed is not None:
                        out.append(parsed)
        return out

    async def get_clob_market_by_condition(self, condition_id: str) -> Optional[dict]:
        """Fetch a market from the CLOB API by condition_id, including
        authoritative settlement: the returned ``tokens`` array carries a
        ``winner`` boolean per outcome once the market has resolved (UMA on
        Polygon). This survives after the Gamma record ages out (#989 / L2-32:
        recovered Gamma-404 markets). Returns None ONLY for 404 (genuinely
        unknown); re-raises 429/5xx/timeout so the caller backs off instead of
        treating a rate-limit as 'not found' (gotcha #36).
        """
        import asyncio
        import httpx

        # Honor Retry-After on 429 with bounded backoff (#989 Item 1). At scale
        # the CLOB drain hit ~49% 429s; a surfaced 429 both skips the market AND
        # (pre-fix) advanced the drain cursor past it. Absorbing transient 429s
        # here keeps them from surfacing as errors at all. Bounded so a single
        # market can't burn the caller's 900s budget: <=3 attempts, delay capped
        # at 10s. A 429 that survives all attempts is re-raised so the drain
        # retries it in place next run (never treated as 'not found').
        for attempt in range(3):
            try:
                response = await self.clob_client.get(f"/markets/{condition_id}")
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 404:
                    return None
                if e.response.status_code == 429 and attempt < 2:
                    ra = e.response.headers.get("Retry-After")
                    try:
                        delay = float(ra) if ra else 2.0 * (attempt + 1)
                    except (TypeError, ValueError):
                        delay = 2.0 * (attempt + 1)
                    await asyncio.sleep(min(delay, 10.0))
                    continue
                raise
            except httpx.TimeoutException:
                raise

    @staticmethod
    def clob_winning_outcome(clob_market: Optional[dict]) -> Optional[str]:
        """Extract the authoritative winning outcome label from a resolved CLOB
        market, or None if unresolved / true-void (0 winners) / ambiguous (>1
        winner). A resolved binary/multi market has EXACTLY one token with
        ``winner == True``. Never guesses — None means 'do not grade'.
        """
        tokens = (clob_market or {}).get("tokens") or []
        winners = [t for t in tokens if t.get("winner") is True]
        if len(winners) != 1:
            return None
        return (str(winners[0].get("outcome") or "")).strip() or None

    # =========================================================================
    # CLOB API — Prices & History
    # =========================================================================

    async def get_price(self, token_id: str, side: str = "buy") -> Optional[float]:
        """Get best bid or ask price for a token."""
        try:
            response = await self.clob_client.get(
                "/price", params={"token_id": token_id, "side": side}
            )
            response.raise_for_status()
            data = response.json()
            return float(data.get("price", 0))
        except Exception as e:
            logger.warning("Failed to get price for token %s: %s", token_id, e)
            return None

    async def get_book_tops(
        self, token_ids: list[str]
    ) -> dict[str, tuple[Optional[float], Optional[float]]]:
        """Best bid and best ask for many tokens in one read (#10090 30-second poll).

        ``POST /prices`` with a ``BUY`` and a ``SELL`` item per token; the CLOB
        caps a request at 500 items, so a caller sends at most 250 tokens.
        Measured against production CLOB 2026-10-30 on 45 two-sided books read
        both ways: ``BUY`` is the book's best BID and ``SELL`` its best ASK in
        every one. A side with no resting order comes back ``"0"``, so any value
        outside (0, 1) is read as no quote on that side (None). A token the CLOB
        does not know is absent from the answer, never an error; callers count
        it. 429 and server errors re-raise (gotcha #36).
        """
        body = [
            {"token_id": token, "side": side}
            for token in token_ids
            for side in ("BUY", "SELL")
        ]
        response = await self.clob_client.post("/prices", json=body)
        response.raise_for_status()
        payload = response.json()
        out: dict[str, tuple[Optional[float], Optional[float]]] = {}
        for token, sides in (payload.items() if isinstance(payload, dict) else ()):
            if isinstance(sides, dict):
                out[str(token)] = (_book_side(sides.get("BUY")), _book_side(sides.get("SELL")))
        return out

    async def get_midpoint(self, token_id: str) -> Optional[float]:
        """Get mid-market price for a token."""
        try:
            response = await self.clob_client.get(
                "/midpoint", params={"token_id": token_id}
            )
            response.raise_for_status()
            data = response.json()
            return float(data.get("mid", 0))
        except Exception as e:
            logger.warning("Failed to get midpoint for token %s: %s", token_id, e)
            return None

    async def get_market_trades(self, condition_id: str) -> list[dict]:
        """One bounded page of dated fills for an exact condition."""
        return await fetch_market_trades(self.gamma_client, condition_id)

    async def get_prices_history(
        self,
        token_id: str,
        interval: str = "max",
        fidelity: int = 60,
        start_ts: Optional[int] = None,
        end_ts: Optional[int] = None,
    ) -> list[dict]:
        """
        Get historical price time series for a token from Data API `/v2/prices-history`.

        CLOB `/prices-history` returned 410 Gone and migrated to
        `https://data-api.polymarket.com/v2/prices-history` (#15871 / Call 392),
        which accepts `tokenId`, `bucketSeconds`, and either `start`/`end` or
        named `interval`, returning `{"data": [{"timestamp", "price"}], "pagination": ...}`.

        Args:
            token_id: The clobTokenId for the outcome
            interval: Time range ('1h', '6h', '1d', '1w', '1m', 'max'). Ignored when
                ``start_ts`` is given.
            fidelity: Granularity in minutes (converted to `bucketSeconds`)
            start_ts: Unix seconds; switches to explicit `start`/`end` window
            end_ts: Unix seconds, defaults to now when ``start_ts`` is given

        Returns:
            List of {"t": unix_timestamp, "p": price} dicts. An EMPTY list is a
            real answer: the venue was asked and holds no series for this token.

        Raises:
            PolymarketHistoryUnavailable: the venue could not be asked at all —
                transport error, non-2xx status (e.g. 410 gone, 429, 5xx), or a
                body we cannot read.
        """
        bucket_seconds = max(60, int(fidelity) * 60)
        if start_ts is not None:
            params: dict = {
                "tokenId": token_id,
                "start": int(start_ts),
                "end": int(end_ts if end_ts is not None else time.time()),
                "bucketSeconds": bucket_seconds,
            }
        else:
            # Data API v2 rejects sub-floor bucketSeconds on wider named intervals
            # (400 invalid_request); match the finest resolution the interval serves.
            min_bucket = {"1w": 300, "1m": 600, "max": 600}.get(interval, 60)
            params = {
                "tokenId": token_id,
                "interval": interval,
                "bucketSeconds": max(min_bucket, bucket_seconds),
            }

        history: list[dict] = []
        cursor: Optional[str] = None
        seen_cursors: set[str] = set()
        max_pages = 10
        try:
            for _ in range(max_pages):
                page_params = dict(params)
                if cursor:
                    page_params["cursor"] = cursor
                response = await self.data_client.get(
                    "/v2/prices-history", params=page_params
                )
                response.raise_for_status()
                body = response.json()
                raw_points = body.get("data") if isinstance(body, dict) else None
                if not isinstance(raw_points, list):
                    raise PolymarketHistoryUnavailable(
                        f"v2/prices-history token={token_id} bucketSeconds={params['bucketSeconds']}: "
                        f"data was {type(raw_points).__name__}, not a list"
                    )
                for pt in raw_points:
                    if not isinstance(pt, dict):
                        raise PolymarketHistoryUnavailable(
                            f"v2/prices-history token={token_id}: point was {type(pt).__name__}, not a dict"
                        )
                    ts_val = pt["timestamp"] if "timestamp" in pt else pt.get("t")
                    price_val = pt["price"] if "price" in pt else pt.get("p")
                    history.append({"t": ts_val, "p": price_val})
                pagination = body.get("pagination") if isinstance(body, dict) else None
                if (
                    isinstance(pagination, dict)
                    and pagination.get("has_more") is True
                    and pagination.get("next_cursor")
                ):
                    next_cursor = str(pagination["next_cursor"])
                    if next_cursor in seen_cursors:
                        break
                    seen_cursors.add(next_cursor)
                    cursor = next_cursor
                else:
                    break
        except PolymarketHistoryUnavailable:
            raise
        except httpx.HTTPStatusError as e:
            status_code = getattr(getattr(e, "response", None), "status_code", None)
            gone_note = " gone" if status_code == 410 else ""
            logger.warning(
                "Failed to get price history for token %s (status=%s%s): %s",
                token_id, status_code, gone_note, e,
            )
            raise PolymarketHistoryUnavailable(
                f"v2/prices-history token={token_id} bucketSeconds={params['bucketSeconds']} "
                f"status={status_code}{gone_note}: {type(e).__name__}: {str(e)[:140]}"
            ) from e
        except Exception as e:
            logger.warning("Failed to get price history for token %s: %s", token_id, e)
            raise PolymarketHistoryUnavailable(
                f"v2/prices-history token={token_id} bucketSeconds={params['bucketSeconds']}: "
                f"{type(e).__name__}: {str(e)[:160]}"
            ) from e
        return history

    # =========================================================================
    # High-level fetchers
    # =========================================================================

    async def get_all_active_events(self) -> list[PolymarketEvent]:
        """
        Fetch ALL active events by paginating through /events.

        Fetches everything Polymarket has — sports, politics, entertainment,
        crypto, weather, etc. Events are categorized using their tags array
        in the polling task.

        Rate impact: ~50-80 pages × 1 request each, well within ~1,000/hr limit.
        """
        import asyncio

        all_events: list[PolymarketEvent] = []
        seen_ids: set[str] = set()
        max_pages = 100  # safety limit (~10,000 events max)

        for page in range(max_pages):
            if page > 0:
                await asyncio.sleep(0.3)

            try:
                events_data = await self.get_events(
                    active=True,
                    closed=False,
                    limit=100,
                    offset=page * 100,
                )
            except httpx.HTTPStatusError as e:
                logger.warning("Error fetching events page %d: %s", page, e)
                break

            if not events_data:
                break

            for event_data in events_data:
                event_id = str(event_data.get("id", ""))
                if event_id and event_id not in seen_ids:
                    seen_ids.add(event_id)
                    parsed = self._parse_event(event_data)
                    if parsed and parsed.markets:
                        all_events.append(parsed)

            if len(events_data) < 100:
                break

        logger.info(
            "Polymarket: fetched %d active events (all categories) across %d pages",
            len(all_events),
            min(page + 1, max_pages),
        )
        return all_events

    async def get_events_by_tag(
        self,
        tag_id: str,
        max_pages: int = 5,
    ) -> list[PolymarketEvent]:
        """
        Fetch active events for a specific tag/category.

        Useful for non-sports categories (politics, entertainment, etc.).
        """
        import asyncio

        all_events: list[PolymarketEvent] = []
        offset = 0

        for page in range(max_pages):
            if page > 0:
                await asyncio.sleep(0.2)

            try:
                events_data = await self.get_events(
                    active=True,
                    closed=False,
                    tag_id=tag_id,
                    limit=100,
                    offset=offset,
                )
            except httpx.HTTPStatusError as e:
                logger.warning("Error fetching tag %s page %d: %s", tag_id, page, e)
                break

            if not events_data:
                break

            for event_data in events_data:
                parsed = self._parse_event(event_data)
                if parsed and parsed.markets:
                    all_events.append(parsed)

            if len(events_data) < 100:
                break
            offset += 100

        return all_events

    # =========================================================================
    # Parsing
    # =========================================================================

    def _parse_event(self, event_data: dict) -> Optional[PolymarketEvent]:
        """Parse raw event data into PolymarketEvent."""
        try:
            markets = []
            for market_data in event_data.get("markets", []):
                market = self._parse_market(market_data)
                if market:
                    markets.append(market)

            # Parse tags (can be list of dicts or list of strings)
            raw_tags = event_data.get("tags", [])
            tags = []
            for tag in raw_tags:
                if isinstance(tag, dict):
                    tags.append(tag.get("label", ""))
                elif isinstance(tag, str):
                    tags.append(tag)

            return PolymarketEvent(
                id=str(event_data.get("id", "")),
                title=event_data.get("title", ""),
                slug=event_data.get("slug"),
                description=event_data.get("description"),
                active=event_data.get("active", True),
                closed=event_data.get("closed", False),
                archived=event_data.get("archived", False),
                tags=[t for t in tags if t],
                start_date=self._parse_timestamp(event_data.get("startDate")),
                end_date=self._parse_timestamp(event_data.get("endDate")),
                creation_date=self._parse_timestamp(event_data.get("creationDate")),
                # #4965: the event key first, then any nested market's own —
                # both name the same instant and only one of the two is present
                # on some payloads. `or None` rather than a truthiness chain on
                # the parse result, so an unparseable stamp falls through to the
                # next candidate instead of pinning None.
                game_start_time=(
                    self._parse_timestamp(event_data.get("startTime"))
                    or next(
                        (
                            ts
                            for ts in (
                                self._parse_timestamp(m.get("gameStartTime"))
                                for m in (event_data.get("markets") or [])
                                if isinstance(m, dict)
                            )
                            if ts is not None
                        ),
                        None,
                    )
                ),
                neg_risk=event_data.get("negRisk", False),
                markets=markets,
                volume=self._parse_activity_amount(event_data),
                liquidity=self._safe_float(event_data.get("liquidity")),
            )
        except Exception as e:
            logger.warning("Error parsing Polymarket event: %s", e)
            return None

    @staticmethod
    def _uma_resolution_status(raw) -> Optional[str]:
        """#5343: a non-blank string, stripped; anything else is None.

        A malformed status must not cost us the market (the parse below is
        all-or-nothing), so this never raises.
        """
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
        return None

    def _parse_market(self, market_data: dict) -> Optional[PolymarketMarket]:
        """Parse raw market data into PolymarketMarket."""
        try:
            # Critical: outcomes, outcomePrices, clobTokenIds are stringified JSON
            outcomes = self._parse_json_string_array(
                market_data.get("outcomes", "[]")
            )
            outcome_prices = [
                float(p) for p in self._parse_json_string_array(
                    market_data.get("outcomePrices", "[]")
                )
            ]
            clob_token_ids = self._parse_json_string_array(
                market_data.get("clobTokenIds", "[]")
            )

            return PolymarketMarket(
                condition_id=market_data.get("conditionId", ""),
                question=market_data.get("question", ""),
                slug=market_data.get("slug"),
                group_item_title=market_data.get("groupItemTitle"),
                end_date=self._parse_timestamp(market_data.get("endDate")),
                outcomes=outcomes,
                outcome_prices=outcome_prices,
                clob_token_ids=clob_token_ids,
                active=market_data.get("active", True),
                closed=market_data.get("closed", False),
                accepting_orders=market_data.get("acceptingOrders", True),
                last_trade_price=self._safe_float(
                    market_data.get("lastTradePrice")
                ),
                best_bid=self._safe_float(market_data.get("bestBid")),
                best_ask=self._safe_float(market_data.get("bestAsk")),
                # #1870: primary `volume` wins whenever Gamma sends it — a
                # recorded "0" included; `volumeNum` only when it is absent.
                volume=self._parse_activity_amount(market_data),
                volume_24h=self._safe_float(market_data.get("volume24hr")),
                liquidity=self._safe_float(market_data.get("liquidity")),
                neg_risk=market_data.get("negRisk", False),
                # CU-1 clause (4): retain the venue's own semantics. `.get()`
                # leaves absent as None; `_safe_float` keeps `"0"` as 0.0 and
                # turns an unparseable line into None rather than raising —
                # a bad line must not cost us the market's price.
                sports_market_type=market_data.get("sportsMarketType"),
                line=self._safe_float(market_data.get("line")),
                description=market_data.get("description"),
                resolution_source=market_data.get("resolutionSource"),
                uma_resolution_status=self._uma_resolution_status(
                    market_data.get("umaResolutionStatus")
                ),
            )
        except Exception as e:
            logger.warning("Error parsing Polymarket market: %s", e)
            return None

    @staticmethod
    def _parse_json_string_array(value) -> list[str]:
        """
        Parse Polymarket's stringified JSON arrays.

        Polymarket returns fields like outcomes as '"[\\"Yes\\", \\"No\\"]"'
        instead of proper JSON arrays. This handles both formats.
        """
        if isinstance(value, list):
            return [str(v) for v in value]
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    return [str(v) for v in parsed]
            except (json.JSONDecodeError, TypeError):
                pass
        return []

    @staticmethod
    def _parse_timestamp(ts) -> Optional[datetime]:
        """Parse various timestamp formats to datetime."""
        if not ts:
            return None
        if isinstance(ts, datetime):
            return ts
        if isinstance(ts, str):
            try:
                if ts.endswith("Z"):
                    ts = ts[:-1] + "+00:00"
                return datetime.fromisoformat(ts)
            except (ValueError, TypeError):
                pass
        if isinstance(ts, (int, float)):
            try:
                return datetime.fromtimestamp(ts)
            except (ValueError, OSError):
                pass
        return None

    def _parse_activity_amount(self, data: dict) -> Optional[float]:
        """Gamma's traded amount for an event or market, or None for unknown (#1870).

        ``volume`` is the primary field and wins whenever it is present and not
        null — INCLUDING ``"0"``, which is the venue saying nothing traded.
        ``volumeNum`` is read only when ``volume`` is absent or null; a malformed
        primary is unknown, never silently replaced by a different number.
        A non-finite or negative amount is not an amount: None.
        """
        raw = data.get("volume")
        if raw is None:
            raw = data.get("volumeNum")
        amount = self._safe_float(raw)
        if amount is None or not math.isfinite(amount) or amount < 0:
            return None
        return amount

    @staticmethod
    def _safe_float(value) -> Optional[float]:
        """Safely convert a value to float."""
        if value is None:
            return None
        try:
            return float(value)
        except (ValueError, TypeError):
            return None


# Convenience function for one-off fetches
async def fetch_polymarket_events() -> list[PolymarketEvent]:
    """Fetch all active events from Polymarket."""
    service = PolymarketAPIService()
    try:
        return await service.get_all_active_events()
    finally:
        await service.close()
