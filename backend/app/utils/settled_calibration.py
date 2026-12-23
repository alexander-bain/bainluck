"""Bounded publication replay for the calibration publisher (#12517, #11850).

The outcome clock defines reporting bins only. Replay never feeds realized lead
time or the final schedule to the learner. Earlier publication revisions cannot
rescue a refused last revision. No odds reconstruction or outcome imputation.
"""

import math
from collections import defaultdict
from datetime import datetime, timedelta

from app.utils.aggregation import PRICE_READ_KEY, SOURCE_WEIGHTS, stored_price_read
from app.utils.probability_eligibility import is_refused
from app.utils.publication_reader import TIME_BASIS
from scripts.evals.blend_replay_reliability import lookahead_violations

from app.utils.learned_blend import (
    BASIS,
    FLOOR,
    Quote,
    Reading,
    Settled,
    Snapshot,
    _clock,
    _features,
    _loss,
    _prob,
    by_horizon,
    fit_shadow,
)

SOURCES = ("betting", "kalshi", "polymarket", "espn", "stat_model")
PRICE = "published_pregame_home_win"
PER_WINDOW = 500

# Bound indexed event lookups BEFORE touching the revision table. Pick by rev
# (commit order), including nulls. Grouping uses hours, independent of DST.
SQL = """
WITH recent AS MATERIALIZED (
    SELECT e.* FROM (VALUES (CAST(:start_train AS timestamptz), CAST(:start_validation AS timestamptz)),
                          (CAST(:start_validation AS timestamptz), CAST(:start_test AS timestamptz)),
                          (CAST(:start_test AS timestamptz), CAST(:as_of AS timestamptz))) w(lo, hi)
    CROSS JOIN LATERAL (
        SELECT id, sport_id, commence_time, completed_at, home_score, away_score
        FROM events
        WHERE status = 'completed' AND home_score <> away_score
          AND commence_time >= w.lo
          AND commence_time < w.hi
          AND completed_at > commence_time AND completed_at <= CAST(:as_of AS timestamptz)
        ORDER BY commence_time DESC, id DESC LIMIT :cap
    ) e
)
SELECT e.id AS event_id, e.commence_time AS start, e.completed_at AS settled_at,
       e.home_score, e.away_score, s.key AS sport, r.*
FROM recent e JOIN sports s ON s.id = e.sport_id
CROSS JOIN LATERAL (
    SELECT DISTINCT ON (bin)
        CASE WHEN e.completed_at - p.recorded_at >= interval '720 hours' THEN 3
             WHEN e.completed_at - p.recorded_at >= interval '168 hours' THEN 2
             WHEN e.completed_at - p.recorded_at >= interval '24 hours' THEN 1
             ELSE 0 END AS bin,
        p.recorded_at, p.rev, p.event_status, p.sources, p.source_clocks,
        p.blend_probability
    FROM probability_publications p
    WHERE p.event_id = e.id AND p.recorded_at < e.commence_time
      AND p.recorded_at < e.completed_at
    ORDER BY bin, p.rev DESC
) r
ORDER BY e.id, r.rev DESC
"""


def parameters(as_of):
    _clock(as_of)
    return {
        "as_of": as_of,
        "start_test": as_of - timedelta(days=30),
        "start_validation": as_of - timedelta(days=60),
        "start_train": as_of - timedelta(days=90),
        "cap": PER_WINDOW,
    }


def _admit(row, as_of):
    at, start, end = row["recorded_at"], row["start"], row["settled_at"]
    if not _clock(at) < _clock(start) < _clock(end) <= _clock(as_of):
        raise ValueError("bad settlement ordering")
    home, away = row["home_score"], row["away_score"]
    if (
        home is None
        or away is None
        or home == away
        or row["event_status"] != "scheduled"
    ):
        raise ValueError("unresolved or non-pregame")
    bag, clocks = row["sources"], row["source_clocks"]
    if not isinstance(bag, dict) or not isinstance(clocks, dict):
        raise TypeError("missing source evidence")
    if lookahead_violations({**row, "kind": "served", "at": at}):
        raise ValueError("unsafe publication")
    quotes = []
    for key in sorted(SOURCE_WEIGHTS.keys() & bag.keys()):
        entry = bag[key]
        if not isinstance(entry, dict) or key == "final_result":
            raise ValueError("undated or resolved input")
        value = _prob(entry["value"])
        stamp = datetime.fromisoformat(entry["updated_at"])
        if _clock(datetime.fromisoformat(clocks[key])) != _clock(stamp) or stamp > at:
            raise ValueError("unbound clock")
        # A stored read is stronger than the update stamp. Never fall back on
        # a broken binding. For older publications use the frozen update clock.
        bound = stored_price_read(entry, value)
        if PRICE_READ_KEY in entry and not bound:
            raise ValueError("broken observed price")
        observed = datetime.fromisoformat(bound["observed_at"]) if bound else stamp
        if _clock(observed) > _clock(stamp):
            raise ValueError("inverted reading")
        # Apply the publisher's refusal before the optional price binding
        # is stripped. Only these quotes feed BOTH matched losses and shadow.
        if is_refused(entry):
            continue
        books = bag.get("betting_book_count", 0) if key == "betting" else 0
        quotes.append(
            Quote(key, value, observed, at, books, entry=entry if bound else None)
        )
    if not quotes:
        raise ValueError("no stamped sources")
    event = str(row["event_id"])
    reading = Reading(
        event, at, end, _prob(row["blend_probability"]), int(home > away), False, PRICE
    )
    snapshot = Snapshot(
        event,
        event,
        row["sport"],
        at,
        None,
        False,
        tuple(quotes),
        BASIS,
        phase_only=True,
    )
    return reading, Settled(snapshot, end, reading.won)


