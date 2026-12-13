"""Regression tests for #11527: settled_at seed fallback + standalone examples prewarmer."""

from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.routes import calibration as cal
from app.tasks import celery_app


class _QueryCanceledError(Exception):
    sqlstate = "57014"


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class _Result:
    def __init__(self, *, rows=()):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)


class _OwnedCM:
    def __init__(self, session) -> None:
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *_exc):
        return False


class _SavepointDB:
    """Simulates a timed-out `settled_at DESC` scan inside a savepoint that recovers on `id DESC`."""

    def __init__(self, clock: _Clock, *, fallback_seeds, roster, chunk_rows) -> None:
        self.clock = clock
        self.fallback_seeds = list(fallback_seeds)
        self.roster = list(roster)
        self.chunk_rows = list(chunk_rows)
        self.armed: list[int] = []
        self.savepoints = 0
        self.rollbacks = 0

    @asynccontextmanager
    async def begin_nested(self):
        self.savepoints += 1
        try:
            yield
        except Exception:
            self.rollbacks += 1
            raise

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if sql.strip().startswith("SET LOCAL statement_timeout"):
            self.armed.append(int(sql.split("=")[1]))
            return _Result()
        if "ORDER BY fm.settled_at DESC" in sql:
            self.clock.advance(cal._EXAMPLES_SETTLED_SEED_CAP_S)
            raise _QueryCanceledError("canceling statement due to statement timeout")
        if "ORDER BY fm.id DESC" in sql:
            self.clock.advance(0.1)
            return _Result(rows=self.fallback_seeds)
        if "SELECT market_id, vm_id, is_grouped" in sql:
            return _Result(rows=self.roster)
        return _Result(rows=self.chunk_rows)


def test_seed_sql_requires_graded_winner():
    for wt in (True, False):
        sql = cal._examples_candidate_seeds_sql(wt, use_settled_at=True)
        assert "fo.is_winner IS NOT NULL" in sql


@pytest.mark.asyncio
async def test_settled_at_seed_timeout_falls_back_to_id_order_inside_budget(monkeypatch):
    """When Kalshi's `settled_at DESC` seed scan hits its 5s cap, fallback to `id DESC` serves 200."""
    cal._examples_cache.clear()
    clock = _Clock()
    monkeypatch.setattr(cal, "_examples_clock", clock)

    fallback_seeds = [SimpleNamespace(market_id=701, group_id=None, event_id=None)]
    roster = [SimpleNamespace(market_id=701, vm_id="m:701", is_grouped=False)]
    chunk_rows = [
        SimpleNamespace(
            market_id=701,
            outcome_id=7010 + i,
            market_name=f"Kalshi Market 701",
            outcome_name=f"Outcome {i}",
            price=0.74,
            is_winner=True,
            settle_date=None,
        )
        for i in range(5)
    ]
    owned = _SavepointDB(
        clock,
        fallback_seeds=fallback_seeds,
        roster=roster,
        chunk_rows=chunk_rows,
    )
    monkeypatch.setattr(cal, "_owned_examples_session", lambda _db: _OwnedCM(owned))

    res = await cal.calibration_examples(
        db=object(),
        source="kalshi",
        bucket=7,
        well_traded=1,
        limit=5,
    )
    assert isinstance(res, dict)
    assert len(res["examples"]) == 5
    assert owned.savepoints == 1
    assert owned.rollbacks == 1
    assert owned.armed[0] == int(cal._EXAMPLES_SETTLED_SEED_CAP_S * 1000)


def test_prewarm_calibration_examples_registered_and_scheduled_independently():
    assert "app.tasks.prewarm_calibration_examples" in celery_app.tasks
    entry = celery_app.conf.beat_schedule["prewarm-calibration-examples"]
    assert entry["task"] == "app.tasks.prewarm_calibration_examples"
    assert entry["schedule"].minute == {3}
    assert not (set(entry["schedule"].minute) & set(range(15, 38)))
    assert not (set(entry["schedule"].minute) & set(range(38, 59)))
    assert entry["options"]["queue"] == "background"
    assert entry["options"]["expires"] == 1800
