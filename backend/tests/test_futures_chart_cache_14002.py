"""Unit & AST-guard tests for ``futures_chart_cache`` (#14002 Order #3, Ruling 517: A)."""

from __future__ import annotations

import ast
import logging
import pathlib
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import create_engine, delete, event, insert, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session as _SASession

from app.models.models import Base, FuturesChartCache, FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
from app.services import futures_chart_cache as futures_cc_service
from app.services.futures_chart_cache import (
    CHART_CACHE_DISABLED_REDIS_KEY,
    CHART_CACHE_ENABLED_ENV,
    CHART_CACHE_SCHEMA_VERSION,
    _cache_row_is_usable,
    _merge_global_extremes,
    _merge_prefix_and_tail_rows,
    _quotes_match,
    _resolve_market_omit_over_sum_cap,
    _select_out_of_step_cache_scopes,
    bin_start_utc,
    compute_market_fingerprint,
    decode_cached_rows_payload,
    decode_carry_state,
    dt_to_us,
    encode_cached_rows_payload,
    encode_carry_state,
    enforce_futures_chart_cache_limits,
    enqueue_futures_chart_cache_fill,
    fill_futures_chart_cache_scope_async,
    is_chart_cache_enabled,
    is_statement_timeout,
    maintain_futures_chart_cache_async,
    mark_futures_chart_cache_dirty,
    market_is_settled_past_grace,
    market_scope_key,
    parse_scope_key,
    read_cached_market_rows,
    read_cached_single_outcome_history,
    single_outcome_bucket_seconds,
    single_outcome_scope_key,
    us_to_dt,
)
from app.utils.folded_futures_snapshots import FoldedSnapshotPoint
from app.utils.futures_chart_budget import CURRENT_CHART_DEADLINE, ChartBudgetExceeded
from app.utils.task_verdict import COMPLETE, FAILED, PARTIAL, verdict_for

UTC = timezone.utc
BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[1]

# Every FuturesOddsSnapshot / futures_odds_snapshots write or delete site in
# backend/app/ must live in ONE of these two explicit maps:
# 1. Live-now writers (current timestamps covered by tail reads >= tail_from)
#    plus retention/orphan-outcome-less deletes where FuturesChartCache isn't kept.
_ALLOWED_LIVE_OR_EXEMPT_SITES: dict[tuple[str, str], str] = {
    ("app/tasks/futures.py", "_poll_futures_odds"): "live poll writer (now)",
    ("app/tasks/futures_price_refresh.py", "_write_prices"): "live refresh writer (now)",
    ("app/tasks/datagolf.py", "_poll_datagolf_markets"): "live poll writer (now)",
    ("app/tasks/datagolf.py", "_poll_datagolf_live"): "live in-play writer (now)",
    ("app/tasks/kalshi.py", "_refresh_linked_game_books"): "live poll writer (now)",
    ("app/tasks/kalshi.py", "_sync_added_options_for_event"): "live additive option sync writer (now)",
    ("app/tasks/polymarket.py", "_process_event_batch"): "live poll writer (now)",
    ("app/tasks/polymarket.py", "_refresh_linked_polymarket_books"): "live poll writer (now)",
    (
        "app/tasks/prediction_market_matching.py",
        "_write_live_polymarket_child",
    ): "live child writer (now)",
    (
        "app/tasks/prediction_market_matching.py",
        "_poll_live_prediction_market_prices",
    ): "live poll writer (now)",
    ("app/tasks/tournament_price_refresh.py", "_write_refreshed_prices"): "live refresh writer (now)",
    ("app/tasks/venue_poll_30s.py", "write_market"): "30s live poll writer (now)",
    (
        "app/tasks/retention.py",
        "_cleanup_crypto_impl",
    ): "crypto retention deletes futures_markets right after (ON DELETE CASCADE)",
    (
        "app/routes/admin_data_quality.py",
        "delete_orphan_futures_snapshots",
    ): "outcome-less orphan snapshots have no FuturesOutcome/FuturesMarket",
}

# 2. Historical backfills, repairs, and orphan deletes touching existing markets:
#    EVERY one must call mark_futures_chart_cache_dirty in its transaction.
_REQUIRED_DIRTY_MARK_SITES: set[tuple[str, str]] = {
    ("app/routes/admin_data_quality.py", "purge_orphan_pm_events"),
    ("app/tasks/kalshi.py", "_poll_kalshi_markets"),
    ("app/tasks/kalshi.py", "_backfill_trade_history"),
    ("app/tasks/kalshi.py", "_backfill_candlestick_snapshots"),
    ("app/tasks/kalshi.py", "_backfill_from_settled_events"),
    ("app/tasks/kalshi.py", "_backfill_kalshi_price_history"),
    ("app/tasks/kalshi_cliff.py", "_drain_one"),
    ("app/tasks/polymarket.py", "_poll_polymarket_markets"),
    ("app/tasks/polymarket.py", "_backfill_polymarket_price_history"),
    ("app/tasks/repair_pm_under_inverted_history.py", "_apply_leg"),
    ("app/tasks/repair_pm_under_inverted_history.py", "restore"),
}

_WRITE_SITE_PATTERN = re.compile(
    r"(pg_insert|insert|sa_delete|delete)\s*\(\s*FuturesOddsSnapshot\b"
    r"|(INSERT\s+INTO|DELETE\s+FROM)\s+futures_odds_snapshots\b"
    r"|FuturesOddsSnapshot\s*\(",
    re.IGNORECASE,
)


def _docstring_lines(tree: ast.AST) -> set[int]:
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node,
            (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
        ):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                s_node = node.body[0].value
                end_ln = getattr(s_node, "end_lineno", s_node.lineno)
                out.update(range(s_node.lineno, end_ln + 1))
    return out


