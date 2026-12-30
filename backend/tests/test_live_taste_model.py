"""Tests for the learned two-head taste and relational synergy model.

Verifies:
- Continuous soft scoring with zero category hard-bans.
- Alex's exact mention-market examples (Apple<->Google and Netflix football vs.
  Taylor Swift rise strongly, while Eli Lilly 'ESMO' vs. Mastercard 'Holiday'
  and BAFTA Make Up & Hair stay low).
- Integration into Discover salience boost and relational pair bundles, including
  Checker's 24-order reciprocal-subject regression with shared event phrasing.
- Trainer hygiene: single-grader enforcement, repeat-save dedup, conflicting-save
  removal, verified displayed wording, batch-wide single-grader pair check,
  empty item_key rejection, and exact ``--output`` file evaluation.
- Integration into Daily Challenge bank selection and Card #1 opener promotion.
"""

from __future__ import annotations

import itertools
import json
import sqlite3
import sys
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.utils.exceptional_discover_cards import (
    compute_non_fresh_salience_boost,
    discover_relational_pair_bundles,
    relational_pair_cards,
)
from app.utils.guess_daily import (
    _daily_taste_bucket,
    _pick_step_primaries,
    _promote_best_easy_opener,
    load_daily_schedule,
    synthesize_daily_schedule_day,
)
from app.utils.live_taste_model import (
    LIVE_TASTE_SCORING_ENABLED_ENV,
    is_live_taste_scoring_enabled,
    load_weights,
    score_pair_taste,
    score_standalone_taste,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from tools.research_loop import train_live_taste_model as trainer  # noqa: E402


def _make_synthetic_db(path: Path, atom_rows: list[tuple], judgment_rows: list[tuple]) -> None:
    con = sqlite3.connect(path)
    con.execute(
        """CREATE TABLE market_atoms (
            atom_id TEXT, raw_title TEXT, category TEXT, llm_sport_category TEXT,
            p_market REAL, volume_24h REAL
        )"""
    )
    con.execute(
        """CREATE TABLE unified_judgments (
            judgment_uid TEXT, graded_at TEXT, item_key TEXT,
            grader_id TEXT, is_founder INTEGER, is_sealed_eval INTEGER,
            judgment_type TEXT, target_kind TEXT, canonical_grade TEXT,
            shown_text_json TEXT, story_cluster_id TEXT, atom_ids_json TEXT,
            surface TEXT
        )"""
    )
    con.executemany("INSERT INTO market_atoms VALUES (?,?,?,?,?,?)", atom_rows)
    con.executemany(
        "INSERT INTO unified_judgments VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        judgment_rows,
    )
    con.commit()
    con.close()


def test_weights_artifact_loads_with_validation_metadata() -> None:
    artifact = load_weights()
    assert artifact["version"] == "live_taste_weights_v1"
    assert artifact["grader_scope"] == "founder_only"
    assert "grader_id" not in artifact
    assert artifact["text_source"] == "shown_text_json_only"
    val = artifact["validation"]
    assert "grader_id" not in val
    assert val["cv_grouping"] == "story_components_cluster_atom_title"
    assert val["train_rows_single_atom_non_sealed"] >= 100
    assert val["shown_text_json_rows"] == val["train_rows_single_atom_non_sealed"]
    assert 0.0 <= val["oof_playable_auc"] <= 1.0
    assert 0.0 <= val["oof_great_auc"] <= 1.0
    assert 0.0 <= val["oof_great_vs_keep_auc"] <= 1.0
    assert val["oof_playable_comparisons"] > 0
    assert val["oof_great_comparisons"] > 0
    assert val["oof_great_vs_keep_comparisons"] > 0
    assert isinstance(val["oof_folds"], list) and len(val["oof_folds"]) == 5
    # Verify unverified/retrospective whole-pair results are never marked batch-verified.
    assert val.get("wave11_batch_verified") is not True or val.get("wave11_whole_pair_auc") is not None


def test_trainer_dedups_repeats_drops_conflicts_and_separates_founders(
    tmp_path: Path,
) -> None:
    db = tmp_path / "synthetic.sqlite"
    atoms = [
        (f"a{i}", f"Displayed {i}", "tech", None, 0.5, 1000.0) for i in range(1, 6)
    ] + [
        ("a6", "Conflict 6", "tech", None, 0.5, 1000.0),
        ("a7", "Other Founder 1", "tech", None, 0.5, 1000.0),
        ("a8", "Other Founder 2", "tech", None, 0.5, 1000.0),
    ]
    t1 = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    t2 = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    judgments = []
    # 5 valid targets saved twice across two slates by founder u1 (must count as 5, not 10).
    for i in range(1, 6):
        judgments.append(
            (f"u1_s1_{i}", t1, f"ik_{i}", "u1", 1, 0, "ordinal_5", "single_atom",
             "great" if i == 1 else "keep", json.dumps({"title": f"Displayed {i}"}), f"cl_{i}", json.dumps([f"a{i}"]), "label_triage")
        )
        judgments.append(
            (f"u1_s2_{i}", t2, f"ik_{i}_rep", "u1", 1, 0, "ordinal_5", "single_atom",
             "great" if i == 1 else "keep", json.dumps({"title": f"Displayed {i}"}), f"cl_{i}", json.dumps([f"a{i}"]), "label_triage")
        )
    # 6th target has conflicting saves -> dropped completely.
    judgments.append(
        ("u1_c1", t1, "ik_6a", "u1", 1, 0, "ordinal_5", "single_atom",
         "keep", json.dumps({"title": "Conflict 6"}), "cl_6", json.dumps(["a6"]), "label_triage")
    )
    judgments.append(
        ("u1_c2", t2, "ik_6b", "u1", 1, 0, "ordinal_5", "single_atom",
         "dull", json.dumps({"title": "Conflict 6"}), "cl_6", json.dumps(["a6"]), "label_triage")
    )
    # Missing & malformed shown_text_json -> dropped.
    judgments.append(
        ("u1_miss", t1, "ik_7", "u1", 1, 0, "ordinal_5", "single_atom",
         "keep", None, "cl_7", json.dumps(["a7"]), "label_triage")
    )
    judgments.append(
        ("u1_bad", t1, "ik_8", "u1", 1, 0, "ordinal_5", "single_atom",
         "keep", "{bad json", "cl_8", json.dumps(["a8"]), "label_triage")
    )
    # Second founder alias u2 -> must raise without --grader-id, excluded with grader_id="u1".
    judgments.append(
        ("u2_1", t1, "ik_u2_1", "u2", 1, 0, "ordinal_5", "single_atom",
         "dull", json.dumps({"title": "Other Founder 1"}), "cl_9", json.dumps(["a7"]), "label_triage")
    )
    judgments.append(
        ("u2_2", t1, "ik_u2_2", "u2", 1, 0, "ordinal_5", "single_atom",
         "dull", json.dumps({"title": "Other Founder 2"}), "cl_10", json.dumps(["a8"]), "label_triage")
    )
    # Pair row -> never exploded.
    judgments.append(
        ("u1_pair", t1, "ik_p", "u1", 1, 0, "ordinal_5", "combination",
         "keep", json.dumps({"title": "Pair Only"}), "cl_11", json.dumps(["a1", "a2"]), "label_triage")
    )
    _make_synthetic_db(db, atoms, judgments)

    with pytest.raises(ValueError, match="Multiple founder IDs"):
        trainer.load_founder_single_examples(db)

    rows = trainer.load_founder_single_examples(db, grader_id="u1")
    assert len(rows) == 5
    assert {r["title"] for r in rows} == {f"Displayed {i}" for i in range(1, 6)}
    assert all(r["text_source"] == "shown_text_json" for r in rows)


def test_pair_loader_rejects_disjoint_multi_grader_pool_empty_key_and_label_mismatch(
    tmp_path: Path,
) -> None:
    zpath = tmp_path / "batch.zip"
    batch_payload = {
        "batch_id": "synthetic-batch-1",
        "drafts": [
            {
                "draft_id": f"d{i}",
                "card": {
                    "category": "Daily · Culture",
                    "preview_rows": [{"label": f"Left {i}"}, {"label": f"Right {i}"}],
                },
            }
            for i in range(1, 5)
        ],
    }
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("blind/batch.json", json.dumps(batch_payload))

    rows = [
        {"set": "synthetic-batch-1", "draft_id": "d1", "item_key": "d1", "grader_hash": "grader:alpha", "answer": "keep"},
        {"set": "synthetic-batch-1", "draft_id": "d2", "item_key": "d2", "grader_hash": "grader:alpha", "answer": "dull"},
        {"set": "synthetic-batch-1", "draft_id": "d3", "item_key": "d3", "grader_hash": "grader:beta", "answer": "keep"},
        {"set": "synthetic-batch-1", "draft_id": "d4", "item_key": "d4", "grader_hash": "grader:beta", "answer": "dull"},
        # Empty item_key & mismatched displayed labels must be rejected even with matching grader.
        {"set": "synthetic-batch-1", "draft_id": "d1", "item_key": "", "grader_hash": "grader:alpha", "answer": "dull"},
        {"set": "synthetic-batch-1", "draft_id": "d2", "item_key": "d2", "grader_hash": "grader:alpha", "answer": "keep", "shown_labels": ["Wrong", "Label"]},
    ]
    exp_fwd = tmp_path / "fwd.json"
    exp_rev = tmp_path / "rev.json"
    exp_fwd.write_text(json.dumps({"batch_id": "synthetic-batch-1", "rows": rows}))
    exp_rev.write_text(json.dumps({"batch_id": "synthetic-batch-1", "rows": list(reversed(rows))}))

    # Without explicit grader: disjoint multi-grader pool returns [] in BOTH orders.
    assert trainer.load_wave11_whole_pairs(zpath, exp_fwd) == []
    assert trainer.load_wave11_whole_pairs(zpath, exp_rev) == []

    # With explicit grader: returns exactly that grader's 2 pairs in BOTH orders.
    alpha_fwd = trainer.load_wave11_whole_pairs(
        zpath, exp_fwd, target_grader_hash="grader:alpha", target_batch_id="synthetic-batch-1"
    )
    alpha_rev = trainer.load_wave11_whole_pairs(
        zpath, exp_rev, target_grader_hash="grader:alpha", target_batch_id="synthetic-batch-1"
    )
    assert alpha_fwd == alpha_rev
    assert [p["draft_id"] for p in alpha_fwd] == ["d1", "d2"]
    assert [p["answer"] for p in alpha_fwd] == ["keep", "dull"]


def test_trainer_evaluates_exact_custom_output_file(tmp_path: Path) -> None:
    db_pos = tmp_path / "pos.sqlite"
    db_neg = tmp_path / "neg.sqlite"
    atoms = [
        (
            f"m{i}",
            f"Story {'alpha_magic_word' if i % 2 == 0 else 'omega_dull_word'} {i}",
            "tech",
            None,
            0.5,
            5000.0,
        )
        for i in range(40)
    ]
    j_pos, j_neg = [], []
    t_stamp = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    for i in range(40):
        word = "alpha_magic_word" if i % 2 == 0 else "omega_dull_word"
        g_pos = "keep" if i % 2 == 0 else "dull"
        g_neg = "dull" if i % 2 == 0 else "keep"
        j_pos.append((f"p{i}", t_stamp, f"p{i}", "u1", 1, 0, "ordinal_5", "single_atom", g_pos, json.dumps({"title": f"Story {word} {i}"}), f"c{i}", json.dumps([f"m{i}"]), "label_triage"))
        j_neg.append((f"n{i}", t_stamp, f"n{i}", "u1", 1, 0, "ordinal_5", "single_atom", g_neg, json.dumps({"title": f"Story {word} {i}"}), f"c{i}", json.dumps([f"m{i}"]), "label_triage"))
    _make_synthetic_db(db_pos, atoms, j_pos)
    _make_synthetic_db(db_neg, atoms, j_neg)

    now_dt = datetime.now(UTC)
    frozen_iso = (now_dt - timedelta(days=2)).isoformat()
    shown_iso = (now_dt - timedelta(days=1)).isoformat()
    answered_iso = (now_dt - timedelta(hours=12)).isoformat()
    g1_hash = trainer._anonymized_grader_hash("u1")
    drafts = [
        {"draft_id": "d_pos", "card": {"prompt_text": "Which is more likely?", "category": "tech", "preview_rows": [{"label": "alpha_magic_word one"}, {"label": "alpha_magic_word two"}]}},
        {"draft_id": "d_neg", "card": {"prompt_text": "Which is more likely?", "category": "tech", "preview_rows": [{"label": "omega_dull_word one"}, {"label": "omega_dull_word two"}]}},
    ]
    zpath = tmp_path / "pairs.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("blind/batch.json", json.dumps({"batch_id": "b-eval", "drafts": drafts}))
    epath = tmp_path / "pairs.json"
    epath.write_text(json.dumps({
        "batch_id": "b-eval",
        "rows": [
            {"set": "b-eval", "draft_id": "d_pos", "item_key": "d_pos", "grader_hash": g1_hash, "answer": "keep", "first_shown_at": shown_iso, "first_answered_at": answered_iso, "provenance_verified": True},
            {"set": "b-eval", "draft_id": "d_neg", "item_key": "d_neg", "grader_hash": g1_hash, "answer": "dull", "first_shown_at": shown_iso, "first_answered_at": answered_iso, "provenance_verified": True},
        ],
        "sealed_manifests": {
            "b-eval": {
                "batch_id": "b-eval",
                "snapshot_id": "snap-eval",
                "is_historical_backfill": False,
                "frozen_at": frozen_iso,
                "provenance_verified": True,
                "items": {
                    d["draft_id"]: {
                        "item_key": d["draft_id"],
                        "frozen_scores": {"display_sha256": trainer._sha256_json(d["card"])},
                    }
                    for d in drafts
                },
            }
        },
    }))

    out_pos = tmp_path / "weights_pos.json"
    out_neg = tmp_path / "weights_neg.json"
    trainer.main(["--sqlite", str(db_pos), "--grader-id", "u1", "--w11-zip", str(zpath), "--w11-export", str(epath), "--grader-hash", g1_hash, "--batch-id", "b-eval", "--output", str(out_pos)])
    trainer.main(["--sqlite", str(db_neg), "--grader-id", "u1", "--w11-zip", str(zpath), "--w11-export", str(epath), "--grader-hash", g1_hash, "--batch-id", "b-eval", "--output", str(out_neg)])

    w_pos = json.loads(out_pos.read_text(encoding="utf-8"))
    w_neg = json.loads(out_neg.read_text(encoding="utf-8"))
    assert w_pos["validation"]["wave11_batch_verified"] is True
    assert w_neg["validation"]["wave11_batch_verified"] is True
    assert w_pos["validation"]["wave11_whole_pair_auc"] == 1.0
    assert w_neg["validation"]["wave11_whole_pair_auc"] == 0.0
    assert w_pos["validation"]["wave11_retrospective_pairs"] == 0
    assert w_neg["validation"]["wave11_retrospective_pairs"] == 0


def test_reciprocal_pairs_with_shared_event_phrase_survive_all_24_orders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    # Checker 8017807316: firms sort after "Annual Meeting"; ending appears on forward leg only.
    candidates = [
        {"market_id": 1, "group_id": "g1", "title": "Will Yankee Labs mention Zebra Corp at the Annual Meeting?", "category": "tech", "probability": 0.48, "volume_24h": 5000, "status": "open"},
        {"market_id": 2, "group_id": "g2", "title": "Will Zebra Corp mention Yankee Labs?", "category": "tech", "probability": 0.60, "volume_24h": 5000, "status": "open"},
        {"market_id": 3, "group_id": "g3", "title": "Will Victor Group mention Whiskey Tech at the Annual Meeting?", "category": "tech", "probability": 0.48, "volume_24h": 5000, "status": "open"},
        {"market_id": 4, "group_id": "g4", "title": "Will Whiskey Tech mention Victor Group?", "category": "tech", "probability": 0.60, "volume_24h": 5000, "status": "open"},
    ]
    verified = {("1", "2"): True, ("3", "4"): True}
    for perm in itertools.permutations(candidates):
        bundles = discover_relational_pair_bundles(perm, verified_pairs=verified, max_bundles=4)
        cards = relational_pair_cards(perm, verified_pairs=verified, max_cards=4)
        assert len(bundles) == 2
        assert len(cards) == 2
        assert bundles[0]["story_key"] != bundles[1]["story_key"]


def test_promote_best_easy_opener_respects_ours_non_adjacency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    chosen = [
        ("fp0", {"kind": "side", "topic": "Sports", "prompt": "Auston Matthews 50+ goals this NHL season", "ours": False}),
        ("fp1", {"kind": "versus", "topic": "Stars", "prompt": "Which is more likely?", "ours": True}),
        ("fp2", {"kind": "side", "topic": "Money", "prompt": "OpenAI completes an IPO this year", "ours": False}),
        ("fp3", {"kind": "versus", "topic": "Money", "prompt": "Which is more likely?", "ours": False}),
        ("fp4", {"kind": "side", "topic": "Stars", "prompt": "Oscars Best Picture Winner", "ours": True}),
    ]
    reordered = _promote_best_easy_opener(chosen)
    assert reordered[0][0] == "fp2"
    assert not any(
        bool(a[1].get("ours")) and bool(b[1].get("ours"))
        for a, b in zip(reordered, reordered[1:])
    )


def test_standalone_soft_scores_separate_marquee_from_obscure_without_bans() -> None:
    oscars = score_standalone_taste("Oscars Best Picture Winner", "entertainment", top_prob=0.45, volume_24h=50000)
    makeup = score_standalone_taste("BAFTA Film Awards: Best Make Up & Hair", "entertainment", top_prob=0.45, volume_24h=50000)
    esmo = score_standalone_taste("Will Eli Lilly say 'ESMO' on its earnings call?", "economics", top_prob=0.45, volume_24h=50000)
    nhl_prop = score_standalone_taste("Auston Matthews 50+ goals this NHL season", "sports", top_prob=0.45, volume_24h=50000)

    assert oscars > 0.75
    assert 0.0 < makeup < 0.30
    assert 0.0 < esmo < 0.20
    assert 0.0 < nhl_prop < 0.35
    assert oscars > nhl_prop > makeup > esmo


def test_mention_markets_rise_when_familiar_and_synergistic_not_banned() -> None:
    apple_google = score_pair_taste(
        {"title": "Will Apple mention Google on its earnings call?", "category": "tech", "probability": 0.40, "volume_24h": 30000},
        {"title": "Will Google mention Apple on its earnings call?", "category": "tech", "probability": 0.58, "volume_24h": 30000},
    )
    netflix_foil = score_pair_taste(
        {"title": "Will Netflix mention football?", "category": "entertainment", "probability": 0.62, "volume_24h": 25000},
        {"title": "Will Netflix mention Taylor Swift?", "category": "entertainment", "probability": 0.40, "volume_24h": 25000},
    )
    lilly_mastercard = score_pair_taste(
        {"title": "Will Eli Lilly say 'ESMO' on its earnings call?", "category": "economics", "probability": 0.40, "volume_24h": 25000},
        {"title": "Will Mastercard say 'Holiday' on its earnings call?", "category": "economics", "probability": 0.58, "volume_24h": 25000},
    )
    assert apple_google["archetype"] == "reciprocal_cross_mention"
    assert apple_google["synergy_lift"] > 0.15
    assert apple_google["score"] > 0.78
    assert netflix_foil["archetype"] == "same_subject_cultural_foil"
    assert netflix_foil["synergy_lift"] > 0.12
    assert netflix_foil["score"] > 0.75
    assert lilly_mastercard["score"] < 0.35


def test_discover_salience_boost_and_reciprocal_pair_bundle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    oscars_boost = compute_non_fresh_salience_boost("Oscars Best Picture Winner", "entertainment", top_prob=0.50, volume_24h=50000)
    makeup_boost = compute_non_fresh_salience_boost("BAFTA Film Awards: Best Make Up & Hair", "entertainment", top_prob=0.50, volume_24h=50000)
    esmo_boost = compute_non_fresh_salience_boost("Will Eli Lilly say 'ESMO' on its earnings call?", "economics", top_prob=0.50, volume_24h=50000)
    assert oscars_boost > makeup_boost * 2.0
    assert oscars_boost > esmo_boost * 3.0
    assert esmo_boost > 0.0

    candidates = [
        {"market_id": 101, "group_id": "g-apple", "title": "Will Apple mention Google on its earnings call?", "category": "tech", "probability": 0.40, "volume_24h": 50000, "status": "open"},
        {"market_id": 102, "group_id": "g-google", "title": "Will Google mention Apple on its earnings call?", "category": "tech", "probability": 0.58, "volume_24h": 50000, "status": "open"},
        {"market_id": 201, "group_id": "g-nyc-a", "title": "Over 40 inches of snow in New York?", "category": "weather", "probability": 0.45, "volume_24h": 5000, "status": "open"},
        {"market_id": 202, "group_id": "g-nyc-b", "title": "New York Knicks win NBA Finals?", "category": "sports", "probability": 0.25, "volume_24h": 5000, "status": "open"},
    ]
    bundles = discover_relational_pair_bundles(candidates, verified_pairs={("101", "102"): True, ("201", "202"): True}, max_bundles=5)
    assert len(bundles) == 2
    assert bundles[0]["story_key"] == "story:reciprocal_apple--google"
    assert "Apple" in bundles[0]["headline"] and "Google" in bundles[0]["headline"]


def test_daily_opener_prefers_broad_marquee_card_over_nhl_player_prop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    pool = [
        ("fp_nhl", {"id": "e1", "kind": "side", "topic": "Sports", "prompt": "Auston Matthews scores 50+ goals this NHL season", "short": "Matthews 50 goals", "context": "Regular season NHL goal total prop.", "ours": False}),
        ("fp_oscars", {"id": "e2", "kind": "side", "topic": "Stars", "prompt": "An upset wins Oscars Best Picture", "short": "Oscars Best Picture", "context": "Academy Awards flagship film prize.", "ours": False}),
        ("fp_openai", {"id": "e3", "kind": "side", "topic": "Money", "prompt": "OpenAI completes an IPO this year", "short": "OpenAI IPO", "context": "Will OpenAI go public on a major US exchange?", "ours": False}),
        ("fp_vs1", {"id": "v1", "kind": "versus", "topic": "Stars", "prompt": "Which is more likely?", "options": [{"outcome_name": "Will Netflix mention football?"}, {"outcome_name": "Will Netflix mention Taylor Swift?"}], "ours": True}),
        ("fp_vs2", {"id": "v2", "kind": "versus", "topic": "Money", "prompt": "Which is more likely?", "options": [{"outcome_name": "Will Apple mention Google on its earnings call?"}, {"outcome_name": "Will Google mention Apple on its earnings call?"}], "ours": False}),
        ("fp_sb", {"id": "e4", "kind": "side", "topic": "Sports", "prompt": "A wildcard team wins the Super Bowl", "short": "Super Bowl wildcard", "context": "NFL championship game outcome.", "ours": False}),
    ]
    day_str = (datetime.now(UTC) + timedelta(days=30)).date().isoformat()
    chosen = _pick_step_primaries(day_str, "easy", pool, desired_kinds=("side", "versus", "side", "versus", "side"), recent_fps=set(), topic_counts={"Sports": 0, "Stars": 0, "Money": 0}, topics=("Sports", "Stars", "Money"))
    assert chosen is not None and len(chosen) == 5
    assert "fp_nhl" not in {fp for fp, _ in chosen}
    assert chosen[0][0] in {"fp_oscars", "fp_openai", "fp_sb"}


def test_serialized_artifact_omits_private_grader_marker(tmp_path: Path) -> None:
    """Coordinator #16551: private grader identifier must never enter serialized JSON."""
    db_path = tmp_path / "privacy.sqlite"
    marker = "synthetic_private_marker_88412"
    t_stamp = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    atoms = [(f"p{i}", f"Market {i}", "tech", None, 0.5, 5000.0) for i in range(10)]
    judgments = [
        (
            f"j{i}", t_stamp, f"j{i}", marker, 1, 0, "ordinal_5", "single_atom",
            "keep" if i % 2 == 0 else "dull",
            json.dumps({"title": f"Market {i}"}), f"sc{i}", json.dumps([f"p{i}"]), "label_triage",
        )
        for i in range(10)
    ]
    _make_synthetic_db(db_path, atoms, judgments)
    out_path = tmp_path / "out.json"
    trainer.main(["--sqlite", str(db_path), "--grader-id", marker, "--output", str(out_path)])
    raw = out_path.read_text(encoding="utf-8")
    parsed = json.loads(raw)
    assert marker not in raw
    assert "grader_id" not in parsed
    assert "grader_id" not in parsed["validation"]


def _build_checker_schema_db(
    path: Path,
    *,
    reverse: bool,
    link_first_entity: bool = True,
    reserved_eligible: bool = False,
) -> None:
    from tools.research_loop.schema import SCHEMA_SQL

    now_dt = datetime.now(UTC)
    snap_at = (now_dt - timedelta(days=5)).isoformat()
    graded_at = (now_dt - timedelta(days=2)).isoformat()
    res_at = (now_dt + timedelta(days=30)).isoformat()
    con = sqlite3.connect(path)
    con.executescript(SCHEMA_SQL)
    con.execute(
        "INSERT INTO catalog_snapshots VALUES (?,?,?,?,?,?)",
        ("snap-1", snap_at, "deadbeef", 11, 22, "synthetic"),
    )

    indices = list(range(10))
    if reverse:
        indices.reverse()

    atom_rows = []
    sem_rows = []
    judg_rows = []
    for i in indices:
        aid = f"a{i}"
        sc = f"story_{i}"
        title = f"Synthetic binary proposition number {i}?"
        atom_rows.append(
            (
                aid, "snap-1", 1000 + i, "kalshi", f"ext-{i}", None,
                "binary_market", title, title, "Rules", "tech", None,
                0.5, 0.02, 50000.0, 5000.0, 10000.0, 0, None,
                2, 0.0, 0.5, res_at, 30.0, 0, 0, 1,
                1, None, 1, None, 1.0, "standard", None, i + 1,
                f"twin_{i}", f"ent_{i}", sc, None, i % 5, 0,
            )
        )
        sec_ent = None
        if i <= 2 and link_first_entity:
            sec_ent = "SharedEntityOne"
        elif 3 <= i <= 7:
            sec_ent = "SharedEntityTwo"
        sem_rows.append((aid, "v1", f"PrimaryEntity{i}", "org", sec_ent))
        shown = json.dumps({"title": title})
        judg_rows.append(
            (
                f"j_{i}", "synth_grader", 1, graded_at, "snap-1",
                "label_triage", "synth-slate-1", "synthetic_dev",
                "ordinal_5", "single_atom", aid,
                json.dumps([aid]), "[]", json.dumps([1000 + i]),
                shown, "market", "keep" if i % 2 == 0 else "dull",
                "keep" if i % 2 == 0 else "dull", 1 if i % 2 == 0 else 0,
                0, 0, None, 0, 1.0, 1.0, sc, i % 5, 0, 1, "synthetic.json",
            )
        )

    # Ungraded reserved market whose primary entity links to a0..a2.
    atom_rows.append(
        (
            "a_reserved", "snap-1", 1999, "kalshi", "ext-reserved", None,
            "binary_market", "Ungraded reserved proposition?", "Ungraded reserved proposition?",
            "Rules", "tech", None, 0.5, 0.02, 50000.0, 5000.0, 10000.0, 0, None,
            2, 0.0, 0.5, res_at, 30.0, 0, 0, 1,
            1, None, 1, None, 1.0, "standard", None, 11,
            "twin_reserved", "ent_reserved", "story_reserved", None,
            0 if reserved_eligible else None,
            0 if reserved_eligible else 1,
        )
    )
    sem_rows.append(("a_reserved", "v1", "SharedEntityOne", "org", None))

    con.executemany(
        "INSERT INTO market_atoms VALUES (" + ",".join("?" for _ in range(41)) + ")",
        atom_rows,
    )
    con.executemany(
        "INSERT INTO atom_semantics (atom_id, model_version, primary_entity, primary_entity_type, secondary_entity) VALUES (?,?,?,?,?)",
        sem_rows,
    )
    con.executemany(
        "INSERT INTO unified_judgments VALUES (" + ",".join("?" for _ in range(30)) + ")",
        judg_rows,
    )
    con.commit()
    con.close()


def test_story_components_quarantine_and_fold_parity_with_single_engine(
    tmp_path: Path,
) -> None:
    """Checker #16551: exact parity with single_engine admission and split_guard folds."""
    from tools.research_loop import single_engine, split_guard

    for reverse in (False, True):
        db = tmp_path / f"quarantine_rev_{int(reverse)}.sqlite"
        _build_checker_schema_db(db, reverse=reverse, link_first_entity=True, reserved_eligible=False)
        con = sqlite3.connect(db)
        se_ds = single_engine.load_training_dataset(con, include_sealed=False, grader_id="synth_grader")
        _blocked, roots = split_guard.story_components(con)
        con.close()
        pr_rows = trainer.load_founder_single_examples(db, grader_id="synth_grader")
        assert len(se_ds["items"]) == 7
        assert len(pr_rows) == 7
        assert {r["atom_id"] for r in pr_rows} == {f"a{i}" for i in range(3, 10)}
        # a3..a7 share one connected component in split_guard AND receive one CV fold in trainer.
        assert len({roots[f"story_{i}"] for i in range(3, 8)}) == 1
        assert len({r["fold"] for r in pr_rows if r["atom_id"] in {f"a{i}" for i in range(3, 8)}}) == 1

        # Fitted artifact also reports exactly 7 rows.
        out_fit = tmp_path / f"fit_rev_{int(reverse)}.json"
        trainer.main(["--sqlite", str(db), "--grader-id", "synth_grader", "--output", str(out_fit)])
        fitted = json.loads(out_fit.read_text(encoding="utf-8"))
        assert fitted["validation"]["train_rows_single_atom_non_sealed"] == 7

    # Control 1: removing the entity link restores agreement at 10.
    db_unlink = tmp_path / "unlinked.sqlite"
    _build_checker_schema_db(db_unlink, reverse=False, link_first_entity=False, reserved_eligible=False)
    con = sqlite3.connect(db_unlink)
    assert len(single_engine.load_training_dataset(con, include_sealed=False, grader_id="synth_grader")["items"]) == 10
    con.close()
    assert len(trainer.load_founder_single_examples(db_unlink, grader_id="synth_grader")) == 10

    # Control 2: making the ungraded market eligible restores agreement at 10.
    db_elig = tmp_path / "eligible.sqlite"
    _build_checker_schema_db(db_elig, reverse=False, link_first_entity=True, reserved_eligible=True)
    con = sqlite3.connect(db_elig)
    assert len(single_engine.load_training_dataset(con, include_sealed=False, grader_id="synth_grader")["items"]) == 10
    con.close()
    assert len(trainer.load_founder_single_examples(db_elig, grader_id="synth_grader")) == 10


def _seed_clean_ten_market_catalog(
    db_path: Path,
    *,
    snap_at: datetime,
    res_at: datetime,
    early_p_market: float = 0.50,
) -> list[str]:
    from tools.research_loop.schema import SCHEMA_SQL

    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA_SQL)
    con.execute(
        "INSERT INTO catalog_snapshots VALUES (?,?,?,?,?,?)",
        ("snap-1", snap_at.isoformat(), "deadbeef", 10, 20, "synthetic"),
    )
    titles = []
    for i in range(10):
        aid = f"a{i}"
        title = f"Synthetic binary proposition number {i}?"
        titles.append(title)
        p_val = early_p_market if i < 3 else 0.50
        con.execute(
            "INSERT INTO market_atoms VALUES (" + ",".join("?" for _ in range(41)) + ")",
            (
                aid, "snap-1", 1000 + i, "kalshi", f"ext-{i}", None,
                "binary_market", title, title, "Rules", "tech", None,
                p_val, 0.02, 50000.0, 5000.0, 10000.0, 0, None,
                2, 0.0, 0.5, res_at.isoformat(), 30.0, 0, 0, 1,
                1, None, 1, None, 1.0, "standard", None, i + 1,
                f"twin_{i}", f"ent_{i}", f"story_{i}", None, i % 5, 0,
            ),
        )
        con.execute(
            "INSERT INTO atom_semantics (atom_id, model_version, primary_entity, primary_entity_type, secondary_entity) VALUES (?,?,?,?,?)",
            (aid, "v1", f"PrimaryEntity{i}", "org", "SharedEntityTwo" if 3 <= i <= 7 else None),
        )
    con.commit()
    con.close()
    return titles


