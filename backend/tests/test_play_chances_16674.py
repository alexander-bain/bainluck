"""A player's own chance on a card, and of beating one other player (#16674).

What these hold down:

* A few guesses never make a big claim, and each past guess counts once. The page
  used to say 87% after five right in a row on one topic, and 19% after five wrong.
* The number is right on average, for made-up players whose true skill is known.
* No number under five guesses of a sort, and no topic or name under five on it.
* Nothing about a card's answer can reach a chance. Neither can the other player's
  guesses on the round being played, and the page learns nothing else about them.
* A Daily's chances read the same before it, after it and a week later.
* Signed out, one game at a time, only your own rows, and a failed read is an error.

Every name, card and number is made up.
"""

from __future__ import annotations

import dataclasses
import itertools
import json
import random
import re
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from fastapi import HTTPException, Request
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.dependencies.auth import get_current_user
from app.main import app
from app.models.models import (
    Base,
    Entity,
    FuturesMarket,
    GuessDailyEdition,
    GuessGroupEntry,
    GuessRodeoCard,
    GuessShowdownRound,
    GuessShowdownSeat,
    GuessUserAnswer,
    GuessUserGame,
    User,
)
from app.services import get_db
from app.services import play_chances_service as service
from app.utils import play_chances as chances

READ = "/api/radar/chances"
TODAY = date(2026, 3, 4)
NOON = datetime(2026, 3, 4, 20, tzinfo=UTC)
IDS = {"player": 801, "sender": 802, "other": 803}
CODE = "abcDEF123456"


# ── The numbers ─────────────────────────────────────────────────────────────


def tap(right, topic="Sports", kind="side", ids=()):
    return chances.past_guess(
        {"card_kind": kind, "topic": topic, "is_correct": right}, ids
    )


def slide(miss, topic="Sports", ids=()):
    return chances.past_guess(
        {"card_kind": "chance", "topic": topic, "abs_error": miss}, ids
    )


def taps(hits, total, topic="Sports", ids=()):
    return [tap(i < hits, topic, ids=ids) for i in range(total)]


def card(sort=chances.TWO, topic="Sports", *names):
    return chances.Card("c1", sort, (chances.topic_subject(topic), *names))


def chance(guesses, a_card=None):
    return chances.card_chance(a_card or card(), guesses)["player_hit_chance"]


def basis(guesses, a_card=None):
    return chances.card_chance(a_card or card(), guesses)["confidence_basis"]


def test_a_short_run_never_makes_a_big_claim():
    said = {
        (h, n): chance(taps(h, n))
        for h, n in ((5, 5), (0, 5), (3, 5), (10, 10), (0, 10))
    }
    assert said == {(5, 5): 70, (0, 5): 50, (3, 5): 62, (10, 10): 75, (0, 10): 41}


def test_more_right_answers_and_more_of_them_move_it_and_nothing_reaches_0_or_100():
    for total in range(chances.MIN_GUESSES, 61):
        row = [chance(taps(hits, total)) for hits in range(total + 1)]
        assert row == sorted(row), total
        assert chances.LOWEST <= row[0] and row[-1] <= chances.HIGHEST
        # Never further from the crowd than the player's own record is.
        crowd = 100 * chances.CROWD_RATE[chances.TWO]
        for hits, said in enumerate(row):
            own = 100 * hits / total
            assert min(own, crowd) - 0.5 <= said <= max(own, crowd) + 0.5, (hits, total)
    assert chance(taps(900, 1000)) == 89
    assert (chance(taps(0, 1000)), chance(taps(1000, 1000))) == (5, 95)


def test_each_past_guess_counts_once():
    """The same guesses cannot count for more because the card has more names on it."""
    somebody = chances.entity_subject(7, "Somebody")
    guesses = taps(9, 12, ids=(7,))
    plain, by_topic, by_name = (
        chances.Card("c1", chances.TWO, subjects)
        for subjects in (
            (),
            (chances.topic_subject("Sports"),),
            (chances.topic_subject("Sports"), somebody),
        )
    )
    assert (
        chance(guesses, plain) == chance(guesses, by_topic) == chance(guesses, by_name)
    )
    taps_only = [*guesses, *taps(3, 9, "Stars")]
    for a_card in (plain, by_topic, by_name):
        steps = chances.ladder(a_card, [*taps_only, slide(4)])
        counted = [id(guess) for _subject, mine in steps for guess in mine]
        assert sorted(counted) == sorted(map(id, taps_only))


