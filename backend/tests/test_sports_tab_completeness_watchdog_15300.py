"""Tests for #15300 Step 3: Sports tab completeness watchdog and >1,000-game flood log.

Verifies both directions (gotcha 43):
1. When every eligible game in the DB window reaches the Sports tab serving chain,
   ``_run_sports_tab_completeness_watchdog`` logs ``missing_games=0 status=ok``,
   clears any prior alert cooldown, and never alerts.
2. When any eligible game fails to reach the served Sports tab list, it logs
   ``missing_games=N status=red`` and alerts via ``_alert("sports_tab_games_missing", "sports_tab", ...)``.
3. ``_run_freshness_watchdog`` includes ``sports_tab_completeness`` in its summary
   and isolates exceptions from sibling checks.
4. ``_score_events(..., sports_mode=True)`` logs ``sports_tab_window_flood`` iff
   more than 1,000 games survive duplicate collapse in the window.
"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from sqlalchemy import Select, create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, make_transient

@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


import app.routes.feed as feed_mod  # noqa: E402
from app.models import Event, Sport  # noqa: E402
from app.models.models import Base  # noqa: E402
from app.tasks import watchdog  # noqa: E402
from app.utils.personalization import PersonalizationContext  # noqa: E402
from app.utils.principal_independent_cache import clear_shared_builds  # noqa: E402

NOW = datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _priced_sources(prob: float) -> dict:
    return {"betting": {"value": prob, "updated_at": NOW.isoformat()}}


def _sample_events() -> list[Event]:
    return [
        Event(
            id=15300_801,
            external_id="ext-801",
            sport_id=1,
            home_team_id=8011,
            away_team_id=8012,
            home_team_name="Harbor City",
            away_team_name="Metro Stars",
            commence_time=NOW - timedelta(minutes=40),
            status="live",
            home_score=58,
            away_score=55,
            period="Q3",
            game_clock="04:10",
            opening_home_probability=0.55,
            opening_away_probability=0.45,
            win_probability_sources=_priced_sources(0.57),
            raw_ei=72.0,
            llm_importance="regular",
            event_tags=[],
        ),
        Event(
            id=15300_802,
            external_id="ext-802",
            sport_id=2,
            home_team_id=8021,
            away_team_id=8022,
            home_team_name="River Hawks",
            away_team_name="Valley Owls",
            commence_time=NOW + timedelta(hours=3),
            status="scheduled",
            opening_home_probability=0.52,
            opening_away_probability=0.48,
            win_probability_sources=_priced_sources(0.52),
            raw_ei=60.0,
            llm_importance="regular",
            event_tags=[],
        ),
        Event(
            id=15300_803,
            external_id="ext-803",
            sport_id=1,
            home_team_id=8031,
            away_team_id=8032,
            home_team_name="Summit Bears",
            away_team_name="Coast Wolves",
            commence_time=NOW - timedelta(hours=4),
            completed_at=NOW - timedelta(hours=1, minutes=45),
            status="completed",
            home_score=101,
            away_score=96,
            opening_home_probability=0.60,
            opening_away_probability=0.40,
            win_probability_sources=_priced_sources(0.60),
            raw_ei=68.0,
            llm_importance="regular",
            event_tags=[],
        ),
        # Unpriced scheduled control: legitimately excluded from both sides -> zero false gap.
        Event(
            id=15300_804,
            external_id="ext-804",
            sport_id=1,
            home_team_id=8041,
            away_team_id=8042,
            home_team_name="Unpriced Home",
            away_team_name="Unpriced Away",
            commence_time=NOW + timedelta(hours=2),
            status="scheduled",
            opening_home_probability=None,
            opening_away_probability=None,
            win_probability_sources=None,
            raw_ei=50.0,
            llm_importance="regular",
            event_tags=[],
        ),
    ]


def _mock_db_backed_by_sqlite(events: list[Event]):
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng, tables=[Sport.__table__, Event.__table__])
    with Session(eng) as session:
        session.add(Sport(id=1, key="basketball_nba", name="NBA"))
        session.add(Sport(id=2, key="tennis_atp", name="ATP"))
        session.add(Sport(id=3, key="basketball_other", name="Basketball Other"))
        session.add(Sport(id=4, key="tennis_other", name="Tennis Other"))
        for ev in events:
            session.add(ev)
        session.commit()

    db = AsyncMock()

    def _result(rows):
        r = MagicMock()
        r.scalars.return_value.all.return_value = rows
        r.scalars.return_value.first.return_value = rows[0] if rows else None
        r.scalar_one_or_none.return_value = None
        r.scalar.return_value = None
        r.fetchall.return_value = []
        r.all.return_value = []
        r.first.return_value = None
        return r

    async def _execute(stmt, *a, **k):
        sql = " ".join(str(stmt).lower().split())
        if (
            isinstance(stmt, Select)
            and stmt.column_descriptions
            and stmt.column_descriptions[0].get("entity") is Event
            and "from events join sports" in sql
        ):
            with Session(eng) as session:
                orm_rows = list(session.execute(stmt).scalars().all())
                detached: list[Event] = []
                for row in orm_rows:
                    sport_obj = row.sport
                    sport_copy = (
                        Sport(id=sport_obj.id, key=sport_obj.key, name=sport_obj.name)
                        if sport_obj is not None
                        else None
                    )
                    make_transient(row)
                    row.commence_time = _as_utc(row.commence_time)
                    row.completed_at = _as_utc(row.completed_at)
                    row.sport = sport_copy
                    detached.append(row)
                return _result(detached)
        return _result([])

    db.execute = AsyncMock(side_effect=_execute)
    return db


@pytest.mark.asyncio
async def test_completeness_watchdog_reads_zero_and_clears_cooldown_when_all_games_served(
    monkeypatch, caplog
):
    clear_shared_builds()
    db = _mock_db_backed_by_sqlite(_sample_events())

    @asynccontextmanager
    async def _fake_session(**_kw):
        yield db

    alert = Mock()
    clear_cd = Mock()
    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr(watchdog, "_alert", alert)
    monkeypatch.setattr(watchdog, "_clear_alert_cooldown", clear_cd)

    with (
        patch.object(feed_mod, "_get_championship_probabilities", new=AsyncMock(return_value={})),
        caplog.at_level(logging.INFO, logger=watchdog.logger.name),
    ):
        result = await watchdog._run_sports_tab_completeness_watchdog(NOW)

    elapsed_ms = result.pop("elapsed_ms")
    assert isinstance(elapsed_ms, int) and elapsed_ms >= 0
    assert result == {
        "status": "ok",
        "db_games": 3,
        "served_games": 3,
        "missing_games": 0,
        "missing_event_ids": [],
    }
    alert.assert_not_called()
    clear_cd.assert_called_once_with("sports_tab_games_missing", "sports_tab")
    assert any(
        "sports_tab_completeness: db_games=3 served_games=3 missing_games=0 status=ok elapsed_ms="
        in rec.message
        for rec in caplog.records
    )


@pytest.mark.asyncio
async def test_completeness_watchdog_alerts_red_when_any_eligible_game_is_dropped(
    monkeypatch, caplog
):
    clear_shared_builds()
    db = _mock_db_backed_by_sqlite(_sample_events())

    @asynccontextmanager
    async def _fake_session(**_kw):
        yield db

    orig_score = feed_mod._score_events

    async def _score_dropping_one(*args, **kwargs):
        items = await orig_score(*args, **kwargs)
        return [it for it in items if int(it["data"]["id"]) != 15300_802]

    alert = Mock()
    clear_cd = Mock()
    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr(feed_mod, "_score_events", _score_dropping_one)
    monkeypatch.setattr(watchdog, "_alert", alert)
    monkeypatch.setattr(watchdog, "_clear_alert_cooldown", clear_cd)

    with (
        patch.object(feed_mod, "_get_championship_probabilities", new=AsyncMock(return_value={})),
        caplog.at_level(logging.INFO, logger=watchdog.logger.name),
    ):
        result = await watchdog._run_sports_tab_completeness_watchdog(NOW)

    elapsed_ms = result.pop("elapsed_ms")
    assert isinstance(elapsed_ms, int) and elapsed_ms >= 0
    assert result == {
        "status": "red",
        "db_games": 3,
        "served_games": 2,
        "missing_games": 1,
        "missing_event_ids": [15300_802],
    }
    clear_cd.assert_not_called()
    alert.assert_called_once()
    assert alert.call_args.args[:2] == ("sports_tab_games_missing", "sports_tab")
    assert "missing_games=1" in alert.call_args.args[2]
    assert "15300802" in alert.call_args.args[2]
    assert any(
        "sports_tab_completeness: db_games=3 served_games=2 missing_games=1 status=red elapsed_ms="
        in rec.message
        for rec in caplog.records
    )


@pytest.mark.asyncio
async def test_completeness_watchdog_logs_warning_when_unified_read_falls_back_to_raw_rows(
    monkeypatch, caplog
):
    clear_shared_builds()
    db = _mock_db_backed_by_sqlite(_sample_events())

    @asynccontextmanager
    async def _fake_session(**_kw):
        yield db

    from app.utils import unified_game_read as ugr_mod

    orig_load = ugr_mod.load_unified_game_reads
    calls = 0

    async def _fail_first_load(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("unified read down")
        return await orig_load(*args, **kwargs)

    alert = Mock()
    clear_cd = Mock()
    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr(watchdog, "_alert", alert)
    monkeypatch.setattr(watchdog, "_clear_alert_cooldown", clear_cd)
    monkeypatch.setattr(ugr_mod, "load_unified_game_reads", _fail_first_load)

    with (
        patch.object(feed_mod, "_get_championship_probabilities", new=AsyncMock(return_value={})),
        caplog.at_level(logging.WARNING, logger=watchdog.logger.name),
    ):
        result = await watchdog._run_sports_tab_completeness_watchdog(NOW)

    assert result["status"] == "ok"
    assert any(
        rec.levelno >= logging.WARNING
        and "unified game read failed; falling back to raw event rows" in rec.message
        for rec in caplog.records
    )


@pytest.mark.asyncio
async def test_freshness_watchdog_includes_sports_tab_completeness_and_isolates_errors(monkeypatch):
    redis = Mock()
    alert = Mock()
    monkeypatch.setattr(watchdog, "_bounded_rc", Mock(return_value=redis))
    monkeypatch.setattr(watchdog, "_alert", alert)
    monkeypatch.setattr(watchdog, "_run_creation_freshness_watchdog", AsyncMock(return_value={}))
    monkeypatch.setattr(watchdog, "_run_phase_heartbeat_watchdog", Mock(return_value={}))
    monkeypatch.setattr(watchdog, "_run_bookmaker_curve_watchdog", Mock(return_value={}))
    monkeypatch.setattr(watchdog, "_read_vacuum_signals", AsyncMock())
    monkeypatch.setattr(watchdog, "_run_vacuum_block_watchdog", Mock(return_value={}))
    monkeypatch.setattr(
        watchdog, "_run_nba_kalshi_pregame_watchdog", AsyncMock(return_value={"status": "no_games"})
    )

    expected_ok = {
        "status": "ok",
        "db_games": 5,
        "served_games": 5,
        "missing_games": 0,
        "missing_event_ids": [],
        "elapsed_ms": 12,
    }
    monkeypatch.setattr(
        watchdog, "_run_sports_tab_completeness_watchdog", AsyncMock(return_value=expected_ok)
    )
    summary = await watchdog._run_freshness_watchdog()
    assert summary["sports_tab_completeness"] == expected_ok
    alert.assert_not_called()
    stored = json.loads(redis.setex.call_args.args[2])
    assert stored["sports_tab_completeness"] == expected_ok

    # Belt-and-braces error isolation: an exception alerts loudly through the cooldown
    # yet never aborts _run_freshness_watchdog.
    monkeypatch.setattr(
        watchdog,
        "_run_sports_tab_completeness_watchdog",
        AsyncMock(side_effect=RuntimeError("boom")),
    )
    degraded = await watchdog._run_freshness_watchdog()
    assert degraded["sports_tab_completeness"] == {"status": "unavailable", "reason": "raised"}
    alert.assert_called_once()
    assert alert.call_args.args[:2] == ("sports_tab_games_missing", "sports_tab")
    assert "unavailable" in alert.call_args.args[2]
    assert "boom" in alert.call_args.args[2]

    # Even if _alert itself raises, sibling checks and summary persistence survive.
    monkeypatch.setattr(watchdog, "_alert", Mock(side_effect=RuntimeError("sentry down")))
    degraded_no_alert = await watchdog._run_freshness_watchdog()
    assert degraded_no_alert["sports_tab_completeness"] == {
        "status": "unavailable",
        "reason": "raised",
    }


@pytest.mark.asyncio
async def test_score_events_logs_flood_warning_only_above_1000_games_in_sports_mode(caplog):
    clear_shared_builds()
    sport_obj = Sport(id=1, key="basketball_nba", name="NBA")

    def _make_mock_events(count: int) -> list[MagicMock]:
        out = []
        for i in range(count):
            ev = MagicMock()
            ev.id = 900_000 + i
            ev.status = "live"
            ev.commence_time = NOW - timedelta(minutes=20)
            ev.home_team_id = i * 10 + 1
            ev.away_team_id = i * 10 + 2
            ev.home_team_name = f"Home {i}"
            ev.away_team_name = f"Away {i}"
            ev.opening_home_probability = 0.55
            ev.opening_away_probability = 0.45
            ev.win_probability_sources = _priced_sources(0.55)
            ev.opening_home_spread = None
            ev.opening_over_under = None
            ev.opening_favorite = None
            ev.llm_importance = "regular"
            ev.llm_gender = None
            ev.llm_level = None
            ev.llm_league = None
            ev.sport = sport_obj
            ev.statpal_end_time = None
            ev.completed_at = None
            ev.period = "Q2"
            ev.raw_ei = 60.0
            ev.ei_metadata = None
            ev.home_score = 40
            ev.away_score = 38
            ev.external_id = f"ext-flood-{i}"
            ev.espn_id = None
            ev.game_clock = "06:00"
            ev.broadcast_info = None
            ev.event_tags = []
            ev.espn_home_win_probability = None
            out.append(ev)
        return out

    def _mock_db_with(rows: list[MagicMock]) -> AsyncMock:
        db = AsyncMock()

        def _res(items):
            r = MagicMock()
            r.scalars.return_value.all.return_value = items
            r.scalars.return_value.first.return_value = None
            r.scalar_one_or_none.return_value = None
            r.scalar.return_value = None
            r.fetchall.return_value = []
            r.all.return_value = []
            r.first.return_value = None
            return r

        async def _exec(stmt, *a, **k):
            sql = " ".join(str(stmt).lower().split())
            if "from events join sports" in sql:
                return _res(rows)
            return _res([])

        db.execute = AsyncMock(side_effect=_exec)
        return db

    with (
        patch.object(feed_mod, "_get_championship_probabilities", new=AsyncMock(return_value={})),
        patch.object(
            feed_mod,
            "SPORTS_TAB_FLOOD_LOG_THRESHOLD",
            5,
        ),
    ):
        # At threshold (5 <= 5): no warning.
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger=feed_mod.logger.name):
            await feed_mod._score_events(
                _mock_db_with(_make_mock_events(5)),
                NOW,
                None,
                PersonalizationContext(),
                sports_mode=True,
            )
        assert not any("sports_tab_window_flood" in rec.message for rec in caplog.records)

        # Above threshold (6 > 5): warning emitted once with count.
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger=feed_mod.logger.name):
            await feed_mod._score_events(
                _mock_db_with(_make_mock_events(6)),
                NOW,
                None,
                PersonalizationContext(),
                sports_mode=True,
            )
        flood_msgs = [rec.message for rec in caplog.records if "sports_tab_window_flood" in rec.message]
        assert len(flood_msgs) == 1
        assert "6 games" in flood_msgs[0]


@pytest.mark.asyncio
async def test_live_small_league_game_with_negative_base_score_is_served_on_sports_tab(
    monkeypatch,
):
    """#15300 guard: a live game from a small league with thin_data penalty is in the served list."""
    clear_shared_builds()
    def _make_events():
        return _sample_events() + [
            Event(
                id=15354140,
                external_id="poly-15354140",
                sport_id=3,  # basketball_other (Tier 4 / small league)
                home_team_id=9101,
                away_team_id=9102,
                home_team_name="Dillard Blue Devils",
                away_team_name="Tulane Green Wave",
                commence_time=NOW - timedelta(minutes=25),
                status="live",
                home_score=None,
                away_score=None,
                opening_home_probability=None,
                opening_away_probability=None,
                # Single non-sportsbook market source + blowout price -> hl.score=0 and
                # thin_data=-5 => base_score=-5, which previously failed `admission_score < 0`.
                win_probability_sources={
                    "polymarket": {"value": 0.0095, "updated_at": NOW.isoformat()}
                },
                raw_ei=None,
                llm_importance="regular",
                event_tags=["tier:4", "class:other"],
            )
        ]

    db = _mock_db_backed_by_sqlite(_make_events())

    @asynccontextmanager
    async def _fake_session(**_kw):
        yield db

    alert = Mock()
    clear_cd = Mock()
    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr(watchdog, "_alert", alert)
    monkeypatch.setattr(watchdog, "_clear_alert_cooldown", clear_cd)

    from app.utils.sports_all_order import order_sports_all_feed

    with patch.object(
        feed_mod, "_get_championship_probabilities", new=AsyncMock(return_value={})
    ):
        scored = await feed_mod._score_events(
            _mock_db_backed_by_sqlite(_make_events()),
            NOW,
            None,
            PersonalizationContext(),
            sports_mode=True,
            share_inputs=False,
            share_scored_events=False,
        )
        chain_items, _ = feed_mod.apply_discover_display_chain(
            list(scored),
            limit=max(len(scored), 50),
            ctx=PersonalizationContext(),
            event_pct=None,
            include_events=True,
            include_futures=True,
            my_teams_only=False,
            sports_mode=True,
            now=NOW,
        )
        ordered = order_sports_all_feed(chain_items, now=NOW)
        result = await watchdog._run_sports_tab_completeness_watchdog(NOW)

    served_ids = [
        int(it["data"]["id"]) for it in ordered if it.get("type") == "event"
    ]
    assert 15354140 in served_ids
    assert result["status"] == "ok"
    assert result["db_games"] == 4
    assert result["served_games"] == 4
    assert result["missing_games"] == 0
    assert result["missing_event_ids"] == []
    alert.assert_not_called()


