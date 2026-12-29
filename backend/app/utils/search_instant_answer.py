"""The instant answer of a results page: the searched thing's own numbers, first (#14073).

"stanford march madness" names a thing and what about it. The page under it answers
card by card: each board the search reached states Stanford's number on its own card
(``matched_outcome``, see ``search_matched_outcome``). This module sets the first few
of those numbers side by side, above the cards, so the answer is read before anything
is scrolled.

It is assembled from the cards the page already holds. It reads no database, waits on
nothing and calls no model; it cannot find a market or a number the page does not show.

THE FIELD, on ``GET /api/events/search``. Absent when there is no instant answer::

    "instant_answer": {
        "label": "Stanford",          # the option, as the cards print it
        "entity_id": 77,              # the registry's thing it was matched through, or null
        "rows": [                     # 2 to 4, in the page's own order
            {
                "market_id": 9459614, # the card it was read off: link to that market
                "outcome_id": 23054,  # the option's row on that card
                "label": "Men's 2027 College Basketball Champion",  # that card's title
                "probability": 0.0135 # the number that row prints, 0 to 1
            }
        ]
    }

A PROBABILITY AND NOTHING ELSE: no price in a betting format is carried.

A ROW is a futures card of the page, in ``futures`` order. Every row's card is open,
prints current prices, and has a title that answers at least one word of the search, as
typed or as a competition's nickname ("march madness" by *College Basketball*). That is
what makes the search one about a thing AND what about it. A bare name ("stanford") has
no instant answer: its page is already that thing's markets, and a strip of a few of
them chosen by nothing the reader typed would answer a question not asked.

There are two kinds of row:

* A BOARD that leads with the option the search names, with a number it may print that
  the venue has not graded. The row's number is that option's. These rows say which
  option the answer is about. The option leads the card in one of two ways, and both
  count: the card moved it to the head and marked it (``top_outcomes[0].query_match``),
  or it already leads on price. A card leaves a natural leader unmarked, and its
  ``matched_outcome`` null, because the card needs no change; so for those the route
  asks the card's own rule which option the search names and hands the answer in
  (``leads``). A favourite the search does not name is no row.
* A YES-OR-NO MARKET about that option: exactly a "Yes" and a "No", and a title that
  names the option ("Will Stanford make the NCAA Tournament?"). The row's number is
  the "Yes". Its title has to answer a word of the search other than the option's own
  name. It is only ever added to an answer a board began.

  NAMES THE OPTION means the option ITSELF, not another thing whose name holds its
  name. "Will Michigan State make the tournament?" holds every word of "Michigan" and
  is about another school; its Yes under Michigan's name would be a wrong number. So
  the option's words have to stand together in the title, and the run must not be part
  of a longer name. A name is taken to run on when the word beside it is capitalised
  ("Marlow State", "North Marlow", "Marlow (W)") unless that word stands across the
  end of a clause, is a plain opener or verb ("Will", "The", "Win"), or is a word the
  reader typed ("Marlow Final Four" for `marlow final four`); and when one written
  word holds more than the name ("Marlow-Reed"). And it runs on, whatever the title's
  case, when any card of the page lists an option by that longer name. Every test
  leans the same way: a title that cannot be told to be about the option adds no row.
  What that costs is known: a title that follows the name with a capitalised word
  that is not part of it and that the reader did not type ("Marlow Mustangs to win",
  "Marlow NCAA Tournament bid" for `marlow march madness`) adds no row either.

THERE IS AN INSTANT ANSWER when the first page, unfiltered, has at least
``FEWEST_ROWS`` rows, one of them a board, and every board names the same option (by
the registry's thing when it is known, else by the printed name). Two boards that lead
with different options are two answers, so there is none. At most ``MOST_ROWS`` rows
are served, one per title.

A client prints the rows as served and links each to its market. Where it patches a
card's numbers from a live price stream, the row for ``outcome_id`` on the card for
``market_id`` is the number to print, and ``probability`` here is the fallback.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.services.entity_registry import normalize_alias
from app.utils.futures_liveness import leg_is_graded
from app.utils.search_matched_outcome import _starts_a_word, topic_word_places

FEWEST_ROWS = 2
MOST_ROWS = 4

#: Words a title capitalises that are no part of a name: what opens a question or joins
#: its parts, and the verbs a title in Title Case puts after a name ("Marlow To Win").
_NOT_A_NAME = frozenset(
    "will can could does do did is are was has have should would may might who what "
    "which when where how if the a an and or of in at to for on by vs v "
    "make makes win wins reach reaches advance advances qualify qualifies be finish "
    "finishes get gets earn earns play plays go goes lose loses beat beats defeat "
    "defeats clinch clinches appear appears remain remains become becomes".split()
)
#: A clause ends at one of these: the word after it is capitalised by grammar.
_CLAUSE_ENDS = (":", "?", "!", ".", ";", ",", "\u2014", "\u2013", "-")


def _runs_on(token: str | None, typed: set[str]) -> bool:
    """Is this word, beside the option's name in a title, part of a longer name?

    A capitalised word that is not a plain opener or verb and not a word the reader
    typed. "Will" before the name and "make" after it are not; "State" after it is.
    """
    if not token:
        return False
    bare = token.lstrip("([{\"'\u201c\u2018")
    if not bare[:1].isupper():
        return False
    words = normalize_alias(bare).split()
    if not words or set(words) <= typed:
        return False
    return not (len(words) == 1 and words[0] in _NOT_A_NAME)


def _names_it_alone(
    title: str,
    option: tuple[str, ...],
    typed: set[str],
    longer_names: Sequence[frozenset[str]],
) -> bool:
    """Does the title name the option itself, and not a longer name that holds it?"""
    raw = title.split()
    flat = [
        (word, at)
        for at, token in enumerate(raw)
        for word in normalize_alias(token).split()
    ]
    words = [word for word, _at in flat]
    if any(other <= set(words) for other in longer_names):
        return False
    for start in range(len(words) - len(option) + 1):
        end = start + len(option)
        if tuple(words[start:end]) != option:
            continue
        first, last = flat[start][1], flat[end - 1][1]
        # One written word that holds more than the name ("Marlow-Reed") is a longer
        # name. A possessive is not: "Marlow's" is keyed "marlow s".
        if start and flat[start - 1][1] == first:
            continue
        if end < len(flat) and flat[end][1] == last and flat[end][0] != "s":
            continue
        before = raw[first - 1] if first else None
        after = raw[last + 1] if last + 1 < len(raw) else None
        # Across the end of a clause a capital is grammar's, not a name's.
        if before and before.rstrip("\"')]}").endswith(_CLAUSE_ENDS):
            before = None
        if raw[last].rstrip("\"')]}").endswith(_CLAUSE_ENDS):
            after = None
        if _runs_on(after, typed) or _runs_on(before, typed):
            continue
        return True
    return False


def _longer_names(
    cards: Sequence[Any], option: tuple[str, ...]
) -> list[frozenset[str]]:
    """The names, on any card of the page, of other options that hold the option's name."""
    own, out = frozenset(option), []
    for card in cards:
        for leg in (card.get("top_outcomes") or []) if isinstance(card, dict) else []:
            name = leg.get("name") if isinstance(leg, dict) else None
            words = (
                frozenset(normalize_alias(name).split())
                if isinstance(name, str)
                else frozenset()
            )
            if own < words and words not in out:
                out.append(words)
    return out


