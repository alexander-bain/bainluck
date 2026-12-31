"""Your Probability Radar, through its two real addresses (#16662).

What these hold down:

* Edition 1 is there after one finished game round, or after six graded pairs, and
  not before. Each later edition after six more pairs, ten more picks or one Daily.
* A person is shown their own rows only. Signed out, nothing is shown.
* Reading the radar writes nothing and asks no model. A model is asked at most twice
  for one edition, and the card is complete when it fails, is slow or makes a number up.
* A radar that could not be read is an error, never an empty one.
* The feed cannot reach any of this.

Accounts, games and saved pairs live in a real (in-memory) database. The one document
per person is kept by a small stand-in with the real compare-and-swap rule. Every
name, market and number is made up.
"""

from __future__ import annotations

import asyncio
import ast
import copy
import dataclasses
import json
import pathlib
import time
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException, Request
from sqlalchemy import create_engine, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.dependencies.auth import get_current_user
from app.main import app
from app.models.models import (
    Base,
    GuessDailyEdition,
    GuessGroupEntry,
    GuessRodeoCard,
    GuessUserAnswer,
    GuessUserGame,
    RankingGrade,
    User,
)
from app.routes import admin_utils, auth
from app.services import friends_round_service as rounds
from app.services import get_db, get_db_rw
from app.services import probability_radar_service as service
from app.services import radar_niches_service as niche_facts
from app.services import taste_arena_service as arena
from app.services.durable_snapshots import STATUS_CAS_MISS, STATUS_OK
from app.services.guess_markets import markets_behind
from app.services.llm_models import TASKS
from app.services.taste_arena_service import TASTE_ARENA_SURFACE
from app.utils import friends_round as rules
from app.utils import probability_radar as radar
from app.utils.durable_state import MISSING, OK, UNAVAILABLE, EnvelopeRead
from app.utils.ranking_grade_card import build_ranking_grade

#: The real reads, before a test world stands in for them.
REAL_LOAD_FACTS, REAL_LOAD_NAMES = niche_facts.load_facts, niche_facts.load_names

APP = pathlib.Path(__file__).resolve().parents[1] / "app"
READ = "/api/radar/me"
REFRESH = "/api/radar/me/refresh"
TODAY = date(2031, 3, 4)
IDS = {"player": 801, "friend": 802, "other": 803}
#: Which topic each made-up market is filed under.
TOPICS = {11: "world", 12: "sports", 13: "screen", 14: "tech"}
GOOD_REPORT = "You have a real feel for these. Keep an eye on the long shots."


@compiles(JSONB, "sqlite")
def _jsonb_as_text(_element, _compiler, **_kw):
    return "TEXT"


@compiles(ARRAY, "sqlite")
def _array_as_text(_element, _compiler, **_kw):
    return "TEXT"


class Session:
    """The parts of an ``AsyncSession`` the radar uses, over the shared database."""

    def __init__(self, world: World) -> None:
        self._world = world
        self._s = world.sessions()
        self.staged: dict = {}

    async def execute(self, statement, *args, **kw):
        self._world.statements.append(statement)
        return self._s.execute(statement, *args, **kw)

    async def scalar(self, statement, *args, **kw):
        self._world.statements.append(statement)
        return self._s.scalar(statement, *args, **kw)

    async def commit(self) -> None:
        self._s.commit()
        if self.staged:
            self._world.writes += 1
        self._world.documents.update(self.staged)
        self.staged = {}

    async def rollback(self) -> None:
        self._s.rollback()
        self.staged = {}


class World:
    def __init__(self) -> None:
        engine = create_engine(
            "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
        )
        Base.metadata.create_all(
            engine,
            tables=[
                User.__table__,
                RankingGrade.__table__,
                GuessGroupEntry.__table__,
                GuessUserGame.__table__,
                GuessUserAnswer.__table__,
                GuessRodeoCard.__table__,
                GuessDailyEdition.__table__,
            ],
        )
        self.sessions = sessionmaker(engine, expire_on_commit=False)
        self.ids = iter(range(1, 100_000))
        self.documents: dict = {}
        self.facts: dict[int, dict] = {}
        self.names: dict[int, str] = {}
        self.statements: list = []
        self.writes = 0
        self.unreadable = False
        self.meanwhile = None
        #: What the model says each time it is asked. An exception is raised.
        self.model: list = []
        self.asked: list[list[dict]] = []
        levels = {"friend": "friend"}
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
        return EnvelopeRead(OK, "durable", envelope=copy.deepcopy(self.documents[identity]))

    async def publish(self, db, envelope, *, expected_generation):
        if self.meanwhile:
            meanwhile, self.meanwhile = self.meanwhile, None
            await meanwhile()
        held = self.documents.get(envelope.identity)
        if (held.generation if held else None) != expected_generation:
            return {"status": STATUS_CAS_MISS}
        db.staged[envelope.identity] = envelope
        return {"status": STATUS_OK}

    # What is stored with markets, and the registry's names. Tests fill these in.
    async def load_facts(self, _db, market_ids):
        return {i: self.facts[i] for i in market_ids if i in self.facts}

    async def load_names(self, _db, entity_ids):
        return {i: self.names[i] for i in entity_ids if i in self.names}

    async def topics(self, _db, market_ids):
        return {i: TOPICS[i] for i in market_ids if i in TOPICS}

    def ask(self, messages):
        self.asked.append(messages)
        said = self.model.pop(0) if self.model else GOOD_REPORT
        if isinstance(said, Exception):
            raise said
        return said

    # Made-up play.
    def bank(self, card: int, market: int | None) -> None:
        """A card of the Rodeo bank. Its number has nothing to do with its market's."""
        with self.sessions() as s:
            s.add(
                GuessRodeoCard(
                    id=card,
                    market_id=market,
                    # A card is about a market or about a game, never about neither.
                    event_id=None if market is not None else 900_000 + card,
                    card_kind="single_outcome" if market is not None else "game_winner",
                    card_key=f"made-up-card-{card}",
                    prompt=f"Made-up card {card}",
                    topic="Stars",
                    formula={},
                    tags={},
                    sub="",
                    active=True,
                    version=1,
                )
            )
            s.commit()

    def daily(self, day: date, markets: dict[str, list[int]]) -> None:
        """The Daily of a day: its card ids, and the markets each was made from."""
        with self.sessions() as s:
            s.add(
                GuessDailyEdition(
                    day_pt=day,
                    edition_code=f"{day:%y%m%d}",
                    frozen_at=datetime(2031, 3, 4, 8, tzinfo=UTC),
                    pack_json={"cards": []},
                    source_snapshot=[
                        {"_writer_meta": True},
                        *(
                            {"card_id": card, "market_id": market}
                            for card, behind in markets.items()
                            for market in behind
                        ),
                    ],
                )
            )
            s.commit()

    def plays_the_daily(self, who: str, day: date, markets: dict[str, list[int]]) -> None:
        """Every card of that Daily, saved as the website saves it: without a market."""
        self.daily(day, markets)
        self.game(who, day=day, named=list(markets))

    def game(
        self, who: str, kind: str = "daily", day: date = TODAY, cards: int = 5,
        served: list[int] | None = None, named: list[str] | None = None,
        first: int = 20, **answer,
    ):
        """One finished round of ``cards`` slider cards, all guessed 70 against 80.

        The cards name their markets outright, from ``first`` on: a second round on
        the same markets is a second try at each of them.

        ``served`` are Rodeo-bank card numbers. They are saved the way the website
        saves a Rodeo or Showdown answer: the card id is ``srv-<card>`` and the
        market field holds that same CARD number.
        """
        row = {"topic": "Stars", "guess": 70, "answer": 80} | answer
        if served is not None:
            cards = len(served)
        if named is not None:
            cards = len(named)
        with self.sessions() as s:
            game = GuessUserGame(
                id=next(self.ids),
                user_id=IDS[who],
                game_kind=kind,
                day_pt=day,
                client_game_id=f"g{next(self.ids)}",
                cards_count=cards,
                step_times=[],
                meta_json={},
            )
            s.add(game)
            s.flush()
            for index in range(cards):
                s.add(
                    GuessUserAnswer(
                        id=next(self.ids),
                        game_id=game.id,
                        user_id=IDS[who],
                        game_kind=kind,
                        day_pt=day,
                        card_index=index,
                        card_id=(
                            f"srv-{served[index]}" if served
                            else named[index] if named
                            else f"m-{first + index}-x"
                        ),
                        card_kind="chance",
                        market_id=(
                            served[index] if served else None if named else first + index
                        ),
                        topic=row["topic"],
                        categories_snapshot=[],
                        guess_value=row["guess"],
                        answer_value=row["answer"],
                        abs_error=abs(row["guess"] - row["answer"]),
                        signed_bias=row["guess"] - row["answer"],
                        is_correct=abs(row["guess"] - row["answer"]) <= 10,
                        points=0,
                    )
                )
            s.commit()

    def pairs(self, who: str, count: int, verdict: str = "a_better", a: int = 11, b: int = 12):
        with self.sessions() as s:
            for _ in range(count):
                n = next(self.ids)
                row = build_ranking_grade(
                    slate_id=f"pair_{n}",
                    surface=TASTE_ARENA_SURFACE,
                    grader=f"user:{IDS[who]}",
                    expert=False,
                    position=1,
                    item_key=f"{a}:{b}",
                    grade="great",
                    served_card={
                        "user_id": IDS[who],
                        "verdict": verdict,
                        "card_a_id": a,
                        "card_b_id": b,
                        "card_a_title": "A made-up title",
                        "card_b_title": "Another made-up title",
                    },
                    graded_at=datetime(2031, 3, 4, 12, tzinfo=UTC),
                )
                row.id = n
                s.add(row)
            s.commit()

    def edition(self, who: str) -> dict:
        return self.documents[service.identity(IDS[who])].payload["editions"][-1]


