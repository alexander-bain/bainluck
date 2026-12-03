"""#14011 — Guard tests for `/api/me/team-futures` & `/api/shared/team-futures` statement timeout handling and L1 market-ID chunking."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from sqlalchemy.exc import DBAPIError

from app.dependencies.auth import get_current_user
from app.main import app
from app.routes import user as user_route
from app.services.database import get_db
from app.utils import team_futures_shared_cache as sc_mod
from tests.test_team_futures_perf_13552 import _build_pg_session, _market, _outcome


class QueryCanceledError(Exception):
    """Stand-in for asyncpg.QueryCanceledError recognized by ``is_statement_timeout``."""


def _wrapped_timeout_exc() -> DBAPIError:
    cause = QueryCanceledError("canceling statement due to statement timeout")
    return DBAPIError("SELECT ...", {}, cause)


def _mock_result(rows: list) -> MagicMock:
    res = MagicMock()
    res.all.return_value = rows
    return res


@pytest.fixture(autouse=True)
def _clean_team_futures_caches():
    user_route._team_futures_cache.clear()
    user_route._shared_team_futures_cache.clear()
    user_route._award_outcomes_cache.clear()
    sc_mod.clear_team_futures_shared_cache()
    yield
    user_route._team_futures_cache.clear()
    user_route._shared_team_futures_cache.clear()
    user_route._award_outcomes_cache.clear()
    sc_mod.clear_team_futures_shared_cache()


@pytest.mark.asyncio
async def test_me_and_shared_team_futures_return_503_json_on_statement_timeout_never_500():
    """Statement timeout inside `_query_team_futures` returns 503 JSON (not 500) and skips cache."""
    fake_user = SimpleNamespace(id=14011)
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=_mock_result([(1,), (2,)]))

    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            with patch.object(
                user_route,
                "_query_team_futures",
                AsyncMock(side_effect=_wrapped_timeout_exc()),
            ):
                r_me = await client.get("/api/me/team-futures?limit=100")
                r_sh = await client.get("/api/shared/team-futures?team_ids=1,2&limit=50")

            assert r_me.status_code == 503
            assert isinstance(r_me.json().get("detail"), str) and r_me.json()["detail"].strip()
            assert r_sh.status_code == 503
            assert isinstance(r_sh.json().get("detail"), str) and r_sh.json()["detail"].strip()
            assert user_route._team_futures_cache == {}
            assert user_route._shared_team_futures_cache == {}

            ok_payload = {"items": [{"market_id": 42, "probability": 0.35}], "teams": [], "team_ids": [1, 2], "total_count": 1}
            with patch.object(
                user_route,
                "_query_team_futures",
                AsyncMock(return_value=ok_payload),
            ):
                r_me_ok = await client.get("/api/me/team-futures?limit=100")
                r_sh_ok = await client.get("/api/shared/team-futures?team_ids=1,2&limit=50")
            assert r_me_ok.status_code == 200
            assert r_sh_ok.status_code == 200
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_me_team_futures_returns_503_when_favorites_query_times_out():
    """Statement timeout on the initial `UserFavorite` lookup also answers 503 JSON, never 500."""
    fake_user = SimpleNamespace(id=14012)
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(side_effect=_wrapped_timeout_exc())

    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/me/team-futures?limit=100")
        assert resp.status_code == 503
        assert isinstance(resp.json().get("detail"), str) and resp.json()["detail"].strip()
        assert user_route._team_futures_cache == {}
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_non_timeout_errors_still_propagate_and_timeout_is_screen_subclass():
    """Only statement timeouts become 503; real bugs are never masked, and TeamFuturesTimeoutError degrades team pages."""
    assert issubclass(user_route.TeamFuturesTimeoutError, user_route.TeamFuturesScreenUnavailableError)
    fake_user = SimpleNamespace(id=14013)
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=_mock_result([(1,)]))

    with patch.object(
        user_route,
        "_query_team_futures",
        AsyncMock(side_effect=RuntimeError("unexpected failure")),
    ):
        with pytest.raises(RuntimeError, match="unexpected failure"):
            await user_route.get_team_futures(limit=20, user=fake_user, db=mock_db)


def test_open_fk_markets_l1_cache_roundtrip_and_clear(monkeypatch):
    """L1 RAM cache isolates engines, enforces 60s TTL, and clears via shared helper."""
    clock = [5000.0]
    monkeypatch.setattr(sc_mod.time, "monotonic", lambda: clock[0])

    sc_mod.write_open_fk_markets_l1(101, {"basketball": (1, 2), None: (3,)})
    assert sc_mod.read_open_fk_markets_l1(101) == {"basketball": (1, 2), None: (3,)}
    assert sc_mod.read_open_fk_markets_l1(202) is None

    clock[0] += 61.0
    assert sc_mod.read_open_fk_markets_l1(101) is None

    sc_mod.write_open_fk_markets_l1(101, {"hockey": (9,)})
    sc_mod.clear_team_futures_shared_cache()
    assert sc_mod.read_open_fk_markets_l1(101) is None


def test_format_team_futures_stage_timings_allowlists_and_drops_free_text():
    """Diagnostic formatter emits only fixed stage names and integer durations/counts."""
    msg = user_route._format_team_futures_stage_timings(
        {
            "active_stage": "fk_stmt",
            "active_stage_ms": 8001,
            "teams_load": 14,
            "rows1": 35,
            "user_secret": "do-not-log-this",
            "open_fk_count": True,
        },
        total_ms=8025,
    )
    assert "total_ms=8025" in msg
    assert "active_stage=fk_stmt" in msg
    assert "active_stage_ms=8001" in msg
    assert "teams_load=14ms" in msg
    assert "rows1=35" in msg
    assert "user_secret" not in msg
    assert "do-not-log-this" not in msg
    assert "open_fk_count" not in msg

    sanitized = user_route._format_team_futures_stage_timings(
        {"active_stage": "arbitrary_user_input\ninjected"},
        total_ms=10,
    )
    assert "active_stage=none" in sanitized
    assert "injected" not in sanitized


@pytest.mark.asyncio
async def test_timeout_logs_active_stage_from_query_and_favorites(caplog):
    """Timeouts log the active stage + elapsed stage ms for both routes and never cache."""
    team_row = SimpleNamespace(
        id=1,
        sport_id=10,
        name="Boston Celtics",
        espn_id="2",
        logo_url_small=None,
        logo_url=None,
        primary_color=None,
        alternate_names=None,
        roster_players=None,
    )

    class _StageTimeoutDB:
        def __init__(self, *, fail_on: str):
            self.fail_on = fail_on

        async def execute(self, stmt, *args, **kwargs):
            sql = str(stmt)
            if "user_favorites" in sql:
                if self.fail_on == "favorites":
                    raise _wrapped_timeout_exc()
                return _mock_result([(1,)])
            if "FROM teams" in sql:
                return _mock_result([(team_row, "basketball_nba")])
            if "FROM futures_outcomes" in sql and self.fail_on == "fk_stmt":
                raise _wrapped_timeout_exc()
            return _mock_result([])

    fake_user = SimpleNamespace(id=14019)
    caplog.set_level(logging.WARNING, logger=user_route.logger.name)

    app.dependency_overrides[get_current_user] = lambda: fake_user
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            app.dependency_overrides[get_db] = lambda: _StageTimeoutDB(fail_on="fk_stmt")
            r_sh = await client.get("/api/shared/team-futures?team_ids=1&limit=50")
            assert r_sh.status_code == 503

            app.dependency_overrides[get_db] = lambda: _StageTimeoutDB(fail_on="favorites")
            r_me = await client.get("/api/me/team-futures?limit=50")
            assert r_me.status_code == 503
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)

    msgs = [rec.getMessage() for rec in caplog.records]
    sh_logs = [m for m in msgs if m.startswith("shared/team-futures timed out")]
    me_logs = [m for m in msgs if m.startswith("me/team-futures timed out")]
    assert len(sh_logs) == 1
    assert "active_stage=fk_stmt" in sh_logs[0]
    assert "active_stage_ms=" in sh_logs[0]
    assert "teams_load=" in sh_logs[0]
    assert len(me_logs) == 1
    assert "active_stage=favorites" in me_logs[0]
    assert "active_stage_ms=" in me_logs[0]
    assert user_route._shared_team_futures_cache == {}
    assert user_route._team_futures_cache == {}


@pytest.mark.asyncio
async def test_slow_200_logs_stage_timings_and_fast_200_does_not(monkeypatch, caplog):
    """Slow 200 responses emit per-stage logs while fast responses stay quiet."""
    clock = [100.0]

    async def _query_and_advance(team_ids, db, limit=20, timings=None):
        if timings is not None:
            timings["teams_load"] = 12
            timings["fk_stmt"] = 1800
            timings["active_stage"] = "none"
        clock[0] += 1.8 if limit == 50 else 0.1
        return {"items": [], "teams": [], "team_ids": list(team_ids), "total_count": 0}

    monkeypatch.setattr(user_route.time, "perf_counter", lambda: clock[0])
    fake_user = SimpleNamespace(id=14020)
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=_mock_result([(1,)]))

    caplog.set_level(logging.WARNING, logger=user_route.logger.name)
    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        with patch.object(user_route, "_query_team_futures", side_effect=_query_and_advance):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r_slow_sh = await client.get("/api/shared/team-futures?team_ids=1&limit=50")
                r_fast_sh = await client.get("/api/shared/team-futures?team_ids=1&limit=20")
                r_slow_me = await client.get("/api/me/team-futures?limit=50")
                r_fast_me = await client.get("/api/me/team-futures?limit=20")
            assert r_slow_sh.status_code == 200 and r_fast_sh.status_code == 200
            assert r_slow_me.status_code == 200 and r_fast_me.status_code == 200
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)

    msgs = [rec.getMessage() for rec in caplog.records]
    slow_sh = [m for m in msgs if m.startswith("shared/team-futures slow")]
    slow_me = [m for m in msgs if m.startswith("me/team-futures slow")]
    assert len(slow_sh) == 1
    assert "active_stage=none" in slow_sh[0]
    assert "total_ms=1800" in slow_sh[0] and "fk_stmt=1800ms" in slow_sh[0]
    assert len(slow_me) == 1
    assert "active_stage=none" in slow_me[0]
    assert "total_ms=1800" in slow_me[0] and "fk_stmt=1800ms" in slow_me[0]


def test_open_fk_index_snapshot_roundtrip_expiry_and_foreign_filter(monkeypatch):
    """Compressed open_fk_index payload validates bounds, expiry, zero price leakage, and sport scoping."""
    now = 1_800_000_000.0
    snap = sc_mod.OpenFkIndexSnapshot(
        built_at=now,
        market_watermark=28_500,
        outcome_watermark=5_000_000,
        award_mids=(10, 20),
        cat_by_mid={101: "basketball", 102: "hockey", 104: "entertainment"},
        team_outcomes={
            49: ((1001, 101), (1002, 102), (1003, 103), (1004, 104)),
            100: ((1005, 101), (1001, 101)),
        },
    )
    encoded = sc_mod.serialize_open_fk_index(snap)
    assert encoded.startswith(b"z1:")
    assert b"probability" not in encoded and b"email" not in encoded

    decoded_bytes = sc_mod.deserialize_open_fk_index(encoded, now=now + 60.0)
    assert decoded_bytes == snap
    decoded_str = sc_mod.deserialize_open_fk_index(encoded.decode("ascii"), now=now + 60.0)
    assert decoded_str == snap

    # Expired or corrupt payloads return None
    assert (
        sc_mod.deserialize_open_fk_index(
            encoded, now=now + sc_mod.OPEN_FK_INDEX_L2_TTL_SECONDS + 1.0
        )
        is None
    )
    assert sc_mod.deserialize_open_fk_index(b"bad-prefix") is None
    assert sc_mod.deserialize_open_fk_index("z1:not_valid_base64!") is None

    # Excludes known foreign sports while preserving matching, None, and non-sport categories
    assert snap.outcome_ids_for_teams([49, 100], ["hockey", "baseball"]) == [
        1001,
        1003,
        1004,
        1005,
    ]

    # L1 TTL caps cleanly and clears on clear_team_futures_shared_cache
    monkeypatch.setattr(sc_mod.time, "time", lambda: now + 10.0)
    sc_mod.write_open_fk_index_l1(777, snap)
    assert sc_mod.read_open_fk_index_l1(777) == snap
    sc_mod.clear_team_futures_shared_cache()
    assert sc_mod.read_open_fk_index_l1(777) is None


def test_format_team_futures_stage_timings_emits_allowlisted_path_tokens():
    """Log formatter includes index/fallback path tokens and skips unknown values."""
    line = user_route._format_team_futures_stage_timings(
        {
            "active_stage": "none",
            "fk_path": "index",
            "index_src": "l2",
            "award_mids_path": "index",
            "open_fk_index": 4,
            "fk_stmt": 95,
            "fk_index_oids": 142,
        },
        210,
    )
    assert "fk_path=index" in line
    assert "index_src=l2" in line
    assert "award_mids_path=index" in line
    assert "open_fk_index=4ms" in line
    assert "fk_index_oids=142" in line

    bad = user_route._format_team_futures_stage_timings(
        {"fk_path": "secret=1", "index_src": "bad", "award_mids_path": "nope"},
        10,
    )
    assert "fk_path=" not in bad and "index_src=" not in bad and "award_mids_path=" not in bad


@pytest.mark.asyncio
async def test_publish_open_fk_index_logs_loudly_and_never_clobbers_state(monkeypatch, caplog):
    """Index build failures/empties/oversize are logged loudly without clearing main STATE_KEY."""
    from unittest.mock import patch

    import app.tasks.open_futures_outcomes as ofo_task

    class _FakeRedis:
        def __init__(self):
            self.data = {
                sc_mod.OPEN_FK_INDEX_L2_KEY: b"existing-index",
                ofo_task.STATE_KEY: '{"kept": true}',
            }

        def setex(self, k, ttl, v):
            self.data[k] = v

    class _DummySession:
        def __init__(self):
            self.commits = 0
            self.rollbacks = 0

        async def commit(self):
            self.commits += 1

        async def rollback(self):
            self.rollbacks += 1

    caplog.set_level(logging.INFO, logger=ofo_task.logger.name)
    rc = _FakeRedis()
    sess = _DummySession()

    # 1) DB build error: loud exception log + keeps prior Redis key and STATE_KEY
    with patch.object(sc_mod, "build_open_fk_index", side_effect=RuntimeError("db blip")):
        out_err = await ofo_task._publish_open_fk_index(sess, rc)
    assert out_err["status"] == "error" and out_err["error"] == "RuntimeError"
    assert sess.rollbacks == 1
    assert rc.data[sc_mod.OPEN_FK_INDEX_L2_KEY] == b"existing-index"
    assert ofo_task.STATE_KEY in rc.data
    assert any("open_fk_index refresh failed" in r.getMessage() for r in caplog.records)

    # 2) Empty build: loud warning + does not overwrite prior index
    empty_snap = sc_mod.OpenFkIndexSnapshot(
        built_at=100.0,
        market_watermark=1,
        outcome_watermark=1,
        award_mids=(),
        cat_by_mid={},
        team_outcomes={},
    )
    caplog.clear()
    with patch.object(
        sc_mod,
        "build_open_fk_index",
        return_value=(
            empty_snap,
            {"open_markets": 0, "team_markets": 0, "team_outcomes": 0, "teams": 0, "award_markets": 0},
        ),
    ):
        out_empty = await ofo_task._publish_open_fk_index(sess, rc)
    assert out_empty["status"] == "empty"
    assert rc.data[sc_mod.OPEN_FK_INDEX_L2_KEY] == b"existing-index"
    assert any("open_fk_index refresh built nothing" in r.getMessage() for r in caplog.records)

    # 3) Success: publishes compressed z1 payload and logs counts + bytes
    good_snap = sc_mod.OpenFkIndexSnapshot(
        built_at=100.0,
        market_watermark=50,
        outcome_watermark=500,
        award_mids=(11,),
        cat_by_mid={10: "basketball"},
        team_outcomes={49: ((101, 10),)},
    )
    caplog.clear()
    with patch.object(
        sc_mod,
        "build_open_fk_index",
        return_value=(
            good_snap,
            {"open_markets": 1, "team_markets": 1, "team_outcomes": 1, "teams": 1, "award_markets": 1},
        ),
    ):
        out_ok = await ofo_task._publish_open_fk_index(sess, rc)
    assert out_ok["status"] == "ok" and out_ok["bytes"] > 0
    assert rc.data[sc_mod.OPEN_FK_INDEX_L2_KEY].startswith(b"z1:")
    assert any("open_fk_index published:" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_single_team_high_limit_uses_120_wave_and_series_dedup_early_stop():
    """#14011 PR 3: 1-team high-limit reads use wave 120, dedup-prioritize series, and keep fallback rung when top rung is withheld."""
    from datetime import datetime, timedelta, timezone

    from tests.test_team_futures_perf_13552 import _build_pg_session, _market, _outcome

    now = datetime.now(timezone.utc)
    team = SimpleNamespace(
        id=1,
        name="Los Angeles Rams",
        sport_id=1,
        espn_id="14",
        logo_url_small=None,
        logo_url=None,
        primary_color=None,
        alternate_names=None,
        roster_players=None,
    )

    # 1) 90 coherent distinct-series boards for 1 team at limit=50 finish in 1 wave (<= 120).
    mkts_90 = []
    for i in range(90):
        mid = 7000 + i
        prob = round(0.92 - i * 0.005, 4)
        mkts_90.append(
            _market(
                mid,
                f"Rams Coherent Market {i}",
                [_outcome(mid * 10, mid, "Los Angeles Rams", prob, stamp=now, team_id=1, bid=prob - 0.01, ask=prob + 0.01)],
                updated_at=now,
                source="polymarket",
            )
        )
    db_1w, _, wave_calls_1w = _build_pg_session(
        teams=[team],
        fk_rows=[(m.outcomes[0], m, "americanfootball_nfl") for m in mkts_90],
        markets=mkts_90,
        fleet_stamp=now,
    )
    res_1w = await user_route._query_team_futures([1], db_1w, limit=50)
    assert len(res_1w["items"]) == 50
    assert len(wave_calls_1w) == 1
    assert len(wave_calls_1w[0]) == 90

    # 2) Wave prioritization & early-stop past redundant over-sum series rungs.
    def _over_sum_kalshi(mid: int, ext_id: str, prob: float, *, stale_flag: bool = False) -> SimpleNamespace:
        stamp = (now - timedelta(days=90)) if stale_flag else now
        o_rams = _outcome(mid * 10 + 1, mid, "Los Angeles Rams", prob, stamp=stamp, team_id=1, bid=prob - 0.01, ask=prob + 0.01)
        o_fill1 = _outcome(mid * 10 + 2, mid, "Field A", 0.90, stamp=stamp, team_id=None, rank=2, bid=0.89, ask=0.91)
        o_fill2 = _outcome(mid * 10 + 3, mid, "Field B", 0.90, stamp=stamp, team_id=None, rank=3, bid=0.89, ask=0.91)
        m = _market(mid, f"Prop {ext_id}", [o_rams, o_fill1, o_fill2], updated_at=stamp, source="kalshi")
        m.external_id = ext_id
        return m

    mkts_ser: list[SimpleNamespace] = []
    # Top rung of KXSERIESA at 0.85, followed by 50 lower rungs 0.84..0.59, then 19 distinct series and final distinct KXFIN-1.
    mkts_ser.append(_over_sum_kalshi(8000, "KXSERIESA-1", 0.85))
    for j in range(50):
        mkts_ser.append(_over_sum_kalshi(8001 + j, f"KXSERIESA-{j + 2}", round(0.84 - j * 0.004, 4)))
    for k in range(29):
        mkts_ser.append(_over_sum_kalshi(8100 + k, f"KXOTHER{k}-1", round(0.55 - k * 0.005, 4)))
    mkts_ser.append(_over_sum_kalshi(8200, "KXFIN-1", 0.30))

    db_ser_w, _, ser_wave_calls = _build_pg_session(
        teams=[team],
        fk_rows=[(m.outcomes[0], m, "americanfootball_nfl") for m in mkts_ser],
        markets=mkts_ser,
        fleet_stamp=now,
    )
    db_ser_f, _, _ = _build_pg_session(
        teams=[team],
        fk_rows=[(m.outcomes[0], m, "americanfootball_nfl") for m in mkts_ser],
        markets=mkts_ser,
        fleet_stamp=now,
    )
    orig_wave = user_route._SCREEN_WAVE_SIZE
    try:
        user_route._SCREEN_WAVE_SIZE = 32
        res_ser_w = await user_route._query_team_futures([1], db_ser_w, limit=31)
        user_route._SCREEN_WAVE_SIZE = 1000
        res_ser_f = await user_route._query_team_futures([1], db_ser_f, limit=31)
    finally:
        user_route._SCREEN_WAVE_SIZE = orig_wave

    assert res_ser_w == res_ser_f
    assert len(res_ser_w["items"]) == 31
    assert len(ser_wave_calls) == 1
    assert 8200 in ser_wave_calls[0]

    # 3) Negative case: when top rung (KXSERIESA-1) IS withheld, second rung (KXSERIESA-2) IS screened and served.
    mkts_neg = [_over_sum_kalshi(8000, "KXSERIESA-1", 0.85, stale_flag=True)] + [
        _over_sum_kalshi(8001 + j, f"KXSERIESA-{j + 2}", round(0.84 - j * 0.004, 4)) for j in range(10)
    ] + [
        _over_sum_kalshi(8100 + k, f"KXOTHER{k}-1", round(0.55 - k * 0.005, 4)) for k in range(35)
    ]
    db_neg, _, _ = _build_pg_session(
        teams=[team],
        fk_rows=[(m.outcomes[0], m, "americanfootball_nfl") for m in mkts_neg],
        markets=mkts_neg,
        fleet_stamp=now,
    )
    try:
        user_route._SCREEN_WAVE_SIZE = 20
        res_neg = await user_route._query_team_futures([1], db_neg, limit=31)
    finally:
        user_route._SCREEN_WAVE_SIZE = orig_wave
    neg_mids = {it["market_id"] for it in res_neg["items"]}
    assert 8000 not in neg_mids
    assert 8001 in neg_mids


