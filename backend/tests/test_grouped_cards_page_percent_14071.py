"""A grouped card that nobody gets yet prints the percent of the page it opens (#14071).

Every market is made up and goes through two pieces of real server code: the builder of
the card and the market's own page. The prices add up to more or less than 100, so a card
that rounds by itself prints another number.
"""

import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from itertools import permutations, product
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, FuturesOutcome
from app.routes import futures
from app.utils.big_movers_today import (
    produce_big_movers_today,
    select_big_movers_today,
)
from app.utils.biggest_movers import (
    BIGGEST_MOVERS_BY_WINDOW,
    produce_biggest_movers,
    select_biggest_movers,
)
from app.utils.ceremony_award_categories import (
    produce_ceremony_award_categories,
    select_ceremony_award_categories,
)
from app.utils.cross_domain_yardsticks import (
    produce_cross_domain_yardsticks,
    select_cross_domain_yardsticks,
)
from app.utils.futures_price_screen import zero_bid_outcome_ids
from app.utils.graded_card import rendered_duel_percents
from app.utils.headliners_and_hosts import (
    produce_headliners_and_hosts,
    select_headliners_and_hosts,
)
from app.utils.league_award_ladders import (
    produce_league_award_ladders,
    select_league_award_ladders,
)
from app.utils.league_division_races import (
    produce_league_division_races,
    select_league_division_races,
)
from app.utils.long_shot_movers import (
    produce_long_shot_movers,
    select_long_shot_movers,
)
from app.utils.movement_readings import load_markets, pages_now
from app.utils.opening_weekend_slate import (
    produce_opening_weekend_slate,
    select_opening_weekend_slate,
)
from app.utils.roundup_page_percent import (
    as_on_their_pages,
    book_columns,
    game_side_percent,
    move_on_its_page,
    percent_on_its_page,
    percent_text,
    price_on_its_page,
    whole_percent,
)
from app.utils.series_hub import _load_series_hub_from_db, select_series_hub
from app.utils.team_active_streaks import select_team_active_streaks
from app.utils.tech_ai_race import produce_tech_ai_race, select_tech_ai_race
from app.utils.window_events_upsets import select_window_events_upsets
from scripts.movement_history import offline_database
from tests.lib_movement_cards import series

NOW = datetime(2097, 3, 1, 10, 0, tzinfo=UTC)


class _AnyDatetime(type(datetime)):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


class _Clock(datetime, metaclass=_AnyDatetime):
    """The page reads the made-up day, so no calendar date can turn these red."""

    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _made_up_day(monkeypatch):
    monkeypatch.setattr(futures, "datetime", _Clock)


def _market(market_id: int, name: str, answers: dict[str, float], **more) -> dict:
    move = more.pop("move", None)
    return {
        "id": market_id,
        "source": "polymarket",
        "status": "open",
        "name": name,
        "category": "culture",
        "mutually_exclusive": True,
        "volume": 90000,
        "volume_24h": 9000,
        "updated_at": NOW.isoformat(),
        "price_observed_at": NOW.isoformat(),
        "prices_updated_at": NOW.isoformat(),
        "last_trade_at": NOW.isoformat(),
        "outcomes": [
            {
                "id": market_id * 10 + place,
                "name": answer,
                "probability": price,
                **(move(answer, price) if move else {}),
            }
            for place, (answer, price) in enumerate(answers.items())
        ],
        **more,
    }


def _stored(market: dict) -> FuturesMarket:
    return FuturesMarket(
        id=market["id"],
        name=market["name"],
        status="open",
        source=market["source"],
        external_id=f"made-up-{market['id']}",
        category=market["category"],
        mutually_exclusive=market["mutually_exclusive"],
        market_type="field",
        volume=90000,
        volume_24h=9000,
        created_at=NOW - timedelta(days=30),
        updated_at=NOW,
        resolution_date=NOW + timedelta(days=300),
        outcomes=[
            FuturesOutcome(
                id=out["id"],
                market_id=market["id"],
                name=out["name"],
                external_id=f"made-up-{out['id']}",
                current_probability=out["probability"],
                current_yes_bid=out.get("current_yes_bid"),
                current_yes_ask=out.get("current_yes_ask"),
                probability_change_24h=out.get("probability_change_24h", 0.0),
                rank=place,
                last_updated=NOW,
            )
            for place, out in enumerate(market["outcomes"], start=1)
        ],
    )


def _page(market: dict) -> dict[str, int]:
    """What the market's own page prints, by the name of the answer."""
    stored = _stored(market)
    page = futures._format_market_detail(stored, [], zero_bid_outcome_ids(stored))
    return {
        out["name"]: (
            whole_percent(out["probability"])
            if out.get("rendered_percent") is None
            else out["rendered_percent"]
        )
        for out in page["outcomes"]
        if out["probability"] is not None
    }


def _best(market: dict) -> list[str]:
    return [
        out["name"]
        for out in sorted(market["outcomes"], key=lambda out: -out["probability"])
    ]


def _field(rng: random.Random, names: list[str], *, top: float) -> dict[str, float]:
    """A leader near ``top`` and followers well below it, on a grid of half per cents."""
    lead = round(top + rng.randrange(-6, 7) * 0.005, 4)
    left = rng.uniform(0.92, 1.12) - lead
    shares = sorted((rng.uniform(0.5, 1.5) for _ in names[1:]), reverse=True)
    prices = [round(left * share / sum(shares) * 200) / 200 for share in shares]
    prices = [min(price, round(lead - 0.02, 4)) for price in prices]
    return dict(zip(names, [lead, *prices], strict=True))


PEOPLE = ["Mara Quill", "Oren Tash", "Ilse Varn", "Pell Dorrin"]


def _ai(rng):
    names = (
        "Which company has the best AI model end of November?",
        "Which company has best AI model end of 2029?",
        "Which AI company will have the best coding model at the end of 2029?",
    )
    labs = ["Google", "Anthropic", "OpenAI", "xAI"]
    markets = [
        _market(300 + i, name, _field(rng, labs, top=0.5), category="tech")
        for i, name in enumerate(names)
    ]
    return markets, select_tech_ai_race(markets, now=NOW, min_benchmarks=3)


def _divisions(rng):
    clubs = {
        "Southeast": ["Atlanta", "Miami", "Orlando", "Charlotte"],
        "Northwest": ["Oklahoma City", "Minnesota", "Portland", "Denver"],
        "Southwest": ["San Antonio", "Houston", "Dallas", "Memphis"],
        "Pacific": ["Golden State", "Phoenix", "Sacramento", "Los Angeles Lakers"],
    }
    markets = [
        _market(
            320 + i,
            f"Pro Basketball {division} Division Winner",
            _field(rng, names, top=0.45),
            sport="basketball_nba",
        )
        for i, (division, names) in enumerate(clubs.items())
    ]
    return markets, select_league_division_races(markets, now=NOW)


def _awards(rng):
    awards = (
        "MVP",
        "Defensive Player of the Year",
        "Rookie of the Year",
        "Coach of the Year",
    )
    markets = [
        _market(
            340 + i,
            f"Pro Basketball {award} Winner",
            _field(rng, PEOPLE, top=0.45),
            sport="basketball_nba",
        )
        for i, award in enumerate(awards)
    ]
    return markets, select_league_award_ladders(markets, now=NOW)