def test_there_is_no_number_before_five_guesses_of_that_sort():
    four_taps = taps(4, 4)
    many_sliders = [slide(3)] * 40
    got = chances.card_chance(card(), [*four_taps, *many_sliders])
    assert got["player_hit_chance"] is None and got["label"] is None
    assert got["confidence_basis"] == {
        "level": "none",
        "topic": None,
        "guesses": 4,
        "text": None,
    }
    assert chance([*four_taps, tap(True), *many_sliders]) == 70


def test_a_topic_is_used_and_named_only_from_five_guesses_on_it():
    elsewhere = taps(6, 12, "Stars")
    few = basis([*elsewhere, *taps(4, 4)])
    assert (few["level"], few["topic"], few["guesses"]) == ("overall", None, 16)
    assert few["text"] == "Based on your past calls"
    # The four still count, only not as a topic.
    assert chance([*elsewhere, *taps(4, 4)]) > chance(elsewhere)
    enough = basis([*elsewhere, *taps(5, 5)])
    assert enough == {
        "level": "topic",
        "topic": "Sports",
        "guesses": 5,
        "text": "Based on your past Sports calls",
    }


def test_the_order_a_card_lists_its_names_in_changes_nothing():
    """Four names, every order, and guesses that are about one, two or none of them."""
    rng = random.Random(16745)
    names = [chances.entity_subject(i, f"Made-up name {i}") for i in (31, 7, 112, 40)]
    subjects = (chances.topic_subject("Sports"), *names)
    named = 0
    for _ in range(40):
        guesses = [
            make(
                rng.choice(("Sports", "Stars")),
                rng.sample((31, 7, 112, 40), rng.choice((0, 1, 1, 2))),
            )
            for _ in range(rng.randint(5, 50))
            for make in (
                lambda topic, ids: tap(rng.random() < 0.6, topic, ids=ids),
                lambda topic, ids: slide(rng.randint(0, 40), topic, ids),
            )
        ]
        for sort in (chances.TWO, chances.SLIDER):
            said = {
                json.dumps(
                    [
                        chances.card_chance(a_card, guesses),
                        chances.duel([a_card] * 10, guesses, SHARP),
                    ]
                )
                for order in itertools.permutations(subjects)
                for a_card in [chances.Card("c1", sort, order)]
            }
            assert len(said) == 1, said
            named += '"entity"' in said.pop()
    assert named > 40


def test_of_two_names_the_one_with_fewer_guesses_is_the_narrower():
    """Like a team and its league. The league's other guesses count one step wider."""
    team, league = (chances.entity_subject(i, n) for i, n in ((9, "Team"), (4, "Cup")))
    a_card = card(chances.TWO, "Sports", team, league)
    guesses = [*taps(5, 6, ids=(9, 4)), *taps(3, 14, ids=(4,)), *taps(6, 10)]
    steps = [
        (subject and subject.label, len(mine))
        for subject, mine in chances.ladder(a_card, guesses)
    ]
    assert steps == [(None, 0), ("Sports", 10), ("Cup", 14), ("Team", 6)]
    assert basis(guesses, a_card)["text"] == "Based on your past Team calls"
    # A name is narrower than the topic however many guesses it has.
    elsewhere = [*taps(8, 10, "Stars", ids=(9,)), *taps(2, 5)]
    assert basis(elsewhere, card(chances.TWO, "Sports", team))["topic"] == "Team"


def test_a_strong_topic_lifts_only_its_own_cards():
    guesses = [*taps(18, 20, "Sports"), *taps(6, 20, "Stars")]
    assert chance(guesses, card(topic="Sports")) == 68
    assert chance(guesses, card(topic="Stars")) == 53
    # A topic never played is told the player's own overall rate, not a topic's.
    unseen = chances.card_chance(card(topic="Space and tech"), guesses)
    assert unseen["confidence_basis"]["level"] == "overall"
    assert unseen["player_hit_chance"] == 61


def test_the_three_sorts_of_card_are_kept_apart():
    guesses = [*taps(20, 20), *[slide(40)] * 20]
    assert chance(guesses, card(chances.TWO)) > 75
    assert chance(guesses, card(chances.SLIDER)) < 25
    assert chance(guesses, card(chances.FOUR)) is None
    for kind, sort in chances.SORT_OF_KIND.items():
        assert sort in chances.CROWD_RATE and sort in chances.LABELS, kind
    # A card with two or more parts to set has no single "right", so it has no chance.
    for kind in ("duo", "count", "", None):
        assert tap(True, kind=kind) is None


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        ("Sports", "Sports"),
        ("Stars", "Stars"),
        # Showdown stores the first and prints the second (#15557).
        ("Screen and music", "Movies, TV and music"),
        ("", "Odd stuff"),
    ],
)
def test_a_topic_is_called_what_its_card_calls_it(stored, shown):
    said = chances.card_chance(card(topic=stored), taps(5, 5, stored))
    assert said["confidence_basis"]["topic"] == shown
    assert said["confidence_basis"]["text"] == f"Based on your past {shown} calls"


