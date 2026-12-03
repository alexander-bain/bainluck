"""Tests for #14162: cold-restart first search correctness, counting logs, and cache safety."""

from __future__ import annotations

import json
import logging
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import true as sa_true
from starlette.requests import Request
from starlette.responses import Response

from app.routes import events as events_route
from app.utils import search_cache as sc_mod


class _QueryCanceledError(Exception):
    sqlstate = "57014"


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key: str):
        return self.store.get(key)

    def setex(self, key: str, ttl: int, value: str) -> bool:
        self.store[key] = value
        self.ttls[key] = ttl
        return True


def _make_request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/events/search",
            "headers": [],
            "query_string": b"",
        }
    )


class _DummySavepoint:
    def __init__(self) -> None:
        self.rolled_back = False
        self.committed = False

    async def rollback(self) -> None:
        self.rolled_back = True

    async def commit(self) -> None:
        self.committed = True


class _DummyScalarResult:
    def __init__(self, rows) -> None:
        self._rows = list(rows)

    def scalars(self):
        return self

    def unique(self):
        return self

    def all(self):
        return list(self._rows)

    def scalar(self):
        return 0

    def scalar_one(self):
        return 0

    def scalar_one_or_none(self):
        return None

    def first(self):
        return None


class _FakeSearchDB:
    def __init__(self) -> None:
        self.savepoints: list[_DummySavepoint] = []
        self.bind = None

    async def execute(self, *_args, **_kwargs):
        return _DummyScalarResult([])

    async def scalar(self, *_args, **_kwargs):
        return 0

    async def rollback(self) -> None:
        return None

    async def begin_nested(self):
        sp = _DummySavepoint()
        self.savepoints.append(sp)
        return sp


def test_ttl_and_last_good_key_cover_sunk_slot_and_super_bowl():
    base_key = sc_mod.search_response_cache_key(q="celtics")
    lg_key = sc_mod.search_last_good_cache_key(base_key)
    assert lg_key.startswith(f"{sc_mod.SEARCH_RESPONSE_CACHE_PREFIX}:lg:")
    assert lg_key != base_key

    # Explicit suffix is preserved cleanly on the sibling key.
    explicit_lg = sc_mod.search_last_good_cache_key(f"{base_key}:explicit-v1")
    assert explicit_lg.endswith(":explicit-v1")

    for state in ("shed", "budget_exceeded"):
        assert (
            sc_mod.search_response_ttl_seconds(
                "skipped",
                warmer_rebuild=False,
                futures_sunk_slot_arm=state,
            )
            == sc_mod.SEARCH_THIN_RESPONSE_TTL_SECONDS
        )
        assert (
            sc_mod.search_response_ttl_seconds(
                "merged",
                warmer_rebuild=False,
                super_bowl_arm=state,
            )
            == sc_mod.SEARCH_THIN_RESPONSE_TTL_SECONDS
        )
        assert (
            sc_mod.search_response_ttl_seconds(
                "skipped",
                warmer_rebuild=True,
                futures_sunk_slot_arm=state,
                super_bowl_arm=state,
            )
            == sc_mod.SEARCH_HEAD_WARMER_TTL_SECONDS
        )

    assert (
        sc_mod.is_complete_search_answer(
            degraded=[],
            futures_outcome_arm="merged",
            futures_split_arm="absent",
            futures_sunk_slot_arm="not_fired",
            super_bowl_arm="not_fired",
        )
        is True
    )
    assert (
        sc_mod.is_complete_search_answer(
            degraded=[],
            futures_outcome_arm="skipped",
            futures_sunk_slot_arm="budget_exceeded",
        )
        is False
    )
    assert (
        sc_mod.is_complete_search_answer(
            degraded=[],
            futures_outcome_arm="merged",
            super_bowl_arm="budget_exceeded",
        )
        is False
    )