def _enclosing_func(tree: ast.AST, lineno: int) -> tuple[str, str] | None:
    spans: list[tuple[int, int, str, str]] = []
    src_lines: dict[str, tuple[int, int]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end_ln = getattr(node, "end_lineno", node.lineno)
            spans.append((node.lineno, end_ln, node.name, ""))
        _ = src_lines
    matches = [(a, b, name) for a, b, name, _ in spans if a <= lineno <= b]
    if not matches:
        return None
    a, b, name = max(matches, key=lambda x: x[0])
    return name, f"{a}:{b}"


def test_every_snapshot_write_or_delete_site_is_classified_and_guarded():
    """Guard every FuturesOddsSnapshot write/delete site in backend/app/.

    Any historical/repair/delete site must invoke ``mark_futures_chart_cache_dirty``,
    and any newly added writer must be explicitly classified here rather than
    silently drifting out of cache invalidation coverage.
    """
    app_dir = BACKEND_ROOT / "app"
    discovered: dict[tuple[str, str], str] = {}

    for py_path in sorted(app_dir.rglob("*.py")):
        rel = py_path.relative_to(BACKEND_ROOT).as_posix()
        src = py_path.read_text()
        tree = ast.parse(src, filename=rel)
        doc_lines = _docstring_lines(tree)
        lines = src.splitlines()
        class_lines: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                class_lines.add(node.lineno)

        for idx, line in enumerate(lines, 1):
            if idx in doc_lines or idx in class_lines or line.lstrip().startswith("#"):
                continue
            if not _WRITE_SITE_PATTERN.search(line):
                continue

            owner = _enclosing_func(tree, idx)
            if owner is None:
                # Module-level SQL templates in repair_pm_under_inverted_history.py
                # are executed inside `_apply_leg` and `restore`.
                if rel == "app/tasks/repair_pm_under_inverted_history.py":
                    continue
                pytest.fail(
                    f"Unenclosed snapshot write/delete at {rel}:{idx}: {line.strip()}"
                )
            func_name, span = owner
            a_str, b_str = span.split(":")
            func_src = "\n".join(lines[int(a_str) - 1 : int(b_str)])
            discovered[(rel, func_name)] = func_src

    # Explicitly assert repair script callers are present in AST as well.
    repair_src = (
        BACKEND_ROOT / "app/tasks/repair_pm_under_inverted_history.py"
    ).read_text()
    repair_tree = ast.parse(repair_src)
    repair_lines = repair_src.splitlines()
    for node in ast.walk(repair_tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in ("_apply_leg", "restore"):
            discovered[("app/tasks/repair_pm_under_inverted_history.py", node.name)] = (
                "\n".join(repair_lines[node.lineno - 1 : (node.end_lineno or node.lineno)])
            )

    expected_keys = set(_ALLOWED_LIVE_OR_EXEMPT_SITES) | _REQUIRED_DIRTY_MARK_SITES
    actual_keys = set(discovered.keys())
    unknown = actual_keys - expected_keys
    assert not unknown, f"Unclassified snapshot write/delete functions: {sorted(unknown)}"
    missing = expected_keys - actual_keys
    assert not missing, f"Expected snapshot writer/delete functions missing: {sorted(missing)}"

    for site in sorted(_REQUIRED_DIRTY_MARK_SITES):
        body = discovered[site]
        assert "mark_futures_chart_cache_dirty" in body, (
            f"Historical/delete writer {site} must call mark_futures_chart_cache_dirty"
        )


def test_time_scope_fingerprint_and_codec_roundtrip():
    t0 = datetime(2025, 4, 1, 12, 34, 56, 789012, tzinfo=UTC)
    assert us_to_dt(dt_to_us(t0)) == t0

    bucket_s = single_outcome_bucket_seconds(4320)
    assert bucket_s == 129600  # 36h
    assert bin_start_utc(t0, 3600) == datetime(2025, 4, 1, 12, 0, 0, tzinfo=UTC)

    assert parse_scope_key(single_outcome_scope_key(42, 4320)).outcome_id == 42
    assert parse_scope_key(market_scope_key(hours=720)).hours == 720
    assert parse_scope_key(market_scope_key(full_range=True)).full_range is True
    with pytest.raises(ValueError):
        parse_scope_key("bad:scope")

    fp1 = compute_market_fingerprint([3, 1, 2], mutually_exclusive=True, source="kalshi")
    fp2 = compute_market_fingerprint([1, 2, 3], mutually_exclusive=True, source="kalshi")
    fp3 = compute_market_fingerprint([1, 2, 3, 4], mutually_exclusive=True, source="kalshi")
    fp4 = compute_market_fingerprint([1, 2, 3], mutually_exclusive=False, source="kalshi")
    fp5 = compute_market_fingerprint([1, 2, 3], mutually_exclusive=True, source="polymarket")
    assert fp1 == fp2
    assert len({fp1, fp3, fp4, fp5}) == 4

    pts = [
        FoldedSnapshotPoint(
            id=11,
            outcome_id=2,
            bookmaker="kalshi",
            probability=0.4125,
            captured_at=t0,
            american_odds=142,
            yes_bid=0.41,
            yes_ask=0.42,
            last_price=0.412,
            valid_until=t0 + timedelta(hours=6),
            reading_count=7,
        )
    ]
    blob = encode_cached_rows_payload(
        pts,
        dense_mode=True,
        bucket_sec=bucket_s,
        target_timestamps=[t0],
    )
    decoded = decode_cached_rows_payload(blob)
    assert decoded.dense_mode is True
    assert decoded.bucket_sec == bucket_s
    assert decoded.target_timestamps == [t0]
    assert decoded.rows == pts

    carry = {(2, "kalshi"): {"outcome_id": 2, "bookmaker": "kalshi", "probability": 0.4125}}
    assert decode_carry_state(encode_carry_state(carry)) == carry


def test_settled_past_grace_stop_refresh_and_task_verdicts():
    now = datetime.now(UTC)

    class _Market:
        def __init__(self, settled_at):
            self.settled_at = settled_at

    assert market_is_settled_past_grace(_Market(None), now, now=now) is False
    # Settled only 12h ago (< 24h) -> still refreshes
    assert market_is_settled_past_grace(_Market(now - timedelta(hours=12)), now, now=now) is False
    # Settled 30h ago, watermark older than settled_at -> must still refresh once
    assert (
        market_is_settled_past_grace(
            _Market(now - timedelta(hours=30)),
            now - timedelta(hours=35),
            now=now,
        )
        is False
    )
    # Settled 30h ago, watermark >= settled_at -> permanently done
    assert (
        market_is_settled_past_grace(
            _Market(now - timedelta(hours=30)),
            now - timedelta(hours=29),
            now=now,
        )
        is True
    )

    assert verdict_for("maintain_futures_chart_cache", {"terminal": "complete"}).verdict == COMPLETE
    assert verdict_for("maintain_futures_chart_cache", {"terminal": "partial"}).verdict == PARTIAL
    assert verdict_for("maintain_futures_chart_cache", {"terminal": "failed"}).verdict == FAILED
    assert verdict_for("fill_futures_chart_cache_scope", {"terminal": "complete"}).verdict == COMPLETE
    assert verdict_for("fill_futures_chart_cache_scope", {"terminal": "failed"}).verdict == FAILED


def test_statement_timeout_detection():
    class _FakePgErr(Exception):
        sqlstate = "57014"

    assert is_statement_timeout(_FakePgErr("canceling statement due to statement timeout")) is True
    assert is_statement_timeout(RuntimeError("unrelated error")) is False


@compiles(JSONB, "sqlite")
def _jsonb_sqlite_compile(type_, compiler, **kw):  # pragma: no cover
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_sqlite_compile(type_, compiler, **kw):  # pragma: no cover
    return "JSON"


class _AsyncSqliteShim:
    """Minimal sync-SQLite-backed async session shim for unit tests."""

    def __init__(self, maker):
        self._maker = maker
        self._s = None

    async def __aenter__(self):
        self._s = self._maker()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self._s is not None:
            self._s.close()

    def __getattr__(self, name):
        return getattr(self._s, name)

    async def execute(self, statement, params=None):
        if params is None:
            return self._s.execute(statement)
        return self._s.execute(statement, params)

    async def flush(self):
        self._s.flush()

    async def commit(self):
        self._s.commit()

    async def rollback(self):
        self._s.rollback()

    def begin_nested(self):
        tx = self._s.begin_nested()

        class _Nested:
            async def __aenter__(self_inner):
                return tx

            async def __aexit__(self_inner, exc_type, exc, tb):
                if exc_type is not None:
                    tx.rollback()
                else:
                    tx.commit()

        return _Nested()


@asynccontextmanager
async def _sqlite_session_maker():
    engine = create_engine("sqlite://")
    tables = [
        Base.metadata.tables[n]
        for n in ("futures_markets", "futures_outcomes", "futures_odds_snapshots", "futures_chart_cache")
    ]
    Base.metadata.create_all(engine, tables=tables)

    def _maker():
        return _SASession(engine, expire_on_commit=False)

    try:
        yield lambda: _AsyncSqliteShim(_maker)
    finally:
        engine.dispose()


async def test_slice_halving_three_fail_streak_and_ruling_519_eviction(monkeypatch):
    """Simulate SQL 57014 timeouts: verify 14->7->3->1 halving, streak=3 failure, & eviction."""
    async with _sqlite_session_maker() as Session:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        async with Session() as s:
            m = FuturesMarket(
                id=501,
                source="kalshi",
                external_id="m-501",
                name="Test Market 501",
                status="open",
                mutually_exclusive=True,
                volume=1000,
            )
            o = FuturesOutcome(
                id=5011,
                market_id=501,
                external_id="o-5011",
                name="Contender A",
                current_probability=0.5,
                last_updated=now,
            )
            s.add_all([m, o])
            s.add(
                FuturesOddsSnapshot(
                    outcome_id=5011,
                    bookmaker="kalshi",
                    probability=0.5,
                    captured_at=now - timedelta(days=5),
                )
            )
            await s.commit()

        class _Timeout57014(Exception):
            sqlstate = "57014"

        seen_spans_days: list[int] = []

        async def _always_timeout(db, *, all_oids, slice_start, slice_end, row_limit):
            _ = (db, all_oids, row_limit)
            seen_spans_days.append(round((slice_end - slice_start).total_seconds() / 86400))
            raise _Timeout57014("canceling statement due to statement timeout")

        monkeypatch.setattr(
            "app.services.futures_chart_cache._execute_market_slice_query",
            _always_timeout,
        )

        # First non-advancing run halves 14 -> 7 -> 3 -> 1 then yields partial (streak=1).
        async with Session() as s:
            r1 = await fill_futures_chart_cache_scope_async(s, 501, "market:h720", now=now)
            assert r1["terminal"] == "partial"
            assert r1["fills_timed_out"] == 4
            assert seen_spans_days[:4] == [14, 7, 3, 1]

        async with Session() as s:
            r2 = await fill_futures_chart_cache_scope_async(s, 501, "market:h720", now=now)
            assert r2["terminal"] == "partial"

        async with Session() as s:
            r3 = await fill_futures_chart_cache_scope_async(s, 501, "market:h720", now=now)
            assert r3["terminal"] == "failed"
            assert r3["scopes_failed_after_3_tries"] == 1

        monkeypatch.undo()

        # Verify mark_futures_chart_cache_dirty resets fail_streak and status to pending.
        async with Session() as s:
            marked = await mark_futures_chart_cache_dirty(
                s, [5011], earliest_ts=now - timedelta(days=10)
            )
            await s.commit()
            assert marked == 1
            row = (
                await s.execute(
                    select(FuturesChartCache).where(FuturesChartCache.market_id == 501)
                )
            ).scalar_one()
            assert row.dirty is True
            assert row.fill_fail_streak == 0
            assert row.fill_status == "pending"

        # Rebuild normally & verify enforce_futures_chart_cache_limits leaves futures_odds_snapshots untouched.
        async with Session() as s:
            summary = await maintain_futures_chart_cache_async(s, now=now, force_prune=True)
            assert summary["terminal"] == "complete"
            # Add an idle 40-day-old row and test eviction under Ruling 519.
            s.add(
                FuturesChartCache(
                    market_id=501,
                    scope_key="market:h168",
                    schema_version=CHART_CACHE_SCHEMA_VERSION,
                    market_fingerprint="x",
                    fill_status="ready",
                    rows_zlib=b"abc",
                    last_read_at=now - timedelta(days=40),
                    dirty=False,
                )
            )
            await s.commit()
            evict = await enforce_futures_chart_cache_limits(s, now=now)
            assert evict["evicted_cache_rows"] == 1
            snap_count = (
                await s.execute(text("SELECT COUNT(*) FROM futures_odds_snapshots"))
            ).scalar_one()
            assert snap_count == 1


def test_codec_fold_sig_and_global_extremes_roundtrip_and_merge():
    """Verify ``fold_sig`` and ``global_extremes`` roundtrip + exact SQL tie-breaking."""
    t0 = datetime(2025, 5, 1, 8, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=12)
    t2 = t0 + timedelta(hours=24)
    pts = [
        FoldedSnapshotPoint(
            id=21,
            outcome_id=9,
            bookmaker="kalshi",
            probability=0.64,
            captured_at=t0,
            american_odds=-177,
            yes_bid=0.63,
            yes_ask=0.65,
            last_price=0.64,
        )
    ]
    blob = encode_cached_rows_payload(
        pts,
        dense_mode=True,
        bucket_sec=129600,
        target_timestamps=[t0, t1],
        fold_sig=(40, 2, 120, 999, 1746086400),
        global_extremes={
            "max_p": (0.88, dt_to_us(t1)),
            "min_p": (0.12, dt_to_us(t0)),
        },
    )
    decoded = decode_cached_rows_payload(blob)
    assert decoded.fold_sig == (40, 2, 120, 999, 1746086400)
    assert decoded.global_extremes == {
        "max_p": (0.88, dt_to_us(t1)),
        "min_p": (0.12, dt_to_us(t0)),
    }

    # Earlier captured_at breaks exact ties in both max_* and min_* metrics.
    merged = _merge_global_extremes(
        {"max_p": (0.88, dt_to_us(t1)), "min_fs": (1.02, dt_to_us(t2))},
        {"max_p": (0.88, dt_to_us(t0)), "min_fs": (1.01, dt_to_us(t1))},
    )
    assert merged["max_p"] == (0.88, dt_to_us(t0))
    assert merged["min_fs"] == (1.01, dt_to_us(t1))


def test_condition2_quotes_match_and_superseded_merge_matrix():
    """Condition 2: drop only exact-quote prefix rows inside a live keeper's span."""
    t0 = datetime(2025, 6, 1, 0, 0, tzinfo=UTC)
    keeper = FoldedSnapshotPoint(
        id=100,
        outcome_id=1,
        bookmaker="kalshi",
        probability=0.50,
        captured_at=t0 + timedelta(hours=1),
        american_odds=100,
        yes_bid=0.49,
        yes_ask=0.51,
        last_price=0.50,
        valid_until=t0 + timedelta(hours=10),
        reading_count=10,
    )

    # Boundaries + interior exact duplicates MUST drop.
    exact_rows = [
        FoldedSnapshotPoint(
            id=9001,
            outcome_id=1,
            bookmaker="kalshi",
            probability=0.50,
            captured_at=t0 + timedelta(hours=1),
            american_odds=100,
            yes_bid=0.49,
            yes_ask=0.51,
            last_price=0.50,
        ),
        FoldedSnapshotPoint(
            id=9002,
            outcome_id=1,
            bookmaker="kalshi",
            probability=0.50,
            captured_at=t0 + timedelta(hours=5),
            american_odds=100,
            yes_bid=0.49,
            yes_ask=0.51,
            last_price=0.50,
        ),
        FoldedSnapshotPoint(
            id=9003,
            outcome_id=1,
            bookmaker="kalshi",
            probability=0.50,
            captured_at=t0 + timedelta(hours=10),
            american_odds=100,
            yes_bid=0.49,
            yes_ask=0.51,
            last_price=0.50,
        ),
    ]

    # Planted non-matching / out-of-span rows MUST survive.
    survivors = [
        FoldedSnapshotPoint(id=9101, outcome_id=1, bookmaker="kalshi", probability=0.77, captured_at=t0 + timedelta(hours=4), american_odds=100, yes_bid=0.49, yes_ask=0.51, last_price=0.50),
        FoldedSnapshotPoint(id=9102, outcome_id=1, bookmaker="kalshi", probability=0.50, captured_at=t0 + timedelta(hours=4), american_odds=100, yes_bid=0.41, yes_ask=0.51, last_price=0.50),
        FoldedSnapshotPoint(id=9103, outcome_id=1, bookmaker="kalshi", probability=0.50, captured_at=t0 + timedelta(hours=4), american_odds=100, yes_bid=0.49, yes_ask=0.55, last_price=0.50),
        FoldedSnapshotPoint(id=9104, outcome_id=1, bookmaker="kalshi", probability=0.50, captured_at=t0 + timedelta(hours=4), american_odds=100, yes_bid=0.49, yes_ask=0.51, last_price=0.48),
        FoldedSnapshotPoint(id=9105, outcome_id=1, bookmaker="kalshi", probability=0.50, captured_at=t0 + timedelta(hours=4), american_odds=105, yes_bid=0.49, yes_ask=0.51, last_price=0.50),
        FoldedSnapshotPoint(id=9106, outcome_id=1, bookmaker="kalshi", probability=0.50, captured_at=t0 + timedelta(hours=4), american_odds=100, yes_bid=None, yes_ask=0.51, last_price=0.50),
        FoldedSnapshotPoint(id=9107, outcome_id=1, bookmaker="polymarket", probability=0.50, captured_at=t0 + timedelta(hours=4), american_odds=100, yes_bid=0.49, yes_ask=0.51, last_price=0.50),
        FoldedSnapshotPoint(id=9108, outcome_id=2, bookmaker="kalshi", probability=0.50, captured_at=t0 + timedelta(hours=4), american_odds=100, yes_bid=0.49, yes_ask=0.51, last_price=0.50),
        FoldedSnapshotPoint(id=9109, outcome_id=1, bookmaker="kalshi", probability=0.50, captured_at=t0 + timedelta(hours=11), american_odds=100, yes_bid=0.49, yes_ask=0.51, last_price=0.50),
        FoldedSnapshotPoint(id=9110, outcome_id=1, bookmaker="kalshi", probability=0.50, captured_at=t0 + timedelta(hours=4), american_odds=100, yes_bid=0.49, yes_ask=0.51, last_price=0.50, valid_until=t0 + timedelta(hours=12), reading_count=3),
    ]

    assert _quotes_match(exact_rows[0], keeper) is True
    for s_row in survivors[:6]:
        assert _quotes_match(s_row, keeper) is False

    dropped: list = []
    merged = _merge_prefix_and_tail_rows(
        [*exact_rows, *survivors], [], [keeper], dropped_out=dropped
    )
    assert [r.id for r in dropped] == [9001, 9002, 9003]
    merged_ids = {r.id for r in merged}
    assert keeper.id in merged_ids
    for exact in exact_rows:
        assert exact.id not in merged_ids
    for s_row in survivors:
        assert s_row.id in merged_ids


async def test_condition3_sqlite_drift_detects_collapse_without_dirty_and_logs_step_count(caplog):
    """Condition 3 (unit): detect un-dirtied prefix collapse, rebuild once, log count.

    The comparison closes a run (#14002), so the run after it does the rebuilding, and readers
    keep the stored chart in between.
    """
    async with _sqlite_session_maker() as Session:
        now = datetime(2025, 7, 15, 12, 0, tzinfo=UTC)
        async with Session() as s:
            m = FuturesMarket(
                id=502,
                source="kalshi",
                external_id="m-502",
                name="Drift Refresh 502",
                status="open",
                mutually_exclusive=True,
                volume=5000,
            )
            o = FuturesOutcome(
                id=5021,
                market_id=502,
                external_id="o-5021",
                name="Contender 1",
                current_probability=0.5,
                last_updated=now,
            )
            s.add_all([m, o])
            snaps = [
                FuturesOddsSnapshot(
                    id=50200 + idx,
                    outcome_id=5021,
                    bookmaker="kalshi",
                    probability=0.5,
                    captured_at=now - timedelta(hours=60 - idx * 3),
                    reading_count=1,
                )
                for idx in range(4)
            ]
            snaps.append(
                FuturesOddsSnapshot(
                    id=50210,
                    outcome_id=5021,
                    bookmaker="kalshi",
                    probability=0.55,
                    captured_at=now - timedelta(hours=1),
                    reading_count=1,
                )
            )
            s.add_all(snaps)
            await s.commit()

        async with Session() as s:
            fill_res = await fill_futures_chart_cache_scope_async(s, 502, "market:h720", now=now)
            assert fill_res["terminal"] == "complete"
            s0 = await maintain_futures_chart_cache_async(s, now=now)
            assert s0["charts_brought_back_in_step"] == 0
            # First maintenance pre-warms market:h4320 and outcome:5021:h4320 too (3 total charts).
            assert s0["table_rows"] == 3

        # Simulate retention collapse in < tail_from WITHOUT marking FuturesChartCache.dirty.
        async with Session() as s:
            await s.execute(
                update(FuturesOddsSnapshot)
                .where(FuturesOddsSnapshot.id == 50200)
                .values(reading_count=4, valid_until=now - timedelta(hours=51))
            )
            await s.execute(
                delete(FuturesOddsSnapshot).where(FuturesOddsSnapshot.id.in_([50201, 50202, 50203]))
            )
            await s.commit()

            rows_before = (
                await s.execute(
                    select(FuturesChartCache).where(FuturesChartCache.market_id == 502)
                )
            ).scalars().all()
            assert rows_before and all(not r.dirty for r in rows_before)

        async with Session() as s:
            found = await maintain_futures_chart_cache_async(s, now=now, force_fold_check=True)
            assert found["terminal"] == "complete"
            assert found["fold_check"] == "finished"
            assert found["charts_found_out_of_step"] == 3
            assert found["charts_brought_back_in_step"] == 0
            waiting = (
                await s.execute(
                    select(FuturesChartCache).where(FuturesChartCache.market_id == 502)
                )
            ).scalars().all()
            assert len(waiting) == 3
            assert all(r.fill_status == "ready" and not r.dirty for r in waiting)
            # Marked once: another look before the rebuild does not find them again.
            assert await _select_out_of_step_cache_scopes(s) == []

        # A reader's own build of a marked chart is a full rebuild too, never a refresh that
        # signs the old rows as if they matched.
        async with Session() as s:
            assert (await fill_futures_chart_cache_scope_async(s, 502, "market:h720", now=now))["terminal"] == "complete"

        with caplog.at_level(logging.INFO, logger="app.services.futures_chart_cache"):
            async with Session() as s:
                s1 = await maintain_futures_chart_cache_async(s, now=now)
                assert s1["terminal"] == "complete"
                assert s1["charts_brought_back_in_step"] == 2
                assert "'charts_brought_back_in_step': 2" in caplog.text

        async with Session() as s:
            row_after = (
                await s.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == 502,
                        FuturesChartCache.scope_key == "market:h720",
                    )
                )
            ).scalar_one()
            decoded = decode_cached_rows_payload(row_after.rows_zlib)
            assert [r.id for r in decoded.rows] == [50200, 50210]
            assert decoded.rows[0].reading_count == 4
            assert decoded.fold_sig == (
                2,
                1,
                5,
                50200,
                int((now - timedelta(hours=51)).timestamp()),
            )

        async with Session() as s:
            s2 = await maintain_futures_chart_cache_async(s, now=now, force_fold_check=True)
            assert s2["charts_brought_back_in_step"] == 0
            assert (s2["fold_check"], s2["charts_found_out_of_step"]) == ("finished", 0)



