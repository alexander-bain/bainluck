"""#16769 — Golf live leaderboard & multi-finish API payload coverage.

Offline pytest fixtures verifying:
- ``DataGolfPlayer`` & ``get_in_play_with_info`` parsing (preserving real ``0.0``
  probabilities, ``is_cut``, and top-level live info metadata).
- Pre-tournament state (explicit ``None`` scoring, cut line, and 1h movement).
- Round 2 in-play state with projected cut line, ``total_score`` (incl. ``0 -> "E"``),
  ``today_score``, ``thru``, ``is_cut``, multi-finish probs, ``golf_source_mark``
  attribution, and verified golfer headshots (rejecting stock & NBA namesakes).
- Delayed / rain state preserving live scores and delay reason.
- Round 4 tight finish with 1-hour movers tied to ``golf_blended_timeline.py``
  (plus explicit ``None`` when no 30-120m reference point exists).
- Settled state preserving champion / ``is_winner`` / ``golfer_result_mark`` with
  zero live overwrite even when stale live leaderboard metadata remains stored.
- ``GET /api/golf/leaderboard`` parity (explicit ``None`` vs real ``0.0``, cut line,
  ``is_cut``, source marks, and verified headshots).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

import app.routes.golf as golf_route
import app.services.database as database
import app.services.datagolf_api as datagolf_api
from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
from app.utils import golf_live_leaderboard as glb
from app.utils.golf_blended_timeline import SnapshotReading, build_golf_blended_timeline

_REAL_DATETIME = datetime
FIXED_NOW = _REAL_DATETIME(2026, 4, 10, 20, 0, 0, tzinfo=timezone.utc)


class _FrozenDatetimeMeta(type):
    def __instancecheck__(cls, instance):
        return isinstance(instance, _REAL_DATETIME)


class _FrozenDatetime(_REAL_DATETIME, metaclass=_FrozenDatetimeMeta):
    @classmethod
    def now(cls, tz=None):
        return FIXED_NOW if tz is None else FIXED_NOW.astimezone(tz)


def _freeze_golf_clock(monkeypatch) -> None:
    monkeypatch.setattr(golf_route, "datetime", _FrozenDatetime)
    monkeypatch.setattr(glb, "datetime", _FrozenDatetime)


def _create_sqlite_session():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE futures_markets (
                    id INTEGER PRIMARY KEY,
                    source TEXT,
                    external_id TEXT,
                    sport_id INTEGER,
                    event_id INTEGER,
                    name TEXT,
                    description TEXT,
                    category TEXT,
                    llm_sport_category TEXT,
                    market_tier INTEGER,
                    market_type TEXT,
                    llm_gender TEXT,
                    llm_level TEXT,
                    llm_league TEXT,
                    canonical_market_key TEXT,
                    category_tags TEXT,
                    market_tags TEXT,
                    market_metadata TEXT,
                    mutually_exclusive BOOLEAN,
                    commence_time DATETIME,
                    resolution_date DATETIME,
                    expiration_time DATETIME,
                    status TEXT,
                    settled_at DATETIME,
                    group_id TEXT,
                    group_type TEXT,
                    group_position INTEGER,
                    image_url TEXT,
                    image_width INTEGER,
                    image_height INTEGER,
                    hook_description TEXT,
                    hook_generated_at DATETIME,
                    hook_leader_at_generation TEXT,
                    is_editorial_recall BOOLEAN,
                    curation_score_adj INTEGER,
                    volume INTEGER,
                    volume_24h INTEGER,
                    max_movement_24h REAL,
                    open_interest INTEGER,
                    liquidity REAL,
                    volume_updated_at DATETIME,
                    created_at DATETIME,
                    updated_at DATETIME
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE futures_outcomes (
                    id INTEGER PRIMARY KEY,
                    market_id INTEGER,
                    external_id TEXT,
                    name TEXT,
                    team_id INTEGER,
                    current_probability REAL,
                    current_american_odds INTEGER,
                    current_yes_bid REAL,
                    current_yes_ask REAL,
                    opening_probability REAL,
                    opening_american_odds INTEGER,
                    opening_captured_at DATETIME,
                    calibration_probability REAL,
                    probability_change_24h REAL,
                    rank INTEGER,
                    rank_change_24h INTEGER,
                    opening_source TEXT,
                    is_winner BOOLEAN,
                    resolution_source TEXT,
                    volume INTEGER,
                    last_updated DATETIME,
                    price_changed_at DATETIME,
                    volume_24h REAL,
                    volume_24h_at DATETIME
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE futures_odds_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    outcome_id INTEGER,
                    bookmaker TEXT,
                    probability REAL,
                    american_odds INTEGER,
                    yes_bid REAL,
                    yes_ask REAL,
                    last_price REAL,
                    captured_at DATETIME,
                    reading_count INTEGER DEFAULT 1,
                    valid_until DATETIME
                )
                """
            )
        )
    return engine, Session(engine)


class _AsyncResultWrapper:
    def __init__(self, result):
        self._result = result

    def all(self):
        return self._result.all()

    def scalars(self):
        return self._result.scalars()

    def scalar_one_or_none(self):
        return self._result.scalar_one_or_none()


class _AsyncSessionShim:
    def __init__(self, sync_db: Session):
        self._db = sync_db

    async def execute(self, stmt, *args, **kwargs):
        return _AsyncResultWrapper(self._db.execute(stmt, *args, **kwargs))

    async def rollback(self):
        self._db.rollback()


def _seed_market_row(sync_db: Session, *, mid: int, source: str, ext_id: str, name: str, status: str = "open"):
    sync_db.execute(
        text(
            "INSERT INTO futures_markets (id, source, external_id, name, status, mutually_exclusive) "
            "VALUES (:id, :src, :ext, :name, :status, :me)"
        ),
        {
            "id": mid,
            "src": source,
            "ext": ext_id,
            "name": name,
            "status": status,
            "me": 1 if ext_id.endswith(":win") else 0,
        },
    )


def _base_tournament(
    *,
    schedule_status: str,
    live_metadata: dict | None = None,
    champion: str | None = None,
    start_offset_days: int = -1,
    end_offset_days: int = 2,
    golfers: list[dict] | None = None,
    market_ids: list[int] | None = None,
    market_names: list[str] | None = None,
) -> dict:
    start_d = (FIXED_NOW + timedelta(days=start_offset_days)).date().isoformat()
    end_d = (FIXED_NOW + timedelta(days=end_offset_days)).date().isoformat()
    default_golfers = golfers or [
        {
            "name": "Scottie Scheffler",
            "probability": 0.32,
            "win_prob": 32.0,
            "rank": 1,
            "sources": {"datagolf_model": 0.32},
            "movement_24h": 0.04,
            "movement_is_dated": True,
            "opening_probability": 0.20,
            "source_mark": {
                "state": "single",
                "sources": [{"key": "datagolf", "name": "DataGolf", "probability": 0.32, "observed_at": None}],
            },
        },
        {
            "name": "Brian Harman",
            "probability": 0.14,
            "win_prob": 14.0,
            "rank": 2,
            "sources": {"datagolf_model": 0.14},
            "movement_24h": -0.02,
            "movement_is_dated": True,
            "opening_probability": 0.10,
            "source_mark": {
                "state": "single",
                "sources": [{"key": "datagolf", "name": "DataGolf", "probability": 0.14, "observed_at": None}],
            },
        },
        {
            "name": "Unlisted Rookie",
            "probability": 0.01,
            "win_prob": 1.0,
            "rank": 3,
            "sources": {"datagolf_model": 0.01},
            "movement_24h": None,
            "movement_is_dated": False,
            "opening_probability": 0.02,
            "source_mark": {
                "state": "single",
                "sources": [{"key": "datagolf", "name": "DataGolf", "probability": 0.01, "observed_at": None}],
            },
        },
    ]
    return {
        "name": "Masters Tournament",
        "slug": "the-masters",
        "key": "masters",
        "is_major": True,
        "is_womens": False,
        "start_date": start_d,
        "end_date": end_d,
        "venue": "Augusta National Golf Club",
        "location": "Augusta, GA",
        "schedule_status": schedule_status,
        "champion": champion,
        "commence_time": f"{start_d}T12:00:00+00:00",
        "resolution_date": f"{end_d}T23:59:59+00:00",
        "market_ids": market_ids if market_ids is not None else [101],
        "market_names": market_names if market_names is not None else ["Masters Tournament - Winner"],
        "market_sources": ["datagolf"],
        "golfers": default_golfers,
        "_all_golfers": default_golfers,
        "h2h_matchups": [],
        **({"_live_metadata": live_metadata} if live_metadata is not None else {}),
    }


@pytest.mark.asyncio
async def test_datagolf_api_preserves_zero_probs_is_cut_and_top_level_info(monkeypatch):
    service = datagolf_api.DataGolfAPIService(api_key="test-key")
    payload = {
        "info": {"event_name": "Masters Tournament", "current_round": 2, "last_update": "2026-04-10T19:55:00Z"},
        "cut_line_score": "+1",
        "play_status": "in_progress",
        "data": [
            {
                "dg_id": 18417,
                "player_name": "Scheffler, Scottie",
                "current_pos": "1",
                "current_score": -6,
                "today": 0,
                "thru": "12",
                "current_round": 2,
                "win_prob": 0.0,
                "win": 0.35,
                "top_5_prob": 0.72,
                "top_10_prob": 0.85,
                "top_20_prob": None,
                "make_cut_prob": 0.99,
            },
            {
                "dg_id": 99999,
                "player_name": "Missed, Cut",
                "current_pos": "CUT",
                "current_score": 4,
                "today": 3,
                "thru": "F",
                "current_round": 2,
                "win_prob": 0.0,
                "make_cut_prob": 0.0,
            },
        ],
    }
    monkeypatch.setattr(service, "_get", AsyncMock(return_value=payload))
    players, info = await service.get_in_play_with_info("pga")
    await service.close()

    assert info["cut_line_score"] == "+1"
    assert info["play_status"] == "in_progress"
    # Real 0.0 win_prob must not be overwritten by fallback key `win` (0.35).
    assert players[0].win == 0.0
    assert players[0].today_score == 0
    assert players[0].top_5 == 0.72
    assert players[0].top_10 == 0.85
    assert players[0].top_20 is None
    assert players[0].make_cut == 0.99
    assert players[0].is_cut is None
    assert players[1].is_cut is True
    assert players[1].make_cut == 0.0


def test_headshot_resolver_uses_verified_golf_portraits_and_blocks_stock_or_nba_namesake():
    scottie = glb.resolve_golfer_headshot("Scottie Scheffler")
    assert scottie["headshot_presentation"] == "portrait"
    assert scottie["headshot_url"].startswith("https://")
    assert "pexels" not in scottie["headshot_url"].lower()
    assert scottie["headshot_monogram"] is None

    harman = glb.resolve_golfer_headshot("Brian Harman")
    assert harman["headshot_presentation"] == "portrait"
    assert "/headshots/golf/" in harman["headshot_url"]

    # NBA namesake must never pass the golf headshot filter.
    barnes = glb.resolve_golfer_headshot("Scottie Barnes")
    assert barnes["headshot_url"] is None
    assert barnes["headshot_presentation"] == "monogram"
    assert barnes["headshot_monogram"]["initials"] == "SB"

    unknown = glb.resolve_golfer_headshot("Unknown Qualifier")
    assert unknown["headshot_url"] is None
    assert unknown["headshot_presentation"] == "monogram"
    assert unknown["headshot_monogram"]["initials"] == "UQ"


