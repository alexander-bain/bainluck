"""Guard: a game listed under another school's name is not on the site twice (#14596).

THE ROW. Production: `15357678`, "Lafayette Leopards @ Morehead St Eagles", Dec 2,
suspended, no score, on both schools' team pages and in search. It was Louisiana's
game. The odds feed listed that game twice under two ids of its own: once for the
Louisiana Ragin' Cajuns, once for the Lafayette Leopards.

TWO HALVES, and each is defended here:

* THE SLATE. A listing under the Leopards' name, beside Louisiana's listing against
  the same opponent at the same hour, is left out as the slate is read, so no row is
  made. A bare "Lafayette" is never the Leopards when the fixture is Louisiana's.
  Every way it could take a REAL Leopards game is asserted to keep it.
* THE TEAM PAGE. A listing both of whose teams hold a final against someone else
  inside the hour is left off the rails, as search and the league page have done
  since #7345. The verdict's SQL runs against a real Postgres in
  `tests/integration/test_same_instant_refutation_7345_pg.py`; this file is about
  the page asking for it, obeying it and surviving it.

Nothing here joins, renames or merges two rows.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.orm import Session

from app.models.models import Event
from app.routes import teams as route
from app.services.odds_api import OddsAPIService
from app.utils.odds_listing_names import (
    LISTED_UNDER_ANOTHER_SCHOOLS_NAME,
    drop_misnamed_listings,
)
from tests.test_team_page_twin_fold_5487 import (
    RED_SOX_ID,
    ROYALS_ID,
    S_MLB,
    _engine,
    _event,
)

LEOPARDS = "Lafayette Leopards"
LOUISIANA = "Louisiana Ragin' Cajuns"
MOREHEAD = "Morehead St Eagles"
FDU = "Fairleigh Dickinson Knights"


def _listing(lid, away, home, at="22:15"):
    return {
        "id": lid,
        "sport_key": "basketball_wncaab",
        "commence_time": f"2020-12-02T{at}:00Z",
        "home_team": home,
        "away_team": away,
        "bookmakers": [{"key": "bovada"}],
    }


REAL = _listing("5c31", LOUISIANA, MOREHEAD)
MISNAMED = _listing("c17b", LEOPARDS, MOREHEAD)
LEOPARDS_OWN = _listing("a001", FDU, LEOPARDS, "23:00")
BYSTANDER = _listing("b002", "Kennesaw State Owls", "Charlotte 49ers", "22:00")


def _ids(slate):
    return [listing["id"] for listing in drop_misnamed_listings(slate)]


class TestTheSlate:
    @pytest.mark.parametrize("misnamed_first", [True, False])
    def test_louisianas_game_is_listed_once_under_louisianas_name(self, misnamed_first):
        pair = [MISNAMED, REAL] if misnamed_first else [REAL, MISNAMED]
        assert _ids([BYSTANDER, *pair, LEOPARDS_OWN]) == ["b002", "5c31", "a001"]

    def test_it_is_left_out_whichever_side_is_at_home(self):
        real = _listing("5c31", MOREHEAD, LOUISIANA)
        misnamed = _listing("c17b", MOREHEAD, LEOPARDS)
        assert _ids([misnamed, real]) == ["5c31"]
        # One source can also swap the sides; it is still one game.
        assert _ids([MISNAMED, real]) == ["5c31"]

    def test_the_two_starts_may_differ_inside_the_hour(self):
        assert _ids([_listing("c17b", LEOPARDS, MOREHEAD, "23:15"), REAL]) == ["5c31"]

    def test_the_provider_client_hands_out_the_clean_slate(self):
        """Every reader of the feed goes through this one call."""
        slate = [MISNAMED, REAL, LEOPARDS_OWN]
        response = SimpleNamespace(
            json=lambda: slate, raise_for_status=lambda: None, headers={}
        )
        service = OddsAPIService(api_key="made-up")
        with patch.object(service.client, "get", new=AsyncMock(return_value=response)):
            served = asyncio.run(service.get_odds("basketball_wncaab"))
        assert [listing["id"] for listing in served] == ["5c31", "a001"]


class TestARealLeopardsGameAlwaysStays:
    def test_with_no_louisiana_listing_beside_it(self):
        assert _ids([MISNAMED, LEOPARDS_OWN]) == ["c17b", "a001"]

    def test_while_louisiana_plays_someone_else_at_that_minute(self):
        elsewhere = _listing("d003", LOUISIANA, "Troy Trojans", "23:00")
        assert _ids([LEOPARDS_OWN, elsewhere]) == ["a001", "d003"]

    def test_when_both_schools_meet_one_opponent_hours_apart(self):
        """A tournament day: the opponent really does play both."""
        morning = _listing("e004", LEOPARDS, MOREHEAD, "16:00")
        assert _ids([morning, REAL]) == ["e004", "5c31"]

    def test_when_the_two_schools_play_each_other(self):
        meeting = _listing("f005", LEOPARDS, LOUISIANA)
        assert _ids([meeting, REAL]) == ["f005", "5c31"]

    def test_louisianas_own_listing_is_never_the_one_left_out(self):
        """The table runs one way: nobody calls the Leopards "Louisiana"."""
        assert LOUISIANA not in LISTED_UNDER_ANOTHER_SCHOOLS_NAME
        assert _ids([REAL, MISNAMED, REAL]) == ["5c31", "5c31"]


def test_odd_input_comes_back_as_it_came():
    no_start = {k: v for k, v in MISNAMED.items() if k != "commence_time"}
    odd = [
        no_start,
        {**MISNAMED, "commence_time": "soon"},
        {**MISNAMED, "commence_time": None},
        {**MISNAMED, "home_team": None},
        {},
        "not a listing",
    ]
    assert drop_misnamed_listings([*odd, REAL]) == [*odd, REAL]
    # A real listing that cannot be read is no evidence either.
    assert drop_misnamed_listings([MISNAMED, {**REAL, "commence_time": None}]) == [
        MISNAMED,
        {**REAL, "commence_time": None},
    ]
    assert drop_misnamed_listings({"message": "quota"}) == {"message": "quota"}
    assert drop_misnamed_listings(None) is None


# ── the team page ────────────────────────────────────────────────────────────

LISTING, FINAL = 15357678, 15350773


def _rail_rows():
    """A scoreless listing beside the page's own team's final of the same evening."""
    evening = datetime.now(timezone.utc) - timedelta(days=2)
    return [
        _event(LISTING, when=evening, external_id="c17b", status="suspended"),
        _event(
            FINAL,
            when=evening + timedelta(minutes=45),
            espn_id="401919900",
            status="completed",
            scores=(54, 50),
        ),
    ]


def _recent_ids(verdict):
    with Session(_engine(*_rail_rows())) as s:

        class _Db:
            async def execute(self, statement):
                return s.execute(statement)

        with patch.object(route, "same_instant_refuted_on_page", new=verdict):
            page = asyncio.run(route.get_team("boston-red-sox", db=_Db()))
    return [card["id"] for card in page["recent_events"]]


class TestTheTeamPage:
    def test_a_refuted_listing_is_not_on_the_page(self):
        verdict = AsyncMock(return_value={LISTING: (1, FINAL)})
        assert _recent_ids(verdict) == [FINAL]
        verdict.assert_awaited_once()
        asked_about = {row.id for row in verdict.await_args.args[1]}
        assert asked_about == {LISTING, FINAL}

    def test_the_page_shows_it_when_nothing_refutes_it(self):
        """Non-vacuous: no other step of the page withholds this row."""
        assert _recent_ids(AsyncMock(return_value={})) == [FINAL, LISTING]

    def test_a_failing_verdict_serves_the_page(self):
        failing = AsyncMock(side_effect=RuntimeError("boom"))
        assert _recent_ids(failing) == [FINAL, LISTING]

    def test_both_rails_are_asked_about_and_both_obey(self):
        def row(eid):
            return Event(
                id=eid, sport_id=S_MLB, home_team_id=RED_SOX_ID, away_team_id=ROYALS_ID
            )

        verdict = AsyncMock(return_value={2: (8, 9), 3: (8, 9)})
        with patch.object(route, "same_instant_refuted_on_page", new=verdict):
            upcoming, recent = asyncio.run(
                route._drop_refuted_listings(
                    None, RED_SOX_ID, [row(1), row(2)], [row(3), row(4)]
                )
            )
        assert ([e.id for e in upcoming], [e.id for e in recent]) == ([1], [4])
