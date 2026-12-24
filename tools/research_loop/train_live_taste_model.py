"""Offline reproducible trainer for ``backend/data/ranking/live_taste_weights_v1.json``.

Strict evaluation & training hygiene:
- Requires explicit CLI paths (no machine-specific defaults).
- Uses ``tools.research_loop.single_engine.load_training_dataset`` directly on
  canonical ``SCHEMA_SQL`` warehouses so single-grader enforcement, snapshot
  timing (``exported_at <= graded_at < resolution_date``), exact displayed
  wording verification **before** repeat/conflict resolution, connected-story
  quarantine, and split components match the existing ranking reader identically.
- Evaluates whole pairs strictly against the exact JSON artifact written to
  ``--output`` (never reloading the default cached path).
- Enforces batch-wide single-grader integrity on whole pairs: requires non-empty
  ``item_key == draft_id``, verifies displayed labels when present, rejects
  ambiguous multi-grader pools or conflicting answers, and stays invariant under
  row reordering.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.utils.live_taste_model import (  # noqa: E402
    HASH_BUCKETS,
    WEIGHTS_PATH,
    _sigmoid,
    extract_standalone_features,
    hashed_lexical_features,
    score_pair_taste,
)

try:
    from .split_guard import story_components  # noqa: E402
except ImportError:  # pragma: no cover - direct script execution fallback
    from tools.research_loop.split_guard import story_components  # noqa: E402

FEATURE_NAMES = (
    "familiarity",
    "headline_award",
    "sub_craft_drag",
    "earnings_mention_drag",
    "jargon_drag",
    "player_stat_drag",
    "niche_league_drag",
    "suspense",
    "liquidity",
    "multi_source",
)

PLAYABLE_GRADES = frozenset({"great", "keep", "interesting", "shareable"})
GREAT_GRADES = frozenset({"great", "shareable"})
KEEP_GRADES = frozenset({"keep", "interesting"})
VALID_GRADES = PLAYABLE_GRADES | frozenset({"dull", "fix", "drop", "neither"})


def _extract_verified_shown_title(shown_text_json: str | None) -> str | None:
    """Return exact wording shown to the grader, or None if missing/malformed."""
    if not shown_text_json or not isinstance(shown_text_json, str):
        return None
    try:
        st = json.loads(shown_text_json)
    except (ValueError, TypeError):
        return None
    if not isinstance(st, dict):
        return None
    for key in ("title", "headline", "prompt_text", "label"):
        raw = st.get(key)
        if isinstance(raw, str):
            val = raw.strip()
            if val:
                return val
    return None


def _extract_export_labels(row: dict[str, Any]) -> tuple[str, str] | None:
    """Extract optional displayed pair labels from an export row for verification."""
    raw_labels = row.get("shown_labels") or row.get("labels")
    if isinstance(raw_labels, list) and len(raw_labels) == 2:
        l0, l1 = str(raw_labels[0] or "").strip(), str(raw_labels[1] or "").strip()
        return (l0, l1)
    shown_raw = row.get("shown_text_json")
    if isinstance(shown_raw, str) and shown_raw.strip():
        try:
            st = json.loads(shown_raw)
        except (ValueError, TypeError):
            return ("", "")
        if isinstance(st, dict):
            pr = st.get("preview_rows")
            if isinstance(pr, list) and len(pr) == 2:
                return (
                    str((pr[0] or {}).get("label") or "").strip(),
                    str((pr[1] or {}).get("label") or "").strip(),
                )
            lbls = st.get("labels")
            if isinstance(lbls, list) and len(lbls) == 2:
                return (str(lbls[0] or "").strip(), str(lbls[1] or "").strip())
    return None


def _norm_key(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def assign_connected_component_folds(
    rows: list[dict[str, Any]], *, num_folds: int = 5
) -> list[dict[str, Any]]:
    """Assign CV folds using Union-Find over story cluster, atom_id, and title."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for idx, r in enumerate(rows):
        row_node = f"row:{idx}"
        find(row_node)
        split_cid = str(r.get("split_component_id") or "").strip()
        if split_cid:
            union(row_node, f"split_root:{split_cid}")
        cluster = str(r.get("story_cluster_id") or "").strip()
        if cluster:
            union(row_node, f"cluster:{cluster}")
        atom_id = str(r.get("atom_id") or "").strip()
        if atom_id:
            union(row_node, f"atom:{atom_id}")
        nt = _norm_key(str(r.get("title") or ""))
        if nt:
            union(row_node, f"title:{nt}")

    out: list[dict[str, Any]] = []
    for idx, r in enumerate(rows):
        root = find(f"row:{idx}")
        h = int.from_bytes(
            hashlib.blake2b(root.encode("utf-8"), digest_size=4).digest(), "little"
        )
        out.append({**r, "fold": h % num_folds, "component_root": root})
    return out


