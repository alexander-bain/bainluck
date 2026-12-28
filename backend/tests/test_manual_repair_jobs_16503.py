"""#16503 — Offline coverage for the four manual repair jobs.

Verifies without network or production access that:
1. `check_snapshot_sparsity` / `_check_and_backfill` import cleanly (no dead
   `record_task_metric`), query `e.home_team_name` / `e.away_team_name`, orient
   reversed h2h outcomes by team name rather than position, close
   `OddsAPIService`, and pass a coroutine to `_tracked_run`.
2. `_backfill_historical_for_sport` orients reversed h2h outcomes by team name
   and closes `OddsAPIService`.
3. `_lookup_and_backfill_missing_extids` links `external_id`, orients reversed
   h2h outcomes to our event's home/away teams even if API teams are swapped,
   and closes `OddsAPIService`.
4. `_fetch_and_write_espn_periods` uses `ESPNAPIService` (not the removed
   `ESPNApiClient` context manager), writes period markers + `box_score_data`,
   handles `context is None` authority-dark safely, and closes the client.
"""

from __future__ import annotations

import asyncio
import importlib
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

import app.services.espn_api as espn_api
import app.services.finished_event_history as finished_history
import app.services.odds_api as odds_api
import app.tasks as tasks_pkg
import app.tasks.game_state_backfill as game_state_backfill
import app.tasks.redis_state as redis_state
import app.tasks.snapshot_sparsity as snapshot_sparsity
from app.models.models import WinProbSnapshot

_FROZEN_NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return _FROZEN_NOW if tz is not None else _FROZEN_NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    monkeypatch.setattr(snapshot_sparsity, "datetime", _FrozenDatetime)


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _FakeResult:
    def __init__(self, rows=None):
        self._rows = list(rows or [])

    def all(self):
        return list(self._rows)


class _FakeSession:
    def __init__(
        self,
        rows_by_call: list[list],
        *,
        existing_ext_ids: dict[str, int] | None = None,
        fail_update_ext_ids: set[str] | None = None,
    ):
        self._rows_by_call = list(rows_by_call)
        self._existing_ext_ids = dict(existing_ext_ids or {})
        self._fail_update_ext_ids = set(fail_update_ext_ids or ())
        self.sql_log: list[str] = []
        self.inserted: list[dict] = []
        self.updated_params: list[dict] = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self.sql_log.append(sql)
        if "SELECT id FROM events WHERE external_id = :ext_id" in sql:
            ext_id = (params or {}).get("ext_id")
            event_id = (params or {}).get("event_id")
            owner_id = self._existing_ext_ids.get(ext_id)
            if owner_id is not None and owner_id != event_id:
                return _FakeResult([SimpleNamespace(id=owner_id)])
            return _FakeResult([])
        if "INSERT INTO odds_snapshots" in sql:
            compiled = stmt.compile(dialect=postgresql.dialect())
            self.inserted.append(compiled.params)
            return _FakeResult([])
        if "UPDATE events SET external_id" in sql:
            p = dict(params or {})
            if p.get("ext_id") in self._fail_update_ext_ids:
                raise IntegrityError("UPDATE events", p, Exception("duplicate key value"))
            self.updated_params.append(p)
            if p.get("ext_id") is not None and p.get("event_id") is not None:
                self._existing_ext_ids[p["ext_id"]] = p["event_id"]
            return _FakeResult([])
        rows = self._rows_by_call.pop(0) if self._rows_by_call else []
        return _FakeResult(rows)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


class _FakeOddsService:
    BASE_URL = "https://api.the-odds-api.com/v4"

    def __init__(self, responses: list[_FakeResponse]):
        self.api_key = "test-key"
        self.last_requests_remaining = 42
        self.closed = False
        self._responses = list(responses)
        self.client = SimpleNamespace(get=self._get)

    async def _get(self, url, params=None):
        return self._responses.pop(0) if self._responses else _FakeResponse(404, {})

    def _capture_quota(self, response):
        return None

    async def close(self):
        self.closed = True


def _ctx(session):
    class _Ctx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_exc):
            return False

    return _Ctx()


def test_snapshot_sparsity_imports_cleanly_without_record_task_metric():
    mod = importlib.reload(snapshot_sparsity)
    assert not hasattr(mod, "record_task_metric")


def test_check_snapshot_sparsity_celery_wrapper_passes_coroutine_to_tracked_run(monkeypatch):
    seen = {}

    def _fake_tracked_run(name, coro):
        seen["name"] = name
        seen["is_coro"] = asyncio.iscoroutine(coro)
        coro.close()
        return {"sparse_events": 0, "backfilled": 0}

    monkeypatch.setattr(tasks_pkg, "_tracked_run", _fake_tracked_run)
    result = tasks_pkg.check_snapshot_sparsity.run()
    assert result == {"sparse_events": 0, "backfilled": 0}
    assert seen == {"name": "check_snapshot_sparsity", "is_coro": True}


