"""A failed evening try leaves the cards it passed for the next try of the same night.

In #17057 four tries for one day passed 11, 18, 10 and 16 cards and each one started again from nothing, so
the day was served from stock. Together they had far more than the fifteen a day needs.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.tasks import guess_daily as guess_tasks
from app.utils import guess_daily
from app.utils import guess_daily_writer as writer
from app.utils.guess_daily import build_daily_pack
from app.utils.guess_sheet_v3_pairings import DAILY_MAX_TWO_MARKET_CARDS
from tests.test_daily_lead_questions import _planning_client
from tests.test_daily_two_worlds_opener import BRIDGE, DAY, NOW, _markets
from tests.test_guess_daily_writer_14482 import (
    _fake_openai_client,
    _market_details_for_sample,
    _sample_written_cards,
)

STEP_OF = {"side": "easy", "versus": "easy", "four": "medium", "leader": "medium", "chance": "hard"}


def _by_step(cards) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {"easy": [], "medium": [], "hard": []}
    for card in cards:
        out[STEP_OF[card["kind"]]].append(card)
    return out


async def _one_try(cards, *, markets=None, kept=None, client=None, **kwargs):
    markets = markets or _market_details_for_sample(NOW)
    passed: dict[str, list[dict]] = {}
    client = client or _fake_openai_client(cards)
    entry, metrics = await writer.write_guess_daily_day(
        target_day=DAY,
        candidates=[
            {"id": mid, "t": "Sports", "q": detail["name"], "end": None,
             "o": [[row["name"], round(row["probability"] * 100)] for row in detail["outcomes"]]}
            for mid, detail in markets.items()
        ],
        market_details=markets,
        played_fps=set(),
        reference_time=NOW,
        client=client,
        today=NOW.date(),
        kept_cards=kept,
        passed_cards_out=passed,
        **{"second_look_enabled": False, **kwargs},
    )
    return entry, metrics, passed, client


def _halves() -> tuple[list[dict], list[dict]]:
    """Two nights' worth of half a day: neither half makes a set, and both together do."""
    steps = _by_step(_sample_written_cards())
    first = [card for cards in steps.values() for card in cards[:3]]
    second = [card for cards in steps.values() for card in cards[3:]]
    return first, second


@pytest.mark.asyncio
async def test_the_next_try_builds_on_what_the_failed_one_passed():
    first, second = _halves()
    entry, metrics, passed, _ = await _one_try(first)
    assert entry is None and metrics["kept_cards"] == 0
    assert {step: len(cards) for step, cards in passed.items()} == {"easy": 3, "medium": 3, "hard": 3}

    alone, *_ = await _one_try(second)
    assert alone is None

    entry, metrics, _, client = await _one_try(second, kept=json.loads(json.dumps(passed)))
    assert entry is not None, metrics["rejections"]
    assert metrics["kept_cards"] == 9
    pack, _ = build_daily_pack(DAY, entry, _market_details_for_sample(NOW), NOW)
    assert len(pack["cards"]) == 15
    choose = json.loads(client.calls[0]["messages"][-1]["content"])
    kept_markets = {mid for cards in passed.values() for c in cards for mid in writer._referenced_market_ids(c)}
    assert not kept_markets & {c["id"] for c in choose["candidates"]}
    assert sum(choose["already_written_topics"].values()) == 9


def _bridge_single() -> dict:
    return {
        "kind": "side", "topic": "Odd stuff", "emoji": "🌉", "extras": ["🎉", "🎺"],
        "prompt": "North Bridge holds a parade", "short": "A parade at North Bridge",
        "context": "North Bridge closes November 5, 2024.",
        "source": {"market_id": BRIDGE, "outcome_name": "Yes"},
    }


def _day_of_singles() -> tuple[dict[str, list[dict]], dict]:
    """Fifteen cards with one two-market card among them, and their markets."""
    steps = _by_step(_sample_written_cards())
    pairs = [card for card in steps["easy"] if writer._cross_market_pair_ids(card)]
    steps["easy"] = [card for card in steps["easy"] if card not in pairs[1:]] + [_bridge_single()]
    return steps, {**_market_details_for_sample(NOW), **_markets()}