@pytest.mark.asyncio
async def test_pre_tournament_state_keeps_scoring_cut_and_missing_probs_explicit_null(monkeypatch):
    _freeze_golf_clock(monkeypatch)
    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market_row(sync_db, mid=101, source="datagolf", ext_id="datagolf:pga:14:win", name="Masters Tournament - Winner")
        _seed_market_row(sync_db, mid=102, source="datagolf", ext_id="datagolf:pga:14:top_10", name="Masters Tournament - Top 10 Finish")
        sync_db.add(
            FuturesOutcome(id=1, market_id=102, external_id="dg_18417", name="Scottie Scheffler", current_probability=0.68)
        )
        sync_db.commit()

        tourn = _base_tournament(
            schedule_status="upcoming",
            start_offset_days=3,
            end_offset_days=6,
            market_ids=[101, 102],
            market_names=["Masters Tournament - Winner", "Masters Tournament - Top 10 Finish"],
        )
        payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={"tournaments": [tourn], "biggest_movers": [], "pga_schedule": []},
        )

        assert payload["tournament"]["live_state"] == "pre_tournament"
        assert payload["tournament"]["current_round"] is None
        assert payload["tournament"]["cut_line"] == {
            "cut_line_score": None,
            "cut_line_display": None,
            "cut_line_status": None,
            "players_making_cut": None,
            "players_missed_cut": None,
        }
        assert payload["movers_1h"] == []

        by_name = {g["name"]: g for g in payload["golfers"]}
        scottie = by_name["Scottie Scheffler"]
        assert scottie["position"] is None
        assert scottie["total_score"] is None
        assert scottie["today_score"] is None
        assert scottie["thru"] is None
        assert scottie["is_cut"] is None
        assert scottie["movement_1h"] is None
        assert scottie["top_10_prob"] == 68.0
        assert scottie["finish_probabilities"]["top_10"] == 0.68
        assert scottie["finish_source_marks"]["top_10"]["state"] == "single"
        assert scottie["finish_source_marks"]["top_10"]["sources"][0]["key"] == "datagolf"
        # Missing secondary markets must stay explicit None, never 0%.
        assert scottie["top_5_prob"] is None
        assert scottie["top_20_prob"] is None
        assert scottie["make_cut_prob"] is None
        assert scottie["finish_probabilities"]["top_5"] is None
        assert scottie["finish_source_marks"]["top_5"]["state"] == "none"
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_round_2_in_play_with_projected_cut_line_and_multi_finish_marks(monkeypatch):
    _freeze_golf_clock(monkeypatch)
    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market_row(sync_db, mid=101, source="datagolf", ext_id="datagolf:pga:14:win", name="Masters Tournament - Winner")
        _seed_market_row(sync_db, mid=102, source="datagolf", ext_id="datagolf:pga:14:top_5", name="Masters Tournament - Top 5 Finish")
        _seed_market_row(sync_db, mid=103, source="datagolf", ext_id="datagolf:pga:14:top_10", name="Masters Tournament - Top 10 Finish")
        _seed_market_row(sync_db, mid=104, source="datagolf", ext_id="datagolf:pga:14:make_cut", name="Masters Tournament - Make the Cut")
        sync_db.add_all(
            [
                FuturesOutcome(id=1, market_id=102, external_id="dg_1", name="Scottie Scheffler", current_probability=0.62),
                FuturesOutcome(id=2, market_id=103, external_id="dg_1", name="Scottie Scheffler", current_probability=0.81),
                FuturesOutcome(id=3, market_id=104, external_id="dg_1", name="Scottie Scheffler", current_probability=0.97),
                FuturesOutcome(id=4, market_id=104, external_id="dg_3", name="Unlisted Rookie", current_probability=0.0),
            ]
        )
        sync_db.commit()

        live_meta = {
            "current_round": 2,
            "cut_line_score": "+1",
            "cut_line_status": "projected",
            "leaderboard_updated_at": FIXED_NOW.isoformat(),
            "leaderboard": [
                {"dg_id": 1, "name": "Scottie Scheffler", "position": "1", "total_score": -7, "today_score": -4, "thru": "15", "current_round": 2, "top_20": 0.94},
                {"dg_id": 2, "name": "Brian Harman", "position": "T8", "total_score": 0, "today_score": 0, "thru": "12", "current_round": 2},
                {"dg_id": 3, "name": "Unlisted Rookie", "position": "T72", "total_score": 3, "today_score": 2, "thru": "F", "current_round": 2},
            ],
        }
        r2_golfers = [
            {
                "name": "Scottie Scheffler",
                "probability": 0.32,
                "win_prob": 32.0,
                "rank": 1,
                "sources": {"datagolf_model": 0.32},
                "movement_24h": 0.04,
                "movement_is_dated": True,
                "opening_probability": 0.20,
                "source_mark": {
                    "state": "single",
                    "sources": [{"key": "datagolf", "name": "DataGolf", "probability": 0.32, "observed_at": None}],
                },
            },
            {
                "name": "Brian Harman",
                "probability": 0.14,
                "win_prob": 14.0,
                "rank": 2,
                "sources": {"datagolf_model": 0.14},
                "movement_24h": -0.02,
                "movement_is_dated": True,
                "opening_probability": 0.10,
                "source_mark": {
                    "state": "single",
                    "sources": [{"key": "datagolf", "name": "DataGolf", "probability": 0.14, "observed_at": None}],
                },
            },
            {
                "name": "Unlisted Rookie",
                "probability": 0.0,
                "win_prob": 0.0,
                "rank": 3,
                "sources": {"datagolf_model": 0.0},
                "movement_24h": None,
                "movement_is_dated": False,
                "opening_probability": 0.02,
                "source_mark": {
                    "state": "single",
                    "sources": [{"key": "datagolf", "name": "DataGolf", "probability": 0.0, "observed_at": None}],
                },
            },
        ]
        tourn = _base_tournament(
            schedule_status="in-progress",
            live_metadata=live_meta,
            golfers=r2_golfers,
            market_ids=[101, 102, 103, 104],
            market_names=[
                "Masters Tournament - Winner",
                "Masters Tournament - Top 5 Finish",
                "Masters Tournament - Top 10 Finish",
                "Masters Tournament - Make the Cut",
            ],
        )
        payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={"tournaments": [tourn], "biggest_movers": [], "pga_schedule": []},
        )

        assert payload["tournament"]["live_state"] == "in_play"
        assert payload["tournament"]["current_round"] == 2
        assert payload["tournament"]["cut_line"] == {
            "cut_line_score": 1,
            "cut_line_display": "+1",
            "cut_line_status": "projected",
            "players_making_cut": None,
            "players_missed_cut": None,
        }
        by_name = {g["name"]: g for g in payload["golfers"]}
        scottie = by_name["Scottie Scheffler"]
        assert scottie["position"] == "1"
        assert scottie["total_score"] == -7
        assert scottie["total_score_display"] == "-7"
        assert scottie["today_score"] == -4
        assert scottie["today_score_display"] == "-4"
        assert scottie["thru"] == "15"
        assert scottie["is_cut"] is None  # projected cut never confirms cut status
        assert scottie["top_5_prob"] == 62.0
        assert scottie["top_10_prob"] == 81.0
        assert scottie["top_20_prob"] == 94.0  # backfilled from live leaderboard
        assert scottie["make_cut_prob"] == 97.0
        assert scottie["finish_source_marks"]["top_20"]["sources"][0]["key"] == "datagolf"
        assert scottie["headshot_presentation"] == "portrait"

        harman = by_name["Brian Harman"]
        assert harman["total_score"] == 0
        assert harman["total_score_display"] == "E"
        assert harman["today_score_display"] == "E"
        assert harman["is_cut"] is None
        assert harman["top_5_prob"] is None  # missing stays None, never 0%
        assert harman["headshot_presentation"] == "portrait"

        rookie = by_name["Unlisted Rookie"]
        assert rookie["is_cut"] is None  # projected cut never marks active T72 as cut
        assert rookie["position"] == "T72"
        assert rookie["make_cut_prob"] == 0.0  # real 0.0 preserved
        assert rookie["headshot_url"] is None
        assert rookie["headshot_presentation"] == "monogram"
        assert rookie["headshot_monogram"]["initials"] == "UR"
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_delayed_rain_state_preserves_scores_and_delay_reason(monkeypatch):
    _freeze_golf_clock(monkeypatch)
    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market_row(sync_db, mid=101, source="datagolf", ext_id="datagolf:pga:14:win", name="Masters Tournament - Winner")
        sync_db.commit()

        live_meta = {
            "current_round": 2,
            "cut_line_score": 1,
            "play_status": "rain_delay",
            "delay_reason": "Heavy rain and lightning",
            "leaderboard_updated_at": FIXED_NOW.isoformat(),
            "leaderboard": [
                {"dg_id": 1, "name": "Scottie Scheffler", "position": "1", "total_score": -5, "today_score": -2, "thru": "9", "current_round": 2},
            ],
        }
        tourn = _base_tournament(schedule_status="in-progress", live_metadata=live_meta)
        payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={"tournaments": [tourn], "biggest_movers": [], "pga_schedule": []},
        )
        assert payload["tournament"]["live_state"] == "delayed"
        assert payload["tournament"]["play_status"] == "rain_delay"
        assert payload["tournament"]["delay_reason"] == "Heavy rain and lightning"
        assert payload["golfers"][0]["thru"] == "9"
        assert payload["golfers"][0]["total_score"] == -5
        assert payload["tournament"]["cut_line"]["cut_line_display"] == "+1"
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_round_4_tight_finish_computes_1h_movers_from_blended_timeline(monkeypatch):
    _freeze_golf_clock(monkeypatch)
    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market_row(sync_db, mid=101, source="datagolf", ext_id="datagolf:pga:14:win", name="Masters Tournament - Winner")
        sync_db.add_all(
            [
                FuturesOutcome(id=1, market_id=101, external_id="dg_1", name="Scottie Scheffler", current_probability=0.52),
                FuturesOutcome(id=2, market_id=101, external_id="dg_2", name="Brian Harman", current_probability=0.36),
                FuturesOutcome(id=3, market_id=101, external_id="dg_3", name="Unlisted Rookie", current_probability=0.12),
            ]
        )
        t_ref = FIXED_NOW - timedelta(minutes=60)
        t_now = FIXED_NOW
        # At T-60m: Scheffler 0.30, Harman 0.55, Rookie 0.15
        # At now:   Scheffler 0.52 (+22.0 pts), Harman 0.36 (-19.0 pts), Rookie 0.12 (-3.0 pts)
        for oid, p_ref, p_now in ((1, 0.30, 0.52), (2, 0.55, 0.36), (3, 0.15, 0.12)):
            sync_db.add(
                FuturesOddsSnapshot(outcome_id=oid, bookmaker="datagolf_model", probability=p_ref, captured_at=t_ref)
            )
            sync_db.add(
                FuturesOddsSnapshot(outcome_id=oid, bookmaker="datagolf_model", probability=p_now, captured_at=t_now)
            )
        sync_db.commit()

        live_meta = {
            "current_round": 4,
            "cut_line_score": 1,
            "leaderboard_updated_at": FIXED_NOW.isoformat(),
            "leaderboard": [
                {"dg_id": 1, "name": "Scottie Scheffler", "position": "1", "total_score": -14, "today_score": -6, "thru": "16", "current_round": 4},
                {"dg_id": 2, "name": "Brian Harman", "position": "2", "total_score": -13, "today_score": -2, "thru": "16", "current_round": 4},
                {"dg_id": 3, "name": "Unlisted Rookie", "position": "3", "total_score": -11, "today_score": -1, "thru": "17", "current_round": 4},
            ],
        }
        tourn = _base_tournament(
            schedule_status="in-progress",
            live_metadata=live_meta,
            start_offset_days=-3,
            end_offset_days=0,
        )
        payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={"tournaments": [tourn], "biggest_movers": [], "pga_schedule": []},
        )

        assert payload["tournament"]["live_state"] == "in_play"
        assert payload["tournament"]["current_round"] == 4
        assert payload["tournament"]["cut_line"]["cut_line_status"] == "final"

        movers = payload["movers_1h"]
        assert len(movers) >= 2
        assert movers[0]["name"] == "Scottie Scheffler"
        assert movers[0]["movement_1h"] > 0.15
        assert movers[1]["name"] == "Brian Harman"
        assert movers[1]["movement_1h"] < -0.15

        by_name = {g["name"]: g for g in payload["golfers"]}
        assert by_name["Scottie Scheffler"]["movement_1h"] == movers[0]["movement_1h"]
        assert by_name["Scottie Scheffler"]["movement_1h_points"] == movers[0]["movement_1h_points"]
        assert by_name["Scottie Scheffler"]["is_cut"] is False
    finally:
        sync_db.close()
        engine.dispose()


