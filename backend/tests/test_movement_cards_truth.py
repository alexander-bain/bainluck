"""The numbers on Discover's movement cards are the numbers on the markets' pages (#9878).

Each test stores what the venue polls leave behind in a private in-memory database and runs the
real producers on it. The card is then held against the market's own page, twice: the page now,
and the same page run on what was stored at the start of the window.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest

from app.models.models import FuturesOutcome
from app.utils import biggest_movers as bm
from app.utils import movement_readings as mr
from app.utils.futures_dated_trades import TRADE_OUTCOMES
from app.utils.futures_liveness import BOOK_REFUSED_KEY, VENUE_SETTLED_KEY
from app.utils.futures_verified_title import NFL_TITLE
from app.utils.long_shot_movers import build_long_shot_movers_producer
from app.utils.registered_futures_pairs import PRESIDENTIAL_RACE_2028
from app.utils.roundup_containers import ROUNDUP_PRODUCERS
from app.utils.stream_history_points import HISTORY_KEEPALIVE_S
from app.utils.venue_competition import POLYMARKET_EVENT_SLUG_KEY
from scripts.movement_history import OfflineSession, offline_database, page_clock
from tests.lib_movement_cards import (
    DAY,
    FIELD,
    HOUR,
    IT,
    LENGTH,
    NO_BID,
    NOW,
    Board,
    Case,
    Path,
    Quote,
    another,
    any_board,
    board,
    check,
    company,
    fast_poll,
    folded,
    game,
    golf,
    graded,
    kalshi,
    keep_last_prices,
    knocked_out,
    movers,
    one,
    page,
    produced,
    rink,
    served,
    sportsbooks,
    streamed,
    tight,
    with_its_own_page,
    yes,
)

# --- the number now is the number on the page ----------------------------------------------


def _ahead() -> Board:
    """The fast poll moved the answer after the last reading was stored."""
    it = yes((20, 45))
    it.legs["Yes"].write(NOW - timedelta(minutes=4), tight(52), None)
    return it


def _registered_pair() -> Board:
    """A page that prints two venues as one number, whatever this row says."""
    it = yes((20, 45), source="polymarket")
    it.id = PRESIDENTIAL_RACE_2028.canonical.market_id
    return it


NUMBER_NOW: dict[str, Case] = {
    # fmt: off
    "a share of the whole field, at both ends": (
        lambda: one((30, 55), (34, 30), (29, 20), (24, 12)), ("Harbor Seals", 26, 47)),
    "the page is ahead of the price history": (_ahead, ("Yes", 20, 52)),
    "nobody has ever paid the price, and the page prints a dash": (
        lambda: yes([(10_000, 50), (10, kalshi(0.04, 0.44, 0.02))]), None),
    "an empty book, and the page prints a dash": (
        lambda: yes([(10_000, 20), (10, kalshi(0.03, 0.97, 0.50))]), None),
    "the last poll found no price at all": (
        lambda: yes([(10_000, 20), (10, 45), (1, kalshi(0.05, 0.95))]), None),
    "the only answer with a price on a board of three": (
        lambda: one((20, 45), [(10_000, NO_BID)], [(10_000, NO_BID)]), None),
    "a rival that left the field long ago": (
        lambda: one((30, 55), (40, 25), (30, 20), [(10_000, 20), (500, kalshi(0.0, 1.0))]),
        ("Harbor Seals", 30, 55)),
    "a slot that is held for nobody yet": (
        lambda: one(
            {
                "Harbor Seals": (30, 55), "Bayview Owls": (40, 25), "Cedar Bay": (30, 20),
                "Team C": (30, 30)}), ("Harbor Seals", 30, 55)),
    # fmt: on
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", NUMBER_NOW)
async def test_the_number_now_is_the_one_on_the_page(case):
    make, *rest = NUMBER_NOW[case]
    await check(make(), *rest)


@pytest.mark.asyncio
async def test_a_page_that_blends_two_venues_is_not_told_from_one_of_them():
    card = await movers("today", _registered_pair())
    assert PRESIDENTIAL_RACE_2028.canonical.market_id not in card.rows
    title = one((20, 45), (50, 30), (25, 20), external_id=f"{NFL_TITLE.kalshi_series}-31")
    assert IT not in (await movers("today", title)).rows
    same = yes((20, 45), source="polymarket")
    assert IT in (await movers("today", same)).rows


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path, then, now",
    [((67.5, 45), 67, 45), ((45, 67.5), 45, 67), ((67.5, 72.5), 67, 72)],
    ids=["then", "now", "then and now"],
)
async def test_a_list_prints_the_number_of_an_answer_s_own_page(path, then, now):
    """That page shares 100 out between Yes and No, so 67.5% is 67% there and 33% for No. Alone it
    would be 68%."""
    listed, own = with_its_own_page(path)
    await check(listed, ("Harbor Seals", then, now), "today", own)


@pytest.mark.asyncio
async def test_an_answer_without_a_page_of_its_own_is_rounded_as_usual():
    listed, own = with_its_own_page((31, 30), rival=(45, 67.5))
    await check(listed, ("Bayview Owls", 45, 68), "today", own)


@pytest.mark.asyncio
async def test_a_list_with_one_winner_shares_100_out_whatever_its_answers_own_pages_say():
    """It shares 100 out over 120, and then over 110."""
    listed, own = with_its_own_page((67.5, 45.5), rival=(30.5, 43.5), one_winner=True)
    await check(listed, ("Harbor Seals", 56, 41), "today", own)


# --- the number then is what the page printed then -----------------------------------------


def _the_foxes_are_out(ago: timedelta, **how: Any) -> Board:
    cup = one((20, 45), (30, 20), (25, 20), (20, 15))
    return knocked_out(cup, "Willow Foxes", ago, **how)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "since", [{}, {"Willow Foxes": [(10_000, NO_BID), (10, 25)]}], ids=["alone now", "alone then"]
)
@pytest.mark.parametrize(
    "source, expected",
    [("api_settlement", ("Harbor Seals", 30, 55)), ("game_score", None)],
    ids=["the venue's", "ours"],
)
async def test_the_last_open_answer_of_a_list_with_a_result_keeps_its_price(
    source, expected, since
):
    """559 A holds back the only price of three. A result of the venue's own says that it still
    looks after the list."""
    it = one({"Harbor Seals": (30, 55), "Bayview Owls": (40, 25), "Cedar Bay": (30, 20), **since})
    for name in ("Bayview Owls", "Cedar Bay"):
        knocked_out(it, name, 20 * DAY, resolution_source=source, current_probability=None)
    await check(it, expected)


#: When the Foxes were knocked out, before the start or after it, and the Seals' percents today and
#: this week. With the Foxes in, the page shares 100 out over 95, and with the Foxes at 0 over 75,
#: and now over 85. Seven days after the last write on their row they have a dash, and nothing is
#: shared out. A page that went from the one to the other between the two ends makes no row.
FOXES_OUT: dict[
    str, tuple[Callable[[timedelta], Board], tuple[int, int] | None, tuple[int, int] | None]
] = {
    # fmt: off
    "weeks before": (lambda start: _the_foxes_are_out(start + 20 * DAY), (20, 45), (20, 45)),
    "days before": (lambda start: _the_foxes_are_out(start + 3 * DAY), (27, 53), None),
    "days before, and stored at 0 since": (
        lambda start: _the_foxes_are_out(start + 3 * DAY, stored=True), (27, 53), (27, 53)),
    "weeks before, and written again since": (
        lambda start: _the_foxes_are_out(start + 20 * DAY, last_updated=NOW - HOUR), (27, 53),
        (27, 53)),
    "an hour before": (lambda start: _the_foxes_are_out(start + HOUR), (27, 53), None),
    "an hour before, and stored at 0 since": (
        lambda start: _the_foxes_are_out(start + HOUR, stored=True), (27, 53), (27, 53)),
    "days before, and last read long before that": (
        lambda start: _the_foxes_are_out(start + 3 * DAY, read=start + 9 * DAY), (27, 53), None),
    "five hours after": (lambda start: _the_foxes_are_out(start - 5 * HOUR), (21, 53), (21, 53)),
    "five hours after, and stored at 0 since": (
        lambda start: _the_foxes_are_out(start - 5 * HOUR, stored=True), (21, 53), (21, 53)),
    "after, and last read hours before": (
        lambda start: _the_foxes_are_out(start - 2 * HOUR, read=start + 9 * HOUR), None, None),
    "nobody noted when, and stored at 0 since before": (
        lambda start: _the_foxes_are_out(start + 5 * HOUR, stored=True, price_changed_at=None),
        (27, 53), (27, 53)),
    "nobody noted when, and read for hours after": (
        lambda start: _the_foxes_are_out(start - 5 * HOUR, price_changed_at=None), (21, 53),
        (21, 53)),
    "nobody noted when, and last read before": (
        lambda start: _the_foxes_are_out(
            start + HOUR, price_changed_at=None, last_updated=NOW - HOUR), None, None),
    "nobody noted when, in a row from before": (
        lambda start: _the_foxes_are_out(start + HOUR, price_changed_at=None), (27, 53), None),
    # fmt: on
}


@pytest.mark.asyncio
@pytest.mark.parametrize("window", ["today", "this_week"])
@pytest.mark.parametrize("case", FOXES_OUT)
async def test_the_others_share_100_since_a_rival_is_out(case, window):
    make, *ends = FOXES_OUT[case]
    printed = ends[window == "this_week"]
    await check(make(LENGTH[window]), printed and ("Harbor Seals", *printed), window)


def _fast_poll_before_the_start() -> Board:
    """The leader moved ten minutes before the start and was read then. Its rivals were not."""
    before = DAY + timedelta(minutes=10)
    it = one(
        [(10_000, 30), (before / HOUR, 36), (10, 55)],
        (34, 30),
        (29, 20),
        (24, 12),
        last=NOW - timedelta(minutes=65),
    )
    seals = it.legs["Harbor Seals"]
    seals.write(NOW - before, tight(36), "kalshi")
    for store in (seals.rows, seals.points):
        store.sort(key=lambda r: r[0] if isinstance(r, tuple) else r["captured_at"])
    return it


def _candle_at_the_start() -> Board:
    """A history job filled in an hour for which the page had no price."""
    it = yes([(10_000, kalshi(0.0, 1.0)), (22, 45)])
    it.legs["Yes"].point(NOW - DAY - timedelta(minutes=35), Quote(0.20, last=0.20), "kalshi")
    return it


def _silent(since: float, until: float, path: Path = (20, 45), **columns: Any) -> Board:
    """No poll reached the venue between ``since`` and ``until`` hours ago."""
    it = yes(path, **columns)
    leg = it.legs["Yes"]
    gone = (NOW - since * HOUR, NOW - until * HOUR)
    leg.points = [p for p in leg.points if not gone[0] < p["captured_at"] < gone[1]]
    leg.rows = [r for r in leg.rows if not gone[0] < r[0] < gone[1]]
    return it


def _run_over_the_start(count: int, *, hours: float = 40) -> Board:
    """The readings around the start are one row: ``count`` equal readings, or one that was
    closed when the next one came."""
    it = _silent(24 + hours, 24 - hours / 4, (20, 45))
    first = NOW - DAY - hours * HOUR
    it.legs["Yes"].point(
        first, tight(20), "kalshi", count=count, until=NOW - DAY + hours / 4 * HOUR
    )
    it.legs["Yes"].points.sort(key=lambda p: p["captured_at"])
    return it


def _run_until_the_start() -> Board:
    """20% from a hundred equal readings that ended 25 minutes before, and 45% since ten minutes after."""
    it = yes((45, 45))
    leg, start = it.legs["Yes"], NOW - DAY
    leg.rows = [(start - 10 * DAY, tight(20)), *(row for row in leg.rows if row[0] > start)]
    leg.points = [p for p in leg.points if p["captured_at"] > start]
    leg.point(start - 10 * DAY, tight(20), "kalshi", count=100, until=start - timedelta(minutes=25))
    leg.point(start + timedelta(minutes=10), tight(45), "kalshi")
    return it


#: Nobody can say what it is worth: the poll writes no price.
NO_PRICE = kalshi(0.02, 0.98)
#: Somebody asks two cents, and nobody bids. The venue's last trade is the price.
_ONLY_ASKED = kalshi(0.0, 0.02, 0.02)
#: The last poll before the start of a day was two hours before it, all but five minutes.
EARLIER = NOW - timedelta(minutes=115)


def _first_read_just_after() -> Board:
    it = yes([(23.9, 20), (10, 45)])
    leg, first = it.legs["Yes"], NOW - DAY + timedelta(minutes=5)
    leg.points[0]["captured_at"], leg.rows[0] = first, (first, leg.rows[0][1])
    return it


def _in_the_fast_poll(it: Board, *moved: tuple[str, float, float]) -> Board:
    """Between two polls the fast one stored these answers alone: (name, hours ago, percent)."""
    for name, hours, percent in moved:
        fast_poll(it, name, hours, percent)
    return it


def _a_rival_for_a_while(
    *changes: tuple[float, float],
    usual: float = 4,
    others: tuple[tuple[float, float], ...] = ((40, 52), (30, 22), (26, 22)),
) -> Board:
    """The Seals stand still over the start. Each change of a rival is stored at once."""
    it = one(*others, [(10_000, usual), *changes])
    return _in_the_fast_poll(it, *((FIELD[len(others)], *at) for at in changes))


def _on_polymarket(then: float, now: float, *between: tuple[float, Any]) -> Board:
    """Read every hour, with a narrow book unless ``between`` says otherwise."""
    path = [(10_000, then), *between, (10, now)]
    return yes(sorted(path, key=lambda at: -at[0]), source="polymarket", every=1)


def _without_polls(it: Board, since: float, until: float) -> Board:
    """Between these hours no poll stored a thing."""
    for leg in it.legs.values():
        leg.rows = [r for r in leg.rows if not until < (NOW - r[0]) / HOUR < since]
        leg.points = [p for p in leg.points if not until < (NOW - p["captured_at"]) / HOUR < since]
    return it


def _for_a_while(
    *stretches: tuple[float, float], usual: float = 33, other: float = 45, now: float | None = None
) -> Board:
    """In these hours, (from, until), the price is ``other``, and each change is stored. ``now`` came ten hours ago."""
    changes = [
        (at, percent)
        for since, until in stretches
        for at, percent in ((since, other), (until, usual))
    ]
    it = yes([(10_000, usual), *changes, *([] if now is None else [(10, now)])], every=1)
    return _in_the_fast_poll(it, *(("Yes", *change) for change in changes))


def _up_and_down(it: Board, *parts: tuple[float, float, int, int]) -> Board:
    """Every change is stored, and there are many: (from, until, how many an hour, percent)."""
    for since, until, an_hour, percent in parts:
        for k in range(round((since - until) * an_hour)):
            fast_poll(it, "Yes", since - (k + 0.5) / an_hour, percent + k % 2)
    return it


def _not_read(it: Board, name: str, since: float, until: float = 0, **columns: Any) -> Board:
    """The polls refused the answer's book in these hours, and left its last price on the page."""
    leg = it.legs[name]
    gone = (NOW - since * HOUR, NOW - until * HOUR)
    leg.points = [p for p in leg.points if not gone[0] < p["captured_at"] < gone[1]]
    leg.rows = [r for r in leg.rows if not gone[0] < r[0] < gone[1]]
    leg.columns.update(columns)
    return it


