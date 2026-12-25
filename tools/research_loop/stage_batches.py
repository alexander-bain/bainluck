"""Batch 1 (50 Singles) & Batch 2 (50 Combinations v2) staging module.

Freezes pre-grade predictions across all active models into
``prospective_predictions``, emits strictly blinded deck JSONs alongside
separate private answer-key JSONs and unblinded markdown previews into an
``out_dir`` located strictly OUTSIDE the git repository.
"""

from __future__ import annotations

import json
import math
import os
import random
import sqlite3
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .combo_engine import (
    _atom_fam,
    _atom_prob,
    _build_candidate,
    _load_valid_atoms,
    _within_margin,
    forbidden_pair,
    subject_tokens,
)
from .schema import ComboCandidate, sha256_json, sha256_text

COLD_ID = "cold_preview_b1_b0_v1"
FIXED_MODELS = ("B0_Random", "B1_Discover_Incumbent")
BATCH_1_ID = "proposal_batch_1_v2"
BATCH_2_ID = "proposal_batch_2_v3"
SEED_BATCH_1 = 2026122101
SEED_BATCH_2 = 2026122102

_REPO_ROOT = Path(__file__).resolve().parents[2]
_FORBIDDEN_PARENT_DIRS = (_REPO_ROOT.resolve(),)


def _ensure_outside_git_repo(out_dir: Path) -> None:
    resolved = out_dir.resolve()
    for root in _FORBIDDEN_PARENT_DIRS:
        if resolved == root or root in resolved.parents:
            raise ValueError("Refusing to stage blinded decks or keys inside git")
    # Also walk up to make sure no ancestor is a .git directory housing our output inside a repo
    cur = resolved
    while cur != cur.parent:
        if cur.name == ".git" or (cur / ".git").exists():
            raise ValueError("Refusing to stage blinded decks or keys inside git")
        cur = cur.parent


def _write_once(path: Path, payload: str) -> None:
    """Publish an immutable private file with no overwrite window, even after a crash."""
    _ensure_outside_git_repo(path)
    if path.is_symlink():
        raise ValueError("unsafe staging destination")
    raw = payload.encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(raw)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            if not path.is_file() or path.read_bytes() != raw:
                raise ValueError("different frozen payload already exists")


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _item_atom_id(item: dict[str, Any]) -> str:
    return str(item.get("atom_id") or "")


