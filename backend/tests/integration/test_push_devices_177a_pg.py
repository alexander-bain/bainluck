"""177-A / 178-B: a phone registers its pins and push tokens without an account,
on real PostgreSQL.

SHIP: a reader who pins a game gets its kickoff, big-swing and final alerts, and
the Live Activity that starts by push, without signing in.

Explicit test URL only (the hosted disposable ``bl_searchtest``), random test
schema dropped afterwards. The database-integration job names this file and
fails on any skip.
"""

import importlib.util
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import create_engine, insert, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.dependencies.auth import get_current_user, get_optional_user
from app.models.activitykit import ActivityKitRegistration
from app.models.activitykit_delivery import ActivityKitDelivery
from app.models.models import UserPin
from app.models.push_device import PushDevice
from app.routes import activitykit, devices
from app.services import push_audience as audience
from app.services.database import get_db_rw

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DB_URL,
    reason="SEARCH_TEST_DATABASE_URL required for the #177-A push-devices gate",
)
DEVICES = PushDevice.__table__
REGS = ActivityKitRegistration.__table__
SECRET = "s" * 43
OTHER_SECRET = "t" * 43
TOKEN = "ab" * 32
START = "cd" * 32
VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"


def _url():
    url = make_url(DB_URL)
    assert url.get_backend_name() == "postgresql", "PostgreSQL gate requires PostgreSQL"
    assert url.database == "bl_searchtest", "Only the hosted disposable test database is permitted"
    return url


@pytest.fixture
async def pg():
    url = _url()
    schema = "push_devices_test_" + uuid4().hex
    admin = create_async_engine(url)
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE users(id INTEGER PRIMARY KEY)"))
        await conn.execute(text("CREATE TABLE events(id INTEGER PRIMARY KEY, sport_id INTEGER, home_team_name TEXT, away_team_name TEXT, commence_time TIMESTAMPTZ, completed_at TIMESTAMPTZ, status TEXT)"))
        await conn.execute(text("INSERT INTO users (id) VALUES (1), (2)"))
        await conn.execute(text("INSERT INTO events (id, sport_id, home_team_name, away_team_name, commence_time, status) VALUES (42, 1, 'H', 'A', now(), 'scheduled'), (43, 1, 'H', 'A', now(), 'scheduled')"))
        await conn.run_sync(DEVICES.create)
        await conn.run_sync(REGS.create)
        await conn.run_sync(ActivityKitDelivery.__table__.create)
        await conn.run_sync(UserPin.__table__.create)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()
    async with admin.begin() as conn:
        await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    await admin.dispose()


@pytest.fixture
async def client(pg):
    app = FastAPI()
    app.include_router(devices.router)
    app.include_router(activitykit.router)

    async def database():
        async with pg() as session:
            yield session

    def _user(request: Request):
        uid = request.headers.get("x-test-user")
        return SimpleNamespace(id=int(uid)) if uid else None

    async def current(request: Request):
        user = _user(request)
        if user is None:
            raise HTTPException(401, "Authentication required")
        return user

    async def optional(request: Request):
        return _user(request)

    app.dependency_overrides[get_db_rw] = database
    app.dependency_overrides[get_current_user] = current
    app.dependency_overrides[get_optional_user] = optional
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


def state(**changes):
    return {
        "platform": "ios",
        "apns_env": "production",
        "notification_token": TOKEN,
        "la_start_token": START,
        "os_major": 18,
        "app_version": "1.0.8",
        "pinned_event_ids": [42, 43, 42],
        "pinned_market_ids": [7],
        **changes,
    }


async def put(client, device, body, secret=SECRET):
    return await client.put(f"/api/devices/{device}", json=body, headers={"X-Device-Secret": secret})


async def stored(pg, device):
    async with pg() as db:
        return (await db.execute(select(DEVICES).where(DEVICES.c.device_id == device))).mappings().one_or_none()


