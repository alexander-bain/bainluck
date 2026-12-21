"""Structural offer exclusions. No votes, market text, or taste scores needed."""

from __future__ import annotations

import json

from .schema import sha256_json
from .split_guard import story_components


def _grader_key(grader):
    return (
        "*"
        if not grader or grader.lower() in ("unknown", "grader:unknown")
        else sha256_json(["exposure", grader])
    )


def choice_identity(key):
    """Carry an unmatched venue key even before its atom is in the catalog."""
    return "fun:" + sha256_json(["prior_choice", key])


def _choice_exposures(conn):
    # Only structural keys. No answers, text, or titles are read. Earlier
    # valid exports may predate the index of unresolved comparison sides.
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='comparison_keys'"
    ).fetchone():
        yield from conn.execute("SELECT grader_key,identity FROM comparison_keys")
    for grader, left, right in conn.execute(
        """SELECT grader_id, json_extract(shown_text_json,'$.left_keys'),
                  json_extract(shown_text_json,'$.right_keys')
           FROM unified_judgments WHERE surface='label_fun_choice'"""
    ):
        for side in (left, right):
            if side is None:
                continue
            keys = json.loads(side)
            if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
                raise ValueError("unresolved prior comparison")
            for key in keys:
                yield _grader_key(grader), choice_identity(key)


def _resolved_choices(conn, bindings):
    """Match both sides even when the other member still has no identity."""
    choices = {}
    for grader, identity in bindings:
        if identity.startswith("fun:"):
            choices.setdefault(identity, set()).add(grader)
    if choices:
        for source, external, story in conn.execute(
            """SELECT source,external_id,story_cluster_id FROM market_atoms
               WHERE atom_kind IN ('binary_market','field_market')"""
        ):
            for grader in choices.get(choice_identity(f"fun:{source}:{external}"), ()):
                yield grader, story


def inherited_exposures(conn):
    """Opaque grader and story memberships only, including absent stories."""
    data = dict(
        conn.execute(
            "SELECT key,value_json FROM run_metadata WHERE key IN ('prior_offers_v1','prior_snapshot_id','atomize_summary')"
        )
    )
    expected = json.loads(data.get("atomize_summary", "{}")).get("prior_offers_digest")
    if (
        "prior_snapshot_id" not in data
        and expected is None
        and "prior_offers_v1" not in data
    ):
        return set()
    bindings = json.loads(data.get("prior_offers_v1", "null"))
    if not isinstance(bindings, list) or sha256_json(bindings) != expected:
        raise ValueError("missing or changed predecessor exposures")
    return {(g, s) for g, s in bindings}


def snapshot_exposures(conn):
    """Carry the original audience of offers, including all unanswered sides."""
    result = inherited_exposures(conn)
    result.update(_choice_exposures(conn))
    result.update(_resolved_choices(conn, result))
    stories = dict(conn.execute("SELECT atom_id,story_cluster_id FROM market_atoms"))

    def add(grader, members):
        for member in members:
            if member not in stories or not stories[member]:
                raise ValueError("unresolved predecessor member")
            result.add((_grader_key(grader), stories[member]))

    for i in range(1, 6):
        row = conn.execute(
            "SELECT value_json FROM run_metadata WHERE key=?", (f"prospective_v1_{i}",)
        ).fetchone()
        if row:
            study = json.loads(row[0])
            for card in study["cards"]:
                add(study["grader_id"], card["atom_ids"] + card["right_atom_ids"])
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='comparison_exposure'"
    ).fetchone():
        for grader, aid in conn.execute(
            "SELECT grader_id,atom_id FROM comparison_exposure"
        ):
            add(grader, [aid])
    for grader, left, right in conn.execute(
        "SELECT grader_id,atom_ids_json,right_atom_ids_json FROM unified_judgments"
    ):
        add(grader, json.loads(left) + (json.loads(right) if right else []))
    return result


