"""Tests for #14564 (Call 134: first-session return forecast + one-line first-return grade + nightly Brier gate)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.dependencies.auth import get_current_user, get_optional_user
from app.main import app
from app.models.models import (
    Base,
    FunnelStepCounter,
    GuessCardRating,
    GuessCardUserRating,
    GuessGroupEntry,
    GuessReturnDailyGrade,
    GuessReturnModelRun,
    GuessReturnUserForecast,
    GuessUserGame,
    Team,
    User,
    UserFavorite,
    UserPin,
    UserPrediction,
)
from app.services import llm_request
from app.services.database import get_db, get_db_rw
from app.services.llm_request import MemoryBudgetLedger, set_ledger
from app.utils.guess_return_forecast import (
    DEFAULT_SESSION_RULES,
    MAX_RETURN_FORECAST_COST_USD_PER_DAY,
    RETURN_FORECAST_RETENTION_DAYS,
    TOO_FEW_PLAYERS_LINE,
    build_settlement_line,
    compute_observed_return_bases,
    compute_session_return_forecast,
    log_daily_return_counts,
    normalize_rules,
    run_morning_return_forecast_grade,
    run_nightly_return_forecast,
    sanitize_basis_text,
)


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


class _SyncAsyncNested:
    def __init__(self, session):
        self._session = session
        self._tx = None

    async def __aenter__(self):
        self._tx = self._session.begin_nested()
        return self._tx

    async def __aexit__(self, exc_type, exc, tb):
        if self._tx is None:
            return False
        if exc_type is not None:
            self._tx.rollback()
        else:
            self._tx.commit()
        return False


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def get_bind(self):
        return self._session.get_bind()

    def add(self, instance):
        self._session.add(instance)

    def begin_nested(self):
        return _SyncAsyncNested(self._session)

    async def get(self, model, ident):
        return self._session.get(model, ident)

    async def flush(self):
        self._session.flush()

    async def commit(self):
        self._session.commit()

    async def rollback(self):
        self._session.rollback()

    async def execute(self, statement, params=None):
        return self._session.execute(statement, params or {})

    async def scalar(self, statement):
        return self._session.scalar(statement)

    async def scalars(self, statement):
        return self._session.scalars(statement)


@pytest.fixture(autouse=True)
def _memory_budget(monkeypatch):
    from app.utils import guess_return_forecast as _rf_mod

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            base = datetime(2026, 12, 4, 20, 0, 0, tzinfo=timezone.utc)
            return base.astimezone(tz) if tz is not None else base.replace(tzinfo=None)

    monkeypatch.setattr(_rf_mod, "datetime", _FrozenDatetime)
    set_ledger(MemoryBudgetLedger())
    yield


def _create_forecast_tables(engine):
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            Team.__table__,
            UserFavorite.__table__,
            UserPin.__table__,
            UserPrediction.__table__,
            GuessGroupEntry.__table__,
            GuessCardRating.__table__,
            GuessCardUserRating.__table__,
            GuessReturnModelRun.__table__,
            GuessReturnUserForecast.__table__,
            GuessReturnDailyGrade.__table__,
            FunnelStepCounter.__table__,
        ],
    )


def test_call_134_only_kept_sentences_and_model_prose_ignored():
    assert set(DEFAULT_SESSION_RULES["deltas"].keys()) == {
        "easy_finished",
        "all_finished",
        "self_yes",
        "self_maybe",
        "self_no",
        "ask_challenge",
        "ask_follow",
        "ask_reminder",
        "ask_account",
    }
    # With fewer than 100 observed players on every basis, no percentage is fabricated.
    res_small = compute_session_return_forecast(
        {
            "base_pct": 25,
            "base_basis": "Model tried to inject cohort or lines here.",
            "deltas": {
                "easy_finished": {"delta": 6, "reason": "Model prose ignored for cohort."},
                "all_finished": 14,
            },
        },
        {"easy_finished": True, "all_finished": True},
    )
    assert res_small["pct"] is None
    assert res_small["basis"] == TOO_FEW_PLAYERS_LINE
    assert "cohort" not in res_small["basis"].lower()

    # With >= 100 players on observed bases, the real observed rate + count sentence wins.
    res = compute_session_return_forecast(
        {
            "observed_bases": {
                "plain": {"n": 200, "returned": 75},
                "easy_finished": {"n": 120, "returned": 54},
                "all_finished": {"n": 100, "returned": 60},
            }
        },
        {"easy_finished": True, "all_finished": True},
    )
    assert res["pct"] == 60
    assert res["basis"] == "Of 100 players who finished all fifteen on their first day, 60 came back the next day."
    assert "cohort" not in res["basis"].lower()
    norm = normalize_rules({"base_basis": "Bad prose", "deltas": {"easy_finished": 7}})
    assert norm["base_basis"] == "Based on what you played today."
    assert norm["deltas"]["easy_finished"]["reason"] == "Finished the Easy cards."
    assert sanitize_basis_text("", "Based on what you played today.") == "Based on what you played today."
    assert build_settlement_line(38, True) == "We said 38%. You came back."
    assert build_settlement_line(38, False) == "We said 38%. You sat that one out."


@pytest.mark.asyncio
async def test_return_forecast_endpoint_first_session_then_one_grade_then_done(
    monkeypatch,
):
    from app.routes import guess as guess_route

    engine = create_engine("sqlite:///:memory:")
    _create_forecast_tables(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)

    def _forbid_llm(*args, **kwargs):
        raise AssertionError("LLM call forbidden on HTTP request paths")

    monkeypatch.setattr(llm_request, "complete_chat_detailed", _forbid_llm)
    monkeypatch.setattr(llm_request, "complete_chat", _forbid_llm)

    day1 = date(2026, 12, 4)
    day2 = date(2026, 12, 5)
    day3 = date(2026, 12, 6)
    monkeypatch.setattr(guess_route, "today_pt", lambda: day1)

    user = User(id=42, email="player42@example.com", access_level="user")
    db_sess.add(user)
    db_sess.add(
        GuessReturnModelRun(
            day_pt=day1,
            status="model_ready",
            model_name="gpt-4o-mini",
            plain_rate_pct=25,
            rules_json={
                "base_pct": 24,
                "base_basis": "Based on what you played today.",
                "deltas": {
                    "easy_finished": {"delta": 6, "reason": "Finished the Easy cards."},
                    "all_finished": {"delta": 12, "reason": "Finished all 15 cards."},
                },
                "observed_bases": {
                    "plain": {"n": 200, "returned": 75},
                    "easy_finished": {"n": 150, "returned": 63},
                    "all_finished": {"n": 100, "returned": 60},
                    "self_yes": {"n": 100, "returned": 66},
                },
            },
            prompt_tokens=100,
            completion_tokens=50,
            estimated_cost_usd=0.01,
            cap_usd=MAX_RETURN_FORECAST_COST_USD_PER_DAY,
        )
    )
    db_sess.commit()

    app.dependency_overrides[get_db] = lambda: async_db
    app.dependency_overrides[get_db_rw] = lambda: async_db
    try:
        # 1. Signed-out request: first_session rules only (from observed plain basis)
        app.dependency_overrides[get_optional_user] = lambda: None
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_anon = await client.get("/api/guess/return-forecast")
        assert r_anon.status_code == 200
        d_anon = r_anon.json()
        assert d_anon["mode"] == "session"
        assert d_anon["stage"] == "first_session"
        assert d_anon["base_pct"] == 38
        assert d_anon["basis"] == "Of 200 players on their first day, 75 came back the next day."
        assert d_anon["yesterday"] is None
        assert "cohort" not in json.dumps(d_anon).lower()

        # 2. Signed-in first session: activity checkpoints + 627: A self_forecast / ask_accepted update the single Day 1 row
        app.dependency_overrides[get_optional_user] = lambda: user
        app.dependency_overrides[get_current_user] = lambda: user
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.post("/api/guess/return-forecast/activity", json={"day_pt": "2026-12-04", "stage": "started"})
            await client.post("/api/guess/return-forecast/activity", json={"day_pt": "2026-12-04", "stage": "all_finished"})
            r_self = await client.post(
                "/api/guess/return-forecast/activity",
                json={"day_pt": "2026-12-04", "stage": "signal_update", "self_forecast": "yes", "ask_accepted": "challenge"},
            )
            r_day1 = await client.get("/api/guess/return-forecast")
        assert r_self.status_code == 200
        assert r_self.json()["self_forecast"] == "yes"
        assert r_self.json()["asks_accepted"] == ["challenge"]
        assert r_self.json()["predicted_pct"] == 66
        assert r_day1.status_code == 200
        d_day1 = r_day1.json()
        assert d_day1["stage"] == "first_session"
        assert d_day1["mode"] == "account"
        assert d_day1["base_pct"] == 66
        assert d_day1["self_forecast"] == "yes"
        assert d_day1["asks_accepted"] == ["challenge"]
        assert (
            d_day1["basis"]
            == "Of 100 players who said yes to coming back on their first day, 66 came back the next day."
        )
        assert d_day1["yesterday"] is None

        # 3. First return (Dec 5): graded once in one line; no second forecast row created
        monkeypatch.setattr(guess_route, "today_pt", lambda: day2)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_day2 = await client.get("/api/guess/return-forecast")
            await client.post("/api/guess/return-forecast/activity", json={"day_pt": "2026-12-05", "stage": "started"})
            await client.post("/api/guess/return-forecast/activity", json={"day_pt": "2026-12-05", "stage": "grade_shown"})
            r_day2_after = await client.get("/api/guess/return-forecast")
        d_day2 = r_day2.json()
        assert d_day2["stage"] == "first_return"
        assert d_day2["yesterday"]["line"] == "We said 66%. You came back."
        assert r_day2_after.json()["stage"] == "done"
        assert r_day2_after.json()["yesterday"] is None
        assert db_sess.query(GuessReturnUserForecast).filter_by(user_id=42).count() == 1

        # 4. Subsequent day (Dec 6): stays done permanently
        monkeypatch.setattr(guess_route, "today_pt", lambda: day3)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_day3 = await client.get("/api/guess/return-forecast")
        assert r_day3.json()["stage"] == "done"
        assert r_day3.json()["yesterday"] is None

        # 5. Pre-existing player (has an earlier-day GuessCardUserRating, zero forecast rows):
        #    immediately treated as "done" and never recorded into first_session.
        prior_user = User(id=99, email="prior99@example.com", access_level="user")
        db_sess.add(prior_user)
        db_sess.add(
            GuessCardUserRating(
                user_id=99,
                day_pt=date(2026, 12, 1),
                card_id="c1",
                target="card",
                vote="up",
            )
        )
        db_sess.commit()
        monkeypatch.setattr(guess_route, "today_pt", lambda: day1)
        app.dependency_overrides[get_optional_user] = lambda: prior_user
        app.dependency_overrides[get_current_user] = lambda: prior_user
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_prior = await client.get("/api/guess/return-forecast")
            r_prior_act = await client.post("/api/guess/return-forecast/activity", json={"day_pt": "2026-12-04", "stage": "started"})
        assert r_prior.json()["stage"] == "done"
        assert r_prior.json()["yesterday"] is None
        assert r_prior_act.json()["recorded"] is False
        assert db_sess.query(GuessReturnUserForecast).filter_by(user_id=99).count() == 0
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_nightly_outcomes_empty_skips_call_and_outcomes_prompt_has_no_pii_and_prunes_60d():
    engine = create_engine("sqlite:///:memory:")
    _create_forecast_tables(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)

    now = datetime(2026, 12, 4, 3, 15, tzinfo=timezone.utc)
    day = date(2026, 12, 4)

    db_sess.add_all(
        [
            User(id=1, email="secret-alice@example.com", display_name="Alice Private", access_level="user"),
            User(id=2, email="secret-bob@example.com", display_name="Bob Private", access_level="user"),
            GuessCardUserRating(
                user_id=1,
                day_pt=date(2026, 12, 5),
                card_id="c1",
                target="card",
                vote="up",
            ),
        ]
    )
    db_sess.commit()

    # 1. Empty settled outcomes -> ZERO model calls
    empty_calls: list[dict] = []
    empty_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: empty_calls.append(kw)))
    )
    res_empty = await run_nightly_return_forecast(
        async_db,
        target_day=day,
        reference_time=now,
        client=empty_client,
        max_cost_usd=MAX_RETURN_FORECAST_COST_USD_PER_DAY,
    )
    assert res_empty["status"] == "counts_only_under_100"
    assert res_empty["estimated_cost_usd"] == 0.0
    assert len(empty_calls) == 0

    # 2. Fewer than 20 outcomes -> ZERO model calls
    db_sess.add_all(
        [
            GuessReturnUserForecast(
                day_pt=date(2026, 11, 22),
                user_id=1,
                predicted_pct=42,
                basis_text="Finished the Easy cards. Finished all 15 cards.",
                signals_json={"easy_finished": True, "all_finished": True},
                returned_next_day=True,
                settled_at=now,
            ),
            GuessReturnUserForecast(
                day_pt=date(2026, 11, 22),
                user_id=2,
                predicted_pct=24,
                basis_text="Based on what you played today.",
                signals_json={"easy_finished": False, "all_finished": False},
                returned_next_day=False,
                settled_at=now,
            ),
        ]
    )
    db_sess.commit()

    few_calls: list[dict] = []
    few_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: few_calls.append(kw)))
    )
    res_few = await run_nightly_return_forecast(
        async_db,
        target_day=day,
        reference_time=now,
        client=few_client,
        max_cost_usd=MAX_RETURN_FORECAST_COST_USD_PER_DAY,
    )
    assert res_few["status"] == "counts_only_under_100"
    assert res_few["estimated_cost_usd"] == 0.0
    assert len(few_calls) == 0

    # 3. Seed >= 20 settled first-session outcomes (>= 5 per side for easy_finished / all_finished)
    for idx in range(18):
        uid = 100 + idx
        db_sess.add(User(id=uid, email=f"bulk{uid}@example.com", access_level="user"))
        fin = idx < 9
        db_sess.add(
            GuessReturnUserForecast(
                day_pt=date(2026, 11, 23 + (idx % 7)),
                user_id=uid,
                predicted_pct=42 if fin else 24,
                basis_text="Finished the Easy cards. Finished all 15 cards." if fin else "Based on what you played today.",
                signals_json={"easy_finished": fin, "all_finished": fin},
                returned_next_day=(idx % 2 == 0),
                settled_at=now,
            )
        )
    # Seed Dec 4 first-session rows to be morning-graded on Dec 6, plus an expired (>60d) row
    db_sess.add_all(
        [
            GuessReturnUserForecast(
                day_pt=day,
                user_id=1,
                predicted_pct=42,
                basis_text="Finished all 15 cards.",
                signals_json={"easy_finished": True, "all_finished": True},
                played_at=now,
            ),
            GuessReturnUserForecast(
                day_pt=day,
                user_id=2,
                predicted_pct=24,
                basis_text="Based on what you played today.",
                signals_json={},
                played_at=now,
            ),
        ]
    )
    expired_day = day - timedelta(days=RETURN_FORECAST_RETENTION_DAYS + 5)
    db_sess.add(
        GuessReturnUserForecast(
            day_pt=expired_day,
            user_id=1,
            predicted_pct=30,
            basis_text="Old row.",
            signals_json={},
            returned_next_day=True,
            settled_at=now,
        )
    )
    for offset in range(1, 14):
        d_prev = day - timedelta(days=offset)
        db_sess.add(
            GuessReturnDailyGrade(
                day_pt=d_prev,
                n_graded=5,
                actual_return_rate=0.4,
                plain_rate_pct=40,
                model_brier=0.32,
                plain_brier=0.18,
                model_beats_plain=False,
                trailing_14d_days=offset,
                model_behind_plain_14d=False,
                graded_at=now,
            )
        )
    db_sess.commit()

    model_calls: list[dict] = []

    def _mock_model(**kwargs):
        model_calls.append(kwargs)
        payload = {
            "base_pct": 28,
            "base_basis": "Model invented prose with cohort and lines.",
            "deltas": {
                "easy_finished": 8,
                "all_finished": {"delta": 14, "reason": "Model prose for all_finished"},
            },
        }
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))],
            usage=SimpleNamespace(prompt_tokens=300, completion_tokens=120),
        )

    ok_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_mock_model)))
    res_night = await run_nightly_return_forecast(
        async_db,
        target_day=day,
        reference_time=now,
        client=ok_client,
        max_cost_usd=MAX_RETURN_FORECAST_COST_USD_PER_DAY,
    )
    assert res_night["terminal"] == "complete"
    assert res_night["status"] == "counts_only_under_100"
    assert res_night["settled_outcomes_14d"] == 20
    assert res_night["cap_usd"] == 0.0
    assert res_night["estimated_cost_usd"] == 0.0
    assert res_night["prompt_tokens"] == 0
    assert res_night["completion_tokens"] == 0
    assert len(model_calls) == 0  # Call 146: nightly model call stays off
    assert res_night["users_written"] == 0

    run_row = db_sess.get(GuessReturnModelRun, day)
    assert run_row is not None
    assert run_row.model_name == "counts_only"
    assert run_row.plain_rate_pct is None
    assert run_row.estimated_cost_usd == 0.0
    assert "observed_bases" in run_row.rules_json

    grade_res = await run_morning_return_forecast_grade(
        async_db,
        graded_day=day,
        reference_time=datetime(2026, 12, 6, 15, 15, tzinfo=timezone.utc),
    )
    assert grade_res["terminal"] == "complete"
    assert grade_res["n_graded"] == 2
    assert grade_res["actual_return_rate"] == 0.5
    assert grade_res["plain_rate_pct"] is None
    assert grade_res["plain_brier"] is None
    assert grade_res["model_beats_plain"] is None
    assert grade_res["trailing_14d_days"] == 13
    assert grade_res["model_behind_plain_14d"] is False
    assert grade_res["pruned_old_forecasts"] >= 1

    u1_row = db_sess.query(GuessReturnUserForecast).filter_by(day_pt=day, user_id=1).one()
    u2_row = db_sess.query(GuessReturnUserForecast).filter_by(day_pt=day, user_id=2).one()
    assert u1_row.returned_next_day is True
    assert u2_row.returned_next_day is False
    assert (
        db_sess.query(GuessReturnUserForecast).filter_by(day_pt=expired_day, user_id=1).first()
        is None
    )

    # Zero-cost task call still executes zero model calls even if a client is supplied
    set_ledger(MemoryBudgetLedger())
    refused_calls: list[dict] = []
    refuse_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: refused_calls.append(kw)))
    )
    res_capped = await run_nightly_return_forecast(
        async_db,
        target_day=date(2026, 12, 7),
        reference_time=now,
        client=refuse_client,
        max_cost_usd=0.0,
    )
    assert res_capped["status"] == "counts_only_under_100"
    assert res_capped["estimated_cost_usd"] == 0.0
    assert len(refused_calls) == 0

    db_sess.close()
    engine.dispose()


async def _post_browser_counts(client: AsyncClient, records: list[tuple[str, str]]) -> None:
    """Push `count=1` browser events through POST /api/funnel/count in allowed batch sizes."""
    for i in range(0, len(records), 25):
        chunk = records[i : i + 25]
        resp = await client.post(
            "/api/funnel/count",
            json={
                "items": [
                    {
                        "day_pt": day_str,
                        "door": "G",
                        "step": step_name,
                        "campaign": "none",
                        "app_version": "web",
                        "count": 1,
                    }
                    for day_str, step_name in chunk
                ]
            },
        )
        assert resp.status_code == 202


@pytest.mark.asyncio
async def test_200_made_up_browsers_all_fifteen_returns_60_pct_and_exact_sentence(monkeypatch):
    """Fable Done-when test #1: 200 browsers whose next day is over produce 60% via POST /api/funnel/count."""
    from app.routes import funnel as funnel_route
    from app.routes import guess as guess_route

    engine = create_engine("sqlite:///:memory:")
    _create_forecast_tables(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)

    app.dependency_overrides[get_db] = lambda: async_db
    app.dependency_overrides[get_db_rw] = lambda: async_db
    app.dependency_overrides[get_optional_user] = lambda: None
    try:
        day_minus_2: list[tuple[str, str]] = []
        day_minus_1: list[tuple[str, str]] = []
        # 100 made-up browsers finish all 15 on Dec 2 (60 return Dec 3); 100 do not finish (15 return Dec 3).
        for idx in range(100):
            day_minus_2.append(("2026-12-02", "arrived"))
            day_minus_2.append(("2026-12-02", "d1_all_fifteen_finished"))
            if idx < 60:
                day_minus_1.append(("2026-12-03", "opened_next_day"))
                day_minus_1.append(("2026-12-03", "back_after_all_fifteen_finished"))
        for idx in range(100):
            day_minus_2.append(("2026-12-02", "arrived"))
            if idx < 15:
                day_minus_1.append(("2026-12-03", "opened_next_day"))

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            monkeypatch.setattr(funnel_route, "_today_pt", lambda: date(2026, 12, 2))
            await _post_browser_counts(client, day_minus_2)
            monkeypatch.setattr(funnel_route, "_today_pt", lambda: date(2026, 12, 3))
            await _post_browser_counts(client, day_minus_1)

            monkeypatch.setattr(guess_route, "today_pt", lambda: date(2026, 12, 4))
            r_forecast = await client.get("/api/guess/return-forecast")
            assert r_forecast.status_code == 200
            payload = r_forecast.json()
            assert payload["base_pct"] == 38
            assert payload["basis"] == "Of 200 players on their first day, 75 came back the next day."

            eval_all15 = compute_session_return_forecast(payload["rules"], {"all_finished": True})
            assert eval_all15["pct"] == 60
            assert (
                eval_all15["basis"]
                == "Of 100 players who finished all fifteen on their first day, 60 came back the next day."
            )
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_99_players_has_no_number_of_its_own_and_falls_back(monkeypatch):
    """Fable Done-when test #2: 99 players on a basis prints no percentage for that basis."""
    from app.routes import funnel as funnel_route
    from app.routes import guess as guess_route

    engine = create_engine("sqlite:///:memory:")
    _create_forecast_tables(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)

    app.dependency_overrides[get_db] = lambda: async_db
    app.dependency_overrides[get_db_rw] = lambda: async_db
    app.dependency_overrides[get_optional_user] = lambda: None
    try:
        day_minus_2: list[tuple[str, str]] = []
        day_minus_1: list[tuple[str, str]] = []
        for idx in range(99):
            day_minus_2.append(("2026-12-02", "arrived"))
            day_minus_2.append(("2026-12-02", "d1_all_fifteen_finished"))
            if idx < 40:
                day_minus_1.append(("2026-12-03", "opened_next_day"))
            if idx < 60:
                day_minus_1.append(("2026-12-03", "back_after_all_fifteen_finished"))

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            monkeypatch.setattr(funnel_route, "_today_pt", lambda: date(2026, 12, 2))
            await _post_browser_counts(client, day_minus_2)
            monkeypatch.setattr(funnel_route, "_today_pt", lambda: date(2026, 12, 3))
            await _post_browser_counts(client, day_minus_1)

            monkeypatch.setattr(guess_route, "today_pt", lambda: date(2026, 12, 4))
            r_under = await client.get("/api/guess/return-forecast")
            assert r_under.status_code == 200
            d_under = r_under.json()
            assert d_under["base_pct"] is None
            assert d_under["basis"] == TOO_FEW_PLAYERS_LINE
            eval_under = compute_session_return_forecast(d_under["rules"], {"all_finished": True})
            assert eval_under["pct"] is None
            assert eval_under["basis"] == TOO_FEW_PLAYERS_LINE

            # Adding 1 plain arrival on Dec 2 reaches 100 overall while all_finished stays at 99 -> falls back to plain.
            monkeypatch.setattr(funnel_route, "_today_pt", lambda: date(2026, 12, 2))
            r_one = await client.post(
                "/api/funnel/count",
                json={"day_pt": "2026-12-02", "door": "G", "step": "arrived", "campaign": "none", "app_version": "web", "count": 1},
            )
            assert r_one.status_code == 202
            monkeypatch.setattr(guess_route, "today_pt", lambda: date(2026, 12, 4))
            r_plain_only = await client.get("/api/guess/return-forecast")
            d_plain = r_plain_only.json()
            eval_plain_fallback = compute_session_return_forecast(d_plain["rules"], {"all_finished": True})
            assert eval_plain_fallback["basis_key"] == "plain"
            assert eval_plain_fallback["pct"] == 40
            assert eval_plain_fallback["basis"] == "Of 100 players on their first day, 40 came back the next day."
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_today_and_yesterday_first_day_players_excluded_from_observed_counts(monkeypatch):
    """Fable review #2: 100 first-day players today and 100 yesterday appear in neither count."""
    from app.routes import funnel as funnel_route
    from app.routes import guess as guess_route

    engine = create_engine("sqlite:///:memory:")
    _create_forecast_tables(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)

    app.dependency_overrides[get_db] = lambda: async_db
    app.dependency_overrides[get_db_rw] = lambda: async_db
    app.dependency_overrides[get_optional_user] = lambda: None
    try:
        yesterday_events: list[tuple[str, str]] = []
        today_events: list[tuple[str, str]] = []
        for idx in range(100):
            yesterday_events.append(("2026-12-03", "arrived"))
            yesterday_events.append(("2026-12-03", "d1_all_fifteen_finished"))
            today_events.append(("2026-12-04", "arrived"))
            today_events.append(("2026-12-04", "d1_all_fifteen_finished"))
            if idx < 60:
                today_events.append(("2026-12-04", "opened_next_day"))
                today_events.append(("2026-12-04", "back_after_all_fifteen_finished"))

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            monkeypatch.setattr(funnel_route, "_today_pt", lambda: date(2026, 12, 3))
            await _post_browser_counts(client, yesterday_events)
            monkeypatch.setattr(funnel_route, "_today_pt", lambda: date(2026, 12, 4))
            await _post_browser_counts(client, today_events)

            observed = await compute_observed_return_bases(async_db, as_of_day=date(2026, 12, 4))
            assert observed["plain"]["n"] == 0
            assert observed["plain"]["returned"] == 0
            assert observed["all_finished"]["n"] == 0
            assert observed["all_finished"]["returned"] == 0

            monkeypatch.setattr(guess_route, "today_pt", lambda: date(2026, 12, 4))
            r_live = await client.get("/api/guess/return-forecast")
            assert r_live.status_code == 200
            d_live = r_live.json()
            assert d_live["base_pct"] is None
            assert d_live["basis"] == TOO_FEW_PLAYERS_LINE

            # Nightly job running evening of Dec 4 for Dec 5 uses the same cutoff: neither day counts.
            res_night = await run_nightly_return_forecast(
                async_db,
                target_day=date(2026, 12, 5),
                reference_time=datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc),
            )
            assert res_night["status"] == "counts_only_under_100"
            night_run = db_sess.get(GuessReturnModelRun, date(2026, 12, 5))
            assert night_run is not None
            assert night_run.rules_json["observed_bases"]["plain"]["n"] == 0
            assert night_run.rules_json["observed_bases"]["all_finished"]["n"] == 0
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_daily_return_counts_keep_every_return_whatever_its_campaign(caplog):
    """Each line pairs a first day's website totals with all of the next day's returns."""
    engine = create_engine("sqlite:///:memory:")
    _create_forecast_tables(engine)
    db_sess = sessionmaker(bind=engine)()

    def _row(day, step, count, *, door="G", campaign="none", version="web"):
        return FunnelStepCounter(
            day_pt=date(2026, 12, day),
            door=door,
            step=step,
            app_version=version,
            campaign=campaign,
            count=count,
        )

    try:
        db_sess.add_all(
            [
                _row(1, "arrived", 999),  # before the window
                _row(2, "arrived", 30, campaign="m01"),
                _row(2, "arrived", 2, version="other"),
                _row(2, "arrived", 500, door="S"),  # the app is not the website
                _row(2, "d1_easy_finished", 9, campaign="m01"),
                _row(2, "opened_next_day", 77),  # belongs to the day before the window
                # First opened under m01, came back untagged and under m02.
                _row(3, "opened_next_day", 3),
                _row(3, "opened_next_day", 1, campaign="m02"),
                _row(3, "back_after_easy_finished", 2, campaign="m02"),
                # A first arrival under m02 that did not finish Easy takes no credit for it.
                _row(3, "arrived", 1, campaign="m02"),
            ]
        )
        db_sess.commit()

        with caplog.at_level("INFO", logger="app.utils.guess_return_forecast"):
            written = await log_daily_return_counts(
                _SyncAsyncSession(db_sess), as_of_day=date(2026, 12, 4), days=3
            )
    finally:
        db_sess.close()
        engine.dispose()

    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("guess_return_day ")]
    assert lines == [
        (
            "guess_return_day first_day=2026-12-02 return_day_over=1 "
            "arrived=32 easy_finished=9 returned=4 returned_after_easy=2"
        ),
        (
            "guess_return_day first_day=2026-12-03 return_day_over=0 "
            "arrived=1 easy_finished=0 returned=0 returned_after_easy=0"
        ),
        (
            "guess_return_day first_day=2026-12-04 return_day_over=0 "
            "arrived=0 easy_finished=0 returned=0 returned_after_easy=0"
        ),
    ]
    assert written == 3


