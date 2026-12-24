"""Friends-and-family rounds, through their real addresses (#16556).

What these hold down:

* 1A: a link never leads to money. No balance is made, read or shown, and a friend
  opens no page a paid helper has.
* 3A: a warm-up saves nothing, and after it every pick is saved under the account
  number of the person who made it.
* A link that is off lets nobody new in, and a failed read is never "no rounds yet".

Accounts and saved picks live in a real (in-memory) database. The one document per
person is kept by a small stand-in with the real compare-and-swap rule.
"""

from __future__ import annotations

import copy
import inspect
import logging
import random
import time
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException, Request
from sentry_sdk.scrubber import EventScrubber
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.dependencies.auth import get_current_user
from app.main import app
from app.models.models import Base, RankingGrade, User
from app.routes import admin_utils, friends_round
from app.services import friends_round_service as rounds
from app.services import get_db, get_db_rw, grader_invites
from app.services import taste_arena_service as arena
from app.services.durable_snapshots import STATUS_CAS_MISS, STATUS_OK
from app.utils import friends_round as rules
from app.utils.durable_state import MISSING, OK, UNAVAILABLE, EnvelopeRead

BASE = "/api/auth/friends"
CODE = "a-made-up-code-for-tests"
OTHER_CODE = "another-made-up-test-code"
IDS = {
    "mom": 701,
    "cousin": 702,
    "stranger": 703,
    "helper": 704,
    "boss": 705,
    "owner": 706,
}
VERDICTS = (
    "a_better",
    "b_better",
    "both_great",
    "both_dull",
    "a_better",
    "b_better",
)
#: Names that would mean a balance, a rate or a payout had reached a friend.
MONEY = {
    *("cent", "cents", "dollar", "dollars", "balance", "payout", "payouts"),
    *("wallet", "earn", "earned", "earnings", "owed", "paid", "unpaid"),
    *("rate", "rates", "bonus", "credit", "credits"),
}


@compiles(JSONB, "sqlite")
def _jsonb_as_text(_element, _compiler, **_kw):
    return "TEXT"


@compiles(ARRAY, "sqlite")
def _array_as_text(_element, _compiler, **_kw):
    return "TEXT"


def make_pool(count: int = 90, guess: str | None = None) -> list[rules.PoolCard]:
    """Invented cards that pass the same rules as real ones.

    ``guess`` is what people expect every Yes-or-No card to say, once enough of them
    have guessed. Without it nothing can be explored.
    """
    rng = random.Random(11)
    pool = []
    for n in range(1, count + 1):
        if n % 3:
            card = {
                "title": f"Will invented place {n} open its doors?",
                "kind": rules.YES_NO,
                "options": rules.yes_no_options(rng.randint(12, 88)),
            }
        else:
            top = rng.randint(34, 60)
            second = rng.randint(10, 30)
            card = {
                "title": f"Who wins the Invented Trophy number {n}?",
                "kind": rules.NAMED,
                "options": [
                    {"id": f"o{n}1", "label": f"Player {n}A", "percent": top},
                    {"id": f"o{n}2", "label": f"Player {n}B", "percent": second},
                ],
            }
        card |= {
            "market_id": n,
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "image_url": None,
            "resolution_date": None,
        }
        profile = {
            "topic": ("entertainment", "tech", "culture")[n % 3],
            "geography": "us",
            "story_key": f"story:invented-{n}",
            "entities": [{"name": f"invented place {n}"}],
            "stakes": 3,
            "breadth": rng.randint(3, 5),
            "oddity": rng.randint(3, 5),
            "junk_flags": [],
        }
        expected = None if guess is None else Decimal(guess)
        leg = rules.make_leg(card, profile, volume_24h=1000 + n, guess=expected)
        pool.append(rules.PoolCard(card, leg))
    return pool


class Session:
    """The parts of an ``AsyncSession`` that rounds use, over the shared database."""

    def __init__(self, world: World) -> None:
        self._world = world
        self._s = world.sessions()
        self.staged: dict = {}

    def add(self, row) -> None:
        if row.id is None:
            row.id = next(self._world.row_ids)
        self._s.add(row)

    async def execute(self, statement, *args, **kw):
        return self._s.execute(statement, *args, **kw)

    async def commit(self) -> None:
        self._s.commit()
        self._world.documents.update(self.staged)
        self.staged = {}

    async def rollback(self) -> None:
        self._s.rollback()
        self.staged = {}