def _nobody_read_the_rival(**columns: Any) -> Board:
    """Each poll around the start found another price, so none shows that it read the whole list."""
    it = one(
        [
            # fmt: off
            (10_000, 28), (27, 29), (25, 30), (23, 31), (21, 32), (10, 50),
            # fmt: on
        ],
        [(10_000, 50)],
        **columns,
    )
    rival = it.legs["Bayview Owls"]
    rival.points = [p for p in rival.points if p["captured_at"] > NOW - 12 * HOUR]
    return it


def _days(first: Path, **columns: Any) -> Board:
    """The page lists a stretch of days until the last of them is over."""
    return board(
        IT,
        "When will the Old Mill bridge reopen?",
        "Bridges",
        {
            "October 8 - 12": first,
            "October 13 - 31": [(10_000, 28), (41, 88)],
            "November or later": (12, 12),
        },
        **columns,
    )


def _left_behind(window: str) -> Board:
    """No poll has read one of four since nine days before the start."""
    it = one((40, 55), (40, 30), (30, 25), (24, 24), days=60)
    return _not_read(it, "Willow Foxes", LENGTH[window] / HOUR + 9 * 24)


def _a_rival_moved_before_the_start(to: float, answer_after: float) -> Board:
    """Ten minutes after the last poll before the start the fast one stored a rival alone."""
    it = one(
        [(10_000, 40), (23.5, answer_after), (10, 60)],
        (34, 22),
        (14, 8),
        [(10_000, 12), (24 + 50 / 60, to), (10, 10)],
        last=NOW - HOUR,
    )
    return fast_poll(it, "Willow Foxes", 24 + 50 / 60, to)


def _gone_over_the_start(**columns: Any) -> Board:
    """Only the last poll before the start found no price for the answer."""
    path = [(10_000, 30), (24.5, NO_BID), (23.5, 30), (10, 55)]
    return one(path, (48, 30), (22, 15), **columns)


def _only_rival_moved(**columns: Any) -> Board:
    return one(
        [(10_000, 50), (23.5, 51), (10, 70)],
        [(10_000, 70), (24.8, 45), (10, 30)],
        last=NOW - HOUR,
        **columns,
    )


#: Somebody bids a cent and somebody asks 52, and the last trade was at 52.
_OFFER = kalshi(0.01, 0.52, 0.52)


#: What the app stores of a list that is proved to have just one winner.
_PROVED = {"exhaustive": True, "expected_winners": 1, "outcome_relation": "competitors"}


def _nobody_took_the_offer(
    *since: tuple[float, Any],
    then: Quote = _OFFER,
    seals: float = 40,
    rival: Path = (35, 25),
    proved: bool = True,
    **columns: Any,
) -> Board:
    """Of a list that is known to have one winner the page prints no offer that nobody has taken."""
    known = {"market_type": "field", "market_metadata": {"shape": _PROVED}}
    it = one((seals, 55), rival, (30, 25), [(10_000, then), *since], **(known if proved else {}))
    it.legs["Willow Foxes"].columns.update(volume_24h_at=NOW, **columns)
    return it


def _listed_again(
    source: str, last: float = 12, *, foxes: float = 25, priced: float = 72, **how: Any
) -> Board:
    """Three days ago the venue closed an answer and listed it again. The page shows the new one."""
    it = one(
        {
            "Harbor Seals": (50, 62),
            "Bayview Owls": (last, last),
            "Cedar Bay": (30, 20),
            "Willow Foxes": (foxes, 18),
            "Bayview Owls again": [(priced, 11)],
        },
        source=source,
    )
    it.legs["Bayview Owls again"].name = "Bayview Owls"
    return knocked_out(it, "Bayview Owls", 3 * DAY, **how)


def _refreshed_without_a_stamp(**columns: Any) -> Board:
    """A rival's price was taken away ten hours before the start. Three hours after the start the
    hourly refresh of old markets wrote another one, and it leaves no stamp."""
    it = one(
        (41, 56),
        (33, 25),
        (21, 15),
        [(10_000, 12), (34, Quote(None)), (21, Quote(0.0 if columns else 0.1))],
        source="polymarket",
    )
    it.legs["Willow Foxes"].columns.update(price_changed_at=NOW - 34 * HOUR, **columns)
    return it


def _first_traded_since() -> Board:
    it = one((38, 52), (31, 25), (20, 11), (11, 12))
    return graded(it, "Willow Foxes", opening_captured_at=NOW - 21 * HOUR)


def _two_polls_in_one_second(first: float, second: float) -> Board:
    """The page prints what the second of them wrote."""
    it = yes([(10_000, second), (10, 55)])
    leg = it.legs["Yes"]
    for point in [p for p in leg.points if p["captured_at"] < NOW - 11 * HOUR]:
        quote = tight(first)
        leg.points.insert(
            leg.points.index(point),
            {**point, "probability": quote.price, "yes_bid": quote.bid, "yes_ask": quote.ask},
        )
    return it