def _forecast_order(rows):
    """Sort a full arm before selecting or shuffling any displays."""
    ids = {_item_atom_id(r) for r in rows}
    if not all(ids) or len(ids) != len(rows):
        raise ValueError("missing or duplicate forecast identity")

    def order(row):
        score = row.get("utility_score", row.get("score"))
        if type(score) not in (int, float) or not math.isfinite(score):
            raise ValueError("missing or invalid forecast score")
        # Check the complete arm before sampling, numeric conversion or
        # SQLite binding. Both bool and numeric strings coerce to floats.
        for field in ("p_great", "p_playable", "p_great_given_playable"):
            p = row.get(field)
            if p is not None and (type(p) not in (int, float) or not 0 <= p <= 1):
                raise ValueError("invalid forecast probability")
        return -score, _item_atom_id(row)

    return sorted(rows, key=order)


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
    *,
    fixed_baseline: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    """Select 50 stratified singles for Batch 1 across 5 acquisition arms."""
    b1_rows = single_rankings.get("B1_Discover_Incumbent") or []
    lead_rows = (
        b1_rows if fixed_baseline else single_rankings.get("E1_SingleStack") or []
    )
    b0_rows = single_rankings.get("B0_Random") or list(atom_map.values())

    rank_idx = _build_ranking_index(single_rankings)
    used_atoms: set[str] = set()
    used_clusters: set[str] = set()
    used_twins: set[str] = set()
    used_subjects: set[str] = set()
    selected: list[dict[str, Any]] = []
    arm_propensities: dict[str, float] = {}

    def _can_take(aid: str) -> bool:
        if not aid or aid in used_atoms or aid not in atom_map:
            return False
        a = atom_map[aid]
        tw = str(a.get("twin_equivalence_id") or "")
        if tw and tw in used_twins:
            return False
        cl = str(a.get("exposure_component") or a.get("story_cluster_id") or "")
        return not ((cl and cl in used_clusters) or used_subjects & subject_tokens(a))

    def _take(aid: str, arm: str, sub_tag: str = "", propensity: float = 1.0) -> None:
        a = atom_map[aid]
        used_atoms.add(aid)
        used_subjects.update(subject_tokens(a))
        if a.get("twin_equivalence_id"):
            used_twins.add(str(a["twin_equivalence_id"]))
        if a.get("story_cluster_id"):
            used_clusters.add(str(a.get("exposure_component") or a["story_cluster_id"]))
        selected.append(
            {
                "atom_id": aid,
                "acquisition_arm": arm,
                "sub_tag": sub_tag,
                "sampling_propensity": propensity,
                "atom": a,
            }
        )

    # 1. exploit_e1 (14)
    e1_pool = [_item_atom_id(r) for r in lead_rows]
    target_exploit = 20 if fixed_baseline else 14
    exploit_arm = "fixed_incumbent" if fixed_baseline else "exploit_e1"
    taken = 0
    for aid in e1_pool:
        if taken >= target_exploit:
            break
        if _can_take(aid):
            _take(aid, exploit_arm, "top_b1" if fixed_baseline else "top_e1")
            taken += 1
    arm_propensities[exploit_arm] = 1.0

    # 2. blind_spot_sleeper (10): excluded by old_1450_eligible==0 OR discover_rank > 200
    sleeper_longshots: list[str] = []
    sleeper_zero_vol: list[str] = []
    sleeper_fields: list[str] = []
    sleeper_other: list[str] = []
    for r in lead_rows:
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
        v24 = a.get("volume_24h")
        if p is not None and float(p) < 0.05:
            sleeper_longshots.append(aid)
        elif type(v24) in (float, int) and v24 == 0:
            sleeper_zero_vol.append(aid)
        elif a.get("atom_kind") == "field_market":
            sleeper_fields.append(aid)
        sleeper_other.append(aid)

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
                _take(aid, "blind_spot_sleeper", tag)
                taken += 1
                btaken += 1
    arm_propensities["blind_spot_sleeper"] = 1.0

    # 3. discover_incumbent (10)
    b1_pool = [] if fixed_baseline else [_item_atom_id(r) for r in b1_rows]
    taken = 0
    for aid in b1_pool:
        if taken >= 10:
            break
        if _can_take(aid):
            _take(aid, "discover_incumbent", "top_b1")
            taken += 1
    arm_propensities["discover_incumbent"] = 1.0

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

    taken = 0
    d_taken = 0
    for _diff, aid in disagreements:
        if d_taken >= 5:
            break
        if _can_take(aid):
            _take(aid, "disagreement_uncertainty", "e1_vs_b2_disagreement")
            taken += 1
            d_taken += 1
    u_taken = 0
    for _dist, aid in uncertainties:
        if u_taken >= 5 or taken >= 10:
            break
        if _can_take(aid):
            _take(aid, "disagreement_uncertainty", "p_great_near_050")
            taken += 1
            u_taken += 1
    arm_propensities["disagreement_uncertainty"] = 1.0

    # Each targeted arm is deterministic conditional on the input catalog. For the
    # remaining arm, sample uniformly without replacement from distinct story units.
    # The logged probability targets these representatives, not the entire catalog.
    represented: set[str] = set()
    valid_pool = []
    reserved_subjects = set()
    for aid in sorted({_item_atom_id(r) for r in b0_rows}):
        if not _can_take(aid):
            continue
        unit = (
            atom_map[aid].get("exposure_component") or atom_map[aid]["story_cluster_id"]
        )
        subjects = subject_tokens(atom_map[aid])
        if unit in represented or subjects & reserved_subjects:
            continue
        reserved_subjects.update(subjects)
        represented.add(unit)
        valid_pool.append(aid)
    n = min(50 - len(selected), len(valid_pool))
    if n:
        prob = n / len(valid_pool)
        for aid in rng.sample(valid_pool, n):
            _take(aid, "random_control", "uniform_remaining_cluster", prob)
        arm_propensities["random_control"] = prob

    return selected[:50], arm_propensities


def _matches_leg(a, b, method):
    metric = "familiarity_score" if method == "fam" else "p_market"
    if any(v.get(metric) is None or v.get("volume_24h") is None for v in (a, b)):
        return False
    score, margin = (_atom_fam, 0.5) if method == "fam" else (_atom_prob, 0.05)
    volume = (float(a.get("volume_24h") or 0) + 1) / (
        float(b.get("volume_24h") or 0) + 1
    )
    return 0.25 <= volume <= 4 and _within_margin(score(a), score(b), margin)


