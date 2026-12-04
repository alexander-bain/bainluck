"""Golden field-for-field parity test for GET /api/events/{id}/related-futures (#14540).

Captures ``origin/master``'s exact output on a real SQLite-backed database across
all five required game shapes (under a frozen clock so timestamps, deadlines, and
relative windows are bit-for-bit reproducible):
1. ``finished_recent``: finished 7 days ago, with open & settled season futures,
   settled game stat prop (shown via box score), and finished moneyline (filtered).
2. ``finished_old``: finished 120 days ago, with resolved/closed season markets
   updated >90 days ago (verifying older finished games keep their season rows).
3. ``scheduled``: upcoming game, with open season futures, open game prop, and a
   Kalshi untraded zero-bid leg refused by ``_page_withheld_outcome_ids`` (#9008).
4. ``live``: in-progress game exercising ``live_play=True`` withheld checks (#9938)
   beside open season futures and open game props.
5. ``many_open_markets``: finished game whose teams span 60 open tier 1-4 season
   markets (1,200 outcomes) plus discarded matchup props.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event as sa_event, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


from fastapi.encoders import jsonable_encoder  # noqa: E402

from app.models.models import (  # noqa: E402
    Base,
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    Sport,
    Team,
)
from app.routes import events as events_route  # noqa: E402

pytestmark = pytest.mark.usefixtures("offline_redis_no_retry_sleep")

FROZEN_ISO = "2026-10-15T18:00:00Z"
NOW = datetime(2026, 10, 15, 18, 0, 0, tzinfo=timezone.utc)
FIXTURE_PATH = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "related_futures_golden_master_14540.json"
)

_TABLES = [
    Sport.__table__,
    Team.__table__,
    Event.__table__,
    FuturesMarket.__table__,
    FuturesOutcome.__table__,
    FuturesOddsSnapshot.__table__,
]


class _AsyncSqliteSessionShim:
    """Async session facade over a real sync SQLite Session."""

    def __init__(self, session: Session):
        self._s = session

    async def execute(self, statement, params=None):
        if params and "outcome_ids" in params:
            oids = [int(x) for x in params["outcome_ids"]]
            if not oids:
                return SimpleNamespace(all=lambda: [])
            placeholders = ", ".join(str(x) for x in oids)
            rows = self._s.execute(
                text(
                    "SELECT outcome_id, COUNT(DISTINCT bookmaker) AS bm_count "
                    f"FROM futures_odds_snapshots WHERE outcome_id IN ({placeholders}) "
                    "GROUP BY outcome_id"
                )
            ).all()
            return SimpleNamespace(all=lambda rows=rows: rows)
        return self._s.execute(statement, params or {})

    async def scalar(self, statement, params=None):
        return self._s.scalar(statement, params or {})

    async def begin_nested(self):
        return _AsyncNestedShim()


class _AsyncNestedShim:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _seed_golden_slate(s: Session) -> dict[str, int]:
    nba = Sport(id=1, key="basketball_nba", name="NBA", active=True)
    nfl = Sport(id=2, key="americanfootball_nfl", name="NFL", active=True)
    s.add_all([nba, nfl])

    teams = [
        Team(
            id=101,
            sport_id=1,
            name="Phoenix Suns",
            abbreviation="PHX",
            location="Phoenix",
            alternate_names=["Suns"],
        ),
        Team(
            id=102,
            sport_id=1,
            name="Orlando Magic",
            abbreviation="ORL",
            location="Orlando",
            alternate_names=["Magic"],
        ),
        Team(
            id=103,
            sport_id=1,
            name="Boston Celtics",
            abbreviation="BOS",
            location="Boston",
            alternate_names=["Celtics"],
        ),
        Team(
            id=104,
            sport_id=1,
            name="Denver Nuggets",
            abbreviation="DEN",
            location="Denver",
            alternate_names=["Nuggets"],
        ),
        Team(
            id=201,
            sport_id=2,
            name="Kansas City Chiefs",
            abbreviation="KC",
            location="Kansas City",
            alternate_names=["Chiefs"],
        ),
    ]
    s.add_all(teams)

    event_rows = {
        "finished_recent": Event(
            id=1001,
            sport_id=1,
            home_team_id=101,
            away_team_id=102,
            home_team_name="Phoenix Suns",
            away_team_name="Orlando Magic",
            commence_time=NOW - timedelta(days=7, hours=3),
            completed_at=NOW - timedelta(days=7),
            status="completed",
            home_score=114,
            away_score=108,
            box_score_data={"quarters": [{"q": 1, "home": 30, "away": 26}]},
            win_probability_sources={"betting": {"home_probability": 0.61}},
        ),
        "finished_old": Event(
            id=1002,
            sport_id=1,
            home_team_id=103,
            away_team_id=104,
            home_team_name="Boston Celtics",
            away_team_name="Denver Nuggets",
            commence_time=NOW - timedelta(days=120, hours=3),
            completed_at=NOW - timedelta(days=120),
            status="completed",
            home_score=105,
            away_score=99,
            box_score_data={"quarters": [{"q": 1, "home": 28, "away": 24}]},
            win_probability_sources={"betting": {"home_probability": 0.55}},
        ),
        "scheduled": Event(
            id=1003,
            sport_id=1,
            home_team_id=101,
            away_team_id=103,
            home_team_name="Phoenix Suns",
            away_team_name="Boston Celtics",
            commence_time=NOW + timedelta(days=2),
            status="scheduled",
            win_probability_sources={"betting": {"home_probability": 0.52}},
        ),
        "live": Event(
            id=1004,
            sport_id=1,
            home_team_id=102,
            away_team_id=104,
            home_team_name="Orlando Magic",
            away_team_name="Denver Nuggets",
            commence_time=NOW - timedelta(hours=1),
            status="live",
            home_score=58,
            away_score=56,
            win_probability_sources={"betting": {"home_probability": 0.54}},
        ),
        "many_open_markets": Event(
            id=1005,
            sport_id=1,
            home_team_id=101,
            away_team_id=102,
            home_team_name="Phoenix Suns",
            away_team_name="Orlando Magic",
            commence_time=NOW - timedelta(days=3, hours=3),
            completed_at=NOW - timedelta(days=3),
            status="completed",
            home_score=119,
            away_score=111,
            win_probability_sources={"betting": {"home_probability": 0.64}},
        ),
    }
    s.add_all(event_rows.values())

    next_mid = 5000
    next_oid = 50000
    next_sid = 500000

    def _add_market(
        *,
        sport_id: int = 1,
        source: str = "odds_api",
        ext: str,
        name: str,
        status: str = "open",
        tier: int = 1,
        event_id: int | None = None,
        cat: str = "basketball",
        res_delta_days: int = 90,
        settled_delta_days: int | None = None,
        legs: list[dict],
    ) -> int:
        nonlocal next_mid, next_oid, next_sid
        mid = next_mid
        next_mid += 1
        s.add(
            FuturesMarket(
                id=mid,
                sport_id=sport_id,
                source=source,
                external_id=ext,
                name=name,
                status=status,
                market_tier=tier,
                event_id=event_id,
                llm_sport_category=cat,
                resolution_date=NOW + timedelta(days=res_delta_days),
                settled_at=(
                    NOW + timedelta(days=settled_delta_days)
                    if settled_delta_days is not None
                    else None
                ),
            )
        )
        for leg in legs:
            oid = next_oid
            next_oid += 1
            s.add(
                FuturesOutcome(
                    id=oid,
                    market_id=mid,
                    external_id=leg["ext"],
                    name=leg["name"],
                    team_id=leg.get("team_id"),
                    current_probability=leg["prob"],
                    probability_change_24h=leg.get("chg", 0.01),
                    current_yes_bid=leg.get("bid"),
                    current_yes_ask=leg.get("ask"),
                    last_updated=leg.get("updated", NOW - timedelta(minutes=10)),
                    resolution_source=leg.get("res_src"),
                    is_winner=leg.get("is_winner"),
                )
            )
            for bk in leg.get("books", ()):
                s.add(
                    FuturesOddsSnapshot(
                        id=next_sid,
                        outcome_id=oid,
                        bookmaker=bk,
                        probability=leg["prob"],
                        captured_at=NOW - timedelta(minutes=10),
                    )
                )
                next_sid += 1
        return mid

    # 1. Core NBA championship & conference open markets + old settled + recent settled
    _add_market(
        ext="nba-champ-open",
        name="NBA Championship Winner",
        status="open",
        tier=1,
        legs=[
            {"ext": "c-phx", "name": "Phoenix Suns", "team_id": 101, "prob": 0.14, "books": ["dk", "fd"]},
            {"ext": "c-orl", "name": "Orlando Magic", "team_id": 102, "prob": 0.08, "books": ["dk"]},
            {"ext": "c-bos", "name": "Boston Celtics", "team_id": 103, "prob": 0.24, "books": ["dk", "fd", "mgm"]},
            {"ext": "c-den", "name": "Denver Nuggets", "team_id": 104, "prob": 0.16, "books": ["dk", "fd"]},
        ],
    )
    _add_market(
        source="kalshi",
        ext="KXNBAEAST-27",
        name="NBA Eastern Conference Winner",
        status="open",
        tier=2,
        legs=[
            {"ext": "KXNBAEAST-27-ORL", "name": "Orlando Magic", "team_id": 102, "prob": 0.15, "bid": 0.14, "ask": 0.16, "books": ["kalshi"]},
            # Untraded 0-bid leg refused by _page_withheld_outcome_ids (#9008)
            {"ext": "KXNBAEAST-27-BOS", "name": "Boston Celtics", "team_id": 103, "prob": 0.45, "bid": 0.0, "ask": 0.99, "updated": NOW - timedelta(days=2), "books": []},
        ],
    )
    # Resolved >90 days ago for finished_old (>90 days) coverage
    old_stamp = NOW - timedelta(days=110)
    _add_market(
        ext="nba-old-resolved",
        name="NBA Playoff Seedings 2025-26 Top Seed",
        status="resolved",
        tier=2,
        res_delta_days=-115,
        settled_delta_days=-110,
        legs=[
            {"ext": "o-bos", "name": "Boston Celtics", "team_id": 103, "prob": 1.0, "is_winner": True, "updated": old_stamp, "books": ["dk"]},
            {"ext": "o-den", "name": "Denver Nuggets", "team_id": 104, "prob": 0.0, "is_winner": False, "updated": old_stamp, "books": ["dk"]},
        ],
    )
    # Recently settled season market for finished_recent
    _add_market(
        ext="nba-recent-settled",
        name="NBA Cup Group B Winner",
        status="resolved",
        tier=2,
        res_delta_days=-2,
        settled_delta_days=-2,
        legs=[
            {"ext": "r-phx", "name": "Phoenix Suns", "team_id": 101, "prob": 1.0, "is_winner": True, "updated": NOW - timedelta(days=2), "books": ["dk"]},
            {"ext": "r-orl", "name": "Orlando Magic", "team_id": 102, "prob": 0.0, "is_winner": False, "updated": NOW - timedelta(days=2), "books": ["dk"]},
        ],
    )

    # 2. Event-linked tier-5 props (stat prop + matchup moneyline)
    _add_market(
        ext="prop-1001-stat",
        name="Phoenix Suns at Orlando Magic: Total Points Milestones",
        status="resolved",
        tier=5,
        event_id=1001,
        res_delta_days=-7,
        settled_delta_days=-7,
        legs=[
            {"ext": "p-1001-s", "name": "Phoenix Suns Over 110.5 Points", "team_id": 101, "prob": 1.0, "is_winner": True, "updated": NOW - timedelta(days=7), "books": ["dk"]},
        ],
    )
    _add_market(
        ext="prop-1001-ml",
        name="Phoenix Suns at Orlando Magic Moneyline",
        status="resolved",
        tier=5,
        event_id=1001,
        res_delta_days=-7,
        settled_delta_days=-7,
        legs=[
            {"ext": "p-1001-ml-h", "name": "Phoenix Suns", "team_id": 101, "prob": 1.0, "is_winner": True, "updated": NOW - timedelta(days=7), "books": ["dk"]},
        ],
    )
    _add_market(
        ext="prop-1003-open",
        name="Boston Celtics at Phoenix Suns: Assists Leader",
        status="open",
        tier=5,
        event_id=1003,
        res_delta_days=2,
        legs=[
            {"ext": "p-1003-a", "name": "Phoenix Suns Most Assists", "team_id": 101, "prob": 0.53, "books": ["dk"]},
        ],
    )
    _add_market(
        source="kalshi",
        ext="KXNBALIVE-1004",
        name="Orlando Magic Live Play Series Prop",
        status="open",
        tier=5,
        event_id=1004,
        res_delta_days=0,
        legs=[
            # Live-play unanchored print (bid=0, ask=0 -> refused on live game #9938)
            {"ext": "KXNBALIVE-1004-ORL", "name": "Orlando Magic Win Quarter", "team_id": 102, "prob": 0.52, "bid": 0.0, "ask": 0.0, "res_src": None, "books": ["kalshi"]},
            {"ext": "KXNBALIVE-1004-DEN", "name": "Denver Nuggets Win Quarter", "team_id": 104, "prob": 0.48, "bid": 0.47, "ask": 0.49, "books": ["kalshi"]},
        ],
    )
    # Discarded matchup prop on finished game 1005
    _add_market(
        ext="prop-1005-ml",
        name="Phoenix Suns at Orlando Magic Spread",
        status="open",
        tier=5,
        event_id=1005,
        res_delta_days=-3,
        legs=[
            {"ext": "p-1005-h", "name": "Phoenix Suns -4.5", "team_id": 101, "prob": 0.55, "books": ["dk"]},
        ],
    )

    # 3. 60 open tier 3-4 NBA markets (1,200 outcomes total) exercising batch withheld + yields
    for m_idx in range(60):
        legs = [
            {
                "ext": f"m{m_idx}-phx",
                "name": "Phoenix Suns",
                "team_id": 101,
                "prob": round(0.10 + (m_idx % 5) * 0.01, 4),
                "books": ["dk"],
            },
            {
                "ext": f"m{m_idx}-orl",
                "name": "Orlando Magic",
                "team_id": 102,
                "prob": round(0.09 + (m_idx % 5) * 0.01, 4),
                "books": ["dk"],
            },
        ]
        for o_idx in range(18):
            legs.append(
                {
                    "ext": f"m{m_idx}-other-{o_idx}",
                    "name": f"Other Contender {o_idx}",
                    "prob": 0.04,
                }
            )
        _add_market(
            ext=f"nba-bulk-{m_idx}",
            name=f"NBA Division Benchmark Market {m_idx}",
            status="open",
            tier=3 if m_idx % 2 == 0 else 4,
            res_delta_days=60 + m_idx,
            legs=legs,
        )

    s.commit()
    return {k: ev.id for k, ev in event_rows.items()}


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)


def _freeze_modules(monkeypatch) -> None:
    from sqlalchemy import or_

    import app.routes.league_futures as league_futures_mod
    import app.utils.ilike_any as ilike_mod
    import app.utils.market_staleness as staleness_mod
    import app.utils.related_futures_cache as rfc_mod

    for mod in (events_route, staleness_mod, rfc_mod, league_futures_mod):
        if hasattr(mod, "datetime"):
            monkeypatch.setattr(mod, "datetime", _FrozenDateTime)

    monkeypatch.setattr(
        ilike_mod,
        "ilike_any_lowered_once",
        lambda col, pats: or_(*(col.ilike(p) for p in pats)),
    )


def _attach_sqlite_utc(_session, target) -> None:
    """Restore tzinfo=UTC on naive datetimes read back from SQLite."""
    for attr, val in list(target.__dict__.items()):
        if isinstance(val, datetime) and val.tzinfo is None:
            target.__dict__[attr] = val.replace(tzinfo=timezone.utc)


async def _capture_all(monkeypatch) -> dict[str, dict]:
    _freeze_modules(monkeypatch)
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng, tables=_TABLES)
    sync_session = Session(eng, expire_on_commit=False)
    sa_event.listen(sync_session, "loaded_as_persistent", _attach_sqlite_utc)
    try:
        event_ids = _seed_golden_slate(sync_session)
        shim = _AsyncSqliteSessionShim(sync_session)
        results: dict[str, dict] = {}
        for label, eid in event_ids.items():
            events_route._related_futures_cache.clear()
            payload = await events_route.get_related_futures(
                event_id=eid, debug=False, db=shim
            )
            results[label] = jsonable_encoder(payload)
        return results
    finally:
        events_route._related_futures_cache.clear()
        sync_session.close()
        eng.dispose()


@pytest.mark.asyncio
async def test_related_futures_golden_parity_across_five_game_shapes(monkeypatch):
    actual = await _capture_all(monkeypatch)
    if os.environ.get("UPDATE_GOLDEN_14540") == "1":
        FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE_PATH.write_text(
            json.dumps(actual, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    assert FIXTURE_PATH.exists(), f"Missing golden fixture: {FIXTURE_PATH}"
    expected = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert list(actual.keys()) == [
        "finished_recent",
        "finished_old",
        "scheduled",
        "live",
        "many_open_markets",
    ]
    for label, exp_payload in expected.items():
        assert actual[label] == exp_payload, f"Golden mismatch on game shape {label!r}"

    # Sanity guards proving the golden fixture covers all intended behaviors
    old_names = {
        f["market_name"]
        for f in (
            actual["finished_old"]["home_team_futures"]
            + actual["finished_old"]["away_team_futures"]
        )
    }
    assert "NBA Playoff Seedings 2025-26 Top Seed" in old_names
    sched_away = {
        (f["market_name"], f["outcome_name"])
        for f in actual["scheduled"]["away_team_futures"]
    }
    # Boston's untraded 0-bid leg in KXNBAEAST-27 was withheld (#9008), open NBA Champ kept
    assert ("NBA Championship Winner", "Boston Celtics") in sched_away
    assert ("NBA Eastern Conference Winner", "Boston Celtics") not in sched_away
    live_home_names = {f["market_name"] for f in actual["live"]["home_team_futures"]}
    assert "Orlando Magic Live Play Series Prop" not in live_home_names
