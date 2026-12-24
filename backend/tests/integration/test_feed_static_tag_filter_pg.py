"""The static tag filter, executed by a REAL PostgreSQL through asyncpg.

## Why a real server is the only witness

`/api/feed?tags=["sport:soccer"]` served zero events and zero futures for every
static tag in every namespace, from the day tag filtering was written. The
predicate was built as::

    Event.event_tags.op("@>")(cast(json.dumps(["sport:soccer"]), JSONB))

`cast()` over a bare Python value types the bind as the cast target, and
``JSONB``'s bind processor serializes it — a second time. The wire value became
the JSON *string* ``'"[\\"sport:soccer\\"]"'`` instead of the JSON *array*
``'["sport:soccer"]'``, and PostgreSQL answered `false` to every containment
test. No exception, no warning, no log line: `@>` is total on well-formed JSONB.

Nothing without a real server and a real driver could see it. The generated SQL
differs by one token (`$1::JSONB` vs `$1::VARCHAR`) and the *broken* one is the
one that reads correctly. Session doubles never run a bind processor at all.

The cheap halves live in `tests/test_jsonb_containment_bind.py` (the wire value)
and `tests/test_feed_static_tag_filter_reaches_sql.py` (the predicate is on the
production code path). This file is the oracle: it asserts that rows come back.

Opt-in on ``SEARCH_TEST_DATABASE_URL``, following the other bind contracts —
CI's ``search-recall`` job provides a Postgres 15 service.
"""

import os
from datetime import datetime, timedelta, timezone

import pytest

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL to run the real-Postgres static tag "
            "filter contract (CI job `search-recall` provides one)"
        ),
    ),
    pytest.mark.asyncio,
]


