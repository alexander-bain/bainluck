"""Synthetic pack assembly, stock replacement and writer regressions."""

import copy
import json
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace

import pytest

from app.services.llm_request import MemoryBudgetLedger, set_ledger
from app.utils import guess_daily as daily
from app.utils import guess_daily_writer as writer
from app.utils.guess_day_rules import template_family_key
from tests.test_guess_daily_443a_12619 import _baseline_details, _fixture_schedule
from tests.test_guess_daily_writer_683a import _past_now
from tests.test_guess_daily_writer_14482 import (
    _detail_for,
    _market_details_for_sample,
    _plan_from_cards,
    _sample_written_cards,
)


@pytest.fixture
def stock():
    days = _fixture_schedule()["days"]
    day = date.fromisoformat(sorted(days)[1])
    entry = days[day.isoformat()]
    entry["spares"] = {key: [] for key in entry["step_cards"]}
    now = datetime.combine(day, time(16), tzinfo=UTC)
    return day, entry, _baseline_details(), now


def _four_cards(entry):
    return [c for c in entry["step_cards"]["medium"] if c["kind"] == "four"]


@pytest.mark.parametrize("pinned", [True, False])
def test_medium_flexible_slot_yields_to_later_constrained_card(stock, pinned):
    day, entry, details, now = stock
    first, second = _four_cards(entry)
    for card, probability in [(first, 0.5), (second, 0.06)]:
        card.pop("answer_slot")
        source = card["source"]
        mid = source["market_id"]
        details[mid] = _detail_for(
            mid, [(source["outcome_name"], probability)], stamp=now.isoformat()
        )
    if pinned:
        second["answer_slot"] = 0
    before = copy.deepcopy(entry)
    pack, sources = daily.build_daily_pack(day, entry, details, now)
    assert [daily.full_guess(c) for c in pack["cards"] if c["kind"] == "four"] == [1, 0]
    assert len(pack["cards"]) == 15
    assert all("swapped_from_slot" not in p for p in sources)
    assert entry == before
    assert daily.build_daily_pack(day, entry, details, now) == (pack, sources)


def test_medium_pins_and_missing_live_cards_still_fail_closed(stock):
    day, entry, details, now = stock
    first, second = _four_cards(entry)
    first["answer_slot"] = second["answer_slot"] = 1
    with pytest.raises(daily.GuessEditionUnavailableError, match="step 'medium'"):
        daily.build_daily_pack(day, entry, details, now)
    second["answer_slot"] = 2
    del details[second["source"]["market_id"]]
    with pytest.raises(daily.GuessEditionUnavailableError, match="step 'medium'"):
        daily.build_daily_pack(day, entry, details, now)


def _prop(place):
    return f"How many ribbons will {place} clubs earn before sundown?"


def test_cross_step_family_is_replaced_even_when_first_spare_repeats(stock):
    day, entry, details, now = stock
    entry["step_cards"]["easy"][0]["prompt"] = _prop("Violet Falls")
    late = entry["step_cards"]["hard"][0]
    spare = dict(late, id="distinct")
    late["prompt"] = _prop("Grey Hollow")
    entry["spares"]["hard"] = [dict(late, id="repeat", prompt=_prop("Blue Hill"))]
    with pytest.raises(daily.GuessEditionUnavailableError, match="step 'hard'"):
        daily.build_daily_pack(day, entry, details, now)
    entry["spares"]["hard"].append(spare)
    pack, sources = daily.build_daily_pack(day, entry, details, now)
    assert sum(bool(template_family_key(c)) for c in pack["cards"]) == 1
    assert [p["swapped_reason"] for p in sources if "swapped_reason" in p] == [
        "repeated_template_family"
    ]


def test_backtracks_when_only_live_spare_needs_an_earlier_family(stock):
    day, entry, details, now = stock
    early, late = entry["step_cards"]["easy"][0], entry["step_cards"]["hard"][0]
    entry["spares"]["easy"] = [dict(early, id="alternative")]
    early["prompt"] = _prop("Violet Falls")
    entry["spares"]["hard"] = [dict(late, id="last", prompt=_prop("Grey Hollow"))]
    late["source"] = {"market_id": -1, "outcome_name": "Yes"}
    pack, sources = daily.build_daily_pack(day, entry, details, now)
    assert len(pack["cards"]) == 15
    assert sum(bool(template_family_key(c)) for c in pack["cards"]) == 1
    assert {p["card_id"] for p in sources if "swapped_reason" in p} == {
        "alternative",
        "last",
    }


