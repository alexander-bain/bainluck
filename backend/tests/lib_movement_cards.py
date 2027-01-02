"""What the venue polls leave behind, for the tests of Discover's movement cards (#9878, #16965).

A ``Board`` is one market with everything that the polls wrote, by time. ``stored`` gives its rows
as they were at a moment, ``movers`` runs the real producer on them, and ``page`` prints the
market's own page, now or at the start of the window. Invented names, past dates.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.models import Event, FuturesMarket, FuturesOutcome, Sport
from app.routes.futures import _format_market_detail
from app.tasks.futures import _aggregate_futures_outcomes
from app.tasks.kalshi import _kalshi_yes_probability
from app.utils import biggest_movers as bm
from app.utils.container_member_rendered_percent import (
    apply_board_member_rendered_percents,
    load_board_member_rendered_percents,
)
from app.utils.futures_price_screen import withheld_price_outcome_ids_for_markets
from app.utils.movement_readings import PageNow
from app.utils.roundup_containers import (
    RoundupProducer,
    compose_roundup_container,
    compose_roundup_feed_item,
)
from app.utils.roundup_page_percent import whole_percent
from scripts.movement_history import offline_database, page_clock

NOW = datetime(2025, 10, 14, 15, 5, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
#: The last poll, and the last one before the start of every window, are five minutes old.
POLL = NOW - timedelta(minutes=5)
LENGTH = {"today": 24 * HOUR, "this_week": 7 * DAY, "this_month": 30 * DAY}
WEEKS = ("this_week", "this_month")
#: The market under test. The other markets on the card keep it a card.
IT = 1


# --- what the polls leave behind -----------------------------------------------------------


class Quote(NamedTuple):
    price: float | None
    bid: float | None = None
    ask: float | None = None
    last: float | None = None


def kalshi(bid: float, ask: float, last: float | None = None) -> Quote:
    """A Kalshi book and last trade, with the price that the poll takes from them."""
    return Quote(_kalshi_yes_probability(bid, ask, last), bid, ask, last)


def tight(percent: float) -> Quote:
    """A book two points wide around a price, in percent."""
    return kalshi(round(percent / 100 - 0.01, 4), round(percent / 100 + 0.01, 4), percent / 100)


#: Nobody bids, and nobody has traded: the poll writes no price.
NO_BID = Quote(None, 0.0, 0.03)


@dataclass
class Leg:
    id: int
    name: str
    #: What each write left on the answer's row.
    rows: list[tuple[datetime, Quote]] = field(default_factory=list)
    #: What it left in the price history.
    points: list[dict[str, Any]] = field(default_factory=list)
    columns: dict[str, Any] = field(default_factory=dict)
    #: When it was decided, and what that wrote on its row.
    verdict: tuple[datetime, dict[str, Any]] | None = None

    def write(self, at: datetime, quote: Quote, book: str | None, **more: Any) -> None:
        self.rows.append((at, quote))
        if book is not None and quote.price is not None:
            self.point(at, quote, book, **more)

    def point(
        self,
        at: datetime,
        quote: Quote,
        book: str,
        *,
        count: int = 1,
        until: datetime | None = None,
    ) -> None:
        self.points.append(
            {
                "outcome_id": self.id,
                "bookmaker": book,
                "probability": round(quote.price, 6),
                "captured_at": at,
                "yes_bid": quote.bid,
                "yes_ask": quote.ask,
                "last_price": quote.last,
                "reading_count": count,
                "valid_until": until,
            }
        )


@dataclass
class Board:
    id: int
    title: str
    league: str
    source: str
    legs: dict[str, Leg]
    columns: dict[str, Any]

    def stored(self, when: datetime) -> tuple[FuturesMarket, list[dict[str, Any]]]:
        """The market's rows at ``when``, and its price history until then."""
        outcomes, points, changes = [], [], []
        for leg in self.legs.values():
            written = [(at, q) for at, q in leg.rows if at <= when]
            if not written:
                continue
            (at, now), before = written[-1], (written[-2][1].price if len(written) > 1 else None)
            moved = [b[0] for a, b in zip(written, written[1:]) if a[1].price != b[1].price]
            change = None if None in (now.price, before) else round(now.price - before, 6)
            changes += [abs(change)] if change is not None else []
            row = {
                "external_id": f"leg-{leg.id}",
                "current_probability": (None if now.price is None else round(now.price, 6)),
                "current_yes_bid": now.bid,
                "current_yes_ask": now.ask,
                "probability_change_24h": change,
                "last_updated": at,
                "price_changed_at": moved[-1] if moved else written[0][0],
                # The polls date the first price, not the row.
                "opening_captured_at": next((at for at, q in written if q.price is not None), None),
                **leg.columns,
                **(leg.verdict[1] if leg.verdict and leg.verdict[0] <= when else {}),
            }
            row["last_updated"] = min(row["last_updated"], when)
            outcomes.append(FuturesOutcome(id=leg.id, name=leg.name, **row))
            points += [p for p in leg.points if p["captured_at"] <= when]
        fields = {
            "external_id": f"market-{self.id}",
            "category": "culture",
            "mutually_exclusive": True,
            "status": "open",
            "created_at": NOW - 90 * DAY,
            "updated_at": when,
            "resolution_date": NOW + 90 * DAY,
            "volume": 50_000,
            "volume_24h": 5_000,
            "max_movement_24h": max(changes, default=None),
            **self.columns,
        }
        market = FuturesMarket(
            id=self.id,
            source=self.source,
            name=self.title,
            llm_league=self.league,
            outcomes=outcomes,
            **fields,
        )
        return market, points


