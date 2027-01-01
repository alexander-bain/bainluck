"""The Quick eval queue on /admin: only live markets, and buttons the server accepts."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.models import FuturesMarket
from app.routes import admin_cockpit, admin_label_pass


def _now():
    return datetime.now(timezone.utc)


def _proposal(pid, **changes):
    row = dict(
        id=pid,
        item_type="futures",
        item_id=str(1000 + pid),
        item_name=f"Old name {pid}",
        category="curling",
        archetype=None,
        surface="discover",
        decision="llm_proposed_promote",
        created_at=_now() - timedelta(days=1),
        features={"generation": "g1"},
    )
    return SimpleNamespace(**{**row, **changes})


def _market(pid, **changes):
    row = dict(
        id=1000 + pid,
        name=f"Curling cup {pid}",
        status="open",
        source="kalshi",
        resolution_date=_now() + timedelta(days=9),
    )
    return FuturesMarket(**{**row, **changes})


def _outcomes(pid, lead=0.7):
    return [
        SimpleNamespace(
            id=pid * 10 + i, market_id=1000 + pid, name=name, current_probability=p
        )
        for i, (name, p) in enumerate((("North", lead), ("South", 1 - lead)))
    ]


@pytest.fixture
def queue(monkeypatch):
    """The real filter and the real card builder over rows given by the test."""

    async def run(proposals, markets, verdicted=()):
        found = MagicMock()
        found.scalars.return_value.all.return_value = proposals
        found.all.return_value = list(verdicted)
        found.scalar.return_value = 0
        db = MagicMock(execute=AsyncMock(return_value=found), rollback=AsyncMock())

        async def load_markets(_db, _targets):
            return {m.id: m for m in markets}

        async def load_outcomes(_db, ids):
            return {i: _outcomes(i - 1000) for i in ids}

        monkeypatch.setattr(admin_label_pass, "_load_markets", load_markets)
        monkeypatch.setattr(admin_label_pass, "_load_outcomes", load_outcomes)
        redis = MagicMock()
        redis.get.return_value = None
        with patch("app.tasks.redis_state.get_redis_client", return_value=redis):
            return await admin_cockpit._eval_queue(db)

    return run


@pytest.mark.parametrize(
    "why, proposal, market, shown",
    [
        ("live", {}, {}, True),
        ("ends in an hour", {}, {"resolution_date": timedelta(hours=1)}, True),
        ("no end date", {}, {"resolution_date": None}, True),
        ("ended a minute ago", {}, {"resolution_date": timedelta(minutes=-1)}, False),
        ("ended last month", {}, {"resolution_date": timedelta(days=-30)}, False),
        ("closed early", {}, {"status": "closed"}, False),
        ("resolved", {}, {"status": "resolved"}, False),
        ("market gone", {}, None, False),
        (
            "suggested 13 days ago",
            {"created_at": timedelta(days=-13, hours=-1)},
            {},
            False,
        ),
    ],
)
async def test_only_a_market_that_can_still_be_boosted_is_offered(
    queue, why, proposal, market, shown
):
    def at(changes):
        return {
            k: _now() + v if isinstance(v, timedelta) else v for k, v in changes.items()
        }

    markets = [] if market is None else [_market(1, **at(market))]
    out = await queue([_proposal(1, **at(proposal))], markets)
    assert [row["id"] for row in out["pending_eval_sample"]] == (
        [1] if shown else []
    ), why
    assert out["pending_eval_count"] == int(shown), why


async def test_ended_markets_do_not_use_up_the_eight_places(queue):
    """Filtering after the cut would leave an empty card over a full queue."""
    ended = [
        _market(n, resolution_date=_now() - timedelta(days=3)) for n in range(1, 11)
    ]
    live = [_market(n) for n in range(11, 24)]
    out = await queue([_proposal(n) for n in range(1, 24)], ended + live)
    assert [row["id"] for row in out["pending_eval_sample"]] == list(range(11, 19))
    assert out["pending_eval_count"] == 13


async def test_one_market_that_cannot_be_drawn_does_not_empty_the_queue(queue):
    broken = _proposal(1, features=["not", "an", "object"])
    out = await queue([broken, _proposal(2)], [_market(1), _market(2)])
    assert [row["id"] for row in out["pending_eval_sample"]] == [2]


async def test_the_row_shows_the_market_as_it_is_now(queue):
    market = _market(1)
    out = await queue([_proposal(1)], [market])
    (row,) = out["pending_eval_sample"]
    assert row["item_name"] == "Curling cup 1"
    assert row["ends_at"] == market.resolution_date.isoformat()


async def test_the_tokens_it_sends_are_the_ones_the_verdict_route_accepts(queue):
    """Every Accept, Reject and Skip on this card was refused, and the page hid it: the
    card posted no fingerprint, and the route turns that down."""
    proposal, market = _proposal(1), _market(1)
    (row,) = (await queue([proposal], [market]))["pending_eval_sample"]

    def verdict(features, lead=0.7):
        live = admin_label_pass._live_features(proposal, market, _outcomes(1, lead))
        return admin_label_pass._drift_outcome(features, live)

    sent = json.loads(json.dumps(row["features"]))  # through the browser and back
    assert verdict(sent)["status"] == "bound"
    assert verdict({})["reason"] == "card_fingerprint_missing"
    assert verdict(sent, lead=0.4)["reason"] == "card_drifted"
    assert sent["generation"] == admin_label_pass._effective_generation(proposal)


async def test_a_saved_page_still_gets_a_live_queue(client, monkeypatch):
    """The page is saved for 5 minutes. Served from that copy, a market just answered came
    straight back and the off switch went back to "on"."""
    monkeypatch.setenv("ADMIN_TOKEN", "right-token")
    redis = MagicMock()
    redis.get.return_value = json.dumps(
        {
            "generated_at": _now().isoformat(),
            "health": [],
            "eval_queue": {"pending_eval_count": 9},
        }
    )
    live = {"pending_eval_count": 8}
    with patch("app.tasks.redis_state.get_redis_client", return_value=redis):
        monkeypatch.setattr(admin_cockpit, "_eval_queue", AsyncMock(return_value=live))
        headers = {"Authorization": "Bearer right-token"}
        body = (await client.get("/api/admin/cockpit", headers=headers)).json()
        assert body["cached"] is True and body["eval_queue"] == live

        monkeypatch.setattr(
            admin_cockpit, "_eval_queue", AsyncMock(side_effect=RuntimeError("x"))
        )
        body = (await client.get("/api/admin/cockpit", headers=headers)).json()
        assert body["eval_queue"] == {"pending_eval_count": 9}
