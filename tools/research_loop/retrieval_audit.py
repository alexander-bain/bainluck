"""Blind catalog test for finding parallel markets using text alone.

Source-defined families are a structural reference only. The audit never reads
grades, predicts human taste or promotes a candidate to a deck. Every arm gets
the same unlinked development items, one per threshold ladder and twin.
"""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict

from .schema import sha256_text
from .single_engine import _fun_rank_embedding, _sha256_hex, fetch_catalog_atoms


def _compare(left, right):
    wins = sum(a > b for a, b in zip(left, right, strict=True))
    losses = sum(b > a for a, b in zip(left, right, strict=True))
    return {"wins": wins, "losses": losses, "net": wins - losses}


def _credit(scores, relevant, k, *, reranked=None):
    """Expected first hit, hit at k and reciprocal rank under uniform ties.

    If a dense tie crosses k, a fixed-size reranking shortlist would depend
    on the ID order. The caller retains the dense tie for that query.
    """
    import numpy as np

    target = scores[list(relevant)]
    best = target.max()
    ahead = int(np.count_nonzero(scores > best))
    size = int(np.count_nonzero(scores == best))
    good = int(np.count_nonzero(target == best))
    if reranked is not None and ahead < k:
        # A fully determined shortlist. No candidate below k can outrank
        # a shortlisted sibling, even if its lexical score would be higher.
        top, values = reranked
        mask = np.asarray([i in relevant for i in top])
        return _credit(values, np.flatnonzero(mask), k)
    first = good / size if ahead == 0 else 0.0
    draws = min(size, max(0, k - ahead))
    hit = 1 - math.comb(size - good, draws) / math.comb(size, draws)
    # Probability that the first sibling occupies each rank in the tie.
    survival = 1.0
    rr = 0.0
    for offset in range(size - good + 1):
        probability = survival * good / (size - offset)
        rr += probability / (ahead + offset + 1)
        survival -= probability
    return first, hit, rr, size > 1


