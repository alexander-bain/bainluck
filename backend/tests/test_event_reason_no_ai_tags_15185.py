"""#15185 (Call 236) — No note under a game card comes from an AI-assigned tag."""

from __future__ import annotations

from app.utils.event_taxonomy import ALLOWED_TAGS
from app.utils.feed_reasons import generate_event_reason

_FORMER_TAG_REASONS = (
    "narrative:historic_rivalry",
    "narrative:rivalry",
    "stakes:elimination",
    "stakes:clinch",
    "stakes:title_defense",
    "narrative:cinderella",
    "narrative:revenge_game",
    "narrative:rematch",
    "narrative:farewell_tour",
    "narrative:comeback",
    "stakes:record_chase",
    "stakes:must_win",
    "audience:national_interest",
    "narrative:david_vs_goliath",
)


def test_every_taxonomy_tag_alone_produces_empty_event_reason_15185() -> None:
    """Every taxonomy tag alone (and all 14 formerly-mapped tags together) returns ''."""
    all_tags = sorted(f"{ns}:{val}" for ns, vals in ALLOWED_TAGS.items() for val in vals)
    assert len(all_tags) >= 178

    offenders: list[tuple[str, str]] = []
    for tag in all_tags:
        reason = generate_event_reason(
            home_team="Atlanta Hawks",
            away_team="Boston Celtics",
            status="scheduled",
            highlight_reasons=[],
            event_tags=[tag],
        )
        if reason != "":
            offenders.append((tag, reason))

    assert offenders == [], f"AI tags still synthesized event reasons: {offenders}"

    combined = generate_event_reason(
        home_team="Atlanta Hawks",
        away_team="Boston Celtics",
        status="scheduled",
        highlight_reasons=[],
        event_tags=list(_FORMER_TAG_REASONS),
    )
    assert combined == ""


def test_measured_and_scheduled_event_reasons_unchanged_15185() -> None:
    """Measured odds/time/result notes stay intact even when AI tags are present."""
    ai_tags = ["narrative:rivalry", "audience:national_interest"]

    moved = generate_event_reason(
        home_team="Atlanta Hawks",
        away_team="Boston Celtics",
        status="scheduled",
        highlight_reasons=["major_prob_swing"],
        home_probability=0.63,
        opening_home_prob=0.48,
        event_tags=ai_tags,
    )
    assert moved == "Atlanta Hawks odds shifted 15% since open"

    starting_soon = generate_event_reason(
        home_team="Atlanta Hawks",
        away_team="Boston Celtics",
        status="scheduled",
        highlight_reasons=["starting_soon"],
        event_tags=ai_tags,
    )
    assert starting_soon == "Starting soon"

    starting_soon_close = generate_event_reason(
        home_team="Atlanta Hawks",
        away_team="Boston Celtics",
        status="scheduled",
        highlight_reasons=["starting_soon", "close_matchup"],
        event_tags=ai_tags,
    )
    assert starting_soon_close == "Starting soon \u2014 close matchup"

    starting_very_soon = generate_event_reason(
        home_team="Atlanta Hawks",
        away_team="Boston Celtics",
        status="scheduled",
        highlight_reasons=["starting_very_soon"],
        event_tags=ai_tags,
    )
    assert starting_very_soon == "Starting in under an hour"

    live_even = generate_event_reason(
        home_team="Atlanta Hawks",
        away_team="Boston Celtics",
        status="live",
        highlight_reasons=["very_close"],
        event_tags=ai_tags,
    )
    assert live_even == "Virtually even"

    live_tight = generate_event_reason(
        home_team="Atlanta Hawks",
        away_team="Boston Celtics",
        status="live",
        highlight_reasons=["close_matchup"],
        event_tags=ai_tags,
    )
    assert live_tight == "Tight game"

    upset = generate_event_reason(
        home_team="Atlanta Hawks",
        away_team="Boston Celtics",
        status="completed",
        highlight_reasons=["upset"],
        home_score=110,
        away_score=100,
        opening_home_prob=0.28,
        prematch_percents={"home": 28, "away": 72},
        event_tags=ai_tags,
    )
    assert "Atlanta Hawks" in upset
    assert "underdog" in upset
