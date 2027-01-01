"""#15070: the writers' countable rules are counted over every Daily day.

A day written by hand passes through this file on its way in: a day in
``daily_schedule.json`` that breaks a rule fails here with its day, slot and rule. A day
from the nightly writer or from the stock is counted the evening before it is served.
"""

from __future__ import annotations

import copy
import re
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.utils import guess_daily_precheck as precheck
from app.utils.guess_daily import load_daily_schedule
from app.utils.guess_day_rules import _card_subject_keys, day_rule_faults
from app.utils.guess_rodeo_rules import has_context_lean_language

BRIEF = Path(__file__).resolve().parents[1] / "data" / "guess" / "writer_brief.md"
#: The brief got its last countable rule on Dec 9 2026; the first day written after that
#: and never touched up is Dec 17. Earlier days are played and stay as they were.
IN_FORCE_FROM = date(2026, 12, 17)


def test_daily_reexports_the_shared_leader_phrases():
    from app.utils import guess_daily, guess_day_rules

    assert guess_daily.LEADER_PROMPT_ACCEPTED_PHRASES is guess_day_rules.LEADER_PROMPT_ACCEPTED_PHRASES


def _card(slot: str, kind: str, topic: str, prompt: str, **more) -> dict:
    number = "emh".index(slot[0]) * 5 + int(slot[1:])
    card = {
        "id": slot,
        "kind": kind,
        "topic": topic,
        "prompt": prompt,
        "short": prompt,
        "context": "Decided by the end of the season.",
        "emoji": "🎯",
    }
    if kind in ("side", "four", "chance"):
        card["source"] = {"market_id": 900 + number, "outcome_name": "Yes"}
    return {**card, **more}


def _options(first: int, *labels: str) -> list[dict]:
    return [
        {"label": label, "short": label, "market_id": first + i, "outcome_name": label}
        for i, label in enumerate(labels)
    ]


@pytest.fixture
def day() -> dict:
    """A made-up day that keeps every rule, with two cards from one league and one show."""
    return {
        "step_cards": {
            "easy": [
                _card("e1", "side", "Sports", "The Bears win their next game"),
                _card(
                    "e2",
                    "versus",
                    "Stars",
                    "Which is more likely?",
                    options=_options(700, "Otterfield", "Larkmere"),
                ),
                _card("e3", "side", "Odd stuff", "It snows in Ashport in July"),
                _card("e4", "side", "Stars", "Otto Lantern wins an Oscar"),
                _card("e5", "side", "Odd stuff", "A comet can be seen from Cedar Hill"),
            ],
            "medium": [
                _card("m1", "four", "Sports", "A team from the NFL plays abroad"),
                _card(
                    "m2",
                    "leader",
                    "Stars",
                    "Which of these films is most likely to win the top Oscar?",
                    market_id=800,
                    options=_options(
                        800, "Tidewater", "Copperline", "Marigold", "Saltmarsh"
                    ),
                ),
                _card("m3", "four", "Odd stuff", "The longest train runs again"),
                _card("m4", "four", "Sports", "The Lakers finish above their rivals"),
                _card("m5", "four", "Stars", "Mina Brook wins a Grammy"),
            ],
            "hard": [
                _card("h1", "chance", "Sports", "The Yankees sign a new pitcher"),
                _card("h2", "chance", "Stars", "The accordion song tops the chart"),
                _card("h3", "chance", "Odd stuff", "The old bridge opens again"),
                _card("h4", "chance", "Sports", "The Red Wings reach the final"),
                _card("h5", "chance", "Odd stuff", "A whale is seen in the Mill River"),
            ],
        },
        "spares": {"easy": [], "medium": [], "hard": []},
    }


def _slot(day: dict, slot: str) -> dict:
    return next(
        card
        for cards in day["step_cards"].values()
        for card in cards
        if card["id"] == slot
    )


def test_a_day_that_keeps_every_rule_passes(day):
    assert day_rule_faults(day) == []


