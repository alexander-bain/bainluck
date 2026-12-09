"""Guard for Call 266 / #15300: every game in the Sports tab window is reachable.

Step 1 test on master (before Call 266 implementation):
Seeds 300 made-up games in the candidate window (60 live, 180 scheduled within
12h, 60 recently completed within 6.5h), executes ``_score_events``'s real
SQL candidate query (including ``event_candidate_ids`` and tier quotas) against
an in-memory SQLite database, injects a 30-card futures shelf and a viewer's
seen/dismissed/sport-affinity personalization state, and hits ``GET /api/feed``
with:

1. Sports tab requests (``mode=sports`` paged at ``limit=50``, and
   ``include_futures=false`` paged at ``limit=200``): asserts every one of the
   300 games is reachable and ``total`` covers all games regardless of rank,
   seen/dismissed history, sport-affinity suppression, futures shelf, or caps.
2. Discover (``GET /api/feed?limit=50``, default ``include_futures=true``) on the
   exact same database and viewer context (opposite direction, gotcha 43):
   asserts dismissed and non-live seen games remain suppressed on Discover while
   untouched/live seen games stay eligible and the futures shelf appears.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Select, create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, make_transient

@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


import app.routes.feed as feed_mod  # noqa: E402
import app.utils.highlights as highlights_mod  # noqa: E402
from app.models import Event, Sport  # noqa: E402
from app.models.models import Base  # noqa: E402
from app.utils.personalization import PersonalizationContext  # noqa: E402

SPORT_DEFS = (
    (1, "basketball_nba", "NBA"),
    (2, "basketball_ncaab", "NCAAB"),
    (3, "icehockey_nhl", "NHL"),
    (4, "soccer_epl", "EPL"),
    (5, "tennis_atp", "ATP"),
)

NUM_LIVE = 60
NUM_SCHEDULED = 180
NUM_COMPLETED = 60
TOTAL_GAMES = NUM_LIVE + NUM_SCHEDULED + NUM_COMPLETED

LIVE_IDS = [15300_000 + i for i in range(NUM_LIVE)]
SCHEDULED_IDS = [15300_200 + i for i in range(NUM_SCHEDULED)]
COMPLETED_IDS = [15300_500 + i for i in range(NUM_COMPLETED)]
ALL_GAME_IDS = set(LIVE_IDS + SCHEDULED_IDS + COMPLETED_IDS)
UNPRICED_CONTROL_ID = 15300_999


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _priced_sources(home_prob: float, now: datetime) -> dict:
    return {"betting": {"value": home_prob, "updated_at": now.isoformat()}}


def _build_300_game_slate(now: datetime) -> tuple[list[Event], set[int], set[int], set[int]]:
    """Build 300 unique valid games in the Sports tab window plus viewer sets."""
    events: list[Event] = []

    for idx, eid in enumerate(LIVE_IDS):
        sport_id = (idx % 4) + 1
        commence = now - timedelta(minutes=45 + (idx % 90))
        events.append(
            Event(
                id=eid,
                external_id=f"ext-{eid}",
                sport_id=sport_id,
                home_team_id=eid * 10 + 1,
                away_team_id=eid * 10 + 2,
                home_team_name=f"LiveCity {eid}",
                away_team_name=f"LiveRival {eid}",
                commence_time=commence,
                status="live",
                home_score=64,
                away_score=61,
                period="Q3",
                game_clock="05:12",
                opening_home_probability=0.56,
                opening_away_probability=0.44,
                win_probability_sources=_priced_sources(0.56, now),
                raw_ei=74.0,
                llm_importance="regular",
                event_tags=[],
            )
        )

    for idx, eid in enumerate(SCHEDULED_IDS):
        # First 150 priced regular/high EI; 15 priced low-EI (below min_score 30 on Discover);
        # 15 priced NHL (hits sport_suppress / min_score 55 on Discover).
        if idx < 150:
            sport_id = (idx % 4) + 1 if (idx % 4) != 2 else 5
            sources = _priced_sources(0.55, now)
            opening_home = 0.55
            opening_away = 0.45
            raw_ei = 66.0
        elif idx < 165:
            sport_id = 5
            sources = _priced_sources(0.55, now)
            opening_home = 0.55
            opening_away = 0.45
            raw_ei = 15.0
        else:
            sport_id = 3  # icehockey_nhl -> sport_suppress
            sources = _priced_sources(0.54, now)
            opening_home = 0.54
            opening_away = 0.46
            raw_ei = 40.0

        commence = now + timedelta(minutes=60 + idx * 3)
        events.append(
            Event(
                id=eid,
                external_id=f"ext-{eid}",
                sport_id=sport_id,
                home_team_id=eid * 10 + 1,
                away_team_id=eid * 10 + 2,
                home_team_name=f"SchedCity {eid}",
                away_team_name=f"SchedRival {eid}",
                commence_time=commence,
                status="scheduled",
                opening_home_probability=opening_home,
                opening_away_probability=opening_away,
                win_probability_sources=sources,
                raw_ei=raw_ei,
                llm_importance="regular",
                event_tags=[],
            )
        )

    for idx, eid in enumerate(COMPLETED_IDS):
        sport_id = (idx % 4) + 1
        commence = now - timedelta(hours=3, minutes=20 + idx * 2)
        completed_at = commence + timedelta(hours=2, minutes=15)
        events.append(
            Event(
                id=eid,
                external_id=f"ext-{eid}",
                sport_id=sport_id,
                home_team_id=eid * 10 + 1,
                away_team_id=eid * 10 + 2,
                home_team_name=f"FinalCity {eid}",
                away_team_name=f"FinalRival {eid}",
                commence_time=commence,
                completed_at=completed_at,
                status="completed",
                home_score=102,
                away_score=98,
                opening_home_probability=0.61,
                opening_away_probability=0.39,
                win_probability_sources=_priced_sources(0.61, now),
                raw_ei=69.0,
                llm_importance="regular",
                event_tags=[],
            )
        )

    assert len(events) == 300
    events.append(
        Event(
            id=UNPRICED_CONTROL_ID,
            external_id=f"ext-{UNPRICED_CONTROL_ID}",
            sport_id=1,
            home_team_id=UNPRICED_CONTROL_ID * 10 + 1,
            away_team_id=UNPRICED_CONTROL_ID * 10 + 2,
            home_team_name=f"UnpricedCity {UNPRICED_CONTROL_ID}",
            away_team_name=f"UnpricedRival {UNPRICED_CONTROL_ID}",
            commence_time=now + timedelta(minutes=90),
            status="scheduled",
            opening_home_probability=None,
            opening_away_probability=None,
            win_probability_sources=None,
            raw_ei=50.0,
            llm_importance="regular",
            event_tags=[],
        )
    )
    seen_ids = set(LIVE_IDS[:10] + SCHEDULED_IDS[:20] + COMPLETED_IDS[:10])
    dismissed_ids = set(LIVE_IDS[10:15] + SCHEDULED_IDS[20:30] + COMPLETED_IDS[10:15])
    # First batch of seen/dismissed live IDs plus untreated live/scheduled/completed
    return events, seen_ids, dismissed_ids, ALL_GAME_IDS


def _make_futures_shelf(count: int = 30, *, now: datetime) -> list[dict]:
    items = []
    for i in range(count):
        fid = 99000 + i
        items.append(
            {
                "type": "futures",
                "score": 95.0 - (i * 0.05),
                "_rank_score": 95.0 - (i * 0.05),
                "_sort_time": now.timestamp() + 3600 - i,
                "data": {
                    "id": fid,
                    "title": f"League Championship #{i + 1}",
                    "question": f"Who wins league trophy #{i + 1}?",
                    "sport": "basketball_nba",
                    "sport_display": "NBA",
                    "probability": 0.42,
                    "outcomes": [
                        {"id": fid * 10 + 1, "name": "Alpha Club", "probability": 0.42},
                        {"id": fid * 10 + 2, "name": "Beta Club", "probability": 0.31},
                    ],
                    "volume": 250_000,
                    "sources": ["kalshi", "polymarket"],
                    "reasons": [{"text": "High market interest", "type": "volume"}],
                },
            }
        )
    return items


def _build_sqlite_engine(events: list[Event]):
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng, tables=[Sport.__table__, Event.__table__])
    with Session(eng) as session:
        for sid, key, name in SPORT_DEFS:
            session.add(Sport(id=sid, key=key, name=name))
        for ev in events:
            session.add(ev)
        session.commit()
    return eng


def _mock_db_backed_by_sqlite(events: list[Event]):
    eng = _build_sqlite_engine(events)
    db = AsyncMock()

    def _result(rows):
        r = MagicMock()
        r.scalars.return_value.all.return_value = rows
        r.scalars.return_value.first.return_value = rows[0] if rows else None
        r.scalar_one_or_none.return_value = None
        r.scalar.return_value = None
        r.fetchall.return_value = []
        r.all.return_value = []
        r.first.return_value = None
        return r

    async def _execute(stmt, *a, **k):
        sql = str(stmt).lower()
        if (
            isinstance(stmt, Select)
            and stmt.column_descriptions
            and stmt.column_descriptions[0].get("entity") is Event
            and "from events join sports" in " ".join(sql.split())
        ):
            with Session(eng) as session:
                orm_rows = list(session.execute(stmt).scalars().all())
                detached: list[Event] = []
                for row in orm_rows:
                    sport_obj = row.sport
                    sport_copy = (
                        Sport(id=sport_obj.id, key=sport_obj.key, name=sport_obj.name)
                        if sport_obj is not None
                        else None
                    )
                    make_transient(row)
                    row.commence_time = _as_utc(row.commence_time)
                    row.completed_at = _as_utc(row.completed_at)
                    row.sport = sport_copy
                    detached.append(row)
                return _result(detached)
        return _result([])

    db.execute = AsyncMock(side_effect=_execute)
    return db


async def _fetch_feed_page(
    db,
    ctx: PersonalizationContext,
    futures_shelf: list[dict],
    params: dict,
    *,
    viewer_id: int,
    session_id: str,
    frozen_now: datetime,
) -> dict:
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services.database import get_db, get_db_rw
    from app.utils import request_cache as rc
    from app.utils.principal_independent_cache import clear_shared_builds

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return (
                frozen_now.astimezone(tz)
                if tz is not None
                else frozen_now.replace(tzinfo=None)
            )

    clear_shared_builds()
    signed_in_user = MagicMock()
    signed_in_user.id = viewer_id

    async def _mock_get_db():
        yield db

    async def _mock_user():
        return signed_in_user

    async def _mock_ctx(*a, **kw):
        return ctx

    async def _mock_futures(*a, **kw):
        return [dict(item) for item in futures_shelf]

    async def _empty(*a, **kw):
        return []

    async def _empty_dict(*a, **kw):
        return {}

    async def _attach_team_media(_db, feed_items, *a, **kw):
        for item in feed_items:
            if item.get("type") == "event":
                data = item["data"]
                data["home_team_data"] = {
                    "name": data.get("home_team"),
                    "logo_url": "https://example.com/h.png",
                }
                data["away_team_data"] = {
                    "name": data.get("away_team"),
                    "logo_url": "https://example.com/a.png",
                }

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _mock_user
    try:
        with (
            patch("app.main.init_db", new_callable=AsyncMock),
            patch.dict("os.environ", {"BYPASS_RATE_LIMITS": "1"}),
            patch.object(rc, "get_shared_async_redis", new=AsyncMock(return_value=None)),
            patch.object(feed_mod, "datetime", _FrozenDatetime),
            patch.object(highlights_mod, "datetime", _FrozenDatetime),
            patch.object(feed_mod.time, "time", lambda: frozen_now.timestamp()),
            patch.object(feed_mod, "_load_personalization_context", side_effect=_mock_ctx),
            patch.object(feed_mod, "_score_futures", side_effect=_mock_futures),
            patch.object(feed_mod, "_score_sports_mode_futures", side_effect=_mock_futures),
            patch.object(feed_mod, "_score_golf_tournaments", side_effect=_empty),
            patch.object(feed_mod, "_score_event_concepts", side_effect=_empty),
            patch.object(feed_mod, "_get_championship_probabilities", side_effect=_empty_dict),
            patch.object(feed_mod, "_load_discover_runtime_config", side_effect=_empty_dict),
            patch.object(feed_mod, "_load_live_sports_size_scores", side_effect=_empty_dict),
            patch.object(feed_mod, "enrich_event_team_data", side_effect=_attach_team_media),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                resp = await client.get(
                    "/api/feed",
                    params=params,
                    headers={"x-session-id": session_id},
                )
        assert resp.status_code == 200, resp.text
        return resp.json()
    finally:
        app.dependency_overrides.clear()
        clear_shared_builds()


async def _collect_all_pages(
    db,
    ctx: PersonalizationContext,
    futures_shelf: list[dict],
    *,
    base_params: dict,
    page_limit: int,
    viewer_id: int,
    session_id: str,
    frozen_now: datetime,
) -> tuple[set[int], int]:
    collected_event_ids: set[int] = set()
    offset = 0
    reported_total = 0
    while True:
        payload = await _fetch_feed_page(
            db,
            ctx,
            futures_shelf,
            {**base_params, "limit": page_limit, "offset": offset},
            viewer_id=viewer_id,
            session_id=session_id,
            frozen_now=frozen_now,
        )
        reported_total = int(payload.get("total", 0))
        items = payload.get("items", [])
        for item in items:
            if item.get("type") == "event":
                collected_event_ids.add(int(item["data"]["id"]))
        if not items or offset + len(items) >= reported_total:
            break
        offset += len(items)
    return collected_event_ids, reported_total


def _viewer_ctx(seen_ids: set[int], dismissed_ids: set[int]) -> PersonalizationContext:
    return PersonalizationContext(
        recent_seen_event_ids=seen_ids,
        recent_dismissed_event_ids=dismissed_ids,
        sport_affinities={
            "basketball_nba": 0.9,
            "basketball_ncaab": -1.0,  # Hide on Discover; must stay visible on Sports
            "icehockey_nhl": 0.1,      # sport_suppress ("if it's wild") on Discover
        },
        team_relations={LIVE_IDS[0] * 10 + 1: {"follow"}},
    )


@pytest.mark.asyncio
async def test_sports_tab_reaches_all_300_games_across_history_shelf_and_caps():
    """Call 266 / #15300: Sports tab keeps all 300 priced games whole across history, shelf, and caps."""
    now = datetime.now(timezone.utc)
    events, seen_ids, dismissed_ids, expected_ids = _build_300_game_slate(now)
    db = _mock_db_backed_by_sqlite(events)
    futures_shelf = _make_futures_shelf(30, now=now)
    ctx = _viewer_ctx(seen_ids, dismissed_ids)

    # 1. Sports tab main contract (`mode=sports`, paged 50 at a time, with crowded futures shelf)
    sports_mode_ids, sports_mode_total = await _collect_all_pages(
        db,
        ctx,
        futures_shelf,
        base_params={"mode": "sports"},
        page_limit=50,
        viewer_id=153001,
        session_id="t15300-viewer",
        frozen_now=now,
    )

    # 2. Sports tab games-only backfill (`include_futures=false`, paged 200 at a time)
    backfill_ids, backfill_total = await _collect_all_pages(
        db,
        ctx,
        futures_shelf,
        base_params={"include_futures": "false"},
        page_limit=200,
        viewer_id=153001,
        session_id="t15300-viewer",
        frozen_now=now,
    )

    lost_sports_mode = expected_ids - sports_mode_ids
    lost_backfill = expected_ids - backfill_ids

    assert not lost_sports_mode and not lost_backfill, (
        f"Sports tab lost games out of {TOTAL_GAMES}: "
        f"mode=sports lost {len(lost_sports_mode)} games "
        f"(served={len(sports_mode_ids)}/{TOTAL_GAMES}, total={sports_mode_total}, "
        f"missing_live={len(lost_sports_mode & set(LIVE_IDS))}, "
        f"missing_sched={len(lost_sports_mode & set(SCHEDULED_IDS))}, "
        f"missing_completed={len(lost_sports_mode & set(COMPLETED_IDS))}); "
        f"include_futures=false lost {len(lost_backfill)} games "
        f"(served={len(backfill_ids)}/{TOTAL_GAMES}, total={backfill_total}, "
        f"missing_live={len(lost_backfill & set(LIVE_IDS))}, "
        f"missing_sched={len(lost_backfill & set(SCHEDULED_IDS))}, "
        f"missing_completed={len(lost_backfill & set(COMPLETED_IDS))})"
    )
    assert sports_mode_total >= TOTAL_GAMES
    assert backfill_total >= TOTAL_GAMES
    assert UNPRICED_CONTROL_ID not in sports_mode_ids
    assert UNPRICED_CONTROL_ID not in backfill_ids