Path = list[tuple[float, "Quote | float"]] | tuple[float, float]


def _steps(path: Path) -> list[tuple[datetime, Quote]]:
    """``(20, 45)`` is 20% until ten hours ago and 45% since. A list gives the hours itself."""
    if isinstance(path, tuple):
        path = [(10_000, path[0]), (10, path[1])]
    return [(NOW - hours * HOUR, q if isinstance(q, Quote) else tight(q)) for hours, q in path]


def board(
    mid: int,
    title: str,
    league: str,
    legs: dict[str, Path],
    *,
    source: str = "kalshi",
    every: float = 2,
    last: datetime = POLL,
    days: float = 34,
    **columns: Any,
) -> Board:
    """A venue's market. Each poll stores the quote that held at its time.

    Ids are given out in order, so an answer that was added later has one far from the others.
    """
    polls = [last - k * every * HOUR for k in range(int(days * 24 / every), -1, -1)]
    made = {}
    for place, (name, path) in enumerate(legs.items()):
        steps = _steps(path)
        added_later = 1_000_000 if steps[0][0] > polls[0] else 0
        leg = Leg(mid * 100 + place + added_later, name)
        for at in polls:
            held = [quote for since, quote in steps if since <= at]
            if held:
                leg.write(at, held[-1], source)
        made[name] = leg
    return Board(mid, title, league, source, made, columns)


def folded(it: Board, *, after: timedelta = 2 * DAY) -> Board:
    """The same history once equal readings in a row are kept as the first of them alone."""
    for leg in it.legs.values():
        kept: list[dict[str, Any]] = []
        for p in leg.points:
            same = ("bookmaker", "probability", "yes_bid", "yes_ask", "last_price")
            if kept and p["captured_at"] <= NOW - after and all(kept[-1][k] == p[k] for k in same):
                kept[-1].update(
                    valid_until=p["captured_at"], reading_count=kept[-1]["reading_count"] + 1
                )
            else:
                kept.append(dict(p))
        leg.points = kept
    return it


