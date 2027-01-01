"""Order Discover's first page by taste, with at most four politics cards on it.

Everything here runs on cards the feed has already chosen, checked and priced. It reads
the cards, puts the first twenty in a better order and hands the same cards back. It does
no database, network or model work, changes no card, and never drops or repeats one.

How a card earns a seat
-----------------------
``worth`` adds five things: the score Discover already gave the card, how familiar and
lively its subject is (``live_taste_model``), a move in the last 24 hours, a game or
tournament that is on or about to start, and a card that compares several things. A group
about a standing political story gets no grouped bonus unless something in it moved.

What the order must respect
---------------------------
* At most :data:`OPENING_POLITICS_CAP` politics and world cards in the first ten seats and
  :data:`SECOND_HALF_POLITICS_CAP` in seats 11 to 20, while another card may sit there.
  When page one alone can't supply them, the best other cards from further down come up.
  The politics cards they replace follow right after page one, one at every second seat.
* No subject appears more than :data:`ENTITY_CAP` times in the first ten.
* Grouped cards are kept apart while there is a single card to put between them.
* A card the opening rules keep out of the first ten (an ordinary live game, a standing
  round-up) stays out. A card they refuse, because its own fields disagree about whether
  it is on, is still refused.
* A card that says nothing about why it is here today does not climb into the first ten.
* Finished games, pinned cards, the games that lead the page and major or marquee cards
  keep the seats they came with.
* An opening the grouped-card mix has already composed is left as it is, unless it holds
  too many politics cards. Then only the cards that mix did not seat may move. Seats 11
  to 20 are put in order either way.
* Yesterday's first card does not lead again, and a card pulled onto the page is one that
  was not there yesterday if there is such a card.

If one rule has to give, the order is: keep groups apart, then the "why today" test, then
the subject limit, and the politics limit last. Any error returns the cards as they came.
"""

from __future__ import annotations

import logging
import os
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from functools import lru_cache, partial
from itertools import count
from typing import Any, Optional

from app.utils.discover_daily_rotation import (
    DISCOVER_FIRST_PAGE_SIZE,
    MAX_GROUPINGS_IN_FIRST_20,
    daily_rotation_card_key,
    is_grouping_card,
)
from app.utils.discover_odd_filter import (
    NEW_READER_ODD_PROTECTED_SEATS,
    PWM_POLITICS_WORLD_CATEGORIES,
    is_odd_discover_card,
)
from app.utils.discover_opening_mix import (
    PWM_SUBTOPIC_POLITICS_WORLD,
    classify_discover_pwm_subtopic,
)
from app.utils.discover_opening_seating import (
    CONFLICT,
    GROUP_KINDS,
    LIVE,
    OPENING_SEATS,
    _group_members,
    _is_roundup_bundle,
    classify_card,
    seat_opening,
)
from app.utils.discover_rank_c3 import (
    MAX_ENTITY_REPEATS,
    MOVEMENT_MIN_ABS,
    SPORTS_CATEGORIES,
    max_dated_move_24h,
)
from app.utils.feed_market_quality import (
    _spacing_is_anchor,
    is_first_page_quality_offender,
    is_wholly_silent_card,
    lacks_a_why_now,
)
from app.utils.guess_day_rules import _text_subjects
from app.utils.live_taste_model import (
    _matched_household_entities,
    score_standalone_taste,
)
from app.utils.served_six_topic_mix import classify_served_card_six_topic
from app.utils.surface_rank import discover_base_score
from app.utils.tonights_games import MARQUEE_PIN_KEY, MAX_LEAD

logger = logging.getLogger(__name__)

#: On unless this is set to ``0``, ``false``, ``no`` or ``off``.
DISCOVER_TASTE_MIX_ENV = "DISCOVER_TASTE_MIX_ENABLED"

