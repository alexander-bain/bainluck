"""#14341 Call 365 — `has_price_history` on `GET /api/events/{id}`.

Proves that `/api/events/{id}` returns `has_price_history` (computed as
"the history route has any row to read": `OddsSnapshot` / `WinProbSnapshot`
across canonical + absorbed twin IDs, or `ESPNSnapshot` on the canonical event
id, never stored):
- True when `_latest_rows` is non-empty (0 extra queries).
- True when an uncached/non-latest odds row, win-prob row, or ESPN row exists
  (including null-price marker rows that `get_event_history` still reads).
- True when only an absorbed twin holds `OddsSnapshot` or `WinProbSnapshot`.
- False when only an absorbed twin holds `ESPNSnapshot` (`history` reads ESPN
  by canonical `event.id` only).
- False when no snapshot rows exist, and preserved on cached detail reads.
- Compiles to a single `EXISTS(...) OR EXISTS(...) OR EXISTS(...)` probe.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.models.models import Event, OddsSnapshot, Sport, WinProbSnapshot
from app.routes import events as events_route
from tests.test_series_fold_3810 import is_blend_fold, is_series_fold


class _Result:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)

    def scalars(self):
        return self

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class _HybridSession:
    """Routes `events`/`fold` reads to in-memory stubs and executes snapshot SQL on real SQLite."""

    def __init__(self, conn, event: Event, *, absorbed_ids: tuple[int, ...] = ()):
        self._conn = conn
        self.bind = conn.engine
        self._event = event
        self._absorbed_ids = absorbed_ids
        self.calls: list[str] = []

    async def execute(self, stmt, *args, **kwargs):
        sql = " ".join(str(stmt).split())
        self.calls.append(sql)
        if "FROM ei_percentiles" in sql:
            return _Result([])
        if "EXISTS" in sql and (
            "odds_snapshots" in sql
            or "win_prob_snapshots" in sql
            or "espn_snapshots" in sql
        ):
            return self._conn.execute(stmt, *args, **kwargs)
        if "FROM odds_snapshots" in sql:
            # Query latest_snapshots only for the canonical event (empty when snapshot lives on twin)
            rows = []
            for m in self._conn.execute(
                sa.select(OddsSnapshot.__table__).where(OddsSnapshot.event_id == self._event.id)
            ).mappings():
                d = dict(m)
                for col in ("captured_at", "valid_until"):
                    val = d.get(col)
                    if isinstance(val, datetime) and val.tzinfo is None:
                        d[col] = val.replace(tzinfo=timezone.utc)
                rows.append(SimpleNamespace(**d))
            return _Result(rows)
        if "FROM win_prob_snapshots" in sql:
            all_ids = (self._event.id, *self._absorbed_ids)
            rows = self._conn.execute(
                sa.select(WinProbSnapshot).where(WinProbSnapshot.event_id.in_(all_ids))
            ).scalars().all()
            return _Result(rows)
        if is_blend_fold(sql):
            return _Result(
                [
                    (
                        self._event.id,
                        self._event.home_team_name,
                        self._event.away_team_name,
                        None,
                        None,
                        False,
                        None,
                        None,
                        None,
                        None,
                    )
                ]
            )
        if is_series_fold(sql):
            return _Result(
                [
                    (self._event.id, self._event.home_team_name, self._event.away_team_name),
                    *(
                        (aid, self._event.home_team_name, self._event.away_team_name)
                        for aid in self._absorbed_ids
                    ),
                ]
            )
        if "FROM events" in sql:
            return _Result([self._event])
        return _Result([])


@pytest.fixture(autouse=True)
def _clean_detail_cache(monkeypatch):
    events_route._event_detail_cache.clear()
    events_route._DETAIL_FRESH_BUILDS.clear()

    async def _empty_teams(_db, needed=None):
        return {}

    monkeypatch.setattr(events_route, "_build_team_lookup", _empty_teams)
    yield
    events_route._event_detail_cache.clear()
    events_route._DETAIL_FRESH_BUILDS.clear()


def _make_snapshot_engine():
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            CREATE TABLE odds_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER NOT NULL,
                bookmaker VARCHAR(50) NOT NULL,
                home_moneyline INTEGER,
                away_moneyline INTEGER,
                home_spread FLOAT,
                home_spread_odds INTEGER,
                away_spread_odds INTEGER,
                over_under FLOAT,
                over_odds INTEGER,
                under_odds INTEGER,
                home_win_probability FLOAT,
                away_win_probability FLOAT,
                projected_home_score FLOAT,
                projected_away_score FLOAT,
                reading_count INTEGER DEFAULT 1,
                valid_until TIMESTAMP,
                captured_at TIMESTAMP NOT NULL
            )
            """
        )
        conn.exec_driver_sql(
            """
            CREATE TABLE win_prob_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER NOT NULL,
                source VARCHAR(50) NOT NULL,
                captured_at TIMESTAMP NOT NULL,
                home_win_probability FLOAT,
                away_win_probability FLOAT,
                draw_probability FLOAT,
                game_state TEXT,
                reading_count INTEGER DEFAULT 1,
                valid_until TIMESTAMP
            )
            """
        )
        conn.exec_driver_sql(
            """
            CREATE TABLE espn_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER NOT NULL,
                captured_at TIMESTAMP NOT NULL,
                home_win_probability FLOAT,
                away_win_probability FLOAT,
                home_score INTEGER,
                away_score INTEGER,
                game_clock VARCHAR(50),
                period VARCHAR(50)
            )
            """
        )
    return engine


