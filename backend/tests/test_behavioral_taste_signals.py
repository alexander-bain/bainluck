"""Unit tests for the pure global behavioral taste flywheel module (#16311)."""

from __future__ import annotations

import math

import pytest

from app.utils.behavioral_taste_signals import (
    ArenaDuelCounts,
    ArenaDuelEdge,
    DiscoverInteractionCounts,
    GameCardRatingCounts,
    aggregate_arena_duel_counts,
    build_behavioral_taste_profile,
    fit_bradley_terry_scores,
    rank_taste_adjustment,
)

FORBIDDEN_PII_KEYS = {
    "user_id",
    "uid",
    "email",
    "ip",
    "ip_address",
    "session_id",
    "device_id",
    "handle",
    "username",
    "author_id",
    "voter_id",
    "rater_id",
}


class TestNeutralFallback:
    def test_zero_signal_returns_neutral_profile(self):
        profile = build_behavioral_taste_profile("item:empty", "mixed")
        assert profile.item_key == "item:empty"
        assert profile.source_kind == "mixed"
        assert profile.taste_score == 0.5
        assert profile.interest_score == 0.5
        assert profile.craft_score == 0.5
        assert profile.confidence == 0.0
        assert profile.n_eff == 0.0
        assert profile.card_rating_score is None
        assert profile.discover_score is None
        assert profile.arena_duel_score is None
        assert "low_sample" in profile.writer_prompt_flags
        assert rank_taste_adjustment(profile) == 0.0

    def test_all_zero_dataclasses_behave_like_no_signal(self):
        profile = build_behavioral_taste_profile(
            "srv-1",
            "rodeo_card",
            card_ratings=GameCardRatingCounts(),
            discover=DiscoverInteractionCounts(),
            arena=ArenaDuelCounts(),
        )
        assert profile.taste_score == 0.5
        assert profile.confidence == 0.0
        assert profile.n_eff == 0.0
        assert "low_sample" in profile.writer_prompt_flags

    def test_zero_consensus_weight_ignores_arena_stream(self):
        profile = build_behavioral_taste_profile(
            "arena:ignored",
            "arena_item",
            arena=ArenaDuelCounts(
                wins=20,
                losses=0,
                great_tags=15,
                dull_tags=0,
                consensus_weight=0.0,
            ),
        )
        assert profile.taste_score == 0.5
        assert profile.confidence == 0.0
        assert profile.n_eff == 0.0
        assert profile.arena_duel_score is None


class TestEmpiricalBayesShrinkage:
    def test_single_like_shrinks_far_below_fifty_likes(self):
        one_like = build_behavioral_taste_profile(
            "mkt:1",
            "discover_market",
            discover=DiscoverInteractionCounts(likes=1, impressions=1),
        )
        fifty_likes = build_behavioral_taste_profile(
            "mkt:50",
            "discover_market",
            discover=DiscoverInteractionCounts(likes=50, impressions=50),
        )
        assert 0.5 < one_like.taste_score < 0.6
        assert fifty_likes.taste_score > 0.85
        assert one_like.taste_score < fifty_likes.taste_score
        assert one_like.confidence < fifty_likes.confidence
        assert "low_sample" in one_like.writer_prompt_flags
        assert "high_resonance" in fifty_likes.writer_prompt_flags

    def test_single_dismiss_does_not_crater_score_or_flag_boring(self):
        one_dismiss = build_behavioral_taste_profile(
            "mkt:d1",
            "discover_market",
            discover=DiscoverInteractionCounts(dismisses=1, impressions=1),
        )
        many_dismisses = build_behavioral_taste_profile(
            "mkt:d50",
            "discover_market",
            discover=DiscoverInteractionCounts(dismisses=50, impressions=50),
        )
        assert 0.4 < one_dismiss.taste_score < 0.5
        assert many_dismisses.taste_score < 0.15
        assert "avoid_boring" not in one_dismiss.writer_prompt_flags
        assert "avoid_boring" in many_dismisses.writer_prompt_flags

    def test_passive_impressions_gently_soften_score_without_overwhelming(self):
        unseen = build_behavioral_taste_profile(
            "mkt:unseen",
            "discover_market",
            discover=DiscoverInteractionCounts(impressions=0),
        )
        ignored = build_behavioral_taste_profile(
            "mkt:ignored",
            "discover_market",
            discover=DiscoverInteractionCounts(impressions=200),
        )
        assert 0.25 < ignored.taste_score < unseen.taste_score == 0.5

    def test_pooling_across_streams_avoids_double_shrinkage(self):
        combined = build_behavioral_taste_profile(
            "item:pool",
            "mixed",
            card_ratings=GameCardRatingCounts(up=1, down=0),
            discover=DiscoverInteractionCounts(likes=1, impressions=1),
        )
        two_card_ups = build_behavioral_taste_profile(
            "item:2ups",
            "daily_card",
            card_ratings=GameCardRatingCounts(up=2, down=0),
        )
        assert math.isclose(combined.taste_score, two_card_ups.taste_score, abs_tol=1e-9)
        assert math.isclose(combined.confidence, two_card_ups.confidence, abs_tol=1e-9)