def family_retrieval(
    conn: sqlite3.Connection,
    *,
    k: int = 5,
    alternate: bool = False,
    dev_partition: int | None = None,
) -> dict:
    """Score one fixed anchor per parent event. Hide family membership from ranking."""
    import numpy as np
    from scipy import sparse

    if k < 1:
        raise ValueError("Positive cutoff required")
    if dev_partition not in (None, 0, 1):
        raise ValueError("Unknown development partition")
    candidates = sorted(
        (
            x
            for x in fetch_catalog_atoms(conn)
            if x.atom_kind in ("binary_market", "field_market")
            and not x.event_linked
            and x.story_cluster_id
            and x.cv_fold in range(5)
        ),
        key=lambda x: _sha256_hex("family-audit-v1/" + x.atom_id),
    )
    from .gemini_adapter import SLOT_MODEL
    from .semantics import _VERSION, _panel_state

    pending = {"status": "pending_embeddings", "pool": len(candidates)}
    if not candidates:
        return {"status": "insufficient_data", "families": 0, "pool": 0}
    versions = {x.model_version for x in candidates}
    if len(versions) != 1:
        return pending
    version = versions.pop()
    if version == "det_frame_v1" or not any(x.embedding_f32 for x in candidates):
        # Sparse publication may have retained a non-vector model tag on
        # preexisting frames. Establish provenance against a single versioned
        # checkpoint, never by trusting the length of a cached blob.
        if (
            conn is None
            or not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='tier1_work'"
            ).fetchone()
        ):
            return pending
        _, by_title = _panel_state(conn)
        for item in candidates:
            title = item.canonical_proposition
            if item.atom_id not in by_title.get(title, ()):
                return pending
            record = conn.execute(
                "SELECT embedding FROM tier1_work WHERE key=?", (sha256_text(title),)
            ).fetchone()
            if not record or (item.embedding_f32 and item.embedding_f32 != record[0]):
                return pending
            item.embedding_f32 = record[0]
    elif version not in {"embedding-only:embedding001-v1", _VERSION + ":" + SLOT_MODEL}:
        return pending
    if any(len(x.embedding_f32 or b"") != 768 * 4 for x in candidates):
        return pending
    rows, twins, ladders, titles = [], set(), set(), set()
    for x in candidates:
        twin, ladder, title = (
            x.twin_equivalence_id or x.atom_id,
            x.entailment_group_id or x.atom_id,
            x.normalized_title(),
        )
        if not title or twin in twins or ladder in ladders or title in titles:
            continue
        rows.append(x)
        twins.add(twin)
        ladders.add(ladder)
        titles.add(title)
    # Pick one anchor per family. Never resolve a score tie by its position.
    labels = defaultdict(list)
    for i, x in enumerate(rows):
        if x.parent_group_id:
            labels[x.source, x.parent_group_id].append(i)
    idx = int(alternate)
    targets = [(v[idx], set(v) - {v[idx]}) for v in labels.values() if len(v) >= 2]
    if dev_partition is not None:
        # Split anchors, not searchable rows. Keep each family on the same
        # side even if the alternate anchor is requested.
        targets = [
            (i, truth)
            for i, truth in targets
            if int(_sha256_hex("dev-split/" + rows[min(truth | {i})].atom_id)[0], 16)
            % 2
            == dev_partition
        ]
    if not targets or len(rows) <= k:
        return {
            "status": "insufficient_data",
            "families": len(targets),
            "pool": len(rows),
        }
    dense = np.stack([np.frombuffer(x.embedding_f32, dtype="<f4") for x in rows])
    norms = np.linalg.norm(dense, axis=1, keepdims=True)
    if not np.all(np.isfinite(norms)) or np.any(norms == 0):
        raise ValueError("Invalid embedding")
    dense /= norms
    indices, weights, ptr = [], [], [0]
    for row in rows:
        for bucket, weight in _fun_rank_embedding(row.canonical_proposition).items():
            indices.append(int(bucket))
            weights.append(weight)
        ptr.append(len(indices))
    lex = sparse.csr_matrix((weights, indices, ptr), shape=(len(rows), 8192))
    hits, rr, first = defaultdict(list), defaultdict(list), defaultdict(list)
    # Candidate local density is a text-only statistic. Estimate on demand
    # for the shortlist and cache scalars, never a catalog-square matrix.
    density = {}
    ties = defaultdict(int)
    boundary_ties = 0

    def neighbor_mean(top):
        pending = [j for j in top if j not in density]
        width = min(5, len(rows) - 1)
        for start in range(0, len(pending), 64):
            indices = pending[start : start + 64]
            combined = dense[indices] @ dense.T + (lex[indices] @ lex.T).toarray()
            combined[np.arange(len(indices)), indices] = -np.inf
            nearest = np.partition(combined, -width, axis=1)[:, -width:]
            density.update(zip(indices, nearest.mean(axis=1), strict=True))
        return np.asarray([density[j] for j in top])

    # Neither the family, the story identifier nor any entity tags enter the score.
    for offset in range(0, len(targets), 64):
        part = targets[offset : offset + 64]
        queries = [i for i, _ in part]
        text = (lex[queries] @ lex.T).toarray()
        semantic = dense[queries] @ dense.T
        for (i, truth), word, vector in zip(part, text, semantic, strict=True):
            vector[i] = word[i] = -np.inf
            blend = word + vector
            order = np.argsort(-vector, kind="stable")
            crossing = vector[order[k - 1]] == vector[order[k]]
            boundary_ties += int(crossing)
            top = order[:k]
            hybrid = local = None
            if not crossing:
                hybrid = (top, blend[top])
                local = (top, 2 * vector[top] + word[top] - 0.5 * neighbor_mean(top))
            for name, scores, shortlist in (
                ("hashed", word, None),
                ("dense", vector, None),
                ("equal_blend", blend, None),
                ("dense_then_blend", vector, hybrid),
                ("local_density", vector, local),
            ):
                one, hit, reciprocal, tied = _credit(
                    scores, truth, k, reranked=shortlist
                )
                first[name].append(one)
                hits[name].append(hit)
                rr[name].append(reciprocal)
                ties[name] += int(tied)
    expected = sum(
        1 - math.comb(len(rows) - 1 - len(rest), k) / math.comb(len(rows) - 1, k)
        for _, rest in targets
    )
    return {
        "status": "complete",
        "evidence": "source_family_retrieval_only",
        "families": len(targets),
        "pool": len(rows),
        "k": k,
        "expected_random_hits": expected,
        "boundary_ties": boundary_ties,
        "tie_policy": "uniform_credit_dense_at_ambiguous_boundary",
        "arms": {
            name: {
                "tied_queries": ties[name],
                "hits": math.fsum(v),
                "first": math.fsum(first[name]),
                "hit_rate": math.fsum(v) / len(v),
                "mrr": math.fsum(rr[name]) / len(v),
            }
            for name, v in hits.items()
        },
        "dev_partition": dev_partition,
        "local_vs_rerank_first": _compare(
            first["local_density"], first["dense_then_blend"]
        ),
        "rerank_vs_dense_first": _compare(first["dense_then_blend"], first["dense"]),
        "rerank_vs_hashed_first": _compare(first["dense_then_blend"], first["hashed"]),
        "blend_vs_hashed": _compare(hits["equal_blend"], hits["hashed"]),
        "dense_vs_hashed": _compare(hits["dense"], hits["hashed"]),
    }


