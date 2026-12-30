"""#16613: the older copy a late Discover shows still holds the week's groupings.

A build that misses its budget hands the reader a spare copy (#11259). There was one
spare, of the plain page. A reader who gets groupings (`machinery=1`: the website and
the app since 1.0.7) lost all of them with it: 3 of 23 reads of the public first page
on Dec 23, 2026. The page with groupings now has a spare of its own, written by the
job that prepares the page, and a late reader gets that one first.
"""

import json
import os
import random
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
import redis as redis_client

import app.utils.request_cache as rc
from app.tasks.precompute_category_pages import (
    _publish_machinery_feed_from_prewarm_base,
)
from app.utils.feed_cache import (
    FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS,
    FEED_MACHINERY_SPARE_MAX_AGE_SECONDS,
    FEED_PAGE_BASE_BUILT_AT_FIELD,
    FEED_PAGE_BASE_LAST_GOOD_SUFFIX,
    KEEP_NEWER_SPARE_LUA,
    base_from_last_good,
    encode_base_last_good,
    feed_machinery_page_base_key,
    feed_page_base_last_good_key,
    keep_newer_spare,
)
from app.utils.principal_independent_cache import wire_decode
from app.utils.roundup_containers import ROUNDUP_PRODUCERS, _redis_cache_key
from tests.test_feed_event_stage_budget_10534 import (
    SCORE,
    _enrich,
    _score,
    _StageSession,
)
from tests.test_feed_review_stage_budget_10530 import (
    DISCOVER,
    SPORTS,
    _get,
    _ids,
    _SHORT_BUDGET_MS,
    _spend_budget_after_candidate_tiers,
)
from tests.test_feed_review_stage_budget_10530 import rig as _rig_10530
from tests.test_feed_shared_last_good_11259 import (
    _drain,
    _durable_copy_after_a_complete_build,
    _reset_spies,
    _StoreRedis,
    _upcoming,
)
from tests.test_machinery_groupings_on_in_code_14353 import _dummy_prod

rig = _rig_10530

WITH_GROUPINGS = f"{DISCOVER}&machinery=1"
PREVIEW = f"{DISCOVER}&machinery=preview"
# In the order `_ids` lists them; the opening may seat the cards in another one.
PLAIN_IDS = [1, 2]
GROUPED_IDS = [1, 2, 9]


def _spare(ids, *, age_s: float) -> bytes:
    return encode_base_last_good(
        json.dumps(
            {
                "items": [_upcoming(i) for i in ids],
                "total": len(ids),
                FEED_PAGE_BASE_BUILT_AT_FIELD: time.time() - age_s,
            }
        )
    )


async def _late_read(monkeypatch, rig, path, *, grouped_age_s=None, broken_read=None):
    """One read whose build runs out of time, on a server that kept nothing itself."""
    _complete, _redis, redis, plain_key = await _durable_copy_after_a_complete_build(
        monkeypatch, [_upcoming(i) for i in PLAIN_IDS]
    )
    grouped_key = feed_page_base_last_good_key(
        feed_machinery_page_base_key(plain_key[: -len(FEED_PAGE_BASE_LAST_GOOD_SUFFIX)])
    )
    if grouped_age_s is not None:
        redis.store[grouped_key] = _spare(GROUPED_IDS, age_s=grouped_age_s)
    if broken_read is not None:
        real_get = redis.get

        async def _get_or_fail(key, *args, **kwargs):
            if key == grouped_key:
                raise broken_read
            return await real_get(key, *args, **kwargs)

        redis.get = _get_or_fail
    _reset_spies(rig)
    monkeypatch.setattr(rc, "FEED_TOTAL_BUDGET_MS", _SHORT_BUDGET_MS)
    db = _StageSession([_upcoming(3)], stall=SCORE)
    rig.db = db
    body = (
        await _get(monkeypatch, db, redis, path=path, score=_score(db), enrich=_enrich)
    ).json()
    assert body["cache"]["status"] == "last_good"
    assert body["cache"]["reason"] == "events_timeout"
    return body


async def test_a_late_reader_keeps_the_groupings(monkeypatch, rig):
    body = await _late_read(monkeypatch, rig, WITH_GROUPINGS, grouped_age_s=120)

    assert _ids(body) == GROUPED_IDS
    assert time.time() - body["cache"]["built_at"] == pytest.approx(120, abs=20)


@pytest.mark.parametrize("path", [DISCOVER, PREVIEW])
async def test_who_did_not_ask_for_the_public_groupings_gets_the_plain_spare(
    monkeypatch, rig, path
):
    """An older app, and the owner's preview, whose cards are nobody else's."""
    body = await _late_read(monkeypatch, rig, path, grouped_age_s=120)

    assert _ids(body) == PLAIN_IDS


