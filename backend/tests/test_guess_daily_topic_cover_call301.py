"""Call 301: scheduled Daily sets from Dec 13 onward survive any single primary loss."""

from __future__ import annotations

import copy
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pytest

from app.utils.guess_daily import (
    GuessEditionUnavailableError,
    SCHEDULE_PATH,
    _schedule_market_ids,
    build_daily_pack,
    load_daily_schedule,
)
from tests.test_guess_daily_auto_bank_14358 import _build_full_bank_details


def _mark_template_markets_closed(
    market_details: dict[int, dict], template: dict
) -> dict[int, dict]:
    degraded = copy.deepcopy(market_details)
    for mid in _schedule_market_ids({"step_cards": {"s": [template]}}):
        detail = degraded[mid]
        detail["status"] = "closed"
        for outcome in detail.get("outcomes") or ():
            outcome["status"] = "closed"
    return degraded


def test_scheduled_days_from_dec13_survive_any_single_primary_loss(monkeypatch):
    frozen_ts = datetime(2026, 12, 13, 16, 0, tzinfo=timezone.utc).timestamp()
    monkeypatch.setattr(time, "time", lambda: frozen_ts)
    sched = load_daily_schedule(SCHEDULE_PATH)
    target_days = sorted(dk for dk in sched["days"] if dk >= "2026-12-13")
    assert target_days, "Expected scheduled days from 2026-12-13 onward"

    for day_key in target_days:
        day_pt = date.fromisoformat(day_key)
        frozen_at = datetime(day_pt.year, day_pt.month, day_pt.day, 16, 0, tzinfo=timezone.utc)
        base_details = _build_full_bank_details(
            sched, stamp=(frozen_at - timedelta(hours=1)).isoformat()
        )
        day_obj = sched["days"][day_key]
        topics = list(day_obj["topics"])
        assert len(topics) == 3

        full_pack, _ = build_daily_pack(day_pt, day_obj, base_details, frozen_at)
        assert len(full_pack["cards"]) == 15
        full_counts = Counter(c["topic"] for c in full_pack["cards"])
        assert all(full_counts[t] >= 3 for t in topics), (day_key, full_counts)

        for step_key in ("easy", "medium", "hard"):
            for tmpl in day_obj["step_cards"][step_key]:
                degraded = _mark_template_markets_closed(base_details, tmpl)
                pack, provenance = build_daily_pack(day_pt, day_obj, degraded, frozen_at)
                assert len(pack["cards"]) == 15, (day_key, step_key, tmpl["id"])
                topic_counts = Counter(c["topic"] for c in pack["cards"])
                for topic in topics:
                    assert topic_counts[topic] >= 3, (
                        day_key,
                        step_key,
                        tmpl["id"],
                        topic,
                        topic_counts,
                    )
                assert all(c["id"] != tmpl["id"] for c in pack["cards"]), (
                    day_key,
                    step_key,
                    tmpl["id"],
                )
                assert any(p.get("swapped_from_slot") == tmpl["id"] for p in provenance), (
                    day_key,
                    step_key,
                    tmpl["id"],
                )


def test_losing_three_card_topic_primary_without_topic_spare_is_refused():
    sched = load_daily_schedule(SCHEDULE_PATH)
    day_key = "2026-12-13"
    day_pt = date.fromisoformat(day_key)
    frozen_at = datetime(day_pt.year, day_pt.month, day_pt.day, 16, 0, tzinfo=timezone.utc)
    base_details = _build_full_bank_details(
        sched, stamp=(frozen_at - timedelta(hours=1)).isoformat()
    )

    stripped = copy.deepcopy(sched["days"][day_key])
    third_topic = stripped["topics"][2]
    for step_key in ("easy", "medium", "hard"):
        stripped["spares"][step_key] = [
            c for c in stripped["spares"][step_key] if c.get("topic") != third_topic
        ]
    target_primary = next(
        c for c in stripped["step_cards"]["easy"] if c.get("topic") == third_topic
    )
    degraded = _mark_template_markets_closed(base_details, target_primary)

    with pytest.raises(GuessEditionUnavailableError, match="below 3 cards"):
        build_daily_pack(day_pt, stripped, degraded, frozen_at)