def _judge(same_subject=()):
    """Passes every card, and calls a card with one of these prompts a repeat in the whole-day review."""
    reviews: list[list[str]] = []

    def _reply(**kwargs):
        payload = json.loads(kwargs["messages"][-1]["content"])
        if "duplicate_pairs" in json.dumps([kwargs.get("system"), kwargs["messages"][0]]):
            prompts = [card["prompt"] for card in payload["cards"]]
            reviews.append(prompts)
            reply = {"duplicate_pairs": [[0, i, "same subject"] for i, p in enumerate(prompts) if p in same_subject]}
        else:
            reply = {"verdicts": [{"idx": i, "ok": True} for i in range(20)]}
        return SimpleNamespace(
            content=[SimpleNamespace(text=json.dumps(reply))],
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(reply)))],
            usage=SimpleNamespace(input_tokens=10, output_tokens=10, prompt_tokens=10, completion_tokens=10),
        )

    return SimpleNamespace(
        messages=SimpleNamespace(create=_reply),
        chat=SimpleNamespace(completions=SimpleNamespace(create=_reply)),
        reviews=reviews,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["medium", "hard"])
async def test_a_card_the_whole_day_review_dropped_stays_out_for_the_night(step):
    steps, markets = _day_of_singles()
    missing = steps["easy"][-1]
    repeat = steps[step][-1]
    row = _Row(pack_json={"status": "draft", "draft_day_entry": None}, source_snapshot=[], edition_code="", frozen_at=NOW)
    db = _db(row)

    async def _night_try(cards, judge):
        dropped: set[str] = set()
        entry, metrics, passed, _ = await _one_try(
            cards,
            markets=markets,
            kept=json.loads(json.dumps(await guess_daily.load_passed_writer_cards(db, DAY))),
            second_look_enabled=True,
            second_look_client=judge,
            dropped_card_ids_out=dropped,
            max_daily_pairs=DAILY_MAX_TWO_MARKET_CARDS,
        )
        if entry is None:
            await guess_daily.stage_written_daily_failure(
                db, DAY, reason="insufficient_valid_cards", passed_cards=passed, dropped_card_ids=dropped
            )
            row.pack_json = json.loads(json.dumps(row.pack_json))
        return entry, metrics

    everything = [card for cards in steps.values() for card in cards]
    entry, _ = await _night_try([card for card in everything if card is not missing], _judge())
    assert entry is None

    judge = _judge({repeat["prompt"]})
    entry, metrics = await _night_try([missing], judge)
    assert entry is None and len(judge.reviews) == 1
    assert metrics["rejections"]["second_look_duplicate_subject"] == 1

    # Nothing new comes back. The card that was dropped must not fill its own place again.
    entry, metrics = await _night_try([], _judge())
    assert entry is None and metrics["kept_cards"] == 14
    stored = await guess_daily.load_passed_writer_cards(db, DAY)
    assert repeat["prompt"] not in {card["prompt"] for cards in stored.values() for card in cards}


@pytest.mark.asyncio
async def test_kept_cards_that_fill_the_day_alone_are_reviewed_before_it_is_used():
    steps, markets = _day_of_singles()
    options = dict(markets=markets, max_daily_pairs=DAILY_MAX_TWO_MARKET_CARDS, second_look_enabled=True)
    repeat = steps["hard"][-1]["prompt"]
    _, _, kept, _ = await _one_try(
        [card for cards in steps.values() for card in cards], **{**options, "second_look_enabled": False}
    )
    assert all(len(cards) >= 5 for cards in kept.values())

    options["max_calls"] = 0  # What an empty plan from the model comes to.
    judge = _judge()
    entry, metrics, *_ = await _one_try([], kept=kept, second_look_client=judge, **options)
    assert entry is not None and metrics["write_calls"] == 0 and len(judge.reviews) == 1

    dropped: set[str] = set()
    entry, *_ = await _one_try(
        [], kept=kept, second_look_client=_judge({repeat}), dropped_card_ids_out=dropped, **options
    )
    assert entry is None and len(dropped) == 1

    entry, metrics, *_ = await _one_try([], kept=kept, second_look_client=None, **options)
    assert entry is None and metrics["stopped_reason"] == "second_look_unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["nothing", "the same cards again"])
