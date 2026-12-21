"""Tests for zero-latency Discover sleeper selection, card compilation, and combo bundles."""

from __future__ import annotations

import itertools
from typing import Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.private_card_drafts import Draft, Line
from app.utils import game_cards_label_batch as game
from app.utils.exceptional_discover_cards import (
    clean_reader_option_label,
    compile_discover_combination_bundle,
    compile_playable_card_draft,
    select_odd_and_culture_sleepers,
)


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
            "options": [{"label": "Yes", "percent": True}],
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
        bundle = compile_discover_combination_bundle(combo)
        assert bundle["type"] == "bundle"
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
                bundle = compile_discover_combination_bundle(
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
