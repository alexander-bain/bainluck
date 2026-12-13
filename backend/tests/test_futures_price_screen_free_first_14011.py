"""#14011 PR 2 — Free-arms-first price screen parity, wave reuse, and wave sizing tests."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.routes import futures as futures_route
from app.routes import prop_families as prop_families_route
from app.routes import user as user_route
from app.utils import futures_price_screen as fps
from app.utils import team_futures_shared_cache as sc_mod
from app.utils.futures_unsupported_price import EXCLUSIVITY_PROVED_RELATIONS
from tests.test_team_futures_part2_13762 import _FakeAsyncRedis, _coro_val, _fake_real_pg_db, _route_pg_sql
from tests.test_team_futures_perf_13552 import _build_pg_session, _market, _outcome

pytestmark = pytest.mark.asyncio

_EXCLUSIVE_META = {
    "shape": {
        "exhaustive": True,
        "expected_winners": 1,
        "outcome_relation": sorted(EXCLUSIVITY_PROVED_RELATIONS)[0],
    }
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _board(
    mid: int,
    source: str,
    outcomes: list[SimpleNamespace],
    *,
    status: str = "open",
    market_type: str | None = "field",
    market_metadata: dict | None = None,
    updated_at: datetime | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=mid,
        source=source,
        external_id=f"EXT-{mid}",
        status=status,
        event_id=None,
        market_type=market_type,
        market_metadata=market_metadata if market_metadata is not None else _EXCLUSIVE_META,
        updated_at=updated_at or _now(),
        name=f"Board {mid}",
        outcomes=outcomes,
    )


def _leg(
    oid: int,
    mid: int,
    *,
    prob: float,
    bid: float | None,
    ask: float | None,
    res_source: str | None = None,
    is_winner: bool = False,
    vol_24h: float | None = 0.0,
    stamp: datetime | None = None,
) -> SimpleNamespace:
    ts = stamp or _now()
    return SimpleNamespace(
        id=oid,
        market_id=mid,
        name=f"Leg {oid}",
        current_probability=prob,
        current_yes_bid=bid,
        current_yes_ask=ask,
        resolution_source=res_source,
        is_winner=is_winner,
        volume_24h=vol_24h,
        volume_24h_at=ts if vol_24h is not None else None,
        last_updated=ts,
    )


async def _old_order_batched(db, markets, *, kalshi_trades_fn, venue_rows_fn):
    unsupported_candidates = {}
    midpoint_candidates = {}
    kalshi_ids = []
    venue_ids = {}
    for m in markets:
        u = fps._unsupported_price_candidates(m)
        mp = fps._refuted_midpoint_candidates(m)
        if u:
            unsupported_candidates[m.id] = u
            kalshi_ids.extend(o.id for o in u)
        if mp:
            midpoint_candidates[m.id] = mp
            v = (m.source or "").strip().lower()
            venue_ids.setdefault(v, []).extend(o.id for o in mp)
    latest_kalshi = await kalshi_trades_fn(db, sorted(set(kalshi_ids))) if kalshi_ids else {}
    venue_rows = {}
    for v, oids in venue_ids.items():
        venue_rows[v] = await venue_rows_fn(db, v, sorted(set(oids)))
    out = {}
    for m in markets:
        ids = set()
        if m.id in unsupported_candidates:
            ids |= fps._unsupported_price_verdicts(m, unsupported_candidates[m.id], latest_kalshi)
        if m.id in midpoint_candidates:
            v = (m.source or "").strip().lower()
            ids |= fps._refuted_midpoint_verdicts(
                m,
                midpoint_candidates[m.id],
                fps._closest_trade_by_outcome(midpoint_candidates[m.id], venue_rows.get(v, [])),
            )
        ids |= fps._book_refuted_outcome_ids(m)
        ids |= fps._empty_book_outcome_ids(m)
        ids |= fps.zero_bid_outcome_ids(m)
        ids |= fps._unlocated_in_broken_field_outcome_ids(m, ids)
        ids |= fps._unsupported_head_outcome_ids(m, ids)
        out[m.id] = ids
    return out


async def _old_order_single(db, market):
    ids = await futures_route._unsupported_price_outcome_ids(db, market)
    ids |= await futures_route._refuted_midpoint_outcome_ids(db, market)
    ids |= futures_route._book_refuted_outcome_ids(market)
    ids |= futures_route._empty_book_outcome_ids(market)
    ids |= fps.zero_bid_outcome_ids(market)
    ids |= futures_route._unlocated_in_broken_field_outcome_ids(market, ids)
    ids |= futures_route._unsupported_head_outcome_ids(market, ids)
    return ids


async def test_free_first_matches_old_order_on_both_callers_and_skips_free_snapshot_reads():
    """Old order vs free-first produces identical verdicts on batched and per-market callers and skips snapshot reads on free-refused legs."""
    now = _now()

    # Board 1 (Kalshi): overlaps between zero_bid, empty_book, book_refuted, snapshot-only unsupported, plus field arms 6 & 7.
    b1 = _board(
        101,
        "kalshi",
        [
            # 1001: zero bid + wide ask -> zero_bid AND unsupported_price_candidates AND midpoint candidate -> skipped from snapshot read
            _leg(1001, 101, prob=0.45, bid=0.0, ask=0.90, vol_24h=0.0, stamp=now),
            # 1002: empty book midpoint (0.02/0.98 -> 0.50) -> empty_book AND unsupported_price_candidates -> skipped from snapshot read
            _leg(1002, 101, prob=0.50, bid=0.02, ask=0.98, vol_24h=None, stamp=now),
            # 1003: price outside bid/ask spread -> book_refuted AND unsupported_price_candidates -> skipped from snapshot read
            _leg(1003, 101, prob=0.80, bid=0.10, ask=0.20, vol_24h=10.0, stamp=now),
            # 1004: supported live favourite (has bid+volume)
            _leg(1004, 101, prob=0.40, bid=0.38, ask=0.42, vol_24h=500.0, stamp=now),
            # 1005: unsupported ask with zero volume & positive bid (needs snapshot trade lookup; trade absent -> withheld)
            _leg(1005, 101, prob=0.55, bid=0.05, ask=0.55, vol_24h=0.0, stamp=now),
            # 1006: unlocated in broken field / above supported head once 1004 heads the surviving field
            _leg(1006, 101, prob=0.42, bid=0.01, ask=0.95, vol_24h=0.0, stamp=now),
        ],
    )
    # Board 2 (Polymarket): empty_book midpoint overlaps _refuted_midpoint_candidates, plus snapshot-refuted leg & survivors triggering Arms 6 & 7.
    b2 = _board(
        102,
        "polymarket",
        [
            _leg(2001, 102, prob=0.50, bid=0.02, ask=0.98, vol_24h=0.0, stamp=now),
            _leg(2002, 102, prob=0.49, bid=0.20, ask=0.78, vol_24h=50.0, stamp=now),
            _leg(2003, 102, prob=0.30, bid=0.28, ask=0.32, vol_24h=500.0, stamp=now),
            _leg(2004, 102, prob=0.30, bid=0.28, ask=0.32, vol_24h=500.0, stamp=now),
        ],
    )
    # Board 3 (Kalshi graded board): settled legs remain exempt from free and snapshot arms.
    b3 = _board(
        103,
        "kalshi",
        [
            _leg(3001, 103, prob=1.0, bid=0.0, ask=0.0, res_source="api_settlement", is_winner=True, vol_24h=0.0, stamp=now),
            _leg(3002, 103, prob=0.0, bid=0.0, ask=0.0, res_source="api_settlement", is_winner=False, vol_24h=0.0, stamp=now),
        ],
    )
    # Board 4 (Kalshi broken field where Arm 6 triggers ONLY before removing 4001 -> after removing free 4001, Arm 6 must NOT fire on 4004).
    b4 = _board(
        104,
        "kalshi",
        [
            _leg(4001, 104, prob=0.90, bid=0.40, ask=0.60, vol_24h=0.0, stamp=now),
            _leg(4002, 104, prob=0.58, bid=0.55, ask=0.60, vol_24h=100.0, stamp=now),
            _leg(4003, 104, prob=0.35, bid=0.33, ask=0.37, vol_24h=100.0, stamp=now),
            _leg(4004, 104, prob=0.62, bid=0.01, ask=0.90, vol_24h=100.0, stamp=now),
        ],
    )
    # Board 5 (ungraded resolved Kalshi board where Arms 6 & 7 fire on survivor 5004 after free 5001 is removed).
    b5 = _board(
        105,
        "kalshi",
        [
            _leg(5001, 105, prob=0.50, bid=0.02, ask=0.98, vol_24h=0.0, stamp=now),
            _leg(5002, 105, prob=0.58, bid=0.55, ask=0.60, vol_24h=100.0, stamp=now),
            _leg(5003, 105, prob=0.57, bid=0.55, ask=0.59, vol_24h=100.0, stamp=now),
            _leg(5004, 105, prob=0.62, bid=0.0, ask=0.90, vol_24h=0.0, stamp=now),
        ],
        status="resolved",
    )

    kalshi_trade_map = {1005: None}  # no trade; 1001..1003 must not even be queried
    venue_rows_map = {
        "polymarket": [(2002, 0.01)],  # snapshot refutes 2002; 2001 already caught by empty_book
        "kalshi": [],
    }
    recorded_kalshi_queries: list[list[int]] = []
    recorded_venue_queries: list[tuple[str, list[int]]] = []

    async def fake_kalshi_trades(_db, oids: list[int]):
        recorded_kalshi_queries.append(list(oids))
        return {oid: kalshi_trade_map[oid] for oid in oids if oid in kalshi_trade_map}

    async def fake_venue_rows(_db, venue: str, oids: list[int]):
        recorded_venue_queries.append((venue, list(oids)))
        rows = venue_rows_map.get(venue, [])
        oid_set = set(oids)
        return [(oid, px) for oid, px in rows if oid in oid_set]

    boards = [b1, b2, b3, b4, b5]
    dummy_db = object()

    old_batched = await _old_order_batched(
        dummy_db,
        boards,
        kalshi_trades_fn=fake_kalshi_trades,
        venue_rows_fn=fake_venue_rows,
    )
    old_queried_kalshi = {oid for batch in recorded_kalshi_queries for oid in batch}
    old_queried_kalshi_mid = {
        oid for venue, batch in recorded_venue_queries if venue == "kalshi" for oid in batch
    }
    assert 1001 in old_queried_kalshi and 1002 in old_queried_kalshi_mid
    recorded_kalshi_queries.clear()
    recorded_venue_queries.clear()

    with patch.object(fps, "_newest_kalshi_trades", fake_kalshi_trades), patch.object(
        fps, "_newest_venue_trade_rows", fake_venue_rows
    ), patch.object(futures_route, "_newest_kalshi_trades", fake_kalshi_trades), patch.object(
        futures_route, "_newest_venue_trade_rows", fake_venue_rows
    ):
        new_batched = await fps.withheld_price_outcome_ids_for_markets(dummy_db, boards)
        assert new_batched == old_batched
        assert {3001, 3002}.isdisjoint(new_batched[103])
        assert new_batched[104] == {4001}
        assert {5001, 5004}.issubset(new_batched[105])

        # Batched snapshot reads omitted all free-refused legs (1001, 1002, 1003, 2001, 4001, 5001).
        queried_kalshi = {oid for batch in recorded_kalshi_queries for oid in batch} | {
            oid for venue, batch in recorded_venue_queries if venue == "kalshi" for oid in batch
        }
        queried_poly = {
            oid for venue, batch in recorded_venue_queries if venue == "polymarket" for oid in batch
        }
        assert {1001, 1002, 1003, 4001, 5001}.isdisjoint(queried_kalshi)
        assert 2001 not in queried_poly
        assert 1005 in queried_kalshi
        assert 2002 in queried_poly

        # Per-market caller `_withheld_price_outcome_ids`: exact parity with old order + free-leg skip.
        for b in boards:
            recorded_kalshi_queries.clear()
            recorded_venue_queries.clear()
            old_one = await _old_order_single(dummy_db, b)
            recorded_kalshi_queries.clear()
            recorded_venue_queries.clear()
            new_one = await futures_route._withheld_price_outcome_ids(dummy_db, b)
            assert new_one == old_one
            assert new_one == new_batched[b.id]
            free_ids = fps.free_per_leg_withheld_outcome_ids(b)
            for batch in recorded_kalshi_queries:
                assert free_ids.isdisjoint(batch)
            for _v, batch in recorded_venue_queries:
                assert free_ids.isdisjoint(batch)


async def test_load_pg_screen_wave_reuses_preloaded_markets_and_falls_back_when_updated_at_missing():
    """`_load_pg_screen_wave` skips SELECT FROM futures_markets when preloaded metadata is complete."""
    now = _now()
    m_complete = SimpleNamespace(
        id=501,
        source="kalshi",
        external_id="K-501",
        status="open",
        event_id=None,
        market_type="championship",
        market_metadata=None,
        updated_at=now,
        name="Market 501",
    )
    # Simulates an older v1 deserialized award namespace without `updated_at`.
    m_legacy = SimpleNamespace(
        id=502,
        source="kalshi",
        external_id="K-502",
        status="open",
        event_id=None,
        market_type="award",
        market_metadata=None,
        name="Legacy Market 502",
    )
    executed_sql: list[str] = []

    class _Res:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return list(self._rows)

    class _FakeDB:
        async def execute(self, stmt, *_a, **_k):
            sql = str(stmt)
            executed_sql.append(sql)
            if "FROM futures_markets" in sql:
                return _Res(
                    [(502, "kalshi", "K-502", "open", None, "award", None, now, "Legacy Market 502")]
                )
            return _Res(
                [
                    (5011, 501, 0.4, 0.39, 0.41, None, False, 100.0, now, now, "K-501-YES"),
                    (5021, 502, 0.2, 0.19, 0.21, None, False, 100.0, now, now, "K-502-YES"),
                ]
            )

    # All complete -> zero queries on futures_markets
    res_reuse = await user_route._load_pg_screen_wave(
        _FakeDB(), [501], preloaded_markets={501: m_complete}
    )
    assert len(res_reuse) == 1 and res_reuse[0].id == 501 and res_reuse[0].updated_at == now
    assert res_reuse[0].outcomes[0].external_id == "K-501-YES"
    assert not any("FROM futures_markets" in s for s in executed_sql)
    assert any("FROM futures_outcomes" in s for s in executed_sql)

    # Missing `updated_at` on 502 triggers fallback query for 502 only
    executed_sql.clear()
    res_mixed = await user_route._load_pg_screen_wave(
        _FakeDB(), [501, 502], preloaded_markets={501: m_complete, 502: m_legacy}
    )
    assert {m.id for m in res_mixed} == {501, 502}
    fm_sqls = [s for s in executed_sql if "FROM futures_markets" in s]
    assert len(fm_sqls) == 1


async def test_free_arm_skip_respects_cache_soundness_and_multi_team_wave_topup(monkeypatch):
    """Free-arm skip avoids snapshot screen when matched legs are zero-bid, obeys all-outcomes cache soundness, and tops up partial focus waves."""
    user_route._award_outcomes_cache.clear()
    user_route._team_futures_cache.clear()
    user_route._shared_team_futures_cache.clear()
    sc_mod.clear_team_futures_shared_cache()

    fake_redis = _FakeAsyncRedis()
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    monkeypatch.setattr(sc_mod, "get_shared_async_redis", lambda: _coro_val(fake_redis))

    now = _now()
    # Board 901: Boston's leg (9011) is zero-bid, opponent leg (9012) is NOT free-refused -> skip snapshots AND do NOT cache mkt_screen.
    m901 = SimpleNamespace(
        id=901,
        source="kalshi",
        external_id="KX-901",
        sport_id=1,
        event_id=None,
        name="Partial Zero-Bid Board",
        llm_sport_category="basketball",
        market_tier=1,
        market_type="championship",
        status="open",
        resolution_date=None,
        canonical_market_key=None,
        market_metadata=None,
        updated_at=now,
    )
    o9011 = SimpleNamespace(
        id=9011,
        market_id=901,
        external_id="KX-901-BOS",
        name="Boston Celtics",
        team_id=100,
        current_probability=0.45,
        probability_change_24h=0.0,
        current_yes_bid=0.0,
        current_yes_ask=0.45,
        rank=1,
        is_winner=False,
        resolution_source=None,
        volume_24h=0.0,
        volume_24h_at=now,
        last_updated=now,
    )
    # Board 902: ALL legs zero-bid -> skip snapshots AND DO cache mkt_screen.
    m902 = SimpleNamespace(**{**m901.__dict__, "id": 902, "external_id": "KX-902", "name": "All Zero-Bid Board"})
    o9021 = SimpleNamespace(**{**o9011.__dict__, "id": 9021, "market_id": 902, "external_id": "KX-902-BOS"})

    db = _fake_real_pg_db(
        _route_pg_sql(
            fk_market_ids=[901, 902],
            q1_rows=[(o9011, m901, "basketball_nba"), (o9021, m902, "basketball_nba")],
            wave_markets={},  # proves preloaded markets avoid futures_markets queries in _load_pg_screen_wave
            wave_outcomes={
                901: [
                    (9011, 901, 0.45, 0.0, 0.45, None, False, 0.0, now, now),
                    (9012, 901, 0.55, 0.54, 0.56, None, False, 500.0, now, now),
                ],
                902: [
                    (9021, 902, 0.45, 0.0, 0.45, None, False, 0.0, now, now),
                    (9022, 902, 0.55, 0.0, 0.55, None, False, 0.0, now, now),
                ],
            },
            fleet_now=now,
        )
    )
    called_batched = AsyncMock(return_value={})
    with patch.object(futures_route, "withheld_price_outcome_ids_for_markets", called_batched), patch.object(
        user_route, "_CANONICAL_WITHHELD_PRICE_FN", called_batched
    ):
        res = await user_route._query_team_futures([100], db, limit=20)
    assert res["items"] == []
    assert called_batched.await_count == 0
    assert "team_futures:mkt_screen:v1:901" not in fake_redis.data
    assert "team_futures:mkt_screen:v1:902" in fake_redis.data

    # Multi-team partial focus wave top-up respects `_SCREEN_WAVE_SIZE` and matches full scan.
    teams = [
        SimpleNamespace(
            id=tid,
            name=f"Club {tid}",
            sport_id=1,
            espn_id=str(tid),
            logo_url_small=None,
            logo_url=None,
            primary_color=None,
            alternate_names=None,
            roster_players=None,
        )
        for tid in (1, 2, 3)
    ]
    mkts = []
    for tid in (1, 2, 3):
        for j in range(10):
            mid = tid * 100 + j
            prob = round(0.80 - j * 0.03, 4)
            mkts.append(
                _market(
                    mid,
                    f"Prop {mid}",
                    [_outcome(mid * 10, mid, f"Club {tid}", prob, stamp=now, team_id=tid)],
                    updated_at=now,
                    source="polymarket",
                )
            )
    fk_rows = [(m.outcomes[0], m, "basketball_nba") for m in mkts]
    db_wave, _, wave_calls = _build_pg_session(teams=teams, fk_rows=fk_rows, markets=mkts, fleet_stamp=now)
    db_full, _, _ = _build_pg_session(teams=teams, fk_rows=fk_rows, markets=mkts, fleet_stamp=now)

    orig_wave = user_route._SCREEN_WAVE_SIZE
    try:
        user_route._SCREEN_WAVE_SIZE = 12
        with patch.object(prop_families_route, "_board_staleness_withheld", AsyncMock(return_value=set())):
            res_w = await user_route._query_team_futures([1, 2, 3], db_wave, limit=18)
        user_route._SCREEN_WAVE_SIZE = 1000
        with patch.object(prop_families_route, "_board_staleness_withheld", AsyncMock(return_value=set())):
            res_f = await user_route._query_team_futures([1, 2, 3], db_full, limit=18)
    finally:
        user_route._SCREEN_WAVE_SIZE = orig_wave

    assert res_w == res_f
    assert len(res_w["items"]) == 18
    assert all(len(w) == 12 for w in wave_calls[:2])


async def test_only_outcome_ids_by_market_scopes_non_exclusive_and_skips_exclusive():
    """#14011 PR 3: non-exclusive boards query snapshots only for matched team outcomes; exclusive boards stay full."""
    now = _now()
    non_excl_meta = {"shape": {"exhaustive": False, "expected_winners": 1, "outcome_relation": "independent"}}
    m_non_excl = _board(
        601,
        "polymarket",
        [
            # Midpoint candidates on a non-exclusive Polymarket board
            _leg(6011, 601, prob=0.49, bid=0.20, ask=0.78, vol_24h=50.0, stamp=now),
            _leg(6012, 601, prob=0.49, bid=0.20, ask=0.78, vol_24h=50.0, stamp=now),
            _leg(6013, 601, prob=0.49, bid=0.20, ask=0.78, vol_24h=50.0, stamp=now),
            _leg(6014, 601, prob=0.25, bid=0.23, ask=0.27, vol_24h=500.0, stamp=now),
        ],
        market_type="prop",
        market_metadata=non_excl_meta,
    )
    m_excl = _board(
        602,
        "kalshi",
        [
            _leg(6021, 602, prob=0.40, bid=0.38, ask=0.42, vol_24h=500.0, stamp=now),
            _leg(6022, 602, prob=0.55, bid=0.05, ask=0.55, vol_24h=0.0, stamp=now),
            _leg(6023, 602, prob=0.42, bid=0.01, ask=0.95, vol_24h=0.0, stamp=now),
        ],
        market_type="field",
        market_metadata=_EXCLUSIVE_META,
    )

    kalshi_trade_map = {6022: None}
    venue_rows_map = {"polymarket": [(6011, 0.49), (6012, 0.01), (6013, 0.01)]}
    recorded_queries: list[tuple[str, list[int]]] = []

    async def fake_kalshi_trades(_db, oids):
        recorded_queries.append(("kalshi", list(oids)))
        return {oid: kalshi_trade_map[oid] for oid in oids if oid in kalshi_trade_map and kalshi_trade_map[oid] is not None}

    async def fake_venue_rows(_db, venue, oids):
        recorded_queries.append((venue, list(oids)))
        return [row for row in venue_rows_map.get(venue, ()) if row[0] in set(oids)]

    partial_mids: set[int] = set()
    with patch.object(fps, "_newest_kalshi_trades", fake_kalshi_trades), patch.object(
        fps, "_newest_venue_trade_rows", fake_venue_rows
    ):
        unscoped = await fps.withheld_price_outcome_ids_for_markets(SimpleNamespace(), [m_non_excl, m_excl])
        recorded_queries.clear()
        scoped = await fps.withheld_price_outcome_ids_for_markets(
            SimpleNamespace(),
            [m_non_excl, m_excl],
            only_outcome_ids_by_market={601: {6011}, 602: {6021}},
            partial_market_ids_out=partial_mids,
        )

    assert (6011 in scoped[601]) is (6011 in unscoped[601])
    assert scoped[602] == unscoped[602]
    assert partial_mids == {601}
    assert recorded_queries == [("kalshi", [6022]), ("polymarket", [6011])]