def test_1h_movement_returns_empty_when_no_reference_point_in_window():
    golfers = [{"name": "Scottie Scheffler", "probability": 0.40}]
    points = [
        {"timestamp": (FIXED_NOW - timedelta(minutes=10)).isoformat(), "probabilities": {"Scottie Scheffler": 0.35}},
        {"timestamp": FIXED_NOW.isoformat(), "probabilities": {"Scottie Scheffler": 0.40}},
    ]
    deltas, movers = glb.compute_1h_movement_from_timeline(points, golfers)
    assert deltas == {}
    assert movers == []


@pytest.mark.asyncio
async def test_settled_tournament_refuses_live_overwrite_and_preserves_result_mark(monkeypatch):
    _freeze_golf_clock(monkeypatch)
    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market_row(sync_db, mid=101, source="datagolf", ext_id="datagolf:pga:14:win", name="Masters Tournament - Winner", status="resolved")
        sync_db.commit()

        settled_golfers = [
            {
                "name": "Scottie Scheffler",
                "probability": 1.0,
                "win_prob": 100.0,
                "rank": 1,
                "is_winner": True,
                "sources": {"datagolf_model": 1.0},
                "movement_24h": None,
                "movement_is_dated": False,
                "source_mark": {
                    "state": "settled",
                    "sources": [{"key": "espn", "name": "ESPN", "observed_at": None}],
                    "settled": {"result": "Won"},
                },
            },
            {
                "name": "Brian Harman",
                "probability": 0.0,
                "win_prob": 0.0,
                "rank": 2,
                "is_winner": False,
                "sources": {"datagolf_model": 0.0},
                "movement_24h": None,
                "movement_is_dated": False,
                "source_mark": {
                    "state": "settled",
                    "sources": [{"key": "espn", "name": "ESPN", "observed_at": None}],
                    "settled": {"result": "Lost"},
                },
            },
        ]
        stale_live_meta = {
            "current_round": 4,
            "play_status": "rain_delay",
            "delay_reason": "stale delay",
            "leaderboard_updated_at": FIXED_NOW.isoformat(),
            "leaderboard": [
                {"dg_id": 1, "name": "Scottie Scheffler", "position": "2", "total_score": -10, "today_score": 2, "thru": "9", "current_round": 4, "top_5": 0.4},
            ],
        }
        tourn = _base_tournament(
            schedule_status="completed",
            champion="Scottie Scheffler",
            live_metadata=stale_live_meta,
            golfers=settled_golfers,
            start_offset_days=-5,
            end_offset_days=-2,
        )
        payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={"tournaments": [tourn], "biggest_movers": [], "pga_schedule": []},
        )

        assert payload["tournament"]["live_state"] == "settled"
        assert payload["tournament"]["champion"] == "Scottie Scheffler"
        assert payload["tournament"]["play_status"] is None
        assert payload["tournament"]["delay_reason"] is None
        assert payload["movers_1h"] == []

        scottie = payload["golfers"][0]
        assert scottie["probability"] == 1.0
        assert scottie["is_winner"] is True
        assert scottie["source_mark"]["settled"]["result"] == "Won"
        assert scottie["thru"] is None
        assert scottie["today_score"] is None
        assert scottie["movement_1h"] is None
        # Stale live top_5 must not overwrite a settled row.
        assert scottie["top_5_prob"] is None
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_get_golf_leaderboard_exposes_cut_line_marks_headshots_and_explicit_nulls(monkeypatch):
    _freeze_golf_clock(monkeypatch)
    players = [
        datagolf_api.DataGolfPlayer(
            dg_id=18417,
            player_name="Scottie Scheffler",
            win=0.45,
            top_5=0.75,
            top_10=0.88,
            top_20=None,
            make_cut=0.98,
            position="1",
            total_score=-6,
            today_score=0,
            thru="14",
            current_round=2,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=99999,
            player_name="Unlisted Golfer",
            win=0.0,
            top_5=None,
            top_10=0.0,
            top_20=None,
            make_cut=0.0,
            position="T80",
            total_score=4,
            today_score=3,
            thru="F",
            current_round=2,
        ),
    ]

    class _FakeDGService:
        async def get_in_play_with_info(self, tour="pga"):
            return players, {
                "event_name": "Masters Tournament",
                "current_round": 2,
                "cut_line_score": "+1",
                "last_updated": FIXED_NOW.isoformat(),
            }

        async def close(self):
            return None

    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda: _FakeDGService())
    monkeypatch.setattr(golf_route, "_leaderboard_cache", {})
    monkeypatch.setattr(database, "async_session_maker", lambda: (_ for _ in ()).throw(RuntimeError("offline")))

    result = await golf_route.get_golf_leaderboard("pga")
    assert result["status"] == "live"
    assert result["live_state"] == "in_play"
    assert result["cut_line"] == {
        "cut_line_score": 1,
        "cut_line_display": "+1",
        "cut_line_status": "projected",
        "players_making_cut": None,
        "players_missed_cut": None,
    }
    by_name = {p["name"]: p for p in result["players"]}
    scottie = by_name["Scottie Scheffler"]
    assert scottie["is_cut"] is None  # projected cut never confirms cut status
    assert scottie["top_20_prob"] is None
    assert scottie["finish_probabilities"]["top_20"] is None
    assert scottie["finish_source_marks"]["top_20"]["state"] == "none"
    assert scottie["finish_source_marks"]["top_5"]["sources"][0]["key"] == "datagolf"
    assert scottie["headshot_presentation"] == "portrait"

    unlisted = by_name["Unlisted Golfer"]
    assert unlisted["is_cut"] is None  # projected cut never marks T80 as cut
    assert unlisted["position"] == "T80"
    assert unlisted["top_10_prob"] == 0.0  # real 0.0 preserved
    assert unlisted["top_5_prob"] is None  # missing stays None
    assert unlisted["headshot_url"] is None
    assert unlisted["headshot_presentation"] == "monogram"


