"""A search that asks who wins is answered first by the market that says who wins (#14073).

"who will win the super bowl" used to open with a page of "Will <brand> run an ad during
the Super Bowl?" markets: each holds both typed words and trades heavily, while the board
that answers the search is titled "2027 Pro Football Champion" and holds neither word.

Two rules, both pure and both about a market's TITLE:

* the search asks who wins when it says "winner" or "champion" or asks "who will win",
  or when it is nothing but the name of a championship everyone means the winner of
  ("super bowl", "the masters": ``MARQUEE_CHAMPIONSHIPS``);
* a title is a winner board when it ends by naming the winner ("... Champion",
  "... Winner", with at most an edition after it) or opens by asking for one ("Who will
  win ...", "Winner of ...").

Among the winner boards a search reaches, the one with the fewest words beyond the event's
own leads: "Super Bowl LXI Winner", not "Super Bowl LXI Coin Toss Winner". Boards that tie
for fewest all lead. Every other market, the narrower winner boards included, stays where
the ordinary order put it, and when even the best board has more than
``MOST_OTHER_WORDS`` such words nothing leads. Which titles a search reaches is not
decided here.

One board is not counted by its words (#16893). Where a review has named one market the
event's own board ("NFL Super Bowl Winner", the board every venue's price of the title is
blended on), that board has nothing beyond the event in its title, whatever league word
the title carries. Counted by its words it has one ("NFL"): a venue's own copy of the
same question ("2027 Pro Football Champion") was listed ahead of it, and where no such
copy was in reach it tied with every board one word narrower ("... NFC Champion", "...
MVP Winner") and the order they happened to come in decided which led. The caller says
which board that is (``review_leads``); nothing here knows a market's number.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

#: The words a winner question spends on asking. They are not part of the event's name,
#: so they are set aside before a title is tested for the event.
WINNER_WORDS: frozenset[str] = frozenset(
    {"win", "wins", "winner", "winners", "champion", "champ", "champs"}
)
#: What makes a search one about the winner: "<event> winner", "<event> champion", or a
#: question that asks who wins. Narrow on purpose. "champions" alone is the Champions
#: League, "wins" alone is a win total, "winning" is a winning division, and "will the
#: Gulls win the title" asks about one team, which has its own cards.
_ASKS_WHO_WINS = re.compile(
    r"\b(winners?|champion|champs?"
    r"|who(\s+will|\s+would|\s+is\s+going\s+to|'?s\s+going\s+to)?\s+wins?"
    r"|(will|to|gonna)\s+win)\b",
    re.IGNORECASE,
)
#: When the best board a search reaches still has more title words than this beyond the
#: event and the edition, it is about something narrower (a coin toss, a first half) and
#: nothing is led with. One word is a board of the event itself said more fully ("Men's
#: ... Champion", "English Premier League Champion").
MOST_OTHER_WORDS = 1

#: The champion's board of an event whose own name is in OTHER titles. Kalshi titles the
#: boards "2027 Pro Football Champion", "2027 Pro Baseball Champion" and "2027 Pro
#: Hockey Champion"; none holds the event's name, while dozens of side markets do ("Will
#: <brand> run an Ad during the Super Bowl?"). Search's own phrase table leaves these out
#: and is not changed here: these wordings are read only to find the winner board (for a
#: winner question, and for the name alone) and for a search that also names a team.
CHAMPION_BOARD_WORDINGS: dict[tuple[str, ...], tuple[tuple[str, ...], ...]] = {
    ("super", "bowl"): (("pro", "football", "champion"),),
    ("world", "series"): (("pro", "baseball", "champion"),),
    ("stanley", "cup"): (("pro", "hockey", "champion"),),
}

#: Championships whose name alone is a search for the winner (ruled 2026-12-27). "super
#: bowl" used to open with the same page of ad and attendance markets that "who will win
#: the super bowl" did. The whole search has to be the name, a leading "the" aside:
#: "super bowl ads" asks about the ads and "super bowl lxi" about one game. A short list
#: on purpose. Each entry is a name people type for the champion and for nothing else.
MARQUEE_CHAMPIONSHIPS: frozenset[tuple[str, ...]] = frozenset(
    {
        ("super", "bowl"),
        ("superbowl",),
        ("world", "series"),
        ("stanley", "cup"),
        ("nba", "finals"),
        ("march", "madness"),
        ("masters",),
    }
)
#: Words a search may put in front of such a name without asking for anything else.
_ARTICLES = frozenset({"the"})

_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?")
#: Ends by naming the winner, with at most an edition after it: "2027 Pro Football
#: Champion", "The Open Winner?", "Ligue 1 Champion (2026-27)".
_ENDS_WITH_THE_WINNER = r"(champions?|winners?)[\s\d/()–-]*\??\s*$"
#: Opens by asking for one: "Who will win the 2027 Masters?", "Winner of the Ryder Cup".
_OPENS_BY_ASKING = r"^\s*(who\s+(will\s+)?wins?|winner\s+of)"
_WINNER_BOARD = re.compile(
    rf"(\b{_ENDS_WITH_THE_WINNER})|({_OPENS_BY_ASKING}\b)", re.IGNORECASE
)
#: The same two rules for PostgreSQL's ``~*``, where a word edge is ``\m`` and ``\M``.
WINNER_BOARD_SQL = rf"(\m{_ENDS_WITH_THE_WINNER})|({_OPENS_BY_ASKING}\M)"
#: An edition, not a word about the market: a year, a season, a Roman numeral.
_EDITION = re.compile(r"^(\d+|[ivxlc]+)$")
#: Words a title spends on asking, not on what it asks about.
_FILLER = frozenset({"who", "will", "the", "of", "a", "an", "to", "in", "for"})


def words_of(text: str | None) -> list[str]:
    return _WORD.findall((text or "").lower())


def asks_who_wins(query: str | None) -> bool:
    """The search asks for a winner: "<event> winner", "<event> champion", "who will win
    <event>"."""
    return bool(query) and _ASKS_WHO_WINS.search(query) is not None