PAGE_SEATS = DISCOVER_FIRST_PAGE_SIZE
OPENING_POLITICS_CAP = 2
SECOND_HALF_POLITICS_CAP = 2
#: The most grouped cards seats 11 to 20 can hold with a single card between each two.
SECOND_HALF_GROUPS = (PAGE_SEATS - OPENING_SEATS) // 2
ENTITY_CAP = MAX_ENTITY_REPEATS
#: Seats 11 and 12 also prefer another topic. When a game in the first ten goes live
#: after this order was made, it leaves its seat and the card in seat 11 moves up.
POLITICS_BUFFER_SEATS = 2
#: How far below page one to look for the best replacement before taking any at all.
PULL_DEPTH = 40

POLITICS = "politics_world"
SPORTS = "sports"
OTHER = "other"

BASE_WEIGHT = 0.50
TASTE_WEIGHT = 0.30
GROUPED_BONUS = 0.06
LIVE_OR_SOON_BONUS = 0.10
MOVE_BONUS_BASE = 0.05
MOVE_BONUS_MAX = 0.14
SOON = timedelta(hours=24)
#: A topic that just had a seat waits its turn, and a topic with many seats waits longer.
SAME_TOPIC_AS_LAST = 0.10
SAME_TOPIC_TWO_BACK = 0.05
SAME_TOPIC_SO_FAR = 0.02

FINISHED_STATUSES = frozenset(
    {"completed", "final", "finished", "closed", "settled", "resolved"}
)
#: Household names in the taste model that are topics, not one subject.
_TOPIC_WORDS = frozenset(
    "nfl nba mlb football soccer basketball baseball ai ipo holiday free_trial delivery "
    "inflation tariffs recession".split()
)


def discover_taste_mix_enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    """On by default; one setting turns it off without a release."""
    value = (environ if environ is not None else os.environ).get(
        DISCOVER_TASTE_MIX_ENV, ""
    )
    return value.strip().lower() not in {"0", "false", "no", "off"}


def _data(card: Any) -> Mapping[str, Any]:
    data = card.get("data") if isinstance(card, Mapping) else None
    return data if isinstance(data, Mapping) else {}


def _title(card: Mapping[str, Any]) -> str:
    data = _data(card)
    title = data.get("title") or data.get("name") or card.get("headline")
    if not title and (data.get("home_team") or data.get("away_team")):
        title = f"{data.get('away_team') or ''} at {data.get('home_team') or ''}"
    return str(title or "").strip()


def _category(card: Mapping[str, Any]) -> str:
    data = _data(card)
    return (
        str(data.get("llm_sport_category") or data.get("category") or "")
        .strip()
        .lower()
    )


def card_topic(card: Mapping[str, Any]) -> str:
    """The card's topic. A sports market stays sports whatever country its title names.

    The shared topic helper calls anything it doesn't recognise politics, which would hold
    crypto, legal and unlabelled cards to the politics limit. Here a card is politics only
    when its category, story, label or title says so, or most of a group's members are.
    """
    if card.get("type") in ("event", "tournament"):
        return SPORTS
    grouped = is_grouping_card(card)
    if not grouped:
        category = _category(card)
        if category in SPORTS_CATEGORIES:
            return SPORTS
        if category in PWM_POLITICS_WORLD_CATEGORIES:
            return POLITICS
    topic = classify_served_card_six_topic(card)
    if (
        topic != POLITICS
        or classify_discover_pwm_subtopic(card) == PWM_SUBTOPIC_POLITICS_WORLD
    ):
        return topic
    members = _data(card).get("items") if grouped else None
    if isinstance(members, (list, tuple)):
        topics = Counter(card_topic(m) for m in members if isinstance(m, Mapping))
        if topics:
            return topics.most_common(1)[0][0]
    return _category(card) or OTHER


def is_politics_card(card: Mapping[str, Any]) -> bool:
    """Politics or world affairs: the kind each half of page one holds at most two of."""
    return card_topic(card) == POLITICS


