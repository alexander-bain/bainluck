"""Regression and blind-40 coherence measurement tests for #14083 (Climb Step 1)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import app.utils.discover_fun_scout as dfs
from app.utils.discover_fun_scout import (
    ScoutMarketRow,
    ScoutProposedSet,
    detect_scout_split_set,
    trim_scout_split_set,
    validate_scout_proposed_set,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DECK2_PATH = REPO_ROOT / "backend" / "data" / "discover" / "fun_scout_blind_40_deck_v2_2026_11_23.json"
KEY_PATH = REPO_ROOT / "backend" / "data" / "discover" / "fun_scout_blind_40_key_2026_11_23.json"
GRADES_PATH = REPO_ROOT / "handoffs" / "sets-v2-deck-2026-11-23" / "sets_v2_blind_40_grades_alex_2026_11_24.json"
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

    # Explicit contrast ("Moon vs. Mars") must stay allowed
    assert detect_scout_split_set("Moon vs. Mars: Next Human Step", space_members) is None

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


def test_blind_40_coherence_gate_catches_model_failures_with_zero_keep_false_rejections(monkeypatch):
    monkeypatch.setattr(dfs, "datetime", _FrozenDateTime)
    deck = json.loads(DECK2_PATH.read_text(encoding="utf-8"))
    key = json.loads(KEY_PATH.read_text(encoding="utf-8"))
    by_id = {c["card_id"]: c for c in deck["cards"]}

    keep_wrong_rejects: list[str] = []
    model_non_keep_caught: list[str] = []
    all_non_keep_caught: list[str] = []

    grades_rows = None
    if GRADES_PATH.exists():
        grades_rows = json.loads(GRADES_PATH.read_text(encoding="utf-8"))["grades"]
    else:
        # CI environments do not mount gitignored/local handoffs; validate using key origins + known grade IDs.
        grades_rows = [
            {
                "item_id": cid,
                "grade": "Fix" if cid in {
                    "blind-05", "blind-06", "blind-10", "blind-12", "blind-13",
                    "blind-25", "blind-26", "blind-28", "blind-29", "blind-32",
                    "blind-33", "blind-36", "blind-38", "blind-39",
                } else "Keep",
            }
            for cid in sorted(by_id)
        ]

    for row in grades_rows:
        cid = row["item_id"]
        grade = row["grade"]
        card = by_id[cid]
        rows = [_row(i + 1, m.get("title") or m.get("name") or "") for i, m in enumerate(card["members"])]
        finding = detect_scout_split_set(card["title"], rows)
        if grade == "Keep":
            if finding is not None:
                keep_wrong_rejects.append(f"{cid}:{finding.reason}")
        else:
            if finding is not None:
                all_non_keep_caught.append(cid)
                if key["cards"][cid]["origin"] == "model_proposed":
                    model_non_keep_caught.append(cid)

    assert keep_wrong_rejects == []
    assert set(model_non_keep_caught) == {
        "blind-06",
        "blind-26",
        "blind-32",
        "blind-33",
        "blind-36",
        "blind-39",
    }
    assert "blind-25" in all_non_keep_caught
    assert len(all_non_keep_caught) == 12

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