async def test_with_no_reviewer_kept_cards_make_no_day_even_when_the_writer_was_called(answer):
    steps, markets = _day_of_singles()
    options = dict(markets=markets, max_daily_pairs=DAILY_MAX_TWO_MARKET_CARDS)
    everything = [card for cards in steps.values() for card in cards]
    _, _, kept, _ = await _one_try(everything, **options)
    options.update(kept=kept, second_look_enabled=True)
    again = [] if answer == "nothing" else everything

    entry, metrics, passed, _ = await _one_try(again, second_look_client=None, **options)
    assert metrics["write_calls"] == 1
    assert entry is None and metrics["stopped_reason"] == "second_look_unavailable"
    assert passed == kept  # The next try, with a reviewer, still has them.

    judge = _judge()
    entry, *_ = await _one_try(again, second_look_client=judge, **options)
    assert entry is not None and len(judge.reviews) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("space", [" ", "\t", "\n"])
async def test_a_stray_space_in_a_topic_does_not_stop_the_next_try(space):
    first, second = _halves()
    for card in first:
        spaced = [{**c, "topic": c["topic"] + space} if c is card else c for c in first]
        _, _, passed, _ = await _one_try(spaced)
        assert sum(map(len, passed.values())) == 9
        entry, metrics, *_ = await _one_try(second, kept=json.loads(json.dumps(passed)))
        assert entry is not None and metrics["kept_cards"] == 9

        # A draft saved before the topic was trimmed reads the same.
        for cards in passed.values():
            for kept in cards:
                kept["topic"] += space
        entry, metrics, *_ = await _one_try(second, kept=passed)
        assert entry is not None and metrics["kept_cards"] == 9


@pytest.mark.asyncio
@pytest.mark.parametrize("obeys", [True, False])
async def test_a_kept_two_market_card_leaves_no_room_for_a_second(obeys):
    markets = {**_market_details_for_sample(NOW), **_markets()}
    steps = _by_step(_sample_written_cards())
    pairs = [card for card in steps["easy"] if writer._cross_market_pair_ids(card)]
    singles = [card for card in steps["easy"] if card not in pairs]
    first = [pairs[0], *singles[:2], *steps["medium"][:3], *steps["hard"][:3]]
    second = [pairs[1], *singles[2:], *steps["medium"][3:], *steps["hard"][3:]]
    options = dict(markets=markets, max_daily_pairs=DAILY_MAX_TWO_MARKET_CARDS)
    _, _, passed, _ = await _one_try(first, **options)
    client = _planning_client(second, _bridge_single()) if obeys else _fake_openai_client([*second, _bridge_single()])
    entry, metrics, _, client = await _one_try(second, kept=passed, client=client, **options)
    assert metrics["kept_cards"] == 9
    assert entry is not None, metrics["rejections"]
    easy = [*entry["step_cards"]["easy"], *entry["spares"]["easy"]]
    assert sum(writer._cross_market_pair_ids(c) is not None for c in easy) == 1
    assert "suggested_easy_versus_pairs" not in json.loads(client.calls[0]["messages"][-1]["content"])


@pytest.mark.asyncio
async def test_a_kept_card_is_checked_again_at_todays_prices():
    first, second = _halves()
    _, _, passed, _ = await _one_try(first)
    side = passed["easy"][0]
    mid = side["source"]["market_id"]
    markets = _market_details_for_sample(NOW)
    for row in markets[mid]["outcomes"]:
        row["is_winner"] = True
    _, metrics, later, _ = await _one_try(second, markets=markets, kept=passed)
    assert metrics["kept_cards"] == 8
    assert mid not in {m for cards in later.values() for c in cards for m in writer._referenced_market_ids(c)}


