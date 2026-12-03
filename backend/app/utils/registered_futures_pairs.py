"""Explicitly reviewed market and outcome identities for ruling 514: A."""

from dataclasses import dataclass
from datetime import datetime

from app.utils.futures_verified_title import (
    CONTRIBUTOR_SOURCES,
    BoardRow,
    Composition,
    OutcomeOverlay,
    combine_title_quotes,
    title_quote_is_usable,
)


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
    settlement_note=(
        "Settlement follows the election call when AP, Fox News and NBC agree "
        "(Polymarket, with inauguration as a fallback), or who takes office (Kalshi)."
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

_REGISTERED_PAIRS = (PRESIDENTIAL_RACE_2028,)
_PAIRS_BY_MARKET_ID = {
    identity.market_id: pair
    for pair in _REGISTERED_PAIRS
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
) -> Composition:
    """Build one field from the explicitly registered outcome identities."""
    alias_by_id = {row.outcome_id: row for row in alias}
    alias_ids = dict(pair.outcomes)
    used_alias_ids: set[int] = set()
    overlay: dict[int, OutcomeOverlay] = {}
    display: dict[int, dict] = {}
    outcomes: list[dict] = []

    for row in canonical:
        peer = alias_by_id.get(alias_ids.get(row.outcome_id))
        if peer is not None:
            used_alias_ids.add(peer.outcome_id)
        picks = [
            (identity.source, quote)
            for identity, quote in ((pair.alias, peer), (pair.canonical, row))
            if quote is not None and title_quote_is_usable(quote, now)
        ]
        value = combine_title_quotes(picks, pair.canonical.source)
        overlay[row.outcome_id] = value
        display[row.outcome_id] = {"probability": value.probability}
        outcomes.append(served_rows[row.outcome_id])

    for row in alias:
        if row.outcome_id in used_alias_ids:
            continue
        picks = (
            [(pair.alias.source, row)] if title_quote_is_usable(row, now) else []
        )
        value = combine_title_quotes(picks, pair.canonical.source)
        overlay[row.outcome_id] = value
        display[row.outcome_id] = {"probability": value.probability}
        outcomes.append(served_rows[row.outcome_id])

    contributing = {
        source for outcome in overlay.values() for source in outcome.contributing_sources
    }
    return Composition(
        question_identity={
            "competition": "U.S. presidential election",
            "edition": "2028",
            "question": "winner",
        },
        overlay=overlay,
        contributing_sources=[source for source in CONTRIBUTOR_SOURCES if source in contributing],
        display_overlay=display,
        canonical_market_id=pair.canonical.market_id,
        canonical_market_name=pair.title,
        canonical_source=pair.canonical.source,
        canonical_card_fields={"outcome_count": len(outcomes)},
        registered_outcomes=tuple(outcomes),
        settlement_note=pair.settlement_note,
    )