@pytest.fixture
def world(monkeypatch) -> World:
    made = World()
    monkeypatch.setattr(service, "read_snapshot", made.read)
    monkeypatch.setattr(rounds, "read_snapshot", made.read)
    monkeypatch.setattr(arena, "read_snapshot", made.read)
    monkeypatch.setattr(service, "publish_cas_snapshot_in_txn", made.publish)
    monkeypatch.setattr(service, "load_market_topics", made.topics)
    monkeypatch.setattr(niche_facts, "load_facts", made.load_facts)
    monkeypatch.setattr(niche_facts, "load_names", made.load_names)
    monkeypatch.setattr(service, "_ask_model", made.ask)
    monkeypatch.setattr(service, "today_pt", lambda: TODAY)
    monkeypatch.setattr(rounds, "_pool", None)
    monkeypatch.setattr(service, "_warm_pool", lambda: None)
    # The model's report is off unless the setting says otherwise. Most of these
    # tests are about the path where the owner has turned it on.
    monkeypatch.setenv(service.SCOUT_MODEL_ENV, "true")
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
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def read(client, who: str | None = "player") -> httpx.Response:
    return await client.get(READ, headers={"Authorization": f"Bearer {who}"} if who else {})


async def refresh(client, who: str | None = "player") -> httpx.Response:
    return await client.post(REFRESH, headers={"Authorization": f"Bearer {who}"} if who else {})


async def page(client, who: str = "player") -> dict:
    """What the website does: read, and refresh when the read says to."""
    got = await read(client, who)
    assert got.status_code == 200, got.text
    if got.json()["refresh"]:
        got = await refresh(client, who)
        assert got.status_code == 200, got.text
    return got.json()


# ── Earning an edition ──────────────────────────────────────────────────────


async def test_nothing_played_is_a_locked_card_with_what_to_do(client, world):
    got = (await read(client)).json()
    assert got["edition"] is None and got["refresh"] is False and got["wheelhouse"] == []
    progress = got["progress"]
    assert (progress["count"], progress["line"]) == ("1 game to go", "Finish one game to get it.")
    assert [step["button"] for step in progress["steps"]] == ["Play today's Daily"]
    friend = (await read(client, "friend")).json()["progress"]
    assert friend["line"] == progress["line"]
    assert [step["button"] for step in friend["steps"]] == ["Play today's Daily", "Grade 6 pairs"]
    assert world.writes == 0 and world.documents == {}


async def test_one_finished_game_round_unlocks_edition_1(client, world):
    world.game("player")
    assert (await read(client)).json()["refresh"] is True
    got = await page(client)
    edition = got["edition"]
    assert edition["number"] == 1
    assert edition["accuracy"]["overall"] == {
        "picks": 5, "percent": 100, "vs_luck": 50, "enough": True,
    }
    assert edition["accuracy"]["topics"][0]["label"] == "Movies, TV and music"
    assert edition["takeaway"] == {
        "title": "You're good at movies, TV and music.",
        "bars": [
            {"label": "You", "percent": 100, "word": "right"},
            {"label": "A coin flip", "percent": 50, "word": "right"},
        ],
        "basis": "From 5 guesses on movies, TV and music.",
    }
    # A page opened before the takeaway led the card cannot be drawn without this.
    assert edition["headline"]["sharpest"]["key"] == "screen"
    # What the edition was made from, for the card to say in plain numbers.
    assert edition["counts"] == {
        "game_rounds": 1, "daily_rounds": 1, "game_picks": 5, "graded_pairs": 0,
    }
    assert got["progress"]["edition"] == 2 and got["progress"]["earned"] is False
    assert got["refresh"] is False


@pytest.mark.parametrize("kind", ["showdown", "rodeo"])
async def test_a_showdown_or_a_rodeo_run_is_a_game_round_too(client, world, kind):
    world.game("player", kind=kind, cards=3)
    assert (await page(client))["edition"]["number"] == 1


async def test_six_graded_pairs_unlock_edition_1_and_five_do_not(client, world):
    world.pairs("friend", 5)
    got = await page(client, "friend")
    assert got["edition"] is None
    assert (got["progress"]["percent"], got["progress"]["pairs_done"]) == (83, 5)
    assert got["progress"]["count"] == "1 pair to go"
    assert got["progress"]["steps"][0]["button"] == "Grade 1 more pair"
    world.pairs("friend", 1, verdict="both_great")
    edition = (await page(client, "friend"))["edition"]
    assert edition["number"] == 1
    assert edition["taste"]["pairs"] == 6
    assert [(t["key"], t["fun"], t["cards"], t["percent"]) for t in edition["taste"]["topics"]] == [
        ("world", 6, 6, 100),
        ("sports", 1, 6, 17),
    ]
    assert edition["accuracy"]["overall"] is None


@pytest.mark.parametrize(
    "more, edition",
    [
        (lambda w: w.pairs("friend", 6), 2),
        (lambda w: w.pairs("friend", 5), 1),
        (lambda w: w.game("friend", kind="rodeo", cards=10), 2),
        (lambda w: w.game("friend", kind="rodeo", cards=9), 1),
        (lambda w: w.game("friend", kind="daily", day=date(2031, 3, 5), cards=3), 2),
        (lambda w: w.game("friend", kind="showdown", cards=3), 1),
    ],
    ids=["six pairs", "five pairs", "ten picks", "nine picks", "one Daily", "a short Showdown"],
)
async def test_the_next_edition_takes_six_pairs_ten_picks_or_one_daily(client, world, more, edition):
    world.game("friend")
    assert (await page(client, "friend"))["edition"]["number"] == 1
    more(world)
    assert (await page(client, "friend"))["edition"]["number"] == edition


async def test_a_new_edition_says_what_moved_since_the_last(client, world):
    world.game("player", cards=6, topic="Sports", guess=70, answer=80)
    world.game("player", kind="rodeo", cards=6, first=30, topic="Sports", guess=30, answer=80)
    first = (await page(client))["edition"]
    assert (first["number"], first["delta"], first["delta_line"]) == (1, [], None)
    world.game("player", kind="rodeo", cards=12, first=40, topic="Sports", guess=70, answer=80)
    second = (await page(client))["edition"]
    assert second["number"] == 2
    assert second["delta_line"] == "Since Edition 1, you went from 50% to 75% right on sports."


