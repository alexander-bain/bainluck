"""Tests for #14564 (606: A, 609: A) — return forecast, nightly $0.50 cap, morning grading."""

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
    GuessCardRating,
    GuessCardUserRating,
    GuessGroupEntry,
    GuessReturnDailyGrade,
    GuessReturnModelRun,
    GuessReturnUserForecast,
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
    MAX_RETURN_FORECAST_COST_USD_PER_DAY,
    RETURN_FORECAST_RETENTION_DAYS,
    build_settlement_line,
    compute_session_return_forecast,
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
        ],
    )


def test_basis_always_present_and_model_prose_ignored():
    res = compute_session_return_forecast(
        {
            "base_pct": 25,
            "base_basis": "Model tried to inject cohort or lines here.",
            "deltas": {
                "all_finished": {"delta": 14, "reason": "Model prose ignored for cohort."},
                "rated_card": 7,
            },
        },
        {"all_finished": True, "rated_card": True},
    )
    assert res["pct"] == 46
    assert res["basis"] == "Finished all 15 cards. Shared your take on a card."
    assert "cohort" not in res["basis"].lower()
    assert "lines" not in res["basis"].lower()
    norm = normalize_rules({"base_basis": "Bad prose", "deltas": {"rated_card": 6}})
    assert norm["base_basis"] == "Based on what you played today."
    assert norm["deltas"]["rated_card"]["reason"] == "Shared your take on a card."
    assert sanitize_basis_text("", "Based on what you played today.") == "Based on what you played today."
    assert build_settlement_line(38, True) == "We said 38%. You came back."
    assert build_settlement_line(38, False) == "We said 38%. You sat that one out."