@pytest.mark.asyncio
@pytest.mark.parametrize("resume_status", [None, "in-play"])
async def test_resolved_delay_clears_stale_status_and_reason_across_two_polls(
    monkeypatch, resume_status
):
    """Coordinator 8104553590: Round 2 delay -> Round 3 is_delayed=false clears delay & reason."""
    import contextlib
    import app.tasks.datagolf as datagolf_task
    import app.tasks.redis_state as redis_state

    class _FakeRedis:
        def __init__(self):
            self.store = {}

        def get(self, k):
            return self.store.get(k)

        def set(self, k, v, ex=None):
            self.store[k] = v

        def setex(self, k, ttl, v):
            self.store[k] = v

        def delete(self, *keys):
            for k in keys:
                self.store.pop(k, None)

        def sadd(self, k, *vals):
            self.store.setdefault(k, set()).update(vals)

        def expire(self, k, ttl):
            return True

    _freeze_golf_clock(monkeypatch)
    monkeypatch.setattr(datagolf_task, "datetime", _FrozenDatetime)
    monkeypatch.setattr(datagolf_task, "POLL_TOURS", ["pga"])
    fake_redis = _FakeRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)

    market = FuturesMarket(
        id=101,
        source="datagolf",
        external_id="datagolf:pga:14:win",
        name="Masters Tournament - Winner",
        status="open",
        mutually_exclusive=True,
        commence_time=FIXED_NOW - timedelta(days=1),
        resolution_date=FIXED_NOW + timedelta(days=2),
        market_metadata={"datagolf_event_id": "14", "tour": "pga"},
    )
    outcomes = [
        FuturesOutcome(id=1, market_id=101, external_id="dg_18417", name="Scottie Scheffler", current_probability=0.45),
        FuturesOutcome(id=2, market_id=101, external_id="dg_28237", name="Rory McIlroy", current_probability=0.35),
    ]

    class _PollSession:
        async def execute(self, stmt):
            sql = str(stmt)
            if "FROM futures_markets" in sql:
                return _PollResult([market])
            if "FROM futures_outcomes" in sql:
                params = stmt.compile().params
                if "NOT IN" in sql:
                    fresh = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set, frozenset)):
                            fresh.update(v)
                    return _PollResult(
                        [o for o in outcomes if o.external_id not in fresh and o.current_probability is not None]
                    )
                for v in params.values():
                    if isinstance(v, str) and v.startswith("dg_"):
                        return _PollResult([o for o in outcomes if o.external_id == v])
                return _PollResult(outcomes)
            return _PollResult([])

        def add(self, obj):
            return None

        async def flush(self):
            return None

        async def commit(self):
            return None

    class _PollResult:
        def __init__(self, rows):
            self._rows = list(rows)

        def scalars(self):
            return self

        def all(self):
            return list(self._rows)

        def scalar_one_or_none(self):
            return self._rows[0] if self._rows else None

        @property
        def rowcount(self):
            return 0

    @contextlib.asynccontextmanager
    async def _fake_session_ctx():
        yield _PollSession()

    monkeypatch.setattr(datagolf_task, "get_task_session", _fake_session_ctx)

    poll_state = {"players": [], "info": {}}

    class _FakeDGService:
        async def get_in_play_with_info(self, tour="pga"):
            return poll_state["players"], dict(poll_state["info"])

        async def close(self):
            return None

    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda: _FakeDGService())

    # Poll 1 (Round 2): delayed with reason.
    poll_state["players"] = [
        datagolf_api.DataGolfPlayer(
            dg_id=18417, player_name="Scottie Scheffler", win=0.45,
            position="1", total_score=-6, today_score=-2, thru="8", current_round=2,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=28237, player_name="Rory McIlroy", win=0.35,
            position="2", total_score=-5, today_score=-1, thru="7", current_round=2,
        ),
    ]
    poll_state["info"] = {
        "event_name": "Masters Tournament",
        "event_id": "14",
        "current_round": 2,
        "is_delayed": True,
        "delay_reason": "Lightning in the area",
    }
    await datagolf_task._poll_datagolf_live()

    delayed_meta = glb.extract_live_metadata_from_markets([market])
    assert delayed_meta["is_delayed"] is True
    assert delayed_meta["delay_reason"] == "Lightning in the area"

    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market_row(sync_db, mid=101, source="datagolf", ext_id="datagolf:pga:14:win", name="Masters Tournament - Winner")
        sync_db.commit()

        delayed_payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={
                "tournaments": [_base_tournament(schedule_status="in-progress", live_metadata=delayed_meta)],
                "biggest_movers": [],
                "pga_schedule": [],
            },
        )
        assert delayed_payload["tournament"]["live_state"] == "delayed"
        assert delayed_payload["tournament"]["delay_reason"] == "Lightning in the area"

        # Poll 2 (Round 3): explicitly resumed (is_delayed=False), with status omitted or "in-play".
        poll_state["players"] = [
            datagolf_api.DataGolfPlayer(
                dg_id=18417, player_name="Scottie Scheffler", win=0.52,
                position="1", total_score=-9, today_score=-3, thru="10", current_round=3,
            ),
            datagolf_api.DataGolfPlayer(
                dg_id=28237, player_name="Rory McIlroy", win=0.30,
                position="2", total_score=-7, today_score=-2, thru="9", current_round=3,
            ),
        ]
        resume_info = {
            "event_name": "Masters Tournament",
            "event_id": "14",
            "current_round": 3,
            "is_delayed": False,
        }
        if resume_status is not None:
            resume_info["play_status"] = resume_status
        poll_state["info"] = resume_info
        await datagolf_task._poll_datagolf_live()

        resumed_meta = glb.extract_live_metadata_from_markets([market])
        assert resumed_meta["is_delayed"] is False
        assert "delay_reason" not in resumed_meta
        if resume_status is None:
            assert "play_status" not in resumed_meta
        else:
            assert resumed_meta["play_status"] == resume_status

        resumed_payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={
                "tournaments": [_base_tournament(schedule_status="in-progress", live_metadata=resumed_meta)],
                "biggest_movers": [],
                "pga_schedule": [],
            },
        )
        assert resumed_payload["tournament"]["live_state"] == "in_play"
        assert resumed_payload["tournament"]["current_round"] == 3
        assert resumed_payload["tournament"]["delay_reason"] is None
        assert resumed_payload["tournament"]["play_status"] == resume_status

        # Terminal settlement still wins even if stale delay metadata were attached.
        settled_payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={
                "tournaments": [
                    _base_tournament(
                        schedule_status="completed",
                        champion="Scottie Scheffler",
                        live_metadata=delayed_meta,
                    )
                ],
                "biggest_movers": [],
                "pga_schedule": [],
            },
        )
        assert settled_payload["tournament"]["live_state"] == "settled"
        assert settled_payload["tournament"]["delay_reason"] is None
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_top_level_cut_line_status_final_survives_parser_and_leaderboard_builder(monkeypatch):
    """Checker 8104604520 #1: top-level cut_line_status='final' must not degrade to 'projected'."""
    _freeze_golf_clock(monkeypatch)
    service = datagolf_api.DataGolfAPIService(api_key="test-key")
    raw_payload = {
        "info": {
            "event_name": "Aster Invitational",
            "current_round": 2,
            "last_update": FIXED_NOW.isoformat(),
        },
        "cut_line_score": 0,
        "cut_line_status": "final",
        "data": [
            {
                "dg_id": 1001,
                "player_name": "Player One",
                "current_pos": "1",
                "current_score": -4,
                "today": -2,
                "thru": "F",
                "current_round": 2,
                "win_prob": 0.6,
            },
            {
                "dg_id": 1002,
                "player_name": "Player Two",
                "current_pos": "2",
                "current_score": -2,
                "today": -1,
                "thru": "F",
                "current_round": 2,
                "win_prob": 0.4,
            },
        ],
    }
    monkeypatch.setattr(service, "_get", AsyncMock(return_value=raw_payload))
    players, info = await service.get_in_play_with_info("pga")
    await service.close()

    assert info["cut_line_score"] == 0
    assert info["cut_line_status"] == "final"

    class _FakeDGService:
        async def get_in_play_with_info(self, tour="pga"):
            return players, info

        async def close(self):
            return None

    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda: _FakeDGService())
    monkeypatch.setattr(golf_route, "_leaderboard_cache", {})
    monkeypatch.setattr(database, "async_session_maker", lambda: (_ for _ in ()).throw(RuntimeError("offline")))

    result = await golf_route.get_golf_leaderboard("pga")
    assert result["status"] == "live"
    assert result["live_state"] == "in_play"
    assert result["cut_line"]["cut_line_score"] == 0
    assert result["cut_line"]["cut_line_display"] == "E"
    assert result["cut_line"]["cut_line_status"] == "final"


@pytest.mark.asyncio
async def test_rain_delay_with_missing_win_prob_stays_delayed_not_settled(monkeypatch):
    """Checker 8104604520 #2: omitted win prob must not coerce to 0.0 and trigger settlement."""
    _freeze_golf_clock(monkeypatch)
    players = [
        datagolf_api.DataGolfPlayer(
            dg_id=1001,
            player_name="Player One",
            win=None,
            position="1",
            total_score=-3,
            today_score=-1,
            thru="8",
            current_round=2,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=1002,
            player_name="Player Two",
            win=0.0,
            position="T50",
            total_score=4,
            today_score=2,
            thru="7",
            current_round=2,
        ),
    ]

    class _FakeDGService:
        async def get_in_play_with_info(self, tour="pga"):
            return players, {
                "event_name": "Aster Invitational",
                "current_round": 2,
                "play_status": "rain_delay",
                "delay_reason": "Standing water on greens",
                "last_updated": FIXED_NOW.isoformat(),
            }

        async def close(self):
            return None

    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda: _FakeDGService())
    monkeypatch.setattr(golf_route, "_leaderboard_cache", {})
    monkeypatch.setattr(database, "async_session_maker", lambda: (_ for _ in ()).throw(RuntimeError("offline")))

    result = await golf_route.get_golf_leaderboard("pga")
    assert result["status"] == "live"
    assert result["live_state"] == "delayed"
    assert result["play_status"] == "rain_delay"
    assert result["delay_reason"] == "Standing water on greens"
    by_name = {p["name"]: p for p in result["players"]}
    assert by_name["Player One"]["win_prob"] is None
    assert by_name["Player Two"]["win_prob"] == 0.0


@pytest.mark.asyncio
async def test_genuine_one_and_zero_finish_stays_settled(monkeypatch):
    """Checker 8104604520 #2 control: explicit 1.0 / 0.0 finish still classifies as settled."""
    _freeze_golf_clock(monkeypatch)
    players = [
        datagolf_api.DataGolfPlayer(
            dg_id=1001,
            player_name="Champion Player",
            win=1.0,
            position="1",
            total_score=-14,
            today_score=-4,
            thru="F",
            current_round=4,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=1002,
            player_name="Runner Up",
            win=0.0,
            position="2",
            total_score=-12,
            today_score=-2,
            thru="F",
            current_round=4,
        ),
    ]

    class _FakeDGService:
        async def get_in_play_with_info(self, tour="pga"):
            return players, {
                "event_name": "Aster Invitational",
                "current_round": 4,
                "play_status": "rain_delay",
                "delay_reason": "Stale delay",
                "last_updated": FIXED_NOW.isoformat(),
            }

        async def close(self):
            return None

    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda: _FakeDGService())
    monkeypatch.setattr(golf_route, "_leaderboard_cache", {})
    monkeypatch.setattr(database, "async_session_maker", lambda: (_ for _ in ()).throw(RuntimeError("offline")))

    result = await golf_route.get_golf_leaderboard("pga")
    assert result["status"] == "completed"
    assert result["live_state"] == "settled"
    assert result["delay_reason"] is None


@pytest.mark.asyncio
async def test_live_poll_keeps_delayed_market_open_on_missing_or_near_finish_probs(monkeypatch):
    """Checker 8109769010 #1 & #2: poll must not close on [None, 0.0] or [0.9996, 0.0004]."""
    import contextlib
    import app.tasks.datagolf as datagolf_task
    import app.tasks.redis_state as redis_state

    class _FakeRedis:
        def __init__(self):
            self.store = {}

        def get(self, k):
            return self.store.get(k)

        def set(self, k, v, ex=None):
            self.store[k] = v

        def setex(self, k, ttl, v):
            self.store[k] = v

        def delete(self, *keys):
            for k in keys:
                self.store.pop(k, None)

        def sadd(self, k, *vals):
            self.store.setdefault(k, set()).update(vals)

        def expire(self, k, ttl):
            return True

    class _PollResult:
        def __init__(self, rows):
            self._rows = list(rows)

        def scalars(self):
            return self

        def all(self):
            return list(self._rows)

        def scalar_one_or_none(self):
            return self._rows[0] if self._rows else None

        @property
        def rowcount(self):
            return 0

    poll_day_midnight = FIXED_NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    market = FuturesMarket(
        id=201,
        source="datagolf",
        external_id="datagolf:pga:14:win",
        name="Masters Tournament - Winner",
        status="open",
        mutually_exclusive=True,
        commence_time=poll_day_midnight - timedelta(days=3),
        resolution_date=poll_day_midnight,
        settled_at=None,
        market_metadata={"datagolf_event_id": "14", "tour": "pga"},
    )
    outcomes = [
        FuturesOutcome(id=11, market_id=201, external_id="dg_18417", name="Scottie Scheffler", current_probability=0.65),
        FuturesOutcome(id=12, market_id=201, external_id="dg_28237", name="Rory McIlroy", current_probability=0.35),
    ]

    class _PollSession:
        async def execute(self, stmt):
            sql = str(stmt)
            if "FROM futures_markets" in sql:
                return _PollResult([market])
            if "FROM futures_outcomes" in sql:
                params = stmt.compile().params
                if "NOT IN" in sql:
                    fresh = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set, frozenset)):
                            fresh.update(v)
                    return _PollResult(
                        [o for o in outcomes if o.external_id not in fresh and o.current_probability is not None]
                    )
                for v in params.values():
                    if isinstance(v, str) and v.startswith("dg_"):
                        return _PollResult([o for o in outcomes if o.external_id == v])
                return _PollResult(outcomes)
            return _PollResult([])

        def add(self, obj):
            return None

        async def flush(self):
            return None

        async def commit(self):
            return None

    @contextlib.asynccontextmanager
    async def _fake_session_ctx():
        yield _PollSession()

    _freeze_golf_clock(monkeypatch)
    monkeypatch.setattr(datagolf_task, "datetime", _FrozenDatetime)
    monkeypatch.setattr(datagolf_task, "POLL_TOURS", ["pga"])
    fake_redis = _FakeRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(datagolf_task, "get_task_session", _fake_session_ctx)

    poll_state = {"players": [], "info": {}}

    class _FakeDGService:
        async def get_in_play_with_info(self, tour="pga"):
            return poll_state["players"], dict(poll_state["info"])

        async def close(self):
            return None

    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda: _FakeDGService())

    # Poll 1: R4 rain delay, holes 17 & 16, one missing win value and one explicit 0.0.
    poll_state["players"] = [
        datagolf_api.DataGolfPlayer(
            dg_id=18417, player_name="Scottie Scheffler", win=None,
            position="1", total_score=-12, today_score=-3, thru="17", current_round=4,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=28237, player_name="Rory McIlroy", win=0.0,
            position="2", total_score=-9, today_score=0, thru="16", current_round=4,
        ),
    ]
    poll_state["info"] = {
        "event_name": "Masters Tournament",
        "event_id": "14",
        "current_round": 4,
        "play_status": "rain_delay",
        "delay_reason": "Heavy rain on 17",
    }
    await datagolf_task._poll_datagolf_live()
    assert market.status == "open"
    assert market.settled_at is None

    # Poll 2: resumed 0.8 / 0.2 board still advances outcomes on the open market.
    poll_state["players"] = [
        datagolf_api.DataGolfPlayer(
            dg_id=18417, player_name="Scottie Scheffler", win=0.8,
            position="1", total_score=-12, today_score=-3, thru="17", current_round=4,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=28237, player_name="Rory McIlroy", win=0.2,
            position="2", total_score=-10, today_score=-1, thru="17", current_round=4,
        ),
    ]
    poll_state["info"] = {
        "event_name": "Masters Tournament",
        "event_id": "14",
        "current_round": 4,
        "play_status": "in-play",
    }
    await datagolf_task._poll_datagolf_live()
    assert market.status == "open"
    assert market.settled_at is None
    assert outcomes[0].current_probability == pytest.approx(0.8)
    assert outcomes[1].current_probability == pytest.approx(0.2)

    # Poll 3: near-finish 0.9996 / 0.0004 must NOT resolve before rounding.
    poll_state["players"] = [
        datagolf_api.DataGolfPlayer(
            dg_id=18417, player_name="Scottie Scheffler", win=0.9996,
            position="1", total_score=-13, today_score=-4, thru="17", current_round=4,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=28237, player_name="Rory McIlroy", win=0.0004,
            position="2", total_score=-10, today_score=-1, thru="17", current_round=4,
        ),
    ]
    poll_state["info"] = {
        "event_name": "Masters Tournament",
        "event_id": "14",
        "current_round": 4,
        "play_status": "rain_delay",
        "delay_reason": "Darkness",
    }
    await datagolf_task._poll_datagolf_live()
    assert market.status == "open"
    assert market.settled_at is None

    # Poll 4: genuine 1.0 / 0.0 finish still resolves.
    poll_state["players"] = [
        datagolf_api.DataGolfPlayer(
            dg_id=18417, player_name="Scottie Scheffler", win=1.0,
            position="1", total_score=-13, today_score=-4, thru="F", current_round=4,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=28237, player_name="Rory McIlroy", win=0.0,
            position="2", total_score=-10, today_score=-1, thru="F", current_round=4,
        ),
    ]
    poll_state["info"] = {
        "event_name": "Masters Tournament",
        "event_id": "14",
        "current_round": 4,
    }
    await datagolf_task._poll_datagolf_live()
    assert market.status == "resolved"
    assert market.settled_at == FIXED_NOW


