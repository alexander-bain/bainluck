"""#9484 — an open Polymarket contract streams its price whatever its event's phase.

The Polymarket socket subscribes from events that are ``live``, ``scheduled``
within 6 h, or recently ``suspended`` (``polymarket_ws._slate_event_window``).
Every market outside that join — a standalone future or prop with no
``event_id``, or a game market whose event is days away — never reached the
wire, so its stored price moved only when the REST poll's rotating cursor came
round, and the #9484 post-commit market invalidation had nothing to say about
it. Alex's ruling on #9484: market lifecycle, not game phase, decides
streaming; Codex's 2026-09-29 05:26Z decision: every open contract is eligible,
over the existing 500-asset sharding, with no demand ranking that excludes one.

Eligibility is the contract's own unsettled truth, never a kickoff horizon:

- the market is not ``resolved`` (NULL fails OPEN — the column is nullable in
  production and a plain ``!=`` drops a NULL, as ``_slate_market_filter``
  says) and carries no ``settled_at``;
- the leg is not graded: ``is_winner IS NOT TRUE`` and no
  ``resolution_source``. Not ``is_winner IS NULL`` — the column defaults to
  FALSE server-side, so a NULL test would drop ungraded legs a raw INSERT wrote.

**Prices only, never settlement.** These tokens join the price maps and ride a
second ``PolymarketWebSocket`` with no ``on_resolved``: the settlement maps
(``condition_to_market`` / ``outcomes_by_market``) stay the linked slate's.

**Persisted tokens only, no catalogue read.** A market's own book is
``market_metadata.clob_token_ids``; a field row's per-outcome books are
``clob_yes_token_by_outcome`` (``polymarket_token_topup``). Nothing here calls
Gamma, so the admission read can never delay the game socket or spend the
top-up's budget. A market with neither key is COUNTED
(``open_contract_markets_without_tokens``), never silently dropped from the
story; the ingest stamp reaches it on its rotation.

``WS_OPEN_CONTRACT_PRICES=0`` (both venues) or
``POLYMARKET_WS_OPEN_CONTRACT_PRICES=0`` (this one) turns the arm off at the
next recycle with no deploy — the undo line.
"""

import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Optional

from app.tasks.polymarket_token_topup import OUTCOME_TOKEN_METADATA_KEY

#: Concurrent handshakes (and initial book dumps) the open-contract client
#: allows. ~70 shards dialled at once would hold ~70 dumps of up to
#: MAX_MESSAGE_BYTES in memory together; four at a time bounds that to four.
OPEN_CONTRACT_MAX_CONCURRENT_HANDSHAKES = int(
    os.getenv("POLYMARKET_WS_OPEN_CONTRACT_HANDSHAKES", "4")
)

#: Received-but-unread messages per open-contract connection (the library
#: default is 16). Standalone books tick rarely; a small queue keeps the
#: per-shard worst case near one message instead of seventeen.
OPEN_CONTRACT_MAX_QUEUE = 4

#: Rows per flush transaction. Each chunk commits and publishes on its own, so
#: a failed chunk costs only its rows (they stay buffered for the next flush).
FLUSH_CHUNK_ROWS = 500

#: Open-contract chunks one periodic flush writes after every linked row. The
#: rest stay in the buffer — nothing is dropped — and go first next time,
#: because the buffer is drained oldest-dirty first. Bounds how long a flood of
#: standalone quotes can hold the next linked quote behind it.
OPEN_FLUSH_CHUNKS_PER_FLUSH = 2


#: Markets per leg read. Small enough that the planner walks the market_id
#: index (see `open_contract_outcomes_stmt`), large enough that ~21,000 open
#: markets are about ten statements.
OUTCOME_READ_MARKETS = 2_000

#: #13673: pause (seconds) between releasing and re-acquiring the pooled read
#: session across multi-chunk open-catalog outcome reads, so half-hourly
#: catalog refreshes cannot monopolize the 5-connection pool or saturate Postgres
#: while live game price flushes (`250 ms` deadline) are writing.
OPEN_OUTCOME_CHUNK_PAUSE_S = 0.05

#: #10090: rows the open-catalog mapping handles per event-loop turn. The
#: mapping runs on the loop that receives every Polymarket socket. Measured
#: 2026-10-20 (worker-ws v5827): after the 50 s admission read, mapping the
#: ~62,600 open assets held that loop 1.43 s (heartbeat max_at
#: 21:14:39.899-21:14:41.329Z, gc_overlap 0), and every game's quotes waited
#: behind it. A turn of this many rows is a few milliseconds.
OPEN_MAP_ROWS_PER_TURN = 1_000


def _pause(i: int) -> bool:
    """True before row ``i`` when the mapping should give the loop a turn."""
    return i > 0 and i % OPEN_MAP_ROWS_PER_TURN == 0


def _finish(steps):
    """Run step generator ``steps`` to its result without pausing."""
    while True:
        try:
            next(steps)
        except StopIteration as done:
            return done.value


async def _finish_cooperatively(steps):
    """The same steps and result, with an event-loop turn at every pause.

    The inputs are the caller's own fresh read, not the live maps, so the
    quotes handled during a turn change nothing the steps read.
    """
    import asyncio

    while True:
        try:
            next(steps)
        except StopIteration as done:
            return done.value
        await asyncio.sleep(0)


def open_contract_prices_enabled() -> bool:
    """False when either undo flag is set to ``0``."""
    return all(
        os.getenv(name, "1").strip() != "0"
        for name in ("WS_OPEN_CONTRACT_PRICES", "POLYMARKET_WS_OPEN_CONTRACT_PRICES")
    )


def open_contract_receiver_process_enabled() -> bool:
    """#10090: receive/decode the open-contract sockets in a child process.

    Off unless ``POLYMARKET_WS_OPEN_RECEIVER_PROCESS=1``. Prices, maps, writes
    and stamps stay in the consumer either way; unset it to undo at the next
    worker-ws restart.
    """
    return os.getenv("POLYMARKET_WS_OPEN_RECEIVER_PROCESS", "0").strip() == "1"


