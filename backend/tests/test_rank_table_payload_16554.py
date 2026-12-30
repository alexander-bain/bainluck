"""#16554 / #12288: the payload of the #1 / #2 / #3 table, from made-up markets to the page.

Every list goes through the real podium builder, the mapper and each market's own page. The
cases in ``rank_table_16554.json`` are read by the website's tests too, so both sides keep
one set of rules. To write that file again: ``REWRITE_RANK_CASES=1 pytest <this file>``.
"""

import copy
import json
import os
import random
from datetime import UTC, datetime, timedelta
from itertools import permutations
from pathlib import Path

import pytest

from app.models.models import FuturesMarket, FuturesOutcome
from app.routes import futures
from app.utils import rank_table_payload as mapper
from app.utils.discover_comparison_inputs import DEADLINES
from app.utils.discover_podium import build_podium_cards

NOW = datetime(2097, 3, 1, 10, 0, tzinfo=UTC)
END = NOW + timedelta(days=5)
WORDS = mapper.Words("Songs of the week", "Song", "This week")
SONGS = ["Night Ferry", "Paper Lanterns", "Slow Orbit", "Glass Harbor", "Kite Weather"]
CASES = Path(__file__).parent / "fixtures" / "rank_table_16554.json"
PRICES = (
    (0.44, 0.285, 0.165, 0.085, 0.045),
    (0.215, 0.335, 0.225, 0.155, 0.095),
    (0.125, 0.165, 0.285, 0.265, 0.185),
)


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
    monkeypatch.delenv("NEXT_PUBLIC_RANK_TABLE", raising=False)


def _markets(prices=PRICES, names=SONGS, source="polymarket") -> dict[str, dict]:
    return {
        str(100 + place): {
            "id": 100 + place,
            "name": f"Spotify US weekly song #{place}",
            "status": "open",
            "source": source,
            "category": "music",
            "market_type": "field",
            "mutually_exclusive": True,
            "resolution_date": END,
            "outcomes": [
                {
                    "id": 1000 * place + i,
                    "name": name,
                    "current_probability": price,
                    "last_updated": NOW - timedelta(minutes=10),
                }
                for i, (name, price) in enumerate(zip(names, column, strict=True))
            ],
        }
        for place, column in enumerate(prices, start=1)
    }


def _podium(markets: dict[str, dict]) -> dict:
    (card,) = build_podium_cards(markets.values(), as_of=NOW)["cards"]
    return card


def _build(markets: dict[str, dict], podium: dict | None = None, now=NOW) -> dict:
    return mapper.build_rank_table(podium or _podium(markets), markets, WORDS, now=now)


def _page(market: dict) -> dict[str, tuple[float, int]]:
    """What the market's own page has, by the name of the answer."""
    row = FuturesMarket(
        id=market["id"],
        name=market["name"],
        status="open",
        source=market["source"],
        external_id=f"made-up-{market['id']}",
        category="music",
        mutually_exclusive=True,
        market_type="field",
        volume_24h=9000,
        created_at=NOW - timedelta(days=30),
        updated_at=NOW,
        resolution_date=END,
        outcomes=[
            FuturesOutcome(
                id=leg["id"],
                market_id=market["id"],
                name=leg["name"],
                external_id=f"made-up-{leg['id']}",
                current_probability=leg["current_probability"],
                current_yes_bid=leg.get("current_yes_bid"),
                current_yes_ask=leg.get("current_yes_ask"),
                probability_change_24h=0.0,
                rank=place,
                last_updated=NOW,
            )
            for place, leg in enumerate(market["outcomes"], start=1)
        ],
    )
    return {
        out["name"]: (out["probability"], out.get("rendered_percent"))
        for out in futures._format_market_detail(row, [], set())["outcomes"]
        if not out.get("kalshi_no_bid")
    }


