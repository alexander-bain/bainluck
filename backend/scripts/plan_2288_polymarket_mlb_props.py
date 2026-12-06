"""Plan a link correction for one resolved Polymarket MLB Player Props board.

Running this command reads the production database. Each run requires the
owner's own authorization (Decision 419: A).
"""

import argparse
import asyncio
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models import Event, FuturesMarket, Sport  # noqa: E402
from app.services.espn_api import ESPNAPIService, ESPNEvent, get_espn_service  # noqa: E402
from app.services.polymarket_api import PolymarketAPIService  # noqa: E402
from app.tasks.base import get_task_session  # noqa: E402
from app.utils.agent_origin import tagged  # noqa: E402
from app.utils.matchup_sides import bare_matchup_sides  # noqa: E402
from app.utils.mlb_reschedule_ghosts import local_date  # noqa: E402

SPORT = "baseball_mlb"
_PROPS_SLUG = re.compile(r"(mlb-[a-z0-9-]+)-player-props")
_CONDITION_ID = re.compile(r"0x[0-9a-fA-F]{64}")
_START_TOLERANCE = timedelta(minutes=1)
# The same three-hour conflict threshold as the forward Polymarket matcher.
_LINK_CONFLICT = timedelta(hours=3)


class Unverified(ValueError):
    """The recorded link stays in place until the fixture can be proved."""


@dataclass(frozen=True)
class Board:
    id: int
    venue_id: str
    group_id: str
    event_id: int
    event_start: datetime


@dataclass(frozen=True)
class VenueFixture:
    base_id: str
    game_id: str
    start: datetime
    sides: tuple[str, str]
    conditions: frozenset[str]


def _stamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else None


def _positive_id(value: object) -> str | None:
    raw = str(value)
    return raw if re.fullmatch(r"[1-9][0-9]*", raw) else None


def _game_slug(venue_id: str, props: dict) -> str:
    slug = _PROPS_SLUG.fullmatch(str(props.get("slug") or ""))
    if str(props.get("id")) != venue_id or slug is None:
        raise Unverified("venue did not return the requested MLB Player Props event")
    return slug[1]


def venue_fixture(venue_id: str, props: dict, base: dict) -> VenueFixture:
    """Dereference the provider event and its base game before considering a link."""
    slug = _game_slug(venue_id, props)
    base_id = _positive_id(base.get("id"))
    game_id = _positive_id(base.get("gameId"))
    if base.get("slug") != slug or not base_id or base_id == venue_id or not game_id:
        raise Unverified("venue base event does not identify one game")

    start = _stamp(base.get("startTime"))
    if start is None or start != _stamp(props.get("startTime")):
        raise Unverified("venue events disagree on first pitch")
    markets = props.get("markets") or []
    stamps = {_stamp(m.get("gameStartTime")) for m in markets if m.get("gameStartTime")}
    if stamps != {start}:
        raise Unverified("player contracts do not confirm the game's first pitch")

    sides = bare_matchup_sides(base.get("title"))
    if sides is None:
        raise Unverified("venue base event does not name both clubs")
    conditions = frozenset(
        cid
        for m in markets
        if isinstance(cid := m.get("conditionId"), str) and _CONDITION_ID.fullmatch(cid)
    )
    if not conditions:
        raise Unverified("venue did not return exact player contract IDs")
    return VenueFixture(base_id, game_id, start, sides, conditions)


def _name(text: str) -> str:
    return " ".join(text.casefold().replace(".", "").split())


def espn_fixture(venue: VenueFixture, scoreboard: list[ESPNEvent]) -> ESPNEvent:
    """Require a unique played fixture from ESPN before looking up our event by ID."""
    first, second = (_name(side) for side in venue.sides)
    if first == second:
        raise Unverified("venue names the same club on both sides")
    matches = []
    for game in scoreboard:
        if (
            not game.time_valid
            or abs(game.date - venue.start) > _START_TOLERANCE
            or game.home_team is None
            or game.away_team is None
        ):
            continue
        home = {
            _name(value)
            for value in (
                game.home_team.display_name,
                game.home_team.name,
                game.home_team.nickname,
            )
            if value
        }
        away = {
            _name(value)
            for value in (
                game.away_team.display_name,
                game.away_team.name,
                game.away_team.nickname,
            )
            if value
        }
        if (first in home and second in away) or (second in home and first in away):
            matches.append(game)
    if len(matches) != 1:
        raise Unverified("ESPN did not identify one game for the clubs and first pitch")
    game = matches[0]
    if (
        not _positive_id(game.espn_id)
        or game.status != "post"
        or game.stopped_without_result
        or not (game.status_detail or "").startswith("Final")
    ):
        raise Unverified("ESPN has no final result for the identified game")
    return game


