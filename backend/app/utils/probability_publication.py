"""#4971 — record what a nonvenue writer actually PUBLISHED, in its own transaction.

## the ship

Chart history and the published live probability tell the same recorded story:
from the moment recording starts, each committed state of an event's source
bag that a nonvenue writer (betting / stat_model / mlb / espn, the writers that
go through ``nonvenue_live_push.write_nonvenue_probability``) committed is kept
as a row, with the exact bag, the exact blend computed from it, and the
producer evidence behind each write. Nothing is reconstructed later from a
mutable book population or a ``valid_until`` window.

## the contract, clause by clause

1. **One publication per event per committed transaction, and it is the FINAL
   committed bag.** ``_after_commit`` coalesces an event's frames to the last
   one, so an ESPN write followed by a stat_model write in the same transaction
   only ever exposed the second state. The row is therefore built at
   ``before_commit`` from the row as the transaction will commit it (after a
   flush, re-read inside the transaction), not from any one writer's
   ``RETURNING``.

   Writers this module does not see (a venue stamp, a raw update) still land
   in the recorded bag, which is exact. What ``coverage`` states is whether
   every change to it in this transaction has a recorded observation:

   * ``uncovered_writer_in_txn``: proven NOT covered. After the first tracked
     write, a key the next tracked write did not write moved (listed in
     ``uncovered_keys``), or the revision moved more than the tracked writes
     explain (``unobserved_bumps``). That catches a write between two tracked
     writes, a write after the last one, and a change later undone.
   * ``prior_txn_write_unestablished``: nothing after the first tracked write
     is unexplained, but the row had ALREADY been modified by this transaction
     before it (``prior_txn_row_write``: true, or null when the probe did not
     run). Whether that earlier write touched the bag cannot be seen from
     inside the transaction, so completeness is not claimed.
   * ``nonvenue_complete``: the probe proved the first tracked write started
     from the committed row, and every later revision is a tracked write.

   Each nonvenue write in the recording transaction, intermediate ones
   included, is kept in ``observations`` (but see clause 5 for no-op repeats). Those are what a producer OBSERVED and wrote, never a
   vertex anyone was shown.

   The row is inserted inside the writing transaction, before COMMIT. It commits
   with the price or not at all: an outer rollback never reaches
   ``before_commit``, and a rolled-back savepoint has already removed both its
   write and its observation (``nonvenue_live_push._after_rollback``).

2. **A null source value is a source REMOVAL, not a missing blend.** Removed
   sources are listed in ``removed_sources`` (removed in this transaction and
   still absent at commit); ``blend_probability`` / ``blend_tier`` say what the
   surviving siblings still produce, and ``blend_probability IS NULL`` is the
   only "no overall probability" state.

   ``queued_frame`` is the exact frame the existing hook hands to fanout if
   this commit succeeds, or null (a removal queues none). It is not a delivery
   receipt. The frame is computed from the last tracked write's RETURNING, the
   row from the committed bag. ``queued_frame_matches`` is true only when the
   frame carries this row's revision and blend. False means the frame QUEUED
   for fanout describes a different state than the one committed (for example,
   a raw write after the last tracked write). It does not prove any client
   received or showed that frame, and a reader must not treat the row as the
   queued frame's state.

3. **The evidence is the producer's own.** ``sources`` is the committed bag
   verbatim (JSONB, full precision). Each observation carries the writer's
   ``evidence`` (for betting: every book's home probability, the median, the
   floor and the split decision as ``_ingest_event_odds`` computed them).
   ``blend_probability`` is ``compute_aggregate_probability_tiered`` over the
   committed bag and the two non-bag inputs it reads, named in ``blend_method``,
   so the method is the frame's method. No weighting, expiry or median policy
   is introduced or changed here.

4. **Three clocks, never conflated.** ``source_clocks`` holds each source's
   stamped ``updated_at``: when the writer stamped the reading, not when a
   device received it and not commit time. ``txn_started_at`` is
   ``now()`` (transaction start) and ``recorded_at`` is ``clock_timestamp()``
   at insert, which is before COMMIT. **Commit time is not recorded**; it is not
   available inside the transaction. Order is ``rev``: the database's per-row
   ``win_probability_sources_rev``, which follows commit order for the row
   (#9051), and the row exists only if the transaction committed. Nothing here
   supports a latency or age SLA.

5. **One row per published STATE.** ``(event_id, rev)`` is unique, and
   ``payload_sha256`` covers the published state only: bag, status, blend
   inputs, blend and method. The row's ``observations``, ``removed_sources``,
   coverage and frame fields belong to the transaction that FIRST recorded that
   state. A later no-op attempt at the same identity coalesces into it and
   inserts nothing; its own observations are not kept. Removing an absent
   source moves no revision, and neither attempt sends a frame. This is
   deliberate, not a divergence. When the published state differs only in
   non-blend fields under one identity (for example,
   ``opening_home_probability``), the first row is kept and an INFO summary
   counts the mismatch. When a committing non-venue write computes no blend
   (``None``) against an existing numeric row under one identity (for example,
   a pre-``#12855`` ``opening`` row after ruling ``225-A`` removed opening
   fallback), the committing transaction advances
   ``events.win_probability_sources_rev`` by one and records a ``None``
   withdrawal row under ``(event_id, rev + 1)`` so horizon readers stop seeing
   the superseded number. Only two differing non-null numeric blends under one
   identity log ``ERROR``.

6. **Coverage is explicit.** Venue writers do not go through this path, so a
   jump of more than one between an event's consecutive ``rev`` values,
   counting the transaction's own writes in ``observations``, is a commit this
   table did not see. The first row of an event is where its recording starts;
   it says nothing about history before it, and legacy points stay where they
   are. This table is not the complete blend history and must not be called
   one.

## rollout

Dark behind ``PROBABILITY_PUBLICATION_RECORDING`` (OFF unless ``true``). With
it off, nothing here runs. With it on, a failure to record (a missing table, for
instance) is contained in a SAVEPOINT and logged at ERROR. The price write
commits anyway, and the event simply has no row for that commit.
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import logging
import math
import os
import threading
import time
from types import SimpleNamespace
from typing import Any, Iterable, Mapping, Optional

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm.attributes import set_committed_value

logger = logging.getLogger(__name__)

RECORDING_FLAG = "PROBABILITY_PUBLICATION_RECORDING"
SCHEMA_VERSION = 1
BLEND_METHOD = "aggregation.compute_aggregate_probability_tiered/v1"
COVERAGE_COMPLETE = "nonvenue_complete"
COVERAGE_UNCOVERED = "uncovered_writer_in_txn"
COVERAGE_PRIOR_UNESTABLISHED = "prior_txn_write_unestablished"


def recording_enabled() -> bool:
    """Read at call time; OFF unless the env var is exactly ``true``."""
    return os.getenv(RECORDING_FLAG, "false").strip().lower() == "true"


def _number(value: Any) -> Optional[float]:
    # Numeric columns arrive as Decimal; JSON and the hash take floats.
    return None if value is None else float(value)


def _canonical(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


_BLEND_COMPARE_DECIMALS = 6
_SAME_BLEND_LOG_INTERVAL_S = 60.0
_EMITTED_BLEND_DIVERGENT_CAP = 4096
_mono = time.monotonic

class _SameBlendWindow:
    __slots__ = ("start", "count", "events", "fields")

    def __init__(self) -> None:
        self.start: Optional[float] = None
        self.count: int = 0
        self.events: set[int] = set()
        self.fields: dict[str, int] = {}

    def reset(self) -> None:
        self.start = None
        self.count = 0
        self.events.clear()
        self.fields.clear()


_DIVERGENT_LOCK = threading.Lock()
_SAME_BLEND_WINDOW = _SameBlendWindow()
_EMITTED_BLEND_DIVERGENT: OrderedDict[tuple[int, int, str], None] = OrderedDict()


def _reset_divergent_log_state_for_tests() -> None:
    with _DIVERGENT_LOCK:
        _SAME_BLEND_WINDOW.reset()
        _EMITTED_BLEND_DIVERGENT.clear()


def _blends_equal(kept: Any, refused: Any) -> bool:
    """Compare stored vs candidate blend at the served 6-decimal precision."""
    a = _number(kept)
    b = _number(refused)
    if a is None or b is None:
        return a is b
    if not (math.isfinite(a) and math.isfinite(b)):
        return False
    return round(a, _BLEND_COMPARE_DECIMALS) == round(b, _BLEND_COMPARE_DECIMALS)


def _diff_hashed_fields(
    existing: Mapping[str, Any], candidate: Mapping[str, Any]
) -> list[str]:
    """Identify which fields inside `payload_sha256` moved between kept and refused."""
    diffs: list[str] = []
    if existing.get("sources") != candidate.get("sources"):
        diffs.append("sources")
    if existing.get("event_status") != candidate.get("event_status"):
        diffs.append("status")
    kept_inputs = existing.get("blend_inputs")
    kept_inputs = kept_inputs if isinstance(kept_inputs, Mapping) else {}
    cand_inputs = candidate.get("blend_inputs")
    cand_inputs = cand_inputs if isinstance(cand_inputs, Mapping) else {}
    for key in ("espn_win_prob_home", "opening_home_probability"):
        if _number(kept_inputs.get(key)) != _number(cand_inputs.get(key)):
            diffs.append(key)
    if not _blends_equal(
        existing.get("blend_probability"), candidate.get("blend_probability")
    ):
        diffs.append("blend")
    if existing.get("blend_tier") != candidate.get("blend_tier"):
        diffs.append("tier")
    if existing.get("blend_method") != candidate.get("blend_method"):
        diffs.append("method")
    return sorted(diffs) or ["unknown"]


def _saved_writer(observation: Any) -> str:
    """Name a producer only when its saved eligibility evidence identifies it."""
    if isinstance(observation, Mapping):
        evidence = observation.get("evidence")
        if isinstance(evidence, Mapping):
            source = observation.get("source")
            if source == "betting" and evidence.get("rule") == "median":
                return "odds_poll"
            if source == "espn" and evidence.get("basis") == "espn_predictor":
                return "espn_predictor"
    return "unknown"


def _note_same_blend_divergence(event_id: int, diff_fields: list[str]) -> None:
    """Count hash mismatches whose blend did not change, summarizing at most 1/min."""
    emit_payload = None
    now = _mono()
    with _DIVERGENT_LOCK:
        if _SAME_BLEND_WINDOW.start is None:
            _SAME_BLEND_WINDOW.start = now
        _SAME_BLEND_WINDOW.count += 1
        _SAME_BLEND_WINDOW.events.add(int(event_id))
        for field in diff_fields:
            _SAME_BLEND_WINDOW.fields[field] = _SAME_BLEND_WINDOW.fields.get(field, 0) + 1
        elapsed = now - _SAME_BLEND_WINDOW.start
        if elapsed >= _SAME_BLEND_LOG_INTERVAL_S:
            breakdown = ",".join(
                f"{k}={v}" for k, v in sorted(_SAME_BLEND_WINDOW.fields.items())
            )
            emit_payload = (
                _SAME_BLEND_WINDOW.count,
                len(_SAME_BLEND_WINDOW.events),
                elapsed,
                breakdown,
            )
            _SAME_BLEND_WINDOW.reset()
    if emit_payload is not None:
        count, events, elapsed, breakdown = emit_payload
        logger.info(
            "probability publication hash mismatch with unchanged blend: "
            "count=%d events=%d window_s=%.0f fields=%s",
            count,
            events,
            elapsed,
            breakdown,
        )


def _claim_blend_divergent_log(event_id: int, rev: int, refused_sha: str) -> bool:
    """Emit at most one ERROR per `(event_id, rev, refused_sha)`."""
    key = (int(event_id), int(rev), str(refused_sha))
    with _DIVERGENT_LOCK:
        if key in _EMITTED_BLEND_DIVERGENT:
            _EMITTED_BLEND_DIVERGENT.move_to_end(key)
            return False
        if len(_EMITTED_BLEND_DIVERGENT) >= _EMITTED_BLEND_DIVERGENT_CAP:
            _EMITTED_BLEND_DIVERGENT.popitem(last=False)
        _EMITTED_BLEND_DIVERGENT[key] = None
        return True


def build_publication(
    *,
    event_id: int,
    sources: Any,
    rev: int,
    status: Optional[str],
    espn_win_prob_home: Any,
    opening_home_probability: Any,
    observations: list[dict[str, Any]],
    queued_frame: Optional[dict[str, Any]],
    expected_rev_bumps: int = 0,
) -> dict[str, Any]:
    """The row for one committed event bag. Pure: no session, no clock."""
    from app.utils.aggregation import (
        SOURCE_WEIGHTS,
        compute_aggregate_probability_tiered,
    )

    if not observations:
        raise ValueError("a publication needs the nonvenue write it records")
    bag = sources if isinstance(sources, dict) else {}
    inputs = {
        "espn_win_prob_home": _number(espn_win_prob_home),
        "opening_home_probability": _number(opening_home_probability),
    }
    probability, tier = compute_aggregate_probability_tiered(
        SimpleNamespace(win_probability_sources=bag, status=status, **inputs),
        status,
    )
    probability = _number(probability)

    def returned(observation):
        value = observation["returned_sources"]
        return value if isinstance(value, dict) else {}

    # Between two tracked writes, a key the second did not write must not move,
    # and the revision may move by at most one, and only if its bag changed.
    # After the last tracked write, nothing may move at all.
    uncovered: set[str] = set()
    unobserved_bumps = 0
    for before, after in zip(observations, observations[1:]):
        prev, cur = returned(before), returned(after)
        own = {after["source"], *after.get("metadata_keys", ())}
        uncovered |= {
            key
            for key in set(prev) | set(cur)
            if key not in own and prev.get(key) != cur.get(key)
        }
        expected = 1 if cur != prev else 0
        unobserved_bumps += max(0, after["rev"] - before["rev"] - expected)
    last = returned(observations[-1])
    uncovered |= {key for key in set(bag) | set(last) if bag.get(key) != last.get(key)}
    unobserved_bumps += max(
        0, int(rev) - observations[-1]["rev"] - max(0, int(expected_rev_bumps))
    )
    uncovered = sorted(uncovered)
    prior = observations[0].get("prior_txn_row_write")
    if uncovered or unobserved_bumps:
        coverage = COVERAGE_UNCOVERED
    elif prior is False:
        coverage = COVERAGE_COMPLETE
    else:
        coverage = COVERAGE_PRIOR_UNESTABLISHED
    removed = sorted(
        {o["source"] for o in observations if o["removed"]} - set(bag)
    )
    clocks = {
        key: (value.get("updated_at") if isinstance(value, dict) else None)
        for key, value in bag.items()
        if key in SOURCE_WEIGHTS
    }
    recorded_observations = [
        {
            "source": o["source"],
            "value": o["value"],
            "removed": o["removed"],
            "rev": o["rev"],
            "stamped_at": o["stamped_at"],
            "metadata_keys": o.get("metadata_keys", []),
            "evidence": o.get("evidence"),
        }
        for o in observations
    ]
    payload_sha256 = hashlib.sha256(
        _canonical(
            {
                "event_id": int(event_id),
                "rev": int(rev),
                "sources": bag,
                "status": status,
                "inputs": inputs,
                "blend": probability,
                "tier": tier,
                "method": BLEND_METHOD,
            }
        ).encode()
    ).hexdigest()
    return {
        "event_id": int(event_id),
        "rev": int(rev),
        "schema_version": SCHEMA_VERSION,
        "sources": bag,
        "event_status": status,
        "blend_inputs": inputs,
        "blend_probability": probability,
        "blend_tier": tier,
        "blend_method": BLEND_METHOD,
        "source_clocks": clocks,
        "removed_sources": removed,
        "observations": recorded_observations,
        "coverage": coverage,
        "uncovered_keys": uncovered,
        "unobserved_bumps": unobserved_bumps,
        "prior_txn_row_write": prior,
        "queued_frame": queued_frame,
        "queued_frame_matches": (
            None
            if queued_frame is None
            else queued_frame.get("rev") == {str(int(event_id)): int(rev)}
            and queued_frame.get("p") == probability
        ),
        "payload_sha256": payload_sha256,
    }


def _record_blend_withdrawal(
    *,
    session,
    connection,
    table,
    event_model,
    event_id: int,
    old_rev: int,
    bag: Any,
    status: Optional[str],
    espn: Any,
    opening: Any,
    observations: list[dict[str, Any]],
) -> Optional[int]:
    """Record a withdrawal (``blend_probability=None``) at ``old_rev + 1``.

    Used when a committing non-venue write computes no blend against an existing
    numeric row at the same revision (e.g. a pre-``#12855`` ``opening`` row).
    No live frame is queued for an absent blend.
    """
    with connection.begin_nested() as sp:
        new_rev = connection.execute(
            update(event_model)
            .where(
                event_model.id == event_id,
                event_model.win_probability_sources_rev == old_rev,
            )
            .values(
                win_probability_sources_rev=event_model.win_probability_sources_rev + 1
            )
            .returning(event_model.win_probability_sources_rev)
        ).scalar_one_or_none()
        if new_rev is None:
            sp.rollback()
            return None
        withdrawal_pub = build_publication(
            event_id=event_id,
            sources=bag,
            rev=int(new_rev),
            status=status,
            espn_win_prob_home=espn,
            opening_home_probability=opening,
            observations=observations,
            queued_frame=None,
            expected_rev_bumps=max(0, int(new_rev) - old_rev),
        )
        inserted = connection.execute(
            pg_insert(table)
            .values(
                [
                    {
                        **withdrawal_pub,
                        "txn_started_at": func.now(),
                        "recorded_at": func.clock_timestamp(),
                    }
                ]
            )
            .on_conflict_do_nothing(index_elements=["event_id", "rev"])
            .returning(table.c.event_id, table.c.rev)
        ).all()
        if not inserted:
            sp.rollback()
            return None
        identity_key = session.identity_key(event_model, (int(event_id),))
        mapped = session.identity_map.get(identity_key)
        if mapped is not None:
            set_committed_value(mapped, "win_probability_sources_rev", int(new_rev))
        return int(new_rev)


def record_committing_publications(
    session, entries: Iterable[tuple[int, dict[str, Any], Optional[dict[str, Any]]]]
) -> dict[str, int]:
    """Insert one publication per event, inside the transaction about to commit.

    Runs in the sync ``before_commit`` hook. ``entries`` is
    ``(event_id, observation, queued_frame)`` in write order, holding
    only writes whose transaction or savepoint is still alive. Returns counts
    for tests and logs. Never raises: a failure rolls back only its SAVEPOINT.
    """
    from app.models.models import Event, ProbabilityPublication

    by_event: dict[int, list[dict[str, Any]]] = {}
    frames: dict[int, Optional[dict[str, Any]]] = {}
    for event_id, observation, frame in entries:
        by_event.setdefault(int(event_id), []).append(observation)
        frames[int(event_id)] = frame
    counts = {
        "inserted": 0,
        "idempotent": 0,
        "withdrawn": 0,
        "divergent": 0,
        "divergent_same_blend": 0,
        "divergent_blend_changed": 0,
        "conflict_missing": 0,
        "diagnosis_errors": 0,
        "missing_row": 0,
    }
    if not by_event:
        return counts

    # The ORM's own pending changes flush AFTER before_commit; flush now so the
    # re-read below sees the bag exactly as COMMIT will store it.
    session.flush()
    connection = session.connection()
    table = ProbabilityPublication.__table__
    try:
        with connection.begin_nested():
            rows = connection.execute(
                select(
                    Event.id,
                    Event.win_probability_sources,
                    Event.win_probability_sources_rev,
                    Event.status,
                    Event.espn_win_prob_home,
                    Event.opening_home_probability,
                ).where(Event.id.in_(list(by_event)))
            ).all()
            found = {row[0]: row for row in rows}
            publications = []
            for event_id, observations in by_event.items():
                row = found.get(event_id)
                if row is None:
                    counts["missing_row"] += 1
                    logger.error(
                        "probability publication: event %s vanished before "
                        "commit; nothing recorded",
                        event_id,
                    )
                    continue
                _, bag, rev, status, espn, opening = row
                publications.append(
                    build_publication(
                        event_id=event_id,
                        sources=bag,
                        rev=rev,
                        status=status,
                        espn_win_prob_home=espn,
                        opening_home_probability=opening,
                        observations=observations,
                        queued_frame=frames[event_id],
                    )
                )
            if not publications:
                return counts
            stamped = [
                {
                    **p,
                    "txn_started_at": func.now(),
                    "recorded_at": func.clock_timestamp(),
                }
                for p in publications
            ]
            inserted = {
                (r[0], r[1])
                for r in connection.execute(
                    pg_insert(table)
                    .values(stamped)
                    .on_conflict_do_nothing(index_elements=["event_id", "rev"])
                    .returning(table.c.event_id, table.c.rev)
                )
            }
            counts["inserted"] = len(inserted)
            for p in publications:
                if (p["event_id"], p["rev"]) in inserted:
                    continue
                existing_sha = connection.execute(
                    select(table.c.payload_sha256).where(
                        table.c.event_id == p["event_id"],
                        table.c.rev == p["rev"],
                    )
                ).scalar_one_or_none()
                if existing_sha is None:
                    counts["conflict_missing"] += 1
                    logger.warning(
                        "probability publication conflict with no existing row: "
                        "event=%s rev=%s refused=%s",
                        p["event_id"],
                        p["rev"],
                        p["payload_sha256"],
                    )
                    continue
                if existing_sha == p["payload_sha256"]:
                    counts["idempotent"] += 1
                    continue
                counts["divergent"] += 1
                try:
                    with connection.begin_nested():
                        existing = (
                            connection.execute(
                                select(
                                    table.c.blend_probability,
                                    table.c.event_status,
                                    table.c.blend_inputs,
                                    table.c.sources,
                                    table.c.blend_tier,
                                    table.c.blend_method,
                                    table.c.observations,
                                    table.c.recorded_at,
                                ).where(
                                    table.c.event_id == p["event_id"],
                                    table.c.rev == p["rev"],
                                )
                            )
                            .mappings()
                            .one_or_none()
                        )
                    if existing is None:
                        counts["conflict_missing"] += 1
                        logger.warning(
                            "probability publication conflict row vanished "
                            "before diagnosis: event=%s rev=%s kept=%s refused=%s",
                            p["event_id"],
                            p["rev"],
                            existing_sha,
                            p["payload_sha256"],
                        )
                        continue
                    diff_fields = _diff_hashed_fields(existing, p)
                    if _blends_equal(
                        existing["blend_probability"], p["blend_probability"]
                    ):
                        counts["divergent_same_blend"] += 1
                        _note_same_blend_divergence(p["event_id"], diff_fields)
                        continue
                    if (
                        existing["blend_probability"] is not None
                        and p["blend_probability"] is None
                    ):
                        event_id = p["event_id"]
                        old_rev = int(p["rev"])
                        _, bag, _, status, espn, opening = found[event_id]
                        new_rev = None
                        try:
                            new_rev = _record_blend_withdrawal(
                                session=session,
                                connection=connection,
                                table=table,
                                event_model=Event,
                                event_id=event_id,
                                old_rev=old_rev,
                                bag=bag,
                                status=status,
                                espn=espn,
                                opening=opening,
                                observations=by_event[event_id],
                            )
                        except Exception:
                            new_rev = None
                            logger.warning(
                                "probability publication withdrawal failed: event=%s old_rev=%s",
                                event_id,
                                old_rev,
                                exc_info=True,
                            )
                        if new_rev is not None:
                            counts["divergent"] -= 1
                            counts["withdrawn"] += 1
                            counts["inserted"] += 1
                            logger.info(
                                "probability publication recorded withdrawal at new rev: "
                                "event=%s old_rev=%s new_rev=%s prior_blend=%s fields=%s",
                                event_id,
                                old_rev,
                                new_rev,
                                _number(existing["blend_probability"]),
                                ",".join(diff_fields),
                            )
                            continue
                    counts["divergent_blend_changed"] += 1
                    if _claim_blend_divergent_log(
                        p["event_id"], p["rev"], p["payload_sha256"]
                    ):
                        kept_writers = {
                            _saved_writer(observation)
                            for observation in existing["observations"] or ()
                        }
                        refused_writers = {
                            observation.get("publication_writer") or "unknown"
                            for observation in by_event[p["event_id"]]
                        }
                        logger.error(
                            "probability publication DIVERGENT under one identity: "
                            "event=%s rev=%s kept_blend=%s refused_blend=%s "
                            "kept_status=%s refused_status=%s fields=%s "
                            "kept_tier=%s refused_tier=%s kept_writer=%s refused_writer=%s "
                            "kept_recorded_at=%s "
                            "kept=%s refused=%s coverage=%s — the blend changed "
                            "without the bag revision moving (a non-bag blend input "
                            "changed, or the revision trigger is absent); the "
                            "existing row is kept",
                            p["event_id"],
                            p["rev"],
                            _number(existing["blend_probability"]),
                            p["blend_probability"],
                            existing["event_status"],
                            p["event_status"],
                            ",".join(diff_fields),
                            existing["blend_tier"],
                            p["blend_tier"],
                            ",".join(sorted(kept_writers)) or "unknown",
                            ",".join(sorted(refused_writers)),
                            existing["recorded_at"].isoformat(),
                            existing_sha,
                            p["payload_sha256"],
                            p["coverage"],
                        )
                except Exception:
                    counts["diagnosis_errors"] += 1
                    logger.warning(
                        "probability publication divergence diagnosis failed: "
                        "event=%s rev=%s kept=%s refused=%s",
                        p["event_id"],
                        p["rev"],
                        existing_sha,
                        p["payload_sha256"],
                        exc_info=True,
                    )
    except Exception:
        logger.error(
            "probability publication NOT recorded for events %s; the price "
            "write commits without it",
            sorted(by_event),
            exc_info=True,
        )
        counts["inserted"] = 0
        counts["failed"] = len(by_event)
    return counts
