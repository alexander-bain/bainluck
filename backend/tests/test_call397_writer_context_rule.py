"""Call 397 (#15676): context rule for the Rodeo and Daily writers on made-up cards."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.models import GuessRodeoCard
from app.utils import guess_rodeo_bank as bank_mod
from app.utils.guess_daily_writer import (
    _build_writer_messages,
    validate_written_card,
)
from app.utils.guess_rodeo_bank import (
    _build_writer_prompt,
    refresh_guess_rodeo_cards_bank,
)
from app.utils.guess_rodeo_rules import (
    statement_faults,
    writer_context_requirement_faults,
)
from tests.test_guess_daily_writer_14482 import _detail_for
from tests.test_guess_rodeo_proposer_14919 import _make_session, _seed_market


def _made_up_details(now: datetime) -> dict[int, dict]:
    stamp = (now - timedelta(hours=1)).isoformat()
    res = (now + timedelta(days=30)).isoformat()
    d_snow = _detail_for(
        810001,
        [("Yes", 0.62), ("No", 0.38)],
        stamp=stamp,
        name="Riverbend Peak snowfall passes 80 inches before February 1, 2025",
        resolution_date=res,
    )
    d_snow["category"] = "weather"
    d_snow["description"] = "Official gauge reading at Riverbend Peak."
    d_snow["rules"] = "Snowpack stood at 52 inches on January 5, 2025."

    d_band = _detail_for(
        810002,
        [("Yes", 0.64), ("No", 0.36)],
        stamp=stamp,
        name="Harbor City inflation stays between 2% and 3% in 2025",
        resolution_date=res,
    )
    d_band["category"] = "economics"
    d_band["description"] = "Central bank targets 2% inflation while 3% is the upper ceiling."
    d_band["rules"] = ""
    return {810001: d_snow, 810002: d_band}


def test_measured_number_requires_reading_unit_and_date():
    # Missing reading, unit, and date (settlement date alone does not satisfy reading date).
    assert writer_context_requirement_faults(
        "Apex Tech revenue is above $80 billion in 2025",
        "This settles on February 1, 2025.",
    ) == ["missing_measured_context"]

    # Has reading + unit, missing date of reading.
    assert writer_context_requirement_faults(
        "Riverbend Peak snowfall passes 80 inches before February 1, 2025",
        "Its gauge already passed 52 inches.",
    ) == ["missing_measured_context"]

    # Has reading + date, missing unit.
    assert writer_context_requirement_faults(
        "Riverbend Peak snowfall passes 80 inches before February 1, 2025",
        "As of January 5, 2025, its gauge stood at 52.",
    ) == ["missing_measured_context"]

    # Restating the card's own threshold + settlement date does not count as a reading.
    assert writer_context_requirement_faults(
        "Does Cedar Coin close above $100,000 on Dec 31, 2025?",
        "Settles on Dec 31, 2025 at $100,000.",
    ) == ["missing_measured_context"]
    assert (
        writer_context_requirement_faults(
            "Does Cedar Coin close above $100,000 on Dec 31, 2025?",
            "Cedar Coin traded at $92,400 on Dec 10, 2025 before the year-end close.",
        )
        == []
    )

    # Non-sports quantity phrasing parity ("passes N unit" vs "hits N or more unit").
    assert writer_context_requirement_faults(
        "Riverbend Peak snowfall reaches 80 or more inches before February 1, 2025",
        "Official gauge reading at Riverbend Peak.",
    ) == ["missing_measured_context"]
    assert (
        writer_context_requirement_faults(
            "Riverbend Peak snowfall reaches 80 or more inches before February 1, 2025",
            "Its gauge stood at 52 inches on January 5, 2025.",
        )
        == []
    )

    # In-game sports counts (points, touchdowns, goals) are understood without a dated prior reading,
    # and phrasing ("score 2 goals" vs "get 2 or more goals") does not flip the verdict.
    assert (
        writer_context_requirement_faults(
            "Does Jordan Vance score 30 or more points against the Bay Bears?",
            "The Hawks host the Bears in Sunday's title game.",
        )
        == []
    )
    assert (
        writer_context_requirement_faults(
            "Does Morgan Rivers throw 3 touchdowns against the Bay Bears?",
            "Rivers starts at quarterback in Sunday's title game.",
        )
        == []
    )
    assert (
        writer_context_requirement_faults(
            "Does Alex Moreno score 2 goals in the cup final?",
            "Harbor FC meets Bay United in the cup final.",
        )
        == []
    )
    assert (
        writer_context_requirement_faults(
            "Does Alex Moreno get 2 or more goals in the cup final?",
            "Harbor FC meets Bay United in the cup final.",
        )
        == []
    )

    # Review-score threshold missing prior score + date.
    assert writer_context_requirement_faults(
        "Moonlight Harbor scores above 65 with critics on Rotten Tomatoes",
        "Critics score films by the share of positive reviews.",
    ) == ["missing_measured_context"]

    # Temperature units attached directly to the number ("100°F", "100°", "38°C")
    # must require a dated reading just like "100 °F" and "100 degrees".
    for claim in (
        "Does Cedar Bay reach 100°F on July 4, 2025?",
        "Does Cedar Bay reach 100° on July 4, 2025?",
        "Does Silverwood reach 38°C on July 4, 2025?",
        "Does Cedar Bay reach 100 °F on July 4, 2025?",
        "Does Cedar Bay reach 100 degrees on July 4, 2025?",
    ):
        assert (
            writer_context_requirement_faults(
                claim,
                "The holiday falls on a Friday in 2025.",
            )
            == ["missing_measured_context"]
        ), claim
    assert (
        writer_context_requirement_faults(
            "Does Cedar Bay reach 100°F on July 4, 2025?",
            "Cedar Bay hit 94°F in July 2024.",
        )
        == []
    )

    # Passes with reading + unit + date.
    assert (
        writer_context_requirement_faults(
            "Riverbend Peak snowfall passes 80 inches before February 1, 2025",
            "Its gauge stood at 52 inches on January 5, 2025.",
        )
        == []
    )
    assert (
        writer_context_requirement_faults(
            "Apex Tech revenue is above $80 billion in 2025",
            "Apex Tech generated $14 billion in 2024 revenue.",
        )
        == []
    )
    assert (
        writer_context_requirement_faults(
            "Harbor Lights 2 scores above 65 with critics on Rotten Tomatoes",
            "Harbor Lights 1 scored 74 with critics in 2023.",
        )
        == []
    )


def test_band_card_requires_endpoint_significance():
    # Settlement-only or bare restatement fails Rule 2.
    assert writer_context_requirement_faults(
        "Harbor City inflation stays between 2% and 3% in 2025",
        "This settles on March 1, 2025.",
    ) == ["missing_band_context"]

    assert writer_context_requirement_faults(
        "Silverwood temperature stays between 70°F and 80°F",
        "Temperature band",
    ) == ["missing_band_context"]

    assert writer_context_requirement_faults(
        "Does Pine Ridge get between 2 and 4 inches of snow on Dec 20?",
        "Snowfall has to land in this range for Yes to win.",
    ) == ["missing_band_context"]

    assert writer_context_requirement_faults(
        "Does Pine Ridge get between 2 and 4 inches of snow on Dec 20?",
        "Totals above 2 and below 4 inches count for Yes.",
    ) == ["missing_band_context"]

    # Restatements phrased via market terms ("criteria", "standard", "rule", "definition")
    # give no reason why either endpoint matters and must still fail.
    for restatement in (
        "Totals from 2 to 4 inches meet the criteria for Yes.",
        "The standard for Yes is a total from 2 to 4 inches.",
        "By the market's rule, 2 to 4 inches is a Yes.",
        "Under this definition, 2 to 4 inches counts for Yes.",
    ):
        assert (
            writer_context_requirement_faults(
                "Does Pine Ridge get between 2 and 4 inches of snow on Dec 20?",
                restatement,
            )
            == ["missing_band_context"]
        ), restatement

    # Explaining why the lower/upper bounds matter passes.
    assert (
        writer_context_requirement_faults(
            "Harbor City inflation stays between 2% and 3% in 2025",
            "The central bank targets 2% inflation, while 3% marks the ceiling policymakers watch.",
        )
        == []
    )


def test_statement_faults_left_unchanged_for_existing_bank_readers():
    # Call 397 Rule 4: existing active bank cards must not be dropped at read time
    # by `statement_faults` until the bank audit is reviewed.
    assert (
        statement_faults(
            "Apex Tech revenue is above $80 billion in 2025",
            "This settles on February 1, 2025.",
        )
        == []
    )


def test_daily_writer_validate_written_card_enforces_call397():
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    details = _made_up_details(now)

    # 1. Measured-number card without reading+unit+date is rejected as missing_measured_context.
    reasons_missing: list[str] = []
    bad_measured = {
        "kind": "side",
        "topic": "Odd stuff",
        "prompt": "Riverbend Peak snowfall passes 80 inches before February 1, 2025",
        "short": "Riverbend snowfall passes 80 inches",
        "context": "Official gauge reading at Riverbend Peak.",
        "emoji": "❄️",
        "extras": ["🌨️", "⛄"],
        "source": {"market_id": 810001, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    assert not validate_written_card(
        bad_measured,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=reasons_missing,
    )
    assert reasons_missing == ["missing_measured_context"]

    # 2. Inventing an ungrounded reading+date is rejected by context_ungrounded_fact.
    reasons_invented: list[str] = []
    invented_measured = {
        **bad_measured,
        "context": "Snowpack stood at 99 inches on December 4, 2024.",
    }
    assert not validate_written_card(
        invented_measured,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=reasons_invented,
    )
    assert reasons_invented == ["context_ungrounded_fact"]

    # 3. Grounded prior reading + unit + date passes both grounding and Call 397.
    reasons_ok: list[str] = []
    good_measured = {
        **bad_measured,
        "context": "Snowpack stood at 52 inches on January 5, 2025.",
    }
    assert validate_written_card(
        good_measured,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=reasons_ok,
    ), reasons_ok

    # 4. Band card missing endpoint significance fails, explaining endpoints passes.
    reasons_band_bad: list[str] = []
    bad_band = {
        "kind": "side",
        "topic": "Odd stuff",
        "prompt": "Harbor City inflation stays between 2% and 3% in 2025",
        "short": "Harbor City 2% to 3% band",
        "context": "Harbor City measures inflation.",
        "emoji": "📈",
        "extras": ["📊", "🏦"],
        "source": {"market_id": 810002, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    assert not validate_written_card(
        bad_band,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=reasons_band_bad,
    )
    assert reasons_band_bad == ["missing_band_context"]

    reasons_band_ok: list[str] = []
    good_band = {
        **bad_band,
        "context": "Central bank targets 2% inflation while 3% is the upper ceiling.",
    }
    assert validate_written_card(
        good_band,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed="2025-01-16",
        played_fps=set(),
        reasons_out=reasons_band_ok,
    ), reasons_band_ok


@pytest.mark.asyncio
async def test_rodeo_writer_rejects_missing_measured_context_and_prompt_includes_call397(
    monkeypatch, tmp_path
):
    now = datetime(2025, 1, 15, 18, 0, tzinfo=timezone.utc)
    db, db_sync = _make_session()
    market = _seed_market(
        db_sync,
        market_id=820001,
        name="Riverbend Peak snowfall passes 80 inches before February 1, 2025",
        description="Riverbend Peak gauge snowfall measurement.",
        topic="weather",
        last_updated=now - timedelta(minutes=10),
        resolution_date=datetime(2025, 2, 15, 12, 0, tzinfo=timezone.utc),
    )

    prompt_text = _build_writer_prompt(
        market=market,
        outcome_name="Yes",
        topic="World and money",
        tags={},
        now=now,
    )
    assert "Call 397" in prompt_text
    assert "skip" in prompt_text

    daily_msgs = _build_writer_messages(
        target_day=date(2025, 1, 16),
        target_step="easy",
        needed_count=1,
        candidates=[
            {
                "id": 820001,
                "t": "Odd stuff",
                "q": market.name,
                "end": "2025-02-15",
                "o": [["Yes", 38]],
            }
        ],
    )
    assert "CALL 397" in daily_msgs[0]["content"]

    monkeypatch.setattr(bank_mod, "load_owner_card_ratings_rows", lambda *_a, **_kw: {})
    monkeypatch.setattr(
        bank_mod,
        "complete_chat_detailed",
        lambda *_a, **_kw: SimpleNamespace(
            response=SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "prompt": "Riverbend Peak snowfall passes 80 inches before February 1, 2025",
                                    "sub": "Riverbend Peak gauge snowfall measurement.",
                                    "sub_sources": [{"sentence": 1, "input": "description"}],
                                }
                            )
                        )
                    )
                ]
            )
        ),
    )

    res = await refresh_guess_rodeo_cards_bank(
        db,
        client=object(),
        now_utc=now,
        max_new_cards=1,
        max_per_topic=50,
        min_live_cards=1,
        schedule_path=tmp_path / "missing_schedule.json",
        owner_ratings_path=tmp_path / "missing_ratings.json",
    )
    assert res["llm_rejected"] == 1
    saved = db_sync.scalar(
        select(GuessRodeoCard).where(GuessRodeoCard.market_id == 820001)
    )
    assert saved is not None
    assert saved.active is False
    assert "missing_measured_context" in (saved.tags or {}).get("rejected_faults", [])


def test_reviewer2_nine_call397_edge_cases():
    # 1. Restatement with number word ("three times last year") does NOT qualify as a reading:
    assert writer_context_requirement_faults(
        "Does Cedar Coin close above $100,000 on Dec 31, 2025?",
        "Cedar Coin crossed $100,000 three times last year.",
    ) == ["missing_measured_context"]

    # 2. Bare price / index / rate levels without $ or % still require a dated reading:
    assert writer_context_requirement_faults(
        "Does Cedar Coin close above 100,000 on Dec 31, 2025?",
        "Cedar Coin closes at year end.",
    ) == ["missing_measured_context"]
    assert (
        writer_context_requirement_faults(
            "Does Cedar Coin close above 100,000 on Dec 31, 2025?",
            "Cedar Coin closed at 92,400 on Dec 10, 2025.",
        )
        == []
    )
    assert writer_context_requirement_faults(
        "Does Harbor Index close above 50,000 points in 2025?",
        "Tracks the Harbor Index at year end.",
    ) == ["missing_measured_context"]
    assert (
        writer_context_requirement_faults(
            "Does Harbor Index close above 50,000 points in 2025?",
            "Harbor Index sat at 48,100 points on Jan 10, 2025.",
        )
        == []
    )
    assert writer_context_requirement_faults(
        "Central bank cuts rates by 0.25 points in March 2025",
        "Monetary board meets in March 2025.",
    ) == ["missing_measured_context"]
    assert (
        writer_context_requirement_faults(
            "Central bank cuts rates by 0.25 points in March 2025",
            "Policy rate stood at 4.50% on Feb 1, 2025.",
        )
        == []
    )

    # 3. In-game player/race counts skip user/people/length groups and pass:
    for game_claim, game_ctx in (
        ("2 or more players score 30 points in the final", "Starters tip off Sunday."),
        ("Two players are ejected during Sunday's cup game", "Final whistle settles the call."),
        ("Devon finishes 100 meters under 9.9 seconds in the final", "Track final runs Saturday."),
    ):
        assert writer_context_requirement_faults(game_claim, game_ctx) == [], game_claim

    # 4. Money reading requires a currency symbol or currency word (not bare "40 million users"):
    assert writer_context_requirement_faults(
        "Apex Tech revenue is above $80 billion in 2025",
        "Apex Tech reported 40 million users in Q4 2024.",
    ) == ["missing_measured_context"]

    # 5. A dated reading equal to the threshold passes when it carries its own prior reading date:
    assert (
        writer_context_requirement_faults(
            "Harbor City inflation stays above 3% in December 2025",
            "Inflation was 3% last month.",
        )
        == []
    )

    # 6. Golf card ("make the cut", "shoot under 70", "final round") and marathon clock times stay game-scoped:
    for golf_claim, golf_ctx in (
        ("Will Tarn make the cut and shoot under 70 on Friday?", "Final round pairings lock Thursday."),
        ("Will Vale finish under 70 in the final round?", "Weekend pairings set the cut line."),
        ("Will the Gotham Marathon winner finish under 2:05?", "Official chip gun time settles the race."),
        ("Will Tarn record 5 or more birdies in round two?", "Course tee times start Friday morning."),
        ("Will Tarn shoot 68 strokes or fewer under par?", "Opening round begins Friday."),
    ):
        assert writer_context_requirement_faults(golf_claim, golf_ctx) == [], golf_claim

    # 7. Unlisted assets with close/settle/trade bare levels require a dated reading by claim shape:
    for bare_claim, empty_ctx, good_ctx in (
        (
            "Will Cobalt Token trade above 250 on July 1, 2025?",
            "Tracks Cobalt Token through summer.",
            "Cobalt Token traded at 210 on June 1, 2025.",
        ),
        (
            "Will the Pacific 200 settle above 42,000 on June 30, 2025?",
            "Closes at month end.",
            "Pacific 200 closed at 39,500 on May 20, 2025.",
        ),
        (
            "Will the Hang Seng finish above 25,000 on Dec 31, 2025?",
            "Hang Seng settles on the year-end close.",
            "Hang Seng closed at 22,400 on Nov 15, 2025.",
        ),
        (
            "Will the Meridian 100 end the year above 25,000 on Dec 31, 2025?",
            "Meridian 100 tracks large equities.",
            "Meridian 100 stood at 23,800 on Nov 15, 2025.",
        ),
        (
            "Will the Apex Composite end the year above 25,000?",
            "Apex Composite tracks regional equities.",
            "Apex Composite stood at 23,800 on Nov 15, 2025.",
        ),
    ):
        assert writer_context_requirement_faults(bare_claim, empty_ctx) == ["missing_measured_context"]
        assert writer_context_requirement_faults(bare_claim, good_ctx) == []

    # 8. Compact temperatures (90F) and follower counts require dated readings:
    assert writer_context_requirement_faults(
        "Will Gotham top 90F on July 4, 2025?",
        "Official station reading decides the day.",
    ) == ["missing_measured_context"]
    assert (
        writer_context_requirement_faults(
            "Will Gotham top 90F on July 4, 2025?",
            "The high at Gotham station was 84F on June 15, 2025.",
        )
        == []
    )
    assert writer_context_requirement_faults(
        "Will Rilo pass 10 million followers before July 1, 2025?",
        "Counts verified public followers on July 1, 2025.",
    ) == ["missing_measured_context"]
    assert (
        writer_context_requirement_faults(
            "Will Rilo pass 10 million followers before July 1, 2025?",
            "Rilo had 8.4 million followers on May 1, 2025.",
        )
        == []
    )