async def test_query_team_futures_skips_redis_screen_cache_for_partial_non_exclusive_only(monkeypatch):
    """#14011 PR 3: partial non-exclusive board verdicts never write to shared Redis screen cache; full/exclusive boards do."""
    user_route._team_futures_cache.clear()
    user_route._shared_team_futures_cache.clear()
    user_route._award_outcomes_cache.clear()
    sc_mod.clear_team_futures_shared_cache()

    fake_redis = _FakeAsyncRedis()
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:56379/0")
    monkeypatch.setattr(sc_mod, "get_shared_async_redis", lambda: _coro_val(fake_redis))

    now = _now()
    non_excl_meta = {"shape": {"exhaustive": False, "expected_winners": 1, "outcome_relation": "independent"}}
    m951 = SimpleNamespace(
        id=951,
        source="polymarket",
        external_id="PM-951",
        sport_id=1,
        event_id=None,
        name="Non-Exclusive Multi-Leg Prop",
        llm_sport_category="basketball",
        market_tier=1,
        market_type="prop",
        status="open",
        resolution_date=None,
        canonical_market_key=None,
        market_metadata=non_excl_meta,
        updated_at=now,
    )
    o9511 = SimpleNamespace(
        id=9511,
        market_id=951,
        external_id="PM-951-BOS",
        name="Boston Celtics",
        team_id=100,
        current_probability=0.55,
        probability_change_24h=0.0,
        current_yes_bid=0.54,
        current_yes_ask=0.56,
        rank=1,
        is_winner=False,
        resolution_source=None,
        volume_24h=500.0,
        volume_24h_at=now,
        last_updated=now,
    )
    m952 = SimpleNamespace(
        **{**m951.__dict__, "id": 952, "source": "kalshi", "external_id": "KX-952", "name": "Exclusive Board", "market_type": "field", "market_metadata": _EXCLUSIVE_META}
    )
    o9521 = SimpleNamespace(**{**o9511.__dict__, "id": 9521, "market_id": 952, "external_id": "KX-952-BOS"})

    db = _fake_real_pg_db(
        _route_pg_sql(
            fk_market_ids=[951, 952],
            q1_rows=[(o9511, m951, "basketball_nba"), (o9521, m952, "basketball_nba")],
            wave_markets={},
            wave_outcomes={
                951: [
                    (9511, 951, 0.55, 0.54, 0.56, None, False, 500.0, now, now),
                    # Unmatched opponent leg is a midpoint candidate -> skipped on non-exclusive scope
                    (9512, 951, 0.49, 0.20, 0.78, None, False, 50.0, now, now),
                ],
                952: [
                    (9521, 952, 0.55, 0.54, 0.56, None, False, 500.0, now, now),
                    (9522, 952, 0.45, 0.44, 0.46, None, False, 500.0, now, now),
                ],
            },
            fleet_now=now,
        )
    )
    from app.routes import futures as futures_route

    scoped_calls: list[dict[int, set[int]] | None] = []
    orig_screen_fn = futures_route.withheld_price_outcome_ids_for_markets

    async def _spy_screen(db_arg, mkts_arg, **kwargs):
        scoped_calls.append(kwargs.get("only_outcome_ids_by_market"))
        return await orig_screen_fn(db_arg, mkts_arg, **kwargs)

    # Set both attributes identically so _apply_free_skip stays active on the route.
    monkeypatch.setattr(futures_route, "withheld_price_outcome_ids_for_markets", _spy_screen)
    monkeypatch.setattr(user_route, "_CANONICAL_WITHHELD_PRICE_FN", _spy_screen)
    res = await user_route._query_team_futures([100], db, limit=20)
    assert {it["market_id"] for it in res["items"]} == {951, 952}
    assert len(scoped_calls) == 1
    assert scoped_calls[0] is not None
    assert 951 in scoped_calls[0]
    assert 952 not in scoped_calls[0]
    assert "team_futures:mkt_screen:v1:951" not in fake_redis.data
    assert "team_futures:mkt_screen:v1:952" in fake_redis.data