def _reconcile_rows_for_source(
    db_path: Path,
    tmp_path: Path,
    source_kind: str,
    rows: list[dict],
) -> None:
    from tools.research_loop.reconcile import reconcile_all_grades

    src_file = tmp_path / f"{source_kind}_{len(rows)}.json"
    if source_kind == "answers_export":
        src_file.write_text(json.dumps({"count": len(rows), "rows": rows}), encoding="utf-8")
        cfg = {"answers_export": src_file}
    else:
        rg_rows = [
            {
                "surface": "label_triage",
                "slate_id": r["set"],
                "item_key": r["item_key"],
                "grade": r["answer"],
                "raw_grade": r["answer"],
                "position": r["position"],
                "graded_at": r["time"],
                "grader_id": r["grader_id"],
                "is_founder": True,
                "expert": True,
                "served_card": r["served_card"],
            }
            for r in rows
        ]
        src_file.write_text(json.dumps({"count": len(rg_rows), "grades": rg_rows}), encoding="utf-8")
        cfg = {"ranking_grades": src_file}
    reconcile_all_grades(db_path, tmp_path / "missing_catalog.sqlite", sources_config=cfg, founder_id="synth_grader")


def _single_export_row(slate: str, aid: str, title: str, answer: str, pos: int, ts: str, grader: str = "synth_grader") -> dict:
    # reconcile_all_grades maps item_key via fun:<source>:<external_id>.
    ik = f"fun:kalshi:ext-{aid[1:]}"
    return {
        "set": slate,
        "item_key": ik,
        "answer": answer,
        "position": pos,
        "time": ts,
        "grader_id": grader,
        "is_founder": True,
        "expert": True,
        "served_card": {
            "item_key": ik,
            "kind": "keep_fix_drop",
            "position": pos,
            "card": {"title": title},
        },
    }


