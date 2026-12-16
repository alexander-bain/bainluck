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
def client(monkeypatch):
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


def vote(c, label="keep"):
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
    }


@pytest.mark.parametrize("role", ["admin", "labeler", "reader"])
def test_only_owner_can_read_or_grade(client, role):
    c, _, added, _ = client
    body = {
        "label": "drop",
        "market_id": 41,
        "rank_seen": 2,
        "card_fingerprint": "fixture",
    }
    headers = {"role": role}
    for response in (
        c.get(ROOT, headers=headers),
        c.get(ROOT + "/counts", headers=headers),
        c.post(ROOT, headers=headers, json=body),
    ):
        assert response.status_code == 403
    assert not added
    route.read_served_discover_deck.assert_not_awaited()


@pytest.mark.parametrize("label", ["great", "keep", "fix", "dull", "drop"])
def test_answer_only_records_a_grade(client, label):
    c, _, added, db = client
    data = c.get(ROOT).json()
    assert [r["value"] for r in data["choices"]] == ["great", "keep", "fix", "dull", "drop"]
    assert all(r["label"] and r["hint"] for r in data["choices"])
    r = c.post(ROOT, json=vote(c, label))
    assert r.status_code == 200
    assert r.json() == {
        "id": 81, "status": "ok", "label": label,
        "total": 1, "held_back": int(held_back("futures:41")),
    }
    (row,) = added
    assert row.label == service.RANKING_LABEL[label] and row.label != "kill"
    assert row.label_metadata["discover_answer"] == label
    assert row.label_metadata["drift_gate"]["bound"] is True
    assert row.label_metadata["card_snapshot"]["name"] == "When will the harbor open?"
    assert "score" not in row.label_metadata["card_snapshot"]
    assert "selection_reason" not in row.label_metadata["card_snapshot"]
    assert c.delete(ROOT + "/81").status_code in (404, 405)
    db.delete.assert_not_awaited()
    db.commit.assert_awaited_once()


def test_changed_or_already_judged_cards_never_store_a_vote(client):
    c, m, added, db = client
    body = vote(c, "drop")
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


def test_no_unserved_answer_identity_or_extra_text(client):
    c, _, added, _ = client
    body = vote(c)
    for extra in ({"reviewer": "other"}, {"reason_tags": ["other"]}, {"label": "skip"}, {"label": "kill"}):
        assert c.post(ROOT, json={**body, **extra}).status_code == 422
    assert not added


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
