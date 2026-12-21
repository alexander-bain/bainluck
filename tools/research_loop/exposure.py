"""Structural offer exclusions. No votes, market text, or taste scores needed."""

from __future__ import annotations

import json

from .split_guard import story_components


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
    stories = dict(conn.execute("SELECT atom_id,story_cluster_id FROM market_atoms"))

    def add_members(members):
        if not isinstance(members, list):
            raise ValueError("unresolved offer roles")
        for aid in members:
            if not isinstance(aid, str) or aid not in stories:
                raise ValueError("unresolved prior exposure")
            seen.add(stories[aid])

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
