"""Tests for the learned two-head taste and relational synergy model.

Verifies:
- Continuous soft scoring with zero category hard-bans.
- Alex's exact mention-market examples (Apple<->Google and Netflix football vs.
  Taylor Swift rise strongly, while Eli Lilly 'ESMO' vs. Mastercard 'Holiday'
  and BAFTA Make Up & Hair stay low).
- Integration into Discover salience boost and relational pair bundles.
- Integration into Daily Challenge bank selection and Card #1 opener promotion.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.utils.exceptional_discover_cards import (
    compute_non_fresh_salience_boost,
    discover_relational_pair_bundles,
)
from app.utils.guess_daily import _pick_step_primaries
from app.utils.live_taste_model import (
    load_weights,
    score_pair_taste,
    score_standalone_taste,
)


def test_weights_artifact_loads_with_validation_metadata() -> None:
    artifact = load_weights()
    assert artifact["version"] == "live_taste_weights_v1"
    val = artifact["validation"]
    assert val["train_rows_non_sealed"] >= 500
    assert 0.5 < val["oof_5fold_auc"] <= 1.0


def test_standalone_soft_scores_separate_marquee_from_obscure_without_bans() -> None:
    oscars = score_standalone_taste(
        "Oscars Best Picture Winner",
        "entertainment",
        top_prob=0.45,
        volume_24h=50000,
    )
    makeup = score_standalone_taste(
        "BAFTA Film Awards: Best Make Up & Hair",
        "entertainment",
        top_prob=0.45,
        volume_24h=50000,
    )
    esmo = score_standalone_taste(
        "Will Eli Lilly say 'ESMO' on its earnings call?",
        "economics",
        top_prob=0.45,
        volume_24h=50000,
    )
    nhl_prop = score_standalone_taste(
        "Auston Matthews 50+ goals this NHL season",
        "sports",
        top_prob=0.45,
        volume_24h=50000,
    )

    assert oscars > 0.75
    assert 0.0 < makeup < 0.30
    assert 0.0 < esmo < 0.20
    assert 0.0 < nhl_prop < 0.35
    assert oscars > nhl_prop > makeup > esmo


def test_mention_markets_rise_when_familiar_and_synergistic_not_banned() -> None:
    apple_google = score_pair_taste(
        {
            "title": "Will Apple mention Google on its earnings call?",
            "category": "tech",
            "probability": 0.40,
            "volume_24h": 30000,
        },
        {
            "title": "Will Google mention Apple on its earnings call?",
            "category": "tech",
            "probability": 0.58,
            "volume_24h": 30000,
        },
    )
    netflix_foil = score_pair_taste(
        {
            "title": "Will Netflix mention football?",
            "category": "entertainment",
            "probability": 0.62,
            "volume_24h": 25000,
        },
        {
            "title": "Will Netflix mention Taylor Swift?",
            "category": "entertainment",
            "probability": 0.40,
            "volume_24h": 25000,
        },
    )
    lilly_mastercard = score_pair_taste(
        {
            "title": "Will Eli Lilly say 'ESMO' on its earnings call?",
            "category": "economics",
            "probability": 0.40,
            "volume_24h": 25000,
        },
        {
            "title": "Will Mastercard say 'Holiday' on its earnings call?",
            "category": "economics",
            "probability": 0.58,
            "volume_24h": 25000,
        },
    )

    assert apple_google["archetype"] == "reciprocal_cross_mention"
    assert apple_google["synergy_lift"] > 0.15
    assert apple_google["score"] > 0.78

    assert netflix_foil["archetype"] == "same_subject_cultural_foil"
    assert netflix_foil["synergy_lift"] > 0.12
    assert netflix_foil["score"] > 0.75

    assert lilly_mastercard["score"] < 0.35
    assert apple_google["score"] > lilly_mastercard["score"] + 0.45
    assert netflix_foil["score"] > lilly_mastercard["score"] + 0.40


def test_discover_salience_boost_and_reciprocal_pair_bundle() -> None:
    oscars_boost = compute_non_fresh_salience_boost(
        "Oscars Best Picture Winner",
        "entertainment",
        top_prob=0.50,
        volume_24h=50000,
    )
    makeup_boost = compute_non_fresh_salience_boost(
        "BAFTA Film Awards: Best Make Up & Hair",
        "entertainment",
        top_prob=0.50,
        volume_24h=50000,
    )
    esmo_boost = compute_non_fresh_salience_boost(
        "Will Eli Lilly say 'ESMO' on its earnings call?",
        "economics",
        top_prob=0.50,
        volume_24h=50000,
    )
    assert oscars_boost > makeup_boost * 2.0
    assert oscars_boost > esmo_boost * 3.0
    assert esmo_boost > 0.0

    candidates = [
        {
            "market_id": 101,
            "group_id": "g-apple",
            "title": "Will Apple mention Google on its earnings call?",
            "category": "tech",
            "probability": 0.40,
            "volume_24h": 50000,
            "status": "open",
        },
        {
            "market_id": 102,
            "group_id": "g-google",
            "title": "Will Google mention Apple on its earnings call?",
            "category": "tech",
            "probability": 0.58,
            "volume_24h": 50000,
            "status": "open",
        },
        {
            "market_id": 201,
            "group_id": "g-nyc-a",
            "title": "Over 40 inches of snow in New York?",
            "category": "weather",
            "probability": 0.45,
            "volume_24h": 5000,
            "status": "open",
        },
        {
            "market_id": 202,
            "group_id": "g-nyc-b",
            "title": "New York Knicks win NBA Finals?",
            "category": "sports",
            "probability": 0.25,
            "volume_24h": 5000,
            "status": "open",
        },
    ]
    bundles = discover_relational_pair_bundles(
        candidates,
        verified_pairs={("101", "102"): True, ("201", "202"): True},
        max_bundles=5,
    )
    assert len(bundles) == 2
    assert bundles[0]["story_key"] == "story:entity_apple_google"
    assert "Apple" in bundles[0]["headline"] and "Google" in bundles[0]["headline"]


def test_daily_opener_prefers_broad_marquee_card_over_nhl_player_prop() -> None:
    pool = [
        (
            "fp_nhl",
            {
                "id": "e1",
                "kind": "side",
                "topic": "Sports",
                "prompt": "Auston Matthews scores 50+ goals this NHL season",
                "short": "Matthews 50 goals",
                "context": "Regular season NHL goal total prop.",
                "ours": False,
            },
        ),
        (
            "fp_oscars",
            {
                "id": "e2",
                "kind": "side",
                "topic": "Stars",
                "prompt": "An upset wins Oscars Best Picture",
                "short": "Oscars Best Picture",
                "context": "Academy Awards flagship film prize.",
                "ours": False,
            },
        ),
        (
            "fp_openai",
            {
                "id": "e3",
                "kind": "side",
                "topic": "Money",
                "prompt": "OpenAI completes an IPO this year",
                "short": "OpenAI IPO",
                "context": "Will OpenAI go public on a major US exchange?",
                "ours": False,
            },
        ),
        (
            "fp_vs1",
            {
                "id": "v1",
                "kind": "versus",
                "topic": "Stars",
                "prompt": "Which is more likely?",
                "options": [
                    {"outcome_name": "Will Netflix mention football?"},
                    {"outcome_name": "Will Netflix mention Taylor Swift?"},
                ],
                "ours": True,
            },
        ),
        (
            "fp_vs2",
            {
                "id": "v2",
                "kind": "versus",
                "topic": "Money",
                "prompt": "Which is more likely?",
                "options": [
                    {"outcome_name": "Will Apple mention Google on its earnings call?"},
                    {"outcome_name": "Will Google mention Apple on its earnings call?"},
                ],
                "ours": False,
            },
        ),
        (
            "fp_sb",
            {
                "id": "e4",
                "kind": "side",
                "topic": "Sports",
                "prompt": "A wildcard team wins the Super Bowl",
                "short": "Super Bowl wildcard",
                "context": "NFL championship game outcome.",
                "ours": False,
            },
        ),
    ]
    day_str = (datetime.now(UTC) + timedelta(days=30)).date().isoformat()
    chosen = _pick_step_primaries(
        day_str,
        "easy",
        pool,
        desired_kinds=("side", "versus", "side", "versus", "side"),
        recent_fps=set(),
        topic_counts={"Sports": 0, "Stars": 0, "Money": 0},
        topics=("Sports", "Stars", "Money"),
    )
    assert chosen is not None
    assert len(chosen) == 5
    chosen_fps = {fp for fp, _ in chosen}
    assert "fp_nhl" not in chosen_fps
    assert chosen[0][0] in {"fp_oscars", "fp_openai", "fp_sb"}
