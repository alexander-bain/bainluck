"""Guard tests for #15366 Row 2: 3-Pointers Made prop typing and two-sided leg preservation.

1. ``3-Pointers Made`` O/U props type their ``player``, ``stat``, and ``line``
   via ``NBA_EXTRA_STATS`` / ``NBA_EXTRA_LABELS`` instead of failing with
   ``typing_refusal="untyped_stat"``.
2. Both Over and inverted Under rows of a two-sided binary O/U market stay in
   ``player_props[]`` (and ``props_script``) so website pairing and favoured-side
   grading continue to receive both legs.
3. Under-only ``3-Pointers Made`` O/U markets also type cleanly with
   ``_inverted=True``.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.routes.events import _game_markets_cache, _prop_player_and_stat, get_game_markets
from app.utils.game_prop_sources import (
    NBA_EXTRA_LABELS,
    NBA_EXTRA_STATS,
    annotate_prop_fields,
)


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
            _make_result(rows=[]),  # odds_snapshots
            _make_result(rows=[]),  # box score cache fallback
            _make_result(all_rows=[]),  # resolved outcomes
        ]
    )
    return db


@pytest.fixture(autouse=True)
def _clear_game_markets_cache():
    _game_markets_cache.clear()
    yield
    _game_markets_cache.clear()


def test_nba_extra_stats_and_labels_define_three_pointers_made():
    assert NBA_EXTRA_STATS["3-pointers made"] == "three_pointers_made"
    assert NBA_EXTRA_LABELS["three_pointers_made"] == "3-Pointers Made"

    row = {
        "_market_id": 75552905,
        "market_name": "Jayson Tatum: 3-Pointers Made O/U 4.5",
        "outcome_name": "Over",
        "over_probability": 0.42,
        "threshold": 4.5,
        "_inverted": False,
        "source": "polymarket",
    }
    annotate_prop_fields(
        [row],
        markets={75552905: _make_market(market_id=75552905, name=row["market_name"], event_id=15360441)},
        player_and_stat=_prop_player_and_stat,
        home_team="Boston Celtics",
        away_team="New York Knicks",
    )
    assert "typing_refusal" not in row
    assert row["player"] == {"key": "jayson tatum", "name": "Jayson Tatum"}
    assert row["stat"] == {"key": "three_pointers_made", "label": "3-Pointers Made"}
    assert row["line"] == {"kind": "count_at_least", "value": 5, "label": "5+"}
    assert row["side"] == "over"
    assert row["period"] == "full_game"


@pytest.mark.asyncio
async def test_three_pointers_made_props_type_while_keeping_both_sides():
    """3-Pointers Made O/U props type cleanly while both Over and Under rows stay in reply."""
    event = _make_event(event_id=15360441)
    specs = [
        (75546868, "Jayson Tatum: Points O/U 27.5", 0.085),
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

    assert len(props) == 14
    assert {p["market_name"] for p in props} == {title for _, title, _ in specs}
    assert all("typing_refusal" not in p for p in props)
    assert all(p.get("player") is not None and p.get("line") is not None for p in props)

    tatum_rows = [p for p in props if p["_market_id"] == 75552905]
    assert len(tatum_rows) == 2
    assert {r["outcome_name"] for r in tatum_rows} == {"Over", "Under"}
    assert {bool(r["_inverted"]) for r in tatum_rows} == {False, True}
    for row in tatum_rows:
        assert row["side"] == "over"
        assert row["player"] == {"key": "jayson tatum", "name": "Jayson Tatum"}
        assert row["stat"] == {"key": "three_pointers_made", "label": "3-Pointers Made"}
        assert row["line"] == {"kind": "count_at_least", "value": 5, "label": "5+"}
        assert row["period"] == "full_game"


@pytest.mark.asyncio
async def test_under_only_three_pointers_made_ou_market_types_cleanly():
    """An Under-only 3-Pointers Made O/U market keeps its inverted row and types cleanly."""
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