def _title_answers_a_word(title: str | None, words: Sequence[str]) -> bool:
    """One of the search's words is the title's: typed in it, or a nickname it answers."""
    if not title or not words:
        return False
    if topic_word_places(title, words):
        return True
    low = title.lower()
    return any(_starts_a_word(word.lower(), low) for word in words)


def _prints_prices(card: Any) -> bool:
    """An open card with current prices that is not a game's listing."""
    if not isinstance(card, dict) or card.get("status") != "open":
        return False
    return not (card.get("no_recent_probability") or card.get("related_game_listing"))


def _may_print(leg: dict) -> bool:
    """The leg has a number a card may print, and the venue has not graded it."""
    probability = leg.get("probability")
    if isinstance(probability, bool) or not isinstance(probability, (int, float)):
        return False
    if not 0 < probability <= 1:
        return False
    return not leg_is_graded(leg.get("is_winner"), leg.get("resolution_source"))


def _row_of(
    card: Any, words: Sequence[str], leads: Mapping[Any, Any] | None = None
) -> tuple[Any, dict] | None:
    """(what option it names, the row) for a board that qualifies, else None.

    The row at the head of the card is the option the search names in one of two ways:
    the card moved it there and marked it (``query_match``), or it leads on price, the
    card left it unmarked, and the route says the search names it (``leads``).
    """
    if not _prints_prices(card):
        return None
    top = card.get("top_outcomes") or []
    lead = top[0] if top and isinstance(top[0], dict) else None
    if lead is None or not _may_print(lead):
        return None
    said = leads.get(card.get("id")) if leads else None
    led = (
        isinstance(said, Mapping)
        and lead.get("id") is not None
        and said.get("outcome_id") == lead.get("id")
    )
    if lead.get("query_match") is not True and not led:
        return None
    name, title = lead.get("name"), card.get("name")
    if not name or not title or card.get("id") is None or lead.get("id") is None:
        return None
    if not _title_answers_a_word(title, words):
        return None
    matched = card.get("matched_outcome")
    if isinstance(matched, dict):
        entity_id = matched.get("entity_id")
    else:
        entity_id = said.get("entity_id") if led else None
    named = (
        ("entity", entity_id)
        if entity_id is not None
        else ("name", normalize_alias(name))
    )
    return named, {
        "market_id": card["id"],
        "outcome_id": lead["id"],
        "label": title,
        "probability": lead["probability"],
        "_option": name,
        "_entity_id": entity_id,
    }


