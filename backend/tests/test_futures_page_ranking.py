"""The week's games on a futures page: the ones that decide most come first.

"Games This Week" went by start time and stopped at twenty. On a title board with
a full week of games the favorite's best game could be twelfth, or cut off the
list, below games between clubs at 1%.

The rule is shared with the website: both answer ``contracts/futures_page_ranking.json``.
The second half runs the real route over a real (in-memory) database, because the
rule is only worth something if the query hands it the right games. Every name
and price is made up.
"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy import event as sa_event
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.models import Base, Event, FuturesMarket, FuturesOutcome, Sport, Team
from app.routes import futures as route

CONTRACT = Path(__file__).resolve().parents[2] / "contracts" / "futures_page_ranking.json"
SHARED = json.loads(CONTRACT.read_text())
CASES, BOARDS = SHARED["cases"], SHARED["boards"]


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_the_shared_cases(case):
    board = case["board"]
    rows = [
        {
            "event_id": game["id"],
            "commence_time": game["starts"],
            "undecided": game["undecided"],
            "linked_teams": [
                {"probability": board[place - 1] if place <= len(board) else None}
                for place in game["contenders"]
            ],
        }
        for game in case["games"]
    ]
    ranked = route._games_that_decide_most_first(rows, board)
    assert [row["event_id"] for row in ranked] == case["order"]


# ── The route, over real rows ─────────────────────────────────────────────────

LEAGUE = "basketball_harbor"
MARKET_ID = 71001


def _ago(hours: float) -> datetime:
    return datetime.now(UTC) - timedelta(hours=hours)


def _game(event_id: int, home: int, away: int, hours: float, **extra) -> Event:
    """A game between the clubs at two places on the board, `hours` from now."""
    return Event(
        id=event_id,
        sport_id=1,
        home_team_id=home,
        away_team_id=away,
        home_team_name=f"Harbor Club {home}",
        away_team_name=f"Harbor Club {away}",
        commence_time=_ago(-hours),
        **{"status": "scheduled", "external_id": f"provider:{event_id}", **extra},
    )


def _serve(probabilities, games, *, market_type="field", names=None):
    """The route's own answer for a board with these prices and this week."""
    names = names or [f"Harbor Club {place}" for place in range(1, len(probabilities) + 1)]
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Sport(id=1, key=LEAGUE, name="Harbor League"))
        for place in range(1, len(probabilities) + 1):
            s.add(Team(id=place, sport_id=1, name=f"Harbor Club {place}", slug=f"club-{place}"))
        s.add(
            FuturesMarket(
                id=MARKET_ID,
                source="odds_api",
                external_id="harbor-title",
                name="Harbor League: 2020 Champion",
                category="championship",
                market_type=market_type,
                llm_sport_category="basketball",
                status="open",
            )
        )
        for place, probability in enumerate(probabilities, start=1):
            s.add(
                FuturesOutcome(
                    id=900 + place,
                    market_id=MARKET_ID,
                    external_id=f"club-{place}",
                    name=names[place - 1],
                    team_id=place,
                    current_probability=probability,
                    rank=place,
                    last_updated=_ago(0.1),
                )
            )
        s.add_all(games)
        s.commit()

    # SQLite hands times back without a zone. PostgreSQL does not.
    def _with_zone(target, _context):
        for name in ("commence_time",):
            value = getattr(target, name)
            if value is not None and value.tzinfo is None:
                target.__dict__[name] = value.replace(tzinfo=UTC)

    sa_event.listen(Event, "load", _with_zone)
    try:
        with Session(engine) as s:

            class _Shim:
                async def execute(self, statement, *args, **kwargs):
                    return s.execute(statement, *args, **kwargs)

            return asyncio.run(route.get_related_events(market_id=MARKET_ID, db=_Shim()))
    finally:
        sa_event.remove(Event, "load", _with_zone)


def _ids(payload) -> list[int]:
    return [row["event_id"] for row in payload["events"]]


#: A favorite, five behind it, and a long tail.
BOARD = [0.24, 0.16, 0.12, 0.09, 0.07, 0.05] + [0.01] * 24


