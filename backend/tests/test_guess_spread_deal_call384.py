"""Guard tests for Call 384: card cluster key and spread_deal across Rodeo & Showdown."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.routes.guess_showdown import _select_round_cards
from app.utils.guess_rodeo_bank import load_served_rodeo_cards
from app.utils.guess_rodeo_rules import resolve_card_cluster, spread_deal


def test_spread_deal_matches_shared_cases_call384() -> None:
    cases_path = Path(__file__).resolve().parents[2] / "shared" / "guess" / "deal_cases_call384.json"
    payload = json.loads(cases_path.read_text(encoding="utf-8"))
    cases = payload["cases"]
    assert len(cases) >= 12

    for case in cases:
        out = spread_deal(case["first"], case["rest"])
        assert [c["id"] for c in out] == case["expected_ids"], case["name"]

        # Tuple form `(id, cluster, topic)` must yield the exact same order.
        t_first = [(c["id"], c["cluster"], c["topic"]) for c in case["first"]]
        t_rest = [(c["id"], c["cluster"], c["topic"]) for c in case["rest"]]
        t_out = spread_deal(t_first, t_rest)
        assert [t[0] for t in t_out] == case["expected_ids"], f"{case['name']} (tuple)"


def test_resolve_card_cluster_priority() -> None:
    # 1. card.event_id wins over everything
    assert (
        resolve_card_cluster(
            SimpleNamespace(id=1, event_id=401, market_id=10),
            SimpleNamespace(id=10, event_id=999, group_id="poly:1"),
        )
        == "event:401"
    )
    # 2. market.event_id wins over market.group_id and market.id
    assert (
        resolve_card_cluster(
            SimpleNamespace(id=2, event_id=None, market_id=20),
            SimpleNamespace(id=20, event_id=502, group_id="poly:2"),
        )
        == "event:502"
    )
    # 3. market.group_id wins over market.id
    assert (
        resolve_card_cluster(
            SimpleNamespace(id=3, event_id=None, market_id=30),
            SimpleNamespace(id=30, event_id=None, group_id="polymarket:88"),
        )
        == "group:polymarket:88"
    )
    # 4. market.id fallback
    assert (
        resolve_card_cluster(
            SimpleNamespace(id=4, event_id=None, market_id=40),
            SimpleNamespace(id=40, event_id=None, group_id=None),
        )
        == "market:40"
    )


@pytest.mark.asyncio
async def test_served_rodeo_cards_carry_cluster_call384(monkeypatch) -> None:
    import app.utils.guess_rodeo_bank as bank_mod

    now = datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc)
    cards = [
        SimpleNamespace(
            id=101,
            market_id=1001,
            outcome_id=2001,
            event_id=None,
            topic="Sports",
            prompt="Harbor Owls win the 2025 title.",
            sub="Playoffs begin next month.",
            tags={},
            version=1,
            source_type="curated",
            is_active=True,
            is_archived=False,
        ),
        SimpleNamespace(
            id=102,
            market_id=1002,
            outcome_id=2002,
            event_id=None,
            topic="Screen and music",
            prompt="Silver Comet wins best picture.",
            sub="Ceremony airs next spring.",
            tags={},
            version=1,
            source_type="curated",
            is_active=True,
            is_archived=False,
        ),
        SimpleNamespace(
            id=103,
            market_id=1003,
            outcome_id=2003,
            event_id=None,
            topic="Space and tech",
            prompt="Orbital Probe reaches Mars orbit.",
            sub="Launch window opens in July.",
            tags={},
            version=1,
            source_type="curated",
            is_active=True,
            is_archived=False,
        ),
    ]
    markets = [
        SimpleNamespace(
            id=1001,
            event_id=7001,
            group_id="polymarket:1",
            status="open",
            is_archived=False,
            end_date=now + timedelta(days=30),
            resolution_date=None,
            title="Harbor Owls",
            name="Harbor Owls",
            question="Will Harbor Owls win?",
            sport=None,
            sport_id=None,
            llm_sport_category=None,
            market_metadata=None,
            source="kalshi",
            volume=1000.0,
        ),
        SimpleNamespace(
            id=1002,
            event_id=None,
            group_id="polymarket:2",
            status="open",
            is_archived=False,
            end_date=now + timedelta(days=30),
            resolution_date=None,
            title="Silver Comet",
            name="Silver Comet",
            question="Will Silver Comet win?",
            sport=None,
            sport_id=None,
            llm_sport_category=None,
            market_metadata=None,
            source="polymarket",
            volume=1000.0,
        ),
        SimpleNamespace(
            id=1003,
            event_id=None,
            group_id=None,
            status="open",
            is_archived=False,
            end_date=now + timedelta(days=30),
            resolution_date=None,
            title="Orbital Probe",
            name="Orbital Probe",
            question="Will Orbital Probe succeed?",
            sport=None,
            sport_id=None,
            llm_sport_category=None,
            market_metadata=None,
            source="kalshi",
            volume=1000.0,
        ),
    ]
    outcomes = [
        SimpleNamespace(id=2001, market_id=1001, name="Yes", current_probability=0.42),
        SimpleNamespace(id=2002, market_id=1002, name="Yes", current_probability=0.35),
        SimpleNamespace(id=2003, market_id=1003, name="Yes", current_probability=0.58),
    ]

    class _FakeDB:
        def __init__(self):
            self.step = 0

        async def execute(self, *_a, **_kw):
            self.step += 1
            if self.step == 1:
                pairs = list(zip(cards, markets))
                return SimpleNamespace(all=lambda: pairs, scalars=lambda: SimpleNamespace(all=lambda: []))
            if self.step == 2:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: outcomes), all=lambda: outcomes)
            if self.step == 3:
                ev = SimpleNamespace(id=7001, commence_time=now + timedelta(days=30), status="scheduled", sport=None)
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [ev]), all=lambda: [ev])
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [], first=lambda: None), scalar_one_or_none=lambda: None, all=lambda: [])

    async def _empty_set(*_a, **_kw):
        return set()

    async def _empty_withheld(*_a, **_kw):
        return {1001: set(), 1002: set(), 1003: set()}

    monkeypatch.setattr(bank_mod, "set_committed_value", lambda obj, key, val: setattr(obj, key, val))
    monkeypatch.setattr(bank_mod, "_blocked_daily_market_ids_today_and_ahead", _empty_set)
    monkeypatch.setattr(bank_mod, "withheld_price_outcome_ids_for_markets", _empty_withheld)
    monkeypatch.setattr(bank_mod, "_load_thumbs_down_retired_card_ids", _empty_set)
    monkeypatch.setattr(bank_mod, "_market_route_outcome_percents", lambda m, *_a, **_kw: {
        1001: {2001: 42},
        1002: {2002: 35},
        1003: {2003: 58},
    }[int(m.id)])

    payload = await load_served_rodeo_cards(_FakeDB(), limit=20, include_all=True, now_utc=now)
    clusters = {c["card_id"]: c["cluster"] for c in payload["cards"]}
    assert clusters == {
        101: "event:7001",
        102: "group:polymarket:2",
        103: "market:1003",
    }


def test_select_round_cards_uses_spread_deal_and_emits_cluster() -> None:
    topics = ["Sports", "Screen and music", "Space and tech", "World and money"]
    # 16 cards with distinct clusters/topics, plus 4 cards sharing cluster "clu-dup"
    bank = [
        {
            "id": f"srv-{i}",
            "card_id": i,
            "market_id": 1000 + i,
            "topic": topics[i % 4],
            "cluster": f"clu-{i if i <= 16 else 'dup'}",
            "prompt": f"Made up prompt {i}.",
            "sub": "Made up context.",
            "answer": 20 + i,
        }
        for i in range(1, 21)
    ]
    # Exclude 16 cards so only 4 are fresh (ids 1..4) and 16 are fallback.
    dealt = _select_round_cards(bank, exclude_card_ids=set(range(5, 21)))
    assert len(dealt) == 10
    assert all(isinstance(c.get("cluster"), str) and c["cluster"] for c in dealt)
    assert {1, 2, 3, 4} <= {c["card_id"] for c in dealt}
    assert len({c["cluster"] for c in dealt}) == 10
    assert max(Counter(c["topic"] for c in dealt).values()) <= 3
