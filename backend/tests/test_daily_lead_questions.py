"""A card picked by hand for a day leads that day's Daily, at live prices or not at all."""

from __future__ import annotations

import copy
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.llm_request import MemoryBudgetLedger, set_ledger
from app.tasks import guess_daily as guess_tasks
from app.utils import guess_daily_lead_questions as leads
from app.utils import guess_daily_writer as writer
from app.utils.guess_daily import LONGEST_LINE, build_daily_pack, versus_prompt_is_valid
from app.utils.guess_sheet_v3_pairings import DAILY_MAX_TWO_MARKET_CARDS
from tests.test_daily_two_worlds_opener import (
    BRIDGE,
    CUBS,
    DAY,
    DODGERS,
    NOW,
    OPENAI,
    SPURS,
    _day_with_pair,
    _dodgers_spurs,
    _markets,
    _pair_card,
)
from tests.test_guess_daily_writer_14482 import (
    _fake_openai_client,
    _market_details_for_sample,
    _sample_written_cards,
)


@pytest.fixture(autouse=True)
def _memory_budget():
    set_ledger(MemoryBudgetLedger())
    yield
    set_ledger(None)


def _lead() -> dict:
    card = _pair_card(
        CUBS,
        OPENAI,
        ("Cubs win the 2024 World Series", "OpenAI files for bankruptcy in 2024"),
        "The World Series ends in November 2024. The filing window closes December 31, 2024.",
    )
    del card["id"]
    return card


def _refusal(markets, **kwargs):
    return leads.lead_question_refusal(_lead(), day=DAY, market_details=markets, reference_time=NOW, **kwargs)


def test_a_fresh_lead_with_a_clear_gap_can_play():
    assert _refusal(_markets()) is None


def test_a_lead_is_refused_when_its_price_is_old_settled_close_or_gone():
    old = _markets()
    old[CUBS]["outcomes"][0]["last_updated"] = (NOW - timedelta(days=20)).isoformat()
    assert _refusal(old).startswith("stale_last_updated")

    settled = _markets()
    settled[OPENAI]["outcomes"][0]["is_winner"] = True
    assert _refusal(settled).startswith("outcome_settled")

    close = _markets()
    close[OPENAI]["outcomes"][0].update(probability=0.17, rendered_percent=17)
    assert _refusal(close).startswith("versus_gap")

    assert _refusal({}).startswith("market_not_playable")
    assert _refusal(_markets(), played_fps={writer.card_claim_fingerprint(_lead())}) == "already_played_card"


def test_a_lead_needs_no_shared_story_but_keeps_the_other_pair_rules():
    card = {**_lead(), "context": "Neither has anything to do with the other."}
    for option, short in zip(card["options"], ("Cubs win it all", "OpenAI goes bankrupt")):
        option.update(label=short, short=short)

    def refusal(**event_dates):
        return leads.lead_question_refusal(
            {**card, **event_dates}, day=DAY, market_details=_markets(), reference_time=NOW
        )

    assert refusal() == "R01:pair_deadline_difference_hidden"
    # The markets really close together, so there is no difference to state.
    assert refusal(event_dates={str(OPENAI): "2024-11-05", str(CUBS): "2024-11-05"}) is None


def test_the_event_dates_stay_out_of_the_card():
    assert leads.lead_card_for_writer({**_lead(), "event_dates": {str(CUBS): "2024-11-02"}}) == _lead()


def test_a_later_days_markets_are_held_back_until_that_day():
    by_day = {DAY: _lead(), DAY + timedelta(days=1): _dodgers_spurs()}
    assert leads.markets_held_for_other_days(by_day, DAY - timedelta(days=1)) == {CUBS, OPENAI, DODGERS, SPURS}
    assert leads.markets_held_for_other_days(by_day, DAY) == {DODGERS, SPURS}
    assert leads.markets_held_for_other_days(by_day, DAY + timedelta(days=1)) == set()


def test_a_missing_or_broken_file_means_no_lead(tmp_path):
    path = tmp_path / "leads.json"
    assert leads.load_daily_lead_questions(path) == {}
    for text in ("{", "[]", '{"days": {"not a day": {}}}'):
        path.write_text(text, encoding="utf-8")
        assert leads.load_daily_lead_questions(path) == {}
    path.write_text(json.dumps({"days": {DAY.isoformat(): _lead()}}), encoding="utf-8")
    assert leads.load_daily_lead_questions(path) == {DAY: _lead()}


@pytest.mark.parametrize("max_pairs", [DAILY_MAX_TWO_MARKET_CARDS, 2])
def test_the_chosen_card_leads_over_another_two_worlds_pair(max_pairs):
    by_step, markets = _day_with_pair()
    chosen = {**_lead(), "id": "chosen"}
    # One pair a day leaves the sample a single short, so it gets one more.
    single = {**copy.deepcopy(by_step["easy"][0]), "id": "single", "topic": "Odd stuff"}
    single.update(prompt="North Bridge holds a parade", short="A parade at North Bridge", context="It runs in spring.")
    single["source"] = {"market_id": BRIDGE, "outcome_name": "Yes"}
    by_step["easy"] += [single, chosen]
    entry = writer._assemble_day_entry(
        by_step,
        day_pt=DAY,
        market_details=markets,
        reference_time=NOW,
        max_daily_pairs=max_pairs,
        lead_card_id="chosen",
    )
    pack, _ = build_daily_pack(DAY, entry, markets, NOW)
    assert pack["cards"][0]["id"] == "chosen"