async def test_much_play_between_two_visits_is_one_new_edition_not_five(client, world):
    world.game("player")
    await page(client)
    world.game("player", kind="rodeo", cards=50)
    assert (await page(client))["edition"]["number"] == 2
    assert (await page(client))["edition"]["number"] == 2


async def test_asking_twice_adds_one_edition(client, world):
    world.game("player")
    first, second = await refresh(client), await refresh(client)
    assert first.json()["edition"]["number"] == second.json()["edition"]["number"] == 1
    assert world.documents[service.identity(IDS["player"])].payload["count"] == 1


async def test_two_tabs_at_once_add_one_edition(client, world):
    world.game("player")

    async def the_other_tab():
        assert (await refresh(client)).status_code == 200

    world.meanwhile = the_other_tab
    got = await refresh(client)
    assert got.json()["edition"]["number"] == 1
    assert world.documents[service.identity(IDS["player"])].payload["count"] == 1
    assert len(world.asked) <= service.MAX_SCOUT_ATTEMPTS


async def test_only_the_newest_editions_are_kept(client, world):
    world.game("player")
    for round_number in range(service.KEPT_EDITIONS + 2):
        await page(client)
        world.game("player", kind="rodeo", cards=10)
    state = world.documents[service.identity(IDS["player"])].payload
    assert len(state["editions"]) == service.KEPT_EDITIONS
    assert state["editions"][-1]["number"] == state["count"]


# ── Whose rows ──────────────────────────────────────────────────────────────


async def test_signed_out_gets_nothing(client, world):
    world.game("player")
    assert (await read(client, None)).status_code == 401
    assert (await refresh(client, None)).status_code == 401
    assert world.documents == {}


async def test_a_person_is_shown_their_own_rows_and_nobody_elses(client, world):
    world.game("other", cards=40, topic="Sports", guess=20, answer=80)
    world.pairs("other", 30, verdict="b_better")
    world.game("player")
    mine = (await page(client))["edition"]
    assert mine["accuracy"]["overall"]["picks"] == 5
    assert [t["key"] for t in mine["accuracy"]["topics"]] == ["screen"]
    assert mine["taste"]["pairs"] == 0
    # The other account's document was never made by somebody else's visit.
    assert list(world.documents) == [service.identity(IDS["player"])]
    theirs = (await page(client, "other"))["edition"]
    assert theirs["accuracy"]["overall"]["picks"] == 40


async def test_every_read_names_the_account_it_is_for(client, world):
    """No statement the radar runs may select picks or games without saying whose.

    What a Daily or a bank card was made from is nobody's own, and is read by its key.
    """
    shared = {"guess_daily_editions", "guess_rodeo_cards"}
    world.game("player")
    world.pairs("player", 6)
    world.statements.clear()
    await page(client)
    assert world.statements
    for statement in world.statements:
        if {table.name for table in statement.get_final_froms()} <= shared:
            continue
        sql = str(statement.compile(compile_kwargs={"literal_binds": True}))
        assert (f"user_id = {IDS['player']}" in sql) or (f"'user:{IDS['player']}'" in sql), sql


async def test_the_reply_is_never_stored_by_a_browser(client, world):
    world.game("player")
    assert (await read(client)).headers["cache-control"] == "no-store"
    assert (await refresh(client)).headers["cache-control"] == "no-store"


async def test_a_deleted_accounts_radar_goes_with_it():
    """Account deletion removes documents by name. The radar's name is on its list."""
    source = (APP / "routes" / "auth.py").read_text()
    assert "probability_radar_service.identity(user_id)" in source
    assert auth.probability_radar_service is service


# ── The report: a model at most twice, the card always whole ────────────────


async def test_reading_writes_nothing_and_asks_no_model(client, world):
    world.game("player")
    for _ in range(3):
        assert (await read(client)).status_code == 200
    assert world.writes == 0 and world.asked == [] and world.documents == {}
    await page(client)
    writes, asked = world.writes, len(world.asked)
    for _ in range(3):
        assert (await read(client)).json()["refresh"] is False
    assert (world.writes, len(world.asked)) == (writes, asked)


async def test_with_the_setting_off_no_model_is_ever_asked(client, world, monkeypatch):
    """Off is how it ships: the plain report, whole, and no provider behind it."""
    monkeypatch.delenv(service.SCOUT_MODEL_ENV, raising=False)
    world.game("player")
    world.pairs("player", 6)
    assert (await read(client)).json()["refresh"] is True  # an edition is earned
    got = await page(client)
    scout = got["edition"]["scout"]
    assert scout["written_by"] == "plain" and scout["text"].endswith(".")
    assert got["refresh"] is False  # nothing is owed: the page does not ask again
    for _ in range(3):
        await page(client)
        await refresh(client)
    assert world.asked == []
    # Not even when something calls the writer directly.
    summary = world.documents[service.identity(IDS["player"])].payload["editions"][-1]["summary"]
    assert await service.write_scout_report(summary, number=1) is None
    assert world.asked == []


async def test_turned_on_later_an_edition_made_before_gets_its_report(client, world, monkeypatch):
    monkeypatch.delenv(service.SCOUT_MODEL_ENV, raising=False)
    world.game("player")
    assert (await page(client))["edition"]["scout"]["written_by"] == "plain"
    assert world.asked == []

    monkeypatch.setenv(service.SCOUT_MODEL_ENV, "true")
    assert (await read(client)).json()["refresh"] is True
    got = await page(client)
    assert got["edition"]["number"] == 1  # the same edition, not a new one
    assert got["edition"]["scout"] == {"text": GOOD_REPORT, "written_by": "model"}
    assert len(world.asked) == 1


@pytest.mark.parametrize(
    "value, on",
    [
        (None, False), ("", False), ("0", False), ("false", False), ("off", False),
        ("maybe", False), ("1", True), ("true", True), (" TRUE ", True), ("on", True),
        ("yes", True),
    ],
)
def test_the_setting_is_off_unless_it_plainly_says_on(monkeypatch, value, on):
    if value is None:
        monkeypatch.delenv(service.SCOUT_MODEL_ENV, raising=False)
    else:
        monkeypatch.setenv(service.SCOUT_MODEL_ENV, value)
    assert service.scout_model_on() is on


async def test_a_models_report_is_kept_and_never_asked_for_again(client, world):
    world.game("player")
    got = await page(client)
    assert got["edition"]["scout"] == {"text": GOOD_REPORT, "written_by": "model"}
    for _ in range(4):
        await page(client)
        await refresh(client)
    assert len(world.asked) == 1


async def test_the_model_is_sent_numbers_and_nothing_about_the_person(client, world):
    world.game("player")
    world.pairs("player", 6)
    await page(client)
    sent = " ".join(message["content"] for message in world.asked[0])
    for private in ("player@example.com", "Player", str(IDS["player"]), "fb-player", "made-up title"):
        assert private not in sent
    assert '"percent": 100' in sent


@pytest.mark.parametrize(
    "said",
    [
        RuntimeError("the model is down"),
        TimeoutError(),
        "",
        None,
        "You beat 97% of players. That is 3 times the average.",
        "One sentence only.",
    ],
    ids=["an error", "too slow", "nothing", "no client", "numbers it made up", "too short"],
)
async def test_the_card_is_whole_when_the_model_fails(client, world, said):
    world.game("player")
    world.model = [said, said]
    got = await page(client)
    edition = got["edition"]
    assert edition["scout"]["written_by"] == "plain"
    assert edition["scout"]["text"].startswith(
        "You're good at movies, TV and music. You get 100% right, and a coin flip gets 50%."
    )
    assert edition["accuracy"]["overall"]["percent"] == 100 and edition["bias"]


