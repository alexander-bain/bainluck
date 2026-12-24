"""Tests for zero-latency Discover sleeper selection, card compilation, and combo bundles."""

from __future__ import annotations

import itertools
from typing import Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.private_card_drafts import Draft, Line
from app.utils import game_cards_label_batch as game
from app.utils.exceptional_discover_cards import (
    ALLOWED_COMBINATION_GENERATORS,
    clean_reader_option_label,
    compile_combination_card,
    compile_discover_combination_bundle,
    compile_playable_card_draft,
    compute_non_fresh_salience_boost,
    discover_relational_pair_bundles,
    is_discover_junk_v9,
    select_odd_and_culture_sleepers,
)
from app.utils.graded_card import rendered_card_percents


class _Pr16307Card(BaseModel):
    """Mirror of PR #16307's extended Card schema with optional layout/source."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    prompt_text: str = Field(min_length=1, max_length=500)
    sub_text: str = Field("", max_length=700)
    category: str = Field("", max_length=60)
    date_line: str = Field("", max_length=80)
    preview_rows: list[Line] = Field(default_factory=list, max_length=12)
    footer_note: str | None = Field(None, max_length=600)
    layout: Literal["rows", "binary"] | None = None
    source: Literal["guess", "discover"] | None = None

    @model_validator(mode="after")
    def check_layout(self):
        if self.layout == "binary":
            if len(self.preview_rows) != 2:
                raise ValueError("Binary cards require exactly two rows.")
            first, second = self.preview_rows
            if (first.percent is not None, first.display_value is not None) != (
                second.percent is not None,
                second.display_value is not None,
            ):
                raise ValueError("Binary rows must use the same representation.")
        return self


class _Pr16307Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=False)
    draft_id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,119}$")
    card: _Pr16307Card


def _project_pr16307(draft_dict: dict[str, object]) -> dict[str, object]:
    """Mirror of PR #16307 private_card_drafts._read_import projection."""
    row = _Pr16307Draft.model_validate(draft_dict)
    args = row.card.model_dump()
    explicit_layout = args.pop("layout", None)
    explicit_source = args.pop("source", None)
    item = game._game_card_triage_item(
        item_key=row.draft_id,
        source=explicit_source or "guess",
        **args,
    )
    if explicit_layout is not None:
        item["card"]["layout"] = explicit_layout
    if explicit_source == "discover":
        item["prompt"] = "Great, keep, fix, dull, or drop this card?"
        item["card"]["what_to_check"] = [
            "Would you want to see this card in Discover? Is it clear on one read?"
        ]
    return item

FORBIDDEN_INTERNAL_MARKERS = (
    "blind research",
    "wave ",
    "combinations · ",
    "grade the pairing",
    "dull =",
    "keep =",
)


def _assert_no_forbidden_markers(obj: object) -> None:
    if isinstance(obj, str):
        low = obj.lower()
        for marker in FORBIDDEN_INTERNAL_MARKERS:
            assert marker not in low, f"Found forbidden internal marker {marker!r} in {obj!r}"
    elif isinstance(obj, dict):
        for v in obj.values():
            _assert_no_forbidden_markers(v)
    elif isinstance(obj, list):
        for v in obj:
            _assert_no_forbidden_markers(v)


def _assert_balanced_parens(text: str) -> None:
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            assert depth >= 0, f"Unmatched ')' in {text!r}"
    assert depth == 0, f"Unmatched '(' in {text!r}"


class TestCleanReaderOptionLabel:
    def test_nested_grammy_parenthetical_preserves_subject_and_award(self) -> None:
        raw = (
            "Star Wars: The Mandalorian and Grogu "
            "(Grammy Winner: Best Score Soundtrack For Visual Media "
            "(Includes Film And Television))"
        )
        cleaned = clean_reader_option_label(raw, max_len=90)
        assert len(cleaned) <= 90
        _assert_balanced_parens(cleaned)
        assert "The Mandalorian and Grogu" in cleaned
        assert "Grammy" in cleaned
        assert "Best Score Soundtrack" in cleaned
        assert "Includes Film" not in cleaned
        assert "Winner:" not in cleaned

        compacted = clean_reader_option_label(raw, max_len=75)
        assert len(compacted) <= 75
        _assert_balanced_parens(compacted)
        assert compacted.startswith("Star Wars: ")
        assert "The Mandalorian and Grogu" in compacted
        assert "Best Score Soundtrack" in compacted

        tighter = clean_reader_option_label(raw, max_len=65)
        assert len(tighter) <= 65
        _assert_balanced_parens(tighter)
        assert not tighter.startswith("Star Wars: ")
        assert "The Mandalorian and Grogu" in tighter
        assert "Best Score Soundtrack" in tighter

    def test_actor_award_collapses_to_lead_actor(self) -> None:
        raw = (
            "Dwayne Johnson (Actor Award for Outstanding Performance "
            "by a Male Actor in a Leading Role)"
        )
        cleaned = clean_reader_option_label(raw, max_len=90)
        assert cleaned == "Dwayne Johnson — Actor Award, Lead Actor"
        _assert_balanced_parens(cleaned)

    def test_short_labels_untouched(self) -> None:
        assert clean_reader_option_label("Yes") == "Yes"
        assert clean_reader_option_label("No") == "No"
        assert clean_reader_option_label("The Odyssey") == "The Odyssey"
        assert clean_reader_option_label("Team USA (2028)") == "Team USA (2028)"

    def test_unmatched_parens_are_stripped(self) -> None:
        cleaned = clean_reader_option_label("Festival Pick (unclosed qualifier")
        _assert_balanced_parens(cleaned)
        assert "Festival Pick" in cleaned

    def test_extreme_length_truncates_cleanly_within_max_len(self) -> None:
        raw = (
            "Very Long Franchise Title: An Extraordinarily Verbose Subtitle Entry "
            "(Best Motion Picture - Animated and Special Achievement in Visual Storytelling "
            "(Includes Film And Television))"
        )
        cleaned = clean_reader_option_label(raw, max_len=48)
        assert len(cleaned) <= 48
        _assert_balanced_parens(cleaned)


