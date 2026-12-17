"""Differential, fast-path, and prefetch guard tests for /api/futures/{id}/history (#14074)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles

from app.utils import futures_history_basis as fhb
from app.utils import odds_math
from app.utils import outcome_display as od


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):  # noqa: ANN001
    return "JSON"


def _reference_devigged_consensus_by_time(
    raw_by_time,
    *,
    mutually_exclusive=True,
    field_complete=True,
    incomplete_times=None,
    graded_outcome_ids=(),
    outcome_names=None,
    question=None,
    kalshi_no_bid_by_time=None,
    no_bid_outcome_ids=(),
    omit_over_sum_cap=False,
    incomplete_board_divisor=None,
):
    from app.routes.playoffs import (
        _ALREADY_PROBABILITY_SOURCES,
    )
    from app.utils.ladder_monotonicity import cumulative_outcome_ladder
    from app.utils.odds_math import devig_consensus, remove_vig_nway
    from app.utils.outcome_display import is_over_field_sum_cap, normalize_display_probs

    nonexclusive = mutually_exclusive is not True or bool(
        outcome_names
        and cumulative_outcome_ladder(
            [{"name": name} for name in outcome_names.values()],
            dates=True,
            question=question,
        )
    )
    series = {}
    no_bid_ids = set(no_bid_outcome_ids)
    expected_ids = set(outcome_names or ()) | {
        oid
        for books in raw_by_time.values()
        for column in books.values()
        for oid in column
    }
    expected_ids.difference_update(graded_outcome_ids)
    _sentinel = object()
    prev_book_columns = _sentinel
    prev_complete_instant = None
    prev_no_bid = None
    prev_point = None

    for captured_at, books in raw_by_time.items():
        book_columns = {
            bookmaker: dict(column) for bookmaker, column in books.items() if column
        }
        if not book_columns:
            continue
        present_ids = {
            oid
            for column in book_columns.values()
            for oid, value in column.items()
            if value is not None
        }
        complete_instant = (
            captured_at not in (incomplete_times or set())
            and expected_ids <= (present_ids | no_bid_ids)
        )
        if not complete_instant and incomplete_times is not None:
            incomplete_times.add(captured_at)
        instant_kalshi_no_bid = (
            (kalshi_no_bid_by_time or {}).get(captured_at, {}).get("kalshi", {})
        )
        if (
            prev_book_columns is not _sentinel
            and complete_instant == prev_complete_instant
            and instant_kalshi_no_bid == prev_no_bid
            and book_columns == prev_book_columns
        ):
            if prev_point:
                series[captured_at] = dict(prev_point)
            continue

        eval_columns = book_columns
        if not complete_instant and not nonexclusive:
            eval_columns = {
                bookmaker: column
                for bookmaker, column in book_columns.items()
                if bookmaker in _ALREADY_PROBABILITY_SOURCES
                or remove_vig_nway(column.values()) is not None
            }

        consensus = devig_consensus(
            eval_columns,
            method="mean",
            already_normalized=(
                eval_columns
                if nonexclusive or not complete_instant
                else _ALREADY_PROBABILITY_SOURCES
            ),
        )
        if not consensus:
            prev_book_columns = book_columns
            prev_complete_instant = complete_instant
            prev_no_bid = instant_kalshi_no_bid
            prev_point = None
            continue

        entries = []
        for key, value in consensus.items():
            row = {
                "_key": key,
                "name": (outcome_names or {}).get(key, ""),
                "probability": value,
            }
            if key in instant_kalshi_no_bid and all(
                bookmaker == "kalshi"
                for bookmaker, col in eval_columns.items()
                if key in col
            ):
                row["kalshi_no_bid"] = bool(instant_kalshi_no_bid[key])
            entries.append(row)
        for key in sorted(no_bid_ids - set(consensus)):
            entries.append(
                {
                    "_key": key,
                    "name": (outcome_names or {}).get(key, ""),
                    "probability": None,
                    "kalshi_no_bid": True,
                }
            )
        instant_field_complete = field_complete and complete_instant
        normalize_display_probs(
            entries,
            mutually_exclusive=mutually_exclusive,
            field_complete=instant_field_complete,
            question=question,
            allocate_whole=False,
            cap_over_100=False,
        )
        if omit_over_sum_cap and is_over_field_sum_cap(
            entries,
            mutually_exclusive=mutually_exclusive,
            field_complete=instant_field_complete,
            question=question,
        ):
            prev_book_columns = book_columns
            prev_complete_instant = complete_instant
            prev_no_bid = instant_kalshi_no_bid
            prev_point = None
            continue
        scale_incomplete = (
            not instant_field_complete
            and incomplete_board_divisor is not None
            and incomplete_board_divisor > 1.0
        )
        point = {
            entry["_key"]: (
                round(entry["probability"] / incomplete_board_divisor, 8)
                if scale_incomplete
                else entry["probability"]
            )
            for entry in entries
            if entry["probability"] is not None and not entry.get("kalshi_no_bid")
        }
        prev_book_columns = book_columns
        prev_complete_instant = complete_instant
        prev_no_bid = instant_kalshi_no_bid
        prev_point = point or None
        if point:
            series[captured_at] = point
    return series


def test_devigged_consensus_scalar_path_matches_reference_across_edge_cases():
    """Scalar normalization path matches normalize_display_probs + is_over_field_sum_cap bit-for-bit."""
    rng = random.Random(20250115)
    base_t = datetime(2025, 1, 15, tzinfo=timezone.utc)

    scenarios = [
        # Single-book already normalized (Kalshi) + venue floor + no-bid + halves drop
        {
            "n": 14,
            "books": ["kalshi"],
            "me": True,
            "fc": True,
            "omit": True,
            "div": None,
            "no_bid": {13},
            "graded": {14},
            "ladder": False,
        },
        # Multi-book mixed probability + viggy sportsbook
        {
            "n": 8,
            "books": ["kalshi", "fanduel", "polymarket"],
            "me": True,
            "fc": True,
            "omit": False,
            "div": 1.15,
            "no_bid": set(),
            "graded": set(),
            "ladder": False,
        },
        # Cumulative ladder (nonexclusive)
        {
            "n": 4,
            "books": ["polymarket"],
            "me": True,
            "fc": True,
            "omit": True,
            "div": None,
            "no_bid": set(),
            "graded": set(),
            "ladder": True,
        },
        # Explicit non-exclusive + incomplete board divisor
        {
            "n": 6,
            "books": ["kalshi", "draftkings"],
            "me": False,
            "fc": False,
            "omit": True,
            "div": 1.25,
            "no_bid": {6},
            "graded": set(),
            "ladder": False,
        },
    ]

    for sc in scenarios:
        n = sc["n"]
        names = (
            {i: f"{i * 10}+ points" for i in range(1, n + 1)}
            if sc["ladder"]
            else {i: f"Contender {i}" for i in range(1, n + 1)}
        )
        raw = {}
        kb = {}
        for tick in range(25):
            ts = base_t + timedelta(hours=tick)
            raw[ts] = {}
            kb[ts] = {}
            for book in sc["books"]:
                if tick == 8 and book != sc["books"][0]:
                    continue
                col = {}
                kb_col = {}
                for oid in range(1, n + 1):
                    if tick == 4 and oid == 1:
                        continue
                    if tick in (6, 7) and oid <= 11 and sc["n"] >= 14:
                        col[oid] = 0.5
                    elif oid == 2 and tick % 3 == 0:
                        col[oid] = 0.01
                    elif tick in (10, 11) and oid <= n - 1:
                        col[oid] = 0.25
                    else:
                        col[oid] = round(0.02 + rng.random() * 0.2, 4)
                    if book == "kalshi" and (oid in sc["no_bid"] or (tick % 5 == 0 and oid == 3)):
                        kb_col[oid] = oid in sc["no_bid"]
                raw[ts][book] = col
                if book == "kalshi" and kb_col:
                    kb[ts]["kalshi"] = kb_col

        carried = fhb.carry_forward_quotes(raw)
        carried_kb = fhb.carry_forward_quotes(kb) if any(kb.values()) else None

        inc_actual = {base_t + timedelta(hours=15)}
        inc_ref = set(inc_actual)
        actual = fhb.devigged_consensus_by_time(
            carried,
            mutually_exclusive=sc["me"],
            field_complete=sc["fc"],
            incomplete_times=inc_actual,
            graded_outcome_ids=sc["graded"],
            outcome_names=names,
            question="Synthetic contest",
            kalshi_no_bid_by_time=carried_kb,
            no_bid_outcome_ids=sc["no_bid"],
            omit_over_sum_cap=sc["omit"],
            incomplete_board_divisor=sc["div"],
        )
        ref = _reference_devigged_consensus_by_time(
            carried,
            mutually_exclusive=sc["me"],
            field_complete=sc["fc"],
            incomplete_times=inc_ref,
            graded_outcome_ids=sc["graded"],
            outcome_names=names,
            question="Synthetic contest",
            kalshi_no_bid_by_time=carried_kb,
            no_bid_outcome_ids=sc["no_bid"],
            omit_over_sum_cap=sc["omit"],
            incomplete_board_divisor=sc["div"],
        )
        assert actual == ref
        assert inc_actual == inc_ref


def test_scale_consensus_point_fable_unknown_field_and_stripped_run_no_bid_classes():
    """Explicitly guard Fable's two chart parity classes (#15768)."""
    t0 = datetime(2025, 2, 1, 12, 0, tzinfo=timezone.utc)
    t1 = datetime(2025, 2, 1, 13, 0, tzinfo=timezone.utc)

    # 1. Unknown field type (mutually_exclusive=None) with omit_over_sum_cap=True
    raw_me_none = {
        t0: {"kalshi": {1: 0.9, 2: 0.9, 3: 0.8}},
        t1: {"kalshi": {1: 0.5, 2: 0.4, 3: 0.3}},
    }
    names_3 = {1: "Alpha", 2: "Beta", 3: "Gamma"}
    actual_none = fhb.devigged_consensus_by_time(
        raw_me_none,
        mutually_exclusive=None,
        field_complete=True,
        outcome_names=names_3,
        omit_over_sum_cap=True,
    )
    ref_none = _reference_devigged_consensus_by_time(
        raw_me_none,
        mutually_exclusive=None,
        field_complete=True,
        outcome_names=names_3,
        omit_over_sum_cap=True,
    )
    assert actual_none == ref_none
    assert t0 not in actual_none
    assert actual_none[t1] == {1: 0.5, 2: 0.4, 3: 0.3}

    # 2. Kalshi >=10 legs at 0.5 + 0.01 leg among remaining + no-bid flags ONLY on stripped 0.5 legs
    run_cols = {oid: 0.5 for oid in range(1, 12)}
    t2 = datetime(2025, 2, 1, 14, 0, tzinfo=timezone.utc)
    raw_run = {
        t0: {"kalshi": {**run_cols, 12: 0.01, 13: 0.434, 14: 0.01}},
        t1: {"kalshi": {**run_cols, 12: 0.01, 13: 0.01, 14: 0.0}},
        t2: {"kalshi": {**run_cols, 12: 0.30, 13: 0.15, 14: 0.05}},
    }
    kb_only_in_run = {
        ts: {"kalshi": {1: True, 2: False, 10: False}} for ts in (t0, t1, t2)
    }
    names_14 = {i: f"Contender {i}" for i in range(1, 15)}
    actual_run = fhb.devigged_consensus_by_time(
        raw_run,
        mutually_exclusive=True,
        field_complete=True,
        outcome_names=names_14,
        kalshi_no_bid_by_time=kb_only_in_run,
    )
    ref_run = _reference_devigged_consensus_by_time(
        raw_run,
        mutually_exclusive=True,
        field_complete=True,
        outcome_names=names_14,
        kalshi_no_bid_by_time=kb_only_in_run,
    )
    assert actual_run == ref_run
    assert actual_run[t0] == {12: 0.01, 13: 0.434, 14: 0.01}
    assert actual_run[t1] == {12: 0.01, 13: 0.01, 14: 0.0}
    assert actual_run[t2] == {12: 0.6, 13: 0.3, 14: 0.1}