@pytest.mark.parametrize("leg", [0, 1])
@pytest.mark.parametrize("source_only", [False, True])
def test_exact_selected_name_on_either_leg_of_one_market(day, leg, source_only):
    side = _slot(day, "e1")
    if not source_only:
        side.update(prompt="Will Larkvale host the race?", short="Race in Larkvale")
    side["source"]["outcome_name"] = "Larkvale"
    pair = _slot(day, "e2")
    choices = pair["options"]
    for choice in choices:
        choice["market_id"] = 700
    details = {
        700: {
            "name": "Which town wins?",
            "outcomes": [{"name": name} for name in ("Otterfield", "Larkmere", "Larkvale")],
        },
        901: {"name": "Where will the race be held?"},
    }
    # Neither the other outcome in the market nor a shared prefix counts.
    assert day_rule_faults(day, details) == []
    choices[leg].update(outcome_name="Larkvale", label="Larkvale", short="Larkvale")
    assert day_rule_faults(day, details) == ["same_subject_twice:e1,e2"]


@pytest.mark.parametrize("outcome", ["Yes", "Other", "March", "Under", "Larkvale wins"])
def test_only_an_exact_name_can_bypass_the_sentence_start_filter(day, outcome):
    _slot(day, "e1")["prompt"] = "The race moves to Larkvale"
    pair = _slot(day, "e2")
    pair["options"][0]["outcome_name"] = outcome
    assert not _card_subject_keys(pair) & {"yes", "other", "march", "under", "larkvale"}
    assert day_rule_faults(day) == []


@pytest.mark.parametrize(
    ("slot", "second"),
    [
        ("e2", "Apple's parade"),
        ("e3", "Apple’s parade ends at noon"),
        ("m1", "Apple Inc. sponsors a kite race"),
        ("m2", "Apple"),
        ("h5", "Apple hosts a picnic"),
    ],
)
def test_single_subject_cannot_return_in_any_kind_or_step(day, slot, second):
    _slot(day, "e1")["prompt"] = "Will Apple host a puppet show?"
    card = _slot(day, slot)
    if card["kind"] in {"versus", "leader"}:
        card["options"][-1]["outcome_name"] = second
    else:
        card["prompt"] = second
    assert day_rule_faults(day) == [f"same_subject_twice:e1,{slot}"]


@pytest.mark.parametrize(
    "name", ["Nvidia", "Tesla", "Bitcoin", "OpenAI", "SpaceX", "Beyoncé", "Zendaya"]
)
def test_initial_possessive_and_selected_source_outcome_match(day, name):
    _slot(day, "e1")["short"] = f"{name}’s parade"
    _slot(day, "h5")["source"]["outcome_name"] = name
    assert day_rule_faults(day) == ["same_subject_twice:e1,h5"]


@pytest.mark.parametrize(
    "detail",
    [
        {"name": "Will Apple sponsor the parade?"},
        {"name": "Apple: next parade"},
        {"primary_entity": "Apple Inc."},
        {"market_metadata": {"subject_entity": {"name": "apple"}}},
        {"ticker": "AAPL"},
        {"market_metadata": {"ticker": "KXAAPL-30DEC"}},
    ],
)
def test_second_leg_can_name_the_subject_only_in_its_market(day, detail):
    _slot(day, "e1")["prompt"] = "Apple hosts a kite festival"
    assert day_rule_faults(day, {701: detail}) == ["same_subject_twice:e1,e2"]


@pytest.mark.parametrize(
    ("title", "ticker"),
    [
        ("Google", "NASDAQ:GOOGL"),
        ("Nvidia", "NVDA-30DEC"),
        ("Bitcoin", "KXBTC-30DEC"),
        ("MSFT", "MSFT"),
    ],
)
def test_only_complete_ticker_roots_link_to_the_issuer(day, title, ticker):
    _slot(day, "e1")["prompt"] = f"{title} sponsors a parade"
    assert day_rule_faults(day, {915: {"ticker": ticker}}) == ["same_subject_twice:e1,h5"]
    assert day_rule_faults(day, {915: {"ticker": "KXBTCX-30DEC"}}) == []