def test_reconcile_excludes_pre_snapshot_grades_and_prevents_future_price_leak(
    tmp_path: Path,
) -> None:
    """Checker 8022305713: 4/4 runs drop pre-snapshot grades and ignore future price shifts."""
    from tools.research_loop import single_engine

    now_dt = datetime.now(UTC)
    snap_at = now_dt - timedelta(days=5)
    res_at = now_dt + timedelta(days=30)

    for source_kind in ("answers_export", "ranking_grades"):
        for reverse in (False, True):
            outputs = []
            for early_p in (0.50, 0.96):
                db_path = tmp_path / f"timing_{source_kind}_{int(reverse)}_{int(early_p * 100)}.sqlite"
                titles = _seed_clean_ten_market_catalog(db_path, snap_at=snap_at, res_at=res_at, early_p_market=early_p)
                rows = [
                    _single_export_row(
                        "synth-timing",
                        f"a{i}",
                        titles[i],
                        "keep" if i % 2 == 0 else "dull",
                        i + 1,
                        (snap_at + (timedelta(hours=-1) if i < 3 else timedelta(hours=1))).isoformat(),
                    )
                    for i in range(10)
                ]
                if reverse:
                    rows.reverse()
                _reconcile_rows_for_source(db_path, tmp_path, source_kind, rows)

                con = sqlite3.connect(db_path)
                se_uids = {it.judgment_uid for it in single_engine.load_training_dataset(con, include_sealed=False, grader_id="synth_grader")["items"]}
                con.close()
                pr_rows = trainer.load_founder_single_examples(db_path, grader_id="synth_grader")
                pr_uids = {r["judgment_uid"] for r in pr_rows}
                assert len(se_uids) == 7
                assert pr_uids == se_uids

                out_json = tmp_path / f"timing_{source_kind}_{int(reverse)}_{int(early_p * 100)}.json"
                trainer.main(["--sqlite", str(db_path), "--grader-id", "synth_grader", "--output", str(out_json)])
                outputs.append(out_json.read_bytes())
                assert json.loads(outputs[-1])["validation"]["train_rows_single_atom_non_sealed"] == 7
            # Changing later probabilities on pre-snapshot markets leaves JSON byte-for-byte identical.
            assert outputs[0] == outputs[1]

    # Control: all ten graded 1h after snapshot -> both readers admit 10.
    db_all = tmp_path / "timing_all_after.sqlite"
    titles = _seed_clean_ten_market_catalog(db_all, snap_at=snap_at, res_at=res_at)
    rows_all = [
        _single_export_row("synth-timing-ok", f"a{i}", titles[i], "keep" if i % 2 == 0 else "dull", i + 1, (snap_at + timedelta(hours=1)).isoformat())
        for i in range(10)
    ]
    _reconcile_rows_for_source(db_all, tmp_path, "answers_export", rows_all)
    con = sqlite3.connect(db_all)
    assert len(single_engine.load_training_dataset(con, include_sealed=False, grader_id="synth_grader")["items"]) == 10
    con.close()
    assert len(trainer.load_founder_single_examples(db_all, grader_id="synth_grader")) == 10


