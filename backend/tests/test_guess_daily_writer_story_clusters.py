"""Synthetic coverage for story selection under the writer's day and step constraints."""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.llm_request import MemoryBudgetLedger, set_ledger
from app.utils import guess_daily_writer as writer
from tests.test_guess_daily_writer_683a import _past_now
from tests.test_guess_daily_writer_14482 import (
    _detail_for,
    _fake_openai_client,
    _market_details_for_sample,
    _sample_written_cards,
)


@pytest.mark.asyncio
async def test_history_demotes_other_venue_without_banning_it_or_reviving_exact_claims():
    now = _past_now()
    day = now.date()
    # A historical board in the frozen snapshot and a different board on the schedule.
    frozen = SimpleNamespace(
        day_pt=day - timedelta(days=7),
        pack_json={"cards": [{"id": "a"}]},
        source_snapshot=[{"card_id": "a", "market_id": 1, "outcome_name": "Yes"}],
    )
    db = MagicMock()
    db.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: [frozen]))
    db.execute = AsyncMock(
        return_value=[SimpleNamespace(id=1, external_id="KXSB-99-A")]
    )
    scheduled = {"source": {"market_id": 2, "outcome_name": "Yes"}}
    played = await writer.collect_all_played_fingerprints(
        db,
        day,
        schedule={
            "days": {
                (day - timedelta(days=1)).isoformat(): {
                    "step_cards": {"easy": [scheduled]}
                }
            }
        },
    )
    details = {
        mid: _detail_for(
            mid,
            [("Yes", 0.61), ("No", 0.39)],
            stamp=now.isoformat(),
            resolution_date=(now + timedelta(days=30)).isoformat(),
        )
        for mid in (2, 3, 4)
    }
    details[3]["name"] = "2099 Super Bowl Winner"
    pool = writer.filter_candidate_pool_for_day(
        [{"id": 2}, {"id": 3}, {"id": 4}],
        market_details=details,
        target_day=day,
        reference_time=now,
        played_fps=played,
    )
    assert [row["id"] for row in pool] == [4, 2, 3]
    assert pool[1]["o"] == [["No", 39]]


@pytest.mark.parametrize("pair_leg", [0, 1])
def test_validator_rejects_a_board_already_used_on_either_leg(pair_leg):
    now = _past_now()
    details = _market_details_for_sample(now)
    pair = _sample_written_cards()[1]
    details[pair["options"][pair_leg]["market_id"]]["group_id"] = "joint-board"
    details[99] = {"group_id": "joint-board"}
    reasons = []
    assert not writer.validate_written_card(
        pair,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=now.date().isoformat(),
        played_fps=set(),
        used_market_ids={99},
        reasons_out=reasons,
    )
    assert reasons == ["duplicate_day_cluster"]


def _pools():
    cards = [dict(c, id=str(i)) for i, c in enumerate(_sample_written_cards())]
    return {"easy": cards[:5], "medium": cards[5:10], "hard": cards[10:]}


@pytest.mark.parametrize("leg", [0, 1])
def test_single_subject_blocks_either_pair_leg_at_validation_and_selection(leg):
    now = _past_now()
    pools = _pools()
    details = _market_details_for_sample(now)
    first, pair = pools["easy"][:2]
    details[first["source"]["market_id"]]["primary_entity"] = "Tesla"
    details[pair["options"][leg]["market_id"]]["ticker"] = "TSLA"
    reasons = []
    assert not writer.validate_written_card(
        pair,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=now.date().isoformat(),
        played_fps=set(),
        used_subject_keys=writer._card_subject_keys(first, details),
        reasons_out=reasons,
    )
    assert reasons == ["duplicate_day_subject"]
    assert writer._assemble_day_entry(
        pools, day_pt=now.date(), market_details=details, reference_time=now
    ) is None


@pytest.mark.parametrize("leg", [0, 1])
def test_writer_checks_both_selected_names_even_when_the_pair_shares_one_market(leg):
    now = _past_now()
    pools = _pools()
    details = _market_details_for_sample(now)
    first, pair = pools["easy"][:2]
    first.update(prompt="The race moves to Larkvale", short="Race in Larkvale")
    pair.update(short="Festival hosts", context="Both towns submitted bids.")
    mid = pair["options"][0]["market_id"]
    names = ["Otterfield", "Larkmere"]
    details[mid] = _detail_for(
        mid,
        [("Otterfield", 0.53), ("Larkmere", 0.32), ("Larkvale", 0.15)],
        name="Where will the festival be held?",
        stamp=now.isoformat(),
    )
    for option, name in zip(pair["options"], names, strict=True):
        option.update(market_id=mid, outcome_name=name, label=name, short=name)

    def assemble():
        return writer._assemble_day_entry(
            pools, day_pt=now.date(), market_details=details, reference_time=now
        )

    # An unselected third outcome is harmless until it replaces either leg.
    assert assemble() is not None
    pair["options"][leg].update(
        outcome_name="Larkvale", label="Larkvale", short="Larkvale"
    )
    reasons = []
    assert not writer.validate_written_card(
        pair,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=now.date().isoformat(),
        played_fps=set(),
        used_subject_keys=writer._card_subject_keys(first, details),
        reasons_out=reasons,
    )
    assert reasons == ["duplicate_day_subject"]
    assert assemble() is None