@pytest.mark.parametrize(
    "grouped_age_s, broken_read",
    [
        pytest.param(None, None, id="no-spare-with-groupings"),
        pytest.param(FEED_MACHINERY_SPARE_MAX_AGE_SECONDS + 60, None, id="too-old"),
        pytest.param(120, ConnectionError("made up"), id="read-failed"),
    ],
)
async def test_the_plain_spare_is_still_there_behind_it(
    monkeypatch, rig, grouped_age_s, broken_read
):
    body = await _late_read(
        monkeypatch,
        rig,
        WITH_GROUPINGS,
        grouped_age_s=grouped_age_s,
        broken_read=broken_read,
    )

    assert _ids(body) == PLAIN_IDS


# ── the questions did not finish: late too, never "You're all caught up" ─────


def _questions_that_end_with(reason: str, monkeypatch):
    """The three ways the questions stage ends without its questions."""
    if reason == "futures_skipped_budget":
        _spend_budget_after_candidate_tiers(monkeypatch)
    error = ValueError("made up") if reason == "futures_error" else TimeoutError()

    async def questions(*_args, **_kwargs):
        raise error

    return questions


UNFINISHED = ["futures_timeout", "futures_error", "futures_skipped_budget"]


@pytest.mark.parametrize("games", [0, 1])
@pytest.mark.parametrize("reason", UNFINISHED)
async def test_discover_without_its_questions_shows_the_spare(
    monkeypatch, rig, reason, games
):
    """Single games leave the page at the end, so a build that had only them was empty."""
    _complete, _redis, redis, plain_key = await _durable_copy_after_a_complete_build(
        monkeypatch, [_upcoming(i) for i in PLAIN_IDS]
    )
    grouped_key = feed_machinery_page_base_key(
        plain_key[: -len(FEED_PAGE_BASE_LAST_GOOD_SUFFIX)]
    )
    redis.store[feed_page_base_last_good_key(grouped_key)] = _spare(
        GROUPED_IDS, age_s=120
    )
    _reset_spies(rig)
    db = _StageSession([_upcoming(3)][:games])
    questions = _questions_that_end_with(reason, monkeypatch)
    body = (
        await _get(monkeypatch, db, redis, path=WITH_GROUPINGS, futures=questions)
    ).json()

    assert _ids(body) == GROUPED_IDS
    assert body["cache"]["status"] == "last_good"
    assert body["cache"]["reason"] in (reason, "review_budget")


@pytest.mark.parametrize("reason", UNFINISHED)
async def test_and_without_a_spare_it_says_that_it_could_not_load(
    monkeypatch, rig, reason
):
    db = _StageSession([_upcoming(3)])
    questions = _questions_that_end_with(reason, monkeypatch)
    body = (
        await _get(
            monkeypatch, db, _StoreRedis(), path=WITH_GROUPINGS, futures=questions
        )
    ).json()
    await _drain()

    assert body["items"] == []
    assert body["cache"]["status"] == "unavailable"
    assert body["cache"]["reason"] in (reason, "review_budget")
    assert rig.remembered == rig.published == []


async def test_a_finished_page_with_nothing_on_it_stays_empty(monkeypatch, rig):
    """Nothing to show is an answer of its own, also when a spare is there."""
    _complete, _redis, redis, _key = await _durable_copy_after_a_complete_build(
        monkeypatch, [_upcoming(i) for i in PLAIN_IDS]
    )
    body = (
        await _get(monkeypatch, _StageSession([]), redis, path=WITH_GROUPINGS)
    ).json()

    assert body["items"] == []
    assert body["cache"]["status"] not in ("last_good", "unavailable")


async def test_the_sports_page_still_shows_its_games_without_its_questions(
    monkeypatch, rig
):
    db = _StageSession([_upcoming(3)])
    questions = _questions_that_end_with("futures_timeout", monkeypatch)
    body = (
        await _get(monkeypatch, db, _StoreRedis(), path=SPORTS, futures=questions)
    ).json()

    assert _ids(body) == [3]
    assert body["degraded_reason"] == "futures_timeout"


