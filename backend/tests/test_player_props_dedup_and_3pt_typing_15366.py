"""Guard tests for #15366 Row 2: game-markets player_props dedup & 3-Pointers Made typing.

1. A binary O/U market that already carries its non-inverted Over row must not
   emit its inverted Under twin a second time in ``player_props[]`` (e.g.
   7 Polymarket NBA markets returning 7 rows, not 14).
2. ``3-Pointers Made`` O/U props type their ``player``, ``stat``, and ``line``
   instead of failing with ``typing_refusal="untyped_stat"``.
3. Under-only O/U markets (no Over sibling) still survive with ``_inverted=True``.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.routes.events import _game_markets_cache, get_game_markets


def _make_result(scalar=None, rows=None, all_rows=None):
    rows = rows or []
    result = MagicMock()
    result.scalar_one_or_none.return_value = scalar
    result.scalars.return_value.all.return_value = rows
    result.all.return_value = all_rows if all_rows is not None else []
    return result


def _make_event(*, event_id=15360441):
    event = MagicMock()
    event.id = event_id
    event.home_team_name = "Boston Celtics"
    event.away_team_name = "New York Knicks"
    event.status = "scheduled"
    event.sport_id = None
    event.sport = MagicMock()
    event.sport.key = "basketball_nba"
    event.commence_time = datetime.now(timezone.utc) + timedelta(hours=3)
    event.home_score = None
    event.away_score = None
    event.period = None
    event.game_clock = None
    event.box_score_data = None
    event.espn_id = None
    return event


def _make_market(*, market_id, name, event_id, source="polymarket"):
    market = MagicMock()
    market.id = market_id
    market.name = name
    market.external_id = f"0x{market_id:064x}"
    market.event_id = event_id
    market.category = "game_prop"
    market.status = "open"
    market.source = source
    market.sport_id = None
    market.llm_sport_category = "basketball"
    market.commence_time = datetime.now(timezone.utc) + timedelta(hours=3)
    market.group_id = None
    market.group_type = None
    return market


def _make_outcome(*, outcome_id, market_id, name, probability):
    outcome = MagicMock()
    outcome.id = outcome_id
    outcome.market_id = market_id
    outcome.name = name
    outcome.current_probability = probability
    outcome.opening_probability = None
    outcome.resolution_source = None
    outcome.is_winner = None
    return outcome


def _db_for(event, markets, outcomes):
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _make_result(scalar=event),
            _make_result(rows=[]),  # folded_event_ids
            _make_result(rows=markets),
            _make_result(all_rows=[]),  # polymarket parent groups
            _make_result(rows=[]),  # unlinked fallback
            _make_result(rows=outcomes),
            _make_result(all_rows=[]),  # load_latest_observed_at
        ]
    )
    return db


@pytest.fixture(autouse=True)
def clear_game_markets_cache():
    _game_markets_cache.clear()
    yield
    _game_markets_cache.clear()


@pytest.mark.asyncio
async def test_binary_ou_props_emit_one_row_per_market_and_type_three_pointers_made():
    """7 Polymarket NBA O/U markets (Over + Under each) -> 7 typed rows, zero Under twins."""
    event = _make_event()
    specs = [
        (75546868, "Derrick White: Points O/U 24.5", 0.085),
        (75546869, "Payton Pritchard: Points O/U 19.5", 0.095),
        (75552903, "Payton Pritchard: Points O/U 24.5", 0.085),
        (75552904, "Jayson Tatum: Assists O/U 11.5", 0.095),
        (75552905, "Jayson Tatum: 3-Pointers Made O/U 4.5", 0.095),
        (75552906, "Derrick White: 3-Pointers Made O/U 4.5", 0.085),
        (75552907, "Payton Pritchard: 3-Pointers Made O/U 3.5", 0.125),
    ]
    markets = []
    outcomes = []
    next_oid = 100
    for mid, title, over_prob in specs:
        markets.append(_make_market(market_id=mid, name=title, event_id=event.id))
        outcomes.append(
            _make_outcome(outcome_id=next_oid, market_id=mid, name="Under", probability=1.0 - over_prob)
        )
        outcomes.append(
            _make_outcome(outcome_id=next_oid + 1, market_id=mid, name="Over", probability=over_prob)
        )
        next_oid += 2

    response = await get_game_markets(event.id, _db_for(event, markets, outcomes))
    props = response["player_props"]

    assert len(props) == 7
    assert {p["market_name"] for p in props} == {title for _, title, _ in specs}
    assert all(p.get("_inverted") is False for p in props)
    assert all(p.get("outcome_name") == "Over" for p in props)
    assert all("typing_refusal" not in p for p in props)
    assert all(p.get("player") is not None and p.get("line") is not None for p in props)

    tatum_3pt = next(p for p in props if p["_market_id"] == 75552905)
    assert tatum_3pt["player"] == {"key": "jayson tatum", "name": "Jayson Tatum"}
    assert tatum_3pt["stat"] == {"key": "three_pointers_made", "label": "3-Pointers Made"}
    assert tatum_3pt["line"] == {"kind": "count_at_least", "value": 5, "label": "5+"}
    assert tatum_3pt["side"] == "over"
    assert tatum_3pt["period"] == "full_game"


@pytest.mark.asyncio
async def test_under_only_ou_market_survives_when_no_over_twin_exists():
    """An Under-only O/U market without an Over sibling keeps its inverted row."""
    event = _make_event(event_id=15360442)
    markets = [
        _make_market(
            market_id=88001,
            name="Jayson Tatum: 3-Pointers Made O/U 4.5",
            event_id=event.id,
        )
    ]
    outcomes = [
        _make_outcome(outcome_id=880011, market_id=88001, name="Under", probability=0.905)
    ]

    response = await get_game_markets(event.id, _db_for(event, markets, outcomes))
    props = response["player_props"]

    assert len(props) == 1
    row = props[0]
    assert row["_inverted"] is True
    assert row["over_probability"] == 0.095
    assert row["player"] == {"key": "jayson tatum", "name": "Jayson Tatum"}
    assert row["stat"] == {"key": "three_pointers_made", "label": "3-Pointers Made"}
    assert row["line"] == {"kind": "count_at_least", "value": 5, "label": "5+"}


@pytest.mark.asyncio
async def test_different_thresholds_and_markets_both_survive():
    """Two O/U markets for the same player+stat at different thresholds both survive."""
    event = _make_event(event_id=15360443)
    markets = [
        _make_market(market_id=89001, name="Payton Pritchard: Points O/U 19.5", event_id=event.id),
        _make_market(market_id=89002, name="Payton Pritchard: Points O/U 24.5", event_id=event.id),
    ]
    outcomes = [
        _make_outcome(outcome_id=890011, market_id=89001, name="Over", probability=0.35),
        _make_outcome(outcome_id=890012, market_id=89001, name="Under", probability=0.65),
        _make_outcome(outcome_id=890021, market_id=89002, name="Over", probability=0.15),
        _make_outcome(outcome_id=890022, market_id=89002, name="Under", probability=0.85),
    ]

    response = await get_game_markets(event.id, _db_for(event, markets, outcomes))
    props = response["player_props"]

    assert len(props) == 2
    assert sorted(p["threshold"] for p in props) == [19.5, 24.5]
    assert all(p["_inverted"] is False for p in props)
