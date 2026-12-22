"""Structural offer exclusions. No votes, market text, or taste scores needed."""

from __future__ import annotations

import json

from .schema import sha256_json
from .split_guard import story_components


def _grader_key(grader):
    return (
        "*"
        if not isinstance(grader, str)
        or not grader
        or grader != grader.strip()
        or grader.lower() in ("unknown", "grader:unknown")
        else sha256_json(["exposure", grader])
    )


def choice_identity(key):
    """Carry an unmatched venue key even before its atom is in the catalog."""
    return "fun:" + sha256_json(["prior_choice", key])


def _choice_exposures(conn, *, audience="*", component_parent=None):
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

    # A single can predate its market. Retain the exact venue key even when
    # there is no bound atom. Legacy pair slates own a different fun: format.
    for grader, slate, item in conn.execute(
        """SELECT grader_id,slate_id,item_key FROM unified_judgments
           WHERE surface IN ('label_triage','discover') AND target_kind='single_atom'
             AND item_key GLOB 'fun:*' AND COALESCE(slate_id,'') NOT LIKE 'label-fun-pairs%'"""
    ):
        owner = _grader_key(grader)
        if audience != "*" and owner not in ("*", audience):
            continue
        if (
            component_parent
            and grader == component_parent["grader_id"]
            and slate == component_parent["assignment_id"]
        ):
            continue
        venue, _, external = item[4:].partition(":")
        if not all(part and part == part.strip() for part in (venue, external)):
            raise ValueError("uncertain venue exposure")
        yield owner, choice_identity(item)


def _resolved_choices(conn, bindings):
    """Match both sides even when the other member still has no identity."""
    choices = {}
    for grader, identity in bindings:
        if identity.startswith("fun:"):
            choices.setdefault(identity, set()).add(grader)
    if choices:
        for source, external, mid, story in conn.execute(
            """SELECT source,external_id,market_id,story_cluster_id FROM market_atoms
               WHERE atom_kind IN ('binary_market','field_market')"""
        ):
            for ref in (f"fun:{source}:{external}", f"market:{mid}"):
                for grader in choices.get(choice_identity(ref), ()):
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


def _numeric_exposures(conn, *, audience="*", component_parent=None):
    """Retain every numeric member across absences. Never relabel a judgment.

    Use the same opaque member references as comparison history. A matching
    id can exclude multiple stories but cannot prove any grade belongs to one.
    """
    from .reconcile import _extract_market_ids_from_key

    for grader, slate, item, stored in conn.execute(
        """SELECT grader_id,slate_id,item_key,market_ids_json FROM unified_judgments
           WHERE surface IN ('label_triage','discover')
             AND target_kind IN ('single_atom','combination')
             AND (item_key GLOB 'market:*' OR item_key GLOB 'futures:*'
                  OR item_key GLOB 'bundle:*')"""
    ):
        owner = _grader_key(grader)
        if audience != "*" and owner not in ("*", audience):
            continue
        if (
            component_parent
            and grader == component_parent["grader_id"]
            and slate == component_parent["assignment_id"]
        ):
            continue
        ids = _extract_market_ids_from_key(item)
        saved = json.loads(stored) if stored is not None else None
        if (
            not ids
            or any(mid <= 0 for mid in ids)
            or len(set(ids)) != len(ids)
            or not isinstance(saved, list)
            or not all(type(mid) is int for mid in saved)
            or sorted(saved) != sorted(ids)
        ):
            raise ValueError("uncertain numeric exposure")
        for mid in ids:
            yield owner, choice_identity(f"market:{mid}")


def snapshot_exposures(conn):
    """Carry the original audience of offers, including all unanswered sides."""
    result = inherited_exposures(conn)
    result.update(_choice_exposures(conn))
    result.update(_numeric_exposures(conn))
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
    bindings.update(
        _choice_exposures(conn, audience=audience, component_parent=component_parent)
    )
    bindings.update(
        _numeric_exposures(conn, audience=audience, component_parent=component_parent)
    )
    applicable = {
        (grader, identity)
        for grader, identity in bindings
        if audience == "*" or grader in ("*", audience)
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

    def applies(grader):
        # Missing or contradictory attribution is an exposure for everyone.
        # It never becomes a preference for any named grader.
        return audience == "*" or _grader_key(grader) in ("*", audience)

    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name='comparison_exposure' AND type='table'"
    ).fetchone():
        for grader, atom in conn.execute(
            "SELECT grader_id,atom_id FROM comparison_exposure"
        ):
            if applies(grader):
                add_members([atom])

    if component_parent is not None and (
        current_batch != 3
        or component_parent["batch"] != 2
        or audience == "*"
        or component_parent["grader_id"] != grader_id
    ):
        raise ValueError("invalid component parent")
    # Only structural columns, including the development partner of a
    # reserved or unusable comparison. Do not read any sealed responses.
    for grader, story, left, right, slate in conn.execute(
        """SELECT grader_id,story_cluster_id,atom_ids_json,right_atom_ids_json,slate_id
           FROM unified_judgments"""
    ):
        if not applies(grader):
            continue
        if (
            component_parent
            and grader == grader_id
            and slate == component_parent["assignment_id"]
        ):
            continue
        if story:
            seen.add(story)
        for members in (left, right):
            if members is not None:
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
            if not applies(study.get("grader_id")):
                continue
            for c in study["cards"]:
                add_members(c["atom_ids"])
                add_members(c["right_atom_ids"])
    blocked = {components[s] for s in seen if s in components}
    return {s for s, group in components.items() if group in blocked}, components
