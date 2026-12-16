"""Fictional cards only. The owner round reuses the existing judgment store."""

import asyncio
from collections import Counter
from random import Random
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.routes import admin_judgments as route, admin_utils
from app.services import discover_round as service
from app.utils.discover_round import Candidate, History, choose, held_back, identities

ROOT = "/admin/ranking-judgments/discover-round"


def card(rank, **keys):
    return Candidate(
        {
            "rank": rank,
            "name": f"Harbor {rank}",
            "card_fingerprint": "fixture",
            "market_id": rank,
            "top_outcomes": [{"name": "Opens"}],
        },
        identities(rank, **keys),
    )


def test_draw_uses_real_ranks_and_randomizes_only_the_last_share():
    rows = [card(i) for i in range(1, 81)]
    draw = choose(rows, History(), rng=Random(1))
    assert Counter(c["selection_reason"] for c in draw) == {
        "top": 10,
        "edge": 6,
        "random": 4,
    }
    assert [c["rank"] for c in draw[:16]] == [*range(1, 11), 20, 19, 18, 21, 22, 23]
    assert len({c["market_id"] for c in draw}) == 20
    other = choose(rows, History(), rng=Random(2))
    assert other[:16] == draw[:16] and other[16:] != draw[16:]
    assert choose(rows, History(), rng=Random(1)) == draw


def test_short_draw_leaves_gaps_and_rejects_placeholders():
    rows = [card(i) for i in range(1, 6)]
    rows[0].card["name"] = "<missing>"
    rows[1].card["top_outcomes"][0]["name"] = "\u200b"
    rows[2].card["name"] = "..."
    assert [c["rank"] for c in choose(rows, History())] == [4, 5]
    assert choose([], History()) == []
    outside = choose([card(n) for n in range(25, 60)], History())
    assert Counter(c["selection_reason"] for c in outside) == {"edge": 3, "random": 4}


@pytest.mark.parametrize(
    "relation",
    [
        {"story": "bridge"},
        {"group": "span"},
        {"canonical": "port"},
        {"event": 111},
        {"name": "Harbor crossing"},
    ],
)
def test_vote_and_twins_stay_out_of_all_shares(relation):
    prior = History()
    prior.record("futures:1", identities(1, **relation))
    rows = [
        card(1),
        card(3, **relation),
        card(21, **relation),
        card(52, **relation),
        card(2, story="east"),
        card(20, story="east"),
        card(60, story="east"),
    ]
    assert [c["rank"] for c in choose(rows, prior)] == [2]
    assert prior.total == 1


def test_quarter_uses_the_first_hex_digit_of_the_typed_key():
    import hashlib

    keys = [f"futures:{n}" for n in range(1, 201)]
    assert {
        hashlib.sha256(k.encode()).hexdigest()[0] for k in keys if held_back(k)
    } == set("0123")
    h = History()
    for key in keys:
        h.record(key, set())
    assert h.counts() == {
        "total": len(keys),
        "held_back": sum(hashlib.sha256(k.encode()).digest()[0] < 64 for k in keys),
    }


@pytest.mark.asyncio
async def test_prior_event_is_typed_and_old_story_and_current_group_both_count():
    event = ("event", 41, None, None, None, None, None, None, None, None, None)
    changed = (
        "futures",
        3,
        None,
        "Old harbor",
        "old",
        "span",
        "New harbor",
        "weather",
        "pier",
        "port",
        55,
    )
    db = SimpleNamespace(execute=AsyncMock(return_value=[event, changed]))
    prior = await service.history(
        db, service.Owner(9, "reviewer@example.invalid", frozenset())
    )
    assert prior.counts() == {
        "total": 2,
        "held_back": int(held_back("event:41")) + int(held_back("futures:3")),
    }
    assert "futures:41" not in prior.seen
    assert {
        "event:41",
        "event:55",
        "futures:3",
        "story:old",
        "group:span",
        "group:pier",
        "canonical:port",
        "name:old harbor",
        "name:new harbor",
    } <= prior.seen