def _yes_row_of(
    card: Any,
    words: Sequence[str],
    option: tuple[str, ...],
    longer_names: Sequence[frozenset[str]],
) -> dict | None:
    """The row of a yes-or-no market whose title names the option itself, else None."""
    option_words = set(option)
    if not _prints_prices(card):
        return None
    top = [leg for leg in card.get("top_outcomes") or [] if isinstance(leg, dict)]
    by_name = {str(leg.get("name") or "").strip().lower(): leg for leg in top}
    if card.get("outcome_count") not in (None, 2) or set(by_name) != {"yes", "no"}:
        return None
    yes, title = by_name["yes"], card.get("name")
    if (
        not _may_print(yes)
        or not title
        or card.get("id") is None
        or yes.get("id") is None
    ):
        return None
    if not option_words or not option_words <= set(normalize_alias(title).split()):
        return None
    typed = {normalize_alias(word) for word in words} - option_words
    if not _names_it_alone(title, option, typed, longer_names):
        return None
    # The title holds the option's name by the test above. What it has to answer is one
    # of the OTHER words: "Will Marlow win the ACC?" is not about March Madness.
    rest = [word for word in words if normalize_alias(word) not in option_words]
    if not _title_answers_a_word(title, rest):
        return None
    return {
        "market_id": card["id"],
        "outcome_id": yes["id"],
        "label": title,
        "probability": yes["probability"],
    }


def instant_answer(
    cards: Sequence[Any] | None,
    words: Sequence[str],
    leads: Mapping[Any, Any] | None = None,
) -> dict | None:
    """The page's instant answer, or None. See the module's contract. Pure.

    ``leads`` is the route's: market id -> ``{"outcome_id", "entity_id"}`` for a card
    whose leading option the search names though the card did not have to move it.
    """
    cards = list(cards or ())
    boards = {
        at: row for at, card in enumerate(cards) if (row := _row_of(card, words, leads))
    }
    by_name = {normalize_alias(row["_option"]) for _named, row in boards.values()}
    things = {named for named, _row in boards.values() if named[0] == "entity"}
    # One option: one printed name, and no two different things behind it. (With no
    # board at all there is no name, so yes-or-no markets alone begin no answer.)
    if len(by_name) != 1 or len(things) > 1:
        return None
    option = tuple(next(iter(by_name)).split())
    longer_names = _longer_names(cards, option)
    placed = {at: row for at, (_named, row) in boards.items()}
    for at, card in enumerate(cards):
        if at not in placed and (row := _yes_row_of(card, words, option, longer_names)):
            placed[at] = row
    rows, titles = [], set()
    for at in sorted(placed):
        row = placed[at]
        title = row["label"].strip().lower()
        if title in titles:
            continue  # the same market at a second venue
        titles.add(title)
        rows.append(row)
        if len(rows) == MOST_ROWS:
            break
    if len(rows) < FEWEST_ROWS:
        return None
    first = min(boards)
    return {
        "label": boards[first][1]["_option"],
        "entity_id": next(iter(things))[1] if things else None,
        "rows": [
            {key: value for key, value in row.items() if not key.startswith("_")}
            for row in rows
        ],
    }