async def test_a_phone_registers_without_an_account_and_no_response_carries_a_token(client, pg):
    device = uuid4()
    first = await put(client, device, state())
    assert first.status_code == 200
    body = first.json()
    assert body["pinned_event_ids"] == [42, 43] and body["pinned_market_ids"] == [7]
    assert body["notification_token_on_file"] is True and body["la_start_token_on_file"] is True
    assert body["signed_in"] is False
    got = await client.get(f"/api/devices/{device}", headers={"X-Device-Secret": SECRET})
    for response in (first, got):
        assert TOKEN not in response.text and START not in response.text and SECRET not in response.text
    row = await stored(pg, device)
    assert row["notification_token"] == TOKEN and row["la_start_token"] == START
    assert row["secret_hash"] != SECRET and len(row["secret_hash"]) == 64
    assert row["la_start_token_at"] is not None and row["user_id"] is None


async def test_the_secret_guards_every_later_request(client, pg):
    device = uuid4()
    assert (await put(client, device, state())).status_code == 200
    changed = await put(client, device, state(pinned_event_ids=[]), secret=OTHER_SECRET)
    assert changed.status_code == 403
    assert (await stored(pg, device))["pinned_event_ids"] == [42, 43]
    assert (await client.get(f"/api/devices/{device}", headers={"X-Device-Secret": OTHER_SECRET})).status_code == 403
    assert (await client.get(f"/api/devices/{device}")).status_code == 401
    assert (await client.get(f"/api/devices/{uuid4()}", headers={"X-Device-Secret": SECRET})).status_code == 404
    assert (await client.delete(f"/api/devices/{device}", headers={"X-Device-Secret": OTHER_SECRET})).status_code == 403
    assert await stored(pg, device) is not None


async def test_a_token_that_reappears_under_a_new_id_moves_to_it(client, pg):
    old, new = uuid4(), uuid4()
    assert (await put(client, old, state())).status_code == 200
    assert (await put(client, new, state(), secret=OTHER_SECRET)).status_code == 200
    was = await stored(pg, old)
    now = await stored(pg, new)
    assert was["notification_token"] is None and was["la_start_token"] is None
    assert now["notification_token"] == TOKEN and now["la_start_token"] == START


async def test_the_kickoff_sender_finds_every_phone_that_pinned_the_game(client, pg):
    a, b, c = uuid4(), uuid4(), uuid4()
    await put(client, a, state(notification_token=None, la_start_token=None, pinned_event_ids=[42]))
    await put(client, b, state(notification_token=None, la_start_token=None, pinned_event_ids=[43, 42]))
    await put(client, c, state(notification_token=None, la_start_token=None, pinned_event_ids=[43]))
    async with pg() as db:
        found = set(
            (await db.execute(select(DEVICES.c.device_id).where(DEVICES.c.pinned_event_ids.contains([42])))).scalars()
        )
    assert found == {a, b}


async def test_the_start_token_time_is_stamped_kept_and_cleared(client, pg):
    device = uuid4()
    await put(client, device, state())
    first = (await stored(pg, device))["la_start_token_at"]
    await put(client, device, state())
    assert (await stored(pg, device))["la_start_token_at"] == first
    await put(client, device, state(la_start_token=None))
    row = await stored(pg, device)
    assert row["la_start_token"] is None and row["la_start_token_at"] is None


async def test_an_app_clip_row_never_holds_a_start_token_and_a_bad_body_echoes_nothing(client):
    clip = uuid4()
    refused = await put(client, clip, state(platform="appclip"))
    assert refused.status_code == 422 and START not in refused.text
    assert (await put(client, clip, state(platform="appclip", la_start_token=None))).status_code == 200
    too_many = await put(client, uuid4(), state(pinned_event_ids=list(range(1, 202))))
    assert too_many.status_code == 422
    bad = await put(client, uuid4(), state(notification_token="zz" + TOKEN))
    assert bad.status_code == 422 and TOKEN not in bad.text