class TestCompilePlayableCardDraft:
    def _sample_item(self) -> dict[str, object]:
        return {
            "draft_id": "awards-soundtrack-1",
            "prompt_text": "Which film leads the 2027 soundtrack race?",
            "category": "entertainment_celebrity",
            "options": [
                {
                    "label": (
                        "Star Wars: The Mandalorian and Grogu "
                        "(Grammy Winner: Best Score Soundtrack For Visual Media "
                        "(Includes Film And Television))"
                    ),
                    "probability": 0.42,
                },
                {
                    "label": (
                        "Dwayne Johnson (Actor Award for Outstanding Performance "
                        "by a Male Actor in a Leading Role)"
                    ),
                    "probability": 0.31,
                },
                {"label": "The Odyssey", "percent": 18},
                {"label": "Hamnet", "percent": 9},
            ],
            "reveal_text": "The Mandalorian and Grogu sits ahead on Kalshi and Polymarket.",
        }

    def test_game_hidden_odds_validates_against_draft_schema(self) -> None:
        draft_dict = compile_playable_card_draft(self._sample_item(), mode="game_hidden_odds")
        draft = Draft.model_validate(draft_dict)
        assert draft.draft_id == "awards-soundtrack-1"
        assert draft.card.sub_text == ""
        assert draft.card.category == "Daily · Culture"
        assert draft.card.date_line == "Pick 1 of 4"
        assert draft.card.footer_note is None
        assert len(draft.card.preview_rows) == 4
        for row in draft.card.preview_rows:
            assert row.percent is None
            assert row.display_value == "Hidden"
            assert len(row.label) <= 240
        _assert_no_forbidden_markers(draft_dict)

    def test_game_with_reveal_validates_and_includes_reveal_footer(self) -> None:
        draft_dict = compile_playable_card_draft(self._sample_item(), mode="game_with_reveal")
        draft = Draft.model_validate(draft_dict)
        assert draft.card.sub_text == ""
        assert draft.card.category == "Daily · Culture"
        assert draft.card.footer_note is not None
        assert draft.card.footer_note.startswith("At the reveal: ")
        assert len(draft.card.footer_note) <= 600
        assert [r.percent for r in draft.card.preview_rows] == [42, 31, 18, 9]
        assert all(r.display_value is None for r in draft.card.preview_rows)
        _assert_no_forbidden_markers(draft_dict)

    def test_discover_mode_validates_with_head_to_head_and_no_footer(self) -> None:
        item = {
            "market_id": 7741,
            "title": "Who wins Best Director?",
            "category": "tech_ai",
            "options": [
                {"name": "Alpha Studio", "prob": 0.64},
                {"name": "Beta Studio", "prob": 0.36},
            ],
        }
        # Default emits #16307 Discover identity (source="discover", layout="rows").
        draft_dict = compile_playable_card_draft(item, mode="discover")
        draft = _Pr16307Draft.model_validate(draft_dict)
        assert draft.draft_id == "market-7741"
        assert draft.card.source == "discover"
        assert draft.card.layout == "rows"
        assert draft.card.category == "Tech & AI"
        assert draft.card.date_line == "Head-to-head"
        assert draft.card.footer_note is None
        assert draft.card.sub_text == ""
        assert [(r.label, r.percent) for r in draft.card.preview_rows] == [
            ("Alpha Studio", 64),
            ("Beta Studio", 36),
        ]
        _assert_no_forbidden_markers(draft_dict)

        # legacy_v1=True omits layout/source for pre-#16307 Draft schema.
        legacy_dict = compile_playable_card_draft(item, mode="discover", legacy_v1=True)
        legacy = Draft.model_validate(legacy_dict)
        assert "layout" not in legacy_dict["card"]
        assert "source" not in legacy_dict["card"]
        assert legacy.card.category == "Tech & AI"
        _assert_no_forbidden_markers(legacy_dict)

    def test_checker_repro_discover_25_binary_and_25_triple_projection(self) -> None:
        binary_count = 0
        triple_count = 0
        for i in range(25):
            yn_item = {
                "draft_id": f"disc-bin-{i}",
                "prompt_text": f"Will synthetic event {i} resolve Yes?",
                "category": "culture",
                "options": [
                    {"label": "Yes", "probability": 0.55},
                    {"label": "No", "probability": 0.45},
                ],
            }
            projected = _project_pr16307(compile_playable_card_draft(yn_item, mode="discover"))
            assert projected["card"]["source"] == "discover"
            assert projected["card"]["layout"] == "binary"
            assert projected["prompt"] == "Great, keep, fix, dull, or drop this card?"
            binary_count += 1

            triple_item = {
                "draft_id": f"disc-tri-{i}",
                "prompt_text": f"Who wins synthetic trio race {i}?",
                "category": "culture",
                "options": [
                    {"label": f"Alpha {i}", "probability": 0.50},
                    {"label": f"Beta {i}", "probability": 0.30},
                    {"label": f"Gamma {i}", "probability": 0.20},
                ],
            }
            projected_tri = _project_pr16307(
                compile_playable_card_draft(triple_item, mode="discover")
            )
            assert projected_tri["card"]["source"] == "discover"
            assert projected_tri["card"]["layout"] == "rows"
            assert projected_tri["prompt"] == "Great, keep, fix, dull, or drop this card?"
            triple_count += 1

        assert binary_count == 25
        assert triple_count == 25

    def test_checker_repro_option_counts_2_to_12_kept_and_13_to_15_rejected(self) -> None:
        for mode in ("game_hidden_odds", "game_with_reveal", "discover"):
            for n in range(2, 13):
                item = {
                    "draft_id": f"opt-{mode}-{n}",
                    "prompt_text": f"Pick from {n} synthetic options?",
                    "category": "culture",
                    "options": [
                        {"label": f"Choice {idx}", "probability": 0.05}
                        for idx in range(n)
                    ],
                }
                compiled = compile_playable_card_draft(item, mode=mode)
                assert len(compiled["card"]["preview_rows"]) == n

            for n in (13, 14, 15):
                item = {
                    "draft_id": f"opt-over-{mode}-{n}",
                    "prompt_text": f"Pick from {n} synthetic options?",
                    "category": "culture",
                    "options": [
                        {"label": f"Choice {idx}", "probability": 0.05}
                        for idx in range(n)
                    ],
                }
                with pytest.raises(ValueError, match="Too many options"):
                    compile_playable_card_draft(item, mode=mode)

    def test_rejects_placeholder_prompt_and_internal_study_labels(self) -> None:
        base = self._sample_item()
        with pytest.raises(ValueError):
            compile_playable_card_draft({**base, "prompt_text": "<TBD>"})
        with pytest.raises(ValueError):
            compile_playable_card_draft({**base, "prompt_text": "N/A"})
        with pytest.raises(ValueError):
            compile_playable_card_draft(
                {**base, "prompt_text": "Blind research Wave 3: which film wins?"}
            )
        with pytest.raises(ValueError):
            compile_playable_card_draft(
                {**base, "prompt_text": "Combinations · Grade the pairing"}
            )
        with pytest.raises(ValueError):
            compile_playable_card_draft({**base, "prompt_text": "Dull = skip, Keep = ship"})

    def test_rejects_identical_duplicate_labels(self) -> None:
        item = {
            "draft_id": "dup-test",
            "prompt_text": "Which contender wins?",
            "category": "sports",
            "options": [
                {"label": "Alex Rivera", "percent": 55},
                {"label": "Alex Rivera", "percent": 45},
            ],
        }
        with pytest.raises(ValueError, match="Duplicate"):
            compile_playable_card_draft(item, mode="discover")

    def test_disambiguates_distinct_raw_labels_that_collide_when_cleaned(self) -> None:
        item = {
            "draft_id": "disamb-test",
            "prompt_text": "Which long nominee label wins?",
            "category": "culture",
            "options": [
                {"label": "The Show (Winner: Alpha Category)", "percent": 52, "disambiguator": "Drama"},
                {"label": "The Show (Winner: Alpha Category)", "percent": 48, "disambiguator": "Comedy"},
            ],
        }
        draft = _Pr16307Draft.model_validate(compile_playable_card_draft(item, mode="discover"))
        assert draft.card.source == "discover"
        assert draft.card.layout == "rows"
        labels = [row.label for row in draft.card.preview_rows]
        assert len(set(labels)) == 2

    def test_rejects_invalid_mode_and_boolean_percent(self) -> None:
        with pytest.raises(ValueError, match="Unsupported mode"):
            compile_playable_card_draft(self._sample_item(), mode="invalid")
        bad_opt = {
            **self._sample_item(),
            "options": [
                {"label": "Yes", "percent": True},
                {"label": "No", "percent": False},
            ],
        }
        with pytest.raises(ValueError, match="Boolean"):
            compile_playable_card_draft(bad_opt, mode="discover")


