"""Reviewed initials that readers type for one person (#11617).

An entry names a person, never an award, a season, a market or a number. Search
uses the full name to look things up and keeps what the reader typed for the
echo, the logs and the cache key. A plain list in the code: no database write and
no call to a provider while a reader waits.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class ReviewedPersonAlias:
    alias: str
    canonical_name: str
    sport_key: str
    provider: str
    provider_id: str
    evidence_url: str


# The league's own player page (read 2026-10-25) gives this full name and uses
# these initials for him. `teams.roster_players` holds the same full name under
# ESPN athlete 4278073; the number in the page's address is the league's own id,
# not ESPN's. His team is left out on purpose: a trade does not rename a person.
REVIEWED_PERSON_ALIASES: tuple[ReviewedPersonAlias, ...] = (
    ReviewedPersonAlias(
        alias="sga",
        canonical_name="Shai Gilgeous-Alexander",
        sport_key="basketball_nba",
        provider="espn",
        provider_id="4278073",
        evidence_url="https://www.nba.com/player/1628983/shai-gilgeous-alexander",
    ),
)


def resolve_reviewed_person_alias(
    query: str,
    *,
    kind: str | None = None,
    sport_key: str | None = None,
    aliases: Sequence[ReviewedPersonAlias] | None = None,
) -> ReviewedPersonAlias | None:
    """The one person a WHOLE query names by reviewed initials, or None.

    Only case and outer spaces are ignored. A prefix, a piece of a longer word,
    dotted initials and a longer query ("SGA MVP") are not aliases, and nothing is
    guessed for initials nobody reviewed. Another sport's filter, or an asked-for
    kind that is not a person, never gets a person.

    Entries that disagree about who the initials name return None: their order
    never picks a winner. An entry with a missing field refuses the whole set
    rather than dropping out of it, so a half-written rival cannot be overlooked.
    """
    if kind not in (None, "person"):
        return None
    key = query.strip().casefold()
    if not key:
        return None
    records = REVIEWED_PERSON_ALIASES if aliases is None else aliases
    candidates = [
        record
        for record in records
        if record.alias.strip().casefold() == key
        and (sport_key is None or record.sport_key in ("", sport_key))
    ]
    if not candidates or any(
        not all(
            value.strip()
            for value in (
                record.canonical_name,
                record.sport_key,
                record.provider,
                record.provider_id,
                record.evidence_url,
            )
        )
        for record in candidates
    ):
        return None
    identities = {
        (record.sport_key, record.provider, record.provider_id, record.canonical_name)
        for record in candidates
    }
    return candidates[0] if len(identities) == 1 else None