def _make_event(eid: int = 101) -> Event:
    t0 = datetime(2024, 6, 15, 18, 0, tzinfo=timezone.utc)
    ev = Event(
        id=eid,
        sport_id=1,
        external_id=f"ev-{eid}",
        home_team_name="Northridge Oaks",
        away_team_name="Harbor Gulls",
        commence_time=t0,
        status="completed",
    )
    ev.sport = Sport(id=1, key="basketball_nba", name="NBA")
    return ev


@pytest.mark.asyncio
async def test_odds_snapshot_returns_true_without_extra_exists_query():
    engine = _make_snapshot_engine()
    ev = _make_event(101)
    with Session(engine) as s:
        s.add(
            OddsSnapshot(
                event_id=101,
                bookmaker="fanduel",
                home_moneyline=-120,
                away_moneyline=100,
                home_win_probability=0.54,
                away_win_probability=0.46,
                captured_at=ev.commence_time,
            )
        )
        s.commit()

    with engine.connect() as conn:
        db = _HybridSession(conn, ev)
        res = await events_route.get_event(101, db=db)

    assert res["has_price_history"] is True
    assert not any("EXISTS" in q.upper() for q in db.calls)


@pytest.mark.asyncio
async def test_odds_db_fallback_detects_non_null_spread_when_latest_rows_empty():
    engine = _make_snapshot_engine()
    t0 = datetime(2024, 6, 15, 18, 0, tzinfo=timezone.utc)
    with Session(engine) as s:
        s.add(
            OddsSnapshot(
                event_id=101,
                bookmaker="fanduel",
                home_spread=-3.5,
                captured_at=t0,
            )
        )
        s.commit()

    with engine.connect() as conn:
        db = _HybridSession(conn, _make_event(101))
        has_history = await events_route._check_event_has_price_history(
            db,
            (101,),
            latest_raw_snapshots=(),
        )

    assert has_history is True
    assert len(db.calls) == 1


@pytest.mark.asyncio
async def test_win_prob_only_returns_true_through_get_event():
    engine = _make_snapshot_engine()
    ev = _make_event(101)
    with Session(engine) as s:
        s.add(
            WinProbSnapshot(
                event_id=101,
                source="espn",
                home_win_probability=0.61,
                away_win_probability=0.39,
                captured_at=ev.commence_time,
            )
        )
        s.commit()

    with engine.connect() as conn:
        db = _HybridSession(conn, ev)
        res = await events_route.get_event(101, db=db)

    assert res["has_price_history"] is True
    assert any("EXISTS" in q.upper() for q in db.calls)


