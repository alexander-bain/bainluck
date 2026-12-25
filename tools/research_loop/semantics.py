"""Checkpointed blind, text-only Tier 1 extraction.

Only development clusters enter the pilot, backfill and publication. Preserve
prior checkpoints and ledger entries even when their scope was broader.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections import defaultdict
from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Any

from .gemini_adapter import (
    FRAME_FIELDS,
    ORDINAL_0_4_FIELDS,
    SLOT_MODEL,
    GeminiAdapter,
    UnconfirmedRequest,
    unpack_embedding_f32,
    verify_repeatability_200,
)
from .schema import sha256_json, sha256_text
from .split_guard import excluded_stories

_VERSION = "tier1:decision2-flashlite-embedding001-v1"
_PILOT_SIZE = 200
_MACRO = {
    "sports": "sports",
    "entertainment": "entertainment_celebrity",
    "culture": "entertainment_celebrity",
    "politics": "politics_law",
    "geopolitics": "politics_law",
    "economy": "economy_weather",
    "weather": "economy_weather",
    "tech_ai": "tech_ai",
    "science": "science_weird_religion",
}
_SCOPE = """
    SELECT atom_id, snapshot_id, source, atom_kind, canonical_proposition,
           category, story_cluster_id, is_sealed_eval, cv_fold, event_linked
    FROM market_atoms
    WHERE book_valid=1 AND taste_valid=1 AND (
      atom_kind IN ('binary_market','field_market')
      OR (atom_kind='field_outcome_leg' AND trim(raw_title)<>''
          AND p_market BETWEEN 0.015 AND 0.95
          AND instr(canonical_proposition,raw_title || ' — ')=1)
    ) ORDER BY atom_id