def _ceremony(rng):
    categories = ("Album of the Year", "Song of the Year", "Record of the Year")
    markets = [
        _market(
            360 + i, f"Grammys 2097: {category} Winner", _field(rng, PEOPLE, top=0.45)
        )
        for i, category in enumerate(categories)
    ]
    return markets, select_ceremony_award_categories(markets, now=NOW)


def _openings(rng):
    films = ("Ashfern", "The Long Ferry", "Paper Harbor")
    brackets = ["16m-19m", "19m-22m", "22m-25m", "<16m"]
    markets = [
        _market(
            380 + i,
            f'"{film}" Opening Weekend Box Office',
            _field(rng, brackets, top=0.5),
        )
        for i, film in enumerate(films)
    ]
    return markets, select_opening_weekend_slate(markets, now=NOW)


LEADER_CARDS: dict[str, Callable] = {
    "AI race": _ai,
    "division races": _divisions,
    "award ladders": _awards,
    "ceremony categories": _ceremony,
    "opening weekend": _openings,
}


@pytest.mark.parametrize("card", LEADER_CARDS)
def test_a_card_of_leaders_prints_each_page(card):
    differed = 0
    for seed in range(40):
        markets, built = LEADER_CARDS[card](random.Random(seed))
        by_id = {market["id"]: market for market in markets}
        assert len(built.rows) >= 3, built
        for row in built.rows:
            market = by_id[row["market_id"]]
            page, (first, second, *_) = _page(market), _best(market)
            assert row["rendered_percent"] == page[first], (seed, row, market)
            if "runner_up_label" in row:
                assert row["runner_up_label"].endswith(f" {page[second]}%")
            top = max(out["probability"] for out in market["outcomes"])
            differed += round(top * 100) != page[first]
    # The examples do catch a card that rounds by itself.
    assert differed > 20


def test_the_sentences_print_the_same_percents_as_the_rows():
    for seed in range(40):
        rng = random.Random(seed)
        _, races = _divisions(rng)
        first = races.rows[0]
        runner = int(first["runner_up_label"].rsplit(" ", 1)[1].rstrip("%"))
        sentence = races.sections[0]["context_line"]
        gap = first["rendered_percent"] - runner
        assert f"at {first['rendered_percent']}%" in sentence
        assert f"{gap} points ahead" in sentence or "point ahead" in sentence
        _, films = _openings(rng)
        for row in films.rows[:2]:
            assert (
                f"{row['rendered_percent']}% for {row['bracket']}"
                in films.sections[0]["context_line"]
            )


@pytest.mark.parametrize("several_can_appear", [False, True])
def test_hosts_share_100_and_guests_do_not(several_can_appear):
    family, name = (
        (
            "big_game_halftime_performers",
            "Who will be in the 2097 Big Game halftime show?",
        )
        if several_can_appear
        else ("ceremony_host", "Who will host the 199th Oscars?")
    )
    market = _market(
        400,
        name,
        dict(zip(PEOPLE, (0.44, 0.285, 0.165, 0.045), strict=True)),
        mutually_exclusive=not several_can_appear,
    )
    built = select_headliners_and_hosts([market], family=family, min_contenders=3)
    page = _page(market)
    assert {row["artist"]: row["rendered_percent"] for row in built.rows} == {
        row["artist"]: page[row["artist"]] for row in built.rows
    }
    top, second = built.rows[:2]
    assert top["rendered_percent"] == (44 if several_can_appear else 47)
    if not several_can_appear:
        gap = top["rendered_percent"] - second["rendered_percent"]
        assert f"{gap} points ahead" in built.sections[0]["context_line"]


def _quoted(market: dict, *books: tuple) -> dict:
    """The market on Kalshi, with a price, a bid and an ask for each answer."""
    market["source"] = "kalshi"
    for out, (price, bid, ask) in zip(market["outcomes"], books, strict=True):
        out.update(probability=price, current_yes_bid=bid, current_yes_ask=ask)
    return market


#: Nobody bids on the last answer and it has no price. The page prints 44, 28 and 16.
NO_BID = (
    (0.44, 0.43, 0.45),
    (0.275, 0.27, 0.28),
    (0.165, 0.16, 0.17),
    (None, 0, 0.04),
)


#: The same, with a favourite at 40.5. The page prints 40, 29 and 16.
FAVOURITE = ((0.405, 0.4, 0.41), (0.287, 0.28, 0.29), (0.16, 0.15, 0.17), NO_BID[3])


#: The last answer has a stored price, but nobody bids on it. The page holds that price back.
HELD_BACK = (*NO_BID[:3], (0.06, 0, 0.12))
#: The same, and the price is the highest of all. It leads neither the page nor a card.
HELD_BACK_HIGH = (*NO_BID[:3], (0.5, 0, 1.0))
#: Somebody bids on it, so the page prints all four.
OFFERED = (*NO_BID[:3], (0.06, 0.05, 0.07))


def _session(markets: list[dict]) -> AsyncMock:
    stored = [_stored(market) for market in markets]
    db = AsyncMock(spec=AsyncSession)
    db.execute.return_value = SimpleNamespace(
        scalars=lambda: SimpleNamespace(all=lambda: stored)
    )
    return db


def _polls(market: FuturesMarket, hours: int, then: tuple, moved: float = 3) -> list:
    """A venue's readings of each answer, two hours apart, from ``hours`` ago until now.

    ``then`` has each answer's earlier ``(price, bid, ask)``. The price of now came in ``moved``
    hours ago. An answer without a price leaves no reading, as at the venue.
    """
    readings = []
    for out, quote in zip(market.outcomes, then, strict=True):
        now = (out.current_probability, out.current_yes_bid, out.current_yes_ask)
        for ago in range(hours, -1, -2):
            price, bid, ask = quote if ago > moved else now
            if price is not None:
                readings.append(
                    {
                        "outcome_id": out.id,
                        "bookmaker": market.source,
                        "captured_at": NOW - timedelta(hours=ago),
                        "probability": price,
                        "yes_bid": bid,
                        "yes_ask": ask,
                        "last_price": price,
                    }
                )
    return readings


async def _long_shots(markets: list[dict]):
    """The card of long shots from a private database. ``prior`` has an answer's price, bid and
    ask until three hours ago, and the market's own list has them now."""
    stored, readings = [], []
    for market in markets:
        row = _stored(market)
        row.created_at = NOW - timedelta(days=60)
        stored.append(row)
        readings += _polls(row, 30, tuple(out["prior"] for out in market["outcomes"]))
    async with offline_database(stored, readings) as db:
        return await produce_long_shot_movers(db, now=NOW)


async def _big_movers(markets: list[dict]):
    return await produce_big_movers_today(_session(markets), now=NOW)


def _hosts():
    names = ("Who will host the 199th Oscars?",)
    return [_market(400, name, dict.fromkeys(PEOPLE, 0.1)) for name in names]