def test_a_grouping_whose_game_has_started_leaves_the_spare():
    """The copy still says "scheduled", with the chance from before the game."""
    now = time.time()

    def grouping(number: int, starts_in: timedelta) -> dict:
        game = _game(600 + number, status="scheduled", starts_in=starts_in)
        return {"type": "bundle", "data": {"id": number, "items": [game]}}

    items = [
        _upcoming(1),
        grouping(2, timedelta(minutes=-2)),
        grouping(3, timedelta(hours=5)),
    ]
    page = {"items": items, "total": 3, FEED_PAGE_BASE_BUILT_AT_FIELD: now - 300}

    served, _origin = base_from_last_good(
        encode_base_last_good(json.dumps(page)), now=now
    )

    assert [item["data"]["id"] for item in served["items"]] == [1, 3]


# ── the job that prepares the page writes the spare ─────────────────────────


def _keep_newer(store: dict, ttls: dict, script, numkeys, key, origin_key, *args):
    """The script, for a store in memory. `test_the_script_on_a_real_redis` runs it itself."""
    assert (script, numkeys) == (KEEP_NEWER_SPARE_LUA, 2)
    origin, ttl, spare = args
    if key in store and float(store.get(origin_key, "-inf")) > float(origin):
        return 0
    store[key], store[origin_key] = spare, origin
    ttls[key] = ttls[origin_key] = ttl
    return 1


class _JobRedis:
    def __init__(self, store: dict | None = None):
        self.store: dict = {} if store is None else store
        self.ttls: dict = {}

    def eval(self, *args):
        return _keep_newer(self.store, self.ttls, *args)

    def get(self, key):
        return self.store.get(key)

    def mget(self, keys):
        return [self.store.get(key) for key in keys]

    def setex(self, key, ttl, value):
        self.store[key], self.ttls[key] = value, ttl
        return True

    def set(self, key, value, ex=None):
        self.store[key], self.ttls[key] = value, ex
        return True


def _stored_grouping(slug: str, now: float, lead: float = 0.5) -> str:
    seen = datetime.fromtimestamp(now, tz=timezone.utc).isoformat()
    chances = [lead, 0.45, 0.4]
    markets = [
        {
            "type": "futures",
            "data": {
                "id": 70_000 + i,
                "name": f"Made-up option {i}",
                "status": "open",
                "probability": chance,
                "price_observed_at": seen,
            },
        }
        for i, chance in enumerate(chances)
    ]
    rows = [
        {"label": m["data"]["name"], "probability": m["data"]["probability"]}
        for m in markets
    ]
    return json.dumps(
        {
            "built_at": now,
            "feed_item": {
                "type": "bundle",
                "score": 0.0,
                "data": {
                    "id": f"roundup:{slug}",
                    "kind": "roundup",
                    "title": "Made-up grouping",
                    "member_ids": [m["data"]["id"] for m in markets],
                    "items": markets,
                    "collection_ref": {
                        "slug": slug,
                        "href": f"/collections/{slug}",
                        "name": "Made-up grouping",
                    },
                    "roundup": {
                        "machinery_card": {
                            "slug": slug,
                            "stage": "public",
                            "title": "Made-up grouping",
                            "rows": rows,
                        }
                    },
                },
            },
            "container_payload": {"slug": slug, "sections": []},
        }
    )


def _slugs(items) -> set:
    return {
        ((item.get("data") or {}).get("collection_ref") or {}).get("slug")
        for item in items
        if item.get("type") == "bundle"
    }


def _game(event_id: int, *, status: str, starts_in: timedelta) -> dict:
    start = datetime.now(timezone.utc) + starts_in
    return {
        "type": "event",
        "score": 70.0,
        "data": {"id": event_id, "status": status, "commence_time": start.isoformat()},
    }


SLUG = "machinery-made-up"


@pytest.fixture
def groupings_on(monkeypatch):
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")
    monkeypatch.setattr(
        "app.utils.roundup_containers.ensure_optional_roundup_candidates", lambda: None
    )


def _run_the_job(redis, page, plain_key, *, lead=0.5, origin=None):
    """The scheduled job's last step: the page, the page's older copy, the spare."""
    now = time.time()
    redis.store[_redis_cache_key(SLUG)] = _stored_grouping(SLUG, now, lead)
    with patch.dict(ROUNDUP_PRODUCERS, {}, clear=True):
        ROUNDUP_PRODUCERS[SLUG] = _dummy_prod(SLUG, "Made-up grouping")
        return _publish_machinery_feed_from_prewarm_base(
            redis,
            mach_base={
                "page_base_body": {"items": page, "total": len(page)},
                "page_base_key": plain_key,
                "age_origin": now if origin is None else origin,
                "opening_seating": False,
                "limit": 20,
                "offset": 0,
                "cache_shape": {
                    "limit": 20,
                    "offset": 0,
                    "event_pct": 0.15,
                    "mode": "discover",
                },
            },
            label="made-up",
            killed_slugs=frozenset(),
        )