#: #10090: ``POLYMARKET_WS_OPEN_SCOPE`` values. ``all`` is the arm as it is.
OPEN_SCOPE_ALL = "all"
OPEN_SCOPE_SLATE = "slate"


def open_contract_scope() -> str:
    """#10090: which open contracts the open arm keeps on the socket.

    ``slate`` (the default, production since 2026-11-01; docs/live-settings.md)
    keeps only what a market on a live or near-start event needs
    (:func:`scope_open_contract_admission`); everything else is left to the
    polls. ``all`` keeps every admitted contract, as before; anything
    unrecognised reads ``all`` with one warning. Read at every catalog refresh,
    so moving to ``all`` restores the full arm through the same handover.
    """
    raw = os.getenv("POLYMARKET_WS_OPEN_SCOPE")
    if raw is None or not raw.strip():
        return OPEN_SCOPE_SLATE
    value = raw.strip().lower()
    if value in (OPEN_SCOPE_ALL, OPEN_SCOPE_SLATE):
        return value
    import logging

    logging.getLogger(__name__).warning(
        "Polymarket WS: POLYMARKET_WS_OPEN_SCOPE=%r is not all|slate; using all",
        raw,
    )
    return OPEN_SCOPE_ALL


def props_to_poll_enabled() -> bool:
    """#10090: ``PM_WS_PROPS_TO_POLL=1`` takes the venue-labelled props of the
    socket's games off both socket arms; the 30-second poll prices them.

    Alex 2026-11-01 ~9:05 AM PT ("I agree to all those suggestions": CPU item
    5). At 17:10Z 5,267 of the game window's 5,538 Polymarket markets (10,090
    of ~11,200 subscribed tokens) carried a venue label that is not
    ``moneyline`` — props the blend never reads. Main game odds stay on the
    socket. A game a reader holds keeps its props live through the open arm's
    held-event seed. On by default (production since 2026-11-01;
    docs/live-settings.md); ``PM_WS_PROPS_TO_POLL=0`` undoes it at the next restart.
    """
    return os.getenv("PM_WS_PROPS_TO_POLL", "1").strip() != "0"


def venue_label_refusal_clause():
    """``venue_label_refutes_full_contest_winner`` as SQL over FuturesMarket:
    a version-1 understanding record whose own ``venue_type`` is a non-empty
    string other than ``moneyline``. A missing or malformed record is never a
    refusal (SQL NULL coalesces to false), as in the Python rule and the
    stamp read's ``known_refusal``.
    """
    from sqlalchemy import and_, func

    from app.models.models import FuturesMarket
    from app.services.polymarket_api import GAMMA_FULL_CONTEST_WINNER_TYPES
    from app.utils.content_understanding import (
        CONTENT_UNDERSTANDING_KEY, CONTENT_UNDERSTANDING_VERSION,
    )

    understanding = FuturesMarket.market_metadata[CONTENT_UNDERSTANDING_KEY]
    version = understanding["v"]
    semantic = understanding["semantic_type"]
    venue = understanding["venue_type"]
    return func.coalesce(and_(
        func.jsonb_typeof(FuturesMarket.market_metadata) == "object",
        func.jsonb_typeof(understanding) == "object",
        func.jsonb_typeof(version) == "number",
        version.astext == str(CONTENT_UNDERSTANDING_VERSION),
        func.jsonb_typeof(semantic) == "string",
        semantic.astext != "",
        func.jsonb_typeof(venue) == "string",
        venue.astext != "",
        venue.astext.not_in(sorted(GAMMA_FULL_CONTEST_WINNER_TYPES)),
    ), False)


#: #10090: under ``slate`` a market leaves the fast set only once it has been out
#: of every seed class (held, served, slate, mirroring a game token) this long.
OPEN_SCOPE_QUIET_S = 1800.0
#: #10090: a held market the installed scope has not seen may bring the catalog
#: refresh forward, at most once per this interval: each handover blocks the
#: flushes ~0.6-0.8 s (G1 receipts).
OPEN_SCOPE_EARLY_REFRESH_MIN_S = 120.0
#: #10090: how often a run re-reads the held set between catalog refreshes.
OPEN_SCOPE_PRESENCE_CHECK_S = 10.0


def book_snapshot_prices_enabled() -> bool:
    """#9733: price open contracts from the venue's subscribe snapshot.

    Without it a quiet book that moved while the socket was down keeps its old
    price until the book moves again. ``POLYMARKET_WS_BOOK_SNAPSHOT_PRICES=0``
    turns it off at the next recycle with no deploy — the undo line.
    """
    return os.getenv("POLYMARKET_WS_BOOK_SNAPSHOT_PRICES", "1").strip() != "0"


def _open_market_clauses() -> list:
    from sqlalchemy import or_

    from app.models.models import FuturesMarket

    return [
        FuturesMarket.source == "polymarket",
        or_(
            FuturesMarket.status.is_(None),
            FuturesMarket.status != "resolved",
        ),
        FuturesMarket.settled_at.is_(None),
    ]


def open_contract_markets_stmt():
    """Every unsettled Polymarket market with its persisted token keys.

    ``(market_id, clob_token_ids, clobTokenIds, clob_yes_token_by_outcome,
    event_id, name, external_id)`` — the three token keys only, never the whole
    metadata blob. No event join and no event window: that is the point. The
    last three are the market's own row, read so a game winner can be bridged
    to its event's blend (:func:`open_contract_event_candidates`, #10091)
    without re-imposing the window.

    #10663: ``name`` and ``external_id`` are read only for a market that HAS an
    event (``NULL`` otherwise). The bridge is the one reader of either column
    and it skips every event-less row first, so the result is the same; what
    changes is that ~34,000 names and condition ids no longer arrive, are
    decoded and are held for the whole pairing on every catalog refresh.
    """
    from sqlalchemy import case, select

    from app.models.models import FuturesMarket

    meta = FuturesMarket.market_metadata
    bridged = FuturesMarket.event_id.isnot(None)
    return select(
        FuturesMarket.id,
        meta["clob_token_ids"],
        meta["clobTokenIds"],
        meta[OUTCOME_TOKEN_METADATA_KEY],
        FuturesMarket.event_id,
        case((bridged, FuturesMarket.name)).label("name"),
        case((bridged, FuturesMarket.external_id)).label("external_id"),
    ).where(*_open_market_clauses())


