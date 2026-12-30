"""Tests for #14970 (Call 179) — nightly writer cut-off sizing, missing-only retry, failure reason, and heartbeat."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models.models import GuessDailyEdition
from app.services import llm_request
from app.services.llm_request import MemoryBudgetLedger, set_ledger
from app.tasks import guess_daily as guess_tasks
from app.utils import guess_daily as gd_mod
from app.utils.guess_daily_writer import (
    MAX_WRITER_CALLS_PER_NIGHT,
    MAX_WRITER_TOKENS_PER_NIGHT,
    WRITER_CUTOFF_RETRY_MAX_OUTPUT_TOKENS,
    WRITER_STEP_MAX_OUTPUT_TOKENS,
    write_guess_daily_day,
)
from app.utils.guess_quality import build_guess_quality_table
from tests.test_guess_daily_writer_14482 import (
    _market_details_for_sample,
    _plan_from_cards,
    _sample_written_cards,
)


@pytest.fixture(autouse=True)
def _no_hand_picked_first_cards(monkeypatch):
    """These tests write whatever day it is now, which may have a hand-picked first card.

    Its two markets would be read from a database that has only the editions table.
    """
    monkeypatch.setattr(guess_tasks, "load_daily_lead_questions", lambda: {})


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    def add(self, instance):
        self._session.add(instance)

    async def commit(self):
        self._session.commit()

    async def rollback(self):
        self._session.rollback()

    async def execute(self, statement, *args, **kwargs):
        return self._session.execute(statement, *args, **kwargs)

    async def scalar(self, statement):
        return self._session.scalar(statement)

    async def scalars(self, statement):
        return self._session.scalars(statement)

    def get_bind(self):
        return self._session.get_bind()


@pytest.mark.asyncio
async def test_cutoff_step_gets_10k_tokens_and_retries_only_missing_cards():
    set_ledger(MemoryBudgetLedger())
    assert MAX_WRITER_CALLS_PER_NIGHT == 8
    assert MAX_WRITER_TOKENS_PER_NIGHT == 400_000
    assert WRITER_STEP_MAX_OUTPUT_TOKENS["medium"] == 28_000
    assert WRITER_CUTOFF_RETRY_MAX_OUTPUT_TOKENS == 32_000

    now = datetime.now(timezone.utc).replace(hour=3, minute=0, second=0, microsecond=0)
    target_day = (now + timedelta(days=1)).date()
    details = _market_details_for_sample(now)
    candidates = [
        {
            "id": mid,
            "t": "Sports",
            "q": detail.get("name", f"Market {mid}"),
            "end": None,
            "o": [[o["name"], int(o["rendered_percent"])] for o in detail.get("outcomes", [])],
        }
        for mid, detail in sorted(details.items())
    ]
    sample = _sample_written_cards()
    easy_cards = sample[:5]
    med_p1 = sample[5:8]
    med_p2 = sample[8:10]
    hard_cards = sample[10:15]

    recorded_calls: list[dict] = []

    def _create(**kwargs):
        user_payload = json.loads(kwargs["messages"][-1]["content"])
        if user_payload.get("stage") == "choose":
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps({"plan": _plan_from_cards(sample, user_payload.get("candidates") or ())}))],
                usage=SimpleNamespace(input_tokens=1500, output_tokens=400),
            )
        step = user_payload["step"]
        recorded_calls.append(
            {
                "step": step,
                "max_tokens": kwargs.get("max_tokens"),
                "count_requested": user_payload["count_requested"],
                "retry_missing_only": user_payload.get("retry_missing_only"),
                "existing_step_cards": user_payload.get("existing_step_cards"),
            }
        )
        if step == "easy":
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps({"cards": easy_cards}))],
                usage=SimpleNamespace(input_tokens=1500, output_tokens=1800),
            )
        if step == "medium" and len([c for c in recorded_calls if c["step"] == "medium"]) == 1:
            # Cut off after 3 valid medium cards -> 4 cards (2 primary + 2 spare) still missing.
            return SimpleNamespace(
                stop_reason="max_tokens",
                content=[SimpleNamespace(type="text", text=json.dumps({"cards": med_p1}))],
                usage=SimpleNamespace(input_tokens=1500, output_tokens=10000),
            )
        if step == "medium":
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps({"cards": med_p2}))],
                usage=SimpleNamespace(input_tokens=1500, output_tokens=1400),
            )
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps({"cards": hard_cards}))],
            usage=SimpleNamespace(input_tokens=1500, output_tokens=1800),
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=_create))
    try:
        day_entry, metrics = await write_guess_daily_day(
            target_day=target_day,
            candidates=candidates,
            market_details=details,
            played_fps=set(),
            reference_time=now,
            client=client,
            today=now.date(),
            second_look_enabled=False,
        )

        assert day_entry is not None
        assert metrics["llm_calls"] <= MAX_WRITER_CALLS_PER_NIGHT
        assert metrics["truncated_calls"] == 1

        medium_calls = [c for c in recorded_calls if c["step"] == "medium"]
        assert len(medium_calls) >= 2
        assert medium_calls[0]["max_tokens"] == 28_000
        assert medium_calls[0]["count_requested"] == 7

        # Cut-off retry asks ONLY for the 4 missing cards (not max(5, 4)) and expands to 32,000 token room.
        assert medium_calls[1]["max_tokens"] == 32_000
        assert medium_calls[1]["count_requested"] == 4
        assert medium_calls[1]["retry_missing_only"] is True
        assert medium_calls[1]["existing_step_cards"] == 3
    finally:
        llm_request.set_ledger(None)


@pytest.mark.asyncio
async def test_failed_writer_stages_reason_for_morning_fallback_heartbeat_log_and_quality(
    caplog, monkeypatch
):
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)

    class _Ctx:
        async def __aenter__(self):
            return async_db

        async def __aexit__(self, *args):
            return False

    today_now = datetime.now(timezone.utc)
    target_day = gd_mod.today_pt(today_now)
    now_evening = datetime(
        target_day.year, target_day.month, target_day.day, 3, 0, tzinfo=timezone.utc
    )
    now_morning = datetime(
        target_day.year, target_day.month, target_day.day, 8, 5, tzinfo=timezone.utc
    )

    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(
        guess_tasks,
        "collect_all_played_fingerprints",
        AsyncMock(return_value=set()),
    )
    monkeypatch.setattr(
        guess_tasks,
        "load_candidate_markets_for_writer",
        AsyncMock(return_value=([], {})),
    )
    monkeypatch.setattr(
        guess_tasks,
        "write_guess_daily_day",
        AsyncMock(
            return_value=(
                None,
                {
                    "llm_calls": 5,
                    "truncated_calls": 2,
                    "second_look_calls": 0,
                    "second_look_refused": 0,
                    "second_look_errors": 0,
                    "max_calls": 5,
                    "total_tokens": 22000,
                    "estimated_cost_usd": 0.123,
                    "cards_written": 9,
                    "spares_written": 0,
                    "rejections": {"answer cut off": 2},
                    "stopped_reason": "answer cut off",
                },
            )
        ),
    )

    try:
        # 1. Evening writer fails with answer cut off -> stages draft failure metadata (never misclassified as writer)
        writer_res = await guess_tasks.run_write_guess_daily_cards(
            target_day=target_day,
            now_utc=now_evening,
            client=object(),
            second_look_client=None,
        )
        assert writer_res["terminal"] == "failed"
        assert writer_res["reason"] == "answer cut off"

        pre_freeze_row = db_sess.scalar(
            select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
        )
        assert pre_freeze_row is not None
        pre_quality = build_guess_quality_table(
            editions=[pre_freeze_row],
            entries=[],
            end_day=target_day,
            days=1,
            card_ratings=[],
        )
        assert len(pre_quality["rows"]) == 1
        assert pre_quality["rows"][0]["source_kind"] == "missing"
        assert pre_quality["rows"][0]["layer1"]["fallback_reason"] == "writer_failed:answer cut off"

        # 2. Morning maintenance freezes stock bank, keeps heartbeat green, logs ERROR, and preserves reason on quality page.
        pings: list[str] = []

        async def _ping(env_var: str):
            pings.append(env_var)
            return True

        monkeypatch.setattr("app.utils.heartbeat.ping_heartbeat_async", _ping)

        from tests.test_guess_daily_auto_bank_14358 import _build_full_bank_details

        sched = gd_mod.load_daily_schedule()
        bank_details = _build_full_bank_details(
            sched, stamp=(now_morning - timedelta(hours=1)).isoformat()
        )
        fallback_sched = {
            **sched,
            "days": {k: v for k, v in sched["days"].items() if k != target_day.isoformat()},
        }
        orig_freeze = gd_mod.get_or_freeze_daily_edition
        monkeypatch.setattr(
            guess_tasks,
            "get_or_freeze_daily_edition",
            lambda db, req_day, now_utc=None: orig_freeze(
                db, req_day, now_utc=now_utc, schedule=fallback_sched, market_details=bank_details
            ),
        )

        caplog.clear()
        with caplog.at_level(logging.ERROR):
            maint_res = await guess_tasks.run_guess_daily_maintenance(now_utc=now_morning)

        assert maint_res["edition_frozen"] is True
        assert maint_res["fallback_used"] is True
        assert maint_res["fallback_reason"] == "writer_failed:answer cut off"
        assert pings == ["HEARTBEAT_URL_GUESS_DAILY"]
        assert any(
            rec.levelno >= logging.ERROR and "writer_failed:answer cut off" in rec.getMessage()
            for rec in caplog.records
        )

        frozen_row = db_sess.scalar(
            select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
        )
        assert frozen_row is not None
        post_quality = build_guess_quality_table(
            editions=[frozen_row],
            entries=[],
            end_day=target_day,
            days=1,
            card_ratings=[],
        )
        assert post_quality["rows"][0]["source_kind"] == "bank_fallback"
        assert post_quality["rows"][0]["layer1"]["fallback_used"] is True
        assert post_quality["rows"][0]["layer1"]["fallback_reason"] == "writer_failed:answer cut off"
    finally:
        llm_request.set_ledger(None)
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_no_client_night_stages_reason_for_morning_fallback_and_preserves_valid_draft(
    caplog, monkeypatch
):
    """#15000: no-client early return stages llm_client_unavailable without overwriting a valid draft."""
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)

    class _Ctx:
        async def __aenter__(self):
            return async_db

        async def __aexit__(self, *args):
            return False

    today_now = datetime.now(timezone.utc)
    target_day = gd_mod.today_pt(today_now)
    other_day = target_day + timedelta(days=1)
    now_evening = datetime(
        target_day.year, target_day.month, target_day.day, 3, 0, tzinfo=timezone.utc
    )
    now_morning = datetime(
        target_day.year, target_day.month, target_day.day, 8, 5, tzinfo=timezone.utc
    )

    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(
        "app.services.llm_models.resolve_model",
        lambda *args, **kwargs: "gpt-4o-mini",
    )
    monkeypatch.setattr("app.services.llm._get_client", lambda: None)

    try:
        caplog.clear()
        with caplog.at_level(logging.ERROR):
            writer_res = await guess_tasks.run_write_guess_daily_cards(
                target_day=target_day,
                now_utc=now_evening,
                client=None,
            )

        assert writer_res["terminal"] == "failed"
        assert writer_res["reason"] == "llm_client_unavailable"

        pre_row = db_sess.scalar(
            select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
        )
        assert pre_row is not None
        assert pre_row.pack_json["writer_failure_reason"] == "llm_client_unavailable"

        pre_quality = build_guess_quality_table(
            editions=[pre_row],
            entries=[],
            end_day=target_day,
            days=1,
            card_ratings=[],
        )
        assert (
            pre_quality["rows"][0]["layer1"]["fallback_reason"]
            == "writer_failed:llm_client_unavailable"
        )

        from tests.test_guess_daily_auto_bank_14358 import _build_full_bank_details

        sched = gd_mod.load_daily_schedule()
        bank_details = _build_full_bank_details(
            sched, stamp=(now_morning - timedelta(hours=1)).isoformat()
        )
        fallback_sched = {
            **sched,
            "days": {k: v for k, v in sched["days"].items() if k != target_day.isoformat()},
        }
        orig_freeze = gd_mod.get_or_freeze_daily_edition
        monkeypatch.setattr(
            guess_tasks,
            "get_or_freeze_daily_edition",
            lambda db, req_day, now_utc=None: orig_freeze(
                db, req_day, now_utc=now_utc, schedule=fallback_sched, market_details=bank_details
            ),
        )
        monkeypatch.setattr(
            "app.utils.heartbeat.ping_heartbeat_async",
            AsyncMock(return_value=True),
        )

        maint_res = await guess_tasks.run_guess_daily_maintenance(now_utc=now_morning)
        assert maint_res["edition_frozen"] is True
        assert maint_res["fallback_used"] is True
        assert maint_res["fallback_reason"] == "writer_failed:llm_client_unavailable"

        frozen_row = db_sess.scalar(
            select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
        )
        assert frozen_row is not None
        post_quality = build_guess_quality_table(
            editions=[frozen_row],
            entries=[],
            end_day=target_day,
            days=1,
            card_ratings=[],
        )
        assert post_quality["rows"][0]["source_kind"] == "bank_fallback"
        assert (
            post_quality["rows"][0]["layer1"]["fallback_reason"]
            == "writer_failed:llm_client_unavailable"
        )

        # An already-staged valid draft for a day is left untouched when no client is built.
        staged_entry = {"cards": [{"id": "valid-card-1"}], "spares": []}
        await gd_mod.stage_written_daily_draft(
            async_db,
            other_day,
            staged_entry,
            written_at=now_evening - timedelta(hours=1),
            writer_metrics={"llm_calls": 3, "cards_written": 15},
        )
        second_res = await guess_tasks.run_write_guess_daily_cards(
            target_day=other_day,
            now_utc=now_evening,
            client=None,
        )
        assert second_res["terminal"] == "failed"
        assert second_res["reason"] == "llm_client_unavailable"

        kept_row = db_sess.scalar(
            select(GuessDailyEdition).where(GuessDailyEdition.day_pt == other_day)
        )
        assert kept_row is not None
        kept_pack = kept_row.pack_json
        assert kept_pack["draft_day_entry"] == staged_entry
        assert "writer_failure_reason" not in kept_pack
    finally:
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_scheduled_day_overrides_writer_frozen_edition_until_group_entry_exists_676(
    caplog,
):
    """676: A — scheduled day overrides writer/fallback today edition unless GuessGroupEntry exists."""
    from app.models.models import GuessGroupEntry
    from tests.test_guess_daily_auto_bank_14358 import _build_full_bank_details

    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    GuessGroupEntry.__table__.create(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)
    try:
        now = datetime.now(timezone.utc).replace(hour=18, minute=0, second=0, microsecond=0)
        today = gd_mod.today_pt(now)
        sched = gd_mod.load_daily_schedule()
        sched_template = sched["days"][sorted(sched["days"])[0]]
        details = _build_full_bank_details(sched, stamp=(now - timedelta(hours=1)).isoformat())
        cards = [
            {**card, "id": f"w{idx}"}
            for idx, card in enumerate(_sample_written_cards(), start=1)
        ]
        draft_details = _market_details_for_sample(now)
        merged_details = {**draft_details, **details}

        draft_entry = {
            "steps": sched_template["steps"],
            "topics": sched_template["topics"],
            "step_cards": {"easy": cards[:5], "medium": cards[5:10], "hard": cards[10:15]},
            "spares": {"easy": [], "medium": [], "hard": []},
        }
        await gd_mod.stage_written_daily_draft(
            async_db, today, draft_entry, written_at=now - timedelta(hours=12)
        )
        frozen_writer = await gd_mod.get_or_freeze_daily_edition(
            async_db,
            today,
            now_utc=now - timedelta(hours=2),
            schedule={"days": {}},
            market_details=merged_details,
        )
        writer_first_id = frozen_writer.pack_json["cards"][0]["id"]

        # Schedule holds today and 0 entries exist -> replaced by scheduled set, idempotent thereafter.
        today_sched = {"days": {today.isoformat(): sched_template}}
        overridden = await gd_mod.get_or_freeze_daily_edition(
            async_db,
            today,
            now_utc=now,
            schedule=today_sched,
            market_details=merged_details,
        )
        assert overridden.pack_json["cards"][0]["id"] == sched_template["step_cards"]["easy"][0]["id"]
        assert overridden.pack_json["cards"][0]["id"] != writer_first_id
        assert gd_mod.extract_edition_writer_meta(overridden).get("scheduled_override") is True

        # Reset back to writer-frozen on today + store 1 GuessGroupEntry -> refuses override & logs ERROR.
        overridden.pack_json = {**overridden.pack_json, "cards": [{**overridden.pack_json["cards"][0], "id": "writer_keep"}]}
        overridden.source_snapshot = [{"_writer_meta": True, "status": "frozen", "draft_used": True, "fallback_used": False}]
        db_sess.add(
            GuessGroupEntry(
                day_pt=today,
                group_code="GRP676",
                nickname="PlayerOne",
                nickname_lower="playerone",
                answers=[],
                step_times=[1, 1, 1],
            )
        )
        db_sess.commit()

        caplog.clear()
        with caplog.at_level(logging.ERROR):
            refused = await gd_mod.get_or_freeze_daily_edition(
                async_db,
                today,
                now_utc=now + timedelta(minutes=10),
                schedule=today_sched,
                market_details=merged_details,
            )
        assert refused.pack_json["cards"][0]["id"] == "writer_keep"
        assert any(
            rec.levelno >= logging.ERROR and "GuessGroupEntry" in rec.getMessage()
            for rec in caplog.records
        )
    finally:
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_schedule_override_unavailable_keeps_stored_edition_and_logs_error_676(
    caplog,
):
    """Unbuildable scheduled day never crashes today's read: serves stored row and logs once."""
    from app.models.models import GuessGroupEntry
    from tests.test_guess_daily_auto_bank_14358 import _build_full_bank_details

    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    GuessGroupEntry.__table__.create(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)
    try:
        now = datetime.now(timezone.utc).replace(hour=18, minute=0, second=0, microsecond=0)
        today = gd_mod.today_pt(now)
        sched = gd_mod.load_daily_schedule()
        sched_template = sched["days"][sorted(sched["days"])[0]]
        merged_details = {
            **_market_details_for_sample(now),
            **_build_full_bank_details(sched, stamp=(now - timedelta(hours=1)).isoformat()),
        }
        cards = [
            {**card, "id": f"w{idx}"}
            for idx, card in enumerate(_sample_written_cards(), start=1)
        ]
        draft_entry = {
            "steps": sched_template["steps"],
            "topics": sched_template["topics"],
            "step_cards": {"easy": cards[:5], "medium": cards[5:10], "hard": cards[10:15]},
            "spares": {"easy": [], "medium": [], "hard": []},
        }
        await gd_mod.stage_written_daily_draft(
            async_db, today, draft_entry, written_at=now - timedelta(hours=12)
        )
        writer_frozen = await gd_mod.get_or_freeze_daily_edition(
            async_db,
            today,
            now_utc=now - timedelta(hours=1),
            schedule={"days": {}},
            market_details=merged_details,
        )
        broken_sched = {
            "days": {
                today.isoformat(): {
                    "steps": sched_template["steps"],
                    "topics": sched_template["topics"],
                    "step_cards": {"easy": [], "medium": [], "hard": []},
                    "spares": {"easy": [], "medium": [], "hard": []},
                }
            }
        }
        caplog.clear()
        with caplog.at_level(logging.ERROR):
            first = await gd_mod.get_or_freeze_daily_edition(
                async_db, today, now_utc=now, schedule=broken_sched, market_details=merged_details
            )
            second = await gd_mod.get_or_freeze_daily_edition(
                async_db,
                today,
                now_utc=now + timedelta(minutes=2),
                schedule=broken_sched,
                market_details=merged_details,
            )
        assert first.pack_json["cards"][0]["id"] == writer_frozen.pack_json["cards"][0]["id"]
        assert second.pack_json["cards"][0]["id"] == writer_frozen.pack_json["cards"][0]["id"]
        err_logs = [
            rec
            for rec in caplog.records
            if rec.levelno >= logging.ERROR
            and "GuessEditionUnavailableError" in rec.getMessage()
            and today.isoformat() in rec.getMessage()
        ]
        assert len(err_logs) == 1
    finally:
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_schedule_override_refusal_cooldown_avoids_repeat_count_and_log_676(
    caplog,
):
    """Reads after a GuessGroupEntry refusal skip lock/count/error log for 10 minutes."""
    from app.models.models import GuessGroupEntry
    from tests.test_guess_daily_auto_bank_14358 import _build_full_bank_details

    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    GuessGroupEntry.__table__.create(engine)
    db_sess = sessionmaker(bind=engine)()
    count_queries = 0

    class _CountingAsyncSession(_SyncAsyncSession):
        async def scalar(self, statement):
            nonlocal count_queries
            if "guess_group_entries" in str(statement):
                count_queries += 1
            return await super().scalar(statement)

    async_db = _CountingAsyncSession(db_sess)
    try:
        now = datetime.now(timezone.utc).replace(hour=18, minute=0, second=0, microsecond=0)
        today = gd_mod.today_pt(now)
        sched = gd_mod.load_daily_schedule()
        sched_template = sched["days"][sorted(sched["days"])[0]]
        merged_details = {
            **_market_details_for_sample(now),
            **_build_full_bank_details(sched, stamp=(now - timedelta(hours=1)).isoformat()),
        }
        cards = [
            {**card, "id": f"w{idx}"}
            for idx, card in enumerate(_sample_written_cards(), start=1)
        ]
        draft_entry = {
            "steps": sched_template["steps"],
            "topics": sched_template["topics"],
            "step_cards": {"easy": cards[:5], "medium": cards[5:10], "hard": cards[10:15]},
            "spares": {"easy": [], "medium": [], "hard": []},
        }
        await gd_mod.stage_written_daily_draft(
            async_db, today, draft_entry, written_at=now - timedelta(hours=12)
        )
        frozen = await gd_mod.get_or_freeze_daily_edition(
            async_db,
            today,
            now_utc=now - timedelta(hours=1),
            schedule={"days": {}},
            market_details=merged_details,
        )
        db_sess.add(
            GuessGroupEntry(
                day_pt=today,
                group_code="ALPHA676",
                nickname="PlayerTwo",
                nickname_lower="playertwo",
                answers=[],
                step_times=[1, 1, 1],
            )
        )
        db_sess.commit()

        today_sched = {"days": {today.isoformat(): sched_template}}
        caplog.clear()
        with caplog.at_level(logging.ERROR):
            r1 = await gd_mod.get_or_freeze_daily_edition(
                async_db, today, now_utc=now, schedule=today_sched, market_details=merged_details
            )
            r2 = await gd_mod.get_or_freeze_daily_edition(
                async_db,
                today,
                now_utc=now + timedelta(minutes=2),
                schedule=today_sched,
                market_details=merged_details,
            )
            r3 = await gd_mod.get_or_freeze_daily_edition(
                async_db,
                today,
                now_utc=now + timedelta(minutes=5),
                schedule=today_sched,
                market_details=merged_details,
            )
        assert r1.edition_code == frozen.edition_code
        assert r2.edition_code == frozen.edition_code
        assert r3.edition_code == frozen.edition_code
        assert count_queries == 1
        err_logs = [
            rec
            for rec in caplog.records
            if rec.levelno >= logging.ERROR and "GuessGroupEntry" in rec.getMessage()
        ]
        assert len(err_logs) == 1

        # After 10 minutes the refusal retries once.
        with caplog.at_level(logging.ERROR):
            await gd_mod.get_or_freeze_daily_edition(
                async_db,
                today,
                now_utc=now + timedelta(minutes=11),
                schedule=today_sched,
                market_details=merged_details,
            )
        assert count_queries == 2
        assert (
            len(
                [
                    rec
                    for rec in caplog.records
                    if rec.levelno >= logging.ERROR and "GuessGroupEntry" in rec.getMessage()
                ]
            )
            == 2
        )
    finally:
        db_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_writer_frozen_read_without_scheduled_day_opens_schedule_file_at_most_once_676(
    tmp_path,
    monkeypatch,
):
    """Repeated reads of a writer-frozen edition open the schedule file at most once per mtime."""
    engine = create_engine("sqlite:///:memory:")
    GuessDailyEdition.__table__.create(engine)
    db_sess = sessionmaker(bind=engine)()
    async_db = _SyncAsyncSession(db_sess)
    try:
        now = datetime.now(timezone.utc).replace(hour=18, minute=0, second=0, microsecond=0)
        today = gd_mod.today_pt(now)
        sched = gd_mod.load_daily_schedule()
        sched_template = sched["days"][sorted(sched["days"])[0]]
        sched_path = tmp_path / "daily_schedule.json"
        sched_path.write_text(json.dumps({"version": 1, "days": {}}), encoding="utf-8")

        cards = [
            {**card, "id": f"w{idx}"}
            for idx, card in enumerate(_sample_written_cards(), start=1)
        ]
        draft_entry = {
            "steps": sched_template["steps"],
            "topics": sched_template["topics"],
            "step_cards": {"easy": cards[:5], "medium": cards[5:10], "hard": cards[10:15]},
            "spares": {"easy": [], "medium": [], "hard": []},
        }
        await gd_mod.stage_written_daily_draft(
            async_db, today, draft_entry, written_at=now - timedelta(hours=12)
        )
        details = _market_details_for_sample(now)
        await gd_mod.get_or_freeze_daily_edition(
            async_db,
            today,
            now_utc=now - timedelta(hours=1),
            schedule={"days": {}},
            market_details=details,
        )

        gd_mod._SCHEDULE_CACHE.clear()
        monkeypatch.setattr(gd_mod, "SCHEDULE_PATH", sched_path)
        open_calls = 0
        orig_open = Path.open

        def _counting_open(self, *args, **kwargs):
            nonlocal open_calls
            if self == sched_path:
                open_calls += 1
            return orig_open(self, *args, **kwargs)

        monkeypatch.setattr(Path, "open", _counting_open)
        for offset in (0, 1, 2):
            res = await gd_mod.get_or_freeze_daily_edition(
                async_db,
                today,
                now_utc=now + timedelta(minutes=offset),
                market_details=details,
            )
            assert res.pack_json["cards"][0]["id"] == "w1"
        assert open_calls == 1
    finally:
        gd_mod._SCHEDULE_CACHE.clear()
        db_sess.close()
        engine.dispose()