def test_calendar_verb_unit_and_league_headers_are_never_subjects():
    text = "Will AI or CPI rise in Q4? Which CEO announces an IPO before January?"
    assert not _card_subject_keys({"prompt": text, "short": "Over 20 USD on Friday"})
    assert not _card_subject_keys({"prompt": "Does the NFL MVP play in the Super Bowl?"})


def test_unlisted_proper_names_need_mid_sentence_or_entity_evidence(day):
    _slot(day, "e1")["prompt"] = "Will Norway enter the drawing?"
    _slot(day, "h5")["prompt"] = "A ferry reaches Norway’s coast"
    assert day_rule_faults(day) == ["same_subject_twice:e1,h5"]
    assert _card_subject_keys({"prompt": "The train arrives in Zürich"}) == {"zürich"}
    for prefix in ("", "An update. ", "Why? ", "Now! ", "Vote: ", "A — ", "A – ", "A - "):
        assert not _card_subject_keys({"prompt": prefix + "Results arrive soon"})


def test_common_headers_and_unselected_outcomes_leave_all_fifteen_slots(day):
    for slot, text in (
        ("e1", "Will the bridge reopen on Monday?"),
        ("e3", "Will the park reopen on Monday?"),
        ("m1", "Before March the train runs again"),
        ("m3", "Before March a ship arrives"),
        ("m4", "Over 50% vote yes in Q1"),
        ("m5", "Over 50% travel in Q1"),
        ("h1", "Will U.S. GDP rise after the IPO?"),
        ("h2", "Will U.S. GDP fall before the IPO?"),
        ("h3", "Will Robin Birch lead the race?"),
        ("h4", "Will Robin Grove open the fair?"),
    ):
        _slot(day, slot).update(prompt=text, short=text)
    details = {
        mid: {"name": "Pro Football: MVP", "outcomes": [{"name": "Apple"}]}
        for mid in (901, 903)
    }
    assert day_rule_faults(day, details) == []


@pytest.mark.parametrize(
    ("slot", "change", "fault"),
    [
        # 1. No more than two from one league or one awards show, by name or by team.
        (
            "h3",
            {"topic": "Sports", "prompt": "The Packers sell out every seat"},
            "more_than_two_from_one_league_or_show:e1,m1,h3",
        ),
        (
            "m5",
            {"prompt": "Vera Finch hosts the Oscars"},
            "more_than_two_from_one_league_or_show:e4,m2,m5",
        ),
        # 2. A pick-the-leader question asks which is most likely (ruling 714).
        (
            "m2",
            {"prompt": "Which of these films wins the top prize?"},
            "leader_question_in_the_wrong_form:m2",
        ),
        # 3. A line never says what people expect.
        (
            "h5",
            {"context": "Few think the river is deep enough."},
            "line_tells_what_people_expect:h5",
        ),
        # 4. A line that names one choice names all of them.
        (
            "e2",
            {"context": "Otterfield has hosted it four times."},
            "line_names_some_choices_only:e2",
        ),
        # 5. No subject twice: one market, or one name, on two cards.
        (
            "h3",
            {"source": {"market_id": 906, "outcome_name": "No"}},
            "same_subject_twice:m1,h3",
        ),
        (
            "h2",
            {"prompt": "Otto Lantern records a song", "short": "Otto Lantern sings"},
            "same_subject_twice:e4,h2",
        ),
    ],
)
def test_each_broken_rule_is_named_with_its_slots(day, slot, change, fault):
    _slot(day, slot).update(change)
    assert day_rule_faults(day) == [fault]


def test_at_most_three_awards_show_cards_all_shows_together(day):
    _slot(day, "h2")["prompt"] = "Vera Finch wins an Emmy"
    assert day_rule_faults(day) == ["more_than_three_of_one_kind:e4,m2,m5,h2"]