def open_contract_markets_by_ids_stmt(market_ids: Iterable[int] = ()):
    """Targeted PK lookup variant of :func:`open_contract_markets_stmt` (#14141).

    Reads only ``market_ids`` under ``*_open_market_clauses()``, with the exact
    same 7-column projection so incremental ``reason=held`` refreshes can admit
    newly opened pages without scanning ~48k unsettled Polymarket markets.
    """
    from sqlalchemy import Integer, any_, bindparam
    from sqlalchemy.dialects.postgresql import ARRAY

    from app.models.models import FuturesMarket

    ids = bindparam(
        "market_ids",
        value=sorted({int(mid) for mid in market_ids}),
        type_=ARRAY(Integer),
    )
    return open_contract_markets_stmt().where(FuturesMarket.id == any_(ids))


def open_contract_scope_markets_stmt():
    """#10090: the open markets whose OWN event the socket slate holds.

    The seed of ``POLYMARKET_WS_OPEN_SCOPE=slate``: the open-market clauses
    above, joined to the market's own event under the game slate's event
    predicate (``polymarket_ws._slate_event_window``: clock-free live, the
    bounded scheduled arm, the recent-suspended arm). Every market class —
    props included — since membership is the market's event, not its class.
    Read only under ``slate``.
    """
    from sqlalchemy import select

    from app.models.models import Event, FuturesMarket
    from app.tasks.polymarket_ws import _slate_event_window

    stmt = (
        select(FuturesMarket.id)
        .join(Event, FuturesMarket.event_id == Event.id)
        .where(*_open_market_clauses(), _slate_event_window())
    )
    if props_to_poll_enabled():
        # The game arm dropped these too; the poll prices them, and a held
        # event's still come back through the held-event seed.
        stmt = stmt.where(~venue_label_refusal_clause())
    return stmt


def open_contract_held_markets_stmt(
    market_ids: Iterable[int] = (), event_ids: Iterable[int] = ()
):
    """#10090: ``(market_id, event_id)`` of the open markets a reader holds.

    By the market itself (a held ``live:market:<id>``) or by its event (a held
    ``live:event:<id>``), under the open-market clauses. Read only under
    ``slate``: at a catalog refresh for the held events, and by the presence
    check for ids the installed scope has not seen.
    """
    from sqlalchemy import or_, select

    from app.models.models import FuturesMarket

    return select(FuturesMarket.id, FuturesMarket.event_id).where(
        *_open_market_clauses(),
        or_(
            FuturesMarket.id.in_(sorted(set(market_ids))),
            FuturesMarket.event_id.in_(sorted(set(event_ids))),
        ),
    )


def open_contract_outcomes_stmt(market_ids: Iterable[int] = ()):
    """Every leg of those markets, in id order, with whether it is graded.

    ``(outcome_id, market_id, external_id, graded)``. ALL legs, graded ones
    included, because a market's tokens pair with its legs by position; the
    graded ones are dropped after pairing.

    Addressed by market id (one array bind, ``= ANY``) and read in chunks of
    ``OUTCOME_READ_MARKETS`` (``open_contract_outcome_stmts``). Production
    plans, 2026-09-29, plan-only: the join form re-applied the market predicate
    and planned a sequential scan of all ~4.8M outcomes on every recycle; one
    21,000-id array planned the same scan; 2,000 ids plan a bitmap scan of
    ``ix_futures_outcomes_market_id``.
    """
    from sqlalchemy import Integer, any_, bindparam, or_, select
    from sqlalchemy.dialects.postgresql import ARRAY

    from app.models.models import FuturesOutcome

    graded = or_(
        FuturesOutcome.is_winner.is_(True),
        FuturesOutcome.resolution_source.isnot(None),
    )
    ids = bindparam("market_ids", value=list(market_ids), type_=ARRAY(Integer))
    return (
        select(
            FuturesOutcome.id,
            FuturesOutcome.market_id,
            FuturesOutcome.external_id,
            graded,
        )
        .where(FuturesOutcome.market_id == any_(ids))
        .order_by(FuturesOutcome.id)
    )


def open_contract_outcome_stmts(market_ids: Iterable[int]) -> list:
    """The leg reads for these markets, ``OUTCOME_READ_MARKETS`` per statement.

    Chunked by MARKET, so every leg of one market comes back in one statement,
    in id order — the order the token pairing reads.
    """
    ids = list(market_ids)
    size = max(1, int(OUTCOME_READ_MARKETS))
    return [
        open_contract_outcomes_stmt(ids[i:i + size])
        for i in range(0, len(ids), size)
    ]


