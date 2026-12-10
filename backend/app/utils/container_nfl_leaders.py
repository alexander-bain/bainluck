"""Weekly leaderboard sections projected from the game's served player props."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.utils.container_nfl_leaders_cache import (
    MAX_PLAYERS,
    MIN_PLAYERS,
    WEEK_LEADER_CARD_DEADLINE,
    WEEK_LEADERS_TTL_S,
    WEEK_PROP_LEADER_DEFINITIONS,
    WEEK_PROP_LEADER_FORM_ID,
    WEEK_PROP_LEADER_RELATIONS,
    WEEK_PROP_LEADERS_KIND,
    WeekLeaders,
    unavailable_week_leaders,
)
from app.utils.graded_card import rendered_percent
from app.utils.lifecycle import event_is_playable
from app.utils.machinery_auto_promote import CALL_239_FRESHNESS_MAX_AGE_S
from app.utils.nfl_week_identity import parse_nfl_week_slug
from app.utils.source_mark import observation_stamp

# The in-play game prop display's SourceAge.liveStaleAfter window.
LIVE_READING_MAX_AGE_S = 30 * 60
_LEADER_LISTS = {
    (definition.stat, definition.at_least): definition
    for definition in WEEK_PROP_LEADER_DEFINITIONS
}


@dataclass(frozen=True)
class WeekGameProps:
    kickoff: datetime
    body: dict[str, Any]
    linked_market_ids: set[int]
    valid_until: float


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
                    "layout": WEEK_PROP_LEADER_FORM_ID,
                    "count": len(items),
                    "members": [],
                    "visual_block": {
                        "form_id": WEEK_PROP_LEADER_FORM_ID,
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
    destination_href: str,
    now: float,
) -> dict[str, Any] | None:
    """Render the Discover card from the same ranked set as the weekly section."""
    if leaders.valid_until <= now or type(revision) is not int or revision <= 0:
        return None
    week = parse_nfl_week_slug(slug)
    if week is None:
        return None
    definition = next(value for value in WEEK_PROP_LEADER_DEFINITIONS if value.discover)
    section = next(
        (s for s in leaders.sections if s["class"] == definition.section_class), None
    )
    if section is None:
        return None
    rows = section["visual_block"]["items"]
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
            WEEK_LEADER_CARD_DEADLINE: leaders.valid_until,
            "collection_ref": {
                "slug": slug,
                "href": destination_href,
                "name": f"NFL Week {week.week}",
                "revision": revision,
                "collection_count": len(rows),
            },
            "roundup": {
                "slug": slug,
                "producer": WEEK_PROP_LEADERS_KIND,
                "kicker": "NFL",
                "tag": "NFL",
                "rows": [{**row, "label": row["name"]} for row in rows],
                "relations": WEEK_PROP_LEADER_RELATIONS,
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
                    "destination_href": destination_href,
                    "rows": card_rows,
                },
            },
        },
    }
