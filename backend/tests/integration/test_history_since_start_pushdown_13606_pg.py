"""#13606 — Real-Postgres plan & oracle equivalence contract for ``range=since_start`` pushdown.

Drives real PostgreSQL query planning (`EXPLAIN (FORMAT JSON)`) and the full
``get_event_odds_history_cached`` route against production index shapes (including
dense minute-aligned timestamps across multiple events, WITHOUT adding any new
`(event_id, captured_at)` index).

Runs on ``DELAY_CONTRACT_DATABASE_URL`` (CI ``database-integration`` ``isolated`` group).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.routes import events as events_route
from app.routes.events import (
    EVENT_HISTORY_IN_WINDOW_SNAPSHOT_CAP,
    EVENT_HISTORY_PRE_WINDOW_SNAPSHOT_CAP,
    EVENT_HISTORY_RANGE_SINCE_START,
    _build_odds_boundary_query_pg,
    _build_odds_since_start_combined_query_pg,
    _build_odds_split_budget_combined_query_pg,
    _build_odds_window_query_pg,
    _build_win_prob_since_start_combined_query_pg,
    _build_win_prob_since_start_queries_pg,
    get_event_odds_history_cached,
)
from app.utils import event_history_cache as ehc
from app.utils.newest_book_price import newest_book_price_query, newest_book_rows_query

DB_URL = os.environ.get("DELAY_CONTRACT_DATABASE_URL")
UTC = timezone.utc

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set DELAY_CONTRACT_DATABASE_URL to run the #13606 real-Postgres "
            "history pushdown contract (CI `isolated` group provides one)"
        ),
    ),
]

_WANTED_TABLES = {
    "sports",
    "teams",
    "venues",
    "events",
    "odds_snapshots",
    "score_snapshots",
    "espn_snapshots",
    "win_prob_snapshots",
    "scoring_plays",
    "futures_markets",
    "futures_outcomes",
    "futures_odds_snapshots",
    "game_moments",
}

_EQUIVALENCE_KEYS = (
    "history",
    "bookmaker_history",
    "win_prob_history",
    "win_prob_sources",
    "aggregate_line",
    "espn_history",
    "score_history",
    "period_markers",
    "time_domain",
    "pre_window_omitted",
    "points",
    "bookmaker_count",
    "on_demand_backfill",
)


def _walk_plan_nodes(node: dict):
    yield node
    for child in node.get("Plans", ()):
        yield from _walk_plan_nodes(child)


async def _engine_with_tables():
    import app.models.models  # noqa: F401
    from app.services.database import Base

    engine = create_async_engine(DB_URL)
    wanted = [t for t in Base.metadata.sorted_tables if t.name in _WANTED_TABLES]
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        for table in reversed(wanted):
            await conn.execute(text(f'DROP TABLE IF EXISTS "{table.name}" CASCADE'))
        await conn.run_sync(Base.metadata.create_all, tables=wanted)
        # Ensure exact production indexes exist (and NO (event_id, captured_at) index),
        # INCLUDING the dangerous single-column captured_at indexes that must NOT be chosen.
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_winprob_event_source "
                "ON win_prob_snapshots (event_id, source)"
            )
        )
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_winprob_captured "
                "ON win_prob_snapshots (captured_at)"
            )
        )
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_winprob_event_source_captured "
                "ON win_prob_snapshots (event_id, source, captured_at)"
            )
        )
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_odds_snap_evt_bk_time "
                "ON odds_snapshots (event_id, bookmaker, captured_at)"
            )
        )
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_odds_snapshots_captured_at "
                "ON odds_snapshots (captured_at)"
            )
        )
    return engine


async def _seed_fixture_db(engine):
    """Seed five realistic events + dense shared-minute background rows."""
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    kickoff = now - timedelta(hours=10)
    completed = kickoff + timedelta(hours=3, minutes=10)

    async with engine.begin() as conn:
        await conn.execute(
            text(
                'INSERT INTO sports (id, key, name, "group", active) VALUES '
                "(1, 'americanfootball_nfl', 'NFL', 'American Football', true), "
                "(2, 'basketball_nba', 'NBA', 'Basketball', true)"
            )
        )

        # Background events sharing minute-aligned timestamps so planner MCV stats are realistic
        for i in range(1, 151):
            await conn.execute(
                text(
                    "INSERT INTO events (id, sport_id, home_team_name, away_team_name, commence_time, "
                    "status, commence_time_source, completed_at, win_probability_sources, box_score_data) "
                    "VALUES (:id, 1, :h, :a, :ct, 'completed', 'espn', :comp, '{}'::jsonb, '{}'::jsonb)"
                ),
                {
                    "id": 9000 + i,
                    "h": f"BG Home {i}",
                    "a": f"BG Away {i}",
                    "ct": kickoff,
                    "comp": completed,
                },
            )

        wps_final = json.dumps(
            {
                "betting": {"prob": 0.68, "updated_at": completed.isoformat()},
                "kalshi": {"prob": 0.70, "updated_at": completed.isoformat()},
                "espn": {"prob": 0.69, "updated_at": completed.isoformat()},
            }
        )
        box_scores = json.dumps(
            {
                "scoring_plays": [
                    {
                        "period": "Q1",
                        "clock": "09:30",
                        "home_score": 7,
                        "away_score": 0,
                        "text": "Touchdown",
                    }
                ]
            }
        )

        # Event 1360601: normal finished NFL game (<3000 pre-kickoff odds, cross-kickoff carry-forward & #9111 candle)
        await conn.execute(
            text(
                "INSERT INTO events (id, sport_id, external_id, espn_id, home_team_name, away_team_name, "
                "commence_time, status, commence_time_source, home_score, away_score, completed_at, "
                "win_probability_sources, box_score_data) "
                "VALUES (1360601, 1, 'ext_1', 'espn_1', 'San Francisco 49ers', 'Minnesota Vikings', "
                ":ct, 'completed', 'espn', 27, 20, :comp, CAST(:wps AS jsonb), CAST(:box AS jsonb))"
            ),
            {"ct": kickoff, "comp": completed, "wps": wps_final, "box": box_scores},
        )
        # Event 1360602: has an 'espn' win_prob source that stopped BEFORE kickoff - 25m
        await conn.execute(
            text(
                "INSERT INTO events (id, sport_id, external_id, espn_id, home_team_name, away_team_name, "
                "commence_time, status, commence_time_source, home_score, away_score, completed_at, "
                "win_probability_sources, box_score_data) "
                "VALUES (1360602, 2, 'ext_2', 'espn_2', 'Golden State Warriors', 'Boston Celtics', "
                ":ct, 'completed', 'espn', 112, 106, :comp, CAST(:wps AS jsonb), '{}'::jsonb)"
            ),
            {"ct": kickoff, "comp": completed, "wps": wps_final},
        )
        # Event 1360603: zero post-kickoff data anywhere (and no score -> no synthetic final point -> hasPostStartData == False -> fail open)
        await conn.execute(
            text(
                "INSERT INTO events (id, sport_id, external_id, home_team_name, away_team_name, "
                "commence_time, status, commence_time_source, home_score, away_score, completed_at, "
                "win_probability_sources, box_score_data) "
                "VALUES (1360603, 1, 'ext_3', 'Kansas City Chiefs', 'Buffalo Bills', "
                ":ct, 'completed', 'odds_api', NULL, NULL, :comp, '{}'::jsonb, '{}'::jsonb)"
            ),
            {"ct": kickoff, "comp": completed},
        )
        # Event 1360604: pre-kickoff rich (140 kalshi points) + thin in-game (12 kalshi points) -> no backfill trigger
        await conn.execute(
            text(
                "INSERT INTO events (id, sport_id, external_id, home_team_name, away_team_name, "
                "commence_time, status, commence_time_source, home_score, away_score, completed_at, "
                "win_probability_sources, box_score_data) "
                "VALUES (1360604, 2, 'ext_4', 'Miami Heat', 'New York Knicks', "
                ":ct, 'completed', 'espn', 104, 99, :comp, CAST(:wps AS jsonb), '{}'::jsonb)"
            ),
            {"ct": kickoff, "comp": completed, "wps": wps_final},
        )
        await conn.execute(
            text(
                "INSERT INTO futures_markets (id, source, external_id, sport_id, event_id, name, category, "
                "mutually_exclusive, status, created_at) "
                "VALUES (77001, 'kalshi', 'KXNBA-TEST', 2, 1360604, 'Heat vs Knicks', 'winner', true, 'closed', :created)"
            ),
            {"created": kickoff - timedelta(days=5)},
        )

        # Shared minute-aligned background rows across 150 events (both pre-lookback and in-game)
        await conn.execute(
            text(
                """
                INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, away_win_probability, reading_count)
                SELECT 9001 + (g % 150),
                       CASE WHEN g % 2 = 0 THEN 'kalshi' ELSE 'polymarket' END,
                       CAST(:ts AS timestamptz) + ((g / 150) * interval '10 minutes'),
                       0.50, 0.50, 1
                FROM generate_series(0, 2999) g
            """
            ),
            {"ts": kickoff - timedelta(hours=3)},
        )
        await conn.execute(
            text(
                """
                INSERT INTO odds_snapshots (event_id, bookmaker, captured_at, home_win_probability, away_win_probability, reading_count)
                SELECT 9001 + (g % 150),
                       (ARRAY['draftkings','fanduel','betmgm','caesars'])[1 + (g % 4)],
                       CAST(:ts AS timestamptz) + ((g / 150) * interval '15 minutes'),
                       0.52, 0.48, 1
                FROM generate_series(0, 2399) g
            """
            ),
            {"ts": kickoff - timedelta(hours=4)},
        )

        # Event 1360601: rich pre-kickoff + 25m lookback + in-game + coherent/incoherent scores + #9111 candle
        for b_idx, bk in enumerate(
            ("draftkings", "fanduel", "betmgm", "caesars", "betrivers")
        ):
            for step in range(30):
                ts = kickoff - timedelta(hours=48) + timedelta(minutes=step * 90)
                await conn.execute(
                    text(
                        "INSERT INTO odds_snapshots (event_id, bookmaker, captured_at, home_moneyline, away_moneyline, "
                        "home_win_probability, away_win_probability, projected_home_score, projected_away_score, "
                        "reading_count, valid_until) "
                        "VALUES (1360601, :bk, :ts, -135, 115, :hp, :ap, 24.5, 20.5, 1, :vu)"
                    ),
                    {
                        "bk": bk,
                        "ts": ts,
                        "hp": round(0.55 + (step % 5) * 0.01, 4),
                        "ap": round(0.45 - (step % 5) * 0.01, 4),
                        "vu": ts + timedelta(minutes=90),
                    },
                )
            for m in range(0, 180, 5):
                ts = kickoff + timedelta(minutes=m)
                hp = round(0.56 + (m / 180.0) * 0.25 - (b_idx * 0.01), 4)
                await conn.execute(
                    text(
                        "INSERT INTO odds_snapshots (event_id, bookmaker, captured_at, home_moneyline, away_moneyline, "
                        "home_win_probability, away_win_probability, projected_home_score, projected_away_score, reading_count) "
                        "VALUES (1360601, :bk, :ts, -145, 125, :hp, :ap, :phs, :pas, 1)"
                    ),
                    {
                        "bk": bk,
                        "ts": ts,
                        "hp": hp,
                        "ap": round(1.0 - hp, 4),
                        # Include an incoherent score on betrivers minute 0 to prove hoisted refusal matches
                        "phs": 17.0 if (bk == "betrivers" and m == 0) else 27.0,
                        "pas": 24.0 if (bk == "betrivers" and m == 0) else 20.0,
                    },
                )

        # Event 1360601 win_prob_snapshots: old pre-kickoff, 25m lookback carry-forward, #9111 candle, in-game
        await conn.execute(
            text(
                "INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, away_win_probability, game_state, reading_count) "
                "VALUES "
                "(1360601, 'kalshi', :old_k, 0.54, 0.46, '{\"poll_type\":\"live_fast\"}', 1), "
                "(1360601, 'kalshi', :lb_live, 0.57, 0.43, '{\"poll_type\":\"ws_fast_lane\"}', 1), "
                "(1360601, 'kalshi', :candle, 0.41, 0.59, '{\"poll_type\":\"history_backfill\"}', 1), "
                '(1360601, \'kalshi\', :in_live, 0.62, 0.38, \'{"period":"Q1","poll_type":"ws_fast_lane"}\', 1), '
                "(1360601, 'espn', :old_k, 0.55, 0.45, '{}', 1), "
                "(1360601, 'espn', :in_espn, 0.66, 0.34, '{\"period\":\"Q2\"}', 1)"
            ),
            {
                "old_k": kickoff - timedelta(hours=3),
                "lb_live": kickoff - timedelta(minutes=6),
                "candle": kickoff + timedelta(minutes=1),
                "in_live": kickoff + timedelta(minutes=5),
                "in_espn": kickoff + timedelta(minutes=40),
            },
        )
        await conn.execute(
            text(
                "INSERT INTO espn_snapshots (event_id, captured_at, home_win_probability, away_win_probability, home_score, away_score, game_clock, period) "
                "VALUES (1360601, :t1, 0.60, 0.40, 7, 0, '09:30', 'Q1')"
            ),
            {"t1": kickoff + timedelta(minutes=12)},
        )

        # Event 1360602: espn exists ONLY at -2h (pre-lookback), kalshi spans in-game
        await conn.execute(
            text(
                "INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, away_win_probability, reading_count) "
                "VALUES "
                "(1360602, 'espn', :pre_only, 0.53, 0.47, 1), "
                "(1360602, 'kalshi', :pre_only, 0.52, 0.48, 1), "
                "(1360602, 'kalshi', :g1, 0.60, 0.40, 1), "
                "(1360602, 'kalshi', :g2, 0.72, 0.28, 1)"
            ),
            {
                "pre_only": kickoff - timedelta(hours=2),
                "g1": kickoff + timedelta(minutes=15),
                "g2": kickoff + timedelta(minutes=90),
            },
        )

        # Event 1360603: ONLY pre-kickoff odds & win_prob (zero post-kickoff rows)
        for step in range(5):
            ts = kickoff - timedelta(hours=10 - step)
            await conn.execute(
                text(
                    "INSERT INTO odds_snapshots (event_id, bookmaker, captured_at, home_win_probability, away_win_probability, reading_count) "
                    "VALUES (1360603, 'draftkings', :ts, :hp, :ap, 1)"
                ),
                {"ts": ts, "hp": 0.51 + step * 0.01, "ap": 0.49 - step * 0.01},
            )
            await conn.execute(
                text(
                    "INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, away_win_probability, reading_count) "
                    "VALUES (1360603, 'kalshi', :ts, :hp, :ap, 1)"
                ),
                {"ts": ts, "hp": 0.52 + step * 0.01, "ap": 0.48 - step * 0.01},
            )

        # Event 1360604: 140 pre-kickoff kalshi rows + 12 in-game kalshi rows (total 152 >= 120)
        await conn.execute(
            text(
                """
                INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, away_win_probability, reading_count)
                SELECT 1360604, 'kalshi', CAST(:ts AS timestamptz) + (g * interval '15 minutes'), 0.55, 0.45, 1
                FROM generate_series(0, 139) g
            """
            ),
            {"ts": kickoff - timedelta(days=3)},
        )
        await conn.execute(
            text(
                """
                INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, away_win_probability, reading_count)
                SELECT 1360604, 'kalshi', CAST(:ts AS timestamptz) + (g * interval '10 minutes'), 0.65, 0.35, 1
                FROM generate_series(0, 11) g
            """
            ),
            {"ts": kickoff + timedelta(minutes=5)},
        )

    async with engine.connect() as conn:
        ac = await conn.execution_options(isolation_level="AUTOCOMMIT")
        await ac.execute(text("VACUUM ANALYZE"))

    return kickoff, completed


@pytest.fixture
async def pg_seeded():
    engine = await _engine_with_tables()
    try:
        kickoff, completed = await _seed_fixture_db(engine)
        yield engine, kickoff, completed
    finally:
        await engine.dispose()


async def _fetch_history_payload(maker, event_id: int, chart_range: str) -> dict:
    ehc._reset_for_tests()
    async with maker() as db:
        resp = await get_event_odds_history_cached(
            event_id,
            hours=48,
            chart_range=chart_range,
            response=None,
            db=db,
            fresh=False,
        )
    return json.loads(resp.body)


async def test_explain_uses_composite_indexes_and_avoids_captured_at_traps(pg_seeded):
    engine, kickoff, completed = pg_seeded
    end_cap = completed + timedelta(minutes=30)

    wp_in, wp_bd = _build_win_prob_since_start_queries_pg(
        1360601, window_start=kickoff, end_cap=end_cap
    )
    odds_win = _build_odds_window_query_pg(
        1360601,
        lower_bound=kickoff,
        upper_le=end_cap,
        limit=EVENT_HISTORY_IN_WINDOW_SNAPSHOT_CAP,
    )
    odds_bd = _build_odds_boundary_query_pg(1360601, before=kickoff, end_cap=end_cap)
    wp_combined = _build_win_prob_since_start_combined_query_pg(
        1360601, window_start=kickoff, end_cap=end_cap
    )
    odds_combined = _build_odds_since_start_combined_query_pg(
        1360601,
        window_start=kickoff,
        end_cap=end_cap,
        limit=EVENT_HISTORY_IN_WINDOW_SNAPSHOT_CAP,
    )
    odds_split_combined = _build_odds_split_budget_combined_query_pg(
        1360601,
        split_at=kickoff,
        end_cap=end_cap,
        pre_limit=EVENT_HISTORY_PRE_WINDOW_SNAPSHOT_CAP,
        in_limit=EVENT_HISTORY_IN_WINDOW_SNAPSHOT_CAP,
    )
    wp_window = events_route._build_win_prob_window_query_pg(
        1360601, lower_bound=kickoff - timedelta(hours=24), upper_le=end_cap
    )
    odds_live_split = _build_odds_split_budget_combined_query_pg(
        1360601,
        split_at=kickoff,
        pre_limit=EVENT_HISTORY_PRE_WINDOW_SNAPSHOT_CAP,
        in_limit=EVENT_HISTORY_IN_WINDOW_SNAPSHOT_CAP,
        pre_extra_filter=(
            (events_route.OddsSnapshot.valid_until >= kickoff)
            | (events_route.OddsSnapshot.valid_until.is_(None))
        ),
    )

    statements = [
        (
            "wp_in",
            wp_in,
            {"ix_winprob_event_source", "ix_winprob_event_source_captured"},
        ),
        (
            "wp_boundary",
            wp_bd,
            {"ix_winprob_event_source", "ix_winprob_event_source_captured"},
        ),
        (
            "wp_since_start_combined",
            wp_combined,
            {"ix_winprob_event_source", "ix_winprob_event_source_captured"},
        ),
        (
            "odds_window",
            odds_win,
            {"ix_odds_snap_evt_bk_time", "ix_odds_snapshots_event_bookmaker_captured"},
        ),
        (
            "odds_boundary",
            odds_bd,
            {"ix_odds_snap_evt_bk_time", "ix_odds_snapshots_event_bookmaker_captured"},
        ),
        (
            "odds_since_start_combined",
            odds_combined,
            {"ix_odds_snap_evt_bk_time", "ix_odds_snapshots_event_bookmaker_captured"},
        ),
        (
            "odds_split_budget_combined",
            odds_split_combined,
            {"ix_odds_snap_evt_bk_time", "ix_odds_snapshots_event_bookmaker_captured"},
        ),
        (
            "wp_window_pg",
            wp_window,
            {"ix_winprob_event_source", "ix_winprob_event_source_captured"},
        ),
        (
            "odds_live_split_pg",
            odds_live_split,
            {"ix_odds_snap_evt_bk_time", "ix_odds_snapshots_event_bookmaker_captured"},
        ),
    ]

    async with engine.connect() as conn:
        for label, stmt, allowed_indexes in statements:
            compiled = stmt.compile(
                dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
            )
            res = await conn.exec_driver_sql("EXPLAIN (FORMAT JSON) " + str(compiled))
            plan_root = res.scalar_one()[0]["Plan"]
            nodes = list(_walk_plan_nodes(plan_root))

            seq_scans = [
                n.get("Relation Name")
                for n in nodes
                if n.get("Node Type") == "Seq Scan"
                and n.get("Relation Name") in ("win_prob_snapshots", "odds_snapshots")
            ]
            assert not seq_scans, f"{label} regressed to Seq Scan: {seq_scans}"

            indexes = {n.get("Index Name") for n in nodes if n.get("Index Name")}
            assert (
                "ix_winprob_captured" not in indexes
            ), f"{label} hit ix_winprob_captured: {indexes}"
            assert (
                "ix_odds_snapshots_captured_at" not in indexes
            ), f"{label} hit ix_odds_snapshots_captured_at: {indexes}"
            assert (
                indexes & allowed_indexes
            ), f"{label} did not use composite index: {indexes}"

    # #14141: a game no sportsbook has priced, asked for its newest price while the statistics
    # overrate how many rows a game has. The plain question walks the whole table by time.
    snap = events_route.OddsSnapshot
    game = 999_999_999
    plain = (
        select(snap.home_win_probability)
        .where(snap.event_id == game, snap.home_win_probability.isnot(None))
        .order_by(snap.captured_at.desc())
        .limit(1)
    )
    async with engine.connect() as conn:
        await conn.exec_driver_sql(
            "ALTER TABLE odds_snapshots ALTER COLUMN event_id SET (n_distinct = 1)"
        )
        await conn.exec_driver_sql("ANALYZE odds_snapshots")
        await conn.exec_driver_sql("SET LOCAL plan_cache_mode = force_generic_plan")
        used: dict[str, set[str]] = {}
        for label, stmt in (
            ("plain", plain),
            ("price", newest_book_price_query(game)),
            ("rows", newest_book_rows_query(game, limit=10)),
        ):
            sql = str(
                stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
            ).replace(str(game), "$1")
            await conn.exec_driver_sql(f"PREPARE newest_{label} (int) AS {sql}")
            res = await conn.exec_driver_sql(f"EXPLAIN (FORMAT JSON) EXECUTE newest_{label} ({game})")
            nodes = list(_walk_plan_nodes(res.scalar_one()[0]["Plan"]))
            used[label] = {n["Index Name"] for n in nodes if n.get("Index Name")}
        await conn.rollback()
    assert "ix_odds_snapshots_captured_at" in used["plain"], used  # the trap was really set
    for label in ("price", "rows"):
        assert used[label], used
        assert "ix_odds_snapshots_captured_at" not in used[label], used


async def test_since_start_pushdown_matches_full_oracle_on_normal_game(
    pg_seeded, monkeypatch
):
    engine, _, _ = pg_seeded
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    pushed = await _fetch_history_payload(
        maker, 1360601, EVENT_HISTORY_RANGE_SINCE_START
    )
    monkeypatch.setattr(events_route, "_is_postgresql_session", lambda db: False)
    oracle = await _fetch_history_payload(
        maker, 1360601, EVENT_HISTORY_RANGE_SINCE_START
    )

    assert pushed["pre_window_omitted"] is True
    for key in _EQUIVALENCE_KEYS:
        assert pushed[key] == oracle[key], f"Mismatch on key {key}"


async def test_since_start_pushdown_preserves_pre_only_source_and_fails_open(
    pg_seeded, monkeypatch
):
    engine, _, _ = pg_seeded
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    # Event 1360602: espn had pre-kickoff-only readings, kalshi had in-game readings
    pushed_pre_src = await _fetch_history_payload(
        maker, 1360602, EVENT_HISTORY_RANGE_SINCE_START
    )
    # Event 1360603: hasPostStartData == False -> must fail open cleanly with full pre-kickoff journey
    pushed_no_post = await _fetch_history_payload(
        maker, 1360603, EVENT_HISTORY_RANGE_SINCE_START
    )

    monkeypatch.setattr(events_route, "_is_postgresql_session", lambda db: False)
    oracle_pre_src = await _fetch_history_payload(
        maker, 1360602, EVENT_HISTORY_RANGE_SINCE_START
    )
    oracle_no_post = await _fetch_history_payload(
        maker, 1360603, EVENT_HISTORY_RANGE_SINCE_START
    )

    assert "espn" in pushed_pre_src["win_prob_history"]
    assert pushed_pre_src["win_prob_history"]["espn"] == []
    assert pushed_pre_src["win_prob_sources"]["espn"]["snapshot_count"] == 0
    for key in _EQUIVALENCE_KEYS:
        assert pushed_pre_src[key] == oracle_pre_src[key], f"1360602 mismatch on {key}"

    assert pushed_no_post["pre_window_omitted"] is False
    assert pushed_no_post["points"] == 5
    for key in _EQUIVALENCE_KEYS:
        assert pushed_no_post[key] == oracle_no_post[key], f"1360603 mismatch on {key}"


async def test_since_start_pushdown_does_not_false_trigger_on_demand_backfill(
    pg_seeded, monkeypatch
):
    engine, _, _ = pg_seeded
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    # Event 1360604 has 140 pre-kickoff kalshi rows and only 12 in-game kalshi rows.
    # Both pushdown and oracle must see total >= THIN_MAX_EXPECTED_POINTS (120) and return None.
    pushed = await _fetch_history_payload(
        maker, 1360604, EVENT_HISTORY_RANGE_SINCE_START
    )
    monkeypatch.setattr(events_route, "_is_postgresql_session", lambda db: False)
    oracle = await _fetch_history_payload(
        maker, 1360604, EVENT_HISTORY_RANGE_SINCE_START
    )

    assert pushed["on_demand_backfill"] is None
    assert oracle["on_demand_backfill"] is None
    for key in _EQUIVALENCE_KEYS:
        assert pushed[key] == oracle[key], f"1360604 mismatch on {key}"


async def test_snapshots_with_split_budget_pg_matches_range_all_oracle(
    pg_seeded, monkeypatch
):
    engine, kickoff, completed = pg_seeded
    end_cap = completed + timedelta(minutes=30)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    pushed_all = await _fetch_history_payload(maker, 1360601, "all")
    with monkeypatch.context() as mp:
        mp.setattr(events_route, "_is_postgresql_session", lambda db: False)
        oracle_all = await _fetch_history_payload(maker, 1360601, "all")

    assert pushed_all["pre_window_omitted"] is False
    assert pushed_all["snapshot_count"] == oracle_all["snapshot_count"]
    for key in _EQUIVALENCE_KEYS:
        assert pushed_all[key] == oracle_all[key], f"range=all mismatch on {key}"

    # Global multi-bookmaker cap check (must keep exact pre/in caps across 5 bookmakers).
    async with maker() as db:
        bd_rows = (
            await db.execute(
                _build_odds_boundary_query_pg(
                    1360601, before=kickoff, end_cap=end_cap
                )
            )
        ).scalars().all()
        win_rows = (
            await db.execute(
                _build_odds_window_query_pg(
                    1360601, lower_bound=kickoff, upper_le=end_cap, limit=5
                )
            )
        ).scalars().all()
        comb_since_rows = (
            await db.execute(
                _build_odds_since_start_combined_query_pg(
                    1360601, window_start=kickoff, end_cap=end_cap, limit=5
                )
            )
        ).scalars().all()

        assert len(win_rows) == 5
        assert len(comb_since_rows) == len(bd_rows) + 5
        assert {r.id for r in comb_since_rows} == {r.id for r in bd_rows + win_rows}

        pre_rows = (
            await db.execute(
                _build_odds_window_query_pg(
                    1360601, upper_lt=kickoff, upper_le=end_cap, limit=5
                )
            )
        ).scalars().all()
        in_rows = (
            await db.execute(
                _build_odds_window_query_pg(
                    1360601, lower_bound=kickoff, upper_le=end_cap, limit=7
                )
            )
        ).scalars().all()
        comb_split_rows = (
            await db.execute(
                _build_odds_split_budget_combined_query_pg(
                    1360601, split_at=kickoff, end_cap=end_cap, pre_limit=5, in_limit=7
                )
            )
        ).scalars().all()

        assert len(pre_rows) == 5
        assert len(in_rows) == 7
        assert len(comb_split_rows) == 12
        assert {r.id for r in comb_split_rows} == {r.id for r in pre_rows + in_rows}

    monkeypatch.setattr(events_route, "EVENT_HISTORY_IN_WINDOW_SNAPSHOT_CAP", 5)
    monkeypatch.setattr(events_route, "EVENT_HISTORY_PRE_WINDOW_SNAPSHOT_CAP", 5)
    async with maker() as db:
        e2e_since = await events_route._read_odds_since_start_pg(
            db, 1360601, window_start=kickoff, end_cap=end_cap
        )
    assert len(e2e_since) == len(bd_rows) + 5
    assert {r.id for r in e2e_since} == {r.id for r in bd_rows + win_rows}
    await _assert_live_scheduled_pushdown_matches_oracle(pg_seeded, monkeypatch)
    await _assert_live_since_start_pushdown_matches_oracle(pg_seeded, monkeypatch)


async def _assert_live_scheduled_pushdown_matches_oracle(
    pg_seeded, monkeypatch
):
    """Scheduled/live history pushdown matches non-PG oracle with valid_until carry-forward."""
    engine, kickoff, _ = pg_seeded
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    now_dt = kickoff + timedelta(hours=10)
    cutoff_approx = now_dt - timedelta(hours=48)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO events (id, sport_id, external_id, home_team_name, away_team_name, "
                "commence_time, status, commence_time_source, win_probability_sources, box_score_data) "
                "VALUES (1360605, 1, 'ext_5', 'Seattle Seahawks', 'Arizona Cardinals', "
                ":ct, 'scheduled', 'espn', '{}'::jsonb, '{}'::jsonb)"
            ),
            {"ct": now_dt + timedelta(hours=4)},
        )
        await conn.execute(
            text(
                "INSERT INTO odds_snapshots (event_id, bookmaker, captured_at, home_win_probability, "
                "away_win_probability, reading_count, valid_until) VALUES "
                "(1360605, 'draftkings', :old_t, 0.60, 0.40, 1, :old_vu), "
                "(1360605, 'draftkings', :carry_t, 0.62, 0.38, 1, :carry_vu), "
                "(1360605, 'fanduel', :in_t, 0.63, 0.37, 1, NULL)"
            ),
            {
                "old_t": cutoff_approx - timedelta(hours=10),
                "old_vu": cutoff_approx - timedelta(hours=8),
                "carry_t": cutoff_approx - timedelta(hours=3),
                "carry_vu": cutoff_approx + timedelta(hours=2),
                "in_t": now_dt - timedelta(hours=6),
            },
        )
        await conn.execute(
            text(
                "INSERT INTO futures_markets (id, source, external_id, sport_id, event_id, name, category, "
                "mutually_exclusive, status, created_at) "
                "VALUES (77005, 'kalshi', 'KXNFL-1360605', 1, 1360605, 'Seahawks vs Cardinals', 'winner', true, 'open', :created)"
            ),
            {"created": cutoff_approx - timedelta(days=2)},
        )
        await conn.execute(
            text(
                "INSERT INTO futures_outcomes (id, market_id, external_id, name, current_probability) "
                "VALUES (88005, 77005, 'ext_88005', 'Seahawks', 0.65)"
            )
        )
        await conn.execute(
            text(
                "INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, "
                "away_win_probability, reading_count) VALUES "
                "(1360605, 'kalshi', :old_t, 0.60, 0.40, 1), "
                "(1360605, 'kalshi', :in_t1, 0.64, 0.36, 1), "
                "(1360605, 'kalshi', :in_t2, 0.65, 0.35, 1)"
            ),
            {
                "old_t": cutoff_approx - timedelta(hours=5),
                "in_t1": now_dt - timedelta(hours=6),
                "in_t2": now_dt - timedelta(hours=5),
            },
        )

    pushed = await _fetch_history_payload(
        maker, 1360605, EVENT_HISTORY_RANGE_SINCE_START
    )
    pushed_all = await _fetch_history_payload(maker, 1360605, "all")
    monkeypatch.setattr(events_route, "_is_postgresql_session", lambda db: False)
    oracle = await _fetch_history_payload(
        maker, 1360605, EVENT_HISTORY_RANGE_SINCE_START
    )
    oracle_all = await _fetch_history_payload(maker, 1360605, "all")

    assert pushed["snapshot_count"] == 2
    assert len(pushed["win_prob_history"]["kalshi"]) == 2
    # #16831: All, by name, also reads the two rows older than the 48 hours.
    assert pushed_all["snapshot_count"] == 3
    assert len(pushed_all["win_prob_history"]["kalshi"]) == 3
    for got, want in ((pushed, oracle), (pushed_all, oracle_all)):
        for key in _EQUIVALENCE_KEYS:
            if key == "time_domain":
                assert got[key]["start"] == want[key]["start"]
                assert got[key]["is_live"] == want[key]["is_live"]
            else:
                assert got[key] == want[key], f"1360605 mismatch on {key}"


def _frozen_clock(at: datetime):
    """Pin ``events_route.datetime.now()`` to one instant across reads."""

    class _AcceptsRealDatetimes(type(datetime)):
        def __instancecheck__(cls, obj):
            return isinstance(obj, datetime)

    class _Frozen(datetime, metaclass=_AcceptsRealDatetimes):
        @classmethod
        def now(cls, tz=None):
            return at if tz is None else at.astimezone(tz)

        @classmethod
        def utcnow(cls):
            return at.astimezone(UTC).replace(tzinfo=None)

    return _Frozen


async def _assert_live_since_start_pushdown_matches_oracle(
    pg_seeded, monkeypatch
):
    """#16718: live since_start pushdown matches non-PG oracle and fresh=True at 6/24/48/168h."""
    from app.tasks import event_chart_backfill as ecb

    engine, _, _ = pg_seeded
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    kickoff = (datetime.now(UTC) - timedelta(hours=2)).replace(second=0, microsecond=0)
    now_dt = kickoff + timedelta(hours=2, seconds=30)

    # Fixture 1360606: 118 post-kickoff kalshi rows + 1 row 120h pre-kickoff + expired/valid carry odds.
    # Fixture 1360607: 140 pre-kickoff kalshi rows + 12 in-game rows.
    # Fixture 1360608: covered-candle case (23 in-game + 2 live pregame + 1 covered candle -> 25 eligible -> enqueue=True at 6/24/48/168h).
    # Fixture 1360609: ordinary-reading control (23 in-game + 3 live pregame -> 26 eligible -> enqueue=True at 6h, False at 24/48/168h).
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO events (id, sport_id, external_id, home_team_name, away_team_name, "
                "commence_time, status, commence_time_source, completed_at, "
                "win_probability_sources, box_score_data) "
                "VALUES (1360606, 2, 'ext_6', 'Miami Heat', 'New York Knicks', "
                ":ct, 'live', 'espn', NULL, '{}'::jsonb, '{}'::jsonb)"
            ),
            {"ct": kickoff},
        )
        await conn.execute(
            text(
                "INSERT INTO futures_markets (id, source, external_id, sport_id, event_id, name, category, "
                "mutually_exclusive, status, created_at) "
                "VALUES (77006, 'kalshi', 'KXNBA-1360606', 2, 1360606, 'Heat vs Knicks', 'winner', true, 'open', :created)"
            ),
            {"created": kickoff - timedelta(hours=125)},
        )
        await conn.execute(
            text(
                "INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, "
                "away_win_probability, reading_count) VALUES "
                "(1360606, 'kalshi', :old_t, 0.50, 0.50, 1)"
            ),
            {"old_t": kickoff - timedelta(hours=120)},
        )
        await conn.execute(
            text(
                """
                INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, away_win_probability, reading_count)
                SELECT 1360606, 'kalshi',
                       CAST(:ct AS timestamptz) + (g * interval '1 minute'),
                       0.52, 0.48, 1
                FROM generate_series(1, 118) g
                """
            ),
            {"ct": kickoff},
        )
        await conn.execute(
            text(
                "INSERT INTO odds_snapshots (event_id, bookmaker, captured_at, home_win_probability, "
                "away_win_probability, reading_count, valid_until) VALUES "
                "(1360606, 'draftkings', :exp_t, 0.49, 0.51, 1, :exp_vu), "
                "(1360606, 'fanduel', :carry_t, 0.53, 0.47, 1, :carry_vu)"
            ),
            {
                "exp_t": kickoff - timedelta(hours=120),
                "exp_vu": kickoff - timedelta(hours=118),
                "carry_t": kickoff - timedelta(hours=120),
                "carry_vu": kickoff + timedelta(minutes=30),
            },
        )
        await conn.execute(
            text(
                "INSERT INTO events (id, sport_id, external_id, home_team_name, away_team_name, "
                "commence_time, status, commence_time_source, completed_at, "
                "win_probability_sources, box_score_data) "
                "VALUES (1360607, 2, 'ext_7', 'Miami Heat', 'New York Knicks', "
                ":ct, 'live', 'espn', NULL, '{}'::jsonb, '{}'::jsonb)"
            ),
            {"ct": kickoff},
        )
        await conn.execute(
            text(
                "INSERT INTO futures_markets (id, source, external_id, sport_id, event_id, name, category, "
                "mutually_exclusive, status, created_at) "
                "VALUES (77007, 'kalshi', 'KXNBA-1360607', 2, 1360607, 'Heat vs Knicks', 'winner', true, 'open', :created)"
            ),
            {"created": kickoff - timedelta(days=6)},
        )
        await conn.execute(
            text(
                """
                INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, away_win_probability, reading_count)
                SELECT 1360607, 'kalshi',
                       CAST(:ct AS timestamptz) - interval '120 hours' + (g * interval '1 minute'),
                       0.50, 0.50, 1
                FROM generate_series(0, 139) g
                """
            ),
            {"ct": kickoff},
        )
        await conn.execute(
            text(
                """
                INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, away_win_probability, reading_count)
                SELECT 1360607, 'kalshi',
                       CAST(:ct AS timestamptz) + (g * interval '5 minutes'),
                       0.54, 0.46, 1
                FROM generate_series(1, 12) g
                """
            ),
            {"ct": kickoff},
        )
        for eid, ext_id, mid, m_ext, mid_state in (
            (
                1360608,
                "ext_8",
                77008,
                "KXNBA-1360608",
                '{"poll_type":"history_backfill","backfill_source":"kalshi_candlesticks"}',
            ),
            (1360609, "ext_9", 77009, "KXNBA-1360609", "{}"),
        ):
            await conn.execute(
                text(
                    "INSERT INTO events (id, sport_id, external_id, home_team_name, away_team_name, "
                    "commence_time, status, commence_time_source, completed_at, "
                    "win_probability_sources, box_score_data) "
                    "VALUES (:eid, 2, :ext_id, 'Miami Heat', 'New York Knicks', "
                    ":ct, 'live', 'espn', NULL, '{}'::jsonb, '{}'::jsonb)"
                ),
                {"eid": eid, "ext_id": ext_id, "ct": kickoff},
            )
            await conn.execute(
                text(
                    "INSERT INTO futures_markets (id, source, external_id, sport_id, event_id, name, category, "
                    "mutually_exclusive, status, created_at) "
                    "VALUES (:mid, 'kalshi', :m_ext, 2, :eid, 'Heat vs Knicks', 'winner', true, 'open', :created)"
                ),
                {"mid": mid, "m_ext": m_ext, "eid": eid, "created": kickoff - timedelta(hours=24)},
            )
            await conn.execute(
                text(
                    "INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, "
                    "away_win_probability, reading_count, game_state) VALUES "
                    "(:eid, 'kalshi', :t1, 0.50, 0.50, 1, '{}'::jsonb), "
                    "(:eid, 'kalshi', :t2, 0.55, 0.45, 1, CAST(:mid_state AS jsonb)), "
                    "(:eid, 'kalshi', :t3, 0.51, 0.49, 1, '{}'::jsonb)"
                ),
                {
                    "eid": eid,
                    "t1": kickoff - timedelta(minutes=600),
                    "t2": kickoff - timedelta(minutes=595),
                    "t3": kickoff - timedelta(minutes=590),
                    "mid_state": mid_state,
                },
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, away_win_probability, reading_count, game_state)
                    SELECT :eid, 'kalshi',
                           CAST(:ct AS timestamptz) + ((g * 5) * interval '1 minute'),
                           0.52, 0.48, 1, '{}'::jsonb
                    FROM generate_series(2, 24) g
                    """
                ),
                {"eid": eid, "ct": kickoff},
            )
        # Fixtures 1360610-1360612 (#16718 Checker 120-point cutoff):
        # Two covered candles at -27m and -24m straddling the -25m lookback boundary,
        # bracketed by ordinary readings at -30m and -20m.
        # - 1360610: in-game minutes 4..120 (117 shown) -> 119 eligible -> enqueue=True
        # - 1360611: in-game minutes 5..120 (116 shown) -> 118 eligible -> enqueue=True
        # - 1360612: in-game minutes 3..120 (118 shown) -> 120 eligible -> enqueue=False
        for eid, ext_id, mid, m_ext, start_min, home_team, away_team in (
            (1360610, "ext_10", 77010, "KXNBA-1360610", 4, "Atlanta Hawks", "Chicago Bulls"),
            (1360611, "ext_11", 77011, "KXNBA-1360611", 5, "Denver Nuggets", "Utah Jazz"),
            (1360612, "ext_12", 77012, "KXNBA-1360612", 3, "Phoenix Suns", "Dallas Mavericks"),
        ):
            await conn.execute(
                text(
                    "INSERT INTO events (id, sport_id, external_id, home_team_name, away_team_name, "
                    "commence_time, status, commence_time_source, completed_at, "
                    "win_probability_sources, box_score_data) "
                    "VALUES (:eid, 2, :ext_id, :home_team, :away_team, "
                    ":ct, 'live', 'espn', NULL, '{}'::jsonb, '{}'::jsonb)"
                ),
                {"eid": eid, "ext_id": ext_id, "home_team": home_team, "away_team": away_team, "ct": kickoff},
            )
            await conn.execute(
                text(
                    "INSERT INTO futures_markets (id, source, external_id, sport_id, event_id, name, category, "
                    "mutually_exclusive, status, created_at) "
                    "VALUES (:mid, 'kalshi', :m_ext, 2, :eid, :m_name, 'winner', true, 'open', :created)"
                ),
                {"mid": mid, "m_ext": m_ext, "eid": eid, "m_name": f"{home_team} vs {away_team}", "created": kickoff - timedelta(hours=120)},
            )
            await conn.execute(
                text(
                    "INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, "
                    "away_win_probability, reading_count, game_state) VALUES "
                    "(:eid, 'kalshi', :t30, 0.50, 0.50, 1, '{}'::jsonb), "
                    "(:eid, 'kalshi', :t27, 0.55, 0.45, 1, CAST(:candle AS jsonb)), "
                    "(:eid, 'kalshi', :t24, 0.54, 0.46, 1, CAST(:candle AS jsonb)), "
                    "(:eid, 'kalshi', :t20, 0.51, 0.49, 1, '{}'::jsonb)"
                ),
                {
                    "eid": eid,
                    "t30": kickoff - timedelta(minutes=30),
                    "t27": kickoff - timedelta(minutes=27),
                    "t24": kickoff - timedelta(minutes=24),
                    "t20": kickoff - timedelta(minutes=20),
                    "candle": '{"poll_type":"history_backfill","backfill_source":"kalshi_candlesticks"}',
                },
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO win_prob_snapshots (event_id, source, captured_at, home_win_probability, away_win_probability, reading_count, game_state)
                    SELECT :eid, 'kalshi',
                           CAST(:ct AS timestamptz) + (g * interval '1 minute'),
                           0.52, 0.48, 1, '{}'::jsonb
                    FROM generate_series(:start_min, 120) g
                    """
                ),
                {"eid": eid, "ct": kickoff, "start_min": start_min},
            )

    async def _stub_plan(
        db,
        event,
        *,
        served_points,
        allow_claim=True,
        prefetched_first_venue_market_at=None,
    ):
        threshold = 26 if event.id in (1360608, 1360609) else ecb.THIN_MAX_EXPECTED_POINTS
        return {
            "enqueue": served_points < threshold,
            "served_points": served_points,
        }

    monkeypatch.setattr(ecb, "plan_on_demand_fill", _stub_plan)
    monkeypatch.setattr(
        "app.tasks.backfill_event_chart_history.apply_async", lambda **kw: None
    )

    async def _fetch(event_id: int, hours: int, *, fresh: bool = False) -> dict:
        ehc._reset_for_tests()
        async with maker() as db:
            resp = await get_event_odds_history_cached(
                event_id,
                hours=hours,
                chart_range=EVENT_HISTORY_RANGE_SINCE_START,
                response=None,
                db=db,
                fresh=fresh,
            )
        return json.loads(resp.body)

    monkeypatch.setattr(events_route, "datetime", _frozen_clock(now_dt))
    for event_id, expected_by_hours in (
        (1360606, {24: (True, 119, True), 48: (True, 119, True), 168: (True, None, False)}),
        (1360607, {24: (False, 12, True), 48: (False, 12, True), 168: (True, None, False)}),
        (1360608, {6: (False, 23, True), 24: (True, 25, True), 48: (True, 25, True), 168: (True, 25, True)}),
        (1360609, {6: (False, 23, True), 24: (True, 26, False), 48: (True, 26, False), 168: (True, 26, False)}),
        (1360610, {6: (True, 119, True), 24: (True, 119, True), 48: (True, 119, True), 168: (True, 119, True)}),
        (1360611, {6: (True, 118, True), 24: (True, 118, True), 48: (True, 118, True), 168: (True, 118, True)}),
        (1360612, {6: (True, 120, False), 24: (True, 120, False), 48: (True, 120, False), 168: (True, 120, False)}),
    ):
        for hours, (exp_omitted, exp_pts, exp_enqueue) in expected_by_hours.items():
            with monkeypatch.context() as mp:
                mp.setattr(events_route, "_is_postgresql_session", lambda db: True)
                pushed = await _fetch(event_id, hours, fresh=False)
                fresh_payload = await _fetch(event_id, hours, fresh=True)
            with monkeypatch.context() as mp:
                mp.setattr(events_route, "_is_postgresql_session", lambda db: False)
                oracle = await _fetch(event_id, hours, fresh=False)

            assert pushed["pre_window_omitted"] == oracle["pre_window_omitted"] == fresh_payload["pre_window_omitted"] is exp_omitted, (event_id, hours)
            if event_id in (1360610, 1360611, 1360612):
                expected_shown = {1360610: 117, 1360611: 116, 1360612: 118}[event_id]
                assert (
                    len(pushed["win_prob_history"]["kalshi"])
                    == len(oracle["win_prob_history"]["kalshi"])
                    == len(fresh_payload["win_prob_history"]["kalshi"])
                    == expected_shown
                ), (event_id, hours)
            if exp_pts is not None:
                assert (
                    pushed["on_demand_backfill"]["served_points"]
                    == oracle["on_demand_backfill"]["served_points"]
                    == fresh_payload["on_demand_backfill"]["served_points"]
                    == exp_pts
                ), (
                    event_id,
                    hours,
                    pushed["on_demand_backfill"]["served_points"],
                    oracle["on_demand_backfill"]["served_points"],
                    fresh_payload["on_demand_backfill"]["served_points"],
                )
            else:
                assert pushed["on_demand_backfill"]["served_points"] >= ecb.THIN_MAX_EXPECTED_POINTS
                assert oracle["on_demand_backfill"]["served_points"] >= ecb.THIN_MAX_EXPECTED_POINTS
                assert fresh_payload["on_demand_backfill"]["served_points"] >= ecb.THIN_MAX_EXPECTED_POINTS
            assert (
                pushed["on_demand_backfill"]["enqueue"]
                == oracle["on_demand_backfill"]["enqueue"]
                == fresh_payload["on_demand_backfill"]["enqueue"]
                is exp_enqueue
            ), (event_id, hours)
            for key in _EQUIVALENCE_KEYS:
                if key == "time_domain":
                    assert pushed[key]["start"] == oracle[key]["start"]
                    assert pushed[key]["is_live"] == oracle[key]["is_live"]
                elif key == "on_demand_backfill":
                    assert pushed[key]["enqueue"] == oracle[key]["enqueue"]
                    assert pushed[key]["enqueue"] == fresh_payload[key]["enqueue"]
                else:
                    assert pushed[key] == oracle[key], f"{event_id} {hours}h oracle mismatch on {key}"
                    assert pushed[key] == fresh_payload[key], f"{event_id} {hours}h fresh mismatch on {key}"
