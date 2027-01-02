"""Ten thousand generated worlds for the ripple detector, judged by their own facts.

Each case starts as facts: which claims there are, the whole percent of each before and
after, when it changed and what is broken. The rows, titles and prices are rendered from
the facts, and the expected answer is worked out from the facts alone. Nothing here asks
the module what it thinks: the sentence, the order and the scores are written out again.
"""

from __future__ import annotations

import calendar
import copy
import json
import random
import re
from collections import Counter
from collections.abc import Callable, Hashable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.utils.cu_ripples import (
    MarketRipple,
    RippleResult,
    detect_ripples,
    detect_ripples_all_windows,
    verify_summary,
)
from app.utils.futures_liveness import (
    BOOK_REFUSED_KEY,
    ENTITY_LINKS_METADATA_KEY,
    VENUE_SETTLED_KEY,
)

NOW = datetime(2024, 7, 15, 12, 0, tzinfo=UTC)
CASES = 10_000
FLOOR = 5
#: Two venues may differ by this many points on one claim.
GAP = 10
#: How old the newest poll may be in each window, in minutes.
FRESH = {1: 30, 6: 150, 24: 180}
#: How long before the window its first number may have been polled at all.
OLDEST = {1: 6 * 60, 6: 24 * 60, 24: 72 * 60}
VENUES = ("kalshi", "polymarket")
#: Minutes between polls in each window.
POLL_EVERY = {1: 15, 6: 60, 24: 120}

#: Every pair of titles makes one claim in two ways.
TOPICS = (
    ("Will the {s} win the title?", "{s} to be champions"),
    ("Will the {s} win the East?", "{s}: Eastern Conference champion"),
    ("Will the {s} fire a scout?", "{s} to fire a scout"),
    ("Will the {s} trade a guard?", "{s} to trade a guard"),
    ("Will the {s} sign a new coach?", "{s}: sign new coach"),
    ("Will the {s} open an arena?", "{s} to open an arena"),
    ("Will the {s} change owner?", "{s} change owner"),
    ("Will the {s} retire a jersey?", "{s} to retire a jersey"),
    ("Will the {s} name a captain?", "{s} to name a captain"),
    ("Will the {s} host a parade?", "{s} to host a parade"),
)
CLUBS = ("Harbor Hawks", "North Bay Comets", "Silver Lake Owls", "Route 9 Riders")
LEAGUES = {"basketball_nba": "the ", "icehockey_nhl": "the ", "soccer_epl": ""}
ANSWERS = ("Ada Poole", "Ben Marsh", "Cy Dunn", "Dee Hale")
COUNTS = (
    "Zero",
    "One",
    "Two",
    "Three",
    "Four",
    "Five",
    "Six",
    "Seven",
    "Eight",
    "Nine",
    "Ten",
)

BANK = "Federal Reserve"
#: Titles about one month, and whether each month has an event of its own.
MEETINGS = (
    (("Fed rate cut in #?", "Will the Fed cut rates at the # meeting?"), True),
    (("Will the Fed hold rates in #?", "Fed decision in #: rate hike?"), True),
    (
        ("Fed says job growth is above 100 in #?", "Fed says # job growth hits 200?"),
        True,
    ),
    (("Fed rate cut by #?", "Will the Fed cut rates before #?"), False),
    (("Will the Fed chair speak in #?", "Will the Fed chair speak by #?"), False),
)
#: What one meeting decides, in ways that venues write it. Each has one in each month.
ONE_MEETING = (
    "Fed rate cut in # 2024?",
    "Will the Fed hold rates at the # 2024 meeting?",
    "Fed decision (# 2024): rate hike?",
    "Fed funds rate above 4% after the # 2024 meeting?",
    "Fed funds rate on # 20, 2024: above 5%?",
)
#: How often it happens in a year is another claim, one for each thing that is counted.
COUNTED = (
    ("How many Fed rate cuts in 2024: 3?", "Number of Fed rate cuts in 2024: 5+?"),
    ("How many Fed rate hikes in 2024: 1?", "Will there be 2 or more of Fed hikes?"),
)
#: What a venue puts beside a title to sort its own list.
LABELS = ("(GC)", "(Directional)", "[Higher strikes]", "(XAUUSD)", "[v2 (test)]", "")
#: What somebody does in an office, and ways to say that it is not over yet.
ACTS = ("pardon a baker", "visit a farm", "sell a boat", "open a mine")
TERMS = (
    *("before his term ends", "during her first term", "while in office", ""),
    *("by the end of his second term", "by December 2024", "before 2026"),
)
#: What one place does to another, and what it does alone.
TO_EACH_OTHER = ("strike", "sanction", "visit", "sue")
ALONE = ("hold a referendum", "change its flag", "host a summit")
PLACES = ("Israel", "Iran", "Yemen")
#: Ways to win each prize.
PRIZES = (
    ("win the Daytona 500", "be the Daytona 500 winner"),
    ("win the Indy 500", "be the Indy 500 winner"),
    ("win the F1 title", "be the Formula 1 champion"),
    ("win TX-04", "win the TX-04 election"),
    ("be the next James Bond", "become the next James Bond"),
)
#: Whether the titles are one claim, and the titles.
SIDES = (
    (False, ("Will the {s} win the AFC?", "Will the {s} win the AFC West?")),
    (False, ("Will the {s} win the Open?", "Will the {s} win the U.S. Open?")),
    (False, ("{s} win the Senate?", "{s} win the Ohio Senate race?")),
    (False, ("{s} owner for governor?", "{s} owner for lieutenant governor?")),
    (False, ("A {s} guard wins MVP?", "A {s} guard wins Finals MVP?")),
    (False, ("{s} test a new roof?", "{s} use a new roof?")),
    (True, ("{s} trade a guard?", "Will the {s} agree to trade a guard?")),
    (True, ("{s} arena deal?", "Will the {s} officially sign an arena deal?")),
    (True, ("Will the {s} win the AFC?", "Will the {s} reach the Super Bowl?")),
    (True, ("Will the {s} win the title?", "Will the {s} make the playoffs?")),
    (True, ("Will the {s} win the East?", "Will the {s} reach the second round?")),
    (False, ("Will the {s} win the title?", "Will the {s} win 50 games?")),
)

Points = list[dict[str, Any]]


@dataclass
class Listing:
    """One market, as facts."""

    #: Two listings with one claim number say the same thing.
    claim: int
    title: str
    then: int
    now: int
    #: How many of the newest polls are at the new level.
    polls_after: int = 2
    source: str = "kalshi"
    subject: int = 1
    #: The other subjects it is filed under.
    also: tuple[int, ...] = ()
    volume: int = 0
    half_spread: float = 0.01
    answer: str = "Yes"
    meta: dict[str, Any] = field(default_factory=dict)
    row: dict[str, Any] = field(default_factory=dict)
    #: The other answers of an exclusive field, as (then, now).
    rivals: list[tuple[int, int]] = field(default_factory=list)
    #: Breaks the rendered rows so that the move must not be shown.
    flaw: Callable[[dict, Points, int, random.Random], None] | None = None
    #: Changes the rendered rows in a way that must make no difference.
    noise: Callable[[Points, int, random.Random], None] | None = None
    #: Storage has folded each run of equal polls into one row.
    folded: bool = False
    #: Listings with one value here say exactly the same: each number, name and date. So
    #: on two venues they must agree. ``None`` when nothing else says what this one says.
    exact: Hashable = None
    #: It says the opposite of its claim.
    mirror: bool = False
    #: How many of the newest polls were missed.
    late: int = 0
    #: The numbers of the first and last poll that were missed around the cutoff.
    gap: tuple[int, int] | None = None
    #: The gap hides whether it changed before the window or in it.
    unknown: bool = False
    #: In how many days the market ends, and whether the title says when.
    ends: int = 90
    dated: bool = True
    reason: str | None = None

    @property
    def last(self) -> int:
        """The newest level that was polled."""
        return self.now if self.late < self.polls_after else self.then

    @property
    def size(self) -> int:
        return abs(self.last - self.then)

    def is_mover(self) -> bool:
        return self.flaw is None and not self.unknown and self.size >= FLOOR

    def is_seen_twice(self) -> bool:
        """One poll at a new level proves nothing."""
        return self.size < FLOOR or self.polls_after - self.late > 1

    def was_polled(self, number: int) -> bool:
        missed = self.gap is not None and self.gap[0] <= number <= self.gap[1]
        return number >= self.late and not missed

    def as_yes(self) -> tuple[int, int]:
        pair = self.then, self.last
        return (100 - pair[0], 100 - pair[1]) if self.mirror else pair

    def is_about(self, subject: int) -> bool:
        return subject == self.subject or subject in self.also