def offer_components(
    conn, grader_id=None, *, current_batch=None, component_parent=None
):
    """Map each story to an exposure component and identify blocked stories.

    Unlike a model feature or a preference, an exposure includes both members
    regardless of the answer. Resolve all identities transitively, including
    display names that bridge two different aliases. No vault answers are read.
    """
    held, components = story_components(conn)
    seen = set(held)
    audience = _grader_key(grader_id)
    bindings = inherited_exposures(conn)
    bindings.update(_choice_exposures(conn))
    applicable = {
        (grader, identity)
        for grader, identity in bindings
        if grader_id is None or grader in ("*", audience)
    }
    seen.update(
        identity for _, identity in applicable if not identity.startswith("fun:")
    )
    seen.update(story for _, story in _resolved_choices(conn, applicable))
    stories = dict(conn.execute("SELECT atom_id,story_cluster_id FROM market_atoms"))

    def add_members(members):
        if not isinstance(members, list):
            raise ValueError("unresolved offer roles")
        for aid in members:
            if not isinstance(aid, str) or aid not in stories:
                raise ValueError("unresolved prior exposure")
            seen.add(stories[aid])

    # Comparison eligibility is a property of the whole. Prior exposure is
    # a property of each individual member. Never read a sealed outcome.
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name='comparison_exposure' AND type='table'"
    ).fetchone():
        add_members(
            [
                r[0]
                for r in conn.execute(
                    """SELECT atom_id FROM comparison_exposure WHERE
               ? IS NULL OR grader_id=? OR lower(grader_id) IN ('unknown','grader:unknown')""",
                    (grader_id, grader_id),
                )
            ]
        )
    # The structural index may be absent for historical comparisons.
    for left, right in conn.execute(
        """SELECT atom_ids_json, right_atom_ids_json
           FROM unified_judgments WHERE surface='label_fun_choice'
             AND (? IS NULL OR grader_id=? OR lower(grader_id) IN ('unknown','grader:unknown'))""",
        (grader_id, grader_id),
    ):
        for value in (left, right):
            if value is not None:
                add_members(json.loads(value))

    # Only the checked parent whole is intentionally revisited in Batch 3.
    # Every unrelated offer still blocks a child, including a right-side alias.
    if component_parent is not None and (
        current_batch != 3
        or component_parent["batch"] != 2
        or component_parent["grader_id"] != grader_id
    ):
        raise ValueError("invalid component parent")
    for story, left, right, slate in conn.execute(
        """SELECT story_cluster_id,atom_ids_json,right_atom_ids_json,slate_id
           FROM unified_judgments WHERE is_sealed_eval=0 AND (? IS NULL OR grader_id=?)""",
        (grader_id, grader_id),
    ):
        if component_parent and slate == component_parent["assignment_id"]:
            continue
        if story:
            seen.add(story)
        add_members(json.loads(left))
        if right is not None:
            add_members(json.loads(right))
    # A mixed bundle with a reserved first member must still exclude every
    # exposed development partner. Read membership only, never the response.
    for (members,) in conn.execute(
        """SELECT atom_ids_json FROM unified_judgments
           WHERE is_sealed_eval=1 AND json_array_length(atom_ids_json)>1
             AND (? IS NULL OR grader_id=? OR lower(grader_id) IN ('unknown','grader:unknown'))""",
        (grader_id, grader_id),
    ):
        add_members(json.loads(members))
    # Count an earlier offer even when it has no answers. Do not treat the
    # current frozen assignment as its own previous exposure on an exact retry.
    for i in range(1, 6):
        if i == current_batch:
            continue
        record = conn.execute(
            "SELECT value_json FROM run_metadata WHERE key=?", (f"prospective_v1_{i}",)
        ).fetchone()
        if record:
            study = json.loads(record[0])
            if i == 2 and component_parent == study:
                continue
            if grader_id is not None and study["grader_id"] != grader_id:
                continue
            for c in study["cards"]:
                add_members(c["atom_ids"])
                add_members(c["right_atom_ids"])
    blocked = {components[s] for s in seen if s in components}
    return {s for s, group in components.items() if group in blocked}, components