@pytest.mark.asyncio
async def test_warm_open_fk_index_l1_also_warms_award_cache_safely(monkeypatch):
    """Startup L1 warm populates both open_fk_index and cached L2 award rows without blocking or failing."""
    import json
    import time

    import app.utils.request_cache as rc_mod

    now_ts = time.time()
    good_snap = sc_mod.OpenFkIndexSnapshot(
        built_at=now_ts,
        market_watermark=10,
        outcome_watermark=100,
        award_mids=(11,),
        cat_by_mid={10: "basketball"},
        team_outcomes={49: ((101, 10),)},
    )
    award_payload = json.dumps(
        {
            "ts": now_ts,
            "rows": [
                [
                    {"id": 501, "market_id": 11, "name": "Star Player", "team_id": None, "current_probability": 0.4, "probability_change_24h": 0.0, "rank": 1, "is_winner": False},
                    {"id": 11, "source": "polymarket", "name": "NBA MVP", "llm_sport_category": "basketball", "market_tier": 1, "status": "open", "resolution_date": None, "canonical_market_key": None},
                    "basketball_nba",
                ]
            ],
        }
    ).encode("utf-8")

    class _FakeRedis:
        def __init__(self, award_bytes: bytes):
            self.kv = {
                sc_mod.OPEN_FK_INDEX_L2_KEY: sc_mod.serialize_open_fk_index(good_snap),
                sc_mod._AWARD_Q2_L2_KEY: award_bytes,
            }

        async def get(self, key: str):
            return self.kv.get(key)

    async def _fake_get_redis():
        return fake_rc

    fake_rc = _FakeRedis(award_payload)
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    monkeypatch.setattr(sc_mod, "get_shared_async_redis", _fake_get_redis)
    monkeypatch.setattr(rc_mod, "get_shared_async_redis", _fake_get_redis)

    sync_eng = object()
    eng = SimpleNamespace(sync_engine=sync_eng)
    status_res = await sc_mod.warm_open_fk_index_l1(eng)
    assert status_res == "l2"
    assert id(sync_eng) in user_route._award_outcomes_cache
    assert user_route._award_outcomes_cache[id(sync_eng)][2][0][0].id == 501

    # Corrupt award payload still leaves open_fk_index warm status healthy.
    user_route._award_outcomes_cache.clear()
    sc_mod.clear_team_futures_shared_cache()
    fake_rc = _FakeRedis(b"{not-valid-json")
    status_bad = await sc_mod.warm_open_fk_index_l1(eng)
    assert status_bad == "l2"
    assert id(sync_eng) not in user_route._award_outcomes_cache