def card_subjects(card: Mapping[str, Any]) -> frozenset[str]:
    """Who or what the card is about, for the limit on repeats in the first ten."""
    data = _data(card)
    subjects: set[str] = set()
    for team in (data.get("home_team"), data.get("away_team")):
        if isinstance(team, str) and team.strip():
            subjects.add(team.strip().casefold())
    for story in (card.get("_quality_story_key"), data.get("story_key")):
        if isinstance(story, str) and story.strip():
            subjects.add(story.strip().casefold())
    if not subjects or card.get("type") != "event":
        subjects |= _title_subjects(_title(card))
    return frozenset(subjects)


@lru_cache(maxsize=4096)
def _title_subjects(title: str) -> frozenset[str]:
    household = _matched_household_entities(title) - _TOPIC_WORDS
    return frozenset(_text_subjects(title) | household)


@lru_cache(maxsize=4096)
def _title_taste(
    title: str, category: str, top_prob: Optional[float], sources: int
) -> float:
    return score_standalone_taste(
        title, category, top_prob=top_prob, source_count=sources
    )


def _taste(card: Mapping[str, Any]) -> float:
    data = _data(card)
    outcomes = data.get("top_outcomes")
    leader = outcomes[0] if isinstance(outcomes, (list, tuple)) and outcomes else None
    chance = leader.get("probability") if isinstance(leader, Mapping) else None
    # Rounded so a small price change neither reorders the page nor misses the cache.
    top_prob = (
        round(float(chance), 1)
        if isinstance(chance, (int, float)) and not isinstance(chance, bool)
        else None
    )
    sources = data.get("source_count")
    return _title_taste(
        _title(card),
        _category(card),
        top_prob,
        sources if isinstance(sources, int) and not isinstance(sources, bool) else 1,
    )


def _starts_soon(card: Mapping[str, Any], now: datetime) -> bool:
    raw = _data(card).get("commence_time") or _data(card).get("start_date")
    if isinstance(raw, datetime):
        start = raw
    elif isinstance(raw, str) and raw:
        try:
            start = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return False
    else:
        return False
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    return timedelta(0) <= start - now <= SOON


def _is_finished(card: Mapping[str, Any]) -> bool:
    data = _data(card)
    return bool(
        data.get("discover_marquee_final")
        or str(data.get("status") or "").strip().lower() in FINISHED_STATUSES
    )


def _is_on_or_soon(card: Mapping[str, Any], now: datetime) -> bool:
    """A game or tournament that is on or starts within a day, alone or in a group."""
    members = _data(card).get("items") if card.get("type") == "bundle" else None
    for each in (card, *(members if isinstance(members, (list, tuple)) else ())):
        if not isinstance(each, Mapping) or each.get("type") not in (
            "event",
            "tournament",
        ):
            continue
        if _is_finished(each):
            continue
        if classify_card(each, now=now).lifecycle == LIVE or _starts_soon(each, now):
            return True
    return False


def card_worth(
    card: Mapping[str, Any], *, now: datetime, topic: Optional[str] = None
) -> float:
    """How much the card deserves an early seat. Higher is earlier."""
    move = max_dated_move_24h({"card": card})
    moved = move >= MOVEMENT_MIN_ABS
    worth = BASE_WEIGHT * discover_base_score(card) + TASTE_WEIGHT * _taste(card)
    if moved:
        worth += min(MOVE_BONUS_MAX, MOVE_BONUS_BASE + move)
    if _is_on_or_soon(card, now):
        worth += LIVE_OR_SOON_BONUS
    if is_grouping_card(card) and (moved or (topic or card_topic(card)) != POLITICS):
        worth += GROUPED_BONUS
    return worth


