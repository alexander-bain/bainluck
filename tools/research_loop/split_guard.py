"""Read-only development admission for legacy splits, without opening the vault."""

from __future__ import annotations

import sqlite3
import unicodedata


def subject_key(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").casefold()
    return "".join(ch for ch in text if ch.isalnum())


def story_components(conn: sqlite3.Connection) -> tuple[frozenset[str], dict[str, str]]:
    """Quarantine whole connected components intersecting any sealed story.

    Use opaque structural identities only. Never reassign a vault record, infer a
    label, or read wording here. New snapshot creation also binds normalized
    wording. Existing catalogs need a separate wording audit before import.
    """
    parent: dict[str, str] = {}
    first: dict[tuple[int, str], str] = {}
    held = set()
    columns = {r[1] for r in conn.execute("PRAGMA table_info(market_atoms)")}
    keys = [
        name
        for name in (
            "alias_subject_id",
            "twin_equivalence_id",
            "entailment_group_id",
            "parent_group_id",
        )
        if name in columns
    ]

    def root(story):
        while parent[story] != story:
            parent[story] = parent[parent[story]]
            story = parent[story]
        return story

    query = (
        "SELECT "
        + ",".join(["story_cluster_id", "is_sealed_eval", *keys])
        + " FROM market_atoms"
    )
    for story, sealed, *tokens in conn.execute(query):
        parent.setdefault(story, story)
        if sealed != 0 or not story:
            held.add(story)
        for index, token in enumerate(tokens):
            if keys[index] == "alias_subject_id":
                token = subject_key(token)
            if token:
                parent[root(story)] = root(first.setdefault((index, token), story))
    blocked = {root(story) for story in held}
    roots = {story: root(story) for story in parent}
    return frozenset(story for story, group in roots.items() if group in blocked), roots


def excluded_stories(conn: sqlite3.Connection) -> frozenset[str]:
    return story_components(conn)[0]
