"""Tests for night-before Daily live-market precheck and alarming (c7737226608 item 3)."""

from __future__ import annotations

import copy
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.tasks import guess_daily as guess_tasks
from app.utils import guess_daily as guess_daily_mod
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
@pytest.mark.parametrize(
    "now",
    [
        datetime(2025, 11, 15, 8, 0, tzinfo=timezone.utc),  # midnight PST
        datetime(2025, 11, 15, 8, 57),  # naive UTC, 12:57 AM PST
        datetime(2025, 7, 15, 7, 0, tzinfo=timezone.utc),  # midnight PDT
        datetime(2025, 11, 16, 3, 24, 59, tzinfo=timezone.utc),
    ],
)
async def test_late_precheck_cannot_file_against_the_next_night(monkeypatch, now):
    session = MagicMock()
    monkeypatch.setattr(guess_tasks, "get_task_session", session)
    check = AsyncMock(return_value={})
    monkeypatch.setattr(precheck_mod, "precheck_tomorrow_daily_pack", check)

    result = await guess_tasks.run_precheck_tomorrow_guess_daily(now_utc=now)

    session.assert_not_called()
    check.assert_not_awaited()
    assert result["terminal"] == "skipped"
    assert result["reason"] == "precheck_before_window"
    assert verdict_for("precheck_tomorrow_guess_daily", result).blocks_success


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("now", "target_day"),
    [
        (datetime(2025, 11, 15, 3, 25, tzinfo=timezone.utc), None),
        (datetime(2025, 7, 15, 5, 25, tzinfo=timezone.utc), None),
        (datetime(2025, 11, 15, 7, 59, 59, tzinfo=timezone.utc), None),
        (datetime(2025, 7, 15, 6, 59, 59, tzinfo=timezone.utc), None),
        (datetime(2025, 11, 15, 8, 57, tzinfo=timezone.utc), date(2025, 11, 14)),
    ],
)
async def test_run_precheck_tomorrow_targets_tomorrow_pt(monkeypatch, now, target_day):
    seen: dict[str, date] = {}

    async def _fake_precheck(db, *, target_day=None, now_utc=None, file_issues=True):
        seen["target_day"] = target_day
        return {"terminal": "complete", "status": "green", "day_pt": target_day.isoformat()}

    fake_cm = MagicMock()
    fake_cm.__aenter__ = AsyncMock(return_value=_fake_db(None))
    fake_cm.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: fake_cm)
    monkeypatch.setattr(precheck_mod, "precheck_tomorrow_daily_pack", _fake_precheck)

    res = await guess_tasks.run_precheck_tomorrow_guess_daily(
        now_utc=now, target_day=target_day, file_issues=False
    )
    expected = target_day or now.date()
    assert seen["target_day"] == expected
    assert res["day_pt"] == expected.isoformat()


def test_precheck_tomorrow_celery_beat_and_verdict_wiring():
    from app.tasks import SCOUT_NIGHTLY_QUEUE, celery_app

    assert "precheck_tomorrow_guess_daily" in ENFORCED_TASKS
    entry = celery_app.conf.beat_schedule["precheck-tomorrow-guess-daily"]
    assert entry["task"] == "app.tasks.precheck_tomorrow_guess_daily"
    # On `background` both runs came hours late, after the day had started (#15273).
    assert entry["options"]["queue"] == SCOUT_NIGHTLY_QUEUE
    assert celery_app.conf.task_routes[entry["task"]] == {"queue": SCOUT_NIGHTLY_QUEUE}
    assert entry["schedule"].hour == {3, 5}
    assert entry["schedule"].minute == {25}


def test_precheck_never_overlaps_the_other_jobs_on_its_lane():
    from app.tasks import SCOUT_NIGHTLY_QUEUE, celery_app

    lane = [
        entry
        for entry in celery_app.conf.beat_schedule.values()
        if entry.get("options", {}).get("queue") == SCOUT_NIGHTLY_QUEUE
    ]
    assert len(lane) == 3

    slots = sorted(
        (hour * 60 + minute, celery_app.tasks[entry["task"]].time_limit / 60)
        for entry in lane
        for hour in entry["schedule"].hour
        for minute in entry["schedule"].minute
    )
    for (start, longest), (following, _) in zip(slots, slots[1:]):
        assert start + longest <= following