class TestCompileDiscoverCombinationBundle:
    @pytest.mark.parametrize(
        "generator",
        [
            "G1_parallel_family",
            "G2_persona_crossroads",
            "G5b_longshot_yardstick",
            "G6_llm_scout",
        ],
    )
    def test_all_four_generators_compile_clean_bundles(self, generator: str) -> None:
        combo = {
            "source_generator": generator,
            "story_key": "awards_season_2027",
            "headline": "Two big awards calls side by side",
            "category": "entertainment_celebrity",
            "tier2_verified": True,
            "members": [
                {
                    "label": (
                        "Dwayne Johnson (Actor Award for Outstanding Performance "
                        "by a Male Actor in a Leading Role)"
                    ),
                    "probability": 0.31,
                    "market_id": 101,
                },
                {
                    "label": "The Odyssey wins Best Picture",
                    "percent": 58,
                    "market_id": 102,
                },
            ],
        }
        # Which surface may show each one: tests/test_card_surfaces_16373.py.
        bundle = compile_combination_card(combo)
        on_discover = bundle["surface"] == "discover"
        assert bundle["type"] == ("bundle" if on_discover else "game_card")
        assert bundle["story_key"] == "story:awards_season_2027"
        assert bundle["headline"] == "Two big awards calls side by side"
        assert bundle["category"] == "Culture"
        assert bundle["source_generator"] == generator
        assert bundle["why_now"]
        assert len(bundle["members"]) == 2
        assert bundle["members"][0]["label"] == "Dwayne Johnson — Actor Award, Lead Actor"
        assert bundle["members"][0]["probability"] == pytest.approx(0.31)
        assert bundle["members"][1]["probability"] == pytest.approx(0.58)
        _assert_no_forbidden_markers(bundle)

    def test_rejects_unverified_and_insufficient_members(self) -> None:
        with pytest.raises(ValueError, match="unverified"):
            compile_discover_combination_bundle(
                {
                    "source_generator": "G1_parallel_family",
                    "story_key": "story:test",
                    "headline": "Valid headline",
                    "tier2_verified": False,
                    "members": [
                        {"label": "Market A", "probability": 0.2, "market_id": 1},
                        {"label": "Market B", "probability": 0.8, "market_id": 2},
                    ],
                }
            )
        with pytest.raises(ValueError, match="Duplicate"):
            compile_discover_combination_bundle(
                {
                    "source_generator": "G1_parallel_family",
                    "story_key": "story:test",
                    "headline": "Valid headline",
                    "tier2_verified": True,
                    "members": [
                        {"label": "Same Market", "probability": 0.2, "market_id": 1},
                        {"label": "same market", "probability": 0.2, "market_id": 2},
                    ],
                }
            )
        with pytest.raises(ValueError, match="Unsupported source_generator"):
            compile_discover_combination_bundle(
                {
                    "source_generator": "G9_unknown",
                    "story_key": "story:test",
                    "headline": "Valid headline",
                    "tier2_verified": True,
                    "members": [
                        {"label": "Market A", "probability": 0.2, "market_id": 1},
                        {"label": "Market B", "probability": 0.8, "market_id": 2},
                    ],
                }
            )

    def test_checker_repro_strict_tier2_verified_and_identity_guards(self) -> None:
        generators = (
            "G1_parallel_family",
            "G2_persona_crossroads",
            "G5b_longshot_yardstick",
            "G6_llm_scout",
        )
        base_members = [
            {"label": "Alpha Outcome", "probability": 0.15, "market_id": 10},
            {"label": "Beta Outcome", "probability": 0.30, "market_id": 20},
            {"label": "Gamma Outcome", "probability": 0.45, "market_id": 30},
        ]
        perms = list(itertools.permutations(base_members))
        assert len(perms) == 6

        # 24/24 pass when tier2_verified is bool True.
        accepted = 0
        for gen in generators:
            for perm in perms:
                bundle = compile_combination_card(
                    {
                        "source_generator": gen,
                        "story_key": "story:synthetic",
                        "headline": "Three synthetic markets together",
                        "tier2_verified": True,
                        "members": list(perm),
                    }
                )
                assert len(bundle["members"]) == 3
                accepted += 1
        assert accepted == 24

        # Reject omitted, None, 0, "false" (96/96) plus False, 1, "true".
        sentinel = object()
        invalid_flags = (sentinel, None, 0, 1, False, "false", "true")
        rejected_core = 0
        for gen in generators:
            for perm in perms:
                for flag in invalid_flags:
                    payload: dict[str, object] = {
                        "source_generator": gen,
                        "story_key": "story:synthetic",
                        "headline": "Three synthetic markets together",
                        "members": list(perm),
                    }
                    if flag is not sentinel:
                        payload["tier2_verified"] = flag
                    with pytest.raises(ValueError, match="unverified"):
                        compile_discover_combination_bundle(payload)
                    if (
                        flag is sentinel
                        or flag is None
                        or (type(flag) is int and flag == 0)
                        or flag == "false"
                    ):
                        rejected_core += 1
        assert rejected_core == 96

        # Repeated market_id under 3 distinct labels: 24/24 rejected.
        dup_mid_rejected = 0
        for gen in generators:
            for perm in perms:
                reused_mid_members = [{**m, "market_id": 999} for m in perm]
                with pytest.raises(ValueError, match="market_id"):
                    compile_discover_combination_bundle(
                        {
                            "source_generator": gen,
                            "story_key": "story:synthetic",
                            "headline": "Three synthetic markets together",
                            "tier2_verified": True,
                            "members": reused_mid_members,
                        }
                    )
                dup_mid_rejected += 1
        assert dup_mid_rejected == 24

        # Repeated label across distinct market_ids: 24/24 rejected (never shrink to 2).
        dup_lbl_rejected = 0
        for gen in generators:
            for perm in perms:
                m0, m1, m2 = perm
                repeated_lbl = [m0, {**m1, "label": m0["label"]}, m2]
                with pytest.raises(ValueError, match="Duplicate"):
                    compile_discover_combination_bundle(
                        {
                            "source_generator": gen,
                            "story_key": "story:synthetic",
                            "headline": "Three synthetic markets together",
                            "tier2_verified": True,
                            "members": repeated_lbl,
                        }
                    )
                dup_lbl_rejected += 1
        assert dup_lbl_rejected == 24

        # Repeated atom_id rejected; missing both market_id and atom_id rejected; >12 rejected.
        with pytest.raises(ValueError, match="atom_id"):
            compile_discover_combination_bundle(
                {
                    "source_generator": "G1_parallel_family",
                    "story_key": "story:atom_dup",
                    "headline": "Duplicate atom check",
                    "tier2_verified": True,
                    "members": [
                        {"label": "One", "probability": 0.4, "atom_id": "atom-1"},
                        {"label": "Two", "probability": 0.6, "atom_id": "atom-1"},
                    ],
                }
            )
        with pytest.raises(ValueError, match="market_id or atom_id"):
            compile_discover_combination_bundle(
                {
                    "source_generator": "G1_parallel_family",
                    "story_key": "story:no_id",
                    "headline": "Missing id check",
                    "tier2_verified": True,
                    "members": [
                        {"label": "One", "probability": 0.4},
                        {"label": "Two", "probability": 0.6},
                    ],
                }
            )
        with pytest.raises(ValueError, match="Too many combination members"):
            compile_discover_combination_bundle(
                {
                    "source_generator": "G1_parallel_family",
                    "story_key": "story:too_many",
                    "headline": "Too many members check",
                    "tier2_verified": True,
                    "members": [
                        {"label": f"Member {i}", "probability": 0.05, "market_id": i}
                        for i in range(13)
                    ],
                }
            )


