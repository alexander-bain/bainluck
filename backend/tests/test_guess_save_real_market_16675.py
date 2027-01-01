"""#16675: a signed-in Rodeo or Showdown answer is saved with its real market.

A served card is named by its own number ("srv-4501" is card 4501 of the bank). The
website used to save that card number as the answer's market. These tests hold:

* the save takes the market and outcome from the card bank, whatever the client sent;
* a card number is never saved as a market, and never hides or stands in for the
  unrelated market that shares its number;
* answers that are not bank cards are saved exactly as before;
* a bank that cannot be read does not stop the save.

Every market, card and name here is made up.
"""

from __future__ import annotations

import contextlib
from datetime import date

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.dependencies import auth as auth_deps
from app.main import app
from app.models.models import (
    Base,
    Container,
    EventEdge,
    FuturesMarket,
    FuturesOutcome,
    GuessGroupEntry,
    GuessRodeoCard,
    GuessUserAnswer,
    GuessUserGame,
    User,
)
from app.routes import guess_sync as guess_sync_routes
from app.services.database import get_db, get_db_rw
from app.services.guess_markets import markets_behind
from app.utils import guess_served_cards as served

DAY = date(2031, 3, 4)
SAVE = "/api/guess/me/games"
AUTH = {"Authorization": "Bearer tok-player"}


@compiles(JSONB, "sqlite")
def _jsonb(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


class _Session:
    """The save's async calls over a plain SQLite session."""

    def __init__(self, session):
        self._s = session

    def add(self, obj):
        return self._s.add(obj)

    def add_all(self, objs):
        return self._s.add_all(objs)

    async def flush(self):
        return self._s.flush()

    async def commit(self):
        return self._s.commit()

    async def rollback(self):
        return self._s.rollback()

    @contextlib.asynccontextmanager
    async def begin_nested(self):
        nested = self._s.begin_nested()
        try:
            yield nested
            nested.commit()
        except Exception:
            nested.rollback()
            raise

    async def execute(self, statement, params=None):
        return self._s.execute(statement, params or {})

    async def scalar(self, statement):
        return self._s.scalar(statement)

    async def scalars(self, statement):
        return self._s.scalars(statement)


def _tables(with_bank: bool) -> list:
    pending = [
        User.__table__,
        GuessGroupEntry.__table__,
        GuessUserGame.__table__,
        GuessUserAnswer.__table__,
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        Container.__table__,
        EventEdge.__table__,
    ]
    if with_bank:
        pending.append(GuessRodeoCard.__table__)
    seen: dict[str, object] = {}
    while pending:
        table = pending.pop()
        if table.key in seen:
            continue
        seen[table.key] = table
        pending.extend(fk.column.table for fk in table.foreign_keys)
    if not with_bank:
        seen.pop(GuessRodeoCard.__table__.key, None)
    return list(seen.values())


def _market(n: int, category: str) -> FuturesMarket:
    return FuturesMarket(
        id=n,
        source="kalshi",
        external_id=f"MADE-UP-{n}",
        name=f"Made-up market {n}",
        category=category,
        status="open",
    )


def _card(n: int, market: int | None, outcome: int | None = None) -> GuessRodeoCard:
    return GuessRodeoCard(
        id=n,
        market_id=market,
        outcome_id=outcome,
        # A card is about a market or about a game, never about neither.
        event_id=None if market is not None else 900_000 + n,
        card_kind="single_outcome" if outcome is not None else "made_up_kind",
        card_key=f"made-up-card-{n}",
        prompt=f"Made-up card {n}",
        topic="Sports",
        formula={},
        tags={},
        sub="",
        active=True,
        version=1,
    )


@pytest.fixture
def world(monkeypatch, request):
    """A signed-in player, two markets that share nothing, and a small card bank.

    Market 4501 exists and is about the weather. CARD 4501 is about market 80001,
    which is about awards. Anything saved under ``srv-4501`` that ends up about
    the weather has taken the card's number for a market.
    """
    with_bank = getattr(request, "param", True)
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine, tables=_tables(with_bank), checkfirst=True)
    session = sessionmaker(bind=engine)()
    session.add_all(
        [
            User(id=801, firebase_uid="uid-player", email="p@example.com", access_level="user"),
            _market(4501, "weather"),
            _market(80001, "awards"),
            _market(80002, "music"),
            FuturesOutcome(
                id=9001, market_id=80001, external_id="yes", name="Made-up Nominee",
                current_probability=0.4,
            ),
        ]
    )
    if with_bank:
        session.add_all(
            [
                _card(4501, 80001, 9001),
                _card(4502, None),  # a card about a game
                _card(4503, 80002),  # a market, but no single outcome
            ]
        )
    session.commit()
    db = _Session(session)

    async def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_db_rw] = _override
    monkeypatch.setattr(guess_sync_routes, "today_pt", lambda now=None: DAY)
    monkeypatch.setattr(
        auth_deps, "verify_id_token", lambda token: {"uid": "uid-player"} if token == "tok-player" else None
    )
    try:
        yield session
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_db_rw, None)
        session.close()
        engine.dispose()


