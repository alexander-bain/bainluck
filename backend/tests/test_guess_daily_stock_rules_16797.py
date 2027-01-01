"""Stock fallback must pass the same day rules as precheck (#16797)."""

import copy
import re
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.utils import guess_daily, guess_daily_precheck, guess_day_rules

Stock = tuple[dict[str, Any], dict[int, dict[str, Any]]]

_NOW = datetime(2000, 1, 1, 8, tzinfo=UTC)
_PARTIAL = "line_names_some_choices_only"
_LIMIT = "more_than_three_of_one_kind"


def _synthetic_day() -> tuple[dict, dict, Callable[[int, str], dict]]:
    topics = ["t1", "t2", "t3"]
    details: dict[int, dict[str, Any]] = {}

    def card(slot: int, kind: str) -> dict[str, Any]:
        slot_id = f"s{slot:02}"
        template: dict[str, Any] = {
            "id": slot_id,
            "kind": kind,
            "topic": topics[slot % 3],
            "emoji": "*",
            "prompt": f"Trial {slot_id}?",
            "short": slot_id,
            "context": f"Round {slot_id}.",
        }
        probabilities: tuple[float, ...]
        if kind == "versus":
            template["prompt"] = guess_daily.VERSUS_REQUIRED_PROMPT
            probabilities = (0.7, 0.3)
        elif kind == "leader":
            template["prompt"] = guess_daily.LEADER_PROMPT_ACCEPTED_PHRASES[0]
            probabilities = (0.5, 0.2, 0.2, 0.1)
        else:
            probabilities = (0.4 if slot % 2 else 0.6,)

        outcomes = [
            {"name": f"token{slot}_{i}", "probability": p, "last_updated": _NOW}
            for i, p in enumerate(probabilities)
        ]
        details[slot] = {"status": "open", "name": slot_id, "outcomes": outcomes}
        if kind in {"versus", "leader"}:
            template["options"] = [
                {
                    "market_id": slot,
                    "outcome_name": o["name"],
                    "label": o["name"],
                    "short": o["name"],
                    "emoji": "*",
                }
                for o in outcomes
            ]
            if kind == "leader":
                template["market_id"] = slot
        else:
            template["source"] = {
                "market_id": slot,
                "outcome_name": outcomes[0]["name"],
            }
            template["extras"] = ["x", "y"]
            if kind == "chance":
                template.update(roastHigh="Upper", roastLow="Lower")
        return template

    step_cards = {
        "easy": [card(1, "versus"), *[card(i, "side") for i in range(2, 6)]],
        "medium": [card(6, "leader"), *[card(i, "four") for i in range(7, 11)]],
        "hard": [card(i, "chance") for i in range(11, 16)],
    }
    spares: dict[str, list[dict[str, Any]]] = {step: [] for step in step_cards}
    entry = {
        "steps": [{"name": step, "how": step} for step in step_cards],
        "topics": topics,
        "step_cards": step_cards,
        "spares": spares,
    }
    return entry, details, card


