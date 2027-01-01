"""A suggestion that a newer one has replaced cannot be answered (the Quick eval queue).

The evaluator keeps one row for each direction, so "promote" and then "downrank" for one
market are two rows, and the queue offers the newer. A page opened before the newer one
arrived still shows the older. Its Accept, Reject and Skip used to save, and the saved answer
then hid the newer suggestion for good.

The real route, the real queue reader and real SQL, over an in-memory database.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, null, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.models import (
    Base,
    DiscoverReviewDecision,
    FuturesMarket,
    FuturesOutcome,
    RankingJudgment,
)
from app.routes import admin_label_pass

PROMOTE, DOWNRANK = "llm_proposed_promote", "llm_proposed_downrank"
MARKET, OTHER_MARKET = 501, 502


@compiles(ARRAY, "sqlite")
@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):  # pragma: no cover - table set-up only
    return "JSON"


class _Session:
    """The async calls the route makes, over an ordinary session."""

    def __init__(self, session):
        self.sync = session

    def add(self, row):
        if isinstance(row, RankingJudgment):
            row.reason_tags = null()  # a list, which this database cannot store
        self.sync.add(row)

    async def execute(self, statement):
        return self.sync.execute(statement)

    async def flush(self):
        self.sync.flush()

    async def commit(self):
        self.sync.commit()

    async def rollback(self):
        self.sync.rollback()


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    tables = (DiscoverReviewDecision, FuturesMarket, FuturesOutcome, RankingJudgment)
    Base.metadata.create_all(engine, tables=[t.__table__ for t in tables])
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    for market_id in (MARKET, OTHER_MARKET):
        session.add(
            FuturesMarket(
                id=market_id,
                external_id=f"invented-{market_id}",
                source="kalshi",
                name=f"Invented curling cup {market_id}",
                status="open",
                resolution_date=datetime.now(timezone.utc) + timedelta(days=9),
            )
        )
        for n, (name, chance) in enumerate((("North", 0.7), ("South", 0.3))):
            session.add(
                FuturesOutcome(
                    id=market_id * 10 + n,
                    market_id=market_id,
                    external_id=f"invented-{market_id}-{n}",
                    name=name,
                    current_probability=chance,
                )
            )
    session.commit()
    yield _Session(session)
    session.close()
    engine.dispose()


@pytest.fixture
def suggest(db):
    """Save a suggestion the way the evaluator does."""

    def save(pid, decision, *, hours_ago, market_id=MARKET):
        at = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        at -= timedelta(hours=hours_ago)
        born = {"generation": at.isoformat(), "evidence_generation": at.isoformat()}
        db.sync.add(
            DiscoverReviewDecision(
                id=pid,
                item_type="futures",
                item_id=str(market_id),
                item_name="As it was",
                surface="llm_eval",
                decision=decision,
                features=born,
                created_at=at,
            )
        )
        db.sync.commit()

    return save


@pytest.fixture
def waiting(db):
    """What the queue offers right now: ``{id: (decision, the tokens its buttons send)}``."""

    def read():
        now = datetime.now(timezone.utc)
        part, markets, outcomes = asyncio.run(
            admin_label_pass._load_pending_proposals(db, now)
        )
        offered = {}
        for proposal, generation in part["actionable"]:
            market = markets[int(proposal.item_id)]
            card = admin_label_pass._live_features(
                proposal, market, outcomes[market.id]
            )
            offered[proposal.id] = (
                proposal.decision,
                {
                    "generation": generation,
                    "card_fingerprint": card["card_fingerprint"],
                },
            )
        return offered

    return read


@pytest.fixture
def answer(db, monkeypatch):
    """Press a button: ``answer(id, verdict, tokens, switch_on=...)``."""
    monkeypatch.setattr(admin_label_pass, "_check_admin_secret", lambda *a, **k: None)
    app = FastAPI()
    app.include_router(admin_label_pass.router)
    app.dependency_overrides[admin_label_pass.get_db_rw] = lambda: db
    client = TestClient(app)

    def press(pid, verdict, tokens, *, switch_on=True):
        async def switch():
            return switch_on

        monkeypatch.setattr(admin_label_pass, "_eval_promote_enabled", switch)
        return client.post(
            "/label-pass/verdict",
            json={"decision_id": pid, "verdict": verdict, "features": tokens},
        )

    return press


def _saved(db):
    """``(suggestions, answers, grades)`` in the database."""
    rows = db.sync.scalars(select(DiscoverReviewDecision.decision)).all()
    suggestions = sum(row.startswith("llm_proposed_") for row in rows)
    grades = db.sync.scalar(select(func.count()).select_from(RankingJudgment))
    return suggestions, len(rows) - suggestions, grades


@pytest.mark.parametrize("switch_on", [True, False])
@pytest.mark.parametrize("verdict", ["accept", "reject", "skip"])
@pytest.mark.parametrize("older, newer", [(PROMOTE, DOWNRANK), (DOWNRANK, PROMOTE)])
def test_a_button_on_a_replaced_suggestion_saves_nothing(
    db, suggest, waiting, answer, older, newer, verdict, switch_on
):
    suggest(1, older, hours_ago=5)
    opened = waiting()  # the page is open on the older one
    assert list(opened) == [1]
    suggest(2, newer, hours_ago=1)

    reply = answer(1, verdict, opened[1][1], switch_on=switch_on)
    assert reply.status_code == 409
    assert reply.json()["detail"] == {
        "status": "conflict",
        "reason": "proposal_superseded",
        "applied": False,
        "writes": 0,
    }
    assert _saved(db) == (2, 0, 0)

    # The newer one is still waiting, and it can be answered.
    offered = waiting()
    assert {pid: decision for pid, (decision, _) in offered.items()} == {2: newer}
    reply = answer(2, verdict, offered[2][1], switch_on=switch_on)
    assert reply.status_code == 200, reply.json()
    assert reply.json()["applied"] is (verdict == "accept" and switch_on)
    assert _saved(db)[1] == 1 and waiting() == {}


def test_two_saved_at_the_same_moment_are_settled_by_id(db, suggest, waiting, answer):
    """One evaluator run can save both directions, and they share its time."""
    suggest(1, PROMOTE, hours_ago=3)
    opened = waiting()
    suggest(2, DOWNRANK, hours_ago=3)
    assert list(waiting()) == [2]
    assert answer(1, "accept", opened[1][1]).status_code == 409
    assert answer(2, "accept", waiting()[2][1]).status_code == 200


def test_the_order_is_by_time_and_not_by_id(db, suggest, waiting, answer):
    suggest(9, PROMOTE, hours_ago=8)
    opened = waiting()
    suggest(4, DOWNRANK, hours_ago=2)
    assert list(waiting()) == [4]
    assert answer(9, "skip", opened[9][1]).status_code == 409
    assert answer(4, "skip", waiting()[4][1]).status_code == 200


@pytest.mark.parametrize(
    "why, pid, decision, hours_ago, market_id",
    [
        ("an older one for the same market", 1, DOWNRANK, 30, MARKET),
        ("a newer one for another market", 9, DOWNRANK, 1, OTHER_MARKET),
        # Saved for an engineer to look at, and never offered here.
        ("a newer note to investigate", 9, "llm_proposed_investigate", 1, MARKET),
    ],
)
def test_what_does_not_replace_a_suggestion(
    db, suggest, waiting, answer, why, pid, decision, hours_ago, market_id
):
    suggest(5, PROMOTE, hours_ago=4)
    suggest(pid, decision, hours_ago=hours_ago, market_id=market_id)
    offered = waiting()
    assert offered[5][0] == PROMOTE, why
    assert answer(5, "accept", offered[5][1]).status_code == 200, why


def test_a_second_answer_still_says_it_is_a_second_answer(db, suggest, waiting, answer):
    suggest(1, PROMOTE, hours_ago=5)
    opened = waiting()
    suggest(2, DOWNRANK, hours_ago=1)
    assert answer(2, "reject", waiting()[2][1]).status_code == 200
    reply = answer(1, "accept", opened[1][1])
    assert (reply.status_code, reply.json()["detail"]["reason"]) == (
        409,
        "duplicate_verdict",
    )
    assert _saved(db)[1] == 1
