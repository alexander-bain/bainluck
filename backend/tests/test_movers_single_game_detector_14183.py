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


def test_upcoming_undecided_single_games_are_always_excluded_under_560a():
    """Decision 560: A: a single game is NEVER on the futures movers list, even if upcoming."""
    now = datetime.now(timezone.utc)
    future = now + timedelta(hours=6)

    antalya_market, antalya_rows = _make_market(
        mid=73850001,
        name="M15 Antalya: Matei Todoran vs Gabriele Pennaforti",
        resolution_date=future,
        commence_time=future,
        outcomes_specs=[
            (738500011, "Matei Todoran", 0.72, 0.35, 0.37),
            (738500012, "Gabriele Pennaforti", 0.28, -0.35, 0.63),
        ],
    )
    gurugram_market, gurugram_rows = _make_market(
        mid=73787291,
        name="W15 Gurugram: Aishwarya Jadhav vs Sonal Patil",
        resolution_date=future,
        outcomes_specs=[
            (737872911, "Aishwarya Jadhav", 0.55, 0.15, 0.40),
            (737872912, "Sonal Patil", 0.45, -0.15, 0.60),
        ],
    )
    kalshi_game, kalshi_rows = _make_market(
        mid=73850002,
        name="Los Angeles at Boston",
        external_id="KXNBAGAME-26DEC03LALBOS",
        resolution_date=future,
        outcomes_specs=[
            (738500021, "Boston", 0.62, 0.20, 0.42),
            (738500022, "Los Angeles", 0.38, -0.20, 0.58),
        ],
    )
    container_game, container_rows = _make_market(
        mid=73850003,
        name="Unlinked Prop Container",
        resolution_date=future,
        outcomes_specs=[
            (738500031, "Over 220.5", 0.65, 0.25, 0.40),
            (738500032, "Under 220.5", 0.35, -0.25, 0.60),
        ],
    )
    container_game.container_of_event_id = 9901

    kept_market, kept_rows = _make_market(
        mid=80000010,
        name="Annual Return: DXY vs. Gold",
        resolution_date=now + timedelta(days=30),
        outcomes_specs=[
            (800000101, "DXY", 0.58, 0.12, 0.46),
            (800000102, "Gold", 0.42, -0.12, 0.54),
        ],
    )

    for m in (antalya_market, gurugram_market, kalshi_game, container_game):
        assert _movers_is_single_game(m) is True
        assert _movers_should_exclude_decided(m, now=now) is True

    assert _movers_is_single_game(kept_market) is False
    assert _movers_should_exclude_decided(kept_market, now=now) is False

    payload = _movers_payload(
        antalya_rows + gurugram_rows + kalshi_rows + container_rows + kept_rows,
        24,
    )
    assert [row["market_id"] for row in payload["movers"]] == [80000010]