class _Seat:
    """What the order needs to know about one card."""

    __slots__ = (
        "card", "index", "topic", "worth", "grouped", "subjects",
        "opens", "fixed", "says_why", "weak",
    )  # fmt: skip

    def __init__(
        self, card: dict, index: int, now: datetime, by_event_id: dict
    ) -> None:
        self.card = card
        self.index = index
        self.grouped = is_grouping_card(card)
        # A card that can't be read keeps a neutral place and is never counted as politics.
        self.topic, self.worth, self.subjects = "", 0.0, frozenset()
        self.opens = self.says_why = True
        self.fixed = self.weak = False
        try:
            self.topic = card_topic(card)
            if self.politics and index >= PAGE_SEATS:
                return  # It never comes up, so nothing else about it matters.
            self.subjects = card_subjects(card)
            self.opens = _may_open(card, now=now, by_event_id=by_event_id)
            self.fixed = _keeps_its_seat(card, index) and (
                self.opens or index >= OPENING_SEATS
            )
            self.says_why = index < OPENING_SEATS or not lacks_a_why_now(card)
            self.weak = is_first_page_quality_offender(card) or is_wholly_silent_card(
                card
            )
            self.worth = card_worth(card, now=now, topic=self.topic)
        except Exception:
            logger.debug("taste mix: card %s could not be read", index, exc_info=True)

    @property
    def politics(self) -> bool:
        return self.topic == POLITICS

    @property
    def key(self) -> Optional[str]:
        """The name yesterday's first page knows this card by."""
        return daily_rotation_card_key(self.card)


def _set_aside_refused(
    items: list[dict], *, now: datetime, by_event_id: dict
) -> tuple[list[dict], list[tuple[int, dict]]]:
    """Split off the cards the opening rules will refuse, each with its place.

    A game or tournament whose own fields disagree about whether it is on is taken off the
    page when it is met before the tenth card that may open. Moving it down instead would
    show it, so it goes back where it will still be met (:func:`_put_back`).
    """
    refused: list[tuple[int, dict]] = []
    found = 0
    for index, card in enumerate(items):
        if found >= OPENING_SEATS:
            break
        if not isinstance(card, dict):
            continue
        seating = classify_card(card, now=now)
        if seating.lifecycle == CONFLICT and not (
            seating.exempt_by or seating.restricted
        ):
            refused.append((index, card))
        elif _may_open(card, now=now, by_event_id=by_event_id):
            found += 1
    if not refused:
        return items, refused
    places = {index for index, _ in refused}
    return [c for i, c in enumerate(items) if i not in places], refused


def _put_back(result: list[dict], refused: list[tuple[int, dict]]) -> list[dict]:
    for index, card in refused:
        result.insert(min(index, OPENING_SEATS - 1), card)
    return result


def _may_open(card: dict, *, now: datetime, by_event_id: dict) -> bool:
    """The opening rules' own answer to "may this card sit in the first ten?"."""
    if _is_roundup_bundle(card):
        return False
    seating = classify_card(card, now=now)
    if seating.restricted or (seating.lifecycle == CONFLICT and not seating.exempt_by):
        return False
    if card.get("type") in GROUP_KINDS and not _mix_seated(card):
        refusal, restricted_by = _group_members(card, by_event_id, now=now)
        return refusal is None and not restricted_by
    return True


def _may_follow(card: dict, *, now: datetime, by_event_id: dict) -> bool:
    """May this card come up to seats 11 to 20?

    An ordinary live game or a standing round-up may, though neither may open. A card whose
    own fields disagree, or a group nobody can read, is not brought up to be seen sooner.
    """
    seating = classify_card(card, now=now)
    if seating.lifecycle == CONFLICT and not seating.exempt_by:
        return False
    if card.get("type") in GROUP_KINDS:
        return _group_members(card, by_event_id, now=now)[0] is None
    return True


def _keeps_its_seat(card: Mapping[str, Any], index: int) -> bool:
    return bool(
        card.get(MARQUEE_PIN_KEY)
        or (card.get("type") == "event" and index < MAX_LEAD)
        or _is_finished(card)
        or _spacing_is_anchor(card)
    )


def _mix_seated(card: Mapping[str, Any]) -> bool:
    """Did the grouped-card mix put this card in the opening?"""
    data = _data(card)
    roundup = data.get("roundup")
    marks = (data, roundup if isinstance(roundup, Mapping) else {})
    return any(
        mark.get(name) is True
        for mark in marks
        for name in ("opening_mix_seat", "opening_mix_live_sports_seat")
    )


