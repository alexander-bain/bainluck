"""Wire format and licence checks for prepared NFL week leader snapshots."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

from app.utils.feed_opening_explanations import explain_feed_opening
from app.utils.grouping_licence_registry import is_kind_licensed
from app.utils.nfl_week_identity import parse_nfl_week_slug

WEEK_LEADERS_TTL_S = 90
MAX_PLAYERS = 5
MIN_PLAYERS = 3
_MAX_SNAPSHOT_BYTES = 32_768

logger = logging.getLogger(__name__)
WEEK_LEADERS_DISCOVER_KEY = "container_week_leaders:v1:discover"
WEEK_LEADER_CARD_DEADLINE = "week_leaders_valid_until"


@dataclass(frozen=True)
class WeekPropLeaderDefinition:
    # The game's canonical, over-oriented stat and count.
    stat: str
    at_least: int
    section_class: str
    title: str
    discover: bool = False


_DEFINITION_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "groupings"
    / "week_prop_leaders.json"
)
_KIND_DEFINITION = json.loads(_DEFINITION_PATH.read_text(encoding="utf-8"))
WEEK_PROP_LEADERS_KIND = _KIND_DEFINITION["kind"]
WEEK_PROP_LEADER_DEFINITIONS = tuple(
    WeekPropLeaderDefinition(**raw) for raw in _KIND_DEFINITION["definitions"]
)
WEEK_PROP_LEADER_FORM_ID = _KIND_DEFINITION["form_id"]
WEEK_PROP_LEADER_RELATIONS = _KIND_DEFINITION["relations"]


def week_prop_leaders_licensed() -> bool:
    try:
        return is_kind_licensed(WEEK_PROP_LEADERS_KIND)
    except (OSError, ValueError, AttributeError):
        logger.warning("Week prop leaders licence could not be read", exc_info=True)
        return False


@dataclass(frozen=True)
class WeekLeaders:
    valid_until: float
    sections: list[dict[str, Any]]
    summary: dict[str, Any]
    discover_members: list[dict[str, Any]]

    def encode(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))


def week_leaders_key(slug: str, revision: int | None) -> str:
    return f"container_week_leaders:v1:{slug}:r{revision}"


def decode_week_leaders(raw: str | bytes | None, now: float) -> WeekLeaders | None:
    if not raw or len(raw) > _MAX_SNAPSHOT_BYTES:
        return None
    try:
        data = json.loads(raw)
        valid_until, sections, summary, discover_members = (
            data["valid_until"],
            data["sections"],
            data["summary"],
            data["discover_members"],
        )
    except (KeyError, TypeError, ValueError):
        return None
    if (
        type(valid_until) not in (int, float)
        or not now < valid_until <= now + WEEK_LEADERS_TTL_S
        or not isinstance(sections, list)
        or len(sections) > len(WEEK_PROP_LEADER_DEFINITIONS)
        or not isinstance(summary, dict)
        or summary.get("status") not in ("ready", "partial", "unavailable")
        or not isinstance(discover_members, list)
        or len(discover_members) > MAX_PLAYERS
    ):
        return None
    for section in sections:
        block = section.get("visual_block") if isinstance(section, dict) else None
        items = block.get("items") if isinstance(block, dict) else None
        if (
            not isinstance(items, list)
            or not MIN_PLAYERS <= len(items) <= MAX_PLAYERS
            or any(not isinstance(row, dict) for row in items)
            or not isinstance(section.get("class"), str)
        ):
            return None
    return WeekLeaders(valid_until, sections, summary, discover_members)


def week_game_ids(
    members: Iterable[dict[str, Any]], container_id: int | None
) -> set[int]:
    return {
        member["id"]
        for member in members
        if member["type"] == "event" and member.get("container_id") == container_id
    }


def unavailable_week_leaders(game_ids: set[int], valid_until: float = 0) -> WeekLeaders:
    return WeekLeaders(
        valid_until,
        [],
        {
            "status": "unavailable",
            "game_count": len(game_ids),
            "evaluated_game_count": 0,
            "unavailable_game_ids": sorted(game_ids),
            "omitted": [
                {
                    "class": definition.section_class,
                    "reason": "snapshot_unavailable",
                    "qualifying_games": None,
                    "qualifying_players": None,
                }
                for definition in WEEK_PROP_LEADER_DEFINITIONS
            ],
        },
        [],
    )


def is_week_leader_card(item: Any) -> bool:
    data = item.get("data") if isinstance(item, dict) else None
    roundup = data.get("roundup") if isinstance(data, dict) else None
    return (
        isinstance(roundup, dict) and roundup.get("producer") == WEEK_PROP_LEADERS_KIND
    )


def _card_is_unexpired(card: dict, now: float) -> bool:
    deadline = card["data"].get(WEEK_LEADER_CARD_DEADLINE)
    return type(deadline) in (int, float) and now < deadline <= now + WEEK_LEADERS_TTL_S


def decode_week_leader_card(raw: str | bytes | None, now: float) -> dict | None:
    if not raw or len(raw) > _MAX_SNAPSHOT_BYTES:
        return None
    try:
        card = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not is_week_leader_card(card) or not _card_is_unexpired(card, now):
        return None
    collection = card["data"].get("collection_ref")
    if not isinstance(collection, dict):
        return None
    revision, count = collection.get("revision"), collection.get("collection_count")
    if (
        parse_nfl_week_slug(collection.get("slug")) is None
        or type(revision) is not int
        or revision <= 0
        or type(count) is not int
        or not MIN_PLAYERS <= count <= MAX_PLAYERS
    ):
        return None
    return card


def filter_week_leader_cards(
    payload: dict, now: float, *, sports_mode: bool = False
) -> dict:
    """Last public feed check, after projection and before trade refresh.

    Check the actual opening after any expiry, including cache hits. Internal
    leader-card batches have no page envelope and use only the licence check.
    """
    available = _unexpired_leader_cards(payload, now)
    if "offset" not in available or not isinstance(available.get("items"), list):
        return available

    # Sports pages, including guest cache hits, are already slices of a
    # ranked edition. A projected caption can change, a card's seat cannot.
    items = explain_feed_opening(
        available["items"],
        offset=available["offset"],
        preserve_order=sports_mode or available.get("personalized") is True,
    )
    return available if items is available["items"] else {**available, "items": items}


def _unexpired_leader_cards(payload: dict, now: float) -> dict:
    """Apply licence and price expiry even when Discover serves a cached page."""
    items = payload.get("items")
    if not isinstance(items, list) or not any(map(is_week_leader_card, items)):
        return payload
    licensed = week_prop_leaders_licensed()
    kept = [
        item
        for item in items
        if not is_week_leader_card(item) or (licensed and _card_is_unexpired(item, now))
    ]
    if len(kept) == len(items):
        return payload
    return {**payload, "items": kept}