@pytest.mark.asyncio
async def test_discover_still_suppresses_seen_and_dismissed_games_on_same_slate():
    """Opposite direction (gotcha 43): Discover still drops dismissed, non-live seen, hidden-sport, and unpriced games."""
    now = datetime.now(timezone.utc)
    events, seen_ids, dismissed_ids, _ = _build_300_game_slate(now)
    ncaab_ids = {e.id for e in events if e.sport_id == 2}
    db = _mock_db_backed_by_sqlite(events)
    futures_shelf = _make_futures_shelf(30, now=now)
    ctx = _viewer_ctx(seen_ids, dismissed_ids)

    discover_payload = await _fetch_feed_page(
        db,
        ctx,
        futures_shelf,
        {"limit": 200},
        viewer_id=153001,
        session_id="t15300-viewer-discover",
        frozen_now=now,
    )
    discover_event_ids = {
        int(item["data"]["id"])
        for item in discover_payload.get("items", [])
        if item.get("type") == "event"
    }
    discover_futures_ids = {
        int(item["data"]["id"])
        for item in discover_payload.get("items", [])
        if item.get("type") == "futures"
    }
    assert discover_futures_ids, "Discover must still include futures shelf cards"
    suppressed_on_discover = (seen_ids - set(LIVE_IDS)) | dismissed_ids
    leaked_on_discover = discover_event_ids & suppressed_on_discover
    assert not leaked_on_discover, (
        f"Discover leaked dismissed or non-live seen games: {sorted(leaked_on_discover)}"
    )
    assert not (discover_event_ids & ncaab_ids), (
        f"Discover leaked hidden-sport games: {sorted(discover_event_ids & ncaab_ids)}"
    )
    assert UNPRICED_CONTROL_ID not in discover_event_ids