def _pull_from_below(
    page: list[_Seat],
    below: Callable[[int], Optional[_Seat]],
    *,
    need: int,
    leaving: list[_Seat],
    may_come: Callable[[_Seat], bool],
    most_groups: int,
    seen_yesterday: frozenset[str],
) -> list[_Seat]:
    """Bring up to ``need`` other cards onto the page, each in a politics card's place.

    ``below`` reads the card that many places under page one. ``leaving`` holds the
    politics cards that may give up their place. Returns the ones that did. ``page`` is
    changed in place. A card that may not open comes only when no other card is left.
    """
    on_page = {id(s) for s in page}
    given_up: list[_Seat] = []
    leaving = list(leaving)
    pool: list[_Seat] = []
    for offset in count():
        # Groups may not fit on the page, so only single cards count as enough.
        enough = sum(s.opens and not s.grouped for s in pool) >= need
        if offset % PULL_DEPTH == 0 and enough:
            break
        seat = below(offset)
        if seat is None:
            break
        if (
            seat.topic
            and not seat.politics
            and not seat.weak
            and id(seat) not in on_page
            and may_come(seat)
        ):
            pool.append(seat)
    pool.sort(
        key=lambda s: (
            not s.opens,
            s.key in seen_yesterday,
            not s.says_why,
            -s.worth,
            s.index,
        )
    )
    for seat in pool:
        if len(given_up) >= need or not leaving:
            break
        out = min(
            leaving, key=lambda s: (s.key not in seen_yesterday, s.worth, -s.index)
        )
        groups = sum(s.grouped for s in page) - out.grouped + seat.grouped
        if seat.grouped and groups > most_groups:
            continue
        page[page.index(out)] = seat
        leaving.remove(out)
        given_up.append(out)
    return given_up