def test_a_line_that_names_all_choices_or_none_passes(day):
    _slot(day, "e2")["context"] = "Otterfield and Larkmere have both hosted it."
    assert day_rule_faults(day) == []


def test_a_word_that_only_looks_like_a_team_is_no_league(day):
    _slot(day, "h3").update(topic="Sports", prompt="Two bears cross the finish line")
    _slot(day, "h5").update(prompt="Saints Day falls on a Sunday")
    assert day_rule_faults(day) == []


def test_every_word_the_brief_forbids_in_a_line_is_refused():
    line = re.search(
        r"never a report of what people expect\.\*\* Never: ([^.]+)\.",
        BRIEF.read_text(encoding="utf-8"),
    )
    words = [word.strip() for word in line.group(1).split(",")]
    assert len(words) >= 14
    missed = [
        word for word in words if not has_context_lean_language(f"It is {word} here.")
    ]
    assert missed == []
    assert not has_context_lean_language("A crowded field of twelve, done by June.")


def test_every_scheduled_day_keeps_the_rules():
    days = load_daily_schedule()["days"]
    broken = {
        key: faults
        for key, entry in sorted(days.items())
        if date.fromisoformat(key) >= IN_FORCE_FROM
        and (faults := day_rule_faults(entry))
    }
    assert (
        not broken
    ), f"Scheduled days that break the writers' rules (day: rule:slots): {broken}"
    # The count has teeth: days written before the rules are caught.
    assert day_rule_faults(days["2026-12-03"]) and day_rule_faults(days["2026-11-28"])


# "with five games left", "the year has about a month left": true on one day only.
_COUNTDOWN = re.compile(
    r"\b(?:days?|weeks?|months?|games?)\s+(?:left|remaining|to go)\b", re.IGNORECASE
)


def _countdowns(text: str) -> list[str]:
    """Sentences that say how much time is left without the date they were true on."""
    return [
        line
        for line in re.split(r"(?<=[.!?])\s+", text)
        if _COUNTDOWN.search(line) and not re.search(r"\bas of\b", line, re.IGNORECASE)
    ]