def _answer(index: int, card_id: str, market: int | None, outcome: int | None = None) -> dict:
    return {
        "card_index": index,
        "card_id": card_id,
        "card_kind": "chance",
        "market_id": market,
        "outcome_id": outcome,
        "topic": "Sports",
        "categories_snapshot": [],
        "guess_value": 60,
        "answer_value": 50,
        "abs_error": 10.0,
        "signed_bias": 10.0,
        "is_correct": True,
        "points": 10,
    }


async def _save(kind: str, answers: list[dict], game: str = "g1") -> dict[int, dict]:
    """Save one game and read it back the way the website does. Rows by card index."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        saved = await client.post(
            SAVE,
            headers=AUTH,
            json={
                "game_kind": kind,
                "day_pt": DAY.isoformat(),
                "client_game_id": game,
                "score": 1,
                "correct_count": 1,
                "cards_count": len(answers),
                "answers": answers,
            },
        )
        assert saved.status_code == 200, saved.text
        detail = await client.get(f"{SAVE}/{saved.json()['game']['id']}", headers=AUTH)
        assert detail.status_code == 200, detail.text
    return {row["card_index"]: row for row in detail.json()["game"]["answers"]}


def _stored(session) -> dict[str, tuple[int | None, int | None]]:
    rows = session.execute(
        select(GuessUserAnswer.card_id, GuessUserAnswer.market_id, GuessUserAnswer.outcome_id)
    ).all()
    return {card: (market, outcome) for card, market, outcome in rows}


# ── What "srv-<n>" means ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "card_id, number",
    [
        ("srv-4501", 4501), (" SRV-9 ", 9), ("srv-1", 1),
        ("srv-0", None), ("srv-", None), ("srv-12-x", None), ("srv-1234567890", None),
        ("m-77", None), ("market-77-x", None), ("e1", None), ("rodeo-3", None),
        ("showdown-0", None), ("", None), (None, None), (4501, None),
    ],
)
def test_only_a_served_card_id_names_a_bank_card(card_id, number):
    assert served.bank_card_number(card_id) == number


@pytest.mark.parametrize(
    "sent, bank, saved",
    [
        # The bank knows the card: what the client sent is not used at all.
        ((4501, None), {4501: (80001, 9001)}, (80001, 9001)),  # the old habit
        ((80001, 9001), {4501: (80001, 9001)}, (80001, 9001)),  # already right
        ((None, None), {4501: (80001, 9001)}, (80001, 9001)),
        ((777, 888), {4501: (80001, 9001)}, (80001, 9001)),  # wrong in some other way
        ((4501, None), {4501: (None, None)}, (None, None)),  # a card about a game
        ((4501, 5), {4501: (80002, None)}, (80002, None)),
        # The bank does not know the card: keep what was sent, but never a card number.
        ((4501, None), {}, (None, None)),
        ((4501, 9001), {}, (None, None)),
        ((80001, 9001), {}, (80001, 9001)),
        ((80001, None), {}, (80001, None)),
        ((None, 9001), {}, (None, None)),
    ],
)
def test_the_market_saved_for_a_bank_cards_answer(sent, bank, saved):
    assert served.true_target(4501, sent, bank) == saved


# ── The save ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", ["rodeo", "showdown"])
@pytest.mark.parametrize(
    "sent",
    [
        pytest.param((4501, None), id="the card number, as the website used to send"),
        pytest.param((80001, 9001), id="the real market and outcome"),
        pytest.param((80001, None), id="the real market alone"),
        pytest.param((None, None), id="nothing"),
        pytest.param((80002, None), id="some other market"),
    ],
)
async def test_a_served_cards_answer_is_saved_with_its_real_market(world, kind, sent):
    rows = await _save(kind, [_answer(0, "srv-4501", *sent)])
    assert (rows[0]["market_id"], rows[0]["outcome_id"]) == (80001, 9001)
    assert _stored(world)["srv-4501"] == (80001, 9001)
    # The subject kept with the answer is the real market's, with the outcome's name,
    # and nothing of the unrelated market that shares the card's number.
    snapshot = rows[0]["categories_snapshot"]
    assert "category:awards" in snapshot and "outcome:Made-up Nominee" in snapshot
    assert "category:weather" not in snapshot and "category:music" not in snapshot


@pytest.mark.parametrize("kind", ["rodeo", "showdown"])
async def test_a_whole_run_keeps_card_numbers_and_markets_apart(world, kind):
    rows = await _save(
        kind,
        [
            _answer(0, "srv-4501", 4501),  # a market card
            _answer(1, "srv-4502", 4502),  # a card about a game: no market at all
            _answer(2, "srv-4503", 4503),  # a market, no single outcome
            _answer(3, "srv-9999", 9999),  # gone from the bank, old habit: nothing is guessed
            _answer(4, "srv-9998", 80002),  # gone from the bank, but a real market was sent
            _answer(5, "m-4501-x", 4501),  # not a bank card: market 4501 itself was played
            _answer(6, "rodeo-6", None),  # one of the page's own cards
        ],
    )
    assert [(rows[i]["market_id"], rows[i]["outcome_id"]) for i in range(7)] == [
        (80001, 9001),
        (None, None),
        (80002, None),
        (None, None),
        (80002, None),
        (4501, None),
        (None, None),
    ]
    assert rows[1]["categories_snapshot"] == [] and rows[3]["categories_snapshot"] == []
    assert rows[2]["categories_snapshot"] == ["category:music"]
    # Market 4501 is only ever the weather market, and only where it was really played.
    assert rows[5]["categories_snapshot"] == ["category:weather"]
    for index in (0, 1, 2, 3, 4, 6):
        assert "category:weather" not in rows[index]["categories_snapshot"]
    # The card reference is kept as it was sent: that is how an older row is still read.
    assert [rows[i]["card_id"] for i in range(4)] == ["srv-4501", "srv-4502", "srv-4503", "srv-9999"]


async def test_answers_that_are_not_bank_cards_are_saved_as_before(world):
    rows = await _save(
        "daily",
        [
            _answer(0, "e1", None),
            _answer(1, "m1", 80001, 9001),  # a client that knows its market says so
            _answer(2, "h2", 4501),
        ],
    )
    assert [(rows[i]["market_id"], rows[i]["outcome_id"]) for i in range(3)] == [
        (None, None),
        (80001, 9001),
        (4501, None),
    ]


@pytest.mark.parametrize("world", [False], indirect=True, ids=["no bank table"])
@pytest.mark.parametrize("kind", ["rodeo", "showdown"])
async def test_a_bank_that_cannot_be_read_does_not_stop_the_save(world, kind, caplog):
    with caplog.at_level("WARNING"):
        rows = await _save(
            kind,
            [
                _answer(0, "srv-4501", 4501),  # a card number: dropped, never kept as a market
                _answer(1, "srv-4503", 80002),  # a real market was sent: kept
                _answer(2, "m-4501-x", 4501),
            ],
        )
    assert [(rows[i]["market_id"], rows[i]["outcome_id"]) for i in range(3)] == [
        (None, None),
        (80002, None),
        (4501, None),
    ]
    assert "card bank could not be read" in caplog.text
    # The failed read did not spoil the rest of the save.
    assert rows[1]["categories_snapshot"] == ["category:music"]


async def test_the_bank_is_read_once_and_only_when_there_is_a_served_card(world, monkeypatch):
    reads: list[list[int]] = []
    real = served.bank_card_targets

    async def counted(db, numbers):
        reads.append(sorted(numbers))
        return await real(db, numbers)

    monkeypatch.setattr(served, "bank_card_targets", counted)
    await _save("daily", [_answer(0, "e1", None), _answer(1, "m1", 80001)], game="none")
    assert reads == []
    await _save(
        "rodeo",
        [_answer(0, "srv-4501", 4501), _answer(1, "srv-4501", 4501) | {"card_index": 1}, _answer(2, "srv-4503", None)],
        game="some",
    )
    assert reads == [[4501, 4503]]


# ── The reader of older rows still works, on old rows and new ───────────────


@pytest.mark.parametrize("kind", ["rodeo", "showdown"])
async def test_the_radars_reader_finds_the_same_market_in_an_old_row_and_a_new_one(world, kind):
    await _save(kind, [_answer(0, "srv-4501", 4501), _answer(1, "srv-4503", None)])
    saved = {card: market for card, (market, _o) in _stored(world).items()}
    assert saved == {"srv-4501": 80001, "srv-4503": 80002}
    # The same two answers as they were saved before this change: the card number.
    before = {"srv-4501": 4501, "srv-4503": 4503}
    for rows in (saved, before):
        answers = [
            {"card_id": card, "market_id": market, "game_kind": kind, "day_pt": DAY}
            for card, market in rows.items()
        ]
        # A card that has left the bank names no market, whatever its row says.
        answers.append(
            {"card_id": "srv-4999", "market_id": 4999, "game_kind": kind, "day_pt": DAY}
        )
        assert await markets_behind(_Session(world), answers) == [(80001,), (80002,), ()]