@dataclass
class World:
    listings: list[Listing]
    hours: int
    polls: list[int]
    anchors: dict[int, tuple[str, str]]
    entities: dict[int, dict[str, Any]]
    links: dict[int, list[int]]
    source: str
    #: The label each title must get, when it is not the title itself.
    labels: dict[str, str] = field(default_factory=dict)

    #: Subjects of one kind. A ripple must not have two of them in common.
    alike: tuple[int, ...] = ()

    @property
    def cutoff_index(self) -> int:
        """Polls are numbered from the newest, so this is the last one before."""
        return next(i for i, m in enumerate(self.polls) if m >= self.hours * 60)

    def opening(self, listing: Listing) -> int:
        """The newest poll of this market that is older than the window."""
        numbers = range(self.cutoff_index, len(self.polls))
        return next(i for i in numbers if listing.was_polled(i))

    def changed(self, listing: Listing) -> int:
        """The first poll of this market at its new level."""
        return max(i for i in range(listing.polls_after) if listing.was_polled(i))

    def hides_the_change(self, listing: Listing) -> bool:
        age = self.polls[self.opening(listing)] - self.hours * 60
        inside = [i for i in range(self.cutoff_index) if listing.was_polled(i)]
        still_old = inside[-1] >= listing.polls_after
        return age > OLDEST[self.hours] or (age > FRESH[self.hours] and not still_old)


# ── facts ──────────────────────────────────────────────────────────────────


def new_world(rng: random.Random, hours: int | None = None) -> World:
    hours = hours or rng.choice((1, 6, 24))
    every = POLL_EVERY[hours]
    first = rng.randint(1, every - 1)
    polls = list(range(first, hours * 60 + 3 * every, every))
    league = rng.choice(sorted(LEAGUES))
    name = rng.choice(CLUBS)
    club = {"kind": "team", "canonical_name": name, "sport_key": league}
    return World(
        listings=[],
        hours=hours,
        polls=polls,
        anchors={1: ("1", f"markets about {LEAGUES[league]}{name}")},
        entities={1: {"id": 1, **club}, 2: {"id": 2, **club}},
        links={1: [1], 0: [1, 2]},
        source=rng.choice(("kalshi", "polymarket")),
    )


def levels(
    rng: random.Random, sizes: tuple[int, ...] = (5, 5, 6, 7, 9, 14, 30)
) -> tuple[int, int]:
    size = rng.choice(sizes)
    low = rng.randint(2, 98 - size)
    pair = (low, low + size)
    return pair if rng.random() < 0.5 else pair[::-1]


def claims(
    world: World, rng: random.Random, count: int, pairs: list | None = None
) -> list[Listing]:
    """Different claims about one club, all on one venue."""
    source = world.source
    for number, topic in enumerate(rng.sample(range(len(TOPICS)), count)):
        then, now = pairs[number] if pairs else levels(rng)
        world.listings.append(
            Listing(
                claim=topic,
                title=TOPICS[topic][0],
                then=then,
                now=now,
                source=source,
                volume=rng.choice((0, 0, 50, 900)),
                half_spread=rng.choice((0.005, 0.01, 0.015)),
            )
        )
    return world.listings


def other_venue(source: str) -> str:
    return VENUES[1 - VENUES.index(source)]


def about_a_story(world: World, *listings: Listing) -> World:
    """Markets that no subject links, only one stored story."""
    world.links[1] = []
    world.anchors[1] = ("key:draft", "markets on one story")
    world.listings = list(listings)
    for listing in listings:
        listing.meta = {"story_key": "draft"}
    return world


def near(
    rng: random.Random, pair: tuple[int, int], within: int
) -> tuple[int, int] | None:
    """Another believable pair of levels, close to this one and in its direction."""
    then = pair[0] + rng.randint(-within, within)
    now = pair[1] + rng.randint(-within, within)
    size = now - then
    same_way = size * (pair[1] - pair[0]) > 0 and abs(size) >= FLOOR
    still_open = min(then, now) > 1 and max(then, now) < 99
    return (then, now) if same_way and still_open else None


def near_pair(
    rng: random.Random, within: int
) -> tuple[tuple[int, int], tuple[int, int]]:
    while True:
        one = levels(rng)
        two = near(rng, one, within)
        if two:
            return one, two


# ── one builder for each kind of world ─────────────────────────────────────


def movers(rng: random.Random) -> World:
    world = new_world(rng)
    claims(world, rng, rng.randint(2, 6))
    return world


def small_moves(rng: random.Random) -> World:
    world = new_world(rng)
    pairs = [levels(rng, (0, 3, 4, 4, 5, 5)) for _ in range(3)]
    claims(world, rng, 3, pairs)
    return world


def more_than_six(rng: random.Random) -> World:
    world = new_world(rng)
    claims(world, rng, rng.randint(7, len(TOPICS)))
    return world


def add_twin(
    world: World, rng: random.Random, pair: tuple[int, int], title: str
) -> None:
    first = world.listings[0]
    first.exact = first.claim
    twin = copy.copy(first)
    twin.title, (twin.then, twin.now) = title, pair
    twin.source = other_venue(first.source)
    twin.volume = rng.choice((0, 0, 50, 900))
    twin.half_spread = rng.choice((0.005, 0.01, 0.015))
    world.listings.append(twin)


def two_venues(rng: random.Random) -> World:
    world = new_world(rng)
    one, two = near_pair(rng, 10)
    others = [levels(rng) for _ in range(rng.randint(0, 2))]
    claims(world, rng, 1 + len(others), [one, *others])
    add_twin(world, rng, two, TOPICS[world.listings[0].claim][1])
    return world


def twins_disagree(rng: random.Random) -> World:
    world = new_world(rng)
    while True:
        one, two = levels(rng), levels(rng)
        apart = max(abs(one[0] - two[0]), abs(one[1] - two[1]))
        other_way = (one[1] - one[0]) * (two[1] - two[0]) < 0
        if apart > GAP or other_way:
            break
    others = [levels(rng) for _ in range(rng.randint(1, 2))]
    claims(world, rng, 1 + len(others), [one, *others])
    add_twin(world, rng, two, TOPICS[world.listings[0].claim][1])
    world.listings[0].reason = "twins_disagree"
    return world


def late_twins(rng: random.Random) -> World:
    """A twin that was last polled some time ago may not have seen the news yet."""
    world = new_world(rng)
    claims(world, rng, rng.randint(2, 3))
    first = world.listings[0]
    then = min(97, max(2, first.then + rng.randint(-GAP, GAP)))
    now = min(97, max(2, then + rng.choice((0, 0, 3, -3, 6, -6))))
    add_twin(world, rng, (then, now), TOPICS[first.claim][1])
    missed = [n for n, age in enumerate(world.polls[:5]) if age <= FRESH[world.hours]]
    world.listings[-1].late = rng.choice(missed)
    return world