def _random_prices(rng: random.Random) -> list[list[float]]:
    """Three lists over the same songs whose raw totals are 90 to 112."""
    columns = []
    for place in range(3):
        weights = [rng.uniform(0.3, 1) / (1 + abs(i - place)) for i in range(5)]
        total = rng.uniform(0.9, 1.12)
        columns.append([round(w / sum(weights) * total * 200) / 200 for w in weights])
    return columns


@pytest.mark.parametrize("source", ["polymarket", "kalshi"])
def test_every_number_is_the_one_on_its_page(source):
    drawn = shared = 0
    for seed in range(150):
        markets = _markets(_random_prices(random.Random(seed)), source=source)
        if source == "kalshi":
            for market in markets.values():
                for leg in market["outcomes"]:
                    leg["current_yes_bid"] = round(
                        leg["current_probability"] - 0.005, 4
                    )
                    leg["current_yes_ask"] = round(
                        leg["current_probability"] + 0.005, 4
                    )
        cards = build_podium_cards(markets.values(), as_of=NOW)["cards"]
        if not cards:
            continue
        built = _build(markets, cards[0])
        if built["kind"] != "rank_table":
            assert built["reason"] in ("total", "favorite")
            continue
        drawn += 1
        pages = [_page(market) for market in markets.values()]
        for i, (place, page) in enumerate(zip(built["places"], pages, strict=True)):
            chances = {row["name"]: row["chances"][i] for row in built["rows"]}
            for name, chance in chances.items():
                assert (chance["probability"], chance["rendered_percent"]) == page[name]
            top = place["highest"]
            assert (top["probability"], top["rendered_percent"]) == max(page.values())
            raw = markets[place["market_id"]]["outcomes"]
            shared += any(
                int(leg["current_probability"] * 100 + 0.5) != page[leg["name"]][1]
                for leg in raw
            )
    assert drawn > 60
    # The lists do catch a table that rounds each price by itself.
    assert shared > 100


def test_the_highest_chance_may_belong_to_somebody_who_is_not_in_the_table():
    names = [*SONGS, "Other"]
    markets = _markets(
        (
            (0.4, 0.2, 0.15, 0.1, 0.05, 0.1),
            (0.05, 0.1, 0.05, 0.05, 0.05, 0.7),
            (0.15, 0.1, 0.25, 0.2, 0.1, 0.2),
        ),
        names,
    )
    built = _build(markets)
    assert "Other" not in [row["name"] for row in built["rows"]]
    assert built["places"][1]["highest"] == {"probability": 0.7, "rendered_percent": 70}
    # Its chance is part of the total of that place: 40 more points can't all be true.
    podium = _podium(markets)
    for leg, price in zip(
        markets["102"]["outcomes"], (0.35, 0.3, 0.3, 0.3, 0.2, 0.4), strict=True
    ):
        leg["current_probability"] = price
    assert _build(markets, podium)["reason"] == "total"


def test_a_table_is_good_until_its_oldest_reading_is_a_day_old_or_a_market_closes():
    markets = _markets()
    read = NOW - timedelta(hours=20)
    markets["103"]["outcomes"][4]["last_updated"] = read
    assert _build(markets)["good_until"] == (read + timedelta(days=1)).isoformat()
    markets["102"]["expiration_time"] = NOW + timedelta(hours=1)
    assert _build(markets)["good_until"] == (NOW + timedelta(hours=1)).isoformat()


#: Ember Coast leads #2 and #3 and is not among the four rows: 5, 60 and 60 is 125 in all.
LEFT_OUT = (
    (0.4, 0.25, 0.15, 0.15, 0.05),
    (0.1, 0.1, 0.1, 0.1, 0.6),
    (0.1, 0.1, 0.1, 0.1, 0.6),
)
#: The same with a #3 list that leaves it 95 in all, which can be true.
POSSIBLE = (*LEFT_OUT[:2], (0.1, 0.1, 0.1, 0.4, 0.3))
FIVE = [*SONGS[:4], "Ember Coast"]


