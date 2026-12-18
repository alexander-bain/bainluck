"""Tests for NOW 2.3 (#14353): cross-event question-kind clustering & nightly live refill."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from typing import Any

import pytest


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
    assert millennium_note is None or millennium_note["source_name"] != "Clay Mathematics Institute"
    assert (
        build_math_problem_sentence(
            {"name": "Will AI prove the Riemann hypothesis or Goldbach's conjecture first?"}
        )
        is None
    )
    assert build_math_problem_sentence({"name": "Will an AI solve a math conjecture?"}) is None
    desc_note = build_math_problem_sentence(
        {
            "name": "Will an AI solve a math conjecture?",
            "description": "Tests automated proof discovery on an open number-theory conjecture.",
            "source": "kalshi",
        }
    )
    assert desc_note == {
        "sentence": "Tests automated proof discovery on an open number-theory conjecture.",
        "source_name": "Market description",
    }
    abc_clean = build_math_problem_sentence(
        {
            "name": "Will an AI solve a math conjecture?",
            "description": "The abc conjecture links the prime factors of a, b and a+b.",
        }
    )
    assert abc_clean == {
        "sentence": "The abc conjecture links the prime factors of a, b and a+b.",
        "source_name": "Market description",
    }
    assert "(Source:" not in desc_note["sentence"]
    for rejected_desc in (
        "This market resolves to Yes if Polymarket's resolution committee confirms a published proof.",
        "Settled per Kalshi official rules at year end.",
        "Resolves YES if a proof is accepted by the Annals of Mathematics.",
        "The question will resolve Yes if a proof is published.",
        "If an AI proves the abc conjecture before 2027, the market resolves Yes.",
        "This will settle Yes once a proof is accepted.",
        "Pays out if an AI proves the abc conjecture before 2027.",
        "Counts only if a peer-reviewed proof appears by 2027.",
        "Trading closes when a proof is accepted.",
    ):
        assert (
            build_math_problem_sentence(
                {"name": "Will an AI solve a math conjecture?", "description": rejected_desc}
            )
            is None
        ), rejected_desc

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