async def test_an_edition_saved_with_the_old_words_reads_in_the_new_ones(client, world):
    world.game("player")
    world.model = [None, None]
    await page(client)
    saved = world.edition("player")["scout"]
    old, saved["text"] = saved["text"], "Your sharpest topic is Movies, TV and music."
    assert (await read(client)).json()["edition"]["scout"] == {"text": old, "written_by": "plain"}
    # What a model wrote is read back as it was saved.
    saved["source"] = "model"
    assert (await read(client)).json()["edition"]["scout"]["text"] == saved["text"]


async def test_a_failed_report_is_tried_once_more_and_then_left_alone(client, world):
    world.game("player")
    world.model = [RuntimeError("down"), RuntimeError("still down")]
    first = await page(client)
    assert first["refresh"] is True and len(world.asked) == 1
    second = await page(client)
    assert second["refresh"] is False and len(world.asked) == 2
    for _ in range(3):
        await page(client)
        await refresh(client)
    assert len(world.asked) == service.MAX_SCOUT_ATTEMPTS == 2
    assert world.edition("player")["scout"]["source"] == "plain"


async def test_a_second_try_that_works_replaces_the_plain_report(client, world):
    world.game("player")
    world.model = [RuntimeError("down")]
    assert (await page(client))["edition"]["scout"]["written_by"] == "plain"
    assert (await page(client))["edition"]["scout"] == {"text": GOOD_REPORT, "written_by": "model"}


async def test_each_edition_gets_its_own_report(client, world):
    world.game("player")
    await page(client)
    world.game("player", kind="rodeo", cards=10)
    world.model = ["Edition two has its own words. They are new."]
    got = await page(client)
    assert got["edition"]["number"] == 2
    assert got["edition"]["scout"]["text"] == "Edition two has its own words. They are new."
    assert len(world.asked) == 2


async def test_the_model_call_is_registered_and_bounded():
    assert "radar_scout_report" in TASKS
    tree = ast.parse((APP / "services" / "probability_radar_service.py").read_text())
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "complete_chat"
    ]
    assert len(calls) == 1
    kwargs = {k.arg: getattr(k.value, "value", None) for k in calls[0].keywords}
    assert kwargs["max_retries"] == 0 and kwargs["max_output_tokens"] <= 200


# ── Could not be read ───────────────────────────────────────────────────────


async def test_a_radar_that_cannot_be_read_is_an_error_not_an_empty_one(client, world):
    world.game("player")
    await page(client)
    world.unreadable = True
    for got in (await read(client), await refresh(client)):
        assert got.status_code == 503
        assert got.json()["detail"] == "Could not load your radar. Try again in a minute."
    world.unreadable = False
    assert (await read(client)).json()["edition"]["number"] == 1


async def test_counts_that_cannot_be_read_are_an_error_too(client, world, monkeypatch):
    async def broken(*_args, **_kw):
        raise RuntimeError("connection reset")

    monkeypatch.setattr(service, "load_counts", broken)
    assert (await read(client)).status_code == 503
    assert (await refresh(client)).status_code == 503
    assert world.documents == {}


# ── Three live markets ──────────────────────────────────────────────────────


def a_pool() -> list[rules.PoolCard]:
    pool = []
    for n, topic in ((31, "entertainment"), (32, "entertainment"), (33, "sports"), (20, "entertainment")):
        card = {
            "market_id": n,
            "title": f"Who wins the made-up prize {n}?",
            "kind": rules.NAMED,
            "options": [
                {"id": f"o{n}1", "label": f"Made-up name {n}", "percent": 55},
                {"id": f"o{n}2", "label": "Somebody else", "percent": 30},
            ],
            "category": topic,
            "llm_sport_category": topic,
            "image_url": None,
            "resolution_date": None,
        }
        profile = {
            "topic": topic, "geography": "us", "story_key": f"s{n}", "entities": [],
            "stakes": 3, "breadth": 4, "oddity": 4, "junk_flags": [],
        }
        pool.append(rules.PoolCard(card, rules.make_leg(card, profile, volume_24h=1000)))
    yes_no = {
        "market_id": 34,
        "title": "Will the made-up film open this year?",
        "kind": rules.YES_NO,
        "options": rules.yes_no_options(38),
        "category": "entertainment",
        "llm_sport_category": "entertainment",
        "image_url": None,
        "resolution_date": None,
    }
    profile = {
        "topic": "entertainment", "geography": "us", "story_key": "s34", "entities": [],
        "stakes": 3, "breadth": 4, "oddity": 4, "junk_flags": [],
    }
    pool.append(rules.PoolCard(yes_no, rules.make_leg(yes_no, profile, volume_24h=900)))
    return pool


async def test_three_live_markets_from_the_persons_topics(client, world, monkeypatch):
    world.game("player")  # five film calls, on markets 20 to 24
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), a_pool()))
    got = (await page(client))["wheelhouse"]
    # Market 20 was played already. Sports is not this person's topic.
    assert [(c["market_id"], c["answer"], c["percent"], c["href"]) for c in got] == [
        (31, "Made-up name 31", 55, "/futures/31"),
        (32, "Made-up name 32", 55, "/futures/32"),
        (34, None, 38, "/futures/34"),
    ]
    assert {c["topic_label"] for c in got} == {"Movies, TV and music"}


def film_pool(*markets: int) -> list[rules.PoolCard]:
    pool = []
    for n in markets:
        card = {
            "market_id": n,
            "title": f"Who wins the made-up prize {n}?",
            "kind": rules.NAMED,
            "options": [
                {"id": f"o{n}1", "label": f"Made-up name {n}", "percent": 55},
                {"id": f"o{n}2", "label": "Somebody else", "percent": 30},
            ],
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "image_url": None,
            "resolution_date": None,
        }
        profile = {
            "topic": "entertainment", "geography": "us", "story_key": f"s{n}", "entities": [],
            "stakes": 3, "breadth": 4, "oddity": 4, "junk_flags": [],
        }
        pool.append(rules.PoolCard(card, rules.make_leg(card, profile, volume_24h=1000)))
    return pool


# Found by the Checker on the first head. A Rodeo or Showdown answer is saved under
# its card number ("srv-4501"), and the website puts that number in the market field
# too. The card's market is a different number (80001). Reading 4501 as a market let
# the market just played come straight back as a recommendation.
@pytest.mark.parametrize("kind", ["rodeo", "showdown"])
async def test_a_market_just_played_in_the_rodeo_or_a_showdown_is_not_offered_back(
    client, world, monkeypatch, kind
):
    world.bank(4501, 80001)
    for card in range(4502, 4511):
        world.bank(card, 70000 + card)
    world.game("player", kind=kind, served=list(range(4501, 4511)))
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(80001, 90001, 90002, 90003)))
    got = (await page(client))["wheelhouse"]
    assert [card["market_id"] for card in got] == [90001, 90002, 90003]
    seen = world.edition("player")["seen"]
    assert 80001 in seen and len(seen) == 10
    assert not set(seen) & set(range(4501, 4511))  # no card number is kept as a market


async def test_a_card_number_never_hides_the_market_that_shares_it(client, world, monkeypatch):
    world.bank(4501, 80001)
    world.game("player", kind="rodeo", served=[4501, 4501])  # the same card twice
    # Market 4501 is a different thing from card 4501, and it was never played.
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(4501, 80001, 90001, 90002)))
    got = (await page(client))["wheelhouse"]
    assert [card["market_id"] for card in got] == [4501, 90001, 90002]
    assert world.edition("player")["seen"] == [80001]


async def test_a_run_saved_long_before_counts_as_played_too(client, world, monkeypatch):
    """Plays saved before this change carry the card number as well; they are read the same way."""
    world.bank(4501, 80001)
    world.bank(4502, 80002)
    world.game("player", kind="rodeo", day=date(2030, 11, 2), served=[4501, 4502])
    assert (await page(client))["edition"]["number"] == 1
    world.game("player")  # today's Daily earns Edition 2; its own cards name markets 20 to 24
    monkeypatch.setattr(
        rounds, "_pool", (time.monotonic(), film_pool(80001, 20, 80002, 90001, 90002, 90003))
    )
    got = await page(client)
    assert got["edition"]["number"] == 2
    assert [card["market_id"] for card in got["wheelhouse"]] == [90001, 90002, 90003]


