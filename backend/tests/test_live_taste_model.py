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
    assert artifact["grader_scope"] == "founder_only"
    assert artifact["text_source"] == "shown_text_json_only"
    val = artifact["validation"]
    assert val["cv_grouping"] == "connected_components_cluster_atom_title"
    assert val["train_rows_single_atom_non_sealed"] >= 200
    assert val["shown_text_json_rows"] == val["train_rows_single_atom_non_sealed"]
    assert 0.5 <= val["oof_playable_auc"] <= 1.0
    assert 0.0 <= val["oof_great_auc"] <= 1.0
    assert 0.0 <= val["oof_great_vs_keep_auc"] <= 1.0


def test_trainer_hygiene_separates_graders_preserves_shown_text_and_groups_components(
    tmp_path,
) -> None:
    import json
    import sqlite3
    import sys
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo_root / "tools" / "research_loop"))
    import train_live_taste_model as trainer

    db = tmp_path / "synthetic.sqlite"
    con = sqlite3.connect(db)
    con.execute(
        """CREATE TABLE market_atoms (
            atom_id TEXT, raw_title TEXT, category TEXT, llm_sport_category TEXT,
            p_market REAL, volume_24h REAL
        )"""
    )
    con.execute(
        """CREATE TABLE unified_judgments (
            grader_id TEXT, is_founder INTEGER, is_sealed_eval INTEGER,
            judgment_type TEXT, target_kind TEXT, canonical_grade TEXT,
            shown_text_json TEXT, story_cluster_id TEXT, atom_ids_json TEXT,
            surface TEXT
        )"""
    )
    con.executemany(
        "INSERT INTO market_atoms VALUES (?,?,?,?,?,?)",
        [
            ("a1", "Raw Catalog Title A", "tech", None, 0.5, 1000.0),
            ("a2", "Raw Catalog Title B", "tech", None, 0.4, 2000.0),
            ("a3", "Raw Catalog Title C", "sports", None, 0.6, 3000.0),
        ],
    )
    con.executemany(
        "INSERT INTO unified_judgments VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            # Founder single: must be kept, using shown_text_json
            ("u1", 1, 0, "ordinal_5", "single_atom", "great",
             json.dumps({"title": "Displayed Title A"}), "cl_1", json.dumps(["a1"]), "label_triage"),
            # Founder single sharing story_cluster_id with a1: MUST share CV fold
            ("u1", 1, 0, "ordinal_5", "single_atom", "keep",
             json.dumps({"title": "Displayed Title B"}), "cl_1", json.dumps(["a2"]), "label_triage"),
            # Non-founder grader: MUST be excluded
            ("u2", 0, 0, "ordinal_5", "single_atom", "dull",
             json.dumps({"title": "Non Founder Title"}), "cl_2", json.dumps(["a3"]), "label_triage"),
            # Combination / pair row: MUST NOT be exploded into standalone rows
            ("u1", 1, 0, "ordinal_5", "combination", "keep",
             json.dumps({"title": "Pair Title"}), "cl_3", json.dumps(["a1", "a2"]), "label_triage"),
            # Sealed row: MUST be excluded
            ("u1", 1, 1, "ordinal_5", "single_atom", "dull",
             json.dumps({"title": "Sealed Title"}), "cl_4", json.dumps(["a3"]), "label_triage"),
            # Missing shown_text_json: MUST be excluded (no fallback to raw_title)
            ("u1", 1, 0, "ordinal_5", "single_atom", "keep",
             None, "cl_5", json.dumps(["a3"]), "label_triage"),
            # Malformed shown_text_json: MUST be excluded
            ("u1", 1, 0, "ordinal_5", "single_atom", "keep",
             "{not valid json", "cl_6", json.dumps(["a3"]), "label_triage"),
        ],
    )
    con.commit()
    con.close()

    rows = trainer.load_founder_single_examples(db)
    assert len(rows) == 2
    assert {r["title"] for r in rows} == {"Displayed Title A", "Displayed Title B"}
    assert all(r["text_source"] == "shown_text_json" for r in rows)
    assert rows[0]["fold"] == rows[1]["fold"]
    by_grade = {r["canonical_grade"]: r for r in rows}
    assert by_grade["great"]["y_great"] == 1.0 and by_grade["great"]["y_playable"] == 1.0
    assert by_grade["keep"]["y_great"] == 0.0 and by_grade["keep"]["y_playable"] == 1.0