LOADED_CARDS: dict[str, tuple] = {
    "hosts": (_hosts, produce_headliners_and_hosts, {"family": "ceremony_host"}),
    "AI race": (lambda: _ai(random.Random(1))[0], produce_tech_ai_race, {}),
    "division races": (
        lambda: _divisions(random.Random(1))[0],
        produce_league_division_races,
        {},
    ),
    "award ladders": (
        lambda: _awards(random.Random(1))[0],
        produce_league_award_ladders,
        {},
    ),
    "ceremony categories": (
        lambda: _ceremony(random.Random(1))[0],
        produce_ceremony_award_categories,
        {},
    ),
    "opening weekend": (
        lambda: _openings(random.Random(1))[0],
        produce_opening_weekend_slate,
        {},
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("card", LOADED_CARDS)
async def test_a_card_from_the_database_knows_what_nobody_bids_on(card):
    """The page prints 16 for 16.5 in the one list, and 40 for 40.5 in the other."""
    build, produce, rule = LOADED_CARDS[card]
    for order, (books, whole) in product(
        permutations(range(4)),
        (
            (NO_BID, [44, 28, 16]),
            (FAVOURITE, [40, 29, 16]),
            (HELD_BACK, [44, 28, 16]),
            (HELD_BACK_HIGH, [44, 28, 16]),
            (OFFERED, [47, 29, 18, 6]),
        ),
    ):
        markets = [_quoted(market, *(books[i] for i in order)) for market in build()]
        built = await produce(_session(markets), rule=rule, now=NOW)
        assert getattr(built, "rows", None), built
        by_id = {market["id"]: market for market in markets}
        for row in built.rows:
            market = by_id[row["market_id"]]
            page = _page(market)
            assert sorted(page.values(), reverse=True) == whole
            answers = {
                out["probability"]: page[out["name"]]
                for out in market["outcomes"]
                if out["name"] in page
            }
            assert row["rendered_percent"] == answers[row["probability"]]
            if "runner_up_label" in row:
                assert row["runner_up_label"].endswith(f" {whole[1]}%")
        if card == "hosts":
            assert [r["rendered_percent"] for r in built.rows] == whole


@pytest.mark.asyncio
@pytest.mark.parametrize("produce", [_big_movers, _long_shots])
async def test_a_mover_from_the_database_knows_what_nobody_bids_on(produce):
    """A one-cent ask that nobody bids under takes no share: 16.5 is 16 on the page."""
    markets = []
    for i, (prize, category) in enumerate(
        (("Ferry Race", "culture"), ("Harbor Prize", "tech"), ("Lantern", "politics"))
    ):
        market = _quoted(
            _market(420 + i, f"Who wins the {prize}?", dict.fromkeys(PEOPLE, 0.1)),
            (0.165, 0.16, 0.17),
            *NO_BID[:2],
            NO_BID[3],
        )
        market["category"] = category
        for out, now in zip(
            market["outcomes"], ((0.165, 0.16, 0.17), *NO_BID[:2], NO_BID[3])
        ):
            out["probability_change_24h"] = 0.09 if now[0] == 0.165 else 0
            out["prior"] = (0.075, 0.07, 0.08) if now[0] == 0.165 else now
        markets.append(market)
    built = await produce(markets)
    assert [row["rendered_percent"] for row in built.rows] == [16, 16, 16], built


@pytest.mark.asyncio
@pytest.mark.parametrize("produce", [_big_movers, _long_shots])
async def test_a_price_that_the_page_holds_back_is_no_move(produce):
    markets = []
    for i, (prize, category) in enumerate(
        (("Ferry Race", "culture"), ("Harbor Prize", "tech"), ("Lantern", "politics"))
    ):
        market = _market(420 + i, f"Who wins the {prize}?", dict.fromkeys(PEOPLE, 0.1))
        market["category"] = category
        for out in market["outcomes"]:
            out["probability_change_24h"] = 0.09 if out["name"] == PEOPLE[0] else 0
        markets.append(market)
    for order in permutations(range(1, 4)):
        for book, percents in (((0.165, 0, 0.33), []), ((0.165, 0.16, 0.17), [16] * 3)):
            others = (*NO_BID[:2], NO_BID[3])
            for market in markets:
                _quoted(market, book, *(others[i - 1] for i in order))
                for place, out in enumerate(market["outcomes"]):
                    out["prior"] = (
                        others[order[place - 1] - 1] if place else (0.075, 0.07, 0.08)
                    )
                assert (PEOPLE[0] in _page(market)) == bool(percents)
            built = await produce(markets)
            shown = [r["rendered_percent"] for r in getattr(built, "rows", None) or ()]
            assert shown == percents, built


def test_only_a_price_on_a_page_has_a_percent():
    """The rounding of last resort is for a price on no page, not for one held back."""
    held = _quoted(_hosts()[0], *HELD_BACK)
    offered = _quoted(_hosts()[0], *OFFERED)
    elsewhere = _hosts()[0]
    elsewhere["outcomes"][3]["probability"] = 0.06
    last = PEOPLE[3].__eq__
    assert percent_on_its_page(0.06, (held,), last) is None
    assert price_on_its_page(0.06, (held,), last) is None
    assert percent_on_its_page(0.06, (offered,), last) == 6
    # Another venue's page prints this price, whatever the order.
    for markets in permutations((held, elsewhere)):
        assert percent_on_its_page(0.06, markets, last) is not None
    # A blend of venues is on no page.
    assert percent_on_its_page(0.0625, (held,), last) == 6


def test_the_market_that_goes_with_a_row_holds_the_same_prices_back():
    """The members and the pictures are drawn from it, from either list of answers."""
    markets = []
    for i, category in enumerate(("culture", "tech", "politics")):
        market = _market(
            430 + i, f"Who wins the {category} cup?", dict.fromkeys(PEOPLE, 0.1)
        )
        _quoted(market, *HELD_BACK)["category"] = category
        market["outcomes"][0]["prior_24h_probability"] = 0.1
        markets.append(market)
    built = select_long_shot_movers(markets, now=NOW)
    assert [row["rendered_percent"] for row in built.rows] == [44] * 3, built
    for member in built.members:
        (out,) = member["card"]["top_outcomes"]
        assert (out["name"], out["rendered_percent"]) == (PEOPLE[0], 44)
    short = {**markets[0], "top_outcomes": markets[0]["outcomes"], "outcomes": None}
    (screened,) = as_on_their_pages([short])
    assert screened["top_outcomes"][3]["probability"] is None
    assert short["top_outcomes"][3]["probability"] == 0.06


def test_two_spellings_of_one_answer_go_by_the_one_that_is_offered():
    for order in permutations(((0.06, 0, 0.12), (0.06, 0.05, 0.07))):
        market = _quoted(_hosts()[0], *NO_BID[:2], *order)
        percent = percent_on_its_page(0.06, (market,), PEOPLE[2:].__contains__)
        assert percent == 6


def test_neither_end_of_a_move_is_a_price_held_back():
    def ends(bid_then, bid_now):
        sides = [
            _quoted(
                _market(1, "Which one?", {"Yes": 0.1, "No": 0.1}),
                (yes, bid, 1.0),
                (1 - yes, 0.2, 1.0),
            )
            for yes, bid in ((0.4, bid_then), (0.6, bid_now))
        ]
        return move_on_its_page(
            0.4, 0.6, sides[1], "Yes".__eq__, answers_then=sides[0]["outcomes"]
        )

    assert ends(0.3, 0.5) == (40, 60)
    assert ends(0, 0.5) is None
    assert ends(0.3, 0) is None


@pytest.mark.parametrize(
    ("bid", "move"), [(0, None), (0.05, (17, 47)), (None, (17, 47))]
)
def test_a_move_starts_from_a_price_that_somebody_bid_on(bid, move):
    now = _quoted(_market(1, "Which one?", dict.fromkeys(PEOPLE, 0.1)), *OFFERED)
    then = [
        {"name": PEOPLE[0], "probability": 0.06, "current_yes_bid": bid},
        {"name": PEOPLE[1], "probability": 0.3, "current_yes_bid": 0.29},
    ]
    got = move_on_its_page(0.06, 0.44, now, PEOPLE[0].__eq__, answers_then=then)
    assert got == move


@pytest.mark.asyncio
async def test_things_about_as_likely_from_the_database():
    markets = []
    for i, category in enumerate(("culture", "politics", "tech")):
        market = _market(440 + i, f"Who wins the {category} prize?", {})
        market["outcomes"] = [
            {"id": 4400 + 10 * i + n, "name": PEOPLE[n]} for n in range(4)
        ]
        market["category"] = category
        markets.append(
            _quoted(
                market, (0.505, 0.5, 0.51), (0.257, 0.25, 0.26), NO_BID[2], NO_BID[3]
            )
        )
    db = _session(markets)
    held = db.execute.return_value
    nothing = SimpleNamespace(scalars=lambda: SimpleNamespace(all=list), all=list)
    db.execute.side_effect = lambda stmt, *_: (
        held if "futures_markets" in str(stmt) else nothing
    )
    built = await produce_cross_domain_yardsticks(db, now=NOW)
    assert {row["market_id"]: row["rendered_percent"] for row in built.rows} == {
        market["id"]: _page(market)[PEOPLE[0]] for market in markets
    }
    for market in markets:
        market["outcomes"][0].update(current_yes_bid=0, current_yes_ask=1.0)
    stored = [_stored(market) for market in markets]
    held.scalars = lambda: SimpleNamespace(all=lambda: stored)
    built = await produce_cross_domain_yardsticks(db, now=NOW)
    assert not getattr(built, "rows", None), built


@pytest.mark.asyncio
@pytest.mark.parametrize("yes", [(0.455, 0.45, 0.46), (0.455, 0, 0.91)])
async def test_the_biggest_movers_from_the_database(yes):
    markets, readings = [], []
    for i, league in enumerate(("Ashfern", "Dorrin", "Varn")):
        market = _market(465 + i, f"Will the {league} ferry sail?", {})
        market["outcomes"] = [
            {"id": 4650 + 10 * i + n, "name": name}
            for n, name in enumerate(("Yes", "No", "Tie"))
        ]
        _quoted(market, yes, (0.515, 0.51, 0.52), NO_BID[3])
        stored = _stored(market)
        stored.llm_league = league
        stored.created_at = NOW - timedelta(days=60)
        then = ((0.35, 0.34, 0.36), (0.615, 0.61, 0.62), NO_BID[3])
        readings += _polls(stored, 30, then)
        markets.append((market, stored))
    async with offline_database([stored for _, stored in markets], readings) as db:
        built = await produce_biggest_movers("today", db, now=NOW)
    if yes[1] == 0:
        assert not getattr(built, "rows", None), built
        assert "Yes" not in _page(markets[0][0])
        return
    # The page gives the half per cent to the favourite: 52 and 45.
    assert [row["rendered_percent"] for row in built.rows] == [45, 45, 45], built
    assert _page(markets[0][0]) == {"Yes": 45, "No": 52}


@pytest.mark.asyncio
async def test_a_series_from_the_database():
    scores = ("Ashfern 2-0", "Ashfern 2-1", "Dorrin 2-1", "Dorrin 2-0")
    market = _quoted(
        _market(
            481,
            "Series Exact Score: Ashfern vs Dorrin",
            dict.fromkeys(scores, 0.1),
        ),
        (0.355, 0.35, 0.36),
        (0.355, 0.35, 0.36),
        (0.245, 0.24, 0.25),
        NO_BID[3],
    )
    winner = _market(
        480, "Series Winner: Ashfern vs Dorrin", {"Ashfern": 0.625, "Dorrin": 0.415}
    )
    loaded = await _load_series_hub_from_db(
        _session([winner, market]), {"series_market_ids": [480, 481]}
    )
    assert [
        out.get("current_yes_bid") for out in loaded["series_markets"][1]["outcomes"]
    ] == [
        0.35,
        0.35,
        0.24,
        0.0,
    ]
    built = select_series_hub(
        loaded,
        rule={"team_a": "Ashfern", "team_b": "Dorrin", "best_of": 3},
        now=NOW,
    )
    rows = {row["market_id"]: row["rendered_percent"] for row in built.rows}
    assert rows == {480: 60, 481: _page(market)["Ashfern 2-0"]}

    # The likeliest score by its stored price is one that nobody bids on.
    _quoted(market, (0.5, 0, 1.0), (0.355, 0.35, 0.36), (0.245, 0.24, 0.25), NO_BID[3])
    loaded = await _load_series_hub_from_db(
        _session([winner, market]), {"series_market_ids": [480, 481]}
    )
    built = select_series_hub(
        loaded,
        rule={"team_a": "Ashfern", "team_b": "Dorrin", "best_of": 3},
        now=NOW,
    )
    (score,) = [row for row in built.rows if row["market_id"] == 481]
    assert score["label"].endswith("Ashfern 2-1")
    assert score["rendered_percent"] == _page(market)["Ashfern 2-1"]


async def test_the_tracked_answer_is_one_that_its_page_prints():
    market = _stored(_quoted(_hosts()[0], *HELD_BACK_HIGH))
    async with offline_database([market]) as db:
        stored = await load_markets(db, [market.id])
        (page,) = (await pages_now(db, stored, NOW)).values()
    assert page.followed()["name"] == PEOPLE[0]


@pytest.mark.parametrize(
    ("changes", "graded", "book"),
    [
        ({}, {}, {"current_yes_bid": 0.0, "current_yes_ask": 0.04}),
        ({"source": "polymarket"}, {}, {}),
        ({"status": "resolved"}, {}, {}),
        ({}, {"is_winner": True}, {}),
    ],
)
def test_only_an_open_book_counts(changes, graded, book):
    market = _stored(_quoted(_hosts()[0], *NO_BID))
    outcome = market.outcomes[3]
    for name, value in changes.items():
        setattr(market, name, value)
    for name, value in graded.items():
        setattr(outcome, name, value)
    assert book_columns(market, outcome) == book


def _dated_move(answer, price):
    moved = answer in PEOPLE[:1]
    return {
        "movement": 0.09 if moved else 0.0,
        "probability_change_24h": 0.09 if moved else 0.0,
        "prior_24h_probability": 0.05 if moved else price,
    }


@pytest.mark.parametrize("select", [select_big_movers_today, select_long_shot_movers])
def test_a_card_of_moves_prints_each_page(select):
    markets = [
        _market(
            420 + i,
            f"Who wins the {prize}?",
            dict(zip(PEOPLE, prices, strict=True)),
            category=category,
            move=_dated_move,
        )
        for i, (prize, category, prices) in enumerate(
            (
                ("Ashfern Ferry Race", "culture", (0.165, 0.415, 0.315, 0.185)),
                ("Paper Harbor Prize", "tech", (0.145, 0.445, 0.305, 0.185)),
                ("Long Lantern Contest", "politics", (0.175, 0.385, 0.335, 0.175)),
            )
        )
    ]
    built = select(markets, now=NOW)
    assert len(built.rows) == 3, built
    by_id = {market["id"]: market for market in markets}
    for row in built.rows:
        assert row["rendered_percent"] == _page(by_id[row["market_id"]])[PEOPLE[0]]
    top = built.rows[0]
    assert f"{top['rendered_percent']}%" in built.sections[0]["context_line"]


def test_things_about_as_likely_go_by_the_page():
    """At 45 / 40 / 27 the page says 40, so the market belongs under 40 and not 45."""
    prices = {
        "culture": (0.45, 0.4, 0.27),
        "politics": (0.4, 0.33, 0.27),
        "tech": (0.402, 0.32, 0.278),
    }
    markets = [
        _market(
            440 + i,
            f"Who wins the {category} prize?",
            dict(zip(PEOPLE, row, strict=False)),
            category=category,
        )
        for i, (category, row) in enumerate(prices.items())
    ]
    built = select_cross_domain_yardsticks(markets, now=NOW)
    # The scan takes the centre nearest an even chance that is still within 1.5 points.
    assert "about 41% likely" in built.title
    by_id = {market["id"]: market for market in markets}
    assert {row["market_id"]: row["rendered_percent"] for row in built.rows} == {
        market_id: _page(market)[PEOPLE[0]] for market_id, market in by_id.items()
    }


def _window(price_then: float, answers: dict[str, float], market_id: int, league: str):
    now_price = answers["Yes"]
    reading = {"basis": "single_polymarket", "sources": ["polymarket"]}
    return _market(
        market_id,
        f"Will the {league} ferry sail?",
        answers,
        league=league,
        outcome_name="Yes",
        created_at=NOW - timedelta(days=60),
        resolution_date=NOW + timedelta(days=60),
        start_observation={
            **reading,
            "observed_at": NOW - timedelta(hours=24),
            "probability": price_then,
        },
        now_observation={**reading, "observed_at": NOW, "probability": now_price},
    )


def test_the_movers_card_prints_each_page_while_the_page_shows_that_reading():
    markets = [
        _window(0.55, {"Yes": 0.795, "No": 0.205}, 460, "Ashfern"),
        _window(0.40, {"Yes": 0.655, "No": 0.345}, 461, "Dorrin"),
        _window(0.35, {"Yes": 0.575, "No": 0.425}, 462, "Varn"),
    ]
    built = select_biggest_movers(markets, window_key="today", now=NOW)
    percents = {row["market_id"]: row["rendered_percent"] for row in built.rows}
    assert percents == {market["id"]: _page(market)["Yes"] for market in markets}
    assert percents[460] == 79
    for row, member in zip(built.rows, built.members, strict=True):
        assert row["delta_points"] == row["rendered_percent"] - row["start_percent"]
        assert member["card"]["rendered_percent"] == row["rendered_percent"]

    # The page has moved on: the card's reading is on no page and is rounded as usual.
    markets[0]["outcomes"][0]["probability"] = 0.81
    built = select_biggest_movers(markets, window_key="today", now=NOW)
    assert {r["market_id"]: r["rendered_percent"] for r in built.rows}[460] == 80


#: Every answer's reading at the start and at the end. The first market's answers add up to
#: 131 and then 124, so its first answer is 42 and then 49 on the page, and never 55.
FIELDS = {
    470: ("Ashfern", (0.55, 0.44, 0.32), (0.61, 0.34, 0.29)),
    471: ("Dorrin", (0.40, 0.30, 0.30), (0.66, 0.19, 0.15)),
    472: ("Varn", (0.35, 0.34, 0.31), (0.58, 0.22, 0.20)),
}


def _field_mover(market_id: int, window: str, how: str) -> dict:
    league, start, end = FIELDS[market_id]
    opened = NOW - timedelta(hours=BIGGEST_MOVERS_BY_WINDOW[window].window_hours)
    market = _market(
        market_id,
        f"Who wins the {league} cup?",
        dict(zip(PEOPLE, end, strict=False)),
        league=league,
        outcome_name=PEOPLE[0],
        created_at=NOW - timedelta(days=90),
        resolution_date=NOW + timedelta(days=60),
    )
    if how == "stored":
        readings = {
            out["id"]: [
                SimpleNamespace(
                    bookmaker="polymarket",
                    captured_at=at,
                    valid_until=None,
                    probability=price,
                    yes_bid=None,
                    yes_ask=None,
                )
                for at, price in (
                    (opened, first),
                    (NOW - timedelta(hours=2), last),
                    (NOW, last),
                )
            ]
            for out, first, last in zip(market["outcomes"], start, end, strict=True)
        }
        stored = _stored(market)
        return {
            **market,
            "outcome_name": stored.outcomes[0].name,
            "observations": series(stored, readings, start=opened),
        }
    reading = {"basis": "single_polymarket", "sources": ["polymarket"]}
    first = {**reading, "observed_at": opened, "probability": start[0]}
    if how == "whole":
        first["outcomes"] = [
            {**out, "probability": price}
            for out, price in zip(market["outcomes"], start, strict=True)
        ]
    return {
        **market,
        "start_observation": first,
        "now_observation": {**reading, "observed_at": NOW, "probability": end[0]},
    }


@pytest.mark.parametrize("window", BIGGEST_MOVERS_BY_WINDOW)
@pytest.mark.parametrize("how", ["stored", "whole"])
def test_a_chance_that_rose_never_reads_as_down(window, how):
    for order in permutations(FIELDS):
        markets = [_field_mover(market_id, window, how) for market_id in order]
        built = select_biggest_movers(markets, window_key=window, now=NOW)
        rows = {row["market_id"]: row for row in built.rows}
        got = {
            i: (r["start_percent"], r["rendered_percent"], r["delta_points"])
            for i, r in rows.items()
        }
        assert got == {470: (42, 49, 7), 471: (40, 66, 26), 472: (35, 58, 23)}
        assert {row["direction"] for row in built.rows} == {"up"}
        assert _page(markets[order.index(470)])[PEOPLE[0]] == 49


@pytest.mark.parametrize("window", BIGGEST_MOVERS_BY_WINDOW)
def test_a_move_between_two_scales_is_left_out(window):
    seen: dict = {}
    markets = [_field_mover(market_id, window, "alone") for market_id in FIELDS]
    built = select_biggest_movers(markets, window_key=window, now=NOW, diagnostics=seen)
    # The first market's earlier share is unknown, and two markets are no card.
    assert not getattr(built, "rows", None)
    assert seen["qualified_before_dedup"] == 2
    assert seen["trap_counts"]["basis_or_source_changed"] == 1


def _first(*prices) -> dict:
    return _market(1, "Which one?", dict(zip(PEOPLE, prices, strict=False)))


@pytest.mark.parametrize(
    ("then", "now", "move"),
    [
        # Each end is what the page printed, also where only the other one is far from
        # its reading.
        ((0.55, 0.44, 0.32), (0.61, 0.2, 0.19), (42, 61)),
        ((0.12, 0.235, 0.245), (0.186, 0.415, 0.425), None),
        ((0.12, 0.36, 0.43), (0.186, 0.415, 0.425), (13, 18)),
        ((0.55, 0.45), (0.795, 0.205), (55, 80)),
        # The page prints a share: both ends are shares, up or down.
        ((0.55, 0.44, 0.32), (0.61, 0.34, 0.29), (42, 49)),
        ((0.61, 0.34, 0.29), (0.55, 0.44, 0.32), (49, 42)),
        # Shares that go against the readings, or an earlier list that shares nothing.
        ((0.4, 0.3, 0.3), (0.45, 0.45, 0.42), None),
        ((0.9, 0.9, 0.9), (0.97, 0.3, 0.29), None),
        ((), (0.61, 0.34, 0.29), None),
        ((0.55, 0.44, 0.32), (0.97, 0.9, 0.9), None),
        ((0.55, 0.25, 0.2), (0.97, 0.9, 0.9), (55, 97)),
        # The earlier list is not known, and the page prints the reading.
        ((), (0.61, 0.2, 0.19), (55, 61)),
    ],
)
def test_two_ends_of_a_move_are_of_one_kind(then, now, move):
    market = _first(*now)
    got = move_on_its_page(
        then[0] if then else 0.55,
        now[0],
        market,
        PEOPLE[0].__eq__,
        answers_then=_first(*then)["outcomes"] if then else None,
    )
    assert got == move
    if got is not None:
        assert got.now == _page(market)[PEOPLE[0]]


def test_a_price_that_held_is_the_price_at_the_start():
    """A venue's price is stored when it changes, with the time until which it held."""
    market = _stored(_field_mover(470, "today", "alone"))
    then = NOW - timedelta(hours=24)

    def readings(held_until, book="polymarket"):
        start = [
            (then, 0.55, None, "polymarket"),
            (then - timedelta(hours=5), 0.44, held_until, book),
            (then + timedelta(minutes=9), 0.32, None, "polymarket"),
        ]
        return {
            out.id: [
                SimpleNamespace(
                    bookmaker=venue,
                    captured_at=seen,
                    valid_until=until,
                    reading_count=2 if until else 1,
                    probability=reading,
                    yes_bid=None,
                    yes_ask=None,
                )
                # An older price that is said to have held as long counts for less.
                for seen, reading in ((at - timedelta(hours=1), 0.2), (at, price))
            ]
            for out, (at, price, until, venue) in zip(
                market.outcomes, start, strict=True
            )
        }

    def answers(*args):
        seen = series(market, readings(*args), start=then)
        return [
            "nobody knows" if out.get("unsure") else out["probability"]
            for out in seen[-1]["outcomes"]
        ]

    # The third answer was read nine minutes later: until then the page had its older price.
    assert answers(then + timedelta(hours=1)) == [0.55, 0.44, 0.2]
    # It was last read before the others, and never again.
    assert answers(then - timedelta(hours=1)) == [0.55, "nobody knows", 0.2]
    assert answers(None) == [0.55, "nobody knows", 0.2]
    assert answers(then + timedelta(hours=1), "kalshi") == []


@pytest.mark.parametrize("day_ago_known", [True, False])
def test_a_long_shot_moves_on_one_scale(day_ago_known):
    markets = [
        _market(
            430 + i,
            f"Who wins the {prize}?",
            dict(zip(PEOPLE, (0.3, 0.5, 0.45), strict=False)),
            category=category,
        )
        for i, (prize, category) in enumerate(
            (("Ferry Race", "culture"), ("Harbor Prize", "tech"), ("Lantern", "news"))
        )
    ]
    for market in markets:
        for out, prior in zip(market["outcomes"], (0.1, 0.5, 0.4), strict=True):
            if day_ago_known or prior == 0.1:
                out["prior_24h_probability"] = prior
    built = select_long_shot_movers(markets, now=NOW)
    if not day_ago_known:
        assert not getattr(built, "rows", None)
        return
    for row, market in zip(built.rows, markets, strict=True):
        assert row["rendered_percent"] == _page(market)[PEOPLE[0]] == 24
        assert row["label"].endswith("+14 pts")
    markets[0]["outcomes"][2]["current_yes_bid"] = 0
    assert not getattr(select_long_shot_movers(markets, now=NOW), "rows", None)


@pytest.mark.parametrize(
    ("then", "first_now", "move"),
    [
        # The pages went from 20 to 18, and from 13 to 18: down, and up by five.
        ((0.12, 0.235, 0.245), 0.186, None),
        ((0.12, 0.36, 0.43), 0.186, None),
        # 20 to 19 with the same start, and a real move: 12 to 27.
        ((0.12, 0.235, 0.245), 0.20, None),
        ((0.11, 0.36, 0.44), 0.31, (12, 27)),
        # Its page printed 13%, which is no long shot, whatever the price behind it.
        ((0.12, 0.36, 0.43), 0.31, None),
    ],
)
def test_a_long_shot_gains_what_its_page_gained(then, first_now, move):
    markets = []
    for i, category in enumerate(("culture", "tech", "news")):
        prices = dict(zip(PEOPLE, (first_now, 0.415, 0.425), strict=False))
        market = _market(440 + i, f"Who wins the {category} cup?", prices)
        for out, prior in zip(market["outcomes"], then, strict=True):
            out["prior_24h_probability"] = prior
        markets.append(market)
    for order in permutations(range(3)):
        mixed = [
            {**market, "outcomes": [market["outcomes"][i] for i in order]}
            for market in markets
        ]
        built = select_long_shot_movers(mixed, now=NOW)
        rows = getattr(built, "rows", None) or ()
        assert len(rows) == (3 if move else 0), built
        for row, market in zip(rows, mixed, strict=bool(move)):
            assert row["rendered_percent"] == _page(market)[PEOPLE[0]] == move[1]
            assert row["label"].endswith(f"+{move[1] - move[0]} pts")
            page_then = _market(1, "Which one?", dict(zip(PEOPLE, then, strict=False)))
            assert _page(page_then)[PEOPLE[0]] == move[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["kalshi", "polymarket"])
@pytest.mark.parametrize(
    ("first_price", "rows"),
    [
        # From exactly 12%, which is still a long shot.
        (0.12, 3),
        # From 12.01%, and from the next price that can be stored: over the limit.
        (0.1201, 0),
        (0.120001, 0),
    ],
)
async def test_a_long_shot_may_start_at_exactly_twelve_percent(
    source, first_price, rows
):
    markets = []
    for i, category in enumerate(("culture", "tech", "news")):
        start = (first_price if i == 2 else 0.12, 0.18, 0.2, 0.5)
        first = (0.27, 0.23) if i == 2 else (0.26, 0.24)
        market = _market(450 + i, f"Who wins the {category} cup?", {})
        market.update(source=source, category=category)
        market["outcomes"] = [
            {
                "id": 4500 + 10 * i + n,
                "name": PEOPLE[n],
                "probability": price,
                "current_yes_bid": round(price - 0.01, 6),
                "current_yes_ask": round(price + 0.01, 6),
                "prior": (then, round(then - 0.01, 6), round(then + 0.01, 6)),
            }
            for n, (price, then) in enumerate(
                zip((*first, 0.29, 0.21), start, strict=True)
            )
        ]
        markets.append(market)
    for order, fields in zip(
        list(permutations(range(4)))[::4], permutations(markets), strict=True
    ):
        mixed = [{**m, "outcomes": [m["outcomes"][i] for i in order]} for m in fields]
        built = await _long_shots(mixed)
        shown = getattr(built, "rows", None) or ()
        assert len(shown) == rows, built
        if rows:
            assert [
                (row["prior_percent"], row["rendered_percent"], row["delta_points"])
                for row in shown
            ] == [(12, 27, 15), (12, 26, 14), (12, 26, 14)]
        else:
            assert built.reasons == (("insufficient_long_shot_movers", 2, 3),)


def _live_series(**market_changes) -> list[dict]:
    markets = [
        _market(
            480, "Series Winner: Ashfern vs Dorrin", {"Ashfern": 0.625, "Dorrin": 0.415}
        ),
        _market(
            481,
            "Series Exact Score: Ashfern vs Dorrin",
            {
                "Ashfern 2-0": 0.385,
                "Ashfern 2-1": 0.265,
                "Dorrin 2-1": 0.215,
                "Dorrin 2-0": 0.165,
            },
        ),
        _market(
            482,
            "Series Total Games: Ashfern vs Dorrin",
            {"Over 2.5 total games": 0.485},
            mutually_exclusive=False,
        ),
    ]
    markets[0].update(market_changes)
    return markets


def _series_rows(markets: list[dict]) -> dict[int, dict]:
    built = select_series_hub(
        {"series_markets": markets, "games": [], "prop_markets": []},
        rule={"team_a": "Ashfern", "team_b": "Dorrin", "best_of": 3},
        now=NOW,
    )
    return {row["market_id"]: row for row in built.rows}


def test_the_series_card_prints_each_page_and_no_result_as_a_chance():
    markets = _live_series()
    rows = _series_rows(markets)
    assert set(rows) == {480, 481, 482}
    for market in markets:
        page, best = _page(market), _best(market)[0]
        row = rows[market["id"]]
        assert row["rendered_percent"] == page[best]
        assert row["rendered_probability"] == f"{page[best]}%"
    # Python's own round() would print 62, 38 and 48.
    assert [rows[i]["rendered_percent"] for i in (480, 481, 482)] == [60, 37, 49]

    decided = _live_series(status="settled")
    decided[0]["outcomes"] = [
        {"id": 4800, "name": "Ashfern", "probability": 1.0, "is_winner": True},
        {"id": 4801, "name": "Dorrin", "probability": 0.0, "is_winner": False},
    ]
    assert set(_series_rows(decided)) == {481, 482}


def _game(event_id: int, sport: str, home: str, away: str, **more) -> dict:
    return {
        "id": event_id,
        "sport": sport,
        "home_team": home,
        "away_team": away,
        **more,
    }


@pytest.mark.parametrize("home_now", [0.525, 0.565, 0.605, 0.997])
def test_an_upset_row_adds_up(home_now):
    games = [
        _game(
            500 + i,
            sport,
            f"{home} Owls",
            f"{away} Rams",
            status="live",
            home_win_probability=home_now,
            pregame_home_win_probability=0.345,
            home_score=3,
            away_score=1,
        )
        for i, (sport, home, away) in enumerate(
            (
                ("basketball_nba", "Ashfern", "Dorrin"),
                ("icehockey_nhl", "Varn", "Tash"),
                ("americanfootball_nfl", "Quill", "Pell"),
            )
        )
    ]
    built = select_window_events_upsets(games)
    assert len(built.rows) == 3, built
    for row in built.rows:
        assert [100 - row["rendered_percent"], row["rendered_percent"]] == (
            rendered_duel_percents(1 - home_now, home_now)
        )
        assert row["swing_points"] == row["rendered_percent"] - row["pregame_percent"]
    if home_now == 0.997:
        assert ">99%" in built.sections[0]["context_line"]


@pytest.mark.parametrize("kind", ["W", "L"])
def test_a_streak_row_is_one_side_of_its_game(kind):
    teams = (("Ashfern Owls", 0.645), ("Varn Elks", 0.535), ("Quill Jays", 0.725))
    payload = {
        "team_streaks": [
            {
                "sport": "basketball_nba",
                "team": team,
                "streak_kind": kind,
                "streak_length": 6 + i,
            }
            for i, (team, _) in enumerate(teams)
        ],
        "upcoming_events": [
            _game(
                520 + i,
                "basketball_nba",
                f"Town{i} Rams",
                team,
                status="scheduled",
                hero_probability=round(1 - chance, 4),
                hero_probability_away=chance,
                commence_time=(NOW + timedelta(hours=5)).isoformat(),
                odds_updated_at=NOW.isoformat(),
            )
            for i, (team, chance) in enumerate(teams)
        ],
    }
    built = select_team_active_streaks(payload, now=NOW, streak_kind=kind)
    assert len(built.rows) == 3, built
    for row in built.rows:
        chance = teams[row["event_id"] - 520][1]
        away, home = rendered_duel_percents(chance, round(1 - chance, 4))
        assert row["rendered_percent"] == (away if kind == "W" else home)


def test_an_answer_is_known_by_its_name_and_its_price():
    market = _market(
        1,
        "Which one?",
        {"Mara": 0.43, "Oren": 0.265, "Ilse": 0.12, "Pell": 0.12, "Tash": 0.1},
    )
    page = _page(market)
    assert (page["Ilse"], page["Pell"]) == (12, 11)
    for name, price in (("Ilse", 0.12), ("Pell", 0.12), ("Mara", 0.43)):
        assert percent_on_its_page(price, (market,), name.__eq__) == page[name]
    # A blend of two venues is on neither page.
    assert percent_on_its_page(0.415, (market,), "Mara".__eq__) == 42
    # The first market that shows this price decides, also when it shares nothing.
    alone = {**market, "mutually_exclusive": False}
    assert percent_on_its_page(0.43, (alone, market), "Mara".__eq__) == 43
    # The linked market comes first.
    other = _market(2, "Which one?", {"Mara": 0.43, "Oren": 0.57})
    assert percent_on_its_page(0.43, (other, market), "Mara".__eq__) == 43
    assert (
        percent_on_its_page(0.43, (market, other), "Mara".__eq__) == page["Mara"] == 41
    )


PRICED = {"Mara": 0.44, "Oren": 0.285, "Ilse": 0.165}


@pytest.mark.parametrize(
    ("change", "answers"),
    [
        ({"mutually_exclusive": False}, PRICED),
        ({"mutually_exclusive": None}, PRICED),
        ({}, {**PRICED, "Pell": None}),
    ],
)
def test_a_list_that_shares_nothing_is_not_scaled(change, answers):
    whole = _market(1, "Which one?", PRICED)
    assert (
        percent_on_its_page(0.44, (whole,), "Mara".__eq__) == _page(whole)["Mara"] == 49
    )
    market = _market(1, "Which one?", answers, **change)
    assert (
        percent_on_its_page(0.44, (market,), "Mara".__eq__)
        == _page(market)["Mara"]
        == 44
    )


def test_a_short_list_is_not_scaled_up():
    whole = _market(1, "Which one?", PRICED)
    short = {**whole, "outcomes": None, "top_outcomes": whole["outcomes"]}
    assert percent_on_its_page(0.44, (short,), "Mara".__eq__) == 44


def test_an_unpriced_answer_does_not_stop_a_list_above_100():
    market = _market(
        1, "Which one?", {"Mara": 0.465, "Oren": 0.325, "Ilse": 0.285, "Pell": None}
    )
    assert (
        percent_on_its_page(0.465, (market,), "Mara".__eq__)
        == _page(market)["Mara"]
        == 43
    )


def test_the_words_at_the_ends_and_the_two_sides_of_a_game():
    assert percent_text(0.004, 0) == "<1%"
    assert percent_text(0.996, 100) == ">99%"
    assert (percent_text(0.0, 0), percent_text(1.0, 100)) == ("0%", "100%")
    assert percent_text(0.405, 40) == "40%"
    assert [whole_percent(p) for p in (0.405, 0.145, 0.565)] == [41, 15, 57]
    assert (game_side_percent(0.625, 0.375), game_side_percent(0.375, 0.625)) == (
        63,
        37,
    )


#: Every answer's reading at the start and at the end. The first answer of 471 is the one that
#: nobody bids on at the start.
OPENINGS = {
    470: ("Ashfern", (0.55, 0.44, 0.32), (0.61, 0.34, 0.29)),
    471: ("Dorrin", (0.06, 0.54, 0.40), (0.66, 0.19, 0.15)),
    472: ("Varn", (0.35, 0.34, 0.31), (0.58, 0.22, 0.20)),
    473: ("Tash", (0.40, 0.37, 0.23), (0.54, 0.24, 0.22)),
}


def _opening(window: str, late: timedelta, first_book: tuple) -> tuple[list, list]:
    """The stored markets and every reading. One rival's came ``late``, after the start."""
    hours = BIGGEST_MOVERS_BY_WINDOW[window].window_hours
    opened = NOW - timedelta(hours=hours)
    stored, readings = [], []
    for market_id, (league, start, end) in OPENINGS.items():
        market = _market(
            market_id,
            f"Who wins the {league} cup?",
            dict(zip(PEOPLE, end, strict=False)),
        )
        _quoted(market, *((p, round(p - 0.01, 2), round(p + 0.01, 2)) for p in end))
        row = _stored(market)
        row.llm_league = league
        row.created_at = NOW - timedelta(days=90)
        row.resolution_date = None
        stored.append(row)
        then = [(p, p - 0.01, p + 0.01) for p in start]
        if market_id == 471:
            then[0] = (start[0], *first_book)
        for reading in _polls(row, hours, then):
            if (reading["outcome_id"], reading["captured_at"]) == (4712, opened):
                reading["captured_at"] += late
            readings.append(reading)
    return stored, readings


@pytest.mark.asyncio
@pytest.mark.parametrize("window", BIGGEST_MOVERS_BY_WINDOW)
@pytest.mark.parametrize("late", [timedelta(0), timedelta(minutes=15)])
@pytest.mark.parametrize("first_book", [(0, 0.12), (0.05, 0.07)])
async def test_a_late_sibling_does_not_hide_that_nobody_bid(window, late, first_book):
    stored, readings = _opening(window, late, first_book)
    async with offline_database(stored, readings) as db:
        built = await produce_biggest_movers(window, db, now=NOW)
    rows = {
        row["market_id"]: (row["start_percent"], row["rendered_percent"])
        for row in built.rows
    }
    assert len(rows) >= 3
    assert rows.get(471) == (None if first_book[0] == 0 else (6, 66))


@pytest.mark.parametrize(
    ("bids", "books", "nobody"),
    [
        ((0, 0.3), ("kalshi",), True),
        ((0.05, 0), ("kalshi",), False),  # another answer
        ((None, 0.3), ("kalshi",), False),
        ((0, 0.3), ("polymarket",), False),
        # A blend holds the price that nobody bid on, too.
        ((0, 0.3), ("kalshi", "polymarket"), True),
    ],
)
def test_a_reading_knows_if_nobody_bid_on_it(bids, books, nobody):
    market = _stored(
        _quoted(
            _market(1, "Which one?", {"Yes": 0.4, "No": 0.6}), *[(0.5, 0.4, 0.6)] * 2
        )
    )
    readings = {
        out.id: [
            SimpleNamespace(
                bookmaker=book,
                captured_at=NOW,
                valid_until=None,
                probability=0.5,
                yes_bid=bid,
                yes_ask=0.6,
            )
            for book in books
        ]
        for out, bid in zip(market.outcomes, bids, strict=True)
    }
    (seen,) = series(market, readings, start=NOW)
    assert seen["nobody_bid"] is nobody


@pytest.mark.parametrize("end", ["start_observation", "now_observation"])
def test_neither_reading_of_a_mover_is_one_that_nobody_bid_on(end):
    markets = [
        _window(0.55, {"Yes": 0.795, "No": 0.205}, 460, "Ashfern"),
        _window(0.40, {"Yes": 0.655, "No": 0.345}, 461, "Dorrin"),
        _window(0.35, {"Yes": 0.575, "No": 0.425}, 462, "Varn"),
        _window(0.30, {"Yes": 0.525, "No": 0.475}, 463, "Tash"),
    ]
    markets[0][end]["nobody_bid"] = True
    seen: dict = {}
    built = select_biggest_movers(
        markets, window_key="today", now=NOW, diagnostics=seen
    )
    assert {row["market_id"] for row in built.rows} == {461, 462, 463}
    assert seen["trap_counts"]["nobody_bids"] == 1


def test_both_ends_of_a_move_are_what_the_page_printed():
    """300 made-up pairs of lists, against the page's real server code."""
    rng, moves = random.Random(14071), 0
    for _ in range(300):
        size = rng.choice((2, 3, 4))
        then, now = (
            _first(
                *(round(rng.uniform(0.05, 0.9) / size * 1.8, 3) for _ in range(size))
            )
            for _ in range(2)
        )
        first, last = (m["outcomes"][0]["probability"] for m in (then, now))
        got = move_on_its_page(
            first, last, now, PEOPLE[0].__eq__, answers_then=then["outcomes"]
        )
        if got is not None:
            moves += 1
            assert got == (_page(then)[PEOPLE[0]], _page(now)[PEOPLE[0]])
    assert moves > 150