class TestSelectOddAndCultureSleepers:
    def test_respects_filters_budget_story_diversity_and_determinism(self) -> None:
        candidates = [
            {
                "market_id": 1,
                "story_key": "story:already_used",
                "category": "odd",
                "book_valid": True,
                "taste_valid": True,
                "e1_score": 0.99,
                "title": "Already on page",
            },
            {
                "market_id": 2,
                "story_key": "story:bad_book",
                "category": "culture",
                "book_valid": False,
                "taste_valid": True,
                "e1_score": 0.95,
                "title": "Invalid book",
            },
            {
                "market_id": 3,
                "story_key": "story:bad_taste",
                "category": "science_weird_religion",
                "book_valid": True,
                "taste_valid": False,
                "e1_score": 0.92,
                "title": "Invalid taste",
            },
            {
                "market_id": 4,
                "story_key": "story:sports_skip",
                "category": "sports",
                "book_valid": True,
                "taste_valid": True,
                "e1_score": 0.98,
                "title": "Not odd or culture",
            },
            {
                "market_id": 5,
                "story_key": "story:low_score",
                "category": "odd",
                "book_valid": True,
                "taste_valid": True,
                "e1_score": 0.29,
                "title": "Below floor",
            },
            {
                "market_id": 6,
                "story_key": "story:alpha",
                "category": "science_weird_religion",
                "book_valid": True,
                "taste_valid": True,
                "e1_score": 0.80,
                "title": "Alpha winner",
            },
            {
                "market_id": 7,
                "story_key": "story:alpha",
                "category": "science_weird_religion",
                "book_valid": True,
                "taste_valid": True,
                "e1_score": 0.79,
                "title": "Alpha second",
            },
            {
                "market_id": 8,
                "story_key": "story:gamma",
                "category": "entertainment_celebrity",
                "book_valid": True,
                "taste_valid": True,
                "e1_score": 0.65,
                "title": "Gamma tied",
            },
            {
                "market_id": 9,
                "story_key": "story:beta",
                "category": "culture",
                "book_valid": True,
                "taste_valid": True,
                "e1_score": 0.65,
                "title": "Beta tied",
            },
            {
                "market_id": 10,
                "story_key": "story:delta",
                "category": "odd",
                "book_valid": True,
                "taste_valid": True,
                "e1_score": 0.50,
                "title": "Delta backup",
            },
        ]
        used = {"story:already_used"}
        selected = select_odd_and_culture_sleepers(
            candidates, deficit=3, used_story_keys=used, min_e1_score=0.30
        )
        assert [c["market_id"] for c in selected] == [6, 9, 8]
        # Does not mutate caller's set.
        assert used == {"story:already_used"}

        # Deterministic regardless of input order.
        reversed_selected = select_odd_and_culture_sleepers(
            list(reversed(candidates)), deficit=3, used_story_keys=used, min_e1_score=0.30
        )
        assert [c["market_id"] for c in reversed_selected] == [6, 9, 8]

        # Zero deficit returns empty list.
        assert (
            select_odd_and_culture_sleepers(
                candidates, deficit=0, used_story_keys=used
            )
            == []
        )