def test_check_and_backfill_uses_team_name_columns_and_orients_outcomes(monkeypatch):
    commence = datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc)
    event_row = SimpleNamespace(
        id=101,
        sport_key="basketball_nba",
        home_team_name="Harbor Hawks",
        away_team_name="Canyon Owls",
        commence_time=commence,
        external_id="odds-ext-101",
        snapshot_count=2,
    )
    session = _FakeSession([[event_row]])
    payload = {
        "timestamp": "2026-12-25T19:00:00Z",
        "next_timestamp": "2026-12-26T05:00:00Z",
        "data": [
            {
                "id": "odds-ext-101",
                "home_team": "Harbor Hawks",
                "away_team": "Canyon Owls",
                "bookmakers": [
                    {
                        "key": "example_book",
                        "markets": [
                            {
                                "key": "h2h",
                                # Away listed FIRST — must still store Harbor Hawks as home.
                                "outcomes": [
                                    {"name": "Canyon Owls", "price": 150},
                                    {"name": "Harbor Hawks", "price": -170},
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
    }
    service = _FakeOddsService([_FakeResponse(200, payload)])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(session))
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: None)
    monkeypatch.setattr(odds_api, "OddsAPIService", lambda: service)
    monkeypatch.setattr(finished_history, "invalidate_finished_event_history", AsyncMock())

    result = asyncio.run(snapshot_sparsity._check_and_backfill())

    assert "e.home_team_name" in session.sql_log[0]
    assert "e.away_team_name" in session.sql_log[0]
    assert "e.home_team," not in session.sql_log[0]
    assert result["sparse_events"] == 1
    assert result["backfilled"] == 1
    assert service.closed is True
    assert len(session.inserted) == 1
    row = session.inserted[0]
    assert row["home_moneyline"] == -170
    assert row["away_moneyline"] == 150
    assert row["home_win_probability"] > row["away_win_probability"]
    assert row["home_win_probability"] + row["away_win_probability"] == pytest.approx(1.0)


def test_backfill_historical_for_sport_orients_outcomes_and_closes_service(monkeypatch):
    commence = datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc)
    event_row = SimpleNamespace(
        id=202,
        home_team_name="Harbor Hawks",
        away_team_name="Canyon Owls",
        commence_time=commence,
        external_id="odds-ext-202",
        status="completed",
        snap_count=1,
    )
    session = _FakeSession([[event_row]])
    payload = {
        "timestamp": "2026-12-25T19:00:00Z",
        "next_timestamp": "2026-12-26T05:00:00Z",
        "data": [
            {
                "id": "odds-ext-202",
                "home_team": "Harbor Hawks",
                "away_team": "Canyon Owls",
                "bookmakers": [
                    {
                        "key": "example_book",
                        "markets": [
                            {
                                "key": "h2h",
                                "outcomes": [
                                    {"name": "Canyon Owls", "price": 140},
                                    {"name": "Harbor Hawks", "price": -160},
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
    }
    service = _FakeOddsService([_FakeResponse(200, payload)])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(session))
    monkeypatch.setattr(odds_api, "OddsAPIService", lambda: service)
    monkeypatch.setattr(finished_history, "invalidate_finished_event_history", AsyncMock())

    result = asyncio.run(
        snapshot_sparsity._backfill_historical_for_sport("basketball_nba", days_back=7)
    )

    assert result["total_new_snapshots"] == 1
    assert service.closed is True
    row = session.inserted[0]
    assert row["home_moneyline"] == -160
    assert row["away_moneyline"] == 140
    assert row["home_win_probability"] > row["away_win_probability"]
    assert row["home_win_probability"] + row["away_win_probability"] == pytest.approx(1.0)


def test_lookup_and_backfill_missing_extids_links_and_orients_swapped_teams(monkeypatch):
    commence = datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc)
    event_row = SimpleNamespace(
        id=303,
        home_team_name="Harbor Hawks",
        away_team_name="Canyon Owls",
        commence_time=commence,
        external_id=None,
        status="completed",
        snap_count=0,
    )
    session = _FakeSession([[event_row]])
    lookup_payload = {
        "data": [
            {
                "id": "odds-ext-303",
                # API swapped home/away relative to our Event row.
                "home_team": "Canyon Owls",
                "away_team": "Harbor Hawks",
                "commence_time": "2026-12-25T20:00:00Z",
            }
        ]
    }
    hist_payload = {
        "timestamp": "2026-12-25T19:00:00Z",
        "next_timestamp": "2026-12-26T05:00:00Z",
        "data": [
            {
                "id": "odds-ext-303",
                "home_team": "Canyon Owls",
                "away_team": "Harbor Hawks",
                "bookmakers": [
                    {
                        "key": "example_book",
                        "markets": [
                            {
                                "key": "h2h",
                                "outcomes": [
                                    {"name": "Canyon Owls", "price": 180},
                                    {"name": "Harbor Hawks", "price": -210},
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
    }
    service = _FakeOddsService(
        [_FakeResponse(200, lookup_payload), _FakeResponse(200, hist_payload)]
    )
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(session))
    monkeypatch.setattr(odds_api, "OddsAPIService", lambda: service)
    monkeypatch.setattr(finished_history, "invalidate_finished_event_history", AsyncMock())

    result = asyncio.run(
        snapshot_sparsity._lookup_and_backfill_missing_extids("basketball_nba", days_back=7)
    )

    assert result["linked"] == 1
    assert result["backfilled_snaps"] == 1
    assert service.closed is True
    assert session.updated_params == [{"ext_id": "odds-ext-303", "event_id": 303}]
    row = session.inserted[0]
    assert row["home_moneyline"] == -210
    assert row["away_moneyline"] == 180
    assert row["home_win_probability"] > row["away_win_probability"]
    assert row["home_win_probability"] + row["away_win_probability"] == pytest.approx(1.0)


class _RecordingSession:
    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)


@pytest.mark.parametrize("context,expected_written", [
    (
        {
            "scoring_plays": [
                {"period": 1, "home_score": 2, "away_score": 0},
                {"period": 2, "home_score": 5, "away_score": 3},
            ]
        },
        2,
    ),
    (None, 0),
])
def test_fetch_and_write_espn_periods_uses_espn_api_service_and_closes(
    monkeypatch, context, expected_written
):
    created = []

    class _FakeESPNService:
        def __init__(self):
            self.closed = False
            created.append(self)

        async def get_event_context(self, sport_key, espn_id):
            assert sport_key == "basketball_nba"
            assert espn_id == "999001"
            return context

        async def close(self):
            self.closed = True

    monkeypatch.setattr(espn_api, "ESPNAPIService", _FakeESPNService)

    session = _RecordingSession()
    commence = datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc)
    event = SimpleNamespace(
        id=404,
        espn_id="999001",
        commence_time=commence,
        box_score_data=None,
    )
    score_timestamps = {
        (2, 0): datetime(2026, 12, 25, 20, 15, tzinfo=timezone.utc),
        (5, 3): datetime(2026, 12, 25, 20, 45, tzinfo=timezone.utc),
    }

    written = asyncio.run(
        game_state_backfill._fetch_and_write_espn_periods(
            session, event, "basketball_nba", score_timestamps
        )
    )

    assert len(created) == 1
    assert created[0].closed is True
    assert written == expected_written
    if expected_written:
        assert event.box_score_data == context
        assert all(isinstance(o, WinProbSnapshot) for o in session.added)
    else:
        assert event.box_score_data is None
        assert session.added == []


@pytest.mark.parametrize("outcomes_order", [
    [
        {"name": "Canyon Owls", "price": 180},
        {"name": "Harbor Hawks", "price": -210},
    ],
    [
        {"name": "Harbor Hawks", "price": -210},
        {"name": "Canyon Owls", "price": 180},
    ],
])
def test_swapped_provider_teams_preserve_home_away_across_all_three_repairs(
    monkeypatch, outcomes_order
):
    """#16503 Checker finding 1: sparse and sport repairs align to stored home/away."""
    commence = datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc)
    hist_payload = {
        "timestamp": "2026-12-25T19:00:00Z",
        "next_timestamp": "2026-12-26T05:00:00Z",
        "data": [
            {
                "id": "odds-ext-505",
                "home_team": "Canyon Owls",
                "away_team": "Harbor Hawks",
                "commence_time": "2026-12-25T20:00:00Z",
                "bookmakers": [
                    {
                        "key": "example_book",
                        "markets": [{"key": "h2h", "outcomes": outcomes_order}],
                    }
                ],
            }
        ],
    }

    monkeypatch.setattr(redis_state, "get_redis_client", lambda: None)
    monkeypatch.setattr(finished_history, "invalidate_finished_event_history", AsyncMock())

    # 1. Lookup
    lookup_event = SimpleNamespace(
        id=505,
        home_team_name="Harbor Hawks",
        away_team_name="Canyon Owls",
        commence_time=commence,
        external_id=None,
        status="completed",
        snap_count=0,
    )
    s_lookup = _FakeSession([[lookup_event]])
    svc_lookup = _FakeOddsService([_FakeResponse(200, hist_payload), _FakeResponse(200, hist_payload)])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_lookup))
    monkeypatch.setattr(odds_api, "OddsAPIService", lambda: svc_lookup)
    asyncio.run(snapshot_sparsity._lookup_and_backfill_missing_extids("basketball_nba", days_back=7))

    # 2. Sparse repair
    sparse_event = SimpleNamespace(
        id=505,
        sport_key="basketball_nba",
        home_team_name="Harbor Hawks",
        away_team_name="Canyon Owls",
        commence_time=commence,
        external_id="odds-ext-505",
        snapshot_count=2,
    )
    s_sparse = _FakeSession([[sparse_event]])
    svc_sparse = _FakeOddsService([_FakeResponse(200, hist_payload)])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_sparse))
    monkeypatch.setattr(odds_api, "OddsAPIService", lambda: svc_sparse)
    asyncio.run(snapshot_sparsity._check_and_backfill())

    # 3. Sport repair
    sport_event = SimpleNamespace(
        id=505,
        home_team_name="Harbor Hawks",
        away_team_name="Canyon Owls",
        commence_time=commence,
        external_id="odds-ext-505",
        status="completed",
        snap_count=2,
    )
    s_sport = _FakeSession([[sport_event]])
    svc_sport = _FakeOddsService([_FakeResponse(200, hist_payload)])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_sport))
    monkeypatch.setattr(odds_api, "OddsAPIService", lambda: svc_sport)
    asyncio.run(snapshot_sparsity._backfill_historical_for_sport("basketball_nba", days_back=7))

    for label, session in (("lookup", s_lookup), ("sparse", s_sparse), ("sport", s_sport)):
        assert len(session.inserted) == 1, label
        row = session.inserted[0]
        assert row["home_moneyline"] == -210, label
        assert row["away_moneyline"] == 180, label
        assert row["home_win_probability"] == pytest.approx(0.6548, abs=5e-4), label
        assert row["away_win_probability"] == pytest.approx(0.3452, abs=5e-4), label


def test_exact_match_beats_fuzzy_for_shared_opening_words(monkeypatch):
    """#16503 Checker finding 1: teams sharing two opening words never swap under fuzzy."""
    commence = datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc)
    home = "North Valley Owls"
    away = "North Valley Foxes"
    payload = {
        "timestamp": "2026-12-25T19:00:00Z",
        "next_timestamp": "2026-12-26T05:00:00Z",
        "data": [
            {
                "id": "odds-ext-606",
                "home_team": away,
                "away_team": home,
                "commence_time": "2026-12-25T20:00:00Z",
                "bookmakers": [
                    {
                        "key": "example_book",
                        "markets": [
                            {
                                "key": "h2h",
                                "outcomes": [
                                    {"name": away, "price": 180},
                                    {"name": home, "price": -210},
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
    }

    home_odds, away_odds, home_prob, away_prob = snapshot_sparsity._extract_h2h_home_away(
        payload["data"][0]["bookmakers"][0]["markets"][0]["outcomes"],
        home,
        away,
        fuzzy=True,
    )
    assert (home_odds, away_odds) == (-210, 180)
    assert home_prob == pytest.approx(0.6548, abs=5e-4)
    assert away_prob == pytest.approx(0.3452, abs=5e-4)

    monkeypatch.setattr(redis_state, "get_redis_client", lambda: None)
    monkeypatch.setattr(finished_history, "invalidate_finished_event_history", AsyncMock())
    lookup_event = SimpleNamespace(
        id=606,
        home_team_name=home,
        away_team_name=away,
        commence_time=commence,
        external_id=None,
        status="completed",
        snap_count=0,
    )
    s_lookup = _FakeSession([[lookup_event]])
    svc_lookup = _FakeOddsService([_FakeResponse(200, payload), _FakeResponse(200, payload)])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_lookup))
    monkeypatch.setattr(odds_api, "OddsAPIService", lambda: svc_lookup)
    asyncio.run(snapshot_sparsity._lookup_and_backfill_missing_extids("basketball_nba", days_back=7))
    assert s_lookup.inserted[0]["home_moneyline"] == -210
    assert s_lookup.inserted[0]["away_moneyline"] == 180


def test_three_way_soccer_retains_draw_mass_across_all_three_repairs(monkeypatch):
    """#16503 Checker finding 2: +100 home / +300 away / +200 draw -> 46.15% / 23.08%."""
    commence = datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc)
    payload = {
        "timestamp": "2026-12-25T19:00:00Z",
        "next_timestamp": "2026-12-26T05:00:00Z",
        "data": [
            {
                "id": "odds-ext-707",
                "home_team": "Harbor United",
                "away_team": "Canyon City",
                "commence_time": "2026-12-25T20:00:00Z",
                "bookmakers": [
                    {
                        "key": "example_book",
                        "markets": [
                            {
                                "key": "h2h",
                                "outcomes": [
                                    {"name": "Harbor United", "price": 100},
                                    {"name": "Canyon City", "price": 300},
                                    {"name": "Draw", "price": 200},
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
    }

    monkeypatch.setattr(redis_state, "get_redis_client", lambda: None)
    monkeypatch.setattr(finished_history, "invalidate_finished_event_history", AsyncMock())

    lookup_event = SimpleNamespace(
        id=707,
        home_team_name="Harbor United",
        away_team_name="Canyon City",
        commence_time=commence,
        external_id=None,
        status="completed",
        snap_count=0,
    )
    s_lookup = _FakeSession([[lookup_event]])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_lookup))
    monkeypatch.setattr(
        odds_api,
        "OddsAPIService",
        lambda: _FakeOddsService([_FakeResponse(200, payload), _FakeResponse(200, payload)]),
    )
    asyncio.run(snapshot_sparsity._lookup_and_backfill_missing_extids("soccer_epl", days_back=7))

    sparse_event = SimpleNamespace(
        id=707,
        sport_key="soccer_epl",
        home_team_name="Harbor United",
        away_team_name="Canyon City",
        commence_time=commence,
        external_id="odds-ext-707",
        snapshot_count=2,
    )
    s_sparse = _FakeSession([[sparse_event]])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_sparse))
    monkeypatch.setattr(
        odds_api, "OddsAPIService", lambda: _FakeOddsService([_FakeResponse(200, payload)])
    )
    asyncio.run(snapshot_sparsity._check_and_backfill())

    sport_event = SimpleNamespace(
        id=707,
        home_team_name="Harbor United",
        away_team_name="Canyon City",
        commence_time=commence,
        external_id="odds-ext-707",
        status="completed",
        snap_count=2,
    )
    s_sport = _FakeSession([[sport_event]])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_sport))
    monkeypatch.setattr(
        odds_api, "OddsAPIService", lambda: _FakeOddsService([_FakeResponse(200, payload)])
    )
    asyncio.run(snapshot_sparsity._backfill_historical_for_sport("soccer_epl", days_back=7))

    for label, session in (("lookup", s_lookup), ("sparse", s_sparse), ("sport", s_sport)):
        row = session.inserted[0]
        assert row["home_moneyline"] == 100, label
        assert row["away_moneyline"] == 300, label
        assert row["home_win_probability"] == pytest.approx(6 / 13, abs=1e-4), label
        assert row["away_win_probability"] == pytest.approx(3 / 13, abs=1e-4), label
        assert 1.0 - (row["home_win_probability"] + row["away_win_probability"]) == pytest.approx(
            4 / 13, abs=1e-4
        ), label


@pytest.mark.parametrize("sport_key,periods,expected_labels", [
    (
        "basketball_nba",
        [1, 2, 3, 4, 5],
        ["1st Quarter", "2nd Quarter", "3rd Quarter", "4th Quarter", "OT"],
    ),
    (
        "basketball_nba",
        [1, 2, 3, 4, 5, 6],
        ["1st Quarter", "2nd Quarter", "3rd Quarter", "4th Quarter", "OT", "2OT"],
    ),
    (
        "basketball_nba",
        [1, 2, 3, 4],
        ["1st Quarter", "2nd Quarter", "3rd Quarter", "4th Quarter"],
    ),
    (
        "basketball_ncaab",
        [1, 2],
        ["1st Half", "2nd Half"],
    ),
    (
        "basketball_ncaab",
        [1, 2, 3],
        ["1st Half", "2nd Half", "OT"],
    ),
    (
        "basketball_wncaab",
        [1, 2, 3, 4],
        ["1st Quarter", "2nd Quarter", "3rd Quarter", "4th Quarter"],
    ),
    (
        "basketball_wncaab",
        [1, 2, 3, 4, 5],
        ["1st Quarter", "2nd Quarter", "3rd Quarter", "4th Quarter", "OT"],
    ),
    (
        "icehockey_nhl",
        [1, 2, 3, 4],
        ["1st Period", "2nd Period", "3rd Period", "OT"],
    ),
    (
        "soccer_epl",
        [1, 2, 3, 4, 5],
        ["1st Half", "2nd Half", "1ET", "2ET", "PK"],
    ),
    (
        "baseball_mlb",
        [1, 2, 3, 4, 5],
        ["1st Inning", "2nd Inning", "3rd Inning", "4th Inning", "5th Inning"],
    ),
])
def test_fetch_and_write_espn_periods_uses_sport_for_overtime_vs_baseball(
    monkeypatch, sport_key, periods, expected_labels
):
    """#16503 Checker finding 3: basketball OT is never labelled as baseball innings."""
    context = {
        "scoring_plays": [
            {"period": p, "home_score": p * 2, "away_score": p} for p in periods
        ]
    }

    class _FakeESPNService:
        async def get_event_context(self, _sport_key, _espn_id):
            return context

        async def close(self):
            return None

    monkeypatch.setattr(espn_api, "ESPNAPIService", _FakeESPNService)

    session = _RecordingSession()
    commence = datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc)
    event = SimpleNamespace(
        id=808,
        espn_id="999808",
        commence_time=commence,
        box_score_data=None,
    )
    score_timestamps = {
        (p * 2, p): datetime(2026, 12, 25, 20, p * 5, tzinfo=timezone.utc) for p in periods
    }

    written = asyncio.run(
        game_state_backfill._fetch_and_write_espn_periods(
            session, event, sport_key, score_timestamps
        )
    )
    assert written == len(expected_labels)
    assert [snap.game_state["period"] for snap in session.added] == expected_labels


@pytest.mark.parametrize("game_order", ["later_first", "opener_first"])
def test_doubleheader_lookup_matches_exact_start_regardless_of_order(monkeypatch, game_order):
    """#16503 Checker #8123758203: doubleheader opener links exact start across all 3 repairs."""
    opener_time = datetime(2026, 12, 25, 17, 0, tzinfo=timezone.utc)   # 9:00 AM PT
    later_time = datetime(2026, 12, 25, 20, 45, tzinfo=timezone.utc)   # 12:45 PM PT
    opener_ev = {
        "id": "odds-dh-g1",
        "home_team": "Harbor Pilots",
        "away_team": "Canyon Wolves",
        "commence_time": "2026-12-25T17:00:00Z",
        "bookmakers": [
            {
                "key": "example_book",
                "markets": [
                    {
                        "key": "h2h",
                        "outcomes": [
                            {"name": "Harbor Pilots", "price": -210},
                            {"name": "Canyon Wolves", "price": 180},
                        ],
                    }
                ],
            }
        ],
    }
    later_ev = {
        "id": "odds-dh-g2",
        "home_team": "Harbor Pilots",
        "away_team": "Canyon Wolves",
        "commence_time": "2026-12-25T20:45:00Z",
        "bookmakers": [
            {
                "key": "example_book",
                "markets": [
                    {
                        "key": "h2h",
                        "outcomes": [
                            {"name": "Harbor Pilots", "price": 120},
                            {"name": "Canyon Wolves", "price": -145},
                        ],
                    }
                ],
            }
        ],
    }
    ordered = [later_ev, opener_ev] if game_order == "later_first" else [opener_ev, later_ev]
    payload = {
        "timestamp": "2026-12-25T16:00:00Z",
        "next_timestamp": "2026-12-26T05:00:00Z",
        "data": ordered,
    }

    monkeypatch.setattr(redis_state, "get_redis_client", lambda: None)
    monkeypatch.setattr(finished_history, "invalidate_finished_event_history", AsyncMock())

    # 1. Lookup must link game 1 (exact start match) and write -210/+180.
    lookup_event = SimpleNamespace(
        id=909,
        home_team_name="Harbor Pilots",
        away_team_name="Canyon Wolves",
        commence_time=opener_time,
        external_id=None,
        status="completed",
        snap_count=0,
    )
    s_lookup = _FakeSession([[lookup_event]])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_lookup))
    monkeypatch.setattr(
        odds_api,
        "OddsAPIService",
        lambda: _FakeOddsService([_FakeResponse(200, payload), _FakeResponse(200, payload)]),
    )
    res_lookup = asyncio.run(
        snapshot_sparsity._lookup_and_backfill_missing_extids("baseball_mlb", days_back=7)
    )
    assert res_lookup["linked"] == 1
    assert s_lookup.updated_params == [{"ext_id": "odds-dh-g1", "event_id": 909}]
    linked_ext_id = s_lookup.updated_params[0]["ext_id"]

    # 2. Sparse repair with linked ext_id must record -210/+180.
    sparse_event = SimpleNamespace(
        id=909,
        sport_key="baseball_mlb",
        home_team_name="Harbor Pilots",
        away_team_name="Canyon Wolves",
        commence_time=opener_time,
        external_id=linked_ext_id,
        snapshot_count=2,
    )
    s_sparse = _FakeSession([[sparse_event]])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_sparse))
    monkeypatch.setattr(
        odds_api, "OddsAPIService", lambda: _FakeOddsService([_FakeResponse(200, payload)])
    )
    asyncio.run(snapshot_sparsity._check_and_backfill())

    # 3. Sport repair with linked ext_id must record -210/+180.
    sport_event = SimpleNamespace(
        id=909,
        home_team_name="Harbor Pilots",
        away_team_name="Canyon Wolves",
        commence_time=opener_time,
        external_id=linked_ext_id,
        status="completed",
        snap_count=2,
    )
    s_sport = _FakeSession([[sport_event]])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_sport))
    monkeypatch.setattr(
        odds_api, "OddsAPIService", lambda: _FakeOddsService([_FakeResponse(200, payload)])
    )
    asyncio.run(snapshot_sparsity._backfill_historical_for_sport("baseball_mlb", days_back=7))

    for label, session in (("lookup", s_lookup), ("sparse", s_sparse), ("sport", s_sport)):
        assert len(session.inserted) == 1, label
        row = session.inserted[0]
        assert row["home_moneyline"] == -210, label
        assert row["away_moneyline"] == 180, label


def test_lookup_leaves_ambiguous_same_start_tie_unlinked(monkeypatch):
    """#16503 Checker #8123758203: genuine ambiguity stays unlinked with zero writes."""
    commence = datetime(2026, 12, 25, 17, 0, tzinfo=timezone.utc)
    payload = {
        "timestamp": "2026-12-25T16:00:00Z",
        "next_timestamp": "2026-12-26T05:00:00Z",
        "data": [
            {
                "id": "odds-tie-a",
                "home_team": "Harbor Pilots",
                "away_team": "Canyon Wolves",
                "commence_time": "2026-12-25T17:00:00Z",
            },
            {
                "id": "odds-tie-b",
                "home_team": "Harbor Pilots",
                "away_team": "Canyon Wolves",
                "commence_time": "2026-12-25T17:00:00Z",
            },
        ],
    }
    lookup_event = SimpleNamespace(
        id=910,
        home_team_name="Harbor Pilots",
        away_team_name="Canyon Wolves",
        commence_time=commence,
        external_id=None,
        status="completed",
        snap_count=0,
    )
    session = _FakeSession([[lookup_event]])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(session))
    monkeypatch.setattr(
        odds_api, "OddsAPIService", lambda: _FakeOddsService([_FakeResponse(200, payload)])
    )
    res = asyncio.run(
        snapshot_sparsity._lookup_and_backfill_missing_extids("baseball_mlb", days_back=7)
    )
    assert res["linked"] == 0
    assert res["backfilled_snaps"] == 0
    assert session.updated_params == []
    assert session.inserted == []


def test_historical_calls_request_american_odds_format_across_all_three_repairs(monkeypatch):
    """#16503 Coordinator #8139843135 / format check: omit -> decimal, american -> American."""
    commence = datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc)

    def _board(outcomes: list[dict]) -> dict:
        return {
            "timestamp": "2026-12-25T19:00:00Z",
            "next_timestamp": "2026-12-26T05:00:00Z",
            "data": [
                {
                    "id": "odds-fmt-707",
                    "home_team": "Harbor United",
                    "away_team": "Canyon City",
                    "commence_time": "2026-12-25T20:00:00Z",
                    "bookmakers": [
                        {
                            "key": "example_book",
                            "markets": [{"key": "h2h", "outcomes": outcomes}],
                        }
                    ],
                }
            ],
        }

    american_board = _board(
        [
            {"name": "Harbor United", "price": 100},
            {"name": "Canyon City", "price": 300},
            {"name": "Draw", "price": 200},
        ]
    )
    decimal_board = _board(
        [
            {"name": "Harbor United", "price": 2.0},
            {"name": "Canyon City", "price": 4.0},
            {"name": "Draw", "price": 3.0},
        ]
    )

    seen_formats: dict[str, list[str | None]] = {"lookup": [], "sparse": [], "sport": []}

    class _FormatAwareOddsService:
        BASE_URL = "https://api.the-odds-api.com/v4"

        def __init__(self, label: str, max_ok: int):
            self.api_key = "test-key"
            self.last_requests_remaining = 42
            self.closed = False
            self._label = label
            self._remaining_ok = max_ok
            self.client = SimpleNamespace(get=self._get)

        async def _get(self, url, params=None):
            fmt = (params or {}).get("oddsFormat")
            seen_formats[self._label].append(fmt)
            if self._remaining_ok <= 0:
                return _FakeResponse(404, {})
            self._remaining_ok -= 1
            # Default response from The Odds API when oddsFormat is omitted is decimal.
            return _FakeResponse(
                200, american_board if fmt == "american" else decimal_board
            )

        def _capture_quota(self, response):
            return None

        async def close(self):
            self.closed = True

    monkeypatch.setattr(redis_state, "get_redis_client", lambda: None)
    monkeypatch.setattr(finished_history, "invalidate_finished_event_history", AsyncMock())

    lookup_event = SimpleNamespace(
        id=707,
        home_team_name="Harbor United",
        away_team_name="Canyon City",
        commence_time=commence,
        external_id=None,
        status="completed",
        snap_count=0,
    )
    s_lookup = _FakeSession([[lookup_event]])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_lookup))
    monkeypatch.setattr(
        odds_api, "OddsAPIService", lambda: _FormatAwareOddsService("lookup", max_ok=2)
    )
    asyncio.run(snapshot_sparsity._lookup_and_backfill_missing_extids("soccer_epl", days_back=7))

    sparse_event = SimpleNamespace(
        id=707,
        sport_key="soccer_epl",
        home_team_name="Harbor United",
        away_team_name="Canyon City",
        commence_time=commence,
        external_id="odds-fmt-707",
        snapshot_count=2,
    )
    s_sparse = _FakeSession([[sparse_event]])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_sparse))
    monkeypatch.setattr(
        odds_api, "OddsAPIService", lambda: _FormatAwareOddsService("sparse", max_ok=1)
    )
    asyncio.run(snapshot_sparsity._check_and_backfill())

    sport_event = SimpleNamespace(
        id=707,
        home_team_name="Harbor United",
        away_team_name="Canyon City",
        commence_time=commence,
        external_id="odds-fmt-707",
        status="completed",
        snap_count=2,
    )
    s_sport = _FakeSession([[sport_event]])
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(s_sport))
    monkeypatch.setattr(
        odds_api, "OddsAPIService", lambda: _FormatAwareOddsService("sport", max_ok=1)
    )
    asyncio.run(snapshot_sparsity._backfill_historical_for_sport("soccer_epl", days_back=7))

    for label, session in (("lookup", s_lookup), ("sparse", s_sparse), ("sport", s_sport)):
        assert seen_formats[label], label
        assert all(fmt == "american" for fmt in seen_formats[label]), (
            label,
            seen_formats[label],
        )
        row = session.inserted[0]
        assert row["home_moneyline"] == 100, label
        assert row["away_moneyline"] == 300, label
        assert row["home_win_probability"] == pytest.approx(6 / 13, abs=1e-4), label
        assert row["away_win_probability"] == pytest.approx(3 / 13, abs=1e-4), label
        assert 1.0 - (row["home_win_probability"] + row["away_win_probability"]) == pytest.approx(
            4 / 13, abs=1e-4
        ), label


