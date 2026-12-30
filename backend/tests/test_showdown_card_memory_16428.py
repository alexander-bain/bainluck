"""A Showdown stops dealing cards its players have just seen (#16428).

Rules first (pure), then the routes end to end on SQLite with a fake Redis.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import random

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.models.models import Base, GuessShowdownRound, GuessShowdownSeat
from app.routes import guess as guess_routes
from app.routes import guess_showdown as showdown_routes
from app.services.database import get_db, get_db_rw
from app.utils.guess_rodeo_rules import RODEO_MAX_PER_TOPIC, RODEO_TOPICS
from app.utils.showdown_card_memory import (
    cards_since_seen,
    clean_card_ids,
    split_by_memory,
)

TOPICS = ["Sports", "Screen and music", "Space and tech", "World and money"]


def _bank(count: int) -> list[dict]:
    return [
        {
            "id": f"srv-{i}",
            "card_id": i,
            "market_id": 1000 + i,
            "outcome_id": 2000 + i,
            "topic": TOPICS[i % 4],
            "cluster": f"market:{1000 + i}",
            "prompt": f"Made up card {i} happens.",
            "sub": f"Made up context {i}.",
            "answer": 20 + (i * 7) % 60,
            "source": "polymarket",
            "tags": {},
            "version": 1,
        }
        for i in range(1, count + 1)
    ]


# --- what a client may send ---------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "1,2",
        7,
        {},
        {"1": 2},
        [],
        [None, "3", 4.0, True, False, 0, -1, 2**31, [5]],
    ],
)
def test_an_unreadable_list_is_no_list(raw):
    assert clean_card_ids(raw) == []


def test_ids_keep_their_latest_place_and_appear_once():
    assert clean_card_ids([5, 1, 2, 5, "x", 3]) == [1, 2, 5, 3]


def test_a_long_list_keeps_its_most_recent_end():
    assert clean_card_ids(list(range(1, 1001)), limit=3) == [998, 999, 1000]
    assert clean_card_ids(list(range(1, 1001)))[0] == 701


# --- who saw what, how long ago -----------------------------------------------


def test_a_card_is_as_fresh_as_it_is_to_whoever_saw_it_last():
    assert cards_since_seen([[1, 2, 3], [3, 1]]) == {3: 0, 2: 1, 1: 0}


def test_swapping_the_players_changes_nothing():
    rng = random.Random(16428)
    for _ in range(200):
        histories = [rng.sample(range(1, 41), rng.randint(0, 40)) for _ in range(3)]
        splits = {
            json.dumps(
                [
                    [c["card_id"] for c in part]
                    for part in split_by_memory(_bank(40), order, need=10)
                ]
            )
            for order in itertools.permutations(histories)
        }
        assert len(splits) == 1


def test_repeats_are_offered_only_when_new_cards_run_out():
    new, repeats = split_by_memory(_bank(30), [list(range(1, 21))], need=10)
    assert [c["card_id"] for c in new] == list(range(21, 31))
    assert repeats == []


def test_repeats_come_from_the_longest_ago():
    # 24 cards: 1-10 two rounds ago, 11-20 last round, 21-24 never.
    new, repeats = split_by_memory(_bank(24), [list(range(1, 21))], need=10)
    assert {c["card_id"] for c in new} == {21, 22, 23, 24}
    assert {c["card_id"] for c in repeats} == set(range(1, 11))


def test_older_repeats_come_first_when_two_rounds_are_needed():
    new, repeats = split_by_memory(_bank(14), [list(range(1, 15))], need=10)
    assert new == []
    # 14 seen: 5-14 are the last ten, 1-4 are older and lead.
    assert {c["card_id"] for c in repeats[:4]} == {1, 2, 3, 4}
    assert len(repeats) == 14


def test_a_whole_round_of_repeats_is_the_oldest_round_only():
    new, repeats = split_by_memory(_bank(30), [list(range(1, 31))], need=10)
    assert new == []
    assert {c["card_id"] for c in repeats} == set(range(1, 11))


def test_random_histories_never_offer_a_recent_card_over_an_older_one():
    rng = random.Random(1)
    for _ in range(500):
        bank = _bank(rng.randint(10, 60))
        histories = [
            rng.sample(range(1, 61), rng.randint(0, 60))
            for _ in range(rng.randint(0, 4))
        ]
        new, repeats = split_by_memory(bank, histories, need=10)
        since = cards_since_seen(histories)
        assert all(c["card_id"] not in since for c in new)
        assert len(new) + len(repeats) >= 10
        offered = {c["card_id"] for c in new + repeats}
        held_back = [since[c["card_id"]] for c in bank if c["card_id"] not in offered]
        if repeats and held_back:
            assert max(held_back) < min(since[c["card_id"]] for c in repeats)


# --- the routes ---------------------------------------------------------------


class _Session:
    def __init__(self, sync_session):
        self._s = sync_session
        self.bind = sync_session.bind

    def add(self, obj):
        self._s.add(obj)

    async def execute(self, *a, **k):
        return self._s.execute(*a, **k)

    async def scalar(self, *a, **k):
        return self._s.scalar(*a, **k)

    async def scalars(self, *a, **k):
        return self._s.scalars(*a, **k)

    async def commit(self):
        self._s.commit()

    async def rollback(self):
        self._s.rollback()


class _Redis:
    """Counts, and the per-round hash. ``hash_fails`` breaks only the hash."""

    def __init__(self, hash_fails: bool = False):
        self.counts: dict[str, int] = {}
        self.hashes: dict[str, dict[str, bytes]] = {}
        self.ttls: dict[str, int] = {}
        self.hash_fails = hash_fails

    async def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key, ttl):
        self.ttls[key] = ttl
        return True

    async def hset(self, key, field, value):
        if self.hash_fails:
            raise RuntimeError("redis down")
        self.hashes.setdefault(key, {})[str(field)] = value.encode()
        return 1

    async def hvals(self, key):
        if self.hash_fails:
            raise RuntimeError("redis down")
        return list(self.hashes.get(key, {}).values())


class _World:
    def __init__(self, client, db, redis, bank):
        self.client, self.db, self.redis, self.bank = client, db, redis, bank
        self._seat = 0

    async def create(self, **body) -> str:
        res = await self.client.post("/api/guess/showdown/rounds", json=body)
        assert res.status_code == 201, res.text
        return res.json()["round_code"]

    async def play(self, code: str, **body) -> str:
        self._seat += 1
        token = f"seat-token-{self._seat:04d}-padding"
        res = await self.client.post(
            f"/api/guess/showdown/rounds/{code}/entries",
            json={
                "nickname": f"P{self._seat}",
                "guesses": [50] * 10,
                "seat_token": token,
                **body,
            },
        )
        assert res.status_code == 200, res.text
        return token

    async def rematch(self, code: str, token: str, **kwargs) -> str:
        res = await self.client.post(
            f"/api/guess/showdown/rounds/{code}/rematch",
            headers={"X-Showdown-Seat-Token": token},
            **kwargs,
        )
        assert res.status_code == 201, res.text
        return res.json()["round_code"]

    def cards(self, code: str) -> list[int]:
        row = self.db.scalar(
            select(GuessShowdownRound).where(GuessShowdownRound.round_code == code)
        )
        ids = [int(c["card_id"]) for c in row.cards_json]
        assert len(ids) == len(set(ids)) == 10
        return ids


@pytest.fixture
def world(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine, tables=[GuessShowdownRound.__table__, GuessShowdownSeat.__table__]
    )
    sync = sessionmaker(bind=engine, autoflush=False)()
    session, redis, bank = _Session(sync), _Redis(), _bank(40)

    async def _db():
        yield session

    async def _load(db, **_):
        return {"cards": bank}

    monkeypatch.setattr(guess_routes, "_get_async_rl_redis", lambda: redis)
    monkeypatch.setattr(showdown_routes, "load_served_rodeo_cards", _load)
    monkeypatch.setattr(
        showdown_routes, "_enforce_showdown_windows", lambda *a, **k: asyncio.sleep(0)
    )
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_db_rw] = _db
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )
    try:
        yield _World(client, sync, redis, bank)
    finally:
        app.dependency_overrides.clear()
        sync.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_a_new_round_avoids_what_the_device_has_shown(world):
    for _ in range(8):
        code = await world.create(seen_card_ids=list(range(1, 31)))
        assert set(world.cards(code)) == set(range(31, 41))


@pytest.mark.asyncio
async def test_four_rounds_in_a_chain_never_repeat_a_card(world):
    # Forty cards, four rounds of ten: every card once. No client sends a list,
    # as on an iPhone today.
    code = await world.create()
    dealt = world.cards(code)
    for _ in range(3):
        token = await world.play(code)
        code = await world.rematch(code, token)
        dealt += world.cards(code)
    assert sorted(dealt) == list(range(1, 41))


@pytest.mark.asyncio
async def test_rematches_deal_the_whole_bank_before_any_card_twice(world, monkeypatch):
    # The bank holds up to 50 cards in each of its four topics. The routes asked
    # for 120, so the least traded of them were never dealt to anyone (#15481).
    bank = _bank(RODEO_MAX_PER_TOPIC * len(RODEO_TOPICS))

    async def _load(db, *, limit, **_):
        return {"cards": bank[:limit]}

    monkeypatch.setattr(showdown_routes, "load_served_rodeo_cards", _load)
    code = await world.create()
    dealt = world.cards(code)
    for _ in range(len(bank) // 10 - 1):
        token = await world.play(code)
        code = await world.rematch(code, token)
        dealt += world.cards(code)
    assert sorted(dealt) == list(range(1, len(bank) + 1))


@pytest.mark.asyncio
async def test_the_fifth_round_goes_back_to_the_first(world):
    code = await world.create()
    rounds = [world.cards(code)]
    for _ in range(4):
        token = await world.play(code)
        code = await world.rematch(code, token)
        rounds.append(world.cards(code))
    assert set(rounds[4]) == set(rounds[0])


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["the host", "the friend"])
async def test_a_rematch_avoids_what_either_player_has_seen(world, who):
    code = await world.create()
    first = world.cards(code)
    others = [i for i in range(1, 41) if i not in first]
    host_saw, friend_saw, new_to_both = others[:10], others[10:20], others[20:]
    host = await world.play(code, seen_card_ids=host_saw + first)
    friend = await world.play(code, seen_card_ids=friend_saw + first)
    token, own = (host, host_saw) if who == "the host" else (friend, friend_saw)
    nxt = await world.rematch(code, token, json={"seen_card_ids": own + first})
    assert set(world.cards(nxt)) == set(new_to_both)


@pytest.mark.asyncio
async def test_a_rematch_uses_what_the_starter_saw_since_playing(world):
    code = await world.create()
    first = world.cards(code)
    others = [i for i in range(1, 41) if i not in first]
    host = await world.play(code, seen_card_ids=first)
    nxt = await world.rematch(code, host, json={"seen_card_ids": first + others[:20]})
    assert set(world.cards(nxt)) == set(others[20:])


@pytest.mark.asyncio
async def test_a_device_that_saw_everything_still_gets_ten_cards(world):
    code = await world.create(seen_card_ids=list(range(1, 41)))
    assert set(world.cards(code)) == set(range(1, 11))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "junk", [None, "all", {"a": 1}, ["srv-1", None, -4, 1.5, True]]
)
async def test_a_bad_list_never_costs_the_round(world, junk):
    code = await world.create(seen_card_ids=junk)
    token = await world.play(code, seen_card_ids=junk)
    await world.rematch(code, token, json={"seen_card_ids": junk})
    assert world.redis.hashes == {}


@pytest.mark.asyncio
async def test_a_rematch_with_no_body_still_works(world):
    code = await world.create()
    token = await world.play(code)
    nxt = await world.rematch(code, token)
    assert not set(world.cards(nxt)) & set(world.cards(code))


@pytest.mark.asyncio
async def test_without_redis_the_chain_and_the_starter_still_count(world):
    world.redis.hash_fails = True
    code = await world.create()
    first = world.cards(code)
    others = [i for i in range(1, 41) if i not in first]
    host = await world.play(code, seen_card_ids=others[:10])
    nxt = await world.rematch(code, host, json={"seen_card_ids": others[:10]})
    assert set(world.cards(nxt)) <= set(others[10:])


@pytest.mark.asyncio
async def test_a_damaged_stored_list_is_skipped(world):
    code = await world.create()
    token = await world.play(code, seen_card_ids=[1, 2, 3])
    (key,) = world.redis.hashes
    world.redis.hashes[key]["1"] = b"{not json"
    world.redis.hashes[key]["2"] = json.dumps([4, 5]).encode()
    nxt = await world.rematch(code, token)
    assert not set(world.cards(nxt)) & {4, 5}


@pytest.mark.asyncio
async def test_what_is_kept_is_card_numbers_for_a_week_and_nothing_else(world):
    code = await world.create()
    token = await world.play(code, seen_card_ids=list(range(1, 301)))
    ((key, fields),) = world.redis.hashes.items()
    assert list(fields) == ["1"]
    kept = json.loads(fields["1"])
    assert kept == list(range(301 - showdown_routes.SHOWDOWN_SEEN_KEPT, 301))
    assert world.redis.ttls[key] == 7 * 24 * 3600
    stored = key + repr(fields)
    assert token not in stored and "P1" not in stored and code not in stored


@pytest.mark.asyncio
async def test_the_lists_are_never_sent_back(world):
    code = await world.create(seen_card_ids=[1])
    token = await world.play(code, seen_card_ids=[1])
    res = await world.client.get(
        f"/api/guess/showdown/rounds/{code}", headers={"X-Showdown-Seat-Token": token}
    )
    assert "seen_card_ids" not in res.text


@pytest.mark.asyncio
async def test_two_separate_rounds_do_not_share_lists(world):
    a, b = await world.create(), await world.create()
    free = [i for i in range(1, 41) if i not in world.cards(b)]
    await world.play(a, seen_card_ids=free)
    token = await world.play(b, seen_card_ids=[1])
    assert len(world.redis.hashes) == 2
    nxt = await world.rematch(b, token)
    assert set(world.cards(nxt)) <= set(free)


@pytest.mark.asyncio
async def test_two_new_players_do_not_get_the_same_ten(world):
    deals = {tuple(sorted(world.cards(await world.create()))) for _ in range(6)}
    assert len(deals) > 1