class TestChecker7925178392Regressions:
    def test_yes_no_half_point_rounding_parity_501_of_501(self) -> None:
        matched_discover = 0
        matched_reveal = 0
        matched_footer = 0
        for i in range(500, 1001):
            hi = i / 1000.0
            lo = (1000 - i) / 1000.0
            expected_hi, expected_lo = rendered_card_percents([hi, lo])
            item = {
                "draft_id": f"pair-{i}",
                "prompt_text": f"Will synthetic pair {i} resolve Yes?",
                "category": "culture",
                "options": [
                    {"label": "Yes", "probability": hi},
                    {"label": "No", "probability": lo},
                ],
            }
            disc = compile_playable_card_draft(item, mode="discover")
            rows_d = disc["card"]["preview_rows"]
            assert (rows_d[0]["percent"], rows_d[1]["percent"]) == (
                expected_hi,
                expected_lo,
            )
            matched_discover += 1

            rev = compile_playable_card_draft(item, mode="game_with_reveal")
            rows_r = rev["card"]["preview_rows"]
            assert (rows_r[0]["percent"], rows_r[1]["percent"]) == (
                expected_hi,
                expected_lo,
            )
            matched_reveal += 1
            expected_leader_label = "Yes" if expected_hi >= expected_lo else "No"
            expected_leader_pct = max(expected_hi, expected_lo)
            assert (
                rev["card"]["footer_note"]
                == f"At the reveal: {expected_leader_label} leads at {expected_leader_pct}%."
            )
            matched_footer += 1

        assert matched_discover == 501
        assert matched_reveal == 501
        assert matched_footer == 501

        # Explicit Checker examples including reversed order (No first, Yes second).
        pair_545 = compile_playable_card_draft(
            {
                "draft_id": "pair-545",
                "prompt_text": "Will 54.5% synthetic market resolve Yes?",
                "category": "culture",
                "options": [
                    {"label": "Yes", "probability": 0.545},
                    {"label": "No", "probability": 0.455},
                ],
            },
            mode="discover",
        )
        assert [r["percent"] for r in pair_545["card"]["preview_rows"]] == [55, 45]

        pair_575_rev = compile_playable_card_draft(
            {
                "draft_id": "pair-575-rev",
                "prompt_text": "Will 57.5% synthetic market resolve Yes?",
                "category": "culture",
                "options": [
                    {"label": "No", "probability": 0.425},
                    {"label": "Yes", "probability": 0.575},
                ],
            },
            mode="game_with_reveal",
        )
        assert [r["percent"] for r in pair_575_rev["card"]["preview_rows"]] == [42, 58]
        assert pair_575_rev["card"]["footer_note"] == "At the reveal: Yes leads at 58%."

    def test_hidden_mode_masks_all_odds_encodings_99_of_99(self) -> None:
        templates = (
            lambda p: f"{p}%",
            lambda p: f"{p} percent",
            lambda p: f"{p} pct",
            lambda p: f"{p}\uff05",
            lambda p: f"{p}\ufe6a",
            lambda p: str(p / 100.0),
        )
        for fmt in templates:
            masked_count = 0
            for k in range(1, 100):
                item = {
                    "draft_id": f"hide-{k}",
                    "prompt_text": f"Will hidden test {k} resolve Yes?",
                    "category": "culture",
                    "options": [
                        {"label": "Yes", "probability": k / 100.0, "display_value": fmt(k)},
                        {
                            "label": "No",
                            "probability": (100 - k) / 100.0,
                            "display_value": fmt(100 - k),
                        },
                    ],
                }
                compiled = compile_playable_card_draft(item, mode="game_hidden_odds")
                for row in compiled["card"]["preview_rows"]:
                    assert row["percent"] is None
                    assert row["display_value"] == "Hidden"
                masked_count += 1
            assert masked_count == 99

    def test_member_id_canonicalization_rejects_int_and_float_collision_24_of_24(
        self,
    ) -> None:
        import itertools

        generators = (
            "G1_parallel_family",
            "G2_persona_crossroads",
            "G5b_longshot_yardstick",
            "G6_llm_scout",
        )
        members = [
            {"label": "Alpha Market", "probability": 0.25, "market_id": 123},
            {"label": "Beta Market", "probability": 0.55, "market_id": 123.0},
            {"label": "Gamma Market", "probability": 0.70, "market_id": 456},
        ]
        rejected = 0
        for gen in generators:
            for perm in itertools.permutations(members):
                with pytest.raises(ValueError, match="Duplicate bundle member market_id"):
                    compile_discover_combination_bundle(
                        {
                            "source_generator": gen,
                            "story_key": "story:id_collision",
                            "headline": "Canonical ID collision test",
                            "tier2_verified": True,
                            "members": list(perm),
                        }
                    )
                rejected += 1
        assert rejected == 24

        # String integral float "123.0" also collides with int 123.
        with pytest.raises(ValueError, match="Duplicate bundle member market_id"):
            compile_discover_combination_bundle(
                {
                    "source_generator": "G1_parallel_family",
                    "story_key": "story:str_float_collision",
                    "headline": "String float collision test",
                    "tier2_verified": True,
                    "members": [
                        {"label": "Alpha", "probability": 0.25, "market_id": 123},
                        {"label": "Beta", "probability": 0.55, "market_id": "123.0"},
                    ],
                }
            )
        # Non-finite floats and booleans rejected.
        for bad_id in (float("nan"), float("inf"), True, False, ""):
            with pytest.raises(ValueError):
                compile_discover_combination_bundle(
                    {
                        "source_generator": "G1_parallel_family",
                        "story_key": "story:bad_id",
                        "headline": "Bad ID test",
                        "tier2_verified": True,
                        "members": [
                            {"label": "Alpha", "probability": 0.25, "market_id": bad_id},
                            {"label": "Beta", "probability": 0.55, "market_id": 99},
                        ],
                    }
                )

    def test_strict_option_array_validation_across_all_modes(self) -> None:
        bad_shapes = [
            [{"label": f"Opt {i}", "probability": 0.05} for i in range(12)] + [None],
            [{"label": "Only One", "probability": 0.5}, None],
            ["Yes", "No"],
            "not-a-list",
            [{"label": "Solo", "probability": 0.5}],
            [],
        ]
        for mode in ("game_hidden_odds", "game_with_reveal", "discover"):
            for bad_options in bad_shapes:
                with pytest.raises(ValueError):
                    compile_playable_card_draft(
                        {
                            "draft_id": "bad-opts",
                            "prompt_text": "Strict option validation check?",
                            "category": "culture",
                            "options": bad_options,
                        },
                        mode=mode,
                    )
        # If preview_rows is non-None and invalid, do not fall through to options.
        with pytest.raises(ValueError):
            compile_playable_card_draft(
                {
                    "draft_id": "no-fallthrough",
                    "prompt_text": "No fallthrough check?",
                    "category": "culture",
                    "preview_rows": ["Yes", "No"],
                    "options": [
                        {"label": "Yes", "probability": 0.6},
                        {"label": "No", "probability": 0.4},
                    ],
                },
                mode="discover",
            )


