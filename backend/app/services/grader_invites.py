"""Labeled links that let friends and family in to grade (#16556, ruling 3A).

One link per person or group ("Mom", "Family group chat"), each with its own
on/off switch, so a link that got passed around can be stopped without touching
the others.

All of them live in one document in ``durable_state_snapshots``: there are a few
dozen at most, they are always read together, and it needs no new table. Every
change is a compare-and-swap, so two tabs changing links at once lose nothing.

A link's ``code`` is what opens it. It is kept as it is, because the owner has to
be able to copy the link again, and it stays out of log lines, errors and
addresses: admin requests name a link by its ``id``, and in the link itself it
comes after the ``#``, which a browser never sends to a server.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.durable_snapshots import (
    STATUS_CAS_MISS,
    STATUS_OK,
    publish_cas_snapshot,
    read_snapshot,
)
from app.utils.durable_state import DurableEnvelope, generation_for

IDENTITY = "grader-invites:global"
SCHEMA_VERSION = "grader-invites/v1"
#: The store's readers take an age limit. A link does not expire on its own.
MAX_AGE_S = 50 * 365 * 86_400

#: Where a link opens. The code is added to the end.
LINK_PREFIX = "https://www.bainluck.com/grade#invite="

MAX_LABEL_LENGTH = 60
MAX_INVITES = 200
_CAS_TRIES = 4

Invite = dict[str, Any]


class InvitesUnavailable(RuntimeError):
    """The stored links could not be read or saved, so nothing is known or changed."""


class InviteRefused(ValueError):
    """The change makes no sense as asked. The message is for the owner to read."""


class InviteNotFound(LookupError):
    """No link has that id."""


def invite_link(invite: Invite) -> str:
    """The address to send."""
    return LINK_PREFIX + invite["code"]


def clean_label(raw: str) -> str:
    """One line, single spaces. Raises when there is nothing left, or too much."""
    label = " ".join(raw.split())
    if not label:
        raise InviteRefused("Give the link a name, such as Mom.")
    if len(label) > MAX_LABEL_LENGTH:
        raise InviteRefused(f"Keep the name to {MAX_LABEL_LENGTH} characters.")
    return label


async def load_invites(db: AsyncSession) -> tuple[list[Invite], int | None]:
    """Every link, oldest first, and the generation a change must build on."""
    read = await read_snapshot(
        db, IDENTITY, expected_version=SCHEMA_VERSION, max_age_s=MAX_AGE_S
    )
    if read.missing:
        return [], None
    if not read.ok or read.envelope is None:
        raise InvitesUnavailable(read.status)
    return [dict(i) for i in read.envelope.payload["invites"]], read.envelope.generation


async def _change(db: AsyncSession, edit: Callable[[list[Invite]], Invite]) -> Invite:
    """Apply ``edit`` to the current links and save. Re-reads if somebody else saved first."""
    for _ in range(_CAS_TRIES):
        invites, generation = await load_invites(db)
        changed = edit(invites)
        now = datetime.now(UTC)
        result = await publish_cas_snapshot(
            db,
            DurableEnvelope.build(
                identity=IDENTITY,
                schema_version=SCHEMA_VERSION,
                payload={"invites": invites},
                generated_at=now,
                source="admin",
                # Always newer than the last, even within one millisecond.
                generation=max(generation_for(now), (generation or 0) + 1),
            ),
            expected_generation=generation,
        )
        if result["status"] == STATUS_OK:
            return changed
        if result["status"] != STATUS_CAS_MISS:
            raise InvitesUnavailable(result["status"])
    raise InvitesUnavailable("too many changes at once")


def _now() -> str:
    return datetime.now(UTC).isoformat()


async def create_invite(db: AsyncSession, label: str, *, owner_id: int) -> Invite:
    """A new link, on from the start."""
    name = clean_label(label)

    def add(invites: list[Invite]) -> Invite:
        for other in invites:
            if other["label"].casefold() == name.casefold():
                raise InviteRefused(f"There is already a link called {other['label']}.")
        if len(invites) >= MAX_INVITES:
            raise InviteRefused(f"There are already {MAX_INVITES} links.")
        now = _now()
        invite = {
            "id": secrets.token_hex(6),
            "code": secrets.token_urlsafe(16),
            "label": name,
            "active": True,
            "created_at": now,
            "created_by": int(owner_id),
            "changed_at": now,
        }
        invites.append(invite)
        return invite

    return await _change(db, add)


async def set_invite_active(db: AsyncSession, invite_id: str, active: bool) -> Invite:
    """Switch one link on or off. Its code stays, so switching back on revives the same link."""

    def switch(invites: list[Invite]) -> Invite:
        for invite in invites:
            if invite["id"] == invite_id:
                invite["active"] = bool(active)
                invite["changed_at"] = _now()
                return invite
        raise InviteNotFound(invite_id)

    return await _change(db, switch)
