"""Class guard tests for fast long-range whole-market chart history (#14466)."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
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
from app.utils.futures_page_cache import MAX_ENTRY_BYTES
from app.utils.whole_market_history import (
    WHOLE_MARKET_LONG_TARGET_INSTANTS,
    filter_time_indexed_by_instants,
    select_whole_market_kept_instants,
    thin_outcome_time_groups_to_instants,
    whole_market_long_bucket_seconds,
)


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
        bucket_sec=whole_market_long_bucket_seconds(4320),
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


def test_whole_market_thinning_preserves_endpoints_columns_and_staggered_outcomes():
    """Shared timestamps stay exact; staggered per-outcome timestamps avoid starvation."""
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    bucket_sec = whole_market_long_bucket_seconds(720)
    # 1,440 half-hour staggered instants across 3 outcomes (0s, +10s, +20s) -> exceeds 360.
    quotes = {}
    outcome_time_groups: dict[int, dict[datetime, list[str]]] = {1: {}, 2: {}, 3: {}}
    col = {"kalshi": {1: 0.4, 2: 0.35, 3: 0.25}}
    for idx in range(1440):
        base = t0 + timedelta(minutes=30 * idx)
        t_a = base
        t_b = base + timedelta(seconds=10)
        t_c = base + timedelta(seconds=20)
        quotes[t_a] = col
        quotes[t_b] = col
        quotes[t_c] = col
        outcome_time_groups[1][t_a] = ["a"]
        outcome_time_groups[2][t_b] = ["b"]
        outcome_time_groups[3][t_c] = ["c"]

    kept = select_whole_market_kept_instants(
        quotes.keys(),
        max_instants=WHOLE_MARKET_LONG_TARGET_INSTANTS,
        bucket_seconds=bucket_sec,
    )
    assert len(kept) <= WHOLE_MARKET_LONG_TARGET_INSTANTS
    assert t0 in kept
    assert max(quotes.keys()) in kept

    thinned_groups = thin_outcome_time_groups_to_instants(
        outcome_time_groups,
        kept,
        quotes,
        max_instants=WHOLE_MARKET_LONG_TARGET_INSTANTS,
        bucket_seconds=bucket_sec,
    )
    thinned_quotes = filter_time_indexed_by_instants(quotes, kept)
    assert len(thinned_quotes) == len(kept)
    for oid in (1, 2, 3):
        assert len(thinned_groups[oid]) >= 300
        assert set(thinned_groups[oid].keys()).issubset(kept)


def test_long_range_board_devig_and_payload_budget_class_guard():
    """Class guard: 53-outcome x 2,500-instant board devigs <0.5s and fits page cache budget."""
    from app.utils.whole_market_history import whole_market_target_instants

    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    oids = list(range(1, 54))
    target_cap = whole_market_target_instants(len(oids))
    col = {"kalshi": {oid: round(1.0 / len(oids), 4) for oid in oids}}
    quotes = {t0 + timedelta(minutes=30 * idx): col for idx in range(2500)}
    bucket_sec = whole_market_long_bucket_seconds(4320, max_instants=target_cap)
    # Warm lazy imports before timing steady-state devig + thinning cost.
    devigged_consensus_by_time({t0: col}, mutually_exclusive=True)
    t_start = time.perf_counter()
    kept = select_whole_market_kept_instants(
        quotes.keys(),
        max_instants=target_cap,
        bucket_seconds=bucket_sec,
    )
    thinned_quotes = filter_time_indexed_by_instants(quotes, kept)
    devigged = devigged_consensus_by_time(thinned_quotes, mutually_exclusive=True)
    elapsed = time.perf_counter() - t_start

    payload = {
        "outcomes": [
            {
                "outcome_id": oid,
                "history": [
                    {
                        "timestamp": ts.isoformat(),
                        "probability": devigged[ts][oid],
                        "american_odds": None,
                        "bookmaker": "consensus",
                    }
                    for ts in sorted(devigged.keys())
                ],
            }
            for oid in oids
        ]
    }
    raw_bytes = len(json.dumps(payload).encode("utf-8"))
    assert elapsed < 0.5, f"thinned devig took too long: {elapsed:.3f}s"
    assert len(devigged) <= target_cap
    assert raw_bytes < MAX_ENTRY_BYTES, (
        f"thinned 53-outcome payload {raw_bytes} >= page cache limit {MAX_ENTRY_BYTES}"
    )