NUMBER_THEN: dict[str, Case] = {
    # fmt: off
    "the price changed just after the start": (
        lambda: yes([(10_000, 20), (24, 45)], last=NOW - timedelta(minutes=115)), ("Yes", 20, 45)),
    "a dip just after the start is not where it began": (
        lambda: yes([(10_000, 45), (24, 20), (10, 45)], last=NOW - timedelta(minutes=115)), None),
    "the rivals were read an hour before": (_fast_poll_before_the_start, ("Harbor Seals", 29, 47)),
    # 32% of a list of three, and 30% beside a dash. Nobody noted when it was added.
    "a contender who joined since": (lambda: one((30, 55), (34, 30), (29, 20), [(12, 12)]), None),
    "a contender who joined since, and the others filled the list": (
        lambda: one((36, 55), (38, 30), (29, 20), [(12, 12)]), ("Harbor Seals", 35, 47)),
    # The page printed 41% beside its dash. Of a list of three it would have been 43%.
    "a rival that stood there with a dash got its first price since": (
        lambda: one((41, 56), (33, 30), (21, 20), [(10_000, NO_BID), (12, 12)]), None),
    "a rival that stood there with a dash got its first price since, and the others filled the list": (
        lambda: one((41, 56), (38, 30), (25, 20), [(10_000, NO_BID), (12, 12)]),
        ("Harbor Seals", 39, 48)),
    "a stretch of days that has passed since": (
        lambda: _days([(10_000, 60), (41, 1)]), ("October 13 - 31", 28, 88), "this_week"),
    "a stretch of days that has passed since, and the venue graded it": (
        lambda: knocked_out(_days([(10_000, 60), (41, 1)]), "October 8 - 12", 30 * HOUR),
        ("October 13 - 31", 28, 88), "this_week"),
    "the only price of three, one of which has passed since": (
        lambda: board(
            IT, "When does the Old Mill bridge open?", "Bridges",
            {
                "Before October 14, 2025": [(10_000, NO_BID)],
                "Before November 1, 2025": [(10_000, NO_BID), (10, 22)],
                "Before January 1, 2026": (93, 70)}, mutually_exclusive=False), None),
    "a rival that Kalshi listed again under a new id": (
        lambda: _listed_again("kalshi"), ("Harbor Seals", 43, 56), "this_week"),
    "a rival that Polymarket listed again under a new id": (
        lambda: _listed_again("polymarket"), ("Harbor Seals", 43, 56), "this_week"),
    # The page lists the new one alone, whatever price the verdict left on the old one.
    "a rival that Kalshi had listed again by then": (
        lambda: _listed_again("kalshi", left=True), ("Harbor Seals", 43, 56)),
    "a rival that Polymarket had listed again by then": (
        lambda: _listed_again("polymarket", 40, left=True), ("Harbor Seals", 43, 56)),
    # Until then its first row may have been there alone, with 0%, and the page made 100 of the 97.
    "a rival that Kalshi had closed by then, and its new row got its first price since": (
        lambda: _listed_again("kalshi", foxes=17, priced=12), None),
    "the same, in a list that adds up to more than 100": (
        lambda: _listed_again("kalshi", priced=12), ("Harbor Seals", 48, 56)),
    # No more than one of them can win, so the page prints neither.
    "the answer and a rival stood near 100": (lambda: one((97, 60), (96, 25), (30, 15)), None),
    "two rivals stood near 100": (
        lambda: one(
            {
                "Harbor Seals": (30, 52), "Cedar Bay": (40, 28), "Willow Foxes": (10, 10),
                "Bayview Owls": [(10_000, 97), (10, 5)], "Calder Kites": [(10_000, 97), (10, 5)]}),
        ("Harbor Seals", 30, 52)),
    "a rival that no poll has read since nine days before a day ago": (
        lambda: _left_behind("today"), ("Harbor Seals", 36, 50)),
    "a rival that no poll has read since nine days before a week ago": (
        lambda: _left_behind("this_week"), ("Harbor Seals", 36, 50), "this_week"),
    "a rival rose after the answer's last reading, and the answer moved just after the start": (
        lambda: _a_rival_moved_before_the_start(30, 41), ("Harbor Seals", 34, 60)),
    "a rival fell after the answer's last reading, and the answer moved just after the start": (
        lambda: _a_rival_moved_before_the_start(2, 41), ("Harbor Seals", 44, 60)),
    "a rival rose after the answer's last reading, and the answer stood still": (
        lambda: _a_rival_moved_before_the_start(30, 40), ("Harbor Seals", 34, 60)),
    "a day that has passed since has its line in the old list, and one from before has none": (
        lambda: board(
            IT, "Pell snow falls first", "Snow",
            {"October 31": (40, 55), "November 30": (50, 35), "October 5": (10, 10)}),
        ("October 31", 44, 61)),
    # It was read last before the week began, and the page held it back soon after the start.
    "a rival that the venue dropped hours before a week ago": (
        lambda: _not_read(
            one([(10_000, 45), (10, 66)], (50, 50), [(10_000, 25), (10, 41)]), "Bayview Owls",
            7 * 24 + 6), ("Harbor Seals", 37, 62), "this_week"),
    # It took ten points from the answer's share for one hour, and the answer's own price stood still.
    "a rival's price of a single poll": (
        lambda: one((40, 52), (30, 22), (26, 22), [(10_000, 4), (24.5, 40), (23.5, 4)], every=1),
        None),
    # The page did print 38 then, and without the slip it was 40 before and after.
    "a slip of a rival that hardly changes the number": (
        lambda: one((40, 52), (30, 22), (26, 22), [(10_000, 4), (24.5, 9), (23.5, 4)], every=1),
        ("Harbor Seals", 38, 52)),
    "a slip of a rival that moves the number by three": (
        lambda: one((40, 52), (30, 22), (26, 22), [(10_000, 4), (24.5, 12), (23.5, 4)], every=1),
        None),
    "five points on the page, and four of them without a rival's slip": (
        lambda: one((47, 52.5), (30, 30), (19, 18.5), [(10_000, 4), (24.5, 9), (23.5, 4)], every=1),
        None),
    # The fast poll and the stream store a jump several times, and its way back in steps.
    "a rival's price of forty minutes, which two polls read": (
        lambda: _a_rival_for_a_while((24.3, 40), (24.0, 42), (23.9, 41), (23.6, 4)), None),
    "a rival's price of forty minutes that came back in steps": (
        lambda: _a_rival_for_a_while((24.3, 40), (23.9, 26), (23.8, 15), (23.6, 4)), None),
    "a rival's price of two hours was no slip": (
        lambda: _a_rival_for_a_while((25.3, 40), (24.3, 41), (23.3, 4)), ("Harbor Seals", 29, 52)),
    # Three points of it are four of the answer's share.
    "a small slip of a rival that moved the number": (
        lambda: _a_rival_for_a_while((24.3, 6), (23.6, 9), usual=9, others=((84, 60), (8, 30))),
        None),
    # Up six points from 46, and four from the usual 48.
    "a slip of a rival that makes the last points of the move": (
        lambda: one((48, 52), (30, 26), (18, 18), [(10_000, 4), (24.5, 9), (23.5, 4)], every=1),
        None),
    "an offer that nobody has taken": (lambda: _nobody_took_the_offer(volume_24h=0), None),
    # Nobody noted how much was traded at the start: the page printed 26%, or 38% beside a dash.
    "an offer that somebody has taken": (lambda: _nobody_took_the_offer(volume_24h=20), None),
    "another offer that nobody has taken": (
        lambda: _nobody_took_the_offer((12, kalshi(0.01, 0.55, 0.55)), volume_24h=0), None),
    "an offer that nobody had taken, and people trade it now": (
        lambda: _nobody_took_the_offer((12, 10), volume_24h=500), None),
    "an offer above a trade at another price": (
        lambda: _nobody_took_the_offer(
            (12, 10), then=Quote(0.52, 0.01, 0.52, 0.30), volume_24h=500), ("Harbor Seals", 26, 48)),
    "an offer that nobody has taken, on a list that can have two winners": (
        lambda: _nobody_took_the_offer(proved=False, volume_24h=0), ("Harbor Seals", 26, 35)),
    # Two of them above 50% can't both be right, and the book of one says nothing. The page held it back.
    "a last trade above 50 beside an empty book, and another favourite": (
        lambda: _nobody_took_the_offer(
            (12, 10), then=kalshi(0.01, 0.97, 0.51), seals=20, rival=(52, 20), volume_24h=500),
        None),
    "a last trade above 50 beside an empty book, and no other favourite": (
        lambda: _nobody_took_the_offer(
            (12, 10), then=kalshi(0.01, 0.97, 0.51), seals=20, rival=(40, 20), volume_24h=500),
        ("Harbor Seals", 14, 50)),
    "a rival got another price without a stamp, after its last one was taken away": (
        _refreshed_without_a_stamp, None),
    "a rival got its result without a stamp, after its price was taken away": (
        lambda: _refreshed_without_a_stamp(is_winner=False, resolution_source="api_settlement"),
        None),
    "two polls in one second, and the second found less": (
        lambda: _two_polls_in_one_second(36, 30), ("Yes", 30, 55)),
    "two polls in one second, and the second found more": (
        lambda: _two_polls_in_one_second(30, 36), ("Yes", 36, 55)),
    "a rival that nobody has ever bid on": (
        lambda: one((30, 55), (40, 25), (30, 20), [(10_000, NO_BID)]), ("Harbor Seals", 30, 55)),
    "a rival that nobody has ever bid on, and the others do not fill the board": (
        lambda: one((20, 65), (26, 27), [(10_000, NO_BID)]), ("Harbor Seals", 20, 65)),
    # The list adds up to 155 and then to 100. The page went up by 20, and the answer's own price by 9.
    "most of the climb came from the prices of the others": (
        lambda: one((31, 40), (72, 35), (52, 25)), None),
    "half of the climb is the answer's own": (
        lambda: one((30, 40), (70, 35), (50, 25)), ("Harbor Seals", 20, 40)),
    # 559 A: on a list of three or more the page holds back the only price there is.
    "the only price of three": (
        lambda: one((30, 55), [(10_000, NO_BID), (10, 25)], [(10_000, NO_BID), (10, 20)]), None),
    "the only price of three that somebody bids on": (
        lambda: one(
            (30, 55), [(10_000, Quote(0.08, 0.0, 0.16, 0.08)), (10, 25)],
            [(10_000, NO_BID), (10, 20)]), None),
    "the only price of three, once a rival had lost its own": (
        lambda: one(
            (30, 55), [(10_000, 20), (26.5, NO_BID), (10, 25)], [(10_000, NO_BID), (10, 20)]),
        None),
    "the only price of three that can all come true": (
        lambda: one(
            (30, 55), [(10_000, NO_BID), (10, 25)], [(10_000, NO_BID), (10, 20)],
            mutually_exclusive=False), None),
    "the only price of two": (
        lambda: one((30, 55), [(10_000, NO_BID), (10, 45)]), ("Harbor Seals", 30, 55)),
    # Of three the page would have held it back, and nobody noted when the third was added.
    "the only price of two, before a third joined": (
        lambda: one((30, 55), [(10_000, NO_BID), (10, 25)], [(12, 20)]), None),
    # The page rounds the others down to their sum when it holds a rival back for an empty bid.
    "a rival that nobody bids on, and the others end in halves": (
        lambda: one(
            {
                "Harbor Seals": (18.5, 69), "Bayview Owls": (46.5, 10), "Calder Kites": (15, 9),
                "Cedar Bay": (5.5, 4), "Willow Foxes": [(10_000, NO_BID)]}),
        ("Harbor Seals", 18, 69)),
    # It has the same dash with its last price on the page as without it.
    "a rival that nobody bid on may have lost its price before the start": (
        lambda: one(
            {
                "Harbor Seals": (18.5, 69), "Bayview Owls": (46.5, 10), "Calder Kites": (15, 9),
                "Cedar Bay": (5.5, 4),
                "Willow Foxes": [
                    (10_000, _ONLY_ASKED), (300, NO_BID), (15, _ONLY_ASKED), (5, NO_BID)]}),
        ("Harbor Seals", 18, 69)),
    "a rival that somebody bid on may have lost its price before the start": (
        lambda: one(
            {
                "Harbor Seals": (18.5, 69), "Bayview Owls": (46.5, 10), "Calder Kites": (15, 9),
                "Cedar Bay": (5.5, 4),
                "Willow Foxes": [
                    (10_000, kalshi(0.01, 0.03)), (300, NO_BID), (15, _ONLY_ASKED), (5, NO_BID)]}),
        None),
    "a rival was knocked out an hour before the start": (
        lambda: one(
            [(10_000, 40), (25, 57), (10, 75)], [(10_000, 30), (25, 43), (10, 25)],
            [(10_000, 30), (25, NO_BID)]), ("Harbor Seals", 57, 75)),
    "a rival lost its price in the last poll before the start, and has one again": (
        lambda: one(
            {
                "Harbor Seals": (20, 45), "Bayview Owls": (30, 16), "Willow Foxes": (33, 21),
                "Cedar Bay": [(10_000, 5), (24.5, NO_PRICE), (15, 18)]}), None),
    "the next poll came ten minutes after the start": (
        lambda: one(
            [(10_000, 30), (24, 29), (10, 45)], [(10_000, 40), (24, 15), (10, 15)],
            [(10_000, 45), (24, 52), (10, 40)], last=NOW - timedelta(minutes=110)),
        ("Harbor Seals", 26, 45)),
    # A poll that finds no price either blanks the answer or leaves its last price on the page.
    # Where the two would print different numbers, nobody can say what the page printed.
    "the other side had no price in the last poll before the start": (
        lambda: one(
            {
                "Yes": [(10_000, NO_BID), (25, 33), (10, 27)],
                "No": [(10_000, 7), (25, NO_PRICE), (10, 73)]}), None),
    "a rival had no price in one poll, and the next one found it again": (
        lambda: one((30, 55), (40, 25), [(10_000, 60), (25, NO_PRICE), (23, 60), (10, 20)]), None),
    "a rival had no price at the start, and the fast poll found one before the next poll did": (
        lambda: _in_the_fast_poll(
            one(
                [(10_000, 40), (25, 30), (10, 55)], [(10_000, 20), (25, 40), (10, 25)],
                [(10_000, 60), (25, NO_PRICE), (10, 20)]), ("Cedar Bay", 21.5, 60)), None),
    # Minutes after the start is not at the start: the page did not list it, or printed a dash.
    "an answer that was added six minutes after the start": (
        lambda: one(
            {"Bayview Owls": (40, 20), "Harbor Seals": [(23.9, 30), (10, 55)]},
            last=NOW - timedelta(minutes=110)), None),
    "its first price came five minutes after the start": (_first_read_just_after, None),
    "a rival got its first price minutes after the start": (
        lambda: fast_poll(
            one(
                (45, 70), (60, 40), [(10_000, NO_PRICE), (23.9, 60), (10, 10)],
                last=NOW - timedelta(minutes=20)), "Cedar Bay", 23.9, 60),
        ("Harbor Seals", 43, 58)),
    "a long shot had no price in one poll, and it makes no difference": (
        lambda: one(
            (30, 55), (70, 45),
            [(10_000, kalshi(0.001, 0.003)), (25, NO_PRICE), (23, kalshi(0.001, 0.003))]),
        ("Harbor Seals", 30, 55)),
    "a rival was gone in the first poll after the start": (
        lambda: _in_the_fast_poll(
            one(
                [(10_000, 30), (24.2, 36), (10, 55)], (30, 30),
                [(10_000, 50), (24, NO_PRICE), (10, 15)], last=EARLIER),
            ("Harbor Seals", 24.2, 36)), None),
    "the fast poll blanked a rival before the start, and the next poll found no price for it either": (
        lambda: _in_the_fast_poll(
            one(
                {
                    "Harbor Seals": (40, 63), "Cedar Bay": (14, 14),
                    "Bayview Owls": [(10_000, 50), (24.5, 5), (10, 18)],
                    "Willow Foxes": [(10_000, 22), (24.5, NO_BID), (10, 5)]}, last=EARLIER),
            ("Bayview Owls", 24.5, 5), ("Willow Foxes", 24.5, NO_BID)), None),
    "the fast poll stored two of three": (
        lambda: _in_the_fast_poll(
            one(
                [(10_000, 30), (24.2, 36), (10, 55)], [(10_000, 50), (24.2, 44), (10, 30)],
                (40, 40), last=EARLIER), ("Harbor Seals", 24.2, 36), ("Bayview Owls", 24.2, 44)),
        ("Harbor Seals", 30, 44)),
    "a rival moved in the fast poll after the answer was last read": (
        lambda: _in_the_fast_poll(
            one((40, 55), [(10_000, 30), (24.5, 60), (10, 30)], (30, 15), last=EARLIER),
            ("Bayview Owls", 24.5, 60)), ("Harbor Seals", 31, 55)),
    "a rival whose book was refused for days, with its last price on the page all along": (
        lambda: _not_read(one((30, 55), (40, 25), (45, 45)), "Cedar Bay", 60),
        ("Harbor Seals", 26, 44)),
    "a rival whose book was refused for days, and that has a new price since": (
        lambda: _not_read(one((30, 55), (40, 25), (60, 20)), "Cedar Bay", 60, 10), None),
    # Some writers take a price away and leave the time of its last change as it was.
    "a rival that lost its price since, without a stamp": (
        lambda: _not_read(
            one((30, 65), (40, 50), [(10_000, 60), (20, NO_PRICE)]), "Cedar Bay", 0,
            price_changed_at=NOW - 40 * DAY), ("Harbor Seals", 23, 57)),
    "nobody bid at the start": (lambda: yes([(10_000, kalshi(0.0, 0.35, 0.30)), (10, 50)]), None),
    "nobody had ever paid the price at the start": (
        lambda: yes([(10_000, kalshi(0.04, 0.44, 0.02)), (10, 50)]), None),
    "a last trade then, the middle of a book now": (
        lambda: yes([(10_000, kalshi(0.28, 0.44, 0.29)), (10, 40)]), None),
    "the middle of a book then, a last trade now": (
        lambda: yes([(10_000, 40), (10, kalshi(0.22, 0.44, 0.23))]), None),
    "just five points": (lambda: yes((20, 25)), ("Yes", 20, 25)),
    "last trades beside a book ten points wide": (
        lambda: yes([(10_000, kalshi(0.20, 0.30, 0.21)), (10, kalshi(0.40, 0.50, 0.49))]), None),
    "a book with one side": (
        lambda: yes(
            [(10_000, Quote(0.20, None, 0.24)), (10, Quote(0.45, None, 0.49))],
            source="polymarket"), None),
    "a price that its own book does not hold": (
        lambda: yes([(10_000, 20), (10, Quote(0.45, 0.20, 0.22, 0.30))], source="polymarket"),
        None),
    # Its stream stores a price alone, and leaves the book of the last poll on the row.
    "Polymarket's stream stored the last price before the start": (
        lambda: streamed(_on_polymarket(20, 45), "Yes", (24.05, 22)), ("Yes", 22, 45)),
    "Polymarket's stream stored the last price now": (
        lambda: streamed(_on_polymarket(20, 45), "Yes", (0.6, 47), (0.02, 49)), ("Yes", 20, 49)),
    "Polymarket's stream stored both": (
        lambda: streamed(_on_polymarket(20, 45), "Yes", (24.05, 22), (0.02, 49)), ("Yes", 22, 49)),
    "Polymarket's stream stored it, and a wide book had gone narrow before": (
        lambda: streamed(
            _on_polymarket(20, 45, (25.5, Quote(0.2, 0.10, 0.30)), (24.5, 20)), "Yes", (24.05, 22)),
        ("Yes", 22, 45)),
    "Polymarket's stream stored it between a narrow book and a wide one": (
        lambda: streamed(
            _on_polymarket(20, 45, (23.5, Quote(0.2, 0.10, 0.30)), (22, 20)), "Yes", (24.05, 22)),
        None),
    "Polymarket's stream stored it on the row, and a poll found a wide book": (
        lambda: streamed(
            _on_polymarket(20, 45, (3.5, Quote(0.45, 0.30, 0.60))), "Yes", (0.02, 49)), None),
    "Polymarket's stream stored it, and no poll had read the book for hours": (
        lambda: streamed(
            _without_polls(_on_polymarket(20, 45), 28.5, 20.5), "Yes", (24.3, 22)), None),
    "nobody bid at the start, and the page printed a price all the same": (
        lambda: yes([(10_000, Quote(0.04, 0.0, 0.08)), (10, 30)], source="polymarket"), None),
    "a price that held for eight hours over the start": (
        lambda: yes([(10_000, 20), (28.5, 45), (20.5, 20)]), ("Yes", 45, 20)),
    # The prices add up to 150, and the page shares 100 out over them. It printed 36% and prints 40%.
    "six points at the venue, and four on the page": (
        lambda: one((54, 60), (50, 47), (46, 43)), None),
    # Another answer still has a price, so the page shares 100 out and prints 91%.
    "all but decided at the venue, and not on the page": (
        lambda: one(
            [(10_000, 50), (10, Quote(0.996, 0.994, 0.998))], (50, 10), source="polymarket"), None),
    # The page printed 37 then. The reading says 30.
    "nothing is known of a rival then": (_nobody_read_the_rival, None),
    # The polls found no price for two rivals. The page kept the last one of the first, and had a
    # dash for the other. It printed 29%.
    "one rival kept its last price, and another one had lost its own": (
        lambda: keep_last_prices(
            one(
                (40, 70), [(10_000, 62), (30, kalshi(0.02, 0.98)), (10, 12)], (35, 12),
                [(10_000, 60), (28, NO_BID), (10, 6)])), None),
    # The page has no line for an "Other" of 90% or more, and shares 100 out over its price as well.
    "the rest of the field is at 97% now, and has no line on the page": (
        lambda: one({"Harbor Seals": (60, 5), "Other": (60, 97)}), ("Harbor Seals", 50, 5)),
    "nothing is known of a rival then, and several can win": (
        lambda: _nobody_read_the_rival(mutually_exclusive=False), ("Harbor Seals", 30, 50)),
    "a price that no page had at the time": (_candle_at_the_start, None),
    "a week whose start was not read": (
        lambda: _silent(7 * 24 + 30, 7 * 24 - 5), None, "this_week"),
    "a month whose start was not read": (
        lambda: _silent(30 * 24 + 80, 30 * 24 - 5), None, "this_month"),
    "three days in the middle of a week without a reading": (
        lambda: _silent(130, 58), ("Yes", 20, 45), "this_week"),
    "a run of equal readings over the start": (lambda: _run_over_the_start(26), ("Yes", 20, 45)),
    "a run of equal readings that ended just before the start": (
        _run_until_the_start, ("Yes", 20, 45)),
    "one reading, closed when the next came": (lambda: _run_over_the_start(1), None),
    "two readings two days apart": (lambda: _run_over_the_start(2), None),
    # The page printed a dash at the start.
    "no price in the last poll before the start, and a new one for its rival": (
        lambda: one(
            {
                "Yes": [(10_000, 38), (24.5, NO_BID), (22, 60)],
                "No": [(10_000, 82), (24.5, 77), (22, 60)]}), None),
    "minutes after that poll the fast one blanked the answer and moved its rival": (
        lambda: _in_the_fast_poll(
            one(
                [(10_000, 30), (25.8, NO_BID), (23, 40), (10, 55)],
                [(10_000, 80), (25.8, 30), (10, 40)], (20, 20), last=EARLIER),
            ("Harbor Seals", 25.8, NO_BID), ("Bayview Owls", 25.8, 30)), None),
    "no price in the last poll before the start, and the old one in the next": (
        lambda: _gone_over_the_start(every=1), None),
    "the same, where several can win": (
        lambda: _gone_over_the_start(every=1, mutually_exclusive=False), None),
    "the same, on a page of its own": (
        lambda: yes([(10_000, 30), (24.5, NO_BID), (23.5, 30), (10, 55)]), None),
    # It printed 53%, and two hours before 42%. The reading can be a poll that had no price for the answer.
    "a fast reading of the only rival after the last poll": (
        lambda: _in_the_fast_poll(_only_rival_moved(), ("Bayview Owls", 24.8, 45)), None),
    "the same on Polymarket, where a fast reading has no last trade": (
        lambda: _in_the_fast_poll(
            _only_rival_moved(source="polymarket"), ("Bayview Owls", 24.8, 45)),
        ("Harbor Seals", 53, 70)),
    "the stream stored the only rival after the last poll": (
        lambda: streamed(_only_rival_moved(), "Bayview Owls", (24.8, 45)),
        ("Harbor Seals", 53, 70)),
    "an hour ago the page held a rival back": (
        lambda: _a_rival_fell_lately(Quote(0.5, 0.01, 0.99)), ("Harbor Seals", 40, 52)),
    "four points for a single poll at the start": (
        lambda: yes([(10_000, 20), (24.5, 24), (23.5, 20), (10, 45)], every=1), ("Yes", 24, 45)),
    "a price that was a blip at the start": (
        lambda: yes([(10_000, 20), (25, 50), (23, 20), (10, 22)]), None),
    # Nobody can say whether it was not read or had no price.
    "nobody was read for five hours over the start": (lambda: _silent(28, 23), None),
    "a jump at the start that the next poll took back, and a climb much later": (
        lambda: yes([(10_000, 20), (24.5, 60), (22.5, 20), (10, 45)]), None),
    "a spike of forty minutes over the start": (
        lambda: _in_the_fast_poll(
            yes([(10_000, 20), (24.3, 61), (23.95, 30), (10, 45)]), ("Yes", 24.6, 60),
            ("Yes", 23.9, 30)), None),
    "a dip of minutes over the start, an hour after a climb": (
        lambda: _in_the_fast_poll(
            yes([(10_000, 26), (25, 49), (24.2, 17), (23.8, 49), (10, 43)]), ("Yes", 25, 49),
            ("Yes", 24.2, 17), ("Yes", 23.8, 49)), None),
    # Up by more than five and back within the hour. The start is a step on the way down.
    "a ramp of just an hour over the start": (
        lambda: _in_the_fast_poll(
            yes([(10_000, 20), (24.4, 26), (24.1, 24), (23.4, 20), (10, 45)]), ("Yes", 24.4, 26),
            ("Yes", 24.1, 24), ("Yes", 23.4, 20)), None),
    "a ramp over the start that came back most of the way": (
        lambda: _in_the_fast_poll(
            yes([(10_000, 20), (24.4, 30), (24.1, 25), (23.6, 24), (10, 45)]), ("Yes", 24.4, 30),
            ("Yes", 24.1, 25), ("Yes", 23.6, 24)), None),
    "a ramp over the start, hours after a spike": (
        lambda: _in_the_fast_poll(
            yes(
                [
                    (10_000, 20), (27.5, 40), (27.3, 20), (24.4, 26), (24.1, 24), (23.6, 20),
                    (10, 45)]), ("Yes", 27.5, 40), ("Yes", 27.3, 20), ("Yes", 24.4, 26),
            ("Yes", 24.1, 24), ("Yes", 23.6, 20)), None),
    "a spike over the start, after a night without a reading": (
        lambda: _in_the_fast_poll(_silent(35, 22), ("Yes", 24.5, 60), ("Yes", 23.6, 20)), None),
    # Sixty readings are read before the start, and here all of them are of the spike.
    "a spike over the start with a hundred readings in it": (
        lambda: _up_and_down(
            yes([(10_000, 20), (24.5, 60), (23.8, 20), (10, 45)]), (27, 24.5, 150, 20),
            (24.5, 23.8, 150, 60), (23.8, 21, 150, 20)), None),
    "three hundred readings since the move": (
        lambda: _up_and_down(yes([(10_000, 20), (3, 45)]), (1, 0.1, 360, 45)), ("Yes", 20, 45)),
    "a spike over the start that was gone after an hour": (
        lambda: yes([(10_000, 20), (24.6, 60), (23.6, 20), (10, 45)], every=0.5), None),
    "the second of two spikes came over the start": (
        lambda: _in_the_fast_poll(
            yes([(10_000, 20), (24.3, 61), (23.95, 20), (10, 45)]), ("Yes", 25.9, 50),
            ("Yes", 25.6, 20), ("Yes", 24.6, 60), ("Yes", 23.9, 20)), None),
    "a jump over the start that came only half of the way back": (
        lambda: _in_the_fast_poll(
            yes([(10_000, 20), (24.3, 60), (23.95, 40), (10, 75)]), ("Yes", 23.9, 40)),
        ("Yes", 60, 75)),
    # It was 60% for two hours, and the rest of that day 20% or 34%. "Down from 60%" is no story.
    "a jump at the start that the next poll took back only in part": (
        lambda: yes([(10_000, 20), (24.5, 60), (22.5, 34), (10, 48)]), None),
    "two hours at another price over the start": (lambda: _for_a_while((25, 23)), None),
    "six hours at another price over the start": (lambda: _for_a_while((27, 21)), ("Yes", 45, 33)),
    "almost six hours at another price over the start": (lambda: _for_a_while((26.9, 21)), None),
    "a fall just after the start, and a climb just before": (
        lambda: _for_a_while((30, 23.9)), ("Yes", 45, 33)),
    "a fall just after the start, and a climb long before": (
        lambda: _for_a_while((60, 23.9)), ("Yes", 45, 33)),
    "a climb just before the start that lasted six hours": (
        lambda: _for_a_while((24.1, 18)), ("Yes", 45, 33)),
    "a climb just before the start that lasted almost six hours": (
        lambda: _for_a_while((24.1, 18.4)), None),
    "twice three hours at another price": (
        lambda: _for_a_while((30, 27), (24.1, 21)), ("Yes", 45, 33)),
    "six hours at another price, and five of them around the start": (
        lambda: _for_a_while((31, 27), (24.1, 22)), None),
    "two hours at another price, and again much later": (
        lambda: _for_a_while((24.1, 22), (18.5, 12)), None),
    "two hours at another price, and two thirds of the fall are from the usual one": (
        lambda: _for_a_while((25, 23), usual=50, other=60, now=30), ("Yes", 60, 30)),
    "two hours at another price, and less than two thirds are from the usual one": (
        lambda: _for_a_while((25, 23), usual=49, other=60, now=30), None),
    "two hours at another price, and the climb is greater from the usual one": (
        lambda: _for_a_while((25, 23), usual=20, other=30, now=45), ("Yes", 30, 45)),
    "an answer that was listed since": (
        lambda: one({"Bayview Owls": (40, 20), "Harbor Seals": [(23, 30), (10, 55)]}), None),
    # The writer of the verdict left no stamp, and the one on the row is of a move long before.
    "a rival was settled since, and its stamp is ten days old": (
        lambda: knocked_out(
            one((30, 45), (25, 24), (20, 20), (20, 20)), "Willow Foxes", 2 * HOUR,
            price_changed_at=NOW - 10 * DAY), ("Harbor Seals", 32, 51)),
    # The polls date the first price somebody traded at, and it had a price for weeks before.
    "a rival was first traded three hours after the start": (
        _first_traded_since, ("Harbor Seals", 38, 52)),
    # Nobody offers a side any more, and the page prints the last trade.
    "a live price then and a last trade now": (
        lambda: yes([(10_000, 30), (10, Quote(0.48, None, None, 0.48))], source="polymarket"),
        None),
    "the page prints 100 now": (lambda: one((60, 99), (30, 0.1), (10, 0.1)), None),
    # Its rivals were read then, and it was not.
    "nobody quoted it at the start": (
        lambda: one([(10_000, 50), (176, NO_BID), (160, 75)], (26, 5), (13, 9)), None, "this_week"),
    # fmt: on
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", NUMBER_THEN)
async def test_the_number_then_is_the_one_the_page_printed_then(case):
    make, *rest = NUMBER_THEN[case]
    await check(make(), *rest)


@pytest.mark.asyncio
@pytest.mark.parametrize("window", LENGTH)
async def test_a_price_of_two_hours_is_not_the_one_of_a_day_a_week_or_a_month_ago(window):
    start = LENGTH[window] / HOUR
    await check(_for_a_while((start + 1, start - 1)), None, window)
    await check(_for_a_while((start + 6, start - 1)), ("Yes", 45, 33), window)
    await check(_for_a_while((start + 1, start - 6)), ("Yes", 45, 33), window)


@pytest.mark.asyncio
@pytest.mark.parametrize("window", LENGTH)
@pytest.mark.parametrize("usual, slip, now", [(30, 45, 60), (40, 25, 90)])
async def test_a_slip_of_one_poll_is_not_where_a_move_began(window, usual, slip, now):
    """The venue is read every two hours, and the next poll went back to the old price."""
    start = LENGTH[window] / HOUR
    path = [(10_000, usual), (start + 0.5, slip), (start - 1.5, usual), (12, now)]
    await check(yes(path), None, window)


def _lately(before: float, *readings: tuple[float, float]) -> Board:
    """``before`` for weeks, and since two hours ago these readings: (minutes ago, percent)."""
    it = yes([(10_000, before), *((m / 60 + 0.01, p) for m, p in readings)])
    *stored, _ = readings  # the newest is the one of the regular poll
    return _in_the_fast_poll(it, *(("Yes", m / 60, p) for m, p in stored))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "it",
    [
        lambda: _lately(50, (90, 40), (5, 60)),
        lambda: yes([(10_000, 50), (12, 52), (0.2, 60)]),
        lambda: _lately(30, (95, 48), (70, 48), (45, 30), (5, 48)),
        lambda: _lately(30, (80, 48), (65, 48), (40, 30), (5, 48)),
        lambda: _lately(30, (95, 60), (5, 36)),
        lambda: _at_the_sportsbooks_until_now(24),
        lambda: _at_the_sportsbooks_until_now(32),
        lambda: _a_rival_fell_lately(50, price_changed_at=None),
    ],
    ids=[
        "it stood lower an hour ago",
        "two points of it are older than an hour",
        "it came and went, twice read",
        "it came and went within the hour",
        "it came and went nearly all the way",
        "it stood lower at the sportsbooks an hour ago",
        "two points of it are older at the sportsbooks",
        "a rival took a share until half an hour ago, and its row has no stamp",
    ],
)
async def test_what_the_page_showed_an_hour_ago_was_no_part_of_the_move(it):
    traps = (await check(it(), None)).traps
    assert traps["moved_in_the_last_hour"] == 1, traps


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "it",
    [_for_a_while((25, 23), other=36), yes([(10_000, 33), (0.5, 36)], every=1)],
    ids=["then", "now"],
)
async def test_a_small_move_is_counted_as_one(it):
    """Whatever else is wrong with it."""
    traps = (await movers("today", it)).traps
    assert {reason: n for reason, n in traps.items() if n} == {"below_min_move": 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("window", LENGTH)
async def test_a_move_is_an_hour_old_also_when_a_poll_was_missed(window):
    """The last reading before it is hours old then, and the newest one still stands alone."""
    await check(
        yes([(10_000, 20), (1, 45)], every=3, last=NOW - timedelta(minutes=30)), None, window
    )
    await check(
        yes([(10_000, 20), (3, 45)], every=3, last=NOW - timedelta(minutes=70)),
        ("Yes", 20, 45),
        window,
    )
    # Nobody read the venue for five hours. The price was there before, and it is there again.
    await check(_silent(5, 0.5, [(10_000, 20), (8, 45)]), ("Yes", 20, 45), window)


@pytest.mark.asyncio
@pytest.mark.parametrize("window", LENGTH)
async def test_a_move_is_an_hour_old_before_it_is_told(window):
    """One reading can be a slip that the next one takes back."""
    await check(yes([(10_000, 20), (1, 45)]), None, window)
    await check(yes([(10_000, 20), (3, 45)]), ("Yes", 20, 45), window)
    # The move is old, and its last step is new: it is a move whatever the next reading says.
    await check(yes([(10_000, 20), (3, 45), (1, 60)]), ("Yes", 20, 60), window)
    await check(yes([(10_000, 20), (3, 45), (1, 22)]), None, window)
    # An hour ago the page printed the number of the start. What came before that is no part of it.
    for before in ([(2.65, 68)], []):
        it = yes([(10_000, 33), *before, (1.4, 33), (0.7, 55)])
        await check(
            _in_the_fast_poll(
                it, *(("Yes", *at) for at in before), ("Yes", 1.4, 33), ("Yes", 0.7, 55)
            ),
            None,
            window,
        )
    # A spike that came an hour before it, and went back, tells nothing of it.
    await check(yes([(10_000, 20), (1.2, 60), (0.7, 20), (0.2, 45)], every=0.5), None, window)


@pytest.mark.asyncio
@pytest.mark.parametrize("window", LENGTH)
async def test_a_rival_s_last_reading_can_be_a_slip_too(window):
    """It moves the answer's share of 100, and the next poll takes it back."""

    def since(hours: float) -> Board:
        return one((40, 46), [(10_000, 30), (10, 31), (hours, 20)], (26, 26), (4, 4), every=1)

    traps = (await check(since(0.5), None, window)).traps
    assert traps["moved_in_the_last_hour"] == 1, traps
    await check(since(3), ("Harbor Seals", 40, 48), window)


@pytest.mark.asyncio
@pytest.mark.parametrize("window", ["today", "this_week"])
async def test_an_answer_without_an_id_at_its_venue_never_had_a_line(window):
    """No quote stands behind it, so an open list leaves it out, then as now."""
    it = one((40, 60), (35, 25), (25, 15), (30, 30), source="polymarket")
    it.legs["Willow Foxes"].columns["external_id"] = ""
    await check(it, ("Harbor Seals", 40, 60), window)


# --- which answers the page listed then, when a poll finds no price for some ----------------

#: An answer's readings in minutes from the start: (when, percent), (when, percent, until),
#: (when, percent, None, bid, ask), or any of them with STREAM after the percent. The first answer, "A",
#: is followed. Where its rows end before the start, the next poll read it again, and with it every
#: answer of the last one. What a row says now is there only where it matters: times are in minutes
#: too, and ids are given out in order.
Polled = list[list[tuple[Any, ...]]]
STREAM = "stored by the stream"


def _list_then(polled: Polled, now: dict[str, dict[str, Any]] = {}) -> str | None:
    """The list at the start. ``50?`` is a price that may have gone, ``50<20`` one that stood for a
    single poll, ``-`` a dash and ``~`` one beside a book that nobody knows. In brackets is an answer
    that may have been added since."""
    start, minute = NOW - DAY, timedelta(minutes=1)
    answers, readings = [], {}
    for place, (name, rows) in enumerate(zip("ABCD", polled)):
        n = now.get(name, {}).get("id", place)
        stamps = {
            key: at if at is None else start + at * minute
            for key, at in now.get(name, {}).items()
            if key.endswith("_at")
        }
        answers.append(
            {
                "id": n,
                "name": name,
                "probability": 0.4,
                "gone": False,
                "listed_at": start - 90 * DAY,
                "changed_at": None,
                "current_yes_bid": 0.39,
                "current_yes_ask": 0.41,
                **now.get(name, {}),
                **stamps,
            }
        )
        readings[n] = []
        for at, percent, *more in rows:
            by_stream = STREAM in more
            until, bid, ask = (*more, *[None] * 3)[by_stream : by_stream + 3]
            readings[n].append(
                mr.Reading(
                    start + at * minute,
                    "kalshi",
                    percent / 100,
                    (percent - 1 if bid is None else bid) / 100,
                    (percent + 1 if ask is None else ask) / 100,
                    None if by_stream else percent / 100,
                    None if until is None else start + until * minute,
                )
            )
    followed = [r for r in readings[0] if r.at <= start][-1]
    if readings[0][-1].seen <= start:
        for own in readings.values():
            if own and followed.seen - minute <= own[-1].seen <= start:
                own.append(own[-1]._replace(at=start + 110 * minute, until=None))
    listed = mr.list_at(start, followed, 0, answers, readings)
    if not listed:
        return None
    said = []
    for a in listed:
        if a["probability"] is None:
            line = "~" if a.get("book_unknown") else "-"
        else:
            line = f"{a['probability'] * 100:.0f}{'?' if a['unsure'] else ''}"
            line += f"<{a['usual'] * 100:.0f}" if "usual" in a else ""
        said.append(f"({line})" if a.get("perhaps_later") else line)
    return " ".join(said)


def test_a_price_that_stands_still_is_looked_for_as_often_as_the_stream_stores_it():
    """Only the stream's own writers may import this number, so nothing else holds the two together."""
    assert mr._KEPT_ALIVE - 2 * mr._ONE_POLL == timedelta(seconds=HISTORY_KEEPALIVE_S)


LOST = {"probability": None, "gone": True}

LIST_THEN: dict[str, tuple[Any, ...]] = {
    # fmt: off
    "every poll read every answer": ([[(-130, 30), (-10, 31)], [(-130, 50), (-10, 52)]], "31 52"),
    "one poll takes some seconds": ([[(-130, 30), (-10, 30)], [(-130, 50), (-10.4, 52)]], "30 52"),
    "the fast poll stored the answer alone": (
        [[(-130, 30), (-40, 33), (110, 33)], [(-130, 50), (110, 50)]], "33 50"),
    "the fast poll stored a rival alone": (
        [[(-60, 30), (60, 30)], [(-60, 50), (-40, 55), (60, 55)]], "30 55"),
    # ``STREAM_HISTORY_KEEPALIVE`` stores each answer again 15 minutes after its own last point.
    "the stream stored every answer by itself": (
        [
            [(-26, 30, STREAM), (-10.5, 30, STREAM), (5, 30, STREAM)],
            [(-29, 50, STREAM), (-13.5, 50, STREAM), (2, 50, STREAM)]], "30 50"),
    "the stream stored every answer by itself, and a rival moved just after": (
        [
            [(-26, 30, STREAM), (-10.5, 30, STREAM), (5, 30, STREAM)],
            [(-29, 50, STREAM), (-13.5, 50, STREAM), (1, 60, STREAM)]], "30 50"),
    "a poll of every answer came between two of the stream's own rows": (
        [
            [(-41, 30, STREAM), (-26, 30, STREAM), (-17, 30), (-11, 30, STREAM), (4, 30, STREAM)],
            [(-44, 50, STREAM), (-29, 50, STREAM), (-17, 50), (-14, 50, STREAM), (1, 50, STREAM)]],
        "30 50"),
    "the stream stopped storing a rival, whose price was gone": (
        [
            [(-21.5, 5, STREAM), (-6, 22, STREAM), (9.5, 22, STREAM)],
            [(-49.5, 95, STREAM), (-34, 95, STREAM), (-18.5, 95, STREAM), (110, 40)]], "22 95?"),
    "the stream stopped storing one of two rivals, whose price was gone": (
        [
            [(-21.5, 5, STREAM), (-6, 22, STREAM), (9.5, 22, STREAM)],
            [(-49.5, 95, STREAM), (-34, 95, STREAM), (-18.5, 95, STREAM), (110, 40)],
            [(-44.5, 3, STREAM), (-29, 3, STREAM), (-13.5, 3, STREAM), (2, 3, STREAM)]],
        "22 95? 3"),
    # After two days equal readings are folded into one row.
    "the stream stored every answer by itself, in one row": (
        [
            [(-600, 30, STREAM, -10.5), (5, 30, STREAM)],
            [(-600, 50, STREAM, -13.5), (2, 50, STREAM)]], "30 50"),
    "the stream stopped storing a rival, and its price was in one row": (
        [[(-600, 30, STREAM, -10.5), (5, 30, STREAM)], [(-600, 50, STREAM, -40), (110, 40)]],
        "30 50?"),
    # It repeats nothing here, so its silence says nothing.
    "the stream stored two moves of a rival, and then the next poll read it": (
        [[(-70, 30), (50, 30)], [(-70, 50), (-60, 47, STREAM), (-50, 50, STREAM), (50, 50)]],
        "30 50"),
    "the stream stored a rival's move, and the poll in between stored it too": (
        [[(-130, 30), (-10, 30)], [(-130, 50), (-16, 47, STREAM), (-10, 47), (110, 47)]], "30 47"),
    "the stream stored a rival half a day ago, and polls read it since": (
        [
            [(-130, 30), (-10, 30), (110, 30)],
            [
                (-500, 50, STREAM), (-485, 50, STREAM), (-470, 50, STREAM), (-130, 50), (-10, 50),
                (110, 50)]], "30 50"),
    "the stream was switched on after the start": (
        [
            [(-130, 30), (-40, 33), (110, 33), (125.5, 33, STREAM), (141, 33, STREAM)],
            [(-130, 50), (110, 50), (125.5, 50, STREAM), (141, 50, STREAM)]], "33 50"),
    "a rival moved twice, a quarter of an hour apart": (
        [[(-70, 30), (110, 30)], [(-61, 40), (-45.5, 45), (-30, 50), (110, 50)]], "30 50"),
    "the stream stopped storing the answer, whose price was gone": (
        [
            [(-54.5, 30, STREAM), (-39, 30, STREAM), (-23.5, 30, STREAM), (110, 30)],
            [(-29, 50, STREAM), (-13.5, 50, STREAM), (-5, 60, STREAM), (10.5, 60, STREAM)]], None),
    # On a list of two it can be a poll that found no price for the answer. A stream's row is none.
    "the fast poll stored the only rival, and then the answer had another price": (
        [[(-60, 30), (60, 31)], [(-60, 50), (-40, 55), (60, 56)]], None),
    "the stream stored the only rival, and then the answer had another price": (
        [[(-60, 30), (60, 31)], [(-60, 50), (-40, 55, STREAM), (60, 56)]], "30 55"),
    "two polls were a quarter of an hour apart": (
        [[(-130, 5), (-6, 22)], [(-145.5, 95), (-130, 95), (110, 40)], [(-130, 9), (110, 8)]],
        "22 95 9"),
    "a rival was not in the poll": (
        [[(-130, 30), (-10, 30), (110, 30)], [(-130, 50), (110, 50)]], "30 50?"),
    "a rival was not in a poll minutes after the fast one": (
        [[(-130, 30), (-15, 33), (-10, 33), (110, 33)], [(-130, 50), (110, 50)]], "33 50?"),
    # A fast poll stores what has changed, and a whole one what has a price.
    "every other answer moved at once, and nobody knows why a rival was not stored": (
        [[(-130, 30), (-10, 31)], [(-130, 50), (110, 40)], [(-130, 20), (-10, 25)]], "31 50? 25"),
    "every other answer had its first price at once, and nobody knows why a rival was not stored": (
        [[(-10, 31)], [(-130, 50), (110, 40)], [(-10, 25)]], "31 50? 25"),
    "every other answer moved at once, and a rival was never stored again": (
        [[(-130, 30), (-10, 31)], [(-130, 50)], [(-130, 20), (-10, 25)]], "31 50? 25"),
    "every other answer moved at once, and a rival had stood still": (
        [[(-130, 30), (-10, 31)], [(-130, 50), (110, 50)], [(-130, 20), (-10, 25)]], "31 50 25"),
    "two of four moved at once": (
        [
            [(-130, 30), (-10, 31)], [(-130, 30), (110, 40)], [(-130, 20), (-10, 25)],
            [(-130, 20), (110, 21)]], "31 30 25 20"),
    "the answer of two moved, and nobody knows why the other was not stored": (
        [[(-130, 30), (-10, 31)], [(-130, 50), (110, 40)]], "31 50?"),
    "a rival's number was the middle of an empty book": (
        [[(-130, 30), (-10, 30)], [(-130, 48), (-10, 50, None, 1, 99)]], "30 -"),
    "a rival was not in the last poll of a run": (
        [[(-600, 30, -10)], [(-130, 50), (110, 50)]], "30 50?"),
    "a rival left the run long ago": ([[(-600, 30, -10)], [(-600, 50), (-250, 52)]], "30 52?"),
    "a rival moved in the middle of a run": (
        [[(-600, 30, -10)], [(-600, 50), (-250, 52, -10)]], "30 52"),
    "the answer's run went on after the start, and a rival moved in it": (
        [[(-600, 30, 600)], [(-600, 50, 0), (110, 60, 600)]], "30 50"),
    "a run of a rival ended just before the answer moved": (
        [[(-250, 30), (-130, 30), (-60, 35), (110, 35)], [(-600, 50, -130), (110, 50)]], "35 50"),
    "the fast poll read a rival minutes before the poll that did not": (
        [[(-130, 30), (-10, 30)], [(-130, 50), (-20, 55), (110, 55)]], "30 55?"),
    "the next poll has no price for a rival": (
        [[(-10, 30), (110, 29)], [(-10, 50), (900, 50)]], "30 50?"),
    "a rival came back days later": ([[(-10, 30), (110, 29)], [(-130, 50), (900, 50)]], "30 50?"),
    "a rival has had this price since": (
        [[(-130, 30), (-10, 30)], [(-250, 50)]], "30 50",
        {"B": {"changed_at": -250, "stored": 0.5}}),
    "a rival has another price now, and no stamp of its own": (
        [[(-130, 30), (-10, 30)], [(-250, 50)]], "30 50?",
        {"B": {"changed_at": -250, "stored": 0.4}}),
    "a rival has this price again, and the stamp is of the time when it was taken away": (
        [[(-130, 30), (-10, 30)], [(-250, 50)]], "30 50?",
        {"B": {"changed_at": -130, "stored": 0.5}}),
    "a rival's price stood for one poll": (
        [[(-130, 30), (-10, 30), (110, 30)], [(-130, 20), (-10, 50), (110, 21)]], "30 50<20"),
    "a rival's price stood for three readings within an hour": (
        [
            [(-130, 30), (-10, 30), (110, 30)],
            [(-130, 20), (-10, 50), (15, 52), (40, 51), (45, 21), (110, 21)]], "30 50<20"),
    "a rival's price came back in steps within an hour": (
        [
            [(-130, 30), (-10, 30), (110, 30)],
            [(-130, 20), (-10, 50), (10, 42), (25, 33), (45, 21)]], "30 50<20"),
    "a rival's price rose in steps over the start and came back within an hour": (
        [
            [(-130, 30), (-10, 30), (110, 30)],
            [(-130, 20), (-20, 32), (-5, 45), (10, 57), (35, 21)]], "30 45<20"),
    "a rival's price was at its top at the start, and came back within an hour": (
        [
            [(-130, 30), (-10, 30), (110, 30)],
            [(-130, 20), (-20, 40), (-5, 50), (10, 41), (35, 21)]], "30 50<20"),
    "a rival's price stood for more than an hour": (
        [
            [(-130, 30), (-10, 30), (110, 30)],
            [(-130, 20), (-10, 50), (15, 52), (55, 21)]], "30 50"),
    "a rival has a price, and nobody knows since when": (
        [[(-130, 30), (-10, 30)], [(-250, 50)]], "30 50?"),
    "a rival lost its price before": (
        [[(-130, 30), (-10, 30)], [(-250, 50)]], "30 -", {"B": {**LOST, "changed_at": -130}}),
    "a rival lost its price some time after its last reading": (
        [[(-130, 30), (-10, 30)], [(-250, 50)]], "30 50?", {"B": {**LOST, "changed_at": -249.9}}),
    # Kalshi's poll of every market stamps its rows minutes after the time of its readings.
    "a rival lost its price some time after the poll that changed it": (
        [[(-130, 30), (-10, 30)], [(-370, 45), (-250, 50)]], "30 50?",
        {"B": {**LOST, "changed_at": -242}}),
    "a rival has never had a price": ([[(-130, 30), (-10, 30)], []], "30 -", {"B": LOST}),
    "a rival had its first price later, and a poll read the list": (
        [[(-130, 30), (-10, 30)], [(900, 50)]], "30 ~"),
    "a rival had its first price later, and two others moved at once": (
        [[(-130, 29), (-10, 30)], [(900, 50)], [(-130, 20), (-10, 21)]], "30 ~ 21"),
    "a rival had its first price later, and nothing says that a poll read the list": (
        [[(-130, 29), (-10, 30), (110, 31)], [(900, 50)]], None),
    "a rival had its first price later, and the two others moved one by one": (
        [[(-130, 29), (-10, 30), (110, 31)], [], [(-121, 20), (9, 32)]], None),
    "a rival was listed later": (
        [[(-10, 30)], [(900, 50)]], "30 (~)", {"B": {"id": 90_000, "listed_at": 800}}),
    "a rival was listed later, and never had a price": (
        [[(-10, 30)], []], "30 (-)", {"B": {**LOST, "id": 90_000, "listed_at": None}}),
    "a rival was listed later, and its row was written before the start": (
        [[(-10, 30)], [(900, 50)], []], "30 ~ -",
        {
            "B": {"id": 90_000, "listed_at": 800},
            "C": {**LOST, "id": 90_004, "listed_at": None, "read_at": -130}}),
    "a rival was stored in the same poll as the answer, and its first price came later": (
        [[(-10, 30)], [(900, 50)]], "30 ~", {"B": {"id": 40, "listed_at": 800}}),
    "fifteen thousand answers were stored between the two": (
        [[(-130, 30), (-10, 30)], [(110, 50)], [(-130, 20), (-10, 20)]], "30 (~) 20",
        {"B": {"id": 15_000, "listed_at": 110}}),
    "one poll read a rival half a minute before the answer": (
        [
            [(-130, 30), (-10, 30), (110, 30)], [(-130.4, 50), (-10.4, 50), (109.6, 50)],
            [(-130, 20), (-10, 20), (110, 20)]], "30 50 20"),
    "a rival had a dash, and its result came after the start": (
        [[(-130, 30), (-10, 30)], [(-3000, 50)], [(-130, 20), (-10, 20)]], "30 ~ 20",
        {
            "B": {
                **LOST, "stored": None, "changed_at": -2000, "read_at": 60, "is_winner": False,
                "resolution_source": "api_settlement"}}),
    "a rival was not read for eight days, and its row was written again after the start": (
        [[(-130, 30), (-10, 30)], [(-12_000, 50)], [(-130, 20), (-10, 20)]], "30 50? 20",
        {"B": {"changed_at": -12_000, "stored": 0.5, "read_at": 110}}),
    # The page drops a row that is seven days behind. A poll stamps its rows minutes after it reads.
    "a rival's row was seven days behind, to the minute": (
        [[(-130, 30), (-10, 30)], [(-10_090, 50)], [(-130, 20), (-10, 20)]], "30 50? 20",
        {"B": {"changed_at": -10_090, "stored": 0.5, "read_at": -10_090}}),
    "a rival's row was twenty minutes less than seven days behind": (
        [[(-130, 30), (-10, 30)], [(-10_070, 50)], [(-130, 20), (-10, 20)]], "30 50 20",
        {
            "A": {"read_at": 110},
            "B": {"changed_at": -10_070, "stored": 0.5, "read_at": -10_070}}),
    "the same, and another row was stamped nine minutes after the last reading": (
        [[(-130, 30), (-10, 30)], [(-10_070, 50)], [(-130, 20), (-10, 20)]], "30 50? 20",
        {
            "B": {"changed_at": -10_070, "stored": 0.5, "read_at": -10_070},
            "C": {"read_at": -1}}),
    # The answer itself was not in the last poll, so the page had no number for it.
    "the answer was not in the poll": (
        [[(-130, 30), (110, 30)], [(-130, 50), (-10, 60), (110, 60)], [(-130, 20), (-10, 20)]], None),
    "the answer was not in the poll at the very start": (
        [[(-130, 30), (110, 30)], [(-130, 50), (0, 60), (110, 60)], [(-130, 20), (0, 20)]], None),
    "the answer was not in the first poll after the start": (
        [[(-10, 30), (230, 31)], [(-10, 50), (110, 50), (230, 50)], [(-10, 20), (110, 20)]], None),
    "the answer was read half a minute before the others": (
        [[(-130, 30), (-10.5, 33)], [(-130, 50), (-10, 60)], [(-130, 20), (-10, 25)]], "33 60 25"),
    "a rival was read alone, and the answer came back hours later": (
        [[(-130, 30), (900, 30)], [(-130, 50), (-10, 60)]], None),
    # Was the venue not read, or had nobody a price?
    "nobody was read for hours around the start": (
        [[(-130, 30), (110, 30)], [(-130, 50), (110, 50)]], None),
    # fmt: on
}


@pytest.mark.parametrize("case", LIST_THEN)
def test_the_list_at_the_start_says_what_the_polls_can_vouch_for(case):
    polled, expected, *now = LIST_THEN[case]
    assert _list_then(polled, *now) == expected


def test_a_number_is_told_only_when_every_list_it_may_have_had_gives_it():
    """What the history leaves open about a line is tried in every way."""
    market = {"source": "kalshi", "status": "open"}
    sure, unsure, dash = (
        {"id": 1, "name": "A", "probability": 0.3},
        {"id": 2, "name": "B", "probability": 0.5, "unsure": True},
        {"id": 3, "name": "C", "probability": None, "book_unknown": True},
    )
    lost = {"id": 2, "name": "B", "probability": None, "book_unknown": True}
    empty = {"current_yes_bid": 0}

    def lists(*answers: dict[str, Any]) -> list[list[dict[str, Any]]]:
        return mr.lists_it_may_have_had(market, answers)

    assert lists(sure) == [[sure]]
    assert lists(sure, unsure, dash) == [
        [sure, unsure, dash],
        [sure, unsure, {**dash, **empty}],
        [sure, lost, dash],
        [sure, {**lost, **empty}, {**dash, **empty}],
    ]
    nobody_bid = {**unsure, **empty}
    assert lists(sure, nobody_bid) == [[sure, nobody_bid]]
    later = {"id": 9, "name": "D", "probability": None, "perhaps_later": True}
    assert lists(sure, later) == [[sure, later], [sure]]
    # A price of a single poll was printed, so it opens nothing.
    jumped = {"id": 4, "name": "E", "probability": 0.5, "usual": 0.2}
    assert lists(sure, jumped) == [[sure, jumped]]
    assert mr.without_slips([sure, jumped]) == [sure, {**jumped, "probability": 0.2}]


@pytest.mark.parametrize("unsure", [3, 4, 5, 9])
def test_the_largest_prices_that_may_be_gone_are_tried_one_by_one(unsure):
    """A list of forty could have been a million lists."""
    answers = [
        {"id": n, "name": f"{n}", "probability": n / 100, "unsure": True}
        for n in range(1, unsure + 1)
    ]
    lists = mr.lists_it_may_have_had({"source": "kalshi"}, answers)
    gone = {tuple(a["id"] for a in listed if a["probability"] is None) for listed in lists}
    assert len(gone) == 2 ** min(unsure, 5)
    assert all((i,) in gone for i in range(max(unsure - 3, 1), unsure + 1))


# --- what the sportsbooks and the golf model say -------------------------------------------

_THEN = {"Harbor Seals": 30, "Bayview Owls": 34, "Cedar Bay": 36}
_NOW = {"Harbor Seals": 47, "Bayview Owls": 30, "Cedar Bay": 23}
_TWO = [
    (10_000, {"book one": (1.1, _THEN), "book two": (1.2, _THEN)}),
    (10, {"book one": (1.1, _NOW), "book two": (1.2, _NOW)}),
]


def _pell_cup_at_the_sportsbooks(steps: list, **more: Any) -> Board:
    return sportsbooks(IT, "2026 Pell Cup Winner", "Pell Cup", steps, **more)


def _a_rival_fell_lately(before: Any, **columns: Any) -> Board:
    """``before`` for hours, and 28% since half an hour ago."""
    fall = [(10_000, 40), (8, before), (0.6, 28)]
    it = one((40, 52), fall, (20, 20), every=0.5)
    return graded(it, "Bayview Owls", **columns)


def _at_the_sportsbooks_until_now(seals: float) -> Board:
    """30% for weeks, this price since five hours ago, and 47% half an hour ago."""
    lately = {"Harbor Seals": seals, "Bayview Owls": 66 - seals, "Cedar Bay": 34}
    return _pell_cup_at_the_sportsbooks(
        [_TWO[0], (5, {"book one": (1.1, lately), "book two": (1.2, lately)}), (0.5, _TWO[1][1])]
    )


def _knocked_out_since() -> Board:
    """A contender had a price at the start. The sportsbooks dropped it and the row lost its number."""
    four = {"Harbor Seals": 30, "Bayview Owls": 24, "Cedar Bay": 26, "Willow Foxes": 20}
    it = _pell_cup_at_the_sportsbooks(
        [(10_000, {"book one": (1.2, four)}), (10, {"book one": (1.1, _NOW)})]
    )
    it.legs["Willow Foxes"].write(NOW - 2 * HOUR, Quote(None), None)
    return it


def _dropped_by_the_books(hours: float) -> Board:
    """Every book took an answer off, so many hours before the start. Its row keeps its price for
    a day more, and the page goes on giving it a share."""
    of_four = {"Harbor Seals": 30, "Bayview Owls": 30, "Cedar Bay": 15, "Willow Foxes": 25}
    of_three = {"Harbor Seals": 38, "Bayview Owls": 40, "Cedar Bay": 22}
    now = {"Harbor Seals": 55, "Bayview Owls": 28, "Cedar Bay": 17}
    it = _pell_cup_at_the_sportsbooks(
        [
            (since, {"book one": (1.2, fair), "book two": (1.25, fair)})
            for since, fair in ((10_000, of_four), (24 + hours, of_three), (10, now))
        ],
        days=12,
    )
    leg = it.legs["Willow Foxes"]
    leg.write(leg.rows[-1][0] + 25 * HOUR, Quote(None), None)
    return it


_PART = {"Harbor Seals": 30, "Bayview Owls": 34}
BOOKS: dict[str, Case] = {
    # fmt: off
    "two sportsbooks, without their margins": (
        lambda: _pell_cup_at_the_sportsbooks(_TWO), ("Harbor Seals", 30, 47)),
    "a contender was knocked out since": (_knocked_out_since, ("Harbor Seals", 30, 47)),
    "all of them took a contender off six hours before the start": (
        lambda: _dropped_by_the_books(6), None),
    "all of them took a contender off twenty hours before the start": (
        lambda: _dropped_by_the_books(20), None),
    "all of them took a contender off a day and a half before the start": (
        lambda: _dropped_by_the_books(36), ("Harbor Seals", 38, 55)),
    "one of them priced a part of the field at the start": (
        lambda: _pell_cup_at_the_sportsbooks(
            [(10_000, {"book one": (1.1, _THEN), "book two": (1.2, _PART)}), _TWO[1]]), None),
    "one of them joined since": (
        lambda: _pell_cup_at_the_sportsbooks([(10_000, {"book one": (1.1, _THEN)}), _TWO[1]]),
        None),
    "the next edition was written into the same row": (
        lambda: _pell_cup_at_the_sportsbooks([_TWO[0], (150, {}), (100, _TWO[1][1])]), None,
        "this_week"),
    "the next edition was written into the same row a day after the start": (
        lambda: _pell_cup_at_the_sportsbooks([_TWO[0], (168, {}), (143, _TWO[1][1])]), None,
        "this_week"),
    # Of the last poll before that only one book's own price is at hand, with its margin in it.
    "the sportsbooks moved half an hour ago, and were not read for four hours before": (
        lambda: _pell_cup_at_the_sportsbooks(
            [
                (10_000, {"book one": (1.3, _THEN), "book two": (1.3, _THEN)}), (4.5, {}),
                (0.5, _TWO[1][1])]), None),
    "the golf model moved": (
        lambda: golf({"Ada Quill": (20, 45), "Jo Pike": (50, 30), "Sam Orr": (30, 25)}),
        ("Ada Quill", 20, 45)),
    "the golf model moved, in a week": (
        lambda: golf({"Ada Quill": (20, 45), "Jo Pike": (50, 30), "Sam Orr": (30, 25)}),
        ("Ada Quill", 20, 45), "this_week"),
    "the golf model has not been read for a day": (
        lambda: golf({"Ada Quill": (20, 45), "Jo Pike": (80, 55)}, last=NOW - 9 * HOUR), None,
        "this_week"),
    # fmt: on
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", BOOKS)
async def test_the_sportsbooks_and_the_golf_model_are_read_as_their_pages_read_them(case):
    make, *rest = BOOKS[case]
    await check(make(), *rest)


# --- what is over is no row ----------------------------------------------------------------

_TRAM = "Port Ellery tram opens this winter"
_SETTLED = {"status": "resolved", "settled_at": NOW - 3 * HOUR}
_IN_A_GROUP = {"source": "polymarket", "group_id": "polymarket:77"}


def _titled(title: str, path: Path = (20, 45), **columns: Any) -> Board:
    return board(IT, title, "Trams", {"Yes": path}, **columns)


_NO_SCORE = {"home_score": None, "away_score": None, "completed_at": None}


def _in_a_game(status: str) -> Callable[[], tuple[Any, ...]]:
    return lambda: (yes((20, 45), event_id=9001), rink(), game(status, **_NO_SCORE))


OVER: dict[str, Callable[[], tuple[Any, ...]]] = {
    # fmt: off
    "its game has ended": lambda: (yes((20, 45), event_id=9001), rink(), game()),
    "its game was called off": _in_a_game("suspended"),
    "its game was declared void": _in_a_game("voided"),
    "its game was joined to another row": _in_a_game("merged"),
    "the game of its group has ended": lambda: (
        yes((20, 45), **_IN_A_GROUP), rink(), game("final"),
        another(2, "Harbor Seals vs. Meadow Hawks", group_id="polymarket:77", event_id=9001)),
    "the venue says that it is decided": lambda: (
        yes((20, 45), market_metadata={VENUE_SETTLED_KEY: "2025-10-14T01:00:00+00:00"}),),
    "the same market was settled at another venue": lambda: (
        yes((20, 45)), another(2, _TRAM, **_SETTLED)),
    "it was settled there two weeks ago": lambda: (
        yes((20, 45)), another(2, _TRAM, status="settled", settled_at=NOW - 14 * DAY)),
    # Hardly a title has the same capitals and marks at both venues.
    "it was settled there, under its title as that venue writes it": lambda: (
        yes((20, 45)), another(2, '"Port Ellery": Tram Opens This Winter?', **_SETTLED)),
    "another venue says that it is decided": lambda: (
        yes((20, 45)),
        another(2, _TRAM, market_metadata={VENUE_SETTLED_KEY: "2025-10-14T01:00:00"})),
    "its closing date at another venue has passed": lambda: (
        yes((20, 45)), another(2, _TRAM, resolution_date=NOW - HOUR)),
    "another venue graded this answer of a list": lambda: _a_list_elsewhere("Ada Quill"),
    "another venue settled it, and only this one is linked to the game": lambda: (
        yes((20, 45), event_id=9001), rink(), game("scheduled"), another(2, _TRAM, **_SETTLED)),
    "another venue settled it, and only that one is linked to the game": lambda: (
        yes((20, 45)), rink(), game("scheduled"), another(2, _TRAM, event_id=9001, **_SETTLED)),
    "another venue settled it, and lists the next one": lambda: (
        yes((20, 45)), another(2, _TRAM, resolution_date=NOW + 100 * DAY, **_SETTLED),
        another(3, _TRAM, resolution_date=NOW + 450 * DAY)),
    # The market's own status follows later. The page leads with somebody who can't win any more.
    "a month that has passed, and names that begin like a figure": lambda: (
        board(
            IT, "Most streamed artist in September", "Music",
            {"21 Nightglass": (20, 45), "50 Lanterns": (30, 20), "2 Ferrymen": (30, 20)}),),
    "the venue graded the winner of a list": lambda: (
        graded(
            one({"Ada Quill": (60, 40), "Jo Pike": (30, 30), "Mara Voss": (10, 30)}), "Jo Pike",
            is_winner=True, resolution_source="kalshi_settled"),),
    "the day in its title has passed": lambda: (
        _titled("Will the Port Ellery tram open by October 12?"),),
    "a figure of a day that has passed": lambda: (
        _figure("Port Ellery ferry riders on October 12"),),
    "the month in its title has passed": lambda: (
        _titled("Will the Port Ellery tram open in September 2025?"),),
    "the week in its title has passed": lambda: (
        _titled("Port Ellery tram opens the week of September 21"),),
    "the answer is a day that has passed": lambda: (
        board(IT, "Port Ellery tram opening day", "Trams", {"October 12": (20, 45)}),),
    # fmt: on
}


def _a_list_elsewhere(graded_there: str) -> tuple[Any, ...]:
    """Both venues list who will release an album, and the other one has graded one answer."""
    title, apart = "Which artists release an album this winter?", NOW + 60 * DAY
    return (
        board(
            IT,
            title,
            "Music",
            {"Ada Quill": (20, 45), "Jo Pike": (30, 30)},
            mutually_exclusive=False,
        ),
        another(
            2,
            title,
            mutually_exclusive=False,
            resolution_date=apart,
            outcomes=[
                FuturesOutcome(
                    id=200 + n,
                    name=name,
                    external_id=f"leg-{n}",
                    is_winner=name == graded_there,
                    resolution_source=("api_settlement" if name == graded_there else None),
                )
                for n, name in enumerate(("Ada Quill", "Jo Pike"))
            ],
        ),
    )


def _figure(title: str, answer: str = "3.1% or more") -> Board:
    """A month's figure comes out some weeks after its month."""
    return board(IT, title, "Rents", {answer: (20, 45)}, resolution_date=NOW + 3 * DAY)


OPEN: dict[str, Callable[[], tuple[Any, ...]]] = {
    # fmt: off
    "last month's figure is still to come": lambda: (
        _figure("Port Ellery rent change in September 2025?"),),
    "the same, without its year": lambda: (
        _figure("Port Ellery rent change in September", "Above 3.1%"),),
    "the same, as a range": lambda: (_figure("Port Ellery ferry fare in September", "$2.05-2.15"),),
    "the same, between two": lambda: (
        _figure("Port Ellery rent change in September", "Between 3.1% and 3.3%"),),
    "the same, with a word for its size": lambda: (
        _figure("Port Ellery ferry takings in September", "2.5 Million"),),
    "the same, with its unit": lambda: (
        _figure("Port Ellery snow depth in September", "Above 1,037 Ft"),),
    # A venue starts a new round under the old name.
    "the last round of it was decided": lambda: (
        yes((20, 45)), another(2, _TRAM, source="kalshi", **_SETTLED)),
    "the last round of it was decided at another venue": lambda: (
        yes((20, 45)), another(2, _TRAM, **_SETTLED),
        another(3, f"{_TRAM}?", resolution_date=NOW + 80 * DAY)),
    "another venue settled one of that name last season": lambda: (
        yes((20, 45)), another(2, _TRAM, status="resolved", settled_at=NOW - 31 * DAY)),
    "one of that name was settled before this one was listed": lambda: (
        yes((20, 45), created_at=NOW - 12 * DAY),
        another(2, _TRAM, status="resolved", settled_at=NOW - 13 * DAY)),
    "one of that name was left open when it ended last season": lambda: (
        yes((20, 45)), another(2, _TRAM, resolution_date=NOW - 300 * DAY)),
    "another venue graded another answer of a list": lambda: _a_list_elsewhere("Jo Pike"),
    "another game of the same two was decided": lambda: (
        board(
            IT, "Harbor Seals vs. Meadow Hawks", "Pell hockey",
            {"Harbor Seals": (20, 45), "Meadow Hawks": (80, 55)}, event_id=9001), rink(),
        game("scheduled"), game("scheduled", mid=9002),
        another(2, "Harbor Seals vs Meadow Hawks", event_id=9002, **_SETTLED)),
    "its game is on": _in_a_game("live"),
    "its game is still to come": lambda: (yes((20, 45), event_id=9001), rink(), game("scheduled")),
    "its group belongs to two games": lambda: (
        yes((20, 45), **_IN_A_GROUP), rink(), game(), game("scheduled", mid=9002),
        another(2, "Harbor Seals vs. Meadow Hawks", group_id="polymarket:77", event_id=9001),
        another(3, "Harbor Seals vs. Calder Kites", group_id="polymarket:77", event_id=9002)),
    # Unrelated races share this key. It names a bucket.
    "another race under the same key was decided": lambda: (
        yes((20, 45), canonical_market_key="trams:2026"),
        another(2, "Cedar Bay tram opens", canonical_market_key="trams:2026", **_SETTLED)),
    "a contender was graded as out": lambda: (
        graded(
            one(
                {
                    "Harbor Seals": (40, 55), "Bayview Owls": (58, 43),
                    "Willow Foxes": [(10_000, 30), (30, NO_BID)]}), "Willow Foxes",
            current_probability=None, is_winner=False, resolution_source="kalshi_settled"),),
    "the venue took a grade back": lambda: (
        graded(yes((20, 45)), "Yes", resolution_source="ungradeable_result"),),
    "one of several winners is known": lambda: (
        graded(
            one(
                {"Ada Quill": [(10_000, 50), (30, 99)], "Jo Pike": (20, 45)},
                mutually_exclusive=False), "Ada Quill", is_winner=True,
            resolution_source="kalshi_settled"),),
    "the day in its title is next year's": lambda: (
        _titled("Will the Port Ellery tram open by January 15?"),),
    # The owner's rule for Discover's fun markets: no health and no death, but an arrest is news.
    "a person's arrest": lambda: (_titled("Will Jo Pike be arrested this winter?"),),
    "the week in its title has begun": lambda: (
        _titled("Port Ellery tram opens the week of October 12"),),
    # fmt: on
}


@pytest.mark.parametrize(
    "day, closes, now, over",
    [
        # fmt: off
        ("by December 31", "2025-01-02T05", "2025-01-01T13", True),
        ("by December 31", "2025-01-02T05", "2025-01-01T11", False),
        # it is still that day in Hawaii
        ("by December 31", "2025-01-02T05", "2024-12-30T13", False),
        ("by December 31", "2024-12-30T05", "2024-11-12T13", False),
        ("by December 31", "2026-01-01T05", "2025-01-01T13", False),
        ("by December 31", None, "2025-01-01T13", False),
        ("by December 31, 2025", "2025-01-02T05", "2025-01-01T13", False),
        # The venue may leave it open for some months, and not for three quarters of a year.
        ("by December 31", "2025-03-01T05", "2025-01-02T13", True),
        ("by September 30", "2025-10-15T05", "2025-01-02T13", False),
        ("by September 30", "2025-01-27T05", "2025-01-05T13", True),
        ("by June 30", "2025-01-27T05", "2025-01-05T13", False),
        # half a year ago: the next one is meant
        ("by January 15", "2025-01-16T05", "2025-01-01T13", False),
        ("by January 15", "2025-01-16T05", "2024-12-20T13", False),
        ("from December 25 to 31", "2025-01-02T05", "2024-12-27T13", False),
        ("from December 25 to 31", "2025-01-02T05", "2025-01-01T13", True),
        ("from January 1 to 8", "2025-01-09T05", "2025-01-05T13", False),
        ("in December", "2025-01-05T05", "2025-01-02T13", True),
        # fmt: on
    ],
)
@pytest.mark.parametrize("named_by", ["name", "outcome_name"])
def test_a_day_without_a_year_stays_over_on_new_year_s_day(named_by, day, closes, now, over):
    market = {
        "name": "When does the Port Ellery tram open?",
        "outcome_name": "Yes",
        named_by: f"It opens {day}",
    }
    market["resolution_date"] = closes and f"{closes}:00:00+00:00"
    assert bm._date_has_passed(market, datetime.fromisoformat(f"{now}:00:00+00:00")) is over


@pytest.mark.asyncio
@pytest.mark.parametrize("case", OVER)
async def test_what_is_over_is_no_row(case):
    it, *before = OVER[case]()
    card = await movers("today", it, before=tuple(before))
    assert IT not in card.rows
    assert card.traps["settled_or_closed"] == 1, card.traps


@pytest.mark.asyncio
@pytest.mark.parametrize("case", OPEN)
async def test_what_is_still_open_keeps_its_row(case):
    it, *before = OPEN[case]()
    card = await movers("today", it, before=tuple(before))
    assert IT in card.rows, card.traps


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "it",
    [
        lambda: _titled("Voter turnout in the Port Ellery election above 60%?"),
        lambda: _titled("Will Jo Pike die this winter?"),
        lambda: yes((20, 45), market_metadata={BOOK_REFUSED_KEY: "2025-10-14T01:00:00+00:00"}),
    ],
    ids=[
        "a family that the owner took off Discover",
        "a person's death",
        "a price that we refuse to update",
    ],
)
async def test_what_discover_does_not_show_is_no_row(it):
    """The shortlist leaves most of them out. The last one is known only from the market itself."""
    assert IT not in (await movers("today", it())).rows


def _ferry(n: int, path: Path, **columns: Any) -> Board:
    return board(n, f"Ferry {n} sails again", f"Ferry {n}", {"Yes": path}, **columns)


def _busy(it: Board) -> Board:
    """The same market with so much trading that it is read before the others."""
    it.columns.update(volume=90_000, volume_24h=9_000)
    return it


#: Markets that can have no row, or only one or two between them.
CROWDS: dict[str, Callable[[int], Board]] = {
    # fmt: off
    "moved less": lambda n: _ferry(n, (45, 51)),
    "the middle of a wide book": lambda n: _ferry(
        n, [(10_000, 20), (10, Quote(0.60, 0.30, 0.90, 0.60))]),
    "a last trade beside a wide book": lambda n: _ferry(
        n, [(10_000, 20), (10, kalshi(0.30, 0.95, 0.60))]),
    "moved before": lambda n: _ferry(n, [(400, 20), (100, 80)]),
    # The venues leave a market open for days after everybody knows how it ends.
    "all but decided": lambda n: _ferry(n, (20, 99.7)),
    "all but decided, with its other side": lambda n: board(
        n, f"Ferry {n} sails again", f"Ferry {n}", {"Yes": (20, 99.7), "No": (80, 0.3)}),
    "closed": lambda n: _ferry(n, (20, 80), status="closed"),
    "settled": lambda n: _ferry(n, (20, 80), settled_at=NOW - 2 * HOUR),
    "its day has passed": lambda n: _ferry(n, (20, 80), resolution_date=NOW - 2 * HOUR),
    "listed since": lambda n: _ferry(n, (20, 80), created_at=NOW - 20 * HOUR),
    "no price a day ago": lambda n: _ferry(n, [(20, 20), (10, 80)]),
    "off Discover": lambda n: board(
        n, f"Voter turnout in the Ferry {n} election above 60%?", f"Ferry {n}", {"Yes": (20, 80)}),
    "golf that stands still": lambda n: golf(
        {"Iona Vale": (30, 30), "Bex Arden": (70, 70)}, mid=n, title=f"Larch Open {n} Winner"),
    # No row would follow the answer that moved.
    "another answer moved": lambda n: board(
        n, f"Ferry race {n} Winner", f"Ferry {n}",
        {"Bex Arden": (60, 59), "Iona Vale": (5, 31), "Juno Marsh": (35, 10)}),
    "an answer that names nothing": lambda n: board(
        n, f"Ferry race {n} Winner", f"Ferry {n}",
        {"Other": (20, 60), "Iona Vale": (40, 39), "Juno Marsh": (40, 1)}),
    # A card has one row for a game and two for a league, however many of their markets move.
    "one group": lambda n: _ferry(n, (20, 80), source="polymarket", group_id="polymarket:700"),
    "one game": lambda n: _ferry(n, (20, 80), event_id=9001),
    "one league": lambda n: board(n, f"Ferry {n} sails again", "Pell Cup", {"Yes": (20, 80)}),
    # fmt: on
}


@pytest.mark.asyncio
@pytest.mark.parametrize("crowd", CROWDS)
async def test_markets_that_can_have_no_row_leave_room_for_the_others(crowd, monkeypatch):
    monkeypatch.setattr(bm, "_MARKET_SHORTLIST_LIMIT", 8)
    monkeypatch.setattr(mr, "_AT_ONCE", 3)
    fell = board(2, "Old Mill quay closes", "Quays", {"Yes": (45, 20)})
    others = [_busy(CROWDS[crowd](n)) for n in range(300, 312)]
    card = await produced(
        "today", *others, yes((20, 45)), fell, *company(), before=(rink(), game("in_progress"))
    )
    assert {IT, 2} <= set(card.rows), (card.built, card.traps)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "it",
    [
        lambda: yes((60, 97)),
        lambda: yes((30, 4)),
        lambda: yes([(10_000, 20), (23.9, 45)], last=NOW - timedelta(minutes=110)),
    ],
    ids=["nearly sure now", "hardly possible now", "minutes after the start"],
)
async def test_the_markets_that_moved_most_are_looked_at_first(it, monkeypatch):
    """The crowd moved by six points, and only in the last poll. So it is looked at, and has no row."""
    monkeypatch.setattr(bm, "_MARKET_SHORTLIST_LIMIT", 8)
    card = await movers(
        "today", it(), *(_busy(_ferry(n, [(10_000, 30), (1, 36)])) for n in range(300, 312))
    )
    assert IT in card.rows, card.traps