def _questions(count: int) -> list[dict]:
    return [
        {
            "type": "futures",
            "score": 80.0 - i,
            "data": {"id": 5000 + i, "name": f"M{i}", "status": "open"},
        }
        for i in range(count)
    ]


def test_the_job_keeps_a_spare_of_the_page_with_groupings(groupings_on):
    now = time.time()
    redis = _JobRedis()
    page = _questions(10) + [
        _game(601, status="in_progress", starts_in=timedelta(hours=-1)),
        _game(602, status="scheduled", starts_in=timedelta(hours=5)),
    ]
    plain_key = "feed:pagebase:v1:made-up"

    result = _run_the_job(redis, page, plain_key)

    assert result["outcome"] == "ok"
    grouped_key = feed_machinery_page_base_key(plain_key)
    spare_key = feed_page_base_last_good_key(grouped_key)
    page_now = json.loads(redis.store[grouped_key])
    spare = json.loads(wire_decode(redis.store[spare_key]))

    assert _slugs(spare["items"]) == _slugs(page_now["items"]) == {SLUG}
    # Everything but the game that is being played, so its score can never be old.
    assert [i for i in page_now["items"] if i["data"]["id"] != 601] == spare["items"]
    assert spare["total"] == len(spare["items"]) == len(page_now["items"]) - 1
    assert (
        FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS
        < redis.ttls[spare_key]
        <= FEED_MACHINERY_SPARE_MAX_AGE_SECONDS
    )
    # What the late page reads is what the job wrote.
    served, origin = base_from_last_good(redis.store[spare_key], now=now + 300)
    assert _slugs(served["items"]) == {SLUG}
    assert origin == pytest.approx(now, abs=5)


def test_the_page_goes_out_also_when_the_spare_cannot_be_kept(groupings_on):
    redis = _JobRedis()
    redis.eval = lambda *_args: (_ for _ in ()).throw(ConnectionError("made up"))
    plain_key = "feed:pagebase:v1:made-up"

    result = _run_the_job(redis, _questions(10), plain_key)

    assert result["outcome"] == "ok"
    grouped_key = feed_machinery_page_base_key(plain_key)
    assert _slugs(json.loads(redis.store[grouped_key])["items"]) == {SLUG}
    assert feed_page_base_last_good_key(grouped_key) not in redis.store


# ── the job and a reader's own build write the same spare ───────────────────

OLD_CHANCE, NEW_CHANCE = 0.54, 0.62


class _SharedStore(_StoreRedis):
    """The same store for the reader's build (async) and for the job (`self.job`)."""

    def __init__(self):
        super().__init__()
        self.job = _JobRedis(self.store)
        self.before_the_spare = None
        self.spares_written_by_builds: list = []

    async def eval(self, *args):
        self.spares_written_by_builds.append(args[2])
        if self.before_the_spare is not None:
            step, self.before_the_spare = self.before_the_spare, None
            step()
        return _keep_newer(self.store, self.ttls, *args)


def _member_chance(redis, spare_key) -> float:
    [grouping] = [
        item
        for item in json.loads(wire_decode(redis.store[spare_key]))["items"]
        if item["type"] == "bundle"
    ]
    return grouping["data"]["items"][0]["data"]["probability"]


