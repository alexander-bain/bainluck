"""Freeze an exam from retained game-markets replies and a membership read.

Run from backend with `python -m scripts.freeze_week_prop_leaders_exam`.
`request ARCHIVE` prints the JSON parameter for the membership statement in
#15398. `freeze ARCHIVE MEMBERSHIP OUTPUT` writes a new exam file locally.

The archive has schema `week-prop-leaders-captures/1`, a list of
`tuning_card_ids`, and a list of `captures`. Each capture has a unique
`capture_id`, `week_slug`, published `revision`, offset-aware `as_of`
timestamp, the complete week's `game_ids`, and `games`. Each game has
`event_id`, `kickoff`, `recorded_at`, `valid_until`, and its retained
game-markets `body`. The membership file is the SQL result as a JSON array.

The archived bodies supply the exact served probabilities. The membership
read supplies event and market links for the captured publication revision.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.utils.container_nfl_leaders import WeekGameProps, build_week_leaders
from app.utils.container_nfl_leaders_cache import WEEK_PROP_LEADER_DEFINITIONS
from app.utils.nfl_week_identity import parse_nfl_week_slug

EXAM_CARD_COUNT = 20
MAX_CAPTURES = 20
MAX_GAMES_PER_CAPTURE = 16
MAX_MARKETS_PER_CAPTURE = 512
_CAPTURE_SCHEMA = "week-prop-leaders-captures/1"
_EXAM_SCHEMA = "week-prop-leaders-exam/1"
_RUNGS = {
    (definition.stat, definition.at_least)
    for definition in WEEK_PROP_LEADER_DEFINITIONS
}


@dataclass(frozen=True)
class RetainedGame:
    event_id: int
    kickoff: datetime
    valid_until: float
    body: dict[str, Any]


@dataclass(frozen=True)
class RetainedWeek:
    capture_id: str
    week_slug: str
    revision: int
    as_of: datetime
    game_ids: set[int]
    games: list[RetainedGame]
    market_ids: set[int]
    sha256: str


def _digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _timestamp(value: str, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an offset-aware timestamp")
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError(f"{field} must include its UTC offset")
    return stamp.astimezone(timezone.utc)


def _is_id(value: Any) -> bool:
    return type(value) is int and value > 0


def _game_ids(values: list[int]) -> set[int]:
    if (
        not isinstance(values, list)
        or not 1 <= len(values) <= MAX_GAMES_PER_CAPTURE
        or not all(_is_id(value) for value in values)
        or len(set(values)) != len(values)
    ):
        raise ValueError(
            "game_ids must list the complete week with unique positive IDs"
        )
    return set(values)


def _candidate_markets(games: list[RetainedGame]) -> set[int]:
    result = set()
    for game in games:
        props = game.body.get("player_props")
        if not isinstance(props, list):
            continue
        for prop in props:
            if not isinstance(prop, dict) or not _is_id(prop.get("_market_id")):
                continue
            stat, line = prop.get("stat"), prop.get("line")
            if not isinstance(stat, dict) or not isinstance(line, dict):
                continue
            key, value = stat.get("key"), line.get("value")
            if (
                line.get("kind") == "count_at_least"
                and isinstance(key, str)
                and type(value) is int
                and (key, value) in _RUNGS
            ):
                result.add(prop["_market_id"])
    return result


def _retained_week(raw: dict[str, Any]) -> RetainedWeek:
    capture_id, slug, revision = raw["capture_id"], raw["week_slug"], raw["revision"]
    if not isinstance(capture_id, str) or not capture_id.strip():
        raise ValueError("Each capture needs a capture_id")
    if parse_nfl_week_slug(slug) is None or not _is_id(revision):
        raise ValueError(f"{capture_id} needs a canonical week and published revision")
    as_of = _timestamp(raw["as_of"], "as_of")
    game_ids = _game_ids(raw["game_ids"])
    games = []
    seen = set()
    for captured in raw["games"]:
        event_id, body = captured["event_id"], captured["body"]
        if (
            not _is_id(event_id)
            or event_id not in game_ids
            or event_id in seen
            or not isinstance(body, dict)
            or body.get("event_id") != event_id
        ):
            raise ValueError(f"{capture_id} has a duplicate or mismatched game reply")
        kickoff = _timestamp(captured["kickoff"], "kickoff")
        recorded_at = _timestamp(captured["recorded_at"], "recorded_at")
        valid_until = _timestamp(captured["valid_until"], "valid_until")
        if recorded_at > as_of or valid_until <= recorded_at:
            raise ValueError(f"{capture_id} has a game reply outside its capture time")
        seen.add(event_id)
        games.append(RetainedGame(event_id, kickoff, valid_until.timestamp(), body))
    if not games:
        raise ValueError(f"{capture_id} needs a retained game reply")
    market_ids = _candidate_markets(games)
    if len(market_ids) > MAX_MARKETS_PER_CAPTURE:
        raise ValueError(f"{capture_id} exceeds the exam membership read bound")
    return RetainedWeek(
        capture_id,
        slug,
        revision,
        as_of,
        game_ids,
        games,
        market_ids,
        _digest(raw),
    )


def _archive_weeks(archive: dict[str, Any]) -> list[RetainedWeek]:
    captures = archive.get("captures")
    if (
        archive.get("schema") != _CAPTURE_SCHEMA
        or not isinstance(captures, list)
        or not 1 <= len(captures) <= MAX_CAPTURES
    ):
        raise ValueError(
            f"The archive needs {_CAPTURE_SCHEMA} and 1–{MAX_CAPTURES} captures"
        )
    weeks = [_retained_week(raw) for raw in captures]
    if len({week.capture_id for week in weeks}) != len(weeks):
        raise ValueError("Duplicate capture_id in the archive")
    return sorted(weeks, key=lambda week: (week.week_slug, week.as_of, week.capture_id))


def membership_request(archive: dict[str, Any]) -> list[dict[str, Any]]:
    """Build the bounded set of keys for the single read on #15398."""
    return [
        {
            "capture_id": week.capture_id,
            "week_slug": week.week_slug,
            "revision": week.revision,
            "market_ids": sorted(week.market_ids),
        }
        for week in _archive_weeks(archive)
    ]