def sportsbooks(
    mid: int,
    title: str,
    league: str,
    steps: list[tuple[float, dict[str, tuple[float, dict[str, float]]]]],
    *,
    days: float = 9,
    last: datetime = POLL,
    **columns: Any,
) -> Board:
    """A market of the sportsbooks. ``steps``: (hours ago, {book: (margin, {answer: percent})}).

    Every hour each book's own prices go into the history, with its margin in them. The row
    takes the average that the poll works out.
    """
    made: dict[str, Leg] = {}
    for at in (last - k * HOUR for k in range(int(days * 24), -1, -1)):
        held = [books for hours, books in steps if NOW - hours * HOUR <= at]
        if not held:
            continue
        raw = {
            b: {a: round(p / 100 * margin, 6) for a, p in fair.items()}
            for b, (margin, fair) in held[-1].items()
        }
        data = [
            SimpleNamespace(
                bookmaker=book,
                outcomes=[
                    SimpleNamespace(name=a, probability=p, american_odds=None)
                    for a, p in column.items()
                ],
            )
            for book, column in raw.items()
        ]
        for name, odds in _aggregate_futures_outcomes(data).items():
            leg = made.setdefault(name, Leg(mid * 100 + len(made), name))
            leg.write(at, Quote(odds["probability"]), None)
            for book, column in raw.items():
                if name in column:
                    leg.point(at, Quote(column[name]), book)
    return Board(
        mid, title, league, "odds_api", made, {"volume": None, "volume_24h": None, **columns}
    )


def golf(
    legs: dict[str, tuple[float, float]],
    *,
    mid: int = IT,
    title: str = "Larch Open Winner",
    last: datetime = POLL,
) -> Board:
    """The golf model's market. A number is stored once, with how often and until when it was read."""
    it = Board(mid, title, "Golf", "datagolf", {}, {"volume": None, "volume_24h": None})
    changed = NOW - 10 * HOUR
    for place, (name, (then, now)) in enumerate(legs.items()):
        leg = it.legs[name] = Leg(mid * 100 + place, name)
        for first, until, percent in ((NOW - 20 * DAY, changed, then), (changed, last, now)):
            readings = int((until - first) / HOUR)
            leg.write(first, Quote(percent / 100), "datagolf_model", count=readings, until=until)
        leg.rows.append((last, Quote(now / 100)))
    return it


def graded(it: Board, name: str, **columns: Any) -> Board:
    it.legs[name].columns.update(columns)
    return it


def knocked_out(
    it: Board,
    name: str,
    ago: timedelta,
    *,
    read: timedelta | None = None,
    stored: bool = False,
    left: bool = False,
    **columns: Any,
) -> Board:
    """``name`` was decided ``ago``, which set its price to 0 or ``left`` the last one. Its last
    reading is ``read`` old, or each poll since has ``stored`` the 0."""
    leg, at = it.legs[name], NOW - ago
    polls = [when for when, _ in leg.rows if when > at]
    leg.rows = [r for r in leg.rows if r[0] < NOW - (read or ago)]
    leg.points = [p for p in leg.points if p["captured_at"] < NOW - (read or ago)]
    for when in () if left else (at, *(polls if stored else ())):
        leg.write(when, Quote(0.0, 0.0, 1.0), it.source if stored else None)
    leg.verdict = (at, {"is_winner": False, "resolution_source": "api_settlement", **columns})
    return it


def game(status: str = "completed", *, mid: int = 9001, ended: float = 5, **columns: Any) -> Event:
    """A game of the Harbor Seals, who won it ``ended`` hours ago."""
    over = status != "scheduled"
    fields = {
        "home_team_name": "Harbor Seals",
        "away_team_name": "Meadow Hawks",
        "home_score": 4 if over else None,
        "away_score": 1 if over else None,
        "commence_time": NOW - (ended + 3) * HOUR,
        "completed_at": NOW - ended * HOUR if over else None,
        **columns,
    }
    return Event(id=mid, external_id=f"game-{mid}", sport_id=1, status=status, **fields)


def rink() -> Sport:
    return Sport(id=1, key="pell_hockey", name="Pell hockey")


def another(mid: int, name: str, **columns: Any) -> FuturesMarket:
    """A market that only stands beside the one under test."""
    fields = {
        "source": "polymarket",
        "external_id": f"market-{mid}",
        "category": "culture",
        "status": "open",
        **columns,
    }
    return FuturesMarket(id=mid, name=name, **fields)


