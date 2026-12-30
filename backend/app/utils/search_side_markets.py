"""The Super Bowl's ad and halftime markets, as the venues title them (#14073).

A fan types "super bowl ads", "super bowl commercials" or "super bowl halftime". On the
catalog copy each of those found nothing, because no title holds the typed words
together:

    ads       Polymarket  "Will <brand> run an Ad during Super Bowl LXI?"
                          "Which companies will run ads during the 2027 Big Game?"
                          "Who will appear in a 2027 Big Game commercial?"
              Kalshi      "Which brands will advertise during the Big Game?"
    halftime  Kalshi      "Pro Football Championship Halftime Show: Performers"
              Polymarket  "Who will be in the 2027 Big Game halftime show?"

The venues name the game three ways ("Super Bowl", "Big Game", "Pro Football
Championship") and the ad four ("Ad", "ads", "advertise", "commercial"). This module is
the table that says so, and two rules about it. It reads no database.

* ``ad`` and ``ads`` are asked for as whole words. Every other alias word is matched
  anywhere in a title, and "ad" is inside "Bad", "Lady" and "Leader".
* The FIRST wording of each entry titles the board of the whole question ("Which brands
  will advertise during the Big Game?", "... Halftime Show: Performers"). The others
  title its yes-or-no slices, dozens of them. The board leads and the slices follow in
  their ordinary order: on the copy 41 halftime slices stood ahead of the one board,
  which never reached the page.

Only these side markets. The bare name "super bowl" is not here on purpose: it has its
own rule, the champion's board first (``search_winner_first.MARQUEE_CHAMPIONSHIPS``).
"""

from __future__ import annotations

import re
from collections.abc import Callable

SUPER_BOWL_AD_WORDINGS: tuple[tuple[str, ...], ...] = (
    ("big", "game", "advertise"),
    ("super", "bowl", "ad"),
    ("big", "game", "ads"),
    ("big", "game", "commercial"),
)
SUPER_BOWL_HALFTIME_WORDINGS: tuple[tuple[str, ...], ...] = (
    ("pro", "football", "championship", "halftime"),
    ("big", "game", "halftime"),
)

#: What a fan types -> the venues' wordings, the board's own first. The same shape as
#: the route's phrase table, which holds these entries (``_QUERY_PHRASE_ALIASES``).
SIDE_MARKET_ALIASES: dict[tuple[str, ...], tuple[tuple[str, ...], ...]] = {
    ("super", "bowl", "ads"): SUPER_BOWL_AD_WORDINGS,
    ("super", "bowl", "ad"): SUPER_BOWL_AD_WORDINGS,
    ("super", "bowl", "commercial"): SUPER_BOWL_AD_WORDINGS,
    ("super", "bowl", "commercials"): SUPER_BOWL_AD_WORDINGS,
    ("superbowl", "ads"): SUPER_BOWL_AD_WORDINGS,
    ("superbowl", "ad"): SUPER_BOWL_AD_WORDINGS,
    ("superbowl", "commercial"): SUPER_BOWL_AD_WORDINGS,
    ("superbowl", "commercials"): SUPER_BOWL_AD_WORDINGS,
    ("super", "bowl", "halftime"): SUPER_BOWL_HALFTIME_WORDINGS,
    ("superbowl", "halftime"): SUPER_BOWL_HALFTIME_WORDINGS,
}

#: Alias words that are a whole word of a title or nothing.
WHOLE_WORD_TERMS: frozenset[str] = frozenset({"ad", "ads"})


def lead_wordings(terms: list[str]) -> list[list[str]]:
    """The board's wording for each side-market phrase the search holds, with the rest
    of the search's words kept ("super bowl halftime show" keeps "show"). [] for every
    other search."""
    lowered = [term.lower() for term in terms]
    leads: list[list[str]] = []
    for alias, wordings in SIDE_MARKET_ALIASES.items():
        width = len(alias)
        for start in range(len(lowered) - width + 1):
            if tuple(lowered[start : start + width]) != alias:
                continue
            lead = lowered[:start] + list(wordings[0]) + lowered[start + width :]
            if lead not in leads:
                leads.append(lead)
            break
    return leads


def holds_word(title: str, word: str) -> bool:
    """The word is in the title, the way the statement asks for it: a whole word for
    ``WHOLE_WORD_TERMS``, anywhere for the rest."""
    title, word = title.lower(), word.lower()
    if word not in WHOLE_WORD_TERMS:
        return word in title
    return re.search(rf"(^|[^a-z0-9]){re.escape(word)}([^a-z0-9]|$)", title) is not None


def holds_wording(title: str | None, wording: list[str]) -> bool:
    """Every word of the wording is in the title."""
    return (
        bool(title)
        and bool(wording)
        and all(holds_word(title, word) for word in wording)
    )


def lead_rows_first(
    rows: list[dict],
    wordings: list[list[str]],
    *,
    is_market: Callable[[dict], bool],
    title_of: Callable[[dict], str | None],
) -> list[dict]:
    """A list of mixed rows (teams, games, markets) with the board of the whole question
    first AMONG ITS MARKET ROWS. A stable partition of the market rows only: every other
    row keeps its place and the market rows keep theirs among themselves. The same list
    when no row is such a board or it already leads."""
    places = [at for at, row in enumerate(rows) if is_market(row)]
    if len(places) < 2 or not wordings:
        return rows
    leading = [
        at
        for at in places
        if any(holds_wording(title_of(rows[at]), wording) for wording in wordings)
    ]
    order = leading + [at for at in places if at not in set(leading)]
    if not leading or order == places:
        return rows
    out = list(rows)
    for place, source in zip(places, order):
        out[place] = rows[source]
    return out