class _NoDbAllowed:
    async def execute(self, *args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("DB must not be queried when chart cache kill switch is active")

    @asynccontextmanager
    async def begin_nested(self):
        raise AssertionError("DB must not be queried when chart cache kill switch is active")
        yield  # pragma: no cover


class _ScalarResult:
    def __init__(self, val):
        self._val = val

    def scalar_one_or_none(self):
        return self._val


class _CachedRowStubDb:
    def __init__(self, cache_row):
        self._cache_row = cache_row

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    @asynccontextmanager
    async def begin_nested(self):
        yield

    async def execute(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return _ScalarResult(self._cache_row)


class _FakeQueryCanceledError(Exception):
    sqlstate = "57014"


class _BudgetTimeoutStubDb:
    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    @asynccontextmanager
    async def begin_nested(self):
        yield

    async def rollback(self):
        return None

    async def execute(self, stmt, *args, **kwargs):  # noqa: ANN002, ANN003
        if "statement_timeout" in str(stmt).lower():
            return _ScalarResult(None)
        raise _FakeQueryCanceledError("canceling statement due to statement timeout")


@pytest.mark.asyncio
async def test_chart_cache_zero_release_kill_switch_env_and_redis(monkeypatch):
    """Both env var and Redis key disable readers/writers cleanly without DB calls."""
    monkeypatch.delenv(CHART_CACHE_ENABLED_ENV, raising=False)

    # Redis unreachable -> fail open.
    def _broken_redis(**kwargs):  # noqa: ANN003
        raise ConnectionError("redis unreachable")

    with patch("app.tasks.redis_state.get_redis_client", _broken_redis):
        assert is_chart_cache_enabled() is True

    # Explicit env kill switch.
    monkeypatch.setenv(CHART_CACHE_ENABLED_ENV, "0")
    assert is_chart_cache_enabled() is False

    # Env re-enabled, Redis key trips kill switch.
    monkeypatch.delenv(CHART_CACHE_ENABLED_ENV, raising=False)

    class _FakeRedis:
        def __init__(self, store: dict[str, bytes]):
            self._store = store

        def get(self, key: str):
            return self._store.get(key)

    redis_store = {CHART_CACHE_DISABLED_REDIS_KEY: b"1"}
    with patch("app.tasks.redis_state.get_redis_client", lambda **kw: _FakeRedis(redis_store)):
        assert is_chart_cache_enabled() is False

        market = SimpleNamespace(id=181, mutually_exclusive=True, source="kalshi", status="open")
        cutoff = datetime(2026, 6, 1, tzinfo=UTC)
        db = _NoDbAllowed()

        so_res = await read_cached_single_outcome_history(
            db,  # type: ignore[arg-type]
            market=market,
            target_outcome_id=10,
            all_outcome_ids=[10, 11],
            cutoff=cutoff,
            hours=4320,
            omit_over_sum_cap=True,
        )
        assert so_res.hit is False
        assert so_res.reason == "disabled"

        mkt_res = await read_cached_market_rows(
            db,  # type: ignore[arg-type]
            market=market,
            all_outcome_ids=[10, 11],
            cutoff=cutoff,
            hours=720,
        )
        assert mkt_res.hit is False
        assert mkt_res.reason == "disabled"
        assert enqueue_futures_chart_cache_fill(181, single_outcome_scope_key(10, 4320)) is False

        fill_res = await fill_futures_chart_cache_scope_async(db, 181, single_outcome_scope_key(10, 4320))  # type: ignore[arg-type]
        assert fill_res["terminal"] == COMPLETE
        assert fill_res["disabled"] is True

        maint_res = await maintain_futures_chart_cache_async(db)  # type: ignore[arg-type]
        assert maint_res["terminal"] == COMPLETE
        assert maint_res["disabled"] is True


@pytest.mark.asyncio
async def test_omit_over_sum_cap_payload_mismatch_and_board_scale_resolver(monkeypatch):
    """Payload flag mismatches force a miss/enqueue; resolver mirrors #14043 withheld rules."""
    monkeypatch.delenv(CHART_CACHE_ENABLED_ENV, raising=False)
    default_decoded = decode_cached_rows_payload(
        encode_cached_rows_payload([], dense_mode=True, bucket_sec=3600)
    )
    assert default_decoded.omit_over_sum_cap is False

    scaled_blob = encode_cached_rows_payload(
        [],
        dense_mode=True,
        bucket_sec=3600,
        omit_over_sum_cap=True,
    )
    assert decode_cached_rows_payload(scaled_blob).omit_over_sum_cap is True

    now_utc = datetime.now(UTC)
    window_start = now_utc - timedelta(hours=4320)
    tail_from = bin_start_utc(now_utc, 3600)
    market = SimpleNamespace(id=181, mutually_exclusive=True, source="polymarket", status="open")
    fp = compute_market_fingerprint([10, 11], mutually_exclusive=True, source="polymarket")
    scope_key = single_outcome_scope_key(10, 4320)
    cache_row = SimpleNamespace(
        market_id=181,
        scope_key=scope_key,
        schema_version=CHART_CACHE_SCHEMA_VERSION,
        market_fingerprint=fp,
        fill_status="ready",
        dirty=False,
        window_cutoff=window_start - timedelta(hours=2),
        watermark_captured_at=now_utc,
        tail_from=tail_from,
        rows_zlib=encode_cached_rows_payload([], dense_mode=True, bucket_sec=3600, omit_over_sum_cap=False),
        carry_state_zlib=None,
        last_read_at=now_utc,
    )
    enqueued: list[tuple[int, str]] = []
    with (
        patch("app.tasks.redis_state.get_redis_client", lambda **kw: SimpleNamespace(get=lambda k: None)),
        patch(
            "app.services.futures_chart_cache.enqueue_futures_chart_cache_fill",
            side_effect=lambda mid, skey: enqueued.append((mid, skey)) or True,
        ),
    ):
        res = await read_cached_single_outcome_history(
            _CachedRowStubDb(cache_row),  # type: ignore[arg-type]
            market=market,
            target_outcome_id=10,
            all_outcome_ids=[10, 11],
            cutoff=window_start,
            hours=4320,
            enqueue_on_miss=True,
            omit_over_sum_cap=True,
        )
    assert res.hit is False
    assert res.reason == "omit_cap_mismatch"
    assert enqueued == [(181, scope_key)]

    # Verify _resolve_market_omit_over_sum_cap agrees with #14043 withheld rule.
    stamp = now_utc - timedelta(hours=1)
    outcomes = [
        SimpleNamespace(
            id=10,
            external_id="o10",
            name="A",
            current_probability=0.55,
            is_winner=None,
            resolution_source=None,
            last_updated=stamp,
            yes_bid=None,
            yes_ask=None,
            last_price=None,
        ),
        SimpleNamespace(
            id=11,
            external_id="o11",
            name="B",
            current_probability=0.60,
            is_winner=None,
            resolution_source=None,
            last_updated=stamp,
            yes_bid=None,
            yes_ask=None,
            last_price=None,
        ),
    ]
    mkt = SimpleNamespace(
        id=181,
        mutually_exclusive=True,
        source="polymarket",
        status="open",
        outcomes=outcomes,
    )
    with patch(
        "app.services.futures_chart_cache.withheld_price_outcome_ids",
        new=AsyncMock(return_value=set()),
    ):
        assert await _resolve_market_omit_over_sum_cap(_NoDbAllowed(), mkt) is True  # type: ignore[arg-type]

    with patch(
        "app.services.futures_chart_cache.withheld_price_outcome_ids",
        new=AsyncMock(return_value={11}),
    ):
        assert await _resolve_market_omit_over_sum_cap(_NoDbAllowed(), mkt) is False  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_chart_cache_readers_propagate_chart_budget_exceeded(monkeypatch):
    """Under an active #14243 deadline, query timeouts raise ChartBudgetExceeded cleanly."""
    monkeypatch.delenv(CHART_CACHE_ENABLED_ENV, raising=False)
    market = SimpleNamespace(id=181, mutually_exclusive=True, source="kalshi", status="open")
    cutoff = datetime(2026, 6, 1, tzinfo=UTC)
    db = _BudgetTimeoutStubDb()
    token = CURRENT_CHART_DEADLINE.set(time.monotonic() + 5.0)
    try:
        with patch("app.tasks.redis_state.get_redis_client", lambda **kw: SimpleNamespace(get=lambda k: None)):
            with pytest.raises(ChartBudgetExceeded):
                await read_cached_single_outcome_history(
                    db,  # type: ignore[arg-type]
                    market=market,
                    target_outcome_id=10,
                    all_outcome_ids=[10, 11],
                    cutoff=cutoff,
                    hours=4320,
                )
            with pytest.raises(ChartBudgetExceeded):
                await read_cached_market_rows(
                    db,  # type: ignore[arg-type]
                    market=market,
                    all_outcome_ids=[10, 11],
                    cutoff=cutoff,
                    hours=720,
                )
    finally:
        CURRENT_CHART_DEADLINE.reset(token)


def test_enqueue_helper_respects_kill_switch_without_redis_or_delay(monkeypatch):
    """Fable guard #1: enqueue_futures_chart_cache_fill must return False under kill switch."""
    called = {"redis": 0, "delay": 0}

    def _fail_redis(**kwargs):  # noqa: ANN003
        called["redis"] += 1
        raise AssertionError("redis must not be touched when chart cache kill switch is active")

    def _fail_delay(*args, **kwargs):  # noqa: ANN002, ANN003
        called["delay"] += 1
        raise AssertionError("celery delay must not be called when chart cache kill switch is active")

    monkeypatch.setenv(CHART_CACHE_ENABLED_ENV, "0")
    with (
        patch("app.tasks.redis_state.get_redis_client", _fail_redis),
        patch("app.tasks.fill_futures_chart_cache_scope.delay", _fail_delay),
    ):
        assert enqueue_futures_chart_cache_fill(181, single_outcome_scope_key(10, 4320)) is False
    assert called == {"redis": 0, "delay": 0}


def test_cache_row_is_usable_enforces_48h_stale_bypass_for_open_markets():
    """Fable guard #2: open rows >48h old miss as stale; settled past grace stay usable."""
    now_utc = datetime(2024, 6, 15, 12, 0, tzinfo=UTC)
    fp = compute_market_fingerprint([10, 11], mutually_exclusive=True, source="kalshi")
    open_market = SimpleNamespace(
        id=181,
        mutually_exclusive=True,
        source="kalshi",
        status="open",
        resolution_date=None,
    )
    stale_row = SimpleNamespace(
        schema_version=CHART_CACHE_SCHEMA_VERSION,
        market_fingerprint=fp,
        dirty=False,
        fill_status="ready",
        tail_from=now_utc - timedelta(hours=50),
        watermark_captured_at=now_utc - timedelta(hours=49),
        window_cutoff=now_utc - timedelta(hours=4320),
    )
    assert _cache_row_is_usable(
        stale_row,
        fingerprint=fp,
        market=open_market,
        request_cutoff=now_utc - timedelta(hours=4320),
        now_utc=now_utc,
    ) == (False, "stale")

    fresh_row = SimpleNamespace(
        **{**stale_row.__dict__, "watermark_captured_at": now_utc - timedelta(hours=47)}
    )
    assert _cache_row_is_usable(
        fresh_row,
        fingerprint=fp,
        market=open_market,
        request_cutoff=now_utc - timedelta(hours=4320),
        now_utc=now_utc,
    ) == (True, "hit")

    settled_market = SimpleNamespace(
        id=181,
        mutually_exclusive=True,
        source="kalshi",
        status="settled",
        resolution_date=now_utc - timedelta(hours=72),
    )
    assert _cache_row_is_usable(
        SimpleNamespace(
            **{
                **stale_row.__dict__,
                "watermark_captured_at": now_utc - timedelta(hours=36),
            }
        ),
        fingerprint=fp,
        market=settled_market,
        request_cutoff=now_utc - timedelta(hours=4320),
        now_utc=now_utc,
    ) == (True, "hit")


@pytest.mark.asyncio
async def test_narrower_stored_window_cutoff_never_serves_wider_request(monkeypatch):
    """Fable guard #3: a stored row with window_cutoff later than requested misses cleanly."""
    monkeypatch.delenv(CHART_CACHE_ENABLED_ENV, raising=False)
    now_utc = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    request_cutoff = now_utc - timedelta(hours=4320)
    market = SimpleNamespace(id=181, mutually_exclusive=True, source="kalshi", status="open")
    fp = compute_market_fingerprint([10, 11], mutually_exclusive=True, source="kalshi")
    scope_key = single_outcome_scope_key(10, 4320)
    narrow_row = SimpleNamespace(
        market_id=181,
        scope_key=scope_key,
        schema_version=CHART_CACHE_SCHEMA_VERSION,
        market_fingerprint=fp,
        dirty=False,
        fill_status="ready",
        tail_from=bin_start_utc(now_utc, 3600),
        watermark_captured_at=now_utc,
        window_cutoff=request_cutoff + timedelta(hours=24),
        rows_zlib=encode_cached_rows_payload([], dense_mode=False, bucket_sec=3600),
        carry_state_zlib=None,
        last_read_at=now_utc,
    )
    assert _cache_row_is_usable(
        narrow_row,
        fingerprint=fp,
        market=market,
        request_cutoff=request_cutoff,
        now_utc=now_utc,
    ) == (False, "window_cutoff_narrower")

    enqueued: list[tuple[int, str]] = []
    with (
        patch("app.tasks.redis_state.get_redis_client", lambda **kw: SimpleNamespace(get=lambda k: None)),
        patch(
            "app.services.futures_chart_cache.enqueue_futures_chart_cache_fill",
            side_effect=lambda mid, skey: enqueued.append((mid, skey)) or True,
        ),
    ):
        res = await read_cached_single_outcome_history(
            _CachedRowStubDb(narrow_row),  # type: ignore[arg-type]
            market=market,
            target_outcome_id=10,
            all_outcome_ids=[10, 11],
            cutoff=request_cutoff,
            hours=4320,
            enqueue_on_miss=True,
        )
    assert res.hit is False
    assert res.reason == "window_cutoff_narrower"
    assert enqueued == [(181, scope_key)]


@pytest.mark.asyncio
async def test_fill_enforces_4mib_scope_cap_and_250k_row_cap(monkeypatch):
    """Fable guards #4 & #5: byte cap and row cap fail safely without storing over-cap blobs."""
    async with _sqlite_session_maker() as Session:
        now = datetime(2024, 6, 15, 12, 0, tzinfo=UTC)
        async with Session() as s:
            m = FuturesMarket(
                id=901,
                source="kalshi",
                external_id="m-901",
                name="Cap Guard Market",
                status="open",
                mutually_exclusive=True,
                volume=1000,
            )
            o = FuturesOutcome(
                id=9011,
                market_id=901,
                external_id="o-9011",
                name="Outcome A",
                current_probability=0.5,
                last_updated=now,
            )
            s.add_all([m, o])
            s.add_all(
                [
                    FuturesOddsSnapshot(
                        outcome_id=9011,
                        bookmaker="kalshi",
                        probability=0.45 + 0.01 * i,
                        captured_at=now - timedelta(days=5 - i),
                    )
                    for i in range(4)
                ]
            )
            await s.commit()

        # Guard #4: 4 MiB byte cap fails cleanly when compressed payload exceeds ceiling.
        monkeypatch.setattr(futures_cc_service, "MAX_SINGLE_ROW_ZLIB_BYTES", 32)
        async with Session() as s:
            r_bytes = await fill_futures_chart_cache_scope_async(
                s, 901, market_scope_key(hours=720), now=now, force_full_rebuild=True
            )
            assert r_bytes["terminal"] == FAILED
            assert r_bytes["reason"] == "byte_cap_exceeded"
            row_b = (
                await s.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == 901,
                        FuturesChartCache.scope_key == "market:h720",
                    )
                )
            ).scalar_one()
            assert row_b.fill_status == "failed"
            assert "MAX_SINGLE_ROW_ZLIB_BYTES" in (row_b.last_fill_error or "")

        # Guard #5: 250k row cap fails cleanly before buffering oversized row count.
        monkeypatch.setattr(futures_cc_service, "MAX_SINGLE_ROW_ZLIB_BYTES", 4 * 1024 * 1024)
        monkeypatch.setattr(futures_cc_service, "MAX_MARKET_SCOPE_ROWS", 2)
        async with Session() as s:
            r_rows = await fill_futures_chart_cache_scope_async(
                s, 901, market_scope_key(hours=720), now=now, force_full_rebuild=True
            )
            assert r_rows["terminal"] == FAILED
            assert r_rows["reason"] == "row_cap_exceeded"
            row_r = (
                await s.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == 901,
                        FuturesChartCache.scope_key == "market:h720",
                    )
                )
            ).scalar_one()
            assert row_r.fill_status == "failed"
            assert "MAX_MARKET_SCOPE_ROWS" in (row_r.last_fill_error or "")


