"""Pure offline preflight. No service imports, network, file or database writes.

Requires independently pinned seven-panel output and a contemporaneous
clearance receipt for the entire union. A digest binds content, never proves
the authority or completeness of its issuer. No historical backfill or client
timestamp in a live seal body. Keep blind output and private keys separate.

The seven-panel compiler supplies member_facts. Each receipt leg must carry
its own current probability in [0, 1] and the same story as at freeze. Never
fill missing offer-time prices from the manifest or upgrade a historical pin.
"""

import json
import re
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256

from .archetype_expansion import competitive_trial_pair
from .blind_trial import verify_seven_draw
from .exposure import choice_identity
from .grade_checks import _utc
from .schema import sha256_json
from .split_guard import subject_keys


def require(ok):
    if not ok:
        raise ValueError("incomplete or mismatched handoff evidence")


def text(value, limit):
    require(type(value) is str and value.strip() == value and 0 < len(value) <= limit)
    return value


def _digest(value):
    return sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def _roles(panels):
    require(
        len(panels) == 7 and sorted(len(p["draw"]) for p in panels) == [2] + [3] * 6
    )
    roles = {}
    selected = set()
    for i, p in enumerate(panels):
        changes, shared = p["changes"], p["shared"]
        require(
            len(changes) == 5
            and all(len(t) == 2 for t in changes)
            and len(shared) == 15
        )
        require(set(p["draw"]) <= set(shared))
        for pair in changes:
            for k, arm in zip(pair, ("baseline", "challenger"), strict=True):
                roles[k] = (i, arm)
                selected.add(k)
        for k in shared:
            roles[k] = (i, "common")
        selected.update(p["draw"])
    require(len(roles) == 175 and len(selected) == 90)
    return roles, selected


def seal_body(batch, blind, manifest, receipt, *, manifest_pin, receipt_pin, at):
    """Build only the body for #16361. The URL parameter participates in its hash."""
    require(re.fullmatch(r"label-drafts-[a-z0-9][a-z0-9_-]{0,49}", batch))
    require(
        sha256_json(manifest) == manifest_pin and sha256_json(receipt) == receipt_pin
    )
    require(receipt["manifest_sha256"] == manifest_pin and receipt["batch_id"] == batch)
    require(
        manifest["certified"] is True and manifest["blind_sha256"] == sha256_json(blind)
    )
    require(
        manifest["common_probability"] == [4, 21] and manifest["audit"]["cards"] == 175
    )
    require(
        all(
            receipt.get(k) is True
            for k in (
                "history_complete",
                "active_roster_complete",
                "first_offer_pending",
                "checker_pass",
            )
        )
    )
    now = _utc(at)
    require(
        _utc(manifest["stamp"])
        <= _utc(receipt["checked_at"])
        <= now
        < _utc(receipt["expires"])
    )
    roles, selected = _roles(manifest["panels"])
    mapping = manifest["mapping"]
    faces = {x["draft_id"]: x["card"] for x in blind}
    require(
        len(blind) == len(faces) == 90
        and faces.keys() == mapping.keys()
        and set(mapping.values()) == selected
    )
    forecasts = {r["key"]: r for r in manifest["forecast"]}
    require(
        len(manifest["forecast"]) == 175
        and roles.keys() == forecasts.keys() == receipt["pairs"].keys()
    )
    frozen = manifest.get("member_facts")
    require(isinstance(frozen, dict) and len(frozen) == 350)
    used = set()
    require(len({r["display_hash"] for r in forecasts.values()}) == 175)
    for k, r in forecasts.items():
        approval = receipt["pairs"][text(k, 120)]
        require(approval["members"] == r["members"] and len(r["members"]) == 2)
        require(
            approval["display_hash"] == r["display_hash"]
            and approval["pair_clear"] is True
        )
        require(
            r["verified"] is True
            and _utc(r["frozen"]) <= _utc(manifest["stamp"]) <= now < _utc(r["expires"])
        )
        require(r["panel"] == roles[k][0])
        family = text(r.get("bridge_family"), 80)
        left, right = r["members"]
        # The blind display hash cannot attest hidden prices. A positive
        # review flag alone cannot attest the spread at either observation.
        for facts in (frozen, receipt["legs"]):
            a, b = facts.get(left), facts.get(right)
            require(isinstance(a, dict) and isinstance(b, dict))
            require(
                competitive_trial_pair(
                    family, a.get("probability"), b.get("probability")
                )
            )
        for leg in r["members"]:
            item = receipt["legs"][text(leg, 256)]
            require(
                item["story"] == frozen[leg].get("story")
                and item["eligible"] is True
                and item["active_game"] is False
                and item["visible"] is True
                and item["retired"] is False
                and item["unseen"] is True
                and item["reserved"] is False
            )
            root = text(item["component"], 256).casefold()
            story = text(item["story"], 256).casefold()
            require(("root", root) not in used and ("story", story) not in used)
            used.update({("root", root), ("story", story)})
        require(
            all(
                type(r[v]) in (float, int) and 0 <= r[v] <= 1
                for v in ("max_e1", "residual")
            )
        )
    try:
        verify_seven_draw(blind, manifest)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("incomplete or mismatched handoff evidence") from exc
    items = {}
    for token, k in sorted(mapping.items()):
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,119}", token))
        r = forecasts[k]
        require(sha256_json(faces[token]) == r["display_hash"])
        panel, arm = roles[k]
        items[token] = {
            # #16361 binds each answer to the blind draft. Keep the forecast key private.
            "item_key": token,
            "arm": arm,
            "generator_family": text(r["bridge_family"], 80),
            "atom_ids": list(r["members"]),
            "story_cluster_ids": [receipt["legs"][x]["story"] for x in r["members"]],
            "frozen_scores": {
                "max_e1": r["max_e1"],
                "residual": r["residual"],
                "panel": panel,
                "display_sha256": r["display_hash"],
                "union_sha256": manifest_pin,
                "receipt_sha256": receipt_pin,
            },
        }
    body = {
        "snapshot_id": text(receipt["snapshot_id"], 120),
        "is_historical_backfill": False,
        "items": items,
    }
    body["manifest_sha256"] = _digest({"batch_id": batch, **body})
    return body


