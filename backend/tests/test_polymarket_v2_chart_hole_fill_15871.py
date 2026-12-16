"""#15871 (Call 392) — Polymarket Data API v2 prices-history + internal chart hole fills.

Guards all four Call 392 rules:
  1. `PolymarketAPIService.get_prices_history` reads `https://data-api.polymarket.com/v2/prices-history`
     (`tokenId`, `start`/`end`/`interval`, `bucketSeconds`), handles `data` + `pagination`,
     raises `PolymarketHistoryUnavailable` on HTTP 410 ("gone") or transport/HTTP errors,
     and `run_generic_market_history_fill` + `ENFORCED_TASKS` report failures loudly as
     `failed`/`partial` (never silent empty/complete).
  2. Internal-hole trigger (`INTERNAL_HOLE_MIN_HOURS = 48.0`, 2 days) fills a busy chart
     with a multi-day hole regardless of dense captures elsewhere, and leaves a busy chart
     with no hole alone.
  3. Fill adds points strictly inside holes (`left < t < right`), never replaces recorded
     points, and smooths nothing.
  4. Pinned on made-up history across both `/api/futures/{id}/history` and
     `/api/futures/{id}/probability-timeline`:
     (a) busy chart with a 49-day hole is filled;
     (b) busy chart with no hole is left alone;
     (c) venue answering HTTP 410 "gone" reports `failed` task verdict, not empty fill;
     (d) no filled point lands outside the hole.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from app.routes import futures as futures_route
from app.services.polymarket_api import (
    PolymarketAPIService,
    PolymarketHistoryUnavailable,
)
from app.tasks import futures_chart_series_fill as ffill
from app.tasks import generic_market_history_fill as gfill
from app.tasks.polymarket_token_topup import OUTCOME_TOKEN_METADATA_KEY
from app.utils import generic_market_history as gmh
from app.utils.task_verdict import (
    COMPLETE,
    ENFORCED_TASKS,
    FAILED,
    PARTIAL,
    UNKNOWN,
    verdict_for,
)

NOW = datetime.now(timezone.utc).replace(microsecond=0)
CONDITION = "0x" + "ab" * 32
TOKEN_YES = "9001001"
TOKEN_NO = "9001002"
MARKET_ID = 88015871
OID_YES = 990101
OID_NO = 990102
EVENT_EXT = "990888"


class _FakeRedis:
    def __init__(self):
        self.kv: dict[str, str | int] = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    def get(self, key):
        return self.kv.get(key)

    def incr(self, key):
        self.kv[key] = int(self.kv.get(key, 0)) + 1
        return self.kv[key]

    def decr(self, key):
        self.kv[key] = int(self.kv.get(key, 0)) - 1
        return self.kv[key]

    def expire(self, key, seconds):
        pass

    def delete(self, key):
        self.kv.pop(key, None)


class _Result:
    def __init__(self, value=None, rows=()):
        self._value, self._rows = value, list(rows)

    def scalar_one_or_none(self):
        return self._value

    def scalars(self):
        return self

    def unique(self):
        return self

    def all(self):
        return list(self._rows)

    def first(self):
        return None

    def fetchall(self):
        return []


class _Session:
    def __init__(self, market, rows):
        self._market, self._rows = market, rows

    async def execute(self, statement, *a, **k):
        if self._market is not None:
            market, self._market = self._market, None
            return _Result(value=market)
        return _Result(rows=self._rows)


class _Dispatch:
    def __init__(self):
        self.calls: list[dict] = []

    def apply_async(self, *args, **kwargs):
        self.calls.append(kwargs)


def _outcome(oid: int, name: str, ext_suffix: str, prob: float):
    o = MagicMock()
    o.id = oid
    o.name = name
    o.external_id = f"{CONDITION}_{ext_suffix}"
    o.current_probability = prob
    o.current_yes_bid = round(prob - 0.01, 4)
    o.current_yes_ask = round(prob + 0.01, 4)
    o.probability_change_24h = None
    o.opening_probability = None
    o.rank = 1 if name == "Yes" else 2
    o.team = None
    o.team_id = None
    o.is_winner = None
    o.resolution_source = None
    o.last_updated = NOW
    o.price_changed_at = None
    return o


def _market(*, source: str = "polymarket", created_days: int = 120):
    m = MagicMock()
    m.id = MARKET_ID
    m.name = "Synthetic Championship Winner"
    m.source = source
    m.external_id = CONDITION
    m.group_id = f"polymarket:{EVENT_EXT}"
    m.status = "open"
    m.market_type = "binary"
    m.mutually_exclusive = True
    m.commence_time = None
    m.resolution_date = None
    m.created_at = NOW - timedelta(days=created_days)
    m.market_metadata = {
        "polymarket_event_id": EVENT_EXT,
        OUTCOME_TOKEN_METADATA_KEY: {
            str(OID_YES): TOKEN_YES,
            str(OID_NO): TOKEN_NO,
        },
    }
    m.sport = None
    m.outcomes = [
        _outcome(OID_YES, "Yes", "yes", 0.55),
        _outcome(OID_NO, "No", "no", 0.45),
    ]
    return m


def _snap(oid: int, at: datetime, prob: float, *, bookmaker: str = "polymarket"):
    return SimpleNamespace(
        id=int(at.timestamp()) + oid,
        outcome_id=oid,
        bookmaker=bookmaker,
        probability=prob,
        yes_bid=round(prob - 0.01, 4),
        yes_ask=round(prob + 0.01, 4),
        last_price=prob,
        captured_at=at,
    )


def _busy_chart_with_49d_hole():
    """60 days every 12h, a 49-day hole, 24 days every 12h, then 1 day every 5m (<10m)."""
    hole_start = NOW - timedelta(days=25 + 49)  # 74 days ago
    hole_end = NOW - timedelta(days=25)         # 25 days ago

    pre = [hole_start - timedelta(hours=12 * i) for i in range(120, 0, -1)] + [hole_start]
    post_mid = [hole_end + timedelta(hours=12 * i) for i in range(0, 24 * 2)]
    post_fine = [
        hole_end + timedelta(days=24) + timedelta(minutes=5 * i)
        for i in range(0, 12 * 24 + 1)
    ]
    stamps = sorted(set(pre + post_mid + post_fine))
    rows = [_snap(OID_YES, t, 0.40) for t in stamps] + [
        _snap(OID_NO, t, 0.60) for t in stamps
    ]
    return stamps, hole_start, hole_end, rows


def _busy_chart_no_hole():
    """120 days every 12h + last 2 days every 5m (<10m median gap) — zero >2d internal holes."""
    pre = [NOW - timedelta(hours=12 * i) for i in range(240, 4, -1)]
    post = [NOW - timedelta(minutes=5 * i) for i in range(48 * 12, -1, -1)]
    stamps = sorted(set(pre + post))
    rows = [_snap(OID_YES, t, 0.45) for t in stamps] + [
        _snap(OID_NO, t, 0.55) for t in stamps
    ]
    return stamps, rows


def _warm_payload_covering_all_ranges(market, hole_start: datetime, hole_end: datetime) -> dict:
    """Venue points before captures, in dense regions, INSIDE the 49d hole, and after captures."""
    first_capture = NOW - timedelta(days=134)
    outside_head = first_capture - timedelta(days=5)
    outside_pre_dense = hole_start - timedelta(days=3) + timedelta(minutes=23)
    hole_mid_points = [hole_start + timedelta(days=d) for d in (5, 15, 25, 35, 45)]
    outside_post_dense = hole_end + timedelta(days=1) + timedelta(minutes=17)
    outside_tail = NOW - timedelta(minutes=1)

    yes_pts = [
        gmh.VenuePoint(outside_head, 0.35, tier="polymarket_clob_max_f720"),
        gmh.VenuePoint(outside_pre_dense, 0.37, tier="polymarket_clob_max_f720"),
        *[gmh.VenuePoint(ts, 0.62, tier="polymarket_clob_max_f720") for ts in hole_mid_points],
        gmh.VenuePoint(outside_post_dense, 0.43, tier="polymarket_clob_1d_f1"),
        gmh.VenuePoint(outside_tail, 0.44, tier="polymarket_clob_1d_f1"),
    ]
    no_pts = [
        gmh.VenuePoint(p.observed_at, round(1.0 - p.probability, 4), tier=p.tier)
        for p in yes_pts
    ]
    return gmh.build_payload(
        market,
        {
            OID_YES: {
                "contract": gmh.polymarket_contract(
                    market.outcomes[0], token_id=TOKEN_YES, resolved_via="outcome_token_metadata"
                ),
                "points": yes_pts,
            },
            OID_NO: {
                "contract": gmh.polymarket_contract(
                    market.outcomes[1], token_id=TOKEN_NO, resolved_via="outcome_token_metadata"
                ),
                "points": no_pts,
            },
        },
        now=NOW,
        stats={"fetch_errors": 0, "fetched_points": len(yes_pts) * 2},
        degraded=False,
    )


def _install_route_rig(monkeypatch, *, payload: dict | None):
    redis, dispatch = _FakeRedis(), _Dispatch()
    market = _market()
    state = SimpleNamespace(redis=redis, dispatch=dispatch, payload=payload)

    async def _load(mkt, outcomes, field_ids, db=None):
        venue = futures_route._GenericVenueHistory()
        venue.applicable = True
        venue.payload = state.payload
        if state.payload is None:
            venue.state = "cold"
            return venue
        accepted, venue.refusals = gmh.validate_payload(state.payload, mkt, outcomes)
        for oid, pts in accepted.items():
            venue.rows[oid] = gmh.as_snapshot_rows(oid, mkt.source, pts)
        venue.tier = "cache"
        venue.state = "warm" if venue.rows else "empty"
        return venue

    async def _no_withheld(db, mkt):
        return set()

    monkeypatch.setattr(futures_route, "_load_generic_venue_history", _load)
    monkeypatch.setattr(futures_route, "_request_path_redis", lambda: redis)
    monkeypatch.setattr(futures_route, "_withheld_price_outcome_ids", _no_withheld)
    monkeypatch.setattr("app.tasks.fill_generic_market_history", dispatch)
    return market, state


# ---------------------------------------------------------------------------
# Rule 1: Data API v2 address, params, cursor pagination, and loud errors
# ---------------------------------------------------------------------------


async def test_polymarket_service_uses_data_api_v2_and_translates_shape():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        cursor = dict(httpx.QueryParams(request.url.query)).get("cursor")
        if cursor == "page2":
            return httpx.Response(
                200,
                json={
                    "data": [{"timestamp": 1_785_043_200, "price": 0.63}],
                    "pagination": {"has_more": False, "next_cursor": None},
                },
            )
        return httpx.Response(
            200,
            json={
                "data": [{"timestamp": 1_785_000_000, "price": 0.61}],
                "pagination": {"has_more": True, "next_cursor": "page2"},
            },
        )

    service = PolymarketAPIService()
    service.data_client = httpx.AsyncClient(
        base_url=PolymarketAPIService.DATA_BASE_URL,
        transport=httpx.MockTransport(handler),
    )
    try:
        rows = await service.get_prices_history(
            token_id=TOKEN_YES,
            start_ts=1_784_900_000,
            end_ts=1_785_100_000,
            fidelity=1,
        )
    finally:
        await service.close()

    assert len(requests) == 2
    assert requests[0].url.host == "data-api.polymarket.com"
    assert requests[0].url.path == "/v2/prices-history"
    q0 = dict(httpx.QueryParams(requests[0].url.query))
    assert q0 == {
        "tokenId": TOKEN_YES,
        "start": "1784900000",
        "end": "1785100000",
        "bucketSeconds": "60",
    }
    assert rows == [
        {"t": 1_785_000_000, "p": 0.61},
        {"t": 1_785_043_200, "p": 0.63},
    ]


async def test_polymarket_service_raises_loudly_on_410_gone():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            410,
            json={
                "error": "CLOB price history has been retired",
                "migration": "https://data-api.polymarket.com/v2/prices-history",
            },
        )

    service = PolymarketAPIService()
    service.data_client = httpx.AsyncClient(
        base_url=PolymarketAPIService.DATA_BASE_URL,
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(PolymarketHistoryUnavailable) as exc_info:
            await service.get_prices_history(token_id=TOKEN_YES, interval="max", fidelity=720)
    finally:
        await service.close()

    assert "410" in str(exc_info.value) and "gone" in str(exc_info.value).lower()


async def test_generic_fill_and_task_verdict_report_410_gone_as_failed(monkeypatch):
    """Rule 1 + Rule 4(c): 410 'gone' yields failed task verdict, never empty fill."""
    assert "generic_market_history" in ENFORCED_TASKS

    market = _market(created_days=10)
    monkeypatch.setattr(ffill, "REQUEST_PAUSE_SECONDS", 0)

    def gone_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(410, json={"error": "gone"})

    class _FakeSession:
        def __init__(self, mkt):
            self.mkt = mkt

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def execute(self, *_args, **_kwargs):
            return _Result(value=self.mkt)

        async def commit(self):
            pass

        async def rollback(self):
            pass

        def begin_nested(self):
            class _Nested:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    return False

                async def rollback(self):
                    pass

            return _Nested()

    rc = _FakeRedis()
    service = PolymarketAPIService()
    service.data_client = httpx.AsyncClient(
        base_url=PolymarketAPIService.DATA_BASE_URL,
        transport=httpx.MockTransport(gone_handler),
    )

    monkeypatch.setattr("app.tasks.base.get_task_session", lambda: _FakeSession(market))
    orig_fill = gfill.fill_generic_market_history

    async def _call_fill(session, market_id, *, dry_run=False):
        return await orig_fill(
            session, market_id, dry_run=dry_run, polymarket_service=service, now=NOW, rc=rc
        )

    monkeypatch.setattr(gfill, "fill_generic_market_history", _call_fill)
    try:
        summary = await gfill.run_generic_market_history_fill([MARKET_ID], dry_run=True)
    finally:
        await service.close()

    assert summary["terminal"] == "failed"
    assert summary["errors"], summary
    assert summary["results"][0]["status"] == "degraded"
    assert summary["results"][0]["stats"]["fetch_errors"] > 0

    verdict = verdict_for("generic_market_history", summary)
    assert verdict.verdict == FAILED
    assert verdict.blocks_success is True


def test_generic_fill_verdict_distinguishes_empty_from_error(monkeypatch):
    monkeypatch.setattr(
        "app.tasks.base.get_task_session",
        MagicMock(),
    )
    assert verdict_for("generic_market_history", {"terminal": "complete", "errors": []}).verdict == COMPLETE
    assert verdict_for("generic_market_history", {"terminal": "partial", "errors": ["x"]}).verdict == PARTIAL
    assert verdict_for("generic_market_history", {"terminal": "failed", "errors": ["410 gone"]}).verdict == FAILED
    assert verdict_for("generic_market_history", {"terminal": "no_work", "errors": []}).verdict == UNKNOWN


# ---------------------------------------------------------------------------
# Rule 2, 3, 4: Pure hole bounds + route parity (/history & /probability-timeline)
# ---------------------------------------------------------------------------


def test_hole_threshold_clears_2d_and_filters_strictly_inside():
    assert gmh.INTERNAL_HOLE_MIN_HOURS == 48.0
    hole_start = NOW - timedelta(days=60)
    hole_end = NOW - timedelta(days=11)  # 49 days
    captures = [
        _snap(OID_YES, hole_start - timedelta(days=1), 0.4),
        _snap(OID_YES, hole_start, 0.41),
        _snap(OID_YES, hole_end, 0.52),
        _snap(OID_YES, hole_end + timedelta(days=1, hours=20), 0.53),  # 44h < 48h -> not a hole
    ]
    spans = gmh.internal_hole_spans([c.captured_at for c in captures])
    assert spans == [(hole_start, hole_end)]

    venue_rows = [
        gmh.VenueSnapshotRow(OID_YES, hole_start - timedelta(hours=12), 0.39, "polymarket"),
        gmh.VenueSnapshotRow(OID_YES, hole_start, 0.99, "polymarket"),  # exact boundary never replaces
        gmh.VenueSnapshotRow(OID_YES, hole_start + timedelta(days=10), 0.65, "polymarket"),
        gmh.VenueSnapshotRow(OID_YES, hole_end, 0.99, "polymarket"),    # exact boundary never replaces
        gmh.VenueSnapshotRow(OID_YES, hole_end + timedelta(hours=12), 0.54, "polymarket"),  # in 44h gap
    ]
    kept = gmh.filter_rows_to_internal_holes(venue_rows, captures)
    assert [r.captured_at for r in kept] == [hole_start + timedelta(days=10)]


@pytest.mark.asyncio
@pytest.mark.parametrize("reader", ["history", "timeline"])
async def test_rule4a_busy_chart_with_49d_hole_triggers_and_fills_inside_hole(monkeypatch, reader):
    """Rule 4(a) + Rule 4(d): 49d hole fills; zero filled points land outside the hole."""
    stamps, hole_start, hole_end, rows = _busy_chart_with_49d_hole()
    market = _market()
    warm = _warm_payload_covering_all_ranges(market, hole_start, hole_end)

    # First read (cold): triggers bounded fill on both readers.
    _mkt, cold_state = _install_route_rig(monkeypatch, payload=None)
    if reader == "history":
        cold = await futures_route.get_futures_history(
            MARKET_ID, outcome_id=None, hours=168, top_n=10, champion=None,
            db=_Session(market, rows), history_range="full",
        )
    else:
        cold = await futures_route.get_probability_timeline(
            market_id=MARKET_ID, top=10, hours=168,
            db=_Session(market, rows),
            representation=futures_route.REPRESENTATION_SOURCE, history_range="full",
        )
    assert cold["venue_history"]["fill"] == "requested", cold["venue_history"]
    assert futures_route._INTERNAL_HOLE_BASIS in cold["venue_history"].get("fill_trigger", "")
    assert len(cold_state.dispatch.calls) == 1

    # Second read (warm): admits ONLY points strictly inside (hole_start, hole_end).
    _install_route_rig(monkeypatch, payload=warm)
    if reader == "history":
        res = await futures_route.get_futures_history(
            MARKET_ID, outcome_id=None, hours=168, top_n=10, champion=None,
            db=_Session(_market(), rows), history_range="full",
        )
        venue_ts = [
            datetime.fromisoformat(pt["timestamp"])
            for entry in res["outcomes"]
            for pt in entry["history"]
            if pt.get("provenance") == "venue_history"
        ]
        assert len(venue_ts) == 10  # 5 hole points × 2 paired outcomes
        assert all(hole_start < ts < hole_end for ts in venue_ts), (
            f"filled point landed outside hole: {[t for t in venue_ts if not (hole_start < t < hole_end)]}"
        )
        # No capture timestamp replaced; all capture instants remain intact.
        yes_entry = next(e for e in res["outcomes"] if e["name"] == "Yes")
        yes_capture_ts = {
            datetime.fromisoformat(p["timestamp"])
            for p in yes_entry["history"]
            if p.get("provenance") != "venue_history"
        }
        assert set(stamps).issubset(yes_capture_ts)
    else:
        res = await futures_route.get_probability_timeline(
            market_id=MARKET_ID, top=10, hours=168,
            db=_Session(_market(), rows),
            representation=futures_route.REPRESENTATION_SOURCE, history_range="full",
        )
        assert res["venue_history"]["points_served"] == 10
        hole_mid_points = {hole_start + timedelta(days=d) for d in (5, 15, 25, 35, 45)}
        tl_stamps = {datetime.fromisoformat(pt["timestamp"]) for pt in res["timeline"]}
        assert hole_mid_points.issubset(tl_stamps)
        # No timeline entry outside the hole comes from the venue-only times (head/tail/dense offsets).
        outside_venue_instants = {
            NOW - timedelta(days=139),
            hole_start - timedelta(days=3) + timedelta(minutes=23),
            hole_end + timedelta(days=1) + timedelta(minutes=17),
            NOW - timedelta(minutes=1),
        }
        assert tl_stamps.isdisjoint(outside_venue_instants)


@pytest.mark.asyncio
@pytest.mark.parametrize("reader", ["history", "timeline"])
async def test_rule4b_busy_chart_with_no_hole_is_left_alone(monkeypatch, reader):
    """Rule 4(b): busy chart with no >2d hole does not request fill and serves zero fill points."""
    _stamps, rows = _busy_chart_no_hole()
    market = _market()
    _mkt, cold_state = _install_route_rig(monkeypatch, payload=None)
    if reader == "history":
        cold = await futures_route.get_futures_history(
            MARKET_ID, outcome_id=None, hours=168, top_n=10, champion=None,
            db=_Session(market, rows), history_range="full",
        )
    else:
        cold = await futures_route.get_probability_timeline(
            market_id=MARKET_ID, top=10, hours=168,
            db=_Session(market, rows),
            representation=futures_route.REPRESENTATION_SOURCE, history_range="full",
        )
    assert cold["venue_history"]["fill"] == "chart_not_thin", cold["venue_history"]
    assert cold["venue_history"]["points_served"] == 0
    assert cold_state.dispatch.calls == []

    # Rule 4(b) also holds if a warm bank without any >48h internal hole exists:
    # pre-existing #7547 dense-cell venue turns remain servable (P4a / P5), and
    # _has_internal_hole remains False so no hole-only pruning or fill runs.
    assert not futures_route._has_internal_hole(
        SimpleNamespace(applicable=True, state="cold", payload=None),
        market,
        rows,
        check_attempt=False,
    )


@pytest.mark.asyncio
async def test_v2_measured_sample_payload_shape():
    """Fable Ask 3: test built from the live measured v2/prices-history response shape."""
    measured_body = {
        "data": [
            {"timestamp": 1777939200, "price": 0.525, "resolution_seconds": 43200},
            {"timestamp": 1777982400, "price": 0.525, "resolution_seconds": 43200},
            {"timestamp": 1797292800, "price": 0.3905, "resolution_seconds": 43200},
            {"timestamp": 1797393850, "price": 0.4205, "resolution_seconds": 0},
        ],
        "pagination": {
            "limit": 10000,
            "offset": 0,
            "has_more": False,
            "next_cursor": None,
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "data-api.polymarket.com"
        assert request.url.path == "/v2/prices-history"
        return httpx.Response(200, json=measured_body)

    service = PolymarketAPIService()
    await service.data_client.aclose()
    service.data_client = httpx.AsyncClient(
        base_url=service.data_client.base_url,
        transport=httpx.MockTransport(handler),
    )
    try:
        points = await service.get_prices_history(TOKEN_YES, interval="max", fidelity=720)
    finally:
        await service.close()

    assert points == [
        {"t": 1777939200, "p": 0.525},
        {"t": 1777982400, "p": 0.525},
        {"t": 1797292800, "p": 0.3905},
        {"t": 1797393850, "p": 0.4205},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("reader", ["history", "timeline"])
async def test_hole_only_fill_uses_separate_smaller_hourly_cap_both_ways(monkeypatch, reader):
    """Fable Ask 2 (#15871 / hot list 34): hole-only fills have their own smaller hourly cap.

    1) With the hole cap spent, a moved-headline fill still goes.
    2) With the other lane (coarse 40/hr + total 60/hr) spent, a hole fill still goes.
    """
    assert gfill.HOLE_FILL_CAP < gfill.COARSE_FILL_CAP < gfill.HOURLY_FILL_CAP

    hour = NOW.strftime("%Y%m%d%H")
    bkey = gmh.budget_key(hour)
    ckey = gmh.coarse_budget_key(hour)
    hkey = gmh.hole_budget_key(hour)

    # Direction 1: hole cap spent -> hole fill refused, moved-headline fill still goes.
    rc1 = _FakeRedis()
    rc1.kv[hkey] = gfill.HOLE_FILL_CAP
    hole_market = _market()
    moved_market = SimpleNamespace(
        id=MARKET_ID + 1,
        source="polymarket",
        external_id=EVENT_EXT,
        status="open",
        market_metadata={OUTCOME_TOKEN_METADATA_KEY: {"Yes": TOKEN_YES, "No": TOKEN_NO}},
        outcomes=hole_market.outcomes,
    )
    moved_outcomes = hole_market.outcomes

    refused_hole = gfill.plan_on_demand_fill(
        hole_market, moved_outcomes, None,
        chart_is_thin=False, chart_is_coarse=False, hole_only=True, now=NOW, rc=rc1,
    )
    assert refused_hole == {"enqueue": False, "reason": "hole_hourly_cap"}
    assert ckey not in rc1.kv and bkey not in rc1.kv

    warm_moved = _warm_payload_covering_all_ranges(moved_market, NOW - timedelta(days=20), NOW - timedelta(days=19))
    warm_moved["attempted_at"] = (NOW - timedelta(minutes=45)).isoformat()
    warm_moved["fetched_at"] = (NOW - timedelta(minutes=45)).isoformat()
    allowed_moved = gfill.plan_on_demand_fill(
        moved_market, moved_outcomes, warm_moved,
        chart_is_thin=False, chart_is_coarse=True, headline_moved=True, hole_only=False, now=NOW, rc=rc1,
    )
    assert allowed_moved == {"enqueue": True, "reason": "claimed"}
    assert int(rc1.kv[ckey]) == 1

    # Direction 2: other lane spent (both 40/hr coarse and 60/hr total) ->
    # moved-headline fill refused, while a hole-only fill STILL goes end-to-end.
    rc2 = _FakeRedis()
    rc2.kv[ckey] = gfill.COARSE_FILL_CAP
    rc2.kv[bkey] = gfill.HOURLY_FILL_CAP
    refused_moved = gfill.plan_on_demand_fill(
        moved_market, moved_outcomes, warm_moved,
        chart_is_thin=False, chart_is_coarse=True, headline_moved=True, hole_only=False, now=NOW, rc=rc2,
    )
    assert refused_moved == {"enqueue": False, "reason": "coarse_hourly_cap"}
    assert hkey not in rc2.kv

    _stamps, _hole_start, _hole_end, rows = _busy_chart_with_49d_hole()
    _mkt, route_state = _install_route_rig(monkeypatch, payload=None)
    cur_hour = datetime.now(timezone.utc).strftime("%Y%m%d%H")
    route_state.redis.kv[gmh.coarse_budget_key(cur_hour)] = gfill.COARSE_FILL_CAP
    route_state.redis.kv[gmh.budget_key(cur_hour)] = gfill.HOURLY_FILL_CAP

    if reader == "history":
        res = await futures_route.get_futures_history(
            MARKET_ID, outcome_id=None, hours=168, top_n=10, champion=None,
            db=_Session(_market(), rows), history_range="full",
        )
    else:
        res = await futures_route.get_probability_timeline(
            market_id=MARKET_ID, top=10, hours=168,
            db=_Session(_market(), rows),
            representation=futures_route.REPRESENTATION_SOURCE, history_range="full",
        )
    assert res["venue_history"]["fill"] == "requested", res["venue_history"]
    assert len(route_state.dispatch.calls) == 1
    assert int(route_state.redis.kv[gmh.hole_budget_key(cur_hour)]) == 1
    assert int(route_state.redis.kv[gmh.coarse_budget_key(cur_hour)]) == gfill.COARSE_FILL_CAP