def names_a_marquee_championship(query: str | None) -> bool:
    """The search is the name of a marquee championship and nothing more."""
    named = tuple(word for word in words_of(query) if word not in _ARTICLES)
    return named in MARQUEE_CHAMPIONSHIPS


def asks_for_the_winner(query: str | None) -> bool:
    """The search is answered first by the board that says who wins: it asks who wins,
    or it is the bare name of a marquee championship."""
    return asks_who_wins(query) or names_a_marquee_championship(query)


def is_winner_board(title: str | None) -> bool:
    """The title ends by naming the winner or opens by asking who wins."""
    return bool(title) and _WINNER_BOARD.search(title) is not None


Wording = list[tuple[str, str | None]]


def _spellings(wording: Wording) -> list[list[set[str]]]:
    """For each word of a wording, the ways a title may hold it: the word itself, or its
    other spelling ("super" or "süper"). Each way is the set of words it is made of."""
    return [
        [held for held in (set(words_of(term)), set(words_of(other))) if held]
        for term, other in wording
    ]


def names_every_word(title: str | None, wording: Wording) -> bool:
    """Every word of the wording, in one of its spellings, is a whole word of the title."""
    held = set(words_of(title))
    spellings = _spellings(wording)
    return bool(spellings) and all(
        any(way <= held for way in ways) for ways in spellings
    )


def other_words(title: str | None, wording: Wording) -> int:
    """How many of the title's words are about something beyond the event: not one of
    the event's words, not a winner word, not an edition, not filler."""
    known = {word for ways in _spellings(wording) for way in ways for word in way}
    return sum(
        1
        for word in words_of(title)
        if word not in known
        and word not in WINNER_WORDS
        and word not in _FILLER
        and not _EDITION.match(word)
    )


def phrase_alternatives(
    words: list[str], *tables: dict[tuple[str, ...], tuple[tuple[str, ...], ...]]
) -> list[list[str]]:
    """The words with each phrase a table knows replaced by its other wordings, the rest
    of the words kept. [] when no table holds a phrase of them. The route's
    ``_phrase_alias_alternatives``, over any tables."""
    lowered = [word.lower() for word in words]
    found: list[list[str]] = []
    for table in tables:
        for phrase, others in table.items():
            width = len(phrase)
            for start in range(len(lowered) - width + 1):
                if tuple(lowered[start : start + width]) != phrase:
                    continue
                for other in others:
                    one = words[:start] + list(other) + words[start + width :]
                    if [w.lower() for w in one] != lowered and one not in found:
                        found.append(one)
                break
    return found


def event_wordings(
    expanded: Iterable[tuple[str, str | None]],
    query: str | None,
    *,
    synonyms: dict[str, str],
    other_wordings: Callable[[list[str]], list[list[str]]],
) -> list[Wording]:
    """The ways the event of a winner question can be worded, or [] when the search does
    not ask for the winner (:func:`asks_for_the_winner`).

    ``expanded`` are the search's words, each with its other spelling. The winner words
    are set aside ("super bowl winner" is about the Super Bowl), and so is the article
    of a bare marquee name ("the masters" is the Masters). The event's own words
    come first, as typed: the champion/winner synonym is dropped, or "champions league
    winner" would be every "... League ... Winner". Then any other wording of a nickname
    (``other_wordings``, the caller's phrase table): "pro football champion". A nickname
    typed as one word ("superbowl") is looked up by the words ``synonyms`` gives for it.
    """
    if not asks_for_the_winner(query):
        return []
    aside = WINNER_WORDS if asks_who_wins(query) else WINNER_WORDS | _ARTICLES
    event: Wording = [
        (term, None if other in ("winner", "champion") else other or None)
        for term, other in expanded
        if term.lower() not in aside
    ]
    if not event:
        return []
    plain: list[str] = []
    for term, other in event:
        spelled = other if other and other == synonyms.get(term.lower()) else term
        plain.extend(spelled.split())
    return [event, *[[(word, None) for word in one] for one in other_wordings(plain)]]


