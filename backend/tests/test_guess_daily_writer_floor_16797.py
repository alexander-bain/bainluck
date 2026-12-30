"""Synthetic writer pools for same-step spare coverage (#16797)."""

from collections import Counter
from datetime import UTC, datetime

import pytest

from app.utils import guess_daily as daily
from app.utils import guess_daily_writer as writer
from app.utils import live_taste_model

NOW = datetime(2000, 1, 1, tzinfo=UTC)
TOPICS = writer.ALLOWED_TOPICS


def _card(slot: int, topic: int, kind: str, *, pair: bool = False) -> dict:
    card = {"id": f"{slot:02}", "topic": TOPICS[topic], "kind": kind}
    if kind == "leader":
        card["prompt"] = daily.LEADER_PROMPT_ACCEPTED_PHRASES[0]
    if pair:
        card["options"] = [{"market_id": slot}, {"market_id": slot + 100}]
    else:
        card["source"] = {"market_id": slot}
    return card


def _mains() -> dict:
    return {
        step: [
            _card(offset + index, topic, kind)
            for index, (topic, kind) in enumerate(
                zip(topics, writer.STEP_DESIRED_KINDS[step])
            )
        ]
        for step, offset, topics in (
            ("easy", 1, (0, 1, 2, 0, 1)),
            ("medium", 6, (2, 0, 1, 0, 1)),
            ("hard", 11, (2, 0, 1, 0, 1)),
        )
    }


@pytest.fixture
def assemble(monkeypatch):
    """Exercise real pack checks with synthetic slot resolution and no draws."""

    def resolve(card, *_args, **kwargs):
        if card["kind"] not in writer.STEP_DESIRED_KINDS[kwargs["step_key"]]:
            return None
        return {**card, "ours": card["kind"] == "versus"}, [{"card_id": card["id"]}]

    monkeypatch.setattr(
        live_taste_model, "is_live_taste_scoring_enabled", lambda: False
    )
    monkeypatch.setattr(daily, "_resolve_with_step_fit", resolve)
    monkeypatch.setattr(daily, "full_guess", lambda card: int(card["id"]) % 3 == 0)
    for name in ("_draw_coin_taps", "_draw_coin_sliders", "_draw_random_games_curve"):
        monkeypatch.setattr(daily, name, lambda *_args: [])

    def build(pools, **kwargs):
        result = writer._assemble_day_entry(
            pools, day_pt=NOW.date(), market_details={}, reference_time=NOW, **kwargs
        )
        assert result is not None
        return result

    return build


def test_floor_requires_coverage_in_each_exposed_step_only(assemble):
    pools = _mains()
    pools["easy"].extend([_card(16, 0, "side"), _card(17, 2, "side")])
    entry = assemble(pools, avoid_main_market_ids={16, 17})
    assert [c["id"] for c in entry["spares"]["easy"]] == ["17", "16"]
    assert writer._uncovered_floor_topics(entry) == {
        "medium": (TOPICS[2],),
        "hard": (TOPICS[2],),
    }
    entry["spares"]["medium"].append(_card(18, 2, "chance"))
    assert "medium" in writer._uncovered_floor_topics(entry)


def test_full_steps_promote_reserve_without_trading_away_coverage(assemble):
    pools = _mains()
    pools["easy"].extend([_card(16, 2, "side"), _card(17, 0, "side")])
    pools["medium"].extend([_card(18, 0, "leader"), _card(19, 1, "leader")])
    pools["hard"].extend([_card(20, 0, "chance"), _card(21, 1, "chance")])
    entry = assemble(pools)
    assert writer._uncovered_floor_topics(entry) == {}
    counts = Counter(
        c["topic"] for cards in entry["step_cards"].values() for c in cards
    )
    assert sorted(counts.values()) == [4, 5, 6]
    for step, original in pools.items():
        mains = entry["step_cards"][step]
        spares = entry["spares"][step]
        assert len(mains) == 5 and len(spares) == 2
        assert sorted(c["id"] for c in mains + spares) == [c["id"] for c in original]


def test_spare_can_promote_its_own_family_but_cannot_repeat_one(assemble, monkeypatch):
    pools = _mains()
    pools["easy"].extend([_card(16, 2, "side"), _card(17, 0, "side")])
    pools["medium"].extend([_card(18, 0, "leader"), _card(19, 1, "leader")])
    pools["hard"].extend([_card(20, 0, "chance"), _card(21, 1, "chance")])

    def family(card, _details):
        return {"16": "a", "17": "b", "20": "b"}.get(card["id"])

    monkeypatch.setattr(writer, "template_family_key", family)
    entry = assemble(pools)
    assert writer._uncovered_floor_topics(entry) == {}
    assert "16" in {card["id"] for card in entry["step_cards"]["easy"]}
    assert "17" in {card["id"] for card in entry["spares"]["easy"]}
    assert "20" not in {card["id"] for card in entry["spares"]["hard"]}