@pytest.mark.asyncio
async def test_leaderboard_near_finish_09996_00004_stays_delayed_not_settled(monkeypatch):
    """Checker 8109769010 #2: raw 0.9996 / 0.0004 must not round to 100 / 0 before finish check."""
    _freeze_golf_clock(monkeypatch)
    players = [
        datagolf_api.DataGolfPlayer(
            dg_id=1001,
            player_name="Leader Player",
            win=0.9996,
            position="1",
            total_score=-13,
            today_score=-4,
            thru="17",
            current_round=4,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=1002,
            player_name="Chaser Player",
            win=0.0004,
            position="2",
            total_score=-10,
            today_score=-1,
            thru="16",
            current_round=4,
        ),
    ]

    class _FakeDGService:
        async def get_in_play_with_info(self, tour="pga"):
            return players, {
                "event_name": "Aster Invitational",
                "current_round": 4,
                "play_status": "rain_delay",
                "delay_reason": "Standing water on 18",
                "last_updated": FIXED_NOW.isoformat(),
            }

        async def close(self):
            return None

    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda: _FakeDGService())
    monkeypatch.setattr(golf_route, "_leaderboard_cache", {})
    monkeypatch.setattr(database, "async_session_maker", lambda: (_ for _ in ()).throw(RuntimeError("offline")))

    result = await golf_route.get_golf_leaderboard("pga")
    assert result["status"] == "live"
    assert result["live_state"] == "delayed"
    assert result["play_status"] == "rain_delay"
    assert result["delay_reason"] == "Standing water on 18"


