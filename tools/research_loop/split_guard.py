"""Read-only development admission for legacy splits, without opening the vault."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterable

from .contract_keys import contract_keys
from .subject_aliases import PATTERN_BY_ALIAS

QUESTION_START_RE = re.compile(
    r"^(?:will|does|do|is|can|has|are|would|have|could|should|might|may)\s+(?:the\s+)?", re.IGNORECASE
)


def subject_key(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").casefold().strip()
    # The atomizer prefixes its generated subject with ent_. The envelope
    # is not part of the subject supplied by the semantic extractor.
    text = text.removeprefix("ent_")
    return "".join(ch for ch in text if ch.isalnum())


def subject_keys(value: str | None) -> set[str]:
    """Keep full identities and possible subjects of generated question phrases.

    The existing atomizer can include a leading auxiliary in a three-word
    phrase. Never drop the original token or shorten two-word proper names.
    These alternate keys are for exclusion only, never a factual link.
    """
    name = unicodedata.normalize("NFKC", value or "").casefold().strip()
    keys = {subject_key(name)}
    if name.startswith("ent_"):
        phrase = name[4:].replace("_", " ")
        tail = QUESTION_START_RE.sub("", phrase, count=1)
        if tail != phrase and len(tail.split()) >= 2:
            keys.add(subject_key(tail))
    return keys - {""}


def _identity_keys(
    alias: str | None, primary: str | None, nicknames: dict[str, set[str]]
) -> set[str]:
    """Separate a generated title phrase from the named primary subject.

    Both the canonical patterns and the ent_ fallback can find a league or
    opponent first. A recognized alias must match the primary itself.
    Record possible short forms separately until we know which primary
    names actually occur. A place can come at either end of a club name.
    Exposure checks still use every clue through subject_keys.
    """
    names = subject_keys(primary) - {"unknown"}
    if not names:
        return subject_keys(alias) - {"unknown"}
    phrase = unicodedata.normalize("NFKC", alias or "").casefold().strip()
    name = unicodedata.normalize("NFKC", primary or "").casefold().strip()
    if not phrase.startswith("ent_"):
        pattern = PATTERN_BY_ALIAS.get(phrase)
        if pattern and not pattern.fullmatch(name.replace("_", " ")):
            return names
        return (names | subject_keys(alias)) - {"unknown"}

    phrase = phrase[4:].replace("_", " ")
    if subject_key(phrase) in names:
        return names
    phrase = QUESTION_START_RE.sub("", phrase, count=1)
    name_words = re.findall(r"[^\W_]+", name.removeprefix("ent_"))
    alias_words = re.findall(r"[^\W_]+", phrase)
    short, long = sorted((name_words, alias_words), key=len)
    width = len(short)
    if 2 <= width < len(long) and short == long[-width:]:
        nicknames.setdefault("".join(short), set()).add("".join(long))
    return names


def subject_components(
    rows: Iterable[tuple[str, str | None, str | None, str | None]],
) -> dict[str, str]:
    """Close subject aliases over the whole pool before any rank or price cut.

    A primary-name root can carry an alias bridge absent from this pool.
    Never use a split root here: a shared opponent or event is exposure,
    not evidence that the primary subjects are the same club.
    """
    parent: dict[str, str] = {}
    named: dict[str, str] = {}
    primaries: set[str] = set()
    nicknames: dict[str, set[str]] = {}

    def root(key: str) -> str:
        parent.setdefault(key, key)
        while key != parent[key]:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for atom_id, alias, primary, component in rows:
        if component:
            # A smaller, priced slice cannot disambiguate an alias that was
            # ambiguous in the full pool. Keep its original assignment.
            keys = (subject_keys(primary) - {"unknown"}) | {component}
        else:
            primaries.update(subject_keys(primary) - {"unknown"})
            keys = _identity_keys(alias, primary, nicknames)
            if not keys:
                continue
        roots = {root(key) for key in keys}
        representative = min(roots)
        for key in roots:
            parent[key] = representative
        named[atom_id] = representative

    # A generated phrase alone is only an exposure clue. Require both
    # spellings as primary names and a single full name for the short one.
    for short, candidates in nicknames.items():
        if short in primaries and len(candidates) == 1:
            (full,) = candidates
            if full in primaries:
                a, b = root(short), root(full)
                parent[max(a, b)] = min(a, b)
    return {atom: root(key) for atom, key in named.items()}


def primary_subjects(conn: sqlite3.Connection, blocked: frozenset[str]) -> dict[str, str]:
    """Bind primary names before book filtering without admitting excluded stories.

    A row without a price can join a nickname to its full name. It cannot
    contribute a candidate, a grade, or a common opponent to this map.
    """
    rows = conn.execute(
        """SELECT m.atom_id, m.alias_subject_id, s.primary_entity
           FROM market_atoms m LEFT JOIN atom_semantics s USING (atom_id)
           WHERE m.is_sealed_eval = 0
             AND m.story_cluster_id NOT IN (SELECT value FROM json_each(?))""",
        (json.dumps(sorted(blocked - {None})),),
    )
    return subject_components((aid, alias, primary, None) for aid, alias, primary in rows)


def story_components(conn: sqlite3.Connection) -> tuple[frozenset[str], dict[str, str]]:
    """Conservative quarantine, not a claim that two namesakes are identical.

    Exact venue keys and internal market keys are hard links. Shared normalized
    entity spellings are unresolved exposure risks even across alias fields.
    The roots are ephemeral. Never rewrite the original cluster assignments.
    """
    parent = {}
    first = {}
    held = set()
    columns = {r[1] for r in conn.execute("PRAGMA table_info(market_atoms)")}
    semantics = {r[1] for r in conn.execute("PRAGMA table_info(atom_semantics)")}
    keys = (
        "alias_subject_id",
        "twin_equivalence_id",
        "entailment_group_id",
        "parent_group_id",
        "market_id",
        "source",
        "external_id",
        "cv_fold",
    )
    selected = ["m." + k if k in columns else "NULL" for k in keys]
    join = ""
    if "atom_id" in semantics and "atom_id" in columns:
        join = " LEFT JOIN atom_semantics s ON s.atom_id=m.atom_id"
    for field in ("primary_entity", "secondary_entity"):
        selected.append("s." + field if join and field in semantics else "NULL")

    def root(story):
        while parent[story] != story:
            parent[story] = parent[parent[story]]
            story = parent[story]
        return story

    rows = conn.execute(
        "SELECT m.story_cluster_id,m.is_sealed_eval,"
        + ",".join(selected)
        + " FROM market_atoms m"
        + join
    )
    for (
        story,
        sealed,
        alias,
        twin,
        rung,
        event,
        market,
        source,
        external,
        fold,
        primary,
        secondary,
    ) in rows:
        parent.setdefault(story, story)
        if (
            sealed != 0
            or not (story or "").strip()
            or ("cv_fold" in columns and fold not in range(5))
        ):
            held.add(story)
        for tag, token in (
            *(("venue", key) for key in contract_keys(source, external)),
            ("market", market),
            ("twin", twin),
            ("ladder", rung),
            ("event", event),
            *(
                ("subject", x)
                for x in sorted(
                    subject_keys(alias) | subject_keys(primary) | subject_keys(secondary)
                )
            ),
        ):
            if token and (tag != "subject" or token != "unknown"):
                parent[root(story)] = root(first.setdefault((tag, token), story))
    # Both semantic entities arrive *after* atomization. A venue can disappear
    # before its replacement is characterized. Connect to the preserved
    # registry even when that earlier story has no current market row.
    if (
        "cv_fold" in columns
        and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='run_metadata'"
        ).fetchone()
        and conn.execute(
            "SELECT 1 FROM run_metadata WHERE key='prior_snapshot_id'"
        ).fetchone()
    ):
        from .atomize import _registry_digest
        from .schema import sha256_json

        pin = conn.execute(
            "SELECT value_json FROM run_metadata WHERE key='story_membership_v1'"
        ).fetchone()
        if not pin or json.loads(pin[0]) != _registry_digest(conn):
            raise ValueError("missing or changed predecessor split registry")
        for (tag, token), current in first.items():
            if tag != "subject":
                continue
            prior = conn.execute(
                "SELECT story_cluster_id,cv_fold,is_sealed_eval FROM story_membership "
                "WHERE identity_digest=?",
                (bytes.fromhex(sha256_json(["alias", token])),),
            ).fetchone()
            if prior:
                previous, fold, sealed = prior
                parent.setdefault(previous, previous)
                if sealed != 0 or fold not in range(5):
                    held.add(previous)
                parent[root(current)] = root(previous)
    # An unlinked copy can share exact wording with an event on another
    # venue. Compare inside SQLite and return only the affected story keys.
    if {
        "event_linked",
        "canonical_proposition",
        "taste_valid",
        "book_valid",
    } <= columns:
        held.update(
            row[0]
            for row in conn.execute(
                """SELECT DISTINCT story_cluster_id FROM market_atoms
                   WHERE event_linked=0 AND is_sealed_eval=0
                     AND book_valid=1 AND taste_valid=1
                     AND canonical_proposition IN (
                       SELECT canonical_proposition FROM market_atoms
                       WHERE event_linked<>0 AND trim(canonical_proposition)<>''
                     )"""
            )
        )
    if {"event_linked", "twin_equivalence_id"} <= columns:
        # The atomizer already gives punctuation, case and spacing variants
        # one twin key. Mark only linked twins with an unlinked counterpart.
        held.update(
            row[0]
            for row in conn.execute(
                """SELECT DISTINCT story_cluster_id FROM market_atoms
               WHERE event_linked=0 AND twin_equivalence_id IN (
                 SELECT twin_equivalence_id FROM market_atoms
                 WHERE event_linked<>0 AND trim(twin_equivalence_id)<>''
               )"""
            )
        )
    blocked = {root(story) for story in held}
    roots = {story: root(story) for story in parent}
    return frozenset(story for story, group in roots.items() if group in blocked), roots


def excluded_stories(conn: sqlite3.Connection) -> frozenset[str]:
    return story_components(conn)[0]