@pytest.mark.asyncio
async def test_precheck_redacts_outcome_names_from_refusals_body_and_comment(
    monkeypatch, caplog
):
    sched = copy.deepcopy(precheck_mod.load_daily_schedule())
    target_day = max(date.fromisoformat(dk) for dk in sched["days"])
    day_key = target_day.isoformat()
    # 9:25 PM PT on evening before target_day -> 05:25 UTC on target_day
    night_before = datetime(
        target_day.year, target_day.month, target_day.day, 5, 25, tzinfo=timezone.utc
    )
    details = _build_full_bank_details(
        sched, stamp=(night_before - timedelta(hours=1)).isoformat()
    )
    sched["days"][day_key]["spares"]["medium"] = []

    unique_word = "ZygoteQuasarOutcomeLabel"
    missing_mid = 999_888_001
    stale_no_id_mid = 999_888_002
    details[missing_mid] = {
        "id": missing_mid,
        "status": "open",
        "outcomes": [
            {
                "id": 777001,
                "name": "Different Outcome",
                "probability": 0.4,
                "last_updated": night_before.isoformat(),
            }
        ],
    }
    details[stale_no_id_mid] = {
        "id": stale_no_id_mid,
        "status": "open",
        "outcomes": [
            {
                "name": f"{unique_word} NoId",
                "probability": 0.4,
                "last_updated": (night_before - timedelta(hours=60)).isoformat(),
            }
        ],
    }
    card1 = sched["days"][day_key]["step_cards"]["medium"][0]
    card1["kind"] = "side"
    card1["extras"] = ["A", "B"]
    card1["source"] = {"market_id": missing_mid, "outcome_name": f"{unique_word} Missing"}
    card1_id = str(card1["id"])

    card2 = sched["days"][day_key]["step_cards"]["medium"][1]
    card2["kind"] = "side"
    card2["extras"] = ["A", "B"]
    card2["source"] = {"market_id": stale_no_id_mid, "outcome_name": f"{unique_word} NoId"}
    card2_id = str(card2["id"])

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

    assert res["red"] is True
    assert res["refusals"][card1_id] == f"outcome_not_found:{missing_mid}:redacted"
    assert card2_id in res["refusals"]
    assert res["refusals"][card2_id].startswith(f"stale_last_updated:{stale_no_id_mid}:redacted:")
    filed = reconcile_calls[0]
    assert card1_id in filed["body"] and "outcome_not_found" in filed["body"]
    assert unique_word not in filed["body"]
    assert unique_word not in filed["red_comment"]
    assert unique_word not in filed["title"]
    assert all(unique_word not in rec.getMessage() for rec in caplog.records)


@pytest.mark.asyncio
async def test_precheck_evaluates_at_after_midnight_freeze_moment(monkeypatch):
    sched = copy.deepcopy(precheck_mod.load_daily_schedule())
    target_day = max(date.fromisoformat(dk) for dk in sched["days"])
    day_key = target_day.isoformat()
    # 9:25 PM PST = 05:25 UTC; midnight PT + 5m = 08:05 UTC (or +4/5 on DST; use ZoneInfo).
    night_before = (
        datetime(target_day.year, target_day.month, target_day.day, 0, 0, tzinfo=precheck_mod.PT_TZ)
        - timedelta(hours=2, minutes=35)
    ).astimezone(timezone.utc)
    sched["days"][day_key]["spares"]["medium"] = []

    reconcile_calls: list[dict] = []
    monkeypatch.setattr(
        "app.tasks.sentinel_filing.reconcile_issue",
        lambda **kwargs: reconcile_calls.append(kwargs) or {"action": "filed", "issue": 99999},
    )

    # Case 1: Leg aged 46 hours at 9:25 PM PT is ~48h40m at freeze -> fails stale_last_updated.
    details_aged = _build_full_bank_details(sched, stamp=night_before.isoformat())
    m1_card = sched["days"][day_key]["step_cards"]["medium"][0]
    m1_mid = int((m1_card.get("source") or m1_card["options"][0])["market_id"])
    m1_card_id = str(m1_card["id"])
    for o in details_aged[m1_mid]["outcomes"]:
        o["last_updated"] = (night_before - timedelta(hours=46)).isoformat()

    res_aged = await precheck_mod.precheck_tomorrow_daily_pack(
        _fake_db(None),
        target_day=target_day,
        now_utc=night_before,
        schedule=sched,
        market_details=details_aged,
        file_issues=True,
    )
    assert res_aged["red"] is True
    assert res_aged["refusals"][m1_card_id].startswith("stale_last_updated:")
    assert res_aged["step_counts"]["medium"]["total_playable"] == 4

    # Case 2: Market closing between 9:25 PM PT check and midnight freeze -> fails as closed.
    details_closing = _build_full_bank_details(sched, stamp=night_before.isoformat())
    details_closing[m1_mid]["resolution_date"] = (
        night_before + timedelta(hours=1, minutes=35)
    ).isoformat()
    res_closing = await precheck_mod.precheck_tomorrow_daily_pack(
        _fake_db(None),
        target_day=target_day,
        now_utc=night_before,
        schedule=sched,
        market_details=details_closing,
        file_issues=True,
    )
    assert res_closing["red"] is True
    assert res_closing["refusals"][m1_card_id].startswith("market_not_playable:")
    assert res_closing["step_counts"]["medium"]["total_playable"] == 4


