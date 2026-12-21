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
    conn: sqlite3.Connection, *, k: int = 5, alternate: bool = False
) -> dict:
    """Score one fixed anchor per parent event. Hide family membership from ranking."""
    import numpy as np
    from scipy import sparse

    if k < 1:
        raise ValueError("Positive cutoff required")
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
    # A full *development* slice is useful even before the last field legs
    # are ready. Never silently drop a missing vector or mix embedding models.
    if candidates and not any(x.embedding_f32 for x in candidates):
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='tier1_work'"
        ).fetchone():
            for item in candidates:
                record = conn.execute(
                    "SELECT embedding FROM tier1_work WHERE key=?",
                    (sha256_text(item.canonical_proposition),),
                ).fetchone()
                if record and record[0] and len(record[0]) == 768 * 4:
                    item.embedding_f32 = record[0]
    if any(not x.embedding_f32 for x in candidates):
        return {"status": "pending_embeddings", "pool": len(candidates)}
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
            for name, order in (
                ("hashed", np.argsort(-word, kind="stable")),
                ("dense", dense_order),
                ("equal_blend", np.argsort(-blend, kind="stable")),
                ("dense_then_blend", reranked),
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
        "rerank_vs_dense_first": _compare(first["dense_then_blend"], first["dense"]),
        "rerank_vs_hashed_first": _compare(first["dense_then_blend"], first["hashed"]),
        "blend_vs_hashed": _compare(hits["equal_blend"], hits["hashed"]),
        "dense_vs_hashed": _compare(hits["dense"], hits["hashed"]),
    }


def parallel_supply(conn: sqlite3.Connection) -> dict:
    """Compare Stage 0 supply only. No paid verification or promotion of partial inputs."""
    from collections import Counter
    from . import combo_engine as engine
    from .semantics import _panel_pool, _panel_rows, _panel_state

    state, by_title = _panel_state(conn)
    pool = _panel_pool(conn, by_title)
    ready = {
        key
        for (key,) in conn.execute(
            """SELECT key FROM tier1_work WHERE embedding IS NOT NULL
            AND traits IS NOT NULL AND frame IS NOT NULL"""
        )
    }
    keys = sorted(
        (a for a, (title, *_) in pool.items() if sha256_text(title) in ready),
        key=sha256_text,
    )
    rows = _panel_rows(conn, keys, set(state["admitted_fields"]))
    atoms = engine._pick_representative_per_twin(engine._frame_pool(rows))
    report = {
        "evidence": "stage0_supply_only",
        "development": len(pool),
        "covered": len(keys),
        "usable": len(atoms),
        "arms": {},
    }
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
