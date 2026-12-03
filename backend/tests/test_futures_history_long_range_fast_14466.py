"""Class guard tests for fast unthinned long-range chart history (#14466)."""

from __future__ import annotations

import math
import random
import statistics
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.models.models import FuturesChartCache
from app.services.futures_chart_cache import (
    CHART_CACHE_ENABLED_ENV,
    compute_market_fingerprint,
    encode_cached_rows_payload,
    read_cached_market_rows,
)
from app.utils.futures_history_basis import devigged_consensus_by_time
from app.utils.odds_math import aggregate_probabilities
from app.utils.outcome_display import normalize_display_probs


class _MultiRowResult:
    def __init__(self, rows: list):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _SupersetStubDb:
    def __init__(self, cache_rows: list[FuturesChartCache]):
        self._cache_rows = cache_rows

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))

    class _Nested:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    def begin_nested(self):
        return self._Nested()

    async def execute(self, stmt, *args, **kwargs):  # noqa: ANN002, ANN003
        stmt_text = str(stmt)
        if "futures_chart_cache" in stmt_text and "SELECT" in stmt_text.upper():
            return _MultiRowResult(self._cache_rows)
        return _MultiRowResult([])

    async def commit(self):
        return None


def _make_cache_row(
    *,
    market_id: int,
    scope_key: str,
    window_start: datetime,
    built_at: datetime,
    outcome_ids: list[int],
    snapshot_times: list[datetime],
) -> FuturesChartCache:
    fp = compute_market_fingerprint(
        outcome_ids, mutually_exclusive=True, source="kalshi"
    )
    snapshots = [
        SimpleNamespace(
            outcome_id=oid,
            bookmaker="kalshi",
            probability=round(1.0 / len(outcome_ids), 6),
            yes_bid=None,
            yes_ask=None,
            last_price=None,
            captured_at=ts,
            reading_count=1,
            valid_until=ts,
        )
        for ts in snapshot_times
        for oid in outcome_ids
    ]
    rows_zlib = encode_cached_rows_payload(
        snapshots,
        dense_mode=True,
        bucket_sec=3600,
        omit_over_sum_cap=False,
    )
    return FuturesChartCache(
        market_id=market_id,
        scope_key=scope_key,
        schema_version=1,
        market_fingerprint=fp,
        window_cutoff=window_start,
        fill_status="ready",
        watermark_captured_at=max(snapshot_times),
        tail_from=built_at + timedelta(hours=1),
        row_count=len(snapshots),
        rows_zlib=rows_zlib,
        built_at=built_at,
        last_read_at=built_at,
        dirty=False,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("wider_scope", ["market:h4320", "market:full"])
async def test_read_cached_market_rows_reuses_wider_warm_scope_for_30d_only(
    monkeypatch, wider_scope: str
):
    """30d (hours=720) hits warm market:h4320 or market:full and slices to cutoff; 7d stays direct."""
    monkeypatch.delenv(CHART_CACHE_ENABLED_ENV, raising=False)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    outcome_ids = [101, 102, 103]
    old_ts = now - timedelta(days=90)
    mid_ts = now - timedelta(days=20)
    recent_ts = now - timedelta(minutes=20)
    cache_row = _make_cache_row(
        market_id=501,
        scope_key=wider_scope,
        window_start=now - timedelta(days=180),
        built_at=now - timedelta(minutes=5),
        outcome_ids=outcome_ids,
        snapshot_times=[old_ts, mid_ts, recent_ts],
    )
    db = _SupersetStubDb([cache_row])
    market = SimpleNamespace(
        id=501,
        mutually_exclusive=True,
        source="kalshi",
        status="open",
        created_at=now - timedelta(days=200),
    )

    enqueued: list[tuple[int, str]] = []
    with (
        patch(
            "app.tasks.redis_state.get_redis_client",
            lambda **kw: SimpleNamespace(get=lambda k: None),
        ),
        patch(
            "app.services.futures_chart_cache.enqueue_futures_chart_cache_fill",
            side_effect=lambda mid, scope: enqueued.append((mid, scope)) or True,
        ),
    ):
        res_30d = await read_cached_market_rows(
            db,  # type: ignore[arg-type]
            market=market,
            all_outcome_ids=outcome_ids,
            cutoff=now - timedelta(hours=720),
            hours=720,
            full_range=False,
            enqueue_on_miss=True,
        )
        assert res_30d.hit is True
        assert enqueued == []
        returned_times = {r.captured_at for r in res_30d.rows}
        assert returned_times == {mid_ts, recent_ts}
        assert old_ts not in returned_times

        # 7d (hours=168) keeps direct lookup without decoding wider 180d payloads.
        db_7d = _SupersetStubDb([])
        res_7d = await read_cached_market_rows(
            db_7d,  # type: ignore[arg-type]
            market=market,
            all_outcome_ids=outcome_ids,
            cutoff=now - timedelta(hours=168),
            hours=168,
            full_range=False,
            enqueue_on_miss=False,
        )
        assert res_7d.hit is False


def test_aggregate_probabilities_and_allocate_whole_false_preserve_exact_parity():
    """Class guard: fast mean and allocate_whole=False keep exact float parity."""
    sample = [0.123456, 0.234567, 0.345678, 0.456789]
    assert aggregate_probabilities(sample, method="mean") == pytest.approx(
        statistics.mean(sample), abs=1e-12
    )
    assert aggregate_probabilities(sample, method="trimmed_mean") == pytest.approx(
        statistics.mean(sorted(sample)[1:-1]), abs=1e-12
    )
    # Order-independent C Shewchuk summation avoids PYTHONHASHSEED rounding drift (#11105 / #14466).
    assert round(aggregate_probabilities([0.6744, 0.6744, 0.6744, 0.6654]), 4) == 0.6722
    assert round(aggregate_probabilities([0.6654, 0.6744, 0.6744, 0.6744]), 4) == 0.6722

    # Scaled normal field
    rows_a = [{"name": f"Team {i}", "probability": p} for i, p in enumerate([0.60, 0.50, 0.25])]
    rows_b = [dict(r) for r in rows_a]
    assert normalize_display_probs(rows_a, allocate_whole=True) is True
    assert normalize_display_probs(rows_b, allocate_whole=False) is True
    assert [r["probability"] for r in rows_a] == [r["probability"] for r in rows_b]
    assert "rendered_percent" not in rows_b[0]

    # Open kalshi_no_bid unscaled field
    nobid_a = [
        {"name": "A", "probability": 0.42, "kalshi_no_bid": False},
        {"name": "B", "probability": 0.31, "kalshi_no_bid": False},
        {"name": "C", "probability": 0.90, "kalshi_no_bid": True},
    ]
    nobid_b = [dict(r) for r in nobid_a]
    assert normalize_display_probs(nobid_a, allocate_whole=True) is False
    assert normalize_display_probs(nobid_b, allocate_whole=False) is False
    assert [r["probability"] for r in nobid_a] == [r["probability"] for r in nobid_b]


def test_unthinned_devigged_consensus_by_time_speed_and_exact_memo_parity(monkeypatch):
    """Class guard: 25-outcome x 6,000-instant unthinned devig counts work, not wall clock."""
    import app.utils.odds_math as odds_math_mod

    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    oids = list(range(1, 26))
    # Warm lazy imports inside devigged_consensus_by_time
    devigged_consensus_by_time(
        {
            t0: {
                "kalshi": {oid: round(1.0 / len(oids), 6) for oid in oids},
                "draftkings": {oid: round(1.18 / len(oids), 6) for oid in oids},
            }
        },
        mutually_exclusive=True,
    )

    # Guard that interior points stay off statistics.mean (counted work, not seconds).
    mean_calls = 0
    orig_mean = odds_math_mod.mean

    def _counting_mean(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal mean_calls
        mean_calls += 1
        return orig_mean(*args, **kwargs)

    monkeypatch.setattr(odds_math_mod, "mean", _counting_mean)

    # 1. Mixed flat stretches: consecutive-instant memoization skips repeat devig_consensus calls
    quotes_mixed = {}
    for i in range(6000):
        step = (i // 10) * 1e-5
        quotes_mixed[t0 + timedelta(minutes=30 * i)] = {
            "kalshi": {
                oid: round(
                    1.0 / 25 + (step if oid == 1 else -step / 24),
                    6,
                )
                for oid in oids
            },
            "draftkings": {oid: round(1.18 / 25, 6) for oid in oids},
        }
    orig_devig = odds_math_mod.devig_consensus
    devig_calls = 0

    def _counting_devig(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal devig_calls
        devig_calls += 1
        return orig_devig(*args, **kwargs)

    monkeypatch.setattr(odds_math_mod, "devig_consensus", _counting_devig)
    res_mixed = devigged_consensus_by_time(quotes_mixed, mutually_exclusive=True)
    assert len(res_mixed) == 6000
    assert devig_calls == 600, f"expected 600 distinct devig calls across 6000 instants, got {devig_calls}"
    # Over 600 * 25 = 15,000 aggregate_probabilities calls, >99% avoid statistics.mean.
    assert mean_calls < 150

    # Parity check between repeated instant and first instant of a stretch
    for base_idx in (0, 100, 500):
        t_first = t0 + timedelta(minutes=30 * base_idx)
        t_rep = t0 + timedelta(minutes=30 * (base_idx + 5))
        assert res_mixed[t_rep] == res_mixed[t_first]
        assert res_mixed[t_rep] is not res_mixed[t_first]


def test_aggregate_probabilities_matches_statistics_mean_whole_percent_over_seeded_and_boundary_cases():
    """Fable guard: whole percents and 1-decimal (<10%, >99%) match statistics.mean across seeded + boundary cases."""
    rng = random.Random(14466)
    cases: list[list[float]] = [
        [round(rng.random(), rng.choice([2, 3, 4])) for _ in range(rng.randint(2, 9))]
        for _ in range(50_000)
    ]
    # Built half-percent / whole-percent boundary triples (k / 200 average)
    for k in range(1, 200):
        target_sum = k * 3 / 200.0
        for _ in range(5):
            a = round(rng.uniform(0.0, min(1.0, target_sum / 2.0)), 3)
            b = round(rng.uniform(0.0, min(1.0, target_sum - a)), 3)
            c = round(target_sum - a - b, 4)
            if 0.0 <= b <= 1.0 and 0.0 <= c <= 1.0:
                cases.append([a, b, c])
    # Built 0.05% / 0.1% one-decimal boundary triples (< 10% and > 99%, k / 2000 average)
    for k in (*range(1, 200), *range(1980, 2000)):
        target_sum = k * 3 / 2000.0
        for _ in range(5):
            a = round(rng.uniform(0.0, min(1.0, target_sum / 2.0)), 4)
            b = round(rng.uniform(0.0, min(1.0, target_sum - a)), 4)
            c = round(target_sum - a - b, 5)
            if 0.0 <= b <= 1.0 and 0.0 <= c <= 1.0:
                cases.append([a, b, c])
    # Exact specimen lists identified during review
    cases.append([0.84, 0.43, 0.36, 0.25, 0.09, 0.46])
    cases.append([0.106, 0.373, 0.076])

    for xs in cases:
        fast = aggregate_probabilities(xs, method="mean")
        exact = statistics.mean(xs)
        assert fast is not None
        assert math.floor(fast * 100) == math.floor(exact * 100), f"floor diff for {xs}: {fast} vs {exact}"
        fast_hu = int((Decimal(str(fast)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        exact_hu = int((Decimal(str(exact)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        assert fast_hu == exact_hu, f"half-up diff for {xs}: {fast} vs {exact}"
        if exact < 0.10 or exact > 0.99:
            assert math.floor(fast * 1000) == math.floor(exact * 1000), (
                f"1-decimal floor diff for {xs}: {fast} vs {exact}"
            )
            fast_hu_1d = (Decimal(str(fast)) * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            exact_hu_1d = (Decimal(str(exact)) * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            assert fast_hu_1d == exact_hu_1d, f"1-decimal half-up diff for {xs}: {fast} vs {exact}"