async def test_a_card_that_is_gone_or_about_a_game_names_no_market(client, world, monkeypatch):
    world.bank(4502, None)  # a card about a game, not a market
    world.game("player", kind="showdown", served=[4501, 4502])  # 4501 is no longer in the bank
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(4501, 4502, 90001)))
    got = await page(client)
    assert world.edition("player")["seen"] == []
    assert [card["market_id"] for card in got["wheelhouse"]] == [4501, 4502, 90001]


async def test_no_cards_in_hand_means_no_markets_and_no_waiting(client, world, monkeypatch):
    world.game("player")
    warmed = []
    monkeypatch.setattr(service, "_warm_pool", lambda: warmed.append(1))

    async def never(*_a, **_k):
        raise AssertionError("the page must not wait for the cards")

    monkeypatch.setattr(rounds, "load_pool", never)
    got = await page(client)
    assert got["wheelhouse"] == [] and got["edition"]["number"] == 1
    assert warmed


async def test_the_cards_are_asked_for_at_most_once_a_minute(monkeypatch):
    """A read that finds no cards starts one background try, then leaves it alone."""
    tries = []
    clock = [1000.0]

    async def failing():
        tries.append(1)
        raise RuntimeError("made-up: the cards cannot be read")

    monkeypatch.setattr(rounds, "load_pool", failing)
    monkeypatch.setattr(service, "_now", lambda: clock[0])
    monkeypatch.setattr(service._Warm, "task", None)
    monkeypatch.setattr(service._Warm, "tried_at", None)

    async def ask():
        service._warm_pool()
        await service._Warm.task  # a failure is noted, never raised

    await ask()
    for _ in range(5):
        await ask()
    assert len(tries) == 1

    clock[0] += service.WARM_EVERY_S - 1
    await ask()
    assert len(tries) == 1

    clock[0] += 2
    await ask()
    assert len(tries) == 2


async def test_a_try_still_under_way_is_not_started_twice(monkeypatch):
    started = []
    gate = asyncio.Event()

    async def slow():
        started.append(1)
        await gate.wait()

    clock = [50.0]
    monkeypatch.setattr(rounds, "load_pool", slow)
    monkeypatch.setattr(service, "_now", lambda: clock[0])
    monkeypatch.setattr(service._Warm, "task", None)
    monkeypatch.setattr(service._Warm, "tried_at", None)

    service._warm_pool()
    await asyncio.sleep(0)
    clock[0] += service.WARM_EVERY_S * 3
    service._warm_pool()
    await asyncio.sleep(0)
    assert started == [1]
    gate.set()
    await service._Warm.task


# ── Not part of the feed ────────────────────────────────────────────────────


def test_the_feed_cannot_reach_the_radar():
    """`GET /api/feed` never asks a model. The radar is not even imported there."""
    for name in ("feed.py", "feed_prices.py"):
        source = (APP / "routes" / name).read_text()
        assert "probability_radar" not in source, name
    reached = [route.path for route in app.routes if "radar" in getattr(route, "path", "")]
    assert sorted(reached) == ["/api/radar/chances", READ, REFRESH, "/api/radar/skill"]


# ── Version 2: niches, blind spots and why a market is offered ──────────────


def facts(*keys: str, entities=(), oddity: int = 1) -> dict:
    return {"niches": list(keys), "entities": list(entities), "oddity": oddity}


async def test_a_specific_edition_leads_with_what_it_found(client, world, monkeypatch):
    world.facts = {n: facts("area:awards", entities=[7]) for n in range(20, 26)}
    world.names = {7: "Velta Cloud"}
    world.game("player", cards=6)
    pool = film_pool(90001, 90002)
    pool[1] = rules.PoolCard(
        pool[1].card, pool[1].leg, {"facts": facts("area:awards"), "moves": {"o900021": 9}}
    )
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), pool))
    got = await page(client)
    edition = got["edition"]
    assert edition["lead"]["title"] == "You're strong on Velta Cloud. You guess favorites too low."
    assert edition["lead"]["basis"] == "Right on 6 of 6. Favorites: 10 points too low on average, over 6 guesses."
    # The same six guesses are not told a second time as awards shows.
    assert [e["key"] for e in edition["specific_edges"]] == ["name:7"]
    assert edition["blind_spots"] == [
        {"key": "band:favorites", "label": "Favorites", "line": "10 points too low on average · 6 guesses", "picks": 6}
    ]
    assert [(c["market_id"], c["why"]) for c in got["wheelhouse"]] == [
        (90002, "Up 9 points in the last day. You got 6 of 6 right on awards shows."),
        (90001, "You're beating a coin flip on movies, TV and music, over 6 guesses."),
    ]
    # Everything from before is still there, for a page or an app that knows no more.
    assert edition["takeaway"]["title"] == "You're good at movies, TV and music."
    assert {row["key"] for row in edition["accuracy"]["topics"]} == {"screen"}
    assert got["refresh"] is False


async def test_a_sparse_edition_claims_nothing(client, world):
    world.facts = {n: facts("area:awards") for n in range(20, 24)}
    world.game("player", cards=4)
    edition = (await page(client))["edition"]
    assert (edition["lead"], edition["specific_edges"], edition["blind_spots"]) == (None, [], [])
    assert edition["takeaway"]["title"] == "You're just getting started."


async def test_one_persons_niches_are_never_anothers(client, world):
    world.facts = {n: facts("area:awards", entities=[7]) for n in range(20, 30)}
    world.names = {7: "Velta Cloud"}
    world.game("other", cards=10)
    world.pairs("other", 6, a=20, b=21)
    world.game("player", cards=2)
    edition = (await page(client))["edition"]
    assert (edition["lead"], edition["specific_edges"], edition["blind_spots"]) == (None, [], [])
    kept = world.edition("player")
    assert "Velta Cloud" in str(kept["specific"]["known"]) and kept["specific"]["known"][0]["of"] == 2
    assert sorted(kept["seen"]) == [20, 21]


async def test_a_market_from_the_daily_is_not_offered_back(client, world, monkeypatch):
    """A Daily answer is saved without its market. The Daily itself knows which it was."""
    world.plays_the_daily("player", TODAY, {"e1": [90001], "h2": [90002, 90003], "s3": []})
    monkeypatch.setattr(
        rounds, "_pool", (time.monotonic(), film_pool(90001, 90002, 90003, 90004, 90005))
    )
    got = await page(client)
    assert [c["market_id"] for c in got["wheelhouse"]] == [90004, 90005]
    assert sorted(world.edition("player")["seen"]) == [90001, 90002, 90003]


async def test_what_was_played_since_the_edition_is_not_offered_back(client, world, monkeypatch):
    world.game("player")
    monkeypatch.setattr(
        rounds, "_pool", (time.monotonic(), film_pool(90001, 90002, 90003, 90004, 90005, 90006))
    )
    assert [c["market_id"] for c in (await page(client))["wheelhouse"]] == [90001, 90002, 90003]
    # Three guesses and one pair later: too little for another edition.
    world.bank(4501, 90001)
    world.game("player", kind="rodeo", served=[4501])
    world.pairs("player", 1, a=90002, b=90003)
    got = (await read(client)).json()
    assert got["edition"]["number"] == 1
    assert [c["market_id"] for c in got["wheelhouse"]] == [90004, 90005, 90006]
    # What somebody else played says nothing about this person.
    world.game("other", kind="rodeo", served=[4501])
    world.pairs("other", 1, a=90004, b=90005)
    assert (await read(client)).json()["wheelhouse"] == got["wheelhouse"]


async def test_no_market_is_offered_when_what_was_played_cannot_be_read(client, world, monkeypatch):
    world.game("player")
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(90001, 90002)))
    assert len((await page(client))["wheelhouse"]) == 2

    async def broken(*_a, **_k):
        raise RuntimeError("connection reset")

    monkeypatch.setattr(service, "markets_behind", broken)
    got = await read(client)
    assert got.status_code == 200 and got.json()["wheelhouse"] == []
    assert got.json()["edition"]["number"] == 1


