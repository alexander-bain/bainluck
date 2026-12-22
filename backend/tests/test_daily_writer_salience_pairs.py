"""Unit tests for Bridge 3: non-fresh Daily salience scoring and relational versus pairing."""

from __future__ import annotations

import inspect

from app.utils.guess_daily_writer import (
    score_daily_candidate_salience,
    suggest_daily_relational_versus_pairs,
)


def test_salience_signature_has_no_freshness_params() -> None:
    sig = inspect.signature(score_daily_candidate_salience)
    param_names = set(sig.parameters.keys())
    assert "is_fresh" not in param_names
    assert "created_at" not in param_names
    assert "updated_at" not in param_names


def test_salience_rewards_fun_flag_guessable_odds_and_marquee_penalizes_locks_and_slices() -> None:
    fun_score = score_daily_candidate_salience(
        "Will Lakers win the NBA Finals?",
        [{"outcome_name": "Yes", "pct": 48}],
        topic="Sports",
        is_fun_flagged=True,
    )
    plain_marquee = score_daily_candidate_salience(
        "Will Lakers win the NBA Finals?",
        [{"outcome_name": "Yes", "pct": 48}],
        topic="Sports",
        is_fun_flagged=False,
    )
    lock_score = score_daily_candidate_salience(
        "Will Lakers win the NBA Finals?",
        [{"outcome_name": "Yes", "pct": 96}],
        topic="Sports",
        is_fun_flagged=False,
    )
    longshot_lock = score_daily_candidate_salience(
        "Will Lakers win the NBA Finals?",
        [{"outcome_name": "Yes", "pct": 4}],
        topic="Sports",
        is_fun_flagged=False,
    )
    slice_score = score_daily_candidate_salience(
        "Will quarterly widget volume finish between 100 and 120?",
        [{"outcome_name": "Yes", "pct": 50}],
        topic="Odd stuff",
        is_fun_flagged=False,
    )
    generic_mid = score_daily_candidate_salience(
        "Will quarterly widget volume exceed 120?",
        [{"outcome_name": "Yes", "pct": 50}],
        topic="Odd stuff",
        is_fun_flagged=False,
    )
    assert fun_score > plain_marquee > generic_mid
    assert plain_marquee > lock_score
    assert plain_marquee > longshot_lock
    assert generic_mid > slice_score


def test_relational_versus_pairs_spread_priority_and_family_safety() -> None:
    candidates = [
        # Approved pair (spread = 18 pts)
        {"id": 10, "t": "Sports", "q": "Will Lakers reach the conference finals?", "o": [["Yes", 40]]},
        {"id": 11, "t": "Odd stuff", "q": "Will Netflix win Best Picture at the Oscars?", "o": [["Yes", 58]]},
        # Same-city bridge (spread = 16 pts)
        {"id": 12, "t": "Sports", "q": "Will Dodgers win the World Series?", "o": [["Yes", 24]]},
        # Spread too small (3 pts) -> excluded
        {"id": 13, "t": "Sports", "q": "Will Lakers lead division in May?", "o": [["Yes", 43]]},
        # Spread too wide (45 pts) -> excluded
        {"id": 14, "t": "Sports", "q": "Will Lakers sign a veteran guard?", "o": [["Yes", 85]]},
        # Same-entity pair (Apple) with 20 pt spread
        {"id": 20, "t": "Odd stuff", "q": "Will Apple announce a foldable device?", "o": [["Yes", 32]]},
        {"id": 21, "t": "Odd stuff", "q": "Will Apple release new headset hardware?", "o": [["Yes", 52]]},
        # Cross-topic marquee pair (Taylor Swift Grammys vs Fed rate cut, spread = 22 pts)
        {"id": 30, "t": "Stars", "q": "Will Taylor Swift win at the Grammys?", "o": [["Yes", 62]]},
        {"id": 31, "t": "Odd stuff", "q": "Will Federal Reserve announce a rate cut?", "o": [["Yes", 40]]},
        # Disallowed subjects (election, war, esports) -> MUST be excluded even if approved
        {"id": 90, "t": "Odd stuff", "q": "Will the primary election turnout pass 60%?", "o": [["Yes", 55]]},
        {"id": 91, "t": "Odd stuff", "q": "Will a ceasefire end the war before July?", "o": [["Yes", 35]]},
        {"id": 92, "t": "Sports", "q": "Will Cloud9 win the Valorant championship?", "cat": "esports", "o": [["Yes", 45]]},
    ]

    pairs = suggest_daily_relational_versus_pairs(
        candidates,
        approved_pairs=frozenset({(10, 11), (90, 91)}),
        min_spread_pts=8,
        max_spread_pts=30,
        max_pairs=12,
    )
    assert pairs, "Expected relational pairs"
    # Approved safe pair (10, 11) must lead the list
    assert pairs[0]["pair_key"] == (10, 11)
    assert pairs[0]["owner_approved"] is True
    assert pairs[0]["bridge_kind"] == "owner_approved"

    # All spreads strictly within 8..30 pts and zero disallowed IDs
    disallowed_ids = {90, 91, 92}
    for row in pairs:
        assert 8 <= row["spread_pts"] <= 30
        assert row["left_market_id"] not in disallowed_ids
        assert row["right_market_id"] not in disallowed_ids

    pair_keys = {row["pair_key"] for row in pairs}
    assert (10, 13) not in pair_keys  # spread too small
    assert (10, 14) not in pair_keys  # spread too wide
    assert (20, 21) in pair_keys      # same entity (Apple)
    kinds = {row["bridge_kind"] for row in pairs}
    assert "same_entity" in kinds
    assert "cross_topic_marquee" in kinds
