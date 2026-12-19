"""Guard tests for `/api/events/{id}/game-markets` cold & warm build speed (#14074)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.routes import events as events_route
from app.utils import event_question_matrix as eqm
from app.utils import opening_quote_validity as oqv
from app.utils import prediction_market_matching as pmm


class _CountingSqliteDb:
    def __init__(self, conn):
        self._conn = conn
        self.bind = conn.engine
        self.calls = 0

    async def execute(self, stmt, *args, **kwargs):
        self.calls += 1
        return self._conn.execute(stmt, *args, **kwargs)


def _mock_result(*, rows=None, all_rows=None, scalar=None):
    r = AsyncMock()
    items = list(rows or [])
    r.scalar_one_or_none = lambda: scalar
    r.scalars = lambda: SimpleNamespace(all=lambda: items, first=lambda: items[0] if items else None)
    r.all = lambda: list(all_rows or [])
    return r


@pytest.mark.asyncio
async def test_poly_parent_omits_sql_limit_and_caps_five_unique_groups_in_python():
    now = datetime.now(timezone.utc)
    event = SimpleNamespace(
        id=4201,
        sport_id=1,
        sport=SimpleNamespace(key="americanfootball_nfl"),
        home_team_name="Kansas City Chiefs",
        away_team_name="Buffalo Bills",
        home_score=None,
        away_score=None,
        commence_time=now + timedelta(hours=2),
        status="scheduled",
        llm_league="NFL",
        period=None,
        completed_at=None,
        box_score_data=None,
        event_tags=None,
        score_source=None,
        score_observed_at=None,
        espn_id=None,
        __dict__={},
    )
    event.__dict__.update({
        "llm_league": "NFL",
        "period": None,
    })

    seen_poly_sql: list[str] = []
    seen_sub_group_ids: list[list[str]] = []

    async def fake_execute(stmt, *args, **kwargs):
        s = str(stmt)
        if "futures_markets" in s:
            compiled = stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
            sql_text = str(compiled)
            if "polymarket_sub_market" in sql_text:
                seen_sub_group_ids.append(list(stmt.compile(dialect=postgresql.dialect()).params.values()))
                return _mock_result(rows=[])
            if "futures_markets.group_id IS NOT NULL" in s:
                seen_poly_sql.append(sql_text)
                return _mock_result(
                    all_rows=[
                        ("polymarket:1",),
                        ("polymarket:1",),
                        ("polymarket:2",),
                        ("polymarket:3",),
                        ("polymarket:4",),
                        ("polymarket:5",),
                        ("polymarket:6",),
                    ]
                )
        if "FROM events" in s and "WHERE events.id =" in s:
            return _mock_result(scalar=event)
        return _mock_result()

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=fake_execute)

    with patch("app.utils.serve_fold_absorbed.serve_fold_absorbed_rows", new_callable=AsyncMock, return_value=[]), \
         patch("app.routes.events.folded_market_read_filters", new_callable=AsyncMock, return_value=({4201}, [True])):
        await events_route._build_game_markets(4201, db)

    assert len(seen_poly_sql) == 1
    assert "LIMIT" not in seen_poly_sql[0].upper()
    assert ["polymarket:1", "polymarket:2", "polymarket:3", "polymarket:4", "polymarket:5"] in seen_sub_group_ids[0]


@pytest.mark.asyncio
async def test_load_unsupported_opening_ids_prefilters_h2h_empty_book_and_unstarted_settled():
    now = datetime.now(timezone.utc)
    event = SimpleNamespace(
        id=4202,
        sport_id=1,
        sport=SimpleNamespace(key="basketball_nba"),
        home_team_name="Boston Celtics",
        away_team_name="Miami Heat",
        home_score=None,
        away_score=None,
        commence_time=now + timedelta(hours=3),
        status="scheduled",
        llm_league="NBA",
        period=None,
        game_clock=None,
        completed_at=None,
        box_score_data=None,
        event_tags=None,
        score_source=None,
        score_observed_at=None,
        espn_id=None,
    )
    m_keep = SimpleNamespace(
        id=101,
        source="kalshi",
        external_id="KXNBATOTAL-26DEC14BOSMIA",
        name="Heat at Celtics: Total Points",
        status="open",
        event_id=4202,
        category="game_prop",
        market_type=None,
        mutually_exclusive=False,
        volume=100.0,
        group_id=None,
        group_type=None,
        market_metadata=None,
        settled_at=None,
        last_updated=now,
    )
    m_h2h = SimpleNamespace(
        id=102,
        source="polymarket",
        external_id="poly-h2h",
        name="Head to Head Matchup",
        status="open",
        event_id=4202,
        category="game_prop",
        market_type=None,
        mutually_exclusive=False,
        volume=100.0,
        group_id=None,
        group_type=None,
        market_metadata=None,
        settled_at=None,
        last_updated=now,
    )
    o_keep = SimpleNamespace(
        id=1001,
        market_id=101,
        name="Over 215.5",
        current_probability=0.52,
        current_yes_bid=0.50,
        current_yes_ask=0.54,
        opening_probability=0.49,
        opening_captured_at=now - timedelta(hours=1),
        resolution_source=None,
        is_winner=None,
        last_updated=now,
        price_changed_at=now,
    )
    o_empty = SimpleNamespace(
        id=1002,
        market_id=101,
        name="Over 299.5",
        current_probability=0.50,
        current_yes_bid=0.0,
        current_yes_ask=1.0,
        opening_probability=0.50,
        opening_captured_at=now - timedelta(hours=1),
        resolution_source=None,
        is_winner=None,
        last_updated=now,
        price_changed_at=now,
    )
    o_h2h = SimpleNamespace(
        id=1003,
        market_id=102,
        name="Celtics",
        current_probability=0.60,
        current_yes_bid=0.58,
        current_yes_ask=0.62,
        opening_probability=0.55,
        opening_captured_at=now - timedelta(hours=1),
        resolution_source=None,
        is_winner=None,
        last_updated=now,
        price_changed_at=now,
    )

    seen_checked_ids: list[int] = []

    async def fake_loader(db, outs, mmap):
        seen_checked_ids.extend(o.id for o in outs)
        return set()

    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _mock_result(scalar=event),
            _mock_result(),
            _mock_result(rows=[]),
            _mock_result(rows=[m_keep, m_h2h]),
            _mock_result(all_rows=[]),
            _mock_result(rows=[]),
            _mock_result(rows=[o_keep, o_empty, o_h2h]),
            _mock_result(all_rows=[]),
        ]
    )

    with patch("app.routes.events.load_unsupported_opening_ids", side_effect=fake_loader):
        await events_route._build_game_markets(4202, db)

    assert seen_checked_ids == [1001]


@pytest.mark.asyncio
async def test_opening_quote_validity_caches_resolved_untimed_not_missing_open():
    from app.models.models import FuturesOddsSnapshot, FuturesOutcome

    oqv.clear_opening_validity_cache()
    engine = sa.create_engine("sqlite:///:memory:")
    FuturesOutcome.__table__.create(engine)
    FuturesOddsSnapshot.__table__.create(engine)

    t_snap = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)
    with Session(engine) as s:
        s.execute(
            sa.insert(FuturesOutcome).values(
                id=9901,
                market_id=8801,
                external_id="KX-9901",
                name="Player: 1+",
                current_probability=0.50,
                opening_probability=Decimal("0.4950"),
                opening_captured_at=None,
            )
        )
        s.execute(
            sa.insert(FuturesOutcome).values(
                id=9902,
                market_id=8802,
                external_id="KX-9902",
                name="Player: 2+",
                current_probability=0.50,
                opening_probability=Decimal("0.3000"),
                opening_captured_at=None,
            )
        )
        s.commit()

    open_market = SimpleNamespace(id=8801, source="kalshi", status="open", market_metadata=None)
    closed_market = SimpleNamespace(id=8802, source="kalshi", status="closed", market_metadata=None)
    o_open = SimpleNamespace(id=9901, market_id=8801, opening_probability=Decimal("0.4950"), opening_captured_at=None)
    o_closed = SimpleNamespace(id=9902, market_id=8802, opening_probability=Decimal("0.3000"), opening_captured_at=None)

    with engine.connect() as conn:
        db = _CountingSqliteDb(conn)
        # 1. Open market with NO snapshot yet -> NOT cached
        assert await oqv.load_unsupported_opening_ids(db, [o_open], {8801: open_market}) == set()
        first_calls = db.calls
        assert first_calls > 0
        # 2. Insert matching unsupported earliest snapshot -> seen immediately on next call, AND then cached!
        with Session(engine) as s:
            s.execute(
                sa.insert(FuturesOddsSnapshot).values(
                    id=1,
                    outcome_id=9901,
                    bookmaker="kalshi",
                    probability=Decimal("0.4950"),
                    yes_bid=Decimal("0.0000"),
                    yes_ask=Decimal("0.9900"),
                    last_price=None,
                    captured_at=t_snap,
                )
            )
            s.commit()
        assert await oqv.load_unsupported_opening_ids(db, [o_open], {8801: open_market}) == {9901}
        after_second = db.calls
        assert after_second > first_calls
        # Third call hits L1 with 0 SQL queries
        assert await oqv.load_unsupported_opening_ids(db, [o_open], {8801: open_market}) == {9901}
        assert db.calls == after_second

        # 3. Closed market even without snapshot caches immediately (0 extra SQL on repeat)
        assert await oqv.load_unsupported_opening_ids(db, [o_closed], {8802: closed_market}) == set()
        closed_calls = db.calls
        assert closed_calls > after_second
        assert await oqv.load_unsupported_opening_ids(db, [o_closed], {8802: closed_market}) == set()
        assert db.calls == closed_calls

    assert oqv._OPENING_VALIDITY_L2_TTL_SECONDS == 7 * 86400
    assert oqv._UNTIMED_OPENING_VALIDITY_L2_TTL_SECONDS == 3600


def test_resolve_ticker_sport_head_matches_linear_scan_across_all_prefixes():
    for prefix, expected_suffix in pmm._SPORT_ABBREV_SUFFIX.items():
        head = prefix.lower()
        assert pmm._resolve_ticker_sport_head_cached(head) == pmm._resolve_ticker_sport_head(head)
        # Also verify hyphen-free ticker lookup returns one valid prefix match
        assert pmm._resolve_ticker_sport_head_cached(head)[0] in set(pmm._SPORT_ABBREV_SUFFIX.values())


def test_named_groups_linear_merge_matches_transitive_chains_and_order():
    def _e(mids, matchup_idx=None):
        return (
            {
                "market_ids": mids,
                "matchup": {"index": matchup_idx} if matchup_idx is not None else None,
            },
            None,
        )

    entries = [
        _e([1]),
        _e([2]),
        _e([3, 4]),
        _e([1, 2]),
        _e([5]),
        _e([4, 6]),
        _e([7], matchup_idx=0),
        _e([8], matchup_idx=0),
    ]
    grouped = eqm._named_groups(entries)
    assert [[item[0]["market_ids"] for item in g] for g in grouped] == [
        [[1], [2], [1, 2]],
        [[5]],
        [[3, 4], [4, 6]],
        [[7], [8]],
    ]


@pytest.mark.asyncio
async def test_poly_parent_sorts_distinct_groups_before_taking_five():
    now = datetime.now(timezone.utc)
    event = SimpleNamespace(
        id=4203,
        sport_id=1,
        sport=SimpleNamespace(key="americanfootball_nfl"),
        home_team_name="Kansas City Chiefs",
        away_team_name="Buffalo Bills",
        home_score=None,
        away_score=None,
        commence_time=now + timedelta(hours=2),
        status="scheduled",
        llm_league="NFL",
        period=None,
        completed_at=None,
        box_score_data=None,
        event_tags=None,
        score_source=None,
        score_observed_at=None,
        espn_id=None,
        __dict__={},
    )
    event.__dict__.update({"llm_league": "NFL", "period": None})
    seen_sub_group_ids: list[list[str]] = []

    async def fake_execute(stmt, *args, **kwargs):
        s = str(stmt)
        if "futures_markets" in s:
            sql_text = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
            if "polymarket_sub_market" in sql_text:
                seen_sub_group_ids.append(list(stmt.compile(dialect=postgresql.dialect()).params.values()))
                return _mock_result(rows=[])
            if "futures_markets.group_id IS NOT NULL" in s:
                return _mock_result(
                    all_rows=[
                        ("polymarket:9",),
                        ("polymarket:2",),
                        ("polymarket:2",),
                        ("polymarket:5",),
                        ("polymarket:1",),
                        ("polymarket:4",),
                        ("polymarket:3",),
                    ]
                )
        if "FROM events" in s and "WHERE events.id =" in s:
            return _mock_result(scalar=event)
        return _mock_result()

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=fake_execute)

    with patch("app.utils.serve_fold_absorbed.serve_fold_absorbed_rows", new_callable=AsyncMock, return_value=[]), \
         patch("app.routes.events.folded_market_read_filters", new_callable=AsyncMock, return_value=({4203}, [True])):
        await events_route._build_game_markets(4203, db)

    assert len(seen_sub_group_ids) == 1
    assert ["polymarket:1", "polymarket:2", "polymarket:3", "polymarket:4", "polymarket:5"] in seen_sub_group_ids[0]


@pytest.mark.asyncio
async def test_opening_quote_validity_l1_expires_untimed_not_timed():
    from app.models.models import FuturesOddsSnapshot, FuturesOutcome

    oqv.clear_opening_validity_cache()
    engine = sa.create_engine("sqlite:///:memory:")
    FuturesOutcome.__table__.create(engine)
    FuturesOddsSnapshot.__table__.create(engine)

    t_snap = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)
    with Session(engine) as s:
        for oid, mid in ((9911, 8811), (9912, 8812)):
            s.execute(
                sa.insert(FuturesOutcome).values(
                    id=oid,
                    market_id=mid,
                    external_id=f"KX-{oid}",
                    name="Player: 1+",
                    current_probability=0.50,
                    opening_probability=Decimal("0.4950"),
                    opening_captured_at=t_snap if oid == 9912 else None,
                )
            )
            s.execute(
                sa.insert(FuturesOddsSnapshot).values(
                    id=oid,
                    outcome_id=oid,
                    bookmaker="kalshi",
                    probability=Decimal("0.4950"),
                    yes_bid=Decimal("0.0000"),
                    yes_ask=Decimal("0.9900"),
                    last_price=None,
                    captured_at=t_snap,
                )
            )
        s.commit()

    markets_map = {
        8811: SimpleNamespace(id=8811, source="kalshi", status="open", market_metadata=None),
        8812: SimpleNamespace(id=8812, source="kalshi", status="open", market_metadata=None),
    }
    o_untimed = SimpleNamespace(
        id=9911, market_id=8811, opening_probability=Decimal("0.4950"), opening_captured_at=None
    )
    o_timed = SimpleNamespace(
        id=9912, market_id=8812, opening_probability=Decimal("0.4950"), opening_captured_at=t_snap
    )

    clock = [1000.0]
    with engine.connect() as conn, patch.object(oqv.time, "monotonic", side_effect=lambda: clock[0]):
        db = _CountingSqliteDb(conn)
        assert await oqv.load_unsupported_opening_ids(db, [o_untimed, o_timed], markets_map) == {9911, 9912}
        after_warm = db.calls

        # Halfway through the untimed TTL: both still hit L1 with 0 SQL.
        clock[0] = 1000.0 + (oqv._UNTIMED_OPENING_VALIDITY_L2_TTL_SECONDS / 2)
        assert await oqv.load_unsupported_opening_ids(db, [o_untimed, o_timed], markets_map) == {9911, 9912}
        assert db.calls == after_warm

        # Past untimed TTL: timed remains cached in L1 (0 SQL), untimed expires and re-queries DB.
        clock[0] = 1000.0 + oqv._UNTIMED_OPENING_VALIDITY_L2_TTL_SECONDS + 1.0
        assert await oqv.load_unsupported_opening_ids(db, [o_timed], markets_map) == {9912}
        assert db.calls == after_warm
        assert await oqv.load_unsupported_opening_ids(db, [o_untimed], markets_map) == {9911}
        assert db.calls > after_warm


@pytest.mark.asyncio
async def test_prefilter_checks_kept_ordinary_leg_when_sibling_graded_empty_book():
    now = datetime.now(timezone.utc)
    event = SimpleNamespace(
        id=4204,
        sport_id=1,
        sport=SimpleNamespace(key="basketball_nba"),
        home_team_name="Boston Celtics",
        away_team_name="Miami Heat",
        home_score=None,
        away_score=None,
        commence_time=now + timedelta(hours=3),
        status="scheduled",
        llm_league="NBA",
        period=None,
        game_clock=None,
        completed_at=None,
        box_score_data=None,
        event_tags=None,
        score_source=None,
        score_observed_at=None,
        espn_id=None,
    )
    m_mix = SimpleNamespace(
        id=201,
        source="kalshi",
        external_id="KXNBATOTAL-26DEC14BOSMIA",
        name="Heat at Celtics: Total Points",
        status="open",
        event_id=4204,
        category="game_prop",
        market_type=None,
        mutually_exclusive=False,
        volume=100.0,
        group_id=None,
        group_type=None,
        market_metadata=None,
        settled_at=None,
        last_updated=now,
    )
    # Empty-book midpoint leg graded winner on an unstarted game: market-level
    # `_settled_market_prices_an_unstarted_game` is True on all legs, False on kept legs.
    o_graded_empty = SimpleNamespace(
        id=2001,
        market_id=201,
        name="Over 299.5",
        current_probability=0.50,
        current_yes_bid=0.0,
        current_yes_ask=1.0,
        opening_probability=0.50,
        opening_captured_at=now - timedelta(hours=1),
        resolution_source=None,
        is_winner=True,
        last_updated=now,
        price_changed_at=now,
    )
    o_ordinary = SimpleNamespace(
        id=2002,
        market_id=201,
        name="Over 215.5",
        current_probability=0.55,
        current_yes_bid=0.53,
        current_yes_ask=0.57,
        opening_probability=0.49,
        opening_captured_at=now - timedelta(hours=1),
        resolution_source=None,
        is_winner=None,
        last_updated=now,
        price_changed_at=now,
    )
    assert events_route._settled_market_prices_an_unstarted_game(
        event, m_mix, [o_graded_empty, o_ordinary], now
    ) is True
    assert events_route._settled_market_prices_an_unstarted_game(
        event, m_mix, [o_ordinary], now
    ) is False

    seen_checked_ids: list[int] = []

    async def fake_loader(db, outs, mmap):
        seen_checked_ids.extend(o.id for o in outs)
        return {o.id for o in outs}

    async def fake_execute(stmt, *args, **kwargs):
        s = str(stmt)
        if "FROM events" in s and "WHERE events.id =" in s:
            return _mock_result(scalar=event)
        if "FROM futures_outcomes" in s:
            return _mock_result(rows=[o_graded_empty, o_ordinary])
        if "futures_markets.group_id IS NOT NULL" in s:
            return _mock_result(all_rows=[])
        if "FROM futures_markets" in s and "futures_markets.event_id" in s:
            return _mock_result(rows=[m_mix])
        return _mock_result()

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=fake_execute)

    with patch("app.utils.serve_fold_absorbed.serve_fold_absorbed_rows", new_callable=AsyncMock, return_value=[]), \
         patch("app.routes.events.folded_market_read_filters", new_callable=AsyncMock, return_value=({4204}, [True])), \
         patch("app.routes.events.load_unsupported_opening_ids", side_effect=fake_loader):
        payload, _, _ = await events_route._build_game_markets(4204, db)

    assert seen_checked_ids == [2002]
    rows = [
        r
        for v in payload.values()
        if isinstance(v, list)
        for r in v
        if isinstance(r, dict)
    ]
    ordinary_rows = [
        r for r in rows if 2002 in (r.get("contributor_outcome_ids") or ())
    ]
    assert ordinary_rows
    assert ordinary_rows[0].get("opening_probability") is None
    assert ordinary_rows[0].get("over_opening_probability") is None


@pytest.mark.asyncio
async def test_player_props_and_props_script_tiebreak_deterministically_across_two_reads():
    """Equal-probability / equal-threshold prop ties keep identical order across reads (#14341)."""
    now = datetime(2025, 2, 1, 18, 0, tzinfo=timezone.utc)
    event = SimpleNamespace(
        id=4205,
        sport_id=2,
        sport=SimpleNamespace(key="basketball_nba"),
        home_team_name="Boston Celtics",
        away_team_name="New York Knicks",
        home_score=None,
        away_score=None,
        commence_time=now + timedelta(hours=2),
        status="scheduled",
        llm_league="NBA",
        period=None,
        game_clock=None,
        completed_at=None,
        box_score_data=None,
        event_tags=None,
        score_source=None,
        score_observed_at=None,
        espn_id=None,
    )

    def _mkt(mid: int, name: str, ext: str, *, source: str = "kalshi"):
        return SimpleNamespace(
            id=mid,
            event_id=4205,
            sport_id=2,
            name=name,
            external_id=ext,
            source=source,
            category="player_prop",
            market_type=None,
            mutually_exclusive=False,
            volume=100.0,
            status="open",
            group_id=None,
            group_type=None,
            commence_time=now + timedelta(hours=2),
            market_metadata=None,
            opening_captured_at=now - timedelta(hours=2),
            settled_at=None,
            last_updated=now,
        )

    def _out(oid: int, mid: int, name: str, prob: float):
        return SimpleNamespace(
            id=oid,
            market_id=mid,
            name=name,
            current_probability=prob,
            current_yes_bid=round(prob - 0.02, 2),
            current_yes_ask=round(prob + 0.02, 2),
            opening_probability=prob,
            opening_captured_at=now - timedelta(hours=1),
            resolution_source=None,
            is_winner=None,
            last_updated=now,
            price_changed_at=now,
        )

    # Multi-market + multi-outcome NBA player props where probabilities tie
    # inside a market (401 vs 402 at 0.52), non-tied probabilities keep their
    # descending order within a market (404 at 0.72 before 403 at 0.52), and
    # reverse DB scan order must still yield identical `player_props` and
    # `props_script` ordering across two reads. Also test step 9b Kalshi/Kalshi
    # same-key tiebreak choosing lowest `_market_id`.
    m1 = _mkt(301, "Knicks vs Celtics: Player Points", "KXNBAPTS-25FEB01-M1")
    m2 = _mkt(302, "Knicks vs Celtics: Player Rebounds", "KXNBAREB-25FEB01-M2")
    m3 = _mkt(303, "Knicks vs Celtics: Player Rebounds", "KXNBAREB-25FEB01-M3")
    markets_asc = [m1, m2, m3]
    outcomes_raw = [
        _out(401, 301, "Jalen Brunson: 25+", 0.52),
        _out(402, 301, "Mikal Bridges: 20+", 0.52),
        _out(403, 302, "Karl-Anthony Towns: 10+", 0.52),
        _out(404, 302, "Jayson Tatum: 8+", 0.72),
        _out(405, 303, "Karl-Anthony Towns: 10+", 0.52),
    ]

    captured_sql: list[str] = []

    def _make_db(*, reverse_scan: bool):
        async def fake_execute(stmt, *args, **kwargs):
            s = str(stmt.compile(dialect=postgresql.dialect()))
            if "FROM events" in s and "WHERE events.id =" in s:
                return _mock_result(scalar=event)
            if "futures_markets.group_id IS NOT NULL" in s:
                return _mock_result(all_rows=[])
            if "FROM futures_markets" in s:
                captured_sql.append(s)
                rows = list(reversed(markets_asc)) if reverse_scan else list(markets_asc)
                if "ORDER BY futures_markets.id ASC" in s:
                    rows.sort(key=lambda m: m.id)
                return _mock_result(rows=rows)
            if "FROM futures_outcomes" in s:
                captured_sql.append(s)
                rows = list(reversed(outcomes_raw)) if reverse_scan else list(outcomes_raw)
                if "ORDER BY futures_outcomes.current_probability DESC NULLS LAST, futures_outcomes.id ASC" in s:
                    rows.sort(key=lambda o: (-o.current_probability, o.id))
                elif "ORDER BY futures_outcomes.current_probability DESC NULLS LAST" in s:
                    rows.sort(key=lambda o: -o.current_probability)
                return _mock_result(rows=rows)
            if "FROM teams" in s:
                return _mock_result(all_rows=[])
            return _mock_result()

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=fake_execute)
        return db

    with patch("app.utils.serve_fold_absorbed.serve_fold_absorbed_rows", new_callable=AsyncMock, return_value=[]), \
         patch("app.routes.events.folded_market_read_filters", new_callable=AsyncMock, return_value=({4205}, [True])), \
         patch("app.routes.events.load_unsupported_opening_ids", new_callable=AsyncMock, return_value=set()):
        payload_1, _, _ = await events_route._build_game_markets(4205, _make_db(reverse_scan=False))
        payload_2, _, _ = await events_route._build_game_markets(4205, _make_db(reverse_scan=True))

    assert payload_1["player_props"], "expected player_props in test payload"
    assert payload_1["props_script"], "expected props_script in test payload"
    assert payload_1["player_props"] == payload_2["player_props"]
    assert payload_1["props_script"] == payload_2["props_script"]

    # Within market 301 (equal prob 0.52): 401 precedes 402 by id ASC.
    # Within market 302 (0.72 vs 0.52): 404 precedes 403 by current_probability DESC.
    # Deduped KAT Rebounds keeps representative _market_id=302 (< 303).
    assert [row["outcome_name"] for row in payload_1["player_props"]] == [
        "Jalen Brunson: 25+",
        "Mikal Bridges: 20+",
        "Jayson Tatum: 8+",
        "Karl-Anthony Towns: 10+",
    ]
    assert [row["label"] for row in payload_1["props_script"]] == [
        "Jalen Brunson: 25+",
        "Mikal Bridges: 20+",
        "Jayson Tatum: 8+",
        "Karl-Anthony Towns: 10+",
    ]
    kat_row = payload_1["player_props"][-1]
    assert kat_row["_market_id"] == 302
    assert kat_row["contributor_outcome_ids"] == [403, 405]

    market_queries = [s for s in captured_sql if "FROM futures_markets" in s]
    outcome_queries = [
        s for s in captured_sql
        if "FROM futures_outcomes" in s and "futures_outcomes.market_id IN" in s
    ]
    assert market_queries and all("ORDER BY futures_markets.id ASC" in s for s in market_queries)
    assert outcome_queries and all(
        "ORDER BY futures_outcomes.current_probability DESC NULLS LAST, futures_outcomes.id ASC" in s
        for s in outcome_queries
    )

