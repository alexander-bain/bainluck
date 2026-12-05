"""#14789 follow-up: stored finished-event history serves fresh WIN_PROB_SOURCES copy."""

from __future__ import annotations

import contextlib
import copy
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import Response
from sqlalchemy import create_engine, event as sa_event
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.sqlite.base import DATETIME as _SQLITE_DATETIME
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.config.win_prob_sources import WIN_PROB_SOURCES
from app.models.models import Base, Event, Sport
from app.routes import events as events_route
from app.services import finished_event_history as feh
from app.utils import event_history_cache as ehc

UTC = timezone.utc

_OLD_KALSHI_DESC = (
    "Win probability from Kalshi, a CFTC-regulated prediction market where "
    "contracts trade on event outcomes."
)
_OLD_POLY_DESC = (
    "Win probability from Polymarket, the world's largest prediction market "
    "by volume."
)
_OLD_AGG_DESC = (
    "Bain Luck's aggregate probability, combining prediction markets "
    "(Kalshi, Polymarket). Outlier-resistant and staleness-aware."
)


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):
    return "TEXT"


class _AsyncSessionShim:
    def __init__(self, session: Session):
        self._s = session
        self.sync_session = session

    async def execute(self, statement, *a, **k):
        return self._s.execute(statement, *a, **k)

    def add_all(self, objs):
        self._s.add_all(objs)

    async def commit(self):
        self._s.commit()


def _stored_payload_with_old_copy(now: datetime) -> dict:
    kickoff = now - timedelta(hours=6)
    p1 = (kickoff + timedelta(minutes=10)).isoformat()
    p2 = (kickoff + timedelta(minutes=40)).isoformat()
    return {
        "event_id": 147891,
        "home_team": "Home Team",
        "away_team": "Away Team",
        "commence_time": kickoff.isoformat(),
        "completed_at": (kickoff + timedelta(hours=3)).isoformat(),
        "status": "completed",
        "time_domain": {"mode": "game"},
        "history": [],
        "bookmaker_history": {},
        "score_history": [],
        "espn_history": [],
        "win_prob_history": {
            "kalshi": [
                {"timestamp": p1, "home_probability": 0.55},
                {"timestamp": p2, "home_probability": 0.65},
            ],
            "polymarket": [
                {"timestamp": p1, "home_probability": 0.54},
                {"timestamp": p2, "home_probability": 0.66},
            ],
            "bainluck_aggregate": [
                {"timestamp": p1, "home_probability": 0.545},
                {"timestamp": p2, "home_probability": 0.655},
            ],
        },
        "evidence_contract": {"v": "7878.v1", "resolution_s": 300},
        "win_prob_sources": {
            "kalshi": {
                "display_name": "Kalshi",
                "type": "market",
                "color": "#22c55e",
                "dash_pattern": "8 4",
                "description": _OLD_KALSHI_DESC,
                "methodology": "old kalshi methodology",
                "attribution_url": "https://old.example/k",
                "attribution_name": "Old Kalshi",
                "snapshot_count": 2,
            },
            "polymarket": {
                "display_name": "Polymarket",
                "type": "market",
                "color": "#3b82f6",
                "dash_pattern": "8 4",
                "description": _OLD_POLY_DESC,
                "methodology": "old poly methodology",
                "attribution_url": "https://old.example/p",
                "attribution_name": "Old Polymarket",
                "snapshot_count": 2,
            },
            "bainluck_aggregate": {
                "display_name": "Old Bain Luck",
                "type": "aggregate",
                "color": "#1e293b",
                "dash_pattern": None,
                "description": _OLD_AGG_DESC,
                "methodology": "2 minutes of staleness",
                "attribution_url": "https://old.example/agg",
                "attribution_name": "Old Bain Luck",
                "snapshot_count": 2,
            },
            "custom_extra": {
                "display_name": "Custom",
                "description": "untouched unknown source",
                "snapshot_count": 42,
            },
        },
        "scoring_plays": [],
        "moments": [],
        "period_markers": [],
        "aggregate_line": None,
        "blend_edge_pinned": False,
        "blend_edge_observed_at": None,
        "blend_edge_fold_revision": None,
        "history_fold_revision": None,
        "pre_window_omitted": False,
        "served_range": "all",
        "range_fallback": None,
        "commence_time_is_kickoff": True,
        "pm_spread_data": None,
        "points": 0,
        "bookmaker_count": 0,
        "snapshot_count": 0,
        "espn_snapshot_count": 0,
        "on_demand_backfill": None,
    }


def _assert_sources_refreshed(served_sources: dict) -> None:
    for key in ("kalshi", "polymarket", "bainluck_aggregate"):
        cfg = WIN_PROB_SOURCES[key]
        entry = served_sources[key]
        assert entry["display_name"] == cfg["display_name"]
        assert entry["description"] == cfg["description"]
        assert entry["methodology"] == cfg["methodology"]
        assert entry["attribution_name"] == cfg["attribution_name"]
        assert entry["attribution_url"] == cfg["attribution_url"]
        assert entry["snapshot_count"] == 2
        assert _OLD_KALSHI_DESC not in entry["description"]
        assert _OLD_POLY_DESC not in entry["description"]
        assert "Kalshi, Polymarket" not in entry["description"]
        assert "staleness" not in entry["methodology"].lower()

    assert served_sources["custom_extra"]["snapshot_count"] == 42
    assert served_sources["custom_extra"]["description"] == "untouched unknown source"