def test_a_slider_is_right_within_ten_and_says_so():
    assert [slide(miss).right for miss in (0, 10, 11)] == [True, True, False]
    assert slide(None) is None and slide(float("nan")) is None and slide(101) is None
    label = chances.card_chance(card(chances.SLIDER), [slide(4)] * 5)["label"]
    assert label == "Your chance of landing within 10"


@pytest.mark.parametrize("sort", [chances.TWO, chances.FOUR])
def test_the_number_is_right_on_average(sort):
    """4,000 made-up players, each with a true rate on each topic that nobody is told."""
    rng = random.Random(16674)
    crowd, k = chances.CROWD_RATE[sort], chances.CROWD_GUESSES
    kind = "side" if sort == chances.TWO else "four"
    topics = ("Sports", "Stars", "Odd stuff")

    def near(rate):
        rate = min(0.97, max(0.03, rate))
        return rng.betavariate(rate * k, (1 - rate) * k)

    said_and_true = []
    for _ in range(4000):
        overall = near(crowd)
        true = {topic: near(overall) for topic in topics}
        guesses = []
        for _ in range(rng.randint(5, 90)):
            topic = rng.choice(topics)
            guesses.append(tap(rng.random() < true[topic], topic, kind))
        topic = rng.choice(topics)
        said_and_true.append((chance(guesses, card(sort, topic)), 100 * true[topic]))
    said_and_true.sort()
    size = len(said_and_true) // 5
    for fifth in (said_and_true[i : i + size] for i in range(0, 5 * size, size)):
        said, true = (sum(pair[i] for pair in fifth) / size for i in (0, 1))
        assert abs(said - true) < 3, (sort, said, true)


# ── Two players ─────────────────────────────────────────────────────────────

SHARP = [slide(m) for m in (2, 3, 5, 6, 8, 4, 9, 3, 7, 5)]
WILD = [slide(m) for m in (22, 31, 40, 18, 27, 35, 29, 44, 33, 25)]
TEN = [card(chances.SLIDER, "Sports" if i % 2 else "Stars") for i in range(10)]


def test_two_players_chances_are_two_halves_of_one_number():
    best_first = (SHARP, SHARP + WILD, WILD)
    for mine, theirs in itertools.product(best_first, repeat=2):
        there = chances.chance_of_beating(TEN, mine, theirs)
        assert there + chances.chance_of_beating(TEN, theirs, mine) == pytest.approx(1)
    for better, worse in itertools.combinations(best_first, 2):
        assert chances.duel(TEN, better, worse) > 60
        assert (
            chances.duel(TEN, better, worse) + chances.duel(TEN, worse, better) == 100
        )
    assert {chances.duel(TEN, same, same) for same in best_first} == {50}


def test_the_chance_of_winning_is_what_playing_it_out_gives():
    """The Showdown's own rule, 40,000 times: most cards, then the smaller total miss."""
    rng = random.Random(7)
    mixed = SHARP[:5] + WILD[:5]
    for mine, theirs in ((SHARP, mixed), (mixed, WILD), (mixed, mixed)):
        draws = []
        for guesses in (mine, theirs):
            pools = [zip(*chances._misses(c, guesses), strict=True) for c in TEN]
            draws.append([rng.choices(*pool, k=40_000) for pool in pools])
        ahead = 0.0
        for rows in zip(*(zip(*side, strict=True) for side in draws), strict=True):
            a, b = rows
            cards = sum((y > x) - (y < x) for x, y in zip(a, b, strict=True))
            gap = cards or (sum(b) > sum(a)) - (sum(b) < sum(a))
            ahead += 1 if gap > 0 else 0.5 if gap == 0 else 0
        assert chances.chance_of_beating(TEN, mine, theirs) == pytest.approx(
            ahead / 40_000, abs=0.01
        )