@pytest.mark.asyncio
async def test_return_forecast_endpoint_never_calls_llm_and_separates_signed_out_vs_signed_in(
    monkeypatch,
):
    engine = create_engine("sqlite:///:memory:")
    _create_forecast_tables(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)

    def _forbid_llm(*args, **kwargs):
        raise AssertionError("LLM call forbidden on HTTP request paths")

    monkeypatch.setattr(llm_request, "complete_chat_detailed", _forbid_llm)
    monkeypatch.setattr(llm_request, "complete_chat", _forbid_llm)

    today = date.today()
    yesterday = today - timedelta(days=1)
    user = User(id=42, email="player42@example.com", access_level="user")
    db_sess.add(user)
    db_sess.add(
        GuessReturnModelRun(
            day_pt=today,
            status="model_ready",
            model_name="gpt-4o-mini",
            plain_rate_pct=25,
            rules_json={
                "base_pct": 27,
                "base_basis": "Based on today's game.",
                "deltas": {
                    "easy_finished": {"delta": 7, "reason": "Finished the Easy cards."},
                    "all_finished": {"delta": 13, "reason": "Finished all 15 cards."},
                },
            },
            prompt_tokens=100,
            completion_tokens=50,
            estimated_cost_usd=0.01,
            cap_usd=MAX_RETURN_FORECAST_COST_USD_PER_DAY,
        )
    )
    db_sess.add(
        GuessReturnUserForecast(
            day_pt=yesterday,
            user_id=42,
            predicted_pct=38,
            basis_text="You played and rated games across 2 recent days.",
            signals_json={"rating_days": 2},
            returned_next_day=True,
            settled_at=datetime.now(timezone.utc),
        )
    )
    db_sess.add(
        GuessReturnUserForecast(
            day_pt=today,
            user_id=42,
            predicted_pct=61,
            basis_text="You follow teams or pinned markets on your account.",
            signals_json={"follows": 2},
        )
    )
    db_sess.commit()

    async def _override_get_db():
        yield async_db

    app.dependency_overrides[get_db] = _override_get_db
    try:
        # 1. Signed-out request: reads only session rules + aggregate basis, zero account/yesterday leakage
        app.dependency_overrides[get_optional_user] = lambda: None
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_anon = await client.get("/api/guess/return-forecast")
        assert r_anon.status_code == 200
        d_anon = r_anon.json()
        assert d_anon["mode"] == "session"
        assert d_anon["base_pct"] == 27
        assert d_anon["basis"]
        assert "cohort" not in json.dumps(d_anon).lower()
        assert d_anon["yesterday"] is None

        # 2. Signed-in request: returns personal stored forecast + yesterday's settlement line
        app.dependency_overrides[get_optional_user] = lambda: user
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_auth = await client.get("/api/guess/return-forecast")
        assert r_auth.status_code == 200
        d_auth = r_auth.json()
        assert d_auth["mode"] == "account"
        assert d_auth["base_pct"] == 61
        assert "pinned markets" in d_auth["basis"]
        assert d_auth["yesterday"]["line"] == "We said 38%. You came back."
        assert "cohort" not in json.dumps(d_auth).lower()
    finally:
        app.dependency_overrides.clear()
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_nightly_outcomes_empty_skips_call_and_outcomes_prompt_has_no_pii_and_prunes_60d(
    monkeypatch,
):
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
                day_pt=date(2026, 12, 3),
                card_id="c1",
                target="card",
                vote="up",
            ),
            UserPin(
                user_id=2,
                pin_type="event",
                target_id=777,
                created_at=datetime(2026, 12, 3, 18, 0, tzinfo=timezone.utc),
            ),
        ]
    )
    db_sess.commit()

    # 1. Empty settled outcomes table -> ZERO model calls, status='no_outcomes_yet', spend=$0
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
    assert res_empty["status"] == "no_outcomes_yet"
    assert res_empty["estimated_cost_usd"] == 0.0
    assert len(empty_calls) == 0

    # 2. Few outcomes (< 20) -> ZERO model calls, status='too_few_outcomes', spend=$0
    db_sess.add_all(
        [
            GuessReturnUserForecast(
                day_pt=date(2026, 11, 22),
                user_id=1,
                predicted_pct=42,
                basis_text="You played on 2 recent days.",
                signals_json={"play_days": 2, "rating_days": 1, "follows": 1},
                returned_next_day=True,
                settled_at=now,
            ),
            GuessReturnUserForecast(
                day_pt=date(2026, 11, 22),
                user_id=2,
                predicted_pct=28,
                basis_text="You follow teams or pinned topics.",
                signals_json={"play_days": 0, "rating_days": 0, "pins": 1},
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
    assert res_few["status"] == "too_few_outcomes"
    assert res_few["estimated_cost_usd"] == 0.0
    assert len(few_calls) == 0

    # 3. Seed >= 20 settled outcomes across 14d (10 with play_days/follows >= 5 per side;
    #    only 1 with predictions so has_predictions must be omitted from the model table).
    for idx in range(18):
        uid = 100 + idx
        db_sess.add(User(id=uid, email=f"bulk{uid}@example.com", access_level="user"))
        has_hist = idx < 9
        has_pred = idx == 0
        db_sess.add(
            GuessReturnUserForecast(
                day_pt=date(2026, 11, 23 + (idx % 7)),
                user_id=uid,
                predicted_pct=40 if has_hist else 26,
                basis_text="Based on what you played today.",
                signals_json={
                    "play_days": 2 if has_hist else 0,
                    "rating_days": 0,
                    "follows": 1 if has_hist else 0,
                    "predictions": 1 if has_pred else 0,
                },
                returned_next_day=(idx % 2 == 0),
                settled_at=now,
            )
        )
    # Also seed an expired (>60d) row to verify morning pruning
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
                "all_finished": 14,
                "rated_card": {"delta": 7, "reason": "Model prose for rated_card"},
            },
            "signed_in_bonus": {"has_game_history": 11, "has_rating_history": 6, "has_follows_or_pins": -4},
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
    assert res_night["status"] == "model_ready"
    assert res_night["settled_outcomes_14d"] == 20
    assert res_night["cap_usd"] == 0.50
    assert res_night["estimated_cost_usd"] <= 0.50
    assert len(model_calls) == 1
    assert res_night["users_written"] == 2

    sent_blob = json.dumps(model_calls[0]["messages"])
    sent_payload = json.loads(model_calls[0]["messages"][1]["content"])
    assert "signal_outcomes_14d" in sent_payload
    assert "has_game_history" in sent_payload["signal_outcomes_14d"]["signals"]
    assert "has_follows_or_pins" in sent_payload["signal_outcomes_14d"]["signals"]
    # Signal with < 5 people on either side must stay suppressed from the model prompt
    assert "has_predictions" not in sent_payload["signal_outcomes_14d"]["signals"]
    assert "has_rating_history" not in sent_payload["signal_outcomes_14d"]["signals"]
    assert "morning_grades_14d" in sent_blob
    assert "secret-alice" not in sent_blob
    assert "Alice Private" not in sent_blob
    assert "user_id" not in sent_blob

    run_row = db_sess.get(GuessReturnModelRun, day)
    assert run_row is not None
    assert run_row.rules_json["base_basis"] == "Based on what you played today."
    assert run_row.rules_json["deltas"]["rated_card"]["reason"] == "Shared your take on a card."

    # Simulate user 1 playing Dec 5 game WITHOUT rating via POST /api/guess/return-forecast/activity
    from app.routes import guess as guess_route

    monkeypatch.setattr(guess_route, "today_pt", lambda: date(2026, 12, 5))
    app.dependency_overrides[get_db] = lambda: async_db
    app.dependency_overrides[get_db_rw] = lambda: async_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, email="secret-alice@example.com")
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            act_resp = await client.post(
                "/api/guess/return-forecast/activity",
                json={"day_pt": "2026-12-05", "stage": "started"},
            )
            assert act_resp.status_code == 200
            assert act_resp.json()["recorded"] is True
    finally:
        app.dependency_overrides.clear()

    grade_res = await run_morning_return_forecast_grade(
        async_db,
        graded_day=day,
        reference_time=datetime(2026, 12, 6, 15, 15, tzinfo=timezone.utc),
    )
    assert grade_res["terminal"] == "complete"
    assert grade_res["n_graded"] == 2
    assert grade_res["actual_return_rate"] == 0.5
    assert grade_res["plain_rate_pct"] == 50
    assert grade_res["trailing_14d_days"] == 14
    assert grade_res["model_behind_plain_14d"] is True
    assert grade_res["pruned_old_forecasts"] >= 1

    u1_row = db_sess.query(GuessReturnUserForecast).filter_by(day_pt=day, user_id=1).one()
    u2_row = db_sess.query(GuessReturnUserForecast).filter_by(day_pt=day, user_id=2).one()
    assert u1_row.returned_next_day is True
    assert u2_row.returned_next_day is False
    assert (
        db_sess.query(GuessReturnUserForecast).filter_by(day_pt=expired_day, user_id=1).first()
        is None
    )

    # Cap enforcement: zero-dollar cap refuses LLM call before calling client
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
    assert res_capped["status"] == "budget_refused"
    assert len(refused_calls) == 0

    db_sess.close()
    engine.dispose()