@pytest.mark.parametrize(
    ("columns", "looked_at"),
    [
        # fmt: off
        ([{"event_id": 7}] * 5 + [{}] * 6, [0, 1, 2, 5, 6, 7, 8, 9]),
        ([{"llm_league": league} for league in ("Pell Cup", "pell cup ", "PELL CUP")] + [{}] * 6, [0, 1, 3, 4, 5, 6, 7, 8]),
        (
            [{"llm_league": "NHL"}, *[{"source": "kalshi", "external_id": "KXNHLWINS-31BV"}] * 2] + [{}] * 6,
            [0, 1, 3, 4, 5, 6, 7, 8]),
        # fmt: on
    ],
    ids=[
        "three of one game",
        "a quarter of the list for one league",
        "a league that only the ids name",
    ],
)
def test_one_game_or_league_leaves_room_for_the_others(columns, looked_at):
    listed = [
        mr.Listed(another(n, f"Ferry {n} sails again", **its), []) for n, its in enumerate(columns)
    ]
    assert mr.leave_room(listed, 8) == looked_at


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("league", "title", "columns"),
    [
        # fmt: off
        ("NHL", "Pro Hockey: Bayview Total Wins", {"external_id": "KXNHLWINS-31BV"}),
        ("NFL", "Pro Football Best Regular Season Record", {"external_id": "KXRECORDNFLBEST-31"}),
        ("NFL", "Will Cedar Bay make the 2026 NFL Playoffs?", {"source": "polymarket"}),
        (
            "NFL", "Pro Football: Coach of the Year in Cedar Bay",
            {
                "source": "polymarket",
                "market_metadata": {POLYMARKET_EVENT_SLUG_KEY: "pro-football-coach-of-the-year"}}),
        # fmt: on
    ],
    ids=[
        "hockey, by its id",
        "football, by its id",
        "football, by its title",
        "football, by its address",
    ],
)
async def test_a_league_has_two_rows_also_where_the_app_stored_none(league, title, columns):
    """Kalshi says "Pro Football", and the app finds no league in that."""
    known = [board(n, f"Ferry {n} sails again", league, {"Yes": (20, 75 - n)}) for n in (1, 2)]
    card = await produced(
        "today", *known, board(3, title, None, {"Yes": (20, 60)}, **columns), *company()
    )
    assert set(card.rows) == {1, 2, 91, 92, 93}


