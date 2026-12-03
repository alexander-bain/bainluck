"""Explicitly reviewed market and outcome identities for ruling 514: A."""

from dataclasses import dataclass
from datetime import datetime
from math import isfinite

from app.utils.futures_verified_title import (
    CONTRIBUTOR_SOURCES,
    BoardRow,
    Composition,
    OutcomeOverlay,
    combine_title_quotes,
    parse_aware,
    title_quote_is_usable,
)
from app.utils.observed_span_steps import OBSERVED_SPAN_PROVENANCE
from app.utils.resolution_authority import AUTHORITATIVE_SOURCES, PRICE_DERIVED_SOURCES


@dataclass(frozen=True)
class MarketIdentity:
    market_id: int
    source: str
    external_id: str

    def matches(self, market) -> bool:
        return (
            market.id == self.market_id
            and market.source == self.source
            and market.external_id == self.external_id
        )


@dataclass(frozen=True)
class RegisteredFuturesPair:
    canonical: MarketIdentity
    alias: MarketIdentity
    title: str
    competition: str
    edition: str
    settlement_note: str
    # (Canonical outcome ID, alias outcome ID), reviewed individually.
    outcomes: tuple[tuple[int, int], ...]

    def identity_for(self, market_id: int) -> MarketIdentity:
        return self.canonical if market_id == self.canonical.market_id else self.alias

    def peer_for(self, market_id: int) -> MarketIdentity:
        return self.alias if market_id == self.canonical.market_id else self.canonical


PRESIDENTIAL_RACE_2028 = RegisteredFuturesPair(
    canonical=MarketIdentity(112897, "polymarket", "31552"),
    alias=MarketIdentity(108326, "kalshi", "KXPRESPERSON-28"),
    title="2028 U.S. presidential election",
    competition="U.S. presidential election",
    edition="2028",
    settlement_note=(
        "Who takes office decides for Kalshi. For Polymarket, the call by AP, Fox News and "
        "NBC decides if they agree by January 20, 2029. Otherwise, who takes office decides."
    ),
    outcomes=(
        (69758376, 277887180),  # Abdul El-Sayed
        (69758303, 277887209),  # Abigail Spanberger
        (1625923, 1591726),  # Alexandria Ocasio-Cortez
        (1625930, 1591731),  # Andy Beshear
        (69758325, 277887182),  # Cory Booker
        (1625925, 1591732),  # Donald Trump
        (1625939, 1591736),  # Donald Trump Jr.
        (69758350, 254419322),  # Doug Burgum
        (69758369, 277887193),  # Elissa Slotkin
        (1625921, 1591724),  # Gavin Newsom
        (1625942, 1591739),  # Glenn Youngkin
        (1625943, 1591745),  # Greg Abbott
        (1625932, 1591737),  # Gretchen Whitmer
        (1625936, 277887188),  # Ivanka Trump
        (1625931, 1591733),  # J.B. Pritzker / JB Pritzker
        (1625920, 1591723),  # J.D. Vance / JD Vance
        (1625952, 141582641),  # James Talarico
        (1625940, 1591742),  # Jamie Dimon
        (1625929, 1591729),  # Jon Ossoff
        (1625926, 1591727),  # Josh Shapiro
        (1625924, 1591728),  # Kamala Harris
        (1625922, 1591725),  # Marco Rubio
        (69758353, 277887192),  # Marjorie Taylor Greene
        (69758312, 1591738),  # Mark Kelly
        (1625944, 277887185),  # Michelle Obama
        (1625941, 1591743),  # Nikki Haley
        (1625928, 1591730),  # Pete Buttigieg
        (69758320, 125732481),  # Rahm Emanuel
        (69758315, 277887167),  # Raphael Warnock
        (1625945, 198637884),  # Ro Khanna
        (1625933, 1591734),  # Ron DeSantis
        (69758317, 235638440),  # Ted Cruz
        (1625934, 125732478),  # Thomas Massie
        (1625953, 1591740),  # Tim Walz
        (1625938, 28630680),  # Tucker Carlson
        (1625948, 1591741),  # Tulsi Gabbard
        (1625949, 1591744),  # Vivek Ramaswamy
        (1625935, 1591735),  # Wes Moore
    ),
)

REGISTERED_FUTURES_PAIRS = (PRESIDENTIAL_RACE_2028,)
_PAIRS_BY_MARKET_ID = {
    identity.market_id: pair
    for pair in REGISTERED_FUTURES_PAIRS
    for identity in (pair.canonical, pair.alias)
}


def get_registered_futures_pair(market_id: int) -> RegisteredFuturesPair | None:
    return _PAIRS_BY_MARKET_ID.get(market_id)