def market():
    from app.models.models import FuturesMarket, FuturesOutcome

    return FuturesMarket(
        id=41,
        name="When will the harbor open?",
        status="open",
        llm_sport_category="weather",
        source="fixture",
        external_id="port",
        outcomes=[
            FuturesOutcome(id=1, name="Early", current_probability=0.6, rank=1),
            FuturesOutcome(id=2, name="Late", current_probability=0.4, rank=2),
        ],
    )


@pytest.fixture
def cache(monkeypatch):
    monkeypatch.setattr(service, "_hides", service._HideState())

    class Cache:
        value = None

        async def get(self, key):
            assert key == service.HIDES_KEY
            return self.value

        async def set(self, key, value, *, ex, nx=False):
            assert key == service.HIDES_KEY and ex > 0
            if nx and self.value is not None:
                return None
            self.value = value
            return True

        async def eval(self, script, count, key, marker, value):
            assert script == service._PUBLISH and key == service.HIDES_KEY
            if self.value == marker:
                self.value = value
                return True
            return 0

    client = Cache()
    monkeypatch.setattr(
        service.request_cache, "get_shared_async_redis", AsyncMock(return_value=client)
    )
    return client


@pytest.fixture
def client(monkeypatch, cache):
    db = SimpleNamespace(
        add=lambda row: added.append(row),
        execute=AsyncMock(),
        flush=AsyncMock(),
        commit=AsyncMock(),
        delete=AsyncMock(),
        scalar=AsyncMock(),
        scalars=AsyncMock(side_effect=[[41], []]),
    )
    added = []

    async def flush():
        if added:
            added[0].id = 81

    db.flush.side_effect = flush
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.get_db_rw] = lambda: db
    app.dependency_overrides[route.get_db] = lambda: db

    @app.middleware("http")
    async def account(request: Request, call_next):
        setattr(
            request.state,
            admin_utils.ACCOUNT_ACCESS_LEVEL_STATE_ATTR,
            request.headers.get("role", "owner"),
        )
        setattr(request.state, admin_utils.ACCOUNT_USER_ID_STATE_ATTR, 9)
        setattr(
            request.state,
            admin_utils.ACCOUNT_USER_EMAIL_STATE_ATTR,
            "reviewer@example.invalid",
        )
        return await call_next(request)

    m = market()
    deck = {
        "items": [
            {"type": "event", "data": {"id": m.id}},
            {"type": "futures", "data": {"id": m.id}},
        ]
    }
    monkeypatch.setattr(
        route, "read_served_discover_deck", AsyncMock(return_value=deck)
    )
    monkeypatch.setattr(service, "_markets", AsyncMock(return_value={m.id: m}))
    monkeypatch.setattr(service, "history", AsyncMock(side_effect=lambda *_: History()))
    with TestClient(app) as c:
        yield c, m, added, db


def vote(c, label="love"):
    response = c.get(ROOT)
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    (row,) = response.json()["items"]
    assert row["rank"] == 2 and row["selection_reason"] == "top"
    assert row["candidate_source"] == "served_discover" and "score" not in row
    return {
        "market_id": row["market_id"],
        "label": label,
        "rank_seen": row["rank"],
        "card_fingerprint": row["card_fingerprint"],
        "reason_tags": [],
    }


@pytest.mark.parametrize("role", ["admin", "labeler", "reader"])
def test_only_owner_can_read_change_or_hide(client, role):
    c, _, added, _ = client
    body = {
        "label": "kill",
        "market_id": 41,
        "rank_seen": 2,
        "card_fingerprint": "fixture",
    }
    headers = {"role": role}
    for response in (
        c.get(ROOT, headers=headers),
        c.get(ROOT + "/counts", headers=headers),
        c.post(ROOT, headers=headers, json=body),
        c.delete(ROOT + "/1", headers=headers),
        c.post("/admin/ranking-judgments", headers=headers, json=body),
    ):
        assert response.status_code == 403
    assert not added
    route.read_served_discover_deck.assert_not_awaited()


