"""Regression tests per failure class for #14989 (Daily nightly writer instructions + fixed-rule door)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils.guess_daily_writer import (
    _assemble_day_entry,
    _build_writer_messages,
    filter_candidate_pool_for_day,
    has_context_lean_language,
    is_disallowed_daily_subject,
    validate_written_card,
    write_guess_daily_day,
)
from tests.test_guess_daily_writer_14482 import (
    _detail_for,
    _market_details_for_sample,
    _plan_from_cards,
    _sample_written_cards,
)


def _fixed_now() -> datetime:
    return datetime.now(timezone.utc).replace(hour=3, minute=0, second=0, microsecond=0)


_LEAN_PHRASES = (
    "He is the clear favorite this week.",
    "This side is heavily favored entering Sunday.",
    "Viewed as the front-runner after qualifying.",
    "Listed as the clear frontrunner all month.",
    "Seen as the likely winner of the match.",
    "Considered unlikely after two early losses.",
    "Expected to clear the qualifying mark easily.",
    "Currently leads the standings by three points.",
    "Leading the field heading into the final round.",
    "Named the top pick by three panels.",
    "Still viewed as a long shot in a deep field.",
    "Few think the record falls before summer.",
    "Most think the streak continues through May.",
    "Most expect an announcement before Friday.",
    "Treated as a lock to finish inside the top four.",
)


@pytest.mark.parametrize("lean_line", _LEAN_PHRASES)
def test_context_lean_words_are_turned_away_at_the_door_14989(lean_line: str):
    now = _fixed_now()
    details = _market_details_for_sample(now)
    cards = _sample_written_cards()

    assert has_context_lean_language(lean_line)
    bad_card = dict(cards[0], context=lean_line)
    reasons: list[str] = []
    assert not validate_written_card(
        bad_card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=(now.date() + timedelta(days=1)).isoformat(),
        played_fps=set(),
        reasons_out=reasons,
    )
    assert reasons == ["context_gives_away_lean"]


def test_neutral_context_passes_even_when_leader_prompt_asks_who_leads_14989():
    now = _fixed_now()
    details = _market_details_for_sample(now)
    cards = _sample_written_cards()
    leader_card = next(c for c in cards if c["kind"] == "leader")
    assert "leads" in leader_card["prompt"].casefold()

    reasons: list[str] = []
    assert validate_written_card(
        leader_card,
        expected_step="medium",
        market_details=details,
        reference_time=now,
        day_seed=(now.date() + timedelta(days=1)).isoformat(),
        played_fps=set(),
        reasons_out=reasons,
    ), reasons


def test_leader_and_versus_context_naming_only_one_option_is_turned_away_14989():
    now = _fixed_now()
    details = _market_details_for_sample(now)
    details[900002]["description"] = "Dune holds nine technical guild nods."
    details[900003]["description"] = "Severance holds seven television guild nods."
    cards = _sample_written_cards()

    versus_card = dict(next(c for c in cards if c["kind"] == "versus"))
    bad_versus = dict(versus_card, context="Dune swept the technical guild trophies last month.")
    r_vs: list[str] = []
    assert not validate_written_card(
        bad_versus,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=(now.date() + timedelta(days=1)).isoformat(),
        played_fps=set(),
        reasons_out=r_vs,
    )
    assert r_vs == ["context_names_partial_options"]

    # Naming BOTH options cleanly with a neutral fact passes.
    good_versus = dict(
        versus_card,
        context="Dune holds nine technical guild nods while Severance holds seven television guild nods.",
    )
    assert validate_written_card(
        good_versus,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=(now.date() + timedelta(days=1)).isoformat(),
        played_fps=set(),
    )

    leader_card = dict(next(c for c in cards if c["kind"] == "leader"))
    bad_leader = dict(leader_card, context="AlphaCell published new factory pack figures last week.")
    r_ld: list[str] = []
    assert not validate_written_card(
        bad_leader,
        expected_step="medium",
        market_details=details,
        reference_time=now,
        day_seed=(now.date() + timedelta(days=1)).isoformat(),
        played_fps=set(),
        reasons_out=r_ld,
    )
    assert r_ld == ["context_names_partial_options"]

    # Call 409 v2 17: both sides get an explanation using market title/short-name/stem/other-side phrasing
    # and unique rules Award phrases, while partial overlap via a 3-letter stop word still refuses.
    details[900002]["name"] = "Does Northbay Film win the Technical Guild Trophy?"
    details[900002]["rules"] = "Awarded by the Technical Guild Committee for Harbor Craft."
    details[900003]["name"] = "Does Alden Station win the Television Guild Trophy?"
    details[900003]["rules"] = "Awarded by the Television Critics Association for Drama Merit."
    for symmetric_line in (
        "Northbay Film holds nine technical guild nods while Television rules count seven nods.",
        "Northbay Film holds nine nods while Drama Merit criteria govern the second race.",
        "Northbay Film holds nine technical guild nods while the other side holds seven.",
    ):
        assert validate_written_card(
            dict(versus_card, context=symmetric_line),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed=(now.date() + timedelta(days=1)).isoformat(),
            played_fps=set(),
        ), symmetric_line

    # Concrete number word ("seven"), date with day/year ("May 2027"), and market-grounded word count via hatch,
    # while bare modal/pronoun/vague-predicate hatches refuse:
    from app.utils.guess_daily_writer import _context_names_partial_options

    assert not _context_names_partial_options(
        versus_card,
        "Dune holds nine technical guild nods while the other opens in May 2027.",
        market_details=details,
    )
    assert not _context_names_partial_options(
        versus_card,
        "Dune holds nine technical guild nods while the other counts seven.",
        market_details=details,
    )
    assert not _context_names_partial_options(
        versus_card,
        "Dune holds nine technical guild nods while the other targets television merit.",
        market_details=details,
    )
    assert not _context_names_partial_options(
        dict(
            versus_card,
            options=[
                {**versus_card["options"][0], "label": "Northbay passes test", "short": "Northbay passes"},
                {**versus_card["options"][1], "label": "Studio hits target", "short": "Studio hits target"},
            ],
        ),
        "Northbay opens spring testing while each microstudio schedules fall reviews.",
        market_details=details,
    )
    assert _context_names_partial_options(
        dict(
            versus_card,
            options=[
                {**versus_card["options"][0], "label": "Northbay passes test", "short": "Northbay passes"},
                {**versus_card["options"][1], "label": "Studio hits target", "short": "Studio hits target"},
            ],
        ),
        "Northbay opens spring testing while each studioland review wraps up.",
        market_details=details,
    )
    assert _context_names_partial_options(
        dict(
            versus_card,
            options=[
                {**versus_card["options"][0], "label": "Northbay passes test", "short": "Northbay passes"},
                {**versus_card["options"][1], "label": "Studio hits target", "short": "Studio hits target"},
            ],
        ),
        "Northbay opens spring testing while each xstudio review wraps up.",
        market_details=details,
    )

    # All Reviewer 2 one-sided checks (including bare-verb/modal/may/pronoun/vague/no/each-option hatches) must refuse:
    for one_sided_line in (
        "Northbay Film holds nine nods, ignoring the other side.",
        "Northbay Film holds nine nods and the other side is omitted.",
        "Northbay Film holds nine nods before the second half.",
        "Northbay holds nine yards in the game.",
        "Northbay holds nine cs marks today.",
        "Northbay enters with one extra pad.",
        "Northbay Film holds nine nods while the other side could still win.",
        "Northbay Film holds nine nods while the other may win.",
        "Northbay Film holds nine nods while the latter could take it.",
        "Northbay Film holds nine nods while the latter takes it.",
        "Northbay Film holds nine nods while the latter keeps steady gains.",
        "Northbay Film holds nine nods while the latter gets a late boost.",
        "Northbay Film holds nine nods while the latter makes big waves.",
        "Northbay Film holds nine nods while the latter has no answer.",
        "Northbay Film holds nine nods while the latter is an afterthought.",
        "Northbay Film holds nine nods and each option is open.",
        "Northbay Film holds nine nods for both sides.",
    ):
        r_one: list[str] = []
        assert not validate_written_card(
            dict(
                versus_card,
                options=[
                    {**versus_card["options"][0], "label": "Northbay Film CS", "short": "Northbay Film CS"},
                    {**versus_card["options"][1], "label": "Alden Station pad", "short": "Alden Station pad"},
                ],
                context=one_sided_line,
            ),
            expected_step="easy",
            market_details={
                900002: {**details[900002], "name": "Does Northbay Film win?"},
                900003: {**details[900003], "name": "Will Alden Station hit 100 yards?"},
            },
            reference_time=now,
            day_seed=(now.date() + timedelta(days=1)).isoformat(),
            played_fps=set(),
            reasons_out=r_one,
        ), one_sided_line
        assert r_one == ["context_names_partial_options"], (one_sided_line, r_one)

    # Uppercase non-word initials ("NF" vs "AC") pass when both sides are named case-sensitively.
    assert validate_written_card(
        dict(
            versus_card,
            options=[
                {**versus_card["options"][0], "label": "Northbay Film", "short": "Northbay Film"},
                {**versus_card["options"][1], "label": "Alden Crest", "short": "Alden Crest"},
            ],
            context="NF holds nine nods while AC holds seven nods.",
        ),
        expected_step="easy",
        market_details={
            900002: {**details[900002], "name": "Does Northbay Film win?", "description": "Northbay Film (NF) holds nine technical guild nods."},
            900003: {**details[900003], "name": "Does Alden Crest win?", "description": "Alden Crest (AC) holds seven nods."},
        },
        reference_time=now,
        day_seed=(now.date() + timedelta(days=1)).isoformat(),
        played_fps=set(),
    )


@pytest.mark.parametrize(
    ("field", "text"),
    [
        ("prompt", "Boston finishes top two as ticket prices stay steady"),
        ("short", "Boston top two price target"),
        ("context", "Average ticket priced around ninety dollars this winter."),
        ("roastHigh", "{n} priced Portland too low at {g}% in the West."),
        ("roastLow", "{n} saw pricing at {g}% for Portland."),
    ],
)
def test_price_word_family_banned_across_every_reader_string_14989(field: str, text: str):
    now = _fixed_now()
    details = _market_details_for_sample(now)
    cards = _sample_written_cards()

    target = dict(cards[-1] if field.startswith("roast") else cards[0])
    target[field] = text
    reasons: list[str] = []
    assert not validate_written_card(
        target,
        expected_step="hard" if field.startswith("roast") else "easy",
        market_details=details,
        reference_time=now,
        day_seed=(now.date() + timedelta(days=1)).isoformat(),
        played_fps=set(),
        reasons_out=reasons,
    )
    assert reasons == ["banned_reader_language"]


def test_call_179_subject_skip_blocks_disallowed_markets_and_allows_sports_or_awards_14989():
    now = _fixed_now()
    stamp = (now - timedelta(hours=1)).isoformat()
    target_day = now.date() + timedelta(days=1)
    future_res = now + timedelta(days=120)
    future_iso = future_res.isoformat()
    future_end = future_res.date().isoformat()

    disallowed_cases = [
        (940001, "Who wins the 2028 Democratic presidential nomination?", "Politics"),
        (940002, "Russia-Ukraine ceasefire announced next quarter?", "World"),
        (940003, "Will Israel carry out a military strike next month?", "World"),
        (940004, "Will a magnitude 7.0 earthquake hit California next year?", "Science"),
        (940005, "Next Prime Minister of Germany", "Politics"),
    ]
    allowed_cases = [
        (940010, "Will the Carolina Hurricanes win the Stanley Cup?", "nhl"),
        (940011, "Will the Golden State Warriors reach the Western Conference Finals?", "nba"),
        (940012, "Will Star Wars: New Jedi Order top $500M worldwide?", "Entertainment"),
        (940013, "Will Sinners earn the most Oscar nominations?", "Entertainment"),
    ]

    details = {}
    pool = []
    for mid, title, cat in disallowed_cases + allowed_cases:
        details[mid] = _detail_for(
            mid,
            [("Yes", 0.55), ("No", 0.45)],
            stamp=stamp,
            name=title,
            resolution_date=future_iso,
        )
        details[mid]["category"] = cat
        details[mid]["llm_sport_category"] = cat
        pool.append({"id": mid, "t": "Sports" if cat in ("nhl", "nba") else "Stars", "q": title, "end": future_end, "o": [["Yes", 55], ["No", 45]]})

    for mid, title, cat in disallowed_cases:
        assert is_disallowed_daily_subject(title, category=cat)
    for mid, title, cat in allowed_cases:
        assert not is_disallowed_daily_subject(title, category=cat)

    survived = filter_candidate_pool_for_day(
        pool,
        market_details=details,
        target_day=target_day,
        reference_time=now,
    )
    assert [c["id"] for c in survived] == [mid for mid, _t, _c in allowed_cases]

    bad_card = {
        "kind": "side",
        "topic": "Odd stuff",
        "emoji": "🗳️",
        "extras": ["🏛️", "📋"],
        "prompt": "A ceasefire takes effect next quarter",
        "short": "Ceasefire next quarter",
        "context": "Negotiators met in Geneva earlier this winter.",
        "source": {"market_id": 940002, "outcome_name": "Yes"},
    }
    reasons: list[str] = []
    assert not validate_written_card(
        bad_card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=target_day.isoformat(),
        played_fps=set(),
        reasons_out=reasons,
    )
    assert reasons == ["disallowed_subject"]


@pytest.mark.asyncio
async def test_day_blocks_shared_market_and_shared_named_subject_across_cards_14989():
    now = _fixed_now()
    target_day = now.date() + timedelta(days=1)
    future_res = now + timedelta(days=90)
    stamp = (now - timedelta(hours=1)).isoformat()
    base = 950000
    details = _market_details_for_sample(now, base_mid=base)
    details[base + 99] = _detail_for(
        base + 99,
        [("Yes", 0.31), ("No", 0.69)],
        stamp=stamp,
        name="Will Taylor Swift win Album of the Year?",
        resolution_date=future_res.isoformat(),
    )
    cards = _sample_written_cards(base_mid=base)

    # Same market_id as cards[0] (different outcome/copy) -> duplicate_day_market
    same_market = dict(
        cards[2],
        prompt="Boston finishes top two on the No side",
        short="Boston misses top two",
        source={"market_id": base + 1, "outcome_name": "No"},
    )
    r_mkt: list[str] = []
    assert not validate_written_card(
        same_market,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=target_day.isoformat(),
        played_fps=set(),
        used_market_ids={base + 1},
        reasons_out=r_mkt,
    )
    assert r_mkt == ["duplicate_day_market"]

    # Different market_id (base + 99) but same named subject ("Taylor Swift" as cards[4]) -> duplicate_day_subject
    same_subj = dict(
        cards[4],
        prompt="Taylor Swift wins Album of the Year",
        short="Taylor Swift wins Album",
        source={"market_id": base + 99, "outcome_name": "Yes"},
    )
    r_subj: list[str] = []
    assert not validate_written_card(
        same_subj,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=target_day.isoformat(),
        played_fps=set(),
        used_subject_keys={"taylor swift"},
        reasons_out=r_subj,
    )
    assert r_subj == ["duplicate_day_subject"]

    # Assembler also refuses to build a pack if two primaries share a subject.
    colliding_by_step = {
        "easy": [cards[0], cards[1], same_subj, cards[3], cards[4]],
        "medium": cards[5:10],
        "hard": cards[10:15],
    }
    assert (
        _assemble_day_entry(
            colliding_by_step,
            day_pt=target_day,
            market_details=details,
            reference_time=now,
        )
        is None
    )

    # End-to-end writer rejects a second Taylor Swift card in the same night and records duplicate_day_subject.
    easy_with_dup = [same_subj] + cards[:5]
    cands = []
    for mid, d in details.items():
        cands.append(
            {
                "id": mid,
                "t": "Stars" if mid == base + 99 else "Odd stuff",
                "q": d["name"],
                "end": future_res.date().isoformat() if mid == base + 99 else None,
                "o": [[o["name"], round(float(o["probability"]) * 100)] for o in d["outcomes"]],
            }
        )

    def _create(**kwargs):
        payload = json.loads(kwargs["messages"][-1]["content"])
        if payload.get("stage") == "choose":
            plan = _plan_from_cards(cards, payload.get("candidates") or ())
            plan["easy"].insert(0, {"kind": "side", "market_id": base + 99, "outcome_name": "Yes", "reason": "dup test"})
            return SimpleNamespace(
                content=[SimpleNamespace(text=json.dumps({"plan": plan}))],
                usage=SimpleNamespace(input_tokens=400, output_tokens=400),
            )
        step = payload["step"]
        batch = easy_with_dup if step == "easy" else (cards[5:10] if step == "medium" else cards[10:15])
        return SimpleNamespace(
            content=[SimpleNamespace(text=json.dumps({"cards": batch}))],
            usage=SimpleNamespace(input_tokens=400, output_tokens=500),
        )

    entry, metrics = await write_guess_daily_day(
        target_day=target_day,
        candidates=cands,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=SimpleNamespace(messages=SimpleNamespace(create=_create)),
        second_look_enabled=False,
        max_calls=3,
        today=now.date(),
    )
    assert entry is not None
    assert metrics["rejections"].get("duplicate_day_subject") == 1


def test_award_year_word_does_not_collide_rookie_vs_person_of_the_year_14989():
    from app.utils.guess_daily_writer import _card_subject_keys

    now = _fixed_now()
    target_day = now.date() + timedelta(days=1)
    future_iso = (now + timedelta(days=90)).isoformat()
    stamp = (now - timedelta(hours=1)).isoformat()

    details = {
        960001: _detail_for(
            960001,
            [("Yes", 0.62), ("No", 0.38)],
            stamp=stamp,
            name="Will Cooper Flagg win Rookie of the Year?",
            resolution_date=future_iso,
        ),
        960002: dict(
            _detail_for(
                960002,
                [("Yes", 0.41), ("No", 0.59)],
                stamp=stamp,
                name="Will Taylor Swift be named Time Person of the Year?",
                resolution_date=future_iso,
            ),
            description="The magazine announces its annual choice every December.",
        ),
        960003: _detail_for(
            960003,
            [("Yes", 0.52), ("No", 0.48)],
            stamp=stamp,
            name="Will Sam Altman be named Person of the Year?",
            resolution_date=future_iso,
        ),
    }

    rookie_card = {
        "kind": "side",
        "topic": "Sports",
        "emoji": "🏀",
        "extras": ["🏆", "🔥"],
        "prompt": "Cooper Flagg wins Rookie of the Year",
        "short": "Flagg Rookie of the Year",
        "context": "Drafted first overall out of Duke in June.",
        "source": {"market_id": 960001, "outcome_name": "Yes"},
    }
    person_card_a = {
        "kind": "side",
        "topic": "Stars",
        "emoji": "📰",
        "extras": ["🌟", "🏅"],
        "prompt": "Time honors an entertainer for Person of the Year",
        "short": "Person of the Year",
        "context": "The magazine announces its annual choice every December.",
        "source": {"market_id": 960002, "outcome_name": "Yes"},
    }
    person_card_b = {
        "kind": "side",
        "topic": "Odd stuff",
        "emoji": "💼",
        "extras": ["📣", "🏛️"],
        "prompt": "A tech executive wins Person of the Year",
        "short": "Person of the Year",
        "context": "Editorial boards finalize the shortlist in late fall.",
        "source": {"market_id": 960003, "outcome_name": "Yes"},
    }

    rookie_keys = _card_subject_keys(rookie_card, details)
    person_a_keys = _card_subject_keys(person_card_a, details)
    assert "year" not in rookie_keys
    assert "year" not in person_a_keys
    assert validate_written_card(
        person_card_a,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=target_day.isoformat(),
        played_fps=set(),
        used_market_ids={960001},
        used_subject_keys=rookie_keys,
    )

    r_dup: list[str] = []
    # Exact 2+ word proper name ("Taylor Swift") shared with market 960002 is refused by code door.
    same_person_card = dict(
        person_card_b,
        prompt="Taylor Swift becomes Person of the Year",
        short="Taylor Swift honors",
    )
    assert not validate_written_card(
        same_person_card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=target_day.isoformat(),
        played_fps=set(),
        used_market_ids={960001, 960002},
        used_subject_keys=rookie_keys | person_a_keys,
        reasons_out=r_dup,
    )
    assert r_dup == ["duplicate_day_subject"]


def test_writer_instructions_carry_context_subject_event_name_and_price_rules_14989():
    msgs = _build_writer_messages(
        target_day=_fixed_now().date() + timedelta(days=1),
        target_step="hard",
        needed_count=7,
        candidates=[],
    )
    sys_prompt = msgs[0]["content"]
    assert "A fact about the world, never a report of what people expect." in sys_prompt
    assert "front-runner" in sys_prompt
    assert "never name one choice without naming all of them" in sys_prompt
    assert 'never the word "price" in any form' in sys_prompt
    assert "the Super Bowl, not the stadium" in sys_prompt
    assert "elections, nominations and people who hold political office" in sys_prompt
    assert "No subject twice anywhere in the day" in sys_prompt


@pytest.mark.parametrize(
    "leaky_line",
    (
        "The market has this at a 62% chance.",
        "Traders put the odds at 65 percent.",
        "The YES contract currently trades at 70 cents.",
        "Forecasts say odds are 60 in early polling.",
        "Most analysts call this a 50-50 coin flip.",
        "It is considered a toss-up heading into March.",
        "A 3 in 4 chance heading into final voting.",
    ),
)
def test_context_naming_market_number_or_odds_is_refused_call311(leaky_line: str):
    now = _fixed_now()
    details = _market_details_for_sample(now)
    cards = _sample_written_cards()

    assert has_context_lean_language(leaky_line)
    bad_card = dict(cards[0], context=leaky_line)
    reasons: list[str] = []
    assert not validate_written_card(
        bad_card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=(now.date() + timedelta(days=1)).isoformat(),
        played_fps=set(),
        reasons_out=reasons,
    )
    assert reasons == ["context_gives_away_lean"]


def test_context_factual_non_probability_percent_still_passes_call311():
    now = _fixed_now()
    details = _market_details_for_sample(now)
    details[900001]["description"] = "Top team holds a 65% home win record this year."
    cards = _sample_written_cards()
    ok_line = "Top team holds a 65% home win record."
    assert not has_context_lean_language(ok_line)
    ok_card = dict(cards[0], context=ok_line)
    reasons: list[str] = []
    assert validate_written_card(
        ok_card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=(now.date() + timedelta(days=1)).isoformat(),
        played_fps=set(),
        reasons_out=reasons,
    ), reasons
