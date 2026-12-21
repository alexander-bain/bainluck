"""Blind catalog test for finding parallel markets using text alone.

Source-defined families are a structural reference only. The audit never reads
grades, predicts human taste or promotes a candidate to a deck. Every arm gets
the same unlinked development items, one per threshold ladder and twin.
"""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict

from .parallel_neighbors import rerank
from .schema import sha256_text
from .single_engine import _fun_rank_embedding, _sha256_hex, fetch_catalog_atoms


def _compare(left, right):
    wins = sum(a and not b for a, b in zip(left, right))
    losses = sum(b and not a for a, b in zip(left, right))
    return {"wins": wins, "losses": losses, "net": wins - losses}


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
    # Stable position, never grade or source order, breaks score ties.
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
            dense_order = np.argsort(-vector, kind="stable")
            blend = word + vector
            # Keep the dense shortlist intact. Rerank only these candidates
            # using the same equal-weight score. Preserve all ranks below k.
            reranked = dense_order.copy()
            reranked[:k] = rerank(dense_order[:k], vector, word)
            # Experimental only. Discount generic neighbors which appear
            # close to many titles. Do not change production retrieval.
            top = dense_order[:k]
            adjusted = 2 * vector[top] + word[top] - 0.5 * neighbor_mean(top)
            local = dense_order.copy()
            local[:k] = top[np.argsort(-adjusted, kind="stable")]
            for name, order in (
                ("hashed", np.argsort(-word, kind="stable")),
                ("dense", dense_order),
                ("equal_blend", np.argsort(-blend, kind="stable")),
                ("dense_then_blend", reranked),
                ("local_density", local),
            ):
                rank = next(pos for pos, j in enumerate(order, 1) if j in truth)
                first[name].append(rank == 1)
                hits[name].append(rank <= k)
                rr[name].append(1 / rank)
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
        "arms": {
            name: {
                "hits": sum(v),
                "first": sum(first[name]),
                "hit_rate": sum(v) / len(v),
                "mrr": sum(rr[name]) / len(v),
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