@pytest.mark.asyncio
async def test_560a_upcoming_single_games_excluded_and_list_still_fills(monkeypatch):
    """Bidirectional Decision 560: A: upcoming single games drop AND next batch still fills limit."""
    from sqlalchemy.orm import Session
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.routes import futures as futures_routes
    from app.routes.futures import build_and_cache_movers
    from tests.test_movers_dated_basis_14183 import _build_call111_sqlite_engine

    eng = _build_call111_sqlite_engine()
    now = datetime.now(timezone.utc)
    future = now + timedelta(hours=8)
    stamp_iso = (now - timedelta(hours=18)).isoformat()

    class _SyncAsyncDB:
        def __init__(self, sess: Session) -> None:
            self._sess = sess
            self.calls = 0

        async def execute(self, query):
            self.calls += 1
            return self._sess.execute(query)

    with Session(eng) as s:
        # 5 upcoming undecided single games with huge moves (0.65..0.61) fill batch 1.
        for idx in range(5):
            mid = 91000 + idx
            chg = Decimal(f"{0.65 - 0.01 * idx:.2f}")
            s.add(
                FuturesMarket(
                    id=mid,
                    source="polymarket",
                    external_id=f"M15-{mid}",
                    name=f"M15 Antalya: Player {idx}A vs Player {idx}B",
                    status="open",
                    event_id=None,
                    created_at=now - timedelta(days=2),
                    commence_time=future,
                    resolution_date=future,
                    max_movement_24h=chg,
                    market_metadata={DATED_BASIS_METADATA_KEY: {f"{mid}01": [0.20, stamp_iso]}},
                )
            )
            s.add(
                FuturesOutcome(
                    id=mid * 100 + 1,
                    market_id=mid,
                    external_id=f"M15O-{mid}",
                    name=f"Player {idx}A",
                    current_probability=float(Decimal("0.20") + chg),
                    probability_change_24h=chg,
                )
            )

        # 5 non-game long-running markets behind them (0.40..0.36) fill the strip in batch 2.
        for idx in range(5):
            mid = 92000 + idx
            chg = Decimal(f"{0.40 - 0.01 * idx:.2f}")
            s.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=f"FUT-{mid}",
                    name=f"2028 Championship Contender {idx}",
                    status="open",
                    event_id=None,
                    created_at=now - timedelta(days=30),
                    max_movement_24h=chg,
                    market_metadata={DATED_BASIS_METADATA_KEY: {f"{mid}01": [0.25, stamp_iso]}},
                )
            )
            s.add(
                FuturesOutcome(
                    id=mid * 100 + 1,
                    market_id=mid,
                    external_id=f"FUTO-{mid}",
                    name="Yes",
                    current_probability=float(Decimal("0.25") + chg),
                    probability_change_24h=chg,
                )
            )
        s.commit()

        monkeypatch.setattr(futures_routes, "_MOVERS_CANDIDATE_FACTOR", 1)
        monkeypatch.setattr(futures_routes, "_MOVERS_CANDIDATE_MIN", 5)
        monkeypatch.setattr(futures_routes, "_MOVERS_POOL_MIN", 50)
        for pooled in (True, False):
            monkeypatch.setattr(futures_routes, "_MOVERS_POOLED", pooled)
            db = _SyncAsyncDB(s)
            res = await build_and_cache_movers(24, 5, db, None)
            assert [r["market_id"] for r in res["movers"]] == list(range(92000, 92005))
            assert db.calls == 2


@pytest.mark.parametrize(
    "category,name",
    [
        ("economics", "Will Build-A-Bear (BBW) beat quarterly earnings?"),
        ("economics", "Will Nike (NKE) beat quarterly earnings?"),
        ("entertainment", "SYNTHETIC — Golden Reel Awards: Best Picture"),
        ("politics", "OpenAI vs Anthropic: who gets regulatory clearance first?"),
        ("tech", "Will Nvidia beat Q4 estimates?"),
        ("weather", "Will NYC beat 70F before Denver?"),
        ("geopolitics", "Will Country A beat Country B to a trade deal?"),
        ("crypto", "Will Ethereum beat Solana in daily volume?"),
        ("other", "Will Alpha beat Beta?"),
    ],
)
def test_non_sport_categories_never_satisfy_movers_has_sport(category: str, name: str):
    """Non-sport llm_sport_category values never count as a sport even if the name says 'X beat Y'."""
    from app.routes.futures import _movers_has_sport

    market, _ = _make_market(mid=72448889, name=name)
    market.llm_sport_category = category
    assert _movers_has_sport(market) is False
    assert _movers_is_single_game(market) is False