@pytest.mark.asyncio
async def test_a_list_that_is_not_full_takes_all_that_moved():
    """Nothing else is left out for them, so the crowd of one game gives up none of its places."""
    boards = [_ferry(n, (20, 80 - n % 100), event_id=9001) for n in range(300, 306)]
    stored = [b.stored(NOW) for b in boards]
    async with offline_database(
        [m for m, _ in stored], [p for _, points in stored for p in points]
    ) as db:
        listed = await mr.traded_markets(db, start=NOW - DAY, now=NOW)
        assert sorted(mr.leave_room(listed, 120)) == list(range(300, 306))
        assert len(mr.leave_room(listed, 4)) == 4


def _stood_still() -> Board:
    """Nothing was stored near the start: the one row that says 20% is from long before."""
    it = folded(yes((20, 45), days=40))
    assert len([p for p in it.legs["Yes"].points if p["probability"] == 0.2]) < 40
    return it


@pytest.mark.asyncio
@pytest.mark.parametrize("window", ["this_week", "this_month"])
async def test_the_price_at_the_start_is_found_however_old_it_is(window, monkeypatch):
    monkeypatch.setattr(bm, "_MARKET_SHORTLIST_LIMIT", 8)
    await check(
        _stood_still(),
        ("Yes", 20, 45),
        window,
        *(_busy(_ferry(n, (45, 47))) for n in range(300, 312)),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "it",
    [
        # fmt: off
        lambda: one(
            {
                "Bayview Owls": [(10_000, Quote(0.60, 0.0, 0.97, 0.60))], "Harbor Seals": (20, 45),
                "Cedar Bay": (30, 20)}),
        lambda: graded(
            one(
                {"Ada Quill": [(10_000, 50), (30, 96)], "Jo Pike": (20, 45)},
                mutually_exclusive=False), "Ada Quill", is_winner=True, resolution_source="venue"),
        # fmt: on
    ],
    ids=["nobody bids on the highest price", "the highest price has won"],
)
async def test_the_answer_that_the_page_leads_with_is_measured(it, monkeypatch):
    monkeypatch.setattr(bm, "_MARKET_SHORTLIST_LIMIT", 8)
    card = await movers("today", it(), *(_busy(_ferry(n, (45, 47))) for n in range(300, 312)))
    assert IT in card.rows, card.traps


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "columns", [{"status": "active"}, {"resolution_date": None}], ids=["active", "without a date"]
)
async def test_a_market_that_is_open_in_another_way_is_measured(columns):
    await check(yes((20, 45), **columns), ("Yes", 20, 45))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "it, listed",
    [
        # fmt: off
        (lambda: yes((20, 45), volume=10, volume_24h=10), False),
        (lambda: yes((20, 45), volume=None, volume_24h=None), False),
        (lambda: yes((20, 45), volume=10, volume_24h=9_000), True),
        (lambda: yes((20, 45), volume=90_000, volume_24h=10), True),
        # These report no volume.
        (lambda: golf({"Iona Vale": (20, 45), "Bex Arden": (80, 55)}), True),
        (
            lambda: sportsbooks(
                IT, "Pell Cup Winner", "Pell hockey",
                [
                    (
                        400,
                        {
                            "fanduel": (1, {"Harbor Seals": 20, "Cedar Bay": 80}),
                            "draftkings": (1, {"Harbor Seals": 20, "Cedar Bay": 80})}),
                    (
                        10,
                        {
                            "fanduel": (1, {"Harbor Seals": 55, "Cedar Bay": 45}),
                            "draftkings": (1, {"Harbor Seals": 55, "Cedar Bay": 45})})],
                volume=None, volume_24h=None), True),
        # fmt: on
    ],
    ids=[
        # fmt: off
        "hardly traded", "no volume", "traded today", "traded before", "golf", "sportsbooks",
        # fmt: on
    ],
)
async def test_the_most_traded_markets_are_measured(it, listed, monkeypatch):
    monkeypatch.setattr(mr, "MOST_TRADED", 10)
    crowd = (
        board(
            n,
            f"Ferry {n} sails again",
            f"Ferry {n}",
            {"Yes": (45, 46)},
            volume=40_000,
            volume_24h=4_000,
        )
        for n in range(300, 312)
    )
    assert (IT in (await movers("today", it(), *crowd)).rows) is listed