@pytest.mark.asyncio
async def test_a_kept_card_whose_market_left_the_pool_is_dropped():
    first, second = _halves()
    _, _, passed, _ = await _one_try(first)
    mid = passed["easy"][0]["source"]["market_id"]
    _, metrics, _, _ = await _one_try(second, kept=passed, avoid_main_market_ids=[mid])
    assert metrics["kept_cards"] == 8


@pytest.mark.asyncio
async def test_kept_cards_leave_room_in_every_step_and_topic(monkeypatch):
    monkeypatch.setattr(writer, "_KEPT_CARDS_PER_STEP", 2)
    first, second = _halves()
    _, _, passed, _ = await _one_try(first)
    _, metrics, _, _ = await _one_try(second, kept=passed)
    assert metrics["kept_cards"] == 6

    monkeypatch.setattr(writer, "_KEPT_CARDS_PER_STEP", 5)
    monkeypatch.setattr(writer, "_KEPT_CARDS_PER_TOPIC", 1)
    _, metrics, _, _ = await _one_try(second, kept=passed)
    assert metrics["kept_cards"] == len({c["topic"] for cards in passed.values() for c in cards})


@pytest.mark.asyncio
async def test_only_one_two_market_card_is_kept():
    pairs = [c for c in _sample_written_cards() if writer._cross_market_pair_ids(c)]
    assert len(pairs) >= 2
    _, metrics, _, _ = await _one_try([], kept={"easy": pairs}, max_daily_pairs=1)
    assert metrics["kept_cards"] == 1


class _Row(SimpleNamespace):
    """One stored day, as the draft helpers read and write it."""


def _db(row):
    return SimpleNamespace(scalar=AsyncMock(return_value=row), commit=AsyncMock())


@pytest.mark.asyncio
async def test_passed_cards_wait_in_the_failed_draft_and_outlive_an_empty_try():
    row = _Row(pack_json={"status": "draft", "draft_day_entry": None}, source_snapshot=[], edition_code="", frozen_at=NOW)
    db = _db(row)
    assert await guess_daily.load_passed_writer_cards(db, DAY) == {}
    cards = {"easy": [{"id": "a"}], "medium": [], "hard": [{"id": "b"}]}
    await guess_daily.stage_written_daily_failure(db, DAY, reason="insufficient_valid_cards", passed_cards=cards)
    assert row.pack_json["draft_day_entry"] is None and row.pack_json["cards"] == []
    assert await guess_daily.load_passed_writer_cards(db, DAY) == cards

    await guess_daily.stage_written_daily_failure(db, DAY, reason="candidate_load_statement_timeout")
    assert row.pack_json["writer_failure_reason"] == "candidate_load_statement_timeout"
    assert await guess_daily.load_passed_writer_cards(db, DAY) == cards

    # Two tries overlapped in #17057: the later to finish passed fewer cards than the first.
    await guess_daily.stage_written_daily_failure(
        db, DAY, reason="insufficient_valid_cards", passed_cards={"easy": [{"id": "a"}, {"id": "c"}], "medium": [], "hard": []}
    )
    cards["easy"].append({"id": "c"})
    assert await guess_daily.load_passed_writer_cards(db, DAY) == cards

    # One try's review took a card out while the other still held a copy.
    await guess_daily.stage_written_daily_failure(
        db, DAY, reason="insufficient_valid_cards", passed_cards={"easy": [], "medium": [], "hard": []}, dropped_card_ids={"c"}
    )
    await guess_daily.stage_written_daily_failure(db, DAY, reason="insufficient_valid_cards", passed_cards=cards)
    cards["easy"].pop()
    assert await guess_daily.load_passed_writer_cards(db, DAY) == cards

    # A finished draft takes the row over, and a failed try after that leaves it alone.
    await guess_daily.stage_written_daily_draft(db, DAY, {"step_cards": {}})
    assert await guess_daily.load_passed_writer_cards(db, DAY) == {}
    await guess_daily.stage_written_daily_failure(db, DAY, reason="insufficient_valid_cards", passed_cards=cards)
    assert row.pack_json["draft_day_entry"] == {"step_cards": {}}


