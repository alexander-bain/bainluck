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
    wins = sum(a and not b for a, b in zip(left, right))
    losses = sum(b and not a for a, b in zip(left, right))
    return {"wins": wins, "losses": losses, "net": wins - losses}


def family_retrieval(conn: sqlite3.Connection, *, k: int = 5) -> dict:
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
    targets = [(v[0], set(v[1:])) for v in labels.values() if len(v) >= 2]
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
    hits, rr = defaultdict(list), defaultdict(list)
    # Neither the family, the story identifier nor any entity tags enter the score.
    for offset in range(0, len(targets), 64):
        part = targets[offset : offset + 64]
        queries = [i for i, _ in part]
        text = (lex[queries] @ lex.T).toarray()
        semantic = dense[queries] @ dense.T
        for name, sims in (
            ("hashed", text),
            ("dense", semantic),
            ("equal_blend", text + semantic),
        ):
            for (i, truth), sim in zip(part, sims):
                sim[i] = -np.inf
                order = np.argsort(-sim, kind="stable")
                rank = next(pos for pos, j in enumerate(order, 1) if j in truth)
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
                "hit_rate": sum(v) / len(v),
                "mrr": sum(rr[name]) / len(v),
            }
            for name, v in hits.items()
        },
        "blend_vs_hashed": _compare(hits["equal_blend"], hits["hashed"]),
        "dense_vs_hashed": _compare(hits["dense"], hits["hashed"]),
    }
