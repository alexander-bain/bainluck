"""One order for the market rows at the top of a Search answer (#14073).

Search found its market rows by the words typed and put them in the order those words
gave. A market tied to the thing a search names (`cu_entity_search`) was only ever added
under them, in the slots they left free. So a search could open with a coin toss, a
mention market or the women's league, with the board it is about under them or last.

This module scores every row of the page the same way, whichever read found it. It reads
nothing and calls nothing: rows in, the same rows out.

THE SCORE. Four parts, each one of a few fixed levels, added with fixed weights:

====================  ======  ==========================================================
part                  weight  what it asks
====================  ======  ==========================================================
entity (`E`)          40      does the title name what was typed, as whole words
flagship (`F`)        30      is it the main board, or a side market nobody asked for
weight (`W`)          20      is it a household name on a market people trade
temporal (`T`)        10      is it live, this week, this season, far off, or over
====================  ======  ==========================================================

`total = 40*E + 30*F + 20*W + 10*T`, from 0 to 100. An ordinary market whose title holds
the words typed scores 70.

THE ORDER (`rerank`) uses the score's floors and nothing finer. A row is SUNK when any
one part is at zero: another league or a word found only inside another word (E), a side
market nobody asked for (F), nothing to price (W), or over (T). A row that is not sunk
moves up past the sunk rows just above it that name the search no better than it does.
That is the whole move:

* It never drops, adds or copies a row. What comes out is a reordering of what went in.
* Two rows that are not sunk never change places, and neither do two that are. Every
  earlier step that put one board before another still stands (the postseason round in
  progress, the winner's board, the day's order).
* A row never passes one that names the search better. A board that only lists a club
  among its options stays under that club's own game lines, as #9587 ruled for a
  longshot's board.
* It never moves a row out of the first ``floor`` places. Those are rows an earlier
  ruled step hoisted, and they are not re-argued here.
* It never reads a word inside another word. "nba" is not in "WNBA", "ford" is not in
  "Stafford", and the women's league is not a match for a search that names the men's.
  A row is judged by its tie before its letters, whether the tie read added it or the
  page already held it: a title tied to the thing typed names it even when the typed
  name is also the tail of a word in it. A title with no tie to it is read by its letters.

WHY NOT A SORT BY THE TOTAL. It was built and measured first. Sorting the page by the
total re-decided orders the page had already settled on purpose: on real Postgres it
failed 11 tests in three suites (the championship series in progress, the postseason in
progress, the longshot's board). A title's words cannot tell "Season Series Winner"
from a champion's board. So the total is kept as the plain account of each row
(`explain`), and the order moves only what the floors can be sure of.

The match-class scorer (`search_match_class`, ruling 041) still decides between kinds of
match in the dropdown. This order only feeds it rows: it never lifts one class over
another.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TypeVar

from app.utils.cu_entity_search import (
    OPTION_ENTITY_MATCH,
    OPTION_WORD_MATCH,
    TITLE_ENTITY_MATCH,
    TITLE_MATCH,
)
from app.utils.live_taste_model import extract_standalone_features
from app.utils.market_label_normalization import rewrite_venue_league_vocabulary
from app.utils.search_instant_page import (
    _LEAGUE_FULL_PHRASES,
    _LEAGUE_SUPERSETS,
    _MATCHUP_CONNECTORS,
    _SCOPE_QUALIFIERS,
    _SEARCH_SCAFFOLDING,
    _is_template_fragment,
)

T = TypeVar("T")

WEIGHT_ENTITY = 40.0
WEIGHT_FLAGSHIP = 30.0
WEIGHT_MARKET = 20.0
WEIGHT_TEMPORAL = 10.0

#: For a row the page already held: the registry ties something to its title, and it could
#: not be asked whether the search names that thing (no time left, or the read was cut
#: off). Such a row is not sunk for its letters and is not lifted either.
UNREAD_TITLE_TIE = "title_tie_unread"

#: How many rows one answer may hand in: the 20-row window and the 10 tied rows read past it.
POOL = 30

UPCOMING = timedelta(days=7)
THIS_SEASON = timedelta(days=370)
#: A market people trade. Below it a row is neither lifted nor sunk for its volume.
ACTIVE_VOLUME = 100_000.0
#: `extract_standalone_features` gives 0.42 to a title with no household name in it.
HOUSEHOLD = 0.72

_WORD = re.compile(r"[a-z0-9]+")
#: A month and a day. The month is a whole month: "Marlow 25" and "Decker 10" are names.
_ONE_DAY = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+\d{1,2}\b",
    re.I,
)
_MONTHS = frozenset(
    "jan january feb february mar march apr april may jun june jul july aug august "
    "sep sept september oct october nov november dec december".split()
)
#: The main board of a competition or an award, or the game itself, as venues title them.
_FLAGSHIP = re.compile(
    r"\b(?:champions?|championship|winner|to win|who will win|"
    r"best picture|best actor|best actress|best director|album of the year|"
    r"song of the year|record of the year|most valuable player|mvp|heisman|"
    r"presidential election|next president|nominee|fed decision|rate decision)\b",
    re.I,
)
#: A market beside the main one: a ceremony, a broadcast, a mention, a betting line.
#: Each is what a reader asks for by name ("super bowl halftime") or not at all.
_SIDE = re.compile(
    r"\b(?:halftime|anthem|coin toss|gatorade|attendance|commercials?|ads|broadcast|"
    r"ratings|viewers|viewership|announcers?|speech|speeches|wears?|outfit|kiss|"
    r"first (?:song|score|scorer|touchdown|goal|pitch)|mentions?|mentioned|says?|said|tweets?|"
    r"margin of victory|winning margin|exact score|total (?:points|goals|runs)|"
    r"top (?:5|10|20|five|ten|twenty)|make the cut|miss the cut|round \d leader|"
    r"over/under|o/u|spread|handicap|parlay)\b",
    re.I,
)
#: One player's line: a number and a stat. The stat is what a search may ask for by name.
_STAT_LINE = re.compile(
    r"\b\d{1,3}(?:\.\d)?\+?\s*(goals?|assists?|shutouts?|saves?|points?|rebounds?|yards?|"
    r"touchdowns?|strikeouts?|home runs?|hits?|wins?|blocks?|steals?|shots?|birdies|aces)\b",
    re.I,
)


@dataclass(frozen=True)
class Row:
    """What the order may know about one market row. Plain values, read by the caller."""

    title: str
    #: How `cu_entity_search` matched it, for a row that read found. None for a row the
    #: words found: its title is then read against the words.
    entity_match: str | None = None
    #: The page's own verdict that the title is about the search, which also knows the
    #: other wordings of a league or a competition. None when the caller has none.
    name_match: bool | None = None
    market_tier: int | None = None
    volume: float | None = None
    #: Venues that list this market.
    sources: int = 1
    #: The card can state a price. A row that cannot (no price, or only empty books)
    #: is a tail, whatever else it is.
    priced: bool = True
    #: Its game or ceremony is going on now.
    live: bool = False
    #: When it starts or settles, whichever the caller holds. None when it says neither.
    when: datetime | None = None
    ticker: str = ""
    category: str = ""


@dataclass(frozen=True)
class Salience:
    """One row's score, with each part and the reason for it."""

    entity: float
    flagship: float
    market: float
    temporal: float
    reasons: tuple[str, ...] = ()

    @property
    def total(self) -> float:
        return round(
            WEIGHT_ENTITY * self.entity
            + WEIGHT_FLAGSHIP * self.flagship
            + WEIGHT_MARKET * self.market
            + WEIGHT_TEMPORAL * self.temporal,
            2,
        )

    @property
    def sunk(self) -> bool:
        """Any one part at zero: not the thing typed, a side market, no price, or over."""
        return 0.0 in (self.entity, self.flagship, self.market, self.temporal)


