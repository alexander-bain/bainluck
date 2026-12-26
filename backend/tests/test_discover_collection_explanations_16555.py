"""Tests for #16555: Discover collection explanations cache, gate, and anti-regurgitation."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.utils import roundup_containers as rc
from app.utils.collection_explanation_cache import (
    DISCOVER_COLLECTION_EXPLANATIONS_ENV,
    EXPLANATION_CACHE_TTL_SECONDS,
    clear_explanation_memory_cache_for_tests,
    discover_collection_explanations_enabled,
    explanation_cache_key,
    explanation_repeats_card_numbers,
    prefetch_collection_explanation,
    read_collection_explanation_cached_nowait,
    read_collection_explanation_sync,
    store_collection_explanation_sync,
)
from app.utils.comparison_caption_writer import Facts, Record, write_caption
from app.utils.grouping_captions import compose_container_caption
from scripts import write_comparison_captions as job

NOW = datetime(2020, 6, 1, 12, tzinfo=UTC)
FILMS = [
    {"outcome_id": 1, "label": "Cedar Tide", "rendered_percent": 58, "probability": 0.58},
    {"outcome_id": 2, "label": "Harbor Song", "rendered_percent": 25, "probability": 0.25},
    {"outcome_id": 3, "label": "The Long Field", "rendered_percent": 8, "probability": 0.08},
]
TEAMS = [
    {"outcome_id": 1, "label": "Comets", "rendered_percent": 96, "probability": 0.96},
    {"outcome_id": 2, "label": "Harbors", "rendered_percent": 88, "probability": 0.88},
    {"outcome_id": 3, "label": "Owls", "rendered_percent": 21, "probability": 0.21},
    {"outcome_id": 4, "label": "Larks", "rendered_percent": 7, "probability": 0.07},
]
RECORDS = {
    "1": Record(24, 32, NOW - timedelta(hours=6), "sample"),
    "2": Record(22, 32, NOW - timedelta(hours=6), "sample"),
    "3": Record(12, 31, NOW - timedelta(hours=6), "sample"),
    "4": Record(8, 32, NOW - timedelta(hours=6), "sample"),
}


class FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key: str) -> str | None:
        return self.store.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.store[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True


def _film_caption() -> dict:
    res = write_caption("Best film", FILMS, Facts(one_winner_total=99), now=NOW)
    assert res["caption"] is not None
    return res["caption"]


def _team_caption() -> dict:
    res = write_caption("League leaders", TEAMS, Facts(records=RECORDS), now=NOW)
    assert res["caption"] is not None
    return res["caption"]


def _producer(slug: str = "sample-films") -> rc.RoundupProducer:
    async def produce(_db):
        raise AssertionError("No DB read expected during composition")

    return rc.RoundupProducer(
        slug=slug,
        name="Sample films",
        category="entertainment",
        kicker="BEST FILM",
        footer="Blended chance",
        produce=produce,
        rule={"producer": "sibling_family"},
        relations=("same_event",),
        level="member",
    )


def _members(rows=FILMS, *, machinery: bool = False) -> rc.RoundupMembers:
    return rc.RoundupMembers(
        members=[
            {"type": "market", "id": r["outcome_id"], "card": {"name": r["label"]}}
            for r in rows
        ],
        rows=rows,
        machinery_card=(
            {
                "slug": "machinery-sample-films",
                "form_id": "bars",
                "kicker": "BEST FILM",
                "title": "Sample films",
                "subtitle": "Top contenders",
                "footer": "Blended chance",
                "section_count": 1,
                "destination_href": "/containers/sample-films",
                "rows": [dict(r, market_id=r["outcome_id"]) for r in rows],
            }
            if machinery
            else None
        ),
    )


def test_gate_defaults_off_and_opts_in(monkeypatch):
    monkeypatch.delenv(DISCOVER_COLLECTION_EXPLANATIONS_ENV, raising=False)
    assert discover_collection_explanations_enabled() is False
    for val in ("1", "true", "TRUE", "yes", "on"):
        monkeypatch.setenv(DISCOVER_COLLECTION_EXPLANATIONS_ENV, val)
        assert discover_collection_explanations_enabled() is True
    monkeypatch.setenv(DISCOVER_COLLECTION_EXPLANATIONS_ENV, "false")
    assert discover_collection_explanations_enabled() is False


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "Cedar Tide is at 58% and Harbor Song is at 25%.",
        "Cedar Tide leads by 33 points.",
        "Comets lead at ninety-six percent.",
        "Cedar Tide is first. Harbor Song is second.",
        "Comets sit at the top. Larks sit at the bottom.",
        "Harbor Song trails behind Cedar Tide. The Long Field is last.",
        "Cedar Tide is ten points ahead of Harbor Song.",
    ],
)
def test_anti_regurgitation_rejects_numbers_and_rank_tautologies(bad):
    assert explanation_repeats_card_numbers(bad) is True


def test_anti_regurgitation_allows_real_two_sentence_explanations():
    film = _film_caption()
    team = _team_caption()
    assert explanation_repeats_card_numbers(film["commentary"]) is False
    assert explanation_repeats_card_numbers(team["commentary"]) is False
    assert (
        explanation_repeats_card_numbers(
            "Anything that happens by an early date has also happened by a later one. "
            "That is why the latest date is on top and the earliest is at the bottom."
        )
        is False
    )


def test_cache_roundtrip_and_fail_silent_reads():
    redis = FakeRedis()
    caption = _film_caption()
    assert store_collection_explanation_sync("sample-films", caption, redis_client=redis)
    assert redis.ttls[explanation_cache_key("sample-films")] == EXPLANATION_CACHE_TTL_SECONDS
    loaded = read_collection_explanation_sync("sample-films", redis_client=redis)
    assert loaded == caption

    # Rejects regurgitating/numeric payloads on write and read.
    bad = {**caption, "commentary": "Cedar Tide is at 58% and leads the field."}
    assert store_collection_explanation_sync("bad-slug", bad, redis_client=redis) is False
    redis.store[explanation_cache_key("poison")] = json.dumps(bad)
    assert read_collection_explanation_sync("poison", redis_client=redis) is None

    # Broken Redis fails silently without raising.
    class BrokenRedis:
        def get(self, _k):
            raise RuntimeError("redis down")

        def set(self, _k, _v, ex=None):
            raise RuntimeError("redis down")

    assert read_collection_explanation_sync("sample-films", redis_client=BrokenRedis()) is None
    assert store_collection_explanation_sync("sample-films", caption, redis_client=BrokenRedis()) is False


def test_feed_item_and_container_gate_and_attach_cached_explanation(monkeypatch):
    import asyncio
    import time

    clear_explanation_memory_cache_for_tests()
    caption = _film_caption()
    producer = _producer("sample-films")
    members = _members(FILMS, machinery=True)

    calls = 0

    def fake_read(slug: str):
        nonlocal calls
        calls += 1
        time.sleep(0.02)
        return caption if slug == "sample-films" else None

    with monkeypatch.context() as mp:
        mp.setattr(
            "app.utils.collection_explanation_cache.read_collection_explanation_sync",
            fake_read,
        )

        # Gate OFF: never touches cache, never attaches caption.
        monkeypatch.delenv(DISCOVER_COLLECTION_EXPLANATIONS_ENV, raising=False)
        feed_off = rc.compose_roundup_feed_item(producer, members)
        page_off = rc.compose_roundup_container(producer, members)
        assert calls == 0
        assert "caption" not in feed_off["data"]["roundup"]
        assert "caption" not in feed_off["data"]["roundup"]["machinery_card"]
        assert page_off["caption"] is None

        # Gate ON, cold miss through paired sync composers: ZERO blocking Redis reads.
        monkeypatch.setenv(DISCOVER_COLLECTION_EXPLANATIONS_ENV, "true")
        t0 = time.monotonic()
        page_cold = rc.compose_roundup_container(producer, members)
        feed_cold = rc.compose_roundup_feed_item(producer, members)
        assert calls == 0
        assert (time.monotonic() - t0) < 0.01
        assert page_cold["caption"] is None
        assert "caption" not in feed_cold["data"]["roundup"]

    # Prefetch once off the event loop (single Redis read shared by both composers).
    redis = FakeRedis()
    assert store_collection_explanation_sync("sample-films", caption, redis_client=redis)
    clear_explanation_memory_cache_for_tests()

    redis_reads = 0

    class SlowRedis:
        def get(self, key: str):
            nonlocal redis_reads
            redis_reads += 1
            time.sleep(0.02)
            return redis.get(key)

    slow_redis = SlowRedis()

    async def _run_prefetch():
        loop = asyncio.get_running_loop()
        fired_at: list[float] = []
        started = time.monotonic()
        loop.call_soon(lambda: fired_at.append(time.monotonic() - started))
        await prefetch_collection_explanation("sample-films", redis_client=slow_redis)
        # Second call hits memory cache without another Redis read.
        await prefetch_collection_explanation("sample-films", redis_client=slow_redis)
        return fired_at[0]

    callback_delay = asyncio.run(_run_prefetch())
    assert redis_reads == 1
    assert callback_delay < 0.015

    # Paired composers now read non-blockingly from memory and attach verified caption.
    feed_on = rc.compose_roundup_feed_item(producer, members)
    page_on = rc.compose_roundup_container(producer, members)
    assert redis_reads == 1
    roundup_cap = feed_on["data"]["roundup"]["caption"]
    assert roundup_cap["commentary"] == caption["commentary"]
    assert roundup_cap["no_number_verified"] is True
    assert roundup_cap["order"]["leaders"] == ["1"]
    assert feed_on["data"]["roundup"]["machinery_card"]["caption"] == roundup_cap
    assert page_on["caption"] == roundup_cap

    # Flipped order: cached explanation is suppressed automatically.
    flipped_rows = [
        {"outcome_id": 1, "label": "Cedar Tide", "rendered_percent": 30, "probability": 0.30},
        {"outcome_id": 2, "label": "Harbor Song", "rendered_percent": 60, "probability": 0.60},
        {"outcome_id": 3, "label": "The Long Field", "rendered_percent": 10, "probability": 0.10},
    ]
    flipped_feed = rc.compose_roundup_feed_item(producer, _members(flipped_rows, machinery=True))
    assert "caption" not in flipped_feed["data"]["roundup"]
    assert "caption" not in flipped_feed["data"]["roundup"]["machinery_card"]

    # Cache miss via prefetch caches negative hit so repeated calls don't re-hit Redis.
    clear_explanation_memory_cache_for_tests()
    miss_reads = 0

    class MissRedis:
        def get(self, _key: str):
            nonlocal miss_reads
            miss_reads += 1
            return None

    miss_redis = MissRedis()

    async def _run_miss():
        await prefetch_collection_explanation("missing-slug", redis_client=miss_redis)
        await prefetch_collection_explanation("missing-slug", redis_client=miss_redis)

    asyncio.run(_run_miss())
    assert miss_reads == 1
    assert read_collection_explanation_cached_nowait("missing-slug") is None
    clear_explanation_memory_cache_for_tests()


def test_compose_container_caption_preserves_facts_as_of_and_rejects_regurgitation(monkeypatch):
    from dataclasses import replace

    team = _team_caption()
    film = _film_caption()
    producer = _producer("sample-films")
    members_with_caption = replace(_members(FILMS, machinery=True), caption=film)

    # Gate OFF: parity with origin/master — no facts_as_of added, no machinery_card caption
    # copied, and no new rank-only filter applied.
    monkeypatch.delenv(DISCOVER_COLLECTION_EXPLANATIONS_ENV, raising=False)
    off_caption = compose_container_caption({"caption": team}, members=TEAMS, now=NOW)
    assert off_caption is not None
    assert "facts_as_of" not in off_caption
    off_feed = rc.compose_roundup_feed_item(producer, members_with_caption)
    assert off_feed["data"]["roundup"]["caption"]["commentary"] == film["commentary"]
    assert "caption" not in off_feed["data"]["roundup"]["machinery_card"]
    tautology = {**team, "commentary": "Comets are first. Larks are last."}
    assert compose_container_caption({"caption": tautology}, members=TEAMS, now=NOW) is not None

    # Gate ON: preserves facts_as_of, mirrors onto machinery_card, rejects rank-only tautology.
    monkeypatch.setenv(DISCOVER_COLLECTION_EXPLANATIONS_ENV, "true")
    shown = compose_container_caption({"caption": team}, members=TEAMS, now=NOW)
    assert shown is not None
    assert shown["facts_as_of"] == team["facts_as_of"]
    assert shown["order"]["leaders"] == ["1", "2"]
    on_feed = rc.compose_roundup_feed_item(producer, members_with_caption)
    assert on_feed["data"]["roundup"]["machinery_card"]["caption"] == on_feed["data"]["roundup"]["caption"]
    assert compose_container_caption({"caption": tautology}, members=TEAMS, now=NOW) is None


def test_publish_written_cache_skips_missing_and_stores_valid():
    redis = FakeRedis()
    film = _film_caption()
    count = job.publish_written_cache(
        {
            "sample-films": {"caption": film},
            "empty-set": {"caption": None, "why_not": "empty"},
            "bad-set": {"caption": {**film, "commentary": "Cedar Tide is at 58%."}},
        },
        redis_client=redis,
    )
    assert count == 1
    assert explanation_cache_key("sample-films") in redis.store
    assert explanation_cache_key("empty-set") not in redis.store
    assert explanation_cache_key("bad-set") not in redis.store


def test_switch_off_ignores_cached_on_entry_from_prefetched_shared(monkeypatch):
    """Exact #16773 Checker repro: ON-encoded shared cache entry cannot leak caption when OFF."""
    import asyncio
    from sqlalchemy.ext.asyncio import AsyncSession

    clear_explanation_memory_cache_for_tests()
    rc._roundup_local_cache.clear()
    caption = _film_caption()
    members = _members(FILMS, machinery=True)

    async def produce(_db):
        return members

    producer = rc.RoundupProducer(
        slug="sample-films-iso",
        name="Sample films",
        category="entertainment",
        kicker="BEST FILM",
        footer="Blended chance",
        produce=produce,
        rule={"producer": "sibling_family"},
        relations=("same_event",),
        level="member",
    )

    monkeypatch.setenv(DISCOVER_COLLECTION_EXPLANATIONS_ENV, "true")
    redis = FakeRedis()
    assert store_collection_explanation_sync("sample-films-iso", caption, redis_client=redis)
    assert rc._redis_cache_key("sample-films-iso").endswith(":ce1")

    # Build ON entry (with caption attached on Hub, roundup, and machinery_card).
    feed_on, page_on = asyncio.run(
        rc.evaluate_roundup_producer(producer, object(), now=NOW.timestamp(), force_refresh=True)
    )
    assert feed_on["data"]["roundup"]["caption"]["commentary"] == caption["commentary"]
    assert feed_on["data"]["roundup"]["machinery_card"]["caption"]["commentary"] == caption["commentary"]
    assert page_on["caption"]["commentary"] == caption["commentary"]

    encoded = rc._encode_roundup_cache_entry(
        ts=NOW.timestamp(),
        ttl_s=300.0,
        stale_ttl_s=600.0,
        feed_item=feed_on,
        container_payload=page_on,
    )

    # Switch explanations OFF, clear local cache, and pass encoded ON entry via prefetched_shared.
    monkeypatch.delenv(DISCOVER_COLLECTION_EXPLANATIONS_ENV, raising=False)
    rc._roundup_local_cache.clear()
    assert not rc._redis_cache_key("sample-films-iso").endswith(":ce1")

    import app.utils.container_read_cache as crc
    import sqlalchemy.ext.asyncio as sqla_async

    class FakeAsyncSession:
        pass

    monkeypatch.setattr(sqla_async, "AsyncSession", FakeAsyncSession)
    monkeypatch.setattr(crc, "container_read_cache_enabled", lambda: True)

    async def _no_store(*_a, **_kw):
        return None

    monkeypatch.setattr(rc, "_store_roundup_cache_entry", _no_store)

    feed_off, page_off = asyncio.run(
        rc.evaluate_roundup_producer(
            producer,
            FakeAsyncSession(),
            now=NOW.timestamp() + 1.0,
            prefetched_shared=encoded,
            shared_read_ok=True,
        )
    )
    assert "caption" not in feed_off["data"]["roundup"]
    assert "caption" not in feed_off["data"]["roundup"]["machinery_card"]
    assert page_off["caption"] is None
    rc._roundup_local_cache.clear()
    clear_explanation_memory_cache_for_tests()