@pytest.mark.asyncio
async def test_completeness_watchdog_agrees_with_snapshot_fallback_games(
    monkeypatch,
):
    """#15300 guard: scheduled/scoreless games priced via win_prob_snapshots match on both sides."""
    clear_shared_builds()
    fallback_scheduled = Event(
        id=15300_805,
        external_id="ext-805",
        sport_id=4,  # tennis_other
        home_team_id=8051,
        away_team_id=8052,
        home_team_name="Player Alpha",
        away_team_name="Player Beta",
        commence_time=NOW + timedelta(hours=3),
        status="scheduled",
        opening_home_probability=None,
        opening_away_probability=None,
        win_probability_sources=None,
        raw_ei=None,
        llm_importance="regular",
        event_tags=["tier:4"],
    )
    events = _sample_events() + [fallback_scheduled]
    db = _mock_db_backed_by_sqlite(events)

    @asynccontextmanager
    async def _fake_session(**_kw):
        yield db

    async def _fake_fallbacks(_db, ids, *, now):
        return {int(eid): 0.61 for eid in ids if int(eid) == 15300_805}

    alert = Mock()
    clear_cd = Mock()
    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr(watchdog, "_alert", alert)
    monkeypatch.setattr(watchdog, "_clear_alert_cooldown", clear_cd)
    monkeypatch.setattr(
        "app.utils.feed_snapshot_fallback.read_snapshot_fallbacks",
        _fake_fallbacks,
    )

    with patch.object(
        feed_mod, "_get_championship_probabilities", new=AsyncMock(return_value={})
    ):
        result = await watchdog._run_sports_tab_completeness_watchdog(NOW)

    assert result["status"] == "ok"
    assert result["db_games"] == 4
    assert result["served_games"] == 4
    assert result["missing_games"] == 0
    assert result["missing_event_ids"] == []
    alert.assert_not_called()
    clear_cd.assert_called_once_with("sports_tab_games_missing", "sports_tab")