def words(text: str) -> tuple[str, ...]:
    """The whole words of ``text``, lower-cased. "WNBA" is one word and is not "nba"."""
    return tuple(_WORD.findall((text or "").lower()))


def asked(query: str) -> tuple[str, ...]:
    """The words of a search that say what it is about, without "who will" and "odds"."""
    typed = words(query)
    kept = tuple(
        w
        for w in typed
        if w not in _SEARCH_SCAFFOLDING
        and w not in _MATCHUP_CONNECTORS
        and not (len(w) == 1 and w.isalpha())
    )
    return kept or typed


def holds(title_words: Sequence[str], word: str) -> bool:
    """A title word is ``word`` or begins with it: "yank" is held by "Yankees".

    Never the other way round and never the inside of a word: "nba" is not held by
    "WNBA", "ford" is not held by "Stafford".
    """
    return any(other.startswith(word) for other in title_words)


def names_by_letters(query: str, title: str) -> bool:
    """Every word typed is held by the title's own words. Then no tie can add to it."""
    query_words = asked(query)
    # A venue's word for a league ("Pro Football") is read as the league's own.
    title_words = (*words(title), *words(rewrite_venue_league_vocabulary(title)))
    return bool(query_words) and all(holds(title_words, w) for w in query_words)


def _other_league(query_words: Sequence[str], title: str, ticker: str) -> bool:
    """The search names a league and the title is its cousin's: "nba" and a WNBA board."""
    low = title.lower()
    title_words = words(title)
    for league, cousins in _LEAGUE_SUPERSETS.items():
        if league not in query_words:
            continue
        for cousin in cousins:
            if cousin in query_words:
                continue
            if (
                cousin in title_words
                or ticker.lower().startswith(f"kx{cousin}")
                or any(phrase in low for phrase in _LEAGUE_FULL_PHRASES.get(cousin, ()))
            ):
                return True
    return False