class TestInterestVsCraftSeparation:
    def test_not_interesting_penalizes_interest_not_craft(self):
        boring = build_behavioral_taste_profile(
            "srv-boring",
            "rodeo_card",
            card_ratings=GameCardRatingCounts(up=10, down=20, not_interesting=20),
        )
        assert boring.interest_score < 0.45
        assert boring.craft_score > 0.55
        assert boring.interest_score < boring.craft_score
        assert "avoid_boring" in boring.writer_prompt_flags
        assert "clarify_wording" not in boring.writer_prompt_flags

    def test_confusing_penalizes_craft_not_interest(self):
        confusing = build_behavioral_taste_profile(
            "srv-confusing",
            "rodeo_card",
            card_ratings=GameCardRatingCounts(up=10, down=20, confusing=20),
        )
        assert confusing.craft_score < 0.45
        assert confusing.interest_score > 0.55
        assert confusing.craft_score < confusing.interest_score
        assert "clarify_wording" in confusing.writer_prompt_flags
        assert "avoid_boring" not in confusing.writer_prompt_flags

    def test_all_five_down_reasons_map_to_expected_flags(self):
        profile = build_behavioral_taste_profile(
            "srv-all-reasons",
            "rodeo_card",
            card_ratings=GameCardRatingCounts(
                up=2,
                down=20,
                unknown_subject=4,
                too_hard=4,
                too_obvious=4,
                confusing=4,
                not_interesting=4,
            ),
        )
        assert profile.taste_score < 0.35
        assert profile.interest_score < 0.4
        assert profile.craft_score < 0.4

        # Each individual reason at >=25% share triggers its specific flag.
        checks = [
            (GameCardRatingCounts(up=2, down=8, unknown_subject=4), "drop_niche_subject"),
            (GameCardRatingCounts(up=2, down=8, too_hard=4), "recalibrate_difficulty"),
            (GameCardRatingCounts(up=2, down=8, too_obvious=4), "avoid_obvious"),
            (GameCardRatingCounts(up=2, down=8, confusing=4), "clarify_wording"),
            (GameCardRatingCounts(up=2, down=8, not_interesting=4), "avoid_boring"),
        ]
        for counts, expected_flag in checks:
            p = build_behavioral_taste_profile("srv-x", "rodeo_card", card_ratings=counts)
            assert expected_flag in p.writer_prompt_flags, f"missing {expected_flag}"

    def test_arena_micro_tags_separate_stale_odds_and_forced_pairing(self):
        profile = build_behavioral_taste_profile(
            "arena:craft",
            "arena_item",
            arena=ArenaDuelCounts(
                wins=5,
                losses=5,
                great_tags=4,
                keep_tags=4,
                stale_odds_tags=4,
                forced_pairing_tags=4,
                confusing_wording_tags=4,
            ),
        )
        assert "check_stale_odds" in profile.writer_prompt_flags
        assert "avoid_forced_pairing" in profile.writer_prompt_flags
        assert "clarify_wording" in profile.writer_prompt_flags
        assert profile.craft_score < profile.interest_score


