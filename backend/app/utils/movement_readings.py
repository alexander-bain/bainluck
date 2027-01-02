"""What a market's page prints now, and what it printed at an earlier moment.

Discover's two movement cards say "Up from 18% a week ago" beside "48%" and open a market page,
so both numbers have to be that page's own (#9878, #14071).

Now is the page itself: its serializer and its price screen run here on the stored rows.

Then is the last reading stored at or before the moment, because a page goes on showing the last
price it was given. A reading taken later says nothing about what it showed.

Only a price of one kind at both ends makes a move: the middle of a tight book, or a number from
a source that has no book. The last trade beside a wide book, and the middle of one, can both
jump while nobody has changed their mind.
"""

from __future__ import annotations

import logging
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from itertools import pairwise, product
from typing import Any, NamedTuple

from app.utils.container_member_rendered_percent import yes_percent_on_its_page
from app.utils.container_presentation import market_destination
from app.utils.cross_source_matching import same_question_tokens
from app.utils.duplicate_condition_outcomes import drop_duplicate_legs
from app.utils.feed_market_quality import is_empty_book_midpoint
from app.utils.folded_futures_snapshots import is_folded_confirmed_row
from app.utils.futures_categorization import _SPORT_KEY_TO_LEAGUE, detect_league
from app.utils.futures_league_key import resolve_futures_league_sport_key
from app.utils.futures_liveness import leg_is_graded
from app.utils.futures_unsupported_price import (
    field_names_two_favourites,
    price_is_an_unbacked_ask,
    price_is_unlocated_in_broken_field,
    row_carries_a_verdict,
    snapshot_price_is_unsupported,
    venue_reports_no_recent_trading,
)
from app.utils.game_nuggets import reader_league_name
from app.utils.market_display_name import (
    fill_market_display_name_blank,
    futures_reader_name,
)
from app.utils.market_staleness import expired_ladder_rungs, stale_observation_keys
from app.utils.market_team_sport import market_event_slug, market_league_sport_key
from app.utils.outcome_display import (
    drop_incoherent_near_certain,
    drop_unbacked_legs,
    is_field_outcome,
    is_placeholder_outcome_name,
)
from app.utils.plain_total_title import plain_total_title, total_title_sport
from app.utils.roundup_page_percent import book_columns, nobody_bids, whole_percent

logger = logging.getLogger(__name__)

#: A book at least this wide is not a price: its middle is a guess.
TIGHT_BOOK = 0.10
#: Equal readings on average this far apart, or closer, stand for the time between them.
RUN_GAP = timedelta(hours=6)
#: A venue is read every two hours. An answer not read for longer than this had no price, or the
#: venue was not read, and nobody can say which.
RIVAL_AGE = timedelta(hours=3)
#: A move is told once a reading this old shows it.
TOLD_AFTER = timedelta(hours=1)
#: Readings this close to each other come from one pass over a market.
_ONE_POLL = timedelta(minutes=1)
#: A poll of every market gives its readings the time at which it began to write, and stamps each
#: row when that is written: up to this long after.
_LATE_STAMP = timedelta(minutes=15)
#: Ids are given out in order, and a poll stores the new answers of a market one after the other.
#: On captured pages those of one poll are at most 50 apart. An answer that the venue added later
#: is 13,000 or more away from the others.
_STORED_TOGETHER = 1_000
#: With ``STREAM_HISTORY_KEEPALIVE`` on, the stream stores a price that stands still again when its
#: last point is a quarter of an hour old. The pass runs about once a minute. Only the stream's own
#: writers may import the module that sets this, so a test holds the two together.
_KEPT_ALIVE = timedelta(minutes=15) + 2 * _ONE_POLL
#: How many open markets count as traded: the first of the last day's volume, and the first of all
#: volume. Under these a venue's markets trade next to nothing.
MOST_TRADED = 2500
_OF_ONE_GAME, _AT_ONCE = 3, 2000
#: The sources that write one number for each answer, by the name their readings carry.
ONE_SOURCE = {
    "kalshi": "kalshi",
    "polymarket": "polymarket",
    "datagolf": "datagolf_model",
}

_EPS = 1e-6
#: Five points, the least that a card calls a move, and the slip of a rival that can change the
#: answer's share of 100 by as much as itself.
_A_MOVE, _A_SLIP = 0.05, 0.02
_BOOK = ("current_yes_bid", "current_yes_ask")
_VERDICT = ("is_winner", "resolution_source")
_LONG_AGO, _NEVER = (
    day.replace(tzinfo=timezone.utc) for day in (datetime.min, datetime.max)
)