@pytest.mark.parametrize(
    "mid,name,category,external_id",
    [
        (73840304, "UTR: Pol Masafret Hernandez vs. Timothe Barthes", None, "1497487"),
        (73840304, "UTR: Pol Masafret Hernandez vs. Timothe Barthes", "tennis", "1497487"),
        (73840305, "Pol Masafret Hernandez vs. Timothe Barthes", "tennis", "1497488"),
        (73840306, "Arbitrary Challenger Stop: Player One vs. Player Two", "tennis", "poly-73840306"),
        (73850458, "Komano / Villet vs Kozak / Srutwa", "tennis", "KXITFWDOUBLES-26DEC03KOMVILKOZSRU"),
        (73799696, "W15 Melilla: Zi Ying Ruan vs Meritxell Teixido Garcia", "tennis", "1495919"),
        (73787291, "W15 Gurugram: Aishwarya Jadhav vs Sonal Patil", None, "1494001"),
        (73808557, "W15 Antalya: Cristiana Nicoleta Todoni vs Masa Jankovic", None, "1495001"),
        (73850001, "M15 Antalya: Matei Todoran vs Gabriele Pennaforti", None, "1496001"),
        (73810001, "Twisted Minds vs ZETA DIVISION (BO5)", "esports", "1496002"),
        (73810003, "Counter-Strike: Revenge vs Passion Academy (BO3) - United21 Group B", "esports", "1496003"),
        (73810005, "Dota 2: Team Spirit vs Team Liquid (BO3)", "esports", "1496004"),
    ],
)
def test_morning_single_matches_and_tennis_esports_vs_shapes_drop(
    mid: int, name: str, category: str | None, external_id: str
):
    """UTR, bare/prefixed tennis/esports A vs B, doubles, and morning's single matches all drop."""
    market, _ = _make_market(mid=mid, name=name, external_id=external_id)
    market.llm_sport_category = category
    assert _movers_is_single_game(market) is True


def test_bidirectional_earnings_stay_while_utr_and_tennis_esports_matches_leave_payload():
    """Fable review guard: BBW/NKE earnings and non-game esports futures stay; UTR + single matches drop."""
    now = datetime.now(timezone.utc)
    future = now + timedelta(days=3)

    bbw, bbw_rows = _make_market(
        mid=72448889,
        name="Will Build-A-Bear (BBW) beat quarterly earnings?",
        resolution_date=future,
        outcomes_specs=[
            (724488891, "Yes", 0.78, 0.25, 0.53),
            (724488892, "No", 0.22, -0.25, 0.47),
        ],
    )
    bbw.llm_sport_category = "economics"

    nke, nke_rows = _make_market(
        mid=72448890,
        name="Will Nike (NKE) beat quarterly earnings?",
        resolution_date=future,
        outcomes_specs=[
            (724488901, "Yes", 0.64, 0.20, 0.44),
            (724488902, "No", 0.36, -0.20, 0.56),
        ],
    )
    nke.llm_sport_category = "economics"

    pgl_map, pgl_map_rows = _make_market(
        mid=72286816,
        name="PGL Major Singapore 2026: Most Played Map",
        resolution_date=future,
        outcomes_specs=[
            (722868161, "Mirage", 0.55, 0.15, 0.40),
            (722868162, "Inferno", 0.45, -0.15, 0.60),
        ],
    )
    pgl_map.llm_sport_category = "esports"

    utr, utr_rows = _make_market(
        mid=73840304,
        name="UTR: Pol Masafret Hernandez vs. Timothe Barthes",
        resolution_date=future,
        outcomes_specs=[
            (738403041, "Pol Masafret Hernandez", 0.85, 0.35, 0.50),
            (738403042, "Timothe Barthes", 0.15, -0.35, 0.50),
        ],
    )
    utr.llm_sport_category = "tennis"

    doubles, doubles_rows = _make_market(
        mid=73850458,
        name="Komano / Villet vs Kozak / Srutwa",
        external_id="KXITFWDOUBLES-26DEC03KOMVILKOZSRU",
        resolution_date=future,
        outcomes_specs=[
            (738504581, "Komano / Villet", 0.70, 0.28, 0.42),
            (738504582, "Kozak / Srutwa", 0.30, -0.28, 0.58),
        ],
    )
    doubles.llm_sport_category = "tennis"

    payload = _movers_payload(bbw_rows + nke_rows + pgl_map_rows + utr_rows + doubles_rows, 24)
    assert [r["market_id"] for r in payload["movers"]] == [72448889, 72448890, 72286816]