def _paired(rows, left, right):
    n = len(rows)
    result = {"n": n, "status": "reported" if n >= FLOOR else "withheld_low_n"}
    for i, key in enumerate(("brier", "log_loss")):
        a = b = delta = None
        if n >= FLOOR:
            a = math.fsum(_loss(p, y)[i] for p, _, y in rows) / n
            b = math.fsum(_loss(q, y)[i] for _, q, y in rows) / n
            delta = a - b
        result[key] = {left: a, right: b, "delta": delta}
    return result


def _shadow(admitted, bounds):
    # Do not let divergence fallback or missing inputs quietly substitute a
    # different heuristic. Only identical replays enter training or testing.
    replay = []
    for reading, settled in admitted:
        try:
            _, prior, sources, _ = _features(settled.snapshot)
        except (TypeError, ValueError):
            continue
        if len(sources) >= 2 and abs(prior - reading.probability) <= 1e-6:
            replay.append(settled)
    lo, hi = bounds["start_validation"], bounds["start_test"]
    history = [s for s in replay if s.settled_at < hi]
    forward = [s for s in replay if s.snapshot.as_of >= hi]
    paired = []
    if sum(s.settled_at < lo for s in history) >= FLOOR and forward:
        study = fit_shadow(history, fit_until=lo, validate_until=hi)
        for s in forward:
            predictions = study.shadow(s.snapshot)
            if predictions["eligible"]:
                paired.append((predictions["shadow"], predictions["heuristic"], s.won))
    return {
        **_paired(paired, "learned", "heuristic"),
        "basis": "validated_forward_pregame_exact_replay",
        "history_n": len(history),
        "forward_n": len(forward),
        "heuristic_weights": {k: SOURCE_WEIGHTS[k] for k in SOURCES},
    }


def summarize(rows, as_of):
    """One price per event per bucket, one per event for matched comparisons."""
    readings, latest = [], []
    seen = set()
    refused = 0
    for row in sorted(rows, key=lambda r: (r["event_id"], -r["rev"])):
        first = row["event_id"] not in seen
        seen.add(row["event_id"])
        try:
            reading, settled = _admit(row, as_of)
        except (ValueError, TypeError, KeyError, OverflowError):
            refused += 1
            continue
        readings.append(reading)
        if first:
            latest.append((reading, settled))

    matches = defaultdict(list)
    for reading, settled in latest:
        for q in settled.snapshot.quotes:
            if q.source in SOURCES:
                matches[q.source].append(
                    (reading.probability, q.probability, reading.won)
                )
    bounds = parameters(as_of)
    result = by_horizon(readings, price_basis=PRICE, pregame_four=True)
    common = {
        "clock": TIME_BASIS,
        "as_of": as_of.isoformat(),
        "scope": f"latest {PER_WINDOW} decisive completed games by start in each of three 30-day windows",
        "settlement_clock": "events.completed_at",
        "events_with_publications": len(seen),
        "refused_revisions": refused,
        "minimum_n": FLOOR,
    }
    result["by_horizon"].update(
        common, selection="last pregame revision per event and settlement horizon"
    )
    result["blended_vs_sources"] = {
        **common,
        "price_basis": PRICE,
        "selection": "last pregame revision per event vs each source in that same bag",
        "events_scored": len(latest),
        "delta_basis": "first loss minus second, negative favors first",
        "sources": {key: _paired(matches[key], "blend", "source") for key in SOURCES},
        "shadow": _shadow(latest, bounds),
    }
    return result
