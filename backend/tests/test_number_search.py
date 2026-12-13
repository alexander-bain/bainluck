"""#15578 (775: A) — Four number searches: close races, around a chance, big leads, long shots."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.services.database import get_db
from app.utils.explicit_search import explicit_search, number_search_intent
from app.utils.number_search import (
    NUMBER_SEARCH_POOL_LIMIT,
    NUMBER_SEARCH_RESULT_LIMIT,
    select_number_search_markets,
)


def _now() -> datetime:
    return datetime(2026, 6, 1, 18, 0, 0, tzinfo=timezone.utc)


def _outcome(
    oid: int,
    name: str,
    prob: float | None,
    *,
    last_updated: datetime | None,
    external_id: str | None = None,
):
    return SimpleNamespace(
        id=oid,
        name=name,
        current_probability=prob,
        current_american_odds=None,
        last_updated=last_updated,
        external_id=external_id or f"ext-{oid}",
        current_yes_bid=prob,
        current_yes_ask=prob,
        opening_probability=prob,
        opening_american_odds=None,
        opening_captured_at=None,
        opening_source=None,
        calibration_probability=None,
        probability_change_24h=0.0,
        rank=None,
        rank_change_24h=None,
        team_id=None,
        is_winner=False,
        resolution_source=None,
        volume=1000,
        volume_24h=500,
    )


def _market(
    mid: int,
    name: str,
    outcomes: list,
    *,
    category: str = "sports",
    status: str = "open",
    event_id: int | None = None,
    group_id: str | None = None,
    resolution_date: datetime | None = None,
    market_metadata: dict | None = None,
    winner_outcome: str | None = None,
):
    return SimpleNamespace(
        id=mid,
        name=name,
        outcomes=outcomes,
        category=category,
        llm_sport_category=category,
        category_tags=[category],
        status=status,
        event_id=event_id,
        group_id=group_id,
        resolution_date=resolution_date or (_now() + timedelta(days=30)),
        market_metadata=market_metadata if market_metadata is not None else {},
        winner_outcome=winner_outcome,
        source="kalshi",
        source_count=1,
        external_id=f"mkt-{mid}",
        canonical_market_key=f"cmk-{mid}",
        market_tier=1,
        market_type="future",
        sport_id=None,
        sport=None,
        sport_name=None,
        hook_description=None,
        image_url=None,
        is_featured=False,
        is_live=False,
        resolution_rules=None,
        outcome_count=len(outcomes),
        volume=10000,
        volume_24h=2000,
        liquidity=5000,
        updated_at=_now(),
    )


def test_number_search_intent_parsing_and_no_spill_into_explicit_search():
    assert number_search_intent("close races") == number_search_intent("  CLOSE   races? ")
    cr = number_search_intent("close races in sports")
    assert cr is not None and cr.kind == "close_races" and cr.category == "sports"

    ac = number_search_intent("around 40%")
    assert ac is not None and ac.kind == "around_chance" and ac.target_pct == 40 and ac.category is None

    ac_near = number_search_intent("near 50% in politics")
    assert ac_near is not None and ac_near.kind == "around_chance" and ac_near.target_pct == 50 and ac_near.category == "politics"

    bl = number_search_intent("big leads")
    assert bl is not None and bl.kind == "big_leads"

    ls = number_search_intent("long shots in weather")
    assert ls is not None and ls.kind == "long_shots" and ls.category == "weather"

    # Must NOT trigger on years, dollar amounts, missing %, out-of-range, or ordinary queries.
    for non_number in (
        "around 2026",
        "around $40",
        "around 40",
        "around 105%",
        "around -5%",
        "around 40.5%",
        "lakers next 2 games",
        "who will win the super bowl",
        "chiefs",
    ):
        assert number_search_intent(non_number) is None, non_number

    # Explicit search remains untouched for number queries.
    assert explicit_search("close races") is None
    assert explicit_search("around 40%") is None
    assert explicit_search("big leads") is None
    assert explicit_search("long shots") is None


def test_close_races_rules_ties_and_missing_quote():
    now = _now()
    fresh = now - timedelta(hours=1)
    # Qualifies: 45-40-15 (gap 5)
    m_in = _market(
        10,
        "2027 Cup Winner",
        [
            _outcome(1, "Bruins", 0.45, last_updated=fresh),
            _outcome(2, "Stars", 0.40, last_updated=fresh),
            _outcome(3, "Oilers", 0.15, last_updated=fresh),
        ],
        market_metadata={"mutually_exclusive": True},
    )
    # Out: 45-39-16 (gap 6)
    m_out = _market(
        11,
        "2027 MVP",
        [
            _outcome(4, "Player A", 0.45, last_updated=fresh),
            _outcome(5, "Player B", 0.39, last_updated=fresh),
            _outcome(6, "Player C", 0.16, last_updated=fresh),
        ],
        market_metadata={"mutually_exclusive": True},
    )
    # True tie ranks first: 40-40-20 (gap 0)
    m_tie = _market(
        12,
        "2027 Cy Young",
        [
            _outcome(7, "Pitcher A", 0.40, last_updated=fresh),
            _outcome(8, "Pitcher B", 0.40, last_updated=fresh),
            _outcome(9, "Pitcher C", 0.20, last_updated=fresh),
        ],
        market_metadata={"mutually_exclusive": True},
    )
    # Excluded: missing runner-up quote
    m_missing = _market(
        13,
        "2027 Rookie",
        [
            _outcome(10, "Rookie A", 0.45, last_updated=fresh),
            _outcome(11, "Rookie B", None, last_updated=fresh),
            _outcome(12, "Rookie C", 0.15, last_updated=fresh),
        ],
        market_metadata={"mutually_exclusive": True},
    )
    # Excluded: alias tie on same choice name
    m_alias = _market(
        14,
        "2027 Alias Race",
        [
            _outcome(13, "Lakers", 0.45, last_updated=fresh),
            _outcome(14, "lakers", 0.44, last_updated=fresh),
            _outcome(15, "Celtics", 0.11, last_updated=fresh),
        ],
        market_metadata={"mutually_exclusive": True},
    )
    # Excluded: unknown outcome relation (missing mutually_exclusive evidence)
    m_unknown_rel = _market(
        15,
        "2027 Unproved Field",
        [
            _outcome(16, "Choice A", 0.45, last_updated=fresh),
            _outcome(17, "Choice B", 0.42, last_updated=fresh),
            _outcome(18, "Choice C", 0.13, last_updated=fresh),
        ],
        market_metadata={},
    )
    matches = select_number_search_markets(
        [m_in, m_out, m_tie, m_missing, m_alias, m_unknown_rel],
        number_search_intent("close races"),
        now=now,
    )
    assert [m.market.id for m in matches] == [12, 10]
    assert [m.gap_pct for m in matches] == [0, 5]


def test_around_chance_boundaries_and_complements_only():
    now = _now()
    fresh = now - timedelta(hours=2)

    def _yn(mid: int, p: float, *, name: str = "Yes/No test"):
        return _market(
            mid,
            name,
            [
                _outcome(mid * 10 + 1, "Yes", p, last_updated=fresh),
                _outcome(mid * 10 + 2, "No", round(1.0 - p, 4), last_updated=fresh),
            ],
        )

    m_36 = _yn(1, 0.36)
    m_37 = _yn(2, 0.37)
    m_40 = _yn(3, 0.40)
    m_43 = _yn(4, 0.43)
    m_44 = _yn(5, 0.44)
    # Non-Yes/No multi-choice excluded from around_chance
    m_multi = _market(
        6,
        "Winner",
        [
            _outcome(61, "Alpha", 0.40, last_updated=fresh),
            _outcome(62, "Beta", 0.60, last_updated=fresh),
        ],
    )
    matches = select_number_search_markets(
        [m_36, m_37, m_40, m_43, m_44, m_multi],
        number_search_intent("around 40%"),
        now=now,
    )
    assert [m.market.id for m in matches] == [3, 2, 4]
    assert [m.chance_pct for m in matches] == [40, 37, 43]


def test_big_leads_threshold_and_multi_winner_exclusion():
    now = _now()
    fresh = now - timedelta(hours=2)
    m_in = _market(
        1,
        "Big Lead Race",
        [
            _outcome(1, "Leader", 0.60, last_updated=fresh),
            _outcome(2, "Second", 0.30, last_updated=fresh),
            _outcome(3, "Third", 0.10, last_updated=fresh),
        ],
        market_metadata={"mutually_exclusive": True},
    )
    m_out = _market(
        2,
        "Just Under",
        [
            _outcome(4, "Leader", 0.59, last_updated=fresh),
            _outcome(5, "Second", 0.30, last_updated=fresh),
            _outcome(6, "Third", 0.11, last_updated=fresh),
        ],
        market_metadata={"mutually_exclusive": True},
    )
    m_multi_winner = _market(
        3,
        "Top 4 Finish",
        [
            _outcome(7, "Leader", 0.70, last_updated=fresh),
            _outcome(8, "Second", 0.20, last_updated=fresh),
            _outcome(9, "Third", 0.10, last_updated=fresh),
        ],
        market_metadata={"expected_winners": 4},
    )
    matches = select_number_search_markets(
        [m_in, m_out, m_multi_winner],
        number_search_intent("big leads"),
        now=now,
    )
    assert [m.market.id for m in matches] == [1]
    assert matches[0].gap_pct == 30


def test_long_shots_boundaries_no_flip_no_floor_no_withheld():
    now = _now()
    fresh = now - timedelta(hours=2)

    def _yn(mid: int, yes_p: float | None):
        return _market(
            mid,
            f"Market {mid}",
            [
                _outcome(mid * 10 + 1, "Yes", yes_p, last_updated=fresh),
                _outcome(
                    mid * 10 + 2,
                    "No",
                    None if yes_p is None else round(1.0 - yes_p, 4),
                    last_updated=fresh,
                ),
            ],
        )

    m_10 = _yn(1, 0.10)
    m_05 = _yn(2, 0.05)
    m_11 = _yn(3, 0.11)
    m_95 = _yn(4, 0.95)  # 5% No must never flip into long shots
    m_floor = _yn(5, 0.01)  # 1-cent floor placeholder excluded
    m_zero = _yn(6, 0.0)  # settled zero excluded
    m_withheld = _yn(7, 0.08)

    matches = select_number_search_markets(
        [m_10, m_05, m_11, m_95, m_floor, m_zero, m_withheld],
        number_search_intent("long shots"),
        withheld_by_market={7: {71}},
        now=now,
    )
    assert [m.market.id for m in matches] == [2, 1]
    assert [m.chance_pct for m in matches] == [5, 10]


def test_common_exclusions_staleness_48h_boundary_ladders_spreads_and_11_matches():
    now = _now()
    exact_48h = now - timedelta(hours=48)
    stale_48h_1s = now - timedelta(hours=48, seconds=1)
    future_ts = now + timedelta(minutes=5)
    fresh = now - timedelta(hours=1)

    def _yn(mid: int, yes_p: float, *, ts: datetime | None, cat: str = "sports", **kw):
        return _market(
            mid,
            kw.pop("name", f"Market {mid}"),
            [
                _outcome(mid * 10 + 1, "Yes", yes_p, last_updated=ts),
                _outcome(mid * 10 + 2, "No", round(1.0 - yes_p, 4), last_updated=ts),
            ],
            category=cat,
            **kw,
        )

    pool = [
        _yn(1, 0.08, ts=exact_48h, cat="politics"),  # IN (48h exact)
        _yn(2, 0.08, ts=stale_48h_1s, cat="politics"),  # OUT (48h + 1s)
        _yn(3, 0.08, ts=None, cat="politics"),  # OUT (unknown ts)
        _yn(4, 0.08, ts=future_ts, cat="politics"),  # OUT (future ts)
        _yn(5, 0.08, ts=fresh, cat="politics", name="Chiefs -3.5 spread"),  # OUT (spread)
        _yn(6, 0.08, ts=fresh, cat="politics", name="Total points over/under 48.5"),  # OUT (total)
        _yn(7, 0.08, ts=fresh, cat="politics", status="closed"),  # OUT (closed)
        _yn(8, 0.08, ts=fresh, cat="politics", market_metadata={"protected": True}),  # OUT (protected)
        _yn(9, 0.08, ts=fresh, cat="politics", group_id="ladder-g"),  # OUT (sibling ladder)
        _yn(10, 0.09, ts=fresh, cat="politics", group_id="ladder-g"),  # OUT (sibling ladder)
        _yn(11, 0.08, ts=fresh, cat="sports"),  # OUT for `in politics`
    ]
    # Add 10 more valid politics markets (total 11 valid -> cap at 10, tie-broken by id).
    for mid in range(100, 110):
        pool.append(_yn(mid, 0.08, ts=fresh, cat="politics"))

    matches = select_number_search_markets(
        pool,
        number_search_intent("long shots in politics"),
        now=now,
    )
    assert len(matches) == NUMBER_SEARCH_RESULT_LIMIT == 10
    assert matches[0].market.id == 1
    assert [m.market.id for m in matches] == [1, 100, 101, 102, 103, 104, 105, 106, 107, 108]


@pytest.mark.asyncio
async def test_search_route_number_search_complete_empty_and_timeout_degraded(monkeypatch):
    from app.routes import events as _events_mod

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            base = _now()
            return base.astimezone(tz) if tz is not None else base.replace(tzinfo=None)

    monkeypatch.setattr(_events_mod, "datetime", _FrozenDatetime)
    if True:
        now = _now()
        fresh = now - timedelta(hours=1)
        m_yes = _market(
            501,
            "Long shot candidate",
            [
                _outcome(5011, "Yes", 0.07, last_updated=fresh),
                _outcome(5012, "No", 0.93, last_updated=fresh),
            ],
        )

        mock_result = MagicMock()
        mock_result.scalars.return_value.unique.return_value.all.return_value = [m_yes]

        db = AsyncMock()
        db.execute = AsyncMock(return_value=mock_result)

        async def _override_db():
            yield db

        app.dependency_overrides[get_db] = _override_db
        try:
            with (
                patch("app.routes.events._search_withheld_price_ids", new=AsyncMock(return_value=set())),
                patch("app.routes.events.attach_search_collections", new=AsyncMock(side_effect=lambda _db, p: p)),
                patch("app.routes.events._record_search_query"),
                patch("app.routes.events._apply_search_statement_timeout", new=AsyncMock()),
            ):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url="http://test") as client:
                    # 1. Matching number search returns Search card + number_search metadata.
                    res = await client.get("/api/events/search", params={"q": "long shots"})
                    assert res.status_code == 200
                    body = res.json()
                    assert "degraded" not in body
                    assert body["number_search"]["pool_limit"] == NUMBER_SEARCH_POOL_LIMIT
                    assert len(body["futures"]) == 1
                    assert body["futures"][0]["id"] == 501
                    assert body["futures"][0]["number_search"]["chance_pct"] == 7

                    # 2. Complete empty answer returns 0 results without `degraded`.
                    mock_result.scalars.return_value.unique.return_value.all.return_value = []
                    res_empty = await client.get("/api/events/search", params={"q": "around 40%"})
                    assert res_empty.status_code == 200
                    empty_body = res_empty.json()
                    assert empty_body["futures"] == []
                    assert "degraded" not in empty_body

                    # 3. Timeout returns Search's incomplete (`degraded`) state.
                    db.execute = AsyncMock(side_effect=TimeoutError("statement timeout"))
                    res_deg = await client.get("/api/events/search", params={"q": "close races"})
                    assert res_deg.status_code == 200
                    deg_body = res_deg.json()
                    assert deg_body["futures"] == []
                    assert deg_body["degraded"] == ["futures"]
        finally:
            app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_number_search_cache_60s_and_display_time_recheck(monkeypatch):
    from app.routes import events as _events_mod

    current_now = [_now()]

    class _MovingDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            base = current_now[0]
            return base.astimezone(tz) if tz is not None else base.replace(tzinfo=None)

    monkeypatch.setattr(_events_mod, "datetime", _MovingDatetime)

    store: dict[str, tuple[int, str]] = {}

    class _FakeRedis:
        def get(self, key: str):
            item = store.get(key)
            return item[1] if item is not None else None

        def setex(self, key: str, ttl: int, val: str):
            store[key] = (ttl, val)
            return True

    fake_rc = _FakeRedis()
    # Quote is 47h 59m 50s old on first call; 20s later it crosses 48h.
    quote_ts = current_now[0] - timedelta(hours=47, minutes=59, seconds=50)
    m_yes = _market(
        601,
        "Around 40% candidate",
        [
            _outcome(6011, "Yes", 0.41, last_updated=quote_ts),
            _outcome(6012, "No", 0.59, last_updated=quote_ts),
        ],
    )
    mock_result = MagicMock()
    mock_result.scalars.return_value.unique.return_value.all.return_value = [m_yes]
    db = AsyncMock()
    db.execute = AsyncMock(return_value=mock_result)

    async def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    try:
        with (
            patch("app.tasks.redis_state.get_redis_client", return_value=fake_rc),
            patch("app.routes.events.search_response_cache_enabled", return_value=True),
            patch("app.routes.events._search_withheld_price_ids", new=AsyncMock(return_value=set())),
            patch("app.routes.events.attach_search_collections", new=AsyncMock(side_effect=lambda _db, p: p)),
            patch("app.routes.events._record_search_query"),
            patch("app.routes.events._apply_search_statement_timeout", new=AsyncMock()),
        ):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                r1 = await client.get("/api/events/search", params={"q": "around 40%"})
                assert r1.status_code == 200
                assert r1.headers.get("X-Search-Cache") == "miss"
                assert len(r1.json()["futures"]) == 1
                assert db.execute.call_count == 1
                assert len(store) == 1
                cached_key, (ttl, _) = next(iter(store.items()))
                assert cached_key.endswith(":number-v1")
                assert ttl == _events_mod.NUMBER_SEARCH_CACHE_TTL_SECONDS == 60

                # Cache hit within 60s avoids DB query while quote is still <=48h old.
                r2 = await client.get("/api/events/search", params={"q": "around 40%"})
                assert r2.status_code == 200
                assert r2.headers.get("X-Search-Cache") == "hit"
                assert len(r2.json()["futures"]) == 1
                assert db.execute.call_count == 1

                # Advance 20s: quote is now 48h+10s old; display-time recheck drops it.
                current_now[0] = current_now[0] + timedelta(seconds=20)
                r3 = await client.get("/api/events/search", params={"q": "around 40%"})
                assert r3.status_code == 200
                assert r3.headers.get("X-Search-Cache") == "hit"
                assert r3.json()["futures"] == []
                assert r3.json()["pagination"]["total_results"] == 0
                assert db.execute.call_count == 1
    finally:
        app.dependency_overrides.clear()
