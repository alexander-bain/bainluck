"""Tests for #16553: learned taste & synergy model wired into Daily writer and Showdown."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from app.routes import guess_showdown
from app.utils import guess_daily, live_taste_model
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


@pytest.fixture(
    params=[
        (None, True), ("", True), ("   ", True), ("1", True), ("unknown", True),
        ("0", False), ("false", False), ("no", False), ("off", False),
        (" 0 ", False), (" FALSE ", False), (" No ", False), (" oFf ", False),
    ]
)
def taste_enabled(monkeypatch, request):
    """Exercise the same settings through the public switch and each ranking path."""
    value, expected = request.param
    if value is None:
        monkeypatch.delenv("LIVE_TASTE_SCORING_ENABLED", raising=False)
    else:
        monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", value)
    assert live_taste_model.is_live_taste_scoring_enabled() is expected
    return expected


def test_daily_stock_follows_taste_switch(taste_enabled):
    obscure = {"kind": "side", "prompt": "Will Hillfirth mention GAAP on its earnings call?"}
    assert guess_daily._daily_taste_bucket(obscure) == (2 if taste_enabled else 0)


def test_explicit_opt_out_preserves_legacy_behavior(monkeypatch):
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "0")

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
    # With scoring disabled, salience still uses the legacy keyword list only.
    assert marquee >= obscure

    # With scoring disabled, legacy scoring is unchanged and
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
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "0")

    # Switching scoring back off restores the shuffled order in Showdown.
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
        _make_four_card(f"m{i}", 200 + i, prompt=prompt, topic=topic)
        for i, (topic, prompt) in enumerate(
            (
                ("Sports", "Who wins the Pinehaven relay?"),
                ("Stars", "Who wins the Lumora prize?"),
                ("Odd stuff", "Who wins the Briarport kite race?"),
                ("Sports", "Who wins the Rivermere sprint?"),
                ("Stars", "Who wins the Silverfern music contest?"),
            ),
            start=1,
        )
    ]
    hard_cards = [
        _make_chance_card(f"h{i}", 300 + i, prompt=prompt, topic=topic, pct=30 + i * 7)
        for i, (topic, prompt) in enumerate(
            (
                ("Odd stuff", "Will Mistvale see snow?"),
                ("Sports", "Will Crestwick reach the finals?"),
                ("Stars", "Will Orivelle release an album?"),
                ("Odd stuff", "Will Doveshore open a pier?"),
                ("Sports", "Will Windford host the race?"),
            ),
            start=1,
        )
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
    assert [len(entry["step_cards"][step]) for step in ("easy", "medium", "hard")] == [
        5,
        5,
        5,
    ]
    # The obscure NHL shutout prop must NOT remain in the Card #1 opener slot.
    assert entry["step_cards"]["easy"][0]["id"] != "e1"
    assert "shutouts" not in entry["step_cards"]["easy"][0]["prompt"].lower()


def test_showdown_prefers_high_taste_unseen_while_honoring_histories(monkeypatch, taste_enabled):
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

    # Topic spacing can include card 90 either way. Only scoring puts it first.
    picked = guess_showdown._select_round_cards(served, histories=([91],))
    picked_ids = {c["id"] for c in picked}
    assert picked[0]["id"] == ("m_unseen" if taste_enabled else "obs1")
    assert "m_unseen" in picked_ids
    assert "m_seen" not in picked_ids


def test_salience_uses_discover_llm_metadata_only_when_switch_enabled(taste_enabled):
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

    high = writer.score_daily_candidate_salience("Neutral market?", outs, market_metadata=high_meta)
    junk = writer.score_daily_candidate_salience("Neutral market?", outs, market_metadata=junk_meta)
    if taste_enabled:
        assert high > junk + 20.0
    else:
        assert high == junk


@pytest.mark.asyncio
async def test_scan_rodeo_open_markets_ranks_by_taste_and_profile_when_enabled(monkeypatch, taste_enabled):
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

    rows = await rodeo_bank.scan_rodeo_open_markets(_FakeDB())
    assert [m.id for m in rows] == ([3, 2, 1] if taste_enabled else [3, 1, 2])


async def _async_val(val):
    return val


def test_single_market_versus_normalizes_market_id_and_rejects_yes_no():
    now = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)
    end_iso = (now + timedelta(days=90)).isoformat()
    stamp = now.isoformat()
    details = {
        701: {
            "id": 701,
            "name": "Which film wins Best Picture?",
            "status": "open",
            "representation": "verified_title",
            "resolution_date": end_iso,
            "outcomes": [
                {"id": 7011, "name": "Dune", "probability": 0.42, "rendered_percent": 42, "last_updated": stamp},
                {"id": 7012, "name": "Oppenheimer", "probability": 0.28, "rendered_percent": 28, "last_updated": stamp},
                {"id": 7013, "name": "Barbie", "probability": 0.15, "rendered_percent": 15, "last_updated": stamp},
            ],
        },
        702: {
            "id": 702,
            "name": "Does Comet launch before September?",
            "status": "open",
            "representation": "verified_title",
            "resolution_date": end_iso,
            "outcomes": [
                {"id": 7021, "name": "Yes", "probability": 0.65, "rendered_percent": 65, "last_updated": stamp},
                {"id": 7022, "name": "No", "probability": 0.35, "rendered_percent": 35, "last_updated": stamp},
            ],
        },
    }

    single_card = {
        "kind": "versus",
        "topic": "Stars",
        "emoji": "🎬",
        "market_id": 701,
        "prompt": "Which is more likely?",
        "short": "Dune vs Oppenheimer",
        "context": "Both films are listed for Best Picture, which closes August 30, 2024.",
        "options": [
            {"outcome_name": "Dune", "label": "Dune wins Best Picture", "short": "Dune", "emoji": "🏜️"},
            {"outcome_name": "Oppenheimer", "label": "Oppenheimer wins Best Picture", "short": "Oppenheimer", "emoji": "💣"},
        ],
    }
    reasons: list[str] = []
    assert writer.validate_written_card(
        single_card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2024-06-02",
        played_fps=set(),
        reasons_out=reasons,
        enforce_pairing_groups=True,
    ), f"unexpected rejection: {reasons}"

    norm = writer._normalize_versus_options_market_id(single_card)
    norm["id"] = "v_single_1"
    built = writer.resolve_card_from_markets(norm, details, now, day_seed="2024-06-02")
    assert built is not None

    yes_no_card = {
        "kind": "versus",
        "topic": "Odd stuff",
        "emoji": "🚀",
        "market_id": 702,
        "prompt": "Which is more likely?",
        "short": "Comet yes vs no",
        "context": "Does Comet launch before September closes August 30, 2024.",
        "options": [
            {"outcome_name": "Yes", "label": "Yes Comet launches", "short": "Yes", "emoji": "✅"},
            {"outcome_name": "No", "label": "No Comet stays put", "short": "No", "emoji": "❌"},
        ],
    }
    yn_reasons: list[str] = []
    assert not writer.validate_written_card(
        yes_no_card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2024-06-02",
        played_fps=set(),
        reasons_out=yn_reasons,
    )
    assert yn_reasons == ["versus_complement_outcomes"]


def test_assemble_day_entry_routes_zero_ours_count_failure_to_easy_step():
    from tests.test_guess_daily_writer_14482 import _market_details_for_sample, _sample_written_cards

    now = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)
    stamp = now.isoformat()
    end_iso = (now + timedelta(days=90)).isoformat()
    details = _market_details_for_sample(now)
    cards = [
        {"id": f"w_s_{idx}", **c} if not c.get("id") else dict(c)
        for idx, c in enumerate(_sample_written_cards())
    ]
    sides = [c for c in cards if c["kind"] == "side"]
    extra_specs = [
        ("Harbor Hawks", "Odd stuff", 0.35),
        ("Summit Owls", "Stars", 0.68),
    ]
    for idx, (club, topic, pct) in enumerate(extra_specs, start=1):
        mid = 910100 + idx
        details[mid] = {
            "id": mid,
            "name": f"{club} reaches semifinals?",
            "status": "open",
            "representation": "verified_title",
            "resolution_date": end_iso,
            "outcomes": [
                {"id": mid * 10 + 1, "name": "Yes", "probability": pct, "rendered_percent": round(pct * 100), "last_updated": stamp},
                {"id": mid * 10 + 2, "name": "No", "probability": 1 - pct, "rendered_percent": round((1 - pct) * 100), "last_updated": stamp},
            ],
        }
        sides.append(
            {
                "id": f"w_e_extra_{idx}",
                "kind": "side",
                "topic": topic,
                "emoji": "🎯",
                "extras": ["🔥", "👀"],
                "prompt": f"{club} reaches the 2024 semifinals",
                "short": f"{club} semifinals",
                "context": "Semifinals settle after the regular schedule.",
                "source": {"market_id": mid, "outcome_name": "Yes"},
            }
        )
    by_step = {
        "easy": sides[:5],
        "medium": [c for c in cards if c["kind"] in ("four", "leader")],
        "hard": [c for c in cards if c["kind"] == "chance"],
    }
    failure_out: dict[str, str] = {}
    assert writer._assemble_day_entry(
        by_step,
        day_pt=date(2024, 6, 2),
        market_details=details,
        reference_time=now,
        failure_out=failure_out,
    ) is None
    assert failure_out["step"] == "easy"
    assert "versus" in failure_out["reason"]


def test_choose_messages_filters_unrelated_pairs_unless_two_household_worlds(monkeypatch):
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1")
    cands = [
        {"id": 801, "q": "Will Apple announce a foldable phone?", "t": "Odd stuff", "o": [["Yes", 40]]},
        {"id": 802, "q": "Will Apple announce new headset hardware?", "t": "Odd stuff", "o": [["Yes", 58]]},
        {"id": 803, "q": "Will Disney open a new park?", "t": "Stars", "o": [["Yes", 62]]},
        {"id": 804, "q": "Will Federal Reserve cut rates?", "t": "Odd stuff", "o": [["Yes", 40]]},
        {"id": 805, "q": "Will Copper Lantern release a vinyl?", "t": "Stars", "o": [["Yes", 62]]},
    ]
    msgs = writer._build_choose_messages(
        target_day=date(2024, 6, 15),
        candidates=cands,
        steps=("easy",),
        enforce_pairing_groups=True,
    )
    payload = json.loads(msgs[1]["content"])
    pair_ids = {tuple(sorted(p["market_ids"])) for p in payload.get("suggested_easy_versus_pairs") or ()}
    assert (801, 802) in pair_ids
    # Two household claims from two topics need no shared story; an obscure one still does.
    assert (803, 804) in pair_ids
    assert (804, 805) not in pair_ids


@pytest.mark.asyncio
@pytest.mark.parametrize("taste_flag", [False, True])
async def test_amended_839a_policy_decoupled_from_taste_flag(monkeypatch, taste_flag):
    from types import SimpleNamespace
    from tests.test_guess_daily_writer_14482 import _market_details_for_sample, _sample_written_cards

    now = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)
    stamp = now.isoformat()
    end_iso = (now + timedelta(days=90)).isoformat()
    details = _market_details_for_sample(now)
    cards = _sample_written_cards()

    details[810001] = {
        "id": 810001,
        "name": "Chicago teams win 1+ championships before July 2026?",
        "status": "open",
        "representation": "verified_title",
        "resolution_date": end_iso,
        "outcomes": [{"id": 8100011, "name": "Yes", "probability": 0.40, "rendered_percent": 40, "last_updated": stamp}],
    }
    details[810002] = {
        "id": 810002,
        "name": "Minnesota teams win 1+ championships before July 2026?",
        "status": "open",
        "representation": "verified_title",
        "resolution_date": end_iso,
        "outcomes": [{"id": 8100021, "name": "Yes", "probability": 0.58, "rendered_percent": 58, "last_updated": stamp}],
    }
    details[810003] = {
        "id": 810003,
        "name": "North Bridge holds a parade?",
        "status": "open",
        "representation": "verified_title",
        "resolution_date": end_iso,
        "outcomes": [{"id": 8100031, "name": "Yes", "probability": 0.25, "rendered_percent": 25, "last_updated": stamp}],
    }
    details[810004] = {
        "id": 810004,
        "name": "Copper Lantern releases a vinyl?",
        "status": "open",
        "representation": "verified_title",
        "resolution_date": end_iso,
        "outcomes": [{"id": 8100041, "name": "Yes", "probability": 0.61, "rendered_percent": 61, "last_updated": stamp}],
    }
    details[810005] = {
        "id": 810005,
        "name": "Which studio wins the 2024 Animation Cup?",
        "status": "open",
        "representation": "verified_title",
        "resolution_date": end_iso,
        "outcomes": [
            {"id": 8100051, "name": "Pixar", "probability": 0.48, "rendered_percent": 48, "last_updated": stamp},
            {"id": 8100052, "name": "DreamWorks", "probability": 0.26, "rendered_percent": 26, "last_updated": stamp},
            {"id": 8100053, "name": "Illumination", "probability": 0.14, "rendered_percent": 14, "last_updated": stamp},
        ],
    }

    g2_pair = {
        "kind": "versus",
        "topic": "Sports",
        "emoji": "🏆",
        "prompt": "Which is more likely?",
        "short": "Chicago vs Minnesota title before July 2026",
        "context": "Both Chicago and Minnesota count any major championship before July 2026.",
        "options": [
            {"market_id": 810001, "outcome_name": "Yes", "label": "Chicago wins 1+ championships", "short": "Chicago 1+", "emoji": "🐻"},
            {"market_id": 810002, "outcome_name": "Yes", "label": "Minnesota wins 1+ championships", "short": "Minnesota 1+", "emoji": "🐺"},
        ],
    }
    unrelated_pair = {
        "kind": "versus",
        "topic": "Odd stuff",
        "emoji": "🧩",
        "prompt": "Which is more likely?",
        "short": "North Bridge vs Copper Lantern",
        "context": "North Bridge closes August 30, 2024. Copper Lantern closes August 30, 2024.",
        "options": [
            {"market_id": 810003, "outcome_name": "Yes", "label": "North Bridge holds a parade", "short": "North Bridge", "emoji": "🌉"},
            {"market_id": 810004, "outcome_name": "Yes", "label": "Copper Lantern releases a vinyl", "short": "Copper Lantern", "emoji": "💿"},
        ],
    }
    single_versus = {
        "kind": "versus",
        "topic": "Stars",
        "emoji": "🎬",
        "market_id": 810005,
        "prompt": "Which is more likely?",
        "short": "Pixar vs DreamWorks for Animation Cup",
        "context": "Pixar, DreamWorks and Illumination all compete for the 2024 Animation Cup.",
        "options": [
            {"outcome_name": "Pixar", "label": "Pixar wins Animation Cup", "short": "Pixar", "emoji": "🎨"},
            {"outcome_name": "DreamWorks", "label": "DreamWorks wins Animation Cup", "short": "DreamWorks", "emoji": "🌙"},
        ],
    }

    easy_cards = [c for c in cards if c["kind"] == "side"] + [g2_pair, unrelated_pair, single_versus]
    medium_cards = [c for c in cards if c["kind"] in ("four", "leader")]
    hard_cards = [c for c in cards if c["kind"] == "chance"]

    def _cand_from_detail(mid: int, det: dict, topic: str) -> dict:
        return {
            "id": mid,
            "q": det["name"],
            "t": topic,
            "end": det.get("resolution_date") or end_iso,
            "o": [[o["name"], o.get("rendered_percent", round(o["probability"] * 100))] for o in det["outcomes"]],
        }

    candidates = [
        _cand_from_detail(
            mid,
            det,
            "Sports" if mid in (810001, 810002) else ("Stars" if mid == 810005 else "Odd stuff"),
        )
        for mid, det in details.items()
    ]
    fixed_plan = {
        "easy": [{"kind": c["kind"], "market_id": c["source"]["market_id"]} for c in easy_cards if c["kind"] == "side"]
        + [
            {"kind": "versus", "market_ids": [810001, 810002]},
            {"kind": "versus", "market_ids": [810003, 810004]},
            {"kind": "versus", "market_id": 810005},
        ],
        "medium": [
            {"kind": c["kind"], "market_id": c["source"]["market_id"]} if "source" in c else {"kind": c["kind"], "market_id": c["market_id"]}
            for c in medium_cards
        ],
        "hard": [{"kind": c["kind"], "market_id": c["source"]["market_id"]} for c in hard_cards],
    }

    def _fake_chat(_task, _client, *, messages, **_kwargs):
        sys_txt = messages[0]["content"]
        if 'Write ONLY "easy"' in sys_txt:
            body = json.dumps({"cards": easy_cards})
        elif 'Write ONLY "medium"' in sys_txt:
            body = json.dumps({"cards": medium_cards})
        else:
            body = json.dumps({"cards": hard_cards})
        resp = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=body), finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=100, total_tokens=200),
            model="gpt-4o-mini",
        )
        return SimpleNamespace(response=resp, model="gpt-4o-mini", cost_usd=0.01)

    monkeypatch.setattr(writer, "complete_chat_detailed", _fake_chat)
    monkeypatch.setattr(writer, "_run_second_look_check", lambda cards_in, **_kw: ({i: (None, "") for i in range(len(cards_in))}, (10, 10, 0.0), None))
    monkeypatch.setattr(writer, "_run_day_subject_overlap_check", lambda *_a, **_kw: ([], (10, 10, 0.0), None))

    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1" if taste_flag else "0")

    # Under amended 839: A (require_owner_pair_approval=False), behavior is identical
    # whether LIVE_TASTE_SCORING_ENABLED is on or off.
    entry, metrics = await writer.write_guess_daily_day(
        target_day=date(2024, 6, 2),
        candidates=candidates,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=object(),
        second_look_client=object(),
        fixed_plan=fixed_plan,
        approved_pairs=frozenset(),
        max_daily_pairs=1,
        enforce_pairing_groups=True,
        require_owner_pair_approval=False,
    )
    assert entry is not None, f"expected staged entry, got metrics={metrics}"
    assert metrics["rejections"].get("pair_not_owner_approved", 0) == 0
    assert metrics["rejections"].get("pair_no_valid_relation", 0) >= 1
    primaries = [c for sk in ("easy", "medium", "hard") for c in entry["step_cards"][sk]]
    assert len(primaries) == 15
    assert sum(1 for c in primaries if c["kind"] == "versus") >= 1
    assert sum(1 for c in primaries if writer._cross_market_pair_ids(c) is not None) <= 1

    # When require_owner_pair_approval=True, an ungraded pair is STILL refused
    # even when LIVE_TASTE_SCORING_ENABLED=1.
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1")
    _entry_strict, metrics_strict = await writer.write_guess_daily_day(
        target_day=date(2024, 6, 2),
        candidates=candidates,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=object(),
        second_look_client=object(),
        fixed_plan=fixed_plan,
        approved_pairs=frozenset(),
        max_daily_pairs=1,
        enforce_pairing_groups=True,
        require_owner_pair_approval=True,
    )
    assert metrics_strict["rejections"].get("pair_not_owner_approved", 0) >= 1


def test_parallel_stop_words_ignore_will_and_does():
    from app.utils.guess_sheet_v3_pairings import validate_sheet_v3_pair_card

    tmpl = {
        "kind": "versus",
        "prompt": "Which is more likely?",
        "short": "Disney vs Fed",
        "context": "",
        "options": [
            {"market_id": 1, "outcome_name": "Yes", "label": "Will Disney open a new park?", "short": "Disney"},
            {"market_id": 2, "outcome_name": "Yes", "label": "Will Federal Reserve cut rates?", "short": "Fed"},
        ],
    }
    details = {
        1: {"id": 1, "name": "Will Disney open a new park?"},
        2: {"id": 2, "name": "Will Federal Reserve cut rates?"},
    }
    group, faults = validate_sheet_v3_pair_card(
        tmpl,
        market_details=details,
        approved_pairs=None,
        enforce_relation_classification=True,
    )
    assert group is None
    assert "pair_no_valid_relation" in faults

    tmpl_does = {
        **tmpl,
        "options": [
            {"market_id": 1, "outcome_name": "Yes", "label": "Does Disney open a park?", "short": "Disney"},
            {"market_id": 2, "outcome_name": "Yes", "label": "Does Fed cut rates?", "short": "Fed"},
        ],
    }
    group_d, faults_d = validate_sheet_v3_pair_card(
        tmpl_does,
        market_details=details,
        approved_pairs=None,
        enforce_relation_classification=True,
    )
    assert group_d is None
    assert "pair_no_valid_relation" in faults_d


@pytest.mark.asyncio
async def test_second_validation_call_after_ground_repair_uses_same_839a_policy(monkeypatch):
    """Regression for #16683: post-repair validate_written_card uses validation_approved_pairs."""
    from types import SimpleNamespace
    from tests.test_guess_daily_writer_14482 import _market_details_for_sample, _sample_written_cards

    now = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)
    stamp = now.isoformat()
    end_a = (now + timedelta(days=90)).isoformat()
    end_b = (now + timedelta(days=180)).isoformat()
    details = _market_details_for_sample(now)
    cards = _sample_written_cards()

    details[820001] = {
        "id": 820001,
        "name": "Chicago teams win 1+ championships before July 2026?",
        "status": "open",
        "representation": "verified_title",
        "resolution_date": end_a,
        "outcomes": [{"id": 8200011, "name": "Yes", "probability": 0.40, "rendered_percent": 40, "last_updated": stamp}],
    }
    details[820002] = {
        "id": 820002,
        "name": "Minnesota teams win 1+ championships before July 2026?",
        "status": "open",
        "representation": "verified_title",
        "resolution_date": end_a,
        "outcomes": [{"id": 8200021, "name": "Yes", "probability": 0.58, "rendered_percent": 58, "last_updated": stamp}],
    }
    details[820003] = {
        "id": 820003,
        "name": "Seattle teams win 1+ championships?",
        "status": "open",
        "representation": "verified_title",
        "resolution_date": end_a,
        "outcomes": [{"id": 8200031, "name": "Yes", "probability": 0.35, "rendered_percent": 35, "last_updated": stamp}],
    }
    details[820004] = {
        "id": 820004,
        "name": "Denver teams win 1+ championships?",
        "status": "open",
        "representation": "verified_title",
        "resolution_date": end_b,
        "outcomes": [{"id": 8200041, "name": "Yes", "probability": 0.55, "rendered_percent": 55, "last_updated": stamp}],
    }

    # Comparable pair whose optional subtitle carries an unsupported year so the
    # first validate_written_card rejects with context_ungrounded_fact, forcing
    # ground_ancillary_copy -> second validate_written_card call.
    repaired_pair = {
        "kind": "versus",
        "topic": "Sports",
        "emoji": "🏆",
        "prompt": "Which is more likely?",
        "short": "Chicago vs Minnesota title before July 2026",
        "context": "Both Chicago and Minnesota count any major championship before July 2026.",
        "sub": "The league began in 1899.",
        "options": [
            {"market_id": 820001, "outcome_name": "Yes", "label": "Chicago wins 1+ championships", "short": "Chicago 1+", "emoji": "🐻"},
            {"market_id": 820002, "outcome_name": "Yes", "label": "Minnesota wins 1+ championships", "short": "Minnesota 1+", "emoji": "🐺"},
        ],
    }
    # Undisclosed conflicting deadlines — MUST stay rejected even after repair.
    conflicting_deadline_pair = {
        "kind": "versus",
        "topic": "Sports",
        "emoji": "⏰",
        "prompt": "Which is more likely?",
        "short": "Seattle vs Denver championships",
        "context": "Both Seattle and Denver count any major championship.",
        "sub": "The trophy weighs 35 pounds.",
        "options": [
            {"market_id": 820003, "outcome_name": "Yes", "label": "Seattle wins 1+ championships", "short": "Seattle 1+", "emoji": "🌲"},
            {"market_id": 820004, "outcome_name": "Yes", "label": "Denver wins 1+ championships", "short": "Denver 1+", "emoji": "⛰️"},
        ],
    }

    clean_side = [c for c in cards if c["kind"] == "side"]
    details[820005] = {
        "id": 820005,
        "name": "Which studio wins the 2024 Animation Cup?",
        "status": "open",
        "representation": "verified_title",
        "resolution_date": end_a,
        "outcomes": [
            {"id": 8200051, "name": "Pixar", "probability": 0.48, "rendered_percent": 48, "last_updated": stamp},
            {"id": 8200052, "name": "DreamWorks", "probability": 0.26, "rendered_percent": 26, "last_updated": stamp},
            {"id": 8200053, "name": "Illumination", "probability": 0.14, "rendered_percent": 14, "last_updated": stamp},
        ],
    }
    single_versus = {
        "kind": "versus",
        "topic": "Stars",
        "emoji": "🎬",
        "market_id": 820005,
        "prompt": "Which is more likely?",
        "short": "Pixar vs DreamWorks for Animation Cup",
        "context": "Pixar, DreamWorks and Illumination all compete for the 2024 Animation Cup.",
        "options": [
            {"outcome_name": "Pixar", "label": "Pixar wins Animation Cup", "short": "Pixar", "emoji": "🎨"},
            {"outcome_name": "DreamWorks", "label": "DreamWorks wins Animation Cup", "short": "DreamWorks", "emoji": "🌙"},
        ],
    }

    easy_cards = clean_side + [repaired_pair, conflicting_deadline_pair, single_versus]
    medium_cards = [c for c in cards if c["kind"] in ("four", "leader")]
    hard_cards = [c for c in cards if c["kind"] == "chance"]

    def _cand(mid: int, det: dict, topic: str) -> dict:
        return {
            "id": mid,
            "q": det["name"],
            "t": topic,
            "end": det.get("resolution_date") or end_a,
            "o": [[o["name"], o.get("rendered_percent", round(o["probability"] * 100))] for o in det["outcomes"]],
        }

    candidates = [
        _cand(mid, det, "Sports" if mid in (820001, 820002, 820003, 820004) else ("Stars" if mid == 820005 else "Odd stuff"))
        for mid, det in details.items()
    ]
    fixed_plan = {
        "easy": [{"kind": c["kind"], "market_id": c["source"]["market_id"]} for c in clean_side]
        + [
            {"kind": "versus", "market_ids": [820001, 820002]},
            {"kind": "versus", "market_ids": [820003, 820004]},
            {"kind": "versus", "market_id": 820005},
        ],
        "medium": [
            {"kind": c["kind"], "market_id": c["source"]["market_id"]} if "source" in c else {"kind": c["kind"], "market_id": c["market_id"]}
            for c in medium_cards
        ],
        "hard": [{"kind": c["kind"], "market_id": c["source"]["market_id"]} for c in hard_cards],
    }

    def _fake_chat(_task, _client, *, messages, **_kwargs):
        sys_txt = messages[0]["content"]
        if 'Write ONLY "easy"' in sys_txt:
            body = json.dumps({"cards": easy_cards})
        elif 'Write ONLY "medium"' in sys_txt:
            body = json.dumps({"cards": medium_cards})
        else:
            body = json.dumps({"cards": hard_cards})
        resp = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=body), finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=100, total_tokens=200),
            model="gpt-4o-mini",
        )
        return SimpleNamespace(response=resp, model="gpt-4o-mini", cost_usd=0.01)

    calls_seen: list[tuple[bool, object, bool]] = []
    real_validate = writer.validate_written_card

    def _spy_validate(tmpl, **kwargs):
        mids = writer._cross_market_pair_ids(tmpl)
        if mids == (820001, 820002):
            ok = real_validate(tmpl, **kwargs)
            calls_seen.append((ok, kwargs.get("approved_pairs"), bool(kwargs.get("enforce_pairing_groups"))))
            return ok
        return real_validate(tmpl, **kwargs)

    monkeypatch.setattr(writer, "validate_written_card", _spy_validate)
    monkeypatch.setattr(writer, "complete_chat_detailed", _fake_chat)
    monkeypatch.setattr(writer, "_run_second_look_check", lambda cards_in, **_kw: ({i: (None, "") for i in range(len(cards_in))}, (10, 10, 0.0), None))
    monkeypatch.setattr(writer, "_run_day_subject_overlap_check", lambda *_a, **_kw: ([], (10, 10, 0.0), None))

    entry, metrics = await writer.write_guess_daily_day(
        target_day=date(2024, 6, 2),
        candidates=candidates,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=object(),
        second_look_client=object(),
        fixed_plan=fixed_plan,
        approved_pairs=frozenset(),
        max_daily_pairs=1,
        enforce_pairing_groups=True,
        require_owner_pair_approval=False,
    )
    assert entry is not None, f"expected staged entry, got metrics={metrics}"
    # First call rejected on context_ungrounded_fact, second (post-repair) call PASSED
    # using validation_approved_pairs=None (NOT the empty approved_pairs ranking set!).
    assert calls_seen == [(False, None, True), (True, None, True)]
    assert metrics["rejections"].get("pair_not_owner_approved", 0) == 0
    assert metrics["rejections"].get("pair_deadline_difference_hidden", 0) >= 1
    accepted_pairs = [
        writer._cross_market_pair_ids(c)
        for sk in ("easy", "medium", "hard")
        for c in entry["step_cards"][sk]
        if writer._cross_market_pair_ids(c) is not None
    ]
    assert accepted_pairs == [(820001, 820002)]