"""


def _catalog(conn: sqlite3.Connection) -> tuple[dict, dict, str]:
    excluded = excluded_stories(conn)
    by_title = defaultdict(list)
    strata = defaultdict(list)
    splits = {}
    source_digest = []
    blocked_titles = set()
    eligible = []
    for (
        atom,
        snap,
        source,
        kind,
        title,
        category,
        story,
        sealed,
        fold,
        event,
    ) in conn.execute(_SCOPE):
        if (
            not story
            or not title.strip()
            or not (
                (sealed == 1 and fold is None) or (sealed == 0 and fold in range(5))
            )
        ):
            raise ValueError("Missing cluster, split or proposition")
        if splits.setdefault(story, (sealed, fold)) != (sealed, fold):
            raise ValueError("Story cluster crosses split")
        source_digest.append(
            (
                atom,
                snap,
                story,
                sealed,
                fold,
                sha256_text(title),
                source,
                kind,
                category,
            )
        )
        if sealed or story in excluded or event != 0:
            blocked_titles.add(title)
        else:
            eligible.append((title, atom, story, source, kind, category))
    # Legacy snapshots can have identical wording under different identities.
    # Exclude every copy before sampling, grouping requests or touching caches.
    for title, atom, story, source, kind, category in eligible:
        if title not in blocked_titles:
            by_title[title].append(atom)
            strata[(source, kind, category or "")].append(
                (sha256_text(atom), story, title)
            )
    # Round robin across the observed source, type and subject strata.
    for bucket in strata.values():
        bucket.sort(reverse=True)
    pilot = {}
    clusters = set()
    while strata and len(pilot) < _PILOT_SIZE:
        for key in sorted(strata, key=sha256_json):
            while strata[key]:
                ident, story, title = strata[key].pop()
                if story not in clusters and title not in pilot:
                    pilot[title] = ident
                    clusters.add(story)
                    break
            if not strata[key]:
                del strata[key]
            if len(pilot) == _PILOT_SIZE:
                break
    if len(pilot) != _PILOT_SIZE:
        raise ValueError("Insufficient distinct development stories for repeatability")
    return by_title, pilot, sha256_json([_VERSION, source_digest])


def _scope_digest(by_title):
    return sha256_json(sorted(a for atoms in by_title.values() for a in atoms))


def _pilot_digest(pilot):
    return sha256_json(
        sorted((sha256_text(title), ident) for title, ident in pilot.items())
    )


def _meta(conn: sqlite3.Connection) -> dict:
    row = conn.execute(
        "SELECT value_json FROM run_metadata WHERE key='tier1'"
    ).fetchone()
    return json.loads(row[0]) if row else {}


def _checkpoint(conn: sqlite3.Connection, state: dict) -> None:
    conn.execute(
        """INSERT INTO run_metadata(key,value_json,updated_at) VALUES ('tier1',?,?)
           ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at""",
        (json.dumps(state, allow_nan=False), datetime.now(UTC).isoformat()),
    )
    conn.commit()


def semantic_status(conn: sqlite3.Connection, *, current_scope=False) -> dict[str, Any]:
    """Read-only aggregate progress. Never return content, grades, keys or atom IDs."""
    state = _meta(conn)
    if not state:
        return {"status": "not_started", "admitted_fields": []}
    result = {
        k: v
        for k, v in state.items()
        if k not in ("catalog_hash", "pilot_digest", "scope_digest")
    }
    if not state.get("pilot_digest"):
        result = {"status": "pilot_required", "admitted_fields": []}
    counts = conn.execute(
        """SELECT count(traits),count(replica),count(frame),count(embedding)
           FROM tier1_work"""
    ).fetchone()
    result.update(
        zip(("traits_done", "replicas_done", "frames_done", "embeddings_done"), counts)
    )
    if current_scope and state.get("scope_digest"):
        # The working cache spans scope revisions. Its counts can exceed
        # today's denominator and cannot establish the completeness gate.
        try:
            titles, _, _ = _catalog(conn)
        except ValueError:
            result["coverage"] = {"status": "revalidate"}
            return result
        keys = {sha256_text(t) for t in titles}
        flags = [
            (dense, frame, trait)
            for key, dense, frame, trait in conn.execute(
                """SELECT key,coalesce(length(embedding)=3072,0),
                          frame IS NOT NULL,traits IS NOT NULL FROM tier1_work"""
            )
            if key in keys
        ]
        result["coverage"] = {
            "status": "current"
            if _scope_digest(titles) == state["scope_digest"]
            else "revalidate",
            "titles": len(keys),
            "embeddings": sum(d for d, _, _ in flags),
            "frames": sum(f for _, f, _ in flags),
            "traits": sum(t for _, _, t in flags),
            "complete": sum(all(row) for row in flags),
        }
    return result


async def _waves(items, worker, concurrency):
    # Commit each success, drain every in-flight call even when one is rejected.
    for start in range(0, len(items), concurrency):
        results = await asyncio.gather(
            *(worker(x) for x in items[start : start + concurrency]),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result


async def _measure(conn, adapter, title, replica="a"):
    key = sha256_text(title)
    column = "traits" if replica == "a" else "replica"
    if conn.execute(
        f"SELECT 1 FROM tier1_work WHERE key=? AND {column} IS NOT NULL", (key,)
    ).fetchone():
        return
    scores = await adapter.extract_traits(title, replica=replica)
    conn.execute(
        f"""INSERT INTO tier1_work(key,{column}) VALUES(?,?)
                 ON CONFLICT(key) DO UPDATE SET {column}=excluded.{column}""",
        (key, json.dumps(scores, allow_nan=False)),
    )
    conn.commit()


async def extract_semantics(
    conn: sqlite3.Connection,
    adapter: GeminiAdapter,
    *,
    resume: bool = False,
    pilot_only: bool = False,
    embeddings_only: bool = False,
    batch_size: int = 16,
    concurrency: int = 4,
    max_atoms: int | None = None,
) -> dict[str, Any]:
    if (
        conn.in_transaction
        or not 1 <= batch_size <= 64
        or concurrency < 1
        or (max_atoms is not None and max_atoms < 1)
    ):
        raise ValueError("Need a clean transaction and positive limits")
    by_title, pilot, digest = _catalog(conn)
    pilot_digest = _pilot_digest(pilot)
    scope = _scope_digest(by_title)
    state = _meta(conn)
    if state:
        if state["catalog_hash"] != digest:
            raise ValueError("Tier 1 catalog or extraction version changed")
        if not resume:
            raise ValueError("Existing checkpoint requires --resume")
        if (
            state.get("pilot_digest") != pilot_digest
            or state.get("scope_digest") != scope
        ):
            # Preserve the earlier measurement, including its original timestamp.
            # Reuse only text transforms, never reuse the old admission decision.
            conn.execute(
                """INSERT OR IGNORE INTO run_metadata(key,value_json,updated_at)
                         SELECT ?,value_json,updated_at FROM run_metadata WHERE key='tier1'""",
                ("tier1_prior_" + sha256_json(state),),
            )
            for key in ("thresholds", "fields", "n_shared", "rejected_fields"):
                state.pop(key, None)
            state.update(
                status="pilot",
                pilot_digest=pilot_digest,
                admitted_fields=[],
                scope_digest=scope,
                embeddings_complete=False,
                unique_titles=len(by_title),
                scope_atoms=sum(map(len, by_title.values())),
            )
            _checkpoint(conn, state)
        elif state["status"] in ("complete", "gate_failed"):
            if state["status"] == "complete":
                _check_slot_model(conn)
            return semantic_status(conn)
    else:
        conn.execute("""CREATE TABLE IF NOT EXISTS tier1_work(
            key TEXT PRIMARY KEY, traits TEXT, replica TEXT, frame TEXT, embedding BLOB)""")
        state = {
            "catalog_hash": digest,
            "scope_digest": scope,
            "pilot_digest": pilot_digest,
            "status": "pilot",
            "admitted_fields": [],
            "unique_titles": len(by_title),
            "scope_atoms": sum(map(len, by_title.values())),
            "batch_size": batch_size,
        }
        _checkpoint(conn, state)

    async def traits(title, replica="a"):
        await _measure(conn, adapter, title, replica)

    async with (
        adapter.session() if isinstance(adapter, GeminiAdapter) else nullcontext()
    ):
        if state["status"] == "pilot":
            # Distinct request keys for the two measurements. Pilot pass A is reused
            # for the production transform, never averaged with B.
            await _waves(list(pilot), traits, concurrency)
            await _waves(list(reversed(pilot)), lambda t: traits(t, "b"), concurrency)
            left, right = [], []
            for title, ident in pilot.items():
                a, b = conn.execute(
                    "SELECT traits,replica FROM tier1_work WHERE key=?",
                    (sha256_text(title),),
                ).fetchone()
                left.append({"atom_id": ident, **json.loads(a)})
                right.append({"atom_id": ident, **json.loads(b)})
            gate = verify_repeatability_200(left, right)
            state.update(gate)
            state["status"] = (
                "pilot_complete" if gate["admitted_fields"] else "gate_failed"
            )
            _checkpoint(conn, state)

        if not pilot_only and state["status"] != "gate_failed":
            await _backfill(
                conn,
                adapter,
                by_title,
                state,
                traits,
                concurrency,
                max_atoms,
                embeddings_only,
            )
    return semantic_status(conn)


def _ordered_titles(conn, by_title):
    split = {}
    for atom, kind, fold in conn.execute(
        "SELECT atom_id,atom_kind,cv_fold FROM market_atoms WHERE book_valid=1 AND taste_valid=1"
    ):
        split[atom] = (kind == "field_outcome_leg", fold if fold is not None else 5)
    groups = {title: min(split[a] for a in atoms) for title, atoms in by_title.items()}
    return sorted(groups, key=lambda t: (groups[t], sha256_text(t))), groups


def _chunks(titles, groups, size):
    # Never put another fold or the vault in the same context window.
    chunk = []
    for title in titles:
        if chunk and (len(chunk) == size or groups[title] != groups[chunk[0]]):
            yield chunk
            chunk = []
        chunk.append(title)
    if chunk:
        yield chunk


def _plan_batches(conn, stage, pending, groups, batch_size, max_atoms):
    """Preserve payload boundaries if resume limits or worker counts change.

    An ambiguous call must resolve to its original reservation. Regrouping its
    propositions would create a new request key and risk paying twice.
    """
    conn.execute("""CREATE TABLE IF NOT EXISTS tier1_batches(
        stage TEXT NOT NULL, members TEXT NOT NULL, PRIMARY KEY(stage,members))""")
    remaining = {sha256_text(t): t for t in pending}
    batches = []
    budget = max_atoms if max_atoms is not None else len(remaining)
    for row in conn.execute(
        "SELECT members FROM tier1_batches WHERE stage=? ORDER BY rowid", (stage,)
    ):
        keys = json.loads(row[0])
        unresolved = [remaining.pop(k) for k in keys if k in remaining]
        if not unresolved:
            continue
        if len(unresolved) != len(keys):
            raise ValueError("Incomplete checkpoint for a frozen provider request")
        if len(unresolved) > budget:
            if not batches:
                raise ValueError("Resume limit smaller than a frozen request")
            return batches
        batches.append(unresolved)
        budget -= len(unresolved)
    new = list(_chunks(list(remaining.values())[:budget], groups, batch_size))
    with conn:
        conn.executemany(
            "INSERT INTO tier1_batches(stage,members) VALUES(?,?)",
            [(stage, json.dumps([sha256_text(t) for t in chunk])) for chunk in new],
        )
    return batches + new


def _check_slot_model(conn, *, bind=False):
    row = conn.execute(
        "SELECT value_json FROM run_metadata WHERE key='tier1_slot_model'"
    ).fetchone()
    if row and json.loads(row[0]) == SLOT_MODEL:
        return
    if (
        not bind
        or conn.execute(
            "SELECT 1 FROM tier1_work WHERE frame IS NOT NULL LIMIT 1"
        ).fetchone()
    ):
        raise ValueError("Missing or inconsistent Tier 1 slot model version")
    with conn:
        conn.execute(
            """INSERT INTO run_metadata VALUES('tier1_slot_model',?,?) ON CONFLICT(key)
                        DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at""",
            (json.dumps(SLOT_MODEL), datetime.now(UTC).isoformat()),
        )


async def _frames(conn, adapter, titles):
    slots = await adapter.extract_slots(titles)
    if len(slots) != len(titles):
        raise ValueError("Incomplete frame batch")
    with conn:
        conn.executemany(
            "UPDATE tier1_work SET frame=? WHERE key=?",
            [
                (json.dumps(f, allow_nan=False), sha256_text(t))
                for t, f in zip(titles, slots)
            ],
        )


async def _backfill(
    conn, adapter, by_title, state, traits, concurrency, max_atoms, embeddings_only
):
    state["status"] = "partial"
    _checkpoint(conn, state)
    ordered, groups = _ordered_titles(conn, by_title)
    # Each successful result is committed with no open transaction spanning an await.
    done = {
        k: (e, f, t)
        for k, e, f, t in conn.execute(
            "SELECT key,embedding IS NOT NULL,frame IS NOT NULL,traits IS NOT NULL FROM tier1_work"
        )
    }

    def pending(phase):
        return [t for t in ordered if not done.get(sha256_text(t), (0, 0, 0))[phase]]

    async def embed(titles):
        blobs = await adapter.embed_atoms_batch(titles)
        if len(blobs) != len(titles) or any(len(blob) != 768 * 4 for blob in blobs):
            raise ValueError("Embedding shape mismatch")
        with conn:
            conn.executemany(
                """INSERT INTO tier1_work(key,embedding) VALUES(?,?)
                   ON CONFLICT(key) DO UPDATE SET embedding=excluded.embedding""",
                [(sha256_text(t), b) for t, b in zip(titles, blobs)],
            )

    async def frames(titles):
        await _frames(conn, adapter, titles)

    await _waves(
        _plan_batches(conn, "embed", pending(0), groups, 64, max_atoms),
        embed,
        concurrency,
    )
    # Limit slots and traits to the same selected titles as their embeddings.
    # A capped slice may end in the middle of a larger catalog.
    ready = {
        r[0]
        for r in conn.execute("SELECT key FROM tier1_work WHERE embedding IS NOT NULL")
    }
    keys = {sha256_text(t) for t in by_title}
    if keys <= ready and not state.get("embeddings_complete"):
        _publish_embeddings(conn, by_title, state)
    if embeddings_only:
        return
    _check_slot_model(conn, bind=True)
    eligible = [t for t in pending(1) if sha256_text(t) in ready]
    await _waves(
        _plan_batches(conn, "slots", eligible, groups, state["batch_size"], max_atoms),
        frames,
        concurrency,
    )
    # A prior ambiguous single-title receipt remains charged and blocked.
    # Other unrelated titles may progress on resume. Never retry the held
    # request, publish partial traits, or suppress new provider errors.
    held = 0

    async def independent_trait(title):
        nonlocal held
        try:
            await traits(title)
        except UnconfirmedRequest:
            held += 1

    await _waves(
        [t for t in pending(2) if sha256_text(t) in ready][:max_atoms],
        independent_trait,
        concurrency,
    )
    if held:
        state["unconfirmed_traits"] = held
        _checkpoint(conn, state)
        return
    state.pop("unconfirmed_traits", None)
    complete = {
        r[0]
        for r in conn.execute("""SELECT key FROM tier1_work
                 WHERE frame IS NOT NULL AND traits IS NOT NULL AND embedding IS NOT NULL""")
    }
    if keys <= complete:
        _publish(conn, by_title, state)


def _publish_embeddings(conn, by_title, state):
    """A complete dense vector column can be evaluated without partial traits."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        current, _, digest = _catalog(conn)
        if (
            digest != state["catalog_hash"]
            or _scope_digest(current) != state["scope_digest"]
        ):
            raise ValueError("Catalog changed during extraction")
        for title, atoms in by_title.items():
            embedding = conn.execute(
                "SELECT embedding FROM tier1_work WHERE key=?", (sha256_text(title),)
            ).fetchone()[0]
            if len(embedding) != 768 * 4:
                raise ValueError("Invalid embedding checkpoint")
            conn.executemany(
                """INSERT INTO atom_semantics(atom_id,model_version,embedding_f32)
                   VALUES(?,'embedding-only:embedding001-v1',?)
                   ON CONFLICT(atom_id) DO UPDATE SET embedding_f32=excluded.embedding_f32""",
                [(atom, embedding) for atom in atoms],
            )
        state["embeddings_complete"] = True
        _checkpoint(conn, state)
    except Exception:
        conn.rollback()
        raise