@pytest.fixture(params=[_PARTIAL, _LIMIT])
def stock(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Stock:
    entry, details, card = _synthetic_day()
    step_cards = entry["step_cards"]
    spares = entry["spares"]
    if request.param == _PARTIAL:
        step_cards["easy"][0]["context"] = "Round token1_0."
        spares["easy"] = [
            dict(card(17, "versus"), sub="Round token17_0."),
            card(16, "versus"),
        ]
    else:
        # Two from each fictional group pass the individual cap but fail together.
        groups = {"alpha": "groupalpha", "beta": "groupbeta"}
        monkeypatch.setattr(guess_day_rules, "_SHOW_WORDS", groups)
        monkeypatch.setattr(
            guess_day_rules, "_NAMED", {k: re.compile(v) for k, v in groups.items()}
        )
        for i, template in enumerate(step_cards["hard"][:4]):
            template["context"] = "groupalpha" if i < 2 else "groupbeta"
        spares["hard"] = [
            dict(card(17, "chance"), context="groupalpha"),
            card(16, "chance"),
        ]

    faults = guess_day_rules.day_rule_faults(entry, details)
    assert [fault.partition(":")[0] for fault in faults] == [request.param]
    return entry, details


async def test_stock_swaps_in_a_spare_that_passes_precheck(stock: Stock) -> None:
    entry, details = stock
    templates = {
        card["id"]: card
        for pool in (entry["step_cards"], entry["spares"])
        for step in pool.values()
        for card in step
    }
    pack, provenance = await guess_daily._build_stock_pack(
        None, _NOW.date(), entry, details, _NOW
    )
    ids = [card["id"] for card in pack["cards"]]
    assert len(ids) == len(set(ids)) == 15
    assert "s16" in ids
    assert {row["card_id"] for row in provenance} == set(ids)
    selected = {
        step: [templates[cid] for cid in ids[i * 5 : i * 5 + 5]]
        for i, step in enumerate(entry["step_cards"])
    }
    assert guess_day_rules.day_rule_faults({"step_cards": selected}, details) == []


async def test_stock_refuses_a_day_with_no_valid_spare(stock: Stock) -> None:
    entry, details = stock
    # Each pool with spares has one more invalid candidate before the valid one.
    for candidates in entry["spares"].values():
        del candidates[1:]
    with pytest.raises(guess_daily.GuessEditionUnscheduledError):
        await guess_daily._build_stock_pack(None, _NOW.date(), entry, details, _NOW)


def _draft():
    entry, details, card = _synthetic_day()
    for step in entry["step_cards"].values():
        for slot, main in enumerate(step):
            main["topic"] = ("t3", "t1", "t2", "t1", "t2")[slot]
    entry["spares"] = {
        "easy": [
            dict(card(16, "side"), topic="t1"),
            dict(card(17, "side"), topic="t2"),
        ],
        "medium": [
            dict(card(18, "four"), topic="t1"),
            dict(card(19, "four"), topic="t2"),
        ],
        "hard": [dict(card(20, "chance"), topic="t2")],
    }
    details[11]["outcomes"][0]["probability"] = None
    return entry, details, card


def _db(entry):
    draft = SimpleNamespace(pack_json={"status": "draft", "draft_day_entry": entry})
    db = MagicMock()
    db.scalar = AsyncMock(return_value=draft)
    db.scalars = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    db.commit = AsyncMock()
    return db


@pytest.mark.parametrize("step", ["easy", "medium"])
def test_a_different_step_restores_the_floor_without_changing_difficulty(step):
    entry, details, _ = _draft()
    spare = entry["spares"][step][0]
    spare["topic"] = "t3"
    original = copy.deepcopy(entry)
    selected = {}
    pack, provenance = guess_daily.build_daily_pack(
        _NOW.date(), entry, details, _NOW, selected
    )
    assert entry == original
    assert len(pack["cards"]) == 15
    assert min(Counter(c["topic"] for c in pack["cards"]).values()) == 3
    assert spare in selected[step]
    assert selected["hard"][0]["id"] == "s20"
    assert all(c["kind"] == "chance" for c in selected["hard"])
    swaps = {
        p["card_id"]: p["swapped_reason"].partition(":")[0]
        for p in provenance
        if "swapped_reason" in p
    }
    assert swaps == {"s20": "invalid_probability", spare["id"]: "topic_floor"}
    assert not guess_day_rules.day_rule_faults({"step_cards": selected}, details)


@pytest.mark.parametrize("reason", ["closed", "wrong_step", "duplicate_market"])
def test_an_ineligible_spare_cannot_rescue_the_pack(reason):
    entry, details, _ = _draft()
    spare = entry["spares"]["easy"][0]
    spare["topic"] = "t3"
    if reason == "closed":
        details[16]["status"] = "closed"
    elif reason == "wrong_step":
        entry["spares"]["medium"].append(entry["spares"]["easy"].pop(0))
    else:
        # This market stays in the pack in another step.
        spare["source"] = entry["step_cards"]["hard"][1]["source"]
    with pytest.raises(guess_daily.GuessEditionUnavailableError) as exc:
        guess_daily.build_daily_pack(_NOW.date(), entry, details, _NOW)
    assert "t3" not in str(exc.value)


@pytest.mark.parametrize("bank_step", ["hard", "medium"])
async def test_precheck_freeze_and_reload_rescue_only_from_prior_days(
    bank_step, monkeypatch
):
    entry, details, card = _draft()
    db = _db(entry)
    original = copy.deepcopy(entry)
    reserve = dict(card(21, "chance" if bank_step == "hard" else "four"), topic="t3")
    prior = {"spares": {bank_step: [reserve]}}
    future = {"spares": {"hard": [dict(card(22, "chance"), topic="t3")]}}
    sched = {"days": {"1999-12-19": prior, "2000-01-02": future}}
    reads = []

    async def load(_db, ids):
        reads.append(set(ids))
        return {i: details[i] for i in ids}

    monkeypatch.setattr(guess_daily, "load_site_market_details", load)
    monkeypatch.setattr(guess_daily_precheck, "load_site_market_details", load)
    result = await guess_daily_precheck.precheck_tomorrow_daily_pack(
        db, target_day=_NOW.date(), now_utc=_NOW, schedule=sched, file_issues=False
    )
    assert not result["red"] and result["rule_faults"] == []
    assert result["source"] == "written_draft"
    assert result["step_counts"]["hard"]["primaries_playable"] == 4
    assert reads[1:] == [{21}]
    db.commit.assert_not_awaited()
    edition = await guess_daily.get_or_freeze_daily_edition(
        db, now_utc=_NOW, schedule=sched
    )
    assert guess_daily.extract_edition_writer_meta(edition)["draft_used"]
    assert len(edition.pack_json["cards"]) == 15
    assert any(p.get("market_id") == 21 for p in edition.source_snapshot)
    assert all(22 not in batch for batch in reads)
    assert entry == original
    reloaded = await guess_daily.get_or_freeze_daily_edition(
        db, now_utc=_NOW, schedule=sched
    )
    assert reloaded.pack_json == edition.pack_json
    db.commit.assert_awaited_once()
    assert len(reads) == 4


def _short_step(step):
    """Five playable cards become four, while every topic keeps at least three (#15273)."""
    entry, details, card = _draft()
    details[11]["outcomes"][0]["probability"] = 0.4
    main = entry["step_cards"][step][1]
    for template in (main, *entry["spares"][step]):
        details[template["source"]["market_id"]]["status"] = "closed"
    kinds = {"easy": "side", "medium": "four"}
    other = "medium" if step == "easy" else "easy"
    bank = {
        step: [
            dict(card(21, kinds[step]), topic="t1"),
            dict(card(23, kinds[step]), topic="not today's"),
        ],
        other: [dict(card(22, kinds[other]), topic="t1")],
    }
    return entry, details, bank, main


@pytest.mark.parametrize("step", ["easy", "medium"])
async def test_a_short_step_borrows_for_itself_and_keeps_the_written_cards(
    step, monkeypatch
):
    entry, details, bank, main = _short_step(step)
    original = copy.deepcopy(entry)
    sched = {"days": {"1999-12-19": {"spares": bank}}}
    reads = []

    async def load(_db, ids):
        reads.append(set(ids))
        return {i: details[i] for i in ids}

    monkeypatch.setattr(guess_daily, "load_site_market_details", load)
    monkeypatch.setattr(guess_daily_precheck, "load_site_market_details", load)
    db = _db(entry)
    result = await guess_daily_precheck.precheck_tomorrow_daily_pack(
        db, target_day=_NOW.date(), now_utc=_NOW, schedule=sched, file_issues=False
    )
    assert not result["red"] and result["source"] == "written_draft"

    edition = await guess_daily.get_or_freeze_daily_edition(
        db, now_utc=_NOW, schedule=sched
    )
    assert guess_daily.extract_edition_writer_meta(edition)["draft_used"]
    written = [c["id"] for cards in original["step_cards"].values() for c in cards]
    served = [c["id"] for c in edition.pack_json["cards"]]
    assert [cid for cid in written if cid not in served] == [main["id"]]
    assert served[0] == written[0] and len(served) == 15
    borrowed = [p for p in edition.source_snapshot if p.get("swapped_from_slot")]
    assert [(p["market_id"], p["swapped_from_slot"]) for p in borrowed] == [
        (21, main["id"])
    ]
    # Nothing was read for the other steps, or for a topic that isn't one of the day's.
    assert all(batch.isdisjoint({22, 23}) for batch in reads)
    assert entry == original


@pytest.mark.parametrize("step", ["easy", "medium"])
async def test_a_short_step_still_falls_back_when_nothing_fits_it(step):
    entry, details, bank, _ = _short_step(step)
    del bank[step][0]
    with pytest.raises(guess_daily.GuessEditionUnavailableError):
        await guess_daily.get_or_freeze_daily_edition(
            _db(entry),
            now_utc=_NOW,
            schedule={"days": {"1999-12-19": {"spares": bank}}},
            market_details=details,
        )


async def test_precheck_counts_the_selected_stock_templates(stock, monkeypatch):
    entry, details = stock
    monkeypatch.setattr(
        guess_daily_precheck,
        "synthesize_daily_schedule_day",
        lambda *args, **kwargs: {**entry, "_check_writing": True},
    )
    db = _db(entry)
    db.scalar.return_value = None
    result = await guess_daily_precheck.precheck_tomorrow_daily_pack(
        db,
        target_day=_NOW.date(),
        now_utc=_NOW,
        schedule={"days": {}},
        market_details=details,
        file_issues=False,
    )
    assert result["red"] and result["fallback_ready"]
    assert result["rule_faults"] == []


def test_synthesized_stock_uses_the_same_limits_across_steps(stock):
    entry, details = stock
    sched = {"days": {"1999-12-31": entry}}
    synthesized = guess_daily.synthesize_daily_schedule_day(_NOW.date(), sched)
    assert synthesized
    assert guess_day_rules.day_rule_faults(synthesized, details) == []


async def test_two_refusals_can_also_expose_a_floor():
    entry, details, card = _draft()
    entry["step_cards"]["hard"][1]["topic"] = "t3"
    details[12]["status"] = "closed"
    sched = {
        "days": {
            "1999-12-20": {"spares": {"hard": [dict(card(21, "chance"), topic="t3")]}}
        }
    }
    edition = await guess_daily.get_or_freeze_daily_edition(
        _db(entry), now_utc=_NOW, schedule=sched, market_details=details
    )
    assert guess_daily.extract_edition_writer_meta(edition)["draft_used"]
    assert sum(c["topic"] == "t3" for c in edition.pack_json["cards"]) == 3


async def test_precheck_counts_the_same_stock_batch_as_freeze(monkeypatch):
    entry, details, card = _synthetic_day()
    details[11]["status"] = "closed"
    entry["spares"]["hard"] = [
        dict(card(slot, "chance"), topic="t1" if slot < 22 else "t3")
        for slot in range(16, 23)
    ]
    monkeypatch.setattr(
        guess_daily_precheck,
        "synthesize_daily_schedule_day",
        lambda *args, **kwargs: entry,
    )
    counted = []

    def count(selected, known):
        counted.extend(c["id"] for c in selected["step_cards"]["hard"])
        return guess_day_rules.day_rule_faults(selected, known)

    monkeypatch.setattr(guess_daily_precheck, "day_rule_faults", count)
    db = _db(entry)
    db.scalar.return_value = None
    result = await guess_daily_precheck.precheck_tomorrow_daily_pack(
        db,
        target_day=_NOW.date(),
        now_utc=_NOW,
        schedule={"days": {}},
        market_details=details,
        file_issues=False,
    )
    pack, _ = await guess_daily._build_stock_pack(db, _NOW.date(), entry, details, _NOW)
    assert result["fallback_ready"]
    assert counted == [c["id"] for c in pack["cards"][-5:]]
    assert counted[0] == "s16"


def test_stock_uses_entity_metadata_before_spending_a_spare():
    entry, details, card = _synthetic_day()
    details[2]["ticker"] = "NVDA"
    details[11]["market_metadata"] = {"primary_entity": "Nvidia"}
    entry["spares"]["hard"].append(card(16, "chance"))
    assert guess_day_rules.day_rule_faults(entry, details) == [
        "same_subject_twice:s02,s11"
    ]
    chosen = guess_daily.synthesize_daily_schedule_day(
        _NOW.date(), {"days": {"1999-12-31": entry}}, market_details=details
    )
    assert chosen and guess_day_rules.day_rule_faults(chosen, details) == []
    assert [c["source"]["market_id"] for c in chosen["spares"]["hard"]] == [11]


def test_stock_rotation_refuses_when_the_bank_cannot_meet_the_rules(stock):
    entry, _ = stock
    entry["spares"] = {}
    assert (
        guess_daily.synthesize_daily_schedule_day(
            _NOW.date(), {"days": {"1999-12-31": entry}}
        )
        is None
    )


async def test_market_alias_can_rule_out_an_otherwise_clean_primary_at_freeze():
    entry, details, card = _synthetic_day()
    primary = entry["step_cards"]["easy"][0]
    primary["context"] = "Round TokenA TokenB."
    primary["options"][0]["market_id"] = 19
    details[19] = {**details[1], "rules": "(TokenA TokenB)"}
    entry["spares"]["easy"].append(card(16, "versus"))
    assert not guess_day_rules.day_rule_faults(entry)
    assert guess_day_rules.day_rule_faults(entry, details) == [f"{_PARTIAL}:s01"]
    pack, _ = await guess_daily._build_stock_pack(
        None, _NOW.date(), entry, details, _NOW
    )
    assert pack["cards"][0]["id"] == "s16"


async def _repair(entry, details, bank, monkeypatch):
    """Precheck, then freeze, then reload. Return the frozen edition and its borrowed cards."""
    sched = {"days": {"1999-12-19": {"spares": bank}}}

    async def load(_db, ids):
        return {i: details[i] for i in ids}

    monkeypatch.setattr(guess_daily, "load_site_market_details", load)
    monkeypatch.setattr(guess_daily_precheck, "load_site_market_details", load)
    db = _db(entry)
    result = await guess_daily_precheck.precheck_tomorrow_daily_pack(
        db, target_day=_NOW.date(), now_utc=_NOW, schedule=sched, file_issues=False
    )
    assert not result["red"] and result["source"] == "written_draft"
    edition = await guess_daily.get_or_freeze_daily_edition(
        db, now_utc=_NOW, schedule=sched
    )
    assert guess_daily.extract_edition_writer_meta(edition)["draft_used"]
    reloaded = await guess_daily.get_or_freeze_daily_edition(
        db, now_utc=_NOW, schedule=sched
    )
    assert reloaded.pack_json == edition.pack_json
    db.commit.assert_awaited_once()
    return edition, {
        p["market_id"]: p["swapped_from_slot"]
        for p in edition.source_snapshot
        if p.get("swapped_from_slot")
    }


async def test_cards_for_a_short_step_do_not_crowd_out_the_missing_topic(monkeypatch):
    """The step's other topics have more stored cards than fit; the one that is needed ranks last."""
    entry, details, card = _draft()
    details[20]["status"] = "closed"
    hard = [
        dict(card(slot, "chance"), topic=("t1", "t2")[slot % 2])
        for slot in range(41, 81)
    ]
    needed = dict(card(38, "chance"), topic="t3")
    day = _NOW.date().isoformat()
    fingerprint = guess_daily._template_fingerprint
    hard.sort(key=lambda c: guess_daily._deterministic_rank(day, fingerprint(c)))
    last = guess_daily._deterministic_rank(day, fingerprint(needed))
    ahead = [
        c for c in hard if guess_daily._deterministic_rank(day, fingerprint(c)) < last
    ]
    assert len(ahead) > 15
    edition, borrowed = await _repair(
        entry, details, {"hard": [*ahead, needed]}, monkeypatch
    )
    assert borrowed == {38: "s11"}
    assert len(edition.pack_json["cards"]) == 15


async def test_a_missing_topic_and_a_short_step_are_covered_together(monkeypatch):
    entry, details, card = _draft()
    for slot in (2, 16, 17):
        details[slot]["status"] = "closed"
    bank = {
        "easy": [dict(card(21, "side"), topic="t1")],
        "hard": [dict(card(22, "chance"), topic="t3")],
    }
    edition, borrowed = await _repair(entry, details, bank, monkeypatch)
    assert borrowed == {21: "s02", 22: "s11"}
    assert len(edition.pack_json["cards"]) == 15