@pytest.mark.parametrize("label", ["love", "fine", "bad", "kill"])
def test_live_save_and_undo(client, label):
    c, _, added, db = client
    body = vote(c, label)
    if label == "bad":
        body["reason_tags"] = ["stale"]
    r = c.post(ROOT, json=body)
    assert r.status_code == 200
    assert r.json() == {
        "id": 81,
        "status": "ok",
        "label": label,
        "hidden": label == "kill",
        "in_roundup": False,
        "total": 1,
        "held_back": int(held_back("futures:41")),
    }
    (row,) = added
    assert row.label == label and row.surface == "discover"
    assert row.reason_tags == body["reason_tags"]
    assert row.label_metadata["drift_gate"]["bound"] is True
    assert row.label_metadata["card_snapshot"]["name"] == "When will the harbor open?"
    assert "score" not in row.label_metadata["card_snapshot"]
    assert "selection_reason" not in row.label_metadata["card_snapshot"]
    db.scalar.return_value = row
    r = c.delete(ROOT + "/81")
    assert r.json() == {
        "status": "deleted",
        "id": 81,
        "label": label,
        "total": 0,
        "held_back": 0,
    }
    db.delete.assert_awaited_once_with(row)
    db.scalar.return_value = None
    assert c.delete(ROOT + "/81").status_code == 404


def test_old_delete_cannot_leave_a_hidden_market_in_cache(client, monkeypatch):
    c, _, added, db = client
    assert c.post(ROOT, json=vote(c, "kill")).status_code == 200
    monkeypatch.setattr(
        route,
        "_resolve_reviewer_identity",
        AsyncMock(return_value="reviewer@example.invalid"),
    )
    db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: added[0])
    assert c.delete("/admin/ranking-judgments/81").status_code == 409
    db.delete.assert_not_awaited()


def test_changed_or_already_judged_cards_never_store_a_vote(client):
    c, m, added, db = client
    body = vote(c, "kill")
    m.name = "Which harbor opens?"
    assert c.post(ROOT, json=body).status_code == 409
    body = vote(c)
    m.outcomes[0].current_probability, m.outcomes[1].current_probability = 0.8, 0.2
    assert c.post(ROOT, json=body).status_code == 409
    body = vote(c)
    service.history.side_effect = lambda *_: History(seen={"futures:41"})
    assert c.post(ROOT, json=body).status_code == 409
    assert not added
    db.commit.assert_not_awaited()


@pytest.mark.parametrize("problem", [{"has_more": True}, {"build_quality": "degraded"}])
def test_never_draw_from_a_partial_page(client, problem):
    c, _, added, db = client
    route.read_served_discover_deck.return_value.update(problem)
    assert c.get(ROOT).status_code == 503
    route.read_served_discover_deck.assert_awaited_once_with(db, limit=5000)
    assert not added


def test_keeps_positions_around_missing_malformed_and_duplicate_items(client):
    c, _, _, _ = client
    items = route.read_served_discover_deck.return_value["items"]
    items[:0] = [
        None,
        {"type": "futures", "data": "bad"},
        {"type": "futures", "data": {"id": True}},
    ]
    items.append(items[-1])
    (row,) = c.get(ROOT).json()["items"]
    assert row["rank"] == 5


def test_bad_can_skip_reason_but_never_accept_text_or_a_forged_reviewer(client):
    c, _, added, _ = client
    body = vote(c, "bad")
    for extra in ({"reviewer": "other"}, {"reason_tags": ["other"]}, {"label": "skip"}):
        assert c.post(ROOT, json={**body, **extra}).status_code == 422
    assert not added
    assert c.post(ROOT, json=body).status_code == 200
    assert added[0].reason_tags == []


@pytest.mark.asyncio
async def test_owner_hide_applies_to_cached_market_and_bundle_until_undo(cache):
    from app.routes.feed import _public_feed_response
    from starlette.requests import Request
    from starlette.responses import Response

    market_card = {"type": "futures", "data": {"id": 41}}
    event = {"type": "event", "data": {"id": 41}}
    cached = {
        "items": [
            market_card,
            event,
            {"type": "bundle", "data": {"items": [market_card]}},
        ]
    }

    @_public_feed_response
    async def serve(response, request, **kwargs):
        return cached

    request = Request(
        {"type": "http", "method": "GET", "path": "/api/feed", "headers": []}
    )
    db = SimpleNamespace(scalars=AsyncMock(side_effect=[[41], []]), commit=AsyncMock())
    assert (await serve(Response(), request, db=db))["items"] == [event]
    assert len(cached["items"]) == 3
    assert (await serve(Response(), request, db=db))["items"] == [event]
    db.scalars.assert_awaited_once()
    await service._commit(db, "kill")
    assert (await serve(Response(), request, db=db))["items"] == cached["items"]
    assert (await serve(Response(), request, db=db, mode="sports"))["items"] == cached[
        "items"
    ]
    assert db.scalars.await_count == 2