def _record(conn, title, admitted, version):
    frame, traits, embedding = conn.execute(
        "SELECT frame,traits,embedding FROM tier1_work WHERE key=?",
        (sha256_text(title),),
    ).fetchone()
    slots, scores = json.loads(frame), json.loads(traits)
    if (
        any(
            k not in scores
            or type(scores[k]) not in (int, float)
            or not 0 <= scores[k] <= (100 if k == "unaided_prior_pct" else 4)
            for k in admitted
        )
        or len(embedding) != 768 * 4
    ):
        raise ValueError("Incomplete Tier 1 data")
    abstained = slots.get("_abstained") is True
    keys = [
        k for k in FRAME_FIELDS if k not in (*ORDINAL_0_4_FIELDS, "unaided_prior_pct")
    ]
    slots = {k: slots.get(k) if not abstained else None for k in keys}
    row = {
        "model_version": version,
        **slots,
        "macro_domain": _MACRO.get(slots["life_domain"], "other"),
        "embedding_f32": embedding,
        "horizon_bucket": None,
        "extra_json": json.dumps(
            {
                "tier1_admitted_fields": sorted(admitted),
                "tier1_slots_abstained": abstained,
                "tier1_slot_model": SLOT_MODEL,
            }
        ),
        "unaided_prior_p": scores["unaided_prior_pct"] / 100
        if "unaided_prior_pct" in admitted
        else None,
    }
    for field in ORDINAL_0_4_FIELDS:
        col = (
            "is_arbitrary_line"
            if field == "is_arbitrary_line_0_4"
            else field.removesuffix("_0_4") + "_score"
        )
        row[col] = scores[field] if field in admitted else None
    return row