def test_the_chance_of_winning_is_right_on_average():
    """Made-up pairs with habits nobody is told. Said 70% should win about 70% of them."""
    rng = random.Random(16674)

    def habits():
        """A person's own long run of misses, drawn around the crowd's."""
        left, misses, weights = 1.0, [], []
        while left > 1e-3:
            part = left * rng.betavariate(1, chances.CROWD_GUESSES)
            misses.append(
                min(
                    100,
                    max(0, round(rng.choice(chances.CROWD_MISSES) + rng.gauss(0, 2))),
                )
            )
            weights.append(part)
            left -= part
        return misses, weights

    bands: dict[int, list[tuple[float, float]]] = {}
    for _ in range(2500):
        pair = [habits(), habits()]
        past = [
            [slide(m) for m in rng.choices(*who, k=rng.randint(10, 60))] for who in pair
        ]
        said = chances.chance_of_beating(TEN, *past)
        a, b = (rng.choices(*who, k=10) for who in pair)
        gap = sum((y > x) - (y < x) for x, y in zip(a, b, strict=True)) or sum(b) - sum(
            a
        )
        won = 1.0 if gap > 0 else 0.5 if gap == 0 else 0.0
        if said < 0.5:
            said, won = 1 - said, 1 - won
        bands.setdefault(int(said * 10), []).append((said, won))
    for band in (5, 6, 7):
        said, won = (sum(p[i] for p in bands[band]) / len(bands[band]) for i in (0, 1))
        assert abs(said - won) < 0.05, (band, said, won)


def test_two_players_are_compared_only_when_both_have_ten_sliders():
    assert chances.duel(TEN, SHARP, WILD[:9]) is None
    assert chances.duel(TEN, SHARP[:9], WILD) is None
    assert chances.duel(TEN, SHARP, [*WILD[:9], *taps(9, 30)]) is None
    assert chances.duel([], SHARP, WILD) is None
    assert chances.duel([card(chances.TWO)], SHARP, WILD) is None


def test_a_card_has_nowhere_to_keep_its_answer():
    """If this fails, somebody is about to let a chance hint at the answer."""
    assert {f.name for f in dataclasses.fields(chances.Card)} == {
        "card_id",
        "sort",
        "subjects",
    }


# ── The address ─────────────────────────────────────────────────────────────


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_element, _compiler, **_kw):
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_as_text(_element, _compiler, **_kw):
    return "TEXT"


class Session:
    """The parts of an ``AsyncSession`` the reads use, over the shared database."""

    def __init__(self, world):
        self._world, self._s = world, world.sessions()

    async def execute(self, statement, *args, **kw):
        if self._world.broken:
            raise ConnectionError("connection reset")
        self._world.statements.append(statement)
        return self._s.execute(statement, *args, **kw)


