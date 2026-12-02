"""#14141 (Cut #3): skip wasted class-pool & threshold-label scans on zero-budget runs."""

from __future__ import annotations

import pytest

from app.tasks import futures_price_refresh as fpr
from app.utils.feed_served_markets import SERVED_FRESH, ServedSignal
from tests.test_futures_price_refresh import _RunHarness, _brazil_class_row


class _ZeroBudgetSpyHarness(_RunHarness):
    """Spy on class/label/served queries through real `_refresh_stale_futures_prices`."""

    SERVED_ROW = (112996, "polymarket", "0xbrazil", 114_137_967, "45915", None)

    def __init__(self, *, served_ids=(112996,), class_rows=None):
        state = SERVED_FRESH if served_ids else "empty"
        signal = ServedSignal(state=state, ids=list(served_ids))
        super().__init__(
            signal=signal,
            class_rows=_brazil_class_row() if class_rows is None else class_rows,
        )
        self.class_scan_calls = 0
        self.label_scan_calls = 0
        self.label_skip_calls = 0
        self.executed_sql: list[str] = []

    class _Session(_RunHarness._Session):
        async def execute(self, statement, params=None):
            sql = str(statement)
            self.outer.executed_sql.append(sql)
            if "fm.id = ANY(:market_ids)" in sql and "SELECT COUNT(*)" not in sql:
                ids = set((params or {}).get("market_ids") or ())
                if self.outer.signal.ids and ids & set(self.outer.signal.ids):
                    return _RunHarness._Result([_ZeroBudgetSpyHarness.SERVED_ROW])
                return _RunHarness._Result([])
            return await super().execute(statement, params)

    async def run_with_spies(self, monkeypatch, **refresh_kwargs):
        real_class_scan = fpr._scan_candidates
        real_label_scan = fpr._scan_threshold_label_candidates
        real_label_skips = fpr._load_label_attempt_skips

        async def spy_class_scan(*args, **kwargs):
            self.class_scan_calls += 1
            return await real_class_scan(*args, **kwargs)

        async def spy_label_scan(*args, **kwargs):
            self.label_scan_calls += 1
            return await real_label_scan(*args, **kwargs)

        def spy_label_skips(market_ids):
            self.label_skip_calls += 1
            return real_label_skips(market_ids)

        monkeypatch.setattr(fpr, "_scan_candidates", spy_class_scan)
        monkeypatch.setattr(fpr, "_scan_threshold_label_candidates", spy_label_scan)
        monkeypatch.setattr(fpr, "_load_label_attempt_skips", spy_label_skips)
        return await self.run(monkeypatch, **refresh_kwargs)


@pytest.mark.asyncio
async def test_identity_only_zero_budget_skips_class_and_threshold_label_scans(
    monkeypatch,
):
    """`refresh_shown_futures_prices` skips ELIGIBLE_POOL_SQL & label scans."""
    harness = _ZeroBudgetSpyHarness(served_ids=(112996,))
    stats = await harness.run_with_spies(
        monkeypatch,
        kalshi_budget=0,
        polymarket_budget=0,
        threshold_label_per_run=0,
    )

    assert harness.class_scan_calls == 0
    assert harness.label_scan_calls == 0
    assert harness.label_skip_calls == 0
    assert not any("value_pool" in sql for sql in harness.executed_sql)
    assert stats["class_scan_skipped_zero_budget"] is True
    assert stats["class_scan_failed"] is False
    assert stats["remaining_stale"] is None
    assert stats["remaining_stale_skipped_zero_budget"] is True
    assert stats["threshold_label_pool"] == 0
    assert stats["threshold_label_pool_capped"] is False
    assert stats["threshold_label_read_elsewhere"] == 0
    assert stats["threshold_label_candidates"] == 0
    assert stats["served_attempted"] == 1
    assert stats["snapshots_written"] >= 1
    assert stats["terminal"] == "complete"


@pytest.mark.asyncio
async def test_positive_kalshi_budget_still_runs_class_scan(monkeypatch):
    harness = _ZeroBudgetSpyHarness(served_ids=(112996,))
    stats = await harness.run_with_spies(
        monkeypatch,
        kalshi_budget=5,
        polymarket_budget=0,
        threshold_label_per_run=0,
    )

    assert harness.class_scan_calls == 1
    assert harness.label_scan_calls == 0
    assert any(
        "SELECT COUNT(*)" in sql and "value_pool" in sql for sql in harness.executed_sql
    )
    assert stats["class_scan_skipped_zero_budget"] is False
    assert stats["remaining_stale_skipped_zero_budget"] is False


@pytest.mark.asyncio
async def test_positive_polymarket_budget_still_runs_class_scan(monkeypatch):
    harness = _ZeroBudgetSpyHarness(served_ids=())
    stats = await harness.run_with_spies(
        monkeypatch,
        kalshi_budget=0,
        polymarket_budget=5,
        threshold_label_per_run=0,
    )

    assert harness.class_scan_calls == 1
    assert harness.label_scan_calls == 0
    assert stats["class_scan_skipped_zero_budget"] is False


@pytest.mark.asyncio
async def test_zero_class_budgets_with_positive_threshold_label_budget_runs_label_scan(
    monkeypatch,
):
    harness = _ZeroBudgetSpyHarness(served_ids=(112996,))
    stats = await harness.run_with_spies(
        monkeypatch,
        kalshi_budget=0,
        polymarket_budget=0,
        threshold_label_per_run=10,
    )

    assert harness.class_scan_calls == 0
    assert harness.label_scan_calls == 1
    assert harness.label_skip_calls == 1
    assert not any("value_pool" in sql for sql in harness.executed_sql)
    assert stats["class_scan_skipped_zero_budget"] is True
    assert stats["remaining_stale"] is None
    assert stats["remaining_stale_skipped_zero_budget"] is True


@pytest.mark.asyncio
async def test_zero_budget_nothing_due_reports_shown_only_reason_and_unset_remaining_stale(
    monkeypatch,
):
    harness = _ZeroBudgetSpyHarness(served_ids=())
    stats = await harness.run_with_spies(
        monkeypatch,
        kalshi_budget=0,
        polymarket_budget=0,
        threshold_label_per_run=0,
    )

    assert stats["terminal"] == "complete"
    assert stats["class_scan_failed"] is False
    assert stats["class_scan_skipped_zero_budget"] is True
    assert stats["remaining_stale"] is None
    assert stats["remaining_stale_skipped_zero_budget"] is True
    assert "valuable" not in stats["reason"]
    assert "threshold" not in stats["reason"]
    assert not any("value_pool" in sql for sql in harness.executed_sql)