@pytest.fixture
async def pg_session():
    """Real Postgres, real schema, real asyncpg type coercion.

    Function-scoped: ``pytest.ini`` leaves ``asyncio_default_fixture_loop_scope``
    unset, so a module-scoped async fixture would outlive the event loop that
    created its engine.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401 — registers every table on Base
    from app.services.database import Base

    engine = create_async_engine(DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session

    await engine.dispose()


async def _seed_tagged_rows(session):
    """One soccer event and one soccer futures market, each carrying its tag.

    Raw `text()` INSERTs deliberately — this gate exists to exercise the
    driver's own type coercion on the way OUT, and the rows on the way in are
    written the same way the production writers write them.
    """
    from sqlalchemy import text

    now = datetime.now(timezone.utc)

    sport_id = (
        await session.execute(
            text(
                """
                INSERT INTO sports (key, name, active)
                VALUES ('soccer_epl', 'EPL', TRUE)
                RETURNING id
                """
            )
        )
    ).scalar()

    event_id = (
        await session.execute(
            text(
                """
                INSERT INTO events
                    (sport_id, home_team_name, away_team_name, commence_time,
                     status, event_tags)
                VALUES
                    (:sid, 'Bournemouth', 'Everton', :ct, 'scheduled',
                     CAST(:tags AS jsonb))
                RETURNING id
                """
            ),
            {
                "sid": sport_id,
                "ct": now + timedelta(hours=3),
                "tags": '["sport:soccer", "tier:1"]',
            },
        )
    ).scalar()

    market_id = (
        await session.execute(
            text(
                """
                INSERT INTO futures_markets
                    (name, source, category, mutually_exclusive, status,
                     resolution_date, external_id, llm_sport_category,
                     market_tags)
                VALUES
                    ('Premier League Winner', 'kalshi', 'championship', TRUE,
                     'open', :rd, 'PGTAGCONTRACT-EPL', 'soccer',
                     CAST(:tags AS jsonb))
                RETURNING id
                """
            ),
            {"rd": now + timedelta(days=60), "tags": '["sport:soccer", "tier:1"]'},
        )
    ).scalar()

    await session.commit()
    return sport_id, event_id, market_id


class TestContainmentActuallyMatchesRows:
    """The assertion the whole defect turns on: `@>` must return the row."""

    async def test_the_helper_finds_a_tagged_event(self, pg_session):
        from sqlalchemy import select

        from app.models.models import Event
        from app.utils.jsonb_containment import jsonb_contains

        _sid, event_id, _mid = await _seed_tagged_rows(pg_session)

        rows = (
            await pg_session.execute(
                select(Event.id).where(
                    jsonb_contains(Event.event_tags, ["sport:soccer"])
                )
            )
        ).scalars().all()

        assert rows == [event_id]

    async def test_the_helper_finds_a_tagged_futures_market(self, pg_session):
        from sqlalchemy import select

        from app.models.models import FuturesMarket
        from app.utils.jsonb_containment import jsonb_contains

        _sid, _eid, market_id = await _seed_tagged_rows(pg_session)

        rows = (
            await pg_session.execute(
                select(FuturesMarket.id).where(
                    jsonb_contains(FuturesMarket.market_tags, ["sport:soccer"])
                )
            )
        ).scalars().all()

        assert rows == [market_id]

    async def test_the_broken_spelling_returns_nothing_on_the_same_row(
        self, pg_session
    ):
        """Pin the defect against the live server, so the premise stays proven.

        Same row, same operator, same column — only the bind differs, and the
        broken bind finds nothing. If this ever starts returning the row, the
        double-encoding has been fixed upstream and this whole family of guards
        can be reconsidered.
        """
        import json

        from sqlalchemy import cast, select
        from sqlalchemy.dialects.postgresql import JSONB

        from app.models.models import Event

        await _seed_tagged_rows(pg_session)

        rows = (
            await pg_session.execute(
                select(Event.id).where(
                    Event.event_tags.op("@>")(
                        cast(json.dumps(["sport:soccer"]), JSONB)
                    )
                )
            )
        ).scalars().all()

        assert rows == []

    async def test_a_tag_that_is_not_present_still_matches_nothing(self, pg_session):
        """The fix must not turn containment into a no-op that matches everything."""
        from sqlalchemy import select

        from app.models.models import Event
        from app.utils.jsonb_containment import jsonb_contains

        await _seed_tagged_rows(pg_session)

        rows = (
            await pg_session.execute(
                select(Event.id).where(
                    jsonb_contains(Event.event_tags, ["sport:basketball"])
                )
            )
        ).scalars().all()

        assert rows == []

    async def test_multi_tag_containment_is_conjunctive(self, pg_session):
        """`@>` on an array means "carries ALL of these", and must keep meaning it."""
        from sqlalchemy import select

        from app.models.models import Event
        from app.utils.jsonb_containment import jsonb_contains

        _sid, event_id, _mid = await _seed_tagged_rows(pg_session)

        both = (
            await pg_session.execute(
                select(Event.id).where(
                    jsonb_contains(Event.event_tags, ["sport:soccer", "tier:1"])
                )
            )
        ).scalars().all()
        assert both == [event_id]

        one_absent = (
            await pg_session.execute(
                select(Event.id).where(
                    jsonb_contains(Event.event_tags, ["sport:soccer", "tier:4"])
                )
            )
        ).scalars().all()
        assert one_absent == []


class TestTheProductionBuildersFindTheRows:
    """End of the chain: the real pool queries, run by the real server."""

    async def test_the_futures_pool_specs_return_the_tagged_market(self, pg_session):
        import app.routes.feed as feed_mod

        _sid, _eid, market_id = await _seed_tagged_rows(pg_session)
        now = datetime.now(timezone.utc)

        _filters, specs = feed_mod._discover_candidate_pool_specs(
            now, None, ["sport:soccer"]
        )

        found = set()
        for _name, query, limit in specs:
            ids = (await pg_session.execute(query.limit(limit))).scalars().all()
            found.update(ids)

        assert market_id in found, (
            "no Discover futures pool returned the tagged market — a "
            "tag-filtered feed request serves an empty page"
        )

    async def test_the_pools_exclude_a_market_without_the_tag(self, pg_session):
        """The filter must still filter."""
        import app.routes.feed as feed_mod

        _sid, _eid, market_id = await _seed_tagged_rows(pg_session)
        now = datetime.now(timezone.utc)

        _filters, specs = feed_mod._discover_candidate_pool_specs(
            now, None, ["sport:basketball"]
        )

        found = set()
        for _name, query, limit in specs:
            ids = (await pg_session.execute(query.limit(limit))).scalars().all()
            found.update(ids)

        assert market_id not in found


# ---------------------------------------------------------------------------
# #13081: correlated pin candidate queries + newest-live kickoff cap
#
# Lives in this `run-12612-pg-gates.sh` file rather than
# `test_push_devices_177a_pg.py` because `db_177a_push_devices_without_an_account`
# asserts an exact `13 passed` count in `.github/workflows/ci.yml` and server
# PRs keep `.github/` untouched (`523: B`). `pg_13081` creates and drops its own
# random disposable schema so these tests stay completely isolated from
# `pg_session`.
# ---------------------------------------------------------------------------


def _url_13081():
    from sqlalchemy.engine import make_url

    url = make_url(DB_URL)
    assert url.get_backend_name() == "postgresql", "PostgreSQL gate requires PostgreSQL"
    assert url.database == "bl_searchtest", "Only the hosted disposable test database is permitted"
    return url


@pytest.fixture
async def pg_13081():
    from uuid import uuid4

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.models.activitykit import ActivityKitRegistration
    from app.models.activitykit_delivery import ActivityKitDelivery
    from app.models.models import UserPin
    from app.models.push_device import PushDevice

    url = _url_13081()
    schema = "push_devices_13081_" + uuid4().hex
    admin = create_async_engine(url)
    engine = None
    try:
        async with admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE users(id INTEGER PRIMARY KEY)"))
            await conn.execute(
                text(
                    "CREATE TABLE events("
                    "id INTEGER PRIMARY KEY, sport_id INTEGER, "
                    "home_team_name TEXT, away_team_name TEXT, "
                    "commence_time TIMESTAMPTZ, completed_at TIMESTAMPTZ, status TEXT)"
                )
            )
            await conn.execute(text("INSERT INTO users (id) VALUES (1), (2)"))
            await conn.run_sync(PushDevice.__table__.create)
            await conn.run_sync(ActivityKitRegistration.__table__.create)
            await conn.run_sync(ActivityKitDelivery.__table__.create)
            await conn.run_sync(UserPin.__table__.create)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        if engine is not None:
            await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin.dispose()


async def _seed_device_13081(pg_13081, **row):
    from uuid import uuid4

    from sqlalchemy import insert

    from app.models.push_device import PushDevice

    device = row.pop("device_id", None) or uuid4()
    values = {
        "device_id": device,
        "secret_hash": "a" * 64,
        "platform": "ios",
        "apns_env": "production",
        "pinned_event_ids": [],
        "pinned_market_ids": [],
        **row,
    }
    async with pg_13081() as db:
        await db.execute(insert(PushDevice.__table__).values(**values))
        await db.commit()
    return device


async def _seed_events_13081(db, rows: list[dict]) -> None:
    from sqlalchemy import text

    payload = [
        {"completed_at": None, **row}
        for row in rows
    ]
    await db.execute(
        text(
            "INSERT INTO events "
            "(id, sport_id, home_team_name, away_team_name, commence_time, completed_at, status) "
            "VALUES (:id, 1, 'Home', 'Away', :commence_time, :completed_at, :status)"
        ),
        payload,
    )


async def test_13081_kickoff_query_excludes_unpinned_games_when_device_holds_unrelated_user_pin(pg_13081):
    from sqlalchemy import insert

    from app.models.models import UserPin
    from app.services.activitykit_start_dispatch import find_kickoff_event_candidates

    now = datetime.now(timezone.utc)
    # Signed-in phone A holds ONLY an unrelated pin (event 100).
    await _seed_device_13081(pg_13081, user_id=1, la_start_token="31" * 32, pinned_event_ids=[])
    # Signed-in phone B pins 101 via user_pins; phone C pins 103 directly. Game 102 is unpinned.
    await _seed_device_13081(pg_13081, user_id=2, la_start_token="34" * 32, pinned_event_ids=[])
    await _seed_device_13081(pg_13081, user_id=None, la_start_token="35" * 32, pinned_event_ids=[103])
    async with pg_13081() as db:
        await _seed_events_13081(
            db,
            [
                {"id": 100, "commence_time": now - timedelta(days=1), "status": "completed"},
                {"id": 101, "commence_time": now - timedelta(minutes=3), "status": "live"},
                {"id": 102, "commence_time": now - timedelta(minutes=2), "status": "live"},
                {"id": 103, "commence_time": now - timedelta(minutes=1), "status": "live"},
            ],
        )
        await db.execute(insert(UserPin.__table__).values(user_id=1, pin_type="event", target_id=100))
        await db.execute(insert(UserPin.__table__).values(user_id=2, pin_type="event", target_id=101))
        await db.commit()
        ids, matched = await find_kickoff_event_candidates(db, now=now)
    assert ids == [103, 101]
    assert matched == 2


async def test_14347_tip_off_query_finds_only_pinned_games_that_are_about_to_start_or_just_should_have(pg_13081):
    from sqlalchemy import insert

    from app.models.models import UserPin
    from app.services.activitykit_start_dispatch import refresh_games_at_tip_off

    now = datetime(2001, 10, 15, 23, 0, tzinfo=timezone.utc)
    await _seed_device_13081(pg_13081, user_id=2, la_start_token="34" * 32, pinned_event_ids=[])
    await _seed_device_13081(
        pg_13081, user_id=None, la_start_token="35" * 32, pinned_event_ids=[302, 303, 304, 305, 306]
    )
    # A phone that cannot start a card does not count.
    await _seed_device_13081(pg_13081, user_id=None, pinned_event_ids=[307])
    minutes = timedelta(minutes=1)
    async with pg_13081() as db:
        await _seed_events_13081(
            db,
            [
                {"id": 301, "commence_time": now - 1 * minutes, "status": "scheduled"},
                {"id": 302, "commence_time": now + 2 * minutes, "status": "scheduled"},
                {"id": 303, "commence_time": now + 3 * minutes, "status": "scheduled"},
                {"id": 304, "commence_time": now - 15 * minutes, "status": "scheduled"},
                {"id": 305, "commence_time": now - 16 * minutes, "status": "scheduled"},
                {"id": 306, "commence_time": now - 1 * minutes, "status": "live"},
                {"id": 307, "commence_time": now, "status": "scheduled"},
                {"id": 308, "commence_time": now, "status": "scheduled"},
            ],
        )
        await db.execute(insert(UserPin.__table__).values(user_id=2, pin_type="event", target_id=301))
        await db.commit()

    asked = []

    async def ask(event_ids):
        asked.append(event_ids)
        return {}

    assert await refresh_games_at_tip_off(pg_13081, ask, now=now) == 3
    assert asked == [[302, 301, 304]]


async def test_13081_live_alert_query_excludes_unpinned_games_when_device_holds_unrelated_user_pin(pg_13081):
    from sqlalchemy import insert

    from app.models.models import UserPin
    from app.services.game_alerts_dispatch import find_live_alert_event_ids

    now = datetime.now(timezone.utc)
    await _seed_device_13081(pg_13081, user_id=1, notification_token="32" * 32, pinned_event_ids=[])
    await _seed_device_13081(pg_13081, user_id=2, notification_token="36" * 32, pinned_event_ids=[])
    await _seed_device_13081(pg_13081, user_id=None, notification_token="37" * 32, pinned_event_ids=[103])
    async with pg_13081() as db:
        await _seed_events_13081(
            db,
            [
                {"id": 100, "commence_time": now - timedelta(days=1), "status": "completed"},
                {"id": 101, "commence_time": now - timedelta(minutes=3), "status": "live"},
                {"id": 102, "commence_time": now - timedelta(minutes=2), "status": "live"},
                {"id": 103, "commence_time": now - timedelta(minutes=1), "status": "live"},
            ],
        )
        await db.execute(insert(UserPin.__table__).values(user_id=1, pin_type="event", target_id=100))
        await db.execute(insert(UserPin.__table__).values(user_id=2, pin_type="event", target_id=101))
        await db.commit()
        ids = await find_live_alert_event_ids(db, now=now)
    assert ids == [101, 103]


async def test_13081_final_alert_query_excludes_unpinned_games_when_device_holds_unrelated_user_pin(pg_13081):
    from sqlalchemy import insert

    from app.models.models import UserPin
    from app.services.game_alerts_dispatch import find_final_alert_event_ids

    now = datetime.now(timezone.utc)
    await _seed_device_13081(pg_13081, user_id=1, notification_token="33" * 32, pinned_event_ids=[])
    await _seed_device_13081(pg_13081, user_id=2, notification_token="38" * 32, pinned_event_ids=[])
    await _seed_device_13081(pg_13081, user_id=None, notification_token="39" * 32, pinned_event_ids=[203])
    async with pg_13081() as db:
        await _seed_events_13081(
            db,
            [
                {"id": 200, "commence_time": now - timedelta(minutes=10), "status": "live"},
                {"id": 201, "commence_time": now - timedelta(hours=3), "completed_at": now - timedelta(minutes=5), "status": "completed"},
                {"id": 202, "commence_time": now - timedelta(hours=3), "completed_at": now - timedelta(minutes=3), "status": "completed"},
                {"id": 203, "commence_time": now - timedelta(hours=3), "completed_at": now - timedelta(minutes=1), "status": "completed"},
            ],
        )
        await db.execute(insert(UserPin.__table__).values(user_id=1, pin_type="event", target_id=200))
        await db.execute(insert(UserPin.__table__).values(user_id=2, pin_type="event", target_id=201))
        await db.commit()
        ids = await find_final_alert_event_ids(db, now=now)
    assert ids == [201, 203]


async def test_14245_a_pass_that_is_cut_counts_every_pinned_game(pg_13081):
    from app.services.game_alerts_dispatch import MAX_EVENTS_PER_BEAT, dispatch_game_alerts
    from tests.test_game_alerts_13081 import _event_detail, _MemoryDedup, _RecordingPool

    now = datetime.now(timezone.utc)
    live, final = range(1, MAX_EVENTS_PER_BEAT + 8), range(201, 201 + MAX_EVENTS_PER_BEAT + 2)
    await _seed_device_13081(
        pg_13081, notification_token="51" * 32, pinned_event_ids=[*live, *final]
    )
    async with pg_13081() as db:
        await _seed_events_13081(
            db,
            # The last live game and the last final are pinned by nobody.
            [{"id": n, "commence_time": now - timedelta(minutes=30, seconds=n), "status": "live"}
             for n in [*live, 199]]
            + [{"id": n, "commence_time": now - timedelta(hours=3),
                "completed_at": now - timedelta(minutes=5), "status": "completed"}
               for n in [*final, 399]],
        )
        await db.commit()

    async def quiet_game(_db, event_id):
        return _event_detail(event_id=event_id, period="2nd Quarter")

    async def token():
        return "unused"

    summary = await dispatch_game_alerts(
        pg_13081, _RecordingPool(), token, _MemoryDedup(bootstrapped=True),
        now=now, detail_reader=quiet_game,
    )

    assert (summary.live_events_matched, summary.live_events_scanned) == (len(live), MAX_EVENTS_PER_BEAT)
    assert (summary.final_events_matched, summary.final_events_scanned) == (len(final), MAX_EVENTS_PER_BEAT)
    assert summary.as_dict()["terminal"] == "partial"


async def test_13081_kickoff_serves_newest_live_game_when_more_than_50_truly_pinned_and_stays_bounded(pg_13081):
    from sqlalchemy import insert

    from app.models.models import UserPin
    from app.services.activitykit_apns import APNsResult
    from app.services.activitykit_start_dispatch import (
        DEDUP_TTL_SECONDS,
        dispatch_kickoff_starts,
        find_kickoff_event_candidates,
    )

    now = datetime.now(timezone.utc)
    direct_ids = [eid for eid in range(1001, 1056) if eid % 2 == 1]
    account_ids = [eid for eid in range(1001, 1056) if eid % 2 == 0]
    await _seed_device_13081(
        pg_13081,
        la_start_token="41" * 32,
        app_version="1.0.8",
        os_major=18,
        pinned_event_ids=direct_ids,
    )
    await _seed_device_13081(
        pg_13081,
        user_id=2,
        la_start_token="42" * 32,
        app_version="1.0.8",
        os_major=18,
        pinned_event_ids=[],
    )

    async with pg_13081() as db:
        await _seed_events_13081(
            db,
            [
                {"id": eid, "commence_time": now - timedelta(minutes=56 - i), "status": "live"}
                for i, eid in enumerate(range(1001, 1056))
            ]
            + [
                {"id": eid, "commence_time": now - timedelta(seconds=10 - i), "status": "live"}
                for i, eid in enumerate(range(2001, 2011))
            ],
        )
        await db.execute(
            insert(UserPin.__table__),
            [{"user_id": 2, "pin_type": "event", "target_id": eid} for eid in account_ids],
        )
        await db.commit()

        ids, matched = await find_kickoff_event_candidates(db, now=now, limit=50)

    assert matched == 55
    assert len(ids) == 50
    assert ids[0] == 1055
    assert ids[-1] == 1006
    assert set(ids).isdisjoint(range(1001, 1006))
    assert set(ids).isdisjoint(range(2001, 2011))

    class _FakeMemDedup:
        async def claim(self, event_id, device_id, ttl_seconds):
            assert ttl_seconds == DEDUP_TTL_SECONDS
            return True

        async def release(self, event_id, device_id):
            pass

    class _FakeTransport:
        def __init__(self):
            self.sent = 0

        async def send(self, command, *, activity_token: str, provider_token: str):
            self.sent += 1
            return APNsResult("accepted", "apns_accepted")

    class _FakePool:
        def __init__(self):
            self.t = _FakeTransport()

        def for_env(self, apns_env: str):
            return self.t

    seen_events: list[int] = []

    async def _detail_reader(_db, event_id: int):
        seen_events.append(event_id)
        return {
            "id": event_id,
            "home_team": "Home",
            "away_team": "Away",
            "status": "live",
            "home_score": 2,
            "away_score": 0,
            "score_observed_at": (now - timedelta(seconds=10)).isoformat(),
            "hero_probability": 0.60,
            "hero_probability_observed_at": (now - timedelta(seconds=10)).isoformat(),
        }

    async def _jwt():
        return "hdr.pay.sig"

    summary = await dispatch_kickoff_starts(
        pg_13081,
        _FakePool(),
        _jwt,
        _FakeMemDedup(),
        now=now,
        detail_reader=_detail_reader,
    )
    assert len(seen_events) == 50
    assert seen_events[0] == 1055
    assert summary.events_scanned == 50
    assert summary.events_matched == 55
    assert summary.events_truncated == 5
    assert summary.as_dict()["terminal"] == "partial"
    assert summary.accepted == 50


async def test_13081_final_alert_serves_oldest_in_window_first_and_bootstrap_newest_first(pg_13081):
    from app.services.game_alerts_dispatch import (
        find_bootstrap_final_alert_event_ids,
        find_final_alert_event_ids,
    )

    now = datetime.now(timezone.utc)
    final_ids = list(range(3001, 3056))
    await _seed_device_13081(pg_13081, notification_token="43" * 32, pinned_event_ids=final_ids)
    async with pg_13081() as db:
        await _seed_events_13081(
            db,
            [
                {
                    "id": eid,
                    "commence_time": now - timedelta(hours=3),
                    "completed_at": now - timedelta(seconds=10 * (56 - i)),
                    "status": "completed",
                }
                for i, eid in enumerate(final_ids)
            ],
        )
        await db.commit()
        normal = await find_final_alert_event_ids(db, now=now, limit=50)
        bootstrap = await find_bootstrap_final_alert_event_ids(db, now=now, limit=50)

    assert len(normal) == 50
    assert normal[0] == 3001 and normal[-1] == 3050
    assert len(bootstrap) == 50
    assert bootstrap[0] == 3055 and bootstrap[-1] == 3006
