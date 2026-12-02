"""#14198 — /api/leagues/{sport_key} attaches prematch_odds with rendered percents.

Celtics at Mavericks (event 15356451, Nov 30):
- opening_odds on the event is 0.5652 / 0.4349 (57% / 43%)
- prematch_odds from Kalshi before kickoff is 0.575 / 0.425 with served
  away_rendered_percent=58, home_rendered_percent=42

Because build_league never called attach_settled_prematch_odds, recent_results
carried no prematch_odds key at all, so both 1.0.8 and 1.0.7 fell back to
opening_odds and showed 57% / 43% while /api/events/15356451 showed 58% / 42%.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.models.models import Base, Event, Sport  # noqa: E402
from app.routes import league_futures as route  # noqa: E402
from app.utils import prematch_reading  # noqa: E402


NBA = "basketball_nba"
S_NBA = 402
SPECIMEN = 15_356_451


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _finished_nba_event(
    event_id: int = SPECIMEN,
    *,
    hours_ago: float = 10,
    status: str = "completed",
    scores: tuple[int | None, int | None] = (101, 125),
) -> Event:
    kick = _now() - timedelta(hours=hours_ago)
    return Event(
        id=event_id,
        sport_id=S_NBA,
        home_team_name="Dallas Mavericks",
        away_team_name="Boston Celtics",
        commence_time=kick,
        completed_at=kick + timedelta(hours=2.5) if status == "completed" else None,
        status=status,
        home_score=scores[0],
        away_score=scores[1],
        opening_home_probability=0.4349,
        opening_away_probability=0.5652,
        win_probability_sources=None,
    )


def _upcoming_nba_event(event_id: int = SPECIMEN + 1) -> Event:
    return Event(
        id=event_id,
        sport_id=S_NBA,
        home_team_name="Los Angeles Lakers",
        away_team_name="Denver Nuggets",
        commence_time=_now() + timedelta(hours=6),
        status="scheduled",
        opening_home_probability=0.52,
        opening_away_probability=0.48,
        win_probability_sources={"betting": {"home_prob": 0.52}},
    )


def _prior_row(
    event_id: int = SPECIMEN,
    *,
    source: str = "kalshi",
    home: float = 0.425,
    away: float = 0.575,
):
    return SimpleNamespace(
        event_id=event_id,
        source=source,
        home_win_probability=home,
        away_win_probability=away,
        draw_probability=None,
    )


def _engine(*rows) -> object:
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add(Sport(id=S_NBA, key=NBA, name="NBA", group="Basketball"))
        for r in rows:
            s.add(r)
        s.commit()
    return eng


class _Session:
    def __init__(self, session: Session, prior_rows=(), *, fail_prematch: bool = False):
        self._s = session
        self.prior_rows = list(prior_rows)
        self.fail_prematch = fail_prematch
        self.prematch_calls: list[dict] = []

    async def begin_nested(self):
        return AsyncMock()

    async def execute(self, statement, *args, **kwargs):
        sql = " ".join(str(statement).split())
        if "statement_timeout" in sql:
            return SimpleNamespace(all=lambda: [])
        if sql == " ".join(prematch_reading.prematch_prior_sql().split()):
            binds = args[0] if args else kwargs
            self.prematch_calls.append(binds)
            if self.fail_prematch:
                raise RuntimeError("canceling statement due to statement timeout")
            ids = set(binds.get("ids") or [])
            return SimpleNamespace(
                all=lambda: [r for r in self.prior_rows if r.event_id in ids]
            )
        return self._s.execute(statement)


def _build(*events, prior_rows=(), fail_prematch: bool = False):
    eng = _engine(*events)
    with Session(eng) as s:
        session = _Session(s, prior_rows=prior_rows, fail_prematch=fail_prematch)
        payload = asyncio.run(route.build_league(NBA, session))
    return payload, session


class TestLeagueRailsAttachPrematchOdds14198:
    def test_recent_result_serves_58_42_prematch_odds_not_opening_57_43(self):
        payload, session = _build(
            _finished_nba_event(),
            prior_rows=[_prior_row()],
        )
        cards = {row["id"]: row for row in payload["recent_results"]}
        card = cards[SPECIMEN]

        assert "prematch_odds" in card, (
            "/api/leagues/{sport_key} omitted prematch_odds so the NBA list "
            "fell back to opening_odds (57%/43%) instead of Kalshi's 58%/42%"
        )
        pre = card["prematch_odds"]
        assert pre["source"] == "kalshi"
        assert pre["away_probability"] == 0.575
        assert pre["home_probability"] == 0.425
        assert pre["away_rendered_percent"] == 58
        assert pre["home_rendered_percent"] == 42
        assert (pre["away_rendered_percent"], pre["home_rendered_percent"]) != (57, 43)
        assert len(session.prematch_calls) == 1
        assert session.prematch_calls[0]["ids"] == [SPECIMEN]

    def test_upcoming_only_league_does_not_get_prematch_odds(self):
        payload, session = _build(
            _upcoming_nba_event(),
            prior_rows=[_prior_row(SPECIMEN + 1)],
        )
        cards = {row["id"]: row for row in payload["upcoming_games"]}
        assert "prematch_odds" not in cards[SPECIMEN + 1]
        assert session.prematch_calls == []

    def test_failed_prematch_read_degrades_without_dropping_rail_cards(self):
        payload, _ = _build(
            _finished_nba_event(),
            prior_rows=[_prior_row()],
            fail_prematch=True,
        )
        cards = {row["id"]: row for row in payload["recent_results"]}
        assert SPECIMEN in cards
        # attach_settled_prematch_odds falls back cleanly to opening_odds -> books
        assert cards[SPECIMEN]["prematch_odds"]["source"] == "books"
        assert cards[SPECIMEN]["opening_odds"]["away_probability"] == 0.5652

    def test_cache_slot_rejects_stale_policy_without_prematch_odds(self):
        rc = MagicMock()
        stale_blob = json.dumps(
            {
                "sport_key": NBA,
                "recent_results": [{"id": SPECIMEN, "status": "completed"}],
                "_game_price_policy": "no_opening_as_current",
            }
        )
        rc.get.return_value = stale_blob
        assert route._read_league_slot(rc, "bainluck:league:basketball_nba") is None

        fresh_blob = json.dumps(
            {
                "sport_key": NBA,
                "recent_results": [{"id": SPECIMEN, "status": "completed"}],
                "_game_price_policy": route._GAME_PRICE_POLICY,
            }
        )
        rc.get.return_value = fresh_blob
        assert route._read_league_slot(rc, "bainluck:league:basketball_nba") is not None