def _build_matched_random_controls(
    atoms: list[dict[str, Any]],
    anchor_combos: list[ComboCandidate],
    used_combo_ids: set[str],
    rng: random.Random,
    *,
    n_fam_matched: int = 3,
    n_prob_matched: int = 3,
    check_shortlist: bool = False,
    competitive_only: bool = False,
) -> list[ComboCandidate]:
    """Generate matched baseline control pairs without a structured bridge."""
    controls: list[ComboCandidate] = []
    if len(atoms) < 2:
        return controls

    def _no_bridge(a: dict[str, Any], b: dict[str, Any]) -> bool:
        if a.get("primary_entity") and a.get("primary_entity") == b.get(
            "primary_entity"
        ):
            return False
        if a.get("geo_anchor") and a.get("geo_anchor") == b.get("geo_anchor"):
            return False
        if a.get("predicate_family") and a.get("predicate_family") == b.get(
            "predicate_family"
        ):
            return False
        if (
            a.get("salient_unit")
            and a.get("salient_unit") == b.get("salient_unit")
            and a.get("salient_number") == b.get("salient_number")
        ):
            return False
        veto, _ = forbidden_pair(a, b)
        return not veto

    # Sample distinct ingredients near the anchor pair on its actual probability
    # or familiarity and activity. Never use the full pool on a match failure.
    used = {aid for c in anchor_combos for aid in c.atom_ids}
    by_id = {a["atom_id"]: a for a in atoms}
    anchors = [
        c
        for c in anchor_combos
        if len(c.atom_ids) == 2 and all(aid in by_id for aid in c.atom_ids)
    ]
    if check_shortlist:
        from .combo_engine import _fits_reader, _frame_match

        occupied = {by_id[k]["exposure_component"] for k in used}
        subjects = {s for k in used for s in subject_tokens(by_id[k])}
    rng.shuffle(anchors)
    if check_shortlist:
        # Match the provisional slate first, with randomized order inside
        # each tier. Keep the entire core excluded from the draw.
        eligible = _select_batch_2_combos(
            anchor_combos, [], atoms, rng, require_verified=True
        )
        preferred = {item["candidate"].combo_id for item in eligible}
        anchors.sort(key=lambda c: c.combo_id not in preferred)
    remaining = {"fam": n_fam_matched, "prob": n_prob_matched}
    for anchor in anchors:
        if not any(remaining.values()):
            break
        for method in ("fam", "prob"):
            if not remaining[method]:
                continue
            pools = []
            for aid in anchor.atom_ids:
                target = by_id[aid]
                pools.append(
                    [
                        a
                        for a in atoms
                        if a["atom_id"] not in used
                        and _matches_leg(a, target, method)
                        and (
                            not check_shortlist
                            or (
                                a["exposure_component"] not in occupied
                                and not subjects.intersection(subject_tokens(a))
                            )
                        )
                    ]
                )
            if not all(pools):
                continue
            for _ in range(100):
                a, b = (rng.choice(pool) for pool in pools)
                if a["atom_id"] == b["atom_id"] or not _no_bridge(a, b):
                    continue
                if competitive_only:
                    from .competitive import competitive

                    if not competitive(a, b):
                        continue
                c = _build_candidate(
                    "matched_random_control", [a, b], group_cohesion=0.1
                )
                if c is None or c.combo_id in used_combo_ids:
                    continue
                if check_shortlist:
                    # Count only controls that can survive Stage 0. A failed
                    # draw should consume neither quota nor ingredients.
                    roots = {a["exposure_component"], b["exposure_component"]}
                    names = subject_tokens(a) | subject_tokens(b)
                    if (
                        subjects & names
                        or len(roots) != 2
                        or occupied & roots
                        or not _frame_match(c.generator, [a, b])
                        or not _fits_reader(c, by_id)
                    ):
                        continue
                    occupied.update(roots)
                    subjects.update(names)
                controls.append(c)
                used.update(c.atom_ids)
                remaining[method] -= 1
                break
            else:
                continue
            break

    return controls


def _combo_marks(c, by_id):
    """All identities occupied by one question in a disjoint slate."""
    marks = {
        (field, by_id[k][field])
        for k in c.atom_ids
        for field in (
            "atom_id",
            "twin_equivalence_id",
            "entailment_group_id",
            "exposure_component",
            "story_cluster_id",
            "alias_subject_id",
        )
        if by_id[k].get(field)
    }
    marks.update(
        ("subject", s) for k in c.atom_ids for s in subject_tokens(by_id[k])
    )
    return marks