def _covered_inputs(conn):
    from . import combo_engine as engine
    from .semantics import _panel_pool, _panel_rows, _panel_state

    state, by_title = _panel_state(conn)
    pool = _panel_pool(conn, by_title, require_embedding=False)
    vector_keys = {
        row[0]
        for row in conn.execute(
            "SELECT key FROM tier1_work WHERE length(embedding)=3072"
        )
    }
    with_embedding = {
        a for a, (title, *_) in pool.items() if sha256_text(title) in vector_keys
    }
    ready = {
        key
        for (key,) in conn.execute(
            """SELECT key FROM tier1_work WHERE embedding IS NOT NULL
            AND traits IS NOT NULL AND frame IS NOT NULL"""
        )
    }
    keys = sorted(
        (a for a in with_embedding if sha256_text(pool[a][0]) in ready),
        key=sha256_text,
    )
    rows = _panel_rows(conn, keys, set(state["admitted_fields"])) if keys else []
    atoms = engine._pick_representative_per_twin(engine._frame_pool(rows))
    return atoms, {
        "evidence": "stage0_supply_only",
        "development": len(pool),
        "with_embedding": len(with_embedding),
        "covered": len(keys),
        "usable": len(atoms),
    }


def parallel_supply(conn: sqlite3.Connection) -> dict:
    """Compare Stage 0 supply only. No paid verification or promotion of partial inputs."""
    from collections import Counter

    from . import combo_engine as engine

    atoms, report = _covered_inputs(conn)
    report["arms"] = {}
    for name, hybrid in (("probability_window", False), ("extended", True)):
        proposals = [
            q
            for q in engine._frame_candidates(atoms, None, [], hybrid=hybrid)
            if q.generator.startswith("G1")
        ]
        shapes = Counter(len(c.atom_ids) for c in proposals)
        report["arms"][name] = {
            "proposals": len(proposals),
            "pairs": shapes[2],
            "sets": sum(shapes[k] for k in (3, 4, 5)),
            "by_size": dict(sorted(shapes.items())),
            "distinct_ingredients": len({a for c in proposals for a in c.atom_ids}),
        }
    return report