def as_saved_before(world, who: str = "player") -> dict:
    """The newest edition as the version before this one saved it."""
    edition = world.edition(who)
    for key in ("specific", "seen_at", "first_tries"):
        edition.pop(key, None)
    edition["seen"] = edition["seen"][:1]
    return edition


async def test_an_edition_from_before_niches_is_given_them_once(client, world, monkeypatch):
    world.facts = {n: facts("area:awards") for n in range(20, 26)}
    world.game("player", cards=6)
    before = copy.deepcopy((await page(client))["edition"])
    old = as_saved_before(world)
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(20, 21, 25, 90001)))
    first = (await read(client)).json()
    # A read changes nothing, asks for the refresh, and already offers nothing played.
    assert "specific" not in old and first["refresh"] is True
    assert first["edition"]["specific_edges"] == first["edition"]["blind_spots"] == []
    assert first["edition"]["lead"] is None and first["edition"]["takeaway"]
    assert [c["market_id"] for c in first["wheelhouse"]] == [90001]
    asked = len(world.asked)
    after = (await refresh(client)).json()
    assert after["refresh"] is False and after["edition"] == before
    assert [e["key"] for e in after["edition"]["specific_edges"]] == ["area:awards"]
    assert sorted(world.edition("player")["seen"]) == list(range(20, 26))
    assert len(world.asked) == asked  # no model was asked for it
    writes = world.writes
    await refresh(client)
    assert world.writes == writes


async def test_guesses_made_after_an_old_edition_do_not_get_into_it(client, world):
    world.facts = {n: facts("area:awards") for n in range(20, 30)}
    world.game("player", cards=6)
    await page(client)
    assert len(world.edition("player")["specific"]["strong"]) == 1
    old = as_saved_before(world)
    old["unlocked_at"] = "2020-01-01T00:00:00+00:00"  # before anything was played
    got = (await refresh(client)).json()
    assert got["edition"]["specific_edges"] == [] and got["refresh"] is False
    assert world.edition("player")["specific"]["strong"] == []
    # They still are markets this person has played.
    assert sorted(world.edition("player")["seen"]) == [20, 21, 22, 23, 24, 25]


async def test_niches_that_cannot_be_read_cost_nothing_else(client, world, monkeypatch):
    async def broken(*_a, **_k):
        raise RuntimeError("statement timeout")

    whole = niche_facts.load_facts
    monkeypatch.setattr(niche_facts, "load_facts", broken)
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(20, 90001)))
    world.game("player")
    got = await page(client)
    assert got["edition"]["number"] == 1 and got["edition"]["specific_edges"] == []
    assert [c["market_id"] for c in got["wheelhouse"]] == [90001]
    # It is tried again on later visits, but not for ever.
    for _ in range(5):
        got = await page(client)
    assert world.edition("player")["specific"] == {"tries": service.MAX_SPECIFIC_TRIES}
    assert got["refresh"] is False
    # The next edition starts afresh.
    monkeypatch.setattr(niche_facts, "load_facts", whole)
    world.game("player", kind="rodeo", day=TODAY, cards=10)
    await page(client)
    assert "strong" in world.edition("player")["specific"]


async def test_a_failed_read_of_what_was_played_does_not_cost_the_edition(client, world, monkeypatch):
    async def broken(*_a, **_k):
        raise RuntimeError("connection reset")

    whole = service.load_played
    monkeypatch.setattr(service, "load_played", broken)
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(20, 90001)))
    world.facts = {n: facts("area:awards") for n in range(20, 26)}
    world.game("player", cards=6)
    got = await page(client)
    assert got["edition"]["number"] == 1 and got["edition"]["takeaway"]["bars"][0]["percent"] == 100
    assert got["edition"]["specific_edges"] == [] and got["wheelhouse"] == []
    assert got["refresh"] is True
    # The next visit puts it right.
    monkeypatch.setattr(service, "load_played", whole)
    got = await page(client)
    assert got["edition"]["number"] == 1 and got["refresh"] is False
    assert [e["key"] for e in got["edition"]["specific_edges"]] == ["area:awards"]
    assert [c["market_id"] for c in got["wheelhouse"]] == [90001]


async def test_no_edition_is_made_while_a_retry_cannot_be_told_from_a_first_guess(client, world, monkeypatch):
    async def broken(*_a, **_k):
        raise RuntimeError("connection reset")

    whole = service.markets_behind
    monkeypatch.setattr(service, "markets_behind", broken)
    world.game("player")
    assert (await refresh(client)).status_code == 503
    waiting = await read(client)
    assert waiting.status_code == 200 and waiting.json()["edition"] is None
    assert waiting.json()["refresh"] is True and world.documents == {}
    monkeypatch.setattr(service, "markets_behind", whole)
    assert (await page(client))["edition"]["number"] == 1


# ── Only the first guess on a market counts ─────────────────────────────────


def one_right_in_five_then_the_misses_again(world) -> None:
    """Five markets, one called right. Then the four misses again, all right: their
    numbers had been shown by then. Counting those too makes 5 of 9, or 56%."""
    world.facts = {n: facts("area:awards", entities=[7]) for n in range(20, 34)}
    world.names = {7: "Velta Cloud"}
    world.game("player", cards=1, first=20)
    world.game("player", kind="showdown", cards=4, first=21, guess=30)
    world.game("player", kind="showdown", cards=4, first=21)


def boasts(got: dict) -> list[str]:
    """Everything on the page that says this person is good at guessing something."""
    said = json.dumps(got)
    return [w for w in ("56%", "beating a coin flip", "You're good", "You're best") if w in said]


async def every_guess(world) -> list[dict]:
    return await service.load_answers(Session(world), IDS["player"])


async def test_a_second_try_at_a_missed_market_never_counts(client, world, monkeypatch):
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(90001, 90002)))
    one_right_in_five_then_the_misses_again(world)
    counted_twice = radar.topic_accuracy(await every_guess(world))["overall"]
    assert (counted_twice["picks"], counted_twice["percent"]) == (9, 56)
    got = await page(client)
    overall = got["edition"]["accuracy"]["overall"]
    assert (overall["picks"], overall["percent"]) == (5, 20)
    assert sum(row["picks"] for row in got["edition"]["bias"]) == 5
    assert boasts(got) == [] and len(got["wheelhouse"]) == 2
    # The model is shown the same numbers.
    assert '"percent": 20' in str(world.asked) and "56" not in str(world.asked)


async def test_a_good_guess_on_a_new_market_does_count(client, world, monkeypatch):
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(90001, 90002)))
    one_right_in_five_then_the_misses_again(world)
    world.game("player", kind="showdown", cards=4, first=30)
    got = await page(client)
    overall = got["edition"]["accuracy"]["overall"]
    assert (overall["picks"], overall["percent"]) == (9, 56)
    assert "beating a coin flip" in " ".join(card["why"] for card in got["wheelhouse"])


async def saved_with_retries_counted(world, client) -> dict:
    """An edition as the version before this one saved it, second tries and all."""
    world.pairs("player", 6)  # Sports and world cards, half of them called fun
    await page(client)
    old = as_saved_before(world)
    old["summary"] |= radar.guess_numbers(await every_guess(world))
    earlier = copy.deepcopy(old["summary"])
    for row in (*earlier["accuracy"]["topics"], *earlier["taste"]["topics"]):
        row["percent"] = 10
    old["summary"]["delta"] = radar.edition_delta(earlier, old["summary"])
    assert {move["kind"] for move in old["summary"]["delta"]} == {"accuracy", "taste"}
    old["scout"] |= {"text": "You got to 56%.", "source": "model"}
    return old