@pytest.mark.asyncio
@pytest.mark.parametrize("status_key,status_value", [("play_status", "in-play"), ("status", "in-play")])
async def test_status_only_resume_clears_delay_flag_and_reason_without_is_delayed_false(
    monkeypatch, status_key, status_value
):
    """Checker 8109769010 #3: play_status='in-play' or status='in-play' alone clears stale delay."""
    import contextlib
    import app.tasks.datagolf as datagolf_task
    import app.tasks.redis_state as redis_state

    class _FakeRedis:
        def __init__(self):
            self.store = {}

        def get(self, k):
            return self.store.get(k)

        def set(self, k, v, ex=None):
            self.store[k] = v

        def setex(self, k, ttl, v):
            self.store[k] = v

        def delete(self, *keys):
            for k in keys:
                self.store.pop(k, None)

        def sadd(self, k, *vals):
            self.store.setdefault(k, set()).update(vals)

        def expire(self, k, ttl):
            return True

    class _PollResult:
        def __init__(self, rows):
            self._rows = list(rows)

        def scalars(self):
            return self

        def all(self):
            return list(self._rows)

        def scalar_one_or_none(self):
            return self._rows[0] if self._rows else None

        @property
        def rowcount(self):
            return 0

    market = FuturesMarket(
        id=301,
        source="datagolf",
        external_id="datagolf:pga:14:win",
        name="Masters Tournament - Winner",
        status="open",
        mutually_exclusive=True,
        commence_time=FIXED_NOW - timedelta(days=1),
        resolution_date=FIXED_NOW + timedelta(days=2),
        market_metadata={"datagolf_event_id": "14", "tour": "pga"},
    )
    outcomes = [
        FuturesOutcome(id=21, market_id=301, external_id="dg_18417", name="Scottie Scheffler", current_probability=0.45),
        FuturesOutcome(id=22, market_id=301, external_id="dg_28237", name="Rory McIlroy", current_probability=0.35),
    ]

    class _PollSession:
        async def execute(self, stmt):
            sql = str(stmt)
            if "FROM futures_markets" in sql:
                return _PollResult([market])
            if "FROM futures_outcomes" in sql:
                params = stmt.compile().params
                if "NOT IN" in sql:
                    fresh = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set, frozenset)):
                            fresh.update(v)
                    return _PollResult(
                        [o for o in outcomes if o.external_id not in fresh and o.current_probability is not None]
                    )
                for v in params.values():
                    if isinstance(v, str) and v.startswith("dg_"):
                        return _PollResult([o for o in outcomes if o.external_id == v])
                return _PollResult(outcomes)
            return _PollResult([])

        def add(self, obj):
            return None

        async def flush(self):
            return None

        async def commit(self):
            return None

    @contextlib.asynccontextmanager
    async def _fake_session_ctx():
        yield _PollSession()

    _freeze_golf_clock(monkeypatch)
    monkeypatch.setattr(datagolf_task, "datetime", _FrozenDatetime)
    monkeypatch.setattr(datagolf_task, "POLL_TOURS", ["pga"])
    fake_redis = _FakeRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(datagolf_task, "get_task_session", _fake_session_ctx)

    poll_state = {"players": [], "info": {}}

    class _FakeDGService:
        async def get_in_play_with_info(self, tour="pga"):
            return poll_state["players"], dict(poll_state["info"])

        async def close(self):
            return None

    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda: _FakeDGService())

    # Round 2: delayed with reason.
    poll_state["players"] = [
        datagolf_api.DataGolfPlayer(
            dg_id=18417, player_name="Scottie Scheffler", win=0.45,
            position="1", total_score=-6, today_score=-2, thru="8", current_round=2,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=28237, player_name="Rory McIlroy", win=0.35,
            position="2", total_score=-5, today_score=-1, thru="7", current_round=2,
        ),
    ]
    poll_state["info"] = {
        "event_name": "Masters Tournament",
        "event_id": "14",
        "current_round": 2,
        "is_delayed": True,
        "delay_reason": "Lightning in the area",
    }
    await datagolf_task._poll_datagolf_live()
    delayed_meta = glb.extract_live_metadata_from_markets([market])
    assert delayed_meta["is_delayed"] is True
    assert delayed_meta["delay_reason"] == "Lightning in the area"

    # Round 3: status-only resume (no is_delayed key).
    poll_state["players"] = [
        datagolf_api.DataGolfPlayer(
            dg_id=18417, player_name="Scottie Scheffler", win=0.52,
            position="1", total_score=-9, today_score=-3, thru="10", current_round=3,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=28237, player_name="Rory McIlroy", win=0.30,
            position="2", total_score=-7, today_score=-2, thru="9", current_round=3,
        ),
    ]
    poll_state["info"] = {
        "event_name": "Masters Tournament",
        "event_id": "14",
        "current_round": 3,
        status_key: status_value,
    }
    await datagolf_task._poll_datagolf_live()
    resumed_meta = glb.extract_live_metadata_from_markets([market])
    assert resumed_meta["is_delayed"] is False
    assert "delay_reason" not in resumed_meta
    assert resumed_meta["play_status"] == status_value

    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market_row(sync_db, mid=101, source="datagolf", ext_id="datagolf:pga:14:win", name="Masters Tournament - Winner")
        sync_db.commit()

        resumed_payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={
                "tournaments": [_base_tournament(schedule_status="in-progress", live_metadata=resumed_meta)],
                "biggest_movers": [],
                "pga_schedule": [],
            },
        )
        assert resumed_payload["tournament"]["live_state"] == "in_play"
        assert resumed_payload["tournament"]["current_round"] == 3
        assert resumed_payload["tournament"]["delay_reason"] is None

        settled_payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={
                "tournaments": [
                    _base_tournament(
                        schedule_status="completed",
                        champion="Scottie Scheffler",
                        live_metadata=delayed_meta,
                    )
                ],
                "biggest_movers": [],
                "pga_schedule": [],
            },
        )
        assert settled_payload["tournament"]["live_state"] == "settled"
        assert settled_payload["tournament"]["delay_reason"] is None
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_omitted_live_reading_clears_stale_price_across_card_detail_and_leaderboard(
    monkeypatch,
):
    """Checker 8110919212 & Coordinator 8110966714: omitted live reading never mixes stale odds."""
    import contextlib
    import app.tasks.datagolf as datagolf_task
    import app.tasks.redis_state as redis_state

    class _FakeRedis:
        def __init__(self):
            self.store = {}

        def get(self, k):
            return self.store.get(k)

        def set(self, k, v, ex=None):
            self.store[k] = v

        def setex(self, k, ttl, v):
            self.store[k] = v

        def delete(self, *keys):
            for k in keys:
                self.store.pop(k, None)

        def sadd(self, k, *vals):
            self.store.setdefault(k, set()).update(vals)

        def expire(self, k, ttl):
            return True

    class _PollResult:
        def __init__(self, rows):
            self._rows = list(rows)

        def scalars(self):
            return self

        def all(self):
            return list(self._rows)

        def scalar_one_or_none(self):
            return self._rows[0] if self._rows else None

        @property
        def rowcount(self):
            return 0

    market = FuturesMarket(
        id=401,
        source="datagolf",
        external_id="datagolf:pga:14:win",
        name="Masters Tournament - Winner",
        status="open",
        mutually_exclusive=True,
        commence_time=FIXED_NOW - timedelta(days=1),
        resolution_date=FIXED_NOW + timedelta(days=2),
        market_metadata={"datagolf_event_id": "14", "tour": "pga"},
    )
    outcomes = [
        FuturesOutcome(
            id=31, market_id=401, external_id="dg_18417",
            name="Scottie Scheffler", current_probability=0.65,
        ),
        FuturesOutcome(
            id=32, market_id=401, external_id="dg_28237",
            name="Rory McIlroy", current_probability=0.35,
        ),
    ]
    market.outcomes = outcomes

    class _PollSession:
        async def execute(self, stmt):
            sql = str(stmt)
            if "FROM futures_markets" in sql:
                return _PollResult([market])
            if "FROM futures_outcomes" in sql:
                params = stmt.compile().params
                if "NOT IN" in sql:
                    fresh = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set, frozenset)):
                            fresh.update(v)
                    return _PollResult(
                        [o for o in outcomes if o.external_id not in fresh and o.current_probability is not None]
                    )
                for v in params.values():
                    if isinstance(v, str) and v.startswith("dg_"):
                        return _PollResult([o for o in outcomes if o.external_id == v])
                return _PollResult(outcomes)
            return _PollResult([])

        def add(self, obj):
            return None

        async def flush(self):
            return None

        async def commit(self):
            return None

    @contextlib.asynccontextmanager
    async def _fake_session_ctx():
        yield _PollSession()

    _freeze_golf_clock(monkeypatch)
    monkeypatch.setattr(datagolf_task, "datetime", _FrozenDatetime)
    monkeypatch.setattr(datagolf_task, "POLL_TOURS", ["pga"])
    fake_redis = _FakeRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(datagolf_task, "get_task_session", _fake_session_ctx)

    poll_state = {"players": [], "info": {}}

    class _FakeDGService:
        async def get_in_play_with_info(self, tour="pga"):
            return poll_state["players"], dict(poll_state["info"])

        async def close(self):
            return None

    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda: _FakeDGService())
    monkeypatch.setattr(golf_route, "_leaderboard_cache", {})
    monkeypatch.setattr(database, "async_session_maker", lambda: (_ for _ in ()).throw(RuntimeError("offline")))

    # Poll 1: complete readings 65% / 35%.
    poll_state["players"] = [
        datagolf_api.DataGolfPlayer(
            dg_id=18417, player_name="Scottie Scheffler", win=0.65,
            position="1", total_score=-6, today_score=-2, thru="10", current_round=2,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=28237, player_name="Rory McIlroy", win=0.35,
            position="2", total_score=-4, today_score=-1, thru="9", current_round=2,
        ),
    ]
    poll_state["info"] = {
        "event_name": "Masters Tournament",
        "event_id": "14",
        "current_round": 2,
        "play_status": "in-play",
    }
    await datagolf_task._poll_datagolf_live()
    assert outcomes[0].current_probability == pytest.approx(0.65)
    assert outcomes[1].current_probability == pytest.approx(0.35)

    # Poll 2: delay with first player omitted (None) and second at 85%.
    poll_state["players"] = [
        datagolf_api.DataGolfPlayer(
            dg_id=18417, player_name="Scottie Scheffler", win=None,
            position="1", total_score=-6, today_score=-2, thru="10", current_round=2,
        ),
        datagolf_api.DataGolfPlayer(
            dg_id=28237, player_name="Rory McIlroy", win=0.85,
            position="2", total_score=-4, today_score=-1, thru="9", current_round=2,
        ),
    ]
    poll_state["info"] = {
        "event_name": "Masters Tournament",
        "event_id": "14",
        "current_round": 2,
        "play_status": "rain_delay",
        "delay_reason": "Thunderstorms",
    }
    await datagolf_task._poll_datagolf_live()
    assert market.status == "open"
    assert outcomes[0].current_probability is None
    assert outcomes[0].probability_change_24h is None
    assert outcomes[1].current_probability == pytest.approx(0.85)

    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market_row(sync_db, mid=401, source="datagolf", ext_id="datagolf:pga:14:win", name="Masters Tournament - Winner")
        sync_db.commit()

        # Replay through card builder, detail endpoint, and leaderboard endpoint.
        card_entry = golf_route._build_one_tournament("masters", [market], {})
        assert card_entry is not None
        card_probs = {g["name"]: g["probability"] for g in card_entry["golfers"]}
        assert "Scottie Scheffler" not in card_probs
        assert card_probs["Rory McIlroy"] == pytest.approx(0.85)

        detail_payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={"tournaments": [card_entry], "biggest_movers": [], "pga_schedule": []},
        )
        assert detail_payload["tournament"]["live_state"] == "delayed"
        assert detail_payload["tournament"]["delay_reason"] == "Thunderstorms"
        detail_by_name = {g["name"]: g for g in detail_payload["golfers"]}
        assert "Scottie Scheffler" in detail_by_name
        assert detail_by_name["Scottie Scheffler"]["probability"] is None
        assert detail_by_name["Scottie Scheffler"]["win_prob"] is None
        assert detail_by_name["Scottie Scheffler"]["finish_probabilities"]["win"] is None
        assert detail_by_name["Scottie Scheffler"]["finish_source_marks"]["win"]["state"] == "none"
        assert detail_by_name["Scottie Scheffler"]["position"] == "1"
        assert detail_by_name["Rory McIlroy"]["probability"] == pytest.approx(0.85)
        assert detail_by_name["Rory McIlroy"]["win_prob"] == pytest.approx(85.0)

        golf_route._leaderboard_cache.clear()
        lb_payload = await golf_route.get_golf_leaderboard("pga")
        assert lb_payload["status"] == "live"
        assert lb_payload["live_state"] == "delayed"
        lb_probs = {p["name"]: p["win_prob"] for p in lb_payload["players"]}
        assert lb_probs["Scottie Scheffler"] is None
        assert lb_probs["Rory McIlroy"] == pytest.approx(85.0)

        # Poll 3: return to complete readings (40% / 60%), resumed in-play.
        poll_state["players"] = [
            datagolf_api.DataGolfPlayer(
                dg_id=18417, player_name="Scottie Scheffler", win=0.40,
                position="2", total_score=-6, today_score=-2, thru="12", current_round=2,
            ),
            datagolf_api.DataGolfPlayer(
                dg_id=28237, player_name="Rory McIlroy", win=0.60,
                position="1", total_score=-7, today_score=-4, thru="12", current_round=2,
            ),
        ]
        poll_state["info"] = {
            "event_name": "Masters Tournament",
            "event_id": "14",
            "current_round": 2,
            "play_status": "in-play",
        }
        await datagolf_task._poll_datagolf_live()
        assert outcomes[0].current_probability == pytest.approx(0.40)
        assert outcomes[1].current_probability == pytest.approx(0.60)

        card_after = golf_route._build_one_tournament("masters", [market], {})
        assert card_after is not None
        card_after_probs = {g["name"]: g["probability"] for g in card_after["golfers"]}
        assert card_after_probs["Scottie Scheffler"] == pytest.approx(0.40)
        assert card_after_probs["Rory McIlroy"] == pytest.approx(0.60)

        detail_after = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={"tournaments": [card_after], "biggest_movers": [], "pga_schedule": []},
        )
        assert detail_after["tournament"]["live_state"] == "in_play"
        assert detail_after["tournament"]["delay_reason"] is None
        detail_after_probs = {g["name"]: g["probability"] for g in detail_after["golfers"]}
        assert detail_after_probs["Scottie Scheffler"] == pytest.approx(0.40)
        assert detail_after_probs["Rory McIlroy"] == pytest.approx(0.60)

        golf_route._leaderboard_cache.clear()
        lb_after = await golf_route.get_golf_leaderboard("pga")
        assert lb_after["status"] == "live"
        assert lb_after["live_state"] == "in_play"
        assert lb_after["delay_reason"] is None
        lb_after_probs = {p["name"]: p["win_prob"] for p in lb_after["players"]}
        assert lb_after_probs["Scottie Scheffler"] == pytest.approx(40.0)
        assert lb_after_probs["Rory McIlroy"] == pytest.approx(60.0)
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_detail_preserves_omitted_player_row_and_distinguishes_zero_from_none(monkeypatch):
    """Coordinator 8124635623: omitted reading stays listed as None while explicit 0.0 stays 0.0."""
    _freeze_golf_clock(monkeypatch)
    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market_row(
            sync_db,
            mid=501,
            source="datagolf",
            ext_id="datagolf:pga:14:win",
            name="Masters Tournament - Winner",
        )
        sync_db.commit()

        market = FuturesMarket(
            id=501,
            source="datagolf",
            external_id="datagolf:pga:14:win",
            name="Masters Tournament - Winner",
            status="open",
            mutually_exclusive=True,
            commence_time=FIXED_NOW - timedelta(days=1),
            resolution_date=FIXED_NOW + timedelta(days=2),
            market_metadata={
                "datagolf_event_id": "14",
                "tour": "pga",
                "current_round": 2,
                "play_status": "rain_delay",
                "delay_reason": "Lightning",
                "leaderboard_updated_at": FIXED_NOW.isoformat(),
                "leaderboard": [
                    {
                        "dg_id": 18417,
                        "name": "Scottie Scheffler",
                        "position": "1",
                        "total_score": -6,
                        "today_score": -2,
                        "thru": "10",
                        "current_round": 2,
                        "win": None,
                    },
                    {
                        "dg_id": 28237,
                        "name": "Rory McIlroy",
                        "position": "2",
                        "total_score": -4,
                        "today_score": -1,
                        "thru": "9",
                        "current_round": 2,
                        "win": 0.85,
                    },
                    {
                        "dg_id": 19895,
                        "name": "Explicit Zero",
                        "position": "CUT",
                        "total_score": 6,
                        "today_score": 4,
                        "thru": "F",
                        "current_round": 2,
                        "win": 0.0,
                    },
                ],
            },
        )
        market.outcomes = [
            FuturesOutcome(
                id=41,
                market_id=501,
                external_id="dg_18417",
                name="Scottie Scheffler",
                current_probability=None,
            ),
            FuturesOutcome(
                id=42,
                market_id=501,
                external_id="dg_28237",
                name="Rory McIlroy",
                current_probability=0.85,
            ),
            FuturesOutcome(
                id=43,
                market_id=501,
                external_id="dg_19895",
                name="Explicit Zero",
                current_probability=0.0,
            ),
        ]

        card_entry = golf_route._build_one_tournament("masters", [market], {})
        assert card_entry is not None
        detail_payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={"tournaments": [card_entry], "biggest_movers": [], "pga_schedule": []},
        )
        by_name = {g["name"]: g for g in detail_payload["golfers"]}
        assert set(by_name.keys()) == {"Scottie Scheffler", "Rory McIlroy", "Explicit Zero"}

        # Omitted win reading stays explicit None across probability, win_prob, and finish_probabilities.
        omitted = by_name["Scottie Scheffler"]
        assert omitted["probability"] is None
        assert omitted["win_prob"] is None
        assert omitted["finish_probabilities"]["win"] is None
        assert omitted["finish_source_marks"]["win"]["state"] == "none"
        assert omitted["rank"] is None
        assert omitted["position"] == "1"
        assert omitted["total_score"] == -6
        assert omitted["thru"] == "10"

        # Explicit 0.0 stays distinct from None.
        explicit_zero = by_name["Explicit Zero"]
        assert explicit_zero["probability"] == 0.0
        assert explicit_zero["win_prob"] == 0.0
        assert explicit_zero["finish_probabilities"]["win"] == 0.0
        assert explicit_zero["is_cut"] is True

        # Active sibling retains its reading.
        assert by_name["Rory McIlroy"]["probability"] == pytest.approx(0.85)
        assert by_name["Rory McIlroy"]["win_prob"] == pytest.approx(85.0)
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_projected_cut_never_marks_active_player_cut_compares_even_below_and_confirmed_cut(
    monkeypatch,
):
    """Checker 16800#8123985975: active T71 (+1, thru 7) below projected cut E stays not cut."""
    _freeze_golf_clock(monkeypatch)
    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market_row(
            sync_db,
            mid=601,
            source="datagolf",
            ext_id="datagolf:pga:14:win",
            name="Masters Tournament - Winner",
        )
        sync_db.commit()

        base_lb = [
            {
                "dg_id": 1,
                "name": "Even Active",
                "position": "T55",
                "total_score": 0,
                "today_score": 0,
                "thru": "9",
                "current_round": 2,
                "win": 0.02,
            },
            {
                "dg_id": 2,
                "name": "Below Projected Active",
                "position": "T71",
                "total_score": 1,
                "today_score": 1,
                "thru": "7",
                "current_round": 2,
                "win": 0.005,
            },
            {
                "dg_id": 3,
                "name": "Confirmed Cut",
                "position": "CUT",
                "total_score": 5,
                "today_score": 3,
                "thru": "F",
                "current_round": 2,
                "win": 0.0,
            },
        ]
        golfers = [
            {"name": "Even Active", "probability": 0.02, "win_prob": 2.0, "rank": 1, "sources": {"datagolf_model": 0.02}},
            {"name": "Below Projected Active", "probability": 0.005, "win_prob": 0.5, "rank": 2, "sources": {"datagolf_model": 0.005}},
            {"name": "Confirmed Cut", "probability": 0.0, "win_prob": 0.0, "rank": 3, "sources": {"datagolf_model": 0.0}},
        ]

        # Projected cut of E: active E and active T71 (+1, thru 7) are NOT cut; only explicit CUT is True.
        proj_meta = {
            "current_round": 2,
            "cut_line_score": "E",
            "cut_line_status": "projected",
            "leaderboard_updated_at": FIXED_NOW.isoformat(),
            "leaderboard": base_lb,
        }
        proj_payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={
                "tournaments": [_base_tournament(schedule_status="in-progress", live_metadata=proj_meta, golfers=[dict(g) for g in golfers], market_ids=[601])],
                "biggest_movers": [],
                "pga_schedule": [],
            },
        )
        proj_by_name = {g["name"]: g for g in proj_payload["golfers"]}
        assert proj_payload["tournament"]["cut_line"]["cut_line_status"] == "projected"
        assert proj_payload["tournament"]["cut_line"]["cut_line_display"] == "E"
        assert proj_payload["tournament"]["cut_line"]["players_making_cut"] == 0
        assert proj_payload["tournament"]["cut_line"]["players_missed_cut"] == 1
        assert proj_by_name["Even Active"]["is_cut"] is None
        assert proj_by_name["Even Active"]["position"] == "T55"
        assert proj_by_name["Below Projected Active"]["is_cut"] is None
        assert proj_by_name["Below Projected Active"]["position"] == "T71"
        assert proj_by_name["Confirmed Cut"]["is_cut"] is True
        assert proj_by_name["Confirmed Cut"]["position"] == "CUT"

        # Confirmed/final cut of E: E makes cut (False), +1 misses cut (True).
        final_meta = {
            "current_round": 2,
            "cut_line_score": "E",
            "cut_line_status": "final",
            "leaderboard_updated_at": FIXED_NOW.isoformat(),
            "leaderboard": base_lb,
        }
        final_payload = await golf_route.get_golf_tournament(
            slug="the-masters",
            db=_AsyncSessionShim(sync_db),
            golf_data={
                "tournaments": [_base_tournament(schedule_status="in-progress", live_metadata=final_meta, golfers=[dict(g) for g in golfers], market_ids=[601])],
                "biggest_movers": [],
                "pga_schedule": [],
            },
        )
        final_by_name = {g["name"]: g for g in final_payload["golfers"]}
        assert final_payload["tournament"]["cut_line"]["cut_line_status"] == "final"
        assert final_payload["tournament"]["cut_line"]["players_making_cut"] == 1
        assert final_payload["tournament"]["cut_line"]["players_missed_cut"] == 2
        assert final_by_name["Even Active"]["is_cut"] is False
        assert final_by_name["Below Projected Active"]["is_cut"] is True
        assert final_by_name["Confirmed Cut"]["is_cut"] is True

        # Leaderboard endpoint parity under projected cut.
        lb_players = [
            datagolf_api.DataGolfPlayer(
                dg_id=1, player_name="Even Active", win=0.02, position="T55",
                total_score=0, today_score=0, thru="9", current_round=2,
            ),
            datagolf_api.DataGolfPlayer(
                dg_id=2, player_name="Below Projected Active", win=0.005, position="T71",
                total_score=1, today_score=1, thru="7", current_round=2,
            ),
            datagolf_api.DataGolfPlayer(
                dg_id=3, player_name="Confirmed Cut", win=0.0, position="CUT",
                total_score=5, today_score=3, thru="F", current_round=2,
            ),
        ]

        class _FakeDGService:
            async def get_in_play_with_info(self, tour="pga"):
                return lb_players, {
                    "event_name": "Masters Tournament",
                    "current_round": 2,
                    "cut_line_score": "E",
                    "cut_line_status": "projected",
                    "last_updated": FIXED_NOW.isoformat(),
                }

            async def close(self):
                return None

        monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda: _FakeDGService())
        monkeypatch.setattr(golf_route, "_leaderboard_cache", {})
        monkeypatch.setattr(database, "async_session_maker", lambda: (_ for _ in ()).throw(RuntimeError("offline")))
        lb_result = await golf_route.get_golf_leaderboard("pga")
        lb_by_name = {p["name"]: p for p in lb_result["players"]}
        assert lb_by_name["Even Active"]["is_cut"] is None
        assert lb_by_name["Below Projected Active"]["is_cut"] is None
        assert lb_by_name["Below Projected Active"]["position"] == "T71"
        assert lb_by_name["Confirmed Cut"]["is_cut"] is True
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("raw_leader_name", ["Harbor Jr., Cam", "Harbor III, Cam"])
async def test_suffixed_leader_stays_single_row_across_normal_delay_and_resume(
    monkeypatch, raw_leader_name
):
    """Checker 8127630268: Jr. / III leader stays 2 -> 2 -> 2 rows across 3 polls."""
    import contextlib
    import app.tasks.datagolf as datagolf_task
    import app.tasks.redis_state as redis_state

    class _FakeRedis:
        def __init__(self):
            self.store = {}

        def get(self, k):
            return self.store.get(k)

        def set(self, k, v, ex=None):
            self.store[k] = v

        def setex(self, k, ttl, v):
            self.store[k] = v

        def delete(self, *keys):
            for k in keys:
                self.store.pop(k, None)

        def sadd(self, k, *vals):
            self.store.setdefault(k, set()).update(vals)

        def expire(self, k, ttl):
            return True

    class _PollResult:
        def __init__(self, rows):
            self._rows = list(rows)

        def scalars(self):
            return self

        def all(self):
            return list(self._rows)

        def scalar_one_or_none(self):
            return self._rows[0] if self._rows else None

        @property
        def rowcount(self):
            return 0

    normalized_leader = datagolf_api.normalize_player_name(raw_leader_name)
    market = FuturesMarket(
        id=701,
        source="datagolf",
        external_id="datagolf:pga:14:win",
        name="Masters Tournament - Winner",
        status="open",
        mutually_exclusive=True,
        commence_time=FIXED_NOW - timedelta(days=1),
        resolution_date=FIXED_NOW + timedelta(days=2),
        market_metadata={"datagolf_event_id": "14", "tour": "pga"},
    )
    outcomes = [
        FuturesOutcome(
            id=71, market_id=701, external_id="dg_7001",
            name=normalized_leader, current_probability=0.65,
        ),
        FuturesOutcome(
            id=72, market_id=701, external_id="dg_7002",
            name="Rory McIlroy", current_probability=0.35,
        ),
    ]
    market.outcomes = outcomes

    class _PollSession:
        async def execute(self, stmt):
            sql = str(stmt)
            if "FROM futures_markets" in sql:
                return _PollResult([market])
            if "FROM futures_outcomes" in sql:
                params = stmt.compile().params
                if "NOT IN" in sql:
                    fresh = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set, frozenset)):
                            fresh.update(v)
                    return _PollResult(
                        [o for o in outcomes if o.external_id not in fresh and o.current_probability is not None]
                    )
                for v in params.values():
                    if isinstance(v, str) and v.startswith("dg_"):
                        return _PollResult([o for o in outcomes if o.external_id == v])
                return _PollResult(outcomes)
            return _PollResult([])

        def add(self, obj):
            return None

        async def flush(self):
            return None

        async def commit(self):
            return None

    @contextlib.asynccontextmanager
    async def _fake_session_ctx():
        yield _PollSession()

    _freeze_golf_clock(monkeypatch)
    monkeypatch.setattr(datagolf_task, "datetime", _FrozenDatetime)
    monkeypatch.setattr(datagolf_task, "POLL_TOURS", ["pga"])
    fake_redis = _FakeRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(datagolf_task, "get_task_session", _fake_session_ctx)

    poll_state = {"players": [], "info": {}}

    class _FakeDGService:
        async def get_in_play_with_info(self, tour="pga"):
            return poll_state["players"], dict(poll_state["info"])

        async def close(self):
            return None

    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda: _FakeDGService())
    monkeypatch.setattr(golf_route, "_leaderboard_cache", {})
    monkeypatch.setattr(database, "async_session_maker", lambda: (_ for _ in ()).throw(RuntimeError("offline")))

    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market_row(
            sync_db, mid=701, source="datagolf",
            ext_id="datagolf:pga:14:win", name="Masters Tournament - Winner",
        )
        sync_db.commit()

        async def _run_poll(leader_win, chaser_win, info):
            poll_state["players"] = [
                datagolf_api.DataGolfPlayer(
                    dg_id=7001, player_name=normalized_leader, win=leader_win,
                    position="1", total_score=-7, today_score=-3, thru="10", current_round=2,
                ),
                datagolf_api.DataGolfPlayer(
                    dg_id=7002, player_name="Rory McIlroy", win=chaser_win,
                    position="2", total_score=-6, today_score=-2, thru="9", current_round=2,
                ),
            ]
            poll_state["info"] = {
                "event_name": "Masters Tournament",
                "event_id": "14",
                "current_round": 2,
                **info,
            }
            await datagolf_task._poll_datagolf_live()
            card_entry = golf_route._build_one_tournament("masters", [market], {})
            assert card_entry is not None
            return await golf_route.get_golf_tournament(
                slug="the-masters",
                db=_AsyncSessionShim(sync_db),
                golf_data={"tournaments": [card_entry], "biggest_movers": [], "pga_schedule": []},
            )

        # Poll 1: 65% / 35% -> 2 rows, leader has place 1, -7, and 65% on ONE row.
        d1 = await _run_poll(0.65, 0.35, {"play_status": "in-play"})
        assert len(d1["golfers"]) == 2
        leader1 = next(g for g in d1["golfers"] if "harbor" in g["name"].lower())
        assert leader1["position"] == "1"
        assert leader1["total_score"] == -7
        assert leader1["probability"] == pytest.approx(0.65)
        assert leader1["win_prob"] == pytest.approx(65.0)

        # Poll 2: delay with missing / 85% -> 2 rows, leader has place 1, -7, and None win.
        d2 = await _run_poll(None, 0.85, {"play_status": "rain_delay", "delay_reason": "Rain"})
        assert len(d2["golfers"]) == 2
        leader2 = next(g for g in d2["golfers"] if "harbor" in g["name"].lower())
        assert leader2["position"] == "1"
        assert leader2["total_score"] == -7
        assert leader2["probability"] is None
        assert leader2["win_prob"] is None

        # Poll 3: resumed 40% / 60% -> 2 rows, leader has place 1, -7, and 40% on ONE row.
        d3 = await _run_poll(0.40, 0.60, {"play_status": "in-play"})
        assert len(d3["golfers"]) == 2
        leader3 = next(g for g in d3["golfers"] if "harbor" in g["name"].lower())
        assert leader3["position"] == "1"
        assert leader3["total_score"] == -7
        assert leader3["probability"] == pytest.approx(0.40)
        assert leader3["win_prob"] == pytest.approx(40.0)
    finally:
        sync_db.close()
        engine.dispose()


