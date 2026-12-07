"""#14798 — venue HTTP/transport failures do not run DB ``_recover()``.

Before this change, a single HTTP ``429 Too Many Requests`` or transport glitch
from Kalshi or Polymarket fell into ``except Exception: await _recover(...)``
even though no SQL or ORM write had touched the session yet. That forced an
unnecessary ``rollback()``, ``expunge_all()``, and full
``_load_live_poll_population()`` re-read (~12 reloads during one post-restart
429 burst), spiked memory, and incremented ``session_recoveries``.

These arms pin four invariants across both venues:

1. A Kalshi ``429`` or ``httpx.RequestError`` performs **0 rollbacks, 0
   ``expunge_all``, and 1 population load**, keeps ``session_recoveries == 0``,
   counts ``venue_fetch_errors`` / ``kalshi_rate_limited``, and marks
   ``terminal == "partial"``.
2. ``_LIVE_POLL_MAX_CONSECUTIVE_429`` (3) consecutive ``429`` responses stop that
   venue's fetch stage early and record the skipped remainder in
   ``stats["venue_rate_limit_stops"]``, while a healthy response resets the streak
   and the other venue's stage still runs.
3. Polymarket ``429``, transport, and ``asyncio.TimeoutError`` failures likewise
   trigger **0 rollbacks / 0 ``expunge_all`` / 1 population load**, keep
   ``seen_events[eid] = None`` across sibling rows, and stop after 3
   consecutive ``429``s.
4. Real database write errors after a successful fetch still run ``_recover()``.
"""

from __future__ import annotations

import asyncio

import httpx

from app.tasks import prediction_market_matching as pmm
from tests.test_live_poll_commit_boundary_5682 import (
    _Event,
    _KalshiService,
    _Market,
    _Outcome,
    _PolyService,
    _Population,
    _Session,
    _leg,
    _run,
)


def _http_status(code: int, url: str = "https://venue.example/test") -> httpx.HTTPStatusError:
    req = httpx.Request("GET", url)
    resp = httpx.Response(code, request=req)
    return httpx.HTTPStatusError(f"HTTP {code}", request=req, response=resp)


def _connect_error(url: str = "https://venue.example/test") -> httpx.ConnectError:
    return httpx.ConnectError("connection reset", request=httpx.Request("GET", url))


def _population_loads(journal: list) -> int:
    return sum(1 for kind, detail in journal if kind == "execute" and detail == "population")


def _rollbacks(journal: list) -> int:
    return sum(1 for kind, _ in journal if kind == "rollback")


def _expunges(journal: list) -> int:
    return sum(1 for kind, _ in journal if kind == "expunge_all")