@pytest.mark.asyncio
async def test_the_writer_writes_the_other_cards_around_the_lead():
    markets = {**_market_details_for_sample(NOW), **_markets()}
    cards = _sample_written_cards()
    candidates = [
        {"id": mid, "t": "Sports", "q": detail["name"], "end": None,
         "o": [[row["name"], round(row["probability"] * 100)] for row in detail["outcomes"]]}
        for mid, detail in markets.items()
    ]
    client = _fake_openai_client(cards)
    entry, _metrics = await writer.write_guess_daily_day(
        target_day=DAY,
        candidates=candidates,
        market_details=markets,
        played_fps=set(),
        reference_time=NOW,
        client=client,
        second_look_enabled=False,
        today=NOW.date(),
        lead_card=_lead(),
    )
    assert entry is not None
    assert entry["step_cards"]["easy"][0]["options"] == _lead()["options"]
    choose = json.loads(client.calls[0]["messages"][-1]["content"])
    assert not {c["id"] for c in choose["candidates"]} & {CUBS, OPENAI}
    assert {CUBS, OPENAI} <= set(choose["already_accepted_market_ids"])


def _system_text(call) -> str:
    """The instructions of a call, whichever way the provider takes them."""
    return json.dumps([call.get("system"), call["messages"][0]], ensure_ascii=False)


