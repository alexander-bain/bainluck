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
from app.utils.guess_daily import _pick_step_primaries, _promote_best_easy_opener
from app.utils.live_taste_model import (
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

    zpath = tmp_path / "pairs.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr(
            "blind/batch.json",
            json.dumps({
                "batch_id": "b-eval",
                "drafts": [
                    {"draft_id": "d_pos", "card": {"category": "tech", "preview_rows": [{"label": "alpha_magic_word one"}, {"label": "alpha_magic_word two"}]}},
                    {"draft_id": "d_neg", "card": {"category": "tech", "preview_rows": [{"label": "omega_dull_word one"}, {"label": "omega_dull_word two"}]}},
                ],
            }),
        )
    epath = tmp_path / "pairs.json"
    epath.write_text(json.dumps({
        "batch_id": "b-eval",
        "rows": [
            {"set": "b-eval", "draft_id": "d_pos", "item_key": "d_pos", "grader_hash": "g1", "answer": "keep"},
            {"set": "b-eval", "draft_id": "d_neg", "item_key": "d_neg", "grader_hash": "g1", "answer": "dull"},
        ],
    }))

    out_pos = tmp_path / "weights_pos.json"
    out_neg = tmp_path / "weights_neg.json"
    trainer.main(["--sqlite", str(db_pos), "--grader-id", "u1", "--w11-zip", str(zpath), "--w11-export", str(epath), "--grader-hash", "g1", "--batch-id", "b-eval", "--output", str(out_pos)])
    trainer.main(["--sqlite", str(db_neg), "--grader-id", "u1", "--w11-zip", str(zpath), "--w11-export", str(epath), "--grader-hash", "g1", "--batch-id", "b-eval", "--output", str(out_neg)])

    w_pos = json.loads(out_pos.read_text(encoding="utf-8"))
    w_neg = json.loads(out_neg.read_text(encoding="utf-8"))
    assert w_pos["validation"]["wave11_whole_pair_auc"] == 1.0
    assert w_neg["validation"]["wave11_whole_pair_auc"] == 0.0


def test_reciprocal_pairs_with_shared_event_phrase_survive_all_24_orders() -> None:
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


def test_promote_best_easy_opener_respects_ours_non_adjacency() -> None:
    chosen = [
        ("fp0", {"kind": "side", "topic": "Sports", "prompt": "Auston Matthews 50+ goals this NHL season", "ours": False}),
        ("fp1", {"kind": "versus", "topic": "Stars", "prompt": "Which is more likely?", "ours": True}),
        ("fp2", {"kind": "side", "topic": "Stars", "prompt": "Oscars Best Picture Winner", "ours": True}),
        ("fp3", {"kind": "versus", "topic": "Money", "prompt": "Which is more likely?", "ours": False}),
        ("fp4", {"kind": "side", "topic": "Money", "prompt": "OpenAI completes an IPO this year", "ours": False}),
    ]
    reordered = _promote_best_easy_opener(chosen)
    assert reordered[0][0] == "fp4"
    assert not (reordered[0][1]["ours"] and reordered[1][1]["ours"])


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


def test_discover_salience_boost_and_reciprocal_pair_bundle() -> None:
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


def test_daily_opener_prefers_broad_marquee_card_over_nhl_player_prop() -> None:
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


def test_namesake_false_reciprocals_72_aliases_36_and_city_displacement_108() -> None:
    """Cloud B 8023948958 (72/72, 36/36) & Checker 06:55:29Z (108/108): identity never uses familiarity."""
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
