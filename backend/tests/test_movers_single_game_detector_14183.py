"""Bidirectional tests for #14183: no-sport 'place: A vs B' and esports single-game detection."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.routes.futures import (
    _movers_is_single_game,
    _movers_payload,
    _movers_should_exclude_decided,
)
from app.utils.futures_market_snapshot import DATED_BASIS_METADATA_KEY


def _make_market(
    *,
    mid: int,
    name: str,
    external_id: str | None = None,
    created_at: datetime | None = None,
    resolution_date: datetime | None = None,
    commence_time: datetime | None = None,
    outcomes_specs: list[tuple[int, str, float, float, float]] | None = None,
):
    now = datetime.now(timezone.utc)
    stamp = (now - timedelta(hours=18)).isoformat()
    specs = outcomes_specs or [
        (mid * 100 + 1, "Side A", 0.99, 0.49, 0.50),
        (mid * 100 + 2, "Side B", 0.01, -0.49, 0.50),
    ]
    metadata = {
        DATED_BASIS_METADATA_KEY: {str(oid): [basis, stamp] for oid, _, _, _, basis in specs}
    }
    market = SimpleNamespace(
        id=mid,
        source="polymarket",
        name=name,
        external_id=external_id or f"poly-{mid}",
        event_id=None,
        container_of_event_id=None,
        sport_id=None,
        llm_sport_category=None,
        sport=None,
        status="open",
        settled_at=None,
        mutually_exclusive=True,
        created_at=created_at or (now - timedelta(days=14)),
        resolution_date=resolution_date,
        commence_time=commence_time,
        market_metadata=metadata,
        outcomes=[],
    )
    outcomes = []
    for oid, oname, cur_p, delta, _basis in specs:
        outcomes.append(
            SimpleNamespace(
                id=oid,
                market_id=mid,
                external_id=f"EXT-{oid}",
                name=oname,
                market=market,
                current_probability=cur_p,
                probability_change_24h=Decimal(str(delta)),
                current_american_odds=-9900 if cur_p > 0.5 else 9900,
                rank=1,
                rank_change_24h=0,
                is_winner=None,
                resolution_source=None,
            )
        )
    market.outcomes = outcomes
    return market, outcomes


@pytest.mark.parametrize(
    "market_id,market_name",
    [
        (73787291, "W15 Gurugram: Aishwarya Jadhav vs Sonal Patil"),
        (73808557, "W15 Antalya: Cristiana Nicoleta Todoni vs Masa Jankovic"),
        (73799702, "W15 Sharm El Sheikh: Elena Pridankina vs Daria Frayman"),
        (73810001, "Overwatch: Twisted Minds vs ZETA DIVISION (BO5)"),
        (73810002, "Overwatch: Twisted Minds vs ZETA DIVISION (BO5) - Map 1 Winner"),
        (73810003, "Counter-Strike: Revenge vs Passion Academy (BO3) - United21 Group B"),
        (73810004, "W15 Gurugram: Aishwarya Jadhav vs Sonal Patil - Set 1 Winner"),
    ],
)
def test_no_sport_prefixed_single_game_shapes_are_recognised(market_id: int, market_name: str):
    """ITF tennis 'place: A vs B' and esports '(BOn)' markets with no sport count as single games."""
    market, _ = _make_market(mid=market_id, name=market_name)
    assert _movers_is_single_game(market) is True


def test_kalshi_game_ticker_without_recorded_sport_is_recognised():
    """Kalshi game tickers are single-game markets even when sport columns are unset."""
    market, _ = _make_market(
        mid=73820001,
        name="Los Angeles at Boston",
        external_id="KXNBAGAME-26DEC03LALBOS",
    )
    assert _movers_is_single_game(market) is True


@pytest.mark.parametrize(
    "market_name",
    [
        "SpaceX vs Blue Origin: First to Mars?",
        "2028 Election: Vance vs Newsom",
        "Supreme Court: Trump vs United States",
        "Markets: Apple vs Nvidia",
        "2027 World Series: Dodgers vs Yankees",
        "Crypto: BTC vs ETH vs SOL",
        "Annual Return: DXY vs. Gold",
        "Largest company: Nvidia vs Apple",
        "Best Picture: The Odyssey vs Sinners",
        "Who wins more Grammys: Taylor Swift vs Beyonce",
        "Streaming Wars: Netflix vs Disney",
    ],
)
def test_non_game_futures_with_vs_in_title_are_not_single_games(market_name: str):
    """Non-game futures with 'vs' in the market name are never misclassified as single games."""
    market, _ = _make_market(mid=73830001, name=market_name)
    assert _movers_is_single_game(market) is False


def test_bidirectional_movers_payload_drops_three_tennis_and_esports_keeps_vs_candidate_futures():
    """Three no-sport tennis matches + Overwatch leave; futures with 'vs' in candidate/title stay."""
    now = datetime.now(timezone.utc)
    past = now - timedelta(hours=3)
    old_created = now - timedelta(days=14)

    _, gurugram = _make_market(
        mid=73787291,
        name="W15 Gurugram: Aishwarya Jadhav vs Sonal Patil",
        created_at=old_created,
        resolution_date=past,
    )
    _, antalya = _make_market(
        mid=73808557,
        name="W15 Antalya: Cristiana Nicoleta Todoni vs Masa Jankovic",
        created_at=old_created,
        resolution_date=past,
    )
    _, third_tennis = _make_market(
        mid=73799702,
        name="W15 Sharm El Sheikh: Elena Pridankina vs Daria Frayman",
        created_at=old_created,
        resolution_date=past,
    )
    _, overwatch = _make_market(
        mid=73810010,
        name="Overwatch: Twisted Minds vs ZETA DIVISION (BO5)",
        created_at=old_created,
        resolution_date=past,
    )

    # Futures market whose candidate/outcome name carries "vs" must stay.
    candidate_vs_market, candidate_vs = _make_market(
        mid=80000001,
        name="Super Bowl LXI Matchup",
        created_at=old_created,
        outcomes_specs=[
            (800000011, "Chiefs vs. Eagles", 0.99, 0.35, 0.64),
            (800000012, "Bills vs. 49ers", 0.01, -0.35, 0.36),
        ],
    )
    election_vs_market, election_vs = _make_market(
        mid=80000002,
        name="2028 Presidential Election",
        created_at=old_created,
        outcomes_specs=[
            (800000021, "Vance vs. Newsom", 0.99, 0.25, 0.74),
            (800000022, "Other vs. Field", 0.01, -0.25, 0.26),
        ],
    )
    non_game_colon_vs_market, non_game_colon_vs = _make_market(
        mid=80000003,
        name="SpaceX vs Blue Origin: First to Mars?",
        created_at=old_created,
        outcomes_specs=[
            (800000031, "Yes", 0.99, 0.20, 0.79),
            (800000032, "No", 0.01, -0.20, 0.21),
        ],
    )
    annual_return_market, annual_return = _make_market(
        mid=80000004,
        name="Annual Return: DXY vs. Gold",
        created_at=old_created,
        outcomes_specs=[
            (800000041, "DXY", 0.99, 0.24, 0.75),
            (800000042, "Gold", 0.01, -0.24, 0.25),
        ],
    )
    largest_co_market, largest_co = _make_market(
        mid=80000005,
        name="Largest company: Nvidia vs Apple",
        created_at=old_created,
        outcomes_specs=[
            (800000051, "Nvidia", 0.99, 0.22, 0.77),
            (800000052, "Apple", 0.01, -0.22, 0.23),
        ],
    )
    best_picture_market, best_picture = _make_market(
        mid=80000006,
        name="Best Picture: The Odyssey vs Sinners",
        created_at=old_created,
        outcomes_specs=[
            (800000061, "The Odyssey", 0.99, 0.18, 0.81),
            (800000062, "Sinners", 0.01, -0.18, 0.19),
        ],
    )

    for kept_market in (
        candidate_vs_market,
        election_vs_market,
        non_game_colon_vs_market,
        annual_return_market,
        largest_co_market,
        best_picture_market,
    ):
        assert _movers_is_single_game(kept_market) is False

    all_rows = (
        gurugram
        + antalya
        + third_tennis
        + overwatch
        + candidate_vs
        + election_vs
        + non_game_colon_vs
        + annual_return
        + largest_co
        + best_picture
    )
    payload = _movers_payload(all_rows, 24)
    returned_mids = {row["market_id"] for row in payload["movers"]}
    assert returned_mids == {
        80000001,
        80000002,
        80000003,
        80000004,
        80000005,
        80000006,
    }
    assert returned_mids.isdisjoint({73787291, 73808557, 73799702, 73810010})


def test_discover_benchmark_3424_non_game_titles_stay_off_single_game_detector():
    """All 3,424 non-game market titles in the discover benchmark must stay non-single-game."""
    import json
    from pathlib import Path

    benchmark_files = sorted(
        (Path(__file__).resolve().parents[1] / "data" / "discover").glob(
            "fun-scout-benchmark-*.json"
        )
    )
    assert benchmark_files, "discover benchmark file missing"
    benchmark_path = benchmark_files[-1]
    data = json.loads(benchmark_path.read_text(encoding="utf-8"))
    markets = data["markets"]
    assert len(markets) == 3424
    false_positives = []
    for idx, entry in enumerate(markets):
        title = entry.get("title") or entry.get("name") or ""
        market = SimpleNamespace(
            id=9000000 + idx,
            name=title,
            external_id=f"bench-{idx}",
            event_id=None,
            container_of_event_id=None,
            sport_id=None,
            llm_sport_category=None,
            sport=None,
        )
        if _movers_is_single_game(market):
            false_positives.append(title)
    assert false_positives == []


def test_upcoming_undecided_no_sport_single_game_preserves_decision_560_boundary():
    """Decision 560 stays open: upcoming undecided no-sport games are detected but not blocked."""
    now = datetime.now(timezone.utc)
    upcoming_market, _ = _make_market(
        mid=73787291,
        name="W15 Gurugram: Aishwarya Jadhav vs Sonal Patil",
        resolution_date=now + timedelta(hours=6),
        outcomes_specs=[
            (737872911, "Aishwarya Jadhav", 0.55, 0.15, 0.40),
            (737872912, "Sonal Patil", 0.45, -0.15, 0.60),
        ],
    )
    assert _movers_is_single_game(upcoming_market) is True
    assert _movers_should_exclude_decided(upcoming_market, now=now) is False