class World:
    def __init__(self):
        engine = create_engine(
            "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
        )
        tables = (
            User,
            GuessGroupEntry,
            GuessUserGame,
            GuessUserAnswer,
            GuessRodeoCard,
            GuessDailyEdition,
            GuessShowdownRound,
            GuessShowdownSeat,
            FuturesMarket,
            Entity,
        )
        Base.metadata.create_all(engine, tables=[t.__table__ for t in tables])
        self.sessions = sessionmaker(engine, expire_on_commit=False)
        self.numbers = itertools.count(1)
        self.statements, self.broken = [], False
        self.add(
            *(
                User(
                    id=i,
                    firebase_uid=f"fb-{who}",
                    email=f"{who}@example.com",
                    display_name=who,
                )
                for who, i in IDS.items()
            )
        )

    def add(self, *rows):
        with self.sessions() as s:
            s.add_all(rows)
            s.commit()

    def game(self, who, answers, *, kind="rodeo", day=TODAY, at=NOON, saved_as=None):
        """One finished game: (kind of card, topic, right, miss) or a ready row each."""
        number = next(self.numbers)
        self.add(
            GuessUserGame(
                id=number,
                user_id=IDS[who],
                game_kind=kind,
                day_pt=day,
                cards_count=len(answers),
                client_game_id=saved_as or f"g-{number}",
                score=0,
                step_times=[],
                meta_json={},
            )
        )
        self.add(
            *(
                GuessUserAnswer(
                    id=next(self.numbers),
                    game_id=number,
                    user_id=IDS[who],
                    game_kind=kind,
                    day_pt=day,
                    card_index=i,
                    card_id=row.get("card_id", f"x{i}"),
                    card_kind=row["kind"],
                    market_id=None,
                    topic=row.get("topic", "Sports"),
                    categories_snapshot=[],
                    guess_value=50,
                    answer_value=50,
                    abs_error=row.get("miss"),
                    is_correct=row.get("right"),
                    answered_at=at + timedelta(seconds=i),
                )
                for i, row in enumerate(answers)
            )
        )
        return number

    def daily(self, day=TODAY, *, answer=70, markets=None):
        cards = [
            {"id": "e1", "kind": "side", "topic": "Sports", "answer": answer},
            {
                "id": "e2",
                "kind": "versus",
                "topic": "Stars",
                "options": [{"percent": answer}, {"percent": 100 - answer}],
            },
            {"id": "m1", "kind": "four", "topic": "Sports", "answer": answer},
            {"id": "h1", "kind": "chance", "topic": "Odd stuff", "answer": answer},
            {
                "id": "h2",
                "kind": "duo",
                "topic": "Sports",
                "parts": [{"answer": answer}, {"answer": answer}],
            },
        ]
        self.add(
            GuessDailyEdition(
                day_pt=day,
                edition_code=day.strftime("%y%m%d"),
                frozen_at=NOON,
                pack_json={"id": day.isoformat(), "cards": cards},
                source_snapshot=[
                    {"card_id": c, "market_id": m}
                    for c, found in (markets or {}).items()
                    for m in (found if isinstance(found, list) else [found])
                ],
            )
        )

    def turn_round(self, card_id, day=TODAY):
        """The same card with its options the other way round, and their markets too."""
        with self.sessions() as s:
            edition = s.query(GuessDailyEdition).filter_by(day_pt=day).one()
            pack = json.loads(json.dumps(edition.pack_json))
            for a_card in pack["cards"]:
                if a_card["id"] == card_id:
                    a_card["options"].reverse()
            edition.pack_json = pack
            edition.source_snapshot = edition.source_snapshot[::-1]
            s.commit()

    def round(self, *, seats=1, answer=40, code=CODE, days_left=5, hidden=False):
        self.add(
            *(
                GuessRodeoCard(
                    id=500 + i,
                    prompt=f"Made-up card {i}",
                    topic="Sports",
                    formula={},
                    market_id=9000 + i,
                    tags={},
                    card_key=f"{code}-{i}",
                )
                for i in range(10)
            )
        )
        cards = [
            {
                "id": f"srv-{500 + i}",
                "card_id": 500 + i,
                "prompt": f"Made-up card {i}",
                "sub": "",
                "topic": "Sports",
                "answer": answer,
            }
            for i in range(10)
        ]
        self.add(
            GuessShowdownRound(
                id=1,
                round_code=code,
                cards_json=cards,
                luck_guesses=[50] * 10,
                created_at=NOON,
                expires_at=datetime.now(UTC) + timedelta(days=days_left),
            )
        )
        self.add(
            *(
                GuessShowdownSeat(
                    round_id=1,
                    seat_number=n + 1,
                    nickname=f"Seat {n + 1}",
                    guesses_json=[40] * 10,
                    token_hash=f"{n}" * 64,
                    submitted_at=NOON,
                    hidden_at=NOON if hidden else None,
                )
                for n in range(seats)
            )
        )

    def link(self, market, *names):
        for number, name in names:
            with self.sessions() as s:
                if s.get(Entity, number) is None:
                    s.add(Entity(id=number, kind="team", canonical_name=name))
                    s.commit()
        self.add(
            FuturesMarket(
                id=market,
                source="kalshi",
                external_id=f"m{market}",
                name=f"Market {market}",
                market_metadata={
                    "cu_entity_links": {"title": [n for n, _ in names], "options": []}
                },
            )
        )


def session_of(world):
    async def session():
        yield Session(world)

    return session


@pytest.fixture
def world(monkeypatch):
    made = World()
    monkeypatch.setattr(service, "today_pt", lambda: TODAY)

    def signed_in(request: Request):
        who = request.headers.get("x-test-user")
        if who:
            return User(id=IDS[who], email=f"{who}@example.com", access_level="reader")
        raise HTTPException(401, "Authentication required")

    app.dependency_overrides[get_db] = session_of(made)
    app.dependency_overrides[get_current_user] = signed_in
    yield made
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_current_user, None)


async def ask(who="player", **params):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(
            READ, params=params, headers={"x-test-user": who} if who else {}
        )


def rows(kind, hits, total, topic="Sports", **more):
    return [
        {"kind": kind, "topic": topic, "right": i < hits, **more} for i in range(total)
    ]


def sliders(misses, topic="Sports", ids=None):
    return [
        {
            "kind": "chance",
            "topic": topic,
            "miss": m,
            "right": m <= 10,
            **({"card_id": ids[i]} if ids else {}),
        }
        for i, m in enumerate(misses)
    ]


