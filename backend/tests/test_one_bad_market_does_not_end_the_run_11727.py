"""#11727: one market that fails does not end an enrichment run.

The jobs that write a card's sentence, its topic and its snippet guarded only the call to
the model. A market that failed before it (a read, a malformed row) raised out of the loop,
and every market behind it waited for the next run.

These drive the real jobs. That each writes its own keys only is a question for Postgres:
``tests/integration/test_enrich_llm_tasks_hold_no_transaction_across_llm_calls_10090_pg.py``.
"""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.tasks import enrich_markets
from tests.test_enrich_market_hooks_requires_evidence_5461 import _OUTCOMES, _FakeMarket

KICKOFF = datetime.now(UTC) + timedelta(days=2)
BAD, ODD, GOOD = 1, 2, 3


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return list(self.rows)

    def scalars(self):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def scalar_one_or_none(self):
        return self.first()


class _Session:
    """Three markets. Reading the first one's options fails, as a lost statement does:
    until a rollback every later statement is refused, the way Postgres refuses it."""

    def __init__(self, markets):
        self.markets = markets
        self.broken = False
        self.written = []

    async def execute(self, statement, *_a):
        if self.broken:
            raise RuntimeError("current transaction is aborted")
        sql, params = str(statement), statement.compile().params
        if sql.startswith("UPDATE"):
            self.written.append(params["id_1"])
            return _Rows([])
        if "FROM futures_outcomes" in sql:
            if params["market_id_1"] == BAD:
                self.broken = True
                raise RuntimeError("canceling statement due to statement timeout")
            return _Rows(_OUTCOMES)
        if "FROM events" in sql and "futures_markets" not in sql:
            return _Rows([(KICKOFF, "Owls", "Gulls")])
        return _Rows(self.markets)

    def expunge_all(self):
        """The candidates are plain objects already."""

    async def commit(self):
        if self.broken:
            raise RuntimeError("current transaction is aborted")

    async def rollback(self):
        self.broken = False


def _markets():
    """The second one still holds the array shape of #219E."""
    notes = {ODD: [None, {"shape": {"kind": "binary"}}]}
    return [
        _FakeMarket(
            id=n,
            name=f"Gulls vs Owls {n}",
            resolution_date=KICKOFF,
            event_id=7,
            market_metadata=notes.get(n, {}),
        )
        for n in (BAD, ODD, GOOD)
    ]


@pytest.fixture
def session(monkeypatch):
    markets = _markets()
    for market in markets:
        market.category = "game"
    made = _Session(markets)

    @asynccontextmanager
    async def one_session():
        yield made

    async def no_wait(_seconds):
        return None

    async def no_flags(_session):
        return []

    async def nothing_served(_session, _now):
        return []

    monkeypatch.setattr(enrich_markets, "get_task_session", one_session)
    monkeypatch.setattr(enrich_markets, "asyncio", SimpleNamespace(sleep=no_wait))
    monkeypatch.setattr(enrich_markets, "_discover_served_market_ids", nothing_served)
    monkeypatch.setattr("app.utils.fun_flag.load_fun_flagged_market_ids", no_flags)
    monkeypatch.setattr("app.services.llm._get_client", lambda: object())
    return made


def _answer(text):
    choice = SimpleNamespace(message=SimpleNamespace(content=text))
    return SimpleNamespace(choices=[choice], usage=None)


@pytest.mark.asyncio
async def test_hooks_go_on_after_a_market_that_fails(session, monkeypatch):
    monkeypatch.setattr(
        enrich_markets, "complete_chat", lambda *_a, **_k: _answer("A sentence.")
    )

    stats = await enrich_markets.enrich_market_hooks(limit=5)

    assert session.written == [ODD, GOOD]
    assert (stats["generated"], stats["errors"], stats["processed"]) == (2, 1, 3)


@pytest.mark.asyncio
async def test_hooks_go_on_after_a_model_call_that_fails(session, monkeypatch):
    session.markets = session.markets[1:]
    answers = iter([RuntimeError("model timed out"), _answer("A sentence.")])

    def chat(*_a, **_k):
        answer = next(answers)
        if isinstance(answer, Exception):
            session.broken = True
            raise answer
        return answer

    monkeypatch.setattr(enrich_markets, "complete_chat", chat)

    stats = await enrich_markets.enrich_market_hooks(limit=5)

    assert session.written == [GOOD]
    assert (stats["generated"], stats["errors"]) == (1, 1)


@pytest.mark.asyncio
async def test_topics_go_on_after_a_market_that_fails(session, monkeypatch):
    monkeypatch.setattr(
        enrich_markets,
        "complete_chat_detailed",
        lambda *_a, **_k: SimpleNamespace(
            response=_answer('{"topic": "sports", "salience_score": 3}'),
            model="made-up",
        ),
    )

    stats = await enrich_markets.enrich_discover_llm_metadata(limit=5)

    assert session.written == [ODD, GOOD]
    assert (stats["generated"], stats["errors"], stats["terminal"]) == (2, 1, "partial")


@pytest.mark.asyncio
async def test_snippets_go_on_after_a_market_that_fails(session, monkeypatch):
    monkeypatch.setattr(
        "app.utils.snippet_angles.select_angle",
        lambda ctx: SimpleNamespace(angle_type="leader", template="Gulls are favoured"),
    )

    stats = await enrich_markets.enrich_snippet_angles(limit=5)

    assert session.written == [ODD, GOOD]
    assert (stats["angles_found"], stats["errors"], stats["processed"]) == (2, 1, 3)


@pytest.mark.asyncio
async def test_a_run_of_failures_still_ends_at_its_limit(session, monkeypatch):
    """A failed market counts, so a broken day cannot walk the whole list."""
    session.markets = [session.markets[0]] * 9

    stats = await enrich_markets.enrich_market_hooks(limit=4)

    assert (stats["errors"], stats["processed"]) == (4, 4)