async def test_a_phone_owns_its_live_activity_and_forgetting_the_phone_ends_it(client, pg):
    device = uuid4()
    await put(client, device, state())
    headers = {"X-Device-Id": str(device), "X-Device-Secret": SECRET}
    registration = {"event_id": 42, "expected_version": 0, "mutation_id": str(uuid4()), "push_token": "ef" * 32}
    made = await client.put("/api/activitykit/registrations/activity-a", json=registration, headers=headers)
    assert made.status_code == 200, made.text
    async with pg() as db:
        row = (await db.execute(select(REGS).where(REGS.c.activity_id == "activity-a"))).mappings().one()
    assert row["device_id"] == device and row["user_id"] is None
    assert (await client.get("/api/activitykit/registrations/activity-a", headers=headers)).status_code == 200
    other = uuid4()
    await put(client, other, state(notification_token=None, la_start_token=None), secret=OTHER_SECRET)
    stranger = {"X-Device-Id": str(other), "X-Device-Secret": OTHER_SECRET}
    assert (await client.get("/api/activitykit/registrations/activity-a", headers=stranger)).status_code == 404
    wrong = {"X-Device-Id": str(device), "X-Device-Secret": OTHER_SECRET}
    assert (await client.get("/api/activitykit/registrations/activity-a", headers=wrong)).status_code == 403
    assert (await client.get("/api/activitykit/registrations/activity-a")).status_code == 401
    gone = await client.delete(f"/api/devices/{device}", headers={"X-Device-Secret": SECRET})
    assert gone.status_code == 204
    assert await stored(pg, device) is None
    async with pg() as db:
        assert (await db.execute(select(REGS).where(REGS.c.activity_id == "activity-a"))).first() is None


async def test_signing_in_claims_the_phone_and_its_pins_follow_the_reader(client, pg):
    device = uuid4()
    await put(client, device, state())
    async with pg() as db:
        await db.execute(UserPin.__table__.insert().values(user_id=1, pin_type="event", target_id=42))
        await db.commit()
    unsigned = await client.post(f"/api/devices/{device}/claim", headers={"X-Device-Secret": SECRET})
    assert unsigned.status_code == 401
    claimed = await client.post(
        f"/api/devices/{device}/claim", headers={"X-Device-Secret": SECRET, "X-Test-User": "1"}
    )
    assert claimed.status_code == 200 and claimed.json()["signed_in"] is True
    assert (await stored(pg, device))["user_id"] == 1
    async with pg() as db:
        pins = set((await db.execute(select(UserPin.pin_type, UserPin.target_id).where(UserPin.user_id == 1))).all())
    assert pins == {("event", 42), ("event", 43), ("future", 7)}


def _migration(name):
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_upgrades_refuses_an_ownerless_activity_and_downgrades():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy.exc import IntegrityError

    url = _url().set(drivername="postgresql+psycopg2")
    schema = "push_devices_mig_" + uuid4().hex
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
            conn.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
            conn.exec_driver_sql("CREATE TABLE users(id int PRIMARY KEY)")
            conn.exec_driver_sql("CREATE TABLE events(id INTEGER PRIMARY KEY, sport_id INTEGER, home_team_name TEXT, away_team_name TEXT, commence_time TIMESTAMPTZ, status TEXT)")
            conn.exec_driver_sql("INSERT INTO users (id) VALUES (1)")
            conn.exec_driver_sql("INSERT INTO events (id, sport_id, home_team_name, away_team_name, commence_time, status) VALUES (42, 1, 'H', 'A', now(), 'scheduled')")
            with Operations.context(MigrationContext.configure(conn)):
                _migration("activitykit_registration").upgrade()
                _migration("activitykit_credential_expiry").upgrade()
                conn.exec_driver_sql(
                    "INSERT INTO activitykit_registrations(activity_id,user_id,event_id,version,is_active,"
                    "mutation_id,request_hash) VALUES ('signed-in',1,42,1,true,'m','h')"
                )
                migration = _migration("push_devices_177a")
                migration.upgrade()
                conn.exec_driver_sql(
                    "INSERT INTO push_devices(device_id,secret_hash,platform,apns_env) VALUES "
                    "('7c9e6679-7425-40de-944b-e07fc1f90ae7', repeat('a',64), 'ios', 'production')"
                )
                conn.exec_driver_sql(
                    "INSERT INTO activitykit_registrations(activity_id,device_id,event_id,version,is_active,"
                    "mutation_id,request_hash) VALUES ('phone','7c9e6679-7425-40de-944b-e07fc1f90ae7',42,1,true,'m','h')"
                )
                with pytest.raises(IntegrityError):
                    with conn.begin_nested():
                        conn.exec_driver_sql(
                            "INSERT INTO activitykit_registrations(activity_id,event_id,version,is_active,"
                            "mutation_id,request_hash) VALUES ('nobody',42,1,true,'m','h')"
                        )
                with pytest.raises(IntegrityError):
                    with conn.begin_nested():
                        conn.exec_driver_sql(
                            "INSERT INTO push_devices(device_id,secret_hash,platform,apns_env,la_start_token) VALUES "
                            "('8c9e6679-7425-40de-944b-e07fc1f90ae7', repeat('a',64), 'appclip', 'production', 'ab')"
                        )
                migration.downgrade()
                kept = [r[0] for r in conn.exec_driver_sql("SELECT activity_id FROM activitykit_registrations")]
                assert kept == ["signed-in"]
                assert conn.exec_driver_sql("SELECT to_regclass('push_devices')").scalar() is None
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        engine.dispose()