GOOD, FAIR, POOR = [3, 5, 8, 4, 9] * 3, [4, 11, 16, 23, 9] * 3, [28, 35, 22, 41, 30] * 3


async def test_a_daily_gives_each_card_its_own_chance_in_order(world):
    world.daily()
    world.game(
        "player",
        [
            *rows("side", 9, 12),
            *rows("side", 2, 6, "Stars"),
            *rows("four", 1, 3),
            *sliders([4, 8, 20, 31, 12]),
        ],
    )
    got = await ask(day=TODAY.isoformat())
    assert got.status_code == 200 and got.headers["cache-control"] == "no-store"
    body = got.json()
    assert set(body) == {
        "schema_version",
        "cards",
        "win_probability_vs_opponent",
        "win_basis",
    }
    assert body["win_probability_vs_opponent"] is None and body["win_basis"] is None
    assert [
        (c["card_id"], c["player_hit_chance"], c["confidence_basis"]["text"])
        for c in body["cards"]
    ] == [
        ("e1", 63, "Based on your past Sports calls"),
        ("e2", 59, "Based on your past Stars calls"),
        ("m1", None, None),
        ("h1", 32, "Based on your past calls"),
        ("h2", None, None),
    ]


@pytest.mark.parametrize("played", [False, True])
async def test_somebody_new_gets_the_same_shape_with_no_numbers(world, played):
    world.daily()
    if played:
        world.game("player", rows("side", 3, 4))
    body = (await ask(day=TODAY.isoformat())).json()
    assert [c["player_hit_chance"] for c in body["cards"]] == [None] * 5
    assert {c["confidence_basis"]["level"] for c in body["cards"]} == {"none"}


async def test_it_needs_a_sign_in_and_reads_only_your_own_guesses(world):
    world.daily()
    world.game("other", rows("side", 30, 30))
    assert (await ask(who=None, day=TODAY.isoformat())).status_code == 401
    assert (await ask(day=TODAY.isoformat())).json()["cards"][0][
        "player_hit_chance"
    ] is None
    assert (await ask("other", day=TODAY.isoformat())).json()["cards"][0][
        "player_hit_chance"
    ] == 85


async def test_a_dailys_chances_do_not_move_once_it_is_played(world):
    world.daily()
    world.game("player", rows("side", 7, 10), at=NOON - timedelta(days=2))
    before = (await ask(day=TODAY.isoformat())).json()
    world.game("player", rows("side", 0, 5), kind="daily", at=NOON)
    world.game("player", rows("side", 0, 20), at=NOON + timedelta(days=3))
    assert (await ask(day=TODAY.isoformat())).json() == before
    # The next Daily does see them.
    world.daily(TODAY - timedelta(days=1))
    after = (await ask(day=(TODAY - timedelta(days=1)).isoformat())).json()
    assert (
        after["cards"][0]["player_hit_chance"] < before["cards"][0]["player_hit_chance"]
    )


async def test_a_daily_still_to_come_or_never_made_is_not_there(world):
    world.daily(TODAY + timedelta(days=1))
    for day in (TODAY + timedelta(days=1), TODAY - timedelta(days=9)):
        got = await ask(day=day.isoformat())
        assert got.status_code == 404 and got.headers["cache-control"] == "no-store"
        assert "topic" not in got.text


async def test_the_answers_cannot_move_a_chance(world):
    """Same cards, every answer changed: every byte of what is sent is the same."""
    history = [*rows("side", 9, 12), *rows("four", 4, 9), *sliders(FAIR)]
    seen = []
    for answer in (3, 50, 97):
        fresh = World()
        fresh.daily(answer=answer)
        fresh.round(answer=answer)
        fresh.game("player", history)
        fresh.game("sender", sliders(GOOD), at=NOON - timedelta(days=1))
        fresh.game(
            "sender",
            sliders([0] * 10),
            kind="showdown",
            saved_as=f"web-showdown-{CODE}",
        )

        app.dependency_overrides[get_db] = session_of(fresh)
        seen.append(
            [
                (await ask(day=TODAY.isoformat())).text,
                (await ask(showdown=CODE)).text,
                (await ask(cards="srv-500,srv-501")).text,
            ]
        )
    assert seen[0] == seen[1] == seen[2]
    assert (
        "player_hit_chance" in seen[0][0] and "null" not in seen[0][2].split("win_")[0]
    )