@pytest.mark.parametrize("source", ["polymarket", "kalshi"])
def test_nobody_outside_the_table_has_more_than_one_place(source):
    for order in permutations(range(5)):
        for prices, possible in ((LEFT_OUT, False), (POSSIBLE, True)):
            markets = _markets(
                [[column[i] for i in order] for column in prices],
                [FIVE[i] for i in order],
                source,
            )
            podium = _podium(markets)
            built = _build(markets, podium)
            seated = "Ember Coast" in [row["name"] for row in podium["rows"]]
            assert seated == possible
            if possible:
                assert built["kind"] == "rank_table"
                assert built["most_outside"] == 0
            else:
                assert built["reason"] == "total"


def test_the_website_gets_the_number_of_a_seventh_name():
    """Six rows fit. The seventh name leads #2 and #3 with 95 in all, which can be true."""
    names = [f"Name {i}" for i in range(7)]
    prices = [
        (0.25, 0.2, 0.15, 0.14, 0.12, 0.09, 0.05),
        (0.1, 0.1, 0.1, 0.1, 0.1, 0.05, 0.45),
        (0.1, 0.1, 0.1, 0.1, 0.1, 0.05, 0.45),
    ]
    markets = _markets(prices, names, "kalshi")
    podium = _podium(markets)
    built = _build(markets, podium)
    assert [row["name"] for row in built["rows"]] == names[:6]
    assert built["most_outside"] == pytest.approx(0.95)
    # Nobody bids on it for #1. The page has no chance for that, so there is none to add.
    markets["101"]["outcomes"][6].update(current_yes_bid=0.0, current_yes_ask=0.05)
    assert _build(markets, podium)["most_outside"] == pytest.approx(0.9)


@pytest.mark.parametrize("source", ["polymarket", "kalshi"])
@pytest.mark.parametrize(
    ("last_four", "total"),
    [
        # The page leaves this list at 164, and only 60 of it is in the six rows.
        ((0.29, 0.27, 0.25, 0.23), None),
        # The page shares 100 over these two lists.
        ((0.28, 0.26, 0.24, 0.22), 1.0),
        ((0.13, 0.11, 0.09, 0.07), 1.0),
    ],
)
def test_a_place_is_checked_before_the_rows_are_cut(source, last_four, total):
    first = (0.15, 0.14, 0.13, 0.12, 0.11, 0.1, 0.07, 0.07, 0.06, 0.05)
    lists = (first, (*[0.1] * 6, *last_four), (0.1,) * 10)
    names = [f"Name {letter}" for letter in "ABCDEFGHIJ"]
    for rest in permutations(range(6, 10)):
        order = (*rest[:2], *range(6), *rest[2:])
        markets = _markets(
            [[column[i] for i in order] for column in lists],
            [names[i] for i in order],
            source,
        )
        built = _build(markets)
        if total is None:
            assert (built["kind"], built["market_id"]) == ("ranked_fallback", "101")
            assert built["reason"] == "total"
            continue
        assert [row["name"] for row in built["rows"]] == names[:6]
        assert built["places"][1]["total"] == pytest.approx(total)
        page = _page(markets["102"])
        assert built["places"][1]["total"] == pytest.approx(
            sum(chance for chance, _ in page.values())
        )


