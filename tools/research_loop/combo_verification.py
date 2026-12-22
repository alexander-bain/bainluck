"""Tier 2. Bind each verdict to its exact Stage 0 input and blind display.

This is a model evidence check only. Even a verified relationship still needs
the independent eligibility, exclusion and owner-inbox checks before assignment.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from .combo_engine import (
    _all_pairs_valid,
    _available_slots,
    _build_candidate,
    _cosine,
    _frame_match,
    _pick_representative_per_twin,
    _semantic_atoms,
)
from .gemini_adapter import GeminiAdapter, SpendCapExceeded
from .schema import ComboCandidate, sha256_json

_MODEL = "gemini-decision-2"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS tier2_verdicts (
    input_sha TEXT PRIMARY KEY, model TEXT NOT NULL, generator TEXT NOT NULL,
    combo_id TEXT NOT NULL, ordered_ids TEXT NOT NULL, display_sha TEXT NOT NULL,
    status TEXT NOT NULL, scores TEXT
)
"""


def _index_members(rows, *, traded_only):
    return {
        a["atom_id"]: a
        for a in _pick_representative_per_twin(rows, traded_only=traded_only)
    }


def _members(conn, development_panel=0, *, traded_only=False):
    conn.row_factory = sqlite3.Row
    rows = _semantic_atoms(conn, development_panel)
    return _index_members(rows, traded_only=traded_only)


def _binding(candidate, atoms, model, *, development_panel=0, traded_only=False):
    """Recompute the canonical card. Never trust a mutable caller's bridge."""
    if not all(aid in atoms for aid in candidate.atom_ids):
        return None
    members = [atoms[aid] for aid in candidate.atom_ids]
    gen = candidate.generator
    if not _frame_match(gen, members) or not _all_pairs_valid(
        members, allow_parallel_same_predicate=gen.startswith("G1")
    ):
        return None
    if gen == "G6_llm_scout" and _cosine(*members) <= 0:
        return None
    expected = _build_candidate(gen, members)
    for field in (
        "combo_id",
        "atom_ids",
        "titles",
        "probabilities",
        "prompt",
        "headline",
        "bridge_reason",
        "context_line",
        "life_domains",
        "entities",
    ):
        if getattr(candidate, field) != getattr(expected, field):
            return None
    display = {"prompt": candidate.prompt, "member_titles": list(candidate.titles)}
    # Source wording, exact unrounded probabilities, admitted slots, embedding,
    # holdout identities and snapshot all invalidate a stale receipt.
    sources = [
        {
            **{k: v for k, v in m.items() if k != "_vector"},
            "embedding_sha": hashlib.sha256(m["_vector"]).hexdigest(),
        }
        for m in members
    ]
    # Bind the representative rule without changing historical receipt hashes.
    version = "tier2-v1" if development_panel else "tier2-relations-v2"
    if traded_only:
        version = "tier2-traded-v1"
    digest = sha256_json(
        [
            version,
            model,
            gen,
            candidate.combo_id,
            sources,
            display,
            candidate.bridge_reason,
            candidate.headline,
            candidate.context_line,
        ]
    )
    return digest, sha256_json(display)


def _local_status(generator):
    if generator.startswith("G5"):
        return "coincidence"
    if generator == "matched_random_control":
        return "control"
    return None


