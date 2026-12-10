from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.routes import guess


@pytest.mark.asyncio
async def test_undated_game_finishing_its_read_after_midnight_opens_the_new_day(
    monkeypatch,
):
    first = date(2026, 2, 12)
    second = date(2026, 2, 13)
    clock_day = first

    async def load(_db, day):
        nonlocal clock_day
        edition_day = day or clock_day
        clock_day = second
        return SimpleNamespace(
            day_pt=edition_day,
            edition_code="fixture",
            pack_json={"cards": []},
            source_snapshot={},
            frozen_at=datetime(2026, 2, 12, tzinfo=timezone.utc),
        )

    monkeypatch.setattr(guess, "get_or_freeze_daily_edition", load)
    monkeypatch.setattr(guess, "today_pt", lambda: clock_day)
    monkeypatch.setattr(guess, "_get_async_rl_redis", lambda: None)
    monkeypatch.setattr(
        guess, "get_cached_bet_check_yes_pct", AsyncMock(return_value=None)
    )
    current = await guess.get_today_guess_pack(day=None, db=None)
    archived = await guess.get_today_guess_pack(day=first, db=None)
    assert (current["day"], current["is_today"]) == (second.isoformat(), True)
    assert (archived["day"], archived["is_today"]) == (first.isoformat(), False)
