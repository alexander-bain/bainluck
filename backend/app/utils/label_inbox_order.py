"""Call 385. Order the caller's visible sets, without opening another deck."""

from __future__ import annotations

from typing import Any

from app.utils.daily_label_set import DAILY_TRIAGE_PREFIX
from app.utils.fun_label_batch import FRESH_PREFIX, FUN_BATCHES, IDEAS_PREFIX
from app.utils.fun_choices import BATCH as FUN_CHOICE
from app.utils.game_cards_label_batch import BATCH_GAME_CARDS_TRIAGE as GAME
from app.utils.rodeo_in_play_label_batch import BATCH_RODEO_IN_PLAY as IN_PLAY
from app.utils.search_eval_batch import SEARCH_EVAL_SLATE_ID

DRAFTS = "label-drafts-"
PAIR = "label-rodeo-pair-v2"
SEARCHES = "searches"
DISCOVER = "discover"
ASSIGNED = "label-cu-"
NEEDS_YOU_RODEO_CAP = 25

# Only this table sets priorities. Static sets are registered oldest first.
OWNER = (DRAFTS, FUN_CHOICE, FRESH_PREFIX, IDEAS_PREFIX, PAIR, IN_PLAY, SEARCHES, DISCOVER, *FUN_BATCHES, GAME, DAILY_TRIAGE_PREFIX, ASSIGNED)
HELPER = (IDEAS_PREFIX, GAME, DAILY_TRIAGE_PREFIX, PAIR)
RECORD_ONLY = ("containers", "containers-v2", "forms", "game-nuggets", "screens")
ADMIN_LINKS = (
    "morning",
    "pair",
    "groupings",
    "scout",
    "sets-v2",
    "size-pairs",
    *RECORD_ONLY,
)


def _is_optional_owner_slot(key: str, batch: dict[str, Any] | None) -> bool:
    """Only active ship-blocking owner work appears in 'Needs you now'.

    Standing queues and large backlogs fold into 'Optional' so the owner
    lands straight on today's actionable decisions.
    """
    if key.startswith(DRAFTS) or key == FUN_CHOICE or key.startswith(FRESH_PREFIX):
        return False
    if key == IN_PLAY:
        remaining = (batch["total_items"] - batch["completed_count"]) if batch else 0
        return remaining >= NEEDS_YOU_RODEO_CAP
    return True


def inbox_list(
    batches: list[dict[str, Any]],
    access: str | None,
    *,
    discover_finished: bool | None = None,
    waiting_links: str = "",
    finished_links: str = "",
) -> dict[str, Any]:
    """Combine filtered batches with links the caller's other screens found.

    Links are presentation hints only. Never turn a link into an openable
    batch or let a caller supply its rank, permissions, or completion count.
    """
    owner = access == "owner"
    priorities = OWNER if owner else HELPER
    links = ADMIN_LINKS if access in ("admin", "owner") else ()
    if owner:
        links = (SEARCHES, *links)
    waiting = set(waiting_links.split(","))
    visible = waiting.union(finished_links.split(","))
    rows = {
        b["batch_id"]: b
        for b in batches
        if (owner or not b["batch_id"].startswith(DRAFTS))
        and (b["total_items"] > 0 or (b["batch_id"] == FUN_CHOICE and b.get("unavailable_reason")))
        and b["batch_id"] != DISCOVER
        and (
            owner
            or (
                not b["batch_id"].startswith(FRESH_PREFIX)
                and b["batch_id"] not in (IN_PLAY, *FUN_BATCHES, FUN_CHOICE, SEARCH_EVAL_SLATE_ID, SEARCHES, *ADMIN_LINKS)
            )
        )
    }

    def priority(key: str) -> int:
        for rank, name in enumerate(priorities):
            if key == name or (
                name in (DAILY_TRIAGE_PREFIX, ASSIGNED, IDEAS_PREFIX, FRESH_PREFIX, DRAFTS) and key.startswith(name)
            ):
                return rank
        return len(priorities)

    ids = list(rows)
    ids.extend(key for key in links if key in visible)
    # Only the signed-in owner's stored answer can place this row.
    if owner and discover_finished is not None:
        ids.append(DISCOVER)
    ordered = []
    options = []
    started = False
    for place, key in enumerate(sorted(ids, key=priority), 1):
        batch = rows.get(key)
        left = (
            batch["total_items"] > batch["completed_count"] if batch else key in waiting
        )
        if key == DISCOVER:
            left = not discover_finished
        record_only = key in RECORD_ONLY
        optional = owner and not record_only and _is_optional_owner_slot(key, batch)
        start = not started and not record_only and not optional and left
        started |= start
        marks = {
            "place": place,
            "start_here": start,
            "record_only": record_only,
            "optional": optional,
        }
        slot: dict[str, Any] = {"id": key, **marks}
        if key == DISCOVER:
            slot.update(title="Discover cards", finished=discover_finished)
        ordered.append(slot)
        if batch is not None:
            options.append({**batch, **marks})
    return {"batches": options, "inbox_order": ordered}