def _publish(conn, by_title, state):
    """Atomic switch. A failed field is null across the entire target universe."""
    from .frame_extractor import _horizon_bucket

    _check_slot_model(conn)
    admitted = set(state["admitted_fields"])
    if not admitted or any(not state["fields"][k]["admitted"] for k in admitted):
        raise ValueError("Invalid repeatability gate")
    horizons = {
        atom: _horizon_bucket(days)
        for atom, days in conn.execute(
            "SELECT atom_id,days_to_resolution FROM market_atoms"
        )
    }
    statement = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        current, pilot, digest = _catalog(conn)
        if (
            digest != state["catalog_hash"]
            or _scope_digest(current) != state["scope_digest"]
            or _pilot_digest(pilot) != state["pilot_digest"]
        ):
            raise ValueError("Catalog or development pilot changed during extraction")
        for title, atoms in by_title.items():
            row = _record(conn, title, admitted, _VERSION + ":" + SLOT_MODEL)
            # SQLite requires a non-null polarity. The accompanying abstention
            # flag and null primary entity exclude this row from all frame use.
            if row["polarity"] is None:
                row["polarity"] = 0
            if statement is None:
                cols = sorted(row)
                assignments = ",".join(f"{key}=excluded.{key}" for key in cols)
                statement = (
                    f"INSERT INTO atom_semantics(atom_id,{','.join(cols)}) "
                    f"VALUES(?,{','.join('?' for _ in cols)}) "
                    f"ON CONFLICT(atom_id) DO UPDATE SET {assignments}"
                )
            for atom in atoms:
                row["horizon_bucket"] = horizons[atom]
                conn.execute(statement, [atom, *(row[key] for key in cols)])
        state["status"] = "complete"
        state["slot_model"] = SLOT_MODEL
        _checkpoint(conn, state)
    except Exception:
        conn.rollback()
        raise