# --- 212-A: who hears about a pinned game (app/services/push_audience.py) -----


async def _seed(pg, **row):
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
    async with pg() as db:
        await db.execute(insert(DEVICES).values(**values))
        await db.commit()
    return device


async def test_212a_alerts_reach_phone_pins_account_pins_and_a_fresh_app_clip_only(pg):
    now = datetime.now(timezone.utc)
    own = await _seed(pg, notification_token="01" * 32, pinned_event_ids=[42])
    account = await _seed(pg, notification_token="02" * 32, user_id=1)
    clip = await _seed(pg, platform="appclip", notification_token="03" * 32, pinned_event_ids=[42])
    old_clip = await _seed(pg, platform="appclip", notification_token="04" * 32, pinned_event_ids=[42])
    await _seed(pg, notification_token=None, la_start_token="05" * 32, pinned_event_ids=[42])
    await _seed(pg, notification_token="06" * 32, pinned_event_ids=[43])
    await _seed(pg, notification_token="07" * 32, user_id=2)
    async with pg() as db:
        await db.execute(insert(UserPin.__table__).values(user_id=1, pin_type="event", target_id=42))
        await db.execute(insert(UserPin.__table__).values(user_id=2, pin_type="future", target_id=42))
        await db.execute(
            update(DEVICES).where(DEVICES.c.device_id == old_clip).values(created_at=now - timedelta(hours=8, minutes=1))
        )
        await db.commit()
        got = await audience.alert_targets(db, "event", 42, now=now)
    assert {t.device_id for t in got} == {own, account, clip}
    topics = {t.device_id: t.topic for t in got}
    assert topics[clip] == audience.CLIP_TOPIC and topics[own] == audience.APP_TOPIC
    # user 2 pinned MARKET 42, not game 42; it is a market alert's audience.
    async with pg() as db:
        markets = await audience.alert_targets(db, "market", 42, now=now)
    assert len(markets) == 1 and markets[0].token == "07" * 32


async def test_212a_alerts_page_in_device_order(pg):
    now = datetime.now(timezone.utc)
    ids = sorted([await _seed(pg, notification_token=f"{i:02x}" * 32, pinned_event_ids=[42]) for i in range(16, 21)])
    seen, after = [], None
    async with pg() as db:
        while True:
            page = await audience.alert_targets(db, "event", 42, now=now, after=after, limit=2)
            if not page:
                break
            seen += [t.device_id for t in page]
            after = page[-1].device_id
    assert seen == ids


async def test_212a_kickoff_sends_one_push_per_phone_and_never_a_start_to_the_clip(pg):
    now = datetime.now(timezone.utc)
    start = await _seed(pg, notification_token="11" * 32, la_start_token="12" * 32, os_major=18, app_version="1.0.8", pinned_event_ids=[42])
    plain = await _seed(pg, notification_token="13" * 32, os_major=17, pinned_event_ids=[42])
    clip = await _seed(pg, platform="appclip", notification_token="14" * 32, pinned_event_ids=[42])
    old = await _seed(pg, notification_token="15" * 32, la_start_token="16" * 32, app_version="1.0.7", pinned_event_ids=[42])
    async with pg() as db:
        plan = await audience.kickoff_plan(db, 42, now=now, min_app_version="1.0.8")
    assert [t.device_id for t in plan.start] == [start] and plan.start[0].input_push_token is True
    assert {t.device_id for t in plan.alert} == {plain, clip, old}
    assert not {t.device_id for t in plan.start} & {t.device_id for t in plan.alert}