def company() -> list[Board]:
    """Three markets that are on every card."""
    return [
        board(91, "Ashfern ferry sails all winter", "Ferries", {"Yes": (30, 39)}),
        board(92, "Old Mill bridge reopens", "Bridges", {"Yes": (60, 52)}),
        board(93, "Larkspur library gets a garden", "Libraries", {"Yes": (41, 48)}),
    ]


def hopefuls() -> list[Board]:
    """Three markets that are on every long shots' card, the last one while there is room."""
    return [
        board(94, "Ashfern ferry sails to Gull Island", "Ferries", {"Yes": (5, 13)}),
        board(95, "Old Mill bridge gets a second deck", "Bridges", {"Yes": (4, 11)}),
        board(96, "Larkspur library opens a roof garden", "Libraries", {"Yes": (7, 13)}),
    ]


# --- whatever the venues did ----------------------------------------------------------------

FIELD = ("Harbor Seals", "Bayview Owls", "Cedar Bay", "Willow Foxes", "Calder Kites")


def any_quote(rng: random.Random, middle: float) -> Quote | float:
    """Most books are tight. Some are wide, some are empty, and sometimes nobody bids."""
    kind, half = rng.random(), rng.choice([0.005, 0.01, 0.02, 0.04])
    if kind < 0.86:
        return Quote(
            round(middle, 4),
            round(middle - half, 4),
            round(middle + half, 4),
            round(middle + rng.uniform(-half, half), 2),
        )
    if kind < 0.93:
        bid, ask = max(0.01, middle - rng.uniform(0.06, 0.3)), min(
            0.99, middle + rng.uniform(0.06, 0.3)
        )
        return kalshi(round(bid, 2), round(ask, 2), rng.choice([None, round(middle, 2), 0.02]))
    return NO_BID if kind < 0.97 else kalshi(0.02, 0.98)


def fast_poll(it: Board, name: str, hours: float, quote: Quote | float) -> Board:
    """Between two polls the fast one stored this answer alone, ``hours`` ago."""
    leg, quote = it.legs[name], quote if isinstance(quote, Quote) else tight(quote)
    # Kalshi's takes the answer off the page when nobody bids, and stores only prices. Polymarket's
    # leaves the last price there, and stores no last trade.
    if it.source == "polymarket":
        quote = quote._replace(last=None)
    if quote.price is not None or (quote.bid == 0 and it.source == "kalshi"):
        leg.write(NOW - hours * HOUR, quote, it.source)
        leg.rows.sort(key=lambda row: row[0])
        leg.points.sort(key=lambda point: point["captured_at"])
    return it


def streamed(it: Board, name: str, *path: tuple[float, float]) -> Board:
    """The stream stored these prices, (hours ago, percent): Kalshi's with the book and without a last
    trade, Polymarket's with nothing beside them. That one leaves the last poll's book on the row.
    """
    leg = it.legs[name]
    for hours, percent in path:
        at, price = NOW - hours * HOUR, percent / 100
        book = tight(percent)
        if it.source != "kalshi":
            book = [quote for when, quote in leg.rows if when <= at][-1]
        leg.rows.append((at, Quote(price, book.bid, book.ask)))
        stored = (book.bid, book.ask) if it.source == "kalshi" else ()
        leg.point(at, Quote(price, *stored), it.source)
        leg.rows.sort(key=lambda row: row[0])
        leg.points.sort(key=lambda point: point["captured_at"])
    return it


def keep_last_prices(it: Board) -> Board:
    """The polls of this market leave an answer's last price on its page when they find none."""
    for leg in it.legs.values():
        priced = False
        for row in list(leg.rows):
            priced = priced or row[1].price is not None
            if priced and row[1].price is None and row[1].bid != 0:
                leg.rows.remove(row)
    return it