@pytest.mark.asyncio
async def test_partial_part_logging_has_no_query_text_across_arms(monkeypatch, caplog):
    monkeypatch.setattr(events_route, "_SEARCH_WORKER_STARTED_AT", events_route.time.monotonic() - 10.0)
    db = _FakeSearchDB()

    class _DummyStmt:
        def limit(self, *_a, **_kw):
            return self

    # 1. _fetch_futures_window: shed outcome arm + budget_exceeded outcome arm (no query text)
    with caplog.at_level(logging.WARNING):
        rows_shed, state_shed = await events_route._fetch_futures_window(
            db,
            lambda _c: _DummyStmt(),
            lambda _a: [],
            ["name"],
            "outcome",
            deadline=events_route.time.monotonic() - 1.0,
        )
    assert rows_shed == []
    assert state_shed == "shed"
    assert any(
        "search_partial_part" in rec.message
        and "endpoint=search" in rec.message
        and "part=futures_outcome_arm" in rec.message
        and "reason=shed" in rec.message
        and "within_5m_of_restart=1" in rec.message
        for rec in caplog.records
    )

    caplog.clear()
    # Mark worker older than 5 minutes -> within_5m_of_restart=0
    monkeypatch.setattr(
        events_route, "_SEARCH_WORKER_STARTED_AT", events_route.time.monotonic() - 400.0
    )

    async def _timeout_exec(stmt, *a, **kw):
        if "SET LOCAL" in str(stmt):
            return _DummyScalarResult([])
        raise _QueryCanceledError("statement timeout")

    db.execute = _timeout_exec
    monkeypatch.setattr(events_route, "_apply_search_statement_timeout", AsyncMock())
    _slice_calls = 0

    async def _sliced_tier1_ok_outcome_timeout(*_a, **_kw):
        nonlocal _slice_calls
        _slice_calls += 1
        if _slice_calls == 1:
            return []
        raise _QueryCanceledError("statement timeout")

    monkeypatch.setattr(
        events_route, "_search_sliced_window_rows", _sliced_tier1_ok_outcome_timeout
    )

    with caplog.at_level(logging.WARNING):
        rows_to, state_to = await events_route._fetch_futures_window(
            db,
            lambda _c: _DummyStmt(),
            lambda _a: [],
            ["name"],
            "outcome",
            deadline=events_route.time.monotonic() + 10.0,
        )
    assert state_to == "budget_exceeded"
    assert any(
        "search_partial_part" in rec.message
        and "part=futures_outcome_arm" in rec.message
        and "reason=budget_exceeded" in rec.message
        and "elapsed_ms=" in rec.message
        and "within_5m_of_restart=0" in rec.message
        for rec in caplog.records
    )

    # 2. _fetch_sunk_slot_outcome_rows: budget_exceeded logs structured line
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        sunk_rows, sunk_state = await events_route._fetch_sunk_slot_outcome_rows(
            db,
            lambda _c: _DummyStmt(),
            [sa_true()],
            sa_true(),
            deadline=events_route.time.monotonic() + 10.0,
        )
    assert sunk_rows == []
    assert sunk_state == "budget_exceeded"
    assert any(
        "search_partial_part" in rec.message
        and "part=futures_sunk_slot_arm" in rec.message
        and "reason=budget_exceeded" in rec.message
        for rec in caplog.records
    )

    # 3. _route_super_bowl_search: timeout logs super_bowl_title + updates ContextVar report
    caplog.clear()
    sb_report = {"state": "not_fired"}
    tok = events_route._super_bowl_search_report.set(sb_report)
    try:
        monkeypatch.setattr(
            events_route,
            "_load_current_2027_super_bowl",
            AsyncMock(side_effect=_QueryCanceledError("statement timeout")),
        )
        with caplog.at_level(logging.WARNING):
            sb_out = await events_route._route_super_bowl_search(
                db, [], "super bowl secret-q", deadline=events_route.time.monotonic() + 10.0
            )
    finally:
        events_route._super_bowl_search_report.reset(tok)
    assert sb_out == []
    assert sb_report["state"] == "budget_exceeded"
    assert "secret-q" not in caplog.text
    assert any(
        "search_partial_part" in rec.message
        and "part=super_bowl_title" in rec.message
        and "reason=budget_exceeded" in rec.message
        for rec in caplog.records
    )

    # 4. Typeahead shed/timeout logs endpoint=typeahead and zero search text
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        ta_rows, ta_state = await events_route._typeahead_split_rows(
            db, _DummyStmt(), deadline=events_route.time.monotonic() + 10.0
        )
    assert ta_rows == []
    assert ta_state == "budget_exceeded"
    assert any(
        "search_partial_part" in rec.message
        and "endpoint=typeahead" in rec.message
        and "part=futures_split_arm" in rec.message
        and "reason=budget_exceeded" in rec.message
        for rec in caplog.records
    )