def _panel_state(conn):
    state = _meta(conn)
    if state.get("status") not in {"pilot_complete", "partial", "complete"}:
        raise ValueError("A completed repeatability gate is required")
    by_title, pilot, digest = _catalog(conn)
    if (
        digest != state["catalog_hash"]
        or _scope_digest(by_title) != state.get("scope_digest")
        or _pilot_digest(pilot) != state.get("pilot_digest")
    ):
        raise ValueError("Revalidate the development pilot first")
    if not state["admitted_fields"] or state.get("n_shared") != _PILOT_SIZE:
        raise ValueError("Incomplete repeatability gate")
    return state, by_title


def _panel_pool(conn, by_title, *, require_embedding=True):
    excluded = excluded_stories(conn)
    ready = {
        r[0]
        for r in conn.execute("SELECT key FROM tier1_work WHERE length(embedding)=3072")
    }
    pool = {}
    for row in conn.execute(
        """SELECT atom_id,canonical_proposition,story_cluster_id,source,atom_kind,
                  category,cv_fold,p_market,alias_subject_id,twin_equivalence_id,entailment_group_id
           FROM market_atoms WHERE book_valid=1 AND taste_valid=1 AND event_linked=0
            AND is_sealed_eval=0 AND cv_fold BETWEEN 0 AND 4
            AND p_market BETWEEN 0.002 AND 0.998 AND atom_kind IN ('binary_market','field_outcome_leg')"""
    ):
        atom, title, story, source, kind, category, fold, p, alias, twin, entail = row
        if (
            story in excluded
            or atom not in by_title.get(title, ())
            or (require_embedding and sha256_text(title) not in ready)
        ):
            continue
        keys = {
            (i, token)
            for i, token in enumerate((story, alias, twin, entail, title.casefold()))
            if token
        }
        pool[atom] = (title, (source, kind, category or "", fold, int(10 * p)), keys)
    return pool