@pytest.mark.parametrize(
    ("name", "changes", "reason"),
    [
        # Another person for each place, as far as the lists say.
        ("Other", ({}, {}, {}), None),
        ("Ember Coast", ({}, {"artist": "Ada"}, {"artist": "Bo"}), None),
        ("Ember Coast", ({}, {"entity_id": 7}, {"entity_id": 8}), None),
        (
            "Ember Coast",
            ({}, {"artist": "Ada", "entity_id": 7}, {"artist": "Ada", "entity_id": 8}),
            None,
        ),
        # Two lists agree about Ada, who has 60 and 60. The first is about Bo.
        (
            "Ember Coast",
            ({"artist": "Bo"}, {"artist": "Ada"}, {"artist": "ada"}),
            "total",
        ),
        (
            "Ember Coast",
            ({"entity_id": 8}, {"entity_id": 7}, {"entity_id": 7}),
            "total",
        ),
        # One person, also when a list says less, or writes the name in another way.
        ("Ember Coast", ({}, {"artist": "Ada"}, {}), "total"),
        ("Ember Coast", ({}, {"entity_id": 7}, {"entity_id": 7}), "total"),
        ("Ember Coast", ({}, {}, {"name": " ember  COAST"}), "total"),
        (
            "Ember Coast",
            ({}, {"entity_id": 7}, {"entity_id": 7, "name": "The Ember Coast"}),
            "total",
        ),
    ],
)
def test_who_is_one_contender_outside_the_table(name, changes, reason):
    markets = _markets(LEFT_OUT, [*FIVE[:4], name])
    podium = _podium(_markets(LEFT_OUT, FIVE))
    for market, change in zip(markets.values(), changes, strict=True):
        market["outcomes"][4].update(change)
    assert _build(markets, podium).get("reason") == reason


@pytest.mark.parametrize("source", ["polymarket", "kalshi"])
@pytest.mark.parametrize(
    ("share", "changes", "most"),
    [
        # #1 and #2 are one by name, #2 and #3 by entity: 5, 50 and 50 is 105.
        (
            0.5,
            ({}, {"entity_id": 7}, {"entity_id": 7, "name": "The Ember Coast"}),
            None,
        ),
        # The same the other way round, and with the middle list as one end.
        (
            0.5,
            ({"name": "The Ember Coast", "entity_id": 7}, {"entity_id": 7}, {}),
            None,
        ),
        (
            0.5,
            ({"entity_id": 7}, {}, {"entity_id": 7, "name": "The Ember Coast"}),
            None,
        ),
        # Nothing joins #3 to the others.
        (
            0.5,
            ({}, {"entity_id": 7}, {"entity_id": 8, "name": "The Ember Coast"}),
            0.55,
        ),
        # 102 in all can be true.
        (
            0.485,
            ({}, {"entity_id": 7}, {"entity_id": 7, "name": "The Ember Coast"}),
            1.02,
        ),
    ],
)
def test_a_match_by_name_and_a_match_by_entity_carry_on(source, share, changes, most):
    lists = (LEFT_OUT[0], *[(*[(1 - share) / 4] * 4, share)] * 2)
    for backwards in (False, True):
        markets = _markets(lists, FIVE, source)
        for market, change in zip(markets.values(), changes, strict=True):
            market["outcomes"][4].update(change)
            if backwards:
                market["outcomes"].reverse()
        for order in permutations(markets):
            built = _build(markets, _podium({i: markets[i] for i in order}))
            if most is None:
                assert built["reason"] == "total"
            else:
                assert built["most_outside"] == pytest.approx(most)


@pytest.mark.parametrize("name", DEADLINES)
@pytest.mark.parametrize("where", ["market", "answer"])
def test_a_sent_table_ends_when_a_new_one_would(name, where):
    """The first close decides, whatever it is called and whoever has it."""
    closes = NOW + timedelta(minutes=15)
    for place in (1, 2, 3):
        markets = _markets(POSSIBLE, FIVE)
        podium = _podium(markets)
        if name == "resolution_date":  # one end for the whole table
            for market in markets.values():
                market[name] = closes
        else:
            row = markets[str(100 + place)]
            (row if where == "market" else row["outcomes"][4])[name] = closes
        until = datetime.fromisoformat(_build(markets, podium)["good_until"])
        assert until == closes
        just_before = until - timedelta(microseconds=1)
        assert _build(markets, podium, just_before)["kind"] == "rank_table"
        assert _build(markets, podium, until)["reason"] == "decided"


def _leg(markets, place=2, answer=1):
    return markets[str(100 + place)]["outcomes"][answer]


def _set(where, **values):
    where.update(values)