@pytest.mark.asyncio
async def test_morning_grade_uses_prior_plain_rate_and_scores_accurate_forecasts_ahead():
    """Fable review #2/#3: grade compares against prior plain rate (never realised rate) and stays None when unknown."""
    engine = create_engine("sqlite:///:memory:")
    _create_forecast_tables(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)

    graded_day = date(2026, 12, 4)
    next_day = date(2026, 12, 5)
    now = datetime(2026, 12, 6, 15, 15, tzinfo=timezone.utc)

    # Prior plain forecast known before graded_day is 30% (200 first-day players, 60 came back).
    # Realised return rate on graded_day will be 50% (1 of 2 returned), which must NOT overwrite plain_rate_pct.
    db_sess.add(User(id=201, email="ret@example.com", access_level="user"))
    db_sess.add(User(id=202, email="miss@example.com", access_level="user"))
    db_sess.add(
        GuessReturnModelRun(
            day_pt=graded_day,
            status="counts_ready",
            model_name="counts_only",
            plain_rate_pct=30,
            rules_json={
                "observed_bases": {
                    "plain": {"key": "plain", "n": 200, "returned": 60, "pct": 30, "margin_pct": 6, "sentence": None}
                }
            },
        )
    )
    db_sess.add_all(
        [
            GuessReturnUserForecast(
                day_pt=graded_day,
                user_id=201,
                predicted_pct=85,
                basis_text="Accurate high forecast.",
                signals_json={"self_yes": True},
                played_at=now - timedelta(days=2),
            ),
            GuessReturnUserForecast(
                day_pt=graded_day,
                user_id=202,
                predicted_pct=15,
                basis_text="Accurate low forecast.",
                signals_json={"self_no": True},
                played_at=now - timedelta(days=2),
            ),
            GuessReturnUserForecast(
                day_pt=next_day,
                user_id=201,
                predicted_pct=None,
                basis_text=TOO_FEW_PLAYERS_LINE,
                signals_json={},
                played_at=now - timedelta(days=1),
            ),
        ]
    )
    db_sess.commit()

    grade_res = await run_morning_return_forecast_grade(
        async_db,
        graded_day=graded_day,
        reference_time=now,
    )
    assert grade_res["n_graded"] == 2
    assert grade_res["actual_return_rate"] == 0.5
    assert grade_res["plain_rate_pct"] == 30
    assert grade_res["model_beats_plain"] is True
    assert grade_res["model_brier"] < grade_res["plain_brier"]

    db_sess.close()
    engine.dispose()


