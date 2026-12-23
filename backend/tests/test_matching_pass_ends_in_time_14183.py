"""The matching pass stops itself before its time limit does (#14183).

On Dec 13-14 and from Dec 21, 2026 nearly every pass was cut off at the limit. A cut
pass loses its last steps (finished games, price history for new links, the clean-up)
and never checks in, so the alarm stayed on although new games still got their markets.
"""

import inspect

from app.tasks import heavy_memory_turns, match_prediction_markets
from app.tasks import prediction_market_matching as pmm


def test_the_budget_leaves_the_last_steps_two_and_a_half_minutes():
    spare = match_prediction_markets.soft_time_limit - pmm._TIME_BUDGET_SECONDS
    assert spare >= 150, f"only {spare} s between the pass's own stop and the limit"


def test_the_time_comes_out_of_the_first_scan_and_nothing_else():
    """Every later share is counted from the end of the budget, so it keeps its size.
    The first scan and the sweep before it must still have time to start."""
    first_scan = pmm._TIME_BUDGET_SECONDS - pmm._PASS1_YIELD_AT_SECONDS_REMAINING
    assert first_scan >= 120
    assert pmm._TIME_BUDGET_SECONDS - pmm._SETTLED_SWEEP_MIN_SECONDS_REMAINING >= 60
    assert pmm._BACKLOG_DOWNSTREAM_RESERVE_SECONDS == 420


def test_every_mark_of_the_pass_says_when_the_phase_ended(monkeypatch):
    now = iter([130.4, 655.6])
    monkeypatch.setattr(heavy_memory_turns.time, "monotonic", lambda: next(now))
    monkeypatch.setattr(heavy_memory_turns, "rss_mb", lambda: None)
    monkeypatch.setattr(heavy_memory_turns, "peak_rss_mb", lambda: None)
    stats: dict = {}
    heavy_memory_turns.mark_memory(stats, "pass1_ticker_scan", started=100.0)
    heavy_memory_turns.mark_memory(stats, "phase2", started=100.0)
    heavy_memory_turns.mark_memory(stats, "another job, which hands in no start")
    assert stats["phase_ended_s"] == {"pass1_ticker_scan": 30, "phase2": 556}

    source = inspect.getsource(pmm._match_prediction_markets)
    assert "started=_task_start" in source and source.count("_mem(stats, ") >= 10