class TestBradleyTerry:
    def test_empty_and_self_only_graphs(self):
        assert fit_bradley_terry_scores([]) == {}
        assert fit_bradley_terry_scores(
            [ArenaDuelEdge("a", "a", "a_better", weight=3.0)]
        ) == {}

    def test_transitivity_a_beats_b_beats_c(self):
        edges = [
            ArenaDuelEdge("A", "B", "a_better", weight=5.0),
            ArenaDuelEdge("B", "C", "a_better", weight=5.0),
            ArenaDuelEdge("A", "C", "a_better", weight=5.0),
        ]
        scores = fit_bradley_terry_scores(edges)
        assert set(scores) == {"A", "B", "C"}
        assert scores["A"] > scores["B"] > scores["C"]
        assert scores["A"] > 0.5 > scores["C"]
        assert all(0.0 < s < 1.0 for s in scores.values())

    def test_mirror_symmetry_and_order_invariance(self):
        edges_fwd = [
            ArenaDuelEdge("A", "B", "a_better", weight=2.0),
            ArenaDuelEdge("B", "C", "a_better", weight=1.0),
            ArenaDuelEdge("A", "C", "tie", weight=1.0),
        ]
        edges_rev = list(reversed(edges_fwd))
        edges_swapped = [
            ArenaDuelEdge("B", "A", "b_better", weight=2.0),
            ArenaDuelEdge("C", "B", "b_better", weight=1.0),
            ArenaDuelEdge("C", "A", "tie", weight=1.0),
        ]
        s_fwd = fit_bradley_terry_scores(edges_fwd)
        s_rev = fit_bradley_terry_scores(edges_rev)
        s_swap = fit_bradley_terry_scores(edges_swapped)
        for key in ("A", "B", "C"):
            assert math.isclose(s_fwd[key], s_rev[key], abs_tol=1e-9)
            assert math.isclose(s_fwd[key], s_swap[key], abs_tol=1e-9)

        single = fit_bradley_terry_scores([ArenaDuelEdge("X", "Y", "a_better")])
        assert math.isclose(single["X"] + single["Y"], 1.0, abs_tol=1e-9)

    def test_ties_both_great_and_both_dull_stay_exact_neutral(self):
        edges = [
            ArenaDuelEdge("A", "B", "tie"),
            ArenaDuelEdge("A", "B", "both_great"),
            ArenaDuelEdge("A", "B", "both_dull"),
        ]
        scores = fit_bradley_terry_scores(edges)
        assert math.isclose(scores["A"], 0.5, abs_tol=1e-9)
        assert math.isclose(scores["B"], 0.5, abs_tol=1e-9)

    def test_disconnected_components_stay_balanced_and_finite(self):
        edges = [
            ArenaDuelEdge("A", "B", "a_better", weight=4.0),
            ArenaDuelEdge("C", "D", "tie", weight=4.0),
        ]
        scores = fit_bradley_terry_scores(edges)
        assert scores["A"] > 0.5 > scores["B"]
        assert math.isclose(scores["A"] + scores["B"], 1.0, abs_tol=1e-9)
        assert math.isclose(scores["C"], 0.5, abs_tol=1e-9)
        assert math.isclose(scores["D"], 0.5, abs_tol=1e-9)

    def test_aggregate_arena_duel_counts_populates_bt_and_tags(self):
        edges = [
            ArenaDuelEdge("A", "B", "a_better"),
            ArenaDuelEdge("A", "B", "both_great"),
            ArenaDuelEdge("B", "C", "both_dull"),
        ]
        agg = aggregate_arena_duel_counts(edges, consensus_weight=1.5)
        assert agg["A"].wins == 1
        assert agg["A"].ties == 1
        assert agg["A"].great_tags == 1
        assert agg["B"].losses == 1
        assert agg["B"].great_tags == 1
        assert agg["B"].dull_tags == 1
        assert agg["A"].consensus_weight == 1.5
        assert agg["A"].bradley_terry_score is not None
        assert agg["A"].bradley_terry_score > agg["B"].bradley_terry_score

    def test_invalid_duel_edge_rejected(self):
        with pytest.raises(ValueError):
            ArenaDuelEdge("A", "B", "invalid_outcome")
        with pytest.raises(ValueError):
            ArenaDuelEdge("", "B", "tie")
        with pytest.raises(ValueError):
            ArenaDuelEdge("A", "B", "tie", weight=-1.0)
        with pytest.raises(ValueError):
            ArenaDuelEdge("A", "B", "tie", weight=float("nan"))