@pytest.mark.asyncio
async def test_sqlite_late_write_cas_race_recovers_and_includes_late_point(monkeypatch):
    """Mid-fill dirty/rewind mark increments row_version, triggers CAS reload, and retains late row."""
    async with _sqlite_session_maker() as Session:
        base_now = datetime(2024, 6, 15, 12, 0, tzinfo=UTC)
        async with Session() as s:
            mkt = FuturesMarket(
                id=902,
                source="odds_api",
                external_id="m-902",
                name="Race Market",
                status="open",
                mutually_exclusive=True,
                volume=5000,
            )
            o1 = FuturesOutcome(
                id=9021,
                market_id=902,
                external_id="o-9021",
                name="Team A",
                current_probability=0.5,
                last_updated=base_now,
            )
            o2 = FuturesOutcome(
                id=9022,
                market_id=902,
                external_id="o-9022",
                name="Team B",
                current_probability=0.5,
                last_updated=base_now,
            )
            s.add_all([mkt, o1, o2])
            for day_off in range(175, 1, -5):
                s.add(
                    FuturesOddsSnapshot(
                        outcome_id=9021,
                        bookmaker="book_a",
                        probability=0.5,
                        captured_at=base_now - timedelta(days=day_off),
                    )
                )
            await s.commit()

        late_ts = base_now - timedelta(days=150)
        scope = market_scope_key(hours=4320)
        real_upsert = futures_cc_service._upsert_cache_row
        seen = {"marked": 0}

        async def racing_upsert(db, *, market_id, scope_key, values):
            cur = values.get("fill_cursor_at")
            if (
                seen["marked"] == 0
                and cur is not None
                and futures_cc_service.ensure_utc(cur) > late_ts + timedelta(days=14)
            ):
                async with Session() as s2:
                    await s2.execute(
                        insert(FuturesOddsSnapshot),
                        [
                            {
                                "outcome_id": 9021,
                                "bookmaker": "book_a",
                                "probability": 0.88,
                                "captured_at": late_ts,
                                "reading_count": 1,
                            }
                        ],
                    )
                    seen["marked"] = await mark_futures_chart_cache_dirty(
                        s2, [9021], earliest_ts=late_ts
                    )
                    await s2.commit()
            return await real_upsert(db, market_id=market_id, scope_key=scope_key, values=values)

        monkeypatch.setattr(futures_cc_service, "_upsert_cache_row", racing_upsert)
        async with Session() as s:
            res = await fill_futures_chart_cache_scope_async(s, 902, scope, now=base_now)
        assert seen["marked"] >= 1
        assert res["terminal"] == COMPLETE
        assert res["cas_conflicts"] >= 1

        async with Session() as s:
            row = (
                await s.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == 902,
                        FuturesChartCache.scope_key == scope,
                    )
                )
            ).scalar_one()
            assert row.fill_status == "ready"
            assert row.dirty is False
            payload = decode_cached_rows_payload(row.rows_zlib)
            assert any(abs(r.probability - 0.88) < 1e-6 for r in payload.rows)
            assert row.fold_sig_text is not None