async def _read_board(db: AsyncSession, market_id: int) -> Board:
    row = (
        await db.execute(
            select(
                FuturesMarket.id,
                FuturesMarket.external_id,
                FuturesMarket.group_id,
                Event.id.label("event_id"),
                Event.commence_time,
            )
            .join(Event, Event.id == FuturesMarket.event_id)
            .join(Sport, Sport.id == Event.sport_id)
            .where(
                FuturesMarket.id == market_id,
                FuturesMarket.source == "polymarket",
                FuturesMarket.status == "resolved",
                Sport.key == SPORT,
            )
        )
    ).one_or_none()
    if (
        row is None
        or not _positive_id(row.external_id)
        or row.group_id != f"polymarket:{row.external_id}"
    ):
        raise Unverified("market is not a linked resolved Polymarket MLB event board")
    return Board(row.id, row.external_id, row.group_id, row.event_id, row.commence_time)


async def _target_event_id(db: AsyncSession, fixture: ESPNEvent) -> int:
    row = (
        await db.execute(
            select(Event.id, Event.commence_time, Event.status)
            .join(Sport, Sport.id == Event.sport_id)
            .where(Event.espn_id == fixture.espn_id, Sport.key == SPORT)
        )
    ).one_or_none()
    if (
        row is None
        or row.status not in {"completed", "closed"}
        or abs(row.commence_time - fixture.date) > _START_TOLERANCE
    ):
        raise Unverified(
            "the ESPN game is absent or disagrees with the stored completed game"
        )
    return row.id


async def _linked_contracts(
    db: AsyncSession, board: Board, venue: VenueFixture, target_id: int
) -> list[int]:
    # The group ID establishes membership. The venue's exact condition IDs
    # protect against a row that landed inside the group by mistake.
    contract_ids = [
        condition + suffix
        for condition in sorted(venue.conditions)
        for suffix in ("", "_yes", "_no")
    ]
    rows = (
        await db.execute(
            select(FuturesMarket.id, FuturesMarket.event_id).where(
                FuturesMarket.source == "polymarket",
                FuturesMarket.group_id == board.group_id,
                FuturesMarket.group_type == "polymarket_sub_market",
                FuturesMarket.external_id.in_(contract_ids),
                FuturesMarket.event_id.is_not(None),
            )
        )
    ).all()
    if any(row.event_id not in {board.event_id, target_id} for row in rows):
        raise Unverified("a contract already points to a third game")
    return sorted(row.id for row in rows if row.event_id == board.event_id)


async def plan_link(
    db: AsyncSession,
    market_id: int,
    polymarket: PolymarketAPIService,
    espn: ESPNAPIService,
) -> dict:
    board = await _read_board(db, market_id)
    props = await polymarket.get_event_by_id(board.venue_id) or {}
    slug = _game_slug(board.venue_id, props)
    path = f"/events/slug/{slug}"
    response = await polymarket.gamma_client.get(path, headers=tagged(path))
    response.raise_for_status()
    venue = venue_fixture(board.venue_id, props, response.json())
    if abs(board.event_start - venue.start) <= _LINK_CONFLICT:
        return {"market_id": market_id, "verdict": "no_start_conflict", "moves": []}

    day = local_date(venue.start).strftime("%Y%m%d")
    scoreboard = await espn.get_scoreboard(SPORT, date=day)
    if scoreboard is None:
        raise Unverified("ESPN scoreboard was unavailable")
    official = espn_fixture(venue, scoreboard)
    target_id = await _target_event_id(db, official)
    if target_id == board.event_id:
        raise Unverified("venue and current game clocks disagree within one event")
    contract_ids = await _linked_contracts(db, board, venue, target_id)
    return {
        "market_id": market_id,
        "verdict": "verified_plan",
        "polymarket_event_id": board.venue_id,
        "polymarket_base_event_id": venue.base_id,
        "polymarket_game_id": venue.game_id,
        "first_pitch": venue.start.isoformat(),
        "espn_game_id": official.espn_id,
        "moves": [
            {
                "market_id": mid,
                "from_event_id": board.event_id,
                "to_event_id": target_id,
            }
            for mid in [board.id, *contract_ids]
        ],
    }


async def _run(market_id: int) -> dict:
    venue = PolymarketAPIService()
    try:
        async with get_task_session() as db:
            await db.execute(text("SET TRANSACTION READ ONLY"))
            try:
                return await plan_link(db, market_id, venue, get_espn_service())
            finally:
                await db.rollback()
    finally:
        await venue.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market-id", type=int, required=True)
    args = parser.parse_args()
    try:
        result = asyncio.run(_run(args.market_id))
    except (Unverified, httpx.HTTPError) as error:
        reason = str(error) if isinstance(error, Unverified) else type(error).__name__
        print(
            json.dumps(
                {"market_id": args.market_id, "verdict": "unverified", "reason": reason}
            )
        )
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