def any_board(rng: random.Random, mid: int, window: timedelta) -> Board:
    """A venue's market whose prices do as they please, most of all around the start."""
    names = (
        ("Yes",)
        if rng.random() < 0.3
        else ("Yes", "No") if rng.random() < 0.2 else FIELD[: rng.randint(2, 5)]
    )
    total, legs = rng.choice([0.93, 1.0, 1.04, 1.2, 1.5]), {}
    length = window / HOUR
    turns = [rng.uniform(0, length * 1.3) for _ in range(rng.randint(0, 4))]
    turns += [length + rng.uniform(-5, 5) for _ in range(rng.randint(0, 3))]
    for name in names:
        legs[name] = []
    for hours in (10_000, *sorted(turns, reverse=True)):
        weights = [rng.uniform(0.2, 2) ** 2 for _ in names]
        for name, weight in zip(names, weights):
            share = rng.uniform(0.05, 0.9) if len(names) == 1 else total * weight / sum(weights)
            if len(legs[name]) == 0 or rng.random() < 0.8:
                legs[name].append(
                    (hours, any_quote(rng, min(0.95, max(0.05, round(share * 200) / 200))))
                )
    it = board(
        mid,
        (f"Cup number {mid} winner" if names[0] != "Yes" else f"Cup number {mid} is played"),
        f"League {mid}",
        legs,
        source=rng.choice(["kalshi", "polymarket"]),
        every=rng.choice([1, 2]),
        last=NOW - rng.uniform(1, 110) * HOUR / 60,
    )
    if rng.random() < 0.4:
        keep_last_prices(it)
    # The fast poll sees a change at once, in the markets that it reads.
    if rng.random() < 0.5:
        for name, path in legs.items():
            for hours, quote in path[1:]:
                fast_poll(it, name, hours, quote)
    # Since the last poll it has written an answer's row, and a reading only after a jump.
    for leg in rng.sample(list(it.legs.values()), rng.randint(0, len(names))):
        quote = any_quote(rng, rng.randint(10, 180) / 200)
        if isinstance(quote, Quote) and quote.price is not None and leg.rows:
            leg.write(
                NOW - rng.uniform(0, 0.9) * (NOW - leg.rows[-1][0]),
                quote,
                it.source if rng.random() < 0.5 else None,
            )
    return it


# --- the card, and the page it has to agree with -------------------------------------------


@dataclass
class Card:
    rows: dict[int, dict[str, Any]]
    traps: dict[str, int]
    built: Any


async def produced(
    window: str, *boards: Board, before: tuple[Any, ...] = (), now: datetime = NOW
) -> Card:
    """What the real producer makes of a database that holds ``boards`` and the rows ``before``."""
    told: dict[str, Any] = {}
    stored = [b.stored(now) for b in boards]
    rows = [*before, *(market for market, _ in stored)]
    async with offline_database(rows, [p for _, points in stored for p in points]) as db:
        with page_clock(now):
            built = await bm.produce_biggest_movers(window, db, now=now, diagnostics=told)
    return Card(
        {row["market_id"]: row for row in getattr(built, "rows", ())}, told["trap_counts"], built
    )


async def movers(
    window: str, *boards: Board, before: tuple[Any, ...] = (), now: datetime = NOW
) -> Card:
    """The same with the company, so that there is a card whatever happens to ``boards``."""
    card = await produced(window, *boards, *company(), before=before, now=now)
    assert {91, 92, 93} <= set(card.rows), (card.built, card.traps)
    return card


async def served(
    producer: RoundupProducer, *boards: Board
) -> tuple[dict[str, Any], dict[str, Any], Any]:
    """The card, the collection behind it and the producer's answer, as the site builds them."""
    stored = [b.stored(NOW) for b in boards]
    async with offline_database(
        [m for m, _ in stored], [p for _, points in stored for p in points]
    ) as db:
        with page_clock(NOW):
            # The registry asks a producer about a time, and a replay asks about an older one.
            members = await producer.produce(db, now=NOW)
    return (
        compose_roundup_feed_item(producer, members),
        compose_roundup_container(producer, members),
        members,
    )