def utc(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def chance(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0.0 <= number <= 1.0 else None


def shown_chance(probability: float, percent: int) -> float:
    """The chance behind a printed percent. A share of 100 is not the price it was made from."""
    return (
        round(probability, 6)
        if whole_percent(probability) == percent
        else percent / 100
    )


def kind_of_price(price: float | None, bid: float | None, ask: float | None) -> str:
    """How the source arrived at the number: ``tight``, ``loose`` or ``no_book``."""
    if bid is None and ask is None:
        return "no_book"
    if price is None or not bid or ask is None or ask - bid >= TIGHT_BOOK - _EPS:
        return "loose"
    return "tight" if bid - 0.01 <= price <= ask + 0.01 else "loose"


class Reading(NamedTuple):
    """One stored reading. ``until`` is set only when later readings said the same."""

    at: datetime
    book: str
    price: float
    bid: float | None
    ask: float | None
    last: float | None
    until: datetime | None
    #: Polymarket's stream stores a price with nothing beside it: the kind of the polls around it.
    nearby: str | None = None

    @property
    def seen(self) -> datetime:
        return self.until or self.at

    @property
    def refused(self) -> bool:
        """Whether the page would have printed no number for it."""
        return snapshot_price_is_unsupported(
            self.book, None, self.price, self.bid, self.ask, self.last
        ) or is_empty_book_midpoint(self.price, self.bid, self.ask)

    @property
    def by_stream(self) -> bool:
        """Kalshi's polls store the last trade beside every price, and its stream never does."""
        return self.nearby is not None or (self.book == "kalshi" and self.last is None)

    @property
    def kind(self) -> str:
        if self.refused:
            return "loose"
        return self.nearby or kind_of_price(self.price, self.bid, self.ask)


def readings_of(snapshots: Iterable[Any]) -> list[Reading]:
    """Stored snapshots in the order of time.

    A single row's ``valid_until`` only closes it. That of a run is its last reading, and the row
    stands for the time between only when the readings were taken often enough: two that are six
    days apart say nothing about those days.
    """
    found = []
    for snap in snapshots:
        if isinstance(snap, Reading):
            found.append(snap)
            continue
        at, price = utc(getattr(snap, "captured_at", None)), chance(
            getattr(snap, "probability", None)
        )
        book = str(getattr(snap, "bookmaker", "") or "").strip().lower()
        if at is None or price is None or not book:
            continue
        bid, ask, last = (
            chance(getattr(snap, side, None))
            for side in ("yes_bid", "yes_ask", "last_price")
        )
        reading = Reading(at, book, price, bid, ask, last, None)
        end = utc(snap.valid_until) if is_folded_confirmed_row(snap) else None
        if end is None:
            found.append(reading)
        elif (end - at) / (int(snap.reading_count) - 1) <= RUN_GAP:
            found.append(reading._replace(until=end))
        else:
            found += [reading, reading._replace(at=end)]
    found.sort(key=lambda reading: reading.at)
    bare = [
        place
        for place, r in enumerate(found)
        if r.book == "polymarket" and r.bid is r.ask is r.last is None
    ]
    polls = sorted(set(range(len(found))).difference(bare))
    for place in bare:
        after = bisect_right(polls, place)
        near = {
            found[poll].kind
            for poll in polls[max(after - 1, 0) : after + 1]
            if abs(found[poll].at - found[place].at) <= RIVAL_AGE
        }
        if near:
            kind = near.pop() if len(near) == 1 else "loose"
            found[place] = found[place]._replace(nearby=kind)
    return found


def verdict_came(
    price: float | None,
    changed_at: datetime | None,
    written_at: datetime | None,
    readings: Sequence[Reading],
) -> tuple[datetime, datetime]:
    """Until when an answer that is decided by now was surely open, and since when surely not.

    A verdict that moves the price to 0 or 1 is stamped with its moment. Without the stamp there
    are only the last reading of another price, the first of this one, and the row's own date.
    The hourly refresh of old markets writes no stamp, so the one on the row can be of an earlier
    change. Then the first reading of this price comes long after it.
    """
    if price not in (0.0, 1.0):
        price = changed_at = None  # this verdict left the price alone
    live = [place for place, reading in enumerate(readings) if reading.price != price]
    still = readings[live[-1]].seen if live else _LONG_AGO
    since = [reading.at for reading in readings[live[-1] + 1 if live else 0 :]][:1]
    if changed_at is not None and changed_at > still:
        if not since or since[0] <= changed_at + _LATE_STAMP:
            return changed_at, changed_at
    return still, min([*since, written_at or _NEVER])


def aged_out(written_at: datetime | None, newest: datetime) -> bool:
    """Whether the page held an answer back then, because its row had been left behind (#7537)."""
    return "it" in stale_observation_keys((("it", written_at), ("newest", newest)))


def may_have_aged_out(written_at: datetime | None, newest: datetime) -> bool:
    """The same when the newest row is known by its reading. Its stamp came up to a quarter of an
    hour later."""
    return aged_out(written_at, newest + _LATE_STAMP)


def last_by(own: Sequence[Reading], at: datetime) -> Reading | None:
    place = bisect_right(own, at, key=lambda r: r.at)
    return own[place - 1] if place else None


def newest_row(
    rows: Iterable[tuple[datetime | None, Reading | None]], at: datetime
) -> datetime:
    """When the newest row of a list had been written by ``at``. ``rows`` has the stamp of each and
    its last reading by then, which speaks for a row that was written again since."""
    written = [
        stamp if stamp and stamp <= at else min(last.seen, at)
        for stamp, last in rows
        if last or (stamp and stamp <= at)
    ]
    return max(written, default=at)


def _went_silent(own: Sequence[Reading], until: datetime) -> bool:
    """Whether the stream, which stores a price again that stands still, had stopped: it was gone."""
    last = own[-1].seen
    if until - last <= 2 * _KEPT_ALIVE:
        return False
    stream = [r for r in own if r.by_stream]
    return (
        bool(stream)
        and last - stream[-1].seen <= _KEPT_ALIVE
        and (
            any(r.until for r in stream)
            or any(
                a.price == b.price and b.at - a.seen <= _KEPT_ALIVE
                for a, b in pairwise(stream)
            )
        )
    )


def whole_polls(
    readings: Iterable[Sequence[Reading]],
) -> tuple[set[datetime], list[datetime]]:
    """The times at which a poll read the whole list, and the same with those at which one may have.

    The fast poll stores only a price that has changed. One that a poll stores again as it was
    comes from one that read every answer. When all but one have changed, that one stood still or
    had no price. Its next price tells. Polymarket's fast poll leaves out the last trade, and it
    takes no price away.
    """
    priced = [own for own in readings if own]
    polls = []
    for own in priced:
        traded = any(r.last is not None for r in own)
        polls.append(
            [r for r in own if r.last is not None or not (traded or r.by_stream)]
        )
    sure = {r.until for own in polls for r in own if r.until is not None}
    for own in priced:
        sure.update(
            b.at for a, b in pairwise(own) if a.price == b.price and not b.by_stream
        )
    maybe = set(sure)
    stored = Counter(r.at for own in polls for r in own)
    nearly_all = [at for at, count in stored.items() if count == len(priced) - 1]
    for own in priced if nearly_all else ():
        for before, after in pairwise(own):
            if after.price != before.price:
                maybe.update(at for at in nearly_all if before.seen < at < after.at)
    return sure, sorted(maybe)


def missed(seen: datetime, moment: datetime, whole: Sequence[datetime]) -> bool:
    """Whether a poll of the whole list found no price for an answer that was last read at ``seen``.

    That leaves no row, and on the page a dash.
    """
    place = bisect_right(whole, seen + _ONE_POLL)
    return place < len(whole) and whole[place] <= moment


def still_there(
    answer: Mapping[str, Any],
    own: Sequence[Reading],
    at: datetime,
    whole: Sequence[datetime],
    longest: timedelta = _NEVER - _LONG_AGO,
) -> bool:
    """Whether an answer's last price was there until ``at``, as its row now or its next reading says.

    ``whole`` are the polls of the whole list, and ``longest`` the time that may lie between two
    readings.
    """
    place = bisect_right(own, at, key=lambda r: r.at)
    if not place or own[place - 1].seen >= at:
        return bool(place)
    before, changed_at = own[place - 1], answer.get("changed_at") or _NEVER
    # The hourly refresh can keep a price whose last bid went away, and it leaves no stamp.
    bid_is_gone = before.bid and answer.get("current_yes_bid") == 0
    if (
        before.seen >= changed_at - _LATE_STAMP
        and before.price == answer.get("stored")
        and not bid_is_gone
    ):
        return True  # nothing has changed since this reading
    if place < len(own):
        until = own[place].at
    else:  # taken away since, and the stamp says when
        until = changed_at if answer.get("gone") and changed_at > at else _NEVER
    return (
        until <= at + RIVAL_AGE
        and until - before.seen <= longest
        and not missed(before.seen, max(at, until - _ONE_POLL), whole)
        and not _went_silent(own[:place], until)
    )


def came_and_went(
    prices: Sequence[tuple[datetime, float]], place: int, least: float = _A_MOVE
) -> float | None:
    """The price that the one at ``place`` had left, when the next reading or the next hour went
    back to it, at once or in steps. Of two such prices it is the one further away."""
    ways = []
    for right in range(place + 1, len(prices)):
        for left in range(place - 1, -1, -1):
            stood = prices[right][0] - prices[left + 1][0]
            if stood > timedelta(hours=1) and right > left + 2:
                break
            one, other = (prices[end][1] - prices[place][1] for end in (left, right))
            away = min(abs(one), abs(other))
            if (
                one * other > 0
                and away >= least - 1e-9
                and abs(one - other) <= max(0.02, 0.40 * away) + 1e-9
            ):
                ways.append((away, prices[left][1]))
    return max(ways)[1] if ways else None


def may_be_held_back(reading: Reading, two_favourites: bool) -> bool:
    """Whether the page of a list with one winner can have printed no number for this price.

    It prints no offer that nobody has taken (#7747), and the history does not say how much was
    traded. Nor does it print a price beside an empty book when two are above 50% (#7059).
    """
    bid, ask = reading.bid, reading.ask
    return price_is_an_unbacked_ask(
        reading.book,
        None,
        reading.price,
        bid,
        ask,
        reading.last or 0.0,
        has_trade_evidence=True,
        in_exclusive_field=True,
        volume_24h=0,
        volume_24h_at=reading.at,
        last_seen_at=reading.at,
    ) or (
        two_favourites
        and price_is_unlocated_in_broken_field(reading.book, None, bid, ask)
    )


def list_at(
    start: datetime,
    followed: Reading,
    tracked: int,
    answers: Sequence[Mapping[str, Any]],
    readings: Mapping[int, Sequence[Reading]],
    taken_off: Sequence[Mapping[str, Any]] = (),
    *,
    one_winner: bool = False,
) -> list[dict[str, Any]] | None:
    """The answers as the page of a card's answer listed them at ``start`` (``lines_at``), or None
    when nobody can say that this answer, ``tracked``, still had its last price, ``followed``.

    ``usual`` is the price that a rival had left for a single poll. The page did print the other.
    """
    theirs = {
        a["id"]: [r for r in readings.get(a["id"], ()) if r.book == followed.book]
        for a in (*answers, *taken_off)
    }
    polls = whole_polls(theirs.values())
    it = next(a for a in answers if a["id"] == tracked)
    if not still_there(it, theirs[tracked], start, polls[1], RIVAL_AGE):
        return None
    lines = lines_at(start, answers, theirs, polls, taken_off, one_winner=one_winner)
    for line in lines:
        if "unsure" in line and line["id"] != tracked:
            prices = [(r.at, r.price) for r in theirs[line["id"]]]
            place = bisect_right(prices, start, key=lambda p: p[0])
            usual = came_and_went(prices, place - 1, _A_SLIP)
            if usual is not None:
                line["usual"] = usual
    return lines


def lines_at(
    start: datetime,
    answers: Sequence[Mapping[str, Any]],
    readings: Mapping[int, Sequence[Reading]],
    polls: tuple[set[datetime], Sequence[datetime]],
    taken_off: Sequence[Mapping[str, Any]] = (),
    *,
    one_winner: bool = False,
) -> list[dict[str, Any]]:
    """What a page printed for each of its answers at ``start``: nothing at all when too little is
    known of one of them.

    ``answers`` are the ones on the page now, and ``taken_off`` the ones that it no longer lists:
    each had its line until its day had passed. An answer that was decided by then has the price
    that its verdict left. The ``readings`` are of one source, and ``polls`` are theirs
    (``whole_polls``). ``one_winner`` is a list that is proved to have just one.

    The history holds prices only, so what stood in a line can stay open. Then the line has marks,
    and ``lists_it_may_have_had`` tries each:

    - ``unsure``: a poll may have found no price since this one, and the page printed a dash;
    - ``book_unknown``: a dash, and nobody knows whether anybody bid;
    - ``perhaps_later``: a dash, or no line, as the venue may have added the answer since.
    """
    sure, whole = polls
    there = (*answers, *taken_off)
    last = {a["id"]: last_by(readings.get(a["id"], ()), start) for a in there}
    newest = newest_row(((a.get("read_at"), last[a["id"]]) for a in there), start)

    def polled() -> bool:
        """Whether a poll read this list around the start."""
        near = [
            r.at
            for own in readings.values()
            for r in own
            if abs(r.at - start) <= RIVAL_AGE and not r.by_stream
        ]
        return len(near) > len(set(near)) or not sure.isdisjoint(near)

    passed = taken_off and expired_ladder_rungs(
        [
            (a["name"], r and r.price, r and r.seen)
            for a in there
            for r in [last[a["id"]]]
        ],
        start,
    )
    newest_id = max(
        (
            a["id"]
            for a in there
            if last[a["id"]]
            or any(
                (a.get(day) or _NEVER) <= start
                for day in ("listed_at", "changed_at", "read_at")
            )
        ),
        default=0,
    )
    now_listed = {a["name"]: a["id"] for a in answers}
    listed = []
    for answer in (*answers, *(a for a in taken_off if a["name"] not in passed)):
        own, before = readings.get(answer["id"], ()), last[answer["id"]]
        row = {"id": answer["id"], "name": answer["name"], "probability": None}
        listed.append(row)
        if answer["id"] > newest_id + _STORED_TOGETHER:
            row["perhaps_later"] = True
        # A stamp of its own says that the price went away by then. Some writers leave none, and
        # then the last one is that of a reading, or of a change before the last.
        changed_at = answer.get("changed_at") or _NEVER
        written_at = answer.get("read_at") or _NEVER
        is_its_stamp = before is not None and before.seen >= changed_at - _LATE_STAMP
        gone = answer.get("gone") and changed_at <= start and not is_its_stamp
        if row_carries_a_verdict(answer.get("resolution_source")):
            left = answer.get("stored")
            still_open, decided = verdict_came(
                left, answer.get("changed_at"), answer.get("read_at"), own
            )
            if decided <= start:
                if now_listed.get(answer["name"], answer["id"]) != answer["id"]:
                    listed.pop()  # listed again, and the page lists the new one alone
                    continue
                row.update(
                    {key: answer[key] for key in (*_BOOK, *_VERDICT) if key in answer}
                )
                old = aged_out(answer.get("read_at"), newest)
                row["probability"] = None if old else left
                continue
            if gone:
                # A dash, and its empty bid counted until the verdict.
                row["book_unknown"] = True
                continue
            if still_open < start:
                return []
        if gone or (not own and answer["probability"] is None):
            # A dash then as now. The book now is the nearest one known: in two months of real
            # histories no answer without a price went from one kind of dash to the other.
            row.update({side: answer[side] for side in _BOOK if side in answer})
            continue
        if before is None:
            # The first price came later. The date of an answer's listing is the one of a price.
            if (answer.get("listed_at") or _LONG_AGO) <= start and not polled():
                return []
            row["book_unknown"] = True
            continue
        row.update(current_yes_bid=before.bid, current_yes_ask=before.ask)
        # An answer whose row is left behind for seven days has a dash (#7537). When a row was
        # written again since, nobody knows how old it was then.
        seen = before.seen if written_at > start else written_at
        if not before.refused and not (written_at <= start and aged_out(seen, newest)):
            row["probability"] = before.price
        row["unsure"] = may_have_aged_out(seen, newest) or not still_there(
            answer, own, start, whole
        )
    two = field_names_two_favourites(row["probability"] for row in listed)
    for row in listed if one_winner else ():
        if row["probability"] is not None and "unsure" in row:
            row["unsure"] |= may_be_held_back(last[row["id"]], two)
    return listed


def list_an_hour_ago(
    then: datetime,
    tracked: int,
    answers: Sequence[Mapping[str, Any]],
    readings: Mapping[int, Sequence[Reading]],
) -> list[dict[str, Any]]:
    """The list now, with each price that has changed since ``then`` as it was before that."""
    listed = []
    for answer in answers:
        row = dict(answer)
        listed.append(row)
        if answer["id"] == tracked or (answer.get("changed_at") or _NEVER) > then:
            row.update(dict.fromkeys((*_BOOK, *_VERDICT)), probability=None)
            for last in [r for r in readings.get(answer["id"], ()) if r.at <= then][
                -1:
            ]:
                row.update(
                    probability=None if last.refused else last.price,
                    current_yes_bid=last.bid,
                    current_yes_ask=last.ask,
                )
    return listed


#: Of so many answers whose last price may be gone every combination is tried, the largest first.
_ONE_BY_ONE = 4


def lists_it_may_have_had(
    market: Mapping[str, Any], answers: Sequence[Mapping[str, Any]]
) -> list[list[Mapping[str, Any]]]:
    """Every list that the page may have printed then: only what they agree on is known.

    The marks are those of ``list_at``. Beside an empty bid the page rounds the others down to
    their sum, and beside another dash it rounds each by itself. An answer that nobody bid on had
    the first kind of dash, whether its price was still there or not.
    """
    unsure = [a for a in answers if a.get("unsure") and not nobody_bids(market, a)]
    unsure.sort(key=lambda a: a["probability"] or 0, reverse=True)
    ids = [a["id"] for a in unsure]
    apart = [{i} for i in ids[:_ONE_BY_ONE]] + [set(ids[_ONE_BY_ONE:])] * (
        len(ids) > _ONE_BY_ONE
    )
    dash = {"probability": None, "book_unknown": True}
    bids = (None, 0) if ids or any(a.get("book_unknown") for a in answers) else (None,)
    later = (True, False) if any(a.get("perhaps_later") for a in answers) else (True,)
    lists = []
    for dashes, bid, with_later in product(
        product((False, True), repeat=len(apart)), bids, later
    ):
        gone = set().union(*(some for some, is_dash in zip(apart, dashes) if is_dash))
        listed = []
        for a in answers:
            if a.get("perhaps_later") and not with_later:
                continue
            if a["id"] in gone:
                a = {"id": a["id"], "name": a["name"], **dash}
            if bid is not None and a.get("book_unknown"):
                a = {**a, "current_yes_bid": bid}
            listed.append(a)
        lists.append(listed)
    return lists


def without_slips(answers: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The list of ``list_at`` with the price that each rival had left for a single poll."""
    return [
        {**a, "probability": a["usual"]} if a.get("usual") is not None else a
        for a in answers
    ]


def holds_back(
    market: Mapping[str, Any], answers: Sequence[Mapping[str, Any]], name: str
) -> bool:
    """Whether the page of an open list printed no number for the answer, though it had a price.

    It holds back the only price for three answers or more (559 A), unless the venue has given a
    result for one of them: the last open answer keeps its price. And where one answer can win it
    drops every one near 100 when there are two (#4253).
    """
    kept = drop_incoherent_near_certain(
        answers,
        lambda a: a.get("probability"),
        mutually_exclusive=bool(market.get("mutually_exclusive")),
        market_is_open=True,
        is_winner_of=lambda a: a.get("is_winner"),
    )
    if not any(a["name"] == name for a in kept):
        return True
    priced = [
        a
        for a in answers
        if a.get("probability") is not None and not nobody_bids(market, a)
    ]
    graded = any(
        leg_is_graded(a.get("is_winner"), a.get("resolution_source")) for a in answers
    )
    return len(answers) > 2 and len(priced) == 1 and not graded


# --- the page now ------------------------------------------------------------------------

_ONE_OF_THEM = (
    "(?:artist|candidate|city|club|company|country|democrat|driver|name|nominee|option|party|person|player|republican"
    "|state|team)s?"
)
#: "Another club", "other - Europe", "nobody by June". A film or a song can begin the same way.
_CATCH_ALL = re.compile(
    r"(?:no|all others|any other\b.*|other ?[-/].*"
    rf"|(?:an)?other(?: {_ONE_OF_THEM}\b.*)?"
    rf"|(?:(?:some|any)(?:one|body) else|none|no ?(?:one|body)(?: else)?|(?:no|neither)(?: other)? {_ONE_OF_THEM})"
    r"(?: (?:of|wins|by|before|after|in|until|this)\b.*)?)$",
    re.IGNORECASE,
)


def can_be_followed(name: Any) -> bool:
    """Whether an answer names one thing: not "No", "Other", a reserved slot or "someone else"."""
    text = str(name or "").strip()
    return bool(text) and not (
        is_field_outcome(text)
        or is_placeholder_outcome_name(text)
        or _CATCH_ALL.match(text)
    )


def same_words(text: Any) -> str:
    """A title or an answer without its capitals and marks, but for those that change a number."""
    return " ".join(re.findall(r"[<>+]|\w+", str(text or "").lower()))


def without_marks(text: Any, replace: Callable[..., Any] = str.replace) -> Any:
    """The same in a form that a database can make too. It does not know what a word is."""
    for mark in " ?!:,.·'’\"“”-–—":
        text = replace(text, mark, "")
    return text


def _is_over(is_winner: bool | None, resolution_source: str | None) -> bool:
    """Whether the answer is decided. Several of a list's answers can win, and those are no news."""
    return is_winner is True or row_carries_a_verdict(resolution_source)


@dataclass(frozen=True)
class PageNow:
    """A market's page: its answers as it lists them, each with the percent that it prints."""

    answers: tuple[dict[str, Any], ...]
    lead_id: int | None = None
    title: str = ""
    sport: str | None = None
    #: The answers that the page has taken off: the day of one has passed, another was listed again.
    taken_off: tuple[dict[str, Any], ...] = ()

    def named(self) -> list[dict[str, Any]]:
        """The open answers with a number that name one thing."""
        return [
            a
            for a in self.answers
            if a["probability"] is not None
            and can_be_followed(a["name"])
            and not _is_over(a.get("is_winner"), a.get("resolution_source"))
        ]

    def followed(self) -> dict[str, Any] | None:
        """The answer that a card follows: "Yes", or the open one that the page leads with."""
        for answer in self.answers:
            if str(answer["name"]).strip().lower() == "yes":
                return answer
        named = self.named()
        lead = next((a for a in named if a["id"] == self.lead_id), None)
        return lead or max(
            named, key=lambda a: (a["percent"], a["probability"]), default=None
        )


def percent_on_its_own_page(price: float) -> int:
    """What a list prints for an answer that has a yes-or-no page to itself: that page's Yes.

    The page shares 100 out between Yes and No, so 67.5% is 67% there, and alone it is 68%.
    """
    return yes_percent_on_its_page(price, round(1 - price, 6))


def page_answer(
    market: Any,
    outcome: Any,
    row: Mapping[str, Any],
    now: datetime = _NEVER,
    *,
    own_page: bool = False,
) -> dict[str, Any]:
    """One answer of a market, as its stored row says by ``now``."""
    shown = row.get("probability")
    price = None if shown is None else chance(outcome.current_probability)
    percent = row.get("rendered_percent")
    read_at = utc(outcome.last_updated)
    return {
        "id": int(outcome.id),
        "name": row["name"],
        "probability": price,
        "stored": chance(outcome.current_probability),
        "percent": (
            None
            if price is None
            else whole_percent(shown) if percent is None else percent
        ),
        "own_page": own_page,
        "kind": kind_of_price(
            price, chance(outcome.current_yes_bid), chance(outcome.current_yes_ask)
        ),
        "wide_book": has_a_wide_book(outcome),
        "read_at": None if read_at is None else min(read_at, now),
        "untraded": venue_reports_no_recent_trading(
            outcome.volume_24h, outcome.volume_24h_at, outcome.last_updated
        ),
        "listed_at": utc(outcome.opening_captured_at),
        # When the price last changed, was taken away or came back.
        "changed_at": utc(outcome.price_changed_at),
        "gone": outcome.current_probability is None,
        "team_id": outcome.team_id,
        "is_winner": outcome.is_winner,
        "resolution_source": outcome.resolution_source,
        **book_columns(market, outcome),
    }


class Listed(NamedTuple):
    """An open market, and its answers' stored prices now: enough to choose by, not to print."""

    market: Any
    answers: list[Any]

    def can_be_told(self, answer: Any) -> bool:
        """Whether a card can follow the answer, as far as its row says (``PageNow.named``)."""
        return (
            can_be_followed(answer.name)
            and not _is_over(answer.is_winner, answer.resolution_source)
            # The page prints a dash for a price that nobody bids.
            and not (self.market.source == "kalshi" and answer.current_yes_bid == 0)
        )

    def leader(self) -> Any:
        """The answer that a card would follow (``PageNow.followed``)."""
        by_price = sorted(self.answers, key=lambda a: a.price, reverse=True)
        return next((answer for answer in by_price if self.can_be_told(answer)), None)


def has_a_wide_book(answer: Any) -> bool:
    """Whether an answer's price now is no end of a move, because its book is too wide for one."""
    bid, ask = chance(answer.current_yes_bid), chance(answer.current_yes_ask)
    return kind_of_price(bid, bid, ask) == "loose"


async def traded_markets(db: Any, *, start: datetime, now: datetime) -> list[Listed]:
    """The open markets that were there at ``start`` and that people trade most.

    The venues keep thousands open that hardly anybody trades. Sportsbooks and the golf model
    report no volume, so all of their markets are here.
    """
    from sqlalchemy import or_, select

    from app.models.models import FuturesMarket, FuturesOutcome

    is_open = (
        FuturesMarket.status.in_(("open", "active")),
        FuturesMarket.settled_at.is_(None),
        FuturesMarket.created_at <= start,
        or_(
            FuturesMarket.resolution_date.is_(None), FuturesMarket.resolution_date > now
        ),
    )
    a_day, in_all = (
        FuturesMarket.volume_24h.desc().nullslast(),
        FuturesMarket.volume.desc().nullslast(),
    )
    most_traded = (
        select(FuturesMarket.id)
        .where(*is_open)
        .order_by(by, FuturesMarket.id)
        .limit(MOST_TRADED)
        for by in (a_day, in_all)
    )
    rows = await db.execute(
        select(
            FuturesMarket.id,
            FuturesMarket.name,
            FuturesMarket.external_id,
            FuturesMarket.source,
            FuturesMarket.status,
            FuturesMarket.event_id,
            FuturesMarket.group_id,
            FuturesMarket.llm_league,
            FuturesMarket.volume,
            FuturesMarket.volume_24h,
        )
        .where(
            *is_open,
            or_(
                FuturesMarket.source.not_in(("kalshi", "polymarket")),
                *(FuturesMarket.id.in_(ids) for ids in most_traded),
            ),
        )
        .order_by(a_day, in_all, FuturesMarket.id)
    )
    listed = {int(row.id): Listed(row, []) for row in rows}
    for ids in _in_parts(listed):
        answers = await db.execute(
            select(
                FuturesOutcome.market_id,
                FuturesOutcome.id,
                FuturesOutcome.name,
                FuturesOutcome.current_probability.label("price"),
                FuturesOutcome.current_yes_bid,
                FuturesOutcome.current_yes_ask,
                FuturesOutcome.is_winner,
                FuturesOutcome.resolution_source,
            )
            # A venue leaves a market open long after it is decided, and no row says 0% or 100%.
            .where(
                FuturesOutcome.market_id.in_(ids),
                FuturesOutcome.current_probability.between(0.005, 0.995),
            )
        )
        for answer in answers:
            listed[int(answer.market_id)].answers.append(answer)
    return list(listed.values())


async def stored_prices(
    db: Any, answers: Iterable[int], at: datetime
) -> dict[int, float]:
    """The last price stored for each answer by ``at``.

    The history is the largest table there is, so it is only asked about named answers. One step
    into its index finds the price, whether it was stored a minute ago or stood for a week.
    """
    from sqlalchemy import select

    from app.models.models import FuturesOddsSnapshot as Snap
    from app.models.models import FuturesOutcome

    price = (
        select(Snap.probability)
        .where(Snap.outcome_id == FuturesOutcome.id, Snap.captured_at <= at)
        .order_by(Snap.captured_at.desc())
        .limit(1)
        .correlate(FuturesOutcome)
        .scalar_subquery()
    )
    found: dict[int, float] = {}
    for ids in _in_parts(answers):
        rows = await db.execute(
            select(FuturesOutcome.id, price.label("price")).where(
                FuturesOutcome.id.in_(ids)
            )
        )
        found.update(
            {int(row.id): float(row.price) for row in rows if row.price is not None}
        )
    return found


def _in_parts(ids: Iterable[int]) -> Iterable[list[int]]:
    every = list(ids)
    return (every[i : i + _AT_ONCE] for i in range(0, len(every), _AT_ONCE))


def known_league(market: Any) -> str | None:
    """The league as the app writes it, by the market's sport, its id at the venue or a league that
    its title names. Kalshi says "Pro Hockey", and only its id tells which league that is.

    A row of ``traded_markets`` brings no more than its id and its title.
    """
    about = getattr(market, "market_metadata", None)
    key = resolve_futures_league_sport_key(
        sport_key=getattr(getattr(market, "sport", None), "key", None),
        source=market.source,
        external_id=market.external_id,
        market_metadata=about,
        llm_sport_category=getattr(market, "llm_sport_category", None),
        name=market.name,
    ) or market_league_sport_key(
        market.source, market.external_id, market_event_slug(about)
    )
    return detect_league("", key) if key else None


def league_of(market: Any) -> str:
    """The same, or else the stored one. That is a guess from single words of the title: "Masters"
    is the PGA to it, and every "World Series" is baseball."""
    return known_league(market) or str(market.llm_league or "").strip()


def league_name(league: str) -> str | None:
    """What a reader calls it, or None when it is no league: the app stores "US" for an election in
    any country, and "AWARDS" for every award."""
    key = next(
        (key for key, code in _SPORT_KEY_TO_LEAGUE if code == league.upper()), None
    )
    return reader_league_name(key)


def leave_room(listed: Iterable[Listed], limit: int) -> list[int]:
    """The first ``limit`` markets, with only a few of one game, group or league among them.

    A card has one row for a game and two for a league. While a game is on, a hundred of its
    markets can each move more than anything else, and the card would have no other rows.
    """
    taken: Counter[tuple[str, Any]] = Counter()
    chosen: list[int] = []
    left: list[int] = []
    for market, _ in listed:
        if len(chosen) == limit:
            break
        league = league_of(market).lower()
        groups = [
            k
            for k in (
                ("game", market.event_id),
                ("group", market.group_id),
                ("league", league),
            )
            if k[1]
        ]
        if any(
            taken[key] >= (limit // 4 if key[0] == "league" else _OF_ONE_GAME)
            for key in groups
        ):
            left.append(int(market.id))
        else:
            chosen.append(int(market.id))
            taken.update(groups)
    return (chosen + left)[:limit]


async def load_markets(db: Any, ids: Sequence[int]) -> list[Any]:
    """The markets in the order of ``ids``, with what their pages need."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.models.models import FuturesMarket

    if not ids:
        return []
    found = await db.execute(
        select(FuturesMarket)
        .options(
            selectinload(FuturesMarket.outcomes), selectinload(FuturesMarket.sport)
        )
        .where(FuturesMarket.id.in_(ids))
    )
    by_id = {int(market.id): market for market in found.scalars()}
    return [by_id[market_id] for market_id in ids if market_id in by_id]


async def _game_containers(db: Any, markets: Sequence[Any]) -> set[int]:
    """The markets that only list a game's other markets. Each of those has its own page."""
    from sqlalchemy import select

    from app.models.models import FuturesMarket, FuturesOutcome
    from app.routes.events import (
        _search_leg_copy_board_legs,
        _search_unlinked_container_parents_among,
    )

    boards = {
        int(m.id): board
        for m in markets
        if (board := _search_leg_copy_board_legs(m)) is not None
    }
    if not boards:
        return set()
    rows = await db.execute(
        select(
            FuturesMarket.id,
            FuturesMarket.group_id,
            FuturesMarket.external_id,
            FuturesOutcome.name,
        )
        .join(FuturesOutcome, FuturesOutcome.market_id == FuturesMarket.id)
        .where(
            FuturesMarket.source == "polymarket",
            FuturesMarket.group_id.in_({group for group, _ in boards.values()}),
            FuturesMarket.external_id.in_(
                set().union(*(legs for _, legs in boards.values()))
            ),
        )
    )
    return _search_unlinked_container_parents_among(
        boards, [tuple(row) for row in rows.all()]
    )


def prints_other_numbers(market: Any) -> bool:
    """Whether the page shows another row's numbers, or several venues' as one."""
    from app.routes.futures import _verified_title_facts
    from app.utils.event_awards import is_grammy_general_field_market
    from app.utils.futures_verified_title import question_for
    from app.utils.registered_futures_pairs import get_registered_futures_pair

    return (
        get_registered_futures_pair(int(market.id)) is not None
        or question_for(_verified_title_facts(market)) is not None
        or is_grammy_general_field_market(market)
    )


async def pages_now(
    db: Any, markets: Sequence[Any], now: datetime
) -> dict[int, PageNow]:
    """Each market's page at ``now``, by market id. ``sport`` and ``outcomes`` must be loaded.

    Left out, because no move of theirs can be told from the market's own readings: a page that
    could not be read, one that prints a dated trade in place of a price, one that prints other
    numbers than its own row's, and a list of one game's markets.
    """
    from app.routes.futures import _format_market_detail
    from app.utils.container_member_rendered_percent import (
        apply_board_member_rendered_percents,
        load_board_member_rendered_percents,
    )
    from app.utils.futures_price_screen import (
        dated_trade_points,
        withheld_price_outcome_ids_for_markets,
    )
    from app.utils.grid_out_division_legs import out_legs_by_market

    if not markets:
        return {}
    screens = await withheld_price_outcome_ids_for_markets(db, markets)
    containers = await _game_containers(db, markets)
    members = await load_board_member_rendered_percents(db, markets)
    out_legs = await out_legs_by_market(markets)
    pages: dict[int, PageNow] = {}
    for market in markets:
        market_id = int(market.id)
        try:
            screen = screens.get(market_id)
            if (
                screen is None
                or market_id in containers
                or dated_trade_points(screen)
                or prints_other_numbers(market)
            ):
                continue
            page = _format_market_detail(
                market,
                None,
                screen,
                fleet_newest_observation=now,
                out_division_labels=out_legs.get(market_id),
            )
            rows, own_pages = page["outcomes"], members.get(market_id) or {}
            apply_board_member_rendered_percents(rows, own_pages)
            stored = {int(o.id): o for o in market.outcomes}
            # An "Other" of 90% or more has no line on the page. Its price has counted all the same.
            unseen = stored.keys() - {row["id"] for row in rows}
            rows += [
                {
                    "id": i,
                    "name": stored[i].name,
                    "probability": chance(stored[i].current_probability),
                }
                for i in unseen
                if is_field_outcome(stored[i].name)
            ]
            taken_off = [
                outcome
                # A leg without an id at the venue never has a line.
                for outcome in drop_unbacked_legs(
                    drop_duplicate_legs(market.outcomes, lambda o: o.external_id),
                    lambda o: o.external_id,
                    market_is_open=True,
                )
                if int(outcome.id) in unseen
                and not is_field_outcome(outcome.name)
                and not is_placeholder_outcome_name(outcome.name)
            ]
            pages[market_id] = PageNow(
                answers=tuple(
                    page_answer(
                        market,
                        stored[row["id"]],
                        row,
                        now,
                        own_page=row["id"] in own_pages,
                    )
                    for row in rows
                ),
                taken_off=tuple(
                    page_answer(
                        market,
                        o,
                        {
                            "name": o.name,
                            "probability": chance(o.current_probability),
                        },
                        now,
                    )
                    for o in taken_off
                ),
                lead_id=page.get("lead_outcome_id"),
                title=str(futures_reader_name(market) or ""),
                sport=total_title_sport(market),
            )
        except Exception:
            logger.warning(
                "The page of market %s could not be read for a card",
                market_id,
                exc_info=True,
            )
    return pages


# --- the stored history ------------------------------------------------------------------

#: How far before the start every answer is read. One poll in this time is enough.
_BEFORE = timedelta(hours=9)
#: How long after the start, and how long before now, a followed answer is read.
_AFTER, _LATELY = timedelta(hours=6), timedelta(hours=4)
_ROWS_BEFORE, _ROWS_FOLLOWED = 60, 240


async def stored_readings(
    db: Any,
    markets: Sequence[Any],
    followed: Collection[int],
    *,
    start: datetime,
    now: datetime,
) -> dict[int, list[Reading]]:
    """The readings around ``start`` and ``now``, by answer.

    Every answer is read up to the start and for an hour after it, or once, because the page shares
    100 out over the whole list. Later only the ``followed`` ones are, and a sportsbook's column.
    """
    from sqlalchemy import and_, func, literal, not_, or_, select, union_all

    from app.models.models import FuturesOddsSnapshot as Snap
    from app.models.models import FuturesOutcome

    if not markets:
        return {}
    columns = (
        Snap.id,
        Snap.outcome_id,
        Snap.bookmaker,
        Snap.probability,
        Snap.captured_at,
        Snap.yes_bid,
        Snap.yes_ask,
        Snap.last_price,
        Snap.reading_count,
        Snap.valid_until,
    )
    every = FuturesOutcome.market_id.in_([m.id for m in markets])
    told = or_(
        FuturesOutcome.id.in_(followed),
        FuturesOutcome.market_id.in_(
            [m.id for m in markets if m.source not in ONE_SOURCE]
        ),
    )
    rivals = and_(every, not_(told))

    def band(
        whose: Any, since: datetime, until: datetime, *order: Any, rows: int
    ) -> Any:
        place = (
            func.row_number()
            .over(partition_by=Snap.outcome_id, order_by=order)
            .label("place")
        )
        inside = (
            select(*columns, place)
            .where(
                Snap.outcome_id.in_(select(FuturesOutcome.id).where(whose)),
                Snap.captured_at > since,
                Snap.captured_at <= until,
            )
            .subquery()
        )
        return select(inside).where(inside.c.place <= rows)

    newest, oldest = (Snap.captured_at.desc(), Snap.id.desc()), (
        Snap.captured_at,
        Snap.id,
    )

    def one_row(whose: Collection[int], *when: Any, order: Any = newest) -> Any:
        """One row of each, the last unless ``order`` says otherwise, however old it is: a price
        that stood still can be one row."""
        row = (
            select(Snap.id)
            .where(Snap.outcome_id == FuturesOutcome.id, *when)
            .order_by(*order)
            .limit(1)
            .correlate(FuturesOutcome)
            .scalar_subquery()
        )
        return select(*columns, literal(1)).where(
            Snap.id.in_(select(row).where(FuturesOutcome.id.in_(whose)))
        )

    # A followed answer's price an hour before both ends is needed too, and all the rows of a busy
    # one can be of the last minutes. One row is no poll of sportsbooks.
    alone = {o.id for m in markets if m.source in ONE_SOURCE for o in m.outcomes} & set(
        followed
    )
    rows = list(
        await db.execute(
            union_all(
                band(every, start - _BEFORE, start, *newest, rows=_ROWS_BEFORE),
                band(told, start, start + _AFTER, *oldest, rows=_ROWS_FOLLOWED),
                band(rivals, start, start + TOLD_AFTER, *oldest, rows=_ROWS_BEFORE),
                band(rivals, start, start + RIVAL_AGE, *oldest, rows=1),
                band(
                    told,
                    max(start + _AFTER, now - _LATELY),
                    now,
                    *newest,
                    rows=_ROWS_FOLLOWED,
                ),
                one_row(alone, Snap.captured_at <= start - TOLD_AFTER),
            )
        )
    )
    of_one_source = [
        (m, o) for m in markets if m.source in ONE_SOURCE for o in m.outcomes
    ]
    # Of an hour ago a rival's price is needed only when it has changed since.
    lately = alone | {
        o.id
        for _, o in of_one_source
        if (utc(o.price_changed_at) or _NEVER) > now - TOLD_AFTER
    }
    # A result can have been stored without a stamp. Then its first reading comes long after the
    # stamp on the row (``verdict_came``).
    graded = {
        o.id
        for m, o in of_one_source
        if m.source == "polymarket" and row_carries_a_verdict(o.resolution_source)
    }
    silent = {o.id for m in markets for o in m.outcomes} - {
        r.outcome_id for r in rows if utc(r.captured_at) <= start
    }
    for whose, *when in (
        (
            lately,
            Snap.captured_at > start + _AFTER,
            Snap.captured_at <= now - TOLD_AFTER,
        ),
        (silent, Snap.captured_at <= start - _BEFORE),
    ):
        for ids in _in_parts(whose):
            rows += await db.execute(one_row(ids, *when))
    for ids in _in_parts(graded):
        rows += await db.execute(
            one_row(
                ids, Snap.captured_at > FuturesOutcome.price_changed_at, order=oldest
            )
        )
    found: dict[int, list[Any]] = defaultdict(list)
    # Of two polls in one second the page prints the one that was stored last.
    for _, row in sorted({row.id: row for row in rows}.items()):
        found[int(row.outcome_id)].append(row)
    return {outcome_id: readings_of(own) for outcome_id, own in found.items()}


async def read_every_day(
    db: Any, outcome_ids: Collection[int], *, start: datetime, now: datetime
) -> set[int]:
    """The answers with a reading in each whole day between ``start`` and ``now``."""
    from sqlalchemy import and_, case, func, select

    from app.models.models import FuturesOddsSnapshot as Snap

    if not outcome_ids:
        return set()
    day = timedelta(days=1)
    ends = [now - day * back for back in range(round((now - start) / day))]
    marks = [
        func.max(
            case(
                (and_(Snap.captured_at > end - day, Snap.captured_at <= end), 1),
                else_=0,
            )
        )
        for end in ends
    ]
    rows = await db.execute(
        select(Snap.outcome_id, *marks)
        .where(
            Snap.outcome_id.in_(outcome_ids),
            Snap.captured_at > start,
            Snap.captured_at <= now,
        )
        .group_by(Snap.outcome_id)
    )
    return {int(row[0]) for row in rows if all(row[1:])}


# --- the words of a row ------------------------------------------------------------------

#: What a venue's own title may not say on a card. Ordinary words that the site never uses for
#: its own things ("page", "price", "stake") are fine in the name of somebody else's.
NOT_FOR_READERS = re.compile(
    r"\b(?:questions?|kalshi|polymarket|predictit|manifold|draftkings|fanduel|betmgm|caesars|betrivers|espnbet"
    r"|pointsbet|betfair|bookmakers?|sportsbooks?|bets?(?! awards?\b)|betting|bettors?|wagers?|odds|money ?line"
    r"|parlays?|o/u|over/under|handicaps?|btts)\b|\bspreads?\b(?=\s*(?::|[-+]?\d|$))"
    r"|\(\s*[-+]\d+(?:\.\d+)?\s*\)",
    re.IGNORECASE,
)


#: A venue that adds numbers to a market lists them as a second one. "Strikes" is a trader's word.
_MORE_STRIKES = re.compile(r"\s*\((?:more|higher|lower) strikes\)", re.IGNORECASE)
#: "Out by...?" filled with the answer "Before October 1".
_BY_BEFORE = re.compile(r"\bby (before|after)\b", re.IGNORECASE)
#: "8.0 \u2013 8.1", "-0.9 \u2013 -0.5%", "July 2025 \u2013 July 2027".
_FROM_TO = re.compile(
    r"(?<=[\d%])\s+[\u2013\u2014]\s+(?=[^\w\s]*\d[\d.,]*%?(?!\w)"
    r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b)",
    re.IGNORECASE,
)
#: "Draw (Seals FC vs. Owls FC)", an answer of the list "Seals FC vs. Owls FC".
_DRAW_OF = re.compile(r"^(draw|tie)\s*\(.*\)$", re.IGNORECASE)
#: An answer that is nobody's name: "Before 2030", "Below 4.00%".
_A_LIMIT = re.compile(
    r"(?:before|by|after|in|above|below|over|under|at (?:least|most)|(?:more|less|fewer) than)\b.*\d",
    re.IGNORECASE,
)
_BLANK = re.compile(r"\s*(?:_{2,}|\.{3,}|\u2026)")
_A_WORD = re.compile(r"[^\W_]+(?:[.,][^\W_]+)*%?")


def plain_dashes(text: str, between_words: str = ", ") -> str:
    """A long dash between words becomes a comma, between two numbers or dates "to", and inside a
    season a hyphen."""
    text = re.sub(r"(?<=[?!:])\s*[\u2013\u2014]\s*", " ", text)
    text = _FROM_TO.sub(" to ", text)
    text = re.sub(r"\s+[\u2013\u2014]\s+", between_words, text)
    return re.sub(r"[\u2013\u2014]", "-", text)


def _words(text: str) -> str:
    """The words of ``text`` and nothing else: " ferry by december 31 "."""
    return f" {' '.join(_A_WORD.findall(text.lower()))} "


def whose_chance(title: str, answer: str, *, sport: str | None = None) -> str | None:
    """Whose chance a row is about, or None when it can't be said in plain words.

    "Yes" is the title itself. Any other answer is named: the title alone would leave a reader
    to guess which side of "Kings vs. Bears" stands at 61%.
    """
    title = _MORE_STRIKES.sub("", title).strip()
    # A dash in a name keeps it one name: "Harbor Circle \u2013 Families Forum".
    answer = plain_dashes(_DRAW_OF.sub(r"\1", answer.strip()), " - ")
    before = _BLANK.split(title)[0]
    filler = answer
    if before != title:
        first, _, rest = answer.partition(" ")
        if _words(answer).startswith(_words(before)):
            # The venue's answer is the whole title: "Will it snow by May 1" of "Will it snow by...?".
            title = f"{answer.rstrip('?')}?"
        elif rest and _words(before).endswith(_words(first)):
            filler = rest  # "Top 10" of "top ___ by May 1?"
    unfilled, said = (
        str(fill_market_display_name_blank(title, name, single_row=True) or "").strip()
        for name in ("", filler)
    )
    filled = said != unfilled
    said = _BY_BEFORE.sub(lambda found: found[1].lower(), said)
    plain = str(plain_total_title(said, sport) or "").strip()
    if answer.lower() in ("yes", "") or (plain != said and answer.lower() == "over"):
        label = plain
    elif plain != said or answer.lower() in ("no", "over", "under"):
        return None
    elif (
        filled
        or _words(answer) == _words(said)
        or (_A_LIMIT.match(answer) and _words(answer) in _words(said))
    ):
        label = said
    elif said.endswith("?"):
        label = f"{said} {answer}"
    else:
        label = f"{answer}{'' if answer.endswith('?') else ':'} {said}"
    label = plain_dashes(" ".join(label.split()))
    return None if not label or NOT_FOR_READERS.search(label) else label


#: What a venue puts around a chance. "Who will win the Pell Cup?" is "Pell Cup Winner".
_AROUND_IT = re.compile(
    r"(?:^|: )(?:who|what|where|how many|which(?: \w+)?)\b|\bthis year\b|['\u2019]s\b",
    re.IGNORECASE,
)
_YEAR = re.compile(r"(?:19|20)\d\d")


@lru_cache(maxsize=1024)
def _chance_and_year(row: str) -> tuple[frozenset[str], frozenset[str]]:
    """The words of a row without the small ones, and the years in it."""
    words = same_question_tokens(_AROUND_IT.sub(" ", row)) - {"win", "champion"}
    years = frozenset(word for word in words if _YEAR.fullmatch(word))
    return words - years, years


def says_the_same(one: str, other: str) -> bool:
    """Whether two rows are about one chance, which two venues word in two ways.

    Only one of them may leave the year out. With any other word that the other row has not,
    it is another chance.
    """
    (chance, year), (its_chance, its_year) = _chance_and_year(one), _chance_and_year(
        other
    )
    return (
        bool(chance)
        and chance == its_chance
        and (year == its_year or not (year and its_year))
    )


# --- the market as a member of the collection --------------------------------------------


def movement_member(
    market: Mapping[str, Any], *, title: str, answer: str, percent: int, **card: Any
) -> dict[str, Any]:
    """One market of the collection, in the shape that the page behind the card reads."""
    market_id = int(market.get("market_id") or market["id"])
    return {
        "id": market_id,
        "type": "market",
        "destination": market_destination(market_id),
        "event_id": None,
        "card": {
            "id": market_id,
            "name": title,
            "status": "open",
            "source": market.get("source"),
            "category": str(market.get("category") or "general"),
            "top_outcomes": [
                {
                    # The iPhone leaves out a market whose answer has no id.
                    "id": market.get("outcome_id"),
                    "name": answer,
                    "probability": percent / 100,
                    "rendered_percent": percent,
                }
            ],
            **card,
        },
    }
