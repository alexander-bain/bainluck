"""Offline check of E's offer-time Discover evidence. No feed client or sender.

The private response stays with E. This warehouse records its digest and every
returned position, including exclusions. Exact source-to-display mapping, as
well as capture authenticity, require independent E and Checker receipts.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from contextlib import closing

from .schema import sha256_json

REGISTRATION = "discover_offer_context_v1"
OBSERVATION = "discover_offer_observation_v1"
REASONS = {
    "reserved",
    "unresolved_identity",
    "ineligible",
    "prior_exposure",
    "game",
    "retired",
    "visibility",
    "duplicate",
    "unsupported_display",
    "no_eligible_challenger",
}


def register(db, path):
    """Pin N, request and identity before E observes the first page."""
    from .prospective import IDENTITY, _read, _require, _text, _connect, _get, _put

    spec = _read(path)
    _require(set(spec) == {*IDENTITY, "request", "window_seconds"})
    _require(all(_text(spec[k]) for k in IDENTITY))
    request = spec["request"]
    _require(set(request) == {"surface", "method", "path", "query", "context_sha256"})
    _require(
        request["surface"] == "web"
        and request["path"] == "/api/feed"
        and request["method"] == "GET"
    )
    _require(
        sha256_json(request["query"])
        == sha256_json({"limit": 20, "offset": 0, "event_pct": 0.15}),
        "wrong first page",
    )
    context = request["context_sha256"]
    _require(
        isinstance(context, str)
        and len(context) == 64
        and all(ch in "0123456789abcdef" for ch in context)
    )
    _require(type(spec["window_seconds"]) is int and 0 < spec["window_seconds"] <= 300)
    with closing(_connect(db, 5)) as conn, conn:
        existing = _get(conn, REGISTRATION)
        stamp = existing["registered_at"] if existing else datetime.now(UTC).isoformat()
        record = {"spec": spec, "registered_at": stamp}
        _put(conn, REGISTRATION, record, stamp)
        return {"registration_sha256": sha256_json(record), "n": 20}


def observe(db, path):
    """Store the first complete private page receipt before proposal selection."""
    from .prospective import _read, _require, _text, _time, _connect, _get, _put, _marks
    from .exposure import offer_components

    data = _read(path)
    with closing(_connect(db, 5)) as conn, conn:
        prereg = _get(conn, REGISTRATION)
        _require(
            prereg and data["registration_sha256"] == sha256_json(prereg),
            "missing Discover registration",
        )
        spec = prereg["spec"]
        _require(
            data["source"] == "observed_live_response"
            and data["status"] == 200
            and sha256_json(spec["request"]) == sha256_json(data["request"]),
            "wrong Discover source or context",
        )
        clock = datetime.now(UTC)
        start, end = _time(data["requested_at"]), _time(data["received_at"])
        _require(
            _time(prereg["registered_at"]) < start <= end <= clock,
            "invalid Discover capture clock",
        )
        response = data["response"]
        items, mapped = response["items"], data["members"]
        _require(
            isinstance(items, list)
            and isinstance(mapped, list)
            and len(mapped) == len(items) <= spec["request"]["query"]["limit"],
            "missing or extra observed positions",
        )
        excluded, _ = offer_components(conn, spec["grader_id"])
        page = []
        for index, (item, row) in enumerate(zip(items, mapped, strict=True), 1):
            _require(
                row["position"] == index and row["item_sha256"] == sha256_json(item),
                "observed order or content changed",
            )
            reason = row["exclusion"]
            if reason is None:
                ids = row["atom_ids"]
                _require(
                    isinstance(ids, list)
                    and ids
                    and all(map(_text, ids))
                    and len(ids) == len(set(ids)),
                    "unresolved Discover member",
                )
                _marks(conn, spec["snapshot_id"], ids, excluded, at=end)
                _require(_text(row["display_sha256"]))
            else:
                _require(reason in REASONS, "missing exclusion reason")
            page.append(
                {
                    "position": index,
                    "item_sha256": row["item_sha256"],
                    "exclusion": reason,
                    **(
                        {k: row[k] for k in ("atom_ids", "display_sha256")}
                        if reason is None
                        else {}
                    ),
                }
            )
        record = {
            k: data[k] for k in ("registration_sha256", "requested_at", "received_at")
        }
        record.update(
            response_sha256=sha256_json(response),
            page=page,
            edition={
                k: response[k] for k in ("edition", "edition_status") if k in response
            },
        )
        old = _get(conn, OBSERVATION)
        if not old:
            _require(
                (clock - start).total_seconds() <= spec["window_seconds"],
                "stale Discover observation",
            )
        _put(conn, OBSERVATION, record, clock.isoformat())
        return {"observation_sha256": sha256_json(record), **counts(record)}


def counts(record):
    reasons = Counter(r["exclusion"] for r in record["page"] if r["exclusion"])
    return {
        "observed": len(record["page"]),
        "excluded": dict(reasons),
        "eligible": len(record["page"]) - sum(reasons.values()),
    }


def verify(conn, plan, cards, at):
    from .prospective import IDENTITY, _require, _time, _get

    obs, reg = _get(conn, OBSERVATION), _get(conn, REGISTRATION)
    _require(
        reg
        and obs
        and plan.get("observation_sha256") == sha256_json(obs)
        and obs["registration_sha256"] == sha256_json(reg),
        "missing original Discover observation",
    )
    spec = reg["spec"]
    _require(all(spec[k] == plan[k] for k in IDENTITY), "wrong Discover assignment")
    _require(
        _time(obs["received_at"]) <= at
        and (at - _time(obs["requested_at"])).total_seconds() <= spec["window_seconds"],
        "stale Discover observation",
    )
    eligible = [r for r in obs["page"] if not r["exclusion"]]
    _require(len(cards) == len(eligible) > 0, "changed Discover denominator")
    for row, card in zip(eligible, cards, strict=True):
        side = card["discover_side"]
        ids = card["atom_ids"] if side == "left" else card["right_atom_ids"]
        _require(
            side in ("left", "right")
            and row["position"] == card.get("discover_position")
            and row["atom_ids"] == ids
            and row["display_sha256"] == sha256_json(card["display"][side]),
            "Discover display, order or members changed",
        )
    return {"requested": spec["request"]["query"]["limit"], **counts(obs)}