def with_its_own_page(
    path: tuple[float, float], *, rival: tuple[float, float] = (31, 30), one_winner: bool = False
) -> tuple[Board, Board]:
    """A list, and the yes-or-no page that one of its answers has to itself. None of that page's
    prices went into the history, so it makes no row of its own."""
    group = {"source": "polymarket", "group_id": "polymarket:77"}
    listed = one(
        {"Harbor Seals": path, "Bayview Owls": rival, "Cedar Bay": (22, 21)},
        mutually_exclusive=one_winner,
        market_type="field",
        **group,
    )
    leg = listed.legs["Harbor Seals"]
    own = board(
        2,
        "Will the Harbor Seals win the 2026 Pell Cup?",
        "Pell Cup",
        {"Yes": path, "No": (100 - path[0], 100 - path[1])},
        market_type="container_member",
        external_id=f"leg-{leg.id}",
        **group,
    )
    for side in own.legs.values():
        side.points.clear()
    return listed, own


def series(market: Any, readings: dict[int, list[Any]], *, start: datetime) -> list[dict[str, Any]]:
    """What the producer reads from the stored prices of the first answer. The page prints all."""
    now = PageNow(
        tuple(
            {"id": o.id, "name": o.name, "probability": float(o.current_probability)}
            for o in market.outcomes
        )
    )
    return bm._snapshot_series_for_market(
        market, market.outcomes, readings, page=now, answer=now.answers[0], start=start
    )


async def page(board: Board, when: datetime, *others: Board) -> dict[str, int | None]:
    """What the market's page printed at ``when``: a whole percent for each answer, or a dash.

    ``others`` stood in the database then. A list prints the numbers of its answers' own pages.
    """
    stored = [b.stored(when) for b in (board, *others)]
    return await printed_on(
        board.id, [m for m, _ in stored], [p for _, points in stored for p in points], when
    )


async def printed_on(
    market_id: int, markets, readings, when: datetime, held_back=frozenset()
) -> dict[str, int | None]:
    """The page of one market, rendered by the app from a database that holds only these rows."""
    async with offline_database(markets, readings) as db:
        loaded = (
            (
                await db.execute(
                    select(FuturesMarket)
                    .where(FuturesMarket.id == market_id)
                    .options(
                        selectinload(FuturesMarket.outcomes), selectinload(FuturesMarket.sport)
                    )
                )
            )
            .scalars()
            .all()
        )
        screens = await withheld_price_outcome_ids_for_markets(db, loaded)
        with page_clock(when):
            detail = _format_market_detail(
                loaded[0], None, screens[market_id] | held_back, fleet_newest_observation=when
            )
        own = await load_board_member_rendered_percents(db, loaded)
        apply_board_member_rendered_percents(detail["outcomes"], own.get(market_id))
    printed = {}
    for row in detail["outcomes"]:
        price, percent = row["probability"], row.get("rendered_percent")
        printed[row["name"]] = (
            None if price is None else whole_percent(price) if percent is None else percent
        )
    return printed


#: A market, what ``check`` expects of it, and on which card where that is not today's.
Case = tuple[Any, ...]


async def check(
    it: Board, expected: tuple[str, int, int] | None, window: str = "today", *others: Board
) -> Card:
    """``expected``: the answer, its percent then and now. The pages must have printed both."""
    card = await movers(window, it, *others)
    row = card.rows.get(IT)
    if expected is None:
        assert row is None, (row, card.traps)
        return card
    assert row is not None, card.traps
    answer, then, now = expected
    assert (
        row["outcome_name"],
        row["start_percent"],
        row["rendered_percent"],
    ) == expected, card.traps
    assert row["delta_points"] == now - then
    assert (await page(it, NOW, *others))[answer] == now
    assert (await page(it, NOW - LENGTH[window], *others))[answer] == then
    return card


def one(*legs: Any, **columns: Any) -> Board:
    """One contest: the paths of the clubs of ``FIELD`` in that order, or a dict of any answers."""
    named = legs[0] if isinstance(legs[0], dict) else dict(zip(FIELD, legs))
    return board(IT, "2026 Pell Cup Winner", "Pell Cup", named, **columns)


def yes(path: Path, **columns: Any) -> Board:
    return board(IT, "Port Ellery tram opens this winter", "Trams", {"Yes": path}, **columns)