def _match_panel(conn, pool, size):
    """Freeze disjoint pairs before seeing scores. No membership depends on grades.

    Match by source, kind, topic, fold and price decile, then choose the closest
    dense neighbor from a deterministic window within each stratum.
    """
    strata = defaultdict(list)
    for atom in sorted(pool, key=sha256_text):
        strata[pool[atom][1]].append(atom)
    used = set()
    ordered = []

    def vector(atom):
        blob = conn.execute(
            "SELECT embedding FROM tier1_work WHERE key=?",
            (sha256_text(pool[atom][0]),),
        ).fetchone()[0]
        return unpack_embedding_f32(blob)

    while strata and len(ordered) < size:
        for key in sorted(strata, key=sha256_json):
            candidates = strata[key]
            while candidates:
                first = candidates.pop()
                if used & pool[first][2]:
                    continue
                forbidden = used | pool[first][2]
                nearby = [
                    atom for atom in candidates[-24:] if not forbidden & pool[atom][2]
                ]
                if not nearby:
                    continue
                seed = vector(first)
                second = max(
                    nearby, key=lambda a: sum(x * y for x, y in zip(seed, vector(a)))
                )
                ordered.extend((first, second))
                used.update(pool[first][2] | pool[second][2])
                break
            if not candidates:
                del strata[key]
            if len(ordered) == size:
                break
    if len(ordered) != size:
        raise ValueError(
            "Insufficient distinct, embedded development pairs for this panel"
        )
    return ordered