def fewest_other_words(
    titles: Iterable[str | None],
    wordings: list[Wording],
    names_it: Callable[[str, Wording], bool] = names_every_word,
) -> int | None:
    """For a market with these titles: None unless one title is a winner board and one
    names the event, else the fewest words any such title has beyond the event."""
    held = [title for title in titles if title]
    if not any(is_winner_board(title) for title in held):
        return None
    return min(
        (
            other_words(title, wording)
            for title in held
            for wording in wordings
            if names_it(title, wording)
        ),
        default=None,
    )


def is_the_events_winner_board(
    titles: Iterable[str | None], wordings: list[Wording]
) -> bool:
    """One of the titles is a winner board of the event, with few enough other words."""
    fewest = fewest_other_words(titles, wordings)
    return fewest is not None and fewest <= MOST_OTHER_WORDS


def _as_reviewed(fewest: int, board, review_leads: Callable | None) -> int:
    """The count of a candidate board: none when a review named it the event's own."""
    return 0 if review_leads is not None and review_leads(board) else fewest


def as_shown(wordings: list[Wording], rewrite: Callable[[str], str]) -> list[Wording]:
    """The wordings, then each other wording of a nickname as a reader is shown it.

    A served title is the reader's ("2030 NFL Champion"), not the venue's ("2030 Pro
    Football Champion"). ``rewrite`` is the same rewrite the titles went through.
    """
    shown = [
        [(word, None) for word in rewrite(" ".join(term for term, _ in one)).split()]
        for one in wordings[1:]
    ]
    return [*wordings, *shown]


def winner_rows_first(
    rows: list[dict],
    wordings: list[Wording],
    *,
    is_market: Callable[[dict], bool],
    title_of: Callable[[dict], str | None],
    is_decided: Callable[[dict], bool],
    review_leads: Callable[[dict], bool] | None = None,
) -> list[dict]:
    """A list of mixed rows (teams, games, markets) with the event's winner board first
    AMONG ITS MARKET ROWS. A stable partition of the market rows only: every other row
    keeps its place, the market rows keep theirs among themselves, and only the
    undecided boards with the fewest words beyond the event move to the first market
    places. The same list when nothing moves. ``review_leads``: see the module."""
    places = [at for at, row in enumerate(rows) if is_market(row)]
    if len(places) < 2 or not wordings:
        return rows
    counted = {}
    for at in places:
        if is_decided(rows[at]):
            continue
        fewest = fewest_other_words([title_of(rows[at])], wordings)
        if fewest is not None:
            counted[at] = _as_reviewed(fewest, rows[at], review_leads)
    best = min(counted.values(), default=None)
    if best is None or best > MOST_OTHER_WORDS:
        return rows
    leading = [at for at in places if counted.get(at) == best]
    order = leading + [at for at in places if at not in set(leading)]
    if order == places:
        return rows
    out = list(rows)
    for place, source in zip(places, order):
        out[place] = rows[source]
    return out


def winner_boards_first(
    markets: list,
    *,
    titles_of: Callable[[object], Iterable[str | None]],
    wordings: list[Wording],
    names_it: Callable[[str, Wording], bool],
    is_decided: Callable[[object], bool],
    review_leads: Callable[[object], bool] | None = None,
) -> list:
    """``markets`` with the searched event's own winner board first.

    ``wordings`` are the ways the event can be worded (the typed words, then any other
    wording of a nickname); ``names_it(title, wording)`` is the caller's own test that a
    title holds a wording. A board is a candidate when one of its titles is a winner
    board, one names the event, and it is still undecided. The candidates with the
    fewest words beyond the event lead, in the order they came, when that count is at
    most ``MOST_OTHER_WORDS``. Every other market keeps its place after them. The same
    list comes back when nothing leads.

    ``review_leads(market)`` says a review named this market the event's own board. Such
    a board, when it is a candidate, has no word beyond the event (see the module).
    """
    if len(markets) < 2 or not wordings:
        return markets
    counted: dict[int, int] = {}
    for index, market in enumerate(markets):
        if is_decided(market):
            continue
        fewest = fewest_other_words(titles_of(market), wordings, names_it)
        if fewest is not None:
            counted[index] = _as_reviewed(fewest, market, review_leads)
    best = min(counted.values(), default=None)
    if best is None or best > MOST_OTHER_WORDS:
        return markets
    leading = [index for index, count in counted.items() if count == best]
    if leading == list(range(len(leading))):
        return markets
    return [markets[index] for index in leading] + [
        market for index, market in enumerate(markets) if index not in set(leading)
    ]