@pytest.mark.asyncio
async def test_corrupt_blob_readers_fallback_enqueue_and_maintenance_rebuilds(monkeypatch, caplog):
    """Corrupt rows_zlib never raises on read, logs error, flags in drift check, and rebuilds."""
    monkeypatch.delenv(CHART_CACHE_ENABLED_ENV, raising=False)
    async with _sqlite_session_maker() as Session:
        base_now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        async with Session() as s:
            mkt = FuturesMarket(
                id=903,
                source="kalshi",
                external_id="m-903",
                name="Corrupt Blob Market",
                status="open",
                mutually_exclusive=True,
                volume=1000,
            )
            o1 = FuturesOutcome(
                id=9031,
                market_id=903,
                external_id="o-9031",
                name="Side A",
                current_probability=0.6,
                last_updated=base_now,
            )
            s.add_all([mkt, o1])
            s.add(
                FuturesOddsSnapshot(
                    outcome_id=9031,
                    bookmaker="kalshi",
                    probability=0.6,
                    captured_at=base_now - timedelta(days=10),
                )
            )
            await s.commit()

        so_scope = single_outcome_scope_key(9031, 4320)
        mkt_scope = market_scope_key(hours=720)
        async with Session() as s:
            assert (await fill_futures_chart_cache_scope_async(s, 903, so_scope, now=base_now))["terminal"] == COMPLETE
            assert (await fill_futures_chart_cache_scope_async(s, 903, mkt_scope, now=base_now))["terminal"] == COMPLETE
            await s.execute(
                update(FuturesChartCache)
                .where(FuturesChartCache.market_id == 903)
                .values(rows_zlib=b"corrupt-not-zlib")
            )
            await s.commit()

        enqueued: list[tuple[int, str]] = []
        monkeypatch.setattr(
            futures_cc_service,
            "enqueue_futures_chart_cache_fill",
            lambda mid, skey: enqueued.append((mid, skey)) or True,
        )
        with (
            patch("app.tasks.redis_state.get_redis_client", lambda **kw: SimpleNamespace(get=lambda k: None)),
            caplog.at_level(logging.INFO),
        ):
            async with Session() as s:
                res_so = await read_cached_single_outcome_history(
                    s,
                    market=mkt,
                    target_outcome_id=9031,
                    all_outcome_ids=[9031],
                    cutoff=base_now - timedelta(hours=4320),
                    hours=4320,
                    enqueue_on_miss=True,
                )
                res_mkt = await read_cached_market_rows(
                    s,
                    market=mkt,
                    all_outcome_ids=[9031],
                    cutoff=base_now - timedelta(hours=720),
                    hours=720,
                    enqueue_on_miss=True,
                )
                assert res_so.hit is False and res_so.reason == "decode_error"
                assert res_mkt.hit is False and res_mkt.reason == "decode_error"
                assert set(enqueued) == {(903, so_scope), (903, mkt_scope)}

                drifted = await _select_out_of_step_cache_scopes(s)
                assert set(drifted) == {(903, so_scope), (903, mkt_scope)}

                with patch.object(futures_cc_service, "flush_recorded_chart_cache_reads", AsyncMock(return_value=0)):
                    found = await maintain_futures_chart_cache_async(s, now=base_now, force_fold_check=True)
                    assert found["charts_found_out_of_step"] == 2
                    maint = await maintain_futures_chart_cache_async(s, now=base_now)
                assert maint["terminal"] == COMPLETE
                assert maint["charts_brought_back_in_step"] == 2

                # Now healthy hit logs decode latency and cached row count.
                caplog.clear()
                res_ok = await read_cached_single_outcome_history(
                    s,
                    market=mkt,
                    target_outcome_id=9031,
                    all_outcome_ids=[9031],
                    cutoff=base_now - timedelta(hours=4320),
                    hours=4320,
                    enqueue_on_miss=False,
                )
                assert res_ok.hit is True
                assert any(
                    "futures_chart_cache hit " in rec.message
                    and "decode_ms=" in rec.message
                    and "cached_rows=" in rec.message
                    for rec in caplog.records
                )