def test_distinct_father_and_son_never_merge_in_same_field():
    """Distinct bare-name father and suffixed son stay separate rows in the same field."""
    golfers = [
        {"name": "Davis Harbor", "probability": 0.05, "rank": 2, "sources": {"datagolf_model": 0.05}},
        {"name": "Davis Harbor Jr.", "probability": 0.40, "rank": 1, "sources": {"datagolf_model": 0.40}},
    ]
    live_meta = {
        "current_round": 2,
        "leaderboard_updated_at": FIXED_NOW.isoformat(),
        "leaderboard": [
            {"dg_id": 1, "name": "Davis Harbor Jr.", "position": "1", "total_score": -7, "today_score": -3, "thru": "12", "current_round": 2},
            {"dg_id": 2, "name": "Davis Harbor", "position": "T12", "total_score": -2, "today_score": 0, "thru": "11", "current_round": 2},
        ],
    }
    tourn = _base_tournament(schedule_status="in-progress", live_metadata=live_meta, golfers=golfers)
    glb.enrich_tournament_live_payload(tourn, golfers, live_meta=live_meta, now=FIXED_NOW)
    assert len(golfers) == 2
    by_name = {g["name"]: g for g in golfers}
    assert by_name["Davis Harbor"]["position"] == "T12"
    assert by_name["Davis Harbor"]["total_score"] == -2
    assert by_name["Davis Harbor"]["probability"] == pytest.approx(0.05)
    assert by_name["Davis Harbor Jr."]["position"] == "1"
    assert by_name["Davis Harbor Jr."]["total_score"] == -7
    assert by_name["Davis Harbor Jr."]["probability"] == pytest.approx(0.40)

    # When son is omitted from priced outcomes while father remains priced, father
    # keeps exact match and son appends as a distinct row (never merged onto father).
    partial_golfers = [
        {"name": "Davis Harbor", "probability": 0.05, "rank": 1, "sources": {"datagolf_model": 0.05}},
    ]
    glb.enrich_tournament_live_payload(tourn, partial_golfers, live_meta=live_meta, now=FIXED_NOW)
    assert len(partial_golfers) == 2
    by_name_partial = {g["name"]: g for g in partial_golfers}
    assert by_name_partial["Davis Harbor"]["position"] == "T12"
    assert by_name_partial["Davis Harbor"]["probability"] == pytest.approx(0.05)
    assert by_name_partial["Davis Harbor Jr."]["position"] == "1"
    assert by_name_partial["Davis Harbor Jr."]["probability"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "leader_name",
    [
        "Harbor Jr., Cam",
        "Harbor, Cam Jr.",
        "Harbor III, Cam",
        "Harbor, Cam III",
    ],
)
@pytest.mark.parametrize("reverse_order", [False, True])
@pytest.mark.parametrize("missing_side", ["runner_up", "leader"])
async def test_two_distinct_same_base_name_through_poll_and_detail_never_swap(
    monkeypatch, leader_name, reverse_order, missing_side
):
    """Checker #8129665466: two distinct golfers sharing a base name keep their own
    provider identity (dg_id), position, score, and win reading across Poll 1
    (65%/35%), Poll 2 delay (80%/None or None/80%), and Poll 3 resume (40%/60%)
    through _poll_datagolf_live -> _build_one_tournament -> get_golf_tournament.
    """
    import contextlib
    import app.tasks.datagolf as datagolf_task
    import app.tasks.redis_state as redis_state

    class _FakeRedis:
        def __init__(self):
            self.store = {}

        def get(self, k):
            return self.store.get(k)

        def set(self, k, v, ex=None):
            self.store[k] = v

        def setex(self, k, ttl, v):
            self.store[k] = v

        def delete(self, *keys):
            for k in keys:
                self.store.pop(k, None)

        def sadd(self, k, *vals):
            self.store.setdefault(k, set()).update(vals)

        def expire(self, k, ttl):
            return True

    class _PollResult:
        def __init__(self, rows):
            self._rows = list(rows)

        def scalars(self):
            return self

        def all(self):
            return list(self._rows)

        def scalar_one_or_none(self):
            return self._rows[0] if self._rows else None

        @property
        def rowcount(self):
            return 0

    bare_runner_up = "Harbor, Cam"
    market = FuturesMarket(
        id=801,
        source="datagolf",
        external_id="datagolf:pga:14:win",
        name="Masters Tournament - Winner",
        status="open",
        mutually_exclusive=True,
        commence_time=FIXED_NOW - timedelta(days=1),
        resolution_date=FIXED_NOW + timedelta(days=2),
        market_metadata={"datagolf_event_id": "14", "tour": "pga"},
    )
    outcomes_by_ext: dict[str, FuturesOutcome] = {
        "dg_7001": FuturesOutcome(
            id=81, market_id=801, external_id="dg_7001",
            name=leader_name, current_probability=0.65,
        ),
        "dg_7002": FuturesOutcome(
            id=82, market_id=801, external_id="dg_7002",
            name=bare_runner_up, current_probability=0.35,
        ),
    }
    ordered_outcomes = list(outcomes_by_ext.values())
    if reverse_order:
        ordered_outcomes.reverse()
    market.outcomes = ordered_outcomes

    class _PollSession:
        async def execute(self, stmt):
            sql = str(stmt)
            if "FROM futures_markets" in sql:
                return _PollResult([market])
            if "FROM futures_outcomes" in sql:
                params = stmt.compile().params
                if "NOT IN" in sql:
                    fresh = set()
                    for v in params.values():
                        if isinstance(v, (list, tuple, set, frozenset)):
                            fresh.update(v)
                    return _PollResult(
                        [
                            o
                            for o in ordered_outcomes
                            if o.external_id not in fresh and o.current_probability is not None
                        ]
                    )
                for v in params.values():
                    if isinstance(v, str) and v.startswith("dg_"):
                        row = outcomes_by_ext.get(v)
                        return _PollResult([row] if row else [])
                return _PollResult(ordered_outcomes)
            return _PollResult([])

        def add(self, obj):
            return None

        async def flush(self):
            return None

        async def commit(self):
            return None

    @contextlib.asynccontextmanager
    async def _fake_session_ctx():
        yield _PollSession()

    _freeze_golf_clock(monkeypatch)
    monkeypatch.setattr(datagolf_task, "datetime", _FrozenDatetime)
    monkeypatch.setattr(datagolf_task, "POLL_TOURS", ["pga"])
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: _FakeRedis())
    monkeypatch.setattr(datagolf_task, "get_task_session", _fake_session_ctx)

    poll_state = {"players": [], "info": {}}

    class _FakeDGService:
        async def get_in_play_with_info(self, tour="pga"):
            return poll_state["players"], dict(poll_state["info"])

        async def close(self):
            return None

    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda: _FakeDGService())
    monkeypatch.setattr(golf_route, "_leaderboard_cache", {})
    monkeypatch.setattr(database, "async_session_maker", lambda: (_ for _ in ()).throw(RuntimeError("offline")))

    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market_row(
            sync_db, mid=801, source="datagolf",
            ext_id="datagolf:pga:14:win", name="Masters Tournament - Winner",
        )
        sync_db.commit()

        async def _run_poll(leader_win, runner_win, info):
            players = [
                datagolf_api.DataGolfPlayer(
                    dg_id=7001, player_name=leader_name, win=leader_win,
                    position="1", total_score=-7, today_score=-3, thru="10", current_round=2,
                ),
                datagolf_api.DataGolfPlayer(
                    dg_id=7002, player_name=bare_runner_up, win=runner_win,
                    position="2", total_score=-6, today_score=-2, thru="9", current_round=2,
                ),
            ]
            if reverse_order:
                players.reverse()
            poll_state["players"] = players
            poll_state["info"] = {
                "event_name": "Masters Tournament",
                "event_id": "14",
                "current_round": 2,
                **info,
            }
            await datagolf_task._poll_datagolf_live()
            card_entry = golf_route._build_one_tournament("masters", [market], {})
            assert card_entry is not None
            return await golf_route.get_golf_tournament(
                slug="the-masters",
                db=_AsyncSessionShim(sync_db),
                golf_data={"tournaments": [card_entry], "biggest_movers": [], "pga_schedule": []},
            )

        def _check_pair(detail, exp_leader_prob, exp_runner_prob):
            assert len(detail["golfers"]) == 2
            by_dg = {g["dg_id"]: g for g in detail["golfers"]}
            assert set(by_dg) == {7001, 7002}
            leader = by_dg[7001]
            runner = by_dg[7002]
            assert leader["position"] == "1" and leader["total_score"] == -7
            assert runner["position"] == "2" and runner["total_score"] == -6
            if exp_leader_prob is None:
                assert leader["probability"] is None and leader["win_prob"] is None
            else:
                assert leader["probability"] == pytest.approx(exp_leader_prob)
                assert leader["win_prob"] == pytest.approx(exp_leader_prob * 100.0)
            if exp_runner_prob is None:
                assert runner["probability"] is None and runner["win_prob"] is None
            else:
                assert runner["probability"] == pytest.approx(exp_runner_prob)
                assert runner["win_prob"] == pytest.approx(exp_runner_prob * 100.0)

        # Poll 1: both priced 65% / 35%
        d1 = await _run_poll(0.65, 0.35, {"play_status": "in-play"})
        _check_pair(d1, 0.65, 0.35)

        # Poll 2: delay with one player missing and the other at 80%
        if missing_side == "runner_up":
            d2 = await _run_poll(0.80, None, {"play_status": "rain_delay", "delay_reason": "Rain"})
            _check_pair(d2, 0.80, None)
        else:
            d2 = await _run_poll(None, 0.80, {"play_status": "rain_delay", "delay_reason": "Rain"})
            _check_pair(d2, None, 0.80)

        # Poll 3: restart/resume at 40% / 60%
        d3 = await _run_poll(0.40, 0.60, {"play_status": "in-play"})
        _check_pair(d3, 0.40, 0.60)
    finally:
        sync_db.close()
        engine.dispose()