def study_supply(conn: sqlite3.Connection) -> dict:
    """Estimate quota coverage, never return or verify an offerable deck."""
    import random
    from collections import Counter

    from . import combo_engine as engine
    from .split_guard import story_components
    from .stage_batches import _select_batch_2_combos

    atoms, report = _covered_inputs(conn)
    if not atoms:
        return report
    _, roots = story_components(conn)
    for atom in atoms:
        atom["exposure_component"] = roots[atom["story_cluster_id"]]
    limit = engine._available_slots(conn, atoms[0]["snapshot_id"], 0)
    shortlist = engine._shortlist_atoms(atoms, limit, 0)
    slate = _select_batch_2_combos(
        shortlist, [], atoms, random.Random(472), require_verified=True
    )
    ingredients = [k for c in shortlist for k in c.atom_ids]
    return {
        **report,
        "limit": limit,
        "shortlisted": len(shortlist),
        "ingredient_repeats": len(ingredients) - len(set(ingredients)),
        "fitted": len(slate),
        "arms": dict(Counter(row["acquisition_arm"] for row in slate)),
        "by_size": dict(Counter(len(row["candidate"].atom_ids) for row in slate)),
    }


def _nested_pairs(shortlist, available):
    """Shadow pairs-only path. Use at most one existing pair per dropped set."""
    from itertools import combinations

    for card in shortlist:
        if len(card.atom_ids) == 2:
            yield card
            continue
        options = [
            available[key]
            for pair in combinations(card.atom_ids, 2)
            if (key := (card.generator, frozenset(pair))) in available
        ]
        if options:
            yield min(options, key=lambda c: (-c.score, -c.w1_score, c.combo_id))


def _pair_supply(atoms, shortlist, available):
    """Provisional quota coverage only. No evidence of freshness, taste or verification."""
    import random
    from collections import Counter

    from .fresh_trial import PAIR_QUOTAS
    from .stage_batches import _select_batch_2_combos

    def draw(cards):
        rows = _select_batch_2_combos(
            cards,
            [],
            atoms,
            random.Random(472),
            require_verified=True,
            fresh_pairs=True,
        )
        picks = {r["candidate"].combo_id for r in rows if not r["match"]}
        controls = {
            (r["candidate"].combo_id, r["match"]["anchor"], r["match"]["method"])
            for r in rows
            if r["match"]
        }
        return picks, controls

    base = [c for c in shortlist if len(c.atom_ids) == 2]
    nested = list(_nested_pairs(shortlist, available))
    old, matches = draw(base)
    new, revised = draw(nested)

    def families(cards):
        return Counter(
            "G5" if c.generator.startswith("G5") else c.generator.partition("_")[0]
            for c in cards
        )

    # The pre-cut pool can contain overlapping candidates. It is an upper
    # bound on supply, not a promise of enough disjoint questions.
    generated = families(available.values())
    shortlisted = families(base)
    before = families(c for c in base if c.combo_id in old)
    after = families(c for c in nested if c.combo_id in new)
    return {
        "by_family": {
            name: {
                "quota": quota,
                "before_shortlist": generated[name],
                "shortlisted": shortlisted[name],
                "selected": before[name],
                "selected_with_nested": after[name],
            }
            for name, quota in PAIR_QUOTAS.items()
            if name != "matched_random_control"
        },
        "shortlisted_pairs_including_controls": len(base),
        "larger_sets": len(shortlist) - len(base),
        "additional_pairs": len(nested) - len(base),
        "original_picks": len(old),
        "added": len(new - old),
        "displaced": len(old - new),
        "original_matches": len(matches),
        "matches_added": len(revised - matches),
        "matches_displaced": len(matches - revised),
    }