class TestRankAdjustment:
    def test_strict_bounds_and_zero_at_neutral_or_zero_confidence(self):
        max_delta = 0.15
        neutral = build_behavioral_taste_profile("item:n")
        assert rank_taste_adjustment(neutral, max_delta=max_delta) == 0.0

        extreme_pos = build_behavioral_taste_profile(
            "item:pos",
            card_ratings=GameCardRatingCounts(up=10_000, down=0),
        )
        extreme_neg = build_behavioral_taste_profile(
            "item:neg",
            card_ratings=GameCardRatingCounts(up=0, down=10_000),
        )
        d_pos = rank_taste_adjustment(extreme_pos, max_delta=max_delta)
        d_neg = rank_taste_adjustment(extreme_neg, max_delta=max_delta)
        assert 0.0 < d_pos <= max_delta
        assert -max_delta <= d_neg < 0.0
        assert math.isclose(d_pos, -d_neg, abs_tol=1e-9)

    def test_monotonic_in_confidence_and_sample_size(self):
        deltas = [
            rank_taste_adjustment(
                build_behavioral_taste_profile(
                    f"item:{n}",
                    card_ratings=GameCardRatingCounts(up=n, down=0),
                ),
                max_delta=0.15,
            )
            for n in (0, 1, 5, 15, 50, 200)
        ]
        assert deltas[0] == 0.0
        assert all(deltas[i] < deltas[i + 1] for i in range(len(deltas) - 1))
        assert all(d <= 0.15 for d in deltas)

    def test_invalid_max_delta_raises(self):
        neutral = build_behavioral_taste_profile("item:n")
        assert rank_taste_adjustment(neutral, max_delta=0.0) == 0.0
        with pytest.raises(ValueError):
            rank_taste_adjustment(neutral, max_delta=-0.1)
        with pytest.raises(ValueError):
            rank_taste_adjustment(neutral, max_delta=float("nan"))
        with pytest.raises(ValueError):
            rank_taste_adjustment(neutral, max_delta=float("inf"))


class TestPrivacyAndFeatureDict:
    def test_from_row_strips_pii_and_accepts_db_column_names(self):
        card = GameCardRatingCounts.from_row(
            {
                "card_up": 12,
                "card_down": 3,
                "down_unknown_subject": 1,
                "down_too_hard": 0,
                "down_too_obvious": 0,
                "down_confusing": 2,
                "down_not_interesting": 0,
                "user_id": "secret-user-123",
                "email": "alice@example.com",
            }
        )
        assert card.up == 12
        assert card.down == 3
        assert card.unknown_subject == 1
        assert card.confusing == 2

        disc = DiscoverInteractionCounts.from_row(
            {"likes": 8, "pins": 2, "dismisses": 1, "impressions": 40, "uid": "u1"}
        )
        assert disc.likes == 8
        assert disc.pins == 2

        arena = ArenaDuelCounts.from_row(
            {"wins": 4, "losses": 1, "ties": 1, "session_id": "s1", "ip": "1.2.3.4"}
        )
        assert arena.wins == 4

    def test_feature_dict_finite_numeric_only_and_zero_pii(self):
        profile = build_behavioral_taste_profile(
            "srv-42",
            "rodeo_card",
            card_ratings=GameCardRatingCounts(up=15, down=5, confusing=3, not_interesting=2),
            discover=DiscoverInteractionCounts(
                likes=12, pins=4, detail_clicks=10, dismisses=3, impressions=100
            ),
            arena=ArenaDuelCounts(
                wins=8,
                losses=2,
                ties=1,
                great_tags=5,
                keep_tags=3,
                dull_tags=1,
                drop_tags=0,
                consensus_weight=1.2,
                bradley_terry_score=0.78,
            ),
        )
        feats = profile.to_feature_dict()
        assert len(feats) >= 25
        assert FORBIDDEN_PII_KEYS.isdisjoint(feats.keys())
        assert "item_key" not in feats
        assert "source_kind" not in feats
        for key, value in feats.items():
            assert isinstance(value, (int, float)) and not isinstance(value, bool), key
            assert math.isfinite(value), f"non-finite value for {key}: {value}"

        summary = profile.to_summary_dict()
        assert FORBIDDEN_PII_KEYS.isdisjoint(summary.keys())
        assert FORBIDDEN_PII_KEYS.isdisjoint(summary["features"].keys())

    def test_sanitizes_negative_and_non_finite_inputs(self):
        counts = GameCardRatingCounts(up=-5, down=float("nan"), confusing=-1)  # type: ignore[arg-type]
        assert counts.up == 0
        assert counts.down == 0
        assert counts.confusing == 0

        arena = ArenaDuelCounts(
            wins=3,
            losses=1,
            consensus_weight=float("nan"),
            bradley_terry_score=float("inf"),
        )
        assert arena.consensus_weight == 0.0
        assert arena.bradley_terry_score is None