async def test_an_old_edition_that_counted_retries_is_put_right(client, world, monkeypatch):
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(90001, 90002)))
    monkeypatch.setenv(service.SCOUT_MODEL_ENV, "false")
    one_right_in_five_then_the_misses_again(world)
    old = await saved_with_retries_counted(world, client)
    first = (await read(client)).json()
    assert first["edition"]["accuracy"]["overall"]["percent"] == 56 and first["refresh"] is True
    # Before it is put right, no market is offered for a skill it may not show.
    assert [c for c in first["wheelhouse"] if "coin flip" in c["why"]] == []
    assert len(first["wheelhouse"]) == 2
    got = await page(client)
    overall = got["edition"]["accuracy"]["overall"]
    assert (got["edition"]["number"], overall["picks"], overall["percent"]) == (1, 5, 20)
    assert boasts(got) == [] and got["refresh"] is False
    # What was said about those guesses goes. The pairs were counted right all along.
    saved = world.edition("player")
    assert saved["scout"]["source"] == service.PLAIN and "56" not in saved["scout"]["text"]
    assert {move["kind"] for move in saved["summary"]["delta"]} == {"taste"}
    assert saved["summary"]["taste"] == old["summary"]["taste"]


async def test_no_model_is_asked_about_numbers_that_count_retries(client, world, monkeypatch):
    async def broken(*_a, **_k):
        raise RuntimeError("connection reset")

    monkeypatch.setenv(service.SCOUT_MODEL_ENV, "false")
    one_right_in_five_then_the_misses_again(world)
    old = await saved_with_retries_counted(world, client)
    old["scout"]["source"] = service.PLAIN
    monkeypatch.setenv(service.SCOUT_MODEL_ENV, "true")
    whole = service.markets_behind
    monkeypatch.setattr(service, "markets_behind", broken)
    got = await page(client)
    assert got["edition"]["number"] == 1 and got["refresh"] is True and world.asked == []
    monkeypatch.setattr(service, "markets_behind", whole)
    await page(client)
    assert len(world.asked) == 1 and '"percent": 20' in str(world.asked)


async def test_an_edition_that_counted_right_only_gains_its_niches_later(client, world, monkeypatch):
    async def broken(*_a, **_k):
        raise RuntimeError("statement timeout")

    world.game("player", kind="rodeo", cards=6, first=60, guess=30)
    await page(client)
    whole = niche_facts.load_facts
    monkeypatch.setattr(niche_facts, "load_facts", broken)
    one_right_in_five_then_the_misses_again(world)
    world.game("player", kind="showdown", cards=6, first=40)
    second = (await page(client))["edition"]
    kept = copy.deepcopy(world.edition("player"))
    assert second["number"] == 2 and kept["scout"]["source"] == "model"
    assert [move["kind"] for move in kept["summary"]["delta"]] == ["accuracy"]
    # Second tries are among its rows, but they never were in its numbers.
    monkeypatch.setattr(niche_facts, "load_facts", whole)
    await page(client)
    now = world.edition("player")
    assert "strong" in now["specific"] and "strong" not in kept["specific"]
    assert (now["summary"], now["scout"]) == (kept["summary"], kept["scout"])


async def test_a_change_in_how_guesses_are_counted_is_not_told_as_a_move(client, world, monkeypatch):
    monkeypatch.setenv(service.SCOUT_MODEL_ENV, "false")
    one_right_in_five_then_the_misses_again(world)
    await saved_with_retries_counted(world, client)
    world.game("player", kind="showdown", cards=12, first=40, guess=30)
    second = (await page(client))["edition"]
    assert second["number"] == 2 and {move["kind"] for move in second["delta"]} == {"taste"}
    assert "right on" not in second["delta_line"]
    world.game("player", kind="showdown", cards=20, first=60)
    third = (await page(client))["edition"]
    assert third["number"] == 3 and third["delta_line"].startswith("Since Edition 2, you went from 6% to")


def long_ago(world, days: int = 400) -> None:
    """Everything played so far was played long ago."""
    with world.sessions() as s:
        then = datetime.now(UTC) - timedelta(days=days)
        s.execute(update(GuessUserAnswer).values(answered_at=then))
        s.execute(update(RankingGrade).values(graded_at=then))
        s.commit()


async def test_a_market_played_long_ago_is_never_offered_again(client, world, monkeypatch):
    """However much was played since: each edition adds to what the last one kept."""
    monkeypatch.setattr(service, "MAX_ANSWERS", 5)
    monkeypatch.setattr(service, "MAX_PICKS", 1)
    world.bank(4501, 90001)
    world.game("player", kind="rodeo", served=[4501])
    world.pairs("player", 1, a=90002, b=90003)
    world.pairs("player", 3, a=11, b=12)
    monkeypatch.setattr(
        rounds, "_pool", (time.monotonic(), film_pool(90001, 90002, 90003, 90004))
    )
    world.game("player", kind="showdown", cards=20)
    got = await page(client)
    assert [c["market_id"] for c in got["wheelhouse"]] == [90004]
    long_ago(world)
    old = world.edition("player")
    old["seen_at"] = (datetime.now(UTC) - timedelta(days=30)).isoformat()
    # A read asks for what is new, and takes the rest from the edition.
    world.statements.clear()
    assert [c["market_id"] for c in (await read(client)).json()["wheelhouse"]] == [90004]
    asked = [str(st) for st in world.statements if "guess_user_answers.card_id" in str(st)]
    assert asked and all("answered_at >= " in sql for sql in asked)
    assert {90001, 90002, 90003} <= set(old["seen"])
    # And so does the next edition.
    world.game("player", kind="showdown", cards=20)
    got = await page(client)
    assert got["edition"]["number"] == 2
    assert {90001, 90002, 90003} <= set(world.edition("player")["seen"])
    assert [c["market_id"] for c in got["wheelhouse"]] == [90004]


async def test_a_game_saved_while_an_edition_is_made_is_not_missed(client, world, monkeypatch):
    """What was played is read as of before the reading began, never as of the save."""
    started = datetime.now(UTC)
    slow = service.load_played

    async def slower(*args, **kw):
        got = await slow(*args, **kw)
        await asyncio.sleep(0.05)
        world.done = datetime.now(UTC)
        return got

    monkeypatch.setattr(service, "load_played", slower)
    world.game("player")
    await page(client)
    kept = datetime.fromisoformat(world.edition("player")["seen_at"])
    assert started <= kept < world.done


async def test_a_card_waiting_to_be_guessed_is_not_given_away(client, world, monkeypatch):
    """The radar prints a market's number. Today's Daily, and a pair that was dealt and
    not yet guessed, must not find theirs there."""
    world.game("player", day=date(2031, 3, 3))
    world.daily(TODAY, {"e1": [90001]})
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(90001, 90002, 90003)))
    assert [c["market_id"] for c in (await page(client))["wheelhouse"]] == [90002, 90003]
    dealt = {**rounds._blank_state(), "seen": [90002]}
    world.documents[rounds.identity(IDS["player"])] = SimpleNamespace(payload=dealt, generation=1)
    assert [c["market_id"] for c in (await read(client)).json()["wheelhouse"]] == [90003]
    # Somebody else's round is theirs alone.
    world.game("other", day=date(2031, 3, 3))
    assert [c["market_id"] for c in (await page(client, "other"))["wheelhouse"]] == [90002, 90003]

    async def broken(*_a, **_k):
        raise rounds.RoundUnavailable("connection reset")

    monkeypatch.setattr(rounds, "load_state", broken)
    got = await read(client)
    assert got.status_code == 200 and got.json()["wheelhouse"] == []


def dealt_in_the_arena(world, who: str, pairs=(), offered=()) -> None:
    """What the Arena keeps for one account: its newest pairs, and every card dealt."""
    profile = arena._default_profile()
    profile["served_duels"] = {
        f"duel-{a}-{b}": {
            "duel_id": f"duel-{a}-{b}",
            "card_a": {"id": a, "title": "A made-up title"},
            "card_b": {"id": b, "title": "Another made-up title"},
            "is_practice": True,
            "requested_free_play": True,
        }
        for a, b in pairs
    }
    profile["offered_card_ids"] = list(offered)
    world.documents[arena.profile_identity(IDS[who])] = SimpleNamespace(
        payload=profile, generation=1
    )