def _panel_order(conn, size, pool):
    rows = conn.execute(
        "SELECT atom_id,signature FROM tier1_panel WHERE size=? ORDER BY position",
        (size,),
    )
    ordered = []
    used = set()
    for atom, signature in rows:
        if (
            atom not in pool
            or signature != _panel_signature(pool[atom])
            or used & pool[atom][2]
        ):
            raise ValueError("Stale or overlapping panel member")
        used.update(pool[atom][2])
        ordered.append(atom)
    if ordered and len(ordered) != size:
        raise ValueError("Incomplete frozen panel")
    return ordered


def _panel_signature(entry):
    title, stratum, keys = entry
    return sha256_json([sha256_text(title), stratum, sorted(keys)])


def _panel_rows(conn, ordered, admitted):
    from .frame_extractor import _horizon_bucket

    _check_slot_model(conn)
    version = f"tier1:development-{len(ordered)}-v1:{SLOT_MODEL}"
    result = []
    for pos, atom in enumerate(ordered):
        cursor = conn.execute(
            """SELECT atom_id, snapshot_id, market_id, source, external_id, parent_group_id,
                atom_kind, raw_title, canonical_proposition, category, llm_sport_category,
                p_market, volume_24h, lifetime_volume, event_linked, outcome_count,
                days_to_resolution, old_1450_eligible, discover_incumbent_score, discover_rank,
                twin_equivalence_id, entailment_group_id, story_cluster_id, alias_subject_id,
                book_valid, taste_valid, cv_fold, is_sealed_eval FROM market_atoms WHERE atom_id=?""",
            (atom,),
        )

        row = dict(zip((d[0] for d in cursor.description), cursor.fetchone()))
        row.update(_record(conn, row["canonical_proposition"], admitted, version))
        row["horizon_bucket"] = _horizon_bucket(row["days_to_resolution"])
        row["panel_pair"] = pos // 2
        result.append(row)
    return result


