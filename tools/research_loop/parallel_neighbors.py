"""Retrieve a parallel lineup using proposition text alone within a typed cohort."""

from __future__ import annotations

from .single_engine import _fun_rank_embedding


def rerank(shortlist, dense, lexical):
    """Break equal sums by the original nearest-neighbor order."""
    return sorted(shortlist, key=lambda j: -(float(dense[j]) + lexical[j]))


def parallel_neighbors(bucket):
    """Five nearest propositions per anchor. Never form a catalog square matrix."""
    import numpy as np

    rows = sorted(bucket, key=lambda row: row["atom_id"])
    if len(rows) < 2:
        return
    text = [_fun_rank_embedding(x["canonical_proposition"]) for x in rows]
    vectors = np.asarray([x["_vector"] for x in rows], dtype=np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.all(np.isfinite(norms)) or np.any(norms == 0):
        raise ValueError("Invalid embedding")
    vectors /= norms
    size = min(len(rows) - 1, 5)
    for offset in range(0, len(rows), 64):
        for i, scores in enumerate(vectors[offset : offset + 64] @ vectors.T, offset):
            scores[i] = -np.inf
            cutoff = np.partition(scores, -size)[-size]
            top = np.flatnonzero(scores >= cutoff)
            nearest = top[np.argsort(-scores[top], kind="stable")[:size]]
            word = {
                j: sum(w * text[j].get(t, 0.0) for t, w in text[i].items())
                for j in nearest
            }
            yield rows[i], [rows[j] for j in rerank(nearest, scores, word)]