def _select_batch_2_combos(
    combo_candidates: list[ComboCandidate],
    control_combo_candidates: list[ComboCandidate] | None,
    all_atoms: list[dict[str, Any]],
    rng: random.Random,
    *,
    require_verified: bool = False,
    fresh_pairs: bool = False,
    trial=None,
) -> list[dict[str, Any]]:
    """No repeated story or ingredient across separately presented combinations."""
    selected = []
    used: set[tuple[str, str]] = set()
    by_id = {a["atom_id"]: a for a in all_atoms}
    seen = set()

    # The Tier 2 pass can reject the pair that originally anchored a control.
    # Re-match against the actual blind slate and lock the one-to-one links.
    # Each control has at most one anchor. A flexible earlier control
    # can move to another valid anchor to accommodate a constrained one.
    # Never change which real questions were selected, or relax tolerances.
    matched = {}

    def match_control(control, visited):
        if len(control.atom_ids) != 2:
            return None
        for item in selected:
            anchor = item["candidate"]
            if (
                anchor.combo_id in visited
                or len(anchor.atom_ids) != 2
                or anchor.generator == "matched_random_control"
            ):
                continue
            method = next((
                metric for metric in ("fam", "prob")
                if any(
                    all(_matches_leg(by_id[a], by_id[b], metric)
                        for a, b in zip(control.atom_ids, order, strict=True))
                    for order in (anchor.atom_ids, anchor.atom_ids[::-1])
                )
            ), None)
            if not method:
                continue
            visited.add(anchor.combo_id)
            if anchor.combo_id in matched:
                earlier, link = matched[anchor.combo_id]
                moved = match_control(earlier, visited)
                if not moved:
                    continue
                link.update(moved)
                matched[link["anchor"]] = (earlier, link)
            link = {"anchor": anchor.combo_id, "method": method}
            matched[anchor.combo_id] = (control, link)
            return link
        return None

    def take(pool: list[ComboCandidate], n: int, arm: str) -> None:
        count = 0
        for c in pool:
            if count >= n:
                break
            if c.combo_id in seen or any(k not in by_id for k in c.atom_ids):
                continue
            marks = _combo_marks(c, by_id)
            if used & marks:
                continue
            match = None
            if arm == "matched_random_control":
                match = match_control(c, set())
                if not match:
                    continue
            seen.add(c.combo_id)
            used.update(marks)
            selected.append(
                {
                    "candidate": c,
                    "match": match,
                    "acquisition_arm": arm,
                    "sub_tag": c.generator,
                    "sampling_propensity": 1.0,
                }
            )
            count += 1

    # Apply quotas to the original score order, never the incoming display order.
    combo_candidates = sorted(combo_candidates, key=lambda c: (-c.score, c.combo_id))
    # Keep rarer mechanisms first. Honor the control quota, even on short supply.
    quotas = (
        ("G2", 8),
        ("G4", 6),
        ("G3", 6),
        ("G1b", 4),
        ("G6", 6),
        ("G1_", 6),
        ("G5", 8),
    )

    if fresh_pairs:
        from .fresh_trial import PAIR_QUOTAS

        if not require_verified:
            raise ValueError("fresh trial needs verified controls")
        if getattr(trial, "screen", None):
            # Use the same interleave across the global bridge pool. Prior
            # numerical-only and free scout quotas cannot be backfilled.
            from .competitive import BRIDGES

            eligible = [c for c in combo_candidates if c.generator in BRIDGES]
            for c in trial.interleave(eligible, 0):
                if len(selected) == 40:
                    break
                take([c], 1, c.generator.split("_", 1)[0])
            quotas = ()
        else:
            quotas = tuple(
                (prefix, PAIR_QUOTAS[prefix.rstrip("_")]) for prefix, _ in quotas
            )
        combo_candidates = [c for c in combo_candidates if len(c.atom_ids) == 2]

    def measurable_pair(c):
        return len(c.atom_ids) == 2 and all(
            k in by_id and by_id[k].get("volume_24h") is not None for k in c.atom_ids
        )

    for offset, (prefix, n) in enumerate(quotas):
        candidates = [c for c in combo_candidates if c.generator.startswith(prefix)]
        if trial is not None:
            candidates = trial.interleave(candidates, offset)
        if prefix == "G5":
            # Only draw extra anchors from the numerical-coincidence quota.
            # Volume is required by both control matches. Never impute it
            # or treat its availability as a feature of the taste model.
            covered = sum(measurable_pair(x["candidate"]) for x in selected)
            if covered < 6:
                start = len(selected)
                take(
                    [c for c in candidates if measurable_pair(c)],
                    min(n, 6 - covered),
                    prefix,
                )
                n -= len(selected) - start
        take(candidates, n, prefix.rstrip("_"))
    controls = [
        c
        for c in [*(control_combo_candidates or []), *combo_candidates]
        if c.generator == "matched_random_control"
    ]
    if not require_verified and len(controls) < 6:
        controls.extend(
            _build_matched_random_controls(
                all_atoms, [x["candidate"] for x in selected], seen, rng
            )
        )
    take(controls, 10 if fresh_pairs else 6, "matched_random_control")
    return selected


def _render_batch_1_preview_md(
    key_entries: list[dict[str, Any]],
    manifest_sha: str,
    seed: int,
    batch_id: str = BATCH_1_ID,
) -> str:
    lines = [
        (
            "# Fixed B1/B0 cold preview only"
            if batch_id == COLD_ID
            else "# Batch 1 Preview — 50 Singles (Unblinded Inspection Copy)"
        ),
        "",
        f"- **Batch ID**: `{batch_id}`",
        f"- **Shuffle seed**: `{seed}`",
        f"- **Manifest SHA-256**: `{manifest_sha}`",
        f"- **Count**: {len(key_entries)}",
        "",
        "> Blinded grading deck omits arm, source, score, and market probability.",
        "",
    ]
    for e in key_entries:
        p_str = (
            f"{e['p_market'] * 100:.1f}%" if e.get("p_market") is not None else "n/a"
        )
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
        prob_str = " vs ".join(f"{p * 100:.1f}%" for p in e["probabilities"])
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
            lines.append(f"  - {t} ({p * 100:.1f}%)")
        lines.append("")
    return "\n".join(lines)