def _over_sum_kalshi_with_fillers(
    mid: int, ext_id: str, outs: list[SimpleNamespace], *, now: datetime
) -> SimpleNamespace:
    """Build a liquid over-sum Kalshi board (>1.60 field sum) so _many_winner_series_key returns its series."""
    base_rank = len(outs) + 1
    fillers = [
        _outcome(mid * 100 + 91, mid, "Field A", 0.90, stamp=now, team_id=None, rank=base_rank, bid=0.89, ask=0.91),
        _outcome(mid * 100 + 92, mid, "Field B", 0.90, stamp=now, team_id=None, rank=base_rank + 1, bid=0.89, ask=0.91),
    ]
    m = _market(mid, f"Prop {ext_id}", [*outs, *fillers], updated_at=now, source="kalshi")
    m.external_id = ext_id
    return m


def _team_ns(tid: int, name: str, espn_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=tid,
        name=name,
        sport_id=1,
        espn_id=espn_id,
        logo_url_small=None,
        logo_url=None,
        primary_color=None,
        alternate_names=None,
        roster_players=None,
    )


@pytest.mark.asyncio
async def test_query_team_futures_wave_series_unscreened_higher_rung_order_guard_14101():
    """#14101: order guard (`won_ser_idx < idx`) keeps an unscreened higher rung when a lower rung won in Wave 1."""
    now = datetime.now(timezone.utc)
    t1 = _team_ns(1, "Los Angeles Rams", "14")
    t2 = _team_ns(2, "Arizona Cardinals", "22")
    orig_wave = user_route._SCREEN_WAVE_SIZE
    try:
        # Both t1 (primary: 8090, 8000) and t2 (primary: 8091, 8001) use liquid over-sum Kalshi boards (>1.60 sum).
        # Wave 1 (size 3) screens 8091 (t2), 8090 (t1), and 8001 (t2's 2nd slot), leaving 8000 unscreened.
        # In 8001, t1 (0.80) ranks ahead of t2 (0.79), so sim_seen_mids attributes KXSERIESA at won_ser_idx > idx(8000) to t1.
        m_t2_extra = _over_sum_kalshi_with_fillers(
            8091,
            "KXOTHER2-1",
            [_outcome(80911, 8091, "Arizona Cardinals", 0.89, stamp=now, team_id=2, bid=0.88, ask=0.90)],
            now=now,
        )
        m_top_t1 = _over_sum_kalshi_with_fillers(
            8090,
            "KXTOP1-1",
            [_outcome(80901, 8090, "Los Angeles Rams", 0.88, stamp=now, team_id=1, bid=0.87, ask=0.89)],
            now=now,
        )
        m_high_rung = _over_sum_kalshi_with_fillers(
            8000,
            "KXSERIESA-1",
            [_outcome(80001, 8000, "Los Angeles Rams", 0.85, stamp=now, team_id=1, bid=0.84, ask=0.86)],
            now=now,
        )
        m_low_rung_shared = _over_sum_kalshi_with_fillers(
            8001,
            "KXSERIESA-2",
            [
                _outcome(80011, 8001, "Los Angeles Rams", 0.80, stamp=now, team_id=1, rank=1, bid=0.79, ask=0.81),
                _outcome(80012, 8001, "Arizona Cardinals", 0.79, stamp=now, team_id=2, rank=2, bid=0.78, ask=0.80),
            ],
            now=now,
        )
        mkts_a = [m_t2_extra, m_top_t1, m_high_rung, m_low_rung_shared]
        fk_a = [
            (m_t2_extra.outcomes[0], m_t2_extra, "americanfootball_nfl"),
            (m_top_t1.outcomes[0], m_top_t1, "americanfootball_nfl"),
            (m_high_rung.outcomes[0], m_high_rung, "americanfootball_nfl"),
            (m_low_rung_shared.outcomes[0], m_low_rung_shared, "americanfootball_nfl"),
            (m_low_rung_shared.outcomes[1], m_low_rung_shared, "americanfootball_nfl"),
        ]
        db_a, _, wave_calls_a = _build_pg_session(
            teams=[t1, t2], fk_rows=fk_a, markets=mkts_a, fleet_stamp=now
        )
        user_route._SCREEN_WAVE_SIZE = 3
        res_a = await user_route._query_team_futures([1, 2], db_a, limit=3)
        assert len(wave_calls_a) == 2
        assert any(8000 in w for w in wave_calls_a)
        assert {it["market_id"] for it in res_a["items"]} == {8091, 8090, 8000}
    finally:
        user_route._SCREEN_WAVE_SIZE = orig_wave