class World:
    def __init__(self) -> None:
        engine = create_engine(
            "sqlite://",
            poolclass=StaticPool,
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(
            engine, tables=[User.__table__, RankingGrade.__table__]
        )
        self.sessions = sessionmaker(engine, expire_on_commit=False)
        self.row_ids = iter(range(1, 10_000))
        self.documents: dict = {}
        self.unreadable = False
        #: Runs once between a read and its write, as a second browser tab would.
        self.meanwhile = None
        self.invites = [
            {"id": "inv-mom", "label": "Mom", "code": CODE, "active": True},
            {"id": "inv-chat", "label": "Chat", "code": OTHER_CODE, "active": True},
        ]
        self.pool = make_pool()
        self.live = {entry.market_id: entry.card for entry in self.pool}
        levels = {"helper": "labeler", "boss": "admin", "owner": "owner"}
        with self.sessions() as s:
            s.add_all(
                User(
                    id=user_id,
                    firebase_uid=f"fb-{who}",
                    email=f"{who}@example.com",
                    display_name=who.title(),
                    access_level=levels.get(who, "reader"),
                )
                for who, user_id in IDS.items()
            )
            s.commit()

    # The one document per person.
    async def read(self, _db, identity, **_kw):
        if self.unreadable:
            return EnvelopeRead(UNAVAILABLE, "durable", error="connection reset")
        if identity not in self.documents:
            return EnvelopeRead(MISSING, "durable")
        # A copy each time, as a real read is.
        held = copy.deepcopy(self.documents[identity])
        return EnvelopeRead(OK, "durable", envelope=held)

    async def publish(self, db, envelope, *, expected_generation):
        if self.meanwhile:
            meanwhile, self.meanwhile = self.meanwhile, None
            await meanwhile()
        held = self.documents.get(envelope.identity)
        if (held.generation if held else None) != expected_generation:
            return {"status": STATUS_CAS_MISS}
        db.staged[envelope.identity] = envelope
        return {"status": STATUS_OK}

    async def prices(self, _db, market_ids):
        return {i: self.live[i] for i in market_ids if i in self.live}

    # What the tests look at.
    def state(self, who: str) -> dict:
        return self.documents[rounds.identity(IDS[who])].payload

    def level(self, who: str) -> str:
        with self.sessions() as s:
            return s.get(User, IDS[who]).access_level

    def set_level(self, who: str, level: str) -> None:
        with self.sessions() as s:
            s.get(User, IDS[who]).access_level = level
            s.commit()

    def rows(self) -> list[RankingGrade]:
        with self.sessions() as s:
            return list(s.execute(select(RankingGrade)).scalars())


@pytest.fixture
def world(monkeypatch) -> World:
    made = World()

    async def load_invites(_db):
        return made.invites, 1

    monkeypatch.setattr(rounds, "read_snapshot", made.read)
    monkeypatch.setattr(rounds, "publish_cas_snapshot_in_txn", made.publish)
    monkeypatch.setattr(rounds, "price_cards", made.prices)
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), made.pool))
    monkeypatch.setattr(grader_invites, "load_invites", load_invites)
    return made


@pytest.fixture
def client(monkeypatch, world):
    async def signed_in(request: Request) -> User:
        who = admin_utils.bearer_credentials(request)
        if who not in IDS:
            raise HTTPException(401, "Sign in first.")
        with world.sessions() as s:
            return s.get(User, IDS[who])

    async def a_session():
        yield Session(world)

    for dependency, stand_in in (
        (get_current_user, signed_in),
        (get_db, a_session),
        (get_db_rw, a_session),
    ):
        monkeypatch.setitem(app.dependency_overrides, dependency, stand_in)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )


def as_(who: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {who}"}


async def post(client, path: str, body: dict | None = None, who: str | None = None):
    return await client.post(
        f"{BASE}/{path}", json=body or {}, headers=as_(who) if who else {}
    )


async def join(client, who: str, code: str = CODE, seen=()) -> dict:
    res = await post(client, "join", {"token": code, "seen": list(seen)}, who)
    assert res.status_code == 200, res.text
    return res.json()


async def play_pair(client, who: str, pair: dict, verdict: str) -> dict:
    guesses = {
        "pair_id": pair["id"],
        "a": pair["a"]["options"][0]["id"],
        "b": pair["b"]["options"][0]["id"],
        "play_ms": 4200,
    }
    res = await post(client, "guesses", guesses, who)
    assert res.status_code == 200, res.text
    res = await post(client, "pick", {"pair_id": pair["id"], "verdict": verdict}, who)
    assert res.status_code == 200, res.text
    return res.json()


async def play_round(client, who: str) -> dict:
    page = (await post(client, "round", who=who)).json()
    last = {}
    for pair, verdict in zip(page["round"]["pairs"], VERDICTS, strict=True):
        last = await play_pair(client, who, pair, verdict)
    return last["result"]


# ── The warm-up ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_link_opens_a_warm_up_pair_that_needs_no_account_and_saves_nothing(
    client, world
):
    res = await post(client, "open", {"token": CODE})
    assert res.status_code == 200, res.text
    assert "percent" not in res.text and "probability" not in res.text
    pair = res.json()

    picks = {
        side: {
            "market_id": pair[side]["market_id"],
            "option": pair[side]["options"][0]["id"],
        }
        for side in ("a", "b")
    }
    res = await post(client, "warm-up", {"token": CODE, **picks})
    assert res.status_code == 200, res.text
    for side in ("a", "b"):
        live = world.live[pair[side]["market_id"]]
        shown = {o["id"]: o["percent"] for o in res.json()[side]["options"]}
        assert shown == {o["id"]: o["percent"] for o in live["options"]}
    assert world.documents == {} and world.rows() == []


@pytest.mark.asyncio
async def test_a_warm_up_card_that_closes_meanwhile_is_still_answered(client, world):
    pair = (await post(client, "open", {"token": CODE})).json()
    gone = pair["a"]["market_id"]
    dealt_at = {o["id"]: o["percent"] for o in world.live.pop(gone)["options"]}
    picks = {
        side: {
            "market_id": pair[side]["market_id"],
            "option": pair[side]["options"][0]["id"],
        }
        for side in ("a", "b")
    }
    res = await post(client, "warm-up", {"token": CODE, **picks})
    assert res.status_code == 200, res.text
    assert {o["id"]: o["percent"] for o in res.json()["a"]["options"]} == dealt_at


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["join", "round", "guesses", "pick"])
async def test_nothing_past_the_warm_up_works_without_an_account(client, world, path):
    body = {
        "token": CODE,
        "pair_id": "pair_1",
        "a": "yes",
        "b": "no",
        "verdict": "a_better",
    }
    assert (await post(client, path, body)).status_code == 401
    assert world.documents == {} and world.rows() == []


