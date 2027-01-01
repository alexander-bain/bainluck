"""Unit tests for deterministic stakes-hierarchy ordering in `_build_related_futures`."""

from app.routes.events import (
    _related_futures_stakes_rank,
    _sort_related_futures_by_stakes,
)


def _entry(
    *,
    market_id: int,
    market_name: str,
    probability: float,
    market_tier: int | None = None,
    relevance_score: float = 50.0,
    display_category: str = "season_future",
    playoff_stage_type: str | None = None,
) -> dict:
    return {
        "market_id": market_id,
        "market_name": market_name,
        "probability": probability,
        "market_tier": market_tier,
        "relevance_score": relevance_score,
        "display_category": display_category,
        "playoff_stage_type": playoff_stage_type,
    }


def test_stakes_hierarchy_orders_championship_conference_division_award():
    home = [
        _entry(market_id=4, market_name="NBA MVP Winner", probability=0.25, market_tier=3, relevance_score=95.0),
        _entry(market_id=3, market_name="Pacific Division Winner", probability=0.60, market_tier=4, relevance_score=80.0),
        _entry(market_id=5, market_name="Star Player 30+ Points", probability=0.50, market_tier=5, relevance_score=99.0, display_category="game_prop"),
        _entry(market_id=2, market_name="Western Conference Champion", probability=0.28, market_tier=2, relevance_score=70.0),
        _entry(market_id=1, market_name="NBA Championship Winner", probability=0.14, market_tier=1, relevance_score=40.0),
    ]
    away = [
        _entry(market_id=14, market_name="Rookie of the Year", probability=0.35, market_tier=3, relevance_score=90.0),
        _entry(market_id=13, market_name="Atlantic Division Winner", probability=0.55, market_tier=4, relevance_score=65.0),
        _entry(market_id=12, market_name="Make the Playoffs", probability=0.82, market_tier=2, relevance_score=55.0),
        _entry(market_id=1, market_name="NBA Championship Winner", probability=0.22, market_tier=1, relevance_score=30.0),
    ]

    _sort_related_futures_by_stakes(home, away)

    assert [x["market_id"] for x in home] == [1, 2, 3, 4, 5]
    assert [x["market_id"] for x in away] == [1, 12, 13, 14]


def test_combined_participating_probability_tie_breaks_equal_stakes():
    home = [
        _entry(market_id=101, market_name="Super Bowl LXII Champion", probability=0.04, market_tier=1, relevance_score=99.0),
        _entry(market_id=100, market_name="Super Bowl LXI Champion", probability=0.18, market_tier=1, relevance_score=50.0),
    ]
    away = [
        _entry(market_id=101, market_name="Super Bowl LXII Champion", probability=0.05, market_tier=1, relevance_score=99.0),
        _entry(market_id=100, market_name="Super Bowl LXI Champion", probability=0.24, market_tier=1, relevance_score=50.0),
    ]

    _sort_related_futures_by_stakes(home, away)

    # 100 combined = 0.42 > 101 combined = 0.09 -> 100 leads on both sides
    assert [x["market_id"] for x in home] == [100, 101]
    assert [x["market_id"] for x in away] == [100, 101]