def test_devigged_consensus_scalar_fuzz_matches_reference():
    """Fuzz all combinations of field type, partial no-bid flags, 0.5 runs, and floor legs."""
    rng = random.Random(20261214)
    base_t = datetime(2025, 3, 1, tzinfo=timezone.utc)
    all_books = ["kalshi", "polymarket", "fanduel", "draftkings"]

    for trial in range(250):
        n = rng.randint(2, 16)
        n_books = rng.randint(1, 4)
        books = all_books[:n_books]
        me = rng.choice([True, False, None])
        fc = rng.choice([True, False])
        omit = rng.choice([True, False])
        div = rng.choice([None, 1.35])
        ladder = rng.choice([False, False, False, True])
        no_bid_oids = {
            oid for oid in range(1, n + 1) if rng.random() < 0.08
        }
        graded_oids = {
            oid for oid in range(1, n + 1) if oid not in no_bid_oids and rng.random() < 0.06
        }
        names = (
            {i: f"{i * 10}+ points" for i in range(1, n + 1)}
            if ladder
            else {i: f"Contender {i}" for i in range(1, n + 1)}
        )

        raw = {}
        kb = {}
        inc_set = set()
        n_ticks = rng.randint(3, 6)
        run_size = rng.randint(10, max(10, n - 2)) if n >= 12 else 0
        for tick in range(n_ticks):
            ts = base_t + timedelta(hours=tick)
            raw[ts] = {}
            kb[ts] = {}
            if rng.random() < 0.15:
                inc_set.add(ts)
            force_half_run = run_size >= 10 and rng.random() < 0.35
            for book in books:
                if tick > 0 and n_books > 1 and rng.random() < 0.2:
                    continue
                col = {}
                kb_col = {}
                for oid in range(1, n + 1):
                    if rng.random() < 0.08:
                        continue
                    if force_half_run and oid <= run_size:
                        col[oid] = 0.5
                    elif rng.random() < 0.22:
                        col[oid] = 0.01
                    elif rng.random() < 0.15:
                        col[oid] = 0.0
                    else:
                        col[oid] = round(rng.uniform(0.02, 0.92), 4)
                    if book == "kalshi" and oid in col and rng.random() < 0.25:
                        kb_col[oid] = rng.choice([True, False])
                if col:
                    raw[ts][book] = col
                if book == "kalshi" and kb_col:
                    kb[ts]["kalshi"] = kb_col

        carried = fhb.carry_forward_quotes(raw)
        carried_kb = fhb.carry_forward_quotes(kb) if any(kb.values()) else None
        inc_actual = set(inc_set)
        inc_ref = set(inc_set)

        actual = fhb.devigged_consensus_by_time(
            carried,
            mutually_exclusive=me,
            field_complete=fc,
            incomplete_times=inc_actual,
            graded_outcome_ids=graded_oids,
            outcome_names=names,
            question="Synthetic fuzz contest",
            kalshi_no_bid_by_time=carried_kb,
            no_bid_outcome_ids=no_bid_oids,
            omit_over_sum_cap=omit,
            incomplete_board_divisor=div,
        )
        ref = _reference_devigged_consensus_by_time(
            carried,
            mutually_exclusive=me,
            field_complete=fc,
            incomplete_times=inc_ref,
            graded_outcome_ids=graded_oids,
            outcome_names=names,
            question="Synthetic fuzz contest",
            kalshi_no_bid_by_time=carried_kb,
            no_bid_outcome_ids=no_bid_oids,
            omit_over_sum_cap=omit,
            incomplete_board_divisor=div,
        )
        assert actual == ref, f"trial={trial} me={me} fc={fc} omit={omit} div={div}"
        assert inc_actual == inc_ref


