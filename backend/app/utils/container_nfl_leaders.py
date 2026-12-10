"""Weekly leaderboard sections projected from the game's served player props."""

from __future__ import annotations

import json
import logging
import math
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from app.utils.container_corrections import PublishedRead
from app.utils.container_presentation import (
    MEMBER_EVENT,
    container_destination,
    edition_for_slug,
)
from app.utils.graded_card import rendered_percent
from app.utils.lifecycle import event_is_playable
from app.utils.machinery_auto_promote import CALL_239_FRESHNESS_MAX_AGE_S
from app.utils.source_mark import observation_stamp

# The in-play game prop display's SourceAge.liveStaleAfter window.
LIVE_READING_MAX_AGE_S = 30 * 60
WEEK_LEADERS_TTL_S = 90
MAX_PLAYERS = 5
MIN_PLAYERS = 3
_MAX_SNAPSHOT_BYTES = 32_768

logger = logging.getLogger(__name__)
WEEK_LEADERS_DISCOVER_KEY = "container_week_leaders:v1:discover"
_CARD_DEADLINE = "week_leaders_valid_until"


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
_DEFINITIONS = tuple(
    WeekPropLeaderDefinition(**raw) for raw in _KIND_DEFINITION["definitions"]
)
_LEADER_LISTS = {
    (definition.stat, definition.at_least): definition for definition in _DEFINITIONS
}


def week_prop_leaders_licensed() -> bool:
    from app.utils.grouping_licences import is_kind_licensed

    try:
        return is_kind_licensed(WEEK_PROP_LEADERS_KIND)
    except (OSError, ValueError, AttributeError):
        logger.warning("Week prop leaders licence could not be read", exc_info=True)
        return False


@dataclass(frozen=True)
class WeekGameProps:
    kickoff: datetime
    body: dict[str, Any]
    linked_market_ids: set[int]
    valid_until: float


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
        or len(sections) > len(_LEADER_LISTS)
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


def week_game_ids(published: PublishedRead) -> set[int]:
    return {
        member["id"]
        for member in published.members
        if member["type"] == MEMBER_EVENT
        and member.get("container_id") == published.container_id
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
                for definition in _DEFINITIONS
            ],
        },
        [],
    )


def _admitted_prop(
    prop: dict[str, Any],
    event_id: int,
    game: WeekGameProps,
    now: float,
) -> tuple[tuple[str, int], dict[str, Any], float] | None:
    stat = prop.get("stat")
    line = prop.get("line")
    if not isinstance(stat, dict) or not isinstance(line, dict):
        return None
    stat_key, value = stat.get("key"), line.get("value")
    if not isinstance(stat_key, str) or type(value) is not int:
        return None
    spec = (stat_key, value)
    market_id = prop.get("_market_id")
    if (
        spec not in _LEADER_LISTS
        or line.get("kind") != "count_at_least"
        or prop.get("side") != "over"
        or prop.get("period") != "full_game"
        # The game route can rescue an unlinked market by title. The week uses
        # the selected price only when its own market is attached to this game.
        or type(market_id) is not int
        or market_id not in game.linked_market_ids
        or prop.get("price_withheld")
        or prop.get("withheld_reason")
        or prop.get("hit") is not None
        or prop.get("resolution_source") is not None
        or prop.get("is_winner") is True
    ):
        return None
    # The game builder already runs the book, standard-contract and price
    # screens, then chooses the served book. Preserve its number verbatim.
    mark = prop.get("source_mark")
    probability = prop.get("over_probability")
    if (
        not isinstance(mark, dict)
        or mark.get("state") not in ("single", "blend")
        or type(probability) not in (int, float)
        or not 0 < probability < 1
    ):
        return None
    stamp = observation_stamp(prop.get("observed_at"))
    if stamp is None:
        return None
    observed = datetime.fromisoformat(stamp).timestamp()
    kickoff = game.kickoff.timestamp()
    live = kickoff <= now
    expires = observed + (
        LIVE_READING_MAX_AGE_S if live else CALL_239_FRESHNESS_MAX_AGE_S
    )
    if observed > now or now >= expires or (live and observed < kickoff):
        return None
    if not live:
        expires = min(expires, kickoff)

    player = prop.get("player")
    team_side = prop.get("player_team")
    team = game.body.get(f"{team_side}_team") if team_side in ("home", "away") else None
    if not isinstance(player, dict) or not isinstance(team, str) or not team.strip():
        return None
    name, key = player.get("name"), player.get("key")
    if (
        not isinstance(name, str)
        or not name.strip()
        or not isinstance(key, str)
        or not key.strip()
    ):
        return None
    entity_key = prop.get("player_entity_key")
    if isinstance(entity_key, str) and entity_key:
        key = entity_key
    headshot = prop.get("player_headshot")
    return (
        spec,
        {
            "player_key": key,
            "name": name,
            "team": team,
            "headshot_url": (
                headshot if isinstance(headshot, str) and headshot else None
            ),
            "event_id": event_id,
            "commence_time": observation_stamp(game.kickoff),
            "probability": probability,
            "rendered_percent": rendered_percent(probability),
            "_market_id": market_id,
            "_observed_at": stamp,
        },
        expires,
    )