def _entity(query_words: Sequence[str], row: Row) -> tuple[float, str]:
    if _other_league(query_words, row.title, row.ticker):
        return 0.0, "another league"
    if not query_words:
        return 0.5, "nothing typed"
    # A venue's word for a league ("Pro Football") is read as the league's own.
    title_words = (*words(row.title), *words(rewrite_venue_league_vocabulary(row.title)))
    low = row.title.lower()
    if all(holds(title_words, w) for w in query_words):
        return 1.0, "the title holds every word"
    # What the tie read found is asked BEFORE the words are read for a false friend. A
    # registry name can be the tail of a longer word of the same title (an alias "ers" and
    # "Rovers"): the tie is the evidence then, and the letters are a coincidence.
    if row.entity_match in (TITLE_MATCH, TITLE_ENTITY_MATCH):
        return 1.0, "the title names it"
    if row.entity_match == UNREAD_TITLE_TIE:
        return 0.5, "a title tie that could not be read"
    if row.entity_match in (OPTION_ENTITY_MATCH, OPTION_WORD_MATCH):
        # The tie read says only an option names it: the page's looser verdict does not lift it.
        return 0.5, "an option names it"
    inside = [w for w in query_words if not holds(title_words, w) and w in low]
    if inside:
        # No tie, and a typed word found only inside another word: "nba" in "WNBA".
        return (0.0 if len(inside) == len(query_words) else 0.5), "a word only inside another"
    if row.name_match:
        return 1.0, "the title names it another way"
    return 0.5, "the title does not hold every word"


def _flagship(query: str, query_words: Sequence[str], row: Row, features: dict) -> tuple[float, str]:
    low = row.title.lower()
    side = [w for found in _SIDE.finditer(low) for w in words(found.group(0))]
    stats = [w for found in _STAT_LINE.finditer(low) for w in words(found.group(1))]
    day = _ONE_DAY.search(low)
    one_day = day is not None and not any(
        w in _MONTHS and w[:3] == day.group(1).lower()[:3] for w in query_words
    )
    if (
        side
        or stats
        or one_day
        or features["earnings_mention_drag"]
        or features["sub_craft_drag"]
        or _is_template_fragment(row.title)
    ):
        # Asked for by name: "super bowl halftime" wants the halftime markets.
        if any(holds([w], typed) for w in (*side, *stats) for typed in query_words):
            return 0.75, "the side market asked for"
        return 0.0, "a side market"
    if row.market_tier == 1 or _FLAGSHIP.search(low):
        return 1.0, "the main board"
    typed = " ".join(words(query))
    if any(scope not in typed and re.search(rf"\b{re.escape(scope)}\b", low) for scope in _SCOPE_QUALIFIERS):
        # A conference, a division, the preseason: less than the board, and still a board.
        return 0.25, "a slice nobody asked for"
    return 0.5, "a board"