@pytest.mark.parametrize(
    "sport_key,periods,expected_labels",
    [
        ("basketball_wncaab", [1, 2, 3, 4], ["1st Quarter", "2nd Quarter", "3rd Quarter", "4th Quarter"]),
        ("basketball_wncaab", [1, 2, 3, 4, 5], ["1st Quarter", "2nd Quarter", "3rd Quarter", "4th Quarter", "OT"]),
        ("basketball_ncaab", [1, 2], ["1st Half", "2nd Half"]),
        ("basketball_ncaab", [1, 2, 3], ["1st Half", "2nd Half", "OT"]),
        ("basketball_wnba", [1, 2, 3, 4], ["1st Quarter", "2nd Quarter", "3rd Quarter", "4th Quarter"]),
        ("basketball_nba", [1, 2, 3, 4], ["1st Quarter", "2nd Quarter", "3rd Quarter", "4th Quarter"]),
    ],
)
def test_wncaab_vs_ncaab_stored_plays_and_espn_periods(
    monkeypatch, sport_key, periods, expected_labels
):
    """#16503 Coordinator #8139843135: basketball_wncaab gets quarters, not halves."""
    commence = datetime(2026, 12, 25, 20, 0, tzinfo=timezone.utc)
    scoring_plays = [
        {"period": p, "home_score": p * 2, "away_score": p} for p in periods
    ]
    score_timestamps = {
        (p * 2, p): datetime(2026, 12, 25, 20, p * 5, tzinfo=timezone.utc) for p in periods
    }

    stored_session = _RecordingSession()
    written_stored = game_state_backfill._write_periods_from_scoring_plays(
        stored_session,
        event_id=812,
        scoring_plays=scoring_plays,
        score_timestamps=score_timestamps,
        commence_time=commence,
        sport_key=sport_key,
    )
    assert written_stored == len(expected_labels)
    assert [snap.game_state["period"] for snap in stored_session.added] == expected_labels

    class _FakeESPNService:
        async def get_event_context(self, _sport_key, _espn_id):
            return {"scoring_plays": scoring_plays}

        async def close(self):
            return None

    monkeypatch.setattr(espn_api, "ESPNAPIService", _FakeESPNService)
    espn_session = _RecordingSession()
    event = SimpleNamespace(
        id=812,
        espn_id="999812",
        commence_time=commence,
        box_score_data=None,
    )
    written_espn = asyncio.run(
        game_state_backfill._fetch_and_write_espn_periods(
            espn_session, event, sport_key, score_timestamps
        )
    )
    assert written_espn == len(expected_labels)
    assert [snap.game_state["period"] for snap in espn_session.added] == expected_labels