def load_founder_single_examples(
    sqlite_path: Path,
    *,
    grader_id: str | None = None,
) -> list[dict[str, Any]]:
    """Load deduplicated single-market rows for one exact founder grader identity.

    On canonical ``SCHEMA_SQL`` warehouses this delegates admission, snapshot
    timing, exact displayed-wording verification (before repeat/conflict
    resolution), and ``story_components`` quarantine directly to
    ``single_engine.load_training_dataset``.
    """
    if not sqlite_path.exists():
        return []
    con = sqlite3.connect(sqlite_path)
    con.row_factory = sqlite3.Row
    tables = {
        r[0]
        for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    available_cols = {
        c[1] for c in con.execute("PRAGMA table_info(unified_judgments)").fetchall()
    }
    atom_cols = {
        c[1] for c in con.execute("PRAGMA table_info(market_atoms)").fetchall()
    }
    full_schema = (
        "catalog_snapshots" in tables
        and {
            "as_of_snapshot_id",
            "retrospective_cv_only",
            "is_repeat_swap",
            "slate_id",
            "population_regime",
            "source_file",
            "raw_grade",
        }
        <= available_cols
        and {
            "snapshot_id",
            "atom_kind",
            "book_valid",
            "taste_valid",
            "event_linked",
            "cv_fold",
            "source",
            "external_id",
            "raw_title",
        }
        <= atom_cols
    )
    if full_schema:
        try:
            from . import single_engine  # noqa: PLC0415
        except ImportError:  # pragma: no cover - direct script execution fallback
            from tools.research_loop import single_engine  # noqa: PLC0415

        ds = single_engine.load_training_dataset(
            con, include_sealed=False, grader_id=grader_id
        )
        con.close()
        admitted_rows: list[dict[str, Any]] = []
        for item in ds["items"]:
            grade = str(item.canonical_grade or "").lower().strip()
            if grade not in VALID_GRADES:
                continue
            title = str(item.raw_title or "").strip()
            if not title:
                continue
            cat = str(item.category or item.llm_sport_category or "").strip()
            sc_id = str(item.story_cluster_id or "")
            admitted_rows.append(
                {
                    "judgment_uid": str(item.judgment_uid or ""),
                    "graded_at": "",
                    "item_key": str(item.item_key or ""),
                    "title": title,
                    "text_source": "shown_text_json",
                    "grader_id": grader_id or "",
                    "category": cat,
                    "top_prob": item.p_market,
                    "volume_24h": item.volume_24h,
                    "source_count": 1,
                    "story_cluster_id": sc_id,
                    "split_component_id": str(item.split_component_id or sc_id),
                    "atom_id": str(item.atom_id or ""),
                    "canonical_grade": grade,
                    "y_playable": 1.0 if grade in PLAYABLE_GRADES else 0.0,
                    "y_great": 1.0 if grade in GREAT_GRADES else 0.0,
                    "y_keep_only": 1.0 if grade in KEEP_GRADES else 0.0,
                    "weight": float(item.sample_weight or 1.0),
                    "origin": f"sqlite:{item.surface}:single_atom",
                }
            )
        admitted_rows.sort(key=lambda r: (r["atom_id"], r["judgment_uid"]))
        return assign_connected_component_folds(admitted_rows, num_folds=5)

    uid_expr = "j.judgment_uid" if "judgment_uid" in available_cols else "''"
    graded_at_expr = "j.graded_at" if "graded_at" in available_cols else "''"
    item_key_expr = "j.item_key" if "item_key" in available_cols else "''"
    enforce_story_components = {"story_cluster_id", "is_sealed_eval"} <= atom_cols
    blocked_stories: frozenset[str] = frozenset()
    story_roots: dict[str, str] = {}
    if enforce_story_components:
        blocked_stories, story_roots = story_components(con)
        atom_select_extra = (
            "a.atom_id AS joined_atom_id, "
            "a.raw_title AS atom_raw_title, "
            "a.story_cluster_id AS atom_story_cluster_id, "
            "a.is_sealed_eval AS atom_is_sealed_eval,"
        )
    else:
        atom_select_extra = (
            "a.atom_id AS joined_atom_id, "
            "a.raw_title AS atom_raw_title, "
            "NULL AS atom_story_cluster_id, "
            "0 AS atom_is_sealed_eval,"
        )
    query = f"""
        SELECT
            {uid_expr} AS judgment_uid,
            {graded_at_expr} AS graded_at,
            {item_key_expr} AS item_key,
            j.grader_id,
            j.is_founder,
            j.surface,
            j.target_kind,
            j.canonical_grade,
            j.shown_text_json,
            j.story_cluster_id,
            json_extract(j.atom_ids_json, '$[0]') AS atom_id,
            {atom_select_extra}
            a.category,
            a.llm_sport_category,
            a.p_market,
            a.volume_24h
        FROM unified_judgments j
        LEFT JOIN market_atoms a ON a.atom_id = json_extract(j.atom_ids_json, '$[0]')
        WHERE j.is_founder = 1
          AND j.is_sealed_eval = 0
          AND j.judgment_type = 'ordinal_5'
          AND j.target_kind = 'single_atom'
    """
    raw_valid: list[dict[str, Any]] = []
    for r in con.execute(query):
        row_grader = str(r["grader_id"] or "").strip()
        if not row_grader:
            continue
        if grader_id is not None and row_grader != grader_id:
            continue
        atom_id = str(r["atom_id"] or "").strip()
        if not atom_id or not r["joined_atom_id"]:
            continue
        split_component_id = ""
        if enforce_story_components:
            atom_sc = str(r["atom_story_cluster_id"] or "").strip()
            if (
                r["atom_is_sealed_eval"] != 0
                or not atom_sc
                or atom_sc in blocked_stories
            ):
                continue
            split_component_id = str(story_roots.get(atom_sc, atom_sc))
        grade = str(r["canonical_grade"] or "").lower().strip()
        if grade not in VALID_GRADES:
            continue
        title = _extract_verified_shown_title(r["shown_text_json"])
        if not title:
            continue
        atom_raw_title = str(r["atom_raw_title"] or "").strip()
        if atom_raw_title and title != atom_raw_title:
            continue
        cat = str(r["category"] or r["llm_sport_category"] or "").strip()
        raw_valid.append(
            {
                "judgment_uid": str(r["judgment_uid"] or ""),
                "graded_at": str(r["graded_at"] or ""),
                "item_key": str(r["item_key"] or ""),
                "title": title,
                "text_source": "shown_text_json",
                "grader_id": row_grader,
                "category": cat,
                "top_prob": r["p_market"],
                "volume_24h": r["volume_24h"],
                "source_count": 1,
                "story_cluster_id": str(r["story_cluster_id"] or ""),
                "split_component_id": split_component_id,
                "atom_id": atom_id,
                "canonical_grade": grade,
                "y_playable": 1.0 if grade in PLAYABLE_GRADES else 0.0,
                "y_great": 1.0 if grade in GREAT_GRADES else 0.0,
                "y_keep_only": 1.0 if grade in KEEP_GRADES else 0.0,
                "weight": 1.0,
                "origin": f"sqlite:{r['surface']}:single_atom",
            }
        )
    con.close()

    distinct_graders = {r["grader_id"] for r in raw_valid}
    if len(distinct_graders) > 1:
        raise ValueError(
            "Multiple founder IDs. Pass --grader-id to select one exact identity."
        )

    # Deduplicate repeat saves per atom_id; drop any target with conflicting grades.
    by_atom: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in raw_valid:
        by_atom[r["atom_id"]].append(r)

    deduped: list[dict[str, Any]] = []
    for atom_id in sorted(by_atom.keys()):
        group = by_atom[atom_id]
        grades = {g["canonical_grade"] for g in group}
        if len(grades) != 1:
            # Conflicting repeat saves for the same target are excluded completely.
            continue
        group.sort(key=lambda g: (g["graded_at"], g["judgment_uid"], g["title"]))
        deduped.append(group[0])

    return assign_connected_component_folds(deduped, num_folds=5)


def load_wave11_whole_pairs(
    w11_zip: Path,
    w11_export: Path,
    *,
    target_grader_hash: str | None = None,
    target_batch_id: str | None = None,
) -> list[dict[str, Any]]:
    """Load whole pairs deterministically, strictly enforcing ONE grader batch-wide.

    Reversing input row order in ``w11_export`` can never change the output.
    """
    if not w11_zip.exists() or not w11_export.exists():
        return []
    exp = json.loads(w11_export.read_text(encoding="utf-8"))
    with zipfile.ZipFile(w11_zip) as zf:
        batch = json.loads(zf.read("blind/batch.json").decode("utf-8"))

    batch_id = str(batch.get("batch_id") or "").strip()
    expected_batch = str(target_batch_id).strip() if target_batch_id else batch_id
    if expected_batch and batch_id and batch_id != expected_batch:
        return []

    export_batch = str(exp.get("batch_id") or "").strip()
    if export_batch and expected_batch and export_batch != expected_batch:
        return []

    batch_labels_by_id: dict[str, tuple[str, str]] = {}
    batch_cat_by_id: dict[str, str] = {}
    for d in batch.get("drafts") or []:
        if not isinstance(d, dict):
            continue
        did = str(d.get("draft_id") or "").strip()
        card = d.get("card") or {}
        preview_rows = card.get("preview_rows") or []
        if not did or len(preview_rows) != 2:
            continue
        left_lbl = str(preview_rows[0].get("label") or "").strip()
        right_lbl = str(preview_rows[1].get("label") or "").strip()
        if not left_lbl or not right_lbl:
            continue
        batch_labels_by_id[did] = (left_lbl, right_lbl)
        batch_cat_by_id[did] = (
            str(card.get("category") or "").replace("Daily ·", "").strip().lower()
        )

    candidates_by_draft: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for r in exp.get("rows") or []:
        if not isinstance(r, dict):
            continue
        row_set = str(r.get("set") or "").strip()
        if expected_batch and row_set and row_set != expected_batch:
            continue
        did = str(r.get("draft_id") or "").strip()
        item_key = str(r.get("item_key") or "").strip()
        # Require non-empty matching item_key == draft_id.
        if not did or not item_key or item_key != did:
            continue
        if did not in batch_labels_by_id:
            continue
        # Verify optional displayed labels match the sealed batch verbatim.
        export_labels = _extract_export_labels(r)
        if export_labels is not None and export_labels != batch_labels_by_id[did]:
            continue
        grader = str(r.get("grader_hash") or r.get("grader_id") or "").strip()
        if not grader:
            continue
        if target_grader_hash is not None and grader != target_grader_hash:
            continue
        ans = str(r.get("answer") or "").lower().strip()
        if ans not in VALID_GRADES:
            continue
        candidates_by_draft[did].append((grader, ans))

    # Batch-wide single-grader check: NEVER pool distinct drafts from two graders.
    all_graders = {
        g for entries in candidates_by_draft.values() for g, _ in entries
    }
    if target_grader_hash is None and len(all_graders) > 1:
        return []

    pairs: list[dict[str, Any]] = []
    for did in sorted(candidates_by_draft.keys()):
        entries = candidates_by_draft[did]
        answers = {a for _, a in entries}
        if len(answers) != 1:
            continue
        left_lbl, right_lbl = batch_labels_by_id[did]
        cat = batch_cat_by_id[did]
        ans = next(iter(answers))
        pairs.append(
            {
                "draft_id": did,
                "answer": ans,
                "y_playable": 1.0 if ans in PLAYABLE_GRADES else 0.0,
                "left": {"title": left_lbl, "category": cat},
                "right": {"title": right_lbl, "category": cat},
            }
        )
    return pairs


def _fit_logistic(
    rows: list[dict[str, Any]],
    *,
    target_key: str = "y_playable",
    l2_dense: float = 2.0,
    l2_lex: float = 18.0,
    epochs: int = 80,
    lr: float = 0.08,
) -> tuple[float, dict[str, float], dict[int, float]]:
    prior_means = {
        "familiarity": 2.00,
        "headline_award": 0.85,
        "sub_craft_drag": -1.85,
        "earnings_mention_drag": -1.10,
        "jargon_drag": -1.75,
        "player_stat_drag": -1.35,
        "niche_league_drag": -1.40,
        "suspense": 0.55,
        "liquidity": 0.45,
        "multi_source": 0.45,
    }
    intercept = -0.35
    w_dense = dict(prior_means)
    w_lex: dict[int, float] = {}

    prepared = [
        (
            extract_standalone_features(
                r["title"],
                r["category"],
                top_prob=r["top_prob"],
                volume_24h=r["volume_24h"],
                source_count=r["source_count"],
            ),
            hashed_lexical_features(r["title"]),
            float(r[target_key]),
            float(r["weight"]),
        )
        for r in rows
    ]
    n = max(1, len(prepared))

    for epoch in range(epochs):
        step = lr / (1.0 + 0.03 * epoch)
        g_b = 0.0
        g_d = {k: 0.0 for k in FEATURE_NAMES}
        g_l: dict[int, float] = {}
        for feats, lex, y, wt in prepared:
            z = intercept
            for k in FEATURE_NAMES:
                z += w_dense[k] * feats[k]
            for b, v in lex.items():
                z += w_lex.get(b, 0.0) * v
            err = (_sigmoid(z) - y) * wt
            g_b += err
            for k in FEATURE_NAMES:
                g_d[k] += err * feats[k]
            for b, v in lex.items():
                g_l[b] = g_l.get(b, 0.0) + err * v

        intercept -= step * (g_b / n)
        for k in FEATURE_NAMES:
            reg = l2_dense * (w_dense[k] - prior_means[k])
            w_dense[k] -= step * ((g_d[k] + reg) / n)
        for b, grad in g_l.items():
            cur = w_lex.get(b, 0.0)
            nxt = cur - step * ((grad + l2_lex * cur) / n)
            if abs(nxt) > 1e-4:
                w_lex[b] = nxt
            elif b in w_lex:
                del w_lex[b]

    w_dense["familiarity"] = max(1.4, min(3.2, w_dense["familiarity"]))
    w_dense["sub_craft_drag"] = min(-1.3, w_dense["sub_craft_drag"])
    w_dense["jargon_drag"] = min(-1.3, w_dense["jargon_drag"])
    w_dense["player_stat_drag"] = min(-1.0, w_dense["player_stat_drag"])
    w_dense["niche_league_drag"] = min(-1.0, w_dense["niche_league_drag"])
    w_dense["earnings_mention_drag"] = min(-0.6, w_dense["earnings_mention_drag"])
    w_dense["lexical_scale"] = 0.55

    return intercept, w_dense, w_lex


def _predict_raw(
    row: dict[str, Any],
    intercept: float,
    w_dense: dict[str, float],
    w_lex: dict[int, float],
) -> float:
    feats = extract_standalone_features(
        row["title"],
        row["category"],
        top_prob=row["top_prob"],
        volume_24h=row["volume_24h"],
        source_count=row["source_count"],
    )
    z = intercept
    for k in FEATURE_NAMES:
        z += w_dense[k] * feats[k]
    lex_dot = sum(
        w_lex.get(b, 0.0) * v for b, v in hashed_lexical_features(row["title"]).items()
    )
    z += float(w_dense.get("lexical_scale", 0.55)) * max(-2.5, min(2.5, lex_dot))
    return _sigmoid(z)


def _auc(labels: list[float], scores: list[float]) -> float:
    pos = [s for y, s in zip(labels, scores) if y >= 0.5]
    neg = [s for y, s in zip(labels, scores) if y < 0.5]
    if not pos or not neg:
        return 0.5
    wins = 0.0
    for sp in pos:
        for sn in neg:
            if sp > sn:
                wins += 1.0
            elif sp == sn:
                wins += 0.5
    return wins / (len(pos) * len(neg))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Train frozen live_taste_weights_v1.json from explicit local paths."
    )
    parser.add_argument("--sqlite", type=Path, required=True, help="Path to research_warehouse.sqlite")
    parser.add_argument("--grader-id", type=str, default=None, help="Exact founder grader_id to train on")
    parser.add_argument("--w11-zip", type=Path, default=None, help="Optional sealed pair ZIP for whole-pair evaluation")
    parser.add_argument("--w11-export", type=Path, default=None, help="Optional pair export JSON for whole-pair evaluation")
    parser.add_argument("--grader-hash", type=str, default=None, help="Optional explicit grader_hash filter for pair evaluation")
    parser.add_argument("--batch-id", type=str, default=None, help="Optional explicit batch_id verification for pair evaluation")
    parser.add_argument("--output", type=Path, default=WEIGHTS_PATH, help="Output weights JSON path")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    examples = load_founder_single_examples(args.sqlite, grader_id=args.grader_id)
    print(f"Loaded {len(examples)} deduplicated founder single_atom rows (verified shown_text_json)")
    n_great = sum(1 for r in examples if r["y_great"] >= 0.5)
    n_keep = sum(1 for r in examples if r["y_keep_only"] >= 0.5)
    print(f"  Great: {n_great} | Keep: {n_keep} | Rest: {len(examples) - n_great - n_keep}")

    oof_playable_y: list[float] = []
    oof_great_y: list[float] = []
    oof_scores: list[float] = []
    gvk_y: list[float] = []
    gvk_scores: list[float] = []

    for fold in range(5):
        train = [r for r in examples if r["fold"] != fold]
        val = [r for r in examples if r["fold"] == fold]
        b, wd, wl = _fit_logistic(train, target_key="y_playable")
        for r in val:
            s = _predict_raw(r, b, wd, wl)
            oof_playable_y.append(r["y_playable"])
            oof_great_y.append(r["y_great"])
            oof_scores.append(s)
            if r["y_playable"] >= 0.5:
                gvk_y.append(r["y_great"])
                gvk_scores.append(s)

    oof_playable_auc = _auc(oof_playable_y, oof_scores)
    oof_great_auc = _auc(oof_great_y, oof_scores)
    oof_gvk_auc = _auc(gvk_y, gvk_scores)
    print(
        f"5-fold connected-component OOF: "
        f"playable_AUC={oof_playable_auc:.4f} | great_AUC={oof_great_auc:.4f} | "
        f"great_vs_keep_AUC={oof_gvk_auc:.4f}"
    )

    intercept, w_dense, w_lex = _fit_logistic(examples, target_key="y_playable")
    top_lex = {
        str(k): round(v, 4)
        for k, v in sorted(w_lex.items(), key=lambda kv: abs(kv[1]), reverse=True)[:180]
    }
    artifact: dict[str, Any] = {
        "version": "live_taste_weights_v1",
        "hash_buckets": HASH_BUCKETS,
        "grader_scope": "founder_only",
        "text_source": "shown_text_json_only",
        "intercept": round(intercept, 4),
        "feature_weights": {k: round(v, 4) for k, v in w_dense.items()},
        "lexical_weights": top_lex,
        "pair_weights": {
            "min_taste_weight": 0.58,
            "max_taste_weight": 0.42,
            "reciprocal_cross_mention_lift": 0.22,
            "same_subject_foil_lift": 0.17,
            "shared_city_bridge_lift": 0.15,
            "competitive_gap_lift": 0.05,
            "extreme_gap_drag": -0.10,
            "duplicate_gap_drag": -0.16,
        },
        "validation": {
            "grader_scope": "founder_only",
            "cv_grouping": "story_components_cluster_atom_title",
            "train_rows_single_atom_non_sealed": len(examples),
            "great_rows": n_great,
            "keep_rows": n_keep,
            "shown_text_json_rows": len(examples),
            "oof_playable_auc": round(oof_playable_auc, 4),
            "oof_great_auc": round(oof_great_auc, 4),
            "oof_great_vs_keep_auc": round(oof_gvk_auc, 4),
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(artifact, indent=2) + "\n", encoding="utf-8")

    if args.w11_zip and args.w11_export:
        # Score directly against the exact artifact read back from args.output
        # (never reloading the default WEIGHTS_PATH cache).
        written_weights = json.loads(args.output.read_text(encoding="utf-8"))
        w11_pairs = load_wave11_whole_pairs(
            args.w11_zip,
            args.w11_export,
            target_grader_hash=args.grader_hash,
            target_batch_id=args.batch_id,
        )
        if w11_pairs:
            p_y = [p["y_playable"] for p in w11_pairs]
            p_s = [
                score_pair_taste(p["left"], p["right"], weights=written_weights)["score"]
                for p in w11_pairs
            ]
            w11_auc = _auc(p_y, p_s)
            written_weights["validation"]["wave11_whole_pairs"] = len(w11_pairs)
            written_weights["validation"]["wave11_whole_pair_auc"] = round(w11_auc, 4)
            args.output.write_text(
                json.dumps(written_weights, indent=2) + "\n", encoding="utf-8"
            )
            print(f"Whole-pair AUC (exact output file, order-invariant): {w11_auc:.4f} (n={len(w11_pairs)})")
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