def _seat_page(
    page: list[_Seat],
    *,
    first_yesterday: Optional[str],
    defer_odd: bool,
    swap_out: Callable[..., None],
) -> list[_Seat]:
    """Fill the seats one at a time with the best card the rules allow there.

    Once the first ten are seated, ``swap_out`` is asked to replace the politics cards that
    are more than seats 11 to 20 may hold. It changes ``page`` in place.
    """
    size = len(page)
    seats: list[Optional[_Seat]] = [None] * size
    for seat in page:
        if seat.fixed and seat.index < size:
            seats[seat.index] = seat
    placed = {id(s) for s in seats if s is not None}
    queue = [s for s in page if id(s) not in placed]

    opening = [s for s in seats[:OPENING_SEATS] if s is not None]
    politics = sum(s.politics for s in opening)
    later_politics = sum(s.politics for s in seats[OPENING_SEATS:] if s is not None)
    subjects = Counter(name for s in opening for name in s.subjects)
    topics = Counter(s.topic for s in opening)
    in_second_half = False

    for i in range(size):
        if seats[i] is not None:
            continue
        if not in_second_half and i >= OPENING_SEATS:
            # A first ten full of one subject must not bunch up the others here.
            in_second_half = True
            topics = Counter(s.topic for s in seats[OPENING_SEATS:] if s is not None)
            waiting = [s for s in queue if s.politics]
            surplus = len(waiting) + later_politics - SECOND_HALF_POLITICS_CAP
            if surplus > 0:
                groups = sum(s.grouped for s in seats[:OPENING_SEATS] if s is not None)
                swap_out(
                    need=surplus,
                    leaving=waiting,
                    most_groups=min(
                        MAX_GROUPINGS_IN_FIRST_20, groups + SECOND_HALF_GROUPS
                    ),
                )
                seated = {id(s) for s in seats if s is not None}
                queue = [s for s in page if id(s) not in seated]
        before = seats[i - 1] if i else None
        two_back = seats[i - 2] if i > 1 else None
        after = seats[i + 1] if i + 1 < size else None
        in_opening = i < OPENING_SEATS

        def apart(s: _Seat) -> bool:
            return not s.grouped or not (
                (before is not None and before.grouped)
                or (after is not None and after.grouped)
            )

        def under_cap(s: _Seat) -> bool:
            return not s.politics or politics < OPENING_POLITICS_CAP

        def under_later_cap(s: _Seat) -> bool:
            return not s.politics or later_politics < SECOND_HALF_POLITICS_CAP

        def not_repeated(s: _Seat) -> bool:
            return all(subjects[name] < ENTITY_CAP for name in s.subjects)

        def may_lead(s: _Seat) -> bool:
            if i == 0 and first_yesterday and s.key == first_yesterday:
                return False
            return not (
                defer_odd
                and i < NEW_READER_ODD_PROTECTED_SEATS
                and is_odd_discover_card(s.card)
            )

        def earned(s: _Seat) -> float:
            wait = SAME_TOPIC_SO_FAR * topics[s.topic]
            if before is not None and before.topic == s.topic:
                wait += SAME_TOPIC_AS_LAST
            if two_back is not None and two_back.topic == s.topic:
                wait += SAME_TOPIC_TWO_BACK
            return s.worth - wait

        if in_opening:
            base = (lambda s: s.opens, may_lead, under_cap)
            rules = (
                (*base, not_repeated, lambda s: s.says_why and not s.weak, apart),
                (*base, not_repeated, lambda s: s.says_why and not s.weak),
                (*base, not_repeated),
                base,
                (lambda s: s.opens, under_cap),
                (lambda s: s.opens, apart),
                (lambda s: s.opens,),
            )
        elif i < OPENING_SEATS + POLITICS_BUFFER_SEATS:
            later = (under_later_cap,)
            rules = (
                (*later, under_cap, apart),
                (*later, apart),
                later,
                (apart,),
                (),
            )
        else:
            rules = ((under_later_cap, apart), (under_later_cap,), (apart,), ())

        # Seat a group now if the seats left after this one can't keep the rest apart.
        groups_left = sum(s.grouped for s in queue)
        if groups_left > (size - i) // 2:
            rules = ((*rules[0], lambda s: s.grouped), *rules)

        pick = None
        for rule in rules:
            allowed = [s for s in queue if all(test(s) for test in rule)]
            if allowed:
                pick = max(allowed, key=lambda s: (earned(s), -s.index))
                break
        if pick is None:
            # Nothing left may open. The seating step draws the line between the two parts.
            pick = min(queue, key=lambda s: s.index)
        queue.remove(pick)
        seats[i] = pick
        topics[pick.topic] += 1
        if i < OPENING_SEATS + POLITICS_BUFFER_SEATS:
            politics += pick.politics
        if in_opening:
            subjects.update(pick.subjects)
        else:
            later_politics += pick.politics
    return [s for s in seats if s is not None]


def _every_second_seat(given_up: list[dict], tail: list[dict]) -> list[dict]:
    """Page two's start: the cards that left page one, each after one card from ``tail``."""
    spread = [card for pair in zip(tail, given_up) for card in pair]
    return spread + tail[len(given_up) :] + given_up[len(tail) :]


def apply_discover_taste_mix(
    items: list[dict],
    *,
    now: datetime,
    yesterday_snapshot: Optional[Mapping[str, Any]] = None,
    defer_odd_from_first_three: bool = False,
    environ: Optional[Mapping[str, str]] = None,
) -> tuple[list[dict], dict[str, Any]]:
    """Return the same cards with the first page in taste order, and what was done.

    ``items`` is the whole deck, so the second page starts exactly where this one ends.
    """
    if not discover_taste_mix_enabled(environ):
        return items, {"applied": False, "reason": "off"}
    if len(items) < 2:
        return items, {"applied": False, "reason": "too_few_cards"}
    try:
        return _apply(items, now, yesterday_snapshot, defer_odd_from_first_three)
    except Exception:
        logger.warning(
            "Discover taste mix failed; keeping the order as it was", exc_info=True
        )
        return items, {"applied": False, "reason": "error"}