async def test_212a_a_410_clears_only_that_token_and_the_purge_takes_only_expired_clips(pg):
    now = datetime.now(timezone.utc)
    phone = await _seed(pg, notification_token="21" * 32, la_start_token="22" * 32, la_start_token_at=now, pinned_event_ids=[42])
    fresh_clip = await _seed(pg, platform="appclip", notification_token="23" * 32)
    old_clip = await _seed(pg, platform="appclip", notification_token="24" * 32)
    async with pg() as db:
        await db.execute(
            update(DEVICES).where(DEVICES.c.device_id == old_clip).values(created_at=now - timedelta(hours=9))
        )
        assert await audience.forget_token(db, "la_start_token", "22" * 32) == 1
        assert await audience.purge_expired_appclip_devices(db, now=now) == 1
        await db.commit()
    row = await stored(pg, phone)
    assert row["la_start_token"] is None and row["la_start_token_at"] is None
    assert row["notification_token"] == "21" * 32 and row["pinned_event_ids"] == [42]
    assert await stored(pg, fresh_clip) is not None and await stored(pg, old_clip) is None


# --- #13081: correlated pin candidate queries + newest-live kickoff cap -----


async def test_13081_kickoff_query_excludes_unpinned_games_when_device_holds_unrelated_user_pin(pg):
    from app.services.activitykit_start_dispatch import find_kickoff_event_candidates

    now = datetime.now(timezone.utc)
    # Signed-in phone A holds ONLY an unrelated pin (event 100).
    await _seed(pg, user_id=1, la_start_token="31" * 32, pinned_event_ids=[])
    # Signed-in phone B pins 101 via user_pins; phone C pins 103 directly. Game 102 is unpinned.
    await _seed(pg, user_id=2, la_start_token="34" * 32, pinned_event_ids=[])
    await _seed(pg, user_id=None, la_start_token="35" * 32, pinned_event_ids=[103])
    async with pg() as db:
        await db.execute(
            text(
                "INSERT INTO events (id, sport_id, commence_time, status) VALUES "
                "(100, 1, :old_ts, 'completed'), "
                "(101, 1, :pinned_account_ts, 'live'), "
                "(102, 1, :unpinned_ts, 'live'), "
                "(103, 1, :pinned_direct_ts, 'live')"
            ),
            {
                "old_ts": now - timedelta(days=1),
                "pinned_account_ts": now - timedelta(minutes=3),
                "unpinned_ts": now - timedelta(minutes=2),
                "pinned_direct_ts": now - timedelta(minutes=1),
            },
        )
        await db.execute(insert(UserPin.__table__).values(user_id=1, pin_type="event", target_id=100))
        await db.execute(insert(UserPin.__table__).values(user_id=2, pin_type="event", target_id=101))
        await db.commit()
        ids, matched = await find_kickoff_event_candidates(db, now=now)
    assert ids == [103, 101]
    assert matched == 2


async def test_13081_live_alert_query_excludes_unpinned_games_when_device_holds_unrelated_user_pin(pg):
    from app.services.game_alerts_dispatch import find_live_alert_event_ids

    now = datetime.now(timezone.utc)
    await _seed(pg, user_id=1, notification_token="32" * 32, pinned_event_ids=[])
    await _seed(pg, user_id=2, notification_token="36" * 32, pinned_event_ids=[])
    await _seed(pg, user_id=None, notification_token="37" * 32, pinned_event_ids=[103])
    async with pg() as db:
        await db.execute(
            text(
                "INSERT INTO events (id, sport_id, commence_time, status) VALUES "
                "(100, 1, :old_ts, 'completed'), "
                "(101, 1, :pinned_account_ts, 'live'), "
                "(102, 1, :unpinned_ts, 'live'), "
                "(103, 1, :pinned_direct_ts, 'live')"
            ),
            {
                "old_ts": now - timedelta(days=1),
                "pinned_account_ts": now - timedelta(minutes=3),
                "unpinned_ts": now - timedelta(minutes=2),
                "pinned_direct_ts": now - timedelta(minutes=1),
            },
        )
        await db.execute(insert(UserPin.__table__).values(user_id=1, pin_type="event", target_id=100))
        await db.execute(insert(UserPin.__table__).values(user_id=2, pin_type="event", target_id=101))
        await db.commit()
        ids = await find_live_alert_event_ids(db, now=now)
    assert ids == [101, 103]