def test_refresh_stored_win_prob_sources_updates_prose_and_preserves_counts():
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    stored = _stored_payload_with_old_copy(now)
    snapshot_before = copy.deepcopy(stored)

    refreshed = feh.refresh_stored_win_prob_sources(stored)

    assert stored == snapshot_before
    _assert_sources_refreshed(refreshed["win_prob_sources"])
    assert refreshed["win_prob_history"] == stored["win_prob_history"]


def test_derive_since_start_payload_refreshes_stored_win_prob_sources():
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    stored = _stored_payload_with_old_copy(now)

    derived = feh.derive_since_start_payload(
        stored,
        commence_time=now - timedelta(hours=6),
        omit_fn=lambda **kw: False,
        withhold_fn=lambda *a, **kw: None,
    )

    _assert_sources_refreshed(derived["win_prob_sources"])
    assert derived["served_range"] == "since_start"


@pytest.mark.asyncio
async def test_route_serves_current_win_prob_sources_from_stale_stored_snapshot(monkeypatch):
    ehc._reset_for_tests()
    feh._reset_claims_for_tests()
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    kickoff = now - timedelta(hours=6)
    completed = kickoff + timedelta(hours=3)

    orig_result_processor = _SQLITE_DATETIME.result_processor

    def _utc_result_processor(self, dialect, coltype):
        base_proc = orig_result_processor(self, dialect, coltype)
        if base_proc is None or not getattr(self, "timezone", False):
            return base_proc

        def _process(value):
            parsed = base_proc(value)
            if isinstance(parsed, datetime) and parsed.tzinfo is None:
                return parsed.replace(tzinfo=UTC)
            return parsed

        return _process

    monkeypatch.setattr(_SQLITE_DATETIME, "result_processor", _utc_result_processor)

    wanted_tables = [
        t for t in Base.metadata.sorted_tables if t.name in {"sports", "events"}
    ]
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=wanted_tables)

    @contextlib.asynccontextmanager
    async def _maker():
        session = Session(engine, expire_on_commit=False)

        @sa_event.listens_for(session, "loaded_as_persistent")
        def _reattach_utc(_sess, instance):
            for attr, value in list(instance.__dict__.items()):
                if isinstance(value, datetime) and value.tzinfo is None:
                    instance.__dict__[attr] = value.replace(tzinfo=UTC)

        try:
            yield _AsyncSessionShim(session)
        finally:
            session.close()

    try:
        sport = Sport(
            id=1,
            key="americanfootball_nfl",
            name="NFL",
            group="American Football",
            active=True,
        )
        event = Event(
            id=147891,
            sport_id=1,
            external_id="ext_147891",
            espn_id="espn_147891",
            home_team_name="Home Team",
            away_team_name="Away Team",
            commence_time=kickoff,
            commence_time_source="espn",
            status="completed",
            home_score=24,
            away_score=17,
            completed_at=completed,
            win_probability_sources={},
            box_score_data={},
        )
        async with _maker() as db:
            db.add_all([sport, event])
            await db.commit()

        stale_payload = _stored_payload_with_old_copy(now)
        tables_fp = {"small_tables": "ok"}

        async def _fake_small_tables_fp(_db, _event_id, _series_ids):
            return tables_fp

        async def _fake_read_status(_db, _event_id):
            async with _maker() as _fp_db:
                fp = feh.build_fingerprint(event, [], [147891], tables_fp)
                del _fp_db
            return "hit", {
                "v": 1,
                "fingerprint": fp,
                "payload": copy.deepcopy(stale_payload),
            }

        monkeypatch.setattr(feh, "session_supports_durable", lambda _db: True)
        monkeypatch.setattr(feh, "compute_small_tables_fingerprint", _fake_small_tables_fp)
        monkeypatch.setattr(feh, "read_finished_event_history_with_status", _fake_read_status)

        async with _maker() as db:
            served_all = await events_route.get_event_odds_history(
                147891,
                hours=48,
                chart_range="all",
                response=Response(),
                db=db,
                fresh=False,
            )
            served_since_start = await events_route.get_event_odds_history(
                147891,
                hours=48,
                chart_range="since_start",
                response=Response(),
                db=db,
                fresh=False,
            )

        _assert_sources_refreshed(served_all["win_prob_sources"])
        _assert_sources_refreshed(served_since_start["win_prob_sources"])
        assert len(served_all["win_prob_history"]["kalshi"]) == 2
        assert len(served_since_start["win_prob_history"]["kalshi"]) == 2
    finally:
        engine.dispose()
        ehc._reset_for_tests()
        feh._reset_claims_for_tests()