def _token_list(raw: Any) -> list[str]:
    """``clob_token_ids`` as stored: a list, or (legacy) its JSON string."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return []
    if not isinstance(raw, list):
        return []
    return [str(t) for t in raw if t is not None and str(t)]


@dataclass
class OpenContractLegs:
    """The leg read, digested row by row into what the pairing reads (#10663).

    ``open_contract_asset_map`` used to receive the leg read as one flat list
    of result rows — ~71,000 ``Row`` objects at today's catalog, each holding
    its own ``market_id`` int and a reference the pairing never uses after the
    first pass — and rebuild exactly these three structures from it, so during
    the pairing the catalog refresh held both. The reader now adds each chunk's
    rows here as they arrive and passes this instead; the flat list is never
    built. ``add`` is the one place a leg row is read, in both paths.
    """

    #: market → ``[(outcome_id, external_id)]`` in leg-read order
    by_market: dict[int, list[tuple[int, str]]] = field(default_factory=dict)
    #: outcome → its ``external_id`` (``""`` when stored NULL), every leg
    ext_by_outcome: dict[int, str] = field(default_factory=dict)
    #: outcomes already graded (``is_winner`` or a resolution source)
    graded: set[int] = field(default_factory=set)
    #: leg rows digested, for the read's own line
    rows: int = 0

    def add(self, outcome_id: int, market_id: int, ext: "str | None", is_graded: Any) -> None:
        ext = ext or ""
        self.by_market.setdefault(market_id, []).append((outcome_id, ext))
        self.ext_by_outcome[outcome_id] = ext
        if is_graded:
            self.graded.add(outcome_id)
        self.rows += 1

    async def add_rows_cooperatively(self, rows: Iterable[tuple]) -> "OpenContractLegs":
        """Add one leg chunk, giving the socket loop a turn every
        ``OPEN_MAP_ROWS_PER_TURN`` rows — the turns the mapping's own first
        pass used to take over the same rows (#10090)."""
        import asyncio

        for i, (outcome_id, market_id, ext, is_graded) in enumerate(rows):
            if _pause(i):
                await asyncio.sleep(0)
            self.add(outcome_id, market_id, ext, is_graded)
        return self


@dataclass
class OpenContractAdmission:
    """What the open-contract socket subscribes, and how its ticks attribute."""

    asset_to_outcome: dict[str, int] = field(default_factory=dict)
    asset_to_market: dict[str, int] = field(default_factory=dict)
    #: #9736 — token → ``(outcome_id, market_id)`` of every OTHER market's leg
    #: that names a token already owned (by an earlier open market, or by the
    #: game socket). Price-only fan-out: the token is subscribed once, and each
    #: of its ticks is buffered on the owner AND on every mirror.
    asset_mirrors: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    #: #9733 follow-on — leg → the other leg of its binary, both admitted
    #: (``complement_pairs``). A price accepted for one also prices the other.
    complement_of: dict[int, int] = field(default_factory=dict)
    #: #10090: ``slate`` once :func:`scope_open_contract_admission` has cut it.
    #: The consumer keeps its catalog-refresh loop for an installed slate
    #: scope even when nothing is left in it.
    scope: str = OPEN_SCOPE_ALL
    counts: dict[str, int] = field(
        default_factory=lambda: {
            "markets": 0,
            "markets_admitted": 0,
            "markets_on_game_slate": 0,
            "markets_without_tokens": 0,
            "markets_unpaired": 0,
            "legs_graded": 0,
            "assets_already_streaming": 0,
            "assets_duplicate": 0,
            "legs_mirrored": 0,
            "legs_mirrored_by_condition": 0,
            "legs_complemented": 0,
        }
    )

    def mirrored_outcomes(self) -> dict[int, int]:
        """``outcome_id → market_id`` for every mirror leg."""
        return {
            oid: mid
            for legs in self.asset_mirrors.values()
            for oid, mid in legs
        }


def contract_key(ext: str) -> Optional[tuple[str, int]]:
    """``(condition id, CLOB token index)`` a leg's ``external_id`` names.

    ``0xabc`` and ``0xabc_yes`` are both token 0 of condition ``0xabc``;
    ``0xabc_no`` and ``0xabc_side1`` are token 1 (``_token_index``, the rule the
    pairing already orders by). ``None`` for anything that is not a Polymarket
    condition id or whose suffix names no token, so it can never be matched.
    """
    from app.tasks.polymarket_ws import _token_index

    index = _token_index(ext or "")
    if index is None:
        return None
    condition = ext.split("_", 1)[0]
    if not condition.startswith("0x") or len(condition) < 3:
        return None
    return condition, index


def tokens_by_contract(
    asset_to_outcome: Mapping[str, int], ext_by_outcome: Mapping[int, str]
) -> dict[str, str]:
    """``contract_key → token`` for every paired leg whose id names a contract.

    Keys are ``"<condition>:<index>"`` strings so the map stays plain data.
    """
    return _finish(_tokens_by_contract_steps(asset_to_outcome, ext_by_outcome))


def _tokens_by_contract_steps(asset_to_outcome, ext_by_outcome):
    out: dict[str, str] = {}
    for i, (token, oid) in enumerate(asset_to_outcome.items()):
        if _pause(i):
            yield
        key = contract_key(ext_by_outcome.get(oid, ""))
        if key is not None:
            out.setdefault(f"{key[0]}:{key[1]}", token)
    return out


def open_contract_asset_map(
    market_rows: Iterable[tuple],
    outcome_rows: "Iterable[tuple] | OpenContractLegs",
    taken_assets: Iterable[str] = (),
    excluded_market_ids: Iterable[int] = (),
    taken_tokens_by_contract: Optional[Mapping[str, str]] = None,
) -> OpenContractAdmission:
    """Token → leg for every open contract the game socket does not carry.

    Pairing, per market:

    - its own ``clob_token_ids`` when their COUNT equals its leg count, paired
      in CLOB token order (``legs_in_token_order``, #8403);
    - else its persisted per-outcome tokens (``clob_yes_token_by_outcome``),
      attributed directly by outcome id;
    - else it is counted, not guessed: ``markets_unpaired`` when tokens exist
      but cannot be paired one-to-one (a positional zip there would put one
      leg's price on another), ``markets_without_tokens`` when none are stored.

    A market on the game slate (``excluded_market_ids``) is skipped and
    counted. A token the game socket already carries (``taken_assets``) or a
    second market also names is subscribed ONCE and never re-owned, but the
    leg that names it is MIRRORED (``asset_mirrors``) so the token's ticks
    reach it too. #9736: the NLDS board's Cubs leg and the standalone "Will
    the Cubs advance" binary name one Polymarket condition; one owner meant
    the board's leg sat at its pre-game price while the binary streamed. The
    two legs are the same contract, so they carry the same price.

    A mirror is only ever ANOTHER market's leg: two legs of one market naming
    one token is a pairing defect, not a shared contract, and the second is
    still dropped (``assets_duplicate``).

    #9736 repair: a market with NO usable tokens (``markets_without_tokens`` /
    ``markets_unpaired``) can still name a contract by its legs' ids. The live
    NLDS board 60087232 stores no token key at all, so the token mirror above
    never met it; its Cubs leg is ``0x52f9…dc27`` — condition ``0x52f9…dc27``,
    token 0 — the very contract the standalone binary's ``0x52f9…dc27_yes``
    leg streams. Such a leg mirrors the token of the leg, in another market,
    whose id names the same ``(condition, token index)`` (``contract_key``):
    an open owner here, or the game socket's (``taken_tokens_by_contract``).
    Matched by id, never by position, so a shape it cannot read stays unpriced.

    #10663: ``outcome_rows`` is the leg read either as rows ``(outcome_id,
    market_id, external_id, graded)`` or already digested into
    :class:`OpenContractLegs` by the reader, chunk by chunk, so the whole read
    is never held as one list of rows beside the pairing's own structures.
    """
    return _finish(_open_contract_asset_map_steps(
        market_rows, outcome_rows, taken_assets, excluded_market_ids,
        taken_tokens_by_contract,
    ))


async def open_contract_asset_map_cooperatively(
    market_rows: Iterable[tuple],
    outcome_rows: "Iterable[tuple] | OpenContractLegs",
    taken_assets: Iterable[str] = (),
    excluded_market_ids: Iterable[int] = (),
    taken_tokens_by_contract: Optional[Mapping[str, str]] = None,
) -> OpenContractAdmission:
    """:func:`open_contract_asset_map`, giving the socket loop a turn every
    ``OPEN_MAP_ROWS_PER_TURN`` rows (#10090). Same steps, same result."""
    return await _finish_cooperatively(_open_contract_asset_map_steps(
        market_rows, outcome_rows, taken_assets, excluded_market_ids,
        taken_tokens_by_contract,
    ))


def _open_contract_asset_map_steps(
    market_rows, outcome_rows, taken_assets, excluded_market_ids,
    taken_tokens_by_contract,
):
    from app.tasks.polymarket_ws import legs_in_token_order

    out = OpenContractAdmission()
    counts = out.counts
    taken = set(taken_assets)
    excluded = set(excluded_market_ids)

    # #10663: the consumer digests the leg read as it arrives and passes the
    # result; a flat list of rows (every other caller, and the tests) is
    # digested here, through the same `add`, so both paths read a row once.
    if isinstance(outcome_rows, OpenContractLegs):
        legs = outcome_rows
    else:
        legs = OpenContractLegs()
        for i, (outcome_id, market_id, ext, is_graded) in enumerate(outcome_rows):
            if _pause(i):
                yield
            legs.add(outcome_id, market_id, ext, is_graded)
    legs_by_market, ext_by_outcome, graded = legs.by_market, legs.ext_by_outcome, legs.graded
    legs = None
    #: markets with no usable tokens, for the by-condition pass below
    tokenless: list[int] = []

    for i, row in enumerate(market_rows):
        if _pause(i):
            yield
        market_id, tokens_a, tokens_b, by_outcome = row[:4]
        counts["markets"] += 1
        if market_id in excluded:
            counts["markets_on_game_slate"] += 1
            continue
        legs = legs_by_market.get(market_id, [])
        tokens = _token_list(tokens_a) or _token_list(tokens_b)

        pairs: list[tuple[str, int]]
        if tokens and len(tokens) == len(legs):
            pairs = [
                (token, oid)
                for token, (oid, _ext) in zip(tokens, legs_in_token_order(legs))
            ]
        elif isinstance(by_outcome, Mapping) and by_outcome:
            pairs = [
                (str(by_outcome[str(oid)]), oid)
                for oid, _ext in legs
                if by_outcome.get(str(oid))
            ]
        elif tokens:
            counts["markets_unpaired"] += 1
            tokenless.append(market_id)
            continue
        else:
            counts["markets_without_tokens"] += 1
            tokenless.append(market_id)
            continue

        admitted = False
        for token, outcome_id in pairs:
            if outcome_id in graded:
                counts["legs_graded"] += 1
            elif token in taken or token in out.asset_to_outcome:
                shared_across_markets = (
                    token in taken or out.asset_to_market[token] != market_id
                )
                counts[
                    "assets_already_streaming" if token in taken
                    else "assets_duplicate"
                ] += 1
                mirrors = out.asset_mirrors.setdefault(token, [])
                if shared_across_markets and all(
                    oid != outcome_id for oid, _mid in mirrors
                ):
                    mirrors.append((outcome_id, market_id))
                    counts["legs_mirrored"] += 1
                    admitted = True
                if not mirrors:
                    del out.asset_mirrors[token]
            else:
                out.asset_to_outcome[token] = outcome_id
                out.asset_to_market[token] = market_id
                admitted = True
        if admitted:
            counts["markets_admitted"] += 1

    if tokenless:
        by_contract = dict(taken_tokens_by_contract or {})
        for key, token in (yield from _tokens_by_contract_steps(
            out.asset_to_outcome, ext_by_outcome
        )).items():
            by_contract.setdefault(key, token)
        for i, market_id in enumerate(tokenless):
            if _pause(i):
                yield
            admitted = False
            seen: set[str] = set()
            for outcome_id, ext in legs_by_market.get(market_id, []):
                key = contract_key(ext)
                if outcome_id in graded or key is None:
                    continue
                token = by_contract.get(f"{key[0]}:{key[1]}")
                if token is None or out.asset_to_market.get(token) == market_id:
                    continue
                if token in seen:  # two legs of one market, one contract
                    counts["assets_duplicate"] += 1
                    continue
                seen.add(token)
                mirrors = out.asset_mirrors.setdefault(token, [])
                if all(oid != outcome_id for oid, _mid in mirrors):
                    mirrors.append((outcome_id, market_id))
                    counts["legs_mirrored"] += 1
                    counts["legs_mirrored_by_condition"] += 1
                    admitted = True
            if admitted:
                counts["markets_admitted"] += 1

    out.complement_of = yield from _complement_pairs_steps(
        legs_by_market,
        set(out.asset_to_outcome.values()) | set(out.mirrored_outcomes()),
        graded,
        excluded,
    )
    counts["legs_complemented"] = len(out.complement_of)
    return out


def complement_pairs(
    legs_by_market: Mapping[int, list[tuple[int, str]]],
    admitted: set[int],
    graded: set[int],
    excluded: set[int] = frozenset(),
) -> dict[int, int]:
    """``leg → other leg`` for every open market that is one binary contract.

    A market qualifies only when it has exactly two legs, and they are token 0
    and token 1 of the same condition (``contract_key``). Both legs must be
    admitted to this arm and neither graded. Two tokens of one condition pay
    out 1 between them, so either price fixes the other. That makes this a
    structural test, not a guess from names.

    #9733 follow-on. Each tick priced only its own token's leg. A leg whose
    next quote was refused (a wide book) or never came kept its old number
    while its sibling moved. Measured 2026-09-30 13:3xZ: 29 of 7,883 streamed
    binaries stored a pair more than 10 points from 100. Specimens: George
    Kittle 524.5+ receiving yards, market 61352683, served Yes 77% / No 10%
    after a 20-share No sell at 0.10 (venue 76.5 / 23.5); HOOD $125 week
    high, market 62403481, stored Yes 0.815 / No 0.55.

    Anything else (a field board, a market on the game slate, a leg this arm
    does not carry, a suffix naming no token) has no complement. Those legs
    are priced exactly as before.
    """
    return _finish(_complement_pairs_steps(legs_by_market, admitted, graded, excluded))


def _complement_pairs_steps(legs_by_market, admitted, graded, excluded=frozenset()):
    out: dict[int, int] = {}
    for i, (market_id, legs) in enumerate(legs_by_market.items()):
        if _pause(i):
            yield
        if market_id in excluded or len(legs) != 2:
            continue
        (a, ext_a), (b, ext_b) = legs
        key_a, key_b = contract_key(ext_a), contract_key(ext_b)
        if key_a is None or key_b is None or key_a[0] != key_b[0]:
            continue
        if {key_a[1], key_b[1]} != {0, 1}:
            continue
        if a in graded or b in graded or a not in admitted or b not in admitted:
            continue
        out[a] = b
        out[b] = a
    return out


# ── the slate scope (#10090, ``POLYMARKET_WS_OPEN_SCOPE=slate``) ─────────────
#
# The open arm streams every open contract, and its callbacks, writes and
# backlog share one saturated core with the live games. Under ``slate`` it
# keeps only what a live or near-start market depends on. Catalog discovery
# and pairing are unchanged and run first: a plain event-window filter before
# pairing would lose the distant or event-less binary whose token prices a
# live board (#9736), so the cut is made on the finished admission.


def scope_open_contract_admission(
    admission: OpenContractAdmission,
    eligible_market_ids: Iterable[int],
    taken_assets: Iterable[str] = (),
) -> OpenContractAdmission:
    """The part of ``admission`` a slate market depends on, to a fixed point.

    Seeds: every token the game socket carries (``taken_assets``) that an open
    leg mirrors, and every owned or mirrored token whose leg's OWN market is in
    ``eligible_market_ids`` (:func:`open_contract_scope_markets_stmt`, every
    market class). Closure: a kept token keeps its owner leg and every leg
    that mirrors it; a kept leg's binary complement (``complement_of``) keeps
    the token that leg prices from, and so on until nothing is added. So the
    event-less binary behind a live board stays, with its other leg and that
    leg's own token and mirrors.

    Nothing is re-owned or re-paired: kept entries are the admission's own,
    in its order, so a token the game socket carries is still never
    subscribed here, and ``_no``/``_side1`` attribution is the pairing's. The
    counts are the full catalog's, plus ``scope_*``: assets kept/dropped, the
    seeds, and mirrored legs kept/dropped.
    """
    return _finish(
        _scope_open_contract_admission_steps(
            admission, eligible_market_ids, taken_assets
        )
    )


async def scope_open_contract_admission_cooperatively(
    admission: OpenContractAdmission,
    eligible_market_ids: Iterable[int],
    taken_assets: Iterable[str] = (),
) -> OpenContractAdmission:
    """:func:`scope_open_contract_admission` with loop turns. Same result."""
    return await _finish_cooperatively(
        _scope_open_contract_admission_steps(
            admission, eligible_market_ids, taken_assets
        )
    )


def _scope_open_contract_admission_steps(admission, eligible_market_ids, taken_assets):
    eligible = set(eligible_market_ids)
    taken = set(taken_assets)
    owner_of = admission.asset_to_outcome
    market_of = admission.asset_to_market
    mirrors_of = admission.asset_mirrors
    complement_of = admission.complement_of

    # leg -> the token(s) it prices from (one, by construction; a list so a
    # shape the pairing never makes still closes rather than drops).
    tokens_of: dict[int, list[str]] = {}
    frontier: list[str] = []
    for i, (token, oid) in enumerate(owner_of.items()):
        if _pause(i):
            yield
        tokens_of.setdefault(oid, []).append(token)
        if market_of.get(token) in eligible:
            frontier.append(token)
    for i, (token, legs) in enumerate(mirrors_of.items()):
        if _pause(i):
            yield
        seed = token in taken
        for oid, mid in legs:
            tokens_of.setdefault(oid, []).append(token)
            seed = seed or mid in eligible
        if seed:
            frontier.append(token)
    seeds = len(set(frontier))

    kept: set[str] = set()
    steps = 0
    while frontier:
        token = frontier.pop()
        if token in kept:
            continue
        kept.add(token)
        steps += 1
        if _pause(steps):
            yield
        legs = [oid for oid, _mid in mirrors_of.get(token, ())]
        if token in owner_of:
            legs.append(owner_of[token])
        for oid in legs:
            other = complement_of.get(oid)
            if other is None:
                continue
            frontier.extend(t for t in tokens_of.get(other, ()) if t not in kept)

    out = OpenContractAdmission(scope=OPEN_SCOPE_SLATE)
    out.asset_to_outcome = {t: o for t, o in owner_of.items() if t in kept}
    out.asset_to_market = {t: market_of[t] for t in out.asset_to_outcome}
    out.asset_mirrors = {
        t: list(legs) for t, legs in mirrors_of.items() if t in kept
    }
    kept_legs = set(out.asset_to_outcome.values()) | set(out.mirrored_outcomes())
    out.complement_of = {
        a: b for a, b in complement_of.items() if a in kept_legs and b in kept_legs
    }
    mirrored_all = sum(len(legs) for legs in mirrors_of.values())
    mirrored_kept = sum(len(legs) for legs in out.asset_mirrors.values())
    out.counts = dict(admission.counts)
    out.counts.update(
        scope_assets_kept=len(out.asset_to_outcome),
        scope_assets_dropped=len(owner_of) - len(out.asset_to_outcome),
        scope_seed_tokens=seeds,
        scope_mirrored_legs_kept=mirrored_kept,
        scope_mirrored_legs_dropped=mirrored_all - mirrored_kept,
    )
    return out


def game_mirror_market_ids(
    admission: OpenContractAdmission, taken_assets: Iterable[str]
) -> set[int]:
    """Markets of the open legs that mirror a token the game socket carries.

    The scope's token seed, by market, so the quiet period can remember it once
    the game has left the socket.
    """
    taken = set(taken_assets)
    return {
        mid
        for token, legs in admission.asset_mirrors.items()
        if token in taken
        for _oid, mid in legs
    }


def merge_open_contract_admission(
    *,
    slate_assets: Iterable[str],
    slate_markets: Iterable[int],
    current_asset_to_outcome: Mapping[str, int],
    current_asset_to_market: Mapping[str, int],
    current_asset_mirrors: Mapping[str, Iterable[tuple[int, int]]],
    current_complement_of: Mapping[int, int],
    delta: OpenContractAdmission,
    base_counts: Optional[Mapping[str, int]] = None,
) -> OpenContractAdmission:
    """Fold an incremental held admission onto the installed slate catalog (#14141).

    Drops any token or market promoted onto the game slate, preserves existing
    open ownership and mirrors, adds ``delta`` without re-owning an active
    token, and prunes complements whose legs are no longer open.
    """
    slate_asset_set = set(slate_assets)
    slate_market_set = set(slate_markets)

    out = OpenContractAdmission(scope=OPEN_SCOPE_SLATE)
    for token, outcome_id in current_asset_to_outcome.items():
        market_id = current_asset_to_market.get(token)
        if token in slate_asset_set or market_id in slate_market_set or market_id is None:
            continue
        out.asset_to_outcome[token] = outcome_id
        out.asset_to_market[token] = market_id

    for token, outcome_id in delta.asset_to_outcome.items():
        market_id = delta.asset_to_market.get(token)
        if token in slate_asset_set or market_id in slate_market_set or market_id is None:
            continue
        if token in out.asset_to_outcome:
            continue
        out.asset_to_outcome[token] = outcome_id
        out.asset_to_market[token] = market_id

    live_tokens = slate_asset_set | out.asset_to_outcome.keys()
    for mirror_source in (current_asset_mirrors, delta.asset_mirrors):
        for token, legs in mirror_source.items():
            if token not in live_tokens:
                continue
            bucket = out.asset_mirrors.setdefault(token, [])
            seen_oids = {oid for oid, _mid in bucket}
            for outcome_id, market_id in legs:
                if market_id in slate_market_set or outcome_id in seen_oids:
                    continue
                bucket.append((outcome_id, market_id))
                seen_oids.add(outcome_id)
            if not bucket:
                del out.asset_mirrors[token]

    kept_legs = set(out.asset_to_outcome.values()) | set(out.mirrored_outcomes())
    for pair_source in (current_complement_of, delta.complement_of):
        for leg_a, leg_b in pair_source.items():
            if leg_a in kept_legs and leg_b in kept_legs:
                out.complement_of[leg_a] = leg_b

    if base_counts:
        out.counts.update(base_counts)
    out.counts["scope_assets_kept"] = len(out.asset_to_outcome)
    out.counts["scope_mirrored_legs_kept"] = sum(
        len(legs) for legs in out.asset_mirrors.values()
    )
    out.counts["scope_incremental"] = 1
    return out


@dataclass
class OpenScopeMemory:
    """#10090: when each market and event was last a ``slate`` seed.

    Plain data, process-wide (:func:`open_scope_memory`), so a run's recycle
    keeps it. A market or event stays a seed until it has been out of every
    seed class for ``OPEN_SCOPE_QUIET_S``: promote at once, demote only after a
    quiet period. ``presence`` is the last held set that could be read; an
    unreadable one is replaced by it, and nothing ages out on that refresh.
    ``early_refresh_at`` is the last presence-driven refresh, for its rate limit.
    """

    market_seen: dict[int, float] = field(default_factory=dict)
    event_seen: dict[int, float] = field(default_factory=dict)
    presence: Any = None
    early_refresh_at: Optional[float] = None

    def seeds(
        self,
        markets: Iterable[int],
        events: Iterable[int],
        *,
        now: float,
        quiet_s: float,
        expire: bool = True,
    ) -> tuple[set[int], set[int]]:
        """Record this refresh's fresh seeds; return every market/event still one."""
        for mid in markets:
            self.market_seen[mid] = now
        for eid in events:
            self.event_seen[eid] = now
        if expire:
            for seen in (self.market_seen, self.event_seen):
                for key in [k for k, at in seen.items() if now - at >= quiet_s]:
                    del seen[key]
        return set(self.market_seen), set(self.event_seen)

    def unseen(
        self, presence, game_market_ids: Iterable[int], game_event_ids: Iterable[int]
    ) -> tuple[set[int], set[int]]:
        """Held ids neither the installed scope's seeds nor the game socket cover."""
        return (
            set(presence.market_ids) - self.market_seen.keys() - set(game_market_ids),
            set(presence.event_ids) - self.event_seen.keys() - set(game_event_ids),
        )

    def note(self, markets: Iterable[int], events: Iterable[int], now: float) -> None:
        """Mark held ids seen, so the presence check asks about each once."""
        for mid in markets:
            self.market_seen.setdefault(mid, now)
        for eid in events:
            self.event_seen.setdefault(eid, now)

    def early_refresh_wait(self, now: float, min_s: float) -> float:
        """Seconds until a presence-driven refresh is allowed (0: now)."""
        if self.early_refresh_at is None:
            return 0.0
        return max(0.0, self.early_refresh_at + min_s - now)


_SCOPE_MEMORY = OpenScopeMemory()


def open_scope_memory() -> OpenScopeMemory:
    """The process's ``slate`` seed memory (one PM venue process per dyno run)."""
    return _SCOPE_MEMORY


def reset_open_scope_memory() -> None:
    """Forget every seed. For tests."""
    global _SCOPE_MEMORY
    _SCOPE_MEMORY = OpenScopeMemory()


# ── the event bridge (#10091, existing cohort → event blend) ─────────────────
#
# Twin of the Kalshi arm's (#9484, `ws_open_contracts`). Admitted for prices
# only, an open game-winner contract on an event more than 6 h out wrote its
# stored price and then stopped: the flush re-stamps the event blend from
# `event_id_by_outcome`, which only the linked slate fed, so the number on the
# card — `Event.win_probability_sources`, not the outcome row — waited for the
# REST poll. The bridge hands the flush the event behind the legs this arm is
# ALREADY carrying. It adds no token to any subscription.
#
# Only game winners: `live_blend._class_says_game_winner` is the class rule the
# blend itself asks of every Polymarket speaker, primary or fallback
# (`admissible_as_blend_speaker`), so a spread, total or prop moving can never
# cost an event a refresh it cannot change. It is necessary, not sufficient —
# the blend's other admission clauses still decide what speaks; the bridge only
# decides which events are worth asking. Only events still to be decided: the
# caller reads the candidates' state (`ws_open_contracts.
# open_contract_bridge_event_stmt` — scheduled or live, no `completed_at`).


def open_contract_event_candidates(
    market_rows: Iterable[tuple], admission: OpenContractAdmission,
) -> dict[int, int]:
    """outcome_id → event_id for the admitted legs of game-winner markets.

    A leg is admitted (it owns a token or mirrors one) only when it is
    ungraded and its market is off the game slate (:func:`open_contract_asset_map`),
    so those exclusions carry over unchanged. Each leg is bridged to ITS OWN
    market's event — never a sibling's, never one inferred from the token.
    A row without the bridge columns (or without an event) bridges nothing.
    """
    return _finish(_open_contract_event_candidates_steps(market_rows, admission))


async def open_contract_event_candidates_cooperatively(
    market_rows: Iterable[tuple], admission: OpenContractAdmission,
) -> dict[int, int]:
    """:func:`open_contract_event_candidates` with loop turns (#10090)."""
    return await _finish_cooperatively(
        _open_contract_event_candidates_steps(market_rows, admission)
    )


def _open_contract_event_candidates_steps(market_rows, admission):
    from types import SimpleNamespace

    from app.utils.live_blend import _class_says_game_winner

    event_by_winner_market: dict[int, int] = {}
    for i, row in enumerate(market_rows):
        if _pause(i):
            yield
        if len(row) < 7:
            continue
        market_id, event_id, name, external_id = row[0], row[4], row[5], row[6]
        if event_id is None or not name:
            continue
        if not _class_says_game_winner(
            SimpleNamespace(name=name, external_id=external_id)
        ):
            continue
        event_by_winner_market[market_id] = event_id

    out: dict[int, int] = {}
    for i, (token, outcome_id) in enumerate(admission.asset_to_outcome.items()):
        if _pause(i):
            yield
        market_id = admission.asset_to_market.get(token)
        if market_id in event_by_winner_market:
            out[outcome_id] = event_by_winner_market[market_id]
    for outcome_id, market_id in admission.mirrored_outcomes().items():
        if market_id in event_by_winner_market:
            out.setdefault(outcome_id, event_by_winner_market[market_id])
    return out


def plan_flush_chunks(
    outcome_ids: Iterable[int],
    open_outcome_ids: "set[int] | frozenset[int]",
    chunk_rows: int = FLUSH_CHUNK_ROWS,
    open_chunk_limit: Optional[int] = OPEN_FLUSH_CHUNKS_PER_FLUSH,
    complement_of: Optional[Mapping[int, int]] = None,
) -> list[list[int]]:
    """The flush's transactions: every linked row first, then open rows.

    ``outcome_ids`` in buffer order (oldest-dirty first). Linked rows are all
    written; open rows are capped at ``open_chunk_limit`` chunks (None = all,
    for the final drain). Rows past the cap are simply not planned — they stay
    in the buffer, keep their place at its head, and are planned next flush.

    CERT-3868 repair (``9733-ATOMIC-COMPLEMENT-FLUSH``). ``complement_of``
    (``complement_pairs``) ties the two legs of one binary together. When
    both are buffered they are one unit: planned into the SAME chunk, at the
    first leg's place, or deferred together. A chunk is never split between
    them and the cap never admits one without the other. Before this, 999 rows
    ahead of a pair put leg 1000 in the second chunk and deferred leg 1001, so
    one side committed and was read while the other still held its old price.
    A unit that would overflow the current chunk starts the next one.
    """
    size = max(1, int(chunk_rows))
    complement_of = complement_of or {}
    order = list(outcome_ids)
    buffered = set(order)
    placed: set[int] = set()
    linked: list[list[int]] = []
    opened: list[list[int]] = []
    for oid in order:
        if oid in placed:
            continue
        unit = [oid]
        other = complement_of.get(oid)
        if other is not None and other in buffered and other not in placed:
            unit.append(other)
        placed.update(unit)
        is_open = any(o in open_outcome_ids for o in unit)
        (opened if is_open else linked).append(unit)

    def pack(units: list[list[int]]) -> list[list[int]]:
        packed: list[list[int]] = []
        for unit in units:
            if not packed or len(packed[-1]) + len(unit) > size:
                packed.append([])
            packed[-1].extend(unit)
        return packed

    chunks = pack(linked)
    open_chunks = pack(opened)
    if open_chunk_limit is not None:
        open_chunks = open_chunks[: max(0, int(open_chunk_limit))]
    return chunks + open_chunks