@pytest.mark.asyncio
@pytest.mark.parametrize("producer", [*bm.BIGGEST_MOVERS_BY_SLUG, "long shots"])
async def test_the_price_history_is_only_read_for_named_answers(producer, monkeypatch):
    """It is the largest table there is. All that was stored in six hours is over a million rows."""
    asked: list[str] = []
    execute = OfflineSession.execute

    async def noted(self, statement, *args, **kwargs):
        asked.append(" ".join(str(statement).split()))
        return await execute(self, statement, *args, **kwargs)

    monkeypatch.setattr(OfflineSession, "execute", noted)
    made = (
        build_long_shot_movers_producer()
        if producer == "long shots"
        else ROUNDUP_PRODUCERS[producer]
    )
    boards = [
        board(n, f"Ferry {n} sails again", f"Ferry {n}", {"Yes": (6, 21)}) for n in range(1, 5)
    ]
    card, _, members = await served(made, *boards)
    assert card is not None, members
    history = [text for text in asked if "futures_odds_snapshots" in text]
    assert history
    for text in history:
        for read in text.split("FROM futures_odds_snapshots")[1:]:
            # The last row of each answer is asked for by its number, and that number by the answer.
            assert re.match(
                r" (AS \w+ )?WHERE (\S*outcome_id (=|IN) |\S*\.id IN \(SELECT \(SELECT )", read
            ), text