# ── Getting in ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_link_lets_a_new_account_in_with_nobody_approving_it(client, world):
    assert (await post(client, "round", who="mom")).status_code == 403

    warm_up = (await post(client, "open", {"token": CODE})).json()
    seen = {warm_up["a"]["market_id"], warm_up["b"]["market_id"]}
    res = await post(client, "join", {"token": CODE, "seen": list(seen)}, "mom")

    assert res.status_code == 200, res.text
    assert world.level("mom") == "friend"
    pairs = res.json()["round"]["pairs"]
    cards = [pair[side]["market_id"] for pair in pairs for side in ("a", "b")]
    assert len(pairs) == 6 and len(set(cards)) == 12
    assert not seen & set(cards), "the warm-up pair came back as a real one"
    assert "percent" not in res.text, "a number was sent before its guess"
    # Asking again, from a reload or a second tab, is the same round.
    again = await post(client, "round", who="mom")
    assert again.json()["round"]["id"] == res.json()["round"]["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["never-was-a-real-code", CODE])
async def test_a_wrong_or_switched_off_code_lets_nobody_in(client, world, code):
    world.invites[0]["active"] = False
    assert (await post(client, "open", {"token": code})).status_code == 410
    assert (await post(client, "join", {"token": code}, "mom")).status_code == 410
    assert world.level("mom") == "reader" and world.documents == {}


@pytest.mark.asyncio
async def test_switching_a_link_off_does_not_stop_people_already_in(client, world):
    await join(client, "mom")
    world.invites[0]["active"] = False
    assert (await post(client, "round", who="mom")).status_code == 200
    # Another link is another switch.
    assert (await join(client, "cousin", OTHER_CODE))["round"]


@pytest.mark.asyncio
async def test_an_account_the_owner_took_off_cannot_come_back_by_its_link(
    client, world
):
    await join(client, "mom")
    world.set_level("mom", "reader")
    assert (await post(client, "round", who="mom")).status_code == 403
    res = await post(client, "join", {"token": CODE}, "mom")
    assert res.status_code == 403, res.text
    assert world.level("mom") == "reader"


@pytest.mark.asyncio
async def test_a_link_never_lowers_or_raises_anybody_above_a_reader(client, world):
    for who in ("helper", "boss", "owner"):
        before = world.level(who)
        await join(client, who)
        assert world.level(who) == before


@pytest.mark.asyncio
async def test_a_paid_helper_gets_an_unpaid_round_only_by_a_link_however_often(
    client, world
):
    async def plain_visit():
        return (await post(client, "round", who="helper")).json()

    paid_page = {"helper": True, "owner": False}
    assert await plain_visit() == paid_page
    assert world.documents == {}, "a helper was given an unpaid round unawares"

    page = await join(client, "helper")
    pairs = page["round"]["pairs"]
    assert page["helper"] is True and len(pairs) == 6
    # Half way, a plain visit is still a plain visit, and the link goes on where they were.
    await play_pair(client, "helper", pairs[0], VERDICTS[0])
    assert await plain_visit() == paid_page
    assert (await join(client, "helper"))["round"]["id"] == page["round"]["id"]

    for pair, verdict in list(zip(pairs, VERDICTS, strict=True))[1:]:
        await play_pair(client, "helper", pair, verdict)
    assert await plain_visit() == paid_page, "a second unpaid round without a link"
    assert (await join(client, "helper"))["round"]["number"] == 2
    assert world.level("helper") == "labeler"


@pytest.mark.asyncio
async def test_everybody_else_goes_on_playing_without_the_link(client, world):
    for who in ("mom", "boss", "owner"):
        await join(client, who)
        await play_round(client, who)
        page = (await post(client, "round", who=who)).json()
        assert page["helper"] is False and page["round"]["number"] == 2, who


@pytest.mark.asyncio
async def test_only_the_owner_is_told_they_are_the_owner(client, world):
    for who in IDS:
        assert (await join(client, who))["owner"] is (who == "owner")


# ── 3A: whose pick it is ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_every_pick_is_saved_under_the_person_who_made_it(client, world):
    await join(client, "mom", CODE)
    await join(client, "cousin", OTHER_CODE)
    for who in ("mom", "cousin", "owner"):
        assert (await play_round(client, who))["pairs"] == 6

    invited_by = {"mom": "inv-mom", "cousin": "inv-chat", "owner": None}
    rows = world.rows()
    assert len(rows) == 18
    for who, invite_id in invited_by.items():
        mine = [row for row in rows if row.grader == f"user:{IDS[who]}"]
        assert len(mine) == 6
        for row in mine:
            saved = row.served_card_json
            assert saved["grader_id"] == saved["user_id"] == IDS[who]
            assert saved["invite_id"] == invite_id
            assert saved["audience"] == ("owner" if who == "owner" else "friends")
            assert row.expert is (who == "owner")
            assert saved["arm"] in ("exploit", "explore_wide_spread")
    assert [row.served_card_json["verdict"] for row in rows[:6]] == list(VERDICTS)


@pytest.mark.asyncio
async def test_a_pick_is_one_row_however_often_it_is_sent_and_a_change_replaces_it(
    client, world
):
    pair = (await join(client, "mom"))["round"]["pairs"][0]
    for verdict in ("a_better", "a_better", "both_dull"):
        await play_pair(client, "mom", pair, verdict)
    (row,) = world.rows()
    assert row.served_card_json["verdict"] == "both_dull"
    assert row.grade == arena.VERDICT_TO_RANKING_GRADE["both_dull"]
    assert row.served_card_json["revised"] is True


@pytest.mark.asyncio
async def test_the_first_guess_stands_and_a_pick_waits_for_both(client, world):
    pair = (await join(client, "mom"))["round"]["pairs"][0]
    pick = {"pair_id": pair["id"], "verdict": "a_better"}
    assert (await post(client, "pick", pick, "mom")).status_code == 409
    assert world.rows() == []

    a, b = (pair[side]["options"] for side in ("a", "b"))
    first = {"pair_id": pair["id"], "a": a[0]["id"], "b": b[0]["id"]}
    answers = (await post(client, "guesses", first, "mom")).json()
    changed = first | {"a": a[1]["id"]}
    assert (await post(client, "guesses", changed, "mom")).json() == answers
    assert answers["a"]["picked"] == a[0]["id"]


@pytest.mark.asyncio
async def test_nobody_can_answer_in_somebody_elses_round(client, world):
    pair = (await join(client, "mom"))["round"]["pairs"][0]
    await join(client, "cousin")
    guesses = {
        "pair_id": pair["id"],
        "a": pair["a"]["options"][0]["id"],
        "b": pair["b"]["options"][0]["id"],
    }
    assert (await post(client, "guesses", guesses, "cousin")).status_code == 409


@pytest.mark.asyncio
async def test_explore_pairs_are_dealt_tagged_and_kept_under_15_percent(
    client, world, monkeypatch
):
    """2A, over one person's twelve rounds, read from what was saved."""
    pool = make_pool(300, guess="0.5")
    world.live = {entry.market_id: entry.card for entry in pool}
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), pool))
    await join(client, "mom")
    for _ in range(12):
        await play_round(client, "mom")
    arms = [row.served_card_json["arm"] for row in world.rows()]
    explored = arms.count("explore_wide_spread")
    assert len(arms) == 72 and set(arms) == {"exploit", "explore_wide_spread"}
    assert 5 <= explored <= 0.15 * 72
    assert world.state("mom")["explore_dealt"] == explored