def _apply(
    items: list[dict],
    now: datetime,
    yesterday_snapshot: Optional[Mapping[str, Any]],
    defer_odd: bool,
) -> tuple[list[dict], dict[str, Any]]:
    now = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    yesterday = yesterday_snapshot if isinstance(yesterday_snapshot, Mapping) else {}
    cards = yesterday.get("cards")
    seen_yesterday = frozenset(cards) if isinstance(cards, Mapping) else frozenset()
    # Only a collection names its games by id instead of carrying them.
    names_games = any(
        isinstance(card, dict) and card.get("type") == "collection" for card in items
    )
    by_event_id = {
        _data(card).get("id"): classify_card(card, now=now)
        for card in (items if names_games else ())
        if isinstance(card, dict) and card.get("type") == "event"
    }

    def make(card: dict, index: int) -> _Seat:
        return _Seat(card, index, now, by_event_id)

    deck, refused = _set_aside_refused(items, now=now, by_event_id=by_event_id)
    page = [make(card, index) for index, card in enumerate(deck[:PAGE_SEATS])]
    if sum(s.opens for s in page) < min(OPENING_SEATS, len(page)):
        # The seating step will bring cards up from below. Do it first, so the cards it
        # brings are counted here too.
        seated = seat_opening(deck, now=now)
        if seated.changed:
            deck = seated.items
            page = [make(card, index) for index, card in enumerate(deck[:PAGE_SEATS])]
    tail = deck[PAGE_SEATS:]

    @lru_cache(maxsize=None)
    def below(offset: int) -> Optional[_Seat]:
        return make(tail[offset], PAGE_SEATS + offset) if offset < len(tail) else None

    politics_before = sum(s.politics for s in page[:OPENING_SEATS])
    page_politics_before = sum(s.politics for s in page)

    composed = any(_mix_seated(s.card) for s in page[:OPENING_SEATS])
    if composed:
        for seat in page[:OPENING_SEATS]:
            if politics_before <= OPENING_POLITICS_CAP or _mix_seated(seat.card):
                seat.fixed = True

    given_up: list[_Seat] = []
    pull = partial(_pull_from_below, page, below, seen_yesterday=seen_yesterday)

    def may_follow(seat: _Seat) -> bool:
        return seat.opens or _may_follow(seat.card, now=now, by_event_id=by_event_id)

    def swap_out(**limits: Any) -> None:
        given_up.extend(pull(may_come=may_follow, **limits))

    opening_size = min(OPENING_SEATS, len(page))
    # A card that keeps a seat after the tenth can't help the first ten.
    may_sit = [
        s for s in page if s.opens and not (s.fixed and s.index >= OPENING_SEATS)
    ]
    movable_politics = sum(s.politics for s in may_sit)
    others = sum(not s.politics and not s.weak for s in may_sit)
    shortage = opening_size - others - min(OPENING_POLITICS_CAP, movable_politics)
    if shortage > 0 and not (composed and politics_before <= OPENING_POLITICS_CAP):
        given_up += pull(
            need=shortage,
            leaving=[s for s in page if s.politics and not s.fixed],
            may_come=lambda s: s.opens,
            most_groups=MAX_GROUPINGS_IN_FIRST_20,
        )

    ordered = _seat_page(
        page,
        first_yesterday=yesterday.get("first_key"),
        defer_odd=defer_odd,
        swap_out=swap_out,
    )
    given_up.sort(key=lambda s: s.index)
    on_page = {id(s.card) for s in ordered}
    result = [s.card for s in ordered] + _every_second_seat(
        [s.card for s in given_up], [c for c in tail if id(c) not in on_page]
    )
    result = _put_back(result, refused)
    if sorted(map(id, result)) != sorted(map(id, items)):
        raise ValueError("the reordered page does not hold the same cards")

    return result, {
        "applied": any(a is not b for a, b in zip(result, items)),
        "politics_in_first_ten_before": politics_before,
        "politics_in_first_ten_after": sum(s.politics for s in ordered[:OPENING_SEATS]),
        "politics_on_first_page_before": page_politics_before,
        "politics_on_first_page_after": sum(s.politics for s in ordered),
        "pulled_from_below": len(given_up),
        "opening_already_composed": composed,
    }