@pytest.mark.asyncio
async def test_slow_cache_miss_cannot_undo_later_hide(cache):
    db = SimpleNamespace(scalars=AsyncMock(return_value=[41]), commit=AsyncMock())

    async def old_snapshot(*_args):
        await service._commit(db, "kill")
        return []

    slow = SimpleNamespace(scalars=AsyncMock(side_effect=old_snapshot))
    assert await service._feed_hides(slow) == set()
    assert service._hides.last == {41}
    assert await service._feed_hides(db) == {41}
    db.scalars.assert_awaited_once()


@pytest.mark.asyncio
async def test_feed_survives_hide_read_failure_and_recovers(cache, caplog, monkeypatch):
    now = 12
    monkeypatch.setattr(service, "monotonic", lambda: now)
    first = {"type": "futures", "data": {"id": 41}}
    other = {"type": "futures", "data": {"id": 42}}
    deck = {"items": [first, other]}
    db = SimpleNamespace(scalars=AsyncMock(side_effect=TimeoutError("private payload")))
    with caplog.at_level("ERROR", logger=service.__name__):
        assert await service.apply_owner_hides(db, deck) is deck
    assert "Discover hide list unavailable" in caplog.text
    assert "private payload" not in caplog.text
    cache.value = "[41]"
    assert (await service.apply_owner_hides(db, deck))["items"] == [other]
    cache.get = AsyncMock(side_effect=OSError)
    assert (await service.apply_owner_hides(db, deck))["items"] == [other]
    db.scalars = AsyncMock(return_value=[])
    now += 29
    assert (await service.apply_owner_hides(db, deck))["items"] == [other]
    db.scalars.assert_not_awaited()
    now += 1
    assert await service.apply_owner_hides(db, deck) is deck
    db.scalars.assert_awaited_once()
    db.scalars = AsyncMock(side_effect=ConnectionError)
    assert await service.apply_owner_hides(db, deck) is deck
    assert deck["items"] == [first, other]


@pytest.mark.asyncio
async def test_read_during_commit_cannot_displace_the_new_hide(cache):
    # A feed sees only previously committed votes until the writer finishes.
    reader = SimpleNamespace(scalars=AsyncMock(return_value=[]))

    async def interleave():
        assert await service._feed_hides(reader) == set()

    writer = SimpleNamespace(
        scalars=AsyncMock(return_value=[41]), commit=AsyncMock(side_effect=interleave)
    )
    await service._commit(writer, "kill")
    cache.get = AsyncMock(side_effect=OSError)
    reader.scalars = AsyncMock(side_effect=TimeoutError)
    assert await service._feed_hides(reader) == {41}


@pytest.mark.asyncio
async def test_two_commits_cannot_publish_the_older_snapshot(cache):
    newer = SimpleNamespace(
        scalars=AsyncMock(return_value=[41, 42]), commit=AsyncMock()
    )
    older = SimpleNamespace(scalars=AsyncMock(return_value=[41]), commit=AsyncMock())
    # The second commit wins after the first commit but before its Redis publish.

    async def interleave():
        await service._commit(newer, "kill")

    older.commit.side_effect = interleave
    await service._commit(older, "kill")
    assert await service._hidden_ids(older) == {41, 42}
    assert service._hides.last == {41, 42}


@pytest.mark.asyncio
async def test_failed_write_cannot_seed_a_local_hide(cache):
    db = SimpleNamespace(
        scalars=AsyncMock(return_value=[41]), commit=AsyncMock(side_effect=OSError)
    )
    with pytest.raises(OSError):
        await service._commit(db, "kill")
    assert service._hides.last is None


