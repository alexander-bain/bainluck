"""The July 22 Marlins–Astros props belong to ESPN game 401816209."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from scripts import plan_2288_polymarket_mlb_props as repair

FIRST_PITCH = datetime(2026, 7, 22, 0, 10, tzinfo=timezone.utc)
OLD_LINK = 15175879
CORRECT_LINK = 15290377
CONDITION_ID = "0x289eadb4d82887246af9e42b0be2b51c469c89dd386b038f8660469c9a3f00a1"
PROPS = {
    "id": "727929",
    "slug": "mlb-mia-hou-2026-07-21-player-props",
    "startTime": "2026-07-22T00:10:00Z",
    "markets": [
        {"conditionId": CONDITION_ID, "gameStartTime": "2026-07-22 00:10:00+00"}
    ],
}
BASE = {
    "id": "706500",
    "slug": "mlb-mia-hou-2026-07-21",
    "title": "Marlins vs. Astros",
    "gameId": 10078803,
    "startTime": "2026-07-22T00:10:00Z",
}


@pytest.fixture(autouse=True)
def freeze_fixture_clock(monkeypatch):
    now = (FIRST_PITCH + timedelta(days=2)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.replace(tzinfo=None) if tz is None else now.astimezone(tz)

    monkeypatch.setattr(repair, "datetime", FrozenDateTime)


def _game(**changes):
    return SimpleNamespace(
        **{
            "espn_id": "401816209",
            "date": FIRST_PITCH,
            "time_valid": True,
            "status": "post",
            "status_detail": "Final",
            "stopped_without_result": False,
            "home_team": SimpleNamespace(
                display_name="Houston Astros", name="Astros", nickname=None
            ),
            "away_team": SimpleNamespace(
                display_name="Miami Marlins", name="Marlins", nickname=None
            ),
            **changes,
        }
    )


def _result(row=None, *, rows=()):
    return SimpleNamespace(one_or_none=lambda: row, all=lambda: list(rows))


@pytest.fixture
def clients():
    pm = SimpleNamespace(
        get_event_by_id=AsyncMock(return_value=deepcopy(PROPS)),
        gamma_client=SimpleNamespace(
            get=AsyncMock(return_value=Mock(json=Mock(return_value=deepcopy(BASE))))
        ),
    )
    espn = SimpleNamespace(
        get_scoreboard=AsyncMock(
            return_value=[
                _game(espn_id="401816210", date=FIRST_PITCH + timedelta(days=1)),
                _game(),
            ]
        )
    )
    return pm, espn


def _db(*, target=CORRECT_LINK, current_start=FIRST_PITCH + timedelta(days=1), rows=()):
    return SimpleNamespace(
        execute=AsyncMock(
            side_effect=[
                _result(
                    SimpleNamespace(
                        id=56675315,
                        external_id="727929",
                        group_id="polymarket:727929",
                        event_id=OLD_LINK,
                        commence_time=current_start,
                    )
                ),
                _result(
                    SimpleNamespace(
                        id=target, commence_time=FIRST_PITCH, status="completed"
                    )
                ),
                _result(rows=rows),
            ]
        )
    )


@pytest.mark.asyncio
async def test_plan_dereferences_espn_id_and_moves_only_legs_on_the_wrong_game(clients):
    pm, espn = clients
    db = _db(
        rows=[
            SimpleNamespace(id=501, event_id=CORRECT_LINK),
            SimpleNamespace(id=502, event_id=OLD_LINK),
        ]
    )
    plan = await repair.plan_link(db, 56675315, pm, espn)

    pm.get_event_by_id.assert_awaited_once_with("727929")
    pm.gamma_client.get.assert_awaited_once_with(
        "/events/slug/mlb-mia-hou-2026-07-21", headers={}
    )
    espn.get_scoreboard.assert_awaited_once_with("baseball_mlb", date="20260721")
    assert plan["polymarket_game_id"] == "10078803"
    assert plan["espn_game_id"] == "401816209"
    assert plan["moves"] == [
        {"market_id": mid, "from_event_id": OLD_LINK, "to_event_id": CORRECT_LINK}
        for mid in [56675315, 502]
    ]
    _, lookup, siblings = [call.args[0] for call in db.execute.await_args_list]
    assert "401816209" in lookup.compile().params.values()
    assert "events.espn_id =" in str(lookup)
    assert "polymarket:727929" in siblings.compile().params.values()
    assert any(
        isinstance(v, list) and CONDITION_ID in v
        for v in siblings.compile().params.values()
    )
    assert all(call.args[0].is_select for call in db.execute.await_args_list)


@pytest.mark.asyncio
async def test_a_correct_start_needs_no_espn_or_leg_lookup(clients):
    pm, espn = clients
    db = _db(current_start=FIRST_PITCH)
    plan = await repair.plan_link(db, 56675315, pm, espn)
    assert plan["moves"] == []
    db.execute.assert_awaited_once()
    espn.get_scoreboard.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_third_game_link_has_no_verified_plan(clients):
    pm, espn = clients
    with pytest.raises(repair.Unverified, match="third game"):
        await repair.plan_link(
            _db(rows=[SimpleNamespace(id=502, event_id=42)]), 56675315, pm, espn
        )


def test_a_parent_or_a_contract_for_another_game_refuses():
    wrong_parent = {**PROPS, "id": "748021"}
    with pytest.raises(repair.Unverified, match="requested MLB Player Props"):
        repair.venue_fixture("727929", wrong_parent, BASE)
    wrong_child = deepcopy(PROPS)
    wrong_child["markets"][0]["gameStartTime"] = "2026-07-23T00:10:00Z"
    with pytest.raises(repair.Unverified, match="player contracts"):
        repair.venue_fixture("727929", wrong_child, BASE)


def test_a_tied_or_postponed_espn_fixture_cannot_move_the_board():
    venue = repair.venue_fixture("727929", PROPS, BASE)
    with pytest.raises(repair.Unverified, match="one game"):
        repair.espn_fixture(venue, [_game(), _game(espn_id="401816815")])
    with pytest.raises(repair.Unverified, match="no final result"):
        repair.espn_fixture(
            venue, [_game(status_detail="Postponed", stopped_without_result=True)]
        )