def test_stock_selection_keeps_family_capacity_for_a_step_with_no_spares(stock):
    day, entry, _, _ = stock
    early, late = entry["step_cards"]["easy"][0], entry["step_cards"]["hard"][0]
    entry["spares"]["easy"] = [dict(early, id="other", prompt="Is the festival open?")]
    early["prompt"], late["prompt"] = _prop("Violet Falls"), _prop("Grey Hollow")
    sched = {"days": {(day - timedelta(days=1)).isoformat(): entry}}
    # Make the greedy picker prefer the earlier duplicate over its alternative.
    chosen = daily.synthesize_daily_schedule_day(
        day,
        sched,
        extra_recent_fps={daily._template_fingerprint(entry["spares"]["easy"][0])},
    )
    assert chosen is not None
    cards = [c for step in chosen["step_cards"].values() for c in step]
    assert len(cards) == 15
    assert sum(bool(template_family_key(c)) for c in cards) == 1


def test_writer_rejects_duplicate_family_and_reports_the_short_step():
    now = _past_now()
    cards = [dict(c, id=str(i)) for i, c in enumerate(_sample_written_cards())]
    pools = {"easy": cards[:5], "medium": cards[5:10], "hard": cards[10:]}
    cards[0]["prompt"] = _prop("Violet Falls")
    replacement = dict(cards[5], id="other")
    cards[5]["prompt"] = _prop("Grey Hollow")
    failure = {}
    params = {
        "day_pt": now.date(),
        "market_details": _market_details_for_sample(now),
        "reference_time": now,
        "failure_out": failure,
    }
    assert writer._assemble_day_entry(pools, **params) is None
    assert failure["step"] == "medium"
    pools["medium"].append(replacement)
    chosen = writer._assemble_day_entry(pools, **params)
    assert chosen is not None
    assert (
        sum(
            bool(template_family_key(c))
            for step in chosen["step_cards"].values()
            for c in step
        )
        == 1
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("can_replace", [True, False])
async def test_writer_uses_remaining_plan_budget_for_a_full_but_unusable_step(
    can_replace,
):
    now = _past_now()
    sample = _sample_written_cards()
    details = _market_details_for_sample(now)
    replacement = sample[5]
    copy_line = "Cobalt qualifies for the finals"
    sample[5] = dict(
        replacement,
        prompt=copy_line,
        short=copy_line,
        source={"market_id": 900099, "outcome_name": "Yes"},
    )
    details[900099] = _detail_for(
        900099,
        [("Yes", 0.52), ("No", 0.48)],
        stamp=now.isoformat(),
        name="Will Cobalt qualify for the finals?",
    )
    for card in sample[5:7]:
        card["answer_slot"] = 1
    for detail in details.values():
        detail.setdefault("resolution_date", (now + timedelta(days=90)).isoformat())
    candidates = [
        {
            "id": mid,
            "t": writer.ALLOWED_TOPICS[i % 3],
            "q": d["name"],
            "end": None,
            "o": [[o["name"], o["rendered_percent"]] for o in d["outcomes"]],
        }
        for i, (mid, d) in enumerate(details.items())
    ]
    plan = _plan_from_cards(sample)
    choices = []
    writes = []

    def respond(**kwargs):
        payload = json.loads(kwargs["messages"][-1]["content"])
        if payload.get("stage") == "choose":
            choices.append(payload["steps_needed"])
            followup = _plan_from_cards([replacement] if can_replace else [])
            data = {"plan": plan if len(choices) == 1 else followup}
        else:
            step = payload["step"]
            writes.append(step)
            data = {
                "cards": {
                    "easy": sample[:5],
                    "medium": sample[5:10]
                    if writes.count("medium") == 1
                    else ([replacement] if can_replace else []),
                    "hard": sample[10:],
                }[step]
            }
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(data))],
            usage=SimpleNamespace(input_tokens=400, output_tokens=300),
            stop_reason="end_turn",
        )

    set_ledger(MemoryBudgetLedger())
    try:
        entry, metrics = await writer.write_guess_daily_day(
            target_day=now.date() + timedelta(days=1),
            today=now.date(),
            reference_time=now,
            candidates=candidates,
            market_details=details,
            played_fps=set(),
            client=SimpleNamespace(messages=SimpleNamespace(create=respond)),
            second_look_enabled=False,
            max_calls=4,
        )
    finally:
        set_ledger(None)
    assert choices[1:] == [{"medium": 5}]
    assert writes[:3] == ["easy", "medium", "hard"]
    assert len(writes) <= 4
    assert any(
        "pack builder could not fit step 'medium'" in reason
        for reason in metrics["rejections"]
    )
    if can_replace:
        assert entry is not None and metrics["cards_written"] == 15
        assert writes[3:] == ["medium"]
        assert "assembly_failed_step" not in metrics
    else:
        assert entry is None and metrics["assembly_failed_step"] == "medium"