# ── 1A: no money ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_link_never_leads_to_a_balance(client, world, monkeypatch):
    """Joining and playing two full rounds touches nothing that can pay anybody."""

    def refuse(name):
        def stop(*_a, **_kw):
            raise AssertionError(f"a round called the paid Arena's {name}")

        return stop

    for name, value in list(vars(arena).items()):
        if inspect.isfunction(value) and value.__module__ == arena.__name__:
            monkeypatch.setattr(arena, name, refuse(name))

    replies = [await join(client, "mom")]
    for _ in range(2):
        replies.append(await play_round(client, "mom"))

    assert set(world.documents) == {rounds.identity(IDS["mom"])}
    assert world.level("mom") == "friend"
    keys = set()

    def collect(value):
        if isinstance(value, dict):
            keys.update(str(key).lower() for key in value)
            for inner in value.values():
                collect(inner)
        elif isinstance(value, list):
            for inner in value:
                collect(inner)

    collect(replies)
    collect(world.state("mom"))
    collect([row.served_card_json for row in world.rows()])
    assert {key for key in keys if MONEY & set(key.split("_"))} == set()


@pytest.mark.asyncio
async def test_a_friend_opens_no_admin_page_that_a_plain_reader_cannot(monkeypatch):
    """Every admin address answers a friend exactly as it answers a reader."""

    async def who_is_this(request, db=None):
        level = admin_utils.bearer_credentials(request)
        if level not in admin_utils.ACCESS_LEVELS:
            return None
        return 900, f"{level}@example.com", level, level.title()

    async def no_database():
        yield SimpleNamespace()

    monkeypatch.setenv("ADMIN_TOKEN", "machine-token-for-tests-only")
    monkeypatch.setattr(admin_utils, "_resolve_account_identity", who_is_this)
    monkeypatch.setitem(app.dependency_overrides, get_db, no_database)
    monkeypatch.setitem(app.dependency_overrides, get_db_rw, no_database)
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    )
    paths = sorted(
        {
            route.path
            for route in app.routes
            if "/admin" in getattr(route, "path", "")
            and "{" not in route.path
            and "GET" in (route.methods or ())
        }
    )
    assert len(paths) > 100
    opened, shut = [], 0
    for path in paths:
        friend = (await client.get(path, headers=as_("friend"))).status_code
        reader = (await client.get(path, headers=as_("reader"))).status_code
        if friend != reader:
            opened.append((path, reader, friend))
        shut += friend == 403
    assert opened == []
    assert shut > 100, "the check is not reaching the doors it is about"