def test_wrong_displayed_wording_rejected_before_repeat_or_conflict_resolution(
    tmp_path: Path,
) -> None:
    """Cloud B 8023258528 & Checker 8023470175: 90/90 wrong-title substitutions match baseline byte-for-byte."""
    from tools.research_loop import single_engine

    now_dt = datetime.now(UTC)
    snap_at = now_dt - timedelta(days=5)
    res_at = now_dt + timedelta(days=30)
    ts_orig = (snap_at + timedelta(days=2)).isoformat()
    ts_earlier = (snap_at + timedelta(days=1)).isoformat()
    ts_later = (snap_at + timedelta(days=3)).isoformat()

    # Baseline: 10 valid saves at day+2.
    base_db = tmp_path / "wording_base.sqlite"
    titles = _seed_clean_ten_market_catalog(base_db, snap_at=snap_at, res_at=res_at)
    base_rows = [
        _single_export_row("slate-orig", f"a{i}", titles[i], "keep" if i % 2 == 0 else "dull", i + 1, ts_orig)
        for i in range(10)
    ]
    _reconcile_rows_for_source(base_db, tmp_path, "answers_export", base_rows)
    base_pr = trainer.load_founder_single_examples(base_db, grader_id="synth_grader")
    assert len(base_pr) == 10
    base_uids = {r["judgment_uid"] for r in base_pr}
    base_folds = {r["atom_id"]: r["fold"] for r in base_pr}
    base_out = tmp_path / "wording_base.json"
    trainer.main(["--sqlite", str(base_db), "--grader-id", "synth_grader", "--output", str(base_out)])
    base_bytes = base_out.read_bytes()

    # All 90 directed wrong-title same-grade substitutions (across both sources & both orders).
    tested = 0
    for i in range(10):
        for j in range(10):
            if i == j:
                continue
            source_kind = "answers_export" if tested % 2 == 0 else "ranking_grades"
            reverse = (tested // 2) % 2 == 1
            trial_db = tmp_path / f"w_{i}_{j}.sqlite"
            _seed_clean_ten_market_catalog(trial_db, snap_at=snap_at, res_at=res_at)
            rows = list(base_rows) + [
                _single_export_row("slate-dup", f"a{i}", titles[j], "keep" if i % 2 == 0 else "dull", 20, ts_earlier)
            ]
            if reverse:
                rows.reverse()
            _reconcile_rows_for_source(trial_db, tmp_path, source_kind, rows)
            con = sqlite3.connect(trial_db)
            se_uids = {it.judgment_uid for it in single_engine.load_training_dataset(con, include_sealed=False, grader_id="synth_grader")["items"]}
            con.close()
            pr_rows = trainer.load_founder_single_examples(trial_db, grader_id="synth_grader")
            assert {r["judgment_uid"] for r in pr_rows} == se_uids
            assert {(r["atom_id"], r["canonical_grade"]) for r in pr_rows} == {
                (r["atom_id"], r["canonical_grade"]) for r in base_pr
            }
            assert {r["atom_id"]: r["fold"] for r in pr_rows} == base_folds
            out_json = tmp_path / f"w_{i}_{j}.json"
            trainer.main(["--sqlite", str(trial_db), "--grader-id", "synth_grader", "--output", str(out_json)])
            assert out_json.read_bytes() == base_bytes
            tested += 1
    assert tested == 90

    # Conflicting wrong-title saves (both earlier and later) must keep all 10 valid targets.
    for ts_bad in (ts_earlier, ts_later):
        conf_db = tmp_path / f"conf_bad_{'early' if ts_bad == ts_earlier else 'late'}.sqlite"
        _seed_clean_ten_market_catalog(conf_db, snap_at=snap_at, res_at=res_at)
        rows = list(base_rows) + [
            _single_export_row("slate-bad", f"a{k}", titles[(k + 1) % 10], "dull" if k % 2 == 0 else "keep", 30 + k, ts_bad)
            for k in range(3)
        ]
        _reconcile_rows_for_source(conf_db, tmp_path, "answers_export", rows)
        assert len(trainer.load_founder_single_examples(conf_db, grader_id="synth_grader")) == 10
        out_json = tmp_path / f"{conf_db.stem}.json"
        trainer.main(["--sqlite", str(conf_db), "--grader-id", "synth_grader", "--output", str(out_json)])
        assert out_json.read_bytes() == base_bytes

    # Legitimate conflicting saves with exact wording must drop all 3 conflicted targets (7/10 left).
    legit_db = tmp_path / "conf_legit.sqlite"
    _seed_clean_ten_market_catalog(legit_db, snap_at=snap_at, res_at=res_at)
    rows = list(base_rows) + [
        _single_export_row("slate-legit", f"a{k}", titles[k], "dull" if k % 2 == 0 else "keep", 40 + k, ts_later)
        for k in range(3)
    ]
    _reconcile_rows_for_source(legit_db, tmp_path, "answers_export", rows)
    con = sqlite3.connect(legit_db)
    se_len = len(single_engine.load_training_dataset(con, include_sealed=False, grader_id="synth_grader")["items"])
    con.close()
    assert se_len == 7
    assert len(trainer.load_founder_single_examples(legit_db, grader_id="synth_grader")) == 7


def test_pair_subject_boundaries_144_and_single_subject_collision_432() -> None:
    """Cloud B 8023948958 (144/144) & Checker 06:55:29Z (432/432): distinct keys never collide."""
    triples = [
        ("Alder", "Birch", "Cedar"),
        ("Delta", "Echo", "Foxtrot"),
        ("Granite", "Harbor", "Iris"),
        ("Jasper", "Kestrel", "Linden"),
        ("Maple", "Nectar", "Opal"),
        ("Quartz", "River", "Slate"),
    ]
    # 1. Cloud B 144/144: ("A B" <-> "C") and ("A" <-> "B C") never collide.
    c_144 = 0
    for a, b, c in triples:
        ab, bc = f"{a} {b}", f"{b} {c}"
        candidates = [
            {"market_id": 1, "group_id": "g1", "title": f"Will {ab} mention {c}?", "entities": [ab, c], "category": "tech", "probability": 0.48, "volume_24h": 5000, "status": "open"},
            {"market_id": 2, "group_id": "g2", "title": f"Will {c} mention {ab}?", "entities": [c, ab], "category": "tech", "probability": 0.60, "volume_24h": 5000, "status": "open"},
            {"market_id": 3, "group_id": "g3", "title": f"Will {a} mention {bc}?", "entities": [a, bc], "category": "tech", "probability": 0.48, "volume_24h": 5000, "status": "open"},
            {"market_id": 4, "group_id": "g4", "title": f"Will {bc} mention {a}?", "entities": [bc, a], "category": "tech", "probability": 0.60, "volume_24h": 5000, "status": "open"},
        ]
        verified = {("1", "2"): True, ("3", "4"): True}
        for perm in itertools.permutations(candidates):
            bundles = discover_relational_pair_bundles(perm, verified_pairs=verified, max_bundles=4)
            cards = relational_pair_cards(perm, verified_pairs=verified, max_cards=4)
            assert len(bundles) == 2
            assert len(cards) == 2
            assert bundles[0]["story_key"] != bundles[1]["story_key"]
            assert bundles[0]["data"]["id"] != bundles[1]["data"]["id"]
            c_144 += 1
    assert c_144 == 144

    # 2. Checker 432/432: reciprocal ("A B" <-> "C") and single-entity ("A B C") never collide.
    c_432 = 0
    for a, b, c in triples:
        ab = f"{a} {b}"
        abc = f"{a} {b} {c}"
        for v1, v2 in ((5000, 5000), (50000, 5000), (5000, 50000)):
            candidates = [
                {"market_id": 1, "group_id": "g1", "title": f"Will {ab} mention {c}?", "entities": [ab, c], "category": "tech", "probability": 0.48, "volume_24h": v1, "status": "open"},
                {"market_id": 2, "group_id": "g2", "title": f"Will {c} mention {ab}?", "entities": [c, ab], "category": "tech", "probability": 0.60, "volume_24h": v1, "status": "open"},
                {"market_id": 3, "group_id": "g3", "title": f"{abc} launches product this year?", "entities": [abc], "category": "tech", "probability": 0.48, "volume_24h": v2, "status": "open"},
                {"market_id": 4, "group_id": "g4", "title": f"{abc} files for IPO this year?", "entities": [abc], "category": "tech", "probability": 0.60, "volume_24h": v2, "status": "open"},
            ]
            verified = {("1", "2"): True, ("3", "4"): True}
            for perm in itertools.permutations(candidates):
                bundles = discover_relational_pair_bundles(perm, verified_pairs=verified, max_bundles=4)
                cards = relational_pair_cards(perm, verified_pairs=verified, max_cards=4)
                assert len(bundles) == 2
                assert len(cards) == 2
                assert bundles[0]["story_key"] != bundles[1]["story_key"]
                c_432 += 1
    assert c_432 == 432

    # True duplicate reciprocal pair still collapses to 1 card.
    dup = [
        {"market_id": 1, "group_id": "g1", "title": "Will Alder Birch mention Cedar?", "entities": ["Alder Birch", "Cedar"], "category": "tech", "probability": 0.48, "volume_24h": 5000, "status": "open"},
        {"market_id": 2, "group_id": "g2", "title": "Will Cedar mention Alder Birch?", "entities": ["Cedar", "Alder Birch"], "category": "tech", "probability": 0.60, "volume_24h": 5000, "status": "open"},
        {"market_id": 3, "group_id": "g3", "title": "Will Alder Birch mention Cedar on Q4 call?", "entities": ["Alder Birch", "Cedar"], "category": "tech", "probability": 0.48, "volume_24h": 5000, "status": "open"},
        {"market_id": 4, "group_id": "g4", "title": "Will Cedar mention Alder Birch on Q4 call?", "entities": ["Cedar", "Alder Birch"], "category": "tech", "probability": 0.60, "volume_24h": 5000, "status": "open"},
    ]
    assert len(discover_relational_pair_bundles(dup, verified_pairs={("1", "2"): True, ("3", "4"): True}, max_bundles=4)) == 1


def test_namesake_false_reciprocals_72_aliases_36_and_city_displacement_108(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cloud B 8023948958 (72/72, 36/36) & Checker 06:55:29Z (108/108): identity never uses familiarity."""
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    word_pairs = [
        ("Apple", "Google"),
        ("Netflix", "Disney"),
        ("Tesla", "Nvidia"),
        ("OpenAI", "Meta"),
        ("Amazon", "Microsoft"),
        ("Uber", "TikTok"),
    ]
    cities = ("New York", "Chicago", "Austin")

    # 1. Cloud B 72/72: namesakes sharing one household word are NEVER reciprocal.
    c_72 = 0
    c_36 = 0
    for w1, w2 in word_pairs:
        f1a, f2a = f"{w1} North", f"{w2} East"
        f1b, f2b = f"{w1} South", f"{w2} West"
        for city in cities:
            for replace_both in (False, True):
                m_left = {
                    "market_id": 1, "group_id": "g1",
                    "title": f"Will {f1a} mention {f2a} in {city}?",
                    "entities": [f1a, f2a], "category": "tech", "probability": 0.48, "volume_24h": 5000, "status": "open",
                }
                t_subj = f2b
                t_targ = f1b if replace_both else f1a
                m_right = {
                    "market_id": 2, "group_id": "g2",
                    "title": f"Will {t_subj} mention {t_targ} in {city}?",
                    "entities": [t_subj, t_targ], "category": "tech", "probability": 0.60, "volume_24h": 5000, "status": "open",
                }
                verified = {("1", "2"): True}
                pair_fwd = score_pair_taste(m_left, m_right)
                pair_rev = score_pair_taste(m_right, m_left)
                assert pair_fwd["archetype"] != "reciprocal_cross_mention"
                assert pair_rev["archetype"] != "reciprocal_cross_mention"

                b_fwd = discover_relational_pair_bundles([m_left, m_right], verified_pairs=verified, max_bundles=2)
                b_rev = discover_relational_pair_bundles([m_right, m_left], verified_pairs=verified, max_bundles=2)
                assert len(b_fwd) == len(b_rev) == 1
                assert "who mentions whom" not in b_fwd[0]["headline"]
                assert b_fwd[0]["headline"] == b_rev[0]["headline"]
                assert b_fwd[0]["data"]["id"] == b_rev[0]["data"]["id"]
                c_72 += 2
                c_36 += 1
    assert c_72 == 72 and c_36 == 36

    # 2. Cloud B explicit alias table: 36/36 alias orders & 36/36 exact-name orders preserve link.
    for w1, w2 in word_pairs:
        for city in cities:
            for use_alias in (False, True):
                alias_map = {f"{w1} Labs": w1, f"{w2} Holdings": w2} if use_alias else None
                r_subj = f"{w2} Holdings" if use_alias else w2
                r_targ = f"{w1} Labs" if use_alias else w1
                m1 = {
                    "market_id": 1, "group_id": "g1",
                    "title": f"Will {w1} mention {w2} in {city}?",
                    "entities": [w1, w2], "category": "tech", "probability": 0.48, "volume_24h": 5000, "status": "open",
                }
                m2 = {
                    "market_id": 2, "group_id": "g2",
                    "title": f"Will {r_subj} mention {r_targ} in {city}?",
                    "entities": [r_subj, r_targ], "category": "tech", "probability": 0.60, "volume_24h": 5000, "status": "open",
                }
                verified = {("1", "2"): True}
                b_fwd = discover_relational_pair_bundles([m1, m2], verified_pairs=verified, subject_aliases=alias_map)
                b_rev = discover_relational_pair_bundles([m2, m1], verified_pairs=verified, subject_aliases=alias_map)
                assert b_fwd[0]["story_key"] == b_rev[0]["story_key"]
                assert b_fwd[0]["data"]["id"] == b_rev[0]["data"]["id"]
                assert b_fwd[0]["headline"] == b_rev[0]["headline"]
                assert "who mentions whom" in b_fwd[0]["headline"]

    # 3. Checker 108/108: city link to busy namesake never displaces true reciprocal pair.
    for vol3 in (50_000, 5_000):
        c_108 = 0
        for w1, w2 in word_pairs:
            a1, b1 = f"{w1} Alpha", f"{w2} Alpha"
            a2, b2 = f"{w1} Beta", f"{w2} Beta"
            for city in cities:
                m1 = {"market_id": 1, "group_id": "g1", "title": f"Will {a1} mention {b1} in {city}?", "entities": [a1, b1], "category": "tech", "probability": 0.48, "volume_24h": 5_000, "status": "open"}
                m2 = {"market_id": 2, "group_id": "g2", "title": f"Will {b1} mention {a1} in {city}?", "entities": [b1, a1], "category": "tech", "probability": 0.60, "volume_24h": 5_000, "status": "open"}
                m3 = {"market_id": 3, "group_id": "g3", "title": f"Will {b2} mention {a2} in {city}?", "entities": [b2, a2], "category": "tech", "probability": 0.60, "volume_24h": vol3, "status": "open"}
                verified = {("1", "2"): True, ("1", "3"): True}
                for perm in itertools.permutations((m1, m2, m3)):
                    bundles = discover_relational_pair_bundles(perm, verified_pairs=verified, max_bundles=1)
                    assert len(bundles) == 1
                    assert {m["market_id"] for m in bundles[0]["members"]} == {1, 2}
                    assert "who mentions whom" in bundles[0]["headline"]
                    c_108 += 1
        assert c_108 == 108


def test_four_word_speaker_namesakes_and_genuine_reciprocals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Coordinator 07:23:08Z / Checker 07:30:52Z: full speaker name never truncated at 3 words."""
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    name_sets = [
        ("North", "Alder Birch Cedar", "Delta Echo"),
        ("West", "Granite Harbor Iris", "Jasper Kestrel"),
        ("South", "Maple Nectar Opal", "Quartz River"),
        ("East", "Pine Ridge Stone", "Canyon Mesa"),
        ("Upper", "Silver Brook Crest", "Meadow Vale"),
        ("Lower", "Timber Wolf Peak", "Anchor Bay"),
    ]
    cities = ("New York", "Chicago", "Austin")

    false_checks = 0
    true_checks = 0
    for lead, short_firm, third_firm in name_sets:
        long_firm = f"{lead} {short_firm}"
        for city in cities:
            # Formats: question form & statement form.
            for fmt in ("question", "statement"):
                if fmt == "question":
                    t1 = f"Will {long_firm} mention {third_firm} in {city}?"
                    t2 = f"Will {third_firm} mention {short_firm} in {city}?"
                    t2_true = f"Will {third_firm} mention {long_firm} in {city}?"
                else:
                    t1 = f"{long_firm} mentions {third_firm} in {city}"
                    t2 = f"{third_firm} mentions {short_firm} in {city}"
                    t2_true = f"{third_firm} mentions {long_firm} in {city}"
                t3 = f"Will {short_firm} mention {third_firm} in {city}?"

                # Without tags: unrelated long_firm vs short_firm must NEVER be called reciprocal.
                m1 = {"market_id": 1, "group_id": "g1", "title": t1, "category": "tech", "probability": 0.48, "volume_24h": 50_000, "status": "open"}
                m2 = {"market_id": 2, "group_id": "g2", "title": t2, "category": "tech", "probability": 0.60, "volume_24h": 50_000, "status": "open"}
                m3 = {"market_id": 3, "group_id": "g3", "title": t3, "category": "tech", "probability": 0.48, "volume_24h": 5_000, "status": "open"}
                assert score_pair_taste(m1, m2)["archetype"] != "reciprocal_cross_mention"
                assert score_pair_taste(m2, m1)["archetype"] != "reciprocal_cross_mention"
                verified = {("1", "2"): True, ("2", "3"): True}
                for perm in itertools.permutations((m1, m2, m3)):
                    b = discover_relational_pair_bundles(perm, verified_pairs=verified, max_bundles=1)
                    assert len(b) == 1
                    assert {m["market_id"] for m in b[0]["members"]} == {2, 3}
                    assert "who mentions whom" in b[0]["headline"]
                    false_checks += 1

                # Genuine 4-word reciprocal (both with and without tags) MUST be recognized!
                for use_tags in (False, True):
                    mt1 = {**m1, **({"entities": [long_firm, third_firm]} if use_tags else {})}
                    mt2 = {"market_id": 2, "group_id": "g2", "title": t2_true, "category": "tech", "probability": 0.60, "volume_24h": 5_000, "status": "open", **({"entities": [third_firm, long_firm]} if use_tags else {})}
                    assert score_pair_taste(mt1, mt2)["archetype"] == "reciprocal_cross_mention"
                    assert score_pair_taste(mt2, mt1)["archetype"] == "reciprocal_cross_mention"
                    bf = discover_relational_pair_bundles([mt1, mt2], verified_pairs={("1", "2"): True})
                    br = discover_relational_pair_bundles([mt2, mt1], verified_pairs={("1", "2"): True})
                    assert len(bf) == len(br) == 1
                    assert "who mentions whom" in bf[0]["headline"]
                    assert bf[0]["headline"] == br[0]["headline"]
                    assert bf[0]["story_key"] == br[0]["story_key"]
                    true_checks += 1
    assert false_checks == 216  # 108 per format
    assert true_checks == 72    # 36 per format (with & without tags)


def test_sqlite_view_timing_and_incomplete_schema_rejection(tmp_path: Path) -> None:
    """Checker 07:30:52Z & 13:58:53Z / Coordinator 14:13:50Z: views & partial schemas never bypass checks."""
    now_dt = datetime.now(UTC)
    snap_at = now_dt - timedelta(days=5)
    res_at = now_dt + timedelta(days=30)

    def _convert_catalog_to_view(db_path: Path) -> None:
        con = sqlite3.connect(db_path)
        con.execute("PRAGMA foreign_keys = OFF")
        con.execute("ALTER TABLE catalog_snapshots RENAME TO fixture_catalog")
        con.execute("CREATE VIEW catalog_snapshots AS SELECT * FROM fixture_catalog")
        con.commit()
        con.close()

    # 1. All 10 answers 1h before snapshot exposed via VIEW -> 0 admitted, refuses to write output.
    db_all_early = tmp_path / "view_all_early.sqlite"
    titles = _seed_clean_ten_market_catalog(db_all_early, snap_at=snap_at, res_at=res_at)
    early_rows = [
        _single_export_row("slate-view-early", f"a{i}", titles[i], "keep" if i % 2 == 0 else "dull", i + 1, (snap_at - timedelta(hours=1)).isoformat())
        for i in range(10)
    ]
    _reconcile_rows_for_source(db_all_early, tmp_path, "answers_export", early_rows)
    _convert_catalog_to_view(db_all_early)
    assert trainer.load_founder_single_examples(db_all_early, grader_id="synth_grader") == []
    sentinel = b'{"sentinel": "preserve-me"}\n'
    out_guard = tmp_path / "guard_out.json"
    out_guard.write_bytes(sentinel)
    with pytest.raises(ValueError, match="No eligible single-market training rows"):
        trainer.main(["--sqlite", str(db_all_early), "--grader-id", "synth_grader", "--output", str(out_guard)])
    assert out_guard.read_bytes() == sentinel

    # 2. 3 early answers via VIEW -> 7 admitted & future price shifts leave output identical across 4 combos.
    for source_kind in ("answers_export", "ranking_grades"):
        for reverse in (False, True):
            outputs = []
            for early_p in (0.50, 0.96):
                db_v = tmp_path / f"view_{source_kind}_{int(reverse)}_{int(early_p * 100)}.sqlite"
                titles_v = _seed_clean_ten_market_catalog(db_v, snap_at=snap_at, res_at=res_at, early_p_market=early_p)
                rows_v = [
                    _single_export_row(
                        "slate-view-3",
                        f"a{i}",
                        titles_v[i],
                        "keep" if i % 2 == 0 else "dull",
                        i + 1,
                        (snap_at + (timedelta(hours=-1) if i < 3 else timedelta(hours=1))).isoformat(),
                    )
                    for i in range(10)
                ]
                if reverse:
                    rows_v.reverse()
                _reconcile_rows_for_source(db_v, tmp_path, source_kind, rows_v)
                _convert_catalog_to_view(db_v)
                admitted = trainer.load_founder_single_examples(db_v, grader_id="synth_grader")
                assert len(admitted) == 7
                out_v = tmp_path / f"{db_v.stem}.json"
                trainer.main(["--sqlite", str(db_v), "--grader-id", "synth_grader", "--output", str(out_v)])
                outputs.append(out_v.read_bytes())
            assert outputs[0] == outputs[1]

    # 3. Projecting warehouse missing any required column raises ValueError instead of fallback.
    for drop_col in ("source_file", "population_regime", "slate_id", "raw_grade"):
        bad_db = tmp_path / f"missing_{drop_col}.sqlite"
        _seed_clean_ten_market_catalog(bad_db, snap_at=snap_at, res_at=res_at)
        con = sqlite3.connect(bad_db)
        cols = [c[1] for c in con.execute("PRAGMA table_info(unified_judgments)").fetchall() if c[1] != drop_col]
        col_list = ", ".join(cols)
        con.execute("ALTER TABLE unified_judgments RENAME TO unified_judgments_orig")
        con.execute(f"CREATE TABLE unified_judgments AS SELECT {col_list} FROM unified_judgments_orig")
        con.execute("DROP TABLE unified_judgments_orig")
        con.commit()
        con.close()
        with pytest.raises(ValueError, match="Incomplete warehouse schema"):
            trainer.load_founder_single_examples(bad_db, grader_id="synth_grader")


def test_seed4_oof_scores_match_exported_json_exactly(tmp_path: Path) -> None:
    """Checker 07:30:52Z: OOF validation scores match serialized CLI JSON replay identically."""
    import random

    rng = random.Random(4)
    rows = []
    for i in range(118):
        _a, _b = rng.randrange(20), rng.randrange(18)
        u = rng.random()
        c1 = rng.randrange(70)
        d1 = rng.randrange(90)
        r = rng.randrange(60)
        c2 = rng.randrange(70)
        d2 = rng.randrange(90)
        title = f"Will crew{c1} from district{d1} finish race{i} across lake{r} ahead of team{c2} from district{d2}?"
        prob = rng.randint(5, 95) / 100.0
        vol = 10.0 ** rng.uniform(2.0, 6.0)
        grade = "great" if u < 0.20 else ("keep" if u < 0.55 else "dull")
        rows.append(
            {
                "judgment_uid": f"j{i:03d}",
                "atom_id": f"x{i:03d}",
                "title": title,
                "category": "synthetic",
                "top_prob": prob,
                "volume_24h": vol,
                "source_count": 1,
                "story_cluster_id": f"sc_{i:03d}",
                "split_component_id": f"sc_{i:03d}",
                "canonical_grade": grade,
                "y_playable": 1.0 if grade in ("great", "keep") else 0.0,
                "y_great": 1.0 if grade == "great" else 0.0,
                "y_keep_only": 1.0 if grade == "keep" else 0.0,
                "weight": 1.0,
            }
        )
    assigned = trainer.assign_connected_component_folds(rows, num_folds=5)
    for fold in range(5):
        train = [r for r in assigned if r["fold"] != fold]
        val = [r for r in assigned if r["fold"] == fold]
        b, wd, wl = trainer._fit_logistic(train, target_key="y_playable")
        serialized = trainer._serialize_model_weights(b, wd, wl)
        # Round-trip through JSON exactly as CLI writes & reads.
        reloaded = json.loads(json.dumps(serialized))
        for r in val:
            s_mem = score_standalone_taste(r["title"], r["category"], top_prob=r["top_prob"], volume_24h=r["volume_24h"], source_count=1, weights=serialized)
            s_json = score_standalone_taste(r["title"], r["category"], top_prob=r["top_prob"], volume_24h=r["volume_24h"], source_count=1, weights=reloaded)
            assert s_mem == s_json


def test_untrained_fold_and_undefined_auc_report_none_not_half(tmp_path: Path) -> None:
    """Checker 13:01:44Z / Cloud B 8033622889: 0 comparisons => None, genuine ties => 0.5."""
    # 1. Single story -> all 30 rows in one fold -> 0 fitted folds -> all OOF AUCs None.
    db_one = tmp_path / "one_story.sqlite"
    t_stamp = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    atoms_one = [
        (f"s{i}", f"Single story item {i}", "tech", None, 0.50 if i < 10 else (0.35 if i < 20 else 0.10), 5000.0)
        for i in range(30)
    ]
    judg_one = [
        (
            f"jo{i}", t_stamp, f"jo{i}", "u1", 1, 0, "ordinal_5", "single_atom",
            "great" if i < 10 else ("keep" if i < 20 else "dull"),
            json.dumps({"title": f"Single story item {i}"}), "ONE_STORY", json.dumps([f"s{i}"]), "label_triage",
        )
        for i in range(30)
    ]
    _make_synthetic_db(db_one, atoms_one, judg_one)
    out_one = tmp_path / "one_story.json"
    trainer.main(["--sqlite", str(db_one), "--grader-id", "u1", "--output", str(out_one)])
    v_one = json.loads(out_one.read_text(encoding="utf-8"))["validation"]
    assert v_one["oof_evaluated_rows"] == 0
    assert v_one["oof_playable_auc"] is None
    assert v_one["oof_great_auc"] is None
    assert v_one["oof_great_vs_keep_auc"] is None
    assert sum(1 for f in v_one["oof_folds"] if not f["fitted"]) == 1

    # 2. Undefined AUC helper returns None, genuine all-ties returns 0.5.
    auc_undef, n_pos, n_neg, n_cmp = trainer._auc_with_counts([1.0, 1.0], [0.7, 0.8])
    assert auc_undef is None and (n_pos, n_neg, n_cmp) == (2, 0, 0)
    auc_tie, t_pos, t_neg, t_cmp = trainer._auc_with_counts([1.0, 0.0], [0.5, 0.5])
    assert auc_tie == 0.5 and (t_pos, t_neg, t_cmp) == (1, 1, 1)


def test_whole_pair_provenance_sha_tamper_and_grader_attribution(tmp_path: Path) -> None:
    """Cloud B 8025459777 / 8030326960 / 8034192352 & Checker 07:56:54Z / 11:01:08Z / 13:31:18Z."""
    now_dt = datetime.now(UTC)
    frozen_iso = (now_dt - timedelta(days=3)).isoformat()
    shown_iso = (now_dt - timedelta(days=2)).isoformat()
    ans_iso = (now_dt - timedelta(days=1)).isoformat()
    g1_hash = trainer._anonymized_grader_hash("u1")
    g2_hash = trainer._anonymized_grader_hash("u2")
    empty_hash = trainer._anonymized_grader_hash("")

    # Build 10 singles for u1.
    db = tmp_path / "wp.sqlite"
    t_stamp = (now_dt - timedelta(days=4)).isoformat()
    atoms = [(f"w{i}", f"Target {i}", "tech", None, 0.5, 5000.0) for i in range(10)]
    judgs = [
        (f"jw{i}", t_stamp, f"jw{i}", "u1", 1, 0, "ordinal_5", "single_atom", "keep" if i % 2 == 0 else "dull", json.dumps({"title": f"Target {i}"}), f"wsc{i}", json.dumps([f"w{i}"]), "label_triage")
        for i in range(10)
    ]
    _make_synthetic_db(db, atoms, judgs)

    def _make_batch_and_manifest(drafts_list: list[dict], *, omit_last_manifest: bool = False) -> tuple[Path, dict]:
        zp = tmp_path / f"batch_{len(drafts_list)}_{int(omit_last_manifest)}.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr("blind/batch.json", json.dumps({"batch_id": "b-sec", "drafts": drafts_list}))
        items_m = {
            d["draft_id"]: {"item_key": d["draft_id"], "frozen_scores": {"display_sha256": trainer._sha256_json(d["card"])}}
            for d in (drafts_list[:-1] if omit_last_manifest else drafts_list)
        }
        return zp, {
            "batch_id": "b-sec",
            "snapshot_id": "snap-sec",
            "is_historical_backfill": False,
            "frozen_at": frozen_iso,
            "provenance_verified": True,
            "items": items_m,
        }

    drafts_orig = [
        {
            "draft_id": f"d{i:02d}",
            "card": {
                "prompt_text": "Which is more likely?",
                "category": "tech",
                "preview_rows": [{"label": f"LeftOption{i:02d}"}, {"label": f"RightOption{i:02d}"}],
            },
        }
        for i in range(10)
    ]
    z_orig, m_orig = _make_batch_and_manifest(drafts_orig)

    # 1. Tampered local blind files rejected by display_sha256 and prompt check.
    def _write_zip(name: str, drafts_mod: list[dict]) -> Path:
        zp = tmp_path / name
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr("blind/batch.json", json.dumps({"batch_id": "b-sec", "drafts": drafts_mod}))
        return zp

    valid_rows = [
        {"set": "b-sec", "draft_id": f"d{i:02d}", "item_key": f"d{i:02d}", "grader_hash": g1_hash, "answer": "keep" if i % 2 == 0 else "dull", "first_shown_at": shown_iso, "first_answered_at": ans_iso, "provenance_verified": True}
        for i in range(10)
    ]
    exp_valid = tmp_path / "exp_valid.json"
    exp_valid.write_text(json.dumps({"batch_id": "b-sec", "rows": valid_rows, "sealed_manifests": {"b-sec": m_orig}}))

    # Swap two right options -> 8/10 verified rows, batch_verified=False.
    d_swap = json.loads(json.dumps(drafts_orig))
    d_swap[0]["card"]["preview_rows"][1]["label"], d_swap[1]["card"]["preview_rows"][1]["label"] = (
        d_swap[1]["card"]["preview_rows"][1]["label"], d_swap[0]["card"]["preview_rows"][1]["label"]
    )
    rep_swap = trainer.evaluate_wave11_whole_pairs(_write_zip("swap.zip", d_swap), exp_valid, target_grader_hash=g1_hash, target_batch_id="b-sec", expected_singles_grader="u1")
    assert rep_swap["batch_verified"] is False and len(rep_swap["verified_pairs"]) == 8 and len(rep_swap["retrospective_pairs"]) == 2

    # Rotate right options / invert prompt -> 0 verified rows.
    d_rot = json.loads(json.dumps(drafts_orig))
    rights = [d["card"]["preview_rows"][1]["label"] for d in d_rot]
    for i, d in enumerate(d_rot):
        d["card"]["preview_rows"][1]["label"] = rights[(i + 1) % len(rights)]
    rep_rot = trainer.evaluate_wave11_whole_pairs(_write_zip("rot.zip", d_rot), exp_valid, target_grader_hash=g1_hash, target_batch_id="b-sec", expected_singles_grader="u1")
    assert len(rep_rot["verified_pairs"]) == 0 and rep_rot["batch_verified"] is False

    d_inv = json.loads(json.dumps(drafts_orig))
    for d in d_inv:
        d["card"]["prompt_text"] = "Which is less likely?"
    rep_inv = trainer.evaluate_wave11_whole_pairs(_write_zip("inv.zip", d_inv), exp_valid, target_grader_hash=g1_hash, target_batch_id="b-sec", expected_singles_grader="u1")
    assert len(rep_inv["verified_pairs"]) == 0 and rep_inv["batch_verified"] is False

    # 2. Missing manifest entry -> batch_verified=False even if rows say provenance_verified=True.
    _z_miss, m_miss = _make_batch_and_manifest(drafts_orig, omit_last_manifest=True)
    exp_miss = tmp_path / "exp_miss.json"
    exp_miss.write_text(json.dumps({"batch_id": "b-sec", "rows": valid_rows, "sealed_manifests": {"b-sec": m_miss}}))
    rep_miss = trainer.evaluate_wave11_whole_pairs(z_orig, exp_miss, target_grader_hash=g1_hash, target_batch_id="b-sec", expected_singles_grader="u1")
    assert rep_miss["batch_verified"] is False and len(rep_miss["verified_pairs"]) == 0

    # 3. Missing first_shown_at on 4 rows -> only 6 verified rows; batch_verified=False.
    mixed_rows = json.loads(json.dumps(valid_rows))
    for i in range(4):
        mixed_rows[i]["first_shown_at"] = None
        mixed_rows[i]["provenance_verified"] = False
    exp_mixed = tmp_path / "exp_mixed.json"
    exp_mixed.write_text(json.dumps({"batch_id": "b-sec", "rows": mixed_rows, "sealed_manifests": {"b-sec": {**m_orig, "provenance_verified": False}}}))
    rep_mixed = trainer.evaluate_wave11_whole_pairs(z_orig, exp_mixed, target_grader_hash=g1_hash, target_batch_id="b-sec", expected_singles_grader="u1")
    assert rep_mixed["batch_verified"] is False
    assert len(rep_mixed["verified_pairs"]) == 6
    assert len(rep_mixed["retrospective_pairs"]) == 4

    # 4. Other grader / empty hash / absent grader -> 0 pairs attributed to u1.
    other_rows = [{**r, "grader_hash": g2_hash} for r in valid_rows]
    exp_other = tmp_path / "exp_other.json"
    exp_other.write_text(json.dumps({"batch_id": "b-sec", "rows": other_rows, "sealed_manifests": {"b-sec": m_orig}}))
    assert trainer.evaluate_wave11_whole_pairs(z_orig, exp_other, target_batch_id="b-sec", expected_singles_grader="u1")["verified_pairs"] == []
    assert trainer.evaluate_wave11_whole_pairs(z_orig, exp_other, target_grader_hash=g2_hash, target_batch_id="b-sec", expected_singles_grader="u1")["verified_pairs"] == []
    empty_rows = [{**r, "grader_hash": empty_hash} for r in valid_rows]
    exp_empty = tmp_path / "exp_empty.json"
    exp_empty.write_text(json.dumps({"batch_id": "b-sec", "rows": empty_rows, "sealed_manifests": {"b-sec": m_orig}}))
    assert trainer.evaluate_wave11_whole_pairs(z_orig, exp_empty, target_grader_hash=empty_hash, target_batch_id="b-sec", expected_singles_grader="u1")["verified_pairs"] == []
    # Half u1 / half u2 with explicit g1_hash keeps ONLY u1's 5 rows.
    half_rows = [({**r, "grader_hash": g1_hash if i < 5 else g2_hash}) for i, r in enumerate(valid_rows)]
    exp_half = tmp_path / "exp_half.json"
    exp_half.write_text(json.dumps({"batch_id": "b-sec", "rows": half_rows, "sealed_manifests": {"b-sec": m_orig}}))
    rep_half = trainer.evaluate_wave11_whole_pairs(z_orig, exp_half, target_grader_hash=g1_hash, target_batch_id="b-sec", expected_singles_grader="u1")
    assert len(rep_half["verified_pairs"]) == 5


def test_default_off_switch_gates_all_three_call_sites(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LIVE_TASTE_SCORING_ENABLED defaults off and neutralizes all three surfaces."""
    monkeypatch.delenv(LIVE_TASTE_SCORING_ENABLED_ENV, raising=False)
    assert is_live_taste_scoring_enabled() is False

    marquee = {"kind": "side", "topic": "Stars", "prompt": "Oscars Best Picture Winner", "ours": False}
    obscure = {"kind": "side", "topic": "Sports", "prompt": "Auston Matthews 50+ goals this NHL season", "ours": False}
    assert _daily_taste_bucket(marquee) == 0
    assert _daily_taste_bucket(obscure) == 0

    chosen = [
        ("fp0", obscure),
        ("fp1", {"kind": "versus", "topic": "Money", "prompt": "Which is more likely?", "ours": False}),
        ("fp2", marquee),
        ("fp3", {"kind": "versus", "topic": "Stars", "prompt": "Which is more likely?", "ours": False}),
        ("fp4", {"kind": "side", "topic": "Money", "prompt": "OpenAI IPO", "ours": False}),
    ]
    assert [fp for fp, _ in _promote_best_easy_opener(chosen)] == [fp for fp, _ in chosen]

    b1_off = compute_non_fresh_salience_boost("Oscars Best Picture Winner", "entertainment", top_prob=0.50, volume_24h=50000)
    b2_off = compute_non_fresh_salience_boost("BAFTA Film Awards: Best Make Up & Hair", "entertainment", top_prob=0.50, volume_24h=50000)

    # Mirrored mention pair stays on pre-PR shared-entity bridge/headline/story_key when switch is off.
    mirror_cands = [
        {"market_id": 901, "group_id": "g901", "title": "Will Apple mention Google during its keynote?", "category": "tech", "probability": 0.40, "volume_24h": 50000, "entities": ["Apple", "Google"], "status": "open"},
        {"market_id": 902, "group_id": "g902", "title": "Will Google mention Apple during its keynote?", "category": "tech", "probability": 0.58, "volume_24h": 50000, "entities": ["Google", "Apple"], "status": "open"},
    ]
    mirror_verified = {("901", "902"): True}
    off_bundles = discover_relational_pair_bundles(mirror_cands, verified_pairs=mirror_verified, max_bundles=4)
    assert off_bundles, "expected mirror_cands to pair via legacy shared-entity branch when switch is off"
    assert not str(off_bundles[0]["story_key"]).startswith("story:reciprocal_")
    assert off_bundles[0]["headline"] != "Apple & Google: who mentions whom?"

    # When explicitly enabled, buckets, opener promotion, salience, reciprocal bridge, and tie-breaks activate.
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    assert is_live_taste_scoring_enabled() is True
    on_bundles = discover_relational_pair_bundles(mirror_cands, verified_pairs=mirror_verified, max_bundles=4)
    assert on_bundles and str(on_bundles[0]["story_key"]).startswith("story:reciprocal_")
    assert on_bundles[0]["headline"] == "Apple & Google: who mentions whom?"
    assert (_daily_taste_bucket(marquee), _daily_taste_bucket(obscure)) == (0, 2)
    assert _promote_best_easy_opener(chosen)[0][0] == "fp2"
    b1_on = compute_non_fresh_salience_boost("Oscars Best Picture Winner", "entertainment", top_prob=0.50, volume_24h=50000)
    b2_on = compute_non_fresh_salience_boost("BAFTA Film Awards: Best Make Up & Hair", "entertainment", top_prob=0.50, volume_24h=50000)
    assert b1_on > b2_on
    # Taste modulation strongly downranks obscure sub-craft awards only when enabled.
    assert b2_on < b2_off * 0.65
    assert (b1_on / b2_on) > (b1_off / b2_off) * 2.0

    # Verify synthesize_daily_schedule_day produces a valid 15-card day when enabled.
    sched = load_daily_schedule()
    last_day = max(datetime.fromisoformat(k).date() for k in sched["days"])
    entry = synthesize_daily_schedule_day(last_day + timedelta(days=1), sched)
    assert entry is not None and len(entry["step_cards"]["easy"]) == 5


def test_promote_best_easy_opener_preserves_full_ours_non_adjacency_and_side_balance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Across all 32 ours bitmasks, valid inputs stay non-adjacent and keep side answers."""
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    base_cards = [
        ("fp0", {"kind": "side", "topic": "Sports", "prompt": "Auston Matthews 50+ goals this NHL season", "answer": 28}),
        ("fp1", {"kind": "versus", "topic": "Stars", "prompt": "Which is more likely?"}),
        ("fp2", {"kind": "side", "topic": "Money", "prompt": "OpenAI completes an IPO this year", "answer": 74}),
        ("fp3", {"kind": "versus", "topic": "Money", "prompt": "Which is more likely?"}),
        ("fp4", {"kind": "side", "topic": "Stars", "prompt": "Oscars Best Picture Winner", "answer": 32}),
    ]
    for mask in range(32):
        chosen = [
            (fp, {**card, "ours": bool((mask >> idx) & 1)})
            for idx, (fp, card) in enumerate(base_cards)
        ]
        in_adjacent = any(
            bool(a[1].get("ours")) and bool(b[1].get("ours"))
            for a, b in zip(chosen, chosen[1:])
        )
        out = _promote_best_easy_opener(chosen)
        out_adjacent = any(
            bool(a[1].get("ours")) and bool(b[1].get("ours"))
            for a, b in zip(out, out[1:])
        )
        if not in_adjacent:
            assert not out_adjacent, f"Adjacent ours created for mask={mask:05b}"
        assert sorted(c["answer"] for _, c in out if c["kind"] == "side") == [28, 32, 74]


def test_pair_taste_error_logs_warning_and_per_candidate_latency_is_sub_millisecond(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """pair_taste errors log a warning (never silent) and standalone scoring stays fast."""
    import logging
    import time
    from app.utils import exceptional_discover_cards as edc

    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    real_fn = edc.score_pair_taste

    def _boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(edc, "score_pair_taste", _boom)
    candidates = [
        {"market_id": 101, "group_id": "g-apple", "title": "Will Apple mention Google on its earnings call?", "category": "tech", "probability": 0.40, "volume_24h": 50000, "status": "open"},
        {"market_id": 102, "group_id": "g-google", "title": "Will Google mention Apple on its earnings call?", "category": "tech", "probability": 0.58, "volume_24h": 50000, "status": "open"},
    ]
    with caplog.at_level(logging.WARNING):
        bundles = discover_relational_pair_bundles(candidates, verified_pairs={("101", "102"): True}, max_bundles=5)
    assert len(bundles) == 1
    assert any("score_pair_taste failed" in rec.message for rec in caplog.records)

    monkeypatch.setattr(edc, "score_pair_taste", real_fn)
    start = time.perf_counter()
    for _ in range(500):
        score_standalone_taste("Oscars Best Picture Winner", "entertainment", top_prob=0.45, volume_24h=50000, include_lexical=False)
    avg_ms = ((time.perf_counter() - start) * 1000.0) / 500.0
    assert avg_ms < 0.5, f"Average per-candidate taste latency too high: {avg_ms:.3f} ms"


def test_upgraded_hash4096_char_ngram_artifact_and_latency() -> None:
    """Shipped weights use hash4096 word+char features and clear strict OOF AUC bar."""
    import time
    from app.utils.live_taste_model import hashed_lexical_features

    v1 = hashed_lexical_features("Oscars Best Picture Winner", buckets=4096, use_char_ngrams=True)
    v2 = hashed_lexical_features("Oscars Best Picture Winner", buckets=4096, use_char_ngrams=True)
    assert v1 == v2
    assert abs(sum(x * x for x in v1.values()) - 1.0) < 1e-9

    artifact = load_weights()
    assert artifact.get("hash_buckets") == 4096
    assert artifact.get("use_char_ngrams") is True
    assert artifact["validation"]["oof_playable_auc"] >= 0.78
    assert artifact["validation"]["oof_great_auc"] >= 0.70

    # Ensure full lexical scoring stays fast (< 1.0 ms/candidate).
    start = time.perf_counter()
    for _ in range(250):
        score_standalone_taste("Oscars Best Picture Winner", "entertainment", top_prob=0.45, volume_24h=50000)
    avg_ms = ((time.perf_counter() - start) * 1000.0) / 250.0
    assert avg_ms < 1.0, f"Full lexical taste scoring too slow: {avg_ms:.3f} ms"


def test_full_schema_trainer_carries_sole_grader_id_and_fails_closed_on_mismatch(tmp_path: Path) -> None:
    """Checker regression on #16651: full SCHEMA_SQL path must bind sole singles grader to pairs."""
    db_full = tmp_path / "full_schema.sqlite"
    _build_checker_schema_db(db_full, reverse=False)

    now_dt = datetime.now(UTC)
    frozen_iso = (now_dt - timedelta(days=3)).isoformat()
    shown_iso = (now_dt - timedelta(days=2)).isoformat()
    ans_iso = (now_dt - timedelta(days=1)).isoformat()
    match_hash = trainer._anonymized_grader_hash("synth_grader")
    other_hash = trainer._anonymized_grader_hash("other_grader")

    drafts = [
        {
            "draft_id": f"df{i:02d}",
            "card": {
                "prompt_text": "Which is more likely?",
                "category": "tech",
                "preview_rows": [{"label": f"Alpha{i:02d}"}, {"label": f"Beta{i:02d}"}],
            },
        }
        for i in range(10)
    ]
    zpath = tmp_path / "full_pairs.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("blind/batch.json", json.dumps({"batch_id": "b-full", "drafts": drafts}))

    manifest = {
        "batch_id": "b-full",
        "snapshot_id": "snap-full",
        "is_historical_backfill": False,
        "frozen_at": frozen_iso,
        "provenance_verified": True,
        "items": {
            d["draft_id"]: {
                "item_key": d["draft_id"],
                "frozen_scores": {"display_sha256": trainer._sha256_json(d["card"])},
            }
            for d in drafts
        },
    }

    def _write_export(name: str, g_hash: str) -> Path:
        rows = [
            {
                "set": "b-full",
                "draft_id": f"df{i:02d}",
                "item_key": f"df{i:02d}",
                "grader_hash": g_hash,
                "answer": "keep" if i % 2 == 0 else "dull",
                "first_shown_at": shown_iso,
                "first_answered_at": ans_iso,
                "provenance_verified": True,
            }
            for i in range(10)
        ]
        p = tmp_path / name
        p.write_text(json.dumps({"batch_id": "b-full", "rows": rows, "sealed_manifests": {"b-full": manifest}}))
        return p

    exp_match = _write_export("match.json", match_hash)
    exp_other = _write_export("other.json", other_hash)

    # 1. Direct evaluator fails closed when expected_singles_grader is missing.
    rep_missing_expected = trainer.evaluate_wave11_whole_pairs(
        zpath,
        exp_other,
        target_grader_hash=other_hash,
        target_batch_id="b-full",
        expected_singles_grader=None,
        require_singles_grader_match=True,
    )
    assert rep_missing_expected["batch_verified"] is False
    assert rep_missing_expected["verified_pairs"] == []

    # 2. Full-schema main(): omit --grader-id + pass other grader's --grader-hash -> 0 verified pairs.
    out_mismatch = tmp_path / "out_mismatch.json"
    trainer.main([
        "--sqlite", str(db_full),
        "--w11-zip", str(zpath),
        "--w11-export", str(exp_other),
        "--grader-hash", other_hash,
        "--batch-id", "b-full",
        "--output", str(out_mismatch),
    ])
    v_mis = json.loads(out_mismatch.read_text(encoding="utf-8"))["validation"]
    assert v_mis["wave11_batch_verified"] is False
    assert v_mis["wave11_verified_row_pairs"] == 0
    assert v_mis["wave11_whole_pair_auc"] is None

    # 3. Full-schema main(): omit both selectors + matching export -> 10 verified pairs.
    out_match = tmp_path / "out_match.json"
    trainer.main([
        "--sqlite", str(db_full),
        "--w11-zip", str(zpath),
        "--w11-export", str(exp_match),
        "--batch-id", "b-full",
        "--output", str(out_match),
    ])
    v_ok = json.loads(out_match.read_text(encoding="utf-8"))["validation"]
    assert v_ok["wave11_batch_verified"] is True
    assert v_ok["wave11_verified_row_pairs"] == 10
    assert v_ok["wave11_whole_pair_auc"] is not None

    # 4. Full-schema main(): explicit singles --grader-id + other export -> 0 verified pairs.
    out_explicit_mis = tmp_path / "out_explicit_mis.json"
    trainer.main([
        "--sqlite", str(db_full),
        "--grader-id", "synth_grader",
        "--w11-zip", str(zpath),
        "--w11-export", str(exp_other),
        "--grader-hash", other_hash,
        "--batch-id", "b-full",
        "--output", str(out_explicit_mis),
    ])
    v_exp_mis = json.loads(out_explicit_mis.read_text(encoding="utf-8"))["validation"]
    assert v_exp_mis["wave11_batch_verified"] is False
    assert v_exp_mis["wave11_verified_row_pairs"] == 0