def test_award_and_conference_and_division_name_disambiguation():
    assert _related_futures_stakes_rank(_entry(market_id=1, market_name="Super Bowl Winner", probability=0.1, market_tier=1)) == 0
    assert _related_futures_stakes_rank(_entry(market_id=2, market_name="Central Michigan Championship Winner", probability=0.1, market_tier=1)) == 0
    assert _related_futures_stakes_rank(_entry(market_id=3, market_name="AFC Championship", probability=0.2, market_tier=1)) == 1
    assert _related_futures_stakes_rank(_entry(market_id=4, market_name="NFC North Champion", probability=0.3, market_tier=2)) == 2
    assert _related_futures_stakes_rank(_entry(market_id=5, market_name="AL MVP", probability=0.2, market_tier=3)) == 3
    assert _related_futures_stakes_rank(_entry(market_id=6, market_name="World Series MVP", probability=0.1, market_tier=1)) == 3
    assert _related_futures_stakes_rank(_entry(market_id=7, market_name="Cy Young Winner", probability=0.2, market_tier=3)) == 3
    assert _related_futures_stakes_rank(_entry(market_id=8, market_name="NL ROY", probability=0.15, market_tier=3)) == 3
    assert _related_futures_stakes_rank(_entry(market_id=9, market_name="Team Wins Over 45.5", probability=0.5, market_tier=None)) == 4
    assert _related_futures_stakes_rank(_entry(market_id=10, market_name="Anytime TD", probability=0.4, market_tier=5, display_category="game_prop")) == 5


def test_pennants_and_playoff_qualifiers_rank_below_league_titles():
    import itertools

    # MLB: World Series Champion (0) strictly outranks AL/NL pennants (1) across all orders/tiers
    assert _related_futures_stakes_rank(_entry(market_id=1, market_name="World Series Champion", probability=0.1, market_tier=1)) == 0
    assert _related_futures_stakes_rank(_entry(market_id=2, market_name="American League Champion", probability=0.2, market_tier=1)) == 1
    assert _related_futures_stakes_rank(_entry(market_id=3, market_name="National League Champion", probability=0.2, market_tier=1)) == 1
    assert _related_futures_stakes_rank(_entry(market_id=4, market_name="American League East Division", probability=0.4, market_tier=2)) == 2
    assert _related_futures_stakes_rank(_entry(market_id=5, market_name="American League MVP", probability=0.2, market_tier=1)) == 3

    # NHL: Stanley Cup Champion (0) strictly outranks Stanley Cup Playoff Qualifiers (1)
    assert _related_futures_stakes_rank(_entry(market_id=6, market_name="Stanley Cup Champion", probability=0.1, market_tier=1)) == 0
    assert _related_futures_stakes_rank(_entry(market_id=7, market_name="Stanley Cup Playoff Qualifiers", probability=0.5, market_tier=1)) == 1
    assert _related_futures_stakes_rank(_entry(market_id=8, market_name="Postseason Berth", probability=0.6, market_tier=None)) == 1
    assert _related_futures_stakes_rank(_entry(market_id=9, market_name="Make Playoffs", probability=0.7, market_tier=None)) == 1

    # All 8 pairings of World Series vs AL/NL Champion (2 pennants × 2 orders × 2 relevance flips)
    for pennant in ("American League Champion", "National League Champion"):
        for order in ((0, 1), (1, 0)):
            for ws_rel, pen_rel in ((10.0, 99.0), (99.0, 10.0)):
                pair = [
                    _entry(market_id=1, market_name="World Series Champion", probability=0.08, market_tier=1, relevance_score=ws_rel),
                    _entry(market_id=2, market_name=pennant, probability=0.45, market_tier=1, relevance_score=pen_rel),
                ]
                home = [pair[order[0]], pair[order[1]]]
                _sort_related_futures_by_stakes(home, [])
                assert [x["market_id"] for x in home] == [1, 2]

    # All 4 pairings of Stanley Cup Champion vs Stanley Cup Playoff Qualifiers
    for perm in itertools.permutations([
        _entry(market_id=1, market_name="Stanley Cup Champion", probability=0.06, market_tier=1, relevance_score=10.0),
        _entry(market_id=2, market_name="Stanley Cup Playoff Qualifiers", probability=0.65, market_tier=1, relevance_score=99.0),
    ]):
        for swap_rel in (False, True):
            home = [dict(x) for x in perm]
            if swap_rel:
                home[0]["relevance_score"], home[1]["relevance_score"] = home[1]["relevance_score"], home[0]["relevance_score"]
            _sort_related_futures_by_stakes(home, [])
            assert [x["market_id"] for x in home] == [1, 2]