@pytest.mark.asyncio
async def test_folded_twin_snapshot_counts_toward_canonical_has_price_history():
    engine = _make_snapshot_engine()
    ev = _make_event(101)
    with Session(engine) as s:
        s.add(
            WinProbSnapshot(
                event_id=202,
                source="kalshi",
                home_win_probability=0.58,
                away_win_probability=0.42,
                captured_at=ev.commence_time,
            )
        )
        s.commit()

    with engine.connect() as conn:
        db = _HybridSession(conn, ev, absorbed_ids=(202,))
        res = await events_route.get_event(101, db=db)

    assert res["has_price_history"] is True


@pytest.mark.asyncio
async def test_null_only_row_returns_true_and_empty_event_returns_false_and_preserves_cache():
    engine = _make_snapshot_engine()
    ev_empty = _make_event(101)
    ev_null_odds = _make_event(102)
    ev_espn_twin = _make_event(103)
    with Session(engine) as s:
        # Null-only marker rows: get_event_history still reads them, so flag must be True.
        s.add(
            OddsSnapshot(
                event_id=102,
                bookmaker="draftkings",
                captured_at=ev_null_odds.commence_time,
            )
        )
        s.commit()
    with engine.begin() as conn:
        # An ESPN row on an absorbed twin (202) does NOT count for canonical 103
        # because `get_event_history` queries `espn_snapshots` by canonical `event.id` only.
        conn.exec_driver_sql(
            "INSERT INTO espn_snapshots (event_id, captured_at, home_score, away_score) "
            "VALUES (202, '2024-06-15 18:10:00', 10, 8)"
        )

    with engine.connect() as conn:
        db = _HybridSession(conn, ev_empty)
        first = await events_route.get_event(101, db=db)
        calls_after_miss = len(db.calls)
        second = await events_route.get_event(101, db=db)

        assert first["has_price_history"] is False
        assert second["has_price_history"] is False
        assert len(db.calls) == calls_after_miss

        assert (
            await events_route.get_event(102, db=_HybridSession(conn, ev_null_odds))
        )["has_price_history"] is True
        events_route._event_detail_cache.clear()
        assert (
            await events_route.get_event(103, db=_HybridSession(conn, ev_espn_twin, absorbed_ids=(202,)))
        )["has_price_history"] is False

    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO espn_snapshots (event_id, captured_at, home_score, away_score) "
            "VALUES (103, '2024-06-15 18:10:00', 10, 8)"
        )
    events_route._event_detail_cache.clear()
    with engine.connect() as conn:
        assert (
            await events_route.get_event(103, db=_HybridSession(conn, ev_espn_twin, absorbed_ids=(202,)))
        )["has_price_history"] is True


@pytest.mark.asyncio
async def test_pg_query_compiles_single_exists_probe():
    captured: list[str] = []

    class _CaptureSession:
        async def execute(self, stmt, *args, **kwargs):
            captured.append(
                str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
            )
            return _Result([False])

    assert await events_route._check_event_has_price_history(
        _CaptureSession(), (101, 202, 101), espn_event_id=101
    ) is False
    assert len(captured) == 1
    sql = " ".join(captured[0].split())
    assert sql.count("EXISTS (SELECT * FROM odds_snapshots WHERE odds_snapshots.event_id =") == 2
    assert sql.count("EXISTS (SELECT * FROM win_prob_snapshots WHERE win_prob_snapshots.event_id =") == 2
    assert sql.count("EXISTS (SELECT * FROM espn_snapshots WHERE espn_snapshots.event_id = 101)") == 1
    assert "espn_snapshots.event_id = 202" not in sql
    assert await events_route._check_event_has_price_history(_CaptureSession(), ()) is False