async def test_13081_final_alert_query_excludes_unpinned_games_when_device_holds_unrelated_user_pin(pg):
    from app.services.game_alerts_dispatch import find_final_alert_event_ids

    now = datetime.now(timezone.utc)
    await _seed(pg, user_id=1, notification_token="33" * 32, pinned_event_ids=[])
    await _seed(pg, user_id=2, notification_token="38" * 32, pinned_event_ids=[])
    await _seed(pg, user_id=None, notification_token="39" * 32, pinned_event_ids=[203])
    async with pg() as db:
        await db.execute(
            text(
                "INSERT INTO events (id, sport_id, commence_time, completed_at, status) VALUES "
                "(200, 1, :live_ts, NULL, 'live'), "
                "(201, 1, :start_ts, :fin1_ts, 'completed'), "
                "(202, 1, :start_ts, :fin2_ts, 'completed'), "
                "(203, 1, :start_ts, :fin3_ts, 'completed')"
            ),
            {
                "live_ts": now - timedelta(minutes=10),
                "start_ts": now - timedelta(hours=3),
                "fin1_ts": now - timedelta(minutes=5),
                "fin2_ts": now - timedelta(minutes=3),
                "fin3_ts": now - timedelta(minutes=1),
            },
        )
        await db.execute(insert(UserPin.__table__).values(user_id=1, pin_type="event", target_id=200))
        await db.execute(insert(UserPin.__table__).values(user_id=2, pin_type="event", target_id=201))
        await db.commit()
        ids = await find_final_alert_event_ids(db, now=now)
    assert ids == [201, 203]


async def test_13081_kickoff_serves_newest_live_game_when_more_than_50_truly_pinned_and_stays_bounded(pg):
    from app.services.activitykit_apns import APNsResult
    from app.services.activitykit_start_dispatch import (
        DEDUP_TTL_SECONDS,
        dispatch_kickoff_starts,
        find_kickoff_event_candidates,
    )

    now = datetime.now(timezone.utc)
    direct_ids = [eid for eid in range(1001, 1056) if eid % 2 == 1]
    account_ids = [eid for eid in range(1001, 1056) if eid % 2 == 0]
    await _seed(pg, la_start_token="41" * 32, app_version="1.0.8", os_major=18, pinned_event_ids=direct_ids)
    await _seed(pg, user_id=2, la_start_token="42" * 32, app_version="1.0.8", os_major=18, pinned_event_ids=[])

    async with pg() as db:
        for i, eid in enumerate(range(1001, 1056)):
            await db.execute(
                text(
                    "INSERT INTO events (id, sport_id, commence_time, status) "
                    "VALUES (:id, 1, :ts, 'live')"
                ),
                {"id": eid, "ts": now - timedelta(minutes=56 - i)},
            )
        for i, eid in enumerate(range(2001, 2011)):
            await db.execute(
                text(
                    "INSERT INTO events (id, sport_id, commence_time, status) "
                    "VALUES (:id, 1, :ts, 'live')"
                ),
                {"id": eid, "ts": now - timedelta(seconds=10 - i)},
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
        pg,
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


async def test_13081_final_alert_serves_oldest_in_window_first_and_bootstrap_newest_first(pg):
    from app.services.game_alerts_dispatch import (
        find_bootstrap_final_alert_event_ids,
        find_final_alert_event_ids,
    )

    now = datetime.now(timezone.utc)
    final_ids = list(range(3001, 3056))
    await _seed(pg, notification_token="43" * 32, pinned_event_ids=final_ids)
    async with pg() as db:
        for i, eid in enumerate(final_ids):
            await db.execute(
                text(
                    "INSERT INTO events (id, sport_id, commence_time, completed_at, status) "
                    "VALUES (:id, 1, :start_ts, :fin_ts, 'completed')"
                ),
                {
                    "id": eid,
                    "start_ts": now - timedelta(hours=3),
                    "fin_ts": now - timedelta(seconds=10 * (56 - i)),
                },
            )
        await db.commit()
        normal = await find_final_alert_event_ids(db, now=now, limit=50)
        bootstrap = await find_bootstrap_final_alert_event_ids(db, now=now, limit=50)

    assert len(normal) == 50
    assert normal[0] == 3001 and normal[-1] == 3050
    assert len(bootstrap) == 50
    assert bootstrap[0] == 3055 and bootstrap[-1] == 3006