@pytest.mark.asyncio
async def test_completeness_watchdog_alerts_red_on_duplicate_served_game(
    monkeypatch,
):
    """#15300 guard: a game served twice makes missing_games != 0 and triggers red alert."""
    clear_shared_builds()
    db = _mock_db_backed_by_sqlite(_sample_events())

    @asynccontextmanager
    async def _fake_session(**_kw):
        yield db

    orig_score = feed_mod._score_events

    async def _score_with_duplicate(*args, **kwargs):
        items = await orig_score(*args, **kwargs)
        dup_source = next(it for it in items if int(it["data"]["id"]) == 15300_801)
        return items + [dict(dup_source, data=dict(dup_source["data"]))]

    alert = Mock()
    clear_cd = Mock()
    monkeypatch.setattr("app.tasks.base.get_task_session", _fake_session)
    monkeypatch.setattr(feed_mod, "_score_events", _score_with_duplicate)
    monkeypatch.setattr(watchdog, "_alert", alert)
    monkeypatch.setattr(watchdog, "_clear_alert_cooldown", clear_cd)

    with patch.object(
        feed_mod, "_get_championship_probabilities", new=AsyncMock(return_value={})
    ):
        result = await watchdog._run_sports_tab_completeness_watchdog(NOW)

    assert result["status"] == "red"
    assert result["db_games"] == 3
    assert result["served_games"] == 4
    assert result["missing_games"] == -1
    alert.assert_called_once()
    assert alert.call_args.args[:2] == ("sports_tab_games_missing", "sports_tab")
    assert "sample_duplicate=[15300801]" in alert.call_args.args[2]
