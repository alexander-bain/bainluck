"""Tests for NOW 2.3 (#14353): cross-event question-kind clustering & nightly live refill."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
from typing import Any

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(element: Any, compiler: Any, **kw: Any) -> str:
    return "JSON"


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz: Any = None) -> datetime:
        base = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)
        return base if tz is None else base.astimezone(tz)


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.utils.kit_container_page_builder as kcpb

    monkeypatch.setattr(kcpb, "datetime", _FrozenDateTime)


def _make_market(
    mid: int,
    name: str,
    *,
    category: str = "entertainment",
    group_id: str | None = None,
    event_title: str | None = None,
    prob: float = 0.42,
    volume: float = 1500.0,
    res_days: int = 90,
    now: datetime,
) -> dict[str, Any]:
    return {
        "id": mid,
        "source": "kalshi" if mid % 2 == 0 else "polymarket",
        "external_id": f"EXT-{mid}",
        "group_id": group_id or f"grp-{mid}",
        "event_title": event_title or name,
        "name": name,
        "status": "open",
        "category": category,
        "llm_sport_category": category,
        "volume_24h": volume,
        "resolution_date": (now + timedelta(days=res_days)).isoformat(),
        "created_at": (now - timedelta(days=2)).isoformat(),
        "market_type": "binary",
        "outcomes": [
            {"id": mid * 10 + 1, "name": "Yes", "current_probability": prob, "probability_change_24h": 0.04},
            {"id": mid * 10 + 2, "name": "No", "current_probability": 1.0 - prob, "probability_change_24h": -0.04},
        ],
    }


def test_question_kind_clustering_proposes_four_owner_kinds_across_events() -> None:
    from app.utils.container_proposer import propose_top_containers

    now = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)
    markets = [
        # 1. release_delays (7 distinct events across 3 disjoint sections)
        _make_market(101, "Will GTA 6 be delayed past 2026?", category="tech", prob=0.35, res_days=10, now=now),
        _make_market(102, "Will Avengers: Doomsday be delayed?", category="entertainment", prob=0.32, res_days=15, now=now),
        _make_market(103, "Will the next iPhone release be delayed?", category="tech", prob=0.08, res_days=90, now=now),
        _make_market(104, "Will Dune: Part Three be postponed?", category="entertainment", prob=0.11, res_days=90, now=now),
        _make_market(105, "Will Hollow Knight Silksong be pushed back?", category="tech", prob=0.45, res_days=90, now=now),
        _make_market(106, "Will The Batman Part II be delayed?", category="entertainment", prob=0.06, res_days=90, now=now),
        _make_market(107, "Will Half-Life 3 release be delayed?", category="tech", prob=0.55, res_days=90, now=now),
        # 2. casting (7 distinct events)
        _make_market(201, "Who will be cast as the next James Bond?", category="entertainment", prob=0.28, res_days=10, now=now),
        _make_market(202, "Will Florence Pugh be cast in the new Batman film?", category="entertainment", prob=0.31, res_days=15, now=now),
        _make_market(203, "Oscars 2027: Best Casting Winner", category="entertainment", prob=0.40, res_days=90, now=now),
        _make_market(204, "Who will be cast to play Snape in the HBO series?", category="entertainment", prob=0.13, res_days=90, now=now),
        _make_market(205, "Next James Bond film: Actress cast as Bond lead", category="entertainment", prob=0.09, res_days=90, now=now),
        _make_market(206, "Will Jenna Ortega be cast in Beetlejuice 3?", category="entertainment", prob=0.07, res_days=90, now=now),
        _make_market(207, "Who will be cast as Wolverine in the MCU?", category="entertainment", prob=0.48, res_days=90, now=now),
        # 3. stat_leaders (7 distinct events)
        _make_market(301, "NBA Points Leader 2026-27", category="sports", prob=0.38, res_days=10, now=now),
        _make_market(302, "NFL Passing Yards Leader 2026", category="sports", prob=0.32, res_days=15, now=now),
        _make_market(303, "NFL Rushing Touchdowns Leader 2026", category="sports", prob=0.07, res_days=90, now=now),
        _make_market(304, "UEFA Champions League: Most Goals 2026-27", category="sports", prob=0.13, res_days=90, now=now),
        _make_market(305, "NHL Goals Leader 2026-27", category="sports", prob=0.41, res_days=90, now=now),
        _make_market(306, "MLB Home Runs Leader 2026", category="sports", prob=0.09, res_days=90, now=now),
        _make_market(307, "NBA Assists Leader 2026-27", category="sports", prob=0.51, res_days=90, now=now),
        # 4. league_champions (7 distinct events)
        _make_market(401, "NBA: 2027 Champion", category="sports", prob=0.27, res_days=10, now=now),
        _make_market(402, "EPL: 2027 Champion", category="sports", prob=0.44, res_days=15, now=now),
        _make_market(403, "2027 Super Bowl Champion", category="sports", prob=0.11, res_days=90, now=now),
        _make_market(404, "2027 Stanley Cup Champion", category="sports", prob=0.09, res_days=90, now=now),
        _make_market(405, "UEFA Champions League: 2027 Champion", category="sports", prob=0.35, res_days=90, now=now),
        _make_market(406, "2027 World Series Champion", category="sports", prob=0.07, res_days=90, now=now),
        _make_market(407, "2027 MLS Cup Champion", category="sports", prob=0.52, res_days=90, now=now),
    ]

    res = propose_top_containers(markets, now=now, max_proposals=22, min_markets=5)
    slugs = {p["slug"] for p in res["pages"]}
    assert {"release-delays", "casting-outlook", "stat-leaders", "league-champions"} <= slugs


def test_question_kind_requires_multiple_distinct_events() -> None:
    from app.utils.container_proposer import discover_candidate_families

    now = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)
    # 5 markets all sharing the same group_id (single event) -> not a cross-event question_kind
    single_event = [
        _make_market(500 + i, f"Will GTA 6 be delayed past month {i}?", group_id="poly:single-event", prob=0.2 + 0.1 * i, now=now)
        for i in range(5)
    ]
    families, _ = discover_candidate_families(single_event, now=now, min_markets=5)
    qk = [f for f in families if f.kind == "question_kind"]
    assert qk == []


@pytest.mark.asyncio
async def test_kept_kinds_go_live_and_refill_nightly_via_redis_and_route(monkeypatch) -> None:
    from app.routes.containers import get_live_kept_collections
    from app.tasks.container_proposer import (
        CONTAINER_LIVE_COLLECTIONS_REDIS_KEY,
        CONTAINER_PREVIEWS_REDIS_KEY,
        run_nightly_container_proposer,
    )
    from fastapi import Response

    class _FakeRedis:
        def __init__(self) -> None:
            self.store: dict[str, str] = {}

        def get(self, key: str) -> str | None:
            return self.store.get(key)

        def set(self, key: str, val: str, ex: int | None = None) -> None:
            self.store[key] = val

    fake_redis = _FakeRedis()
    now_night1 = datetime(2024, 6, 10, 8, 0, tzinfo=timezone.utc)
    night1_markets = [
        _make_market(101, "Will GTA 6 be delayed past 2026?", category="tech", prob=0.35, res_days=10, now=now_night1),
        _make_market(102, "Will Avengers: Doomsday be delayed?", category="entertainment", prob=0.32, res_days=15, now=now_night1),
        _make_market(103, "Will the next iPhone release be delayed?", category="tech", prob=0.08, res_days=90, now=now_night1),
        _make_market(104, "Will Dune: Part Three be postponed?", category="entertainment", prob=0.11, res_days=90, now=now_night1),
        _make_market(105, "Will Hollow Knight Silksong be pushed back?", category="tech", prob=0.45, res_days=90, now=now_night1),
        _make_market(106, "Will The Batman Part II be delayed?", category="entertainment", prob=0.06, res_days=90, now=now_night1),
        _make_market(107, "Will Half-Life 3 release be delayed?", category="tech", prob=0.55, res_days=90, now=now_night1),
    ]

    res1 = await run_nightly_container_proposer(
        markets=night1_markets,
        covered_ids=set(),
        covered_public_set_names=(),
        answered_keys={"release-delays"},
        kept_keys={"release-delays"},
        now=now_night1,
        redis_client=fake_redis,
    )
    assert res1["live_collections_count"] == 1
    live1 = json.loads(fake_redis.store[CONTAINER_LIVE_COLLECTIONS_REDIS_KEY])
    assert live1["status"] == "live"
    assert live1["collections"][0]["slug"] == "release-delays"
    assert live1["collections"][0]["state"] == "live"
    assert 108 not in live1["collections"][0]["covered_market_ids"]
    # Kept kind is excluded from pending previews
    previews1 = json.loads(fake_redis.store[CONTAINER_PREVIEWS_REDIS_KEY])
    assert all(p["slug"] != "release-delays" for p in previews1["pages"])

    # Night 2: a new release-delay market arrives -> nightly run refills the live collection
    now_night2 = datetime(2024, 6, 11, 8, 0, tzinfo=timezone.utc)
    night2_markets = night1_markets + [
        _make_market(108, "Will Elder Scrolls 6 be delayed past 2028?", category="tech", prob=0.61, now=now_night2),
    ]
    res2 = await run_nightly_container_proposer(
        markets=night2_markets,
        covered_ids=set(),
        covered_public_set_names=(),
        answered_keys={"release-delays"},
        kept_keys={"release-delays"},
        now=now_night2,
        redis_client=fake_redis,
    )
    assert res2["live_collections_count"] == 1
    live2 = json.loads(fake_redis.store[CONTAINER_LIVE_COLLECTIONS_REDIS_KEY])
    assert 108 in live2["collections"][0]["covered_market_ids"]
    assert live2["collections"][0]["refilled_at"] == now_night2.isoformat()

    # Live route serves the refilled collection when within 26h of refilled_at
    import app.routes.containers as containers_route
    import app.tasks.redis_state as redis_state

    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(
        containers_route,
        "_live_sets_utc_now",
        lambda: datetime(2024, 6, 11, 10, 0, tzinfo=timezone.utc),
    )
    resp = Response()
    route_payload = await get_live_kept_collections(resp)
    assert route_payload["status"] == "live"
    assert route_payload["count"] == 1
    assert route_payload["collections"][0]["slug"] == "release-delays"
    assert 108 in route_payload["collections"][0]["covered_market_ids"]


@pytest.mark.asyncio
async def test_failed_kept_read_and_empty_snapshot_preserve_live_redis_payload() -> None:
    """Blocking 1 guard: a failed kept-proposals read or absent market snapshot never wipes live sets."""
    from app.tasks.container_proposer import (
        CONTAINER_LIVE_COLLECTIONS_REDIS_KEY,
        run_nightly_container_proposer,
    )

    now = datetime(2024, 6, 10, 8, 0, tzinfo=timezone.utc)

    class _LocalFakeRedis:
        def __init__(self) -> None:
            self.store: dict[str, str] = {}

        def get(self, key: str) -> str | None:
            return self.store.get(key)

        def set(self, key: str, val: str, ex: int | None = None) -> None:
            self.store[key] = val

    fake_redis = _LocalFakeRedis()
    sentinel_payload = json.dumps({
        "kit_page_version": 1,
        "status": "live",
        "refilled_at": now.isoformat(),
        "count": 1,
        "collections": [{"slug": "release-delays"}],
    })
    fake_redis.set(CONTAINER_LIVE_COLLECTIONS_REDIS_KEY, sentinel_payload)

    class _FailingKeptSession:
        async def execute(self, *_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("transient DB read failure")

        async def rollback(self) -> None:
            return None

    markets = [
        _make_market(201, "Will GTA 6 be delayed past 2026?", category="tech", prob=0.55, now=now),
        _make_market(202, "Will Half-Life 3 be delayed past 2027?", category="tech", prob=0.45, now=now),
        _make_market(203, "Will Starfield DLC be delayed past 2025?", category="tech", prob=0.35, now=now),
    ]
    await run_nightly_container_proposer(
        session=_FailingKeptSession(),
        markets=markets,
        covered_ids=set(),
        covered_public_set_names=(),
        answered_keys=set(),
        kept_keys=None,
        now=now,
        redis_client=fake_redis,
    )
    assert fake_redis.store[CONTAINER_LIVE_COLLECTIONS_REDIS_KEY] == sentinel_payload

    res_empty_snap = await run_nightly_container_proposer(
        markets=[],
        covered_ids=set(),
        covered_public_set_names=(),
        answered_keys=set(),
        kept_keys={"release-delays"},
        now=now,
        redis_client=fake_redis,
    )
    assert res_empty_snap["live_collections_count"] == 0
    assert fake_redis.store[CONTAINER_LIVE_COLLECTIONS_REDIS_KEY] == sentinel_payload


@pytest.mark.asyncio
async def test_live_sets_route_returns_503_unavailable_without_public_cache_on_redis_error(
    monkeypatch: Any,
) -> None:
    """Blocking 2 guard: Redis errors return 503 unavailable with Cache-Control: no-store."""
    from fastapi import Response
    from fastapi.responses import JSONResponse

    from app.routes.containers import get_live_kept_collections
    import app.tasks.redis_state as redis_state

    class _BrokenRedis:
        def get(self, _key: str) -> str:
            raise ConnectionError("redis down")

    monkeypatch.setattr(redis_state, "get_redis_client", lambda: _BrokenRedis())
    resp = Response()
    out = await get_live_kept_collections(resp)
    assert isinstance(out, JSONResponse)
    assert out.status_code == 503
    assert out.headers.get("Cache-Control") == "no-store"
    body = json.loads(out.body.decode("utf-8"))
    assert body["status"] == "unavailable"
    assert body["collections"] == []


def test_unpriced_market_is_skipped_in_live_kept_collections() -> None:
    """Ask 1: an unpriced member never enters live kept collections or renders 0%."""
    from app.utils.container_proposer import build_live_kept_collections

    now = datetime(2024, 6, 10, 8, 0, tzinfo=timezone.utc)
    markets = [
        _make_market(301, "Will GTA 6 be delayed past 2026?", category="tech", prob=0.35, res_days=10, now=now),
        _make_market(302, "Will Avengers: Doomsday be delayed?", category="entertainment", prob=0.32, res_days=15, now=now),
        _make_market(303, "Will the next iPhone release be delayed?", category="tech", prob=0.08, res_days=90, now=now),
        _make_market(304, "Will Dune: Part Three be postponed?", category="entertainment", prob=0.11, res_days=90, now=now),
        _make_market(305, "Will Hollow Knight Silksong be pushed back?", category="tech", prob=0.45, res_days=90, now=now),
        _make_market(306, "Will Half-Life 3 release be delayed?", category="tech", prob=0.55, res_days=90, now=now),
        {
            **_make_market(307, "Will Fable be delayed past 2026?", category="tech", prob=0.50, res_days=90, now=now),
            "outcomes": [{"id": 3071, "name": "Yes", "current_probability": None}],
        },
        {
            **_make_market(308, "Will Metroid Prime 4 be delayed past 2026?", category="tech", prob=0.50, res_days=90, now=now),
            "outcomes": [],
        },
    ]
    live = build_live_kept_collections(markets, kept_keys={"release-delays"}, now=now)
    assert live["status"] == "live"
    col = live["collections"][0]
    assert set(col["covered_market_ids"]) == {301, 302, 303, 304, 305, 306}
    assert 307 not in col["covered_market_ids"]
    assert 308 not in col["covered_market_ids"]
    serialized = json.dumps(col)
    assert '"display": "0%"' not in serialized


@pytest.mark.asyncio
async def test_live_sets_route_distinguishes_none_missing_empty_and_stale(monkeypatch: Any) -> None:
    """Ask 2 & Ask 3: None client -> 503 unavailable, missing key -> not_available, empty -> empty, >26h -> stale."""
    from fastapi import Response
    from fastapi.responses import JSONResponse

    import app.routes.containers as containers_route
    from app.routes.containers import get_live_kept_collections
    from app.utils.container_cache_keys import CONTAINER_LIVE_COLLECTIONS_REDIS_KEY
    import app.tasks.redis_state as redis_state

    # 1. None Redis client -> 503 unavailable with no-store
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: None)
    out_none = await get_live_kept_collections(Response())
    assert isinstance(out_none, JSONResponse)
    assert out_none.status_code == 503
    assert out_none.headers.get("Cache-Control") == "no-store"
    assert json.loads(out_none.body.decode("utf-8"))["status"] == "unavailable"

    # 2. Missing key -> 200 not_available with no-store
    class _StoreRedis:
        def __init__(self, initial: dict[str, str] | None = None) -> None:
            self.store = dict(initial or {})

        def get(self, key: str) -> str | None:
            return self.store.get(key)

    monkeypatch.setattr(redis_state, "get_redis_client", lambda: _StoreRedis())
    out_missing = await get_live_kept_collections(Response())
    assert isinstance(out_missing, JSONResponse)
    assert out_missing.headers.get("Cache-Control") == "no-store"
    assert json.loads(out_missing.body.decode("utf-8"))["status"] == "not_available"

    # 3. Fresh refill that found nothing -> 200 empty with public cache
    refilled_at = "2024-06-11T08:00:00+00:00"
    empty_payload = {
        "kit_page_version": 1,
        "status": "empty",
        "refilled_at": refilled_at,
        "count": 0,
        "collections": [],
    }
    monkeypatch.setattr(
        redis_state,
        "get_redis_client",
        lambda: _StoreRedis({CONTAINER_LIVE_COLLECTIONS_REDIS_KEY: json.dumps(empty_payload)}),
    )
    monkeypatch.setattr(
        containers_route,
        "_live_sets_utc_now",
        lambda: datetime(2024, 6, 11, 12, 0, tzinfo=timezone.utc),
    )
    resp_empty = Response()
    out_empty = await get_live_kept_collections(resp_empty)
    assert isinstance(out_empty, dict)
    assert out_empty["status"] == "empty"
    assert resp_empty.headers.get("Cache-Control", "").startswith("public")

    # 4. Payload older than 26 hours -> stops saying live (returns stale, no-store)
    old_live_payload = {
        "kit_page_version": 1,
        "status": "live",
        "refilled_at": refilled_at,
        "count": 1,
        "collections": [{"slug": "release-delays"}],
    }
    monkeypatch.setattr(
        redis_state,
        "get_redis_client",
        lambda: _StoreRedis({CONTAINER_LIVE_COLLECTIONS_REDIS_KEY: json.dumps(old_live_payload)}),
    )
    monkeypatch.setattr(
        containers_route,
        "_live_sets_utc_now",
        lambda: datetime(2024, 6, 12, 11, 0, tzinfo=timezone.utc),
    )
    out_stale = await get_live_kept_collections(Response())
    assert isinstance(out_stale, JSONResponse)
    assert out_stale.headers.get("Cache-Control") == "no-store"
    body_stale = json.loads(out_stale.body.decode("utf-8"))
    assert body_stale["status"] == "stale"
    assert body_stale["collections"] == []


def test_question_kind_tightened_against_reviewer_misclassifications() -> None:
    """Ask 4 + Rounds 1–4: match winner/delay intent across every Reviewer 1 title."""
    from app.utils.container_proposer import classify_question_kind

    cases: list[tuple[str, str | None, str | None]] = [
        # Round 1 (10 titles)
        ("Who will perform at the Super Bowl halftime show?", None, None),
        ("Will the United States qualify for the 2030 World Cup?", None, None),
        ("Will Arsenal finish in the Premier League top four?", None, None),
        ("How many people will watch the Super Bowl?", None, None),
        ("Will a Super Bowl ad feature an AI company?", None, None),
        ("Premier League top goalscorer 2026-27", None, "stat_leaders"),
        ("Will the Fed delay its next rate cut?", None, None),
        ("Will the Senate delay the confirmation hearing?", None, None),
        ("Who will host the Oscars?", None, None),
        ("Will the Oscars broadcast top 20 million viewers?", None, None),
        # Round 2 (12 titles)
        ("Will Taylor Swift attend the Super Bowl?", None, None),
        ("Will Messi play in the 2026 World Cup?", None, None),
        ("Will it snow during the Super Bowl?", None, None),
        ("What color Gatorade will be poured on the Super Bowl winning coach?", None, None),
        ("Will the 2026 World Cup final be played at MetLife Stadium?", None, None),
        ("Champions League: will Arsenal reach the final?", None, None),
        ("Will the Oscars ceremony run longer than 3.5 hours?", None, None),
        ("Will the Grammys be held on " + "Feb" + "ruary 1?", None, None),
        ("Will the host nation win the 2026 World Cup?", None, "league_champions"),
        ("Will Bill Gates' memoir release be delayed?", None, "release_delays"),
        ("Who will win the NBA Finals?", None, "league_champions"),
        ("Will Oppenheimer win Best Picture at the Oscars?", None, "award_winners"),
        # Round 3 (9:47 PM — 29 titles)
        ("Will the Diddy trial be delayed?", None, None),
        ("Will the Supreme Court decision be delayed?", None, None),
        ("Will the FTX bankruptcy hearing be postponed?", None, None),
        ("Will the spending bill be delayed?", None, None),
        ("Will the government shutdown deadline be pushed back?", None, None),
        ("Who will win the Super Bowl coin toss?", None, None),
        ("Who will win the 2026 World Cup Golden Ball?", None, None),
        ("Who will win the Stanley Cup Conn Smythe Trophy?", None, None),
        ("Who will win the World Cup Group B?", None, None),
        ("Will Travis Kelce propose if the Chiefs win the Super Bowl?", None, None),
        ("Will the Super Bowl champions visit the White House?", None, None),
        ("Will Ohio State win the College Football Playoff national championship?", None, "league_champions"),
        ("Who will present Best Picture at the Oscars?", None, None),
        ("Will Ariana Grande perform at the Oscars before Best Picture?", None, None),
        ("Will the Oscar winner for Best Actor speak for over 2 minutes?", None, None),
        ("Emmys: Outstanding Drama Series Winner", None, "award_winners"),
        ("Tony Awards 2026: Best Musical Winner", None, "award_winners"),
        ("Tony Awards 2026: Best Play Winner", None, "award_winners"),
        ("Who will win Best New Artist at the Grammys?", None, "award_winners"),
        ("Grammy Winner: Best New Artist", None, "award_winners"),
        ("Oscars 2026: Best Picture Winner", None, "award_winners"),
        ("NHL: 2026 Champion", None, "league_champions"),
        ("Who will win the World Series?", None, "league_champions"),
        ("Who will win the Champions League?", None, "league_champions"),
        ("Who will win the WNBA championship?", None, "league_champions"),
        ("Will the new phone launch be delayed?", None, "release_delays"),
        ("Will the album release be postponed?", None, "release_delays"),
        ("Will the new game be delayed?", None, "release_delays"),
        ("Will 'The Brutalist' win Best Picture at the 2026 Oscars?", None, "award_winners"),
        # Round 4 (10:06 PM — 13 challenged + positive/negative controls)
        ("Will the Lakers game be postponed?", "basketball", None),
        ("Will the NFL season be delayed?", "football", None),
        ("Will the Super Bowl halftime show be delayed?", "football", None),
        ("Will the Eagles-Cowboys game be delayed by lightning?", "football", None),
        ("Will Starship Flight 11 be delayed?", "tech", "release_delays"),
        ("Super Bowl Champion 2026", "sports", "league_champions"),
        ("Will the Chiefs win the NFL championship?", "football", "league_champions"),
        ("Will the Celtics win the NBA title?", "basketball", "league_champions"),
        ("Which team will win the 2026 Stanley Cup Final?", "hockey", "league_champions"),
        ("Who will win the Champions League final?", "soccer", "league_champions"),
        ("Will Kendrick Lamar win Record of the Year at the 2026 Grammys?", "music", "award_winners"),
        ("Golden Globes: Best Motion Picture - Drama winner", "movies", "award_winners"),
        ("2026 NBA Champion", "basketball", "league_champions"),
        ("Will the Super Bowl go to overtime?", "football", None),
    ]
    for title, category, expected_kind in cases:
        payload: dict[str, Any] = {"name": title}
        if category is not None:
            payload["category"] = category
        spec = classify_question_kind(payload)
        got = spec.kind if spec is not None else None
        assert got == expected_kind, f"{title!r} ({category}): expected {expected_kind!r}, got {got!r}"


@pytest.mark.asyncio
async def test_now23_step2_six_kinds_math_sentences_engagements_and_50_cap() -> None:
    """NOW 2.3 step 2: 6 owner kinds (with AI math plain sentences & engagements), kinds first, cap 50."""
    from inspect import signature
    from app.tasks.container_proposer import (
        propose_uncovered_containers,
        run_nightly_container_proposer,
    )
    from app.utils.container_proposer import (
        QUESTION_KIND_SPECS,
        build_live_kept_collections,
        build_math_problem_sentence,
        classify_question_kind,
        propose_top_containers,
    )

    assert [s.kind for s in QUESTION_KIND_SPECS[:6]] == [
        "release_delays",
        "casting",
        "stat_leaders",
        "league_champions",
        "ai_open_math",
        "engagements",
    ]
    assert signature(run_nightly_container_proposer).parameters["max_proposals"].default == 50
    assert signature(propose_uncovered_containers).parameters["max_proposals"].default == 50

    now = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)
    markets = [
        # ai_open_math (7 distinct events across 3 disjoint sections)
        _make_market(501, "Will an AI prove the Riemann hypothesis?", category="tech", prob=0.35, res_days=10, now=now),
        _make_market(502, "Will an AI solve P vs NP?", category="tech", prob=0.32, res_days=15, now=now),
        _make_market(503, "Will an AI solve the Navier-Stokes Millennium Prize problem?", category="tech", prob=0.08, res_days=90, now=now),
        _make_market(504, "Will an AI resolve the Collatz conjecture?", category="tech", prob=0.11, res_days=90, now=now),
        _make_market(505, "Will an AI prove Goldbach's conjecture?", category="tech", prob=0.45, res_days=90, now=now),
        _make_market(506, "Will an AI solve an open Erdos problem?", category="tech", prob=0.06, res_days=90, now=now),
        _make_market(507, "Will an AI prove the twin prime conjecture?", category="tech", prob=0.55, res_days=90, now=now),
        _make_market(508, "Will an AI solve the Hodge conjecture?", category="tech", prob=0.22, res_days=5, now=now),
        _make_market(509, "Will an AI solve the Yang-Mills mass gap?", category="tech", prob=0.72, res_days=90, now=now),
        # engagements (9 distinct events across 3 disjoint sections)
        _make_market(601, "Will Taylor Swift get engaged?", category="entertainment", prob=0.35, res_days=10, now=now),
        _make_market(602, "Will Zendaya and Tom Holland get engaged?", category="entertainment", prob=0.32, res_days=15, now=now),
        _make_market(603, "Will Dua Lipa get engaged?", category="entertainment", prob=0.08, res_days=90, now=now),
        _make_market(604, "Will Kylie Jenner get engaged?", category="entertainment", prob=0.11, res_days=90, now=now),
        _make_market(605, "Will Selena Gomez announce their engagement?", category="entertainment", prob=0.45, res_days=90, now=now),
        _make_market(606, "Will Sabrina Carpenter get engaged?", category="entertainment", prob=0.06, res_days=90, now=now),
        _make_market(607, "Will Travis Kelce and Taylor Swift get engaged?", category="entertainment", prob=0.55, res_days=90, now=now),
        _make_market(608, "Will Billie Eilish get engaged?", category="entertainment", prob=0.24, res_days=5, now=now),
        _make_market(609, "Will Olivia Rodrigo get engaged?", category="entertainment", prob=0.71, res_days=90, now=now),
        _make_market(610, "Will Emma Watson get engaged?", category="entertainment", prob=0.41, res_days=4, now=now),
        # High-interest topic_stem cluster (3 distinct sections) that must still rank AFTER question_kind proposals
        {**_make_market(701, "Nvidia ship chip Before Jun 18 2024", category="tech", event_title="Nvidia", prob=0.35, volume=90000.0, res_days=8, now=now), "external_id": "NVDA701-1"},
        {**_make_market(702, "Nvidia ship chip Before Jul 02 2024", category="tech", event_title="Nvidia", prob=0.68, volume=90000.0, res_days=22, now=now), "external_id": "NVDA702-2"},
        {**_make_market(703, "Nvidia pass audit by Jun 28", category="tech", event_title="Nvidia", prob=0.72, volume=90000.0, res_days=18, now=now), "external_id": "NVDA703-3"},
        {**_make_market(704, "Nvidia launch hub by Jun 25", category="tech", event_title="Nvidia", prob=0.44, volume=90000.0, res_days=15, now=now), "external_id": "NVDA704-4"},
        {**_make_market(705, "Nvidia acquire lab in 2027", category="tech", event_title="Nvidia", prob=0.14, volume=90000.0, res_days=80, now=now), "external_id": "NVDA705-5"},
        {**_make_market(706, "Nvidia open Tokyo site in 2027", category="tech", event_title="Nvidia", prob=0.08, volume=90000.0, res_days=120, now=now), "external_id": "NVDA706-6"},
        {**_make_market(707, "Nvidia split stock in 2027", category="tech", event_title="Nvidia", prob=0.06, volume=90000.0, res_days=130, now=now), "external_id": "NVDA707-7"},
    ]

    assert classify_question_kind({"name": "Will voter engagement rise in November?"}) is None
    assert classify_question_kind({"name": "Will user engagement drop on app?"}) is None
    assert classify_question_kind({"name": "Will the US be engaged in a war with Iran before 2027?"}) is None
    assert classify_question_kind({"name": "Will Russia be engaged in direct combat with NATO?"}) is None
    assert classify_question_kind({"name": "Will China be engaged by the UN in talks?"}) is None
    assert classify_question_kind({"name": "Will the Fed propose marriage tax changes?"}) is None
    assert classify_question_kind({"name": "Will the Vatican get engaged with China on bishops?"}) is None
    assert classify_question_kind({"name": "Will Taylor Swift and Travis Kelce get engaged?", "category": "politics"}) is None
    assert classify_question_kind({"name": "Will Person A propose marriage to Person B?"}).kind == "engagements"
    assert classify_question_kind({"name": "Will Bill Belichick and Jordon Hudson get engaged?"}).kind == "engagements"
    assert classify_question_kind({"name": "Will Travis Kelce propose to Taylor Swift?"}).kind == "engagements"
    assert classify_question_kind({"name": "Will Selena Gomez announce her engagement?"}).kind == "engagements"
    assert classify_question_kind({"name": "Will Zendaya be engaged before 2026?"}).kind == "engagements"
    assert classify_question_kind({"name": "Will Taylor Swift be engaged by June 30?"}).kind == "engagements"
    # Ask 1 (rounds 1 & 2): ai_open_math requires AI as solver by shape and refuses negations
    assert classify_question_kind({"name": "Will the Riemann hypothesis be proven by 2030?"}) is None
    assert classify_question_kind({"name": "Will Terence Tao prove the twin prime conjecture?"}) is None
    assert classify_question_kind({"name": "Will a human prove Goldbach's conjecture without AI?"}) is None
    assert classify_question_kind({"name": "Will the Collatz conjecture be solved before 2030?"}) is None
    assert classify_question_kind({"name": "Will a human, not an AI, prove the Riemann hypothesis first?"}) is None
    assert classify_question_kind({"name": "Will humans rather than AI solve the Collatz conjecture?"}) is None
    assert classify_question_kind({"name": "Will the Collatz conjecture be solved by an AI before 2030?"}).kind == "ai_open_math"
    assert classify_question_kind({"name": "Will mathematicians use AI to solve Goldbach's conjecture?"}).kind == "ai_open_math"
    assert classify_question_kind({"name": "Will an AI-generated proof of Goldbach's conjecture be accepted?"}).kind == "ai_open_math"
    assert classify_question_kind({"name": "Will Company X go public via IPO?"}).kind == "ipo_and_launches"
    # Ask 2 (rounds 1 & 2): curated sentence only when title names exactly one problem, never from description alone
    erdos_note = build_math_problem_sentence(
        {
            "name": "Will AI solve an Erdos problem by 2026?",
            "description": "Unlike the twin prime conjecture, this problem stays combinatorial.",
        }
    )
    assert erdos_note is not None and erdos_note["source_name"] == "Erdos Problems"
    collatz_note = build_math_problem_sentence(
        {
            "name": "Will AI prove the Collatz conjecture by 2027?",
            "description": "Unlike the Riemann hypothesis, the iteration is elementary.",
        }
    )
    assert collatz_note is not None and collatz_note["source_name"] == "American Mathematical Society"
    millennium_note = build_math_problem_sentence(
        {
            "name": "Will AI solve a Millennium Prize problem by 2030?",
            "description": "For example, the Riemann hypothesis remains open.",
        }
    )
    assert millennium_note == {
        "sentence": "Asks whether AI can solve one of the seven Millennium Prize Problems selected in 2000.",
        "source_name": "Clay Mathematics Institute",
    }
    assert (
        build_math_problem_sentence(
            {"name": "Will AI prove the Riemann hypothesis or Goldbach's conjecture first?"}
        )
        is None
    )
    assert build_math_problem_sentence({"name": "Will an AI solve a math conjecture?"}) is None
    for ignored_desc in (
        "Tests automated proof discovery on an open number-theory conjecture.",
        "The abc conjecture links the prime factors of a, b and a+b.",
        "This market resolves to Yes if Polymarket's resolution committee confirms a published proof.",
        "Settled per Kalshi official rules at year end.",
        "Resolves YES if a proof is accepted by the Annals of Mathematics.",
        "The question will resolve Yes if a proof is published.",
        "If an AI proves the abc conjecture before 2027, the market resolves Yes.",
        "This will settle Yes once a proof is accepted.",
        "Pays out if an AI proves the abc conjecture before 2027.",
        "Counts only if a peer-reviewed proof appears by 2027.",
        "Trading closes when a proof is accepted.",
        "This contract expires on December 31, 2027.",
        "Trading in this market ends at noon ET on the last day.",
        "Should an AI publish a proof, the contract pays $1.",
        "Provided a proof is accepted, the market pays out.",
        "In the event of an accepted proof, the market closes early.",
    ):
        assert (
            build_math_problem_sentence(
                {"name": "Will an AI solve a math conjecture?", "description": ignored_desc, "source": "kalshi"}
            )
            is None
        ), ignored_desc

    res = propose_top_containers(markets, now=now, max_proposals=50, min_markets=5)
    slugs = [p["slug"] for p in res["pages"]]
    assert "ai-math-problems" in slugs, f"audit={res['ranked_audit']}"
    assert "celebrity-engagements" in slugs, f"audit={res['ranked_audit']}"
    # Kinds come first ahead of topic_stem Nvidia
    kind_indices = [slugs.index("ai-math-problems"), slugs.index("celebrity-engagements")]
    non_kind_indices = [i for i, p in enumerate(res["pages"]) if p["slug"] not in {"ai-math-problems", "celebrity-engagements"}]
    assert non_kind_indices and any("nvidia" in p["slug"] for p in res["pages"])
    assert max(kind_indices) < min(non_kind_indices)

    math_page = next(p for p in res["pages"] if p["slug"] == "ai-math-problems")
    assert "member_notes" in math_page
    assert "501" in math_page["member_notes"]
    assert math_page["member_notes"]["501"]["source_name"] == "Clay Mathematics Institute"
    assert "(Source:" not in math_page["member_notes"]["501"]["sentence"]
    items = [
        item
        for sec in math_page["sections"]
        for key in ("items", "rows", "cells")
        for item in (sec["body"].get(key) or [])
    ]
    assert items and all(item.get("note") and item.get("source_name") for item in items)

    live_math = build_live_kept_collections(markets, kept_keys={"ai-math-problems"}, now=now)
    assert live_math["status"] == "live"
    assert "member_notes" in live_math["collections"][0]

    # Answered slug is never repeated
    res_excl = propose_top_containers(markets, now=now, max_proposals=50, min_markets=5, excluded_slugs={"celebrity-engagements"})
    assert "celebrity-engagements" not in [p["slug"] for p in res_excl["pages"]]


@pytest.mark.asyncio
async def test_now23_snapshot_real_sql_anti_crowding_and_word_boundaries() -> None:
    """Real SQL test for load_open_markets_snapshot (#14353):
    - Top-volume rows excluded BEFORE per-kind LIMIT so Batch 1 never starves supplemental reads.
    - Each question_kind gets its own bounded query so broad or crowded kinds cannot crowd out others.
    - Word-bounded patterns ignore unrelated substring hits ('deploy', 'replace', 'forecast',
      'podcast', 'tipoff', 'leadership', 'propose a bill', generic 'winner').
    - Postgres compilation emits `~*` with `\\m...\\M` boundaries.
    """
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.tasks.container_proposer import (
        _QUESTION_KIND_SQL_PATTERNS,
        _name_word_regex_clause,
        load_open_markets_snapshot,
    )

    eng = create_engine("sqlite:///:memory:")

    @event.listens_for(eng, "connect")
    def _register_regexp(dbapi_conn: Any, _conn_record: Any) -> None:
        dbapi_conn.create_function(
            "REGEXP",
            2,
            lambda pat, val: bool(re.search(pat, val)) if val is not None else False,
        )

    FuturesMarket.__table__.create(eng)
    FuturesOutcome.__table__.create(eng)
    Session = sessionmaker(bind=eng, expire_on_commit=False)

    class _AsyncSqlAdapter:
        def __init__(self, sync_sess: Any) -> None:
            self._s = sync_sess

        async def execute(self, stmt: Any, *args: Any, **kwargs: Any) -> Any:
            return self._s.execute(stmt, *args, **kwargs)

        def get_bind(self) -> Any:
            return self._s.get_bind()

    now = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)

    with Session() as sync_sess:
        next_id = 10000

        def _add_row(title: str, volume: float, *, category: str = "entertainment") -> int:
            nonlocal next_id
            mid = next_id
            next_id += 1
            m = FuturesMarket(
                id=mid,
                source="kalshi",
                external_id=f"EXT-{mid}",
                name=title,
                category=category,
                llm_sport_category=category,
                status="open",
                settled_at=None,
                event_id=None,
                mutually_exclusive=True,
                volume_24h=volume,
                resolution_date=now + timedelta(days=90),
            )
            sync_sess.add(m)
            sync_sess.add(
                FuturesOutcome(
                    market_id=mid,
                    external_id=f"OUT-{mid}",
                    name="Yes",
                    current_probability=0.45,
                )
            )
            return mid

        # Batch 1 top 10 (`limit=10`): 10 NBA champion rows at highest volume (>= 9500)
        # MUST be excluded before the `league_champions` supplemental `LIMIT 10`.
        batch1_top_ids = {
            _add_row(f"Who will win NBA Finals Matchup {i}?", 9500.0 + i, category="sports")
            for i in range(10)
        }
        # Extra high-volume generic & broad "winner" rows above narrow kinds
        for i in range(25):
            _add_row(f"Acme Corp tariff policy {i}?", 8000.0 + i, category="politics")
        for i in range(40):
            _add_row(f"Regional contest {i} winner?", 5000.0 + i, category="politics")
        # Overflowing one single kind (`award_winners`) with > limit (`10`) rows
        # MUST NOT starve any other kind.
        overflow_award_ids = [
            _add_row(f"Oscars 2026: Best Picture nominee slate {i} winner?", 4000.0 + i)
            for i in range(15)
        ]

        # Word-boundary traps below top-volume cutoff (`volume=0.5`): NONE may enter snapshot
        trap_ids = {
            _add_row("Will RocketX deploy payload next month?", 0.5, category="tech"),
            _add_row("Will GridCo replace aging transformers?", 0.5, category="economics"),
            _add_row("Weather forecast heavy rain next week?", 0.5, category="weather"),
            _add_row("Live podcast studio marathon in 2026?", 0.5, category="entertainment"),
            _add_row("Opening night tipoff total over 215?", 0.5, category="sports"),
            _add_row("Senate party leadership vote in 2026?", 0.5, category="politics"),
            _add_row("Senators propose a bill on zoning?", 0.5, category="politics"),
            _add_row("Generic city mayor winner in 2026?", 0.5, category="politics"),
        }

        # Low-volume narrow-kind markets below Batch 1 cutoff AND below generic/winner rows
        # Plus 10 extra `league_champions` rows (volume 20..29) that only ALL fit in LIMIT 10
        # if Batch 1's 10 `NBA Finals` rows were excluded BEFORE LIMIT!
        extra_champ_ids = {
            _add_row(f"Who will win the EPL {i}?", 20.0 + i, category="sports")
            for i in range(10)
        }
        narrow_kind_ids = {
            "delay": _add_row("Will Nebula Part II be delayed?", 5.0, category="entertainment"),
            "postponement": _add_row("Will Orion III suffer a postponement?", 4.0, category="entertainment"),
            "casting": _add_row("Who will be cast as the villain in Horizon?", 6.0, category="entertainment"),
            "engagement": _add_row("Jordan Vale and Casey Brooks: Engaged in 2026?", 3.0, category="entertainment"),
            "math": _add_row("Will an AI lab announce a Riemann hypothesis solution in 2026?", 2.0, category="tech"),
            "ipo": _add_row("Will Acme Robotics IPO in 2026?", 1.0, category="tech"),
            "stat_leader": _add_row("NBA Points Leader 2026?", 7.0, category="sports"),
        }
        sync_sess.commit()

        loaded = await load_open_markets_snapshot(_AsyncSqlAdapter(sync_sess), limit=10)
        loaded_ids = {int(r["id"]) for r in loaded}

        assert batch1_top_ids <= loaded_ids
        assert extra_champ_ids <= loaded_ids
        for label, nid in narrow_kind_ids.items():
            assert nid in loaded_ids, f"narrow kind {label} starved out of snapshot"
        assert len(loaded_ids & trap_ids) == 0, loaded_ids & trap_ids
        # Top-10 highest-volume award_winners loaded (`reversed` highest volume)
        assert set(overflow_award_ids[-10:]) <= loaded_ids

    # Postgres dialect compiles to native `~*` with `\m...\M` word boundaries
    for kind, patterns in _QUESTION_KIND_SQL_PATTERNS:
        for pat in patterns:
            compiled = _name_word_regex_clause(FuturesMarket.name, pat, "postgresql").compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
            sql_str = str(compiled)
            assert "~*" in sql_str, (kind, sql_str)
            assert r"\m" in sql_str and r"\M" in sql_str, (kind, sql_str)


@pytest.mark.asyncio
async def test_now23_snapshot_supplements_low_volume_kinds_and_classifies_live_shapes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fix for #14353: live math/engagement shapes match, expired settled members don't
    poison question_kinds, and multi-outcome kinds build >=3 sections.
    """
    from app.utils import kit_container_page_builder as builder_mod
    from app.utils.container_proposer import (
        build_math_problem_sentence,
        classify_question_kind,
        discover_candidate_families,
        propose_top_containers,
    )
    from app.utils.kit_container_page_builder import audit_container_page_invariants
    from app.utils.kit_v1_spec import ALLOWED_KIT_IMAGE_HOSTS, validate_kit_v1_card

    now = datetime(2024, 6, 10, 12, 0, tzinfo=timezone.utc)

    # 2. Live colon/uncontracted celebrity engagement and AI-lab math shapes + negative controls
    assert classify_question_kind({"name": "Jordan Vale and Casey Brooks: Engaged in 2026?", "category": "entertainment"}).kind == "engagements"
    assert classify_question_kind({"name": "Noémie Laurent and Devon Sato engaged by end of 2026?", "category": "entertainment"}).kind == "engagements"
    assert classify_question_kind({"name": "StreamerNova: Engaged before 2027?", "category": "culture"}).kind == "engagements"
    assert classify_question_kind({"name": "Region A x Region B military engagement by 2027?", "category": "politics"}) is None
    assert classify_question_kind({"name": "Platform hours engaged in fiscal 2026", "category": "economics"}) is None

    for math_title in (
        "Next Millennium Prize Problem an AI lab announces solved?",
        "AI lab announces another Millennium Prize solution by...?",
        "How many Millennium solutions will AI labs announce in 2026?",
        "Anthropic announces a Millennium Prize solution by December 31, 2026?",
        "AI lab announces Hodge Conjecture solution in 2026?",
    ):
        spec = classify_question_kind({"name": math_title, "category": "tech"})
        assert spec is not None and spec.kind == "ai_open_math", math_title
        note = build_math_problem_sentence({"name": math_title})
        assert note is not None and note["source_name"] == "Clay Mathematics Institute", math_title

    for non_ai_title in (
        "OpenAI retracts Navier-Stokes solution in 2026?",
        "Will CMI declare the Riemann Hypothesis solved by December 31, 2026?",
        "Will Marcus Halden retract his Riemann hypothesis proof?",
    ):
        assert classify_question_kind({"name": non_ai_title, "category": "tech"}) is None, non_ai_title

    # 3. One expired/settled member in a question_kind never poisons the remaining >= 5 open markets
    mixed_delay_markets = [
        _make_market(9101, "Will Starlight Film be delayed?", category="entertainment", prob=0.002, res_days=-1, now=now),
        _make_market(9102, "Will Nebula Sequel be delayed?", category="entertainment", prob=0.34, res_days=12, now=now),
        _make_market(9103, "Will Horizon Game be delayed?", category="tech", prob=0.48, res_days=24, now=now),
        _make_market(9104, "Will Orion Console be delayed?", category="tech", prob=0.09, res_days=90, now=now),
        _make_market(9105, "Will Solstice Album be delayed?", category="music", prob=0.12, res_days=90, now=now),
        _make_market(9106, "Will Solstice Movie be delayed?", category="entertainment", prob=0.61, res_days=90, now=now),
        _make_market(9107, "Will Titan Patch be delayed?", category="tech", prob=0.22, res_days=90, now=now),
    ]
    fams, _ = discover_candidate_families(mixed_delay_markets, now=now, min_markets=5)
    delay_fams = [f for f in fams if f.kind == "question_kind" and f.key == "release_delays"]
    assert len(delay_fams) == 1
    assert 9101 not in delay_fams[0].member_ids
    res_delay = propose_top_containers(mixed_delay_markets, now=now, min_markets=5)
    assert any(p["slug"] == "release-delays" for p in res_delay["pages"]), res_delay["ranked_audit"]

    # 4. Multi-outcome-only award_winners with slugified art lookup + partial verified art (387: A)
    img_host = sorted(ALLOWED_KIT_IMAGE_HOSTS)[0]
    monkeypatch.setattr(
        builder_mod,
        "_verified_art_by_key",
        lambda: {
            "jordan-vale": {"url": f"https://{img_host}/verified/jordan-vale.png", "kind": "person"},
        },
    )

    def _multi_award(mid: int, title: str, outcomes: list[tuple[int, str, float]], *, res_days: int = 90) -> dict[str, Any]:
        return {
            "id": mid,
            "source": "kalshi" if mid % 2 == 0 else "polymarket",
            "external_id": f"AWD-{mid}",
            "group_id": f"awd-grp-{mid}",
            "event_title": title,
            "name": title,
            "status": "open",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "volume_24h": 400.0 + mid,
            "resolution_date": (now + timedelta(days=res_days)).isoformat(),
            "created_at": (now - timedelta(days=3)).isoformat(),
            "outcomes": [
                {"id": oid, "name": oname, "current_probability": prob, "probability_change_24h": 0.02}
                for oid, oname, prob in outcomes
            ],
        }

    awards_only = [
        _multi_award(9201, "Oscar Winner: Best Picture", [(92011, "Harbor Dawn", 0.52), (92012, "Paper Lantern", 0.31), (92013, "Red Cedar", 0.17)]),
        _multi_award(9202, "Oscars 2027: Best Picture Winner", [(92021, "Harbor Dawn", 0.55), (92022, "Paper Lantern", 0.28), (92023, "Red Cedar", 0.17)]),
        _multi_award(9203, "Oscar Winner: Best Actor", [(92031, "Jordan Vale", 0.61), (92032, "Devon Sato", 0.24), (92033, "Morgan Reed", 0.15)]),
        _multi_award(9204, "Golden Globe Winner: Best Director", [(92041, "Helena Cruz", 0.29), (92042, "Arthur Lin", 0.22), (92043, "Sora Takahashi", 0.19)], res_days=20),
        _multi_award(9205, "Grammy Winner: Best New Artist", [(92051, "Silver Choir", 0.41), (92052, "North Ave", 0.34), (92053, "Echo Fox", 0.25)], res_days=120),
        _multi_award(9206, "Grammy Winner: Album of the Year", [(92061, "Midnight Atlas", 0.72), (92062, "Signal Fire", 0.18), (92063, "Static", 0.10)], res_days=120),
    ]
    res_awards = propose_top_containers(awards_only, now=now, min_markets=5)
    assert any(p["slug"] == "award-winners" for p in res_awards["pages"]), res_awards["ranked_audit"]
    awards_page = next(p for p in res_awards["pages"] if p["slug"] == "award-winners")
    assert awards_page["section_count"] >= 3
    assert "casting_sheet" in awards_page["variants"]
    assert "shared_scale" in awards_page["variants"]
    assert audit_container_page_invariants(awards_page, markets_by_id={m["id"]: m for m in awards_only}) == []
    for sec in awards_page["sections"]:
        ok, errs = validate_kit_v1_card(sec)
        assert ok, errs


def test_now23_grows_ten_new_kinds_podium_bundling_and_question_template_miner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NOW 2.3 grows: 10 new explicit kinds, podium bundling invariants, and template mining."""
    from app.utils import kit_container_page_builder as builder_mod
    from app.utils.container_proposer import (
        build_live_kept_collections,
        classify_question_kind,
        propose_top_containers,
    )
    from app.utils.kit_container_page_builder import audit_container_page_invariants
    from app.utils.kit_v1_spec import validate_kit_v1_card
    from app.utils.question_template_miner import (
        extract_question_shape,
        filter_podium_bundling,
        mine_question_shapes,
        split_podium_contests,
    )

    now = datetime(2025, 4, 10, 12, 0, tzinfo=timezone.utc)

    # 1. All 10 new explicit kinds classify accurately (and combat Russia does not leak)
    positive_cases = [
        ("Will Starlight Nova release a new album before 2027?", "music", "album_releases"),
        ("Will Russia cut gas transit to Central Europe in 2026?", "politics", "what_russia_will_do"),
        ("Will Northbridge FC be relegated from Premier League?", "sports", "relegation"),
        ("Will Lunar Pulse headline Coachella 2027?", "entertainment", "festival_performers"),
        ("Will Meridian Corp get a credit rating downgrade?", "economics", "downgrades"),
        ("Will Harbor Airlines file for Chapter 11 bankruptcy?", "economics", "defaults_and_bankruptcies"),
        ("Will Morgan Reed announce a 2028 presidential run?", "politics", "presidential_run_announcements"),
        ("Who will be Time Person of the Year 2026?", "culture", "time_person_of_the_year"),
        ("Will CloudForge be acquired by Apex Holdings?", "tech", "acquisitions"),
        ("Alpine Ski Classic 1st Place", "sports", "podium_chances"),
        ("Alpine Ski Classic 2nd Place", "sports", "podium_chances"),
        ("Alpine Ski Classic 3rd Place", "sports", "podium_chances"),
    ]
    for title, cat, expected_kind in positive_cases:
        spec = classify_question_kind({"name": title, "category": cat})
        assert spec is not None and spec.kind == expected_kind, (title, spec)

    assert classify_question_kind({"name": "Will Russia launch military strikes this winter?", "category": "politics"}) is None

    # 2. Podium bundling: 1st/2nd/3rd stay together; standalone 2nd/3rd never stands alone
    contest_full = [
        _make_market(8101, "Nordic Sprint: 1st Place", category="sports", group_id="g-nordic-sprint", prob=0.55, res_days=90, now=now),
        _make_market(8102, "Nordic Sprint: 2nd Place", category="sports", group_id="g-nordic-sprint", prob=0.35, res_days=90, now=now),
        _make_market(8103, "Nordic Sprint: 3rd Place", category="sports", group_id="g-nordic-sprint", prob=0.25, res_days=90, now=now),
    ]
    standalone_2nd = [
        _make_market(8104, "Desert Marathon: 2nd Place", category="sports", group_id="g-desert-marathon", prob=0.40, res_days=30, now=now),
        _make_market(8105, "Harbor Regatta: 3rd Place", category="sports", group_id="g-harbor-regatta", prob=0.20, res_days=35, now=now),
    ]
    bundled, rejected = split_podium_contests(contest_full + standalone_2nd)
    assert [m["id"] for m in bundled] == [8101, 8102, 8103]
    assert {m["id"] for m in rejected} == {8104, 8105}
    assert [m["id"] for m in filter_podium_bundling(contest_full + standalone_2nd)] == [8101, 8102, 8103]

    # Across a multi-contest podium_chances proposal, 1st/2nd/3rd never get split across sections
    contest_two = [
        _make_market(8111, "River Cup: 1st Place", category="sports", group_id="g-river-cup", prob=0.61, res_days=14, now=now),
        _make_market(8112, "River Cup: 2nd Place", category="sports", group_id="g-river-cup", prob=0.39, res_days=14, now=now),
    ]
    contest_three = [
        _make_market(8121, "Valley Open: 1st Place", category="sports", group_id="g-valley-open", prob=0.48, res_days=60, now=now),
        _make_market(8122, "Valley Open: 2nd Place", category="sports", group_id="g-valley-open", prob=0.31, res_days=60, now=now),
    ]
    pod_res = propose_top_containers(contest_full + contest_two + contest_three + standalone_2nd, now=now, min_markets=5)
    pod_pages = [p for p in pod_res["pages"] if p.get("question_kind") == "podium_chances"]
    assert len(pod_pages) == 1, pod_res["ranked_audit"]
    pod_page = pod_pages[0]
    assert pod_page["section_count"] >= 3
    all_pod_by_id = {m["id"]: m for m in contest_full + contest_two + contest_three}
    for sec in pod_page["sections"]:
        assert audit_container_page_invariants(pod_page, markets_by_id=all_pod_by_id) == []
        ok, errs = validate_kit_v1_card(sec)
        assert ok, errs
    # Every standalone 2nd/3rd market is excluded and contest_full stays whole in one section
    sec_mid_sets = [
        {
            p.get("provenance", {}).get("market_id")
            for col in ("rows", "items", "series")
            for p in (sec.get("body") or {}).get(col, [])
            if isinstance(p, dict) and isinstance(p.get("provenance"), dict)
        }
        for sec in pod_page["sections"]
    ]
    all_page_mids = set().union(*sec_mid_sets)
    assert {8104, 8105}.isdisjoint(all_page_mids)
    assert any({8101, 8102, 8103} <= sm for sm in sec_mid_sets)

    # 3. General question-template miner finds repeated shapes with slots & rejects vacuous catch-alls
    assert extract_question_shape("Will BetaCloud pass a data privacy audit?") == (
        "Will ___ pass a data privacy audit?",
        "BetaCloud",
    )
    assert extract_question_shape("Who will be Mayor Example?") is None
    assert extract_question_shape("Who will win Trophy X?") is None

    templated_pool = [
        _make_market(8201 + idx, f"Will {entity} enact a grid battery mandate?", category="tech", prob=0.10 + 0.07 * idx, res_days=rd, now=now)
        for idx, (entity, rd) in enumerate(
            [
                ("Cascadia", 6),
                ("Redwood", 12),
                ("Sonora", 18),
                ("Highland", 35),
                ("Boreal", 60),
                ("Cimarron", 80),
                ("Alameda", 100),
                ("Paloma", 120),
                ("Solstice", 140),
                ("Ventura", 160),
                ("Sequoia", 180),
            ]
        )
    ]
    mined = mine_question_shapes(templated_pool, min_markets=5)
    assert len(mined) == 1
    assert mined[0]["shape"] == "Will ___ enact a grid battery mandate?"
    assert mined[0]["count"] == 11

    tpl_res = propose_top_containers(templated_pool, now=now, min_markets=5, max_proposals=50)
    tpl_pages = [p for p in tpl_res["pages"] if p.get("kind") == "question_template"]
    assert len(tpl_pages) == 1, tpl_res["ranked_audit"]
    assert tpl_pages[0]["question_shape"] == "Will ___ enact a grid battery mandate?"
    assert tpl_pages[0]["section_count"] >= 3

    # 4. build_live_kept_collections refills a kept question_template collection cleanly
    kept_key = f"roundup:machinery-{tpl_pages[0]['slug']}"
    refilled = build_live_kept_collections(
        templated_pool,
        kept_keys=[kept_key],
        now=now,
        min_markets=5,
    )
    assert refilled["count"] == 1
    assert refilled["collections"][0]["kind"] == "question_template"
    assert refilled["collections"][0]["question_shape"] == "Will ___ enact a grid battery mandate?"
    assert refilled["collections"][0]["slug"] == tpl_pages[0]["slug"]

    # 5. Rejected section inside _try_append always rolls back consumed market IDs so fallback sees the full contest
    def _reject_after_consuming_variant(slug, kicker, markets, used_ids, **kwargs):
        for mk in markets:
            if int(mk["id"]) in {8121, 8122}:
                used_ids.add(int(mk["id"]))
        return {
            "card_id": f"{slug}-bad-variant",
            "layout": "stack",
            "variant": "",
            "kicker": kicker,
            "common_headline": "Invalid Variant Card",
            "stat_caption": "cap",
            "body": {"items": []},
        }

    def _reject_colliding_heading(slug, kicker, markets, used_ids, **kwargs):
        for mk in markets:
            if int(mk["id"]) in {8121, 8122}:
                used_ids.add(int(mk["id"]))
        return {
            "card_id": f"{slug}-bad-heading",
            "layout": "casting",
            "variant": "casting_sheet",
            "kicker": kicker,
            "common_headline": "Contest Podium Finishers",
            "stat_caption": "cap",
            "body": {"rows": [{"provenance": {"market_id": 8121}}]},
        }

    with monkeypatch.context() as mp:
        mp.setattr(builder_mod, "_build_dated_tiles_section", _reject_after_consuming_variant)
        mp.setattr(builder_mod, "_build_casting_sheet_section", _reject_colliding_heading)
        rb_res = builder_mod.propose_container_page_for_family(
            "Contest Podium Finishers",
            contest_full + contest_two + contest_three,
            now=now,
            kicker="SPORTS",
            family_fingerprint="fp-podium-rollback",
        )
        assert rb_res["accepted"], rb_res
        rb_page = rb_res["page"]
        rb_sec_mids = [
            {
                p.get("provenance", {}).get("market_id")
                for col in ("rows", "items", "series")
                for p in (sec.get("body") or {}).get(col, [])
                if isinstance(p, dict) and isinstance(p.get("provenance"), dict)
            }
            for sec in rb_page["sections"]
        ]
        # Valley Open (8121, 8122) was consumed by the rejected builders yet survives whole in fallback.
        assert any({8121, 8122} <= sm for sm in rb_sec_mids), rb_sec_mids


@pytest.mark.asyncio
async def test_now23_grows_reviewer_asks_prefilter_counts_and_nine_membership_order_rules() -> None:
    """Pin all three Reviewer asks on #16256: post-filter counts, festival SQL prefilter, and rules 3a-3i."""
    import re
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.tasks.container_proposer import _QUESTION_KIND_SQL_PATTERNS, load_open_markets_snapshot
    from app.utils.container_proposer import (
        Family,
        classify_question_kind,
        discover_candidate_families,
        propose_top_containers,
        score_family_interest,
    )
    from app.utils.kit_container_page_builder import propose_container_page_for_family
    from app.utils.question_template_miner import (
        extract_question_shape,
        mine_question_shapes,
        split_podium_contests,
    )

    now = datetime(2025, 4, 10, 12, 0, tzinfo=timezone.utc)

    # Ask 1: Reviewer's exact 7-market "Who will finish ___?" case must drop standalone 2nd/3rd BEFORE counting slots/events
    ask1_markets = [
        _make_market(9301, "Who will finish 1st place in Alpine Race?", category="sports", group_id="grp-alpine", prob=0.45, res_days=20, now=now),
        _make_market(9302, "Who will finish 1st place in Alpine Race?", category="sports", group_id="grp-alpine", prob=0.44, res_days=20, now=now),
        _make_market(9303, "Who will finish 2nd place in Alpine Race?", category="sports", group_id="grp-alpine", prob=0.32, res_days=20, now=now),
        _make_market(9304, "Who will finish 2nd place in Alpine Race?", category="sports", group_id="grp-alpine", prob=0.31, res_days=20, now=now),
        _make_market(9305, "Who will finish top in City Marathon?", category="sports", group_id="grp-marathon", prob=0.50, res_days=30, now=now),
        _make_market(9306, "Who will finish 2nd place in Desert Race?", category="sports", group_id="grp-desert", prob=0.25, res_days=40, now=now),
        _make_market(9307, "Who will finish 3rd place in Harbor Race?", category="sports", group_id="grp-harbor", prob=0.20, res_days=50, now=now),
    ]
    assert mine_question_shapes(ask1_markets, min_markets=5, min_slots=4, min_events=3) == []

    # Ask 2: Every new explicit kind's classifier positives match its SQL prefilter pattern AND real-SQL loader
    sql_by_kind = dict(_QUESTION_KIND_SQL_PATTERNS)
    parity_cases = [
        ("album_releases", "Will Nova Echo release a new studio album before 2027?", "music"),
        ("what_russia_will_do", "Will Russia join a new Arctic shipping treaty?", "politics"),
        ("relegation", "Will Midlands FC be relegated?", "sports"),
        ("festival_performers", "Will Quill perform at Reading and Leeds 2027?", "entertainment"),
        ("festival_performers", "Will Arden play Reading & Leeds?", "entertainment"),
        ("festival_performers", "Will Bram headline Electric Daisy Carnival 2027?", "entertainment"),
        ("downgrades", "Will Pacific Rail get a credit rating downgrade?", "economics"),
        ("defaults_and_bankruptcies", "Will Solis Bank file for Chapter 11 bankruptcy?", "economics"),
        ("presidential_run_announcements", "Will Dana Brooks announce a 2028 presidential run?", "politics"),
        ("time_person_of_the_year", "Who will be Time Person of the Year 2026?", "culture"),
        ("acquisitions", "Will TerraGrid be acquired in 2026?", "tech"),
        ("acquisitions", "Apex Holdings acquires CloudForge in 2027?", "economics"),
        ("acquisitions", "Will Apex Holdings announce acquiring CloudForge?", "economics"),
        ("podium_chances", "Alpine Giant Slalom 2nd Place", "sports"),
    ]
    for expected_kind, title, cat in parity_cases:
        spec = classify_question_kind({"name": title, "category": cat})
        assert spec is not None and spec.kind == expected_kind, (title, spec)
        pats = sql_by_kind[expected_kind]
        assert all(
            re.search(p.replace(r"\m", r"\b").replace(r"\M", r"\b"), title, re.IGNORECASE)
            for p in pats
        ), (expected_kind, title, pats)

    # Real-SQL snapshot prefilter loads low-volume Reading & Leeds / EDC festival titles past high-volume filler
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _register_regexp_now23g(dbapi_conn: Any, _conn_record: Any) -> None:
        dbapi_conn.create_function(
            "REGEXP",
            2,
            lambda pat, val: bool(re.search(pat, val)) if val is not None else False,
        )

    FuturesMarket.__table__.create(engine)
    FuturesOutcome.__table__.create(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as sync_sess:
        for i in range(15):
            mid = 9400 + i
            sync_sess.add(
                FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=f"FIL-{mid}",
                    name=f"Generic high volume tariff policy {i}?",
                    category="politics",
                    llm_sport_category="politics",
                    status="open",
                    settled_at=None,
                    event_id=None,
                    mutually_exclusive=True,
                    volume_24h=9000.0 + i,
                    resolution_date=now + timedelta(days=60),
                )
            )
            sync_sess.add(FuturesOutcome(market_id=mid, external_id=f"O-{mid}", name="Yes", current_probability=0.5))
        fest_ids = set()
        for idx, (_ek, ft, fcat) in enumerate(parity_cases):
            fmid = 9500 + idx
            fest_ids.add(fmid)
            sync_sess.add(
                FuturesMarket(
                    id=fmid,
                    source="kalshi",
                    external_id=f"PAR-{fmid}",
                    name=ft,
                    category=fcat,
                    llm_sport_category=fcat,
                    status="open",
                    settled_at=None,
                    event_id=None,
                    mutually_exclusive=True,
                    volume_24h=1.0 + idx * 0.1,
                    resolution_date=now + timedelta(days=60),
                )
            )
            sync_sess.add(FuturesOutcome(market_id=fmid, external_id=f"O-{fmid}", name="Yes", current_probability=0.4))
        sync_sess.commit()

        class _AsyncWrap:
            def __init__(self, s):
                self._s = s

            def get_bind(self):
                return self._s.get_bind()

            async def execute(self, stmt, *args, **kwargs):
                return self._s.execute(stmt, *args, **kwargs)

        snap = await load_open_markets_snapshot(_AsyncWrap(sync_sess), limit=3)
        assert fest_ids <= {int(m["id"]) for m in snap}

    # Ask 3a: slot minimum rejects 5 markets across 3 events when only 3 distinct slots exist
    few_slots = [
        _make_market(9601, "Will AlphaCorp build a foundry?", category="tech", group_id="ev-1", prob=0.40, res_days=20, now=now),
        _make_market(9602, "Will AlphaCorp build a foundry?", category="tech", group_id="ev-2", prob=0.42, res_days=21, now=now),
        _make_market(9603, "Will BetaCorp build a foundry?", category="tech", group_id="ev-3", prob=0.35, res_days=22, now=now),
        _make_market(9604, "Will GammaCorp build a foundry?", category="tech", group_id="ev-1", prob=0.50, res_days=23, now=now),
        _make_market(9605, "Will GammaCorp build a foundry?", category="tech", group_id="ev-3", prob=0.51, res_days=24, now=now),
    ]
    assert mine_question_shapes(few_slots, min_markets=5, min_slots=4, min_events=3) == []

    # Ask 3b: event minimum rejects 5 distinct slots across only 2 events
    few_events = [
        _make_market(9611 + i, f"Will Firm{i} open a fab?", category="tech", group_id=f"ev-{i % 2}", prob=0.3 + 0.05 * i, res_days=20 + i, now=now)
        for i in range(5)
    ]
    assert mine_question_shapes(few_events, min_markets=5, min_slots=4, min_events=3) == []

    # Ask 3c: standalone 2nd/3rd market stays out of a template bucket while valid siblings form it
    tpl_with_standalone = [
        _make_market(9621, "Who will finish 1st place in Alpine Cup?", category="sports", group_id="ev-a", prob=0.50, res_days=20, now=now),
        _make_market(9622, "Who will finish 2nd place in Alpine Cup?", category="sports", group_id="ev-a", prob=0.35, res_days=20, now=now),
        _make_market(9623, "Who will finish first in Nordic Gala?", category="sports", group_id="ev-b", prob=0.45, res_days=30, now=now),
        _make_market(9624, "Who will finish ahead in Desert Dash?", category="sports", group_id="ev-c", prob=0.40, res_days=40, now=now),
        _make_market(9625, "Who will finish top in River Sprint?", category="sports", group_id="ev-d", prob=0.55, res_days=50, now=now),
        _make_market(9626, "Who will finish 2nd place in Lone Valley?", category="sports", group_id="ev-z", prob=0.22, res_days=60, now=now),
    ]
    mined_3c = mine_question_shapes(tpl_with_standalone, min_markets=5, min_slots=4, min_events=3)
    assert len(mined_3c) == 1
    assert 9626 not in mined_3c[0]["member_ids"]

    # Ask 3d: standalone 2nd/3rd stays out of a non-kind family and page builder
    non_kind_plus_standalone = [
        _make_market(9631, "Metro Transit build rail Before Jun 18 2025", category="politics", group_id="rg-1", prob=0.35, res_days=8, now=now),
        _make_market(9632, "Metro Transit build rail Before Jul 02 2025", category="politics", group_id="rg-2", prob=0.68, res_days=22, now=now),
        _make_market(9633, "Metro Transit pass audit by Jun 28", category="politics", group_id="rg-3", prob=0.72, res_days=18, now=now),
        _make_market(9634, "Metro Transit launch hub by Jun 25", category="politics", group_id="rg-4", prob=0.44, res_days=15, now=now),
        _make_market(9635, "Metro Transit acquire depot in 2027", category="politics", group_id="rg-5", prob=0.14, res_days=80, now=now),
        _make_market(9637, "Metro Transit open bridge in 2027", category="politics", group_id="rg-6", prob=0.08, res_days=120, now=now),
        _make_market(9638, "Metro Transit split bond in 2027", category="politics", group_id="rg-7", prob=0.06, res_days=130, now=now),
        _make_market(9630, "Metro Transit 2nd Place", category="politics", group_id="rg-99", prob=0.20, res_days=90, now=now),
    ]
    non_kind_res = propose_container_page_for_family("Metro Transit", non_kind_plus_standalone, now=now, kicker="POLITICS")
    assert non_kind_res["accepted"], non_kind_res
    non_kind_mids = {
        p.get("provenance", {}).get("market_id")
        for sec in non_kind_res["page"]["sections"]
        for col in ("rows", "items", "series")
        for p in (sec.get("body") or {}).get(col, [])
        if isinstance(p, dict) and isinstance(p.get("provenance"), dict)
    }
    assert 9630 not in non_kind_mids
    non_kind_fams, _ = discover_candidate_families(non_kind_plus_standalone, now=now, min_markets=5)
    assert all(9630 not in f.member_ids for f in non_kind_fams)

    # Ask 3e: lone 1st place (with no 2nd/3rd sibling) is NOT a podium bundle
    lone_firsts = [
        _make_market(9641 + i, f"Solo Contest {i}: 1st Place", category="sports", group_id=f"solo-{i}", prob=0.5, res_days=20 + i, now=now)
        for i in range(5)
    ]
    bundled_3e, rejected_3e = split_podium_contests(lone_firsts)
    assert bundled_3e == []
    assert len(rejected_3e) == 5
    fams_3e, _ = discover_candidate_families(lone_firsts, now=now, min_markets=5)
    assert not any(f.kind == "question_kind" and f.key == "podium_chances" for f in fams_3e)

    # Ask 3f: numeric ladder & percentage markets yield no template shape
    assert extract_question_shape("Who will close above $50 on Friday?") is None
    assert extract_question_shape("Will 50%+ of voters back Measure Q?") is None

    # Ask 3g: allow_single_event=True lets single-event podium contest form its kind
    single_ev_podium = [
        _make_market(9651, "Single Hub Sprint: 1st Place", category="sports", group_id="hub-one", prob=0.55, res_days=14, now=now),
        _make_market(9652, "Single Hub Sprint: 2nd Place", category="sports", group_id="hub-one", prob=0.35, res_days=14, now=now),
        _make_market(9653, "Single Hub Sprint: 3rd Place", category="sports", group_id="hub-one", prob=0.22, res_days=14, now=now),
        _make_market(9654, "Single Hub Relay: 1st Place", category="sports", group_id="hub-one", prob=0.61, res_days=40, now=now),
        _make_market(9655, "Single Hub Relay: 2nd Place", category="sports", group_id="hub-one", prob=0.39, res_days=40, now=now),
    ]
    fams_3g, _ = discover_candidate_families(single_ev_podium, now=now, min_markets=5)
    assert any(f.kind == "question_kind" and f.key == "podium_chances" for f in fams_3g)

    # Ask 3h & 3i: ordering (question_kind > question_template > topic_stem) + cross-event bonus for templates
    studio_names = ["Harbor", "Crest", "Anchor", "Summit", "Vertex", "Horizon", "Granite", "Compass", "Cascade", "Cobalt", "Timber"]
    muni_names = ["Cascadia", "Redwood", "Sonora", "Highland", "Boreal", "Cimarron", "Alameda", "Paloma", "Solstice", "Ventura", "Sequoia"]
    res_schedule = [6, 12, 18, 35, 60, 80, 100, 120, 140, 160, 180]
    kind_rows = [
        _make_market(9701 + i, f"Will {studio_names[i]} Film be delayed?", category="tech", group_id=f"k-{i}", prob=0.10 + 0.07 * i, volume=500.0, res_days=rd, now=now)
        for i, rd in enumerate(res_schedule)
    ]
    tpl_multi_ev = [
        _make_market(9721 + i, f"Will {muni_names[i]} enact a grid battery mandate?", category="politics", group_id=f"tp-{i}", prob=0.10 + 0.07 * i, volume=2000.0, res_days=rd, now=now)
        for i, rd in enumerate(res_schedule)
    ]
    stem_rows = [
        {
            **_make_market(
                9741 + i,
                f"AcmeMega approve project {i} Before Dec {10 + i} 2025",
                category="economics",
                event_title="AcmeMega",
                prob=0.50,
                volume=95000.0,
                res_days=5 + i,
                now=now,
            ),
            "external_id": f"ACM-{i}",
            "sources_count": 2,
            "max_movement_24h": 0.25,
        }
        for i in range(6)
    ]
    tpl_low_rows = [
        {
            **_make_market(
                9761 + i,
                f"Will {muni_names[i]} enact a grid battery mandate?",
                category="politics",
                group_id=f"tplow-{i}",
                prob=0.95,
                volume=50.0,
                res_days=180,
                now=now,
            ),
            "sources_count": 1,
            "max_movement_24h": 0.0,
        }
        for i in range(6)
    ]
    real_tier_res = propose_top_containers(
        kind_rows + tpl_low_rows + stem_rows,
        now=now,
        min_markets=5,
        max_proposals=50,
    )
    audit_3h = real_tier_res["ranked_audit"]
    audit_kinds_3h = [entry["kind"] for entry in audit_3h]
    assert "question_kind" in audit_kinds_3h
    assert "question_template" in audit_kinds_3h
    assert "topic_stem" in audit_kinds_3h
    kind_idx = audit_kinds_3h.index("question_kind")
    tpl_idx = audit_kinds_3h.index("question_template")
    stem_idx = audit_kinds_3h.index("topic_stem")
    assert kind_idx < tpl_idx < stem_idx, audit_3h
    # Confirm stem actually outscored template via interest_score so removing tier ordering fails this test
    assert audit_3h[stem_idx]["interest_score"] > audit_3h[tpl_idx]["interest_score"], (
        audit_3h[stem_idx],
        audit_3h[tpl_idx],
    )

    # 3i: question_template gets the +18.0 cross_event_bonus compared to a non-kind family over the same markets
    fam_tpl_bonus = Family(
        kind="question_template",
        key="tpl-test",
        label="Plastic Ban",
        member_ids=tuple(m["id"] for m in tpl_multi_ev),
        first_created_at=now,
    )
    fam_stem_same = Family(
        kind="topic_stem",
        key="stem-test",
        label="Plastic Ban",
        member_ids=tuple(m["id"] for m in tpl_multi_ev),
        first_created_at=now,
    )
    tpl_by_id = {m["id"]: m for m in tpl_multi_ev}
    assert round(
        score_family_interest(fam_tpl_bonus, tpl_by_id, now=now)
        - score_family_interest(fam_stem_same, tpl_by_id, now=now),
        2,
    ) == 18.0

    # End-to-end check on full mixed pool still produces both kinds & template in order
    mixed_res = propose_top_containers(kind_rows + tpl_multi_ev, now=now, min_markets=5, max_proposals=50)
    page_kinds = [p.get("kind") for p in mixed_res["pages"]]
    assert {"question_kind", "question_template"} <= set(page_kinds)
    assert page_kinds.index("question_kind") < page_kinds.index("question_template")

    # Mixed 2-or-more-member podium contest + lone 1st Place markets never raise KeyError
    mixed_podium_and_solo = (
        tpl_multi_ev
        + [
            _make_market(9801, "Nordic Sprint: 1st Place", category="sports", group_id="p-ns", prob=0.55, res_days=90, now=now),
            _make_market(9802, "Nordic Sprint: 2nd Place", category="sports", group_id="p-ns", prob=0.35, res_days=90, now=now),
            _make_market(9803, "Solo Cup 0: 1st Place", category="sports", group_id="p-s0", prob=0.45, res_days=30, now=now),
            _make_market(9804, "Solo Cup 1: 1st Place", category="sports", group_id="p-s1", prob=0.46, res_days=32, now=now),
        ]
    )
    mixed_pod_res = propose_container_page_for_family(
        "Mixed Contest Watch",
        mixed_podium_and_solo,
        now=now,
        kicker="SPORTS",
        family_fingerprint="fp-mixed-pod-solo",
    )
    assert mixed_pod_res["accepted"], mixed_pod_res


def test_now23_grows_podium_contest_identity_and_template_refill_identity() -> None:
    """Coordinator CHANGES at e857803367: distinct podium contests & full template refill identity."""
    from app.utils.container_proposer import (
        build_live_kept_collections,
        discover_candidate_families,
        propose_top_containers,
    )
    from app.utils.question_template_miner import (
        filter_podium_bundling,
        podium_contest_and_place,
        split_podium_contests,
        template_shape_slug,
    )

    now = datetime(2025, 4, 10, 12, 0, tzinfo=timezone.utc)

    # 1a. Shared "Athletics:" prefix with three different group_ids (and three different race names)
    # MUST NOT merge into one podium under either bundling function.
    unrelated_races = [
        _make_market(
            9901,
            "Athletics: Who will finish 1st in the Elm Sprint?",
            category="sports",
            group_id="g-elm-sprint",
            prob=0.52,
            res_days=40,
            now=now,
        ),
        _make_market(
            9902,
            "Athletics: Who will finish 2nd in the Pine Relay?",
            category="sports",
            group_id="g-pine-relay",
            prob=0.31,
            res_days=42,
            now=now,
        ),
        _make_market(
            9903,
            "Athletics: Who will finish 3rd in the Cedar Marathon?",
            category="sports",
            group_id="g-cedar-marathon",
            prob=0.22,
            res_days=44,
            now=now,
        ),
    ]
    parsed_keys = {podium_contest_and_place(m)[0] for m in unrelated_races}
    assert len(parsed_keys) == 3, parsed_keys
    bundled_u, rejected_u = split_podium_contests(unrelated_races)
    assert bundled_u == []
    assert {m["id"] for m in rejected_u} == {9901, 9902, 9903}
    assert [m["id"] for m in filter_podium_bundling(unrelated_races)] == [9901]

    # Even without group_ids, the named contest after "in the ..." beats the "Athletics:" prefix.
    unrelated_no_gid = [{k: v for k, v in m.items() if k != "group_id"} for m in unrelated_races]
    assert {podium_contest_and_place(m)[0] for m in unrelated_no_gid} == {
        "elm sprint",
        "pine relay",
        "cedar marathon",
    }
    assert split_podium_contests(unrelated_no_gid)[0] == []
    assert [m["id"] for m in filter_podium_bundling(unrelated_no_gid)] == [9901]

    # 1b. Three places in the SAME race (matching group_id OR matching named contest) stay together.
    same_race = [
        _make_market(
            9911,
            "Athletics: Who will finish 1st in the Elm Sprint?",
            category="sports",
            group_id="g-elm-sprint",
            prob=0.52,
            res_days=40,
            now=now,
        ),
        _make_market(
            9912,
            "Athletics: Who will finish 2nd in the Elm Sprint?",
            category="sports",
            group_id="g-elm-sprint",
            prob=0.31,
            res_days=40,
            now=now,
        ),
        _make_market(
            9913,
            "Athletics: Who will finish 3rd in the Elm Sprint?",
            category="sports",
            group_id="g-elm-sprint",
            prob=0.22,
            res_days=40,
            now=now,
        ),
    ]
    bundled_s, rejected_s = split_podium_contests(same_race)
    assert [m["id"] for m in bundled_s] == [9911, 9912, 9913]
    assert rejected_s == []
    assert [m["id"] for m in filter_podium_bundling(same_race)] == [9911, 9912, 9913]

    same_race_no_gid = [{k: v for k, v in m.items() if k != "group_id"} for m in same_race]
    assert [m["id"] for m in split_podium_contests(same_race_no_gid)[0]] == [9911, 9912, 9913]
    assert [m["id"] for m in filter_podium_bundling(same_race_no_gid)] == [9911, 9912, 9913]

    # 2. Full template identity survives proposal -> Keep -> refill; a different template sharing
    # the same short headline ("Enact Grid Battery") MUST NOT refill the mandate's kept key.
    entities_and_days = [
        ("Cascadia", 6),
        ("Redwood", 12),
        ("Sonora", 18),
        ("Highland", 35),
        ("Boreal", 60),
        ("Cimarron", 80),
        ("Alameda", 100),
        ("Paloma", 120),
        ("Solstice", 140),
        ("Ventura", 160),
        ("Sequoia", 180),
    ]
    mandate_pool = [
        _make_market(
            9920 + idx,
            f"Will {entity} enact a grid battery mandate?",
            category="tech",
            group_id=f"mandate-{idx}",
            prob=0.10 + 0.07 * idx,
            res_days=rd,
            now=now,
        )
        for idx, (entity, rd) in enumerate(entities_and_days)
    ]
    ban_pool = [
        _make_market(
            9950 + idx,
            f"Will {entity} enact a grid battery ban?",
            category="tech",
            group_id=f"ban-{idx}",
            prob=0.10 + 0.07 * idx,
            res_days=rd,
            now=now,
        )
        for idx, (entity, rd) in enumerate(entities_and_days)
    ]
    mandate_slug = template_shape_slug("Will ___ enact a grid battery mandate?")
    ban_slug = template_shape_slug("Will ___ enact a grid battery ban?")
    assert mandate_slug != ban_slug

    proposed = propose_top_containers(mandate_pool, now=now, min_markets=5, max_proposals=50)
    mandate_pages = [p for p in proposed["pages"] if p.get("kind") == "question_template"]
    assert len(mandate_pages) == 1
    assert mandate_pages[0]["slug"] == mandate_slug
    assert mandate_pages[0]["template_slug"] == mandate_slug
    kept_key = f"roundup:machinery-{mandate_pages[0]['slug']}"

    # Exact refill succeeds with the mandate pool
    exact_refill = build_live_kept_collections(
        mandate_pool,
        kept_keys=[kept_key],
        now=now,
        min_markets=5,
    )
    assert exact_refill["count"] == 1
    assert exact_refill["collections"][0]["slug"] == mandate_slug
    assert exact_refill["collections"][0]["question_shape"] == "Will ___ enact a grid battery mandate?"

    # Ban pool shares the truncated headline "Enact Grid Battery" — MUST NOT refill mandate's key
    ban_vs_mandate = build_live_kept_collections(
        ban_pool,
        kept_keys=[kept_key],
        now=now,
        min_markets=5,
    )
    assert ban_vs_mandate["count"] == 0, ban_vs_mandate["collections"]

    # Even the legacy short-headline key must NOT refill the ban template
    ban_vs_short_key = build_live_kept_collections(
        ban_pool,
        kept_keys=["roundup:machinery-enact-grid-battery"],
        now=now,
        min_markets=5,
    )
    assert ban_vs_short_key["count"] == 0, ban_vs_short_key["collections"]

    # Both templates proposed together both keep distinct full slugs and shapes
    both_proposed = propose_top_containers(
        mandate_pool + ban_pool,
        now=now,
        min_markets=5,
        max_proposals=50,
    )
    both_tpls = [p for p in both_proposed["pages"] if p.get("kind") == "question_template"]
    assert {p["slug"] for p in both_tpls} == {mandate_slug, ban_slug}
    assert {p["question_shape"] for p in both_tpls} == {
        "Will ___ enact a grid battery mandate?",
        "Will ___ enact a grid battery ban?",
    }

    # Coordinator CHANGES at 32c0727922 (ask 2): every section's collection route agrees
    # with the canonical template slug on proposal, exact refill, and sibling shape.
    for page_obj, expected_slug in [
        (mandate_pages[0], mandate_slug),
        (exact_refill["collections"][0], mandate_slug),
        *[
            (
                p,
                mandate_slug
                if p["question_shape"] == "Will ___ enact a grid battery mandate?"
                else ban_slug,
            )
            for p in both_tpls
        ],
    ]:
        assert page_obj["slug"] == expected_slug
        assert len(page_obj["sections"]) >= 3
        for sec in page_obj["sections"]:
            assert sec["route"] == {
                "kind": "collection",
                "id": None,
                "slug": expected_slug,
            }, (expected_slug, sec.get("id"), sec.get("route"))

    # Coordinator CHANGES at 32c0727922 (ask 1): no group_id / event_id, distinct event_titles,
    # dash-form "Athletics: <Race> - 1st/2nd/3rd place?" -> NOT one podium_chances family.
    def _no_id_market(mid: int, name: str, event_title: str, res_days: int) -> dict[str, Any]:
        mk = _make_market(mid, name, category="sports", event_title=event_title, prob=0.45, res_days=res_days, now=now)
        mk.pop("group_id", None)
        mk.pop("event_id", None)
        return mk

    six_unrelated_dash = [
        _no_id_market(9971, "Athletics: Elm Sprint - 1st place?", "Elm Sprint", 30),
        _no_id_market(9972, "Athletics: Pine Relay - 2nd place?", "Pine Relay", 32),
        _no_id_market(9973, "Athletics: Cedar Marathon - 3rd place?", "Cedar Marathon", 34),
        _no_id_market(9974, "Athletics: Birch Hurdles - 1st place?", "Birch Hurdles", 36),
        _no_id_market(9975, "Athletics: Maple Mile - 2nd place?", "Maple Mile", 38),
        _no_id_market(9976, "Athletics: Willow Dash - 3rd place?", "Willow Dash", 40),
    ]
    assert len({podium_contest_and_place(m)[0] for m in six_unrelated_dash}) == 6
    fams_unrelated, _ = discover_candidate_families(six_unrelated_dash, now=now, min_markets=5)
    assert not any(f.kind == "question_kind" and f.key == "podium_chances" for f in fams_unrelated), fams_unrelated

    # True same-race control (two contests, 1st/2nd/3rd each, no group_id/event_id) DOES form podium_chances
    six_same_race_dash = [
        _no_id_market(9981, "Athletics: Elm Sprint - 1st place?", "Elm Sprint", 30),
        _no_id_market(9982, "Athletics: Elm Sprint - 2nd place?", "Elm Sprint", 30),
        _no_id_market(9983, "Athletics: Elm Sprint - 3rd place?", "Elm Sprint", 30),
        _no_id_market(9984, "Athletics: Oak Dash - 1st place?", "Oak Dash", 45),
        _no_id_market(9985, "Athletics: Oak Dash - 2nd place?", "Oak Dash", 45),
        _no_id_market(9986, "Athletics: Oak Dash - 3rd place?", "Oak Dash", 45),
    ]
    assert len({podium_contest_and_place(m)[0] for m in six_same_race_dash}) == 2
    fams_same, _ = discover_candidate_families(six_same_race_dash, now=now, min_markets=5)
    pod_fams_same = [f for f in fams_same if f.kind == "question_kind" and f.key == "podium_chances"]
    assert len(pod_fams_same) == 1
    assert set(pod_fams_same[0].member_ids) == {9981, 9982, 9983, 9984, 9985, 9986}


def test_now23_grows_explicit_kind_relationship_precision_and_kept_collections() -> None:
    """Coordinator CHANGES at 30cdf4e1e2: require relationship evidence across new kinds."""
    from app.utils.container_proposer import (
        build_live_kept_collections,
        classify_question_kind,
        propose_top_containers,
    )

    now = datetime(2025, 4, 10, 12, 0, tzinfo=timezone.utc)
    entities = [
        ("Cascadia", 6),
        ("Redwood", 12),
        ("Sonora", 18),
        ("Highland", 35),
        ("Boreal", 60),
        ("Cimarron", 80),
        ("Alameda", 100),
        ("Paloma", 120),
        ("Solstice", 140),
        ("Ventura", 160),
        ("Sequoia", 180),
    ]

    # Exact exclusions (including Coordinator's 3 repros and sibling-kind false positives)
    negatives = [
        ("Will Tropical Storm Cascadia be downgraded to a depression?", "weather"),
        ("Will firmware v3 be downgraded on Redwood devices?", "tech"),
        ("Will Cascadia acquire a rare painting?", "culture"),
        ("Will Metro Hawks acquire a starting pitcher?", "sports"),
        ("Will rain delay Coachella?", "entertainment"),
        ("Will Coachella ticket prices pass $900?", "entertainment"),
        ("Will Northbridge be relegated to a supporting role?", "entertainment"),
        ("Will Cascadia release a photo album?", "culture"),
        ("Will Redline use the default password setting?", "tech"),
        ("Will Jordan win the HOA board presidential run?", "politics"),
        ("Will Russia launch military strikes this winter?", "politics"),
    ]
    for title, cat in negatives:
        assert classify_question_kind({"name": title, "category": cat}) is None, (title, cat)

    # Genuine positives stay matched
    positives = [
        ("Will Meridian Corp get a credit rating downgrade?", "economics", "downgrades"),
        ("Will Harbor Debt be downgraded to junk by Moody's?", "economics", "downgrades"),
        ("Will CloudForge be acquired by Apex Holdings?", "tech", "acquisitions"),
        ("Will Apex Holdings acquire startup CloudForge?", "economics", "acquisitions"),
        ("Will Lunar Pulse headline Coachella 2027?", "entertainment", "festival_performers"),
        ("Will Nova Choir perform at Glastonbury?", "entertainment", "festival_performers"),
        ("Will Northbridge FC be relegated from Premier League?", "sports", "relegation"),
        ("Will Starlight Nova release a new album before 2027?", "music", "album_releases"),
        ("Will Harbor Airlines file for Chapter 11 bankruptcy?", "economics", "defaults_and_bankruptcies"),
        ("Will Morgan Reed announce a 2028 presidential run?", "politics", "presidential_run_announcements"),
        ("Will Russia cut gas transit to Central Europe in 2026?", "politics", "what_russia_will_do"),
    ]
    for title, cat, expected_kind in positives:
        spec = classify_question_kind({"name": title, "category": cat})
        assert spec is not None and spec.kind == expected_kind, (title, cat, spec)

    # End-to-end discovery + kept-collection refill reject all three Coordinator decoy pools
    def _decoy_pool(start_id: int, tmpl: str, cat: str) -> list[dict[str, Any]]:
        return [
            _make_market(
                start_id + idx,
                tmpl.format(name=name),
                category=cat,
                group_id=f"decoy-{start_id}-{idx}",
                prob=0.10 + 0.07 * idx,
                res_days=rd,
                now=now,
            )
            for idx, (name, rd) in enumerate(entities)
        ]

    for start_id, tmpl, cat, forbidden_kind in [
        (10100, "Will Tropical Storm {name} be downgraded to a depression?", "weather", "downgrades"),
        (10200, "Will {name} acquire a rare painting?", "culture", "acquisitions"),
        (10300, "Will rain delay {name} at Coachella?", "entertainment", "festival_performers"),
    ]:
        pool = _decoy_pool(start_id, tmpl, cat)
        res = propose_top_containers(pool, now=now, min_markets=5, max_proposals=50)
        assert not any(p.get("question_kind") == forbidden_kind for p in res["pages"]), (forbidden_kind, res["pages"])
        kept = build_live_kept_collections(pool, kept_keys={forbidden_kind}, now=now, min_markets=5)
        assert kept["count"] == 0, (forbidden_kind, kept["collections"])

    # Genuine positive pools still propose and refill cleanly in both discovery and kept collections
    for start_id, tmpl, cat, expected_kind in [
        (10400, "Will {name} Corp get a credit rating downgrade?", "economics", "downgrades"),
        (10500, "Will {name} Corp be acquired by Apex Holdings?", "economics", "acquisitions"),
        (10600, "Will {name} headline Coachella 2027?", "entertainment", "festival_performers"),
    ]:
        pool = _decoy_pool(start_id, tmpl, cat)
        res = propose_top_containers(pool, now=now, min_markets=5, max_proposals=50)
        assert any(p.get("question_kind") == expected_kind for p in res["pages"]), (expected_kind, res["ranked_audit"])
        kept = build_live_kept_collections(pool, kept_keys={expected_kind}, now=now, min_markets=5)
        assert kept["count"] == 1 and kept["collections"][0]["question_kind"] == expected_kind


def test_call429_preview_to_refill_parity_and_weak_title_rules() -> None:
    """Call 429 (#14353): all 12 catalogs refill via preview/bare/legacy keys; weak title rules tightened."""
    from app.tasks.container_proposer import _QUESTION_KIND_SQL_PATTERNS
    from app.utils.container_proposer import (
        QUESTION_KIND_BY_KEY,
        build_live_kept_collections,
        classify_question_kind,
        propose_top_containers,
    )

    now = datetime(2025, 4, 10, 12, 0, tzinfo=timezone.utc)
    entities = [
        ("Cascadia", 6),
        ("Redwood", 12),
        ("Sonora", 18),
        ("Highland", 35),
        ("Boreal", 60),
        ("Cimarron", 80),
        ("Alameda", 100),
        ("Paloma", 120),
        ("Solstice", 140),
        ("Ventura", 160),
        ("Sequoia", 180),
        ("Klamath", 200),
        ("Tahoe", 220),
    ]

    def _build_catalog(start_id: int, tmpl: str, cat: str, *, count: int = 13, res_days_override: int | None = None) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for idx, (entity, rd) in enumerate(entities[:count]):
            rows.append(
                _make_market(
                    start_id + idx,
                    tmpl.format(name=entity),
                    category=cat,
                    group_id=f"c429-{start_id}-{idx}",
                    prob=0.10 + 0.06 * idx,
                    res_days=rd if res_days_override is None else res_days_override,
                    now=now,
                )
            )
        return rows

    def _section_market_ids(page: dict[str, Any]) -> set[int]:
        out: set[int] = set()
        for sec in page.get("sections") or ():
            body = sec.get("body") or {}
            for coll in ("rows", "items", "series"):
                for item in body.get(coll) or ():
                    prov = item.get("provenance") if isinstance(item, dict) else None
                    if isinstance(prov, dict) and prov.get("market_id") is not None:
                        out.add(int(prov["market_id"]))
        return out

    # 12 invented catalogs: 1 existing kind + 7 new kinds (incl. all 3 Call 429 misses) + 4 templates
    catalogs = [
        ("release_delays", 12000, "Will {name} movie release be delayed?", "entertainment", "Will Shasta movie release be delayed?"),
        ("relegation", 12100, "Will {name} FC be relegated from Premier League?", "sports", "Will Shasta FC be relegated from Premier League?"),
        ("defaults_and_bankruptcies", 12200, "Will {name} Airlines file for Chapter 11 bankruptcy?", "economics", "Will Shasta Airlines file for Chapter 11 bankruptcy?"),
        ("acquisitions", 12300, "Will {name} Corp be acquired by Apex Holdings?", "economics", "Will Shasta Corp be acquired by Apex Holdings?"),
        ("album_releases", 12400, "Will {name} Band release a new album before 2027?", "music", "Will Shasta Band release a new album before 2027?"),
        ("downgrades", 12500, "Will {name} Corp get a credit rating downgrade?", "economics", "Will Shasta Corp get a credit rating downgrade?"),
        ("festival_performers", 12600, "Will {name} headline Coachella 2027?", "entertainment", "Will Shasta headline Coachella 2027?"),
        ("presidential_run_announcements", 12700, "Will {name} Reed announce a 2028 presidential run?", "politics", "Will Shasta Reed announce a 2028 presidential run?"),
        ("question_template", 12800, "Will {name} enact a grid battery mandate?", "tech", "Will Shasta enact a grid battery mandate?"),
        ("question_template", 12900, "Will {name} enact a grid battery ban?", "tech", "Will Shasta enact a grid battery ban?"),
        ("question_template", 13000, "Will {name} expand offshore wind permits?", "economics", "Will Shasta expand offshore wind permits?"),
        ("question_template", 13100, "Will {name} adopt autonomous freight corridors?", "tech", "Will Shasta adopt autonomous freight corridors?"),
    ]

    for expected_kind, start_id, tmpl, cat, extra_title in catalogs:
        base = _build_catalog(start_id, tmpl, cat)
        extra_id = start_id + 99
        extra_row = _make_market(
            extra_id,
            extra_title,
            category=cat,
            group_id=f"c429-extra-{start_id}",
            prob=0.92,
            res_days=2,
            now=now,
        )
        preview_res = propose_top_containers(base, now=now, min_markets=5, max_proposals=50)
        matching_pages = [
            p
            for p in preview_res["pages"]
            if (p.get("question_kind") == expected_kind if expected_kind != "question_template" else p.get("kind") == "question_template")
        ]
        assert len(matching_pages) == 1, (expected_kind, preview_res["ranked_audit"])
        preview_page = matching_pages[0]
        page_slug = str(preview_page["slug"])
        prefixed_key = f"roundup:machinery-{page_slug}"

        # Both prefixed preview key AND bare page slug refill identically with the new member displayed and recorded
        expanded = base + [extra_row]
        for kept_key in (prefixed_key, page_slug):
            fwd = build_live_kept_collections(expanded, kept_keys=[kept_key], now=now, min_markets=5)
            rev = build_live_kept_collections(list(reversed(expanded)), kept_keys=[kept_key], now=now, min_markets=5)
            assert fwd["count"] == 1 and rev["count"] == 1, (expected_kind, kept_key, fwd, rev)
            col_fwd = fwd["collections"][0]
            col_rev = rev["collections"][0]
            assert col_fwd["slug"] == page_slug
            assert col_rev["slug"] == page_slug
            for sec in col_fwd["sections"]:
                assert sec["route"] == {"kind": "collection", "id": None, "slug": page_slug}
            assert extra_id in set(col_fwd["covered_market_ids"])
            assert extra_id in _section_market_ids(col_fwd)
            assert set(col_fwd["covered_market_ids"]) == _section_market_ids(col_fwd)
            assert set(col_fwd["covered_market_ids"]) == set(col_rev["covered_market_ids"])
            assert len(col_fwd["covered_market_ids"]) >= len(preview_page["covered_market_ids"])

        # Past configured spec.slug keys keep working and proposal excludes already-answered specs under either form
        if expected_kind != "question_template":
            spec = QUESTION_KIND_BY_KEY[expected_kind]
            legacy_key = f"roundup:machinery-{spec.slug}"
            legacy = build_live_kept_collections(expanded, kept_keys=[legacy_key], now=now, min_markets=5)
            assert legacy["count"] == 1 and legacy["collections"][0]["slug"] == page_slug
            excluded_res = propose_top_containers(base, now=now, min_markets=5, excluded_slugs=[prefixed_key])
            assert not any(p.get("question_kind") == expected_kind for p in excluded_res["pages"])
            excluded_legacy = propose_top_containers(base, now=now, min_markets=5, excluded_slugs=[legacy_key])
            assert not any(p.get("question_kind") == expected_kind for p in excluded_legacy["pages"])

        # Negative checks: too few, expired/settled, unknown key, unrelated replacement pool
        assert build_live_kept_collections(base[:4], kept_keys=[prefixed_key], now=now, min_markets=5)["count"] == 0
        expired = _build_catalog(start_id, tmpl, cat, res_days_override=-2)
        assert build_live_kept_collections(expired, kept_keys=[prefixed_key], now=now, min_markets=5)["count"] == 0
        assert build_live_kept_collections(expanded, kept_keys=["roundup:machinery-does-not-exist-429"], now=now, min_markets=5)["count"] == 0
        unrelated = _build_catalog(start_id + 500, "Will {name} bakery open a second patio?", "culture")
        assert build_live_kept_collections(unrelated, kept_keys=[prefixed_key], now=now, min_markets=5)["count"] == 0

    # Other mismatched specs (casting, time_person_of_the_year, podium_chances) also refill from preview title slug
    for expected_kind, title_tmpl, cat in [
        ("casting", "Will {name} Vance be cast as the next James Bond?", "entertainment"),
        ("time_person_of_the_year", "Who will be Time Person of the Year {name}?", "culture"),
    ]:
        pool = _build_catalog(13200 if expected_kind == "casting" else 13300, title_tmpl, cat)
        prev = propose_top_containers(pool, now=now, min_markets=5, max_proposals=50)
        pg = next(p for p in prev["pages"] if p.get("question_kind") == expected_kind)
        ref = build_live_kept_collections(pool, kept_keys=[f"roundup:machinery-{pg['slug']}"], now=now, min_markets=5)
        assert ref["count"] == 1 and ref["collections"][0]["slug"] == pg["slug"]

    # Weak title rules: what_russia_will_do (wrong actor & territorial combat vs genuine civilian state actions)
    russia_negatives = [
        ("US imports Russian diesel by 2027?", "politics"),
        ("Ukraine signs peace deal with Russia by 2027?", "politics"),
        ("EU sanctions Russia over pipeline fees?", "politics"),
        ("Will Russia capture all of Kostyantynivka by 2027?", "politics"),
        ("Will Russia enter Borova before July?", "politics"),
        ("Which cities will Russia enter by December 31?", "politics"),
        ("Will Russia announce a new forced mobilization by 2027?", "politics"),
        ("Russia x Ukraine major prisoner exchange by 2027?", "politics"),
        ("Ukraine recognizes Russian sovereignty over its territory by 2027?", "politics"),
        ("Russia coup attempt by 2027?", "politics"),
        ("Putin out as President of Russia by December 31, 2026?", "politics"),
        ("Will Russia target Lydon tomorrow?", "politics"),
        ("Will Russia launch drones at Lydon?", "politics"),
        ("Will Russia fire missiles at Lydon?", "politics"),
    ]
    for title, cat in russia_negatives:
        assert classify_question_kind({"name": title, "category": cat}) is None, (title, cat)

    russia_positives = [
        ("Will Russia cut gas transit to Central Europe in 2026?", "politics"),
        ("Will Russia join a new Arctic shipping treaty?", "politics"),
        ("Bank of Russia decision in December?", "economics"),
        ("Will the Kremlin suspend grain exports?", "politics"),
        ("Will Moscow reopen direct flights to Cairo in 2027?", "politics"),
        ("Will the Russian Central Bank cut rates below 16%?", "economics"),
    ]
    sql_by_kind = dict(_QUESTION_KIND_SQL_PATTERNS)
    for title, cat in russia_positives:
        spec = classify_question_kind({"name": title, "category": cat})
        assert spec is not None and spec.kind == "what_russia_will_do", (title, cat, spec)
        assert all(
            re.search(p.replace(r"\m", r"\b").replace(r"\M", r"\b"), title, re.IGNORECASE)
            for p in sql_by_kind["what_russia_will_do"]
        ), title

    # Weak title rules: presidential_run_announcements (generic candidacy & withdrawal vs explicit announcements)
    pres_negatives = [
        ("Who will run for president in 2028?", "politics"),
        ("Will Bernie Sanders run for President in 2028?", "politics"),
        ("Will Rubio and Vance run for President?", "politics"),
        ("Will Dana Brooks's presidential campaign raise $50M?", "politics"),
        ("Vance announces he won't run for President in 2028 this year?", "politics"),
        ("Will Jordan Brooks withdraw from the 2028 presidential race?", "politics"),
        ("Will Morgan Lee suspend a presidential campaign?", "politics"),
        ("Will Alex Rivera rule out a 2028 presidential run?", "politics"),
        ("Will Chris Cole announce he will not run for president?", "politics"),
        ("Will Taylor Park end her presidential campaign?", "politics"),
        ("Will Robin Hayes exit the 2028 presidential race?", "politics"),
    ]
    for title, cat in pres_negatives:
        assert classify_question_kind({"name": title, "category": cat}) is None, (title, cat)

    pres_positives = [
        ("Will Morgan Reed announce a 2028 presidential run?", "politics"),
        ("Will Jane Reed announce a 2028 presidential run by end of 2027?", "politics"),
        ("Will Jane Reed announce a presidential run before the end of the year?", "politics"),
        ("Who will announce a presidential bid before 2028?", "politics"),
        ("Will Dana Brooks launch a presidential campaign in 2027?", "politics"),
        ("Will Taylor Park enter the 2028 presidential race?", "politics"),
        ("Will Robin Hayes file paperwork to run for president?", "politics"),
        ("Will Casey Stone declare candidacy for president in 2027?", "politics"),
    ]
    for title, cat in pres_positives:
        spec = classify_question_kind({"name": title, "category": cat})
        assert spec is not None and spec.kind == "presidential_run_announcements", (title, cat, spec)
        assert all(
            re.search(p.replace(r"\m", r"\b").replace(r"\M", r"\b"), title, re.IGNORECASE)
            for p in sql_by_kind["presidential_run_announcements"]
        ), title