def test_devig_consensus_single_book_fast_path_filters_invalid_values():
    """Single-book already_normalized fast path matches aggregate_probabilities([p]) semantics."""
    col = {1: 0.42, 2: None, 3: -0.1, 4: 1.5, 5: 0.58}
    fast = odds_math.devig_consensus({"kalshi": col}, method="mean", already_normalized={"kalshi"})
    assert fast == {1: 0.42, 5: 0.58}


def test_outcome_display_ladder_cache_respects_monkeypatch(monkeypatch):
    """Cached ladder check falls back when cumulative_outcome_ladder is monkeypatched."""
    outcomes = [{"name": "10+ points"}, {"name": "20+ points"}]
    assert od._is_cumulative_ladder_outcomes(outcomes, question="Test") is True

    calls = 0

    def _fake_ladder(*args, **kwargs):
        nonlocal calls
        calls += 1
        return None

    monkeypatch.setattr(od, "cumulative_outcome_ladder", _fake_ladder)
    assert od._is_cumulative_ladder_outcomes(outcomes, question="Test") is False
    assert calls == 1


@pytest.mark.asyncio
async def test_serve_off_path_forwards_prefetched_market_on_small_miss(monkeypatch):
    """When off-path probe returns None for a non-large market, get_futures_history skips refetching FuturesMarket."""
    from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
    from app.routes import futures as rf

    from sqlalchemy import create_engine

    sync_engine = create_engine("sqlite:///:memory:")
    FuturesMarket.__table__.create(sync_engine)
    FuturesOutcome.__table__.create(sync_engine)
    FuturesOddsSnapshot.__table__.create(sync_engine)

    class _SyncAsAsyncSession:
        def __init__(self, conn):
            from sqlalchemy.orm import Session

            self._conn = conn
            self._session = Session(bind=self._conn)
            self.queries = []

        def get_bind(self):
            return self._conn.engine

        async def execute(self, stmt, params=None):
            self.queries.append(str(stmt))
            return self._session.execute(stmt, params or {})

        def close(self):
            self._session.close()

        async def begin_nested(self):
            class _Noop:
                async def __aenter__(self_inner):
                    return None

                async def __aexit__(self_inner, *args):
                    return False

            return _Noop()

    with sync_engine.connect() as conn:
        from sqlalchemy.orm import Session

        with Session(bind=conn) as s:
            m = FuturesMarket(
                id=99001,
                source="polymarket",
                external_id="poly-99001",
                name="Prefetch speed market",
                status="open",
            )
            s.add(m)
            s.flush()
            s.add_all(
                [
                    FuturesOutcome(market_id=m.id, external_id="poly-o-1", name="Team Alpha", current_probability=0.6),
                    FuturesOutcome(market_id=m.id, external_id="poly-o-2", name="Team Beta", current_probability=0.4),
                ]
            )
            s.commit()

        from app.services import futures_chart_cache as fcc

        monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: False)
        market_holder = []

        async def _fake_none(*args, **kwargs):
            return None

        # Verify _serve_or_prepare_off_path_chart_response populates market_out without needing FuturesChartCache table
        async_db = _SyncAsAsyncSession(conn)
        try:
            resp = await rf._serve_or_prepare_off_path_chart_response(
                db=async_db,
                route_kind="hist",
                market_id=99001,
                hours=720,
                top_n=10,
                history_range="all",
                fresh=True,
                page_cache_key=("hist", 99001, None, 720, 10, None, "all"),
                fallback_build_for_hours=_fake_none,
                market_out=market_holder,
            )
            assert resp is None
            assert len(market_holder) == 1
            assert market_holder[0].id == 99001
            # Cyclic GC between off-path prefetch and get_futures_history must not detach the ORM row.
            import gc

            gc.collect()
            queries_before = len(async_db.queries)
            assert queries_before >= 1

            # Stub downstream helpers to focus purely on FuturesMarket refetch avoidance
            monkeypatch.setattr(rf, "_trade_supported_market_prices", lambda db, mkt: _async_val(set()))
            monkeypatch.setattr(rf, "grammy_nominee_fields", lambda db, mkts: _async_val({}))
            monkeypatch.setattr(rf, "_load_generic_venue_history", lambda *a, **k: _async_val(rf._GenericVenueHistory()))
            monkeypatch.setattr(rf, "_game_container_leg_sides", lambda *a, **k: _async_val({}))
            monkeypatch.setattr(rf, "add_history_steps", lambda *a, **k: _async_val(None))

            async def _async_val(v):
                return v

            token = rf._PREFETCHED_FUTURES_MARKET.set((99001, market_holder[0]))
            try:
                res = await rf.get_futures_history(
                    market_id=99001,
                    hours=168,
                    top_n=10,
                    champion=None,
                    db=async_db,
                )
            finally:
                rf._PREFETCHED_FUTURES_MARKET.reset(token)
            assert res["market_id"] == 99001
            # No new SELECT FROM futures_markets was issued in get_futures_history
            new_queries = async_db.queries[queries_before:]
            assert not any("FROM futures_markets" in q and "WHERE futures_markets.id" in q for q in new_queries), new_queries
        finally:
            async_db.close()