async def extract_development_panel(
    conn, adapter, *, size=512, resume=False, batch_size=16, concurrency=4
):
    """Measure a bounded preregistered subset. Never changes published atom_semantics."""
    if (
        not 512 <= size <= 2048
        or size % 2
        or not 1 <= batch_size <= 64
        or concurrency < 1
        or conn.in_transaction
    ):
        raise ValueError(
            "Need an even development size from 512 through 2048 and positive limits"
        )
    state, by_title = _panel_state(conn)
    pool = _panel_pool(conn, by_title)
    conn.execute("""CREATE TABLE IF NOT EXISTS tier1_panel(
        size INTEGER, position INTEGER, atom_id TEXT, signature TEXT,
        PRIMARY KEY(size,position), UNIQUE(size,atom_id))""")
    ordered = _panel_order(conn, size, pool)
    if ordered and not resume:
        raise ValueError("Existing development panel requires --resume")
    if not ordered:
        ordered = _match_panel(conn, pool, size)
        with conn:
            conn.executemany(
                "INSERT INTO tier1_panel VALUES(?,?,?,?)",
                [
                    (size, pos, a, _panel_signature(pool[a]))
                    for pos, a in enumerate(ordered)
                ],
            )
    _check_slot_model(conn, bind=True)
    groups = {pool[a][0]: pool[a][1][3] for a in ordered}
    pending = [
        t
        for t in groups
        if conn.execute(
            "SELECT 1 FROM tier1_work WHERE key=? AND frame IS NULL", (sha256_text(t),)
        ).fetchone()
    ]
    pending.sort(key=groups.get)
    batches = _plan_batches(conn, "slots", pending, groups, batch_size, None)
    async with (
        adapter.session() if isinstance(adapter, GeminiAdapter) else nullcontext()
    ):
        await _waves(batches, lambda batch: _frames(conn, adapter, batch), concurrency)
        await _waves(list(groups), lambda t: _measure(conn, adapter, t), concurrency)
    rows = _panel_rows(conn, ordered, set(state["admitted_fields"]))
    result = {
        "status": "complete",
        "scope": "development_only",
        "slot_model": SLOT_MODEL,
        "atoms": len(rows),
        "matched_pairs": size // 2,
        "abstentions": sum(
            json.loads(r["extra_json"])["tier1_slots_abstained"] for r in rows
        ),
        "admitted_fields": state["admitted_fields"],
    }
    with conn:
        conn.execute(
            """INSERT INTO run_metadata VALUES(?,?,?) ON CONFLICT(key)
                        DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at""",
            (
                f"tier1_panel_{size}",
                json.dumps({**result, "pilot_digest": state["pilot_digest"]}),
                datetime.now(UTC).isoformat(),
            ),
        )
    return result


def development_rows(conn, size=512):
    """Local records for offline retrieval diagnostics. No permissions to assign or publish."""
    state, by_title = _panel_state(conn)
    row = conn.execute(
        "SELECT value_json FROM run_metadata WHERE key=?", (f"tier1_panel_{size}",)
    ).fetchone()
    receipt = json.loads(row[0]) if row else {}
    if (
        receipt.get("status") != "complete"
        or receipt.get("pilot_digest") != state["pilot_digest"]
    ):
        raise ValueError("Revalidate the development panel first")
    ordered = _panel_order(conn, size, _panel_pool(conn, by_title))
    if len(ordered) != size:
        raise ValueError("Incomplete development panel")
    return _panel_rows(conn, ordered, set(state["admitted_fields"]))