def test_cold_redis_miss_never_delays_evaluate_roundup_producer(monkeypatch):
    """Exact #16773 Checker repro: 20 ms cold Redis miss runs off the producer wait."""
    import asyncio
    import time

    clear_explanation_memory_cache_for_tests()
    rc._roundup_local_cache.clear()
    caption = _film_caption()
    redis = FakeRedis()
    assert store_collection_explanation_sync("sample-films-cold", caption, redis_client=redis)
    clear_explanation_memory_cache_for_tests()

    reads = 0

    class SlowRedis:
        def get(self, key: str):
            nonlocal reads
            reads += 1
            time.sleep(0.02)
            return redis.get(key)

    slow_redis = SlowRedis()
    from app.utils import collection_explanation_cache as cec

    real_read = cec.read_collection_explanation_sync
    monkeypatch.setattr(
        cec,
        "read_collection_explanation_sync",
        lambda slug, redis_client=None: real_read(slug, redis_client=slow_redis),
    )
    monkeypatch.setenv(DISCOVER_COLLECTION_EXPLANATIONS_ENV, "true")
    members = _members(FILMS, machinery=True)

    async def produce(_db):
        return members

    producer = rc.RoundupProducer(
        slug="sample-films-cold",
        name="Sample films",
        category="entertainment",
        kicker="BEST FILM",
        footer="Blended chance",
        produce=produce,
        rule={"producer": "sibling_family"},
        relations=("same_event",),
        level="member",
    )

    async def _run():
        durations = []
        for _ in range(3):
            t0 = time.monotonic()
            feed, _page = await rc.evaluate_roundup_producer(
                producer, object(), now=NOW.timestamp(), force_refresh=True
            )
            durations.append(time.monotonic() - t0)
            assert "caption" not in feed["data"]["roundup"]
        # Wait for the single deduplicated background task to finish.
        await asyncio.sleep(0.05)
        warm_feed, warm_page = await rc.evaluate_roundup_producer(
            producer, object(), now=NOW.timestamp(), force_refresh=True
        )
        return durations, warm_feed, warm_page

    durations, warm_feed, warm_page = asyncio.run(_run())
    assert all(d < 0.01 for d in durations), durations
    assert reads == 1
    assert warm_feed["data"]["roundup"]["caption"]["commentary"] == caption["commentary"]
    assert warm_page["caption"]["commentary"] == caption["commentary"]
    rc._roundup_local_cache.clear()
    clear_explanation_memory_cache_for_tests()