@pytest.mark.asyncio
async def test_incomplete_cache_uses_stored_votes_and_failed_invalidation_blocks_commit(
    cache,
):
    db = SimpleNamespace(scalars=AsyncMock(return_value=[41]), commit=AsyncMock())
    for cache.value in ('"pending"', "[true]", "junk"):
        assert await service._feed_hides(db) == {41}
    cache.get = AsyncMock(side_effect=OSError)
    assert await service._feed_hides(db) == {41}
    cache.set = AsyncMock(side_effect=OSError)
    with pytest.raises(service.HTTPException) as failure:
        await service._commit(db, "kill")
    assert failure.value.status_code == 503
    db.commit.assert_not_awaited()


def test_admin_drop_on_a_different_deck_still_stores(client, monkeypatch):
    c, _, added, db = client
    db.refresh = AsyncMock()
    monkeypatch.setattr(route, "_authorize_admin", AsyncMock(return_value=True))
    monkeypatch.setattr(
        route,
        "_resolve_account_identity",
        AsyncMock(return_value=(12, "helper@example.invalid", "admin", "")),
    )
    r = c.post(
        "/admin/ranking-judgments",
        headers={"role": "admin"},
        json={
            "surface": "grade_sets_v2_deck",
            "item_type": "futures",
            "market_name": "Island ferry",
            "rank_seen": 1,
            "label": "kill",
        },
    )
    assert r.status_code == 200
    (row,) = added
    assert row.label == "kill" and row.surface == "grade_sets_v2_deck"
    assert row.reviewer == "helper@example.invalid"
    db.commit.assert_awaited_once()


def test_deck_timeout_refuses_to_draw_or_write(client, monkeypatch):
    c, _, added, _ = client
    monkeypatch.setattr(route, "_DECK_TIMEOUT_SECONDS", 0.01)

    async def slow(*args, **kwargs):
        await asyncio.sleep(3)

    route.read_served_discover_deck.side_effect = slow
    assert c.get(ROOT).status_code == 503
    assert not added


@pytest.mark.parametrize(
    "bundle",
    [
        {"member_ids": [41]},
        {"items": [{"type": "futures", "data": {"id": 41}}]},
    ],
)
def test_roundup_warning_follows_the_drawn_card_through_the_receipt(client, bundle):
    c, _, _, _ = client
    deck = route.read_served_discover_deck.return_value["items"]
    first = c.get(ROOT).json()["items"][0]
    assert first["in_roundup"] is False
    deck.append({"type": "bundle", "data": bundle})
    grouped = c.get(ROOT).json()["items"][0]
    assert grouped["in_roundup"] is True
    assert grouped["card_fingerprint"] != first["card_fingerprint"]
    body = vote(c, "kill")
    assert c.post(ROOT, json={**body, "in_roundup": False}).status_code == 422
    receipt = c.post(ROOT, json=body)
    assert receipt.status_code == 200
    assert receipt.json()["in_roundup"] is True


@pytest.mark.asyncio
async def test_malformed_members_do_not_drop_neighboring_cards(cache):
    healthy = {"type": "futures", "data": {"id": 17}}
    hidden = {"type": "futures", "data": {"id": 41}}
    malformed = {"type": "bundle", "data": {"member_ids": 41, "items": [None, hidden]}}
    cache.value = "[41]"
    deck = {"items": [healthy, malformed, hidden]}
    assert (await service.apply_owner_hides(None, deck))["items"] == [healthy]
    assert len(deck["items"]) == 3


@pytest.mark.asyncio
async def test_deadline_and_outage_throttle_even_when_database_fails(
    cache, monkeypatch
):
    original = service.request_cache.bounded_redis_call
    bounded = AsyncMock(wraps=original)
    monkeypatch.setattr(service.request_cache, "bounded_redis_call", bounded)
    cache.get = AsyncMock(side_effect=TimeoutError)
    db = SimpleNamespace(scalars=AsyncMock(side_effect=OSError))
    assert await service._feed_hides(db) == set()
    assert bounded.await_args.kwargs["deadline_ms"] == 100
    await asyncio.gather(*(service._feed_hides(db) for _ in range(12)))
    db.scalars.assert_awaited_once()
    cache.get = AsyncMock(return_value="[17]")
    assert await service._feed_hides(db) == {17}
    assert "setex', KEYS[1], 900," in service._PUBLISH