@pytest.mark.asyncio
async def test_nothing_is_read_from_a_missing_or_served_day():
    assert await guess_daily.load_passed_writer_cards(_db(None), DAY) == {}
    served = _Row(pack_json={"cards": [{}], "passed_cards": {"easy": [{"id": "a"}]}}, source_snapshot=[])
    assert await guess_daily.load_passed_writer_cards(_db(served), DAY) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["short", "timeout"])
async def test_the_job_passes_the_cards_from_one_try_to_the_next(monkeypatch, ending):
    stored = {"easy": [{"id": "old"}], "medium": [], "hard": []}
    seen: dict = {}

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class _Limit(Exception):
        pass

    async def _write(**kwargs):
        seen.update(kwargs)
        kwargs["passed_cards_out"].update(easy=[{"id": "old"}, {"id": "new"}], medium=[], hard=[])
        kwargs["dropped_card_ids_out"].add("repeat")
        if ending == "timeout":
            raise _Limit
        return None, {"stopped_reason": None}

    stage = AsyncMock()
    for name, value in {
        "SoftTimeLimitExceeded": _Limit,
        "get_task_session": lambda: _Session(),
        "load_daily_lead_questions": lambda: {},
        "collect_all_played_fingerprints": AsyncMock(return_value={}),
        "load_owner_great_pairings": AsyncMock(return_value=None),
        "load_candidate_markets_for_writer": AsyncMock(return_value=([{"id": 1, "t": "Stars"}], {1: {"id": 1}})),
        "load_passed_writer_cards": AsyncMock(return_value=stored),
        "write_guess_daily_day": _write,
        "stage_written_daily_failure": stage,
    }.items():
        monkeypatch.setattr(guess_tasks, name, value)
    monkeypatch.setattr(
        "app.services.oddly_fun_reservation_reader.read_game_day_reservation", AsyncMock(return_value=None)
    )
    result = await guess_tasks._run_write_guess_daily_cards_once(
        now=datetime(2024, 1, 2, 3, 7, tzinfo=timezone.utc), day=DAY, client=object(), second_look_client=object()
    )
    assert result["terminal"] == "failed"
    assert seen["kept_cards"] == stored
    assert stage.await_args.kwargs["passed_cards"]["easy"] == [{"id": "old"}, {"id": "new"}]
    assert stage.await_args.kwargs["dropped_card_ids"] == {"repeat"}


def _sides_client(cards):
    """A model that plans every card it has, and writes what the call planned."""
    calls: list[dict] = []

    def _reply(**kwargs):
        calls.append(kwargs)
        payload = json.loads(kwargs["messages"][-1]["content"])
        if payload["stage"] == "choose":
            open_ids = {c["id"] for c in payload["candidates"]}
            system = json.dumps([kwargs.get("system"), kwargs["messages"][0]])
            asked = "TODAY ONLY: every" in system
            plan: dict[str, list] = {step: [] for step in payload["steps_needed"]}
            for card in cards:
                ids = writer._referenced_market_ids(card)
                if STEP_OF[card["kind"]] not in plan or not open_ids.issuperset(ids):
                    continue
                if card["prompt"] == LOW["prompt"] and not asked:
                    continue
                name = card["source"]["outcome_name"] if card["kind"] == "side" else None
                plan[STEP_OF[card["kind"]]].append({"kind": card["kind"], "market_ids": ids, "outcome_name": name})
            reply = {"plan": plan}
        else:
            planned = {mid for entry in payload["planned_cards"] for mid in entry["market_ids"]}
            fits = [c for c in cards if set(writer._referenced_market_ids(c)) <= planned]
            reply = {"cards": fits[: max(5, payload["count_requested"])]}
        return SimpleNamespace(
            content=[SimpleNamespace(text=json.dumps(reply))],
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(reply)))],
            usage=SimpleNamespace(input_tokens=10, output_tokens=10, prompt_tokens=10, completion_tokens=10),
        )

    return SimpleNamespace(
        messages=SimpleNamespace(create=_reply),
        chat=SimpleNamespace(completions=SimpleNamespace(create=_reply)),
        calls=calls,
    )