@pytest.mark.parametrize("fresh_spare", [True, False])
def test_cooldown_yields_only_when_the_step_needs_the_card(fresh_spare):
    now = _past_now()
    details = _market_details_for_sample(now)
    pools = _pools()
    recent = pools["hard"][0]
    mid = recent["source"]["market_id"]
    details[mid]["group_id"] = "seen"
    if fresh_spare:
        details[98] = {**details[mid], "id": 98, "group_id": "unseen"}
        pools["hard"].append(
            dict(recent, id="z", source={**recent["source"], "market_id": 98})
        )
    result = writer._assemble_day_entry(
        pools,
        day_pt=now.date(),
        market_details=details,
        reference_time=now,
        recent_clusters={"group:seen"},
    )
    assert result is not None
    assert [len(step) for step in result["step_cards"].values()] == [5, 5, 5]
    assert (recent in result["step_cards"]["hard"]) is (not fresh_spare)
    if fresh_spare:
        assert recent in result["spares"]["hard"]


def test_same_edition_board_collision_never_relaxes_to_meet_the_floor():
    now = _past_now()
    pools = _pools()
    details = _market_details_for_sample(now)
    for step in ("easy", "hard"):
        details[pools[step][0]["source"]["market_id"]]["event_id"] = 66
    failure = {}
    assert (
        writer._assemble_day_entry(
            pools,
            day_pt=now.date(),
            market_details=details,
            reference_time=now,
            recent_clusters={"event:66"},
            failure_out=failure,
        )
        is None
    )
    assert failure["step"] == "hard"


def test_reserve_can_relax_last_week_but_never_today_or_an_exact_claim():
    now = _past_now()
    card = _sample_written_cards()[0]
    mid = card["source"]["market_id"]
    args = {
        "expected_step": "easy",
        "market_details": _market_details_for_sample(now),
        "reference_time": now,
        "day_seed": now.date().isoformat(),
        "recent_clusters": {f"market:{mid}"},
    }
    reasons = []
    assert not writer.validate_written_card(
        card, **args, played_fps=set(), reasons_out=reasons
    )
    assert reasons == ["recent_story_cluster"]
    assert writer.validate_written_card(
        card, **args, played_fps=set(), allow_recent=True
    )
    assert not writer.validate_written_card(
        card, **args, played_fps=set(), allow_recent=True, used_market_ids={mid}
    )
    assert not writer.validate_written_card(
        card,
        **args,
        played_fps={writer.card_claim_fingerprint(card)},
        allow_recent=True,
    )


@pytest.mark.asyncio
async def test_recent_lead_cannot_reserve_the_fresh_leg_or_force_a_second_write():
    now = _past_now()
    cards = _sample_written_cards()
    details = _market_details_for_sample(now)
    details[99] = _detail_for(99, [("Yes", 0.53), ("No", 0.47)], stamp=now.isoformat())
    for detail in details.values():
        detail.setdefault("resolution_date", (now + timedelta(days=90)).isoformat())
    lead = dict(cards[1], options=[{"market_id": 99}, cards[0]["source"]])
    client = _fake_openai_client(cards)
    set_ledger(MemoryBudgetLedger())
    try:
        entry, metrics = await writer.write_guess_daily_day(
            target_day=now.date() + timedelta(days=1),
            today=now.date(),
            reference_time=now,
            candidates=[{"id": mid} for mid in details],
            market_details=details,
            played_fps=set(),
            lead_card=lead,
            recent_clusters={"market:99"},
            client=client,
            second_look_enabled=False,
            max_calls=1,
        )
    finally:
        set_ledger(None)
    initial = json.loads(client.calls[0]["messages"][-1]["content"])
    assert initial["cooldown_market_ids"] == [99]
    assert initial["candidates"][-1]["id"] == 99
    assert metrics["write_calls"] == 1
    assert entry is not None
    assert 99 not in {
        mid
        for c in entry["step_cards"]["easy"]
        for mid in writer._referenced_market_ids(c)
    }


def test_one_short_step_does_not_force_an_unneeded_recent_pair_in_another():
    now = _past_now()
    details = _market_details_for_sample(now)
    pools = _pools()
    easy_pair = pools["easy"][1]
    left, right = easy_pair["options"]
    mid = left["market_id"]
    details[98] = {**details[mid], "id": 98}
    details[mid]["group_id"] = "seen"
    details[pools["hard"][0]["source"]["market_id"]]["group_id"] = "forced"
    pools["easy"].append(
        dict(easy_pair, id="z", options=[{**left, "market_id": 98}, right])
    )
    result = writer._assemble_day_entry(
        pools,
        day_pt=now.date(),
        market_details=details,
        reference_time=now,
        recent_clusters={"group:seen", "group:forced"},
        approved_pairs=frozenset({(mid, right["market_id"])}),
    )
    assert result is not None
    assert easy_pair not in result["step_cards"]["easy"]
