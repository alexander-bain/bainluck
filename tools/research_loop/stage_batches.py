"""Batch 1 (50 Singles) & Batch 2 (50 Combinations v2) staging module.

Freezes pre-grade predictions across all active models into
``prospective_predictions``, emits strictly blinded deck JSONs alongside
separate private answer-key JSONs and unblinded markdown previews into an
``out_dir`` located strictly OUTSIDE the git repository.
"""

from __future__ import annotations

import json
import random
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .combo_engine import (
    _atom_fam,
    _atom_prob,
    _build_candidate,
    _load_valid_atoms,
    _sanitize_copy,
    forbidden_pair,
)
from .schema import ComboCandidate, sha256_json, sha256_text

BATCH_1_ID = "batch_1_singles_50_v1"
BATCH_2_ID = "batch_2_combos_50_v2"
SEED_BATCH_1 = 2026122101
SEED_BATCH_2 = 2026122102

_REPO_ROOT = Path(__file__).resolve().parents[2]
_FORBIDDEN_PARENT_DIRS = (
    _REPO_ROOT.resolve(),
    Path("/Users/bain/bainluck").resolve(),
)


def _ensure_outside_git_repo(out_dir: Path) -> None:
    resolved = out_dir.resolve()
    for root in _FORBIDDEN_PARENT_DIRS:
        if resolved == root or root in resolved.parents:
            raise ValueError(
                f"Refusing to stage blinded decks/keys inside git repo: {resolved} (root: {root})"
            )
    # Also walk up to make sure no ancestor is a .git directory housing our output inside a repo
    cur = resolved
    while cur != cur.parent:
        if (cur / ".git").exists():
            raise ValueError(
                f"Refusing to stage blinded decks/keys inside git working tree: {resolved} (.git at {cur})"
            )
        cur = cur.parent


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _item_atom_id(item: dict[str, Any]) -> str:
    return str(item.get("atom_id") or "")


def _build_ranking_index(
    single_rankings: dict[str, list[dict[str, Any]]],
) -> dict[str, dict[str, tuple[int, dict[str, Any]]]]:
    idx: dict[str, dict[str, tuple[int, dict[str, Any]]]] = {}
    for model_id, rows in single_rankings.items():
        m_map: dict[str, tuple[int, dict[str, Any]]] = {}
        for rank_i, row in enumerate(rows, start=1):
            aid = _item_atom_id(row)
            if aid and aid not in m_map:
                m_map[aid] = (rank_i, row)
        idx[model_id] = m_map
    return idx