@pytest.mark.asyncio
async def test_query_team_futures_wave_series_shared_lower_rung_two_team_guard_14101():
    """#14101: two-team guard (`len(teams_by_mid) == 1`) keeps an unscreened lower rung shared by t1 and t2."""
    now = datetime.now(timezone.utc)
    t1 = _team_ns(1, "Los Angeles Rams", "14")
    t2 = _team_ns(2, "Arizona Cardinals", "22")
    orig_wave = user_route._SCREEN_WAVE_SIZE
    try:
        # Both 8300 (KXSERIESC-1, screened in Wave 1) and 8301 (KXSERIESC-2, unscreened shared t1+t2)
        # carry liquid over-sum Kalshi filler outcomes so ser="KXSERIESC" at the cutoff guard.
        m_c1 = _over_sum_kalshi_with_fillers(
            8300,
            "KXSERIESC-1",
            [_outcome(83001, 8300, "Los Angeles Rams", 0.88, stamp=now, team_id=1, bid=0.87, ask=0.89)],
            now=now,
        )
        m_c2_shared = _over_sum_kalshi_with_fillers(
            8301,
            "KXSERIESC-2",
            [
                _outcome(83011, 8301, "Los Angeles Rams", 0.80, stamp=now, team_id=1, bid=0.79, ask=0.81),
                _outcome(83012, 8301, "Arizona Cardinals", 0.40, stamp=now, team_id=2, rank=2, bid=0.39, ask=0.41),
            ],
            now=now,
        )
        m_other_t1 = _over_sum_kalshi_with_fillers(
            8305,
            "KXD-1",
            [_outcome(83051, 8305, "Los Angeles Rams", 0.60, stamp=now, team_id=1, bid=0.59, ask=0.61)],
            now=now,
        )
        m_t2_1 = _over_sum_kalshi_with_fillers(
            8390,
            "KXE-1",
            [_outcome(83901, 8390, "Arizona Cardinals", 0.70, stamp=now, team_id=2, bid=0.69, ask=0.71)],
            now=now,
        )
        m_t2_2 = _over_sum_kalshi_with_fillers(
            8391,
            "KXF-1",
            [_outcome(83911, 8391, "Arizona Cardinals", 0.65, stamp=now, team_id=2, bid=0.64, ask=0.66)],
            now=now,
        )
        m_t2_tail = _over_sum_kalshi_with_fillers(
            8395,
            "KXG-1",
            [_outcome(83951, 8395, "Arizona Cardinals", 0.30, stamp=now, team_id=2, bid=0.29, ask=0.31)],
            now=now,
        )
        mkts_b = [m_c1, m_c2_shared, m_other_t1, m_t2_1, m_t2_2, m_t2_tail]
        # Match production SQL `ORDER BY current_probability DESC`: 0.88, 0.80, 0.70, 0.65, 0.60, 0.40, 0.30.
        fk_b = [
            (m_c1.outcomes[0], m_c1, "americanfootball_nfl"),
            (m_c2_shared.outcomes[0], m_c2_shared, "americanfootball_nfl"),
            (m_t2_1.outcomes[0], m_t2_1, "americanfootball_nfl"),
            (m_t2_2.outcomes[0], m_t2_2, "americanfootball_nfl"),
            (m_other_t1.outcomes[0], m_other_t1, "americanfootball_nfl"),
            (m_c2_shared.outcomes[1], m_c2_shared, "americanfootball_nfl"),
            (m_t2_tail.outcomes[0], m_t2_tail, "americanfootball_nfl"),
        ]
        db_b, _, wave_calls_b = _build_pg_session(
            teams=[t1, t2], fk_rows=fk_b, markets=mkts_b, fleet_stamp=now
        )
        user_route._SCREEN_WAVE_SIZE = 4
        await user_route._query_team_futures([1, 2], db_b, limit=3)
        assert len(wave_calls_b) == 2
        assert any(8301 in w for w in wave_calls_b)
    finally:
        user_route._SCREEN_WAVE_SIZE = orig_wave
