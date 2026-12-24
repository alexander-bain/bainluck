"""Tests for #16553: learned taste & synergy model wired into Daily writer and Showdown."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from app.routes import guess_showdown
from app.utils import guess_daily_writer as writer


def _future_iso(days: int = 30) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).date().isoformat()


def _make_side_card(
    cid: str,
    market_id: int,
    *,
    prompt: str,
    topic: str,
    pct: int,
    outcome_name: str = "Yes",
    context: str = "",
) -> dict:
    return {
        "id": cid,
        "kind": "side",
        "topic": topic,
        "prompt": prompt,
        "context": context or f"Market closes {_future_iso()}.",
        "roastHigh": "Bold read on the crowd.",
        "roastLow": "Played it safe against the crowd.",
        "market_id": market_id,
        "outcome_name": outcome_name,
        "yes_side": True,
        "expected_pct": pct,
    }


def _make_four_card(cid: str, market_id: int, *, prompt: str, topic: str) -> dict:
    return {
        "id": cid,
        "kind": "four",
        "topic": topic,
        "prompt": prompt,
        "context": f"Market closes {_future_iso()}.",
        "roastHigh": "Bold read on the crowd.",
        "roastLow": "Played it safe against the crowd.",
        "market_id": market_id,
        "options": [
            {"label": "Alpha", "outcome_name": "Alpha", "pct": 38},
            {"label": "Beta", "outcome_name": "Beta", "pct": 24},
            {"label": "Gamma", "outcome_name": "Gamma", "pct": 18},
            {"label": "Delta", "outcome_name": "Delta", "pct": 12},
        ],
    }


def _make_chance_card(cid: str, market_id: int, *, prompt: str, topic: str, pct: int) -> dict:
    return {
        "id": cid,
        "kind": "chance",
        "topic": topic,
        "prompt": prompt,
        "context": f"Market closes {_future_iso()}.",
        "roastHigh": "Bold read on the crowd.",
        "roastLow": "Played it safe against the crowd.",
        "market_id": market_id,
        "outcome_name": "Yes",
        "expected_pct": pct,
    }


def test_default_off_switch_preserves_legacy_behavior(monkeypatch):
    monkeypatch.delenv("LIVE_TASTE_SCORING_ENABLED", raising=False)

    marquee = writer.score_daily_candidate_salience(
        "Will OpenAI launch ChatGPT 6 in 2027?",
        [{"outcome_name": "Yes", "pct": 50}],
        topic="Odd stuff",
    )
    obscure = writer.score_daily_candidate_salience(
        "Will Eli Lilly say 'ESMO' during earnings call?",
        [{"outcome_name": "Yes", "pct": 50}],
        topic="Odd stuff",
    )
    # Without the switch, salience still uses the legacy keyword list only.
    assert marquee >= obscure

    # Without the switch, legacy scoring is unchanged (no taste lift) and
    # _build_choose_messages omits suggested_easy_versus_pairs.
    cands = [
        {
            "id": 101,
            "q": "Will Apple mention Google during its next keynote?",
            "t": "Odd stuff",
            "o": [["Yes", 40]],
        },
        {
            "id": 102,
            "q": "Will Google mention Apple during its next keynote?",
            "t": "Odd stuff",
            "o": [["Yes", 58]],
        },
    ]
    off_pairs = writer.suggest_daily_relational_versus_pairs(cands)
    assert len(off_pairs) == 1 and off_pairs[0]["bridge_kind"] == "same_entity"
    off_score = off_pairs[0]["score"]

    msgs = writer._build_choose_messages(
        target_day=date(2024, 6, 15),
        candidates=cands,
        steps=("easy",),
    )
    payload = json.loads(msgs[1]["content"])
    assert "suggested_easy_versus_pairs" not in payload

    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1")
    on_pairs = writer.suggest_daily_relational_versus_pairs(cands)
    assert on_pairs[0]["score"] != off_score
    monkeypatch.delenv("LIVE_TASTE_SCORING_ENABLED", raising=False)

    # Without the switch, Showdown keeps pure RNG-shuffled fresh ordering (no taste lift).
    monkeypatch.setattr(guess_showdown._SYSTEM_RNG, "shuffle", lambda xs: None)
    served = [
        {"id": f"r{i}", "card_id": i, "prompt": f"Will Eli Lilly say 'ESMO' slot {i}?", "sub": "earnings call", "topic": "Odd stuff", "cluster": f"c{i}", "answer": 50}
        for i in range(1, 15)
    ]
    served.append(
        {
            "id": "r99",
            "card_id": 99,
            "prompt": "Will Taylor Swift headline the Super Bowl?",
            "sub": "Entertainment",
            "topic": "Odd stuff",
            "cluster": "c99",
            "answer": 50,
        }
    )
    picked = guess_showdown._select_round_cards(served, histories=())
    assert "r99" not in {c["id"] for c in picked}

    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1")
    picked_on = guess_showdown._select_round_cards(served, histories=())
    assert "r99" in {c["id"] for c in picked_on}


def test_salience_prefers_marquee_over_obscure_jargon_without_banning_mentions(monkeypatch):
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1")

    marquee = writer.score_daily_candidate_salience(
        "Will OpenAI launch a new ChatGPT model before the Super Bowl?",
        [{"outcome_name": "Yes", "pct": 50}],
        topic="Odd stuff",
    )
    familiar_mention = writer.score_daily_candidate_salience(
        "Will Netflix mention Taylor Swift during its earnings call?",
        [{"outcome_name": "Yes", "pct": 50}],
        topic="Stars",
    )
    obscure_jargon = writer.score_daily_candidate_salience(
        "Will Eli Lilly say 'ESMO' during its earnings call?",
        [{"outcome_name": "Yes", "pct": 50}],
        topic="Odd stuff",
    )
    assert marquee > obscure_jargon + 5.0
    assert familiar_mention > obscure_jargon


def test_reciprocal_cross_mention_pairs_surface_and_embed_in_choose(monkeypatch):
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1")

    cands = [
        {
            "id": 201,
            "q": "Will Apple mention Google during its next keynote?",
            "t": "Odd stuff",
            "o": [["Yes", 40]],
        },
        {
            "id": 202,
            "q": "Will Google mention Apple during its next keynote?",
            "t": "Odd stuff",
            "o": [["Yes", 58]],
        },
    ]
    pairs = writer.suggest_daily_relational_versus_pairs(cands)
    assert len(pairs) == 1
    assert pairs[0]["pair_key"] == (201, 202)
    assert pairs[0]["spread_pts"] == 18

    msgs = writer._build_choose_messages(
        target_day=date(2024, 6, 15),
        candidates=cands,
        steps=("easy",),
    )
    payload = json.loads(msgs[1]["content"])
    assert "suggested_easy_versus_pairs" in payload
    assert payload["suggested_easy_versus_pairs"][0]["market_ids"] == [201, 202]


def test_assemble_day_entry_promotes_marquee_easy_opener(monkeypatch):
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1")

    ref_time = datetime(2024, 6, 14, 18, 0, tzinfo=timezone.utc)
    day_pt = date(2024, 6, 15)

    # First Easy card is an obscure hockey single-player stat prop; last is a marquee card.
    easy_cards = [
        _make_side_card("e1", 101, prompt="NHL player records 2+ shutouts in January?", topic="Sports", pct=35),
        _make_side_card("e2", 102, prompt="Will Disney release a Star Wars trailer?", topic="Stars", pct=62),
        _make_side_card("e3", 103, prompt="Will the Federal Reserve cut rates?", topic="Odd stuff", pct=42),
        _make_side_card("e4", 104, prompt="Will Lakers win on Christmas Day?", topic="Sports", pct=58),
        _make_side_card("e5", 105, prompt="Will Taylor Swift win Album of the Year at the Grammys?", topic="Stars", pct=64),
    ]
    medium_cards = [
        _make_four_card(f"m{i}", 200 + i, prompt=f"Who wins Major Event {i}?", topic=t)
        for i, t in enumerate(("Sports", "Stars", "Odd stuff", "Sports", "Stars"), start=1)
    ]
    hard_cards = [
        _make_chance_card(f"h{i}", 300 + i, prompt=f"Will Major Story {i} happen?", topic=t, pct=30 + i * 7)
        for i, t in enumerate(("Odd stuff", "Sports", "Stars", "Odd stuff", "Sports"), start=1)
    ]

    market_details: dict[int, dict] = {}
    for c in easy_cards + medium_cards + hard_cards:
        mid = c["market_id"]
        if c["kind"] == "four":
            outs = [{"outcome_name": o["outcome_name"], "pct": o["pct"]} for o in c["options"]]
        else:
            outs = [{"outcome_name": "Yes", "pct": c["expected_pct"]}, {"outcome_name": "No", "pct": 100 - c["expected_pct"]}]
        market_details[mid] = {
            "id": mid,
            "name": c["prompt"],
            "description": c["prompt"],
            "outcomes": outs,
            "resolution_date": (ref_time + timedelta(days=30)).isoformat(),
            "volume_24h": 50000.0,
        }

    # Stub build_daily_pack to enforce Easy <50 and >50 side balance.
    def _stub_build_pack(_day, entry, _details, _ref):
        easy_pcts = [int(c["expected_pct"]) for c in entry["step_cards"]["easy"]]
        if not (any(p < 50 for p in easy_pcts) and any(p > 50 for p in easy_pcts)):
            raise ValueError("Easy step must have both <50 and >50 sides")
        return entry

    monkeypatch.setattr(writer, "build_daily_pack", _stub_build_pack)

    entry = writer._assemble_day_entry(
        {"easy": easy_cards, "medium": medium_cards, "hard": hard_cards},
        day_pt=day_pt,
        market_details=market_details,
        reference_time=ref_time,
    )
    assert entry is not None
    # The obscure NHL shutout prop must NOT remain in the Card #1 opener slot.
    assert entry["step_cards"]["easy"][0]["id"] != "e1"
    assert "shutouts" not in entry["step_cards"]["easy"][0]["prompt"].lower()


def test_showdown_prefers_high_taste_unseen_while_honoring_histories(monkeypatch):
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1")
    monkeypatch.setattr(guess_showdown._SYSTEM_RNG, "shuffle", lambda xs: None)

    obscure_cards = [
        {
            "id": f"obs{i}",
            "card_id": i,
            "prompt": f"Will Eli Lilly say 'ESMO' slot {i}?",
            "sub": "earnings call",
            "topic": "Odd stuff",
            "cluster": f"obs_c{i}",
            "answer": 50,
        }
        for i in range(1, 13)
    ]
    marquee_unseen = {
        "id": "m_unseen",
        "card_id": 90,
        "prompt": "Will Taylor Swift headline the Super Bowl?",
        "sub": "Entertainment",
        "topic": "Stars",
        "cluster": "stars_ts",
        "answer": 55,
    }
    marquee_seen = {
        "id": "m_seen",
        "card_id": 91,
        "prompt": "Will OpenAI launch ChatGPT 6 in 2027?",
        "sub": "Tech",
        "topic": "Odd stuff",
        "cluster": "ai_openai",
        "answer": 45,
    }
    served = obscure_cards + [marquee_unseen, marquee_seen]

    # Mark card 91 (m_seen) as already seen; card 90 (m_unseen) must be dealt, card 91 must not.
    picked = guess_showdown._select_round_cards(served, histories=([91],))
    picked_ids = {c["id"] for c in picked}
    assert "m_unseen" in picked_ids
    assert "m_seen" not in picked_ids


def test_salience_uses_discover_llm_metadata_only_when_switch_enabled(monkeypatch):
    high_meta = {
        "discover_llm": {
            "schema_version": 1,
            "salience_score": 5,
            "audience_scope": "broad",
            "junk_flags": [],
        }
    }
    junk_meta = {
        "discover_llm": {
            "schema_version": 1,
            "salience_score": 1,
            "audience_scope": "niche",
            "junk_flags": ["obscure_jargon"],
        }
    }
    outs = [{"outcome_name": "Yes", "pct": 50}]

    monkeypatch.delenv("LIVE_TASTE_SCORING_ENABLED", raising=False)
    s_high_off = writer.score_daily_candidate_salience("Neutral market?", outs, market_metadata=high_meta)
    s_junk_off = writer.score_daily_candidate_salience("Neutral market?", outs, market_metadata=junk_meta)
    assert s_high_off == s_junk_off

    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1")
    s_high_on = writer.score_daily_candidate_salience("Neutral market?", outs, market_metadata=high_meta)
    s_junk_on = writer.score_daily_candidate_salience("Neutral market?", outs, market_metadata=junk_meta)
    assert s_high_on > s_junk_on + 20.0


@pytest.mark.asyncio
async def test_scan_rodeo_open_markets_ranks_by_taste_and_profile_when_enabled(monkeypatch):
    from types import SimpleNamespace
    from app.utils import guess_rodeo_bank as rodeo_bank

    jargon_m = SimpleNamespace(
        id=1,
        name="Will Eli Lilly say 'ESMO' during earnings call?",
        llm_sport_category="business",
        category="business",
        volume_24h=90000.0,
        sport=None,
        source="kalshi",
        external_id="KX-1",
        market_metadata={"discover_llm": {"schema_version": 1, "salience_score": 1, "audience_scope": "niche", "junk_flags": ["jargon"]}},
    )
    marquee_m = SimpleNamespace(
        id=2,
        name="Will Taylor Swift headline the Super Bowl?",
        llm_sport_category="entertainment",
        category="entertainment",
        volume_24h=50000.0,
        sport=None,
        source="kalshi",
        external_id="KX-2",
        market_metadata={"discover_llm": {"schema_version": 1, "salience_score": 5, "audience_scope": "broad", "junk_flags": []}},
    )
    fun_m = SimpleNamespace(
        id=3,
        name="Will it snow on Christmas in New York?",
        llm_sport_category="weather",
        category="weather",
        volume_24h=10000.0,
        sport=None,
        source="kalshi",
        external_id="KX-3",
        market_metadata=None,
    )

    class _FakeScalars:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return list(self._rows)

    class _FakeDB:
        def __init__(self):
            self.calls = 0

        async def scalars(self, _stmt):
            self.calls += 1
            return _FakeScalars([jargon_m, marquee_m, fun_m] if self.calls == 1 else [])

    monkeypatch.setattr("app.utils.fun_flag.load_fun_flagged_market_ids", lambda _db: _async_val({3}))

    monkeypatch.delenv("LIVE_TASTE_SCORING_ENABLED", raising=False)
    off_rows = await rodeo_bank.scan_rodeo_open_markets(_FakeDB())
    assert [m.id for m in off_rows] == [3, 1, 2]

    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1")
    on_rows = await rodeo_bank.scan_rodeo_open_markets(_FakeDB())
    assert [m.id for m in on_rows] == [3, 2, 1]


async def _async_val(val):
    return val
