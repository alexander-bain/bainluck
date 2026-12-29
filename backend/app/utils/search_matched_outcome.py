"""The option a search names, on the card of a market found through it (#14073).

"stanford march madness" finds *Men's College Basketball Champion*, a board of some
seventy schools. Its card led with the favourite and Stanford was nowhere on it, so
the reader who asked about Stanford had to open the market to learn its number.

Search already had the rule for a plain name (#8842, ``_search_query_matched_leg`` in
``routes/events.py``): the option that names the words the title does not carry leads
the card, marked ``query_match`` with its real place on the board (``matched_rank``).
This module widens what "names the search" means, in two ways, and states the result
once per card as ``matched_outcome``. It reads no database and calls no model.

1. A COMPETITION'S NICKNAME IS ANSWERED BY THE TITLE (:func:`topic_word_places`). No
   option spells "march madness". The title does, in a venue's wording for it
   ("College Basketball", "NCAA Tournament"). Those words of the search are the
   title's to answer, and the option has to name only the rest: "stanford".
2. A NAME THE REGISTRY KNOWS (:func:`option_of_entity`). The search may name a thing
   by a name its option does not spell ("man city" and the option "Manchester City").
   When the registry ties that thing to this market's options
   (``market_metadata -> cu_entity_links -> options``, #13903) and one option is
   printed under one of its names, that option is the one meant.

THE FIELD, on every futures card of ``GET /api/events/search`` (flat ``futures`` and
the rows inside ``futures_families``; the two hold the same objects)::

    "matched_outcome": null
    "matched_outcome": {
        "id": 501,              # the option's id, the same as its row in top_outcomes
        "name": "Stanford",     # as that row prints it
        "probability": 0.0135,  # the number that row prints, 0 to 1
        "rank": 31,             # its place on the board by price, 1 = the leader
        "entity_id": 77         # the registry's thing it was matched through, or null
    }

A PROBABILITY AND NOTHING ELSE. The field carries no price in a betting format: the
row's ``american_odds`` is not copied into it (ruled: probability, not betting).

WHEN IT IS NULL. The search names no option of this market: its title answers every
word typed, or no option does. Or the option it names already leads the board on its
own price, so the card leads with it anyway. Or the market is a ladder of thresholds
("above 3.50%"), whose rungs are never a person or a team. Or the named option has no
price the card may print (#6993): a name beside a dash says nothing. Or the venue has
graded it: its row leads the card with the result (``is_winner``), and a result is not
a number to set beside the leader's.

WHEN IT IS NOT NULL, three things hold, and a client may rely on each:

* The same option is ``top_outcomes[0]``, carrying ``query_match: true`` and
  ``matched_rank`` equal to ``rank`` here. A client that draws only ``top_outcomes``
  already shows it first.
* The rows after it are the board's own, in the board's own order, so
  ``top_outcomes[1]`` is the row the card would otherwise lead with: the favourite
  to print beside it. (A client that wants the highest price among the other rows
  should take it by price: a field row such as "Other" is never served first.)
* ``probability`` is that row's number at the moment of the answer. A client that
  patches ``top_outcomes`` from a live price stream should print the row's number for
  this ``id`` and fall back to this one.

``entity_id`` is set when the registry's names were read for this page and the option
is printed under a name of a thing the search named that is tied to this market's
options. The names are read only when some card on the page needs them: words are left
for an option and no option of that market spells them
(:func:`app.utils.cu_entity_search.named_entities`). So for an option the words alone
found, null says the registry was not asked, not that it does not know the option. It
is always null when that read was cut off at its bound.

The dropdown (``/typeahead``) carries no such field: its rows are name, number and
movement only. It follows the same widened rule for which option leads.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

from app.services.entity_registry import normalize_alias
from app.utils.cu_entity_search import NamedEntity, topic_at
from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY, leg_is_graded
from app.utils.search_instant_page import _SEARCH_TERM_SYNONYMS


def _starts_a_word(word: str, title: str) -> bool:
    """``word``, or the word Search treats as the same, starts a word of ``title``."""
    forms = [word, *filter(None, [_SEARCH_TERM_SYNONYMS.get(word)])]
    return any(re.search(rf"\b{re.escape(form)}", title) for form in forms)


def topic_word_places(title: str | None, words: Sequence[str]) -> set[int]:
    """Which of the search's ``words`` are a competition's nickname the title answers.

    Positions in ``words``. "stanford march madness" against *Men's College Basketball
    Champion* gives ``{1, 2}``: the title holds every word of one of the venue's
    wordings for the phrase. Against *ACC Regular Season Champion* it gives nothing.
    The same table, and the same whole-wording test, as the read that finds such a
    market in the first place (``cu_entity_search._rest_patterns``).
    """
    low = (title or "").lower()
    typed = [word.lower() for word in words]
    places: set[int] = set()
    for at in range(len(typed)):
        found = topic_at(typed, at)
        if found is None:
            continue
        width, wordings = found
        if any(all(_starts_a_word(word, low) for word in wording) for wording in wordings):
            places.update(range(at, at + width))
    return places


def tied_option_entities(market: Any) -> frozenset[int]:
    """The registry's things tied to this market's options (#13903), or none."""
    links = (getattr(market, "market_metadata", None) or {}).get(ENTITY_LINKS_METADATA_KEY)
    options = links.get("options") if isinstance(links, dict) else None
    if not isinstance(options, (list, tuple)):
        return frozenset()
    return frozenset(e for e in options if isinstance(e, int) and not isinstance(e, bool))


def _names_of(*spellings: str | None) -> set[str]:
    return {normalize_alias(spelling) for spelling in spellings if spelling} - {""}


def entity_of_option(
    market: Any, spellings: Iterable[str | None], entities: Sequence[NamedEntity]
) -> int | None:
    """The named thing this option is, if it is tied to the market's options."""
    if not entities:
        return None
    tied = tied_option_entities(market)
    names = _names_of(*spellings)
    for entity in entities:
        if entity.entity_id in tied and names & entity.names:
            return entity.entity_id
    return None


def option_of_entity(
    market: Any,
    legs: Iterable[Any],
    entities: Sequence[NamedEntity],
    *,
    unanswered: Sequence[str] = (),
    reader_name=lambda leg: None,
):
    """The first of ``legs`` printed under a name of a thing the search named.

    ``legs`` in the board's own order, already limited to the ones a card may price.
    ``unanswered`` is the search's words that neither the title nor a nickname's
    wording answers. Each must belong to the name itself: "duke football" names Duke,
    and says the reader did not mean a basketball board.
    """
    if not entities:
        return None
    tied = tied_option_entities(market)
    meant = [
        entity
        for entity in entities
        if entity.entity_id in tied
        and all(word.lower() in entity.typed.split() for word in unanswered)
    ]
    if not meant:
        return None
    for leg in legs:
        names = _names_of(getattr(leg, "name", None), reader_name(leg))
        if any(names & entity.names for entity in meant):
            return leg
    return None


def matched_outcome(
    market: Any, top_outcomes: Sequence[dict], entities: Sequence[NamedEntity] = ()
) -> dict | None:
    """The card's ``matched_outcome``: see the module's contract."""
    row = next((r for r in top_outcomes if r.get("query_match")), None)
    if row is None or row.get("probability") is None:
        return None
    if leg_is_graded(row.get("is_winner"), row.get("resolution_source")):
        return None
    leg = next((o for o in getattr(market, "outcomes", None) or () if o.id == row.get("id")), None)
    return {
        "id": row.get("id"),
        "name": row.get("name"),
        "probability": row.get("probability"),
        "rank": row.get("matched_rank"),
        "entity_id": entity_of_option(
            market, (row.get("name"), getattr(leg, "name", None)), entities
        ),
    }
