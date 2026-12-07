"""Piece 1 memory reduction for `_poll_live_prediction_market_prices` (#14798).

Two bounds that used to hold unbounded memory across a live beat:

1. ``_load_live_poll_population`` fetched unused heavy ``FuturesMarket`` columns
   (``description``, ``hook_description``, ``category_tags``, ``market_tags``,
   ``image_url``) for every distinct linked market row on the slate.
2. ``seen_events`` in the Polymarket live-poll loop cached the entire raw Gamma
   event payload (200+ KB of rules, tags, token arrays, icons, nested metadata)
   for every unique Gamma event id until the entire pass finished.

These tests pin both contracts directly against the SQL statement and the live
async loop: what is no longer read is no longer fetched or kept in memory.
"""

from __future__ import annotations

import gc
import weakref

from app.tasks import prediction_market_matching as pmm
from tests.test_live_poll_commit_boundary_5682 import (
    _Event,
    _Market,
    _Outcome,
    _Population,
    _Session,
    _run,
)
from tests.test_live_poll_defers_heavy_event_columns_9047 import _select_list
from tests.test_live_poll_fetch_share_6179 import _population_sql


class _TrackableList(list):
    """A genuine ``list`` subclass that supports ``weakref.ref``."""

    __slots__ = ("__weakref__",)


class _TrackableBlob:
    """Arbitrary non-weakref-exempt object representing unprojected payload data."""


class TestHeavyFuturesMarketColumnsAreDeferred:
    async def test_unread_heavy_futures_market_columns_not_selected(self, monkeypatch):
        cols = _select_list(await _population_sql(monkeypatch))
        for col in (
            "description",
            "hook_description",
            "category_tags",
            "market_tags",
            "image_url",
        ):
            assert f"futures_markets.{col}" not in cols, (col, cols)

    async def test_read_futures_market_columns_stay_selected(self, monkeypatch):
        cols = _select_list(await _population_sql(monkeypatch))
        for col in (
            "id",
            "source",
            "external_id",
            "event_id",
            "group_id",
            "name",
            "status",
            "commence_time",
            "market_type",
            "market_metadata",
        ):
            assert f"futures_markets.{col}" in cols, (col, cols)


class TestPolymarketEventProjection:
    def test_drops_heavy_gamma_fields_while_preserving_price_fields(self):
        payload = {
            "id": "evt-1",
            "title": "Big Game",
            "description": "Long rules text",
            "image": "https://example.com/a.png",
            "tags": [{"id": "1", "label": "Sports"}],
            "markets": [
                {
                    "conditionId": "0xcond1",
                    "outcomes": ["Yes", "No"],
                    "closed": False,
                    "bestBid": "0.48",
                    "bestAsk": "0.52",
                    "lastTradePrice": "0.50",
                    "clobTokenIds": ["tok1", "tok2"],
                    "outcomePrices": ["0.48", "0.52"],
                    "description": "Market rules",
                    "icon": "https://example.com/icon.png",
                }
            ],
        }
        projected = pmm._project_live_polymarket_event(payload)
        assert list(projected.keys()) == ["markets"]
        assert projected["markets"] == [
            {
                "conditionId": "0xcond1",
                "outcomes": ["Yes", "No"],
                "closed": False,
                "bestBid": "0.48",
                "bestAsk": "0.52",
                "lastTradePrice": "0.50",
            }
        ]

    def test_preserves_falsy_and_empty_markets_truthiness(self):
        assert pmm._project_live_polymarket_event(None) is None
        assert pmm._project_live_polymarket_event({}) == {}
        empty_markets = pmm._project_live_polymarket_event({"id": "evt-empty"})
        assert bool(empty_markets) is True
        assert empty_markets.get("markets", []) == []


