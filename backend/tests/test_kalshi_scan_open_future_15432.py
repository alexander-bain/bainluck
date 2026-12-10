"""Guard tests for #15432 and #15445 item 1: Kalshi open-future priority, closing line metrics, and freshness watchdog."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.kalshi_api import KalshiEvent, KalshiMarket
from app.tasks import kalshi as kt
from app.tasks import watchdog as wd
from app.utils.kalshi_scan_report import KalshiScanReport

ANCHOR_NOW = datetime(2025, 6, 15, 12, 0, tzinfo=timezone.utc)


def _mk_event(
    ticker: str,
    close_deltas_days: list[float],
    *,
    status: str = "active",
) -> KalshiEvent:
    markets = [
        KalshiMarket(
            ticker=f"{ticker}-M{idx}",
            event_ticker=ticker,
            title=ticker,
            yes_sub_title=ticker,
            status=status,
            close_time=ANCHOR_NOW + timedelta(days=delta),
            yes_bid=0.45,
            yes_ask=0.47,
            last_price=0.46,
            volume=10,
        )
        for idx, delta in enumerate(close_deltas_days)
    ]
    return KalshiEvent(
        event_ticker=ticker,
        title=ticker,
        category="Sports",
        mutually_exclusive=True,
        markets=markets,
    )


def test_is_open_future_or_recent_close_event():
    assert kt._is_open_future_or_recent_close_event(
        _mk_event("KX-FUT", [2.0]), now=ANCHOR_NOW
    )
    assert kt._is_open_future_or_recent_close_event(
        _mk_event("KX-7D", [-3.0, -6.5], status="settled"), now=ANCHOR_NOW
    )
    assert not kt._is_open_future_or_recent_close_event(
        _mk_event("KX-7D-RESOLVED", [-3.0, -6.5], status="settled"),
        now=ANCHOR_NOW,
        resolved_tickers={"KX-7D-RESOLVED"},
    )
    assert kt._is_open_future_or_recent_close_event(
        _mk_event("KX-FUT-RESOLVED", [2.0], status="active"),
        now=ANCHOR_NOW,
        resolved_tickers={"KX-FUT-RESOLVED"},
    )
    assert kt._is_open_future_or_recent_close_event(
        _mk_event("KX-MIXED-FUT", [-20.0, 1.0]), now=ANCHOR_NOW
    )
    assert not kt._is_open_future_or_recent_close_event(
        _mk_event("KX-OLD", [-8.0], status="settled"), now=ANCHOR_NOW
    )
    assert not kt._is_open_future_or_recent_close_event(
        _mk_event("KX-MIXED-OLD", [-10.0, -2.0], status="settled"), now=ANCHOR_NOW
    )
    assert not kt._is_open_future_or_recent_close_event(
        KalshiEvent(event_ticker="KX-EMPTY", title="Empty", markets=[]),
        now=ANCHOR_NOW,
    )


def test_prioritize_open_future_and_deadline_cut_guard():
    ev_old_oldest = _mk_event("KX-OLD-1", [-30.0], status="settled")
    ev_old_newer = _mk_event("KX-OLD-2", [-20.0], status="settled")
    ev_fut_oldest = _mk_event("KX-FUT-1", [5.0])
    ev_7d_mid = _mk_event("KX-7D-1", [-2.0], status="settled")
    ev_fut_newest = _mk_event("KX-FUT-2", [10.0])
    ev_new_event = _mk_event("KX-NEW-1", [1.0])

    all_fetched = [
        ev_old_oldest,
        ev_fut_newest,
        ev_7d_mid,
        ev_old_newer,
        ev_fut_oldest,
        ev_new_event,
    ]
    existing_tickers = {
        ev.event_ticker for ev in all_fetched if ev.event_ticker != "KX-NEW-1"
    }
    last_polled = {
        "KX-OLD-1": ANCHOR_NOW - timedelta(days=40),
        "KX-OLD-2": ANCHOR_NOW - timedelta(days=10),
        "KX-FUT-1": ANCHOR_NOW - timedelta(days=15),
        "KX-7D-1": ANCHOR_NOW - timedelta(days=5),
        "KX-FUT-2": ANCHOR_NOW - timedelta(days=1),
    }

    new_events, existing_events = kt._partition_new_events_first(
        all_fetched, existing_tickers
    )
    existing_events = kt._least_recently_polled_first(existing_events, last_polled)
    existing_events = kt._prioritize_open_future_events(existing_events, now=ANCHOR_NOW)
    ordered = kt._floor_series_first(new_events + existing_events)

    assert [ev.event_ticker for ev in ordered] == [
        "KX-NEW-1",
        "KX-FUT-1",
        "KX-7D-1",
        "KX-FUT-2",
        "KX-OLD-1",
        "KX-OLD-2",
    ]

    # Simulate a loop deadline cutting the batch after 3 items (1 new + 2 priority existing).
    # No event with a future close is left behind an older closed event unless priority exceeded budget,
    # and cutting at 4 items leaves 0 open-future events unreached.
    processed_at_4 = {ev.event_ticker for ev in ordered[:4]}
    unreached_at_4 = [
        ev for ev in existing_events if ev.event_ticker not in processed_at_4
    ]
    assert [ev.event_ticker for ev in unreached_at_4] == ["KX-OLD-1", "KX-OLD-2"]
    assert (
        sum(
            1
            for ev in unreached_at_4
            if kt._is_open_future_or_recent_close_event(ev, now=ANCHOR_NOW)
        )
        == 0
    )

    # Cutting earlier inside the priority group counts unreached_open_future accurately
    # and ensures none of the older closed events jumped ahead of it.
    processed_at_2 = {ev.event_ticker for ev in ordered[:2]}
    assert "KX-OLD-1" not in processed_at_2 and "KX-OLD-2" not in processed_at_2
    unreached_at_2 = [
        ev for ev in existing_events if ev.event_ticker not in processed_at_2
    ]
    unreached_open_2 = [
        ev
        for ev in unreached_at_2
        if kt._is_open_future_or_recent_close_event(ev, now=ANCHOR_NOW)
    ]
    assert len(unreached_open_2) == 2
    assert kt._estimate_full_pass_hours(len(existing_events), 1) == 10.0


def test_kalshi_scan_report_and_freshness_watchdog_states(monkeypatch):
    alerts: list[tuple[str, str, str]] = []
    cleared: list[tuple[str, str]] = []
    monkeypatch.setattr(
        wd, "_alert", lambda cls, prov, msg: alerts.append((cls, prov, msg)) or True
    )
    monkeypatch.setattr(
        wd, "_clear_alert_cooldown", lambda cls, prov: cleared.append((cls, prov))
    )

    # 1. Missing report -> unreadable, distinct from fresh, no false green.
    monkeypatch.setattr("app.utils.kalshi_scan_report.load_scan_report", lambda: None)
    r_missing = wd._run_kalshi_scan_coverage_watchdog(now=ANCHOR_NOW)
    assert r_missing["status"] == "unreadable"
    assert r_missing["reason"] == "scan_report_unavailable"

    # 2. Stale report -> unreadable.
    stale_report = KalshiScanReport(
        started_at=(ANCHOR_NOW - timedelta(hours=8)).isoformat(),
        finished_at=(ANCHOR_NOW - timedelta(hours=8)).isoformat(),
        stop_reason="exhausted",
        wrapped=True,
        unreached_open_future=0,
    ).to_dict()
    r_stale = wd._run_kalshi_scan_coverage_watchdog(stale_report, now=ANCHOR_NOW)
    assert r_stale["status"] == "unreadable"
    assert r_stale["reason"] == "scan_report_stale"

    # 3. Legacy or broken-instrument report missing unreached_open_future -> unreadable.
    legacy_report = KalshiScanReport(
        started_at=(ANCHOR_NOW - timedelta(minutes=30)).isoformat(),
        finished_at=(ANCHOR_NOW - timedelta(minutes=25)).isoformat(),
        stop_reason="exhausted",
        wrapped=True,
    ).to_dict()
    r_legacy = wd._run_kalshi_scan_coverage_watchdog(legacy_report, now=ANCHOR_NOW)
    assert r_legacy["status"] == "unreadable"
    assert r_legacy["reason"] == "scan_report_incomplete"

    # 3b. Broken-instrument report (failed reconciliation) -> unreadable even if unreached_open_future=0.
    broken_report = KalshiScanReport(
        started_at=(ANCHOR_NOW - timedelta(minutes=30)).isoformat(),
        finished_at=(ANCHOR_NOW - timedelta(minutes=25)).isoformat(),
        stop_reason="exhausted",
        wrapped=False,
        events_fetched=10,
        main_scan_events=10,
        events_existing=99,
        unreached_open_future=0,
    ).to_dict()
    r_broken = wd._run_kalshi_scan_coverage_watchdog(broken_report, now=ANCHOR_NOW)
    assert r_broken["status"] == "unreadable"
    assert r_broken["reason"] == "scan_report_incomplete"

    # 4. Starved open-future report -> starved + alert.
    starved_report = KalshiScanReport(
        started_at=(ANCHOR_NOW - timedelta(minutes=30)).isoformat(),
        finished_at=(ANCHOR_NOW - timedelta(minutes=25)).isoformat(),
        stop_reason="exhausted",
        wrapped=False,
        events_fetched=100,
        main_scan_events=100,
        events_existing=100,
        unreached_existing=50,
        unreached_open_future=12,
        unreached_open_future_oldest_age_h=36.5,
        estimated_full_pass_hours=4.0,
    ).to_dict()
    r_starved = wd._run_kalshi_scan_coverage_watchdog(starved_report, now=ANCHOR_NOW)
    assert r_starved["status"] == "starved"
    assert r_starved["unreached_open_future"] == 12
    assert r_starved["estimated_full_pass_hours"] == 4.0
    assert r_starved["alerted"] is True
    assert len(alerts) == 1

    # 5. Zero unreached_open_future on healthy recent scan -> fresh + cooldown cleared.
    fresh_report = KalshiScanReport(
        started_at=(ANCHOR_NOW - timedelta(minutes=20)).isoformat(),
        finished_at=(ANCHOR_NOW - timedelta(minutes=15)).isoformat(),
        stop_reason="exhausted",
        wrapped=False,
        events_fetched=100,
        main_scan_events=100,
        events_existing=100,
        unreached_existing=20,
        unreached_open_future=0,
        estimated_full_pass_hours=2.5,
    ).to_dict()
    r_fresh = wd._run_kalshi_scan_coverage_watchdog(fresh_report, now=ANCHOR_NOW)
    assert r_fresh["status"] == "fresh"
    assert r_fresh["unreached_open_future"] == 0
    assert r_fresh["estimated_full_pass_hours"] == 2.5
    assert ("kalshi_open_future_unreached", "kalshi") in cleared


def test_resolved_recently_closed_events_after_settled_last_do_not_trigger_starved_watchdog(
    monkeypatch,
):
    alerts: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        wd, "_alert", lambda cls, prov, msg: alerts.append((cls, prov, msg)) or True
    )
    monkeypatch.setattr(wd, "_clear_alert_cooldown", lambda _cls, _prov: None)

    ev_open_a = _mk_event("KXPROBE-OPEN-A", [2.0], status="active")
    ev_open_b = _mk_event("KXPROBE-OPEN-B", [5.0], status="active")
    ev_done_yest = _mk_event("KXPROBE-DONE-YESTERDAY", [-1.0], status="settled")
    ev_done_old = _mk_event("KXPROBE-DONE-OLD", [-14.0], status="settled")

    fetched = [ev_done_yest, ev_open_b, ev_done_old, ev_open_a]
    existing_tickers = {ev.event_ticker for ev in fetched}
    resolved_tickers = {"KXPROBE-DONE-YESTERDAY", "KXPROBE-DONE-OLD"}
    last_polled = {
        "KXPROBE-DONE-YESTERDAY": ANCHOR_NOW - timedelta(days=5),
        "KXPROBE-DONE-OLD": ANCHOR_NOW - timedelta(days=4),
        "KXPROBE-OPEN-A": ANCHOR_NOW - timedelta(days=3),
        "KXPROBE-OPEN-B": ANCHOR_NOW - timedelta(days=2),
    }

    new_events, existing_events = kt._partition_new_events_first(
        fetched, existing_tickers
    )
    existing_events = kt._least_recently_polled_first(existing_events, last_polled)
    existing_events = kt._prioritize_open_future_events(
        existing_events, now=ANCHOR_NOW, resolved_tickers=resolved_tickers
    )
    ordered = kt._floor_series_first(new_events + existing_events)
    ordered = kt._settled_rows_last(ordered, resolved_tickers)

    assert [ev.event_ticker for ev in ordered] == [
        "KXPROBE-OPEN-A",
        "KXPROBE-OPEN-B",
        "KXPROBE-DONE-YESTERDAY",
        "KXPROBE-DONE-OLD",
    ]

    # Cut loop cleanly after reaching the two open events.
    processed = {"KXPROBE-OPEN-A", "KXPROBE-OPEN-B"}
    unreached_existing = [
        ev for ev in existing_events if ev.event_ticker not in processed
    ]
    unreached_open = [
        ev
        for ev in unreached_existing
        if kt._is_open_future_or_recent_close_event(
            ev, now=ANCHOR_NOW, resolved_tickers=resolved_tickers
        )
    ]
    assert unreached_open == []

    report = KalshiScanReport(
        started_at=(ANCHOR_NOW - timedelta(minutes=15)).isoformat(),
        finished_at=(ANCHOR_NOW - timedelta(minutes=10)).isoformat(),
        stop_reason="exhausted",
        wrapped=False,
        events_fetched=len(fetched),
        main_scan_events=len(fetched),
        events_existing=len(existing_events),
        events_processed=len(processed),
        events_unreached=len(unreached_existing),
        unreached_existing=len(unreached_existing),
        unreached_open_future=len(unreached_open),
        estimated_full_pass_hours=kt._estimate_full_pass_hours(
            len(existing_events), len(processed)
        ),
    ).to_dict()
    verdict = wd._run_kalshi_scan_coverage_watchdog(report, now=ANCHOR_NOW)
    assert verdict["status"] == "fresh"
    assert verdict["unreached_open_future"] == 0
    assert alerts == []


def test_record_scan_coverage_stats_carries_three_summary_keys_15432():
    """Guard for #15432: poll_kalshi returned stats carry the three open-future keys."""
    import app.tasks as tasks_pkg
    import inspect

    ev_open = _mk_event("KXGUARD-OPEN", [24.0])
    ev_done = _mk_event("KXGUARD-DONE", [-72.0], status="settled")
    stats = {
        "events_processed": 1,
        "existing_events_processed": 1,
        "total_api_events": 2,
    }
    kt._record_scan_coverage_stats(
        stats,
        existing_events=[ev_done, ev_open],
        processed_tickers={"KXGUARD-DONE"},
        last_polled={
            "KXGUARD-DONE": ANCHOR_NOW - timedelta(days=2),
            "KXGUARD-OPEN": ANCHOR_NOW - timedelta(hours=36),
        },
        resolved_tickers={"KXGUARD-DONE"},
        now=ANCHOR_NOW,
    )
    assert stats["unreached_open_future"] == 1
    assert stats["unreached_open_future_oldest_age_h"] == 36.0
    assert stats["estimated_full_pass_hours"] == 4.0
    assert stats["existing_events_processed"] == 1
    assert stats["total_api_events"] == 2
    src = inspect.getsource(tasks_pkg.poll_kalshi_markets)
    assert '_tracked_run("poll_kalshi"' in src
