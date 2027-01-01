"""#14880: retire resolved-anchor for-scale roundups by rule and deduplicate sentinel refusal logs."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.utils import roundup_containers as rc_mod
from app.utils import yardstick_pair as yp_mod
from app.utils.roundup_containers import (
    evaluate_roundup_producer,
    reset_roundup_cache_for_tests,
)
from app.utils.yardstick_pair import (
    build_yardstick_pair_producer,
)
from tests.finished_cards import (
    FOR_SCALE_SNOW_IN_BUFFALO_DEFINITION,
    FOR_SCALE_SNOW_IN_BUFFALO_PRODUCER,
    FOR_SCALE_SNOW_IN_DC_PRODUCER,
    FOR_SCALE_US_RECESSION_2026_DEFINITION,
    FOR_SCALE_US_RECESSION_2026_PRODUCER,
)

NOW_DEC_5 = datetime(2026, 12, 5, 17, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    """Pin process clock for calendar-safe yardstick tests (#12252/#14091)."""

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW_DEC_5 if tz is not None else NOW_DEC_5.replace(tzinfo=None)

    monkeypatch.setattr(rc_mod.time, "time", lambda: NOW_DEC_5.timestamp())
    monkeypatch.setattr(yp_mod, "datetime", _FrozenDateTime)


def _open_market(
    market_id: int,
    name: str,
    prob: float,
    *,
    category: str,
    status: str = "open",
    now: datetime = NOW_DEC_5,
) -> dict[str, Any]:
    obs = (now - timedelta(hours=1)).isoformat()
    res_dt = (now + timedelta(days=30)).isoformat()
    return {
        "id": market_id,
        "name": name,
        "category": category,
        "llm_sport_category": category,
        "status": status,
        "source": "polymarket",
        "market_type": "yes_no",
        "resolution_date": res_dt,
        "observed_at": obs,
        "prices_updated_at": obs,
        "updated_at": obs,
        "outcomes": [
            {"id": market_id * 10 + 1, "name": "Yes", "probability": prob, "observed_at": obs},
            {"id": market_id * 10 + 2, "name": "No", "probability": round(1.0 - prob, 4), "observed_at": obs},
        ],
    }


@pytest.mark.asyncio
async def test_past_deadline_for_scale_roundups_retire_with_zero_warnings_and_queries(caplog):
    """Buffalo (Nov 15) and DC (Nov 30) retire automatically on valid_until after their deadline."""
    reset_roundup_cache_for_tests()
    assert FOR_SCALE_SNOW_IN_BUFFALO_PRODUCER.valid_until is not None
    assert FOR_SCALE_SNOW_IN_DC_PRODUCER.valid_until is not None

    with caplog.at_level(logging.WARNING, logger="app.utils.roundup_containers"):
        for producer in (FOR_SCALE_SNOW_IN_BUFFALO_PRODUCER, FOR_SCALE_SNOW_IN_DC_PRODUCER):
            meta: dict[str, Any] = {}
            fi, cp = await evaluate_roundup_producer(
                producer,
                None,
                now=NOW_DEC_5,
                outcome_meta=meta,
            )
            assert fi is None and cp is None
            assert meta["reason"] == "outside_window"

    warnings = [r for r in caplog.records if "flow_sentinel matching_defect" in r.message]
    assert warnings == []


@pytest.mark.asyncio
async def test_early_resolved_anchor_retires_after_first_refusal_on_live_session(
    monkeypatch, caplog
):
    """If an anchor resolves before its deadline, the settled-anchor refusal retires repeat DB passes."""
    from sqlalchemy.ext.asyncio import AsyncSession

    reset_roundup_cache_for_tests()
    calls = 0

    class _FakeAsyncSession(AsyncSession):
        def __init__(self):
            pass

    def _loader(_db, _ids):
        nonlocal calls
        calls += 1
        anchor = _open_market(
            60087427,
            "Will it snow in Buffalo, NY by Dec 31?",
            0.40,
            category="weather",
            status="resolved",
        )
        cand = _open_market(8422080, "Pete Hegseth out?", 0.40, category="politics")
        return {60087427: anchor, 8422080: cand}, {}

    defn = {
        **FOR_SCALE_SNOW_IN_BUFFALO_DEFINITION,
        "slug": "for-scale-early-resolved-test",
        "rule": {
            **FOR_SCALE_SNOW_IN_BUFFALO_DEFINITION["rule"],
            "anchor": {
                **FOR_SCALE_SNOW_IN_BUFFALO_DEFINITION["rule"]["anchor"],
                "deadline": "2026-12-31",
            },
        },
    }
    producer = build_yardstick_pair_producer(defn, load_markets=_loader, now=NOW_DEC_5)
    monkeypatch.setattr(rc_mod, "ROUNDUP_PRODUCERS", {producer.slug: producer})

    fake_db = _FakeAsyncSession()
    with caplog.at_level(logging.WARNING, logger="app.utils.roundup_containers"):
        fi1, cp1 = await evaluate_roundup_producer(producer, fake_db, now=NOW_DEC_5)
        fi2, cp2 = await evaluate_roundup_producer(producer, fake_db, now=NOW_DEC_5)
        fi3, cp3 = await evaluate_roundup_producer(producer, fake_db, now=NOW_DEC_5)

    assert (fi1, cp1) == (None, None)
    assert (fi2, cp2) == (None, None)
    assert (fi3, cp3) == (None, None)
    assert calls == 1
    warns = [r for r in caplog.records if "flow_sentinel matching_defect" in r.message]
    assert len(warns) == 1


@pytest.mark.asyncio
async def test_live_anchor_roundup_stays_live_and_dedups_transient_band_refusal(
    monkeypatch, caplog
):
    """A live anchor with no qualifying target is NOT retired, warns once, and recovers when in band."""
    from sqlalchemy.ext.asyncio import AsyncSession

    reset_roundup_cache_for_tests()
    assert FOR_SCALE_US_RECESSION_2026_PRODUCER.valid_until is not None
    assert NOW_DEC_5.timestamp() < FOR_SCALE_US_RECESSION_2026_PRODUCER.valid_until

    state = {"cand_prob": 0.80, "calls": 0}

    class _FakeAsyncSession(AsyncSession):
        def __init__(self):
            pass

    def _loader(_db, _ids):
        state["calls"] += 1
        anchor = _open_market(113012, "US recession by end of 2026?", 0.25, category="economy")
        cand = _open_market(
            113200,
            "Will the Iranian regime fall before 2027?",
            state["cand_prob"],
            category="geopolitics",
        )
        return {113012: anchor, 113200: cand}, {}

    producer = build_yardstick_pair_producer(
        FOR_SCALE_US_RECESSION_2026_DEFINITION,
        load_markets=_loader,
        now=NOW_DEC_5,
    )
    fake_db = _FakeAsyncSession()

    with caplog.at_level(logging.WARNING, logger="app.utils.roundup_containers"):
        fi1, cp1 = await evaluate_roundup_producer(producer, fake_db, now=NOW_DEC_5)
        fi2, cp2 = await evaluate_roundup_producer(producer, fake_db, now=NOW_DEC_5)

    assert (fi1, cp1) == (None, None)
    assert (fi2, cp2) == (None, None)
    # Not retired: re-evaluated on every pass when anchor is still live.
    assert state["calls"] == 2
    # Refusal warning logged ONCE, not repeated on every pass.
    warns = [r for r in caplog.records if "flow_sentinel matching_defect" in r.message]
    assert len(warns) == 1

    # Once a candidate moves back into band, the live roundup publishes again!
    state["cand_prob"] = 0.26
    fi3, cp3 = await evaluate_roundup_producer(producer, fake_db, now=NOW_DEC_5)
    assert fi3 is not None and cp3 is not None
    assert cp3["slug"] == "for-scale-us-recession-2026"