def test_scale_consensus_point_ten_plus_half_run_with_no_bid_only_outcome_matches_master():
    """#15768 parity: >=10 legs at 0.5 with an unpriced no-bid-only leg strips the 0.5 run cleanly."""
    from app.utils.outcome_display import normalize_display_probs, scale_consensus_point

    def _ref(consensus, no_bid_only_keys):
        rows = [{"id": k, "p": v} for k, v in consensus.items()]
        for k in sorted(no_bid_only_keys):
            rows.append({"id": k, "p": None, "kalshi_no_bid": True})
        normalize_display_probs(rows, key="p", mutually_exclusive=True)
        return {
            int(r["id"]): float(r["p"])
            for r in rows
            if r.get("p") is not None
        }

    halves = {i: 0.5 for i in range(1, 13)}
    # Case 1: 12 legs at 0.5, no no-bid-only outcome -> keeps all 12
    got1 = scale_consensus_point(halves, mutually_exclusive=True, is_ladder_fn=lambda _: False)
    assert got1 == _ref(halves, ())
    assert len(got1) == 12

    # Case 2: 12 legs at 0.5, 1 no-bid-only outcome -> strips 0.5 run -> no point
    got2 = scale_consensus_point(
        halves,
        mutually_exclusive=True,
        no_bid_only_keys={999},
        is_ladder_fn=lambda _: False,
    )
    assert got2 == _ref(halves, {999})
    assert got2 == {}

    # Case 3: 12 legs at 0.5 + one at 0.2, 1 no-bid-only outcome -> keeps only 0.2 leg
    with_point2 = {**halves, 13: 0.2}
    got3 = scale_consensus_point(
        with_point2,
        mutually_exclusive=True,
        no_bid_only_keys={999},
        is_ladder_fn=lambda _: False,
    )
    assert got3 == _ref(with_point2, {999})
    assert got3 == {13: 0.2}