#: Each breaks one rule on a list that is fine without the break.
BROKEN = {
    "no #2 market": ("places", lambda m, p: m.pop("102")),
    "#1 and #3 only": (
        "places",
        lambda m, p: _set(p, columns=[1, 3], market_ids=["101", "103"]),
    ),
    "one market for two places": (
        "places",
        lambda m, p: _set(p, market_ids=["101", "102", "102"]),
    ),
    "several can take #3": (
        "places",
        lambda m, p: _set(m["103"], mutually_exclusive=False),
    ),
    "#3 of another week": (
        "period",
        lambda m, p: _set(m["103"], resolution_date=END + timedelta(days=7)),
    ),
    "one song": ("contenders", lambda m, p: _set(p, rows=p["rows"][:1])),
    "one song twice": (
        "contenders",
        lambda m, p: _set(p["rows"][1], name=" night  FERRY"),
    ),
    "a song without a #3 answer": (
        "chance",
        lambda m, p: p["rows"][2]["outcome_ids"].pop(),
    ),
    "an answer of another market": (
        "chance",
        lambda m, p: _set(p["rows"][2], outcome_ids=["1002", "1002", "3002"]),
    ),
    "an answer with no chance": (
        "chance",
        lambda m, p: _set(_leg(m), current_probability=None),
    ),
    "somebody outside the table with no chance": (
        "chance",
        lambda m, p: (p["rows"].pop(), _set(_leg(m, 2, 4), current_probability=None)),
    ),
    "nobody offers to buy it": (
        "chance",
        lambda m, p: (
            _set(m["102"], source="kalshi"),
            _set(_leg(m), current_yes_bid=0.0, current_yes_ask=0.4),
        ),
    ),
    "a reading of yesterday": (
        "stale",
        lambda m, p: _set(_leg(m), last_updated=NOW - timedelta(days=1)),
    ),
    "a reading with no time": ("stale", lambda m, p: _set(_leg(m), last_updated=None)),
    "a reading from the future": (
        "stale",
        lambda m, p: _set(_leg(m), last_updated=NOW + timedelta(minutes=1)),
    ),
    "an old reading outside the table": (
        "stale",
        lambda m, p: (
            p["rows"].pop(),
            _set(_leg(m, 2, 4), last_updated=NOW - timedelta(days=3)),
        ),
    ),
    "a place that is won": ("decided", lambda m, p: _set(_leg(m), is_winner=True)),
    "a market that is closed": (
        "decided",
        lambda m, p: _set(m["103"], status="closed"),
    ),
    "a chance of 100%": (
        "decided",
        lambda m, p: [
            _set(leg, current_probability=float(i == 1))
            for i, leg in enumerate(m["102"]["outcomes"])
        ],
    ),
    "the favorite is left out": ("favorite", lambda m, p: p["rows"].pop(0)),
    "one song that can't be everywhere": (
        "total",
        lambda m, p: [
            _set(leg, current_probability=0.8 if i == 0 else 0.05)
            for market in m.values()
            for i, leg in enumerate(market["outcomes"])
        ],
    ),
}


@pytest.mark.parametrize("name", BROKEN)
def test_a_broken_list_goes_back_to_the_first_place_card(name):
    markets = _markets()
    podium = _podium(markets)
    assert _build(markets, podium)["kind"] == "rank_table"
    reason, change = BROKEN[name]
    change(markets, podium)
    assert _build(markets, podium) == {
        "kind": "ranked_fallback",
        "market_id": "101",
        "reason": reason,
    }


def test_two_places_are_a_table_and_the_input_is_left_alone():
    markets = _markets()
    podium = _podium(markets)
    before = copy.deepcopy((markets, podium))
    built = _build(markets, podium)
    assert (markets, podium) == before
    two = {**podium, "columns": [1, 2], "market_ids": ["101", "102"]}
    two["rows"] = [{**r, "outcome_ids": r["outcome_ids"][:2]} for r in podium["rows"]]
    assert _build(markets, two)["places"] == built["places"][:2]
    assert mapper.build_rank_table({}, {}, WORDS, now=NOW)["market_id"] is None