@pytest.mark.asyncio
async def test_startup_warmup_includes_outcome_arm_and_fails_open(monkeypatch):
    monkeypatch.setattr(events_route, "_rebuild_ei_percentiles", AsyncMock())
    monkeypatch.setattr(events_route, "_warm_team_lookup_on_startup", AsyncMock(return_value="l2"))
    monkeypatch.setattr(events_route, "_ping_sync_redis_for_startup", lambda: "ok")
    monkeypatch.setattr(events_route, "_read_search_suggestions_state_for_startup", lambda: "live")
    monkeypatch.setattr(events_route, "_warm_pg_pool_on_startup", AsyncMock(return_value="ok"))
    monkeypatch.setattr(events_route, "_warm_roster_index_on_startup", AsyncMock(return_value="ok"))
    monkeypatch.setattr(
        events_route, "_warm_futures_outcome_arm_on_startup", AsyncMock(return_value="ok")
    )

    outcomes = await events_route.warm_search_process_caches(timeout_seconds=2.0)
    assert outcomes["outcome_arm"] == "ok"

    monkeypatch.setattr(
        events_route,
        "_warm_futures_outcome_arm_on_startup",
        AsyncMock(side_effect=RuntimeError("boom")),
    )
    outcomes_err = await events_route.warm_search_process_caches(timeout_seconds=2.0)
    assert outcomes_err["outcome_arm"] == "error"
    assert outcomes_err["ei"] == "ok"