def _rank_players(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows.sort(
        key=lambda row: (
            -row["rendered_percent"],
            datetime.fromisoformat(row["commence_time"]),
            row["event_id"],
            row["player_key"],
        )
    )
    players = {}
    for row in rows:
        key = row["player_key"].casefold()
        identity = (
            key if key.startswith("espn:athlete:") else (key, row["team"].casefold())
        )
        players.setdefault(identity, row)
    return list(players.values())


def build_week_leaders(
    game_ids: set[int],
    games: dict[int, WeekGameProps],
    *,
    now: float,
) -> WeekLeaders:
    """Select ranked sections and report why any of the four boards is absent."""
    valid_until = now + WEEK_LEADERS_TTL_S
    evaluated: set[int] = set()
    rows_by_list: dict[tuple[str, int], list[dict[str, Any]]] = {
        spec: [] for spec in _LEADER_LISTS
    }
    for event_id in sorted(game_ids):
        game = games.get(event_id)
        if (
            game is None
            or game.valid_until <= now
            or not isinstance(game.body, dict)
            or game.body.get("event_id") != event_id
        ):
            continue
        props, status = game.body.get("player_props"), game.body.get("status")
        if (
            not isinstance(status, str)
            or not status.strip()
            or not isinstance(props, list)
            or any(not isinstance(row, dict) for row in props)
        ):
            continue
        evaluated.add(event_id)
        valid_until = min(valid_until, game.valid_until)
        if not event_is_playable(status):
            continue
        for prop in props:
            admitted = _admitted_prop(prop, event_id, game, now)
            if admitted is not None:
                spec, row, expires = admitted
                rows_by_list[spec].append(row)
                valid_until = min(valid_until, expires)

    if not evaluated:
        return unavailable_week_leaders(game_ids, valid_until)

    sections, omitted, discover_members = [], [], []
    for spec, definition in _LEADER_LISTS.items():
        rows = rows_by_list[spec]
        qualifying_games = len({row["event_id"] for row in rows})
        players = _rank_players(rows)
        if qualifying_games < math.ceil(len(game_ids) / 2):
            reason = "insufficient_game_coverage"
        elif len(players) < MIN_PLAYERS:
            reason = "insufficient_players"
        else:
            frequency = Counter(row["rendered_percent"] for row in players)
            ranks: dict[int, int] = {}
            items = []
            top_players = players[:MAX_PLAYERS]
            for index, row in enumerate(top_players, start=1):
                percent = row["rendered_percent"]
                rank = ranks.setdefault(percent, index)
                public_row = {k: v for k, v in row.items() if not k.startswith("_")}
                items.append(
                    {**public_row, "rank": rank, "tied": frequency[percent] > 1}
                )
            if definition.discover:
                discover_members = [
                    {
                        "id": row["_market_id"],
                        "name": row["name"],
                        "probability": row["probability"],
                        "observed_at": row["_observed_at"],
                    }
                    for row in top_players
                ]
            sections.append(
                {
                    "class": definition.section_class,
                    "title": definition.title,
                    "layout": _KIND_DEFINITION["form_id"],
                    "count": len(items),
                    "members": [],
                    "visual_block": {
                        "form_id": _KIND_DEFINITION["form_id"],
                        "item_noun": "players",
                        "initial_visible_limit": MAX_PLAYERS,
                        "items": items,
                    },
                }
            )
            continue
        omitted.append(
            {
                "class": definition.section_class,
                "reason": reason,
                "qualifying_games": qualifying_games,
                "qualifying_players": len(players),
            }
        )

    unavailable = game_ids - evaluated
    return WeekLeaders(
        valid_until,
        sections,
        {
            "status": "partial" if unavailable else "ready",
            "game_count": len(game_ids),
            "evaluated_game_count": len(evaluated),
            "unavailable_game_ids": sorted(unavailable),
            "omitted": omitted,
        },
        discover_members,
    )


def compose_week_leader_card(
    slug: str,
    revision: int | None,
    leaders: WeekLeaders,
    *,
    now: float,
) -> dict[str, Any] | None:
    """Render the Discover card from the same ranked set as the weekly section."""
    if leaders.valid_until <= now:
        return None
    edition = edition_for_slug(slug) or {}
    if edition.get("kind") != _KIND_DEFINITION["scope"]:
        return None
    definition = next(value for value in _DEFINITIONS if value.discover)
    section = next(
        (s for s in leaders.sections if s["class"] == definition.section_class), None
    )
    if section is None:
        return None
    rows = section["visual_block"]["items"]
    href = container_destination(slug)["web"]
    title = definition.title
    story_key = f"roundup:{slug}:prop-leaders"
    card_rows = [
        (
            {**row, "art": {"url": row["headshot_url"], "kind": "headshot"}}
            if row["headshot_url"]
            else row
        )
        for row in rows
    ]
    return {
        "type": "bundle",
        "score": 0.0,
        "headline": title,
        "reason": title,
        "data": {
            "id": story_key,
            "story_key": story_key,
            "title": title,
            "kind": "roundup",
            "item_count": len(rows),
            "member_ids": [member["id"] for member in leaders.discover_members],
            "items": [],
            "_week_prop_members": leaders.discover_members,
            _CARD_DEADLINE: leaders.valid_until,
            "collection_ref": {
                "slug": slug,
                "href": href,
                "name": f"NFL Week {edition['week']}",
                "revision": revision,
            },
            "roundup": {
                "slug": slug,
                "producer": WEEK_PROP_LEADERS_KIND,
                "kicker": "NFL",
                "tag": "NFL",
                "rows": [{**row, "label": row["name"]} for row in rows],
                "relations": _KIND_DEFINITION["relations"],
                "level": "member",
                "machinery_card": {
                    "slug": slug,
                    "form_id": section["visual_block"]["form_id"],
                    "title": title,
                    "kicker": "NFL",
                    "subtitle": "This week",
                    "footer": "",
                    "stage": "public",
                    "section_count": len(leaders.sections),
                    "item_count": len(rows),
                    "item_noun": "players",
                    "destination_href": href,
                    "rows": card_rows,
                },
            },
        },
    }


def is_week_leader_card(item: Any) -> bool:
    data = item.get("data") if isinstance(item, dict) else None
    roundup = data.get("roundup") if isinstance(data, dict) else None
    return (
        isinstance(roundup, dict) and roundup.get("producer") == WEEK_PROP_LEADERS_KIND
    )


def _card_is_unexpired(card: dict, now: float) -> bool:
    deadline = card["data"].get(_CARD_DEADLINE)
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
    if (edition_for_slug(collection.get("slug")) or {}).get("kind") != _KIND_DEFINITION[
        "scope"
    ]:
        return None
    return card


def filter_week_leader_cards(payload: dict, now: float) -> dict:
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


async def read_week_leader_card(*, deadline_ms: int) -> dict | None:
    """One bounded cache read for the compatible Discover composition."""
    import time

    from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

    if not week_prop_leaders_licensed():
        return None
    try:
        client = await get_shared_async_redis()
        result = await bounded_redis_call(
            lambda: client.get(WEEK_LEADERS_DISCOVER_KEY), deadline_ms=deadline_ms
        )
        return (
            decode_week_leader_card(result.value, time.time()) if result.is_ok else None
        )
    except Exception:
        logger.debug("Week prop leaders Discover read failed", exc_info=True)
        return None