@pytest.mark.asyncio
async def test_mark_dirty_and_drift_check_skip_blob_loads_on_healthy_rows():
    """Fable notes #3 & #4: ingest dirty check & drift check read small columns without blobs."""
    base_now = datetime(2024, 6, 15, 12, 0, tzinfo=UTC)
    sql_log: list[str] = []
    engine = create_engine("sqlite://")
    tables = [
        Base.metadata.tables[n]
        for n in ("futures_markets", "futures_outcomes", "futures_odds_snapshots", "futures_chart_cache")
    ]
    Base.metadata.create_all(engine, tables=tables)

    @event.listens_for(engine, "before_cursor_execute")
    def _capture_sql(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        _ = (conn, cursor, parameters, context, executemany)
        sql_log.append(statement)

    try:
        from tests.test_futures_chart_cache_14002 import _AsyncSqliteShim

        maker = lambda: _SASession(engine, expire_on_commit=False)  # noqa: E731
        async with _AsyncSqliteShim(maker) as s:
            mkt = FuturesMarket(
                id=904,
                source="kalshi",
                external_id="m-904",
                name="Column Projection Market",
                status="open",
                mutually_exclusive=True,
                volume=1000,
            )
            o1 = FuturesOutcome(
                id=9041,
                market_id=904,
                external_id="o-9041",
                name="Side A",
                current_probability=0.55,
                last_updated=base_now,
            )
            s.add_all([mkt, o1])
            s.add(
                FuturesOddsSnapshot(
                    outcome_id=9041,
                    bookmaker="kalshi",
                    probability=0.55,
                    captured_at=base_now - timedelta(days=5),
                )
            )
            await s.commit()
            assert (await fill_futures_chart_cache_scope_async(s, 904, market_scope_key(hours=720), now=base_now))["terminal"] == COMPLETE

            sql_log.clear()
            marked = await mark_futures_chart_cache_dirty(
                s, [9041], earliest_ts=base_now + timedelta(minutes=5)
            )
            assert marked == 0
            assert sql_log
            assert not any("carry_state_zlib" in stmt or "rows_zlib" in stmt for stmt in sql_log)

            sql_log.clear()
            drifted = await _select_out_of_step_cache_scopes(s)
            assert drifted == []
            assert sql_log
            assert not any("carry_state_zlib" in stmt for stmt in sql_log)
            assert not any("SELECT futures_chart_cache.rows_zlib" in stmt for stmt in sql_log)
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_dirty_mark_with_no_time_increments_row_version_and_blocks_stale_cas():
    """#14291 guard: no-time bulk dirty mark (`earliest_ts=None`) must advance `row_version`."""
    base_now = datetime(2024, 6, 15, 12, 0, tzinfo=UTC)
    async with _sqlite_session_maker() as Session:
        async with Session() as s:
            s.add_all(
                [
                    FuturesMarket(
                        id=905,
                        source="kalshi",
                        external_id="m-905",
                        name="No-Time Version Guard Market",
                        status="open",
                        mutually_exclusive=True,
                        volume=1000,
                    ),
                    FuturesOutcome(
                        id=9051,
                        market_id=905,
                        external_id="o-9051",
                        name="Side A",
                        current_probability=0.55,
                        last_updated=base_now,
                    ),
                    FuturesOddsSnapshot(
                        outcome_id=9051,
                        bookmaker="kalshi",
                        probability=0.55,
                        captured_at=base_now - timedelta(days=5),
                    ),
                ]
            )
            await s.commit()

        scope = market_scope_key(hours=720)
        async with Session() as s:
            res = await fill_futures_chart_cache_scope_async(s, 905, scope, now=base_now)
            assert res["terminal"] == COMPLETE
            await s.commit()

        async with Session() as s:
            before_row = (
                await s.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == 905,
                        FuturesChartCache.scope_key == scope,
                    )
                )
            ).scalar_one()
            version_before = int(before_row.row_version)
            assert before_row.dirty is False
            assert before_row.fill_status == "ready"

            marked = await mark_futures_chart_cache_dirty(s, [9051], earliest_ts=None)
            assert marked == 1
            await s.commit()

            # A concurrent fill still holding the pre-mark `row_version` must be refused by CAS.
            stale_won = await futures_cc_service._upsert_cache_row(
                s,
                market_id=905,
                scope_key=scope,
                values={
                    "dirty": False,
                    "fill_status": "ready",
                    "_expected_row_version": version_before,
                },
            )
            assert stale_won is False
            await s.commit()

        async with Session() as s:
            after_row = (
                await s.execute(
                    select(FuturesChartCache).where(
                        FuturesChartCache.market_id == 905,
                        FuturesChartCache.scope_key == scope,
                    )
                )
            ).scalar_one()
            assert after_row.dirty is True
            assert int(after_row.row_version) == version_before + 1
            assert after_row.rows_zlib == b""
            assert after_row.carry_state_zlib is None
            assert after_row.tail_from is None