@pytest.mark.asyncio
async def test_precheck_takes_short_step_from_builder_error_when_five_cards_fail_invariants(
    monkeypatch,
):
    sched = copy.deepcopy(precheck_mod.load_daily_schedule())
    target_day = max(date.fromisoformat(dk) for dk in sched["days"])
    day_key = target_day.isoformat()
    night_before = datetime(
        target_day.year, target_day.month, target_day.day, 5, 25, tzinfo=timezone.utc
    )
    details = _build_full_bank_details(
        sched, stamp=(night_before - timedelta(hours=1)).isoformat()
    )

    # 4 playable primaries + 1 playable spare in medium -> total_playable == 5, yet
    # duplicate market_id prevents picking 5 distinct markets in medium.
    sched["days"][day_key]["spares"]["medium"] = sched["days"][day_key]["spares"]["medium"][:1]
    closed_mid = 999_888_110
    dup_mid = 999_888_111
    details[closed_mid] = {"id": closed_mid, "status": "closed", "outcomes": []}
    details[dup_mid] = {
        "id": dup_mid,
        "status": "open",
        "outcomes": [
            {
                "id": 777111,
                "name": "Yes",
                "probability": 0.42,
                "last_updated": night_before.isoformat(),
            }
        ],
    }
    dead_slot = sched["days"][day_key]["step_cards"]["medium"][4]
    dead_slot["kind"] = "side"
    dead_slot["extras"] = ["A", "B"]
    dead_slot["source"] = {"market_id": closed_mid, "outcome_name": "Yes"}
    for slot in (
        sched["days"][day_key]["step_cards"]["medium"][3],
        sched["days"][day_key]["spares"]["medium"][0],
    ):
        slot["kind"] = "side"
        slot["extras"] = ["A", "B"]
        slot["source"] = {"market_id": dup_mid, "outcome_name": "Yes"}

    reconcile_calls: list[dict] = []
    monkeypatch.setattr(
        "app.tasks.sentinel_filing.reconcile_issue",
        lambda **kwargs: reconcile_calls.append(kwargs) or {"action": "filed", "issue": 99999},
    )

    res = await precheck_mod.precheck_tomorrow_daily_pack(
        _fake_db(None),
        target_day=target_day,
        now_utc=night_before,
        schedule=sched,
        market_details=details,
        file_issues=True,
    )
    assert res["red"] is True
    assert "step 'medium'" in res["error"]
    assert res["step_counts"]["medium"]["primaries_playable"] == 4
    assert res["step_counts"]["medium"]["spares_playable"] == 1
    assert res["step_counts"]["medium"]["total_playable"] == 5
    assert res["step_counts"]["medium"]["short_by"] == 0
    assert res["short_steps"] == ["medium"]
    filed = reconcile_calls[0]
    assert filed["title"].endswith("schedule short on medium")
    assert "pack invariants" not in filed["title"]
    assert "builder short" in filed["body"]
    assert "short=medium" in filed["red_comment"]


