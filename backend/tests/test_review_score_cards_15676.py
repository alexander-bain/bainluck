"""Tests for the owner's three review-score card forms (Dec 15 direction, #15676).

Uses made-up film titles only.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from app.utils.guess_daily import resolve_card_from_markets, versus_prompt_is_valid
from app.utils.guess_daily_writer import _build_writer_messages, validate_written_card
from app.utils.guess_review_score_cards import (
    find_review_score_pair_hints,
    parse_review_sequel_prompt,
    parse_review_threshold_from_market,
    validate_review_score_card,
)
from app.utils.guess_rodeo_bank import _build_writer_prompt, _handed_inputs_for_market
from app.utils.guess_rodeo_rules import (
    ground_rodeo_sub,
    statement_faults,
    statement_market_faults,
)

REF_NOW = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
END_ISO = "2025-12-31T23:59:00+00:00"
LU_ISO = "2025-01-15T17:30:00+00:00"


def _detail(
    mid: int,
    name: str,
    outcomes: list[tuple[str, float]],
    *,
    facts: list[str] | None = None,
    review_score_facts: list[dict] | None = None,
    desc: str = "",
) -> dict:
    meta: dict = {}
    if review_score_facts is not None:
        meta["review_score_facts"] = review_score_facts
    return {
        "id": mid,
        "name": name,
        "category": "entertainment",
        "llm_sport_category": "entertainment",
        "status": "open",
        "resolution_date": END_ISO,
        "description": desc,
        "facts": facts or [],
        "market_metadata": meta,
        "outcomes": [
            {
                "id": mid * 10 + i,
                "name": oname,
                "probability": prob,
                "last_updated": LU_ISO,
            }
            for i, (oname, prob) in enumerate(outcomes, start=1)
        ],
    }


def test_form1_two_films_beating_threshold_passes_daily_and_blocks_scale_mismatch():
    assert versus_prompt_is_valid("Which is more likely?")
    assert versus_prompt_is_valid("Which has the higher chance of beating 65?")
    assert not versus_prompt_is_valid("Who wins the weekend?")

    details = {
        9101: _detail(
            9101,
            '"Copper Harbor" Rotten Tomatoes Tomatometer score Above 65',
            [("Yes", 0.68), ("No", 0.32)],
        ),
        9102: _detail(
            9102,
            '"Midnight Bakery" Rotten Tomatoes Tomatometer score Above 65',
            [("Yes", 0.42), ("No", 0.58)],
        ),
        9103: _detail(
            9103,
            '"Silver Compass" Metacritic score Above 65',
            [("Yes", 0.41), ("No", 0.59)],
        ),
    }

    good_card = {
        "kind": "versus",
        "topic": "Stars",
        "prompt": "Which has the higher chance of beating 65?",
        "short": "Copper Harbor vs Midnight Bakery (RT > 65)",
        "context": "Both outcomes settle on Rotten Tomatoes Tomatometer score Above 65.",
        "emoji": "🍅",
        "options": [
            {
                "market_id": 9101,
                "outcome_name": "Yes",
                "label": "Copper Harbor clears 65 on Rotten Tomatoes",
                "short": "Copper Harbor",
                "emoji": "🎬",
            },
            {
                "market_id": 9102,
                "outcome_name": "Yes",
                "label": "Midnight Bakery clears 65 on Rotten Tomatoes",
                "short": "Midnight Bakery",
                "emoji": "🥖",
            },
        ],
    }
    reasons: list[str] = []
    assert validate_written_card(
        good_card,
        expected_step="easy",
        market_details=details,
        reference_time=REF_NOW,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=reasons,
    ), reasons

    resolved = resolve_card_from_markets(
        {**good_card, "id": "e1"},
        details,
        REF_NOW,
        day_seed="2025-01-16",
    )
    assert resolved is not None
    built, prov = resolved
    assert built["prompt"] == "Which has the higher chance of beating 65?"
    assert [p["market_id"] for p in prov] == [9101, 9102]

    # Comparing Tomatometer vs Metacritic must reject as scale mismatch.
    mixed_card = {
        **good_card,
        "context": "Both outcomes settle on Rotten Tomatoes and Metacritic score Above 65.",
        "options": [
            good_card["options"][0],
            {
                "market_id": 9103,
                "outcome_name": "Yes",
                "label": "Silver Compass clears 65 on Metacritic",
                "short": "Silver Compass",
                "emoji": "🧭",
            },
        ],
    }
    bad_reasons: list[str] = []
    assert not validate_written_card(
        mixed_card,
        expected_step="easy",
        market_details=details,
        reference_time=REF_NOW,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=bad_reasons,
    )
    assert bad_reasons == ["review_scale_mismatch"]


def test_form2_low_end_below_30_supports_no_complement_in_versus_and_four_film_leader():
    details = {
        9201: _detail(
            9201,
            '"Crimson Lantern" Rotten Tomatoes Tomatometer score >= 30',
            [("Yes", 0.35), ("No", 0.65)],
        ),
        9202: _detail(
            9202,
            '"Paper Rocket" Rotten Tomatoes Tomatometer score >= 30',
            [("Yes", 0.62), ("No", 0.38)],
        ),
        9203: _detail(
            9203,
            '"Velvet Static" Rotten Tomatoes Tomatometer score >= 30',
            [("Yes", 0.48), ("No", 0.52)],
        ),
        9204: _detail(
            9204,
            '"Harbor Echo" Rotten Tomatoes Tomatometer score Above 29',
            [("Yes", 0.74), ("No", 0.26)],
        ),
        9205: _detail(
            9205,
            '"Granite Tide" Rotten Tomatoes Tomatometer score Above 30',
            [("Yes", 0.70), ("No", 0.30)],
        ),
    }

    versus_low = {
        "kind": "versus",
        "topic": "Stars",
        "prompt": "Which has the higher chance of scoring below 30?",
        "short": "Crimson Lantern vs Paper Rocket below 30",
        "context": "Both outcomes settle on Rotten Tomatoes Tomatometer score below 30.",
        "emoji": "🍅",
        "options": [
            {
                "market_id": 9201,
                "outcome_name": "No",
                "label": "Crimson Lantern scores below 30 on Rotten Tomatoes",
                "short": "Crimson Lantern",
                "emoji": "🏮",
            },
            {
                "market_id": 9202,
                "outcome_name": "No",
                "label": "Paper Rocket scores below 30 on Rotten Tomatoes",
                "short": "Paper Rocket",
                "emoji": "🚀",
            },
        ],
    }
    reasons: list[str] = []
    assert validate_written_card(
        versus_low,
        expected_step="easy",
        market_details=details,
        reference_time=REF_NOW,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=reasons,
    ), reasons

    # 4-film low-end comparison as cross-market `leader` card
    leader_low = {
        "kind": "leader",
        "topic": "Stars",
        "prompt": "Which film has the highest chance of scoring below 30?",
        "short": "Four films competing below 30 on RT",
        "context": "Each outcome settles on Rotten Tomatoes Tomatometer score below 30.",
        "emoji": "🍅",
        "independent": True,
        "options": [
            {
                "market_id": 9201,
                "outcome_name": "No",
                "label": "Crimson Lantern below 30",
                "short": "Crimson",
                "emoji": "🏮",
            },
            {
                "market_id": 9202,
                "outcome_name": "No",
                "label": "Paper Rocket below 30",
                "short": "Paper",
                "emoji": "🚀",
            },
            {
                "market_id": 9203,
                "outcome_name": "No",
                "label": "Velvet Static below 30",
                "short": "Velvet",
                "emoji": "📻",
            },
            {
                "market_id": 9204,
                "outcome_name": "No",
                "label": "Harbor Echo below 30",
                "short": "Harbor",
                "emoji": "⚓",
            },
        ],
    }
    leader_reasons: list[str] = []
    assert validate_written_card(
        leader_low,
        expected_step="medium",
        market_details=details,
        reference_time=REF_NOW,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=leader_reasons,
    ), leader_reasons
    resolved = resolve_card_from_markets(
        {**leader_low, "id": "m2"},
        details,
        REF_NOW,
        day_seed="2025-01-16",
    )
    assert resolved is not None
    built, prov = resolved
    assert built["independent"] is True
    assert {p["market_id"] for p in prov} == {9201, 9202, 9203, 9204}
    assert sorted(o["percent"] for o in built["options"]) == [26, 38, 52, 65]

    # Guard against mixed-market flood on non-review leader prompts (#16011 blocking fix).
    non_review_mixed_leader = {
        **leader_low,
        "prompt": "Which is most likely to win?",
        "short": "Four films in one mixed leader card",
    }
    mixed_reasons: list[str] = []
    assert not validate_written_card(
        non_review_mixed_leader,
        expected_step="medium",
        market_details=details,
        reference_time=REF_NOW,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=mixed_reasons,
    )
    assert mixed_reasons == ["missing_leader_market_id"]
    assert (
        resolve_card_from_markets(
            {**non_review_mixed_leader, "id": "m2"},
            details,
            REF_NOW,
            day_seed="2025-01-16",
        )
        is None
    )

    non_review_mixed_with_top = {
        **non_review_mixed_leader,
        "market_id": 9201,
    }
    cross_reasons: list[str] = []
    assert not validate_written_card(
        non_review_mixed_with_top,
        expected_step="medium",
        market_details=details,
        reference_time=REF_NOW,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=cross_reasons,
    )
    assert cross_reasons == ["leader_cross_market_not_allowed"]
    assert (
        resolve_card_from_markets(
            {**non_review_mixed_with_top, "id": "m2"},
            details,
            REF_NOW,
            day_seed="2025-01-16",
        )
        is None
    )

    # Off-by-one TRUTH trap: No on "Above 30" includes 30 itself (<= 30), NOT strictly < 30.
    bad_low = {
        **versus_low,
        "context": "Both outcomes settle on Rotten Tomatoes Tomatometer score below 30.",
        "options": [
            versus_low["options"][0],
            {
                "market_id": 9205,
                "outcome_name": "No",
                "label": "Granite Tide scores below 30 on Rotten Tomatoes",
                "short": "Granite Tide",
                "emoji": "🪨",
            },
        ],
    }
    bad_reasons: list[str] = []
    assert not validate_written_card(
        bad_low,
        expected_step="easy",
        market_details=details,
        reference_time=REF_NOW,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=bad_reasons,
    )
    assert bad_reasons == ["review_threshold_mismatch"]


def test_form3_sequel_requires_verified_prior_score_and_matches_daily_and_rodeo():
    assert parse_review_sequel_prompt(
        "The first film scored 78. What are the chances the sequel scores higher?"
    ) == 78

    details = {
        9301: _detail(
            9301,
            '"Starlight Voyager 2" Rotten Tomatoes Tomatometer score Above 78',
            [("Yes", 0.44), ("No", 0.56)],
            review_score_facts=[
                {
                    "prior_title": "Starlight Voyager",
                    "prior_year": 2023,
                    "prior_score": 78,
                    "scale": "Rotten Tomatoes Tomatometer",
                }
            ],
        ),
        9302: _detail(
            9302,
            '"Starlight Voyager 2" Rotten Tomatoes Tomatometer score Above 70',
            [("Yes", 0.62), ("No", 0.38)],
            review_score_facts=[
                {
                    "prior_title": "Starlight Voyager",
                    "prior_year": 2023,
                    "prior_score": 78,
                    "scale": "Rotten Tomatoes Tomatometer",
                }
            ],
        ),
        9303: _detail(
            9303,
            '"Harbor Lantern 2" Rotten Tomatoes Tomatometer score Above 78',
            [("Yes", 0.38), ("No", 0.62)],
            facts=[],
            desc="Resolves Yes if the score is above 78.",
        ),
        9304: _detail(
            9304,
            '"Harbor Lantern 2" Rotten Tomatoes Tomatometer score Above 78',
            [("Yes", 0.38), ("No", 0.62)],
            facts=["Series needs at least 78 festival screenings to qualify."],
        ),
        9305: _detail(
            9305,
            '"Harbor Lantern 2" Rotten Tomatoes Tomatometer score Above 78',
            [("Yes", 0.38), ("No", 0.62)],
            review_score_facts=[
                {
                    "prior_title": "Harbor Lantern",
                    "prior_year": 2023,
                    "prior_score": 78,
                    "scale": "Metacritic",
                }
            ],
        ),
        9306: _detail(
            9306,
            '"Harbor Lantern 2" Rotten Tomatoes Tomatometer score Above 78',
            [("Yes", 0.38), ("No", 0.62)],
            review_score_facts=[
                {
                    "prior_title": "Other Film",
                    "prior_year": 2023,
                    "prior_score": 78,
                    "scale": "Rotten Tomatoes Tomatometer",
                }
            ],
        ),
    }

    sequel_card = {
        "kind": "chance",
        "topic": "Stars",
        "prompt": "Starlight Voyager scored 78. What are the chances Starlight Voyager 2 scores higher?",
        "short": "Starlight Voyager 2 beats first film's 78",
        "context": "Starlight Voyager (2023) scored 78 on Rotten Tomatoes Tomatometer.",
        "emoji": "🌌",
        "extras": ["🍅", "🎬"],
        "source": {"market_id": 9301, "outcome_name": "Yes"},
        "roastHigh": "{n} said {g}% for Starlight Voyager 2 on Tomatometer.",
        "roastLow": "{n} said {g}% on Starlight Voyager 2 Tomatometer score.",
    }
    reasons: list[str] = []
    assert validate_written_card(
        sequel_card,
        expected_step="hard",
        market_details=details,
        reference_time=REF_NOW,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=reasons,
    ), reasons

    # Unverified prior score must reject (no memory invention)
    hallucinated = {
        **sequel_card,
        "prompt": "The first film scored 84. What are the chances the sequel scores higher?",
        "context": "Starlight Voyager (2023) scored 84 on Rotten Tomatoes Tomatometer.",
    }
    hal_reasons: list[str] = []
    assert not validate_written_card(
        hallucinated,
        expected_step="hard",
        market_details=details,
        reference_time=REF_NOW,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=hal_reasons,
    )
    assert "context_ungrounded_fact" in hal_reasons or "sequel_prior_score_unverified" in hal_reasons

    # Threshold mentioned only in description/rules with empty facts must NOT satisfy prior score.
    unfacted_sequel = {
        **sequel_card,
        "prompt": "The first film scored 78. What are the chances the sequel scores higher?",
        "context": "Harbor Lantern scored 78 on Rotten Tomatoes.",
        "source": {"market_id": 9303, "outcome_name": "Yes"},
    }
    assert (
        validate_review_score_card(unfacted_sequel, market_details=details)
        == "sequel_prior_score_unverified"
    )
    for bad_mid in (9304, 9305, 9306):
        assert (
            validate_review_score_card(
                {**unfacted_sequel, "source": {"market_id": bad_mid, "outcome_name": "Yes"}},
                market_details=details,
            )
            == "sequel_prior_score_unverified"
        )
    unfacted_reasons: list[str] = []
    assert not validate_written_card(
        unfacted_sequel,
        expected_step="hard",
        market_details=details,
        reference_time=REF_NOW,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=unfacted_reasons,
    )
    assert "sequel_prior_score_unverified" in unfacted_reasons

    # Wrong threshold rung (Above 70 instead of Above 78) must reject
    wrong_rung = {
        **sequel_card,
        "source": {"market_id": 9302, "outcome_name": "Yes"},
    }
    rung_reasons: list[str] = []
    assert not validate_written_card(
        wrong_rung,
        expected_step="hard",
        market_details=details,
        reference_time=REF_NOW,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=rung_reasons,
    )
    assert rung_reasons == ["sequel_threshold_mismatch"]

    # Rodeo statement + market checks allow the verified sequel form and preserve facts grounding
    assert (
        statement_faults(
            sequel_card["prompt"],
            sequel_card["context"],
            market_name=details[9301]["name"],
            outcome_name="Yes",
        )
        == []
    )
    fake_market = SimpleNamespace(
        id=9301,
        name=details[9301]["name"],
        description="",
        resolution_date=REF_NOW.replace(month=12, day=31),
        market_metadata=details[9301]["market_metadata"],
    )
    handed = _handed_inputs_for_market(market=fake_market, outcome_name="Yes")
    assert "78" in handed["facts"]
    assert (
        ground_rodeo_sub(
            sequel_card["context"],
            sub_sources=[{"sentence": 1, "input": "facts"}],
            handed_inputs=handed,
        )
        == sequel_card["context"]
    )
    assert (
        statement_market_faults(
            sequel_card["prompt"],
            market_name=details[9301]["name"],
            outcome_name="Yes",
            resolution_date=fake_market.resolution_date,
            fact_texts=[handed["facts"]],
        )
        == []
    )
    prompt_str = _build_writer_prompt(
        market=fake_market,
        outcome_name="Yes",
        topic="Screen and music",
        tags={},
        now=REF_NOW,
    )
    assert "Facts: Starlight Voyager (2023) scored 78 on Rotten Tomatoes Tomatometer." in prompt_str


def test_pair_hints_and_writer_messages_surface_shared_review_score_candidates():
    assert parse_review_threshold_from_market(
        '"Copper Harbor" Rotten Tomatoes score >= 30', "No"
    ) == ("rotten_tomatoes_tomatometer", "lt", 30)

    cands = [
        {
            "id": 9101,
            "t": "Stars",
            "q": '"Copper Harbor" Rotten Tomatoes Tomatometer score Above 65',
            "o": [["Yes", 68], ["No", 32]],
        },
        {
            "id": 9102,
            "t": "Stars",
            "q": '"Midnight Bakery" Rotten Tomatoes Tomatometer score Above 65',
            "o": [["Yes", 42], ["No", 58]],
        },
    ]
    hints = find_review_score_pair_hints(cands)
    assert len(hints) == 1
    assert hints[0]["prompt"] == "Which has the higher chance of beating 65?"
    msgs = _build_writer_messages(
        target_day=datetime(2025, 1, 16, tzinfo=timezone.utc).date(),
        target_step="easy",
        needed_count=7,
        candidates=cands,
    )
    assert "Which has the higher chance of beating 65?" in msgs[1]["content"]