async def test_cards_the_page_dealt_are_looked_up_by_number(world):
    world.round()
    world.game("player", sliders(GOOD))
    body = (await ask(cards="srv-503, srv-500,starter-7,srv-999999")).json()
    assert [(c["card_id"], c["player_hit_chance"]) for c in body["cards"]] == [
        ("srv-503", 60),
        ("srv-500", 60),
        ("starter-7", None),
        ("srv-999999", None),
    ]
    assert body["cards"][0]["label"] == "Your chance of landing within 10"


async def test_one_game_is_asked_about_at_a_time(world):
    world.daily()
    for params in (
        {},
        {"day": TODAY.isoformat(), "cards": "srv-1"},
        {"cards": " , "},
        {"cards": ",".join(f"srv-{i}" for i in range(service.MAX_CARDS + 1))},
        {"day": "soon"},
    ):
        assert (await ask(**params)).status_code == 422, params


async def test_a_failed_read_is_an_error_and_never_an_empty_one(world):
    world.daily()
    world.round()
    world.broken = True
    for params in (
        {"day": TODAY.isoformat()},
        {"showdown": CODE},
        {"cards": "srv-500"},
    ):
        got = await ask(**params)
        assert got.status_code == 503 and got.headers["cache-control"] == "no-store"


async def test_it_only_reads(world):
    world.daily(markets={"e1": 71})
    world.round()
    world.link(71, (7, "Made-up Team"))
    world.game("player", [*sliders(GOOD), *rows("side", 5, 9)])
    world.game("sender", sliders(FAIR))
    world.game(
        "sender", sliders([9] * 10), kind="showdown", saved_as=f"web-showdown-{CODE}"
    )
    for params in (
        {"day": TODAY.isoformat()},
        {"showdown": CODE},
        {"cards": "srv-500"},
    ):
        assert (await ask(**params)).status_code == 200
    assert world.statements and all(s.is_select for s in world.statements)


# ── A Showdown somebody sent ────────────────────────────────────────────────


def sent(world, theirs=GOOD, mine=FAIR, this_round=None, **more):
    world.round(**more)
    world.game("player", sliders(mine), at=NOON - timedelta(days=4))
    if theirs is not None:
        world.game("sender", sliders(theirs), at=NOON - timedelta(days=3))
    world.game(
        "sender",
        sliders(this_round or [15] * 10),
        kind="showdown",
        saved_as=f"web-showdown-{CODE}",
    )


async def test_a_showdown_says_how_likely_you_are_to_beat_whoever_sent_it(world):
    sent(world, theirs=GOOD, mine=FAIR)
    body = (await ask(showdown=CODE)).json()
    assert len(body["cards"]) == 10
    assert body["win_probability_vs_opponent"] == 19
    assert body["win_basis"] == "Based on how close you have both guessed before"
    # The page learns one number about them. Not who, not how many, not how good.
    assert not re.search(r"sender|802|fb-", json.dumps(body))
    assert {c["confidence_basis"]["guesses"] for c in body["cards"]} == {len(FAIR)}


@pytest.mark.parametrize("theirs, expected", [(GOOD, 19), (FAIR, 50), (POOR, 94)])
async def test_the_better_their_past_guesses_the_lower_your_chance(
    world, theirs, expected
):
    sent(world, theirs=theirs, mine=FAIR)
    assert (await ask(showdown=CODE)).json()["win_probability_vs_opponent"] == expected


async def test_how_they_did_on_this_round_does_not_show(world):
    """Ten perfect guesses on these very cards, or ten awful ones: one and the same."""
    sent(world, this_round=[0] * 10)
    perfect = (await ask(showdown=CODE)).text
    with world.sessions() as s:
        for answer in s.query(GuessUserAnswer).filter_by(game_kind="showdown"):
            answer.abs_error, answer.is_correct = 60, False
        s.commit()
    assert (await ask(showdown=CODE)).text == perfect


@pytest.mark.parametrize(
    "change, why",
    [
        ({"seats": 0}, "nobody has played it yet"),
        ({"seats": 2}, "two people have"),
        ({"hidden": True}, "their seat was hidden"),
        ({"theirs": None}, "they have played no other sliders"),
        ({"theirs": GOOD[:9]}, "they have played nine"),
        ({"mine": FAIR[:9]}, "you have played nine"),
    ],
)
async def test_there_is_no_chance_of_winning_when(world, change, why):
    sent(world, **change)
    got = await ask(showdown=CODE)
    assert got.status_code == 200, why
    assert got.json()["win_probability_vs_opponent"] is None, why
    assert got.json()["win_basis"] is None and len(got.json()["cards"]) == 10