# ── Telling the truth ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_an_answer_is_the_number_on_the_site_now(client, world):
    pairs = (await join(client, "mom"))["round"]["pairs"]
    pair = next(p for p in pairs if p["a"]["kind"] == rules.YES_NO)
    moved, closed = pair["a"]["market_id"], pair["b"]["market_id"]
    dealt_at = {o["id"]: o["percent"] for o in world.live[closed]["options"]}
    world.live = dict(world.live)
    world.live[moved] = {**world.live[moved], "options": rules.yes_no_options(44)}
    del world.live[closed]

    guesses = {
        "pair_id": pair["id"],
        "a": "yes",
        "b": pair["b"]["options"][0]["id"],
    }
    answers = (await post(client, "guesses", guesses, "mom")).json()
    assert answers["a"]["picked_percent"] == 44 and answers["a"]["off"] == 12
    # A market that closed since keeps the number it was dealt at.
    assert {o["id"]: o["percent"] for o in answers["b"]["options"]} == dealt_at


@pytest.mark.asyncio
async def test_rounds_that_cannot_be_read_are_never_a_fresh_start(client, world):
    await join(client, "mom")
    before = dict(world.documents)
    world.unreadable = True
    for path, body in (("round", {}), ("join", {"token": CODE})):
        res = await post(client, path, body, "mom")
        assert res.status_code == 503, res.text
    assert world.documents == before
    with pytest.raises(rounds.RoundUnavailable):
        await rounds.load_state(Session(world), IDS["mom"])


def alike(few: int, many: int) -> list[rules.PoolCard]:
    """``few`` cards near 30% and ``many`` near 50%. Only one of each makes a pair."""
    pool = []
    for n in range(1, few + many + 1):
        percent = 29 + n % 3 if n <= few else 48 + n % 5
        card = {
            "market_id": n,
            "title": f"Will invented town {n} get its bridge?",
            "kind": rules.YES_NO,
            "options": rules.yes_no_options(percent),
            "category": "culture",
            "llm_sport_category": "culture",
            "image_url": None,
            "resolution_date": None,
        }
        profile = {
            "topic": ("entertainment", "tech", "culture")[n % 3],
            "geography": "us",
            "story_key": f"story:town-{n}",
            "entities": [{"name": f"invented town {n}"}],
            "stakes": 3,
            "breadth": 5,
            "oddity": 4,
            "junk_flags": [],
        }
        leg = rules.make_leg(card, profile, volume_24h=1000)
        pool.append(rules.PoolCard(card, leg))
    return pool


@pytest.fixture
def deal_from(monkeypatch, world):
    """Changes the cards that everybody is dealt from, as a new reading of them would."""

    def change(pool: list[rules.PoolCard]) -> None:
        world.live = {entry.market_id: entry.card for entry in pool}
        monkeypatch.setattr(rounds, "_pool", (time.monotonic(), pool))

    return change


@pytest.mark.asyncio
@pytest.mark.parametrize("few, many", [(0, 0), (0, 40), (3, 9)])
async def test_nobody_practices_or_signs_in_for_a_round_that_cannot_follow(
    client, world, deal_from, few, many
):
    # Three pairs can be made of the last pool. Practice takes one, and two are no round.
    deal_from(alike(few, many))
    res = await post(client, "open", {"token": CODE})
    assert (res.status_code, res.json()) == (200, {"no_cards": "too_few"})
    assert await rounds.cards_ready() == {
        "ready": few + many,
        "explorable": 0,
        "rounds": [],
        "more": False,
    }


@pytest.mark.asyncio
async def test_seven_pairs_are_one_practice_and_one_whole_round(
    client, world, deal_from
):
    deal_from(alike(130, 130))
    ready = await rounds.cards_ready()
    assert (ready["rounds"], ready["more"]) == ([6] * 10, True)
    deal_from(alike(7, 7))
    ready = await rounds.cards_ready()
    assert (ready["rounds"], ready["more"]) == ([6], False)
    practice = (await post(client, "open", {"token": CODE})).json()
    seen = [practice[side]["market_id"] for side in "ab"]
    for who in ("mom", "cousin"):
        pairs = (await join(client, who, seen=seen))["round"]["pairs"]
        assert len(pairs) == 6
        assert not {p[s]["market_id"] for p in pairs for s in "ab"} & set(seen)