@pytest.mark.asyncio
async def test_restart_and_ask_once_serves_complete_last_good_on_partial_cold_build(
    monkeypatch, caplog
):
    """Done when #2 & #3: restart worker state, blow outcome arm on first ask, get leading board."""
    fake_rc = _FakeRedis()
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda **_kw: fake_rc)
    monkeypatch.setattr(sc_mod, "search_response_cache_enabled", lambda: True)

    cache_key = sc_mod.search_response_cache_key(
        q="celtics", sport=None, tags=None, page=1, per_page=25, days_back=30, include_upcoming=True
    )
    complete_payload = {
        "results": [],
        "futures": [{"id": 199001, "name": "NBA: 2027 Champion", "outcomes": []}],
        "teams": [],
        "event_concepts": [],
        "total": 1,
        "page": 1,
        "per_page": 25,
        "has_more": False,
        "did_you_mean": None,
        "did_you_mean_team": None,
        "applied_correction": None,
        "degraded": [],
    }
    events_route._write_search_last_good_answer(cache_key, complete_payload)
    lg_key = sc_mod.search_last_good_cache_key(cache_key)
    assert lg_key in fake_rc.store
    assert fake_rc.ttls[lg_key] == sc_mod.SEARCH_RESPONSE_TTL_SECONDS == 180
    events_route._write_search_last_good_answer(
        cache_key, complete_payload, warmer_rebuild=True
    )
    assert fake_rc.ttls[lg_key] == sc_mod.SEARCH_HEAD_WARMER_TTL_SECONDS == 600

    # Simulate a server restart: process caches cold, worker just booted, live Redis cache miss.
    events_route._ei_cache = {}
    events_route._ei_cache_time = 0.0
    events_route._team_cache = {}
    events_route._team_cache_time = 0.0
    monkeypatch.setattr(events_route, "_SEARCH_WORKER_STARTED_AT", events_route.time.monotonic())
    monkeypatch.setattr(events_route, "search_parallel_stages_enabled", lambda: False)
    monkeypatch.setattr(events_route, "_load_ei_percentiles", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "_build_team_lookup", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "_apply_search_statement_timeout", AsyncMock())
    monkeypatch.setattr(events_route, "_roster_player_team_ids", AsyncMock(return_value=set()))
    monkeypatch.setattr(events_route, "_record_search_query", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        events_route,
        "_refresh_live_search_results",
        AsyncMock(side_effect=lambda _db, body: (body, "skipped")),
    )
    monkeypatch.setattr(
        events_route,
        "attach_search_collections",
        AsyncMock(side_effect=lambda _db, body: body),
    )

    async def _partial_window(db, window_query, candidates_in, tier1_arms, outcome_arm, deadline, **kw):
        if kw.get("split_report") is not None:
            kw["split_report"]["state"] = "absent"
        events_route._log_search_partial_part(
            part="futures_outcome_arm",
            reason="budget_exceeded",
            elapsed_ms=1009,
        )
        # Missing "NBA: 2027 Champion" — simulates the partial cold response
        return [], "budget_exceeded"

    monkeypatch.setattr(events_route, "_fetch_futures_window", _partial_window)

    db = _FakeSearchDB()
    resp = Response()
    with caplog.at_level(logging.WARNING):
        result = await events_route.search_events(
            request=_make_request(),
            response=resp,
            q="celtics",
            sport=None,
            tags=None,
            page=1,
            per_page=25,
            days_back=30,
            include_upcoming=True,
            debug_timing=False,
            db=db,
            current_user=None,
        )

    assert [f["name"] for f in result["futures"]] == ["NBA: 2027 Champion"]
    assert resp.headers[sc_mod.SEARCH_CACHE_HEADER] == "stale-fallback"
    # Served fallback body is cached for the thin TTL (30s) so repeat asks
    # inside the cold-restart window do not stampede the slow build, and never
    # caches the empty partial body.
    assert cache_key in fake_rc.store
    assert fake_rc.ttls[cache_key] == sc_mod.SEARCH_THIN_RESPONSE_TTL_SECONDS
    cached_body = json.loads(fake_rc.store[cache_key])
    assert [f["name"] for f in cached_body["futures"]] == ["NBA: 2027 Champion"]
    # Partial response + part logged cleanly without leaking query text ("celtics")
    assert "celtics" not in caplog.text.lower()
    assert any(
        "search_partial_response" in rec.message
        and "parts=futures_outcome_arm" in rec.message
        and "within_5m_of_restart=1" in rec.message
        and "served_last_good=1" in rec.message
        for rec in caplog.records
    )

    # Partial build without any last-good fallback never populates lg key
    fake_rc.store.clear()
    resp_miss = Response()
    res_miss = await events_route.search_events(
        request=_make_request(),
        response=resp_miss,
        q="celtics",
        sport=None,
        tags=None,
        page=1,
        per_page=25,
        days_back=30,
        include_upcoming=True,
        debug_timing=False,
        db=db,
        current_user=None,
    )
    assert res_miss["futures"] == []
    assert cache_key in fake_rc.store
    assert fake_rc.ttls[cache_key] == sc_mod.SEARCH_THIN_RESPONSE_TTL_SECONDS
    assert lg_key not in fake_rc.store

    # Super Bowl lookup timeout also marks response thin (30s) and serves last good on restart
    sb_key = sc_mod.search_response_cache_key(
        q="super bowl lx",
        sport=None,
        tags=None,
        page=1,
        per_page=25,
        days_back=30,
        include_upcoming=True,
    )
    sb_complete = {
        **complete_payload,
        "futures": [{"id": 86832, "name": "NFL Super Bowl Winner", "outcomes": []}],
    }
    events_route._write_search_last_good_answer(sb_key, sb_complete)
    monkeypatch.setattr(
        events_route,
        "_fetch_futures_window",
        AsyncMock(return_value=([], "merged")),
    )
    monkeypatch.setattr(
        events_route,
        "_load_current_2027_super_bowl",
        AsyncMock(side_effect=_QueryCanceledError("statement timeout")),
    )
    caplog.clear()
    resp_sb = Response()
    with caplog.at_level(logging.WARNING):
        res_sb = await events_route.search_events(
            request=_make_request(),
            response=resp_sb,
            q="super bowl lx",
            sport=None,
            tags=None,
            page=1,
            per_page=25,
            days_back=30,
            include_upcoming=True,
            debug_timing=False,
            db=db,
            current_user=None,
        )
    assert [f["name"] for f in res_sb["futures"]] == ["NFL Super Bowl Winner"]
    assert resp_sb.headers[sc_mod.SEARCH_CACHE_HEADER] == "stale-fallback"
    assert "lx" not in caplog.text.lower()
    partial_recs = [
        rec.message for rec in caplog.records if rec.message.startswith("search_partial_")
    ]
    assert partial_recs and all("super bowl" not in m.lower() for m in partial_recs)
    assert any(
        "search_partial_response" in m
        and "parts=super_bowl_title" in m
        and "served_last_good=1" in m
        for m in partial_recs
    )

    # Blocking guard (worker age > restart window): outside the post-restart
    # window, a partial build must NOT serve stale last-good numbers.
    caplog.clear()
    fake_rc.store.clear()
    events_route._write_search_last_good_answer(cache_key, complete_payload)
    monkeypatch.setattr(
        events_route,
        "_search_worker_age_seconds",
        lambda: events_route._SEARCH_RESTART_WINDOW_SECONDS + 60.0,
    )
    monkeypatch.setattr(events_route, "_fetch_futures_window", _partial_window)
    monkeypatch.setattr(
        events_route,
        "_load_current_2027_super_bowl",
        AsyncMock(return_value=[]),
    )
    resp_old = Response()
    with caplog.at_level(logging.WARNING):
        res_old = await events_route.search_events(
            request=_make_request(),
            response=resp_old,
            q="celtics",
            sport=None,
            tags=None,
            page=1,
            per_page=25,
            days_back=30,
            include_upcoming=True,
            debug_timing=False,
            db=db,
            current_user=None,
        )
    assert res_old["futures"] == []
    assert resp_old.headers.get(sc_mod.SEARCH_CACHE_HEADER) != "stale-fallback"
    assert cache_key in fake_rc.store
    assert fake_rc.ttls[cache_key] == sc_mod.SEARCH_THIN_RESPONSE_TTL_SECONDS
    assert any(
        "search_partial_response" in rec.message
        and "within_5m_of_restart=0" in rec.message
        and "served_last_good=0" in rec.message
        for rec in caplog.records
    )

    # Planted-fault guard 1: a partial build WITH non-empty rows (e.g. title matches
    # without the outcome arm) must NOT write the last-good key.
    from datetime import datetime, timedelta, timezone
    from app.models.models import FuturesMarket, FuturesOutcome

    caplog.clear()
    fake_rc.store.clear()
    fake_rc.ttls.clear()
    monkeypatch.setattr(events_route, "_search_worker_age_seconds", lambda: 0.0)
    now_utc = datetime.now(timezone.utc)
    partial_fm = FuturesMarket(
        id=199002,
        source="kalshi",
        external_id="KX-CELTICS-TITLE",
        name="Celtics Title Match",
        status="open",
        mutually_exclusive=True,
        market_tier=1,
        market_type="binary",
        category="sports",
        llm_sport_category="basketball",
        resolution_date=now_utc + timedelta(days=90),
        updated_at=now_utc,
    )
    partial_fm.sport = None
    partial_fm.outcomes = [
        FuturesOutcome(
            id=199021,
            market_id=199002,
            external_id="KX-CELTICS-YES",
            name="Boston Celtics",
            current_probability=0.35,
            current_american_odds=None,
            probability_change_24h=0.0,
            rank=1,
            is_winner=None,
            resolution_source=None,
            last_updated=now_utc,
        )
    ]

    async def _partial_window_with_rows(db, window_query, candidates_in, tier1_arms, outcome_arm, deadline, **kw):
        if kw.get("split_report") is not None:
            kw["split_report"]["state"] = "absent"
        return [partial_fm], "budget_exceeded"

    monkeypatch.setattr(events_route, "_fetch_futures_window", _partial_window_with_rows)
    resp_partial_rows = Response()
    res_partial_rows = await events_route.search_events(
        request=_make_request(),
        response=resp_partial_rows,
        q="celtics",
        sport=None,
        tags=None,
        page=1,
        per_page=25,
        days_back=30,
        include_upcoming=True,
        debug_timing=False,
        db=db,
        current_user=None,
    )
    assert [f["name"] for f in res_partial_rows["futures"]] == ["Celtics Title Match"]
    assert lg_key not in fake_rc.store
    assert fake_rc.ttls[cache_key] == sc_mod.SEARCH_THIN_RESPONSE_TTL_SECONDS

    # Planted-fault guard 2: a warmer rebuild (_force_search_cache_rebuild=True)
    # inside the restart window must NOT be served stale last-good fallback.
    caplog.clear()
    fake_rc.store.clear()
    fake_rc.ttls.clear()
    events_route._write_search_last_good_answer(cache_key, complete_payload, warmer_rebuild=True)
    monkeypatch.setattr(events_route, "_fetch_futures_window", _partial_window)
    resp_warmer = Response()
    tok = events_route._force_search_cache_rebuild.set(True)
    try:
        with caplog.at_level(logging.WARNING):
            res_warmer = await events_route.search_events(
                request=_make_request(),
                response=resp_warmer,
                q="celtics",
                sport=None,
                tags=None,
                page=1,
                per_page=25,
                days_back=30,
                include_upcoming=True,
                debug_timing=False,
                db=db,
                current_user=None,
            )
    finally:
        events_route._force_search_cache_rebuild.reset(tok)
    assert res_warmer["futures"] == []
    assert resp_warmer.headers.get(sc_mod.SEARCH_CACHE_HEADER) != "stale-fallback"
    assert any(
        "search_partial_response" in rec.message and "served_last_good=0" in rec.message
        for rec in caplog.records
    )