class TestKalshiHttpAndTransportErrorsSkipRecover:
    async def test_429_and_connect_error_do_not_rollback_expunge_or_reload(
        self, monkeypatch
    ):
        rows = [
            (_Market(1, "kalshi", "KX-429"), _Event(101)),
            (_Market(2, "kalshi", "KX-CONN"), _Event(102)),
            (_Market(3, "kalshi", "KX-OK"), _Event(103)),
        ]
        outcomes = [
            _Outcome(11, 1, "KX-429-YES", "Los Angeles R"),
            _Outcome(12, 2, "KX-CONN-YES", "Los Angeles R"),
            _Outcome(13, 3, "KX-OK-YES", "Los Angeles R"),
        ]
        pop = _Population(rows=rows, outcomes=outcomes)
        journal: list = []
        session = _Session([pop], journal=journal)
        kalshi = _KalshiService(
            {"KX-OK": [_leg("KX-OK-YES", "KX-OK", bid=0.58, ask=0.62)]},
            journal,
            raises={
                "KX-429": _http_status(429),
                "KX-CONN": _connect_error(),
            },
        )

        stats = await _run(monkeypatch, session, kalshi=kalshi)

        assert _rollbacks(journal) == 0
        assert _expunges(journal) == 0
        assert _population_loads(journal) == 1
        assert stats["session_recoveries"] == 0
        assert stats["venue_fetch_errors"] == 2
        assert stats["kalshi_rate_limited"] == 1
        assert stats["polymarket_rate_limited"] == 0
        assert stats["outcomes_updated"] == 1
        assert stats["terminal"] == "partial"

    async def test_consecutive_429s_stop_kalshi_stage_at_limit_and_allow_polymarket(
        self, monkeypatch
    ):
        rows = [(_Market(i, "kalshi", f"KX-RL-{i}"), _Event(100 + i)) for i in range(1, 6)]
        outcomes = [_Outcome(100 + i, i, f"KX-RL-{i}-YES", "Los Angeles R") for i in range(1, 6)]
        # Add one healthy Polymarket market to prove only the refusing venue stops.
        rows.append(
            (
                _Market(50, "polymarket", "0xcond-50", metadata={"polymarket_event_id": "poly-50"}),
                _Event(250),
            )
        )
        outcomes.append(_Outcome(500, 50, "0xcond-50", "Yes"))

        pop = _Population(rows=rows, outcomes=outcomes)
        journal: list = []
        session = _Session([pop], journal=journal)
        raises = {f"KX-RL-{i}": _http_status(429) for i in range(1, 6)}
        kalshi = _KalshiService({}, journal, raises=raises)
        poly = _PolyService(
            {
                "poly-50": {
                    "id": "poly-50",
                    "markets": [
                        {
                            "conditionId": "0xcond-50",
                            "outcomes": ["Yes", "No"],
                            "closed": False,
                            "bestBid": 0.44,
                            "bestAsk": 0.48,
                            "lastTradePrice": 0.46,
                        }
                    ],
                }
            },
            journal,
        )

        stats = await _run(monkeypatch, session, kalshi=kalshi, poly=poly)

        kalshi_fetches = [d for k, d in journal if k == "fetch" and str(d).startswith("KX-")]
        assert len(kalshi_fetches) == pmm._LIVE_POLL_MAX_CONSECUTIVE_429
        assert stats["kalshi_rate_limited"] == pmm._LIVE_POLL_MAX_CONSECUTIVE_429
        assert stats["venue_rate_limit_stops"] == {"kalshi": 5 - pmm._LIVE_POLL_MAX_CONSECUTIVE_429}
        assert stats["outcomes_updated"] == 1
        assert abs(outcomes[-1].current_probability - 0.46) < 1e-6
        assert _rollbacks(journal) == 0
        assert _population_loads(journal) == 1
        assert stats["session_recoveries"] == 0
        assert stats["terminal"] == "partial"

    async def test_healthy_fetch_resets_consecutive_429_streak(self, monkeypatch):
        rows = [(_Market(i, "kalshi", f"KX-MIX-{i}"), _Event(100 + i)) for i in range(1, 6)]
        outcomes = [_Outcome(100 + i, i, f"KX-MIX-{i}-YES", "Los Angeles R") for i in range(1, 6)]
        pop = _Population(rows=rows, outcomes=outcomes)
        journal: list = []
        session = _Session([pop], journal=journal)
        # 429, 429, OK, 429, 429 -> never hits 3 consecutive, so all 5 attempt.
        kalshi = _KalshiService(
            {"KX-MIX-3": [_leg("KX-MIX-3-YES", "KX-MIX-3", bid=0.50, ask=0.54)]},
            journal,
            raises={
                "KX-MIX-1": _http_status(429),
                "KX-MIX-2": _http_status(429),
                "KX-MIX-4": _http_status(429),
                "KX-MIX-5": _http_status(429),
            },
        )

        stats = await _run(monkeypatch, session, kalshi=kalshi)

        assert [d for k, d in journal if k == "fetch"] == [f"KX-MIX-{i}" for i in range(1, 6)]
        assert stats["kalshi_rate_limited"] == 4
        assert "venue_rate_limit_stops" not in stats
        assert stats["outcomes_updated"] == 1
        assert stats["session_recoveries"] == 0
        assert _rollbacks(journal) == 0
        assert stats["terminal"] == "partial"


