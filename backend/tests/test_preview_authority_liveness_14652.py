"""Health requires recent publication evidence from each preview source."""

from datetime import datetime, timedelta, timezone

import pytest
from redis import Redis

from app.tasks import live_blend_refresh
from app.tasks.live_blend_refresh import LiveBlendRefresher
from app.utils import blend_preview
from app.utils.dnpl_authority_registry import (
    AuthorityLedgerRegistry,
    build_preview_authority_stopped_marker,
    read_preview_authority_health,
)
from tests.test_blend_preview_ledger_tsp1_10090 import redis_kwargs  # noqa: F401
from tests.test_dnpl_authority_registry_10090 import proposal, registry
from tests.test_dnpl_redis_authority_10090 import initial, rig  # noqa: F401

SOURCES = ("kalshi", "polymarket")


@pytest.mark.asyncio
async def test_preparing_authority_has_no_positive_health_proof(monkeypatch, rig, redis_kwargs):  # noqa: F811
    client, authority = rig
    assert authority.state == "preparing"
    # An unbound process writes no marker even if its receipt loop is awake.
    reg = AuthorityLedgerRegistry(sources=frozenset(SOURCES))
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    worker = LiveBlendRefresher("kalshi")
    monkeypatch.setattr(worker, "_client", lambda: client)
    await worker.refresh_pending()
    with Redis(**redis_kwargs) as reader:
        health = read_preview_authority_health(reader)
    assert health["stop_reported"] is False
    assert health["bound"] is False
    for source in SOURCES:
        assert health["sources"][source]["bound"] is False
        assert health["sources"][source]["authority_state"] == "unknown"
        assert health["sources"][source]["last_frame_age_s"] is None


@pytest.mark.asyncio
async def test_health_tracks_real_guarded_frames_and_their_age(monkeypatch, rig, redis_kwargs):  # noqa: F811
    client, authority = rig
    await initial(client, authority)
    now = datetime.now(timezone.utc)
    reg = registry(authority, now)
    monkeypatch.setattr(blend_preview, "registry", lambda: reg)
    monkeypatch.setattr(live_blend_refresh, "_wall", lambda: now.timestamp())
    workers = [LiveBlendRefresher(source) for source in SOURCES]

    with Redis(**redis_kwargs) as reader:
        for source, worker in zip(SOURCES, workers, strict=True):
            marker = f"bainluck:preview_authority_live:{source}"
            monkeypatch.setattr(worker, "_client", lambda: client)
            await reg.claim(client.execute_command, source)
            await worker.refresh_pending()
            assert reader.get(marker) is None
            ops = await proposal(reg, client.execute_command, source, now=now)
            await worker._publish_previews(ops)
            assert worker.preview_stats["published"] == 1
            await worker.refresh_pending()
            task = getattr(worker, "_preview_live_marker_task", None)
            if task is not None:
                await task
            assert 0 < reader.ttl(marker) <= 180

        health = read_preview_authority_health(reader, now=now + timedelta(seconds=30))
        assert health["bound"] is True
        assert health["stop_reported"] is False
        for source in SOURCES:
            data = health["sources"][source]
            assert data["authority_state"] == "ready"
            assert data["incarnation"] == authority.incarnation
            assert data["frames_published_total"] == 1
            assert data["last_frame_age_s"] == 30

        for worker in workers:
            marker_task = worker._preview_live_marker_task
            await worker.refresh_pending()
            assert worker._preview_live_marker_task is marker_task
        later = read_preview_authority_health(reader, now=now + timedelta(seconds=90))
        assert later["sources"]["kalshi"]["last_frame_age_s"] == 90

        key, payload, ttl = build_preview_authority_stopped_marker(
            "kalshi",
            "guard_lost",
            reported_at=(now + timedelta(seconds=91)).isoformat(),
        )
        await client.set(key, payload, ex=ttl)
        stopped = read_preview_authority_health(reader, now=now + timedelta(seconds=92))
        assert stopped["stop_reported"] is True
        assert stopped["bound"] is False
        assert stopped["sources"]["kalshi"]["bound"] is False
        assert stopped["sources"]["kalshi"]["reason"] == "guard_lost"
        assert stopped["sources"]["polymarket"]["bound"] is True