def _select_batch_1_singles(
    single_rankings: dict[str, list[dict[str, Any]]],
    atom_map: dict[str, dict[str, Any]],
    rng: random.Random,
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    """Select 50 stratified singles for Batch 1 across 5 acquisition arms."""
    e1_rows = single_rankings.get("E1_SingleStack") or []
    b1_rows = single_rankings.get("B1_Discover_Incumbent") or []
    b2_rows = single_rankings.get("B2_FunRank_Hashed") or []
    b0_rows = single_rankings.get("B0_Random") or list(atom_map.values())

    rank_idx = _build_ranking_index(single_rankings)
    used_atoms: set[str] = set()
    used_clusters: set[str] = set()
    used_twins: set[str] = set()
    selected: list[dict[str, Any]] = []
    arm_propensities: dict[str, float] = {}

    def _can_take(aid: str, *, allow_dup_cluster: bool = False) -> bool:
        if not aid or aid in used_atoms or aid not in atom_map:
            return False
        a = atom_map[aid]
        tw = str(a.get("twin_equivalence_id") or "")
        if tw and tw in used_twins:
            return False
        cl = str(a.get("story_cluster_id") or "")
        if not allow_dup_cluster and cl and cl in used_clusters:
            return False
        return True

    def _take(aid: str, arm: str, propensity: float, sub_tag: str = "") -> None:
        a = atom_map[aid]
        used_atoms.add(aid)
        if a.get("twin_equivalence_id"):
            used_twins.add(str(a["twin_equivalence_id"]))
        if a.get("story_cluster_id"):
            used_clusters.add(str(a["story_cluster_id"]))
        selected.append(
            {
                "atom_id": aid,
                "acquisition_arm": arm,
                "sub_tag": sub_tag,
                "sampling_propensity": round(max(0.001, min(1.0, propensity)), 5),
                "atom": a,
            }
        )

    # 1. exploit_e1 (14)
    e1_pool = [_item_atom_id(r) for r in e1_rows]
    target_exploit = 14
    taken = 0
    for aid in e1_pool:
        if taken >= target_exploit:
            break
        if _can_take(aid):
            _take(aid, "exploit_e1", min(1.0, target_exploit / max(1, min(len(e1_pool), 40))), "top_e1")
            taken += 1
    arm_propensities["exploit_e1"] = round(target_exploit / max(1, min(len(e1_pool), 40)), 5)

    # 2. blind_spot_sleeper (10): excluded by old_1450_eligible==0 OR discover_rank > 200
    sleeper_longshots: list[str] = []
    sleeper_zero_vol: list[str] = []
    sleeper_fields: list[str] = []
    sleeper_other: list[str] = []
    for r in e1_rows:
        aid = _item_atom_id(r)
        if aid not in atom_map:
            continue
        a = atom_map[aid]
        old_ok = int(a.get("old_1450_eligible") or 0)
        dr = a.get("discover_rank")
        is_blind_spot = (old_ok == 0) or (dr is None) or (int(dr) > 200)
        if not is_blind_spot:
            continue
        p = a.get("p_market")
        v24 = float(a.get("volume_24h") or 0.0)
        if p is not None and float(p) < 0.05:
            sleeper_longshots.append(aid)
        elif v24 <= 0.0:
            sleeper_zero_vol.append(aid)
        elif a.get("atom_kind") == "field_market":
            sleeper_fields.append(aid)
        else:
            sleeper_other.append(aid)

    sleeper_total_pool = max(
        1, len(sleeper_longshots) + len(sleeper_zero_vol) + len(sleeper_fields) + len(sleeper_other)
    )
    sleeper_prop = min(1.0, 10.0 / sleeper_total_pool)
    taken = 0
    for bucket, quota, tag in (
        (sleeper_longshots, 4, "longshot_lt5pct"),
        (sleeper_zero_vol, 3, "zero_vol24h"),
        (sleeper_fields, 3, "field_market"),
        (sleeper_other, 10, "blind_spot_general"),
    ):
        btaken = 0
        for aid in bucket:
            if taken >= 10 or btaken >= quota:
                break
            if _can_take(aid):
                _take(aid, "blind_spot_sleeper", sleeper_prop, tag)
                taken += 1
                btaken += 1
    arm_propensities["blind_spot_sleeper"] = round(sleeper_prop, 5)

    # 3. discover_incumbent (10)
    b1_pool = [_item_atom_id(r) for r in b1_rows]
    b1_prop = min(1.0, 10.0 / max(1, min(len(b1_pool), 40)))
    taken = 0
    for aid in b1_pool:
        if taken >= 10:
            break
        if _can_take(aid):
            _take(aid, "discover_incumbent", b1_prop, "top_b1")
            taken += 1
    arm_propensities["discover_incumbent"] = round(b1_prop, 5)

    # 4. disagreement_uncertainty (10): 5 maximal E1 vs B2 disagreements + 5 near p_great_given_playable ~ 0.50
    e1_map = rank_idx.get("E1_SingleStack", {})
    b2_map = rank_idx.get("B2_FunRank_Hashed", {})
    disagreements: list[tuple[float, str]] = []
    for aid, (re1, r1) in e1_map.items():
        if aid in b2_map:
            rb2, _ = b2_map[aid]
            disagreements.append((abs(re1 - rb2), aid))
    disagreements.sort(key=lambda x: -x[0])

    uncertainties: list[tuple[float, str]] = []
    for aid, (_re1, r1) in e1_map.items():
        pg = r1.get("p_great")
        pp = r1.get("p_playable")
        if pg is not None and pp is not None and float(pp) > 0.05:
            p_cond = float(pg) / float(pp)
        elif pg is not None:
            p_cond = float(pg)
        else:
            p_cond = float(r1.get("utility_score") or 0.5)
        uncertainties.append((abs(p_cond - 0.50), aid))
    uncertainties.sort(key=lambda x: x[0])

    disc_prop = min(1.0, 10.0 / max(1, len(disagreements) + len(uncertainties)))
    taken = 0
    d_taken = 0
    for _diff, aid in disagreements:
        if d_taken >= 5:
            break
        if _can_take(aid):
            _take(aid, "disagreement_uncertainty", disc_prop, "e1_vs_b2_disagreement")
            taken += 1
            d_taken += 1
    u_taken = 0
    for _dist, aid in uncertainties:
        if u_taken >= 5 or taken >= 10:
            break
        if _can_take(aid):
            _take(aid, "disagreement_uncertainty", disc_prop, "p_great_near_050")
            taken += 1
            u_taken += 1
    arm_propensities["disagreement_uncertainty"] = round(disc_prop, 5)

    # 5. random_control (6): stratified across macro_domain / atom_kind
    valid_pool = [_item_atom_id(r) for r in b0_rows if _item_atom_id(r) in atom_map]
    if not valid_pool:
        valid_pool = list(atom_map.keys())
    rng.shuffle(valid_pool)
    ctrl_prop = min(1.0, 6.0 / max(1, len(valid_pool)))
    seen_strata: set[str] = set()
    taken = 0
    # First pass: distinct macro_domain strata
    for aid in valid_pool:
        if taken >= 6:
            break
        stratum = str(atom_map[aid].get("macro_domain") or atom_map[aid].get("atom_kind") or "other")
        if stratum in seen_strata:
            continue
        if _can_take(aid):
            seen_strata.add(stratum)
            _take(aid, "random_control", ctrl_prop, f"stratum:{stratum}")
            taken += 1
    # Second pass: fill remaining random_control
    for aid in valid_pool:
        if taken >= 6:
            break
        if _can_take(aid):
            _take(aid, "random_control", ctrl_prop, "random_fill")
            taken += 1
    arm_propensities["random_control"] = round(ctrl_prop, 5)

    # Final backfill up to 50 if any arm came up short on a tiny warehouse
    all_fallback = e1_pool + b1_pool + valid_pool
    for allow_dup in (False, True):
        for aid in all_fallback:
            if len(selected) >= 50:
                break
            if _can_take(aid, allow_dup_cluster=allow_dup):
                _take(aid, "random_control", ctrl_prop, "backfill")

    return selected[:50], arm_propensities


def _build_matched_random_controls(
    atoms: list[dict[str, Any]],
    anchor_combos: list[ComboCandidate],
    used_combo_ids: set[str],
    rng: random.Random,
    *,
    n_fam_matched: int = 3,
    n_prob_matched: int = 3,
) -> list[ComboCandidate]:
    """Generate matched baseline control pairs without a structured bridge."""
    controls: list[ComboCandidate] = []
    if len(atoms) < 2:
        return controls

    def _no_bridge(a: dict[str, Any], b: dict[str, Any]) -> bool:
        if a.get("primary_entity") and a.get("primary_entity") == b.get("primary_entity"):
            return False
        if a.get("geo_anchor") and a.get("geo_anchor") == b.get("geo_anchor"):
            return False
        if a.get("predicate_family") and a.get("predicate_family") == b.get("predicate_family"):
            return False
        if (
            a.get("salient_unit")
            and a.get("salient_unit") == b.get("salient_unit")
            and a.get("salient_number") == b.get("salient_number")
        ):
            return False
        veto, _ = forbidden_pair(a, b)
        return not veto

    # 1. Matched on familiarity / standalone quality tier
    high_fam = [a for a in atoms if _atom_fam(a) >= 2.2]
    if len(high_fam) < 6:
        high_fam = list(atoms)
    rng.shuffle(high_fam)
    tries = 0
    while len(controls) < n_fam_matched and tries < 400:
        tries += 1
        a, b = rng.sample(high_fam, 2)
        if not _no_bridge(a, b):
            continue
        cand = _build_candidate("matched_random_control", [a, b], group_cohesion=0.25)
        if cand.combo_id not in used_combo_ids and all(c.combo_id != cand.combo_id for c in controls):
            controls.append(cand)
            used_combo_ids.add(cand.combo_id)

    # 2. Matched on probability band alone
    target_bands = [
        (min(c.probabilities), max(c.probabilities)) for c in anchor_combos[: max(1, n_prob_matched)]
    ]
    if not target_bands:
        target_bands = [(0.25, 0.45), (0.02, 0.08), (0.40, 0.60)]
    pool = list(atoms)
    rng.shuffle(pool)
    for p_lo, p_hi in target_bands:
        if len(controls) >= n_fam_matched + n_prob_matched:
            break
        band_atoms = [a for a in pool if abs(_atom_prob(a) - (p_lo + p_hi) / 2.0) <= 0.12]
        if len(band_atoms) < 2:
            band_atoms = pool
        for _ in range(150):
            a, b = rng.sample(band_atoms, 2)
            if not _no_bridge(a, b):
                continue
            cand = _build_candidate("matched_random_control", [a, b], group_cohesion=0.15)
            if cand.combo_id not in used_combo_ids and all(c.combo_id != cand.combo_id for c in controls):
                controls.append(cand)
                used_combo_ids.add(cand.combo_id)
                break

    return controls


def _select_batch_2_combos(
    combo_candidates: list[ComboCandidate],
    control_combo_candidates: list[ComboCandidate] | None,
    all_atoms: list[dict[str, Any]],
    rng: random.Random,
) -> list[dict[str, Any]]:
    """Select 50 combinations for Batch 2 v2 across exact generator quotas."""
    by_gen: dict[str, list[ComboCandidate]] = {}
    for c in combo_candidates:
        by_gen.setdefault(c.generator, []).append(c)

    selected: list[dict[str, Any]] = []
    used_combo_ids: set[str] = set()
    atom_uses: Counter[str] = Counter()

    def _take_from(pool: list[ComboCandidate], quota: int, arm_name: str, sub_tag: str = "") -> int:
        taken = 0
        prop = round(min(1.0, quota / max(1, len(pool))), 5)
        # Prefer disjoint atoms first, then relax up to 2 uses if needed.
        for max_use in (1, 2, 5):
            for c in pool:
                if taken >= quota:
                    return taken
                if c.combo_id in used_combo_ids:
                    continue
                if any(atom_uses[aid] >= max_use for aid in c.atom_ids):
                    continue
                used_combo_ids.add(c.combo_id)
                for aid in c.atom_ids:
                    atom_uses[aid] += 1
                selected.append(
                    {
                        "candidate": c,
                        "acquisition_arm": arm_name,
                        "sub_tag": sub_tag or c.generator,
                        "sampling_propensity": prop,
                    }
                )
                taken += 1
        return taken

    _take_from(by_gen.get("G2_persona_crossroads", []), 10, "G2_persona_crossroads")
    _take_from(by_gen.get("G3_civic_collision", []), 8, "G3_civic_collision")
    _take_from(by_gen.get("G4_numeric_rhyme", []), 6, "G4_numeric_rhyme")
    _take_from(by_gen.get("G5a_contested_yardstick", []), 5, "G5_orthogonal_yardstick", "G5a_contested")
    _take_from(by_gen.get("G5b_longshot_yardstick", []), 5, "G5_orthogonal_yardstick", "G5b_longshot")
    g1_combined = sorted(
        by_gen.get("G1_parallel_family", []) + by_gen.get("G1b_multi_honor", []),
        key=lambda c: (-c.score, -c.w1_score),
    )
    _take_from(g1_combined, 10, "G1_parallel_family", "G1_or_G1b")

    # Controls (6: 3 matched on familiarity/score + 3 matched on probability band)
    ctrl_pool = list(control_combo_candidates or [])
    if len(ctrl_pool) < 6:
        gen_ctrls = _build_matched_random_controls(
            all_atoms,
            [item["candidate"] for item in selected],
            set(used_combo_ids),
            rng,
            n_fam_matched=3,
            n_prob_matched=3,
        )
        ctrl_pool.extend(gen_ctrls)
    _take_from(ctrl_pool, 6, "matched_random_control")

    # Backfill up to 50 from best remaining candidates if any bucket was short
    if len(selected) < 50:
        _take_from(combo_candidates, 50 - len(selected), "backfill")

    return selected[:50]


def _render_batch_1_preview_md(
    key_entries: list[dict[str, Any]], manifest_sha: str, seed: int
) -> str:
    lines = [
        "# Batch 1 Preview — 50 Singles (Unblinded Inspection Copy)",
        "",
        f"- **Batch ID**: `{BATCH_1_ID}`",
        f"- **Shuffle seed**: `{seed}`",
        f"- **Manifest SHA-256**: `{manifest_sha}`",
        f"- **Count**: {len(key_entries)}",
        "",
        "> Blinded grading deck omits arm, source, score, and market probability.",
        "",
    ]
    for e in key_entries:
        p_str = f"{e['p_market']*100:.1f}%" if e.get("p_market") is not None else "n/a"
        lines.append(
            f"### #{e['position']:02d} — `{e['acquisition_arm']}`"
            + (f" ({e['sub_tag']})" if e.get("sub_tag") else "")
        )
        lines.append(f"- **Title**: {e['title']}")
        lines.append(
            f"- **Domain**: `{e.get('macro_domain')}` | **Kind**: `{e.get('atom_kind')}` | "
            f"**Prob**: {p_str} | **Fam**: {e.get('familiarity_score')} | "
            f"**Propensity**: {e['sampling_propensity']}"
        )
        lines.append(
            f"- **Ranks**: E1={e.get('rank_e1', '—')}, B1={e.get('rank_b1', '—')}, B2={e.get('rank_b2', '—')} | "
            f"`old_1450={e.get('old_1450_eligible')}`"
        )
        lines.append("")
    return "\n".join(lines)


def _render_batch_2_preview_md(
    key_entries: list[dict[str, Any]], manifest_sha: str, seed: int
) -> str:
    lines = [
        "# Batch 2 Preview — 50 Combinations v2 (Unblinded Inspection Copy)",
        "",
        f"- **Batch ID**: `{BATCH_2_ID}`",
        f"- **Shuffle seed**: `{seed}`",
        f"- **Manifest SHA-256**: `{manifest_sha}`",
        f"- **Count**: {len(key_entries)}",
        "",
        "> Blinded grading deck omits generator, arm, bridge metadata, and market percentages.",
        "",
    ]
    for e in key_entries:
        prob_str = " vs ".join(f"{p*100:.1f}%" for p in e["probabilities"])
        lines.append(
            f"### #{e['position']:02d} — `{e['generator']}` ({e['acquisition_arm']})"
        )
        lines.append(f"- **Prompt**: {e['prompt']}")
        lines.append(f"- **Headline**: {e['headline']} — *{e['context_line']}*")
        lines.append(f"- **Bridge**: {e['bridge_reason']}")
        lines.append(
            f"- **Probs (hidden in blind deck)**: {prob_str} | "
            f"**Score**: {e['score']:.3f} | **W1**: {e['w1_score']}/5 (`{e['w1_predicted_grade']}` {e['w1_vector']})"
        )
        lines.append("- **Legs**:")
        for t, p in zip(e["titles"], e["probabilities"]):
            lines.append(f"  - {t} ({p*100:.1f}%)")
        lines.append("")
    return "\n".join(lines)


def stage_batches_1_and_2(
    warehouse_db_path: Path,
    out_dir: Path,
    *,
    single_rankings: dict[str, list[dict[str, Any]]],
    combo_candidates: list[ComboCandidate],
    control_combo_candidates: list[ComboCandidate] | None = None,
) -> dict[str, Any]:
    """Stage Batch 1 (50 singles) and Batch 2 (50 combos v2) with pre-grade logging."""
    _ensure_outside_git_repo(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    frozen_at = _utc_now_iso()

    conn = sqlite3.connect(str(warehouse_db_path))
    conn.row_factory = sqlite3.Row
    try:
        all_atoms = _load_valid_atoms(conn)
        atom_map = {a["atom_id"]: a for a in all_atoms}

        rng1 = random.Random(SEED_BATCH_1)
        rng2 = random.Random(SEED_BATCH_2)

        b1_selected, _ = _select_batch_1_singles(single_rankings, atom_map, rng1)
        b2_selected = _select_batch_2_combos(
            combo_candidates, control_combo_candidates, all_atoms, rng2
        )

        # Deterministically shuffle both decks before assigning blind positions
        rng1.shuffle(b1_selected)
        rng2.shuffle(b2_selected)

        rank_idx = _build_ranking_index(single_rankings)

        b1_blind_cards: list[dict[str, Any]] = []
        b1_key_entries: list[dict[str, Any]] = []
        for pos, item in enumerate(b1_selected, start=1):
            aid = item["atom_id"]
            a = item["atom"]
            card_id = f"B1-{pos:02d}"
            title_safe = _sanitize_copy(str(a.get("raw_title") or ""), strip_pct=True)
            context_safe = _sanitize_copy(
                str(a.get("macro_domain") or "").replace("_", " ").title(), strip_pct=True
            )
            b1_blind_cards.append(
                {
                    "card_id": card_id,
                    "position": pos,
                    "target_kind": "single_atom",
                    "prompt": title_safe,
                    "context_line": context_safe,
                    "grade_buttons": ["great", "keep", "dull", "fix", "drop"],
                }
            )
            b1_key_entries.append(
                {
                    "card_id": card_id,
                    "position": pos,
                    "atom_id": aid,
                    "title": str(a.get("raw_title") or ""),
                    "atom_kind": a.get("atom_kind"),
                    "macro_domain": a.get("macro_domain"),
                    "p_market": a.get("p_market"),
                    "familiarity_score": a.get("familiarity_score"),
                    "old_1450_eligible": int(a.get("old_1450_eligible") or 0),
                    "discover_rank": a.get("discover_rank"),
                    "volume_24h": a.get("volume_24h"),
                    "acquisition_arm": item["acquisition_arm"],
                    "sub_tag": item["sub_tag"],
                    "sampling_propensity": item["sampling_propensity"],
                    "rank_e1": rank_idx.get("E1_SingleStack", {}).get(aid, (None, {}))[0],
                    "rank_b1": rank_idx.get("B1_Discover_Incumbent", {}).get(aid, (None, {}))[0],
                    "rank_b2": rank_idx.get("B2_FunRank_Hashed", {}).get(aid, (None, {}))[0],
                    "rank_b0": rank_idx.get("B0_Random", {}).get(aid, (None, {}))[0],
                }
            )

        b2_blind_cards: list[dict[str, Any]] = []
        b2_key_entries: list[dict[str, Any]] = []
        for pos, item in enumerate(b2_selected, start=1):
            c: ComboCandidate = item["candidate"]
            card_id = f"B2-{pos:02d}"
            b2_blind_cards.append(
                {
                    "card_id": card_id,
                    "position": pos,
                    "target_kind": "combination",
                    "prompt": _sanitize_copy(c.prompt, strip_pct=True),
                    "headline": _sanitize_copy(c.headline, strip_pct=True),
                    "context_line": _sanitize_copy(c.context_line, strip_pct=True),
                    "member_titles": [_sanitize_copy(t, strip_pct=True) for t in c.titles],
                    "grade_buttons": ["great", "keep", "dull", "fix", "drop"],
                }
            )
            b2_key_entries.append(
                {
                    "card_id": card_id,
                    "position": pos,
                    "combo_id": c.combo_id,
                    "generator": c.generator,
                    "acquisition_arm": item["acquisition_arm"],
                    "sub_tag": item["sub_tag"],
                    "sampling_propensity": item["sampling_propensity"],
                    "atom_ids": list(c.atom_ids),
                    "titles": list(c.titles),
                    "probabilities": list(c.probabilities),
                    "entities": list(c.entities),
                    "prompt": c.prompt,
                    "headline": c.headline,
                    "bridge_reason": c.bridge_reason,
                    "context_line": c.context_line,
                    "score": c.score,
                    "synergy_score": c.synergy_score,
                    "w1_score": c.w1_score,
                    "w1_vector": c.w1_vector,
                    "w1_predicted_grade": c.w1_predicted_grade,
                }
            )

        b1_manifest_sha = sha256_json(
            {"batch_id": BATCH_1_ID, "seed": SEED_BATCH_1, "cards": b1_blind_cards}
        )
        b2_manifest_sha = sha256_json(
            {"batch_id": BATCH_2_ID, "seed": SEED_BATCH_2, "cards": b2_blind_cards}
        )

        # Log pre-grade prospective_predictions rows for ALL active models
        pred_rows: list[tuple[Any, ...]] = []
        single_models = [
            "B0_Random",
            "B1_Discover_Incumbent",
            "B2_FunRank_Hashed",
            "E1_SingleStack",
        ]
        for model_id in single_models:
            m_map = rank_idx.get(model_id, {})
            for entry in b1_key_entries:
                aid = entry["atom_id"]
                rank_val, row = m_map.get(aid, (999999, {}))
                util = float(row.get("utility_score") or row.get("score") or 0.0)
                p_play = row.get("p_playable")
                p_great = row.get("p_great")
                pred_grade = row.get("predicted_grade")
                pred_id = sha256_text(f"{BATCH_1_ID}|{model_id}|{aid}")[:24]
                pred_rows.append(
                    (
                        pred_id,
                        BATCH_1_ID,
                        model_id,
                        frozen_at,
                        b1_manifest_sha,
                        "single_atom",
                        aid,
                        float(p_play) if p_play is not None else None,
                        float(p_great) if p_great is not None else None,
                        util,
                        str(pred_grade) if pred_grade else None,
                        None,
                        None,
                        int(rank_val),
                        entry["acquisition_arm"],
                        float(entry["sampling_propensity"]),
                        None,
                    )
                )

        # M_combo_prior_v1 rows for Batch 2
        b2_sorted_by_score = sorted(
            b2_key_entries, key=lambda e: (-float(e["score"]), e["combo_id"])
        )
        combo_rank_map = {e["combo_id"]: i for i, e in enumerate(b2_sorted_by_score, start=1)}
        for entry in b2_key_entries:
            cid = entry["combo_id"]
            pred_id = sha256_text(f"{BATCH_2_ID}|M_combo_prior_v1|{cid}")[:24]
            pred_rows.append(
                (
                    pred_id,
                    BATCH_2_ID,
                    "M_combo_prior_v1",
                    frozen_at,
                    b2_manifest_sha,
                    "combination",
                    cid,
                    None,
                    None,
                    float(entry["score"]),
                    entry["w1_predicted_grade"],
                    int(entry["w1_score"]),
                    json.dumps(entry["w1_vector"], sort_keys=True),
                    int(combo_rank_map[cid]),
                    entry["acquisition_arm"],
                    float(entry["sampling_propensity"]),
                    entry["generator"],
                )
            )

        conn.executemany(
            """
            INSERT INTO prospective_predictions (
                prediction_id, batch_id, model_id, frozen_at, manifest_sha256,
                target_kind, target_key, p_playable, p_great, utility_score,
                predicted_grade, w1_score, w1_vector_json, rank_in_universe,
                acquisition_arm, sampling_propensity, generator
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(prediction_id) DO UPDATE SET
                frozen_at = excluded.frozen_at,
                manifest_sha256 = excluded.manifest_sha256,
                p_playable = excluded.p_playable,
                p_great = excluded.p_great,
                utility_score = excluded.utility_score,
                predicted_grade = excluded.predicted_grade,
                w1_score = excluded.w1_score,
                w1_vector_json = excluded.w1_vector_json,
                rank_in_universe = excluded.rank_in_universe,
                acquisition_arm = excluded.acquisition_arm,
                sampling_propensity = excluded.sampling_propensity,
                generator = excluded.generator
            """,
            pred_rows,
        )
        conn.commit()
    finally:
        conn.close()

    # Write blinded decks, private answer keys, and previews outside git repo
    b1_blind_path = out_dir / "batch_1_singles_blind_deck.json"
    b1_key_path = out_dir / "batch_1_singles_private_key.json"
    b1_preview_path = out_dir / "BATCH_1_PREVIEW.md"

    b2_blind_path = out_dir / "batch_2_combos_blind_deck.json"
    b2_key_path = out_dir / "batch_2_combos_private_key.json"
    b2_preview_path = out_dir / "BATCH_2_PREVIEW.md"

    b1_blind_path.write_text(
        json.dumps(
            {
                "batch_id": BATCH_1_ID,
                "frozen_at": frozen_at,
                "manifest_sha256": b1_manifest_sha,
                "count": len(b1_blind_cards),
                "cards": b1_blind_cards,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    b1_key_path.write_text(
        json.dumps(
            {
                "batch_id": BATCH_1_ID,
                "frozen_at": frozen_at,
                "shuffle_seed": SEED_BATCH_1,
                "manifest_sha256": b1_manifest_sha,
                "entries": b1_key_entries,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    b1_preview_path.write_text(
        _render_batch_1_preview_md(b1_key_entries, b1_manifest_sha, SEED_BATCH_1),
        encoding="utf-8",
    )

    b2_blind_path.write_text(
        json.dumps(
            {
                "batch_id": BATCH_2_ID,
                "frozen_at": frozen_at,
                "manifest_sha256": b2_manifest_sha,
                "count": len(b2_blind_cards),
                "cards": b2_blind_cards,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    b2_key_path.write_text(
        json.dumps(
            {
                "batch_id": BATCH_2_ID,
                "frozen_at": frozen_at,
                "shuffle_seed": SEED_BATCH_2,
                "manifest_sha256": b2_manifest_sha,
                "entries": b2_key_entries,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    b2_preview_path.write_text(
        _render_batch_2_preview_md(b2_key_entries, b2_manifest_sha, SEED_BATCH_2),
        encoding="utf-8",
    )

    return {
        "frozen_at": frozen_at,
        "predictions_logged": len(pred_rows),
        "batch_1": {
            "batch_id": BATCH_1_ID,
            "count": len(b1_blind_cards),
            "manifest_sha256": b1_manifest_sha,
            "arm_counts": dict(Counter(e["acquisition_arm"] for e in b1_key_entries)),
            "blind_deck_path": str(b1_blind_path),
            "private_key_path": str(b1_key_path),
            "preview_path": str(b1_preview_path),
        },
        "batch_2": {
            "batch_id": BATCH_2_ID,
            "count": len(b2_blind_cards),
            "manifest_sha256": b2_manifest_sha,
            "arm_counts": dict(Counter(e["acquisition_arm"] for e in b2_key_entries)),
            "generator_counts": dict(Counter(e["generator"] for e in b2_key_entries)),
            "blind_deck_path": str(b2_blind_path),
            "private_key_path": str(b2_key_path),
            "preview_path": str(b2_preview_path),
        },
    }