# --- which answer a market's row follows ----------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "leader",
    [
        # fmt: off
        "Other", "Other candidates", "Another team", "Another Democrat", "Any other score",
        "All others", "No one", "Nobody by June", "No one else", "Someone else",
        "None by June 30, 2026", "No team", "Neither team", "No other person", "Other - Europe",
        "Other / Unconfirmed by 2026",
        # fmt: on
    ],
)
async def test_a_row_follows_an_answer_that_names_something(leader):
    it = one({leader: (60, 50), "Harbor Seals": (20, 41), "Cedar Bay": (20, 9)})
    await check(it, ("Harbor Seals", 20, 41))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "leader",
    [
        # fmt: off
        "Another Summer in Halden", "Other Rooms", "Other renewables", "No One Gets Out",
        "Nobody's Harbor", "Somebody Else's Song", "No Ferry Home", "No Team Like Ours",
        "Neither Here nor There",
        # fmt: on
    ],
)
async def test_a_film_or_a_song_can_begin_like_one_that_names_nothing(leader):
    await check(
        one({leader: (30, 55), "Silver Harbor": (60, 30), "Cedar Bay": (10, 15)}), (leader, 30, 55)
    )


_GAME = {"source": "polymarket", "group_id": "polymarket:500"}


def _a_games_list() -> tuple[Board, Board]:
    """Polymarket's list of one game's markets, and one of those markets."""
    its_list = board(
        IT,
        "Harbor Seals vs. Meadow Hawks",
        "Pell hockey",
        {"Harbor Seals vs. Meadow Hawks": (30, 55)},
        mutually_exclusive=False,
        group_type="polymarket_event",
        **_GAME,
    )
    graded(its_list, "Harbor Seals vs. Meadow Hawks", external_id="market-2")
    own = board(
        2,
        "Harbor Seals vs. Meadow Hawks",
        "Pell hockey",
        {"Harbor Seals": (30, 55), "Meadow Hawks": (70, 45)},
        group_type="polymarket_sub_market",
        **_GAME,
    )
    return its_list, own