def _window_comparison(atoms, limit):
    """Paired development replay on one fixed list of eligible frames.

    Isolate the typed window and the lineup tie-break. Compare questions by their
    unordered member identities, separately from matched control draws.
    No method can consume verifier slots or issue a grading assignment.
    """
    import random
    from collections import Counter

    from . import combo_engine as engine
    from .stage_batches import _select_batch_2_combos

    if not 1 <= limit <= 300:
        raise ValueError("No available comparison budget")
    seen = {}
    summary = {}
    controls = {}
    pairs = {}
    for label, refill, lineups, contrast in (
        ("previous", False, False, False),
        ("refill", True, False, False),
        ("fuller", True, True, False),
        ("contrast", True, True, True),
        ("stable", True, True, True),
        ("lexical", True, True, True),
    ):
        candidates = engine._shortlist_atoms(
            atoms,
            limit,
            0,
            refill=refill,
            lineups=lineups,
            contrast=contrast,
            stable=label in ("stable", "lexical"),
            lexical=label == "lexical",
            audit_pairs=pairs if label == "lexical" else None,
        )
        selected = _select_batch_2_combos(
            candidates, [], atoms, random.Random(472), require_verified=True
        )
        direct = [r["candidate"] for r in selected if not r["match"]]
        seen[label] = {tuple(sorted(c.atom_ids)) for c in direct}
        controls[label] = {
            tuple(sorted(r["candidate"].atom_ids)) for r in selected if r["match"]
        }
        summary[label] = {
            "shortlisted": len(candidates),
            "selected": len(selected),
            "matched_controls": len(selected) - len(direct),
            "structured_by_size": dict(Counter(len(c.atom_ids) for c in direct)),
            "operators": dict(Counter(c.generator for c in direct)),
        }
        if label == "lexical":
            summary[label]["pair_only_replay"] = _pair_supply(atoms, candidates, pairs)
    first, second = seen["previous"], seen["refill"]
    return {
        "limit_per_method": limit,
        "shared": len(first & second),
        "previous_only": len(first - second),
        "refill_only": len(second - first),
        "fuller_vs_refill_added": len(seen["fuller"] - second),
        "fuller_vs_refill_removed": len(second - seen["fuller"]),
        "stable_retained": len(seen["stable"] & seen["contrast"]),
        "stable_added": len(seen["stable"] - seen["contrast"]),
        "stable_removed": len(seen["contrast"] - seen["stable"]),
        "stable_controls_retained": len(controls["stable"] & controls["contrast"]),
        "lexical_retained": len(seen["lexical"] & seen["stable"]),
        "lexical_added": len(seen["lexical"] - seen["stable"]),
        "lexical_removed": len(seen["stable"] - seen["lexical"]),
        "lexical_controls_retained": len(controls["lexical"] & controls["stable"]),
        "contrast_vs_fuller_added": len(seen["contrast"] - seen["fuller"]),
        "contrast_vs_fuller_removed": len(seen["fuller"] - seen["contrast"]),
        "methods": summary,
    }


def window_supply(conn: sqlite3.Connection) -> dict:
    """Aggregate retrieval diagnostic. Requires a pinned, read-only snapshot."""
    from .card_faces import _check_outcome_policy
    from .combo_engine import _available_slots
    from .exposure import offer_components

    if not conn.in_transaction:
        raise ValueError("Read all methods in one snapshot")
    if not conn.execute("PRAGMA query_only").fetchone()[0]:
        raise ValueError("Enable query_only on the diagnostic connection")
    _check_outcome_policy(conn)
    atoms, report = _covered_inputs(conn)
    excluded, components = offer_components(conn)
    inputs = [
        dict(a, exposure_component=components[a["story_cluster_id"]])
        for a in atoms
        if a["story_cluster_id"] not in excluded
    ]
    report["after_exposure"] = len(inputs)
    if not inputs:
        return report
    limit = _available_slots(conn, inputs[0]["snapshot_id"], 0)
    if limit <= 0:
        return {**report, "status": "no_slots"}
    return {**report, **_window_comparison(inputs, limit)}
