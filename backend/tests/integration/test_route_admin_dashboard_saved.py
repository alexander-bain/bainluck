"""``/api/admin/dashboard`` answers from saved numbers and counts behind the page.

The request used to run five counting queries in a row, past the host's 30-second limit,
so the page showed "Load failed" for ever. Every cell of the table in
``admin_dashboard_saved`` is driven here through the real route function, with a stand-in
for Redis and stand-ins for the counts.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.utils import admin_dashboard_saved as saved

NOW = datetime(2025, 3, 4, 12, 0, tzinfo=timezone.utc)

COUNTED = {
    "database": {"db_size_mb": 10.5},
    "source_coverage": [{"sport": "curling_x", "total": 3, "snapshots_24h": 7}],
    "futures_coverage": [{"sport": "curling_x", "total_markets": 2}],
    "coverage_trend": [],  # a real answer: counted, and there is nothing
    "game_state_coverage": [{"sport_key": "curling_x"}],
}


class FakeRedis:
    def __init__(self, *, broken: bool = False, broken_writes: bool = False):
        self.hash: dict[str, str] = {}
        self.keys: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.broken, self.broken_writes = broken, broken_writes
        self.broken_reads = False

    def _check(self, write: bool = False):
        if self.broken or (self.broken_writes if write else self.broken_reads):
            raise ConnectionError("redis is down")

    def hgetall(self, key):
        self._check()
        assert key == saved.SAVED_KEY
        return {k.encode(): v.encode() for k, v in self.hash.items()}

    def hset(self, key, field, value):
        self._check(write=True)
        self.hash[field] = value

    def expire(self, key, seconds):
        self.ttls[key] = seconds

    def set(self, key, value, *, nx, ex):
        self._check(write=True)
        if nx and key in self.keys:
            return None
        self.keys[key], self.ttls[key] = value, ex
        return True

    def get(self, key):
        self._check()
        value = self.keys.get(key)
        return value.encode() if value else None

    def delete(self, key):
        self.keys.pop(key, None)


def entry(name, *, age_minutes):
    when = (NOW - timedelta(minutes=age_minutes)).isoformat()
    return json.dumps({"data": COUNTED[name], "as_of": when, "tried_at": when})


def failure(*, age_minutes):
    when = (NOW - timedelta(minutes=age_minutes)).isoformat()
    return json.dumps({"tried_at": when, "error": saved.TOO_SLOW})


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda *a, **k: fake)
    return fake


@pytest.fixture
def counts(monkeypatch):
    """Which panels were counted, and what each count answers."""
    asked: list[str] = []
    answers = {name: (data, None) for name, data in COUNTED.items()}

    async def count(name):
        asked.append(name)
        return answers[name]

    monkeypatch.setattr(saved, "_count", count)
    return asked, answers


async def settle():
    while saved._TASKS:
        await asyncio.gather(*saved._TASKS)


def states(body):
    return {name: item["state"] for name, item in body["panels"]["items"].items()}


async def test_newer_than_fresh_is_served_and_nothing_is_counted(redis, counts):
    redis.hash = {name: entry(name, age_minutes=14) for name in COUNTED}
    body = await saved.saved_panels(NOW)
    await settle()
    assert {name: body[name] for name in COUNTED} == COUNTED
    assert body["panels"]["status"] == "ready" and body["panels"]["refreshing"] is False
    assert counts[0] == []


async def test_older_is_served_at_once_and_counted_behind_the_answer(redis, counts):
    redis.hash = {name: entry(name, age_minutes=16) for name in COUNTED}
    body = await saved.saved_panels(NOW)
    # The answer came back before anything was counted.
    assert counts[0] == []
    assert body["database"] == COUNTED["database"]
    assert body["panels"]["status"] == "ready" and body["panels"]["refreshing"] is True
    await settle()
    assert counts[0] == list(COUNTED)
    assert saved.LOCK_KEY not in redis.keys
    assert redis.ttls[saved.SAVED_KEY] == 7 * 24 * 3600


async def test_only_the_old_panels_are_counted_again(redis, counts):
    redis.hash = {name: entry(name, age_minutes=1) for name in COUNTED}
    redis.hash["futures_coverage"] = entry("futures_coverage", age_minutes=60)
    await saved.saved_panels(NOW)
    await settle()
    assert counts[0] == ["futures_coverage"]


async def test_never_counted_says_so_and_starts_one_count(redis, counts):
    first, second = await saved.saved_panels(NOW), await saved.saved_panels(NOW)
    for body in (first, second):
        assert set(states(body).values()) == {"waiting"}
        assert (
            body["panels"]["status"] == "building"
            and body["panels"]["refreshing"] is True
        )
        # The place of the numbers is marked. An empty list would read as "none".
        assert body["coverage_trend"] == [{"error": saved.WAITING}]
        assert body["database"] == {"error": saved.WAITING}
    await settle()
    assert counts[0] == list(COUNTED)  # once, for both requests

    body = await saved.saved_panels(datetime.now(timezone.utc))
    assert set(states(body).values()) == {"ready"}
    assert body["coverage_trend"] == []  # and now an empty list does mean none


async def test_old_while_someone_else_counts_is_served_without_a_second_count(
    redis, counts
):
    redis.hash = {name: entry(name, age_minutes=99) for name in COUNTED}
    redis.keys[saved.LOCK_KEY] = "another-process"
    body = await saved.saved_panels(NOW)
    await settle()
    assert (
        body["panels"]["refreshing"] is True and body["database"] == COUNTED["database"]
    )
    assert counts[0] == []
    assert redis.keys[saved.LOCK_KEY] == "another-process"


async def test_unreadable_redis_is_unavailable_and_counts_nothing(monkeypatch, counts):
    fake = FakeRedis(broken=True)
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda *a, **k: fake)
    body = await saved.saved_panels(NOW)
    await settle()
    assert body["panels"] == {"status": "unavailable", "refreshing": False, "items": {}}
    assert body["source_coverage"] == [{"error": saved.UNREADABLE}]
    assert counts[0] == []


async def test_no_lock_means_no_count_and_the_page_is_not_told_one_is_running(
    monkeypatch, counts
):
    fake = FakeRedis(broken_writes=True)
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda *a, **k: fake)
    body = await saved.saved_panels(NOW)
    await settle()
    assert (
        body["panels"]["status"] == "building" and body["panels"]["refreshing"] is False
    )
    assert counts[0] == []


async def test_a_failed_recount_keeps_the_last_good_numbers_and_their_time(
    redis, counts
):
    redis.hash = {name: entry(name, age_minutes=30) for name in COUNTED}
    counts[1]["source_coverage"] = (None, saved.TOO_SLOW)
    await saved.saved_panels(NOW)
    await settle()
    body = await saved.saved_panels(datetime.now(timezone.utc))
    await settle()
    item = body["panels"]["items"]["source_coverage"]
    assert body["source_coverage"] == COUNTED["source_coverage"]
    assert item["state"] == "ready" and item["note"] == saved.TOO_SLOW
    assert item["as_of"] == (NOW - timedelta(minutes=30)).isoformat()
    # It was tried a moment ago, so it is not hammered again on the next load.
    assert counts[0] == list(COUNTED)
    # Its neighbours were counted and carry no note.
    assert body["panels"]["items"]["database"]["note"] is None


@pytest.mark.parametrize("save_fails", [False, True])
@pytest.mark.parametrize("read_fails", [False, True])
async def test_no_failure_can_lose_the_last_good_numbers(
    redis, counts, monkeypatch, read_fails, save_fails
):
    """The recount fails, and so may every Redis call after it. Keeping the numbers used to
    take a second read; when that failed and the save worked, empty ones replaced them.
    """
    redis.hash = {name: entry(name, age_minutes=30) for name in COUNTED}

    async def count(name):
        redis.broken_reads, redis.broken_writes = read_fails, save_fails
        return None, saved.TOO_SLOW

    monkeypatch.setattr(saved, "_count", count)
    await saved.saved_panels(NOW)
    await settle()
    redis.broken_reads = redis.broken_writes = False

    body = await saved.saved_panels(NOW + timedelta(minutes=1))
    await settle()
    assert {name: body[name] for name in COUNTED} == COUNTED
    for item in body["panels"]["items"].values():
        assert item["state"] == "ready"
        assert item["as_of"] == (NOW - timedelta(minutes=30)).isoformat()
        assert item["note"] == (None if save_fails else saved.TOO_SLOW)


async def test_a_good_count_clears_an_earlier_failure(redis, counts):
    redis.hash = {name: entry(name, age_minutes=60) for name in COUNTED}
    redis.hash["database:failed"] = failure(age_minutes=20)
    body = await saved.saved_panels(NOW)
    assert body["panels"]["items"]["database"]["note"] == saved.TOO_SLOW
    await settle()
    item = (await saved.saved_panels(datetime.now(timezone.utc)))["panels"]["items"][
        "database"
    ]
    assert item["note"] is None and item["as_of"] > NOW.isoformat()


@pytest.mark.parametrize(
    "damage", ["not json", "{}", '{"tried_at": "yesterday"}', "null"]
)
async def test_a_damaged_failure_note_does_not_hide_the_numbers(redis, counts, damage):
    redis.hash = {name: entry(name, age_minutes=1) for name in COUNTED}
    redis.hash["database:failed"] = damage
    body = await saved.saved_panels(NOW)
    assert body["database"] == COUNTED["database"] and counts[0] == []


async def test_a_first_count_that_fails_is_failed_not_empty(redis, counts):
    counts[1]["game_state_coverage"] = (None, saved.FAILED)
    await saved.saved_panels(NOW)
    await settle()
    body = await saved.saved_panels(datetime.now(timezone.utc))
    assert states(body)["game_state_coverage"] == "failed"
    assert body["game_state_coverage"] == [{"error": saved.FAILED}]
    assert body["panels"]["status"] == "ready"  # nothing is still waiting


async def test_a_count_that_dies_half_way_frees_the_lock_and_keeps_what_it_saved(
    redis, counts, monkeypatch
):
    done: list[str] = []
    real = saved._save

    def save(name, value):
        if len(done) == 2:
            raise ConnectionError("redis went away")
        done.append(name)
        real(name, value)

    monkeypatch.setattr(saved, "_save", save)
    await saved.saved_panels(NOW)
    await settle()
    assert list(redis.hash) == done == list(COUNTED)[:2]
    assert saved.LOCK_KEY not in redis.keys


@pytest.mark.parametrize(
    "damage",
    [
        "not json",
        "[]",
        "{}",
        '{"tried_at": "yesterday"}',
        "null",
    ],
)
async def test_a_damaged_save_is_counted_again(redis, counts, damage):
    redis.hash = {name: entry(name, age_minutes=1) for name in COUNTED}
    redis.hash["database"] = damage
    body = await saved.saved_panels(NOW)
    await settle()
    assert states(body)["database"] == "waiting"
    assert counts[0] == ["database"]


async def test_numbers_of_the_wrong_shape_are_never_served(redis, counts):
    redis.hash = {name: entry(name, age_minutes=1) for name in COUNTED}
    redis.hash["source_coverage"] = json.dumps(
        {"data": {"sport": "x"}, "as_of": NOW.isoformat(), "tried_at": NOW.isoformat()}
    )
    body = await saved.saved_panels(NOW)
    await settle()
    assert body["source_coverage"] == [{"error": saved.WAITING}]
    assert counts[0] == ["source_coverage"]


# --- One count ---------------------------------------------------------------------------


class Session:
    def __init__(self, fail_on=""):
        self.fail_on, self.rollbacks, self.sql = fail_on, 0, []

    async def execute(self, statement, *a, **k):
        self.sql.append(str(statement))
        if self.fail_on and self.fail_on in self.sql[-1]:
            raise RuntimeError(
                "QueryCanceledError: canceling statement due to statement timeout"
            )
        return None

    async def rollback(self):
        self.rollbacks += 1

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def use(monkeypatch, name, build, session=None):
    session = session or Session()
    monkeypatch.setattr("app.services.database.async_session_maker", lambda: session)
    monkeypatch.setitem(saved.PANELS, name, saved.Panel(build, saved.PANELS[name].kind))
    return session


async def test_a_count_is_bounded_read_and_rolled_back(monkeypatch):
    async def build(db, now):
        return [{"n": 1}]

    session = use(monkeypatch, "futures_coverage", build)
    assert await saved._count("futures_coverage") == ([{"n": 1}], None)
    assert (
        session.sql == ["SET LOCAL statement_timeout = '45s'"]
        and session.rollbacks == 1
    )


@pytest.mark.parametrize(
    "error, words",
    [
        (
            "QueryCanceledError: canceling statement due to statement timeout",
            saved.TOO_SLOW,
        ),
        ("UndefinedColumnError: SELECT secret_column FROM somewhere", saved.FAILED),
    ],
)
async def test_the_database_s_own_words_never_reach_the_page(monkeypatch, error, words):
    async def build(db, now):
        raise RuntimeError(error)

    use(monkeypatch, "futures_coverage", build)
    assert await saved._count("futures_coverage") == (None, words)


async def test_a_panel_that_never_returns_is_cut_off(monkeypatch):
    async def build(db, now):
        await asyncio.sleep(60)

    monkeypatch.setattr(saved, "_PANEL_SECONDS", 0.01)
    use(monkeypatch, "futures_coverage", build)
    assert await saved._count("futures_coverage") == (None, saved.TOO_SLOW)


async def test_a_database_that_cannot_be_reached_is_a_failed_count(monkeypatch):
    def refuse():
        raise OSError("no route to host")

    monkeypatch.setattr("app.services.database.async_session_maker", refuse)
    assert await saved._count("database") == (None, saved.FAILED)


@pytest.mark.parametrize(
    "fails, expected", [(False, {"a": 4, "b": 0}), (True, {"a": None, "b": None})]
)
async def test_an_unknown_day_of_activity_is_not_a_zero(monkeypatch, fails, expected):
    """This one count timed out in production while its neighbour worked, and every sport
    then read 0 prices recorded in a day."""

    async def coverage(db):
        return [{"sport": "a"}, {"sport": "b"}]

    async def activity(db):
        if fails:
            raise RuntimeError("statement timeout")
        return {"a": 4}

    monkeypatch.setattr(saved.dashboard, "_query_event_source_coverage", coverage)
    monkeypatch.setattr(saved.dashboard, "_query_sport_activity", activity)
    rows = await saved._source_coverage(Session(), NOW)
    assert {r["sport"]: r["snapshots_24h"] for r in rows} == expected


def test_the_lock_outlives_every_panel_together():
    assert saved._LOCK_SECONDS > saved._PANEL_SECONDS * len(saved.PANELS)


# --- The route ---------------------------------------------------------------------------


async def test_the_route_keeps_its_old_fields_and_adds_the_freshness(
    client, redis, counts, monkeypatch
):
    monkeypatch.setenv("ADMIN_TOKEN", "right-token")
    monkeypatch.setattr(
        "app.utils.admin_dashboard.build_quota_section", lambda now: {"remaining": 5}
    )
    monkeypatch.setattr(
        "app.utils.admin_dashboard.build_worker_section", lambda now: {"tasks": []}
    )
    monkeypatch.setattr("app.utils.admin_dashboard.build_matching_metrics", lambda: [])
    response = await client.get(
        "/api/admin/dashboard", headers={"Authorization": "Bearer right-token"}
    )
    await settle()
    assert response.status_code == 200
    assert set(response.json()) == {
        "generated_at",
        "quota",
        "source_coverage",
        "coverage_trend",
        "futures_coverage",
        "worker",
        "database",
        "matching_metrics",
        "game_state_coverage",
        "panels",
    }


async def test_the_route_still_refuses_a_stranger_and_counts_nothing(
    client, redis, counts, monkeypatch
):
    monkeypatch.setenv("ADMIN_TOKEN", "right-token")
    response = await client.get("/api/admin/dashboard")
    await settle()
    assert response.status_code in (401, 403)
    assert counts[0] == []
