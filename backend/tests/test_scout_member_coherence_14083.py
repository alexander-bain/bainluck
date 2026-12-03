"""Regression and blind-40 coherence measurement tests for #14083 (Climb Step 1)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import app.utils.discover_fun_scout as dfs
from app.utils.discover_fun_scout import (
    ScoutMarketRow,
    ScoutProposedSet,
    _has_unified_parent_frame,
    detect_scout_split_set,
    trim_scout_split_set,
    validate_scout_proposed_set,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SCOUT_GRADED_SETS_PATH = (
    REPO_ROOT / "backend" / "data" / "discover" / "scout_graded_sets.json"
)
DECK2_KEY_PATH = (
    REPO_ROOT / "backend" / "data" / "discover" / "fun_scout_blind_40_key_2026_11_23.json"
)
FROZEN_NOW = datetime(2026, 11, 24, 18, 0, tzinfo=timezone.utc)


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return FROZEN_NOW if tz is not None else FROZEN_NOW.replace(tzinfo=None)


def _row(mid: int, title: str, *, category: str = "culture") -> ScoutMarketRow:
    return ScoutMarketRow(
        market_id=mid,
        source="polymarket",
        title=title,
        status="open",
        category=category,
        volume=50_000.0,
    )


def test_title_and_punctuation_independent_member_coherence_checks():
    # 3 Moon + 1 Mars under a generic title without "Moon": caught by celestial_destination_split
    space_members = [
        _row(1, "Human moon landing in 2026?", category="tech"),
        _row(2, "NASA lands on the moon?", category="tech"),
        _row(3, "Which country will be the next to send humans to the Moon?", category="tech"),
        _row(4, "Will a humanoid robot walk on Mars before a human does?", category="tech"),
    ]
    finding = detect_scout_split_set("Space Exploration Milestones", space_members)
    assert finding is not None
    assert finding.reason == "celestial_destination_split"
    assert finding.shared_feature == "moon"
    assert finding.outlier_indices == (3,)
    kept, trimmed, _ = trim_scout_split_set("Space Exploration Milestones", space_members)
    assert len(kept) == 3
    assert len(trimmed) == 1

    # Explicit contrast ("Moon vs. Mars") leaves through _has_unified_parent_frame;
    # "Mars and Deep Space Milestones" (no "vs", majority uses "lunar") bypasses
    # title_subject_split and reaches celestial_destination_split's title exemption.
    assert detect_scout_split_set("Moon vs. Mars: Next Human Step", space_members) is None
    lunar_mars_members = [
        _row(1, "First crewed lunar base by 2028?", category="tech"),
        _row(2, "Permanent lunar outpost funded?", category="tech"),
        _row(3, "Commercial cargo delivery to lunar orbit?", category="tech"),
        _row(4, "Will a humanoid robot walk on Mars before a human does?", category="tech"),
    ]
    assert _has_unified_parent_frame("Mars and Deep Space Milestones", [r.title for r in lunar_mars_members]) is False
    lunar_split = detect_scout_split_set("Offworld Exploration", lunar_mars_members)
    assert lunar_split is not None and lunar_split.reason == "celestial_destination_split"
    assert detect_scout_split_set("Mars and Deep Space Milestones", lunar_mars_members) is None

    # 2 Critics Choice + 2 unrelated TV markets without colons: caught
    tv_members = [
        _row(10, "Who wins Critics Choice Best Actress in a Drama Series?"),
        _row(11, "Who wins Critics Choice Best Supporting Actor in a Movie?"),
        _row(12, "Will The Voice return for Season 31?"),
        _row(13, "Top TV show on search trends this year?"),
    ]
    tv_finding = detect_scout_split_set("TV Honors Mix", tv_members)
    assert tv_finding is not None
    assert tv_finding.reason == "member_coherence_split"
    assert tv_finding.shared_feature == "critics_choice"

    # 2 Taylor Swift + 2 unrelated artists without "Taylor" in title: caught
    music_members = [
        _row(20, "Billboard #1 Artist 2026"),
        _row(21, "Top US Spotify Artist 2026"),
        _row(22, "Will Taylor Swift's album top the chart in 2026?"),
        _row(23, "Total weeks Taylor Swift spends at #1 on Hot 100 in 2026?"),
    ]
    music_finding = detect_scout_split_set("Pop Chart Icons", music_members)
    assert music_finding is not None

    # Mixed consumer prices with repeated "gas price" sub-topic (blind-25 shape): caught
    price_members = [
        _row(30, "How high will gas prices in California get this year?"),
        _row(31, "How high will US gas prices get in Nov 2026?"),
        _row(32, "Costco raises hot dog combo price?"),
        _row(33, "Disneyland ticket price at year-end 2026"),
        _row(34, "Dozen eggs price in November?"),
    ]
    price_finding = detect_scout_split_set("What Things Cost", price_members)
    assert price_finding is not None
    assert price_finding.shared_feature == "gas_price"
    assert price_finding.coherent_indices == (0, 1)

    # Lower bound: 1 gas-price row alone does NOT trigger member_coherence_split (requires >= 2)
    single_gas_members = [
        _row(30, "How high will gas prices in California get this year?"),
        _row(32, "Costco raises hot dog combo price?"),
        _row(33, "Disneyland ticket price at year-end 2026"),
        _row(34, "Dozen eggs price in November?"),
    ]
    assert detect_scout_split_set("What Things Cost", single_gas_members) is None


def test_both_graded_decks_from_scout_graded_sets_json(monkeypatch):
    monkeypatch.setattr(dfs, "datetime", _FrozenDateTime)
    graded = json.loads(SCOUT_GRADED_SETS_PATH.read_text(encoding="utf-8"))["graded_sets"]
    deck2_key = json.loads(DECK2_KEY_PATH.read_text(encoding="utf-8"))["cards"]

    def _measure_deck(deck_id: str):
        sets = [s for s in graded if s["deck_id"] == deck_id]
        keep_whole = 0
        keep_trimmed = 0
        keep_dropped = 0
        keep_total = 0
        non_keep_caught: list[str] = []
        non_keep_total = 0

        for s in sets:
            rows = [_row(i + 1, title) for i, title in enumerate(s["member_titles"])]
            finding = detect_scout_split_set(s["name"], rows)
            if s["grade"] == "Keep":
                keep_total += 1
                if finding is None:
                    keep_whole += 1
                else:
                    kept, _, _ = trim_scout_split_set(s["name"], rows)
                    if len(kept) < 3:
                        keep_dropped += 1
                    else:
                        keep_trimmed += 1
            else:
                non_keep_total += 1
                if finding is not None:
                    non_keep_caught.append(s["card_id"])
        return {
            "keep_total": keep_total,
            "keep_whole": keep_whole,
            "keep_trimmed": keep_trimmed,
            "keep_dropped": keep_dropped,
            "non_keep_total": non_keep_total,
            "non_keep_caught": non_keep_caught,
        }

    deck2 = _measure_deck("discover-blind-40-v2-2026-11-23")
    assert deck2["keep_total"] == 26
    assert deck2["keep_whole"] == 26
    assert deck2["keep_dropped"] == 0
    assert deck2["keep_trimmed"] == 0
    assert deck2["non_keep_total"] == 14
    assert "blind-25" in deck2["non_keep_caught"]
    assert len(deck2["non_keep_caught"]) == 12
    assert {
        cid
        for cid in deck2["non_keep_caught"]
        if deck2_key[cid]["origin"] == "model_proposed"
    } == {"blind-06", "blind-26", "blind-32", "blind-33", "blind-36", "blind-39"}

    deck1 = _measure_deck("discover-blind-40-2026-11-23")
    assert deck1["keep_total"] == 30
    assert deck1["keep_whole"] == 29
    assert deck1["keep_dropped"] == 0
    assert deck1["keep_trimmed"] == 1
    assert deck1["non_keep_total"] == 10
    assert len(deck1["non_keep_caught"]) == 3
    assert deck2["keep_whole"] + deck1["keep_whole"] == 55
    assert len(deck2["non_keep_caught"]) + len(deck1["non_keep_caught"]) == 15

    # End-to-end validate_scout_proposed_set still rejects incoherent <3 sets & preserves trimmable >=3
    bad_tv = ScoutProposedSet(
        slug="tv-honors-mix",
        name="TV Honors Mix",
        look="bars",
        kicker="SPOTLIGHT",
        why_better_together="Top television markets right now.",
        member_ids=(10, 11, 12, 13),
        selector_kind="fun_tag",
        category="entertainment",
        row_answers={"10": "55%", "11": "40%", "12": "70%", "13": "50%"},
    )
    catalog = {
        10: _row(10, "Who wins Critics Choice Best Actress in a Drama Series?"),
        11: _row(11, "Who wins Critics Choice Best Supporting Actor in a Movie?"),
        12: _row(12, "Will The Voice return for Season 31?"),
        13: _row(13, "Top TV show on search trends this year?"),
    }
    vset, err = validate_scout_proposed_set(bad_tv, catalog, fill_missing_members=False, now=FROZEN_NOW)
    assert vset is None
    assert err is not None and "split_set_too_small_after_trim" in err


def test_narrowed_rules_allow_coherent_first_deck_keeps_while_keeping_fix_catches():
    # 1. template_suffix_split on `cast`: casting-synonym outliers (actor/actress) keep set whole;
    #    unrelated outliers (SNL host vs cover model) still fail.
    cast_keep = [
        _row(1, "Avengers: Doomsday: Cast"),
        _row(2, "Next Miami Vice film: Cast"),
        _row(3, "Miles Morales live-action film actor?"),
        _row(4, "Next James Bond film: Actress cast as Bond girl"),
    ]
    assert detect_scout_split_set("Who Gets the Part?", cast_keep) is None
    cast_fix = [
        _row(5, "Who will host Saturday Night Live Season 52?"),
        _row(6, "Vogue (US) 2026: Cover Models"),
        _row(7, "Sports Illustrated Swimsuit Issue 2027: Cover model"),
    ]
    assert detect_scout_split_set("Who Shows Up", cast_fix).reason == "template_suffix_split"

    # 2. platform_brand_split on `spotify`: >=2 "of the Year" peers balance the card;
    #    a lone Billboard outlier alongside 3 Spotify markets still triggers.
    summed_keep = [
        _row(10, "TIME Person of the Year 2026"),
        _row(11, "Merriam-Webster Word of the Year 2026?"),
        _row(12, "Top artist on Spotify in 2026?"),
        _row(13, "Top Spotify Song 2026"),
    ]
    assert detect_scout_split_set("How 2026 gets summed up", summed_keep) is None

    # 3. series_prefix_split / named_person_split / platform_brand_split on charts:
    #    2/6 Taylor Swift prefix inside a "Charts" roundup stays whole; 2/4 stays caught.
    charts_keep = [
        _row(20, "Which artists will release a new song in 2026?"),
        _row(21, "Top U.S. Selling Album (Physical and Digital Sales Combined): 2026"),
        _row(22, "Which KPop groups will release songs in 2026?"),
        _row(23, "Taylor Swift · Weeks at #1 on the Billboard 200 in 2026"),
        _row(24, "Taylor Swift: Total weeks at #1 on the Billboard Hot 100 in 2026"),
        _row(25, '"All I Want for Christmas Is You" · Billboard Hot 100 rank (Dec 19, 2026)'),
    ]
    assert detect_scout_split_set("Who Owns the Charts?", charts_keep) is None

    # 4. title_subject_split on `A & B`: balanced two-clause set (4 AI/AGI + 2 Data) passes,
    #    while lopsided 3 Data + 1 AI still triggers.
    ai_data_keep = [
        _row(30, "How many more Millennium Prize Problems will AI solve in 2026?", category="tech"),
        _row(31, "Which Millennium Prize Problem will AI solve next?", category="tech"),
        _row(32, "AI lab announces another Millennium Prize solution by...?", category="tech"),
        _row(33, "When will any company achieve AGI?", category="tech"),
        _row(34, "AI data center in space by...?", category="tech"),
        _row(35, "Louisiana enacts data center moratorium by...?", category="tech"),
    ]
    assert detect_scout_split_set("AI Math & Data Centers", ai_data_keep) is None

    # 5. question_stem_split on `which movie has`: all-movie/gross outliers pass, mixed subject still fails.
    box_office_keep = [
        _row(40, "Will Dune 3 or Avengers: Doomsday gross more on their opening weekend?"),
        _row(41, "Highest grossing movie in 2026?"),
        _row(42, "Which movie has biggest opening weekend in 2026?"),
        _row(43, "Which movie has 2nd biggest opening weekend in 2026?"),
    ]
    assert detect_scout_split_set("2026 Box Office Showdown", box_office_keep) is None
    mixed_stem = [
        _row(44, "Which movie has biggest opening weekend in 2026?"),
        _row(45, "Which movie has 2nd biggest opening weekend in 2026?"),
        _row(46, "Who will win the Grammy for Best New Artist?"),
    ]
    assert detect_scout_split_set("2026 Box Office Showdown", mixed_stem).reason == "question_stem_split"