class TestSeenEventsProjectsAndEvictsMidLoop:
    async def test_drops_unprojected_fields_immediately_and_evicts_after_last_sibling(
        self, monkeypatch
    ):
        # Order is interleaved: evt-1 sibling A -> evt-2 -> evt-1 sibling B -> evt-3.
        # 1. While evt-2 runs: evt-1's kept outcomes list MUST still be alive in
        #    `seen_events`, proving cache reuse before sibling B runs; meanwhile
        #    evt-1's heavy unprojected event & market objects MUST already be dead
        #    because `_project_live_polymarket_event` stripped them on fetch.
        # 2. While evt-3 runs (after evt-1's last sibling B has completed): evt-1's
        #    kept outcomes list MUST be collected (`None`), proving mid-loop
        #    eviction rather than holding every fetched event until loop exit.
        rows = [
            (
                _Market(
                    101,
                    "polymarket",
                    "0xcond-1a",
                    metadata={"polymarket_event_id": "poly-evt-1"},
                ),
                _Event(1),
            ),
            (
                _Market(
                    102,
                    "polymarket",
                    "0xcond-2",
                    metadata={"polymarket_event_id": "poly-evt-2"},
                ),
                _Event(2),
            ),
            (
                _Market(
                    103,
                    "polymarket",
                    "0xcond-1b",
                    metadata={"polymarket_event_id": "poly-evt-1"},
                ),
                _Event(1),
            ),
            (
                _Market(
                    104,
                    "polymarket",
                    "0xcond-3",
                    metadata={"polymarket_event_id": "poly-evt-3"},
                ),
                _Event(3),
            ),
        ]
        outcomes = [
            _Outcome(1001, 101, "0xcond-1a", "Yes"),
            _Outcome(1002, 102, "0xcond-2", "Yes"),
            _Outcome(1003, 103, "0xcond-1b", "Yes"),
            _Outcome(1004, 104, "0xcond-3", "Yes"),
        ]
        pop = _Population(rows=rows, outcomes=outcomes)

        observations: dict[str, object] = {}
        fetch_counts: dict[str, int] = {}
        refs: dict[str, weakref.ref] = {}

        class _InspectingPolyService:
            async def get_event_by_id(self, event_id: str):
                fetch_counts[event_id] = fetch_counts.get(event_id, 0) + 1
                if event_id == "poly-evt-2":
                    gc.collect()
                    observations["heavy_event_alive_at_evt2"] = (
                        refs["evt1_heavy_event"]() is not None
                    )
                    observations["heavy_market_alive_at_evt2"] = (
                        refs["evt1_heavy_market"]() is not None
                    )
                    observations["evt1_cached_outcomes_alive_at_evt2"] = (
                        refs["evt1_outcomes_a"]() is not None
                    )
                elif event_id == "poly-evt-3":
                    gc.collect()
                    observations["evt1_cached_outcomes_alive_at_evt3"] = (
                        refs["evt1_outcomes_a"]() is not None
                    )

                if event_id == "poly-evt-1":
                    heavy_event = _TrackableBlob()
                    heavy_market = _TrackableBlob()
                    outcomes_a = _TrackableList(["Yes", "No"])
                    refs["evt1_heavy_event"] = weakref.ref(heavy_event)
                    refs["evt1_heavy_market"] = weakref.ref(heavy_market)
                    refs["evt1_outcomes_a"] = weakref.ref(outcomes_a)
                    return {
                        "id": "poly-evt-1",
                        "heavy_blob": heavy_event,
                        "markets": [
                            {
                                "conditionId": "0xcond-1a",
                                "outcomes": outcomes_a,
                                "closed": False,
                                "bestBid": 0.44,
                                "bestAsk": 0.48,
                                "lastTradePrice": 0.46,
                                "unused_blob": heavy_market,
                                "clobTokenIds": ["1", "2"],
                            },
                            {
                                "conditionId": "0xcond-1b",
                                "outcomes": ["Yes", "No"],
                                "closed": False,
                                "bestBid": 0.61,
                                "bestAsk": 0.65,
                                "lastTradePrice": 0.63,
                            },
                        ],
                    }

                cid = "0xcond-2" if event_id == "poly-evt-2" else "0xcond-3"
                return {
                    "id": event_id,
                    "markets": [
                        {
                            "conditionId": cid,
                            "outcomes": ["Yes", "No"],
                            "closed": False,
                            "bestBid": 0.50,
                            "bestAsk": 0.54,
                            "lastTradePrice": 0.52,
                        }
                    ],
                }

            async def close(self):
                return None

        journal: list = []
        session = _Session([pop], journal=journal)
        stats = await _run(
            monkeypatch,
            session,
            poly=_InspectingPolyService(),
        )

        # Sibling B reused evt-1's projected cache rather than refetching.
        assert fetch_counts == {"poly-evt-1": 1, "poly-evt-2": 1, "poly-evt-3": 1}
        assert stats["outcomes_updated"] == 4
        assert abs(outcomes[2].current_probability - 0.63) < 1e-6

        # Unprojected heavy blobs were stripped before entering `seen_events`.
        assert observations["heavy_event_alive_at_evt2"] is False
        assert observations["heavy_market_alive_at_evt2"] is False

        # Projected event stayed cached for sibling B, then was evicted once B ran.
        assert observations["evt1_cached_outcomes_alive_at_evt2"] is True
        assert observations["evt1_cached_outcomes_alive_at_evt3"] is False

    async def test_failed_fetch_with_siblings_still_skips_refetch_and_evicts(
        self, monkeypatch
    ):
        rows = [
            (
                _Market(
                    201,
                    "polymarket",
                    "0xcond-err-a",
                    metadata={"polymarket_event_id": "poly-evt-err"},
                ),
                _Event(11),
            ),
            (
                _Market(
                    202,
                    "polymarket",
                    "0xcond-ok",
                    metadata={"polymarket_event_id": "poly-evt-ok"},
                ),
                _Event(12),
            ),
            (
                _Market(
                    203,
                    "polymarket",
                    "0xcond-err-b",
                    metadata={"polymarket_event_id": "poly-evt-err"},
                ),
                _Event(11),
            ),
        ]
        outcomes = [
            _Outcome(2001, 201, "0xcond-err-a", "Yes"),
            _Outcome(2002, 202, "0xcond-ok", "Yes"),
            _Outcome(2003, 203, "0xcond-err-b", "Yes"),
        ]
        pop = _Population(rows=rows, outcomes=outcomes)
        fetch_counts: dict[str, int] = {}

        class _FailingPolyService:
            async def get_event_by_id(self, event_id: str):
                fetch_counts[event_id] = fetch_counts.get(event_id, 0) + 1
                if event_id == "poly-evt-err":
                    raise RuntimeError("gamma timeout")
                return {
                    "id": event_id,
                    "markets": [
                        {
                            "conditionId": "0xcond-ok",
                            "outcomes": ["Yes", "No"],
                            "closed": False,
                            "bestBid": 0.40,
                            "bestAsk": 0.44,
                            "lastTradePrice": 0.42,
                        }
                    ],
                }

            async def close(self):
                return None

        journal: list = []
        session = _Session([pop], journal=journal)
        stats = await _run(
            monkeypatch,
            session,
            poly=_FailingPolyService(),
        )

        # Sibling B did NOT refetch after sibling A's failure cached None,
        # and the unrelated event still updated cleanly.
        assert fetch_counts == {"poly-evt-err": 1, "poly-evt-ok": 1}
        assert stats["outcomes_updated"] == 1
        assert stats["session_recoveries"] == 1