# ---------------------------------------------------------------------------
# #16579: the check tries the backup set the way midnight does. On Dec 23, 2026
# it said the stock set was "ALSO failing", with both kinds of easy card among
# the spares, while the game's own steps built all 15.
# ---------------------------------------------------------------------------

_LOPSIDED = "Easy step must have both <50 and >50 sides"


def _unwritten_day_with_low_easy_sides(*, spares_too: bool):
    """A day nobody wrote: every first easy side card is under 50, spares as told."""
    sched = precheck_mod.load_daily_schedule()
    day = max(date.fromisoformat(dk) for dk in sched["days"]) + timedelta(days=1)
    night_before = datetime(day.year, day.month, day.day, 5, 25, tzinfo=timezone.utc)
    details = _build_full_bank_details(
        sched, stamp=(night_before - timedelta(hours=1)).isoformat()
    )
    entry = precheck_mod.synthesize_daily_schedule_day(day, sched)
    buckets = ["step_cards", "spares"] if spares_too else ["step_cards"]
    low = {
        (int(card["source"]["market_id"]), str(card["source"]["outcome_name"]))
        for bucket in buckets
        for card in entry[bucket]["easy"]
        if card.get("kind") == "side"
    }
    for market_id, outcome_name in low:
        for outcome in details[market_id]["outcomes"]:
            if outcome["name"] == outcome_name:
                outcome["probability"] = 0.28
    return sched, day, night_before, details, entry


async def _night_check(monkeypatch, sched, day, night_before, details, existing=None):
    filed: list[dict] = []
    monkeypatch.setattr(
        "app.tasks.sentinel_filing.reconcile_issue",
        lambda **kwargs: filed.append(kwargs) or {"action": "filed", "issue": 99999},
    )
    res = await precheck_mod.precheck_tomorrow_daily_pack(
        _fake_db(existing),
        target_day=day,
        now_utc=night_before,
        schedule=sched,
        market_details=details,
        file_issues=True,
    )
    return res, filed[0]["body"]


@pytest.mark.asyncio
async def test_a_stock_set_midnight_can_repair_is_not_called_failing(monkeypatch):
    sched, day, night_before, details, entry = _unwritten_day_with_low_easy_sides(
        spares_too=False
    )
    freeze_at = precheck_mod._freeze_moment_utc(day)

    # The case itself: the first try breaks the rule, midnight's own repair serves 15.
    with pytest.raises(precheck_mod.GuessEditionUnavailableError, match=_LOPSIDED) as first:
        precheck_mod.build_daily_pack(day, entry, details, freeze_at)
    pack, _ = guess_daily_mod._repair_or_raise_auto_bank_pack(
        day, entry, details, freeze_at, first.value
    )
    assert len(pack["cards"]) == 15

    res, body = await _night_check(monkeypatch, sched, day, night_before, details)

    assert res["red"] is True and res["source"] == "none", "nobody wrote the day: still an alarm"
    assert res["fallback_ready"] is True
    assert res["fallback_error"] is None
    assert "currently builds 15/15" in body
    assert "ALSO failing" not in body


@pytest.mark.asyncio
async def test_a_stock_set_nothing_can_repair_is_still_called_failing(monkeypatch):
    sched, day, night_before, details, entry = _unwritten_day_with_low_easy_sides(
        spares_too=True
    )
    freeze_at = precheck_mod._freeze_moment_utc(day)
    with pytest.raises(precheck_mod.GuessEditionUnavailableError, match=_LOPSIDED) as first:
        precheck_mod.build_daily_pack(day, entry, details, freeze_at)
    with pytest.raises(precheck_mod.GuessEditionUnavailableError):
        guess_daily_mod._repair_or_raise_auto_bank_pack(
            day, entry, details, freeze_at, first.value
        )

    res, body = await _night_check(monkeypatch, sched, day, night_before, details)

    assert res["fallback_ready"] is False
    assert _LOPSIDED in res["fallback_error"]
    assert "ALSO failing" in body
    assert "currently builds 15/15" not in body
