"""#15187 — Polymarket 30s observations write both the board rung and its container_member twin."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re

import pytest

from app.tasks import venue_poll_30s as v
from app.tasks import venue_poll_pm_clob as clob


_CID = "0xaeaf80f1329c6cadd72dc18a30b48d821235fe79c56314f807c16222f0719f77"
_LEG_SUFFIX = re.compile(r"_(yes|no|side1)$")


class _Result:
    def __init__(self, rows: list | None = None, *, rowcount: int | None = None) -> None:
        self._rows = rows or []
        self.rowcount = len(self._rows) if rowcount is None else rowcount

    def fetchall(self) -> list:
        return list(self._rows)

    def all(self) -> list:
        return list(self._rows)

    def scalars(self):
        return self

    def scalar_one_or_none(self):
        return self._rows[0][0] if self._rows else None


class _TwinSession:
    """In-memory async session driving real ``_write_group`` -> ``write_market`` -> ``_write_prices``."""

    def __init__(
        self,
        *,
        markets: dict[int, dict],
        outcomes: dict[int, dict],
        raise_on_twin_sql: bool = False,
    ) -> None:
        self.markets = markets
        self.outcomes = outcomes
        self.raise_on_twin_sql = raise_on_twin_sql
        self.commits = 0
        self.rollbacks = 0
        self.twin_queries = 0

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        params = params or {}
        if "FROM futures_outcomes fo" in sql and "current_yes_ask" in sql and "ANY" in sql:
            ids = set(params.get("ids") or ())
            return _Result(
                [
                    (oid, row["prob"], row["bid"], row["ask"])
                    for oid, row in sorted(self.outcomes.items())
                    if oid in ids
                ]
            )
        if "JOIN LATERAL" in sql and "futures_odds_snapshots" in sql:
            return _Result([])
        if "regexp_replace(fo.external_id" in sql:
            self.twin_queries += 1
            if self.raise_on_twin_sql:
                raise RuntimeError("simulated twin lookup outage")
            leg_keys = set(params.get("leg_keys") or ())
            exclude_ids = set(params.get("exclude_ids") or ())
            rows = []
            for oid, row in sorted(self.outcomes.items()):
                mid = row["market_id"]
                m = self.markets[mid]
                if (
                    row["ext"] in leg_keys
                    and mid not in exclude_ids
                    and m.get("source") == "polymarket"
                    and m.get("status") == "open"
                    and m.get("settled_at") is None
                    and not row.get("is_winner")
                    and row.get("resolution_source") is None
                ):
                    cond = _LEG_SUFFIX.sub("", row["ext"])
                    rows.append((mid, oid, row["ext"], cond))
            return _Result(rows)

        # _write_prices calls:
        compiled = stmt.compile() if hasattr(stmt, "compile") else None
        sql_up = (str(compiled) if compiled is not None else sql).lstrip().upper()
        cparams = {**(compiled.params if compiled is not None else {}), **params}

        if sql_up.startswith("SELECT") and "FUTURES_OUTCOMES" in sql_up and "EXTERNAL_ID" in sql_up:
            mid = cparams.get("mid")
            if mid is None:
                mid = next((val for k, val in cparams.items() if "market_id" in k), None)
            return _Result(
                [
                    (oid, row["ext"])
                    for oid, row in sorted(self.outcomes.items())
                    if row["market_id"] == mid
                ]
            )
        if sql_up.startswith("UPDATE FUTURES_OUTCOMES"):
            oid = next((val for k, val in cparams.items() if k.startswith("id_") or k == "id"), None)
            if oid is None:
                for val in cparams.values():
                    if isinstance(val, int) and val in self.outcomes:
                        oid = val
                        break
            prob = cparams.get("current_probability")
            if oid is not None and oid in self.outcomes and prob is not None:
                self.outcomes[oid]["prob"] = prob
                self.outcomes[oid]["bid"] = cparams.get("current_yes_bid")
                self.outcomes[oid]["ask"] = cparams.get("current_yes_ask")
                return _Result([], rowcount=1)
            return _Result([], rowcount=0)
        return _Result([])

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


def _seed_state(
    monkeypatch,
    *,
    board_prob: float = 0.78,
    member_yes_prob: float = 0.78,
    member_no_prob: float = 0.22,
    raise_on_twin_sql: bool = False,
) -> tuple[_TwinSession, list[int]]:
    monkeypatch.setattr(v, "WRITERS", 1)
    monkeypatch.setattr(v.DeferredPoints, "read", classmethod(lambda cls, ids: cls()))
    monkeypatch.setattr(v.DeferredPoints, "save", lambda self: None)
    written_markets: list[int] = []
    real_write_market = v.write_market

    async def spy_write_market(session, *, market_id, **kwargs):
        written_markets.append(market_id)
        return await real_write_market(session, market_id=market_id, **kwargs)

    monkeypatch.setattr(v, "write_market", spy_write_market)

    session = _TwinSession(
        markets={
            1001: {"source": "polymarket", "status": "open", "settled_at": None},
            2002: {"source": "polymarket", "status": "open", "settled_at": None},
        },
        outcomes={
            101: {"market_id": 1001, "ext": _CID, "prob": board_prob, "bid": 0.77, "ask": 0.79},
            201: {
                "market_id": 2002,
                "ext": f"{_CID}_yes",
                "prob": member_yes_prob,
                "bid": 0.77,
                "ask": 0.79,
            },
            202: {
                "market_id": 2002,
                "ext": f"{_CID}_no",
                "prob": member_no_prob,
                "bid": 0.21,
                "ask": 0.23,
            },
        },
        raise_on_twin_sql=raise_on_twin_sql,
    )
    return session, written_markets


def _base_stats() -> dict:
    return {"errors": [], "unknown_outcomes": 0, "snapshots_written": 0}


@pytest.mark.asyncio
async def test_one_observation_writes_board_rung_and_member_yes_no_15187(monkeypatch):
    """One 30s observation on the field board writes the rung, member Yes, and member No=1-Yes."""
    session, written = _seed_state(monkeypatch, board_prob=0.78, member_yes_prob=0.78, member_no_prob=0.22)
    units = [v.Unit("22448", {1001: [(101, _CID)]})]
    found = {"22448": [clob.clob_item(_CID, 0.79, 0.80, 0.795)]}
    now = datetime.now(timezone.utc)
    fetched_at = now - timedelta(seconds=1)
    stats = _base_stats()

    await v._write_group(session, "polymarket", units, found, fetched_at, stats)

    assert stats["errors"] == []
    assert set(written) == {1001, 2002}
    assert session.outcomes[101]["prob"] == pytest.approx(0.795)
    assert session.outcomes[201]["prob"] == pytest.approx(0.795)
    assert session.outcomes[202]["prob"] == pytest.approx(0.205)


@pytest.mark.asyncio
async def test_already_diverged_member_converges_when_board_already_holds_quote_15187(monkeypatch):
    """If the board rung already holds 0.795 while member Yes still holds 0.78, one pass converges the member."""
    session, written = _seed_state(monkeypatch, board_prob=0.795, member_yes_prob=0.78, member_no_prob=0.22)
    session.outcomes[101]["bid"] = 0.79
    session.outcomes[101]["ask"] = 0.80
    units = [v.Unit("22448", {1001: [(101, _CID)]})]
    found = {"22448": [clob.clob_item(_CID, 0.79, 0.80, 0.795)]}
    now = datetime.now(timezone.utc)
    fetched_at = now - timedelta(seconds=1)
    stats = _base_stats()

    await v._write_group(session, "polymarket", units, found, fetched_at, stats)

    assert stats["errors"] == []
    assert written == [2002]
    assert session.outcomes[101]["prob"] == pytest.approx(0.795)
    assert session.outcomes[201]["prob"] == pytest.approx(0.795)
    assert session.outcomes[202]["prob"] == pytest.approx(0.205)


@pytest.mark.asyncio
async def test_twin_already_in_group_is_not_double_written_15187(monkeypatch):
    """When both board and member are already in group_units, exclude_ids prevents a duplicate twin job."""
    session, written = _seed_state(monkeypatch, board_prob=0.78, member_yes_prob=0.78, member_no_prob=0.22)
    units = [v.Unit("22448", {1001: [(101, _CID)], 2002: [(201, f"{_CID}_yes"), (202, f"{_CID}_no")]})]
    found = {"22448": [clob.clob_item(_CID, 0.79, 0.80, 0.795)]}
    now = datetime.now(timezone.utc)
    fetched_at = now - timedelta(seconds=1)
    stats = _base_stats()

    await v._write_group(session, "polymarket", units, found, fetched_at, stats)

    assert stats["errors"] == []
    assert sorted(written) == [1001, 2002]
    assert len(written) == 2
    assert session.outcomes[101]["prob"] == pytest.approx(0.795)
    assert session.outcomes[201]["prob"] == pytest.approx(0.795)
    assert session.outcomes[202]["prob"] == pytest.approx(0.205)


@pytest.mark.asyncio
async def test_twin_lookup_error_does_not_block_primary_write_15187(monkeypatch):
    """Gotcha #42: a failing condition-twin query is logged/counted and never drops the board write."""
    session, written = _seed_state(monkeypatch, raise_on_twin_sql=True)
    units = [v.Unit("22448", {1001: [(101, _CID)]})]
    found = {"22448": [clob.clob_item(_CID, 0.79, 0.80, 0.795)]}
    now = datetime.now(timezone.utc)
    fetched_at = now - timedelta(seconds=1)
    stats = _base_stats()

    await v._write_group(session, "polymarket", units, found, fetched_at, stats)

    assert written == [1001]
    assert session.outcomes[101]["prob"] == pytest.approx(0.795)
    assert session.rollbacks >= 1
    assert any("twin" in e.lower() for e in stats["errors"])
