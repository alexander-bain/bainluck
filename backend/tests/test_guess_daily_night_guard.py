"""Tests for night-before Daily live-market precheck and alarming (c7737226608 item 3)."""

from __future__ import annotations

import copy
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.tasks import guess_daily as guess_tasks
from app.utils import guess_daily_precheck as precheck_mod
from app.utils.task_verdict import COMPLETE, ENFORCED_TASKS, FAILED, verdict_for
from tests.test_guess_daily_auto_bank_14358 import _build_full_bank_details


def _fake_db(existing=None) -> MagicMock:
    db = MagicMock()
    db.scalar = AsyncMock(return_value=existing)
    db.scalars = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    return db


@pytest.mark.asyncio
async def test_precheck_tomorrow_green_resolves_without_mutating_db(monkeypatch):
    sched = precheck_mod.load_daily_schedule()
    target_day = max(date.fromisoformat(dk) for dk in sched["days"])
    now = datetime(target_day.year, target_day.month, target_day.day, 3, 25, tzinfo=timezone.utc)
    # Schedule day is target_day; simulate night-before check at target_day - 1d 03:25 UTC (7:25 PM PT).
    night_before = now - timedelta(days=1)
    details = _build_full_bank_details(
        sched, stamp=(night_before - timedelta(hours=1)).isoformat()
    )

    reconcile_calls: list[dict] = []
    monkeypatch.setattr(
        "app.tasks.sentinel_filing.reconcile_issue",
        lambda **kwargs: reconcile_calls.append(kwargs) or {"action": "green_no_issue"},
    )

    res = await precheck_mod.precheck_tomorrow_daily_pack(
        _fake_db(None),
        target_day=target_day,
        now_utc=night_before,
        schedule=sched,
        market_details=details,
        file_issues=True,
    )

    assert res["terminal"] == "complete"
    assert res["status"] == "green"
    assert res["red"] is False
    assert res["source"] == "schedule"
    assert len(reconcile_calls) == 1
    assert reconcile_calls[0]["red"] is False
    assert verdict_for("precheck_tomorrow_guess_daily", res).verdict == COMPLETE


@pytest.mark.asyncio
async def test_precheck_tomorrow_short_medium_step_alarms_with_slot_ids_only(
    monkeypatch, caplog
):
    sched = copy.deepcopy(precheck_mod.load_daily_schedule())
    target_day = max(date.fromisoformat(dk) for dk in sched["days"])
    day_key = target_day.isoformat()
    night_before = datetime(
        target_day.year, target_day.month, target_day.day, 3, 25, tzinfo=timezone.utc
    ) - timedelta(days=1)

    sentinel_secret = "Secret Fictional Card Copy Never On GitHub"
    for tmpl in sched["days"][day_key]["step_cards"]["medium"]:
        tmpl["context"] = f"{sentinel_secret} context"

    sched["days"][day_key]["spares"]["medium"] = []
    details = _build_full_bank_details(
        sched, stamp=(night_before - timedelta(hours=1)).isoformat()
    )
    dead_mid = 999_777_666
    details[dead_mid] = {"id": dead_mid, "status": "closed", "outcomes": []}
    for idx in (1, 3):
        card = sched["days"][day_key]["step_cards"]["medium"][idx]
        if isinstance(card.get("source"), dict):
            card["source"]["market_id"] = dead_mid
        elif "market_id" in card:
            card["market_id"] = dead_mid

    reconcile_calls: list[dict] = []
    monkeypatch.setattr(
        "app.tasks.sentinel_filing.reconcile_issue",
        lambda **kwargs: reconcile_calls.append(kwargs) or {"action": "filed", "issue": 99999},
    )

    with caplog.at_level("ERROR", logger="app.utils.guess_daily_precheck"):
        res = await precheck_mod.precheck_tomorrow_daily_pack(
            _fake_db(None),
            target_day=target_day,
            now_utc=night_before,
            schedule=sched,
            market_details=details,
            file_issues=True,
        )

    assert res["terminal"] == "failed"
    assert res["status"] == "red"
    assert res["red"] is True
    assert res["short_steps"] == ["medium"]
    assert res["step_counts"]["medium"]["total_playable"] == 3
    assert res["step_counts"]["medium"]["short_by"] == 2
    assert verdict_for("precheck_tomorrow_guess_daily", res).verdict == FAILED

    assert len(reconcile_calls) == 1
    filed = reconcile_calls[0]
    assert filed["red"] is True
    assert "priority:p0" in filed["labels"]
    assert "alert-intake" in filed["labels"]
    assert "medium" in filed["title"]
    assert sentinel_secret not in filed["title"]
    assert sentinel_secret not in filed["body"]
    assert sentinel_secret not in filed["red_comment"]
    assert f"`{precheck_mod._PRECHECK_MARKER}:{precheck_mod._precheck_fingerprint(target_day)}`" in filed["body"]
    assert any("Night-before Daily precheck RED" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_run_precheck_tomorrow_targets_tomorrow_pt(monkeypatch):
    # 2026-12-15 03:25 UTC = 2026-12-14 19:25 PT -> checks 2026-12-15 PT.
    now = datetime(2026, 12, 15, 3, 25, tzinfo=timezone.utc)
    seen: dict[str, date] = {}

    async def _fake_precheck(db, *, target_day=None, now_utc=None, file_issues=True):
        seen["target_day"] = target_day
        return {"terminal": "complete", "status": "green", "day_pt": target_day.isoformat()}

    fake_cm = MagicMock()
    fake_cm.__aenter__ = AsyncMock(return_value=_fake_db(None))
    fake_cm.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: fake_cm)
    monkeypatch.setattr(precheck_mod, "precheck_tomorrow_daily_pack", _fake_precheck)

    res = await guess_tasks.run_precheck_tomorrow_guess_daily(now_utc=now, file_issues=False)
    assert seen["target_day"] == date(2026, 12, 15)
    assert res["day_pt"] == "2026-12-15"


def test_precheck_tomorrow_celery_beat_and_verdict_wiring():
    from app.tasks import celery_app

    assert "precheck_tomorrow_guess_daily" in ENFORCED_TASKS
    entry = celery_app.conf.beat_schedule["precheck-tomorrow-guess-daily"]
    assert entry["task"] == "app.tasks.precheck_tomorrow_guess_daily"
    assert entry["options"]["queue"] == "background"
    assert entry["schedule"].hour == {3, 5}
    assert entry["schedule"].minute == {25}