async def verify_combinations(
    warehouse_db_path: Path,
    candidates: list[ComboCandidate],
    *,
    adapter: GeminiAdapter,
    limit: int = 300,
    resume: bool = False,
    model: str = _MODEL,
    development_panel: int = 0,
    evidence: dict | None = None,
) -> dict[str, int]:
    """Run through the budgeted adapter, strictly within one ranked shortlist.

    A committed pending receipt protects against repeat billing after interruption.
    GeminiAdapter replays settled receipts, blocks uncertain reservations and
    retries only an unsubmitted or explicitly rejected request.
    """
    if not 1 <= limit <= 300:
        raise ValueError("Tier 2 shortlist limit must be between 1 and 300")
    traded_only = evidence is not None
    if traded_only:
        from .competitive import selection_input

        if development_panel:
            raise ValueError("cannot change a historical panel")
        selection_input(evidence)
    counts = Counter()
    seen = set()
    with closing(sqlite3.connect(str(warehouse_db_path))) as conn:
        atoms = _members(conn, development_panel, traded_only=traded_only)
        verdicts = (
            "tier2_development_verdicts" if development_panel else "tier2_verdicts"
        )
        shortlists = (
            "tier2_development_shortlists" if development_panel else "tier2_shortlists"
        )
        conn.execute(_SCHEMA.replace("tier2_verdicts", verdicts))
        admitted = []
        for candidate in candidates:
            if len(seen) >= limit:
                break
            identity = frozenset(candidate.atom_ids)
            binding = _binding(
                candidate, atoms, model, development_panel=development_panel,
                traded_only=traded_only,
            )
            if binding is None or identity in seen:
                counts["excluded"] += 1
                continue
            seen.add(identity)
            admitted.append((candidate, *binding))
        if not admitted:
            return {**counts, "shortlisted": 0}
        # Resuming a different ranked list would silently expand the cap.
        snapshot = atoms[admitted[0][0].atom_ids[0]]["snapshot_id"]
        ordered_sha = sha256_json(
            [development_panel, model, [row[1] for row in admitted]]
        )
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if len(admitted) > _available_slots(conn, snapshot, development_panel):
                raise ValueError("Shared Tier 2 shortlist cap would be exceeded")
            conn.execute(f"""
                CREATE TABLE IF NOT EXISTS {shortlists} (
                    snapshot TEXT PRIMARY KEY, model TEXT, ordered_sha TEXT NOT NULL,
                    size INTEGER NOT NULL
                )
            """)
            conn.execute(
                f"INSERT OR IGNORE INTO {shortlists} VALUES(?,?,?,?)",
                (snapshot, model, ordered_sha, len(admitted)),
            )
            if (
                ordered_sha
                != conn.execute(
                    f"SELECT ordered_sha FROM {shortlists} WHERE snapshot=?",
                    (snapshot,),
                ).fetchone()[0]
            ):
                raise ValueError("Tier 2 shortlist changed on the same snapshot")
        for candidate, digest, display_sha in admitted:
            local = _local_status(candidate.generator)
            with conn:
                inserted = conn.execute(
                    f"""INSERT OR IGNORE INTO {verdicts}
                    (input_sha,model,generator,combo_id,ordered_ids,display_sha,status)
                    VALUES(?,?,?,?,?,?,?)""",
                    (
                        digest,
                        model,
                        candidate.generator,
                        candidate.combo_id,
                        json.dumps(candidate.atom_ids),
                        display_sha,
                        local or "pending",
                    ),
                ).rowcount
                if not inserted:
                    if not resume:
                        raise ValueError("Existing Tier 2 receipts. Use --resume")
                    status = conn.execute(
                        f"SELECT status FROM {verdicts} WHERE input_sha=?", (digest,)
                    ).fetchone()[0]
                    # Only the ledger-backed client can replay a pending result.
                    if status == "retryable" or (
                        status == "pending" and isinstance(adapter, GeminiAdapter)
                    ):
                        conn.execute(
                            f"UPDATE {verdicts} SET status='pending' WHERE input_sha=?",
                            (digest,),
                        )
                    else:
                        counts["cached"] += 1
                        counts[status] += 1
                        continue

            if local:
                counts[local] += 1
                continue

            # No model-generated geo/entity/number is offered as evidence.
            # The only proof available is the source proposition for each leg.
            payload = {
                "combo_id": candidate.combo_id,
                "generator": candidate.generator,
                "_legacy_panel": bool(development_panel),
                "titles": list(candidate.titles),
                "prompt": candidate.prompt,
                "bridge_reason": candidate.bridge_reason,
                "evidence": [
                    atoms[aid]["canonical_proposition"] for aid in candidate.atom_ids
                ],
            }
            verdict = {}
            if all(s.strip() for s in payload["evidence"]):
                try:
                    result = await adapter.verify_shortlist_combinations(
                        [payload], model=model
                    )
                except SpendCapExceeded:
                    with conn:
                        conn.execute(
                            f"UPDATE {verdicts} SET status='retryable' WHERE input_sha=? AND status='pending'",
                            (digest,),
                        )
                    raise
                counts["checked"] += 1
                if len(result) == 1 and result[0].get("combo_id") == candidate.combo_id:
                    verdict = result[0]
            status = "abstain"
            if (
                verdict.get("status") == "verified"
                and verdict.get("truth_valid") is True
            ):
                status = "verified"
            elif verdict.get("status") == "rejected":
                status = "rejected"
            scores = {
                k: verdict[k]
                for k in (
                    "connection_snap",
                    "humor_or_irony",
                    "emergent_lift",
                    "playability",
                )
                if type(verdict.get(k)) in (int, float) and 0 <= verdict[k] <= 4
            }
            confidence = verdict.get("decision_confidence")
            choice = verdict.get("decision_choice")
            if (
                type(confidence) in (float, int)
                and 0 <= confidence <= 1
                and choice in ("verified", "rejected", "abstain")
            ):
                scores.update(decision_choice=choice, decision_confidence=confidence)
            with conn:
                conn.execute(
                    f"UPDATE {verdicts} SET status=?,scores=? WHERE input_sha=?",
                    (status, json.dumps(scores, sort_keys=True), digest),
                )
            counts[status] += 1
    counts["shortlisted"] = len(seen)
    return dict(counts)