def test_pair_loader_is_order_invariant_and_rejects_ambiguous_or_mismatched_rows(
    tmp_path,
) -> None:
    import json
    import sys
    import zipfile
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo_root / "tools" / "research_loop"))
    import train_live_taste_model as trainer

    zpath = tmp_path / "batch.zip"
    batch_payload = {
        "batch_id": "synthetic-batch-1",
        "drafts": [
            {
                "draft_id": "d1",
                "card": {
                    "category": "Daily · Culture",
                    "preview_rows": [{"label": "Item Left"}, {"label": "Item Right"}],
                },
            }
        ],
    }
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("blind/batch.json", json.dumps(batch_payload))

    row_a = {
        "set": "synthetic-batch-1",
        "draft_id": "d1",
        "item_key": "d1",
        "grader_hash": "grader:alpha",
        "answer": "keep",
    }
    row_b = {
        "set": "synthetic-batch-1",
        "draft_id": "d1",
        "item_key": "d1",
        "grader_hash": "grader:beta",
        "answer": "dull",
    }
    row_wrong_batch = {
        "set": "other-batch",
        "draft_id": "d1",
        "item_key": "d1",
        "grader_hash": "grader:alpha",
        "answer": "dull",
    }
    row_wrong_key = {
        "set": "synthetic-batch-1",
        "draft_id": "d1",
        "item_key": "d2",
        "grader_hash": "grader:alpha",
        "answer": "dull",
    }

    exp_ab = tmp_path / "ab.json"
    exp_ba = tmp_path / "ba.json"
    exp_ab.write_text(json.dumps({"batch_id": "synthetic-batch-1", "rows": [row_a, row_b, row_wrong_batch, row_wrong_key]}))
    exp_ba.write_text(json.dumps({"batch_id": "synthetic-batch-1", "rows": [row_b, row_a, row_wrong_key, row_wrong_batch]}))

    # Without explicit grader: ambiguous multi-grader draft rejected in BOTH orders.
    assert trainer.load_wave11_whole_pairs(zpath, exp_ab) == []
    assert trainer.load_wave11_whole_pairs(zpath, exp_ba) == []

    # With explicit grader & batch: identical result in BOTH input orders.
    out_ab = trainer.load_wave11_whole_pairs(
        zpath, exp_ab, target_grader_hash="grader:alpha", target_batch_id="synthetic-batch-1"
    )
    out_ba = trainer.load_wave11_whole_pairs(
        zpath, exp_ba, target_grader_hash="grader:alpha", target_batch_id="synthetic-batch-1"
    )
    assert out_ab == out_ba
    assert len(out_ab) == 1 and out_ab[0]["answer"] == "keep"


def test_promote_best_easy_opener_respects_ours_non_adjacency() -> None:
    from app.utils.guess_daily import _promote_best_easy_opener

    chosen = [
        ("fp0", {"kind": "side", "topic": "Sports", "prompt": "Auston Matthews 50+ goals this NHL season", "ours": False}),
        ("fp1", {"kind": "versus", "topic": "Stars", "prompt": "Which is more likely?", "ours": True}),
        ("fp2", {"kind": "side", "topic": "Stars", "prompt": "Oscars Best Picture Winner", "ours": True}),
        ("fp3", {"kind": "versus", "topic": "Money", "prompt": "Which is more likely?", "ours": False}),
        ("fp4", {"kind": "side", "topic": "Money", "prompt": "OpenAI completes an IPO this year", "ours": False}),
    ]
    reordered = _promote_best_easy_opener(chosen)
    # fp2 has ours=True and slot 1 has ours=True, so slot 0 must pick fp4 instead!
    assert reordered[0][0] == "fp4"
    assert not (reordered[0][1]["ours"] and reordered[1][1]["ours"])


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
