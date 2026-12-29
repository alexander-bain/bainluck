"""#16314 — changing an answer in the owner's Discover round, in the stored row itself.

Real statements against a small real database, so these count rows instead of calls.
Every card and address is made up.
"""

from datetime import datetime, timezone

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import BigInteger, create_engine, null, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.models.models import FuturesMarket, FuturesOutcome, RankingJudgment, User
from app.routes import admin_judgments as route, admin_utils
from app.services import discover_round as service
from app.utils.all_grades_export import _shown_for_judgment

ROOT = "/admin/ranking-judgments/discover-round"
OWNER = "owner@example.invalid"
FIRST_ANSWERED = datetime(2024, 3, 4, 17, 30, tzinfo=timezone.utc)


@compiles(JSONB, "sqlite")
@compiles(ARRAY, "sqlite")
def _text(_type, _compiler, **_kw):
    return "TEXT"


@compiles(UUID, "sqlite")
def _uuid(_type, _compiler, **_kw):
    return "VARCHAR(36)"


@compiles(BigInteger, "sqlite")
def _bigint(_type, _compiler, **_kw):
    return "INTEGER"


class Db:
    """The few calls the round makes, on a plain session. ``fail_commit`` loses one write."""

    def __init__(self, session: Session):
        self.s = session
        self.fail_commit = False

    async def execute(self, statement):
        return self.s.execute(statement)

    async def flush(self):
        self.s.flush()

    async def commit(self):
        if self.fail_commit:
            self.fail_commit = False
            raise ConnectionError("the connection closed before the write was kept")
        self.s.commit()

    def add(self, row):
        # Postgres keeps a list here. This database has no list, and no test needs one.
        row.reason_tags = null()
        self.s.add(row)


def harbor() -> FuturesMarket:
    return FuturesMarket(
        id=41,
        name="When will the harbor open?",
        status="open",
        llm_sport_category="weather",
        source="fixture",
        external_id="harbor",
        outcomes=[
            FuturesOutcome(id=1, name="Early", current_probability=0.6, rank=1),
            FuturesOutcome(id=2, name="Late", current_probability=0.4, rank=2),
        ],
    )


class Round:
    def __init__(self, client: TestClient, db: Db, markets: dict):
        self.client, self.db, self.markets = client, db, markets
        market = markets[41]
        self.card = service._candidate(market, 7, route._serialize_labeling_candidate).card

    def answer(self, label: str, **more):
        body = {
            "market_id": 41,
            "card_fingerprint": self.card["card_fingerprint"],
            "rank_seen": 7,
            "label": label,
            **more,
        }
        try:
            return self.client.post(ROOT, json=body)
        finally:
            # What the route's own session does when a request ends without a commit.
            self.db.s.rollback()

    def change(self, label: str, **more):
        return self.answer(label, revise=True, **more)

    def rows(self) -> list[RankingJudgment]:
        self.db.s.expire_all()
        return list(self.db.s.scalars(select(RankingJudgment).order_by(RankingJudgment.id)))

    def graded_a_while_ago(self, label: str = "keep") -> RankingJudgment:
        assert self.answer(label).status_code == 200
        (row,) = self.rows()
        row.created_at = FIRST_ANSWERED
        self.db.s.commit()
        return row


@pytest.fixture
def played(monkeypatch):
    # One connection, because the test client answers on a thread of its own.
    engine = create_engine(
        "sqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    for table in (User, FuturesMarket, RankingJudgment):
        table.__table__.create(engine)
    markets = {41: harbor()}

    async def open_markets(_db, ids):
        return {mid: markets[mid] for mid in ids if mid in markets}

    monkeypatch.setattr(service, "_markets", open_markets)
    app = FastAPI()
    app.include_router(route.router)

    @app.middleware("http")
    async def account(request: Request, call_next):
        for name, value in (
            (admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR, "owner"),
            (admin_utils.ACCOUNT_USER_ID_STATE_ATTR, 9),
            (admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR, OWNER),
        ):
            setattr(request.state, name, value)
        return await call_next(request)

    with Session(engine) as session:
        db = Db(session)
        app.dependency_overrides[route.get_db_rw] = lambda: db
        with TestClient(app) as client:
            yield Round(client, db, markets)


def test_a_change_stays_in_the_row_and_keeps_the_first_time_grader_and_card(played):
    first = played.graded_a_while_ago("keep")
    kept = {k: v for k, v in first.label_metadata.items() if k != "discover_answer"}
    before = (first.id, first.reviewer, first.rank_seen, first.market_name, first.surface, first.date)

    response = played.change("great")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok", "id": first.id, "label": "great", "total": 1,
        "held_back": response.json()["held_back"],
    }
    (row,) = played.rows()
    assert (row.id, row.reviewer, row.rank_seen, row.market_name, row.surface, row.date) == before
    assert row.created_at.replace(tzinfo=timezone.utc) == FIRST_ANSWERED
    assert (row.label, row.label_metadata["discover_answer"]) == ("love", "great")
    assert {k: row.label_metadata[k] for k in kept} == kept
    assert row.label_metadata["card_snapshot"]["name"] == "When will the harbor open?"
    assert _shown_for_judgment(row) == _shown_for_judgment(first)


