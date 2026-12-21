"""Export live Wave 1/N grades from ``/grade``, ingest into warehouse, and score models.

Joins live founder responses from ``GET /api/admin/ranking/label/answers-export``
against the frozen private keys and pre-committed ``prospective_predictions``,
writes clean ``unified_judgments`` rows (``retrospective_cv_only=0``), and emits
an aggregate prospective scoreboard (strictly inside ``data_dir`` outside git).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.research_loop.eval_harness import _brier_score, _ece_10bin, _roc_auc, hajek_ipw_estimate
from tools.research_loop.push_to_grade import (
    COMBOS_BATCH_ID,
    DEFAULT_API_BASE,
    SINGLES_BATCH_ID,
    load_env_file,
)
from tools.research_loop.schema import sha256_text


def _fisher_one_sided(a: int, b: int, c: int, d: int) -> float:
    """Exact one-sided Fisher test for H1: a/(a+b) > c/(c+d)."""
    n1 = a + b
    n2 = c + d
    k = a + c
    n = n1 + n2
    if n == 0 or n1 == 0 or n2 == 0 or k == 0 or k == n:
        return 1.0
    denom = math.comb(n, k)
    lo = max(a, k - n2)
    hi = min(n1, k)
    return min(1.0, sum(math.comb(n1, x) * math.comb(n2, k - x) for x in range(lo, hi + 1)) / denom)


def _export_batch(api_base: str, ro_tok: str, batch_id: str) -> list[dict[str, Any]]:
    r = httpx.get(
        f"{api_base.rstrip('/')}/api/admin/ranking/label/answers-export",
        params={"batch_id": batch_id},
        headers={"Authorization": f"Bearer {ro_tok}"},
        timeout=20.0,
    )
    r.raise_for_status()
    return list(r.json().get("rows") or [])


def ingest_wave1(
    data_dir: Path,
    *,
    api_base: str = DEFAULT_API_BASE,
    singles_batch_id: str = SINGLES_BATCH_ID,
    combos_batch_id: str = COMBOS_BATCH_ID,
) -> dict[str, Any]:
    data_dir = data_dir.resolve()
    load_env_file(data_dir / ".env.local")
    ro_tok = (os.environ.get("ADMIN_READONLY_TOKEN") or "").strip()
    if not ro_tok:
        raise RuntimeError("Missing ADMIN_READONLY_TOKEN in env or .env.local")

    warehouse_db = data_dir / "research_warehouse.sqlite"
    r1 = _export_batch(api_base, ro_tok, singles_batch_id)
    r2 = _export_batch(api_base, ro_tok, combos_batch_id)

    (data_dir / f"{singles_batch_id}.grades.json").write_text(
        json.dumps({"batch_id": singles_batch_id, "count": len(r1), "rows": r1}, indent=2),
        encoding="utf-8",
    )
    (data_dir / f"{combos_batch_id}.grades.json").write_text(
        json.dumps({"batch_id": combos_batch_id, "count": len(r2), "rows": r2}, indent=2),
        encoding="utf-8",
    )

    k1 = {
        f"rs1:{e['card_id']}": e
        for e in json.loads((data_dir / "batch_1_singles_private_key.json").read_text(encoding="utf-8"))["entries"]
    }
    k2 = {
        f"rc1:{e['card_id']}": e
        for e in json.loads((data_dir / "batch_2_combos_private_key.json").read_text(encoding="utf-8"))["entries"]
    }

    now_iso = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(str(warehouse_db))
    conn.row_factory = sqlite3.Row
    try:
        # Lookup atom split metadata
        atom_meta: dict[str, tuple[str, int | None, int]] = {}
        for row in conn.execute("SELECT atom_id, story_cluster_id, cv_fold, is_sealed_eval FROM market_atoms"):
            atom_meta[row[0]] = (row[1], row[2], int(row[3] or 0))

        # Load pre-committed prospective predictions
        preds_b1: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
        for row in conn.execute(
            "SELECT model_id, target_key, p_playable, p_great, utility_score, predicted_grade, rank_in_universe, acquisition_arm, sampling_propensity "
            "FROM prospective_predictions WHERE batch_id = 'batch_1_singles_50_v1'"
        ):
            preds_b1[row["model_id"]][row["target_key"]] = dict(row)

        # Insert Batch 1 singles into unified_judgments
        ord_map = {"great": 2, "keep": 1, "dull": 0}
        b1_rows_db: list[tuple[Any, ...]] = []
        arm_counts: dict[str, Counter[str]] = defaultdict(Counter)
        great_old_eligible = 0
        great_total = 0
        ipw_greats: list[float] = []
        ipw_props: list[float] = []
        y_great_b1: list[int] = []
        atom_keys_b1: list[str] = []

        for row in r1:
            did = str(row["draft_id"])
            ans = str(row["answer"]).strip().lower()
            e = k1[did]
            aid = str(e["atom_id"])
            cl_id, fold, sealed = atom_meta.get(aid, (f"cl_{sha256_text(aid)[:12]}", None, 0))
            prop = float(e.get("sampling_propensity") or 0.01)
            sw = min(25.0, 1.0 / max(prop, 0.04))
            uid = sha256_text(f"live:{singles_batch_id}:{did}")[:24]
            b1_rows_db.append(
                (
                    uid,
                    "founder",
                    1,
                    now_iso,
                    "snap_bf88b5d6dcd7",
                    "label_private_draft",
                    singles_batch_id,
                    "wave1_prospective_singles",
                    "ordinal_5",
                    "single_atom",
                    aid,
                    json.dumps([aid]),
                    None,
                    None,
                    json.dumps({"title": e.get("title")}),
                    "blind_single",
                    ans,
                    ans,
                    ord_map.get(ans),
                    1 if ans == "fix" else 0,
                    1 if ans == "drop" else 0,
                    None,
                    0,
                    prop,
                    sw,
                    cl_id,
                    fold,
                    sealed,
                    0,  # retrospective_cv_only = 0 (TRUE PROSPECTIVE!)
                    f"live:{singles_batch_id}",
                )
            )
            arm_counts[e["acquisition_arm"]][ans] += 1
            is_g = 1 if ans == "great" else 0
            y_great_b1.append(is_g)
            atom_keys_b1.append(aid)
            ipw_greats.append(float(is_g))
            ipw_props.append(prop)
            if is_g:
                great_total += 1
                great_old_eligible += int(e.get("old_1450_eligible") or 0)

        # Insert Batch 2 combos into unified_judgments
        b2_rows_db: list[tuple[Any, ...]] = []
        gen_counts: dict[str, Counter[str]] = defaultdict(Counter)
        w1_matrix: dict[str, Counter[str]] = defaultdict(Counter)
        combo_eval_rows: list[dict[str, Any]] = []

        for row in r2:
            did = str(row["draft_id"])
            ans = str(row["answer"]).strip().lower()
            e = k2[did]
            cid = str(e["combo_id"])
            atom_ids = list(e.get("atom_ids") or [])
            cl_id = atom_meta.get(atom_ids[0], (f"cl_{cid[:12]}", None, 0))[0] if atom_ids else f"cl_{cid[:12]}"
            prop = float(e.get("sampling_propensity") or 0.05)
            sw = min(25.0, 1.0 / max(prop, 0.04))
            uid = sha256_text(f"live:{combos_batch_id}:{did}")[:24]
            b2_rows_db.append(
                (
                    uid,
                    "founder",
                    1,
                    now_iso,
                    "snap_bf88b5d6dcd7",
                    "label_private_draft",
                    combos_batch_id,
                    "wave1_prospective_combos",
                    "ordinal_5",
                    "combination",
                    cid,
                    json.dumps(atom_ids),
                    None,
                    None,
                    json.dumps({"prompt": e.get("prompt"), "titles": e.get("titles")}),
                    e.get("generator"),
                    ans,
                    ans,
                    ord_map.get(ans),
                    1 if ans == "fix" else 0,
                    1 if ans == "drop" else 0,
                    None,
                    0,
                    prop,
                    sw,
                    cl_id,
                    None,
                    0,
                    0,
                    f"live:{combos_batch_id}",
                )
            )
            gen_counts[e["generator"]][ans] += 1
            w1_matrix[str(e.get("w1_predicted_grade") or "none")][ans] += 1
            combo_eval_rows.append(
                {
                    "combo_id": cid,
                    "draft_id": did,
                    "generator": e["generator"],
                    "acquisition_arm": e["acquisition_arm"],
                    "atom_ids": atom_ids,
                    "titles": e.get("titles"),
                    "probabilities": e.get("probabilities"),
                    "prompt": e.get("prompt"),
                    "score": e.get("score"),
                    "synergy_score": e.get("synergy_score"),
                    "w1_score": e.get("w1_score"),
                    "w1_vector": e.get("w1_vector"),
                    "w1_predicted_grade": e.get("w1_predicted_grade"),
                    "answer": ans,
                }
            )

        insert_sql = """
            INSERT OR REPLACE INTO unified_judgments (
                judgment_uid, grader_id, is_founder, graded_at, as_of_snapshot_id,
                surface, slate_id, population_regime, judgment_type, target_kind,
                item_key, atom_ids_json, right_atom_ids_json, market_ids_json,
                shown_text_json, shown_wording_style, raw_grade, canonical_grade,
                ordinal_target, playable_if_fixed, unsuitable, failure_tag,
                is_repeat_swap, sampling_propensity, sample_weight,
                story_cluster_id, cv_fold, is_sealed_eval, retrospective_cv_only,
                source_file
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """
        conn.executemany(insert_sql, b1_rows_db + b2_rows_db)
        conn.commit()
    finally:
        conn.close()

    # Prospective model metrics on Batch 1
    model_metrics_b1: dict[str, Any] = {}
    for mid, m_preds in sorted(preds_b1.items()):
        scores = [float(m_preds[a]["utility_score"]) for a in atom_keys_b1 if a in m_preds]
        probs = [float(m_preds[a]["p_great"] or 0.0) for a in atom_keys_b1 if a in m_preds]
        ys = [y for a, y in zip(atom_keys_b1, y_great_b1) if a in m_preds]
        model_metrics_b1[mid] = {
            "n": len(ys),
            "roc_auc_great": _roc_auc(ys, scores),
            "brier_great": _brier_score(ys, probs),
            "ece_great": _ece_10bin(ys, probs, n_bins=5),
        }

    # Exact Fisher tests
    e1_g = arm_counts["exploit_e1"]["great"]
    e1_ng = sum(arm_counts["exploit_e1"].values()) - e1_g
    b1_g = arm_counts["discover_incumbent"]["great"]
    b1_ng = sum(arm_counts["discover_incumbent"].values()) - b1_g
    rnd_g = arm_counts["random_control"]["great"]
    rnd_ng = sum(arm_counts["random_control"].values()) - rnd_g

    g12_g = gen_counts["G1_parallel_family"]["great"] + gen_counts["G2_persona_crossroads"]["great"]
    g12_ng = (
        sum(gen_counts["G1_parallel_family"].values())
        + sum(gen_counts["G2_persona_crossroads"].values())
        - g12_g
    )
    ctrl_g = gen_counts["matched_random_control"]["great"]
    ctrl_ng = sum(gen_counts["matched_random_control"].values()) - ctrl_g

    b2_dist = Counter(r["answer"] for r in combo_eval_rows)
    b1_dist = Counter(str(r["answer"]).strip().lower() for r in r1)

    report = {
        "ingested_at": now_iso,
        "batch_1_singles": {
            "batch_id": singles_batch_id,
            "count": len(r1),
            "distribution": dict(b1_dist),
            "by_arm": {k: dict(v) for k, v in sorted(arm_counts.items())},
            "great_old_1450_eligible": great_old_eligible,
            "great_total": great_total,
            "ipw_great_rate_estimate": round(hajek_ipw_estimate(ipw_greats, ipw_props, clip_max=25.0), 4),
            "fisher_p_exploit_e1_vs_discover": round(_fisher_one_sided(e1_g, e1_ng, b1_g, b1_ng), 5),
            "fisher_p_exploit_e1_vs_random": round(_fisher_one_sided(e1_g, e1_ng, rnd_g, rnd_ng), 5),
            "prospective_model_metrics": model_metrics_b1,
        },
        "batch_2_combos": {
            "batch_id": combos_batch_id,
            "count": len(r2),
            "distribution": dict(b2_dist),
            "by_generator": {k: dict(v) for k, v in sorted(gen_counts.items())},
            "w1_confusion": {k: dict(v) for k, v in sorted(w1_matrix.items())},
            "fisher_p_g1g2_vs_matched_control": round(_fisher_one_sided(g12_g, g12_ng, ctrl_g, ctrl_ng), 5),
            "fisher_p_overall_vs_prior_0_of_50": round(_fisher_one_sided(b2_dist["great"], 50 - b2_dist["great"], 0, 50), 6),
        },
    }

    (data_dir / "wave1_prospective_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    (data_dir / "batch_2_combos_labeled.json").write_text(
        json.dumps(combo_eval_rows, indent=2), encoding="utf-8"
    )
    return report


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data-dir", type=Path, required=True)
    p.add_argument("--api-base", default=DEFAULT_API_BASE)
    args = p.parse_args(argv)
    rep = ingest_wave1(args.data_dir, api_base=args.api_base)
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
