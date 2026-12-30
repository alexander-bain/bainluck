"""Offline checks for absent Daily drafts and recorded writer failures."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.utils import guess_daily
from app.utils import guess_daily_precheck as precheck


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reason", "step", "expected_reason", "expected_step", "fallback_ready"),
    [
        (None, None, None, None, True),
        (
            "insufficient_valid_cards",
            "medium",
            "insufficient_valid_cards",
            "medium",
            True,
        ),
        (
            "provider_refused:private_detail",
            "private_detail",
            "provider_refused",
            None,
            False,
        ),
        ("private_detail", ["medium"], "unclassified", None, True),
    ],
)
async def test_missing_source_reports_only_staged_failure_codes(
    monkeypatch, caplog, reason, step, expected_reason, expected_step, fallback_ready
):
    # Fixed past clock at 7:25 PM Pacific on the evening before this edition.
    now = datetime(2024, 1, 3, 3, 25, tzinfo=UTC)
    day = now.date()
    db = SimpleNamespace(scalar=AsyncMock(return_value=None))
    if reason is not None:
        upsert = AsyncMock()
        monkeypatch.setattr(guess_daily, "_upsert_draft_row", upsert)
        await guess_daily.stage_written_daily_failure(
            db,
            day,
            reason=reason,
            written_at=now,
            writer_metrics={
                "assembly_failed_step": step,
                "stopped_reason": "private_detail",
            },
        )
        db.scalar.return_value = SimpleNamespace(
            pack_json=upsert.await_args.kwargs["draft_pack"]
        )

    filing = Mock(return_value={"action": "filed"})
    monkeypatch.setattr("app.tasks.sentinel_filing.reconcile_issue", filing)
    monkeypatch.setattr(
        precheck, "_recent_frozen_bank_fps", AsyncMock(return_value=set())
    )
    monkeypatch.setattr(
        precheck,
        "synthesize_daily_schedule_day",
        lambda *a, **k: {} if fallback_ready else None,
    )
    build_stock = AsyncMock(return_value=({}, []))
    monkeypatch.setattr(precheck, "_build_stock_pack", build_stock)
    monkeypatch.setattr(precheck, "day_rule_faults", Mock(return_value=[]))
    result = await precheck.precheck_tomorrow_daily_pack(
        db, target_day=day, now_utc=now, schedule={"days": {}}, market_details={}
    )

    assert result["red"] is True and result["source"] == "none"
    assert build_stock.await_count == int(fallback_ready)
    assert result["fallback_ready"] is fallback_ready
    assert result["fallback_error"] == (
        None if fallback_ready else "stock_bank_insufficient"
    )
    assert result["writer_failure_reason"] == expected_reason
    assert result["assembly_failed_step"] == expected_step
    assert result["short_steps"] == ["easy", "medium", "hard"]
    for counts in result["step_counts"].values():
        assert counts["total_playable"] == 0 and counts["short_by"] == 5
    filed = filing.call_args.kwargs
    assert "private_detail" not in repr((result, filed, caplog.text))
    for text in (result["error"], filed["body"], filed["red_comment"]):
        if expected_reason:
            assert expected_reason in text
        else:
            assert "writer failure" not in text
        if expected_step:
            assert "Assembly failed at the medium step" in text


def test_failure_codes_can_come_from_stopped_reason_without_trusting_free_text():
    failure = precheck._staged_writer_failure
    assert failure({"writer_metrics": {"stopped_reason": "cut off between cards"}}) == (
        "cut_off_between_cards",
        None,
    )
    assert failure({"writer_metrics": {"assembly_failed_step": "medium"}}) == (
        None,
        None,
    )
    assert failure({"writer_metrics": []}) == (None, None)
