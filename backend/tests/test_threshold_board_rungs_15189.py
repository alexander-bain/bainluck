"""Guards for #15189: threshold board rung ordering, decided rungs, and stale unpriced rungs."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.routes.futures import _format_market_detail
from app.utils.ladder_monotonicity import DEC, cumulative_outcome_ladder


def _make_outcome(
    oid: int,
    name: str,
    probability: float | None,
    *,
    is_winner: bool | None = None,
    resolution_source: str | None = None,
    last_updated: datetime | None = None,
    price_changed_at: datetime | None = None,
    rank: int = 1,
    american_odds: int | None = 900,
    prob_change_24h: float | None = 0.01,
) -> SimpleNamespace:
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=oid,
        name=name,
        external_id=f"pm-{oid}",
        current_probability=probability,
        current_american_odds=american_odds if probability is not None else None,
        rank=rank,
        rank_change_24h=None,
        probability_change_24h=prob_change_24h if probability is not None else None,
        opening_probability=probability,
        opening_american_odds=american_odds if probability is not None else None,
        is_winner=is_winner,
        resolution_source=resolution_source,
        last_updated=last_updated or now,
        price_changed_at=price_changed_at or now,
        outcome_metadata={},
    )


def _make_market(
    mid: int,
    name: str,
    outcomes: list[SimpleNamespace],
    *,
    status: str = "open",
    mutually_exclusive: bool = False,
) -> SimpleNamespace:
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=mid,
        name=name,
        description=None,
        sport=None,
        sport_id=None,
        event_id=None,
        category="sports",
        llm_sport_category="football",
        status=status,
        source="polymarket",
        external_id=f"evt-{mid}",
        market_type="field",
        market_tier=2,
        mutually_exclusive=mutually_exclusive,
        commence_time=None,
        resolution_date=now + timedelta(days=50),
        outcomes=outcomes,
        category_tags=["football"],
        created_at=now - timedelta(days=30),
        updated_at=now,
        group_id=f"polymarket:{mid}",
        group_type=None,
        group_position=None,
        canonical_market_key=None,
        hook_description=None,
        image_url=None,
        market_metadata={},
    )


def test_cumulative_outcome_ladder_parses_plus_rungs_with_inert_units():
    for title, names in [
        (
            "Pro Football: Drake Maye 2026-27 Regular Season Passing Touchdowns",
            [
                "26.5+ passing TDs",
                "23.5+ passing TDs",
                "20.5+ passing TDs",
                "32.5+ passing TDs",
                "29.5+ passing TDs",
            ],
        ),
        (
            "Pro Football: Drake Maye 2026-27 Regular Season Rushing Touchdowns",
            [
                "1.5+ rushing TDs",
                "3.5+ rushing TDs",
                "5.5+ rushing TDs",
                "7.5+ rushing TDs",
            ],
        ),
        (
            "Pro Football: Drake Maye 2026-27 Regular Season Passing Yards",
            [
                "3,299.5+ passing yards",
                "3,799.5+ passing yards",
                "4,049.5+ passing yards",
                "3,549.5+ passing yards",
                "4,299.5+ passing yards",
            ],
        ),
    ]:
        parsed = cumulative_outcome_ladder(
            [{"name": n} for n in names],
            dates=True,
            question=title,
        )
        assert parsed is not None
        rungs, direction = parsed
        assert direction == DEC
        assert [row["name"] for _, row in rungs] == sorted(
            names,
            key=lambda s: float(s.split("+")[0].replace(",", "")),
        )


def test_cumulative_outcome_ladder_refuses_mixed_units_ranges_and_non_inert_plus():
    assert (
        cumulative_outcome_ladder(
            [{"name": "10+ wins"}, {"name": "20+ losses"}],
            dates=True,
        )
        is None
    )
    assert (
        cumulative_outcome_ladder(
            [{"name": "2400-2450+"}, {"name": "2450+"}],
            dates=True,
        )
        is None
    )
    assert (
        cumulative_outcome_ladder(
            [{"name": "10+ or more"}, {"name": "20+ or more"}],
            dates=True,
        )
        is None
    )


def test_58835745_ordered_by_threshold_clears_ungraded_loser_and_flags_inversion():
    now = datetime.now(timezone.utc)
    outcomes = [
        _make_outcome(230961410, "26.5+ passing TDs", 0.099, is_winner=None, last_updated=now),
        _make_outcome(218382042, "23.5+ passing TDs", 0.085, is_winner=False, resolution_source=None, last_updated=now - timedelta(minutes=30)),
        _make_outcome(230961408, "20.5+ passing TDs", 0.065, is_winner=None, last_updated=now - timedelta(hours=4)),
        _make_outcome(235587399, "32.5+ passing TDs", 0.043, is_winner=None, last_updated=now),
        _make_outcome(218329936, "29.5+ passing TDs", 0.0205, is_winner=False, resolution_source=None, last_updated=now - timedelta(hours=4)),
    ]
    market = _make_market(
        58835745,
        "Pro Football: Drake Maye 2026-27 Regular Season Passing Touchdowns",
        outcomes,
    )
    detail = _format_market_detail(market)

    assert [o["name"] for o in detail["outcomes"]] == [
        "20.5+ passing TDs",
        "23.5+ passing TDs",
        "26.5+ passing TDs",
        "29.5+ passing TDs",
        "32.5+ passing TDs",
    ]
    assert all(o["is_winner"] is None for o in detail["outcomes"])
    assert detail["ladder_treatment_refused"] is True


def test_58835740_ordered_by_threshold_and_flags_inversion():
    now = datetime.now(timezone.utc)
    outcomes = [
        _make_outcome(230961368, "3,299.5+ passing yards", 0.078, last_updated=now),
        _make_outcome(230961370, "3,799.5+ passing yards", 0.0325, last_updated=now - timedelta(hours=4)),
        _make_outcome(230961371, "4,049.5+ passing yards", 0.0265, last_updated=now),
        _make_outcome(230961369, "3,549.5+ passing yards", 0.020, last_updated=now - timedelta(hours=4)),
        _make_outcome(230961372, "4,299.5+ passing yards", 0.009, last_updated=now),
    ]
    market = _make_market(
        58835740,
        "Pro Football: Drake Maye 2026-27 Regular Season Passing Yards",
        outcomes,
    )
    detail = _format_market_detail(market)

    assert [o["name"] for o in detail["outcomes"]] == [
        "3,299.5+ passing yards",
        "3,549.5+ passing yards",
        "3,799.5+ passing yards",
        "4,049.5+ passing yards",
        "4,299.5+ passing yards",
    ]
    assert detail["ladder_treatment_refused"] is True


def test_58834102_decided_rung_keeps_price_and_old_unpriced_rung_dropped():
    now = datetime.now(timezone.utc)
    outcomes = [
        _make_outcome(
            230961194,
            "1.5+ rushing TDs",
            1.0,
            is_winner=True,
            resolution_source="api_settlement",
            last_updated=now - timedelta(hours=4),
            american_odds=-10000,
            prob_change_24h=0.05,
        ),
        _make_outcome(
            230961195,
            "3.5+ rushing TDs",
            0.12,
            is_winner=None,
            last_updated=now - timedelta(days=2),
        ),
        _make_outcome(
            230961196,
            "5.5+ rushing TDs",
            None,
            is_winner=None,
            last_updated=now - timedelta(days=17),
        ),
        _make_outcome(
            230961197,
            "7.5+ rushing TDs",
            0.015,
            is_winner=None,
            last_updated=now - timedelta(hours=4),
        ),
    ]
    market = _make_market(
        58834102,
        "Pro Football: Drake Maye 2026-27 Regular Season Rushing Touchdowns",
        outcomes,
    )
    detail = _format_market_detail(market)

    names = [o["name"] for o in detail["outcomes"]]
    assert names == ["1.5+ rushing TDs", "3.5+ rushing TDs", "7.5+ rushing TDs"]
    won_rung = detail["outcomes"][0]
    assert won_rung["is_winner"] is True
    assert won_rung["resolution_source"] == "api_settlement"
    assert won_rung["probability"] == 1.0
    assert detail["prices_withheld"] == 0


def test_threshold_board_keeps_recent_unpriced_rung_and_settled_zero_price():
    now = datetime.now(timezone.utc)
    outcomes = [
        _make_outcome(
            1,
            "1.5+ rushing TDs",
            0.0,
            is_winner=False,
            resolution_source="api_settlement",
            last_updated=now - timedelta(hours=1),
            american_odds=10000,
            prob_change_24h=-0.10,
        ),
        _make_outcome(
            2,
            "3.5+ rushing TDs",
            None,
            is_winner=None,
            last_updated=now - timedelta(hours=2),
        ),
        _make_outcome(
            3,
            "5.5+ rushing TDs",
            0.25,
            is_winner=None,
            last_updated=now - timedelta(minutes=10),
        ),
    ]
    market = _make_market(
        990001,
        "Pro Football: Test Rushing Touchdowns",
        outcomes,
    )
    detail = _format_market_detail(market)

    assert [o["name"] for o in detail["outcomes"]] == [
        "1.5+ rushing TDs",
        "3.5+ rushing TDs",
        "5.5+ rushing TDs",
    ]
    lost_rung = detail["outcomes"][0]
    assert lost_rung["is_winner"] is False
    assert lost_rung["resolution_source"] == "api_settlement"
    assert lost_rung["probability"] == 0.0


def test_non_threshold_winner_field_stays_sorted_by_probability_descending():
    now = datetime.now(timezone.utc)
    outcomes = [
        _make_outcome(11, "Alpha", 0.25, is_winner=None, last_updated=now),
        _make_outcome(12, "Bravo", 0.55, is_winner=None, last_updated=now),
        _make_outcome(13, "Charlie", 0.20, is_winner=None, last_updated=now),
    ]
    market = _make_market(
        990002,
        "Who will win the trophy?",
        outcomes,
        mutually_exclusive=True,
    )
    detail = _format_market_detail(market)
    assert [o["name"] for o in detail["outcomes"]] == ["Bravo", "Alpha", "Charlie"]


def test_non_board_open_market_keeps_is_winner_false_unchanged():
    now = datetime.now(timezone.utc)
    outcomes = [
        _make_outcome(21, "Alpha", 0.70, is_winner=False, resolution_source=None, last_updated=now),
        _make_outcome(22, "Bravo", 0.30, is_winner=False, resolution_source=None, last_updated=now),
    ]
    market = _make_market(
        990003,
        "Who will win the trophy?",
        outcomes,
        mutually_exclusive=True,
    )
    detail = _format_market_detail(market)
    assert [o["is_winner"] for o in detail["outcomes"]] == [False, False]


def test_date_ladder_uses_dates_false_boundary_and_keeps_probability_order():
    now = datetime.now(timezone.utc)
    soon = (now + timedelta(days=30)).strftime("Before %B %d, %Y")
    later = (now + timedelta(days=90)).strftime("Before %B %d, %Y")
    outcomes = [
        _make_outcome(
            31,
            later,
            0.75,
            is_winner=False,
            resolution_source=None,
            last_updated=now,
        ),
        _make_outcome(
            32,
            soon,
            0.35,
            is_winner=False,
            resolution_source=None,
            last_updated=now,
        ),
    ]
    market = _make_market(
        990004,
        "When will the test satellite launch?",
        outcomes,
    )
    detail = _format_market_detail(market)
    # dates=False excludes date ladders from threshold-board normalization and ascending reorder.
    assert [o["name"] for o in detail["outcomes"]] == [later, soon]
    assert [o["is_winner"] for o in detail["outcomes"]] == [False, False]


@pytest.mark.asyncio
async def test_detail_and_group_share_open_threshold_board_normalization(monkeypatch):
    from unittest.mock import AsyncMock
    import app.routes.futures as fr

    now = datetime.now(timezone.utc)
    outcomes = [
        _make_outcome(
            101,
            "1.5+ rushing TDs",
            0.0,
            is_winner=False,
            resolution_source="api_settlement",
            last_updated=now - timedelta(hours=1),
        ),
        _make_outcome(
            102,
            "3.5+ rushing TDs",
            None,
            is_winner=False,
            resolution_source=None,
            last_updated=now - timedelta(days=5),
        ),
        _make_outcome(
            103,
            "5.5+ rushing TDs",
            0.25,
            is_winner=False,
            resolution_source=None,
            last_updated=now - timedelta(minutes=10),
        ),
    ]
    market = _make_market(
        990005,
        "Pro Football: Parity Test Rushing Touchdowns",
        outcomes,
    )
    market.external_id = "TEST-GROUP-15189"
    market.group_type = "ladder"
    market.group_position = 0
    market.canonical_market_key = None
    market.market_type = "quantity"
    market.market_tier = 3
    market.llm_sport_category = "football"
    market.market_metadata = None
    market.commence_time = None
    market.resolution_date = None
    market.updated_at = now
    market.mutually_exclusive = False
    for idx, o in enumerate(market.outcomes):
        o.external_id = f"TEST-LEG-{idx}"

    class _Scalars:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

    class _Result:
        def __init__(self, rows):
            self._rows = rows

        def scalars(self):
            return _Scalars(self._rows)

    class _FakeDB:
        async def execute(self, _stmt):
            return _Result([market])

    monkeypatch.setattr(fr, "_withheld_price_outcome_ids", AsyncMock(return_value=set()))

    detail = _format_market_detail(market, normalize_numbers=False)
    group = await fr.get_group("kalshi:TEST-GROUP-15189", _FakeDB())
    group_outcomes = group["markets"][0]["outcomes"]

    assert [o["name"] for o in detail["outcomes"]] == [
        "1.5+ rushing TDs",
        "5.5+ rushing TDs",
    ]
    assert [o["name"] for o in group_outcomes] == [
        "1.5+ rushing TDs",
        "5.5+ rushing TDs",
    ]
    assert [(o["is_winner"], o["probability"]) for o in detail["outcomes"]] == [
        (False, 0.0),
        (None, 0.25),
    ]
    assert [(o["is_winner"], o["probability"]) for o in group_outcomes] == [
        (False, 0.0),
        (None, 0.25),
    ]


def test_58834102_stale_rung_dropped_when_number_is_withheld_and_never_empties_board():
    now = datetime.now(timezone.utc)
    outcomes = [
        _make_outcome(
            230961194,
            "1.5+ rushing TDs",
            1.0,
            is_winner=True,
            resolution_source="api_settlement",
            last_updated=now - timedelta(hours=4),
        ),
        _make_outcome(
            230961195,
            "3.5+ rushing TDs",
            0.12,
            is_winner=None,
            last_updated=now - timedelta(days=2),
        ),
        _make_outcome(
            230961196,
            "5.5+ rushing TDs",
            0.505,
            is_winner=None,
            last_updated=now - timedelta(days=17),
        ),
    ]
    market = _make_market(
        58834102,
        "Pro Football: Drake Maye 2026-27 Regular Season Rushing Touchdowns",
        outcomes,
    )
    detail = _format_market_detail(
        market,
        unsupported_price_outcome_ids={230961196},
    )

    assert [o["name"] for o in detail["outcomes"]] == [
        "1.5+ rushing TDs",
        "3.5+ rushing TDs",
    ]
    assert detail["prices_withheld"] == 0


def test_threshold_board_all_stale_withheld_rungs_stays_unchanged():
    now = datetime.now(timezone.utc)
    outcomes = [
        _make_outcome(
            301,
            "1.5+ rushing TDs",
            0.50,
            is_winner=None,
            last_updated=now - timedelta(days=10),
        ),
        _make_outcome(
            302,
            "3.5+ rushing TDs",
            0.25,
            is_winner=None,
            last_updated=now - timedelta(days=12),
        ),
    ]
    market = _make_market(
        990006,
        "Pro Football: All Stale Withheld Touchdowns",
        outcomes,
    )
    detail = _format_market_detail(
        market,
        unsupported_price_outcome_ids={301, 302},
    )

    assert [o["name"] for o in detail["outcomes"]] == [
        "1.5+ rushing TDs",
        "3.5+ rushing TDs",
    ]
    assert all(o["probability"] is None for o in detail["outcomes"])
    assert detail["prices_withheld"] == 2