class TestPolymarketHttpAndTransportErrorsSkipRecover:
    async def test_429_transport_and_timeout_skip_recover_and_cache_none_for_siblings(
        self, monkeypatch
    ):
        rows = [
            (_Market(1, "polymarket", "0x1a", metadata={"polymarket_event_id": "poly-429"}), _Event(1)),
            (_Market(2, "polymarket", "0x2", metadata={"polymarket_event_id": "poly-net"}), _Event(2)),
            (_Market(3, "polymarket", "0x1b", metadata={"polymarket_event_id": "poly-429"}), _Event(1)),
            (_Market(4, "polymarket", "0x4", metadata={"polymarket_event_id": "poly-to"}), _Event(4)),
            (_Market(5, "polymarket", "0x5", metadata={"polymarket_event_id": "poly-ok"}), _Event(5)),
        ]
        outcomes = [
            _Outcome(11, 1, "0x1a", "Yes"),
            _Outcome(12, 2, "0x2", "Yes"),
            _Outcome(13, 3, "0x1b", "Yes"),
            _Outcome(14, 4, "0x4", "Yes"),
            _Outcome(15, 5, "0x5", "Yes"),
        ]
        pop = _Population(rows=rows, outcomes=outcomes)
        journal: list = []
        session = _Session([pop], journal=journal)
        poly = _PolyService(
            {
                "poly-ok": {
                    "id": "poly-ok",
                    "markets": [
                        {
                            "conditionId": "0x5",
                            "outcomes": ["Yes", "No"],
                            "closed": False,
                            "bestBid": 0.60,
                            "bestAsk": 0.64,
                            "lastTradePrice": 0.62,
                        }
                    ],
                }
            },
            journal,
            raises={
                "poly-429": _http_status(429),
                "poly-net": _connect_error(),
                "poly-to": asyncio.TimeoutError(),
            },
        )

        stats = await _run(monkeypatch, session, poly=poly)

        fetches = [d for k, d in journal if k == "fetch"]
        assert fetches == ["poly-429", "poly-net", "poly-to", "poly-ok"]
        assert _rollbacks(journal) == 0
        assert _expunges(journal) == 0
        assert _population_loads(journal) == 1
        assert stats["session_recoveries"] == 0
        assert stats["venue_fetch_errors"] == 3
        assert stats["polymarket_rate_limited"] == 1
        assert stats["outcomes_updated"] == 1
        assert stats["terminal"] == "partial"

    async def test_consecutive_429s_stop_polymarket_stage_and_count_remaining(
        self, monkeypatch
    ):
        rows = [
            (
                _Market(i, "polymarket", f"0x{i}", metadata={"polymarket_event_id": f"poly-{i}"}),
                _Event(i),
            )
            for i in range(1, 6)
        ]
        outcomes = [_Outcome(100 + i, i, f"0x{i}", "Yes") for i in range(1, 6)]
        pop = _Population(rows=rows, outcomes=outcomes)
        journal: list = []
        session = _Session([pop], journal=journal)
        poly = _PolyService({}, journal, raises={f"poly-{i}": _http_status(429) for i in range(1, 6)})

        stats = await _run(monkeypatch, session, poly=poly)

        fetches = [d for k, d in journal if k == "fetch"]
        assert len(fetches) == pmm._LIVE_POLL_MAX_CONSECUTIVE_429
        assert stats["polymarket_rate_limited"] == pmm._LIVE_POLL_MAX_CONSECUTIVE_429
        assert stats["venue_rate_limit_stops"] == {
            "polymarket": 5 - pmm._LIVE_POLL_MAX_CONSECUTIVE_429
        }
        assert stats["session_recoveries"] == 0
        assert _rollbacks(journal) == 0
        assert stats["terminal"] == "partial"


class TestDatabaseFailuresStillRunRecover:
    async def test_db_insert_error_after_fetch_still_runs_recover(self, monkeypatch):
        rows = [(_Market(1, "kalshi", "KX-DB-ERR"), _Event(101))]
        outcomes = [_Outcome(11, 1, "KX-DB-ERR-YES", "Los Angeles R")]
        pop = _Population(rows=rows, outcomes=outcomes)
        reloaded = _Population(rows=rows, outcomes=outcomes)
        journal: list = []

        def fail_insert(kind, n, stmt):
            if kind == "insert":
                return RuntimeError("simulated database deadlock")
            return None

        session = _Session([pop, reloaded], journal=journal, on_execute=fail_insert)
        kalshi = _KalshiService(
            {"KX-DB-ERR": [_leg("KX-DB-ERR-YES", "KX-DB-ERR", bid=0.50, ask=0.54)]},
            journal,
        )

        stats = await _run(monkeypatch, session, kalshi=kalshi)

        assert stats["session_recoveries"] == 1
        assert _rollbacks(journal) == 1
        assert _expunges(journal) == 1
        assert _population_loads(journal) == 2
        assert stats["venue_fetch_errors"] == 0
        assert stats["terminal"] == "partial"
