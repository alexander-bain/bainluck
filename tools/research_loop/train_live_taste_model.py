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
import math
import re
import sqlite3
import sys
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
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
    score_standalone_taste,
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


def _anonymized_grader_hash(grader: str | None) -> str:
    raw = str(grader or "").strip().lower()
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"grader:{digest}"


_EMPTY_GRADER_HASH = _anonymized_grader_hash("")


def _sha256_json(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _parse_utc_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return (
            value.astimezone(timezone.utc)
            if value.tzinfo is not None
            else value.replace(tzinfo=timezone.utc)
        )
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return (
        parsed.astimezone(timezone.utc)
        if parsed.tzinfo is not None
        else parsed.replace(tzinfo=timezone.utc)
    )


def _is_provenance_verified(
    *,
    is_historical_backfill: Any,
    frozen_at: Any,
    first_shown_at: Any,
    first_answered_at: Any,
) -> bool:
    if type(is_historical_backfill) is not bool or is_historical_backfill is not False:
        return False
    f_dt = _parse_utc_dt(frozen_at)
    s_dt = _parse_utc_dt(first_shown_at)
    a_dt = _parse_utc_dt(first_answered_at)
    if f_dt is None or s_dt is None or a_dt is None:
        return False
    return f_dt < s_dt <= a_dt


def _extract_verified_shown_title(shown_text_json: str | None) -> str | None:
    """Return exact wording shown to the grader, or None if missing/malformed."""
    if not shown_text_json or not isinstance(shown_text_json, str):
        return None
    try:
        st = json.loads(shown_text_json)
    except (ValueError, TypeError):
        return None
    if not isinstance(st, dict) or set(st.keys()) - {"title", "note"}:
        return None
    raw = st.get("title")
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
    try:
        relations = {
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        }
        if not {"unified_judgments", "market_atoms"} <= relations:
            raise ValueError(
                "Incomplete SQLite schema: unified_judgments and market_atoms are required."
            )
        available_cols = {
            c[1] for c in con.execute("PRAGMA table_info(unified_judgments)").fetchall()
        }
        atom_cols = {
            c[1] for c in con.execute("PRAGMA table_info(market_atoms)").fetchall()
        }
        snap_cols = (
            {c[1] for c in con.execute("PRAGMA table_info(catalog_snapshots)").fetchall()}
            if "catalog_snapshots" in relations
            else set()
        )
        required_snap_cols = {"snapshot_id", "exported_at"}
        required_judgment_cols = {
            "as_of_snapshot_id",
            "retrospective_cv_only",
            "is_repeat_swap",
            "slate_id",
            "population_regime",
            "source_file",
            "raw_grade",
            "ordinal_target",
            "shown_text_json",
            "graded_at",
            "item_key",
            "atom_ids_json",
            "right_atom_ids_json",
        }
        required_atom_cols = {
            "snapshot_id",
            "atom_kind",
            "book_valid",
            "taste_valid",
            "event_linked",
            "cv_fold",
            "source",
            "external_id",
            "raw_title",
            "resolution_date",
            "p_market",
            "volume_24h",
            "twin_equivalence_id",
            "entailment_group_id",
            "story_cluster_id",
            "is_sealed_eval",
        }
        warehouse_markers_j = {
            "as_of_snapshot_id",
            "retrospective_cv_only",
            "is_repeat_swap",
            "slate_id",
            "population_regime",
            "source_file",
            "raw_grade",
            "ordinal_target",
        }
        warehouse_markers_a = {
            "snapshot_id",
            "atom_kind",
            "book_valid",
            "taste_valid",
            "source",
            "external_id",
            "twin_equivalence_id",
            "entailment_group_id",
            "cv_fold",
        }
        is_warehouse = (
            "catalog_snapshots" in relations
            or "atom_semantics" in relations
            or bool(available_cols & warehouse_markers_j)
            or bool(atom_cols & warehouse_markers_a)
        )
        full_schema = (
            "catalog_snapshots" in relations
            and required_snap_cols <= snap_cols
            and required_judgment_cols <= available_cols
            and required_atom_cols <= atom_cols
        )
        if is_warehouse and not full_schema:
            missing_parts: list[str] = []
            if "catalog_snapshots" not in relations:
                missing_parts.append("relation:catalog_snapshots")
            elif not (required_snap_cols <= snap_cols):
                missing_parts.append(
                    f"catalog_snapshots:{sorted(required_snap_cols - snap_cols)}"
                )
            if not (required_judgment_cols <= available_cols):
                missing_parts.append(
                    f"unified_judgments:{sorted(required_judgment_cols - available_cols)}"
                )
            if not (required_atom_cols <= atom_cols):
                missing_parts.append(
                    f"market_atoms:{sorted(required_atom_cols - atom_cols)}"
                )
            raise ValueError(
                "Incomplete warehouse schema; refusing unverified fallback reader: "
                + ", ".join(missing_parts)
            )
    except Exception:
        con.close()
        raise
    if full_schema:
        try:
            from . import single_engine  # noqa: PLC0415
        except ImportError:  # pragma: no cover - direct script execution fallback
            from tools.research_loop import single_engine  # noqa: PLC0415

        ds = single_engine.load_training_dataset(
            con, include_sealed=False, grader_id=grader_id
        )
        uids = [
            str(item.judgment_uid or "")
            for item in ds["items"]
            if str(item.judgment_uid or "")
        ]
        uid_to_grader: dict[str, str] = {}
        if uids and "grader_id" in available_cols and "judgment_uid" in available_cols:
            for start in range(0, len(uids), 500):
                chunk = uids[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                for row_uid, row_gid in con.execute(
                    f"SELECT judgment_uid, grader_id FROM unified_judgments WHERE judgment_uid IN ({placeholders})",
                    chunk,
                ).fetchall():
                    if row_uid is not None and row_gid is not None:
                        uid_to_grader[str(row_uid)] = str(row_gid).strip()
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
            item_uid = str(item.judgment_uid or "")
            resolved_gid = (grader_id or uid_to_grader.get(item_uid, "")).strip()
            admitted_rows.append(
                {
                    "judgment_uid": item_uid,
                    "graded_at": "",
                    "item_key": str(item.item_key or ""),
                    "title": title,
                    "text_source": "shown_text_json",
                    "grader_id": resolved_gid,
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
        distinct_full_graders = {r["grader_id"] for r in admitted_rows if r["grader_id"]}
        if len(distinct_full_graders) > 1:
            raise ValueError(
                "Multiple founder IDs. Pass --grader-id to select one exact identity."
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
        row_item_key = str(r["item_key"] or "").strip()
        if row_item_key.startswith("bundle:"):
            continue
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


def evaluate_wave11_whole_pairs(
    w11_zip: Path,
    w11_export: Path,
    *,
    target_grader_hash: str | None = None,
    target_batch_id: str | None = None,
    expected_singles_grader: str | None = None,
    require_singles_grader_match: bool = True,
) -> dict[str, Any]:
    """Evaluate whole pairs with strict grader binding, provenance, and card-hash checks.

    Returns separate verified vs. retrospective summaries so unverified, missing-display,
    or tampered cards can never contribute to a verified whole-pair metric.
    """
    empty_report: dict[str, Any] = {
        "batch_verified": False,
        "grader_attributed": False,
        "verified_pairs": [],
        "retrospective_pairs": [],
    }
    if not w11_zip.exists() or not w11_export.exists():
        return empty_report
    exp = json.loads(w11_export.read_text(encoding="utf-8"))
    with zipfile.ZipFile(w11_zip) as zf:
        batch = json.loads(zf.read("blind/batch.json").decode("utf-8"))

    batch_id = str(batch.get("batch_id") or "").strip()
    expected_batch = str(target_batch_id).strip() if target_batch_id else batch_id
    if not expected_batch or (batch_id and batch_id != expected_batch):
        return empty_report

    export_batch = str(exp.get("batch_id") or "").strip()
    if export_batch and export_batch != expected_batch:
        return empty_report

    allowed_graders: set[str] | None = None
    if expected_singles_grader:
        sg = str(expected_singles_grader).strip()
        if sg:
            allowed_graders = {sg, _anonymized_grader_hash(sg)}

    if target_grader_hash is not None:
        tgh = str(target_grader_hash).strip()
        if not tgh or tgh == _EMPTY_GRADER_HASH:
            return empty_report
        if require_singles_grader_match and (not allowed_graders or tgh not in allowed_graders):
            return empty_report
        effective_filter: set[str] = {tgh}
    elif require_singles_grader_match:
        if not allowed_graders:
            return empty_report
        effective_filter = allowed_graders
    else:
        effective_filter = set()

    batch_cards_by_id: dict[str, dict[str, Any]] = {}
    batch_labels_by_id: dict[str, tuple[str, str]] = {}
    batch_cat_by_id: dict[str, str] = {}
    for d in batch.get("drafts") or []:
        if not isinstance(d, dict):
            continue
        did = str(d.get("draft_id") or "").strip()
        card = d.get("card")
        if not did or not isinstance(card, dict):
            continue
        preview_rows = card.get("preview_rows") or []
        if len(preview_rows) != 2:
            continue
        left_lbl = str(preview_rows[0].get("label") or "").strip()
        right_lbl = str(preview_rows[1].get("label") or "").strip()
        if not left_lbl or not right_lbl:
            continue
        batch_cards_by_id[did] = card
        batch_labels_by_id[did] = (left_lbl, right_lbl)
        batch_cat_by_id[did] = (
            str(card.get("category") or "").replace("Daily ·", "").strip().lower()
        )

    sealed_manifests = exp.get("sealed_manifests")
    manifest: dict[str, Any] | None = None
    if isinstance(sealed_manifests, dict):
        cand = sealed_manifests.get(expected_batch)
        if isinstance(cand, dict):
            manifest = cand
    manifest_items: dict[str, Any] = {}
    manifest_ok = False
    if manifest is not None:
        raw_items = manifest.get("items")
        if isinstance(raw_items, dict):
            manifest_items = raw_items
        frozen_dt = _parse_utc_dt(manifest.get("frozen_at"))
        all_drafts_covered = (
            bool(batch_cards_by_id)
            and set(batch_cards_by_id.keys()) == set(manifest_items.keys())
        )
        manifest_ok = (
            manifest.get("is_historical_backfill") is False
            and frozen_dt is not None
            and all_drafts_covered
        )

    candidates_by_draft: dict[str, list[tuple[str, str, bool]]] = defaultdict(list)
    seen_graders_all_rows: set[str] = set()
    for r in exp.get("rows") or []:
        if not isinstance(r, dict):
            continue
        row_set = str(r.get("set") or "").strip()
        if expected_batch and row_set and row_set != expected_batch:
            continue
        did = str(r.get("draft_id") or "").strip()
        item_key = str(r.get("item_key") or "").strip()
        if not did or not item_key or item_key != did:
            continue
        if did not in batch_labels_by_id:
            continue
        export_labels = _extract_export_labels(r)
        if export_labels is not None and export_labels != batch_labels_by_id[did]:
            continue
        grader = str(r.get("grader_hash") or r.get("grader_id") or "").strip()
        if not grader or grader == _EMPTY_GRADER_HASH:
            continue
        seen_graders_all_rows.add(grader)
        if effective_filter and grader not in effective_filter:
            continue
        ans = str(r.get("answer") or "").lower().strip()
        if ans not in VALID_GRADES:
            continue

        row_verified = False
        if manifest is not None and manifest_ok:
            m_entry = manifest_items.get(did)
            if isinstance(m_entry, dict):
                f_scores = m_entry.get("frozen_scores") or {}
                expected_sha = f_scores.get("display_sha256")
                card_dict = batch_cards_by_id[did]
                actual_sha = _sha256_json(card_dict)
                prompt_text = str(card_dict.get("prompt_text") or "")
                prompt_ok = "less likely" not in prompt_text.casefold()
                sha_ok = (
                    isinstance(expected_sha, str)
                    and len(expected_sha) == 64
                    and actual_sha == expected_sha
                )
                row_item_key_ok = m_entry.get("item_key") in (None, "", did)
                timing_ok = (
                    r.get("provenance_verified") is True
                    and _is_provenance_verified(
                        is_historical_backfill=manifest.get("is_historical_backfill"),
                        frozen_at=manifest.get("frozen_at"),
                        first_shown_at=r.get("first_shown_at"),
                        first_answered_at=r.get("first_answered_at") or r.get("answered_at"),
                    )
                )
                row_verified = sha_ok and prompt_ok and row_item_key_ok and timing_ok
        candidates_by_draft[did].append((grader, ans, row_verified))

    # Reject unattributed multi-grader pools when no explicit grader filter is given.
    if target_grader_hash is None and len(seen_graders_all_rows) > 1:
        return empty_report
    all_selected_graders = {
        g for entries in candidates_by_draft.values() for g, _, _ in entries
    }
    if target_grader_hash is None and len(all_selected_graders) > 1:
        return empty_report

    verified_pairs: list[dict[str, Any]] = []
    retrospective_pairs: list[dict[str, Any]] = []
    for did in sorted(candidates_by_draft.keys()):
        entries = candidates_by_draft[did]
        answers = {a for _, a, _ in entries}
        if len(answers) != 1:
            continue
        left_lbl, right_lbl = batch_labels_by_id[did]
        cat = batch_cat_by_id[did]
        ans = next(iter(answers))
        all_row_verified = all(v for _, _, v in entries)
        pair_rec = {
            "draft_id": did,
            "answer": ans,
            "y_playable": 1.0 if ans in PLAYABLE_GRADES else 0.0,
            "y_great": 1.0 if ans in GREAT_GRADES else 0.0,
            "y_keep_only": 1.0 if ans in KEEP_GRADES else 0.0,
            "left": {"title": left_lbl, "category": cat},
            "right": {"title": right_lbl, "category": cat},
            "provenance_verified": all_row_verified,
        }
        if all_row_verified:
            verified_pairs.append(pair_rec)
        else:
            retrospective_pairs.append(pair_rec)

    arena_rows = exp.get("arena_rows") or []
    arena_ok = all(
        not isinstance(ar, dict) or ar.get("provenance_verified") is True
        for ar in arena_rows
    )
    batch_verified = (
        manifest is not None
        and manifest_ok
        and manifest.get("provenance_verified") is True
        and bool(verified_pairs)
        and not retrospective_pairs
        and arena_ok
    )
    grader_attributed = bool(verified_pairs or retrospective_pairs)
    return {
        "batch_verified": batch_verified,
        "grader_attributed": grader_attributed,
        "verified_pairs": verified_pairs,
        "retrospective_pairs": retrospective_pairs,
    }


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
    report = evaluate_wave11_whole_pairs(
        w11_zip,
        w11_export,
        target_grader_hash=target_grader_hash,
        target_batch_id=target_batch_id,
        expected_singles_grader=None,
        require_singles_grader_match=False,
    )
    combined = [*report["verified_pairs"], *report["retrospective_pairs"]]
    combined.sort(key=lambda p: p["draft_id"])
    return combined


DEFAULT_TRAIN_HASH_BUCKETS = 4096
DEFAULT_LEXICAL_CLAMP = 8.0
DEFAULT_LEXICAL_SCALE = 1.0


def _fit_logistic(
    rows: list[dict[str, Any]],
    *,
    target_key: str = "y_playable",
    l2_dense: float = 8.0,
    l2_lex: float = 0.5,
    epochs: int = 150,
    lr: float = 2.5,
    hash_buckets: int = DEFAULT_TRAIN_HASH_BUCKETS,
    use_char_ngrams: bool = True,
) -> tuple[float, dict[str, float], dict[int, float]]:
    prior_means = {
        "familiarity": 1.80,
        "headline_award": 0.85,
        "sub_craft_drag": -2.15,
        "earnings_mention_drag": -1.10,
        "jargon_drag": -1.75,
        "player_stat_drag": -2.25,
        "niche_league_drag": -1.40,
        "suspense": 0.25,
        "liquidity": 0.30,
        "multi_source": 0.45,
    }
    prepared = [
        (
            extract_standalone_features(
                r["title"],
                r["category"],
                top_prob=r["top_prob"],
                volume_24h=r["volume_24h"],
                source_count=r["source_count"],
            ),
            hashed_lexical_features(
                r["title"],
                buckets=hash_buckets,
                use_char_ngrams=use_char_ngrams,
            ),
            float(r[target_key]),
            float(r["weight"]),
        )
        for r in rows
    ]
    n = max(1, len(prepared))
    mean_y = sum(y * wt for _, _, y, wt in prepared) / max(
        1e-9, sum(wt for _, _, _, wt in prepared)
    )
    clamped_y = max(1e-3, min(1.0 - 1e-3, mean_y))
    intercept = math.log(clamped_y / (1.0 - clamped_y)) - 0.65
    w_dense = dict(prior_means)
    w_lex: dict[int, float] = {}

    for epoch in range(epochs):
        step_l = lr / (n ** 0.5) / (1.0 + 0.015 * epoch)
        step_d = 0.02 / (1.0 + 0.02 * epoch)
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

        intercept -= step_d * g_b
        for k in FEATURE_NAMES:
            reg = l2_dense * (w_dense[k] - prior_means[k])
            w_dense[k] -= step_d * (g_d[k] + reg)
        for b, grad in g_l.items():
            cur = w_lex.get(b, 0.0)
            nxt = cur - step_l * (grad + l2_lex * cur)
            if abs(nxt) > 1e-4:
                w_lex[b] = nxt
            elif b in w_lex:
                del w_lex[b]

    w_dense["familiarity"] = max(1.4, min(3.2, w_dense["familiarity"]))
    w_dense["sub_craft_drag"] = min(-2.0, w_dense["sub_craft_drag"])
    w_dense["jargon_drag"] = min(-1.5, w_dense["jargon_drag"])
    w_dense["player_stat_drag"] = min(-2.0, w_dense["player_stat_drag"])
    w_dense["niche_league_drag"] = min(-1.4, w_dense["niche_league_drag"])
    w_dense["earnings_mention_drag"] = min(-0.8, w_dense["earnings_mention_drag"])
    w_dense["lexical_scale"] = DEFAULT_LEXICAL_SCALE

    return intercept, w_dense, w_lex


def _predict_raw(
    row: dict[str, Any],
    intercept: float,
    w_dense: dict[str, float],
    w_lex: dict[int, float],
    *,
    hash_buckets: int = DEFAULT_TRAIN_HASH_BUCKETS,
    use_char_ngrams: bool = True,
    lexical_clamp: float = DEFAULT_LEXICAL_CLAMP,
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
        w_lex.get(b, 0.0) * v
        for b, v in hashed_lexical_features(
            row["title"],
            buckets=hash_buckets,
            use_char_ngrams=use_char_ngrams,
        ).items()
    )
    z += float(w_dense.get("lexical_scale", DEFAULT_LEXICAL_SCALE)) * max(
        -lexical_clamp, min(lexical_clamp, lex_dot)
    )
    return _sigmoid(z)


def _serialize_model_weights(
    intercept: float,
    w_dense: dict[str, float],
    w_lex: dict[int, float],
    *,
    hash_buckets: int = DEFAULT_TRAIN_HASH_BUCKETS,
    use_char_ngrams: bool = True,
    lexical_clamp: float = DEFAULT_LEXICAL_CLAMP,
) -> dict[str, Any]:
    """Serialize rounded weights identically for OOF validation and final JSON export."""
    lex = {
        str(k): round(v, 4)
        for k, v in sorted(w_lex.items())
        if round(v, 4) != 0.0
    }
    return {
        "version": "live_taste_weights_v1",
        "hash_buckets": hash_buckets,
        "use_char_ngrams": use_char_ngrams,
        "lexical_clamp": lexical_clamp,
        "intercept": round(intercept, 4),
        "feature_weights": {k: round(v, 4) for k, v in w_dense.items()},
        "lexical_weights": lex,
    }


def _auc_with_counts(
    labels: list[float], scores: list[float]
) -> tuple[float | None, int, int, int]:
    """Return ``(auc_or_none, n_pos, n_neg, comparisons)``; never fills 0.5 on empty side."""
    pos = [s for y, s in zip(labels, scores) if y >= 0.5]
    neg = [s for y, s in zip(labels, scores) if y < 0.5]
    n_pos, n_neg = len(pos), len(neg)
    if not n_pos or not n_neg:
        return None, n_pos, n_neg, 0
    wins = 0.0
    for sp in pos:
        for sn in neg:
            if sp > sn:
                wins += 1.0
            elif sp == sn:
                wins += 0.5
    comparisons = n_pos * n_neg
    return wins / comparisons, n_pos, n_neg, comparisons


def _auc(labels: list[float], scores: list[float]) -> float | None:
    auc, _, _, _ = _auc_with_counts(labels, scores)
    return auc


def _fmt_auc(value: float | None) -> str:
    return "unavailable" if value is None else f"{value:.4f}"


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
    if not examples:
        raise ValueError(
            "No eligible single-market training rows admitted; refusing to write weights."
        )
    print(f"Loaded {len(examples)} deduplicated founder single_atom rows (verified shown_text_json)")
    n_great = sum(1 for r in examples if r["y_great"] >= 0.5)
    n_keep = sum(1 for r in examples if r["y_keep_only"] >= 0.5)
    print(f"  Great: {n_great} | Keep: {n_keep} | Rest: {len(examples) - n_great - n_keep}")

    oof_playable_y: list[float] = []
    oof_great_y: list[float] = []
    oof_scores: list[float] = []
    gvk_y: list[float] = []
    gvk_scores: list[float] = []
    fold_diagnostics: list[dict[str, Any]] = []

    for fold in range(5):
        train = [r for r in examples if r["fold"] != fold]
        val = [r for r in examples if r["fold"] == fold]
        fitted = len(train) > 0
        fold_diagnostics.append(
            {
                "fold": fold,
                "train_rows": len(train),
                "train_playable_pos": sum(1 for r in train if r["y_playable"] >= 0.5),
                "train_playable_neg": sum(1 for r in train if r["y_playable"] < 0.5),
                "test_rows": len(val),
                "fitted": fitted,
            }
        )
        if not fitted or not val:
            continue
        b, wd, wl = _fit_logistic(train, target_key="y_playable")
        fold_weights = _serialize_model_weights(b, wd, wl)
        for r in val:
            s = score_standalone_taste(
                r["title"],
                r["category"],
                top_prob=r["top_prob"],
                volume_24h=r["volume_24h"],
                source_count=r["source_count"],
                weights=fold_weights,
            )
            oof_playable_y.append(r["y_playable"])
            oof_great_y.append(r["y_great"])
            oof_scores.append(s)
            if r["y_playable"] >= 0.5:
                gvk_y.append(r["y_great"])
                gvk_scores.append(s)

    oof_playable_auc, p_pos, p_neg, p_cmp = _auc_with_counts(oof_playable_y, oof_scores)
    oof_great_auc, g_pos, g_neg, g_cmp = _auc_with_counts(oof_great_y, oof_scores)
    oof_gvk_auc, gvk_pos, gvk_neg, gvk_cmp = _auc_with_counts(gvk_y, gvk_scores)
    print(
        f"5-fold connected-component OOF: "
        f"playable_AUC={_fmt_auc(oof_playable_auc)} ({p_pos}+/{p_neg}-, cmp={p_cmp}) | "
        f"great_AUC={_fmt_auc(oof_great_auc)} ({g_pos}+/{g_neg}-, cmp={g_cmp}) | "
        f"great_vs_keep_AUC={_fmt_auc(oof_gvk_auc)} ({gvk_pos}+/{gvk_neg}-, cmp={gvk_cmp})"
    )

    intercept, w_dense, w_lex = _fit_logistic(examples, target_key="y_playable")
    serialized = _serialize_model_weights(intercept, w_dense, w_lex)
    artifact: dict[str, Any] = {
        **serialized,
        "grader_scope": "founder_only",
        "text_source": "shown_text_json_only",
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
            "oof_folds": fold_diagnostics,
            "oof_evaluated_rows": len(oof_scores),
            "oof_playable_pos": p_pos,
            "oof_playable_neg": p_neg,
            "oof_playable_comparisons": p_cmp,
            "oof_playable_auc": round(oof_playable_auc, 4) if oof_playable_auc is not None else None,
            "oof_great_pos": g_pos,
            "oof_great_neg": g_neg,
            "oof_great_comparisons": g_cmp,
            "oof_great_auc": round(oof_great_auc, 4) if oof_great_auc is not None else None,
            "oof_great_vs_keep_pos": gvk_pos,
            "oof_great_vs_keep_neg": gvk_neg,
            "oof_great_vs_keep_comparisons": gvk_cmp,
            "oof_great_vs_keep_auc": round(oof_gvk_auc, 4) if oof_gvk_auc is not None else None,
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(artifact, indent=2) + "\n", encoding="utf-8")

    if args.w11_zip and args.w11_export:
        # Score directly against the exact artifact read back from args.output
        # (never reloading the default WEIGHTS_PATH cache).
        written_weights = json.loads(args.output.read_text(encoding="utf-8"))
        singles_grader = args.grader_id or next(
            (r["grader_id"] for r in examples if r.get("grader_id")), None
        )
        pair_report = evaluate_wave11_whole_pairs(
            args.w11_zip,
            args.w11_export,
            target_grader_hash=args.grader_hash,
            target_batch_id=args.batch_id,
            expected_singles_grader=singles_grader,
            require_singles_grader_match=True,
        )
        v_pairs = pair_report["verified_pairs"]
        r_pairs = pair_report["retrospective_pairs"]
        batch_verified = bool(pair_report["batch_verified"])

        def _score_pair_group(group: list[dict[str, Any]]) -> dict[str, Any]:
            if not group:
                return {
                    "count": 0,
                    "playable_pos": 0,
                    "playable_neg": 0,
                    "playable_comparisons": 0,
                    "playable_auc": None,
                    "great_rows": 0,
                    "keep_rows": 0,
                    "great_vs_keep_comparisons": 0,
                    "great_vs_keep_auc": None,
                }
            p_y = [p["y_playable"] for p in group]
            p_s = [
                score_pair_taste(p["left"], p["right"], weights=written_weights)["score"]
                for p in group
            ]
            p_auc, pp_pos, pp_neg, pp_cmp = _auc_with_counts(p_y, p_s)
            gvk_sub = [(p["y_great"], s) for p, s in zip(group, p_s) if p["y_playable"] >= 0.5]
            g_auc, gg_pos, gg_neg, gg_cmp = _auc_with_counts(
                [y for y, _ in gvk_sub], [s for _, s in gvk_sub]
            )
            return {
                "count": len(group),
                "playable_pos": pp_pos,
                "playable_neg": pp_neg,
                "playable_comparisons": pp_cmp,
                "playable_auc": round(p_auc, 4) if p_auc is not None else None,
                "great_rows": gg_pos,
                "keep_rows": gg_neg,
                "great_vs_keep_comparisons": gg_cmp,
                "great_vs_keep_auc": round(g_auc, 4) if g_auc is not None else None,
            }

        v_stats = _score_pair_group(v_pairs)
        r_stats = _score_pair_group(r_pairs)
        val_meta = written_weights["validation"]
        val_meta["wave11_batch_verified"] = batch_verified
        val_meta["wave11_verified_row_pairs"] = v_stats["count"]
        val_meta["wave11_verified_playable_pos"] = v_stats["playable_pos"]
        val_meta["wave11_verified_playable_neg"] = v_stats["playable_neg"]
        val_meta["wave11_verified_playable_comparisons"] = v_stats["playable_comparisons"]
        val_meta["wave11_verified_row_playable_auc"] = v_stats["playable_auc"]
        val_meta["wave11_verified_great_rows"] = v_stats["great_rows"]
        val_meta["wave11_verified_keep_rows"] = v_stats["keep_rows"]
        val_meta["wave11_verified_great_vs_keep_comparisons"] = v_stats["great_vs_keep_comparisons"]
        val_meta["wave11_verified_great_vs_keep_auc"] = v_stats["great_vs_keep_auc"]

        # Only populate batch-level wave11_whole_pair_auc when the ENTIRE batch is verified.
        val_meta["wave11_whole_pairs"] = v_stats["count"] if batch_verified else 0
        val_meta["wave11_whole_pair_auc"] = v_stats["playable_auc"] if batch_verified else None

        # Keep retrospective / unverified saved responses strictly separate.
        val_meta["wave11_retrospective_pairs"] = r_stats["count"]
        val_meta["wave11_retrospective_playable_pos"] = r_stats["playable_pos"]
        val_meta["wave11_retrospective_playable_neg"] = r_stats["playable_neg"]
        val_meta["wave11_retrospective_playable_comparisons"] = r_stats["playable_comparisons"]
        val_meta["wave11_retrospective_playable_auc"] = r_stats["playable_auc"]
        val_meta["wave11_retrospective_great_rows"] = r_stats["great_rows"]
        val_meta["wave11_retrospective_keep_rows"] = r_stats["keep_rows"]
        val_meta["wave11_retrospective_great_vs_keep_auc"] = r_stats["great_vs_keep_auc"]

        args.output.write_text(
            json.dumps(written_weights, indent=2) + "\n", encoding="utf-8"
        )
        print(
            f"Whole-pair check: batch_verified={batch_verified} | "
            f"verified_rows={v_stats['count']} (AUC={_fmt_auc(v_stats['playable_auc'])}) | "
            f"retrospective_rows={r_stats['count']} (AUC={_fmt_auc(r_stats['playable_auc'])})"
        )
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