async def test_a_signed_out_sender_and_your_own_round_have_no_chance_of_winning(world):
    world.round()
    world.game("player", sliders(FAIR))
    assert (await ask(showdown=CODE)).json()["win_probability_vs_opponent"] is None
    world.game(
        "player", sliders([5] * 10), kind="showdown", saved_as=f"web-showdown-{CODE}"
    )
    assert (await ask(showdown=CODE)).json()["win_probability_vs_opponent"] is None


async def test_a_round_that_is_over_or_never_was_is_not_there(world):
    world.round(days_left=-1)
    assert (await ask(showdown=CODE)).status_code == 404
    assert (await ask(showdown="nosuchround1")).status_code == 404


# ── Who a card is about ─────────────────────────────────────────────────────


async def test_a_linked_market_sharpens_the_same_answer(world):
    """The day the links land the number and the words sharpen. The shape does not move."""
    world.daily(markets={"e1": 71})
    for back in range(1, 7):
        day = TODAY - timedelta(days=back)
        world.daily(day, markets={"e1": 71 + back})
        world.game(
            "player",
            [
                {"kind": "side", "topic": "Sports", "right": True, "card_id": "e1"},
                *rows("side", 0, 2),
            ],
            kind="daily",
            day=day,
            at=NOON - timedelta(days=back),
        )
    unlinked = (await ask(day=TODAY.isoformat())).json()
    for market in range(71, 78):
        world.link(market, (7, "Made-up Team"))
    linked = (await ask(day=TODAY.isoformat())).json()

    was, now = unlinked["cards"][0], linked["cards"][0]
    assert was["confidence_basis"]["text"] == "Based on your past Sports calls"
    assert now["confidence_basis"] == {
        "level": "entity",
        "topic": "Made-up Team",
        "guesses": 6,
        "text": "Based on your past Made-up Team calls",
    }
    assert (was["player_hit_chance"], now["player_hit_chance"]) == (48, 53)
    assert list(was) == list(now) and list(was["confidence_basis"]) == list(
        now["confidence_basis"]
    )
    assert linked["cards"][1:] == unlinked["cards"][1:]


@pytest.mark.parametrize("calls", [(6, 6), (12, 12), (6, 12), (12, 6), (3, 12)])
async def test_two_names_the_other_way_round_get_the_same_answer(world, calls):
    """Two options, each about somebody, with their markets. Then the options swapped."""
    world.round()
    world.daily(markets={"e2": [71, 72]})
    for market, bank_market, who in (
        (71, 9000, (7, "Made-up Team")),
        (72, 9001, (8, "Other Team")),
    ):
        world.link(market, who)
        world.link(bank_market, who)
    world.game(
        "player",
        [
            *rows("side", calls[0] - 1, calls[0], "Stars", card_id="srv-500"),
            *rows("side", 1, calls[1], "Stars", card_id="srv-501"),
            *rows("side", 4, 9, "Stars"),
        ],
    )
    one_way = (await ask(day=TODAY.isoformat())).json()
    assert one_way["cards"][1]["confidence_basis"]["level"] == "entity"
    world.turn_round("e2")
    assert (await ask(day=TODAY.isoformat())).json() == one_way


async def test_nobody_is_looked_up_when_the_cards_name_nobody(world):
    world.daily()
    world.round()
    earlier = TODAY - timedelta(days=1)
    world.game("player", rows("side", 9, 12), kind="daily", day=earlier)
    world.game("player", sliders(GOOD, ids=[f"srv-{500 + i % 10}" for i in range(15)]))
    await ask(day=TODAY.isoformat())
    asked = [str(s) for s in world.statements]
    assert len(asked) == 2 and not any("futures_markets" in s for s in asked)


async def test_a_name_with_too_few_guesses_stays_a_topic(world):
    world.round()
    for i in range(10):
        world.link(9000 + i, (7, "Made-up Team"))
    world.game("player", sliders([4] * 4, ids=[f"srv-{500 + i}" for i in range(4)]))
    world.game("player", sliders([25] * 8))
    got = (await ask(cards="srv-505")).json()["cards"][0]
    assert got["confidence_basis"]["level"] == "topic"
    world.game("player", sliders([4], ids=["srv-504"]))
    got = (await ask(cards="srv-505")).json()["cards"][0]
    assert got["confidence_basis"]["text"] == "Based on your past Made-up Team calls"
