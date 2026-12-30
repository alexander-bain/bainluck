"""Which cards the players of a Showdown have already seen (#16428).

Someone who has seen a card also knows its number, so a repeat is dull for one
player and an edge over the other. These rules treat every player alike: a card
is as fresh as it is to whoever saw it most recently.

A *history* is one list of card ids, the most recent last. It may be what one
device has shown, or the cards of a chain of rematches, which everyone in the
chain has seen. Pure functions: no database, no network, no identity.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, TypeVar

from app.utils.guess_story_clusters import story_cluster

#: The most recent card ids read from one client. The website keeps 300.
MAX_SEEN_CARD_IDS = 300
#: Cards in a round, and so the width of one step of "how long ago".
CARDS_PER_STEP = 10
RECENT_CLUSTER_CARDS = 2 * CARDS_PER_STEP
_LARGEST_CARD_ID = 2**31 - 1

_Card = TypeVar("_Card", bound=Mapping[str, Any])


def clean_card_ids(raw: Any, *, limit: int = MAX_SEEN_CARD_IDS) -> list[int]:
    """The card ids in what a client sent, most recent last, each once.

    Anything unreadable is dropped. A bad list costs a player some repeats,
    never the round.
    """
    if not isinstance(raw, list):
        return []
    newest_first: dict[int, None] = {}
    for value in reversed(raw[-limit:]):
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        if 0 < value <= _LARGEST_CARD_ID:
            newest_first.setdefault(value)
    return list(reversed(newest_first))


def cards_since_seen(histories: Iterable[Sequence[int]]) -> dict[int, int]:
    """For each seen card, how many cards ago *any* player last saw it."""
    since: dict[int, int] = {}
    for history in histories:
        for ago, card_id in enumerate(reversed(history)):
            since[card_id] = min(ago, since.get(card_id, ago))
    return since


def split_by_memory(
    cards: Sequence[_Card],
    histories: Iterable[Sequence[int]],
    *,
    need: int,
    recent_clusters: Iterable[str] = (),
) -> tuple[list[_Card], list[_Card]]:
    """Two pools for the dealer, in order of preference.

    Keep unseen cards on recently played boards behind fresh ones. When even
    those cannot fill the round, all unseen cards are mandatory. Only then
    offer exact repeats, oldest first and rounded to a whole round's worth.
    """
    since = cards_since_seen(histories)
    recent = set(recent_clusters)
    seen = [card for card in cards if int(card["card_id"]) in since]
    for card in seen:
        cid = int(card["card_id"])
        if since[cid] < RECENT_CLUSTER_CARDS:
            recent.add(story_cluster(card, card_id=cid))
    fresh: list[_Card] = []
    cooled: list[_Card] = []
    for card in cards:
        cid = int(card["card_id"])
        if cid not in since:
            if recent and story_cluster(card, card_id=cid) in recent:
                cooled.append(card)
            else:
                fresh.append(card)
    if len(fresh) >= need:
        return fresh, []
    if len(fresh) + len(cooled) >= need:
        return fresh, cooled

    new = fresh + cooled
    short_by = need - len(new)
    if not seen:
        return new, []

    def steps_ago(card: _Card) -> int:
        return since[int(card["card_id"])] // CARDS_PER_STEP

    seen.sort(key=steps_ago, reverse=True)
    cutoff = steps_ago(seen[min(short_by, len(seen)) - 1])
    return new, [card for card in seen if steps_ago(card) >= cutoff]