def reserve_daily(rows, *, days, blocked):
    """Accept only the exact candidate split, never fill a shortfall with repeats."""
    require(len(days) == len(set(days)) == 8)
    require(Counter(len(r["legs"]) for r in rows) == {1: 15, 2: 15})
    used = {text(x, 256).casefold() for x in blocked}
    for r in rows:
        require(
            r["brief_clear"] is True
            and r["approved_copy"] is True
            and r["exposure_clear"] is True
        )
        require(set(days) <= set(r["eligible_days"]))
        p = []
        for leg in r["legs"]:
            require(
                leg["active_game"] is False
                and leg["current"] is True
                and leg["eligible"] is True
            )
            root = text(leg["component"], 256).casefold()
            require(root not in used)
            used.add(root)
            v = leg["probability"]
            require(type(v) in (float, int) and 0 <= v <= 1)
            p.append(v)
        if len(p) == 1:
            require(0.15 <= p[0] <= 0.85)
        else:
            require(
                Decimal(".08")
                <= abs(Decimal(str(p[0])) - Decimal(str(p[1])))
                <= Decimal(".30")
            )
            require(
                r["structural"] is True
                and r["monotone"] is False
                and r["pair_clear"] is True
            )
    return deepcopy(rows)


def pool_counts(a, files, *, through):
    """Historical sibling inventory. Never treat a raw market as a clearance."""
    g = deepcopy(a.groups)
    rows = files("fresh_pools_and_clearance/w9_candidate_pool_raw.json")["markets"]
    # Recheck both sides in this catalog. An earlier resolution can have a
    # different atom ID, and unresolved choices have no prior root at all.
    choices = getattr(getattr(a, "extra", None), "choices", None)
    require(
        isinstance(choices, (set, frozenset))
        and all(
            isinstance(k, str) and re.fullmatch(r"fun:[0-9a-f]{64}", k) for k in choices
        )
    )

    def aliases(value):
        # As in split_guard, a missing subject is not a shared identity.
        return [("deny_alias", k) for k in sorted(subject_keys(value) - {"unknown"})]

    late = set()
    # Include even filtered, unavailable and exposure-only connectors.
    # subject_keys is deliberately conservative and is never match evidence.
    for x in [*a.atoms.values(), *rows]:
        g.add(x)
        source = x.get("source") or x.get("venue")
        external = x.get("external_id")
        if (
            choices
            and source
            and external is not None
            and choice_identity(f"fun:{source}:{external}") in choices
        ):
            late.add(("atom", x["atom_id"]))
        identities = [("atom", x["atom_id"])]
        for field in (
            "sem__primary_entity",
            "sem__secondary_entity",
            "primary_entity",
            "secondary_entity",
            "entity_key",
            "normalized_subject_key",
            "alias_subject_id",
            "entity_key_struct",
        ):
            v = x.get(field)
            if isinstance(v, str):
                identities.extend(aliases(v))
        g.join(identities)
    for identity in list(g.parent):
        if identity[0] == "entity":
            g.join([identity, *aliases(identity[1])])
    denied = {g.find(k) for k in a.seen | a.reserved | late}
    denied.update(
        g.find(("atom", x["atom_id"]))
        for x in [*a.atoms.values(), *rows]
        if x.get("is_sealed_eval")
    )
    keys = {
        (c["source"], c["market_external_id"])
        for c in files("fresh_pools_and_clearance/dec19_market_clearance.jsonl")
    }

    def root(x):
        return g.find(("atom", x["atom_id"]))

    result = {"raw": len(rows)}
    rows = [x for x in rows if root(x) not in denied]
    result.update(
        outside_known=len(rows),
        components=len({root(x) for x in rows}),
        older_matches=sum((x["source"], x["external_id"]) in keys for x in rows),
    )
    deadline = _utc(through)

    def resolution(x):
        try:
            return _utc(x.get("resolution_date"))
        except (TypeError, ValueError):
            return None

    result["missing_or_naive_resolution"] = sum(resolution(x) is None for x in rows)
    viable = [
        x
        for x in rows
        if (x.get("volume_24h") or 0) > 0
        and (end := resolution(x)) is not None
        and end > deadline
        and 0.15 <= x["p_market"] <= 0.85
    ]
    result.update(
        window=len(viable), window_groups=len({root(x) for x in viable}), certified=0
    )
    return result