def test_every_earlier_answer_stays_in_the_row_with_its_time(played):
    played.graded_a_while_ago("keep")
    assert played.change("fix").status_code == 200
    (row,) = played.rows()
    second_time = row.label_metadata["revised_at"]
    assert played.change("dull").status_code == 200
    (row,) = played.rows()
    # Fix and Dull are the same recommendation, but they are not the same answer.
    assert (row.label, row.label_metadata["discover_answer"]) == ("bad", "dull")
    first, second = row.label_metadata["earlier_answers"]
    assert first["answer"] == "keep"
    assert datetime.fromisoformat(first["at"]).replace(tzinfo=timezone.utc) == FIRST_ANSWERED
    assert second == {"answer": "fix", "at": second_time}
    assert datetime.fromisoformat(row.label_metadata["revised_at"]) >= datetime.fromisoformat(second_time)


def test_the_same_change_twice_is_one_change(played):
    """The reply was lost, so the page sends it again."""
    played.graded_a_while_ago("keep")
    assert played.change("great").json() == played.change("great").json()
    (row,) = played.rows()
    assert [e["answer"] for e in row.label_metadata["earlier_answers"]] == ["keep"]


def test_a_write_that_is_cut_off_leaves_the_old_answer(played):
    first = played.graded_a_while_ago("keep")
    whole = dict(first.label_metadata)
    played.db.fail_commit = True
    with pytest.raises(ConnectionError):
        played.change("drop")
    (row,) = played.rows()
    assert (row.label, row.label_metadata) == ("fine", whole)
    assert played.change("drop").status_code == 200
    (row,) = played.rows()
    assert (row.label, row.label_metadata["discover_answer"]) == ("bad", "drop")


@pytest.mark.parametrize("since", ["the price moved", "the wording changed", "the market closed"])
def test_a_card_that_changed_since_can_still_be_changed_and_is_never_lost(played, since):
    """The answer is about the card as it was shown, and that card is in the row."""
    first = played.graded_a_while_ago("keep")
    market = played.markets[41]
    if since == "the price moved":
        market.outcomes[0].current_probability, market.outcomes[1].current_probability = 0.9, 0.1
    elif since == "the wording changed":
        market.name = "Which harbor opens?"
    else:
        played.markets.clear()
    snapshot = first.label_metadata["card_snapshot"]
    assert played.change("fix").status_code == 200
    (row,) = played.rows()
    assert row.label_metadata["discover_answer"] == "fix"
    assert row.label_metadata["card_snapshot"] == snapshot


def test_when_the_first_answer_never_arrived_it_is_stored_now(played):
    response = played.change("dull")
    assert response.status_code == 200
    (row,) = played.rows()
    assert (row.id, row.label_metadata["discover_answer"]) == (response.json()["id"], "dull")
    assert "earlier_answers" not in row.label_metadata
    assert "revised_at" not in row.label_metadata


def test_when_nothing_is_stored_a_changed_card_is_refused_as_before(played):
    played.markets[41].name = "Which harbor opens?"
    assert played.change("keep").status_code == 409
    assert played.rows() == []


def test_without_asking_for_a_change_a_second_answer_is_still_refused(played):
    first = played.graded_a_while_ago("keep")
    assert played.answer("great").status_code == 409
    (row,) = played.rows()
    assert row.label_metadata == first.label_metadata


@pytest.mark.parametrize(
    "theirs",
    [
        {"reviewer": "helper@example.invalid"},
        {"surface": "web_discover"},
        {"fingerprint": "the same market, shown at another price"},
        {"gate": "native_ranking_judgment"},
    ],
    ids=lambda row: next(iter(row)),
)
def test_only_your_own_answer_to_this_very_card_is_changed(played, theirs):
    row = played.graded_a_while_ago("keep")
    metadata = dict(row.label_metadata)
    row.reviewer = theirs.get("reviewer", row.reviewer)
    row.surface = theirs.get("surface", row.surface)
    metadata["drift_gate"] = {
        **metadata["drift_gate"],
        "fingerprint": theirs.get("fingerprint", metadata["drift_gate"]["fingerprint"]),
        "surface": theirs.get("gate", metadata["drift_gate"]["surface"]),
    }
    row.label_metadata = metadata
    played.db.s.commit()

    response = played.change("drop")
    # Another person's answer is no reason to refuse. An older one of the owner's is.
    assert response.status_code == (200 if "reviewer" in theirs else 409)
    untouched = played.rows()[0]
    assert (untouched.label, untouched.label_metadata) == ("fine", metadata)


def test_the_total_counts_a_changed_card_once(played):
    first = played.answer("keep").json()
    changed = played.change("great").json()
    assert (changed["total"], changed["held_back"]) == (first["total"], first["held_back"])


@pytest.mark.parametrize("value", ["true", 1, None])
def test_asking_for_a_change_takes_a_plain_yes(played, value):
    assert played.answer("keep", revise=value).status_code == 422
    assert played.rows() == []