class TestBridge2JunkSalienceAndRelationalBundles:
    def test_is_discover_junk_v9_shapes_and_clean_controls(self) -> None:
        assert is_discover_junk_v9("Lakers vs. Celtics", "sports") is True
        assert is_discover_junk_v9("Arsenal vs Chelsea: Spread -1.5", "culture") is True
        assert is_discover_junk_v9("LeBron James O/U 25.5 points", "sports") is True
        assert is_discover_junk_v9("Josh Allen 275.5 passing yards", "sports") is True
        assert (
            is_discover_junk_v9(
                "Pro Football: 40+ Passing Touchdowns Season",
                "sports",
                volume_24h=250000,
                outcome_labels=("Patrick Mahomes", "Drake Maye", "Joe Burrow"),
            )
            is False
        )
        # Single-player "this season" prop without >= 2 named contestants stays caught.
        assert (
            is_discover_junk_v9(
                "Quarterback Alpha 40+ passing touchdowns this season?",
                "sports",
                outcome_labels=(),
            )
            is True
        )
        # Checker 12x2 matrix: 3 stat verbs x 4 stat units + "this season".
        stat_verbs = ("passing", "rushing", "receiving")
        stat_units = (
            "100+ {} yards",
            "250+ {} yds",
            "20+ {} touchdowns",
            "10+ {} tds",
        )
        binary_caught = 0
        field_spared = 0
        for verb in stat_verbs:
            for unit_tpl in stat_units:
                title = f"Synthetic League: {unit_tpl.format(verb)} this season?"
                assert (
                    is_discover_junk_v9(
                        title, "sports", outcome_labels=("Yes", "No")
                    )
                    is True
                )
                binary_caught += 1
                assert (
                    is_discover_junk_v9(
                        title,
                        "sports",
                        outcome_labels=("Player One", "Player Two"),
                    )
                    is False
                )
                field_spared += 1
        assert binary_caught == 12
        assert field_spared == 12
        assert (
            is_discover_junk_v9(
                "Game Total", "sports", outcome_labels=["Over 220.5", "Under 220.5"]
            )
            is True
        )
        assert is_discover_junk_v9("Bitcoin above $120,000 by Friday?", "crypto") is True
        assert is_discover_junk_v9("NVDA close above $180 today?", "economics") is True
        assert is_discover_junk_v9("WTI crude settle above $95?", "economics") is True
        assert is_discover_junk_v9("When will Starship land on Mars?", "tech") is True
        assert (
            is_discover_junk_v9("Ceasefire before March 15, 2024?", "politics") is True
        )
        assert (
            is_discover_junk_v9(
                "Product launch?",
                "tech",
                outcome_labels=["By Jan 2027", "By June 2027"],
            )
            is True
        )
        assert is_discover_junk_v9("CO-04 House race winner?", "politics") is True
        assert (
            is_discover_junk_v9("School Board District 3 Election", "politics") is True
        )
        assert is_discover_junk_v9("Mayor of Springfield winner?", "politics") is True
        assert (
            is_discover_junk_v9("Oscars Best Picture Winner", "culture", volume_24h=0)
            is True
        )
        assert (
            is_discover_junk_v9("Oscars Best Picture Winner", "culture", volume_24h=-5)
            is True
        )
        # Clean marquee/culture/major markets stay eligible.
        assert (
            is_discover_junk_v9("Oscars Best Picture Winner", "culture", volume_24h=25000)
            is False
        )
        assert is_discover_junk_v9("2027 Super Bowl Champion", "sports") is False
        assert is_discover_junk_v9("New York City Mayor Winner", "politics") is False
        assert is_discover_junk_v9("OpenAI launches GPT-6 in 2027?", "tech") is False

    def test_compute_non_fresh_salience_boost_signature_bounds_and_signals(self) -> None:
        import inspect

        sig = inspect.signature(compute_non_fresh_salience_boost)
        assert "is_fresh" not in sig.parameters
        assert "created_at" not in sig.parameters

        # Junk always returns 0.0.
        assert (
            compute_non_fresh_salience_boost(
                "Bitcoin above $120,000?",
                "culture",
                volume_24h=50000,
                top_prob=0.50,
                is_fun_flagged=True,
            )
            == 0.0
        )
        high = compute_non_fresh_salience_boost(
            "Oscars Best Picture Winner",
            "culture",
            volume_24h=100000,
            top_prob=0.50,
            is_fun_flagged=True,
        )
        low_tension = compute_non_fresh_salience_boost(
            "Oscars Best Picture Winner",
            "culture",
            volume_24h=100000,
            top_prob=0.97,
            is_fun_flagged=False,
        )
        assert 0.0 <= high <= 18.0
        assert high == 18.0
        assert 0.0 <= low_tension < high

        # Season field with 2+ named contestant outcomes receives boost (> 0);
        # binary Yes/No single-player "this season" prop is caught and receives 0.0.
        season_field_boost = compute_non_fresh_salience_boost(
            "Synthetic League: 40+ passing touchdowns this season?",
            "sports",
            volume_24h=50000,
            top_prob=0.50,
            outcome_labels=("Player One", "Player Two", "Player Three"),
        )
        assert season_field_boost > 0.0
        season_binary_boost = compute_non_fresh_salience_boost(
            "Synthetic League: 40+ passing touchdowns this season?",
            "sports",
            volume_24h=50000,
            top_prob=0.50,
            outcome_labels=("Yes", "No"),
        )
        assert season_binary_boost == 0.0

    def test_expanded_generators_and_relational_pair_bundles(self) -> None:
        for gen in (
            "G1_same_entity_fate",
            "G2_same_city_state_bridge",
            "G3_shared_numeric_timeline",
            "G4_cross_arena_marquee",
            "G5_david_vs_goliath_foil",
        ):
            assert gen in ALLOWED_COMBINATION_GENERATORS

        candidates = [
            {
                "market_id": 1,
                "group_id": "grp-a",
                "title": "Will OpenAI launch a consumer device in 2027?",
                "category": "tech",
                "probability": 0.42,
                "volume_24h": 15000,
                "status": "open",
            },
            {
                "market_id": 2,
                "group_id": "grp-b",
                "title": "Will OpenAI lead Chatbot Arena at year end?",
                "category": "tech",
                "probability": 0.60,
                "volume_24h": 12000,
                "status": "open",
            },
            # Same group_id should never pair with market 1.
            {
                "market_id": 3,
                "group_id": "grp-a",
                "title": "Will OpenAI announce an IPO in 2027?",
                "category": "economics",
                "probability": 0.55,
                "volume_24h": 20000,
                "status": "open",
            },
            # City bridge pair (Miami, spread 20 pts).
            {
                "market_id": 4,
                "group_id": "grp-c",
                "title": "Miami hosts major festival in 2027?",
                "category": "culture",
                "probability": 0.35,
                "volume_24h": 8000,
                "status": "open",
            },
            {
                "market_id": 5,
                "group_id": "grp-d",
                "title": "Miami transit expansion approved in 2027?",
                "category": "politics",
                "probability": 0.55,
                "volume_24h": 9000,
                "status": "open",
            },
            # Spread too narrow (2 pts) -> ignored.
            {
                "market_id": 6,
                "group_id": "grp-e",
                "title": "SpaceX orbital test succeeds?",
                "category": "tech",
                "probability": 0.50,
                "volume_24h": 1000,
                "status": "open",
            },
            {
                "market_id": 7,
                "group_id": "grp-f",
                "title": "SpaceX crewed flight announced?",
                "category": "tech",
                "probability": 0.52,
                "volume_24h": 1000,
                "status": "open",
            },
            # Junk market -> ignored even with matching entity.
            {
                "market_id": 8,
                "group_id": "grp-g",
                "title": "When will SpaceX launch next?",
                "category": "tech",
                "probability": 0.70,
                "volume_24h": 5000,
                "status": "open",
            },
            # Closed market -> ignored.
            {
                "market_id": 9,
                "group_id": "grp-h",
                "title": "SpaceX booster recovered safely?",
                "category": "tech",
                "probability": 0.80,
                "volume_24h": 5000,
                "status": "closed",
            },
        ]
        explicit_verified = {
            ("1", "2"): True,
            ("1", "3"): True,
            ("4", "5"): True,
            ("6", "7"): True,
            ("6", "8"): True,
            ("6", "9"): True,
        }
        bundles = discover_relational_pair_bundles(
            candidates, verified_pairs=explicit_verified, max_bundles=4
        )
        assert len(bundles) == 2
        gens = {b["source_generator"] for b in bundles}
        assert "G1_same_entity_fate" in gens
        assert "G2_same_city_state_bridge" in gens
        used_mids = {m["market_id"] for b in bundles for m in b["members"]}
        assert used_mids == {1, 2, 4, 5}
        assert all(b["type"] == "bundle" and len(b["members"]) == 2 for b in bundles)

    def test_relational_pair_bundles_require_explicit_bool_tier2_verification(
        self,
    ) -> None:
        item_a = {
            "market_id": 101,
            "group_id": "grp-one",
            "title": "Will Acme release a new flagship in 2027?",
            "category": "tech",
            "probability": 0.40,
            "volume_24h": 5000,
            "status": "open",
        }
        item_b = {
            "market_id": 202,
            "group_id": "grp-two",
            "title": "Will Acme lead industry benchmark in 2027?",
            "category": "tech",
            "probability": 0.60,
            "volume_24h": 5000,
            "status": "open",
        }
        pair = ("101", "202")
        for ordered in ([item_a, item_b], [item_b, item_a]):
            # Missing verified_pairs -> 0 bundles.
            assert discover_relational_pair_bundles(ordered) == []
            assert discover_relational_pair_bundles(ordered, verified_pairs=None) == []
            # Rejected or non-bool-True entries -> 0 bundles.
            for bad_flag in (False, "true", 1, None):
                assert (
                    discover_relational_pair_bundles(
                        ordered, verified_pairs={pair: bad_flag}  # type: ignore[dict-item]
                    )
                    == []
                )
            # Explicitly verified bool True -> 1 bundle in both orders.
            verified_out = discover_relational_pair_bundles(
                ordered, verified_pairs={pair: True}
            )
            assert len(verified_out) == 1
            assert {m["market_id"] for m in verified_out[0]["members"]} == {101, 202}
            # Reversed lookup key also matches canonically.
            reversed_out = discover_relational_pair_bundles(
                ordered, verified_pairs={("202", "101"): True}
            )
            assert len(reversed_out) == 1
            # Same-group control with verified_pairs=True -> 0 bundles.
            same_group_b = {**item_b, "group_id": "grp-one"}
            same_group_pair = (
                [item_a, same_group_b]
                if ordered[0] is item_a
                else [same_group_b, item_a]
            )
            assert (
                discover_relational_pair_bundles(
                    same_group_pair, verified_pairs={pair: True}
                )
                == []
            )
            # Conflicting duplicate keys (int vs str) fail closed -> 0 bundles.
            assert (
                discover_relational_pair_bundles(
                    ordered, verified_pairs={(101, 202): True, ("101", "202"): False}  # type: ignore[dict-item]
                )
                == []
            )

    def test_feed_imports_bridge2_helpers(self) -> None:
        from pathlib import Path

        feed_src = (
            Path(__file__).resolve().parent.parent / "app" / "routes" / "feed.py"
        ).read_text(encoding="utf-8")
        assert "is_discover_junk_v9(" in feed_src
        assert "compute_non_fresh_salience_boost(" in feed_src
        assert "discover_junk_v9_penalty" in feed_src
        assert "discover_non_fresh_salience" in feed_src
        assert 'os.getenv("DISCOVER_BRIDGE2_SCORING", "") == "1"' in feed_src
        assert "outcome_labels=_v9_outcome_labels" in feed_src

    @pytest.mark.asyncio
    async def test_feed_opt_in_bridge2_forwards_outcome_labels_and_defaults_off(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch

        from app.routes import feed as feed_mod
        from app.utils import principal_independent_cache as pic

        frozen_now = datetime(2026, 7, 15, 18, 0, tzinfo=timezone.utc)

        def _make_market(mid: int, title: str, outcome_specs: list[tuple[str, float]]):
            outs = [
                SimpleNamespace(
                    id=mid * 10 + i,
                    name=name,
                    display_name=name,
                    current_probability=prob,
                    opening_probability=prob,
                    probability_change_24h=0.0,
                    probability_change_7d=0.0,
                    is_winner=None,
                    resolution_source=None,
                    rank=i + 1,
                    team_id=None,
                    updated_at=frozen_now - timedelta(minutes=10),
                    last_updated=frozen_now - timedelta(minutes=10),
                    outcome_metadata=None,
                    external_outcome_id=None,
                    current_yes_bid=None,
                    current_yes_ask=None,
                )
                for i, (name, prob) in enumerate(outcome_specs)
            ]
            return SimpleNamespace(
                id=mid,
                name=title,
                source="kalshi",
                sport=None,
                sport_id=None,
                sport_name="Sports",
                llm_sport_category="sports",
                description="",
                llm_league=None,
                llm_gender=None,
                llm_level=None,
                category="sports",
                market_tier=1,
                market_type="outright",
                status="open",
                resolution_date=frozen_now + timedelta(days=120),
                volume=500000,
                volume_24h=50000,
                canonical_market_key=None,
                group_id=None,
                group_type="kalshi_event",
                external_id=f"SYN-{mid}",
                event_id=None,
                image_url=None,
                image_width=None,
                image_height=None,
                hook_description=None,
                hook_generated_at=None,
                hook_leader_at_generation=None,
                market_metadata={},
                curation_score_adj=25,
                mutually_exclusive=False,
                updated_at=frozen_now - timedelta(minutes=10),
                created_at=frozen_now - timedelta(days=30),
                commence_time=frozen_now + timedelta(days=120),
                outcomes=outs,
            )

        field_mkt = _make_market(
            990101,
            "Synthetic League: 40+ passing touchdowns this season?",
            [("Player One", 0.50), ("Player Two", 0.30), ("Player Three", 0.20)],
        )
        prop_mkt = _make_market(
            990102,
            "Synthetic Player: 40+ passing touchdowns this season?",
            [("Yes", 0.50), ("No", 0.50)],
        )
        markets = [field_mkt, prop_mkt]

        def _make_db():
            db = AsyncMock()

            def _exec(*_a, **_k):
                r = MagicMock()
                scalars = MagicMock()
                scalars.all.return_value = [m.id for m in markets]
                unique = MagicMock()
                unique.all.return_value = markets
                scalars.unique.return_value = unique
                r.scalars.return_value = scalars
                r.all.return_value = []
                return r

            db.execute = AsyncMock(side_effect=_exec)
            return db

        async def _run_score(enabled: bool) -> dict[int, dict]:
            pic.clear_shared_builds("market_load")
            if enabled:
                monkeypatch.setenv("DISCOVER_BRIDGE2_SCORING", "1")
            else:
                monkeypatch.delenv("DISCOVER_BRIDGE2_SCORING", raising=False)
            with (
                patch(
                    "app.routes.feed._external_curator_recall_market_ids",
                    new=AsyncMock(return_value=[]),
                ),
                patch(
                    "app.routes.feed._get_canonical_source_counts",
                    new=AsyncMock(return_value={}),
                ),
                patch(
                    "app.tasks.redis_state.get_async_redis_client",
                    side_effect=Exception("no redis in test"),
                ),
            ):
                items = await feed_mod._score_futures(
                    _make_db(),
                    frozen_now,
                    None,
                    feed_mod.PersonalizationContext(),
                )
            return {it["data"]["id"]: it for it in items if it.get("type") == "futures"}

        default_items = await _run_score(False)
        opt_in_items = await _run_score(True)

        # Default off leaves both cards untouched (no Bridge 2 penalty or boost).
        assert 990101 in default_items and 990102 in default_items
        # Opt-in boosts the multi-player season field and penalizes the binary prop.
        assert opt_in_items[990101]["_rank_score"] > default_items[990101]["_rank_score"]
        assert opt_in_items[990102]["_rank_score"] == pytest.approx(
            default_items[990102]["_rank_score"] - 20.0
        )
        # Verify exact boost value on the multi-player field (zero junk penalty).
        field_leader_prob = default_items[990101]["data"]["top_outcomes"][0]["probability"]
        expected_field_boost = compute_non_fresh_salience_boost(
            field_mkt.name,
            "sports",
            volume_24h=50000,
            top_prob=field_leader_prob,
            is_fun_flagged=False,
            outcome_labels=("Player One", "Player Two", "Player Three"),
        )
        assert expected_field_boost > 0.0
        assert opt_in_items[990101]["_rank_score"] - default_items[990101][
            "_rank_score"
        ] == pytest.approx(expected_field_boost)
        # Binary prop receives 0.0 salience boost and takes the -20 penalty.
        assert (
            compute_non_fresh_salience_boost(
                prop_mkt.name,
                "sports",
                volume_24h=50000,
                top_prob=0.50,
                is_fun_flagged=False,
                outcome_labels=("Yes", "No"),
            )
            == 0.0
        )


class TestCloudCourierWorkflowPrivacy:
    """Offline regressions verifying courier outputs omit answer histograms."""

    @staticmethod
    def _extract_export_script() -> str:
        from pathlib import Path
        import textwrap
        import yaml

        wf_path = (
            Path(__file__).resolve().parents[2]
            / ".github"
            / "workflows"
            / "research-cloud-courier.yml"
        )
        wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        steps = wf["jobs"]["cloud-courier"]["steps"]
        export_steps = [s for s in steps if s.get("id") == "courier"]
        assert len(export_steps) == 1
        # Keep feed capture in a separate step.
        feed_steps = [s for s in steps if "feed snapshot" in str(s.get("name", "")).lower()]
        assert len(feed_steps) == 1
        assert feed_steps[0] is not export_steps[0]

        run_block = str(export_steps[0]["run"])
        marker_start = "python - <<'PY'\n"
        marker_end = "\nPY"
        start = run_block.index(marker_start) + len(marker_start)
        end = run_block.rindex(marker_end)
        return textwrap.dedent(run_block[start:end])

    @staticmethod
    def _run_export_script(
        script: str,
        payload: dict[str, object],
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> tuple[str, str, dict[str, object]]:
        import io
        import json
        import urllib.request

        out_dir = tmp_path / "courier_out"
        out_dir.mkdir(parents=True, exist_ok=True)
        step_summary = tmp_path / "step_summary.md"

        class _FakeResp(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        def _fake_urlopen(req, timeout=30):
            assert "/answers-export" in req.full_url
            return _FakeResp(json.dumps(payload).encode("utf-8"))

        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("ADMIN_READONLY_TOKEN", "synthetic-test-token")
        monkeypatch.setenv("BATCH_ID", "label-drafts-synthetic")
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(step_summary))
        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

        exec(compile(script, "<research-cloud-courier>", "exec"), {})
        stdout = capsys.readouterr().out
        summary_md = step_summary.read_text(encoding="utf-8")
        artifact = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
        assert not (out_dir / "feed_snapshot.json").exists()
        return stdout, summary_md, artifact

    def test_single_row_export_omits_answer_breakdown(
        self,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        script = self._extract_export_script()
        payload = {
            "count": 1,
            "rows": [{"answer": "drop", "grader": "grader-alpha"}],
        }
        stdout, summary_md, artifact = self._run_export_script(
            script, payload, tmp_path, monkeypatch, capsys
        )
        export_out = artifact["answers_export"]
        assert export_out == {
            "status": "ok",
            "ok": True,
            "http_status": 200,
            "batch_filter_applied": True,
            "exported_rows": 1,
            "answered_count": 1,
            "unanswered_count": "unavailable",
            "grader_count": 1,
        }
        assert "feed_snapshot" not in artifact
        for text in (stdout, summary_md, str(artifact)):
            low = text.lower()
            assert "answer_counts" not in low
            assert "drop" not in low
            assert "grader-alpha" not in low

    def test_mixed_grader_export_omits_merged_answer_histogram(
        self,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        script = self._extract_export_script()
        payload = {
            "count": 2,
            "rows": [
                {"answer": "great", "grader": "grader-alpha"},
                {"answer": "dull", "grader": "grader-beta"},
            ],
        }
        stdout, summary_md, artifact = self._run_export_script(
            script, payload, tmp_path, monkeypatch, capsys
        )
        export_out = artifact["answers_export"]
        assert export_out == {
            "status": "ok",
            "ok": True,
            "http_status": 200,
            "batch_filter_applied": True,
            "exported_rows": 2,
            "answered_count": 2,
            "unanswered_count": "unavailable",
            "grader_count": 2,
        }
        assert "feed_snapshot" not in artifact
        for text in (stdout, summary_md, str(artifact)):
            low = text.lower()
            assert "answer_counts" not in low
            for grade_word in ("great", "keep", "fix", "dull", "drop"):
                assert grade_word not in low
            assert "grader-alpha" not in low
            assert "grader-beta" not in low

    @pytest.mark.parametrize("saved_count", [0, 1, 50])
    def test_private_draft_export_empty_partial_and_complete_never_report_false_zeros(
        self,
        saved_count: int,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        script = self._extract_export_script()
        rows = [
            {
                "set": "label-drafts-synthetic",
                "item_key": f"draft-key-{idx}",
                "draft_id": f"draft-key-{idx}",
                "answer": "keep",
            }
            for idx in range(saved_count)
        ]
        payload = {
            "batch_id": "label-drafts-synthetic",
            "count": len(rows),
            "rows": rows,
        }
        stdout, summary_md, artifact = self._run_export_script(
            script, payload, tmp_path, monkeypatch, capsys
        )
        export_out = artifact["answers_export"]
        assert export_out == {
            "status": "ok",
            "ok": True,
            "http_status": 200,
            "batch_filter_applied": True,
            "exported_rows": saved_count,
            "answered_count": saved_count,
            "unanswered_count": "unavailable",
            "grader_count": "unavailable",
        }
        for text in (stdout, summary_md, str(artifact)):
            low = text.lower()
            assert "draft-key-" not in low
            assert "keep" not in low
