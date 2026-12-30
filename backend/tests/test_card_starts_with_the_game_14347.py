"""#14347: which starts put a pinned game's card on the Lock Screen in the same pass.

The start pass asks the score source about a pinned game around its scheduled start.
Here the source's own answers (in progress, delayed, postponed, still to come, or
none) go through the REAL quick read and the REAL score update, and then through the
real pass with a transport that only records. A card is sent only when the source
says the game is on.
"""

from __future__ import annotations

import copy
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.services import activitykit_fast_score_refresh as fast_refresh
from app.services.activitykit_start_dispatch import dispatch_kickoff_starts
from app.services.espn_api import ESPNAPIService
from app.services.push_audience import KickoffPlan, StartTarget
from app.utils import espn_helpers
from tests.test_activitykit_start_push_13052 import _FakeTransportPool, _MemoryDedup
from tests.test_espn_soccer_full_time_2908 import BRAGA_GIL_VICENTE_POSTPONED
from tests.test_postponed_fixture_is_never_promoted_8960 import ESPN_ID, _Event

KICKOFF = datetime(2001, 10, 15, 23, 0, tzinfo=timezone.utc)
STATES = {
    "in progress": ("STATUS_IN_PROGRESS", "in", "11:02 - 1st Quarter", 1),
    # Soccer: the source names the half, and the score update leaves "live" to the
    # one-minute clock pass on purpose. The card follows that pass, as before.
    "first half": ("STATUS_FIRST_HALF", "in", "2'", 1),
    "still to come": ("STATUS_SCHEDULED", "pre", "Scheduled", 0),
    "delayed": ("STATUS_DELAYED", "pre", "Delayed", 0),
}


def _source_says(state: str):
    """The score source's answer about this game, read by its own parser."""
    payload = copy.deepcopy(BRAGA_GIL_VICENTE_POSTPONED)
    payload["id"] = ESPN_ID
    payload["date"] = KICKOFF.strftime("%Y-%m-%dT%H:%MZ")
    if state in STATES:
        name, phase, detail, period = STATES[state]
        payload["status"]["type"].update(
            name=name,
            state=phase,
            completed=False,
            description=detail,
            detail=detail,
            shortDetail=detail,
        )
        payload["status"]["period"] = period
        competition = payload["competitions"][0]
        competition["status"] = copy.deepcopy(payload["status"])
    return ESPNAPIService()._parse_event(payload)


class _Night:
    """One pinned game in a store that answers the pass's own questions."""

    def __init__(self, state: str, now: datetime) -> None:
        self.state, self.now = state, now
        self.ee = None if state == "no answer" else _source_says(state)
        sport = "soccer_test" if state == "first half" else "basketball_test"
        self.game = _Event(
            id=4201,
            commence_time=KICKOFF,
            espn_id=ESPN_ID,
            sport=SimpleNamespace(id=1, key=sport),
        )

    # -- the database -------------------------------------------------------
    @asynccontextmanager
    async def sessions(self):
        yield self

    @asynccontextmanager
    async def begin_nested(self):
        yield self

    async def commit(self):
        pass

    async def flush(self):
        pass

    async def execute(self, statement, *_a, **_k):
        sql = str(statement)
        rows = []
        if sql.startswith("SELECT events.id, events.espn_id"):
            rows = [(self.game.id, self.game.espn_id, self.game.sport.key)]
        elif "push_devices" in sql:  # the pinned games around their start
            rows = [(self.game.id,)] if self.game.status == "scheduled" else []
        elif "FROM events" in sql:
            rows = [self.game]
        return SimpleNamespace(
            all=lambda: rows,
            scalars=lambda: SimpleNamespace(all=lambda: rows, first=lambda: None),
            scalar_one_or_none=lambda: None,
            scalar=lambda: None,
            rowcount=1,
        )

    def add(self, _row):
        pass

    # -- the score source -----------------------------------------------------
    def _get_espn_path(self, _sport_key):
        return "soccer/test"

    async def get_scoreboard(self, _sport_key):
        if self.ee is None:
            raise ConnectionError("no answer")
        return [self.ee]

    async def get_event(self, *_a):
        return None

    async def close(self):
        pass

    # -- the pass --------------------------------------------------------------
    async def cards_sent(self) -> int:
        async def refresh(event_ids):
            return await fast_refresh.refresh_active_live_activity_scores(
                self.sessions,
                event_ids,
                espn_factory=lambda: self,
                clock=lambda: self.now,
            )

        async def live_games(_db, _now):
            return [self.game.id] if self.game.status == "live" else []

        def detail(_db, _event_id):
            return {
                "id": self.game.id,
                "status": self.game.status,
                "home_team": "Harbor Town",
                "away_team": "Summit City",
            }

        target = StartTarget(uuid4(), "production", True, "1.0.8", "aa" * 32)
        pool = _FakeTransportPool()

        class _Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return self.now

        with (
            patch.object(espn_helpers, "datetime", _Frozen),
            patch(
                "app.services.activitykit_start_dispatch.kickoff_plan",
                AsyncMock(return_value=KickoffPlan(start=[target], alert=[])),
            ),
            patch(
                "app.services.activitykit_start_dispatch._active_device_ids_for_event",
                AsyncMock(return_value=set()),
            ),
        ):
            await dispatch_kickoff_starts(
                self.sessions,
                pool,
                AsyncMock(return_value="jwt"),
                _MemoryDedup(),
                now=self.now,
                detail_reader=AsyncMock(side_effect=detail),
                candidate_finder=live_games,
                score_refresher=refresh,
            )
        return len(pool.for_env("production").calls)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "after_start", "status", "cards"),
    [
        ("in progress", timedelta(seconds=70), "live", 1),
        ("in progress", timedelta(seconds=-90), "live", 1),  # it began a little early
        ("first half", timedelta(seconds=70), "scheduled", 0),
        ("still to come", timedelta(seconds=70), "scheduled", 0),
        ("delayed", timedelta(minutes=10), "scheduled", 0),
        ("postponed", timedelta(seconds=70), "suspended", 0),
        ("no answer", timedelta(seconds=70), "scheduled", 0),
    ],
)
async def test_only_a_game_that_is_on_gets_its_card(state, after_start, status, cards):
    night = _Night(state, KICKOFF + after_start)
    assert await night.cards_sent() == cards
    assert night.game.status == status