LOW = next(c for c in _sample_written_cards() if c["prompt"].startswith("Starship completes"))


def _one_sided_day() -> tuple[list[dict], dict]:
    """A day whose easy `side` cards are all likely, and the one unlikely card that was not planned."""
    steps, markets = _day_of_singles()
    for row in markets[BRIDGE]["outcomes"]:
        row["probability"] = 0.8 if row["name"] == "Yes" else 0.2
    steps["easy"] = [c for c in steps["easy"] if c["prompt"] != LOW["prompt"]]
    extra = [c for c in _by_step(_sample_written_cards())["easy"] if writer._cross_market_pair_ids(c)][1]
    return [*steps["easy"], extra, LOW, *steps["medium"], *steps["hard"]], markets


def _halves_of(cards, markets) -> set[str]:
    return {writer._side_half(c, markets, NOW) for c in cards if c["kind"] == "side"}


@pytest.mark.asyncio
async def test_easy_cards_all_on_one_side_of_50_bring_in_one_from_the_other():
    """Seen in #17057: 19 cards passed, and six retries in a row went to cards that could not fix the easy step."""
    cards, markets = _one_sided_day()
    entry, metrics, passed, client = await _one_try(cards, markets=markets, client=_sides_client(cards))
    assert entry is not None, metrics["rejections"]
    pack, _ = build_daily_pack(DAY, entry, markets, NOW)
    answers = [card["answer"] for card in pack["cards"][:5] if card["kind"] == "side"]
    assert min(answers) < 50 < max(answers)

    asked = [json.loads(c["messages"][-1]["content"]) for c in client.calls]
    fix = [p for p in asked if p["stage"] == "write" and [e["kind"] for e in p["planned_cards"]] == ["side"]]
    assert fix and fix[0]["planned_cards"][0]["market_ids"] == writer._referenced_market_ids(LOW)
    assert metrics["choose_calls"] == 2


@pytest.mark.asyncio
async def test_the_only_kept_card_from_its_side_of_50_is_never_the_one_left_out(monkeypatch):
    monkeypatch.setattr(writer, "_KEPT_CARDS_PER_STEP", 2)
    cards, markets = _one_sided_day()
    likely = [c for c in cards if c["kind"] == "side" and c["prompt"] != LOW["prompt"]]
    assert len(likely) == 3 and _halves_of(likely, markets) == {"above 50%"}
    _, metrics, passed, _ = await _one_try([], markets=markets, kept={"easy": [*likely, LOW]})
    assert metrics["kept_cards"] == 2
    assert {c["prompt"] for c in passed["easy"]} == {likely[0]["prompt"], LOW["prompt"]}


@pytest.mark.asyncio
async def test_a_try_that_starts_with_one_sided_kept_cards_plans_the_other_side_first():
    cards, markets = _one_sided_day()
    likely = [c for c in cards if c["kind"] == "side" and c["prompt"] != LOW["prompt"]]
    entry, metrics, _, client = await _one_try(
        cards, markets=markets, kept={"easy": [{**c, "id": f"w_e_{i}"} for i, c in enumerate(likely)]},
        client=_sides_client(cards),
    )
    assert metrics["kept_cards"] == 3 and metrics["choose_calls"] == 1
    first = client.calls[0]
    assert "42% or lower in that candidate" in json.dumps([first.get("system"), first["messages"][0]])
    assert entry is not None, metrics["rejections"]