@pytest.mark.asyncio
async def test_a_list_of_one_games_markets_is_no_row_and_each_of_its_markets_can_be():
    """The list has the price of one side under the name of the whole game."""
    its_list, own = _a_games_list()
    own.columns["status"] = "closed"
    assert IT not in (await movers("today", its_list, own)).rows
    card = await movers("today", *_a_games_list())
    assert IT not in card.rows
    row = card.rows[2]
    assert (row["label"], row["start_percent"], row["rendered_percent"]) == (
        "Harbor Seals: Harbor Seals vs. Meadow Hawks",
        30,
        55,
    )


@pytest.mark.asyncio
async def test_a_list_whose_page_prints_its_members_percents_and_the_member_are_one_row():
    """79.5 reads 80 by itself and 79 beside its own "No", and the list's page prints 79."""
    nominees = one(
        {"Ada Quill": (60, 79.5), "Jo Pike": (50, 40)},
        mutually_exclusive=False,
        market_type="field",
        group_type="polymarket_event",
        **_GAME,
    )
    graded(nominees, "Ada Quill", external_id="market-2")
    own = board(
        2,
        "Ada Quill is nominated for the Silver Reel",
        "Awards",
        {"Yes": (60, 79.5), "No": (40, 20.5)},
        market_type="container_member",
        group_type="polymarket_sub_market",
        **_GAME,
    )
    card = await movers("today", nominees, own)
    assert IT not in card.rows and card.traps["collapsed_deadline_duplicate"] == 1
    assert (card.rows[2]["start_percent"], card.rows[2]["rendered_percent"]) == (60, 79)


@pytest.mark.asyncio
async def test_a_page_that_prints_dated_trades_is_not_told_from_its_quotes():
    it = one((30, 55), (60, 40))
    it.columns["market_metadata"] = {TRADE_OUTCOMES: {"100": "leg-100"}}
    assert it.legs["Harbor Seals"].id == 100
    assert IT not in (await movers("today", it)).rows


@pytest.mark.asyncio
async def test_a_rival_that_the_page_gives_no_number_takes_no_share():
    never_paid = [(10_000, kalshi(0.04, 0.44, 0.02))]
    it = one((40, 60), (55, 38), never_paid)
    await check(it, ("Harbor Seals", 40, 60))


# --- one thing takes one row ----------------------------------------------------------------

_BY = "Will the Port Ellery strike end"
ONE_THING = {
    # fmt: off
    "a list and its member": lambda: (
        one((30, 55), (60, 40), group_type="negrisk", **_GAME),
        board(
            2, "Will the Harbor Seals win the 2026 Pell Cup?", "Pell Cup",
            {"Yes": (30, 55), "No": (70, 45)}, group_type="polymarket_sub_market", **_GAME)),
    "two markets of one group": lambda: (
        board(IT, "Ada Quill plays the harbor stage", "Stages", {"Yes": (30, 55)}, **_GAME),
        board(2, "Jo Pike plays the harbor stage", "Stages", {"Yes": (40, 62)}, **_GAME)),
    # It says where the final is played.
    "one race at two venues": lambda: tuple(
        board(
            mid, title, league,
            {"Harbor Seals": (30, now), "Bayview Owls": (40, 25), "Cedar Bay": (30, 20)},
            source=source, canonical_market_key="hockey:pell_cup:winner:2026",
            resolution_date=NOW + 90 * DAY)
        for mid, title, league, source, now in (
            (IT, "2026 Pell Cup Winner", "Pell Cup", "kalshi", 55),
            (2, "Port Ellery Pell Cup Winner 2026", "Hockey", "polymarket", 53))),
    "a race at one venue, and a runner of it at the other": lambda: (
        board(
            IT, "Next mayor of Port Ellery?", "Mayors",
            {"Ada Quill": (30, 55), "Jo Pike": (70, 45)}),
        board(
            2, "Will Ada Quill be the next mayor of Port Ellery?", "Elections", {"Yes": (32, 54)},
            source="polymarket")),
    "one strike and two deadlines": lambda: (
        _titled(f"{_BY} by October 31?", (20, 45)),
        board(2, f"{_BY} before Jan 2026?", "Strikes", {"Yes": (40, 60)})),
    # fmt: on
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ONE_THING)
async def test_one_thing_takes_one_row(case):
    card = await movers("today", *ONE_THING[case]())
    assert len({IT, 2} & set(card.rows)) == 1
    assert card.traps["collapsed_deadline_duplicate"] == 1
    if case == "a list and its member":
        assert card.rows[2]["label"] == "Will the Harbor Seals win the 2026 Pell Cup?"


@pytest.mark.parametrize(
    ("one_title", "other_title", "same"),
    [
        (f"{_BY} {one_date}?", f"{_BY} {other_date}?", True)
        for one_date, other_date in (
            # fmt: off
            ("by October 31", "by November 30, 2025"), ("before Nov 2025", "before Jan 2026"),
            ("this month", "this year"), ("by the end of October", "by the end of November"),
            ("by Oct. 31", "by Nov. 30"), ("by Friday", "by Sunday"), ("by 10/31", "by 11/30"),
            ("within 30 days", "within 60 days"), ("before Thanksgiving", "before Christmas"),
            ("by mid-November", "by mid-December"), ("in Q4", "in Q1"),
            # fmt: on
        )
    ]
    + [
        ("Will May Carrow win the Silver Reel?", "Will June Carrow win the Silver Reel?", False),
        ("Will March Hale resign?", "Will April Hale resign?", False),
        ("Ferry fare above $4 by October 31?", "Ferry fare above $5 by October 31?", False),
        (f"{_BY} after October 31?", f"{_BY} by October 31?", False),
        ("Will Jo Pike marry in the chapel?", "Will Jo Pike marry in the harbor?", False),
    ],
)
def test_two_deadlines_of_one_thing_are_one_family(one_title, other_title, same):
    keys = {
        bm.deadline_family_key({"id": i, "name": t, "outcome_name": "Yes"})
        for i, t in enumerate((one_title, other_title))
    }
    assert (len(keys) == 1) is same, keys


@pytest.mark.asyncio
async def test_no_second_row_of_a_game_takes_a_free_place():
    """Three of five rows are about one show. What comes in for the last of them is no second row of a game."""
    moved: list[tuple[str, str, dict[str, Any]]] = [
        ('"Silver Lantern" opens the festival', "Festivals", {}),
        ('"Silver Lantern" gets a second night', "Concerts", {}),
        ('"Silver Lantern" becomes a film', "Films", {}),
        ("Harbor Seals win on opening night", "Pell hockey", {"event_id": 9001}),
        ("Both sides score on opening night", "Pell goals", {"event_id": 9001}),
        ("Old Mill quay closes", "Quays", {}),
        ("Port Ellery tram opens this winter", "Trams", {}),
    ]
    boards = [
        board(mid, title, league, {"Yes": (20, 81 - mid)}, **columns)
        for mid, (title, league, columns) in enumerate(moved, IT)
    ]
    card = await produced("today", *boards, before=(rink(), game("scheduled")))
    assert list(card.rows) == [1, 2, 4, 6, 7], card.built


# --- whatever the prices did ----------------------------------------------------------------

#: Each of these makes a market that an earlier rule for the start of the window got wrong.
SEEDS = {"today": (15, 23, 27, 52), "this_week": (41, 54, 58), "this_month": (25, 31, 42)}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("window", "seed"), [(window, seed) for window, seeds in SEEDS.items() for seed in seeds]
)
async def test_every_row_says_what_both_pages_printed(window, seed, monkeypatch):
    """Whatever the venues did: a row is the page then, the page now, and the points between."""
    monkeypatch.setattr(bm, "MAX_ROWS", 15)
    rng = random.Random(f"{window} {seed}")
    boards = {
        b.id: b
        for b in (*(any_board(rng, mid, LENGTH[window]) for mid in range(1, 16)), *company())
    }
    told: dict[str, Any] = {}
    stored = [b.stored(NOW) for b in boards.values()]
    async with offline_database(
        [m for m, _ in stored], [p for _, points in stored for p in points]
    ) as db:
        with page_clock(NOW):
            built = await bm.produce_biggest_movers(window, db, now=NOW, diagnostics=told)
    assert getattr(built, "rows", None), told
    for row in built.rows:
        it, answer = boards[row["market_id"]], row["outcome_name"]
        then, now = row["start_percent"], (await page(it, NOW))[answer]
        assert then == (await page(it, NOW - LENGTH[window]))[answer], row
        assert (row["rendered_percent"], row["delta_points"]) == (now, now - then), row