def stage_batches_1_and_2(
    warehouse_db_path: Path,
    out_dir: Path,
    *,
    single_rankings: dict[str, list[dict[str, Any]]],
    combo_candidates: list[ComboCandidate],
    control_combo_candidates: list[ComboCandidate] | None = None,
    require_verified: bool = False,
    fixed_baseline: bool = False,
    grader_id: str | None = None,
    fresh_evidence: dict | None = None,
) -> dict[str, Any]:
    """Stage proposals, never human assignments.

    Separate cold preview v1, pre-registered without grades: select the first
    20 B1 picks, next 10 eligible B1 blind spots and 20 uniform remaining
    story representatives. Rank the same 50 with B1 and independently seeded
    B0. This estimates neither learned E1 lift nor the live Discover feed.
    Uses distinct IDs, files and metadata from the five prospective studies.
    """
    single_id = COLD_ID if fixed_baseline else BATCH_1_ID
    single_models = (
        FIXED_MODELS
        if fixed_baseline
        else (*FIXED_MODELS, "B2_FunRank_Hashed", "E1_SingleStack")
    )
    if fixed_baseline and (
        set(single_rankings) != set(FIXED_MODELS)
        or combo_candidates
        or control_combo_candidates
    ):
        raise ValueError("Cold preview accepts only B1 and B0")
    _ensure_outside_git_repo(out_dir)
    _ensure_outside_git_repo(warehouse_db_path)
    single_rankings = {
        name: _forecast_order(rows) for name, rows in single_rankings.items()
    }
    if require_verified:
        from .combo_verification import verified_combinations

        combo_candidates = verified_combinations(warehouse_db_path, combo_candidates)
        control_combo_candidates = verified_combinations(
            warehouse_db_path, control_combo_candidates or []
        )
    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    frozen_at = _utc_now_iso()

    conn = sqlite3.connect(warehouse_db_path.resolve().as_uri() + "?mode=rw", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN IMMEDIATE")
        from .prospective import _get, _put, _study, record_proposal

        evaluated = (
            set()
            if fixed_baseline
            else {i for i in (1, 2) if _get(conn, _study(i) + ":result") is not None}
        )
        # Stage proposals only. E independently checks live eligibility, display,
        # previous offers, retired and game exclusions before the final freeze.
        from .exposure import offer_components

        seen_clusters, components = offer_components(conn, grader_id)

        trial = None
        if fresh_evidence is not None:
            from .fresh_trial import FreshTrial

            if fixed_baseline or not require_verified:
                raise ValueError("fresh trial requires verified members")
            trial = FreshTrial(
                conn,
                fresh_evidence,
                components,
                seen_clusters,
                grader_id,
                datetime.now(UTC),
            )
            seen_clusters, components = trial.excluded, trial.components

        def eligible(a: dict[str, Any]) -> bool:
            return (
                not a["is_sealed_eval"]
                and not a["event_linked"]
                and a["story_cluster_id"] not in seen_clusters
            )

        all_atoms = (
            []
            if fixed_baseline
            else [
                a
                for a in _load_valid_atoms(conn, require_semantics=require_verified)
                if eligible(a)
            ]
        )
        rows = conn.execute(
            """SELECT m.*,s.primary_entity,s.macro_domain,s.familiarity_score,s.life_domain,s.geo_state,s.geo_anchor,s.predicate_family,s.primary_entity_type
          FROM market_atoms m LEFT JOIN atom_semantics s ON s.atom_id=m.atom_id
          WHERE m.book_valid AND m.taste_valid AND NOT m.is_sealed_eval
          AND m.cv_fold BETWEEN 0 AND 4 AND m.event_linked=0
          AND m.story_cluster_id <> '' AND m.story_cluster_id NOT IN (SELECT value FROM json_each(?))
          AND m.atom_kind IN ('binary_market','field_market')""",
            (json.dumps([x for x in seen_clusters if x]),),
        )
        atom_map = {
            a["atom_id"]: dict(a, exposure_component=components[a["story_cluster_id"]])
            for a in rows
            if a["story_cluster_id"] not in seen_clusters
        }
        from .card_faces import from_market, leg_index, combo_face

        legs = leg_index(conn, seen_clusters)
        for aid, source in list(atom_map.items()):
            try:
                source["face"] = from_market(source, legs)
            except ValueError:
                del atom_map[aid]
        for name in single_models:
            coverage = {_item_atom_id(r) for r in single_rankings.get(name, [])}
            atom_map = {k: v for k, v in atom_map.items() if k in coverage}

        if trial:
            allowed = trial.prepare(
                ((k, [a]) for k, a in atom_map.items()), combo=False
            )
            atom_map = {k: v for k, v in atom_map.items() if k in allowed}

        rng1 = random.Random(SEED_BATCH_1)
        rng2 = random.Random(SEED_BATCH_2)

        b1_selected, _ = _select_batch_1_singles(
            single_rankings, atom_map, rng1, fixed_baseline=fixed_baseline
        )
        if 1 in evaluated:
            b1_selected = []
        taken_clusters = {x["atom"]["exposure_component"] for x in b1_selected}
        taken_subjects = {t for x in b1_selected for t in subject_tokens(x["atom"])}
        all_atoms = [
            a
            for a in all_atoms
            if components[a["story_cluster_id"]] not in taken_clusters
            and not taken_subjects & subject_tokens(a)
        ]
        if trial and trial.screen:
            from .competitive import screen_member

            all_atoms = [
                dict(a, _screen_cluster=cluster)
                for a in all_atoms
                if (cluster := screen_member(a, trial.screen))
                and ("entity_cluster:" + cluster) not in taken_subjects
            ]
        for a in all_atoms:
            a["exposure_component"] = components[a["story_cluster_id"]]
        if trial:
            crypto = {
                r[0]
                for r in conn.execute(
                    "SELECT atom_id FROM market_atoms WHERE is_crypto=1"
                )
            }
            for a in all_atoms:
                a["is_crypto"] = int(a["atom_id"] in crypto)
        by_id = {a["atom_id"]: a for a in all_atoms}
        combo_faces = {}
        for c in [*combo_candidates, *(control_combo_candidates or [])]:
            if all(k in by_id for k in c.atom_ids):
                try:
                    combo_faces[c.combo_id] = combo_face(
                        c.prompt, c.titles, [by_id[k] for k in c.atom_ids]
                    )
                except ValueError:
                    continue
        combo_candidates = [c for c in combo_candidates if c.combo_id in combo_faces]
        control_combo_candidates = [
            c for c in (control_combo_candidates or []) if c.combo_id in combo_faces
        ]
        if trial:
            pool = [*combo_candidates, *control_combo_candidates]
            allowed = trial.prepare(
                ((c.combo_id, [by_id[k] for k in c.atom_ids]) for c in pool), combo=True
            )
            combo_candidates = [c for c in combo_candidates if c.combo_id in allowed]
            control_combo_candidates = [
                c for c in control_combo_candidates if c.combo_id in allowed
            ]
        b2_selected = _select_batch_2_combos(
            combo_candidates,
            control_combo_candidates,
            all_atoms,
            rng2,
            require_verified=require_verified,
            fresh_pairs=trial is not None,
            trial=trial,
        )

        if 2 in evaluated:
            b2_selected = []

        # Deterministically shuffle both decks before assigning blind positions
        rng1.shuffle(b1_selected)
        rng2.shuffle(b2_selected)

        rank_idx = _build_ranking_index(single_rankings)

        # Preserve earlier proposal schemas. Numeric zeros alone cannot
        # recover whether the original Discover input was absent or blocked.
        previous_singles = _get(conn, "proposal:" + single_id)
        recorded_inputs = {
            c["target_key"] for c in previous_singles or () if "b1_input_v1" in c
        }
        b1_blind_cards: list[dict[str, Any]] = []
        b1_key_entries: list[dict[str, Any]] = []
        for pos, item in enumerate(b1_selected, start=1):
            aid = item["atom_id"]
            a = item["atom"]
            b1_source = rank_idx["B1_Discover_Incumbent"][aid][1].get("b1_input_v1")
            if previous_singles is not None and aid not in recorded_inputs:
                b1_source = None
            if b1_source is not None:
                from .single_engine import B1_Discover_Incumbent, MarketItem

                expected = B1_Discover_Incumbent.input_state(MarketItem.from_mapping(a))
                if sha256_json(b1_source) != sha256_json(expected):
                    raise ValueError("changed Discover input state")
            card_id = f"B1-{pos:02d}"
            title_safe = str(a.get("raw_title") or "")
            context_safe = a["face"]["category"]
            if "%" in context_safe:
                raise ValueError("unexpected quote in category")
            b1_blind_cards.append(
                {
                    "card_id": card_id,
                    "position": pos,
                    "target_kind": "single_atom",
                    "prompt": title_safe,
                    "context_line": context_safe,
                    "face": a["face"],
                    "grade_buttons": ["great", "keep", "dull", "fix", "drop"],
                }
            )
            b1_key_entries.append(
                {
                    "card_id": card_id,
                    "position": pos,
                    "atom_id": aid,
                    **({"b1_input_v1": b1_source} if b1_source is not None else {}),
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
                    "rank_e1": rank_idx.get("E1_SingleStack", {}).get(aid, (None, {}))[
                        0
                    ],
                    "rank_b1": rank_idx.get("B1_Discover_Incumbent", {}).get(
                        aid, (None, {})
                    )[0],
                    "rank_b2": rank_idx.get("B2_FunRank_Hashed", {}).get(
                        aid, (None, {})
                    )[0],
                    "rank_b0": rank_idx.get("B0_Random", {}).get(aid, (None, {}))[0],
                }
            )

        b2_blind_cards: list[dict[str, Any]] = []
        b2_key_entries: list[dict[str, Any]] = []
        for pos, item in enumerate(b2_selected, start=1):
            c: ComboCandidate = item["candidate"]
            card_id = f"B2-{pos:02d}"
            face = combo_faces.get(c.combo_id) or combo_face(
                c.prompt, c.titles, [by_id[k] for k in c.atom_ids]
            )
            b2_blind_cards.append(
                {
                    "card_id": card_id,
                    "position": pos,
                    "target_kind": "combination",
                    "prompt": c.prompt,
                    "member_titles": list(c.titles),
                    "face": face,
                    "grade_buttons": ["great", "keep", "dull", "fix", "drop"],
                }
            )
            b2_key_entries.append(
                {
                    "card_id": card_id,
                    "position": pos,
                    "combo_id": c.combo_id,
                    "match": item["match"],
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

        if b2_key_entries:
            from .combo_audit import bind_member_test, member_commitment

            previous = _get(conn, "proposal:" + BATCH_2_ID)
            e1 = rank_idx.get("E1_SingleStack", {})
            expected_members = member_commitment(b2_key_entries, e1=e1, previous=previous)

        if trial:
            trial.bind(b1_key_entries, False)
            trial.bind(b2_key_entries, True)

        # An earlier locked proposal always retains its original schema.
        # No shadow predictions are reconstructed after first exposure.
        if b2_key_entries:
            bind_member_test(b2_key_entries, e1, previous=previous)
            if member_commitment(b2_key_entries) != expected_members:
                raise ValueError("changed member comparison source")

        if trial and b2_key_entries:
            trial.verify_pair_sources(b2_key_entries, fresh_evidence)

        b1_manifest_sha = sha256_json(
            {"batch_id": single_id, "seed": SEED_BATCH_1, "cards": b1_blind_cards}
        )
        b2_manifest_sha = sha256_json(
            {"batch_id": BATCH_2_ID, "seed": SEED_BATCH_2, "cards": b2_blind_cards}
        )

        # Log pre-grade prospective_predictions rows for ALL active models
        pred_rows: list[tuple[Any, ...]] = []
        for model_id in single_models:
            m_map = rank_idx.get(model_id, {})
            for entry in b1_key_entries:
                aid = entry["atom_id"]
                rank_val, row = m_map[aid]
                util = float(row.get("utility_score", row.get("score")))
                p_play = row.get("p_playable")
                p_great = row.get("p_great")
                pred_grade = row.get("predicted_grade")
                pred_id = sha256_text(f"{single_id}|{model_id}|{aid}")[:24]
                pred_rows.append(
                    (
                        pred_id,
                        single_id,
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
        combo_rank_map = {
            e["combo_id"]: i for i, e in enumerate(b2_sorted_by_score, start=1)
        }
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

        # Never lock an underfilled study. Tier 2 can finish independently of
        # singles, and a completed singles study must survive the later refit.
        pending = {}
        publish = []
        logged = 0
        for i, batch, entries, cards in (
            (1, single_id, b1_key_entries, b1_blind_cards),
            (2, BATCH_2_ID, b2_key_entries, b2_blind_cards),
        ):
            if i == 2 and fixed_baseline:
                continue
            if i in evaluated:
                pending[f"batch_{i}"] = {
                    "status": "evaluated",
                    "count": len(_get(conn, _study(i))["cards"]),
                }
                continue
            arms = dict(Counter(e["acquisition_arm"] for e in entries))
            if len(cards) != 50 or (
                i == 1 and arms.get("random_control") != (20 if fixed_baseline else 6)
            ):
                pending[f"batch_{i}"] = {
                    "status": "underfilled",
                    "count": len(cards),
                    "arm_counts": arms,
                }
                continue
            original = conn.execute(
                "SELECT * FROM prospective_predictions WHERE batch_id=? ORDER BY prediction_id",
                (batch,),
            ).fetchall()
            stamp = original[0]["frozen_at"] if original else frozen_at
            rows = sorted(row for row in pred_rows if row[1] == batch)
            digest = sha256_json(
                [entries, stamp, [list(row[:3] + row[4:]) for row in rows]]
            )
            rows = [row[:3] + (stamp, digest) + row[5:] for row in rows]
            if original:
                if [tuple(row) for row in original] != rows:
                    raise ValueError(
                        "incompatible earlier proposal; preserve its forecasts"
                    )
            else:
                conn.executemany(
                    "INSERT INTO prospective_predictions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    rows,
                )
                logged += len(rows)
            if trial and trial.screen:
                _put(
                    conn,
                    "exposure_partition:" + trial.partition_sha256,
                    trial.partition,
                    stamp,
                )
            proposal = record_proposal(conn, batch, entries, cards, stamp)
            if not fixed_baseline and not original:
                # Transactional recovery after a crash between commit and file publication.
                # Never retrofit new predictions or rendering fields onto old proposals.
                _put(
                    conn,
                    "first_inputs:" + batch,
                    {"entries": entries, "cards": cards},
                    stamp,
                )
            publish.append((i, batch, entries, cards, arms, stamp, digest, proposal))
        if not fixed_baseline:
            from .checkpoints import bind_publication

            bind_publication(
                conn, "propose-fresh" if trial is not None else "propose",
                {f"batch_{item[0]}": item[6] for item in publish}, pending
            )
        conn.commit()
    finally:
        conn.close()

    result = {"predictions_logged": logged, **pending}
    return _publish(out_dir, result, publish, fixed_baseline)


def resume_proposal(conn, out_dir, batch):
    """Recover committed proposal artifacts without refitting, rescoring or redrawing."""
    from .checkpoints import recover_publication
    from .prospective import _get, _study, record_proposal

    _ensure_outside_git_repo(out_dir)
    if batch not in (1, 2) or _get(conn, _study(batch)):
        raise ValueError("expected a pre-offer proposal")
    name, seed = (
        (BATCH_1_ID, SEED_BATCH_1) if batch == 1 else (BATCH_2_ID, SEED_BATCH_2)
    )
    original = _get(conn, "first_inputs:" + name)
    if not original or not _get(conn, "proposal:" + name):
        raise ValueError("original proposal inputs unavailable")
    cards, entries = original["cards"], original["entries"]
    rows = [
        tuple(row)
        for row in conn.execute(
            "SELECT * FROM prospective_predictions WHERE batch_id=? ORDER BY prediction_id",
            (name,),
        )
    ]
    if len(cards) != 50 or len(entries) != 50 or not rows:
        raise ValueError("incomplete proposal")
    stamp = rows[0][3]
    manifest = sha256_json({"batch_id": name, "seed": seed, "cards": cards})
    digest = sha256_json(
        [entries, stamp, [list(r[:3]) + [manifest] + list(r[5:]) for r in rows]]
    )
    if any(r[3] != stamp or r[4] != digest for r in rows):
        raise ValueError("changed first proposal")
    proposal = record_proposal(conn, name, entries, cards, stamp)
    arms = dict(Counter(e["acquisition_arm"] for e in entries))
    restored = (batch, name, entries, cards, arms, stamp, digest, proposal)
    result = _publish(out_dir, {"predictions_logged": 0}, [restored], False)
    stage_name = "propose-fresh" if "fresh_v1" in entries[0] else "propose"
    recover_publication(conn, stage_name, batch, result)
    return result


def _publish(out_dir, result, publish, fixed_baseline):
    for i, batch, entries, cards, arms, stamp, digest, proposal in publish:
        name, seed, render = (
            ("singles", SEED_BATCH_1, _render_batch_1_preview_md)
            if i == 1
            else ("combos", SEED_BATCH_2, _render_batch_2_preview_md)
        )
        prefix = COLD_ID if fixed_baseline else f"proposal_batch_{i}_{name}"
        blind_path = out_dir / f"{prefix}_blind_deck.json"
        key_path = out_dir / f"{prefix}_private_key.json"
        preview_path = out_dir / (
            f"{COLD_ID}.md" if fixed_baseline else f"proposal_BATCH_{i}_PREVIEW.md"
        )
        info = {
            "batch_id": batch,
            "frozen_at": stamp,
            "manifest_sha256": digest,
            "count": len(cards),
        }
        _write_once(
            blind_path,
            json.dumps({**info, "cards": cards}, indent=2, ensure_ascii=False),
        )
        _write_once(
            key_path,
            json.dumps(
                {
                    **info,
                    "shuffle_seed": seed,
                    "proposal_sha256": proposal,
                    "entries": entries,
                },
                indent=2,
                ensure_ascii=False,
            ),
        )
        _write_once(
            preview_path,
            (
                render(entries, digest, seed, COLD_ID)
                if fixed_baseline
                else render(entries, digest, seed)
            ),
        )
        result[f"batch_{i}"] = {
            **info,
            "status": "cold_preview" if fixed_baseline else "proposed",
            "arm_counts": arms,
            "blind_deck_path": str(blind_path),
            "private_key_path": str(key_path),
            "preview_path": str(preview_path),
        }
        if i == 2:
            result["batch_2"]["generator_counts"] = dict(
                Counter(e["generator"] for e in entries)
            )
    return result
