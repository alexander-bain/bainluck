"""Tests for the owner's three review-score card forms (Dec 15 direction, #15676).

Uses made-up film titles only.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.models import GuessRodeoCard
from app.utils import guess_rodeo_bank as bank_mod
from app.utils.guess_daily import resolve_card_from_markets, versus_prompt_is_valid
from app.utils.guess_daily_writer import _build_writer_messages, validate_written_card
from app.utils.guess_review_score_cards import (
    find_review_score_pair_hints,
    parse_review_sequel_prompt,
    parse_review_threshold_from_market,
    validate_review_score_card,
)
from app.utils.guess_rodeo_bank import (
    _build_writer_prompt,
    _handed_inputs_for_market,
    refresh_guess_rodeo_cards_bank,
)
from tests.test_guess_rodeo_proposer_14919 import _make_session, _seed_market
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
    meta: dict = {
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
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
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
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
    facts_line = "Rotten Tomatoes Tomatometer score below 30. Early festival score averaged 42 on January 10, 2025."
    details = {
        9201: _detail(
            9201,
            '"Crimson Lantern" Rotten Tomatoes Tomatometer score >= 30',
            [("Yes", 0.35), ("No", 0.65)],
            facts=[facts_line],
        ),
        9202: _detail(
            9202,
            '"Paper Rocket" Rotten Tomatoes Tomatometer score >= 30',
            [("Yes", 0.62), ("No", 0.38)],
            facts=[facts_line],
        ),
        9203: _detail(
            9203,
            '"Velvet Static" Rotten Tomatoes Tomatometer score >= 30',
            [("Yes", 0.48), ("No", 0.52)],
            facts=[facts_line],
        ),
        9204: _detail(
            9204,
            '"Harbor Echo" Rotten Tomatoes Tomatometer score Above 29',
            [("Yes", 0.74), ("No", 0.26)],
            facts=[facts_line],
        ),
        9205: _detail(
            9205,
            '"Granite Tide" Rotten Tomatoes Tomatometer score Above 30',
            [("Yes", 0.70), ("No", 0.30)],
            facts=[facts_line],
        ),
    }

    versus_low = {
        "kind": "versus",
        "topic": "Stars",
        "prompt": "Which has the higher chance of scoring below 30?",
        "short": "Crimson Lantern vs Paper Rocket below 30",
        "context": facts_line,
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
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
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
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
        "topic": "Stars",
        "prompt": "Which film has the highest chance of scoring below 30?",
        "short": "Four films competing below 30 on RT",
        "context": facts_line,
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
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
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

    # Reviewer Ask (#16011): sequel card's number must belong to the exact film named (numbers kept),
    # and Rodeo's generic "The first film scored N" must not credit Part 2's score to Film 1.
    trilogy_details = {
        9307: _detail(
            9307,
            '"Velvet Tide 2" Rotten Tomatoes Tomatometer score Above 88',
            [("Yes", 0.44), ("No", 0.56)],
            review_score_facts=[
                {
                    "prior_title": "Velvet Tide",
                    "prior_year": 2022,
                    "prior_score": 88,
                    "scale": "Rotten Tomatoes Tomatometer",
                }
            ],
        ),
        9308: _detail(
            9308,
            '"Velvet Tide 3" Rotten Tomatoes Tomatometer score Above 88',
            [("Yes", 0.44), ("No", 0.56)],
            review_score_facts=[
                {
                    "prior_title": "Velvet Tide",
                    "prior_year": 2022,
                    "prior_score": 75,
                    "scale": "Rotten Tomatoes Tomatometer",
                },
                {
                    "prior_title": "Velvet Tide 2",
                    "prior_year": 2024,
                    "prior_score": 88,
                    "scale": "Rotten Tomatoes Tomatometer",
                },
            ],
        ),
    }
    wrong_film_daily = {
        **sequel_card,
        "prompt": "Harbor Lantern scored 88. What are the chances Velvet Tide 2 scores higher?",
        "short": "Velvet Tide 2 beats 88",
        "context": "Velvet Tide (2022) scored 88 on Rotten Tomatoes Tomatometer.",
        "source": {"market_id": 9307, "outcome_name": "Yes"},
        "roastHigh": "{n} said {g}% for Velvet Tide 2 on Tomatometer.",
        "roastLow": "{n} said {g}% on Velvet Tide 2 Tomatometer score.",
    }
    trilogy_part2_daily = {
        **wrong_film_daily,
        "prompt": "Velvet Tide scored 88. What are the chances Velvet Tide 3 scores higher?",
        "short": "Velvet Tide 3 beats 88",
        "context": "Velvet Tide 2 (2024) scored 88 on Rotten Tomatoes Tomatometer.",
        "source": {"market_id": 9308, "outcome_name": "Yes"},
    }
    for bad_daily in (wrong_film_daily, trilogy_part2_daily):
        assert validate_review_score_card(bad_daily, market_details=trilogy_details) == "sequel_prior_score_unverified"
        bad_reasons: list[str] = []
        assert not validate_written_card(
            bad_daily,
            expected_step="hard",
            market_details=trilogy_details,
            reference_time=REF_NOW,
            day_seed="2025-01-16",
            played_fps=set(),
            reasons_out=bad_reasons,
        )
        assert "sequel_prior_score_unverified" in bad_reasons

    # Generic Rodeo phrasing must reject wrong-film and trilogy part-2 attribution too,
    # while named part 1 ("Velvet Tide scored 88...") on Velvet Tide 2 passes.
    rodeo_wrong_film = {
        **wrong_film_daily,
        "prompt": "Harbor Lantern scored 88. What are the chances Velvet Tide 2 scores higher?",
    }
    rodeo_trilogy_generic = {
        **trilogy_part2_daily,
        "prompt": "The first film scored 88. What are the chances the sequel scores higher?",
    }
    assert validate_review_score_card(rodeo_wrong_film, market_details=trilogy_details) == "sequel_prior_score_unverified"
    assert validate_review_score_card(rodeo_trilogy_generic, market_details=trilogy_details) == "sequel_prior_score_unverified"
    assert (
        validate_review_score_card(
            {
                **wrong_film_daily,
                "prompt": "Velvet Tide scored 88. What are the chances Velvet Tide 2 scores higher?",
            },
            market_details=trilogy_details,
        )
        is None
    )
    assert (
        validate_review_score_card(
            {
                **trilogy_part2_daily,
                "prompt": "Velvet Tide 2 scored 88. What are the chances Velvet Tide 3 scores higher?",
            },
            market_details=trilogy_details,
        )
        is None
    )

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


@pytest.mark.asyncio
async def test_rodeo_bank_sequel_rejects_wrong_film_and_trilogy_part2_16011(
    monkeypatch, tmp_path
):
    db, db_sync = _make_session()
    m1 = _seed_market(
        db_sync,
        market_id=9317,
        name='"Velvet Tide 2" Rotten Tomatoes Tomatometer score Above 88',
        description="Rotten Tomatoes Tomatometer score threshold market.",
        topic="culture",
        last_updated=REF_NOW,
        resolution_date=REF_NOW.replace(month=12, day=31),
    )
    m1.market_metadata = {
        **(m1.market_metadata or {}),
        "review_score_facts": [
            {
                "prior_title": "Velvet Tide",
                "prior_year": 2022,
                "prior_score": 88,
                "scale": "Rotten Tomatoes Tomatometer",
            }
        ],
    }
    m2 = _seed_market(
        db_sync,
        market_id=9318,
        name='"Velvet Tide 3" Rotten Tomatoes Tomatometer score Above 88',
        description="Rotten Tomatoes Tomatometer score threshold market.",
        topic="culture",
        last_updated=REF_NOW,
        resolution_date=REF_NOW.replace(month=12, day=31),
    )
    m2.market_metadata = {
        **(m2.market_metadata or {}),
        "review_score_facts": [
            {
                "prior_title": "Velvet Tide",
                "prior_year": 2022,
                "prior_score": 75,
                "scale": "Rotten Tomatoes Tomatometer",
            },
            {
                "prior_title": "Velvet Tide 2",
                "prior_year": 2024,
                "prior_score": 88,
                "scale": "Rotten Tomatoes Tomatometer",
            },
        ],
    }
    db_sync.commit()

    def _fake_complete(_task, _client, *, messages, **_kw):
        body = messages[0]["content"]
        if "Velvet Tide 3" in body:
            payload = {
                "prompt": "The first film scored 88. What are the chances the sequel scores higher?",
                "sub": "Velvet Tide 2 scored 88 on Rotten Tomatoes Tomatometer.",
                "sub_sources": [{"sentence": 1, "input": "facts"}],
            }
        else:
            payload = {
                "prompt": "Harbor Lantern scored 88. What are the chances Velvet Tide 2 scores higher?",
                "sub": "Velvet Tide scored 88 on Rotten Tomatoes Tomatometer.",
                "sub_sources": [{"sentence": 1, "input": "facts"}],
            }
        return SimpleNamespace(
            response=SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))]
            )
        )

    monkeypatch.setattr(bank_mod, "load_owner_card_ratings_rows", lambda *_a, **_kw: {})
    monkeypatch.setattr(bank_mod, "complete_chat_detailed", _fake_complete)

    res = await refresh_guess_rodeo_cards_bank(
        db,
        client=object(),
        now_utc=REF_NOW,
        max_new_cards=4,
        max_per_topic=50,
        min_live_cards=1,
        schedule_path=tmp_path / "missing_schedule.json",
        owner_ratings_path=tmp_path / "missing_ratings.json",
    )
    assert res["cards_written_new"] == 0
    rows = db_sync.execute(select(GuessRodeoCard).order_by(GuessRodeoCard.market_id)).scalars().all()
    assert len(rows) == 2
    for row in rows:
        assert row.active is False
        assert "sequel_prior_score_unverified" in (row.tags or {}).get("rejected_faults", [])


def test_reviewer2_unquoted_preposition_over_under_and_same_film_dedupe():
    from app.utils.guess_review_score_cards import (
        find_review_score_pair_hints,
        validate_review_score_card,
    )

    # 1. Unquoted "Rotten Tomatoes score for <Film>" extracts the film after "for":
    #    - "Velvet Tide scored 88. What are the chances Copper Station scores higher?" -> refused
    #    - "The first film scored 88..." when 88 belongs to unrelated "Copper Station" -> refused
    unquoted_details = {
        9401: _detail(
            9401,
            "Rotten Tomatoes score for Velvet Tide 2 above 88",
            [("Yes", 0.45), ("No", 0.55)],
            review_score_facts=[
                {
                    "prior_title": "Copper Station",
                    "prior_year": 2022,
                    "prior_score": 88,
                    "scale": "Rotten Tomatoes Tomatometer",
                }
            ],
        ),
        9402: _detail(
            9402,
            "Rotten Tomatoes score above 88",
            [("Yes", 0.45), ("No", 0.55)],
            review_score_facts=[
                {
                    "prior_title": "Copper Station",
                    "prior_year": 2022,
                    "prior_score": 88,
                    "scale": "Rotten Tomatoes Tomatometer",
                }
            ],
        ),
        9403: _detail(
            9403,
            "Over the Horizon Rotten Tomatoes score above 80",
            [("Yes", 0.50), ("No", 0.50)],
            review_score_facts=[
                {
                    "prior_title": "Over the Horizon",
                    "prior_year": 2021,
                    "prior_score": 80,
                    "scale": "Rotten Tomatoes Tomatometer",
                }
            ],
        ),
        9404: _detail(
            9404,
            "Over the Horizon 2 Rotten Tomatoes score above 80",
            [("Yes", 0.50), ("No", 0.50)],
            review_score_facts=[
                {
                    "prior_title": "Over the Horizon",
                    "prior_year": 2021,
                    "prior_score": 80,
                    "scale": "Rotten Tomatoes Tomatometer",
                }
            ],
        ),
        9405: _detail(
            9405,
            "Under the Silver Glass Metacritic score below 30",
            [("Yes", 0.30), ("No", 0.70)],
        ),
        9406: _detail(
            9406,
            "Metacritic score for Under the Silver Glass below 30",
            [("Yes", 0.40), ("No", 0.60)],
        ),
    }

    bad_copper_daily = {
        "kind": "chance",
        "topic": "Stars",
        "prompt": "Velvet Tide scored 88. What are the chances Copper Station scores higher?",
        "short": "Copper Station beats 88",
        "context": "Velvet Tide scored 88 on Rotten Tomatoes Tomatometer.",
        "source": {"market_id": 9401, "outcome_name": "Yes"},
    }
    assert validate_review_score_card(bad_copper_daily, market_details=unquoted_details) == "sequel_prior_score_unverified"

    bad_generic_unrelated = {
        **bad_copper_daily,
        "prompt": "The first film scored 88. What are the chances the sequel scores higher?",
    }
    assert validate_review_score_card(bad_generic_unrelated, market_details=unquoted_details) == "sequel_prior_score_unverified"

    # Missing extractable film title must refuse rather than skip checks:
    bad_no_title = {
        **bad_generic_unrelated,
        "source": {"market_id": 9402, "outcome_name": "Yes"},
    }
    assert validate_review_score_card(bad_no_title, market_details=unquoted_details) == "sequel_prior_score_unverified"

    # 2. Title containing "Over" or "Under" stays intact (neither truncated to first word nor empty):
    ok_over_sequel = {
        "kind": "chance",
        "topic": "Stars",
        "prompt": "Over the Horizon scored 80. What are the chances Over the Horizon 2 scores higher?",
        "short": "Over the Horizon 2 beats 80",
        "context": "Over the Horizon (2021) scored 80 on Rotten Tomatoes.",
        "source": {"market_id": 9404, "outcome_name": "Yes"},
    }
    assert validate_review_score_card(ok_over_sequel, market_details=unquoted_details) is None

    # 3. Same film in both options is refused even across two different markets,
    #    and find_review_score_pair_hints dedupes low-end groups by film (not market_id alone).
    dup_film_versus = {
        "kind": "versus",
        "topic": "Stars",
        "prompt": "Which has the higher chance of scoring below 30?",
        "short": "Same film below 30",
        "context": "Metacritic below 30 comparison.",
        "options": [
            {"market_id": 9405, "outcome_name": "Yes", "label": "Under the Silver Glass", "short": "Glass A"},
            {"market_id": 9406, "outcome_name": "Yes", "label": "Under the Silver Glass", "short": "Glass B"},
        ],
    }
    assert validate_review_score_card(dup_film_versus, market_details=unquoted_details) == "review_duplicate_film"

    hints = find_review_score_pair_hints(
        [
            {"id": 9405, "q": "Under the Silver Glass Metacritic score below 30", "o": [["Yes", 30]]},
            {"id": 9406, "q": "Metacritic score for Under the Silver Glass below 30", "o": [["Yes", 40]]},
        ]
    )
    assert hints == []

    # 4. Quoted trailing year `(YYYY)` and leading `"The "` count as the same film in options & hints:
    year_and_the_details = {
        9407: _detail(9407, 'Will "Copper Harbor (2026)" score below 30 on Metacritic?', [("Yes", 0.30), ("No", 0.70)]),
        9408: _detail(9408, "Copper Harbor Metacritic score below 30", [("Yes", 0.42), ("No", 0.58)]),
        9409: _detail(9409, "The Copper Harbor Metacritic score below 30", [("Yes", 0.45), ("No", 0.55)]),
    }
    assert (
        validate_review_score_card(
            {
                "kind": "versus",
                "topic": "Stars",
                "prompt": "Which has the higher chance of scoring below 30?",
                "short": "Copper Harbor dup year",
                "context": "Metacritic below 30 comparison.",
                "options": [
                    {"market_id": 9407, "outcome_name": "Yes", "label": "Copper Harbor (2026)", "short": "Harbor 26"},
                    {"market_id": 9408, "outcome_name": "Yes", "label": "Copper Harbor", "short": "Harbor"},
                ],
            },
            market_details=year_and_the_details,
        )
        == "review_duplicate_film"
    )
    assert (
        validate_review_score_card(
            {
                "kind": "versus",
                "topic": "Stars",
                "prompt": "Which has the higher chance of scoring below 30?",
                "short": "Copper Harbor dup article",
                "context": "Metacritic below 30 comparison.",
                "options": [
                    {"market_id": 9408, "outcome_name": "Yes", "label": "Copper Harbor", "short": "Harbor A"},
                    {"market_id": 9409, "outcome_name": "Yes", "label": "The Copper Harbor", "short": "Harbor B"},
                ],
            },
            market_details=year_and_the_details,
        )
        == "review_duplicate_film"
    )
    assert (
        find_review_score_pair_hints(
            [
                {"id": 9407, "q": 'Will "Copper Harbor (2026)" score below 30 on Metacritic?', "o": [["Yes", 30]]},
                {"id": 9408, "q": "Copper Harbor Metacritic score below 30", "o": [["Yes", 42]]},
                {"id": 9409, "q": "The Copper Harbor Metacritic score below 30", "o": [["Yes", 45]]},
            ]
        )
        == []
    )

