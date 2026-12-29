"""What the website's results page shows of one Search answer, and in what order (#16893).

The nightly check of family-phrased searches (``flow_sentinel.search_gold_family``) asked
its questions of the ANSWER: "the first market" was the first row of the flat list, and
"the page shows something" was any non-empty list. The page asks neither that way.

* THE FIRST MARKET. The page (``frontend/app/search/marketResults.ts``) reads the flat
  list and then every family's own rows, keeps each market once at its first place, and
  draws three sections in this order: open markets, other markets, closed and past ones.
  A family whose rows are all open is one card under its headline, and its other rows
  are drawn inside that card. So the first market a reader sees is not the first row of
  the flat list when that row is a family's member, or when it is closed and an open
  market follows it.
* SOMETHING TO SHOW. The page lists a team only when it has a page to link to, and a
  collection only when it is published, has something in it and a place to go. A
  collection alone is a page with something on it; a team with no league is not.

Pure, and the website answers the same made-up cases
(``contracts/search_results_page.json``, ``frontend/__tests__/searchResultsPage16893.test.ts``).
The app is not read here: it draws the server's lists as they come.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

OPEN, OTHER, PAST = "open", "other", "past"
SECTIONS = (OPEN, OTHER, PAST)

_PAST_STATES = ("closed", "resolved", "withdrawn")
#: The page reads a closing time only when it says which zone it is in.
_HAS_ZONE = re.compile(r"(Z|[+-]\d\d:\d\d)$", re.IGNORECASE)
_RANK = {OPEN: 0, OTHER: 1, PAST: 2}
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_COLLECTION_ADDRESS = re.compile(
    r"^/(?:containers|collections)/[a-z0-9]+(?:-[a-z0-9]+)*$"
)


def _closes(stamp: str) -> datetime | None:
    try:
        closes = datetime.fromisoformat(
            stamp.replace("Z", "+00:00").replace("z", "+00:00")
        )
    except ValueError:
        return None
    return closes if closes.tzinfo is not None else None


def market_period(market: dict, now: datetime) -> str:
    """The section a market is drawn in: ``marketPeriod`` of the page."""
    status = market.get("status")
    if status in _PAST_STATES:
        return PAST
    if status != "open":
        return OTHER
    stamp = market.get("resolution_date")
    if stamp is None:
        return OPEN
    if not isinstance(stamp, str) or not _HAS_ZONE.search(stamp):
        return OTHER
    closes = _closes(stamp)
    if closes is None:
        return OTHER
    return OPEN if closes > now else PAST


def _rows(value: Any) -> list[dict]:
    return [
        row
        for row in value or []
        if isinstance(row, dict) and row.get("id") is not None
    ]


def _families(answer: dict) -> list[tuple[dict, list[dict]]]:
    out = []
    for family in answer.get("futures_families") or []:
        headline = family.get("headline") if isinstance(family, dict) else None
        if isinstance(headline, dict) and headline.get("id") is not None:
            out.append((headline, _rows(family.get("members"))))
    return out


def page_markets(answer: Any, now: datetime | None = None) -> dict[str, list[dict]]:
    """The market cards of the page by section, each section in the order it is drawn.

    A family's member is not among them: it is drawn inside its headline's card.
    """
    sections: dict[str, list[dict]] = {OPEN: [], OTHER: [], PAST: []}
    if not isinstance(answer, dict):
        return sections
    now = now or datetime.now(timezone.utc)
    markets: dict[Any, dict] = {}

    def include(row: dict) -> None:
        # The first place is kept. Of two copies that disagree, the later section wins.
        prior = markets.get(row["id"])
        if (
            prior is None
            or _RANK[market_period(row, now)] > _RANK[market_period(prior, now)]
        ):
            markets[row["id"]] = row

    families = _families(answer)
    for row in _rows(answer.get("futures")):
        include(row)
    for headline, members in families:
        include(headline)
        for member in members:
            include(member)

    headlines: set = set()
    inside: set = set()
    for headline, members in families:
        ids = [headline["id"], *(member["id"] for member in members)]
        if len(set(ids)) != len(ids):
            continue
        if any(
            i in headlines or i in inside or market_period(markets[i], now) != OPEN
            for i in ids
        ):
            continue
        headlines.add(headline["id"])
        inside.update(member["id"] for member in members)

    for market_id, market in markets.items():
        if market_id not in inside:
            sections[market_period(market, now)].append(market)
    return sections


def first_market(answer: Any, now: datetime | None = None) -> dict | None:
    """The first market card a reader of the page sees, or None when it shows no market."""
    sections = page_markets(answer, now)
    for section in SECTIONS:
        if sections[section]:
            return sections[section][0]
    return None


def team_has_a_page(team: Any) -> bool:
    """``hasSearchTeamPage``: a team is listed only with a league to link to."""
    if not isinstance(team, dict) or not isinstance(team.get("name"), str):
        return False
    sport_key = team.get("sport_key")
    return (
        isinstance(sport_key, str)
        and bool(sport_key)
        and len(sport_key.split("_")) >= 2
    )


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _positive(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def collection_is_listed(card: Any) -> bool:
    """The main rules of ``admitSearchCollection``: published, with a name, an address it
    agrees with, and a game or a market in it. The fine print the page has for generated
    game summaries is not repeated here."""
    if not isinstance(card, dict) or card.get("state") != "published":
        return False
    if not _positive(card.get("id")) or not _positive(card.get("revision")):
        return False
    name, slug = card.get("name"), card.get("slug")
    if not isinstance(name, str) or not name.strip():
        return False
    if not isinstance(slug, str) or not _SLUG.match(slug):
        return False
    place = card.get("destination")
    if (
        not isinstance(place, dict)
        or place.get("kind") != "container"
        or place.get("slug") != slug
    ):
        return False
    web = place.get("web")
    if not isinstance(web, str) or not _COLLECTION_ADDRESS.match(web):
        return False
    games, markets = card.get("game_count"), card.get("question_count")
    return _count(games) and _count(markets) and games + markets > 0


def shown_kinds(answer: Any) -> list[str]:
    """What the page has to show, by kind, in the page's own words for them."""
    if not isinstance(answer, dict):
        return []
    kinds = []
    if answer.get("results"):
        kinds.append("games")
    if answer.get("futures") or answer.get("futures_families"):
        kinds.append("markets")
    if any(team_has_a_page(team) for team in answer.get("teams") or []):
        kinds.append("teams")
    if answer.get("event_concepts"):
        kinds.append("tournaments")
    if any(collection_is_listed(card) for card in answer.get("collections") or []):
        kinds.append("collections")
    return kinds


def shows_anything(answer: Any) -> bool:
    """The page has something on it (``searchAnswerState`` is "present")."""
    return bool(shown_kinds(answer))
