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
from sqlalchemy import create_engine, delete, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session as _SASession

from app.models.models import Base, FuturesChartCache, FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
from app.services.futures_chart_cache import (
    CHART_CACHE_DISABLED_REDIS_KEY,
    CHART_CACHE_ENABLED_ENV,
    CHART_CACHE_SCHEMA_VERSION,
    _merge_global_extremes,
    _merge_prefix_and_tail_rows,
    _quotes_match,
    _resolve_market_omit_over_sum_cap,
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
    """Condition 3 (unit): detect un-dirtied prefix collapse, rebuild once, log count."""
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

        with caplog.at_level(logging.INFO, logger="app.services.futures_chart_cache"):
            async with Session() as s:
                s1 = await maintain_futures_chart_cache_async(s, now=now)
                assert s1["terminal"] == "complete"
                assert s1["charts_brought_back_in_step"] == 3
                assert "'charts_brought_back_in_step': 3" in caplog.text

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
            s2 = await maintain_futures_chart_cache_async(s, now=now)
            assert s2["charts_brought_back_in_step"] == 0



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