def test_invalid_promotion_preserves_valid_day_and_reports_gap(assemble, monkeypatch):
    pools = _mains()
    pools["easy"].append(_card(16, 2, "side"))
    resolve = daily._resolve_with_step_fit

    def refuse(card, *args, **kwargs):
        if card["id"] == "16":
            return None
        return resolve(card, *args, **kwargs)

    monkeypatch.setattr(daily, "_resolve_with_step_fit", refuse)
    entry = assemble(pools)
    assert [c["id"] for c in entry["spares"]["easy"]] == ["16"]
    assert "hard" in writer._uncovered_floor_topics(entry)


def test_promotion_cannot_move_a_gap_to_the_displaced_topic(assemble):
    pools = _mains()
    for cards, topics in zip(
        pools.values(), ((0, 2, 0, 2, 0), (0, 1, 1, 1, 2), (1,) * 5)
    ):
        for card, topic in zip(cards, topics):
            card["topic"] = TOPICS[topic]
    pools["easy"].append(_card(16, 2, "versus"))
    entry = assemble(pools)
    assert [c["id"] for c in entry["spares"]["easy"]] == ["16"]
    assert writer._uncovered_floor_topics(entry) == {"medium": (TOPICS[2],)}


@pytest.mark.parametrize("cap", [1, 2])
def test_pair_cap_prioritizes_distinct_floor_topics(assemble, cap):
    pools = _mains()
    for cards in pools.values():
        cards[-1]["topic"] = TOPICS[0]
    pools["easy"].extend(
        _card(slot, topic, "versus", pair=True)
        for slot, topic in ((16, 0), (17, 1), (18, 1), (19, 2))
    )
    if cap == 1:
        pools["easy"].append(_card(20, 1, "side"))
    entry = assemble(
        pools, avoid_main_market_ids={16, 17, 18, 19, 20}, max_daily_pairs=cap
    )
    expected = ["19", "20"] if cap == 1 else ["17", "19"]
    assert [c["id"] for c in entry["spares"]["easy"]] == expected
    assert "easy" not in writer._uncovered_floor_topics(entry)
    assert len(writer._uncovered_floor_topics(entry)["medium"]) == 2


def test_spare_pass_prioritizes_usable_plans_and_preserves_pairing():
    day = {"step_cards": _mains(), "spares": {}}
    plan = {
        "easy": [{"market_ids": [16, 17]}],
        "medium": [{"market_id": 18}, {"market_id": 19}, {"market_id": 20}],
        "hard": [{"market_id": 21}],
    }
    candidates = {
        mid: {"id": mid, "t": TOPICS[topic]}
        for mid, topic in ((16, 2), (17, 0), (18, 1), (19, 2), (20, 2), (21, 2))
    }
    selected = writer._floor_spare_plan(
        day,
        {"easy": 2, "medium": 1, "hard": 0},
        plan,
        candidates_by_id=candidates,
        accepted_market_ids={17},
        blocked_market_ids={19},
    )
    assert selected is not None
    step, topics, available, entries = selected
    assert step == "medium" and topics == (TOPICS[2],)
    assert [c["id"] for c in available] == [20, 18]
    assert [e["market_id"] for e in entries] == [20, 18]
    assert plan["medium"][0]["market_id"] == 18


def test_spare_plan_skips_pairs_when_primaries_use_the_last_pair():
    day = {"step_cards": _mains()}
    day["step_cards"]["easy"][1] = _card(2, 1, "versus", pair=True)
    plan = {
        "easy": [{"market_ids": [16, 17]}, {"market_id": 18, "kind": "chance"}],
        "medium": [],
        "hard": [{"market_id": 19}],
    }
    selected = writer._floor_spare_plan(
        day,
        {"easy": 2, "medium": 1, "hard": 1},
        plan,
        candidates_by_id={mid: {"id": mid, "t": TOPICS[2]} for mid in range(16, 20)},
        accepted_market_ids=set(),
        blocked_market_ids=set(),
        max_daily_pairs=1,
    )
    assert selected is not None and selected[0] == "hard"


def test_no_matching_spare_plan_keeps_existing_fallback():
    assert (
        writer._floor_spare_plan(
            {"step_cards": _mains()},
            {"easy": 2, "medium": 1, "hard": 0},
            {"easy": [{"market_id": 16}], "medium": [], "hard": []},
            candidates_by_id={16: {"id": 16, "t": TOPICS[1]}},
            accepted_market_ids=set(),
            blocked_market_ids=set(),
        )
        is None
    )


@pytest.mark.parametrize("slot", [2, 4])
def test_topics_stay_covered_in_a_set_built_around_a_great_pair(assemble, slot):
    pools = _mains()
    pools["easy"][slot - 1] = _card(slot, (slot - 1) % 3, "versus", pair=True)
    pools["easy"].extend([_card(16, 2, "side"), _card(17, 0, "side")])
    pools["medium"].extend([_card(18, 0, "leader"), _card(19, 1, "leader")])
    pools["hard"].extend([_card(20, 0, "chance"), _card(21, 1, "chance")])
    entry = assemble(
        pools, max_daily_pairs=1, approved_pairs=frozenset({(slot, slot + 100)})
    )
    assert writer._uncovered_floor_topics(entry) == {}
    pack, _ = daily.build_daily_pack(NOW.date(), entry, {}, NOW)
    assert f"{slot:02}" in {card["id"] for card in pack["cards"][:5]}
