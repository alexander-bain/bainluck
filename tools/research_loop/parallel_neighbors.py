"""Retrieve a parallel lineup using proposition text alone within a typed cohort."""

from __future__ import annotations

import heapq
import math

from .single_engine import _fun_rank_embedding


def rerank(shortlist, dense, lexical):
    """Break equal sums by the original nearest-neighbor order."""
    return sorted(shortlist, key=lambda j: -(float(dense[j]) + lexical[j]))


def _shortlists(rows, size):
    try:
        import numpy as np
    except ModuleNotFoundError as exc:
        if exc.name != "numpy":
            raise
        # Backend-only readers. Keep one score row and preserve atom order on ties.
        unit = []
        for row in rows:
            vector = row["_vector"]
            norm = math.hypot(*vector)
            if not math.isfinite(norm) or norm == 0:
                raise ValueError("Invalid embedding")
            unit.append([x / norm for x in vector])
        for i, u in enumerate(unit):
            scores = {
                j: math.fsum(x * y for x, y in zip(u, v, strict=True))
                for j, v in enumerate(unit)
                if i != j
            }
            yield i, scores, heapq.nlargest(size, scores, key=scores.__getitem__)
        return

    vectors = np.asarray([x["_vector"] for x in rows], dtype=np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.all(np.isfinite(norms)) or np.any(norms == 0):
        raise ValueError("Invalid embedding")
    vectors /= norms
    for offset in range(0, len(rows), 64):
        for i, scores in enumerate(vectors[offset : offset + 64] @ vectors.T, offset):
            scores[i] = -np.inf
            cutoff = np.partition(scores, -size)[-size]
            top = np.flatnonzero(scores >= cutoff)
            nearest = top[np.argsort(-scores[top], kind="stable")[:size]]
            yield i, scores, nearest


def parallel_neighbors(bucket):
    """Five nearest propositions per anchor. Never form a catalog square matrix."""
    rows = sorted(bucket, key=lambda row: row["atom_id"])
    if len(rows) < 2:
        return
    text = [_fun_rank_embedding(x["canonical_proposition"]) for x in rows]
    for i, scores, nearest in _shortlists(rows, min(len(rows) - 1, 5)):
        word = {
            j: sum(w * text[j].get(t, 0.0) for t, w in text[i].items())
            for j in nearest
        }
        yield rows[i], [rows[j] for j in rerank(nearest, scores, word)]