def test_a_stored_card_never_counts_down_the_days():
    """A stored card is dealt again weeks later, in the Daily and in Rodeo (#15273)."""
    stale = [
        (key, card["id"], line)
        for key, entry in sorted(load_daily_schedule()["days"].items())
        for bucket in ("step_cards", "spares")
        for cards in (entry.get(bucket) or {}).values()
        for card in cards
        for line in _countdowns(str(card.get("context") or ""))
    ]
    assert not stale, f"Stored cards that are wrong on any later day: {stale}"
    # The check has teeth, and a dated count is fine.
    assert _countdowns("It snowed in May. The year has about a month left.") == [
        "The year has about a month left."
    ]
    assert _countdowns("The team is 11-1 with five games left.")
    assert not _countdowns("He had 1,377 yards, as of December 7, with five games left.")


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["schedule", "written_draft", "stock_bank"])
async def test_the_evening_check_counts_the_set_that_will_be_served(
    day, monkeypatch, caplog, source
):
    """Whoever wrote the day: by hand, by the nightly writer, or taken from the stock."""
    secret = "The Packers sell out every seat"
    broken = copy.deepcopy(day)
    _slot(broken, "h3").update(topic="Sports", prompt=secret)
    target = date(2027, 1, 15)
    evening = datetime(2027, 1, 15, 3, 25, tzinfo=timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return evening.astimezone(tz)

    monkeypatch.setattr(precheck, "datetime", Clock)
    filed: list[dict] = []
    monkeypatch.setattr(
        "app.tasks.sentinel_filing.reconcile_issue", lambda **kw: filed.append(kw) or {}
    )
    monkeypatch.setattr(precheck, "build_daily_pack", lambda *a, **k: {"cards": []})
    monkeypatch.setattr(precheck, "_build_stock_pack", AsyncMock(return_value=({"cards": []}, [])))
    monkeypatch.setattr(precheck, "_step_summary", lambda *a, **k: {})
    monkeypatch.setattr(
        precheck, "synthesize_daily_schedule_day", lambda *a, **k: broken
    )
    monkeypatch.setattr(
        precheck, "_recent_frozen_bank_fps", AsyncMock(return_value=set())
    )
    draft = MagicMock(pack_json={"status": "draft", "draft_day_entry": broken})
    db = MagicMock(
        scalar=AsyncMock(return_value=draft if source == "written_draft" else None)
    )

    with caplog.at_level("WARNING", logger=precheck.logger.name):
        result = await precheck.precheck_tomorrow_daily_pack(
            db,
            target_day=target,
            now_utc=evening,
            schedule={
                "days": {target.isoformat(): broken} if source == "schedule" else {}
            },
            market_details={},
        )

    fault = "more_than_two_from_one_league_or_show:e1,m1,h3"
    assert result["rule_faults"] == [fault]
    assert any(
        fault in record.getMessage() and source in record.getMessage()
        for record in caplog.records
    )
    # Slots and rules only: never a card's words or its league, in the log or in a filed issue.
    assert secret not in caplog.text + str(filed)
    assert "nfl" not in (caplog.text + str(filed)).lower()
    if source == "stock_bank":
        assert f"- `{fault}`" in filed[0]["body"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("the_writers_set_builds", "counted"),
    [(True, "written_draft"), (False, "stock_bank")],
)
async def test_behind_a_day_that_fails_the_set_midnight_takes_is_counted(
    day, monkeypatch, the_writers_set_builds, counted
):
    by_hand, by_the_writer, stock = (copy.deepcopy(day) for _ in range(3))
    _slot(by_the_writer, "h3").update(topic="Sports", prompt="The Packers win at home")
    _slot(stock, "h2")["prompt"] = "Vera Finch wins an Emmy"
    names = {"written_draft": by_the_writer, "stock_bank": stock}

    def build(_day, entry, *_a):
        if entry == by_hand or (entry == by_the_writer and not the_writers_set_builds):
            raise precheck.GuessEditionUnavailableError("made-up")
        return {"cards": []}

    monkeypatch.setattr(precheck, "build_daily_pack", build)
    monkeypatch.setattr(precheck, "_step_summary", lambda *a, **k: {})
    monkeypatch.setattr(
        precheck, "_collect_bank_resolution_report", lambda *a, **k: ([], {})
    )
    monkeypatch.setattr(
        precheck, "synthesize_daily_schedule_day", lambda *a, **k: stock
    )
    monkeypatch.setattr(
        precheck, "_recent_frozen_bank_fps", AsyncMock(return_value=set())
    )
    monkeypatch.setattr(precheck, "_build_stock_pack", AsyncMock(return_value=({"cards": []}, [])))
    draft = MagicMock(pack_json={"status": "draft", "draft_day_entry": by_the_writer})
    result = await precheck.precheck_tomorrow_daily_pack(
        MagicMock(scalar=AsyncMock(return_value=draft)),
        target_day=date(2027, 1, 15),
        now_utc=datetime(2027, 1, 15, 3, 25, tzinfo=timezone.utc),
        schedule={"days": {"2027-01-15": by_hand}},
        market_details={},
        file_issues=False,
    )
    assert result["red"] is True and result["fallback_ready"] is True
    assert result["rule_faults"] == day_rule_faults(names[counted]) != []


@pytest.mark.asyncio
async def test_a_count_that_fails_never_costs_the_live_market_check(day, monkeypatch):
    def _boom(*_a, **_k):
        raise ValueError("made-up")

    monkeypatch.setattr(precheck, "day_rule_faults", _boom)
    assert precheck._broken_day_rules("2027-01-15", "schedule", day, {}) == []