def undated_twins(rng: random.Random) -> World:
    """One venue leaves the date out. Only the day its market ends can say it."""
    world = new_world(rng)
    claims(world, rng, rng.randint(1, 2))
    title = "Will the {s} sell a ship"
    sides = []
    for venue in (world.source, other_venue(world.source)):
        then, now = levels(rng)
        year = rng.choice((2024, 2024, 2025))
        dated = rng.random() < 0.5
        sides.append(
            Listing(
                100,
                f"{title} by December {year}?" if dated else f"{title}?",
                then,
                now,
                source=venue,
                exact=year if dated else None,
                dated=dated,
                ends=150 + rng.choice((0, 3, 7, 8, 30)),
            )
        )
    world.listings += sides
    return world


def mirror_claims(rng: random.Random) -> World:
    world = new_world(rng)
    one, two = near_pair(rng, 10)
    others = [levels(rng) for _ in range(rng.randint(0, 2))]
    claims(world, rng, 1 + len(others), [one, *others])
    first = world.listings[0]
    title = TOPICS[first.claim][0].replace("{s}", "{s} not")
    add_twin(world, rng, (100 - two[0], 100 - two[1]), title)
    world.listings[-1].mirror = True
    if rng.random() < 0.5:
        world.listings[-1].source = first.source
    return world


def ladder(rng: random.Random) -> World:
    world = new_world(rng)
    claims(world, rng, rng.randint(0, 2))
    template = rng.choice(
        ("Will the {s} win more than # games?", "Will the {s} move city before #?")
    )
    figures = range(40, 60) if "games" in template else range(2025, 2035)
    for figure in rng.sample(figures, rng.randint(2, 4)):
        then, now = levels(rng)
        title = template.replace("#", str(figure))
        world.listings.append(Listing(100, title, then, now, source=world.source))
    return world


def one_board(rng: random.Random) -> World:
    """Several answers of one open board move. Only one may stand for the market."""
    world = new_world(rng)
    claims(world, rng, rng.randint(0, 2))
    for name in ANSWERS[: rng.randint(2, 4)]:
        then, now = levels(rng)
        world.listings.append(
            Listing(
                200,
                "{s} specials",
                then,
                now,
                source=world.source,
                answer=name,
                half_spread=rng.choice((0.005, 0.01)),
                row={"mutually_exclusive": False, "board": True},
            )
        )
    return world


def joined_by_id(rng: random.Random) -> World:
    """Unlike words that a group, twin or nesting id says belong together."""
    world = new_world(rng)
    pairs = list(near_pair(rng, 10))
    extra = [levels(rng) for _ in range(rng.randint(0, 2))]
    listings = claims(world, rng, 2 + len(extra), pairs + extra)
    key = rng.choice(("group_id", "twin_equivalence_id", "entailment_group_id"))
    for listing in listings[:2]:
        listing.claim = 300
        (listing.row if key == "group_id" else listing.meta)[key] = "r-1"
    return world


def one_per_venue(rng: random.Random) -> World:
    """Each claim is on one venue or on both. Only one venue's claims are counted."""
    world = new_world(rng)
    for first in list(claims(world, rng, rng.choice((2, 2, 2, 2, 3)))):
        first.source = rng.choice(VENUES)
        if rng.random() < 0.2:
            twin = copy.copy(first)
            twin.title, twin.source = TOPICS[first.claim][1], other_venue(first.source)
            world.listings.append(twin)
    return world


def named_sides(rng: random.Random) -> World:
    """Two titles, one inside the other. A name or a side more makes another claim, and
    a word like "officially" does not."""
    one_claim, titles = rng.choice(SIDES)
    world = new_world(rng)
    for number, title in enumerate(rng.sample(titles, len(titles))):
        claim = 500 if one_claim else 500 + number
        then, now = levels(rng)
        world.listings.append(Listing(claim, title, then, now, source=world.source))
    return world


def meetings(rng: random.Random) -> World:
    """What a bank decides in one month, or a figure for it, is not that of another. A
    decision by some month is one event with two deadlines."""
    world = new_world(rng)
    world.entities = {1: {"id": 1, "kind": "organisation", "canonical_name": BANK}}
    world.anchors = {1: ("1", f"markets about the {BANK}")}
    forms, by_month = rng.choice(MEETINGS)
    for _ in range(rng.randint(2, 4)):
        month = rng.choice((1, 3, 5))
        then, now = levels(rng)
        title = rng.choice(forms).replace("#", calendar.month_name[month])
        claim = month if by_month else 0
        world.listings.append(Listing(claim, title, then, now, source=world.source))
    return world


def rivals(rng: random.Random) -> World:
    """Two people and one prize or two. Some prizes have a number in their name."""
    world = new_world(rng)
    found = []
    prizes = rng.sample(range(len(PRIZES)), 2)
    for name in rng.sample(ANSWERS, rng.choice((2, 2, 3))):
        then, now = levels(rng)
        prize = rng.choice(prizes)
        title = f"Will {name} {rng.choice(PRIZES[prize])}?"
        found.append(Listing(prize, title, then, now, source=world.source))
    return about_a_story(world, *found)