@pytest.mark.asyncio
async def test_too_few_cards_is_never_you_have_played_them_all(
    client, world, deal_from
):
    # There were enough at practice. By the time mom has signed in there are not.
    deal_from(alike(3, 9))
    page = await join(client, "mom", seen=[1, 4])
    assert page["round"] is None and page["no_cards"] == "too_few"
    assert world.level("mom") == "friend", "she is in, and can come back"
    assert world.rows() == []

    # She has met two of the eight near 30%, so this is one round and no more.
    deal_from(alike(8, 8))
    await play_round(client, "mom")
    page = (await post(client, "round", who="mom")).json()
    assert page["round"] is None and page["no_cards"] == "played"
    # Then the good ones close, and what is left would not do for anybody.
    deal_from(alike(0, 40))
    page = (await post(client, "round", who="mom")).json()
    assert page["round"] is None and page["no_cards"] == "too_few"


@pytest.mark.asyncio
async def test_a_practice_card_does_not_come_back_from_a_second_venue(
    client, world, deal_from
):
    pool = alike(8, 8)
    copies = [
        rules.PoolCard(
            {**entry.card, "market_id": 100 + entry.market_id},
            replace(entry.leg, market_id=str(100 + entry.market_id)),
        )
        for entry in pool
    ]
    deal_from(pool + copies)
    practice = (await post(client, "open", {"token": CODE})).json()
    titles = {practice[side]["title"] for side in "ab"}
    for who in ("mom", "cousin", "stranger"):
        seen = [practice[side]["market_id"] for side in "ab"]
        pairs = (await join(client, who, seen=seen))["round"]["pairs"]
        assert not {p[s]["title"] for p in pairs for s in "ab"} & titles, who


@pytest.mark.asyncio
async def test_two_tabs_ending_a_round_at_once_count_it_once(client, world):
    pairs = (await join(client, "mom"))["round"]["pairs"]
    for pair, verdict in list(zip(pairs, VERDICTS, strict=True))[:-1]:
        await play_pair(client, "mom", pair, verdict)
    last = pairs[-1]
    await post(
        client,
        "guesses",
        {
            "pair_id": last["id"],
            "a": last["a"]["options"][0]["id"],
            "b": last["b"]["options"][0]["id"],
        },
        "mom",
    )

    async def the_other_tab():
        res = await post(
            client, "pick", {"pair_id": last["id"], "verdict": "a_better"}, "mom"
        )
        assert res.status_code == 200, res.text

    world.meanwhile = the_other_tab
    res = await post(
        client, "pick", {"pair_id": last["id"], "verdict": "b_better"}, "mom"
    )
    assert res.status_code == 200, res.text
    assert (world.state("mom")["rounds"], world.state("mom")["streak"]) == (1, 1)
    assert len(world.rows()) == 6
    kept = [r for r in world.rows() if r.slate_id == last["id"]]
    assert [r.served_card_json["verdict"] for r in kept] == ["b_better"]


@pytest.mark.asyncio
async def test_no_card_comes_back_until_every_good_one_is_played(client, world):
    await join(client, "mom")
    dealt: list[int] = []
    for _ in range(20):
        page = (await post(client, "round", who="mom")).json()
        if page["round"] is None:
            break
        dealt += [p[s]["market_id"] for p in page["round"]["pairs"] for s in "ab"]
        for pair, verdict in zip(page["round"]["pairs"], VERDICTS, strict=False):
            await play_pair(client, "mom", pair, verdict)
    assert len(dealt) == len(set(dealt)) > 40
    assert page["round"] is None and page["no_cards"] == "played"


def test_the_code_of_a_link_reaches_no_error_report():
    """The error reporter stores request bodies, less the names it knows are secret."""
    event = {"request": {"data": {"token": CODE, "seen": [1, 2]}}}
    EventScrubber().scrub_event(event)
    assert CODE not in str(event)
    for body in (friends_round.OpenIn, friends_round.WarmUpIn, friends_round.JoinIn):
        assert body.model_fields["code"].alias == "token"


@pytest.mark.asyncio
async def test_the_code_of_a_link_reaches_no_log(client, world, caplog):
    with caplog.at_level(logging.DEBUG):
        await post(client, "open", {"token": CODE})
        await join(client, "mom")
        await post(client, "open", {"token": "never-was-a-real-code"})
    assert "joined by link inv-mom" in caplog.text
    assert CODE not in caplog.text and "never-was-a-real-code" not in caplog.text