@pytest.mark.asyncio
async def test_first_session_prompt_checks_the_finished_daily_on_another_device(
    monkeypatch,
):
    from app.routes import guess

    today = date(2026, 5, 2)
    yesterday = today - timedelta(days=1)
    monkeypatch.setattr(guess, "today_pt", lambda: today)
    engine = create_engine("sqlite:///:memory:")
    _create_forecast_tables(engine)
    GuessUserGame.__table__.create(engine)
    with sessionmaker(bind=engine)() as session:
        returning = User(
            id=21, email="returning@example.invalid", access_level="user"
        )
        new = User(id=22, email="new@example.invalid", access_level="user")
        session.add_all([returning, new])
        session.add_all(
            [
                GuessUserGame(user_id=21, day_pt=yesterday, game_kind="daily"),
                GuessUserGame(user_id=22, day_pt=today, game_kind="daily"),
            ]
        )
        session.commit()
        db = _SyncAsyncSession(session)
        assert (await guess.get_guess_return_forecast(new, db))["stage"] == "first_session"
        assert (await guess.get_guess_return_forecast(returning, db))["stage"] == "done"
        receipt = await guess.record_guess_return_activity(
            guess.ReturnForecastActivityIn(day_pt=today, stage="started"),
            returning,
            db,
        )
        assert receipt["recorded"] is False
    engine.dispose()