@pytest.mark.parametrize(
    "dealt",
    [{"pairs": [(90001, 90002)]}, {"offered": [90001, 90002]}],
    ids=["one of the newest pairs", "a pair left open for long"],
)
async def test_an_open_practice_pair_is_not_given_away(client, world, monkeypatch, dealt):
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(90001, 90002, 90003)))
    world.game("player")
    world.game("other")
    dealt_in_the_arena(world, "player", **dealt)
    # Nothing was ever dealt to them in a friends round.
    assert rounds.identity(IDS["player"]) not in world.documents
    for got in (await page(client), (await read(client)).json()):
        assert [c["market_id"] for c in got["wheelhouse"]] == [90003]
    # Once judged it was played, which keeps it out for good.
    world.pairs("player", 1, a=90001, b=90002)
    assert [c["market_id"] for c in (await page(client))["wheelhouse"]] == [90003]
    # Somebody else's pair is theirs alone.
    assert len((await page(client, "other"))["wheelhouse"]) == 3


async def test_no_market_is_offered_when_the_arena_cannot_be_read(client, world, monkeypatch):
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(90001, 90002, 90003)))
    world.game("player")
    assert len((await page(client))["wheelhouse"]) == 3

    async def unreadable(*_a, **_k):
        return EnvelopeRead(UNAVAILABLE, "durable", error="connection reset")

    monkeypatch.setattr(arena, "read_snapshot", unreadable)
    got = await read(client)
    assert got.status_code == 200 and got.json()["wheelhouse"] == []
    assert got.json()["edition"]["number"] == 1


async def test_a_staged_practice_card_hides_no_market(client, world, monkeypatch):
    """Staged and stand-in cards have made-up numbers, which are nobody's market."""
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(90001)))
    world.game("player")
    dealt_in_the_arena(world, "player", pairs=[(800_000_001, "draft-1")], offered=[800_000_001])
    assert [c["market_id"] for c in (await page(client))["wheelhouse"]] == [90001]


async def test_niches_worked_out_late_do_not_land_on_another_edition(client, world, monkeypatch):
    world.facts = {n: facts("area:awards") for n in range(20, 40)}
    world.game("player", cards=6)
    await page(client)
    as_saved_before(world)
    who = service.identity(IDS["player"])

    def changed(change) -> None:
        held = world.documents[who]
        payload = copy.deepcopy(held.payload)
        change(payload)
        world.documents[who] = dataclasses.replace(
            held, payload=payload, generation=held.generation + 1
        )

    async def meanwhile():
        # Another tab adds the next edition, without niches, while this one works.
        def one_more(payload):
            payload["editions"].append({**payload["editions"][-1], "number": 2})
            payload["count"] = 2

        changed(one_more)

    world.meanwhile = meanwhile
    await refresh(client)
    assert "specific" not in world.edition("player")
    assert world.edition("player")["number"] == 2

    # Another tab gives it its niches first: they are not written a second time.
    async def first():
        theirs = {"strong": [], "by": "the other tab"}
        changed(lambda payload: payload["editions"][-1].update(specific=theirs))

    world.meanwhile = first
    await refresh(client)
    assert world.edition("player")["specific"] == {"strong": [], "by": "the other tab"}


async def test_pairs_judged_after_an_old_edition_do_not_get_into_it(client, world):
    world.facts = {n: facts("area:awards") for n in (*range(20, 30), 11)}
    world.game("player", cards=4)
    await page(client)
    as_saved_before(world)
    for a in range(20, 25):
        world.pairs("player", 1, a=a, b=999)
    with world.sessions() as s:
        s.execute(update(RankingGrade).values(graded_at=datetime.now(UTC) + timedelta(hours=1)))
        s.commit()
    await refresh(client)
    assert world.edition("player")["number"] == 1
    assert world.edition("player")["specific"]["liked"] == []
    assert {20, 24, 999} <= set(world.edition("player")["seen"])


async def test_the_short_limit_of_the_document_read_does_not_cut_the_rest(client, world, monkeypatch):
    """Reading the document limits its transaction to two seconds, so it is ended first."""
    order = []
    real_state, real_played, real_rollback = service.load_state, service.load_played, Session.rollback

    async def state(*a, **k):
        order.append("document")
        return await real_state(*a, **k)

    async def played(*a, **k):
        order.append("played")
        return await real_played(*a, **k)

    async def rollback(self):
        order.append("ended")
        await real_rollback(self)

    monkeypatch.setattr(service, "load_state", state)
    monkeypatch.setattr(service, "load_played", played)
    monkeypatch.setattr(Session, "rollback", rollback)
    monkeypatch.setattr(rounds, "_pool", (time.monotonic(), film_pool(90001)))
    world.game("player")
    await page(client)
    await read(client)
    assert order.count("played") == 3
    for index, step in enumerate(order):
        if step == "played":
            assert order[index - 1] == "ended", order


async def test_what_is_stored_with_a_market_is_read_from_its_own_row():
    """The real reads, on set rows: which columns are asked for, and what is made of them."""
    asked = []

    class Rows:
        def __init__(self, *answers) -> None:
            self.answers = list(answers)

        async def execute(self, statement):
            asked.append(str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})))
            rows = self.answers.pop(0)
            return SimpleNamespace(all=lambda: rows)

    stored = {"schema_version": 2, "topic": "sports", "subtopic": "basketball", "stakes": 2, "oddity": 4}
    links = {"title": [7], "options": [8]}
    rows = [
        (31, "duel", "basketball", "championship", "NBA", stored, links),
        (32, None, None, "basketball", None, stored, None),
        (33, "claim", "basketball", "x", "NBA", {**stored, "schema_version": 1}, {"title": "7"}),
        (34, None, "golf", "championship", None, {"schema_version": 2, "topic": "sports"}, None),
    ]
    got = await REAL_LOAD_FACTS(Rows(rows), [33, 31, 32, 31, 34])
    assert got == {
        31: facts("area:nba", "area:basketball", "odd:odd", "shape:duel", entities=[7], oddity=4),
        32: facts("area:basketball", "odd:odd", oddity=4),
        33: facts("shape:duel") | {"niches": []},  # an older kind of profile says nothing
        34: facts("area:golf"),
    }
    assert "IN (31, 32, 33, 34)" in asked[0]
    for column in ("market_type", "llm_sport_category", "llm_league", "'discover_llm'", "'cu_entity_links'"):
        assert column in asked[0]
    assert await REAL_LOAD_NAMES(Rows([(7, "Orrin Vale"), (8, None)]), {8, 7}) == {7: "Orrin Vale", 8: ""}
    assert await REAL_LOAD_FACTS(Rows(), []) == {} == await REAL_LOAD_NAMES(Rows(), [])


async def test_only_the_newest_edition_keeps_what_was_played(client, world):
    for round_ in range(3):
        world.game("player", kind="showdown", cards=10)
        assert (await page(client))["edition"]["number"] == round_ + 1
    editions = world.documents[service.identity(IDS["player"])].payload["editions"]
    assert ["seen" in edition for edition in editions] == [False, False, True]


async def test_the_markets_behind_each_kind_of_answer(world):
    world.bank(4501, 80001)
    world.bank(4502, None)  # about a game
    world.daily(TODAY, {"e1": [31, 32, 31], "h2": [True, 0, "9"]})
    kinds = [
        ("rodeo", "srv-4501", 4501, (80001,)),
        ("showdown", " SRV-4501 ", 77, (80001,)),
        ("rodeo", "srv-4502", 4502, ()),
        ("rodeo", "srv-4599", 4599, ()),  # gone from the bank
        ("daily", "e1", None, (31, 32)),
        ("daily", "h2", None, ()),
        ("daily", "not-in-it", 55, (55,)),
        ("versus", "m-77-x", 77, (77,)),
        ("versus", "m-0-x", 0, ()),
        ("versus", "e1", None, ()),  # a Daily card id in another game means nothing
    ]
    answers = [
        {"game_kind": kind, "card_id": card, "market_id": market, "day_pt": TODAY}
        for kind, card, market, _behind in kinds
    ]
    got = await markets_behind(Session(world), answers)
    assert got == [behind for *_rest, behind in kinds]
    assert await markets_behind(Session(world), []) == []