@pytest.mark.asyncio
async def test_futures_history_shorter_fallback_after_rollback_never_touches_expired_prefetched_market(
    monkeypatch,
):
    """#15768: rollback expires Session ORM rows even with expire_on_commit=False; shorter fallback re-reads cleanly."""
    import json
    from sqlalchemy import create_engine, event, inspect as sa_inspect
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.exc import MissingGreenlet
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session

    from app.models.models import (
        Base,
        FuturesChartCache,
        FuturesMarket,
        FuturesOddsSnapshot,
        FuturesOutcome,
    )
    from app.routes import futures as rf
    from app.services import futures_chart_cache as fcc

    @compiles(JSONB, "sqlite")
    def _compile_jsonb_sqlite(_type, compiler, **_kw):
        return "JSON"

    sync_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        sync_engine,
        tables=[
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            FuturesOddsSnapshot.__table__,
            FuturesChartCache.__table__,
        ],
    )

    with Session(bind=sync_engine) as seed:
        m = FuturesMarket(
            id=99002,
            source="polymarket",
            external_id="poly-99002",
            name="Rollback expiry guard market",
            status="open",
        )
        seed.add(m)
        seed.flush()
        seed.add_all(
            [
                FuturesOutcome(
                    market_id=m.id,
                    external_id="poly-99002-1",
                    name="Option One",
                    current_probability=0.55,
                ),
                FuturesOutcome(
                    market_id=m.id,
                    external_id="poly-99002-2",
                    name="Option Two",
                    current_probability=0.45,
                ),
            ]
        )
        seed.commit()

    state_guard = {"in_execute": 0}

    def _forbid_sync_refresh(target, context, attrs):
        if state_guard["in_execute"] == 0:
            raise MissingGreenlet(
                "Simulated AsyncSession MissingGreenlet on expired prefetched FuturesMarket",
                None,
                None,
            )

    event.listen(FuturesMarket, "refresh", _forbid_sync_refresh)
    try:
        with Session(bind=sync_engine, expire_on_commit=False) as s:
            class _GuardedResult:
                def __init__(self, res):
                    self._res = res

                def scalar_one_or_none(self):
                    state_guard["in_execute"] += 1
                    try:
                        return self._res.scalar_one_or_none()
                    finally:
                        state_guard["in_execute"] -= 1

                def scalar_one(self):
                    state_guard["in_execute"] += 1
                    try:
                        return self._res.scalar_one()
                    finally:
                        state_guard["in_execute"] -= 1

                def scalar(self):
                    state_guard["in_execute"] += 1
                    try:
                        return self._res.scalar()
                    finally:
                        state_guard["in_execute"] -= 1

                def scalars(self):
                    state_guard["in_execute"] += 1
                    try:
                        return _GuardedResult(self._res.scalars())
                    finally:
                        state_guard["in_execute"] -= 1

                def all(self):
                    state_guard["in_execute"] += 1
                    try:
                        return self._res.all()
                    finally:
                        state_guard["in_execute"] -= 1

                def first(self):
                    state_guard["in_execute"] += 1
                    try:
                        return self._res.first()
                    finally:
                        state_guard["in_execute"] -= 1

            class _RollbackExpiringAsyncDB:
                def __init__(self, session):
                    self._s = session
                    self.rollbacks = 0

                async def execute(self, stmt, params=None):
                    state_guard["in_execute"] += 1
                    try:
                        return _GuardedResult(self._s.execute(stmt, params or {}))
                    finally:
                        state_guard["in_execute"] -= 1

                async def rollback(self):
                    self.rollbacks += 1
                    self._s.rollback()

                async def commit(self):
                    self._s.commit()

                async def scalar(self, stmt):
                    return self._s.scalar(stmt)

                async def scalars(self, stmt):
                    return self._s.scalars(stmt)

                def begin_nested(self):
                    class _Noop:
                        async def __aenter__(self_inner):
                            return None

                        async def __aexit__(self_inner, *args):
                            return False

                    return _Noop()

            async_db = _RollbackExpiringAsyncDB(s)
            rf._futures_page_cache._reset_for_tests()
            monkeypatch.setattr(fcc, "is_chart_cache_enabled", lambda: False)
            monkeypatch.setattr(rf, "enqueue_futures_chart_cache_fill", lambda *a, **k: True)

            async def _async_val(val):
                return val

            monkeypatch.setattr(rf, "_trade_supported_market_prices", lambda db, mkt: _async_val(set()))
            monkeypatch.setattr(rf, "grammy_nominee_fields", lambda db, mkts: _async_val({}))
            monkeypatch.setattr(
                rf, "_load_generic_venue_history", lambda *a, **k: _async_val(rf._GenericVenueHistory())
            )
            monkeypatch.setattr(rf, "_game_container_leg_sides", lambda *a, **k: _async_val({}))
            monkeypatch.setattr(rf, "add_history_steps", lambda *a, **k: _async_val(None))

            orig_hist = rf.get_futures_history
            build_calls: list[dict] = []

            async def _wrapped_hist(**kwargs):
                call_idx = len(build_calls)
                build_calls.append({"hours": kwargs.get("hours"), "bound": rf._PREFETCHED_FUTURES_MARKET.get() is not None})
                if call_idx == 0:
                    raise rf.ChartBudgetExceeded("initial build timed out")
                return await orig_hist(**kwargs)

            monkeypatch.setattr(rf, "get_futures_history", _wrapped_hist)

            # Force off-path check to load FuturesMarket(99002) onto `s` before the timeout.
            async def _fake_candidate(db, *, market_id, hours, history_range, deadline):
                row = (
                    await db.execute(
                        rf.select(FuturesMarket)
                        .options(rf.selectinload(FuturesMarket.outcomes))
                        .where(FuturesMarket.id == market_id)
                    )
                ).scalar_one_or_none()
                return False, row, "fp-test"

            monkeypatch.setattr(rf, "_is_large_chart_off_path_candidate", _fake_candidate)

            resp = await rf.get_futures_history_cached(
                market_id=99002,
                outcome_id=None,
                hours=720,
                top_n=10,
                champion=None,
                db=async_db,
                history_range=None,
                fresh=False,
            )
            assert resp.status_code == 200
            assert resp.headers.get("X-Feed-Cache") == "shorter-fallback"
            body = json.loads(resp.body)
            assert body["actual_hours"] == rf._SHORTER_FALLBACK_HOURS
            assert async_db.rollbacks >= 1
            assert len(build_calls) == 2
            assert build_calls[0]["bound"] is True
            # Shorter fallback closure does not bind the pre-rollback prefetched row.
            assert build_calls[1]["bound"] is False

            # Verify the strawman: direct access on an expired FuturesMarket raises MissingGreenlet.
            expired_row = (
                await async_db.execute(
                    rf.select(FuturesMarket).where(FuturesMarket.id == 99002)
                )
            ).scalar_one()
            await async_db.rollback()
            assert sa_inspect(expired_row).expired is True
            with pytest.raises(MissingGreenlet):
                _ = expired_row.name
            tok = rf._PREFETCHED_FUTURES_MARKET.set((99002, expired_row))
            try:
                res2 = await orig_hist(
                    market_id=99002,
                    outcome_id=None,
                    hours=168,
                    top_n=10,
                    champion=None,
                    db=async_db,
                )
            finally:
                rf._PREFETCHED_FUTURES_MARKET.reset(tok)
            assert res2["market_id"] == 99002
            rf._futures_page_cache._reset_for_tests()
    finally:
        event.remove(FuturesMarket, "refresh", _forbid_sync_refresh)
        sync_engine.dispose()