def compose_registered_futures_pair(
    pair: RegisteredFuturesPair,
    canonical: list[BoardRow],
    alias: list[BoardRow],
    served_rows: dict[int, dict],
    now: datetime,
    *,
    canonical_status: str = "open",
    alias_status: str = "open",
) -> Composition:
    """Build one field from the explicitly registered outcome identities."""
    alias_by_id = {row.outcome_id: row for row in alias}
    alias_ids = dict(pair.outcomes)
    open_statuses = {"open", "active"}
    live_sources = {
        identity.source
        for identity, status in (
            (pair.canonical, canonical_status),
            (pair.alias, alias_status),
        )
        if status in open_statuses
    }
    both_settled = canonical_status == alias_status == "resolved"
    if both_settled:
        outcome_status = "resolved"
    else:
        outcome_status = "open" if live_sources else "closed"
    settlement_note = pair.settlement_note
    winner = None
    if both_settled:
        venue_evidence = AUTHORITATIVE_SOURCES - PRICE_DERIVED_SOURCES
        canonical_winners, alias_winners = (
            [
                row
                for row in board
                if row.is_winner is True and row.resolution_source in venue_evidence
            ]
            for board in (canonical, alias)
        )
        if len(canonical_winners) == len(alias_winners) == 1:
            first, second = canonical_winners[0], alias_winners[0]
            if alias_ids.get(first.outcome_id) == second.outcome_id:
                winner = first
            else:
                settlement_note += (
                    f" The result was {first.name} for {pair.canonical.source.title()} "
                    f"and {second.name} for {pair.alias.source.title()}."
                )
    used_alias_ids: set[int] = set()
    overlay: dict[int, OutcomeOverlay] = {}
    display: dict[int, dict] = {}
    outcomes: list[dict] = []

    def add_outcome(row: BoardRow, picks: list[tuple[str, BoardRow]]) -> None:
        value = combine_title_quotes(picks, pair.canonical.source)
        overlay[row.outcome_id] = value
        display[row.outcome_id] = {"probability": value.probability}
        served = dict(served_rows[row.outcome_id])
        if canonical_status not in open_statuses or alias_status not in open_statuses:
            served["is_winner"] = (
                row.outcome_id == winner.outcome_id if winner is not None else None
            )
            served["resolution_source"] = (
                winner.resolution_source if winner is not None else None
            )
            served["source_mark"] = {"state": "none", "sources": []}
        outcomes.append(served)

    for row in canonical:
        peer = alias_by_id.get(alias_ids.get(row.outcome_id))
        if peer is not None:
            used_alias_ids.add(peer.outcome_id)
        picks = [
            (identity.source, quote)
            for identity, quote in ((pair.alias, peer), (pair.canonical, row))
            if identity.source in live_sources
            and quote is not None
            and title_quote_is_usable(quote, now)
        ]
        add_outcome(row, picks)

    for row in alias:
        if row.outcome_id in used_alias_ids:
            continue
        picks = (
            [(pair.alias.source, row)]
            if pair.alias.source in live_sources and title_quote_is_usable(row, now)
            else []
        )
        add_outcome(row, picks)

    contributing = {
        source
        for outcome in overlay.values()
        for source in outcome.contributing_sources
    }
    return Composition(
        question_identity={
            "competition": pair.competition,
            "edition": pair.edition,
            "question": "winner",
        },
        overlay=overlay,
        contributing_sources=[
            source for source in CONTRIBUTOR_SOURCES if source in contributing
        ],
        display_overlay=display,
        canonical_market_id=pair.canonical.market_id,
        canonical_market_name=pair.title,
        canonical_source=pair.canonical.source,
        canonical_card_fields={
            "outcome_count": len(outcomes),
            "status": outcome_status,
        },
        registered_outcomes=tuple(outcomes),
        settlement_note=settlement_note,
    )


def merge_registered_pair_history(
    pair: RegisteredFuturesPair,
    histories: dict[str, list[dict]],
    outcomes: list[dict],
) -> list[dict]:
    """Reprice at each recorded change using only quotes available at that time."""
    readings: dict[int, dict[datetime, dict[str, BoardRow]]] = {
        row["id"]: {} for row in outcomes
    }
    canonical_by_alias = {
        alias: canonical for canonical, alias in pair.outcomes if canonical in readings
    }
    for source in CONTRIBUTOR_SOURCES:
        for series in histories.get(source, []):
            original_id = series.get("outcome_id")
            outcome_id = (
                canonical_by_alias.get(original_id, original_id)
                if source == pair.alias.source
                else original_id
            )
            if outcome_id not in readings:
                continue
            for point in series.get("history", []):
                if (
                    point.get("bookmaker") == "settlement"
                    or point.get("provenance") == OBSERVED_SPAN_PROVENANCE
                ):
                    continue
                stamp = parse_aware(point.get("timestamp"))
                p = point.get("probability")
                if (
                    stamp is None
                    or not isinstance(p, (int, float))
                    or not isfinite(p)
                    or not 0 <= p <= 1
                ):
                    continue
                readings[outcome_id].setdefault(stamp, {})[source] = BoardRow(
                    outcome_id, None, None, float(p), stamp
                )

    merged: dict[int, list[dict]] = {}
    for outcome_id, times in readings.items():
        latest: dict[str, BoardRow] = {}
        track = []
        for stamp, current in sorted(times.items()):
            latest.update(current)
            picks = [
                (source, latest[source])
                for source in CONTRIBUTOR_SOURCES
                if source in latest and title_quote_is_usable(latest[source], stamp)
            ]
            value = combine_title_quotes(picks, pair.canonical.source)
            track.append(
                {
                    "timestamp": stamp.isoformat(),
                    "probability": value.probability,
                    "american_odds": None,
                    "bookmaker": "consensus",
                    "contributing_sources": value.contributing_sources,
                }
            )
        merged[outcome_id] = track

    return [
        {
            "outcome_id": row["id"],
            "name": row["name"],
            "history": merged[row["id"]],
            "eliminated": row.get("eliminated", False),
            "eliminated_at": row.get("eliminated_at"),
        }
        for row in outcomes
    ]
