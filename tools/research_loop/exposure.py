"""Structural offer exclusions. No votes, market text, or taste scores needed."""

from __future__ import annotations

import json

from .split_guard import subject_key


def offer_components(conn, grader_id=None, *, current_batch=None):
    """Map each story to an exposure component and identify blocked stories.

    Unlike a model feature or a preference, an exposure includes both members
    regardless of the answer. Resolve all identities transitively, including
    display names that bridge two different aliases. No vault answers are read.
    """
    parent = {}
    first = {}
    stories = {}
    seen = set()

    def root(story):
        while parent[story] != story:
            parent[story] = parent[parent[story]]
            story = parent[story]
        return story

    for aid, story, sealed, twin, ladder, event, alias, entity in conn.execute(
        """SELECT m.atom_id, m.story_cluster_id, m.is_sealed_eval,
                  m.twin_equivalence_id,m.entailment_group_id,m.parent_group_id,
                  m.alias_subject_id,s.primary_entity FROM market_atoms m
           LEFT JOIN atom_semantics s ON s.atom_id=m.atom_id"""
    ):
        parent.setdefault(story, story)
        stories[aid] = story
        if sealed or not story:
            seen.add(story)
        for tag, key in (
            ("twin", twin),
            ("ladder", ladder),
            ("event", event),
            ("subject", subject_key(alias)),
            ("subject", subject_key(entity)),
        ):
            if key and (tag != "subject" or key != "unknown"):
                parent[root(story)] = root(first.setdefault((tag, key), story))

    def add_members(members):
        if not isinstance(members, list):
            raise ValueError("unresolved offer roles")
        for aid in members:
            if not isinstance(aid, str) or aid not in stories:
                raise ValueError("unresolved prior exposure")
            seen.add(stories[aid])

    for story, left, right in conn.execute(
        """SELECT story_cluster_id,atom_ids_json,right_atom_ids_json
           FROM unified_judgments WHERE is_sealed_eval=0 AND (? IS NULL OR grader_id=?)""",
        (grader_id, grader_id),
    ):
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
            if grader_id is not None and study["grader_id"] != grader_id:
                continue
            for c in study["cards"]:
                add_members(c["atom_ids"])
                add_members(c["right_atom_ids"])
    components = {s: root(s) for s in parent}
    blocked = {components[s] for s in seen if s in components}
    return {s for s, group in components.items() if group in blocked}, components