def _verified_links(week: RetainedWeek, receipt: dict[str, Any]) -> dict[int, set[int]]:
    if (
        receipt.get("week_slug") != week.week_slug
        or not _is_id(receipt.get("revision"))
        or receipt.get("revision") != week.revision
        or _game_ids(receipt["game_ids"]) != week.game_ids
    ):
        raise ValueError(
            f"{week.capture_id} does not match the published week and revision"
        )
    links: dict[int, set[int]] = {event_id: set() for event_id in week.game_ids}
    seen = set()
    for row in receipt["links"]:
        event_id, market_id = row["event_id"], row["market_id"]
        if (
            not _is_id(event_id)
            or not _is_id(market_id)
            or event_id not in links
            or market_id not in week.market_ids
            or market_id in seen
        ):
            raise ValueError(
                f"{week.capture_id} has a link outside the requested membership"
            )
        links[event_id].add(market_id)
        seen.add(market_id)
    return links


def freeze_exam(
    archive: dict[str, Any], membership: list[dict[str, Any]]
) -> dict[str, Any]:
    """Sample twenty distinct held-out cards using each capture's own clock."""
    weeks = _archive_weeks(archive)
    tuning = archive.get("tuning_card_ids")
    if not isinstance(tuning, list) or not all(
        isinstance(card_id, str) for card_id in tuning
    ):
        raise ValueError("The archive needs a tuning_card_ids list")
    excluded = set(tuning)
    if not isinstance(membership, list):
        raise ValueError("The membership read must be a JSON array")
    receipts = {row["capture_id"]: row for row in membership}
    if len(receipts) != len(membership) or set(receipts) != {
        week.capture_id for week in weeks
    }:
        raise ValueError(
            "The membership read needs exactly one row per retained capture"
        )

    cards = {}
    for week in weeks:
        links = _verified_links(week, receipts[week.capture_id])
        games = {
            game.event_id: WeekGameProps(
                game.kickoff,
                game.body,
                links[game.event_id],
                game.valid_until,
            )
            for game in week.games
        }
        leaders = build_week_leaders(week.game_ids, games, now=week.as_of.timestamp())
        for section in leaders.sections:
            card_id = f"{week.week_slug}/{section['class']}"
            if card_id in excluded or card_id in cards:
                continue
            top = section["visual_block"]["items"][0]
            cards[card_id] = {
                "id": card_id,
                "capture_id": week.capture_id,
                "capture_sha256": week.sha256,
                "week_slug": week.week_slug,
                "revision": week.revision,
                "as_of": week.as_of.isoformat(),
                "game_count": leaders.summary["game_count"],
                "evaluated_game_count": leaders.summary["evaluated_game_count"],
                "unavailable_game_ids": leaders.summary["unavailable_game_ids"],
                "section": section,
                "single_prop": {
                    "title": section["title"],
                    "name": top["name"],
                    "team": top["team"],
                    "event_id": top["event_id"],
                    "probability": top["probability"],
                    "rendered_percent": top["rendered_percent"],
                },
            }
    if len(cards) < EXAM_CARD_COUNT:
        raise ValueError(
            f"Only {len(cards)} distinct held-out cards qualify; need {EXAM_CARD_COUNT}"
        )

    selected = list(cards.values())[:EXAM_CARD_COUNT]
    return {
        "schema": _EXAM_SCHEMA,
        "dataset_sha256": _digest(selected),
        "cards": selected,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    request = subcommands.add_parser("request")
    request.add_argument("archive", type=Path)
    freeze = subcommands.add_parser("freeze")
    freeze.add_argument("archive", type=Path)
    freeze.add_argument("membership", type=Path)
    freeze.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    try:
        archive = json.loads(args.archive.read_text(encoding="utf-8"))
        if args.command == "request":
            print(json.dumps(membership_request(archive), indent=2))
        else:
            membership = json.loads(args.membership.read_text(encoding="utf-8"))
            exam = freeze_exam(archive, membership)
            with args.output.open("x", encoding="utf-8") as target:
                json.dump(exam, target, indent=2, sort_keys=True, allow_nan=False)
                target.write("\n")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