def _approved(warehouse_db_path, model, candidates=None):
    with closing(sqlite3.connect(str(warehouse_db_path))) as conn:
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='tier2_verdicts'"
        ).fetchone():
            return {}
        conn.row_factory = sqlite3.Row
        rows = _semantic_atoms(conn)
        # Unscoped readers must replay both generations. Never mix representatives
        # across policies or accept an old digest for a newly chosen copy.
        indexes = {mode: _index_members(rows, traded_only=mode) for mode in (False, True)}
        approved = {}
        for row in conn.execute(
            """SELECT * FROM tier2_verdicts WHERE model=?
            AND status IN ('verified','control','coincidence')""",
            (model,),
        ):
            ids = tuple(json.loads(row["ordered_ids"]))
            key = row["combo_id"], ids
            gen = row["generator"]
            if row["status"] != (_local_status(gen) or "verified"):
                continue
            for traded_only, atoms in indexes.items():
                if not all(i in atoms for i in ids):
                    continue
                if candidates is None:
                    candidate = _build_candidate(gen, [atoms[i] for i in ids])
                else:
                    candidate = candidates.get(key)
                if candidate and _binding(candidate, atoms, model, traded_only=traded_only) == (
                    row["input_sha"],
                    row["display_sha"],
                ):
                    approved[key] = row
                    break
        return approved


def verified_bindings(warehouse_db_path: Path, *, model: str = _MODEL) -> dict:
    return {key: r["status"] for key, r in _approved(warehouse_db_path, model).items()}


def verified_display_sha(warehouse_db_path: Path, *, model: str = _MODEL) -> dict:
    return {
        key: r["display_sha"] for key, r in _approved(warehouse_db_path, model).items()
    }


def verified_combinations(
    warehouse_db_path: Path, candidates: list[ComboCandidate], *, model: str = _MODEL
) -> list[ComboCandidate]:
    by_key = {(c.combo_id, c.atom_ids): c for c in candidates}
    approved = _approved(warehouse_db_path, model, by_key)
    return [c for key, c in by_key.items() if key in approved]
