"""#14356 — Championship Path lists every ordered stage toward the title."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.routes import teams as teams_mod

_NOW = datetime(2026, 6, 15, 17, 0, tzinfo=timezone.utc)


def _row(tier, name, prob, *, source="kalshi", ext="MKT", mid=1, gid=None, category="soccer"):
    outcome = SimpleNamespace(
        id=mid * 10 + 1,
        current_probability=prob,
        rank=1,
        probability_change_24h=None,
        is_winner=False,
        last_updated=None,
    )
    market = SimpleNamespace(
        id=mid,
        market_tier=tier,
        name=name,
        canonical_market_key=None,
        group_id=gid,
        source=source,
        external_id=ext,
        llm_sport_category=category,
        market_metadata=None,
    )
    return outcome, market


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _DB:
    def __init__(self, rows):
        self._rows = rows

    async def execute(self, _query):
        return _Result(self._rows)


async def _path(rows, *, league=None, sport_key="soccer_usa_mls"):
    return await teams_mod._get_championship_path(
        999001, _DB(rows), league_slug=league, now=_NOW, team_sport_key=sport_key
    )


@pytest.mark.asyncio
async def test_conference_and_championship_return_two_rows_in_order():
    rows = [
        _row(1, "Harbor League Cup 2026 Winner", 0.04, mid=101, ext="MLS-CUP"),
        _row(1, "MLS: 2026 Eastern Conference Champion", 0.2375, mid=102, ext="MLS-EAST"),
    ]
    path = await _path(rows)
    assert [step["label"] for step in path] == ["Championship", "Conference"]
    assert path[0]["probability"] == pytest.approx(0.04)
    assert path[1]["probability"] == pytest.approx(0.2375)


@pytest.mark.asyncio
async def test_championship_alone_returns_one_row():
    rows = [_row(1, "Harbor League Cup 2026 Winner", 0.085, mid=103)]
    path = await _path(rows)
    assert [step["label"] for step in path] == ["Championship"]
    assert path[0]["probability"] == pytest.approx(0.085)


@pytest.mark.asyncio
async def test_runner_up_market_adds_no_row():
    rows = [
        _row(1, "MLS: 2026 Runner-Up", 0.149, mid=104),
        _row(2, "MLS: 2026 Runner Up", 0.149, mid=105),
        _row(5, "Harbor City FC Runner-Up", 0.149, mid=106),
        _row(1, "Harbor League Cup 2026 Winner", 0.085, mid=107),
    ]
    path = await _path(rows)
    assert [step["label"] for step in path] == ["Championship"]


@pytest.mark.asyncio
async def test_two_boards_for_one_stage_blend_into_one_row():
    rows = [
        _row(2, "MLS: 2026 Eastern Conference Champion", 0.2375, source="polymarket", mid=201),
        _row(1, "MLS Eastern Conference Champion", 0.215, source="kalshi", mid=202),
    ]
    path = await _path(rows)
    assert len(path) == 1
    assert path[0]["label"] == "Conference"
    assert path[0]["probability"] == pytest.approx((0.2375 + 0.215) / 2, abs=1e-4)
    assert path[0]["market_ids"] == [201, 202]


@pytest.mark.asyncio
async def test_playoffs_conference_and_championship_order():
    rows = [
        _row(1, "Harbor League Cup 2026 Winner", 0.08, mid=301),
        _row(2, "MLS: 2026 Eastern Conference Champion", 0.22, mid=302),
        _row(5, "MLS: Team to Make the Playoffs", 0.68, mid=303),
    ]
    path = await _path(rows)
    assert [step["label"] for step in path] == ["Championship", "Conference", "Playoffs"]
    assert [round(step["probability"], 2) for step in path] == [0.08, 0.22, 0.68]


@pytest.mark.asyncio
async def test_four_stages_put_championship_first_ahead_of_conference_division_and_playoffs():
    rows = [
        _row(5, "MLS: Team to Make the Playoffs", 0.72, mid=401),
        _row(4, "Eastern Division Winner", 0.35, mid=402),
        _row(2, "MLS: 2026 Eastern Conference Champion", 0.21, mid=403),
        _row(1, "Harbor League Cup 2026 Winner", 0.09, mid=404),
    ]
    path = await _path(rows)
    assert [step["label"] for step in path] == [
        "Championship",
        "Conference",
        "Division",
        "Playoffs",
    ]
    assert path[0]["label"] == "Championship"
    assert [round(step["probability"], 2) for step in path] == [0.09, 0.21, 0.35, 0.72]
