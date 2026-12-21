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
    seen.update(
        story
        for grader, story in inherited_exposures(conn)
        if grader_id is None or grader in ("*", audience)
    )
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
    # Historical warehouses predate this index. Match exact identity fields
    # only, including partially resolved sides. Do not select answers or titles.
    old_keys = set()
    for left, right, lkeys, rkeys in conn.execute(
        """SELECT atom_ids_json, right_atom_ids_json,
             json_extract(shown_text_json,'$.left_keys'),
             json_extract(shown_text_json,'$.right_keys')
           FROM unified_judgments WHERE surface='label_fun_choice'
             AND (? IS NULL OR grader_id=? OR lower(grader_id) IN ('unknown','grader:unknown'))""",
        (grader_id, grader_id),
    ):
        for value in (left, right):
            if value is not None:
                add_members(json.loads(value))
        for value in (lkeys, rkeys):
            if value is not None:
                keys = json.loads(value)
                if not isinstance(keys, list) or not all(
                    isinstance(k, str) for k in keys
                ):
                    raise ValueError("unresolved prior comparison")
                old_keys.update(keys)
    if old_keys:
        for source, external, story in conn.execute(
            """SELECT source,external_id,story_cluster_id FROM market_atoms
               WHERE atom_kind IN ('binary_market','field_market')"""
        ):
            if f"fun:{source}:{external}" in old_keys:
                seen.add(story)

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