def test_the_switch_is_off_until_it_is_set_to_one(monkeypatch):
    markets = _markets()
    podium = _podium(markets)

    def served():
        return mapper.rank_table_or_first_place(podium, markets, WORDS, now=NOW)

    off = {"kind": "ranked_fallback", "market_id": "101", "reason": "off"}
    assert served() == off
    for value in ("", "0", "true", "false"):
        monkeypatch.setenv("NEXT_PUBLIC_RANK_TABLE", value)
        assert served() == off
    monkeypatch.setenv("NEXT_PUBLIC_RANK_TABLE", "1")
    assert served() == _build(markets, podium)


def test_nothing_that_is_served_uses_it_yet():
    app = Path(mapper.__file__).parents[1]
    users = [
        path.name
        for path in app.rglob("*.py")
        if "rank_table_payload" in path.read_text(encoding="utf-8")
    ]
    assert users == []


def _cases() -> list[dict]:
    """Numbers on both sides of every rule, with what the server decides about them."""
    rng = random.Random(16554)
    cases = []
    while len(cases) < 240:
        size, width = rng.randint(2, 5), rng.randint(2, 3)
        prices = _random_prices(rng)
        rows = [
            [
                mapper._Chance(prices[place][i], int(prices[place][i] * 100 + 0.5))
                for place in range(width)
            ]
            for i in range(size)
        ]
        highest = [max(place) for place in zip(*rows, strict=True)]
        twist = len(cases) % 8
        spot = rng.randrange(width)
        top = highest[spot]
        if twist == 1:  # somebody outside the table leads
            highest[spot] = mapper._Chance(
                round(top[0] + rng.uniform(0.001, 0.3), 4), top[1] + 1
            )
        elif twist == 2:  # level, but the other page reads one higher
            highest[spot] = mapper._Chance(top[0], top[1] + 1)
        elif twist == 3:
            highest[spot] = mapper._Chance(0.0, 0)
        elif twist == 4:
            highest[spot] = rows[0][spot] = mapper._Chance(1.0, 100)
        elif twist == 5:  # exactly on the edge of 102, or just over it
            rest = sum(row[spot][0] for row in rows[1:])
            edge = mapper._Chance(round(1.02 - rest + rng.choice([0, 0.0001]), 6), 50)
            if not 0 < edge[0] < 1:
                continue
            rows[0][spot] = edge
            highest[spot] = max(row[spot] for row in rows)
        # Somebody who was left out, on the edge of 102 over all places, or just over it.
        outside = round(1.02 + rng.choice([0, 0.0001]), 6) if twist == 6 else 0.0
        # The same edge for everybody's chances of one place, more than the rows show.
        everybody = [0.0] * width
        if twist == 7:
            everybody[spot] = round(1.02 + rng.choice([0, 0.0001]), 6)
        try:
            mapper._check(rows, highest, outside, everybody)
            gap = None
        except mapper._Gap as found:
            gap = str(found)
        cases.append(
            {
                "rows": rows,
                "highest": highest,
                "outside": outside,
                "everybody": everybody,
                "gap": gap,
            }
        )
    return cases


def test_the_website_reads_the_same_cases():
    payload = _build(_markets())
    made = json.loads(json.dumps({"payload": payload, "cases": _cases()}))
    if os.getenv("REWRITE_RANK_CASES"):
        lines = ",\n".join(json.dumps(case) for case in made["cases"])
        CASES.write_text(
            f'{{"payload": {json.dumps(payload)},\n"cases": [\n{lines}\n]}}\n',
            encoding="utf-8",
        )
    assert json.loads(CASES.read_text(encoding="utf-8")) == made
    reasons = {case["gap"] for case in made["cases"]}
    assert reasons == {None, "chance", "decided", "favorite", "total"}
    for more in ("outside", "everybody"):
        gaps = {
            c["gap"]
            for c in made["cases"]
            if any([c[more]] if more == "outside" else c[more])
        }
        assert gaps == {None, "total"}
