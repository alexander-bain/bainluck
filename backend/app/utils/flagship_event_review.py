"""Build a private Discover draft batch from an offline event snapshot (#12288).

The allowlist selects which complete editions to review. Only the existing event
selector decides membership. No reader, index, licence or grade is written here.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, PositiveInt

from app.services.private_card_drafts import Batch, Card, Draft, Line
from app.utils import event_hubs
from app.utils.event_relations import event_groups
from app.utils.kit_container_page_builder import _pct_display

# One postseason edition. Never pool college and professional markets.
_FLAGSHIPS = {
    "super-bowl": ("Super Bowl",),
    "oscars": ("Oscars", "Academy Awards"),
    "playoffs": ("CFP", "College Football Playoff", "NFL Playoffs", "CFP/NFL Playoffs"),
    "pga-opener": ("PGA opener", "PGA Tour opener"),
}
_SLOT = {
    title.casefold(): key for key, titles in _FLAGSHIPS.items() for title in titles
}
_ROWS = 12  # Private card contract. Split large editions rather than hiding members.


class Snapshot(BaseModel):
    """The normalized, enriched market snapshot and worker checks from the same pass."""

    model_config = ConfigDict(extra="forbid", strict=True)

    captured_at: str
    origin: Literal["synthetic", "snapshot"]
    complete: bool
    markets: list[dict[str, Any]]
    covered_ids: list[PositiveInt]
    excluded: list[str]
    killed_slugs: list[str]
    killed_member_sets: dict[str, list[PositiveInt]]


def _preview_pages(snapshot: Snapshot, now: datetime) -> list[dict]:
    if not snapshot.complete:
        raise ValueError("incomplete_snapshot")
    ids = [m.get("id") for m in snapshot.markets]
    if any(type(i) is not int or i <= 0 for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("invalid_market_ids")

    groups: dict[str, list[dict]] = {}
    for _, title, members in event_groups(snapshot.markets):
        slot = _SLOT.get(title.casefold())
        if slot is None:
            continue
        if slot in groups:
            raise ValueError("ambiguous_edition")
        groups[slot] = members
    if groups.keys() != _FLAGSHIPS.keys():
        raise ValueError("missing_edition")

    # Limit the review to the four requested groups before the worker's ranking
    # cap. Pass all eligibility checks through to the real proposal builder.
    pages = event_hubs.propose_event_hubs(
        [m for members in groups.values() for m in members],
        now=now,
        covered=set(snapshot.covered_ids),
        excluded=snapshot.excluded,
        feedback=(
            frozenset(snapshot.killed_slugs),
            {k: frozenset(v) for k, v in snapshot.killed_member_sets.items()},
            snapshot.complete,
            snapshot.complete,
        ),
    )
    by_slot = {_SLOT[p["title"].casefold()]: p for p in pages}
    for slot, members in groups.items():
        page = by_slot.get(slot)
        # A failed, covered, stale or pruned member must not silently change
        # the edition the owner is being asked to judge.
        if (
            not page
            or page["state"] != "preview"
            or page["covered_market_ids"] != sorted(m["id"] for m in members)
        ):
            raise ValueError("ineligible_edition")
    return [by_slot[slot] for slot in _FLAGSHIPS]


def _row(member: dict) -> Line:
    """The number the preview prints for this member, so the grade is about that number.

    A whole percent cannot say that an open market is nearly certain and not over. The
    preview prints ">99%" there, and the row then carries those words instead of 100.
    """
    percent = member["rendered_percent"]
    printed = _pct_display(member["probability"], percent)
    if printed != f"{percent}%":
        return Line(label=member["name"], display_value=printed)
    return Line(label=member["name"], percent=percent)


def flagship_review_batch(snapshot: Snapshot) -> Batch:
    """Return the ungraded owner inbox request. Bind every key to the exact replay."""
    captured = datetime.fromisoformat(snapshot.captured_at)
    if captured.tzinfo is None:
        raise ValueError("missing_timezone")
    pages = _preview_pages(snapshot, captured.astimezone(UTC))
    date_line = captured.astimezone(ZoneInfo("America/Los_Angeles")).strftime(
        "As it looked %b %-d, %Y · %-I:%M %p PT"
    )
    rows: list[tuple[str, str, int, Card]] = []
    for page in pages:
        members = page["members"]
        for start in range(0, len(members), _ROWS):
            stop = min(start + _ROWS, len(members))
            caption = page["caption"]
            if len(members) > _ROWS:
                caption += f" · Showing {start + 1}–{stop}"
            card = Card(
                source="discover",
                layout="rows",
                category=(
                    "Synthetic collection"
                    if snapshot.origin == "synthetic"
                    else "Collection preview"
                ),
                date_line=date_line,
                prompt_text=page["title"],
                sub_text=caption,
                preview_rows=[_row(member) for member in members[start:stop]],
            )
            labels = [line.label for line in card.preview_rows]
            if len(set(labels)) != len(labels) or any(
                "\x00" in label for label in labels
            ):
                raise ValueError("invalid_preview_labels")
            rows.append((page["slug"], page["page_fingerprint"], start, card))

    # The inbox requires unique draft keys across immutable batches. Include the
    # whole batch as well as each page fingerprint and the exact inbox wording.
    identity = [(slug, fp, start, card.model_dump()) for slug, fp, start, card in rows]
    encoded = json.dumps(
        identity, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    digest = hashlib.sha256(encoded.encode()).hexdigest()[:24]
    return Batch(
        batch_id=f"label-drafts-hubs-{digest}",
        drafts=[
            Draft(draft_id=f"hub:{slug}:{fp}:{start}:{digest}", card=card)
            for slug, fp, start, card in rows
        ],
    )