def _dh_partial_and_followup_fixtures():
    """Opener (17:00Z, unlinked) + unrelated clean followup (19:00Z, unlinked)."""
    opener_time = datetime(2026, 12, 25, 17, 0, tzinfo=timezone.utc)
    followup_time = datetime(2026, 12, 25, 19, 0, tzinfo=timezone.utc)
    opener_row = SimpleNamespace(
        id=920,
        home_team_name="Harbor Pilots",
        away_team_name="Canyon Wolves",
        commence_time=opener_time,
        external_id=None,
        status="completed",
        snap_count=0,
    )
    followup_row = SimpleNamespace(
        id=921,
        home_team_name="Meadow Foxes",
        away_team_name="Summit Bears",
        commence_time=followup_time,
        external_id=None,
        status="completed",
        snap_count=0,
    )
    later_only_payload = {
        "timestamp": "2026-12-25T16:00:00Z",
        "next_timestamp": "2026-12-26T05:00:00Z",
        "data": [
            {
                "id": "odds-dh-g2",
                "home_team": "Harbor Pilots",
                "away_team": "Canyon Wolves",
                "commence_time": "2026-12-25T20:45:00Z",  # 225 min after opener
                "bookmakers": [
                    {
                        "key": "example_book",
                        "markets": [
                            {
                                "key": "h2h",
                                "outcomes": [
                                    {"name": "Harbor Pilots", "price": 120},
                                    {"name": "Canyon Wolves", "price": -145},
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
    }
    followup_payload = {
        "timestamp": "2026-12-25T18:00:00Z",
        "next_timestamp": "2026-12-26T05:00:00Z",
        "data": [
            {
                "id": "odds-followup-921",
                "home_team": "Meadow Foxes",
                "away_team": "Summit Bears",
                "commence_time": "2026-12-25T19:00:00Z",
                "bookmakers": [
                    {
                        "key": "example_book",
                        "markets": [
                            {
                                "key": "h2h",
                                "outcomes": [
                                    {"name": "Meadow Foxes", "price": -150},
                                    {"name": "Summit Bears", "price": 130},
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
    }
    return opener_row, followup_row, later_only_payload, followup_payload


@pytest.mark.parametrize(
    "later_already_owned",
    [False, True],
    ids=["partial_unowned_distant", "partial_owned_distant"],
)
def test_lookup_withholds_lone_distant_match_and_continues_batch(
    monkeypatch, later_already_owned
):
    """#16503 Coordinator: 225-min-apart lone reply never links opener; followup succeeds."""
    opener_row, followup_row, later_only_payload, followup_payload = (
        _dh_partial_and_followup_fixtures()
    )
    existing = {"odds-dh-g2": 999} if later_already_owned else {}
    session = _FakeSession([[opener_row, followup_row]], existing_ext_ids=existing)
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(session))
    monkeypatch.setattr(finished_history, "invalidate_finished_event_history", AsyncMock())
    monkeypatch.setattr(
        odds_api,
        "OddsAPIService",
        lambda: _FakeOddsService(
            [
                _FakeResponse(200, later_only_payload),
                _FakeResponse(200, followup_payload),
                _FakeResponse(200, followup_payload),
            ]
        ),
    )

    result = asyncio.run(
        snapshot_sparsity._lookup_and_backfill_missing_extids("baseball_mlb", days_back=7)
    )

    assert result["events_checked"] == 2
    assert result["linked"] == 1
    assert result["backfilled_snaps"] == 1
    assert result["results"][0]["event_id"] == 920
    assert result["results"][0]["found_ext_id"] is None
    assert result["results"][0]["new_snaps"] == 0
    assert result["results"][1]["event_id"] == 921
    assert result["results"][1]["found_ext_id"] == "odds-followup-921"
    assert session.updated_params == [{"ext_id": "odds-followup-921", "event_id": 921}]
    assert [row["event_id"] for row in session.inserted] == [921]
    assert session.inserted[0]["home_moneyline"] == -150
    assert session.inserted[0]["away_moneyline"] == 130


@pytest.mark.parametrize("mode", ["precheck_owner", "integrity_error_race"])
def test_lookup_guards_existing_external_id_collision_and_continues_batch(
    monkeypatch, mode
):
    """#16503 Coordinator: owned ext_id or IntegrityError race never aborts batch."""
    opener_row, followup_row, _later_only, followup_payload = (
        _dh_partial_and_followup_fixtures()
    )
    near_collision_payload = {
        "timestamp": "2026-12-25T16:00:00Z",
        "next_timestamp": "2026-12-26T05:00:00Z",
        "data": [
            {
                "id": "odds-dh-owned",
                "home_team": "Harbor Pilots",
                "away_team": "Canyon Wolves",
                "commence_time": "2026-12-25T17:15:00Z",
            }
        ],
    }
    session = _FakeSession(
        [[opener_row, followup_row]],
        existing_ext_ids={"odds-dh-owned": 999} if mode == "precheck_owner" else {},
        fail_update_ext_ids={"odds-dh-owned"} if mode == "integrity_error_race" else set(),
    )
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(session))
    monkeypatch.setattr(finished_history, "invalidate_finished_event_history", AsyncMock())
    monkeypatch.setattr(
        odds_api,
        "OddsAPIService",
        lambda: _FakeOddsService(
            [
                _FakeResponse(200, near_collision_payload),
                _FakeResponse(200, followup_payload),
                _FakeResponse(200, followup_payload),
            ]
        ),
    )

    result = asyncio.run(
        snapshot_sparsity._lookup_and_backfill_missing_extids("baseball_mlb", days_back=7)
    )

    assert result["linked"] == 1
    assert result["backfilled_snaps"] == 1
    assert result["results"][0]["found_ext_id"] is None
    assert result["results"][0]["new_snaps"] == 0
    assert result["results"][1]["found_ext_id"] == "odds-followup-921"
    assert session.updated_params == [{"ext_id": "odds-followup-921", "event_id": 921}]
    assert [row["event_id"] for row in session.inserted] == [921]
    if mode == "integrity_error_race":
        assert session.rollbacks == 1


@pytest.mark.parametrize("game_order", ["later_first", "opener_first"])
def test_doubleheader_complete_controls_link_opener_when_later_owned(
    monkeypatch, game_order
):
    """#16503 Coordinator: both complete replies pick opener even with later ext_id owned."""
    opener_time = datetime(2026, 12, 25, 17, 0, tzinfo=timezone.utc)
    opener_ev = {
        "id": "odds-dh-g1",
        "home_team": "Harbor Pilots",
        "away_team": "Canyon Wolves",
        "commence_time": "2026-12-25T17:00:00Z",
        "bookmakers": [
            {
                "key": "example_book",
                "markets": [
                    {
                        "key": "h2h",
                        "outcomes": [
                            {"name": "Harbor Pilots", "price": -210},
                            {"name": "Canyon Wolves", "price": 180},
                        ],
                    }
                ],
            }
        ],
    }
    later_ev = {
        "id": "odds-dh-g2",
        "home_team": "Harbor Pilots",
        "away_team": "Canyon Wolves",
        "commence_time": "2026-12-25T20:45:00Z",
        "bookmakers": [
            {
                "key": "example_book",
                "markets": [
                    {
                        "key": "h2h",
                        "outcomes": [
                            {"name": "Harbor Pilots", "price": 120},
                            {"name": "Canyon Wolves", "price": -145},
                        ],
                    }
                ],
            }
        ],
    }
    ordered = [later_ev, opener_ev] if game_order == "later_first" else [opener_ev, later_ev]
    payload = {
        "timestamp": "2026-12-25T16:00:00Z",
        "next_timestamp": "2026-12-26T05:00:00Z",
        "data": ordered,
    }
    opener_row = SimpleNamespace(
        id=930,
        home_team_name="Harbor Pilots",
        away_team_name="Canyon Wolves",
        commence_time=opener_time,
        external_id=None,
        status="completed",
        snap_count=0,
    )
    session = _FakeSession([[opener_row]], existing_ext_ids={"odds-dh-g2": 999})
    monkeypatch.setattr(snapshot_sparsity, "get_task_session", lambda: _ctx(session))
    monkeypatch.setattr(finished_history, "invalidate_finished_event_history", AsyncMock())
    monkeypatch.setattr(
        odds_api,
        "OddsAPIService",
        lambda: _FakeOddsService([_FakeResponse(200, payload), _FakeResponse(200, payload)]),
    )

    result = asyncio.run(
        snapshot_sparsity._lookup_and_backfill_missing_extids("baseball_mlb", days_back=7)
    )

    assert result["linked"] == 1
    assert result["backfilled_snaps"] == 1
    assert session.updated_params == [{"ext_id": "odds-dh-g1", "event_id": 930}]
    assert len(session.inserted) == 1
    assert session.inserted[0]["event_id"] == 930
    assert session.inserted[0]["home_moneyline"] == -210
    assert session.inserted[0]["away_moneyline"] == 180