def _planning_client(cards, bonus_single):
    """A model that plans two-market cards unless told not to, and writes only what was planned."""
    calls: list[dict] = []
    by_kind = {"side": "easy", "versus": "easy", "four": "medium", "leader": "medium", "chance": "hard"}

    def _reply(**kwargs):
        calls.append(kwargs)
        system, payload = _system_text(kwargs), json.loads(kwargs["messages"][-1]["content"])
        if payload["stage"] == "choose":
            no_pairs = "Plan NO two-market entries" in system
            plan: dict[str, list] = {"easy": [], "medium": [], "hard": []}
            for card in cards + ([bonus_single] if no_pairs else []):
                if no_pairs and writer._cross_market_pair_ids(card) is not None:
                    continue
                market_ids = writer._referenced_market_ids(card)
                plan[by_kind[card["kind"]]].append({"kind": card["kind"], "market_ids": market_ids})
            reply = {"plan": plan}
        else:
            planned = {mid for entry in payload["planned_cards"] for mid in entry["market_ids"]}
            reply = {"cards": [c for c in [*cards, bonus_single] if set(writer._referenced_market_ids(c)) <= planned]}
        message = SimpleNamespace(content=json.dumps(reply))
        return SimpleNamespace(
            content=[SimpleNamespace(text=json.dumps(reply))],
            choices=[SimpleNamespace(message=message)],
            usage=SimpleNamespace(input_tokens=10, output_tokens=10, prompt_tokens=10, completion_tokens=10),
        )

    return SimpleNamespace(
        messages=SimpleNamespace(create=_reply),
        chat=SimpleNamespace(completions=SimpleNamespace(create=_reply)),
        calls=calls,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("obeys", [True, False])
async def test_a_two_market_lead_leaves_no_room_for_a_second_pair(obeys):
    """#17057: the lead held the day's one pair, and another pair was counted as an easy card."""
    markets = {**_market_details_for_sample(NOW), **_markets()}
    single = {
        "kind": "side", "topic": "Odd stuff", "emoji": "🌉", "extras": ["🎉", "🎺"],
        "prompt": "North Bridge holds a parade", "short": "A parade at North Bridge",
        "context": "North Bridge closes November 5, 2024.",
        "source": {"market_id": BRIDGE, "outcome_name": "Yes"},
    }
    cards = _sample_written_cards()
    assert any(writer._cross_market_pair_ids(card) for card in cards)
    client = _planning_client(cards, single)
    if not obeys:
        # It plans and writes the pairs anyway. The door turns them away, so they never count.
        client = _fake_openai_client([*cards, single])
    candidates = [
        {"id": mid, "t": "Sports", "q": detail["name"], "end": None,
         "o": [[row["name"], round(row["probability"] * 100)] for row in detail["outcomes"]]}
        for mid, detail in markets.items()
    ]
    entry, metrics = await writer.write_guess_daily_day(
        target_day=DAY,
        candidates=candidates,
        market_details=markets,
        played_fps=set(),
        reference_time=NOW,
        client=client,
        second_look_enabled=False,
        today=NOW.date(),
        max_calls=3,
        max_daily_pairs=DAILY_MAX_TWO_MARKET_CARDS,
        lead_card=_lead(),
    )
    assert entry is not None, metrics["rejections"]
    easy = [*entry["step_cards"]["easy"], *entry["spares"]["easy"]]
    assert [c["options"] for c in easy if writer._cross_market_pair_ids(c)] == [_lead()["options"]]
    pack, _ = build_daily_pack(DAY, entry, markets, NOW)
    assert {opt["label"] for opt in pack["cards"][0]["options"]} == {opt["label"] for opt in _lead()["options"]}
    choose = json.loads(client.calls[0]["messages"][-1]["content"])
    assert "suggested_easy_versus_pairs" not in choose
    written = {json.loads(c["messages"][-1]["content"]).get("step"): _system_text(c) for c in client.calls}
    assert "Write NO two-market cards" in written["easy"]
    assert all("Write NO two-market cards" not in text for step, text in written.items() if step != "easy")


@pytest.mark.asyncio
async def test_a_day_with_no_lead_is_still_asked_for_its_one_pair():
    markets = {**_market_details_for_sample(NOW), **_markets()}
    client = _fake_openai_client(_sample_written_cards())
    await writer.write_guess_daily_day(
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
        second_look_enabled=False,
        today=NOW.date(),
        max_daily_pairs=DAILY_MAX_TWO_MARKET_CARDS,
    )
    assert client.calls and all("TODAY ONLY" not in _system_text(call) for call in client.calls)


def _patch_job(monkeypatch, by_day, lead_markets):
    captured: dict = {}

    class _Db:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    async def _write(**kwargs):
        captured.update(kwargs)
        return None, {"stopped_reason": "test_stop"}

    monkeypatch.setattr(guess_tasks, "get_task_session", lambda: _Db())
    monkeypatch.setattr(guess_tasks, "load_daily_lead_questions", lambda: by_day)
    monkeypatch.setattr(guess_tasks, "load_site_market_details", AsyncMock(return_value=lead_markets))
    monkeypatch.setattr(guess_tasks, "collect_all_played_fingerprints", AsyncMock(return_value={}))
    monkeypatch.setattr(guess_tasks, "load_owner_great_pairings", AsyncMock(return_value=None))
    monkeypatch.setattr(
        "app.services.oddly_fun_reservation_reader.read_game_day_reservation", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        guess_tasks,
        "load_candidate_markets_for_writer",
        AsyncMock(return_value=([{"id": DODGERS, "t": "Sports"}, {"id": 1, "t": "Stars"}], {1: {"id": 1}})),
    )
    monkeypatch.setattr(guess_tasks, "write_guess_daily_day", _write)
    monkeypatch.setattr(guess_tasks, "stage_written_daily_failure", AsyncMock())
    return captured


async def _run_job():
    return await guess_tasks._run_write_guess_daily_cards_once(
        now=NOW, day=DAY, client=object(), second_look_client=object()
    )


@pytest.mark.asyncio
async def test_the_job_hands_the_days_lead_to_the_writer(monkeypatch):
    dated = {**_lead(), "event_dates": {str(CUBS): "2024-11-05"}}
    captured = _patch_job(monkeypatch, {DAY: dated, DAY + timedelta(days=1): _dodgers_spurs()}, _markets())
    result = await _run_job()
    assert captured["lead_card"] == _lead()
    assert {1, CUBS, OPENAI} <= set(captured["market_details"])
    assert [c["id"] for c in captured["candidates"]] == [1]
    assert "lead_question_refused" not in result


@pytest.mark.asyncio
async def test_the_job_writes_the_usual_day_when_the_lead_cannot_play(monkeypatch):
    captured = _patch_job(monkeypatch, {DAY: _lead()}, {})
    result = await _run_job()
    assert captured["lead_card"] is None
    assert result["lead_question_refused"].startswith("market_not_playable")


@pytest.mark.asyncio
async def test_a_day_with_no_lead_loads_nothing_more(monkeypatch):
    captured = _patch_job(monkeypatch, {}, {})
    await _run_job()
    assert captured["lead_card"] is None
    assert [c["id"] for c in captured["candidates"]] == [DODGERS, 1]
    guess_tasks.load_site_market_details.assert_not_awaited()


def test_every_checked_in_lead_question_is_a_playable_shape():
    raw = json.loads(leads.LEAD_QUESTIONS_PATH.read_text(encoding="utf-8"))
    by_day = leads.load_daily_lead_questions()
    assert len(by_day) == len(raw["days"])
    markets_seen: set[int] = set()
    for day, card in by_day.items():
        assert isinstance(day, date)
        assert card["kind"] == "versus" and versus_prompt_is_valid(card["prompt"])
        assert card["topic"] in writer.ALLOWED_TOPICS and card["emoji"] and card["context"]
        assert len(card["short"]) <= LONGEST_LINE
        options = card["options"]
        assert len(options) == 2
        for opt in options:
            assert opt["outcome_name"] and opt["label"] and opt["short"] and opt["emoji"]
            assert not writer.has_banned_reader_language(f"{opt['label']} {opt['short']}")
        assert not writer.has_banned_reader_language(f"{card['short']} {card['context']}")
        market_ids = leads.lead_question_market_ids(card)
        for market_id, event_date in (card.get("event_dates") or {}).items():
            assert int(market_id) in market_ids and date.fromisoformat(event_date) > day
        assert len(market_ids) == 2 and not market_ids & markets_seen
        markets_seen |= market_ids