def gap_across_cutoff(rng: random.Random) -> World:
    """Some markets were not polled for a while around the start of the window. Only an
    old number that comes back first proves that the change was not before it."""
    world = new_world(rng)
    every, start = POLL_EVERY[world.hours], world.cutoff_index
    end = world.hours * 60 + OLDEST[world.hours] + 8 * every
    world.polls = list(range(world.polls[0], end, every))
    longest = len(world.polls) - 3 - start
    for listing in claims(world, rng, rng.randint(2, 4)):
        if rng.random() < 0.7:
            size = rng.choice((1, 2, 3, 5, longest // 2, longest))
            listing.gap = rng.randint(2, start), start + size
    return world


def bracket_labels(rng: random.Random) -> World:
    """What a venue puts in brackets never makes two claims of one."""
    world = new_world(rng)
    for first in list(claims(world, rng, rng.randint(1, 3))):
        title = first.title
        first.title = f"{title} {rng.choice(LABELS)}".strip()
        for _ in range(rng.randint(0, 2)):
            other = copy.copy(first)
            other.then, other.now = levels(rng)
            other.title = f"{rng.choice(LABELS)} {title}".strip()
            world.listings.append(other)
    return world


def counts_beside_meetings(rng: random.Random) -> World:
    """All that is said about one meeting is one claim, and how often is another."""
    world = new_world(rng)
    world.entities = {1: {"id": 1, "kind": "organisation", "canonical_name": BANK}}
    world.anchors = {1: ("1", f"markets about the {BANK}")}
    for _ in range(rng.choice((2, 2, 2, 2, 3))):
        then, now = levels(rng)
        if rng.random() < 0.4:
            kind = rng.randrange(len(COUNTED))
            claim, title = 100 + kind, rng.choice(COUNTED[kind])
        else:
            claim = rng.choice((3, 12))
            title = rng.choice(ONE_MEETING).replace("#", calendar.month_name[claim])
            if claim == 12 and rng.random() < 0.3:
                title = "Fed funds rate at the end of 2024: above 4%?"
        world.listings.append(Listing(claim, title, then, now, source=world.source))
    return world


def terms_of_office(rng: random.Random) -> World:
    """The end of a term is a date, so it makes no other claim of the same act."""
    world = new_world(rng)
    found = []
    acts = rng.sample(range(len(ACTS)), 2)
    for _ in range(rng.randint(2, 4)):
        act = rng.choice(acts)
        then, now = levels(rng)
        title = f"Will Ada Poole {ACTS[act]} {rng.choice(TERMS)}".strip() + "?"
        found.append(Listing(act, title, then, now, source=world.source))
    return about_a_story(world, *found)


def two_subject_titles(rng: random.Random) -> World:
    """A title about two places is told under each, unless all of them name both."""
    world = new_world(rng)
    world.entities = {
        i: {"id": i, "kind": "place", "canonical_name": name}
        for i, name in enumerate(PLACES, 1)
    }
    world.anchors = {
        i: (str(i), f"markets about {name}") for i, name in enumerate(PLACES, 1)
    }
    world.alike = (1, 2, 3)
    pairs = ((1, 2), (1, 2), (1, 3), (2, 3), (1,), (2,))
    for number in range(rng.choice((2, 2, 2, 3, 4, 5))):
        about = rng.choice(pairs)
        names = [PLACES[i - 1] for i in about]
        if len(about) == 2:
            what = rng.randrange(len(TO_EACH_OTHER))
            title = f"Will {names[0]} {TO_EACH_OTHER[what]} {names[1]}?"
        else:
            what = 10 + rng.randrange(len(ALONE))
            title = f"Will {names[0]} {ALONE[what - 10]}?"
        then, now = levels(rng)
        world.links[10 + number] = list(about)
        claim = 100 * what + 10 * about[0] + about[-1]
        world.listings.append(
            Listing(
                claim,
                title,
                then,
                now,
                source=world.source,
                subject=10 + number,
                also=about,
            )
        )
    return world


def exclusive_field(rng: random.Random) -> World:
    """The answers of a one-winner field share 100, and each has its own history."""
    world = new_world(rng)
    claims(world, rng, rng.randint(1, 2))
    first = rng.randint(10, 60)
    second = rng.randint(10, 85 - first)
    size = rng.choice((3, 4, 5, 8, 9))
    then, now = (first, second), (first + size, second - size)
    if rng.random() < 0.5:
        then, now = now, then
    world.listings.append(
        Listing(
            400,
            "Who will lead the {s} in scoring?",
            then[0],
            now[0],
            source=world.source,
            answer=ANSWERS[0],
            rivals=[(then[1], now[1]), (100 - sum(then), 100 - sum(now))],
            row={"mutually_exclusive": True},
        )
    )
    return world


def same_name(rng: random.Random) -> World:
    """Two clubs with one name, and markets that name both of them."""
    world = new_world(rng)
    for listing in claims(world, rng, rng.randint(1, 5)):
        listing.subject = rng.choice((0, 1, 1, 2, 2))
        listing.also = () if listing.subject else (1, 2)
    world.alike = (1, 2)
    world.links[2] = [2]
    world.anchors[2] = ("2", world.anchors[1][1])
    return world


def other_anchors(rng: random.Random) -> World:
    world = new_world(rng)
    kind = rng.choice(("competition", "competition_key", "story_key", "cluster"))
    for listing in claims(world, rng, rng.randint(1, 4)):
        if kind == "competition_key":
            listing.meta = {"competition_key": "cup"}
        elif kind != "competition":
            name = "story_key" if kind == "story_key" else "story_cluster_id"
            listing.meta = {name: "draft"}
    world.links[1] = [3] if kind == "competition" else []
    world.entities[3] = {"id": 3, "kind": "competition", "canonical_name": "Cup 40"}
    world.anchors[1] = {
        "competition": ("3", "Cup 40 markets"),
        "competition_key": ("key:cup", "markets in one competition"),
        "story_key": ("key:draft", "markets on one story"),
        "cluster": ("cluster:draft", "markets on one story"),
    }[kind]
    return world


def both_venues(rng: random.Random) -> World:
    """Every claim is on both venues, often at the same levels as the others."""
    world = new_world(rng)
    pair = levels(rng, (7, 9, 14))
    claims(world, rng, rng.randint(1, 4), [pair] * 4)
    for first in list(world.listings):
        twin = copy.copy(first)
        twin.title, twin.source = TOPICS[first.claim][1], other_venue(first.source)
        twin.then, twin.now = near(rng, pair, 2) or pair
        world.listings.append(twin)
    return world


def two_anchors(rng: random.Random) -> World:
    """A club and a story. The story is told too only when it has other claims."""
    world = new_world(rng)
    world.anchors[3] = ("key:draft", "markets on one story")
    world.links[3] = []
    for listing in claims(world, rng, rng.randint(1, 4)):
        listing.meta = {"story_key": "draft"}
        listing.subject, listing.also = rng.choice(((1, (3,)), (1, (3,)), (3, ())))
        if rng.random() < 0.3:
            # Only the twin on the other venue has the story.
            twin = copy.copy(listing)
            twin.title = TOPICS[listing.claim][1]
            twin.source = other_venue(listing.source)
            world.listings.append(twin)
            listing.meta, listing.also = {}, ()
            listing.subject = twin.subject = 1
            twin.also = (3,)
    return world


def uneven_links(rng: random.Random) -> World:
    """One story, and one claim in it that is linked to the club on one venue only."""
    world = new_world(rng)
    world.anchors[3] = ("key:draft", "markets on one story")
    world.links[3] = []
    one, two = near_pair(rng, 10)
    for listing in claims(world, rng, rng.randint(1, 2), [one, levels(rng)]):
        listing.also = (3,)
    add_twin(world, rng, two, TOPICS[world.listings[0].claim][1])
    world.listings[-1].subject = 3
    for listing in world.listings:
        listing.meta = {"story_key": "draft"}
    return world


def still_middle(rng: random.Random) -> World:
    """Two markets are one claim only through a third one, which hardly moved."""
    world = new_world(rng)
    pairs = [levels(rng, (5, 7, 9, 13)), levels(rng), levels(rng)]
    first, second, *_ = claims(world, rng, rng.randint(2, 3), pairs)
    still = copy.copy(second)
    still.then = first.then
    still.now = first.then + (3 if first.now > first.then else -3)
    joined = rng.random() < 0.7
    first.meta = {"twin_equivalence_id": "t"}
    still.meta = {"twin_equivalence_id": "t" if joined else "u"}
    if joined:
        first.claim = second.claim
    world.listings.append(still)
    return world


def spelled(rng: random.Random, figure: int, year: int, month: int) -> tuple[str, str]:
    """One number and one month, each in one of the ways venues write them."""
    name = calendar.month_name[month]
    last = calendar.monthrange(year, month)[1]
    dates = [f"{name} {year}", f"{name} {last}, {year}", f"{name[:3]} {last}, {year}"]
    if month == 12:
        dates += [str(year), f"the end of {year}"]
    thousands = (
        f"${figure}k",
        f"${figure},000",
        f"{figure} thousand",
        f"{figure}000.0",
    )
    return rng.choice(thousands), rng.choice(dates)


def spellings(rng: random.Random) -> World:
    """Rungs and deadlines of one ladder. Equal ones on two venues must agree."""
    world = new_world(rng)
    others = claims(world, rng, 1, [levels(rng)])
    figures, years = rng.choice((((100,), (2024,)), ((80, 100), (2024, 2025))))
    sides = []
    for venue in (world.source, other_venue(world.source)):
        rung = rng.choice(figures), rng.choice(years), rng.choice((6, 12, 12))
        figure, date = spelled(rng, *rung)
        then, now = levels(rng)
        title = f"Will the {{s}} be worth more than {figure} by {date}?"
        sides.append(Listing(100, title, then, now, source=venue, exact=rung))
    world.listings = [*others, *sides]
    return world


def unlinked_twin(rng: random.Random) -> World:
    """The twin that contradicts a mover has no link to its subject."""
    world = twins_disagree(rng)
    world.links[4] = []
    world.listings[-1].subject = 4
    return world


#: A subject as storage has it, and how the sentence must say it.
SUBJECTS = (
    ("Delta Air Lines", "company", "markets about Delta Air Lines"),
    ("United States", "place", "markets about the United States"),
    ("Federal Reserve", "organisation", "markets about the Federal Reserve"),
    ("Italy", "place", "markets about Italy"),
    ("KalshiEX LLC", "company", "markets about one subject"),
    ("bet365", "organisation", "markets about one subject"),
    ("PrizePicks", "company", "markets about one subject"),
    ("Fan Favorites", "organisation", "markets about one subject"),
)


def names_and_labels(rng: random.Random) -> World:
    """Subjects that need care, and single answers that the title says or does not."""
    world = new_world(rng)
    name, kind, phrase = rng.choice(SUBJECTS)
    world.entities = {1: {"id": 1, "kind": kind, "canonical_name": name}}
    world.anchors = {1: ("1", phrase)}
    for listing in claims(world, rng, rng.randint(1, 4)):
        topic = TOPICS[listing.claim][1].replace("{s}", name)
        listing.answer = rng.choice(ANSWERS)
        said = rng.random() < 0.5
        listing.title = f"{topic} with {listing.answer}" if said else topic
        label = listing.title if said else f"{topic}: {listing.answer}"
        world.labels[listing.title] = label
    return world


# ── things that break a move ───────────────────────────────────────────────


def set_price(point: dict[str, Any], like: dict[str, Any]) -> None:
    point.update({k: like[k] for k in ("probability", "yes_bid", "yes_ask")})


PRICE = ("probability", "yes_bid", "yes_ask")


def spike_among_wide_books(
    _row: dict, points: Points, cutoff: int, _rng: random.Random
) -> None:
    """A market that never moved, with one stale number at the cutoff and, well before
    it, the same number once more. Nobody quoted a tight book in between."""
    level, spike = (points[i]["probability"] for i in (0, cutoff))
    for i, point in enumerate(points):
        half = 0.06 if i > cutoff else 0.01
        point.update(priced(level, half))
    for i in (cutoff, len(points) - 1):
        points[i].update(priced(spike, 0.01))


def new_price_basis(row: dict, points: Points, cutoff: int, rng: random.Random) -> None:
    """The stored number went from the last trade to the middle of an unmoved book."""
    middle = rng.randint(8, 92) / 100
    trade = middle + rng.choice((-0.05, 0.05))
    for i, point in enumerate(points):
        point.update(priced(middle, 0.05 if i >= cutoff else 0.01))
        if i >= cutoff:
            point["probability"] = trade
    row["outcomes"][0].update({f"current_{k}": points[0][k] for k in PRICE})


def flicker_now(_row: dict, points: Points, cutoff: int, _rng: random.Random) -> None:
    for point in points[1:cutoff]:
        set_price(point, points[cutoff])


def flicker_cutoff(
    _row: dict, points: Points, cutoff: int, _rng: random.Random
) -> None:
    for point in (*points[:cutoff], *points[cutoff + 1 :]):
        set_price(point, points[0])


def round_trip(_row: dict, points: Points, cutoff: int, rng: random.Random) -> None:
    """Up and back inside the window: both ends are where they started."""
    inside = [dict(p) for p in points[:cutoff]]
    for point in points:
        set_price(point, points[cutoff])
    if len(inside) > 2:
        set_price(points[rng.randrange(1, cutoff)], inside[0])
    _row["outcomes"][0].update(
        {f"current_{k}": points[0][k] for k in ("probability", "yes_bid", "yes_ask")}
    )


def at_an_end(**patch: Any) -> Callable[[dict, Points, int, random.Random], None]:
    def flaw(_row: dict, points: Points, cutoff: int, rng: random.Random) -> None:
        points[rng.choice((0, cutoff))].update(patch)

    return flaw


def wide_end(_row: dict, points: Points, cutoff: int, rng: random.Random) -> None:
    point = points[rng.choice((0, cutoff))]
    p = point["probability"]
    low = max(0.001, min(p - 0.06, 0.86))
    point.update(yes_bid=low, yes_ask=low + 0.13)


def decided_end(_row: dict, points: Points, cutoff: int, rng: random.Random) -> None:
    p = rng.choice((0.004, 0.0149, 0.9851, 0.997))
    points[cutoff].update(probability=p, yes_bid=p - 0.002, yes_ask=p + 0.002)


def on_the_row(**patch: Any) -> Callable[[dict, Points, int, random.Random], None]:
    def flaw(row: dict, _points: Points, _cutoff: int, _rng: random.Random) -> None:
        row.update(patch)

    return flaw


def in_metadata(key: str) -> Callable[[dict, Points, int, random.Random], None]:
    def flaw(row: dict, _points: Points, _cutoff: int, _rng: random.Random) -> None:
        row["market_metadata"][key] = "2024-07-15T11:00:00+00:00"

    return flaw


def on_the_answer(**patch: Any) -> Callable[[dict, Points, int, random.Random], None]:
    def flaw(row: dict, _points: Points, _cutoff: int, _rng: random.Random) -> None:
        row["outcomes"][0].update(patch)

    return flaw


def no_opening(_row: dict, points: Points, cutoff: int, _rng: random.Random) -> None:
    del points[cutoff:]


def stale_opening(_row: dict, points: Points, cutoff: int, rng: random.Random) -> None:
    for point in points[cutoff:]:
        point["captured_at"] -= timedelta(hours=73, minutes=rng.randint(0, 500))


def stale_now(_row: dict, points: Points, _cutoff: int, rng: random.Random) -> None:
    for point in points:
        point["captured_at"] -= timedelta(hours=3, minutes=rng.randint(1, 500))


def other_bookmaker(
    _row: dict, points: Points, cutoff: int, rng: random.Random
) -> None:
    changed = points[:cutoff] if rng.random() < 0.3 else points[cutoff:]
    for point in changed:
        point["bookmaker"] = rng.choice((None, "draftkings", "KALSHI"))


def other_shown_number(row: dict, _points: Points, _c: int, rng: random.Random) -> None:
    answer = row["outcomes"][0]
    p = answer["current_probability"]
    moved = p + rng.choice((0.011, 0.02, 0.03)) * (1 if p < 0.5 else -1)
    answer.update(
        current_probability=moved,
        current_yes_bid=moved - 0.005,
        current_yes_ask=moved + 0.005,
    )


BAD_ENDS = (
    (at_an_end(yes_bid=0.0), "no_book"),
    (at_an_end(yes_bid=None), "no_book"),
    (at_an_end(yes_ask=None), "no_book"),
    (at_an_end(yes_ask=1.0), "no_book"),
    (at_an_end(probability=float("nan")), "bad_price"),
    (at_an_end(probability=True), "bad_price"),
    (at_an_end(probability=1.4), "bad_price"),
    (wide_end, "wide_book"),
    (decided_end, "decided"),
)
CLOSED = (
    (on_the_row(status="resolved"), "not_open"),
    (on_the_row(settled_at=NOW), "not_open"),
    (on_the_row(resolution_date=NOW), "expired"),
    (on_the_row(expiration_time=NOW - timedelta(minutes=1)), "expired"),
    (on_the_row(event_id=7), "game_linked"),
    (on_the_row(source="odds_api"), "unsupported_source"),
    (in_metadata(VENUE_SETTLED_KEY), "venue_settled"),
    (in_metadata(BOOK_REFUSED_KEY), "book_refused"),
    (on_the_answer(is_winner=True), "graded"),
    (on_the_answer(resolution_source="api_settlement"), "graded"),
    (on_the_answer(name="No"), "no_side"),
)
OUT_OF_TIME = (
    (no_opening, "no_cutoff_reading"),
    (stale_opening, "stale_cutoff_reading"),
    (stale_now, "stale_now_reading"),
)


def broken(*flaws: tuple[Callable, str | None]) -> Callable[[random.Random], World]:
    """One claim is broken. One to three others next to it are healthy."""

    def build(rng: random.Random) -> World:
        world = new_world(rng)
        listings = claims(world, rng, rng.randint(2, 4))
        listings[0].flaw, listings[0].reason = rng.choice(flaws)
        return world

    return build


# ── things that must make no difference ────────────────────────────────────


def noisy_points(points: Points, cutoff: int, rng: random.Random) -> None:
    """Missed polls, other bookmakers, undated rows, the future, a number that cannot be
    read, and a poll of the same level without a book."""
    last = points[0]["captured_at"]
    bookmaker = points[0]["bookmaker"]

    def extra(at: Any, p: Any, book: Any = bookmaker, **prices: Any) -> dict:
        row = {"captured_at": at, "probability": p, "bookmaker": book}
        return {**row, "yes_bid": 0.5, "yes_ask": 0.52, **prices}

    middle = points[1]["captured_at"] + timedelta(seconds=30)
    points.extend(
        rng.sample(
            [
                extra(last + timedelta(seconds=20), None),
                extra(last + timedelta(seconds=20), 0.51, "draftkings"),
                extra(NOW + timedelta(minutes=1), 0.51),
                extra(None, 0.51),
                extra(datetime(2024, 7, 15, 11), 0.51),
                extra(middle + timedelta(seconds=1), float("inf")),
                {**points[1], "captured_at": middle, "yes_bid": None},
                dict(points[0]),
                dict(points[cutoff]),
            ],
            4,
        )
    )


def noise(rng: random.Random) -> World:
    world = movers(rng)
    for listing in world.listings:
        listing.noise = noisy_points
    return world


def fold(points: Points, listing: Listing) -> None:
    """Keep the first poll of each level, with how long and how often it was seen."""
    after = listing.polls_after
    kept = []
    for run in (points[:after], points[after:]):
        seen = {"valid_until": run[0]["captured_at"], "reading_count": len(run)}
        kept.append({**run[-1], **seen})
    points[:] = kept


def folded(rng: random.Random) -> World:
    world = small_moves(rng) if rng.random() < 0.5 else movers(rng)
    for listing in world.listings:
        listing.folded = True
    return world


BUILDERS: dict[str, Callable[[random.Random], World]] = {
    "movers": movers,
    "small_moves": small_moves,
    "more_than_six": more_than_six,
    "two_venues": two_venues,
    "twins_disagree": twins_disagree,
    "mirror_claims": mirror_claims,
    "ladder": ladder,
    "one_board": one_board,
    "joined_by_id": joined_by_id,
    "one_per_venue": one_per_venue,
    "late_twins": late_twins,
    "undated_twins": undated_twins,
    "named_sides": named_sides,
    "meetings": meetings,
    "rivals": rivals,
    "gap_across_cutoff": gap_across_cutoff,
    "bracket_labels": bracket_labels,
    "counts_beside_meetings": counts_beside_meetings,
    "terms_of_office": terms_of_office,
    "two_subject_titles": two_subject_titles,
    "exclusive_field": exclusive_field,
    "same_name": same_name,
    "other_anchors": other_anchors,
    "both_venues": both_venues,
    "two_anchors": two_anchors,
    "uneven_links": uneven_links,
    "still_middle": still_middle,
    "spellings": spellings,
    "unlinked_twin": unlinked_twin,
    "names_and_labels": names_and_labels,
    "spike_among_wide_books": broken((spike_among_wide_books, "unconfirmed_cutoff")),
    "new_price_basis": broken((new_price_basis, "basis_changed")),
    "flicker_now": broken((flicker_now, "unconfirmed_now")),
    "flicker_cutoff": broken((flicker_cutoff, "unconfirmed_cutoff")),
    "round_trip": broken((round_trip, None)),
    "bad_end": broken(*BAD_ENDS),
    "closed": broken(*CLOSED),
    "out_of_time": broken(*OUT_OF_TIME),
    "other_bookmaker": broken((other_bookmaker, None)),
    "other_shown_number": broken((other_shown_number, "not_the_shown_number")),
    "noise": noise,
    "folded": folded,
}
ALL_WINDOWS = "all_windows"


# ── facts into rows ────────────────────────────────────────────────────────


def priced(p: float, half: float) -> dict[str, float]:
    return {"probability": p, "yes_bid": p - half, "yes_ask": p + half}


def priced_answer(
    world: World,
    listing: Listing,
    ids: tuple[int, int],
    label: str,
    levels: tuple[int, int],
    rng: random.Random,
) -> tuple[dict[str, Any], Points]:
    """One answer and its stored polls, newest first. The market row shows the newest.

    The blur on a price never changes its printed percent. The answers of a field have
    none, so that they add up to exactly 100.
    """
    blur = 0.0 if listing.rivals else 0.0045
    points = [
        {
            "captured_at": NOW - timedelta(minutes=minutes),
            "bookmaker": listing.source,
            **priced(
                levels[i < listing.polls_after] / 100 + rng.uniform(-blur, blur),
                listing.half_spread,
            ),
        }
        for i, minutes in enumerate(world.polls)
        if listing.was_polled(i)
    ]
    row = {
        "id": ids[1],
        "market_id": ids[0],
        "team_id": None,
        "name": label,
        "is_winner": None,
        "resolution_source": None,
        "current_probability": points[0]["probability"],
        "current_yes_bid": points[0]["yes_bid"],
        "current_yes_ask": points[0]["yes_ask"],
    }
    return row, points


def market_row(
    world: World, listing: Listing, mid: int, answers: list[dict[str, Any]]
) -> dict[str, Any]:
    links = {"title": world.links[listing.subject], "options": []}
    row = {
        "id": mid,
        "source": listing.source,
        "name": listing.title,
        "group_id": None,
        "mutually_exclusive": True,
        "status": "open",
        "resolution_date": NOW + timedelta(days=listing.ends),
        "expiration_time": None,
        "market_metadata": {**listing.meta, ENTITY_LINKS_METADATA_KEY: links},
        "outcomes": answers,
        **listing.row,
    }
    return {**row, "volume_24h": listing.volume} if listing.volume else row


def render(
    world: World, rng: random.Random
) -> tuple[list[dict[str, Any]], dict[int, Points]]:
    rows: dict[int, dict[str, Any]] = {}
    readings: dict[int, Points] = {}
    for number, listing in enumerate(world.listings):
        listing.title = listing.title.replace(
            "{s}", world.entities[1]["canonical_name"]
        )
        mid, oid = ids(world, number)
        names = (listing.answer, *ANSWERS[1:])
        answers = []
        for place, pair in enumerate([(listing.then, listing.now), *listing.rivals]):
            row, points = priced_answer(
                world, listing, (mid, oid + place), names[place], pair, rng
            )
            answers.append(row)
            readings[oid + place] = points
        if mid in rows:
            rows[mid]["outcomes"].extend(answers)
        else:
            rows[mid] = market_row(world, listing, mid, answers)
        if listing.flaw:
            listing.flaw(rows[mid], readings[oid], world.cutoff_index, rng)
        if listing.folded:
            fold(readings[oid], listing)
        if listing.noise:
            listing.noise(readings[oid], world.cutoff_index, rng)
    return list(rows.values()), readings


def ids(world: World, number: int) -> tuple[int, int]:
    """Market and answer id. The answers of one board share its market id."""
    listing = world.listings[number]
    oid = (number + 1) * 10
    if listing.row.get("board"):
        number = next(
            i for i, other in enumerate(world.listings) if other.row.get("board")
        )
    return number + 1, oid


# ── facts into the expected answer ─────────────────────────────────────────


def at(minutes: int) -> str:
    return (NOW - timedelta(minutes=minutes)).isoformat()


def contradicted(world: World) -> set[int]:
    """Claims that two listings say in exactly the same way and cannot both be right."""
    found = set()
    for mover in world.listings:
        for twin in world.listings:
            if (
                mover.is_mover()
                and mover.is_seen_twice()
                and twin.flaw is None
                and twin.is_seen_twice()
                and (twin.source != mover.source or twin.mirror != mover.mirror)
                and same_thing(mover, twin)
            ):
                was, now = mover.as_yes()
                twin_was, twin_now = twin.as_yes()
                half_way = world.polls[mover.polls_after - 1]
                has_seen = world.polls[twin.late] < half_way
                opposite = (now - was) * (twin_now - twin_was) < 0
                if (
                    abs(was - twin_was) > GAP
                    or (has_seen and abs(now - twin_now) > GAP)
                    or (opposite and (has_seen or twin.is_mover()))
                ):
                    found.add(mover.claim)
    return found


def same_thing(one: Listing, two: Listing) -> bool:
    if one.dated and two.dated:
        return one.exact is not None and one.exact == two.exact
    return one.claim == two.claim and abs(one.ends - two.ends) <= 7


def movers_about(world: World, subject: int) -> list[int]:
    return [
        number
        for number, listing in enumerate(world.listings)
        if listing.is_mover() and listing.is_seen_twice() and listing.is_about(subject)
    ]


def chosen_on(
    world: World, venue: str, subject: int, liquidity: Callable[[int], tuple]
) -> list[tuple[int, list[int]]]:
    """The listing that stands for each claim of one venue, and the markets of its
    twins on both."""
    wrong = contradicted(world)
    by_claim: dict[int, list[int]] = {}
    for number in movers_about(world, subject):
        if world.listings[number].claim not in wrong:
            by_claim.setdefault(world.listings[number].claim, []).append(number)
    chosen = []
    for group in by_claim.values():
        own = [n for n in group if world.listings[n].source == venue]
        if not own:
            continue
        # The best market stands for the claim, and there the answer that moved most.
        best_market = ids(world, min(own, key=liquidity))[0]
        best = min(
            (n for n in own if ids(world, n)[0] == best_market),
            key=lambda n: (-world.listings[n].size, liquidity(n)),
        )
        twins = {ids(world, n)[0] for n in group} - {ids(world, best)[0]}
        chosen.append((best, sorted(twins)))
    return chosen


def shares_two_subjects(world: World, subject: int, numbers: list[int]) -> bool:
    """Nothing says which of two subjects is meant when all of them name both."""
    found = [world.listings[n] for n in numbers]
    common = [s for s in world.alike if all(one.is_about(s) for one in found)]
    return subject in common and len(common) > 1


def expected_refusal(world: World, subject: int) -> str:
    """Why this subject has no ripple, when it has none."""
    numbers = movers_about(world, subject)
    found = [world.listings[n] for n in numbers]
    rivals_too = sum(
        abs(now - then) >= FLOOR for one in found for then, now in one.rivals
    )
    if len(found) + rivals_too < 2:
        return "one_mover"
    left = {one.claim for one in found} - contradicted(world)
    if len(left) > 1 and shares_two_subjects(world, subject, numbers):
        return "no_anchor"
    return "one_per_venue" if len(left) > 1 else "one_claim"


def expected_ripple(world: World, subject: int) -> dict[str, Any] | None:
    """The whole answer for one subject, from the facts."""

    def liquidity(number: int) -> tuple:
        """Most traded, then the tightest book, then the lowest id."""
        listing = world.listings[number]
        return (-listing.volume, listing.half_spread, *ids(world, number))

    told = [chosen_on(world, venue, subject, liquidity) for venue in VENUES]
    # The venue with the most claims, then the largest move, then the first one.
    lead = [max((world.listings[n].size for n, _ in one), default=0) for one in told]
    best = min((0, 1), key=lambda i: (-len(told[i]), -lead[i], i))
    chosen = told[best]
    if len(chosen) < 2 or shares_two_subjects(world, subject, [n for n, _ in chosen]):
        return None
    chosen.sort(key=lambda c: (-world.listings[c[0]].size, liquidity(c[0])))
    shown, more = chosen[:6], max(0, len(chosen) - 6)

    found = [expected_mover(world, number, twins) for number, twins in shown]
    sizes = [world.listings[number].size for number, _ in shown]
    halves = [world.polls[world.changed(world.listings[n])] for n, _ in shown]
    signs = {world.listings[n].now > world.listings[n].then for n, _ in shown}
    parts = {
        "synchrony": round(1 - (max(halves) - min(halves)) / (world.hours * 60), 4),
        "evenness": round(sum(sizes) / len(sizes) / max(sizes), 4),
        "breadth": round(min(6, len(chosen)) / 6, 4),
    }
    anchor_id, phrase = world.anchors[subject]
    span = "hour" if world.hours == 1 else f"{world.hours} hours"
    summary = f"{COUNTS[len(chosen)]} {phrase} moved in the last {span}."
    for mover in found:
        before, after = mover["cutoff_pct"], mover["now_pct"]
        summary += f' "{mover["label"]}" went from {before}% to {after}%.'
    if more:
        summary += f" {COUNTS[more]} more moved too."
    return {
        "claims": {world.listings[number].claim for number, _ in chosen},
        "anchor": anchor_id,
        "window": f"{world.hours}h",
        "movers": found,
        "more_markets": more,
        "directions": "mixed" if len(signs) == 2 else "up" if True in signs else "down",
        "coherence_parts": parts,
        "coherence_score": round(
            parts["synchrony"] / 2 + parts["evenness"] / 4 + parts["breadth"] / 4, 4
        ),
        "summary": summary,
    }


def opening_poll(world: World, listing: Listing) -> int:
    """Minutes ago of the last poll that is known to be before the window."""
    if listing.folded and listing.polls_after < world.cutoff_index:
        # The folded row goes on into the window, so only its first poll has a date.
        return world.polls[-1]
    return world.polls[world.opening(listing)]


def expected_mover(world: World, number: int, twins: list[int]) -> dict[str, Any]:
    listing = world.listings[number]
    mid, oid = ids(world, number)
    label = listing.title
    if label in world.labels:
        label = world.labels[label]
    elif listing.answer != "Yes":
        label += (" " if label.endswith("?") else ": ") + listing.answer
    return {
        "market_id": mid,
        "outcome_id": oid,
        "label": label,
        "cutoff_pct": listing.then,
        "now_pct": listing.last,
        "delta_pts": listing.last - listing.then,
        "cutoff_reading_at": at(opening_poll(world, listing)),
        "now_reading_at": at(world.polls[listing.late]),
        "half_move_at": at(world.polls[world.changed(listing)]),
        "absorbed_market_ids": twins,
    }


def as_facts(ripple: MarketRipple) -> dict[str, Any]:
    body = ripple.to_dict()
    return {
        "anchor": body["anchor_entity"]["id"],
        "movers": [body["lead_mover"], *body["companion_movers"]],
        **{
            key: body[key]
            for key in (
                "window",
                "more_markets",
                "directions",
                "coherence_parts",
                "coherence_score",
                "summary",
            )
        },
    }


BANNED = re.compile(
    r"question|odds|\bbet|wager|parlay|\bline|favou?rite|because|\bafter\b|driven by"
    r"|due to|spark|on news|kalshi|polymarket|[—–]",
    re.IGNORECASE,
)


def check_every_promise(result: RippleResult) -> None:
    """What must hold for any ripple, whatever the world."""
    for ripple in result.ripples:
        assert verify_summary(ripple)
        assert 2 <= len(ripple.movers) <= 6
        assert 0 <= ripple.coherence_score <= 1
        ours = re.sub(r'"[^"]*"|Delta Air Lines', "", ripple.summary)
        assert not BANNED.search(ours)
        assert len({m.market_id for m in ripple.movers}) == len(ripple.movers)
        for mover in ripple.movers:
            assert abs(mover.now_pct - mover.cutoff_pct) >= FLOOR
            assert 1 < min(mover.cutoff_pct, mover.now_pct)
            assert max(mover.cutoff_pct, mover.now_pct) < 99
            assert mover.cutoff_reading_at <= ripple.cutoff_at < mover.half_move_at
            assert mover.half_move_at <= mover.now_reading_at <= ripple.as_of


def shuffled(
    rows: list[dict], readings: dict[int, Points], rng: random.Random
) -> tuple[list[dict], dict[int, Points]]:
    rows = rng.sample(rows, len(rows))
    keys = rng.sample(sorted(readings), len(readings))
    return rows, {k: rng.sample(readings[k], len(readings[k])) for k in keys}


def run_one_window(category: str, rng: random.Random, number: int) -> bool:
    world = BUILDERS[category](rng)
    inside = world.cutoff_index
    for listing in world.listings:
        listing.polls_after = rng.randint(2, inside)
        if listing.gap:
            # Often the change is hidden by the gap, so that no poll shows the old level.
            listing.polls_after = rng.choice((listing.polls_after, inside))
            listing.unknown = world.hides_the_change(listing)
            listing.reason = "stale_cutoff_reading" if listing.unknown else None
    boards = [item for item in world.listings if item.row.get("board")]
    for listing in boards:
        listing.volume = 0
    rows, readings = render(world, rng)
    before = copy.deepcopy((rows, readings)) if number % 50 == 0 else None

    def detect() -> RippleResult:
        mixed, polls = shuffled(rows, readings, rng)
        return detect_ripples(
            mixed, polls, now=NOW, window_hours=world.hours, entities=world.entities
        )

    result = detect()
    expected: list[dict[str, Any]] = []
    told: list[set[int]] = []
    # The club comes before the story. One set of claims is told once.
    for subject in world.anchors:
        ripple = expected_ripple(world, subject)
        if ripple is None:
            reason = expected_refusal(world, subject)
            if movers_about(world, subject):
                assert result.refusals.get(reason), (category, number, reason)
        elif ripple["claims"] not in told:
            told.append(ripple.pop("claims"))
            expected.append(ripple)
    found = {ripple.anchor_entity.id: as_facts(ripple) for ripple in result.ripples}
    assert found == {r["anchor"]: r for r in expected}, (category, number)
    for listing in world.listings:
        if listing.reason:
            assert result.refusals.get(listing.reason), (category, number, listing)
    check_every_promise(result)
    if number % 20 == 0:
        assert json.dumps(detect().to_dict()) == json.dumps(result.to_dict())
    if before is not None:
        assert (repr(rows), repr(readings)) == tuple(map(repr, before))
    return bool(expected)


#: Minutes ago a claim changed, for each window that is the first to show it.
CHANGED = {1: (50, 59), 6: (130, 300), 24: (430, 1300)}


def run_all_windows(rng: random.Random, number: int) -> bool:
    """Claims that changed at different times, and the shortest window of each set."""
    first = rng.randint(1, 4)
    world = new_world(rng, hours=24)
    world.polls = [first + 15 * k for k in range(9)]
    world.polls += [first + 180 + 60 * k for k in range(28)]
    listings = claims(world, rng, rng.choice((1, 1, 2, 3, 3, 4, 5, 9)))
    windows = {}
    for listing in listings:
        hours = rng.choice((1, 6, 24))
        changed = rng.randint(*CHANGED[hours])
        listing.polls_after = sum(minutes < changed for minutes in world.polls)
        windows[listing.title.replace("{s}", world.entities[1]["canonical_name"])] = (
            hours
        )
    rows, readings = render(world, rng)
    expected: dict[frozenset[str], str] = {}
    for hours in (1, 6, 24):
        titles = frozenset(
            t for t, shown_from in windows.items() if shown_from <= hours
        )
        if len(titles) >= 2:
            expected.setdefault(titles, f"{hours}h")
    mixed, polls = shuffled(rows, readings, rng)
    result = detect_ripples_all_windows(mixed, polls, now=NOW, entities=world.entities)
    assert len(result.ripples) == len(expected), number
    for (titles, window), ripple in zip(expected.items(), result.ripples):
        assert ripple.window == window, number
        assert {m.label for m in ripple.movers}.issubset(titles), number
        assert len(ripple.movers) + ripple.more_markets == len(titles), number
    check_every_promise(result)
    return bool(expected)


def run_overfull_field(rng: random.Random, number: int) -> bool:
    """The prices of a one-winner field add up to more than 100, so its page shrinks
    them. The answer that moved most is shown with its page's numbers, or none is."""
    world = new_world(rng)
    claims(world, rng, 1)
    rise = rng.randint(12, 30)
    main = rng.randint(10, 30), 0
    main = main[0], main[0] + rise
    drop = rng.randint(0, rise // 2)
    rivals = [(rng.randint(40, 60), 0), (rng.randint(36, 50), 0)]
    rivals = [(then, then - part) for (then, _), part in zip(rivals, (drop, rise // 3))]
    if rng.random() < 0.5:
        main, rivals = main[::-1], [pair[::-1] for pair in rivals]
    readable = rng.random() < 0.6
    world.listings.append(
        Listing(
            400,
            "Who will lead the {s} in scoring?",
            *main,
            source=world.source,
            answer=ANSWERS[0],
            rivals=rivals,
            flaw=None if readable else on_the_answer(current_yes_bid=0.0),
        )
    )
    rows, readings = render(world, rng)
    mixed, polls = shuffled(rows, readings, rng)
    result = detect_ripples(
        mixed, polls, now=NOW, window_hours=world.hours, entities=world.entities
    )
    check_every_promise(result)
    shown = [m for r in result.ripples for m in r.movers if m.market_id == 2]
    if not shown:
        assert not readable or result.refusals["not_the_shown_number"], number
        return False
    assert readable, number
    (mover,) = shown
    assert mover.label.endswith(ANSWERS[0]), number
    for end, printed in enumerate((mover.cutoff_pct, mover.now_pct)):
        total = sum(pair[end] for pair in (main, *rivals))
        # The page may move a share to the next whole percent, so that all make 100.
        assert abs(printed - 100 * main[end] / total) < 1, number
    return True


#: The kinds of world that are judged by rules of their own.
OTHER_RUNNERS = {ALL_WINDOWS: run_all_windows, "overfull_field": run_overfull_field}


def categories() -> Iterator[str]:
    names = [*BUILDERS, *OTHER_RUNNERS]
    for number in range(CASES):
        yield names[number % len(names)]


#: Kinds of world that must show a ripple sometimes and hold one back sometimes.
BOTH_WAYS = {*BUILDERS, *OTHER_RUNNERS} - {"movers", "more_than_six", "noise"}


def test_ten_thousand_worlds_match_their_facts():
    rng = random.Random(20240715)
    shown: Counter[str] = Counter()
    held_back: Counter[str] = Counter()
    for number, category in enumerate(categories()):
        if category in OTHER_RUNNERS:
            ripple = OTHER_RUNNERS[category](rng, number)
        else:
            ripple = run_one_window(category, rng, number)
        (shown if ripple else held_back)[category] += 1

    total = shown + held_back
    for name in total:
        print(
            f"{name:20} {total[name]:5} shown {shown[name]:5} not {held_back[name]:5}"
        )
    assert sum(total.values()) == CASES
    for name in (*BUILDERS, *OTHER_RUNNERS):
        assert total[name] >= CASES // (len(BUILDERS) + len(OTHER_RUNNERS)), name
        assert shown[name] >= 40, name
        if name in BOTH_WAYS:
            assert held_back[name] >= 40, name