def test_the_favorite_against_the_third_choice_leads_two_long_shots_that_play_sooner():
    payload = _serve(BOARD, [_game(1, 20, 21, 3), _game(2, 9, 10, 20), _game(3, 1, 3, 90)])
    assert _ids(payload) == [3, 1, 2]


def test_a_game_that_decides_a_lot_is_never_cut_for_being_late_in_the_week():
    """Twenty-four long-shot games come first on the clock, and the list holds twenty."""
    early = [_game(100 + n, 7 + n, 30 - n, 2 + n) for n in range(12)]
    later = [_game(200 + n, 7 + n, 30 - n, 30 + n) for n in range(12)]
    payload = _serve(BOARD, [*early, *later, _game(1, 1, 2, 160)])
    assert _ids(payload)[0] == 1
    assert len(_ids(payload)) == route.RELATED_EVENTS_LIMIT == payload["total_count"]


def test_what_is_over_or_unreported_comes_after_what_is_still_to_be_decided():
    payload = _serve(
        BOARD,
        [
            _game(1, 1, 2, -5, status="completed", home_score=90, away_score=80),
            _game(2, 20, 21, 30),
            _game(3, 22, 23, -1, status="live", home_score=40, away_score=38),
            _game(4, 1, 4, -6),  # said to start six hours ago, and nobody reported it
            _game(5, 2, 3, -1, status="live"),  # "live" by the clock alone
        ],
    )
    assert {row["event_id"]: row["undecided"] for row in payload["events"]} == {
        1: False,
        2: True,
        3: True,
        4: False,
        5: False,
    }
    assert _ids(payload)[:2] == [3, 2]
    assert set(_ids(payload)[2:]) == {1, 4, 5}


def test_a_game_marked_live_before_it_starts_is_a_game_still_to_be_played():
    payload = _serve(BOARD, [_game(1, 20, 21, 5), _game(2, 1, 2, 40, status="live")])
    assert [(row["event_id"], row["status"], row["undecided"]) for row in payload["events"]] == [
        (2, "scheduled", True),
        (1, "scheduled", True),
    ]


@pytest.mark.parametrize("board", BOARDS, ids=[board["name"] for board in BOARDS])
def test_a_contest_between_two_named_sides_keeps_its_games_by_start_time(board):
    """The 20% side plays in four hours, the 80% favorite in thirty.

    The two numbers are the price of one contest, so they weigh no other game. That
    is as true before the market's type is stored, when the page already draws two
    named sides as a duel.
    """
    payload = _serve(
        [0.8, 0.2, 0.1][: len(board["contenders"])],
        [_game(1, 2, 8, 4), _game(2, 1, 9, 30)],
        market_type=board["market_type"],
        names=board["contenders"],
    )
    assert _ids(payload) == ([1, 2] if board["one_contest"] else [2, 1])


def test_a_reserved_slot_the_page_leaves_out_does_not_make_two_sides_a_field():
    names = ["Harbor Lanterns", "Ridge Foxes", "Player A"]
    games = [_game(1, 2, 8, 4), _game(2, 1, 9, 30)]
    assert _ids(_serve([0.8, 0.2, None], games, market_type=None, names=names)) == [1, 2]


def test_a_stored_duel_keeps_its_games_by_start_time_with_a_third_row_on_the_board():
    payload = _serve(
        [0.58, 0.42, 0.01], [_game(1, 2, 3, 4), _game(2, 1, 3, 30)], market_type="duel"
    )
    assert _ids(payload) == [1, 2]


def test_a_week_with_hundreds_of_games_still_finds_the_ones_that_decide_most():
    """A college board: 120 contenders, 300 games before the favorite's."""
    board = [0.2, 0.15, 0.1] + [0.004] * 117
    crowd = [_game(1000 + n, 50 + n % 70, 119 - n % 60, 1 + n * 0.4) for n in range(300)]
    payload = _serve(board, [*crowd, _game(1, 1, 3, 150), _game(2, 2, 60, 155)])
    assert _ids(payload)[:2] == [1, 2]