@pytest.mark.parametrize("gap_s", [1, 5, 30])
@pytest.mark.parametrize(
    "order",
    [
        "the older build, then the newer job",
        "the older job, then the newer build",
        "the newer job, then the older build",
        "the newer build, then the older job",
        "the newer job, between the older build's other writes and its spare",
    ],
)
async def test_the_later_page_stays_whoever_finishes_last(
    monkeypatch, rig, groupings_on, order, gap_s
):
    """One market in the grouping moved from 54% to 62%. Title, slug and count did not."""
    _complete, _redis, _dyno, plain_key = await _durable_copy_after_a_complete_build(
        monkeypatch, [_upcoming(i) for i in PLAIN_IDS]
    )
    plain_key = plain_key[: -len(FEED_PAGE_BASE_LAST_GOOD_SUFFIX)]
    spare_key = feed_page_base_last_good_key(feed_machinery_page_base_key(plain_key))
    redis = _SharedStore()
    build_is_newer = "newer build" in order
    build_chance = NEW_CHANCE if build_is_newer else OLD_CHANCE
    # The build stamps wall time minus input age at save time. Fix both so a
    # delay cannot change the gap between the two writers.
    build_origin = time.time()
    monkeypatch.setattr(time, "time", lambda: build_origin)
    monkeypatch.setattr(
        "app.utils.principal_independent_cache.oldest_consumed_artifact_age_s",
        lambda _origins: 0.0,
    )

    def the_job():
        chance = OLD_CHANCE if build_is_newer else NEW_CHANCE
        origin = build_origin + (-gap_s if build_is_newer else gap_s)
        result = _run_the_job(
            redis.job,
            _questions(10),
            plain_key,
            lead=chance,
            origin=origin,
        )
        assert result["outcome"] == "ok"

    async def the_build():
        grouping = json.loads(_stored_grouping(SLUG, build_origin, build_chance))[
            "feed_item"
        ]

        async def _with_a_grouping(_db, items, *, include_machinery, **_kwargs):
            return [*items, grouping] if include_machinery else items

        containers = "app.utils.roundup_containers"
        monkeypatch.setattr(f"{containers}.roundup_feed_enabled", lambda **_: True)
        monkeypatch.setattr(f"{containers}.add_roundup_feed_items", _with_a_grouping)
        db = _StageSession([_upcoming(i) for i in PLAIN_IDS])
        await _get(
            monkeypatch,
            db,
            redis,
            path=WITH_GROUPINGS,
            score=_score(db),
            enrich=_enrich,
        )
        await _drain()

    if order.endswith("its spare"):
        redis.before_the_spare = the_job
        await the_build()
        assert redis.before_the_spare is None
    elif order.split(", then")[0].endswith("job"):
        the_job()
        # The page on time has lapsed, or the reader would get it and build nothing.
        for key in [k for k in redis.store if ":last_good" not in k]:
            del redis.store[key]
        await the_build()
    else:
        await the_build()
        the_job()

    # Both wrote the same spare, so the order was put to the test.
    assert redis.spares_written_by_builds == [spare_key]
    assert _member_chance(redis, spare_key) == NEW_CHANCE


@pytest.fixture
def real_redis(tmp_path):
    """A private server, as the hosted tests have it (#10090)."""
    binary = os.environ.get("EVENT_FRAME_REDIS_SERVER") or shutil.which("redis-server")
    if not binary:
        if os.environ.get("EVENT_FRAME_REDIS_REQUIRED"):
            pytest.fail(
                "EVENT_FRAME_REDIS_REQUIRED is set but there is no redis-server"
            )
        pytest.skip("no redis-server on this machine")
    sock = tmp_path / "redis.sock"
    server = subprocess.Popen(
        [binary, "--port", "0", "--unixsocket", str(sock), "--save", ""],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    try:
        for _ in range(500):
            if sock.exists():
                break
            time.sleep(0.01)
        yield redis_client.Redis(unix_socket_path=str(sock))
    finally:
        server.terminate()
        server.wait(timeout=5)


def test_the_script_on_a_real_redis(real_redis):
    def keep(origin, chance, ttl_s=900):
        return keep_newer_spare(
            real_redis, "made-up", json.dumps(chance), origin=origin, ttl_s=ttl_s
        )

    key = feed_page_base_last_good_key("made-up")

    def held():
        return json.loads(wire_decode(real_redis.get(key)))

    now = time.time()
    assert keep(now, NEW_CHANCE) == 1 and held() == NEW_CHANCE
    assert keep(now - 0.001, OLD_CHANCE) == 0 and held() == NEW_CHANCE
    assert keep(now + 0.001, OLD_CHANCE, ttl_s=60) == 1 and held() == OLD_CHANCE
    assert 0 < real_redis.ttl(key) <= 60 and 0 < real_redis.ttl(f"{key}:origin") <= 60
    # A spare from before this change has no moment beside it: it is replaced.
    real_redis.delete(f"{key}:origin")
    assert keep(now - 600, NEW_CHANCE) == 1 and held() == NEW_CHANCE
    # A moment without its spare holds nobody back.
    real_redis.set(f"{key}:origin", repr(now + 600))
    real_redis.delete(key)
    assert keep(now, OLD_CHANCE) == 1 and held() == OLD_CHANCE


def test_of_many_writers_at_once_the_latest_page_stays(real_redis):
    now = time.time()
    origins = [now + n / 1000 for n in range(400)]
    random.Random(16613).shuffle(origins)

    def write(mine):
        for origin in mine:
            keep_newer_spare(
                real_redis, "made-up", json.dumps(origin), origin=origin, ttl_s=900
            )

    writers = [
        threading.Thread(target=write, args=(origins[n::8],), daemon=True)
        for n in range(8)
    ]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join(timeout=30)

    stored = real_redis.get(feed_page_base_last_good_key("made-up"))
    assert json.loads(wire_decode(stored)) == max(origins)