def _market(row: Row, features: dict) -> tuple[float, str]:
    if not row.priced:
        return 0.0, "no price to show"
    level = 0.5
    reasons = []
    if features["familiarity"] >= HOUSEHOLD:
        level += 0.25
        reasons.append("a household name")
    if row.market_tier == 1 or row.sources >= 2 or (row.volume or 0) >= ACTIVE_VOLUME:
        level += 0.25
        reasons.append("an active market")
    return level, " and ".join(reasons) or "an ordinary market"


def _temporal(row: Row, now: datetime) -> tuple[float, str]:
    if row.live:
        return 1.0, "live now"
    if row.when is None:
        return 0.5, "no date"
    when = row.when if row.when.tzinfo else row.when.replace(tzinfo=timezone.utc)
    left = when - now
    if left < timedelta(0):
        return 0.0, "over"
    if left <= UPCOMING:
        return 0.75, "within a week"
    if left <= THIS_SEASON:
        return 0.5, "this season"
    return 0.25, "far off"


def score(query: str, row: Row, *, now: datetime) -> Salience:
    """The four parts for one row. The same inputs always give the same score."""
    query_words = asked(query)
    features = extract_standalone_features(row.title, row.category)
    entity, why_entity = _entity(query_words, row)
    flagship, why_flagship = _flagship(query, query_words, row, features)
    market, why_market = _market(row, features)
    temporal, why_temporal = _temporal(row, now)
    return Salience(entity, flagship, market, temporal, (why_entity, why_flagship, why_market, why_temporal))


def rerank(
    query: str,
    rows: Sequence[T],
    facts: Callable[[T], Row],
    *,
    now: datetime,
    floor: int = 0,
) -> list[T]:
    """``rows`` with each sunk row under the proper rows it stood over. See the module note.

    The first ``floor`` stay where they are; none is dropped or added. ``facts`` reads one
    row's plain values. If it fails for a row, that row is neither sunk nor passed over
    anything: one bad row never empties a page.
    """
    floor = max(0, min(floor, len(rows)))
    head, rest = list(rows[:floor]), list(rows[floor:])
    if len(rest) < 2:
        return list(rows)

    def read(row: T) -> tuple[bool, float]:
        """(sunk, how well it names the search). A row that cannot be read passes nothing."""
        try:
            s = score(query, facts(row), now=now)
        except Exception:  # noqa: BLE001 - one bad row keeps its place (gotcha 42)
            return False, -1.0
        return s.sunk, s.entity

    out: list[tuple[T, bool, float]] = []
    for row in rest:
        sunk, entity = read(row)
        at = len(out)
        if not sunk:
            # Up past the sunk rows just above that name the search no better.
            while at > 0 and out[at - 1][1] and out[at - 1][2] <= entity:
                at -= 1
        out.insert(at, (row, sunk, entity))
    return [*head, *(row for row, _sunk, _entity in out)]


def explain(query: str, rows: Iterable[Row], *, now: datetime) -> list[dict]:
    """Each row's score and reasons, in the order given: for tests and for a review."""
    out = []
    for row in rows:
        s = score(query, row, now=now)
        out.append(
            {
                "title": row.title,
                "total": s.total,
                "entity": s.entity,
                "flagship": s.flagship,
                "market": s.market,
                "temporal": s.temporal,
                "sunk": s.sunk,
                "reasons": list(s.reasons),
            }
        )
    return out
