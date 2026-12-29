"""Regression tests for #16768 (`odds_api_sparsity` confirmation clock, proven duplicates, and sibling context)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid

import pytest

from app.tasks.data_quality_watchdog import CHECKS, _SPARSE_LISTED_GAMES


def _check() -> dict:
    return next(c for c in CHECKS if c["name"] == "odds_api_sparsity")


class TestOddsApiSparsityContract16768:
    def test_uses_confirmed_valid_until_or_captured_at_clock(self):
        check = _check()
        assert "COALESCE(os.valid_until, os.captured_at) > NOW() - INTERVAL '48 hours'" in _SPARSE_LISTED_GAMES
        assert "COALESCE(n.valid_until, n.captured_at) > NOW() - INTERVAL '48 hours'" in check["context_query"]
        assert check["query"] == f"SELECT COUNT(*) {_SPARSE_LISTED_GAMES}"
        assert _SPARSE_LISTED_GAMES in check["context_query"]

    def test_excludes_proven_duplicate_tag_and_reports_sibling_diagnostics(self):
        check = _check()
        assert "provenance:duplicate-of:" in _SPARSE_LISTED_GAMES
        assert "NOT LIKE '%provenance:duplicate-of:%'" in _SPARSE_LISTED_GAMES
        assert "e.external_id ~ '^[0-9a-f]{32}$'" in _SPARSE_LISTED_GAMES
        ctx = check["context_query"]
        for alias in (
            "event_id",
            "league",
            "game",
            "starts",
            "readings_in_48h",
            "has_feed_id",
            "covered_sibling_id",
        ):
            assert f"AS {alias}" in ctx


class TestOddsApiSparsityLocalPostgres16768:
    def test_all_five_sparsity_scenarios_on_local_postgres(self):
        if not shutil.which("psql") or not shutil.which("createdb") or not shutil.which("dropdb"):
            pytest.skip("PostgreSQL CLI tools unavailable")
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("PG") and k != "DATABASE_URL"
        }
        env["PGHOST"] = "127.0.0.1"
        env["PGPORT"] = "5432"
        ready = subprocess.run(["pg_isready", "-h", "127.0.0.1", "-p", "5432"], env=env, capture_output=True)
        if ready.returncode != 0:
            pytest.skip("local PostgreSQL not running on 127.0.0.1:5432")

        db_name = f"tmp_odds_sparse_{uuid.uuid4().hex[:10]}"
        created = False
        try:
            subprocess.run(["createdb", db_name], env=env, check=True, capture_output=True)
            created = True
            check = _check()

            def _psql(sql: str) -> str:
                res = subprocess.run(
                    ["psql", "-q", "-v", "ON_ERROR_STOP=1", "-tA", "-d", db_name, "-c", sql],
                    env=env,
                    check=True,
                    capture_output=True,
                    text=True,
                )
                return res.stdout.strip()

            _psql(
                """
                CREATE TABLE sports (
                    id serial PRIMARY KEY,
                    key text UNIQUE NOT NULL
                );
                CREATE TABLE events (
                    id serial PRIMARY KEY,
                    sport_id integer NOT NULL REFERENCES sports(id),
                    external_id text,
                    home_team_name text NOT NULL,
                    away_team_name text NOT NULL,
                    commence_time timestamptz NOT NULL,
                    status text NOT NULL,
                    event_tags jsonb
                );
                CREATE TABLE odds_snapshots (
                    id serial PRIMARY KEY,
                    event_id integer NOT NULL REFERENCES events(id),
                    bookmaker text NOT NULL,
                    captured_at timestamptz NOT NULL,
                    valid_until timestamptz,
                    reading_count integer NOT NULL DEFAULT 1
                );
                INSERT INTO sports (key) VALUES ('americanfootball_nfl');
                """
            )

            # 1) Covered via valid_until re-confirmation (captured 72h ago, confirmed 1h ago) -> NOT sparse.
            reconfirmed_id = int(
                _psql(
                    """
                    INSERT INTO events (sport_id, external_id, home_team_name, away_team_name, commence_time, status)
                    SELECT id, repeat('a', 32), 'Harbor Hawks', 'Valley Owls', NOW() + INTERVAL '30 minutes', 'scheduled'
                    FROM sports WHERE key = 'americanfootball_nfl'
                    RETURNING id;
                    """
                )
            )
            _psql(
                f"""
                INSERT INTO odds_snapshots (event_id, bookmaker, captured_at, valid_until, reading_count)
                SELECT {reconfirmed_id}, 'book' || g, NOW() - INTERVAL '72 hours', NOW() - INTERVAL '1 hour', 5
                FROM generate_series(1, 10) AS g;
                """
            )

            # 2) Stopped polling (captured 72h ago, valid_until IS NULL) -> SPARSE, no sibling.
            stopped_id = int(
                _psql(
                    """
                    INSERT INTO events (sport_id, external_id, home_team_name, away_team_name, commence_time, status)
                    SELECT id, repeat('b', 32), 'Cedar Wolves', 'Summit Bears', NOW() + INTERVAL '25 minutes', 'scheduled'
                    FROM sports WHERE key = 'americanfootball_nfl'
                    RETURNING id;
                    """
                )
            )
            _psql(
                f"""
                INSERT INTO odds_snapshots (event_id, bookmaker, captured_at, valid_until, reading_count)
                SELECT {stopped_id}, 'book' || g, NOW() - INTERVAL '72 hours', NULL, 1
                FROM generate_series(1, 10) AS g;
                """
            )

            # 3) Stale confirmation (captured 72h ago, valid_until 50h ago) -> SPARSE, no sibling.
            stale_id = int(
                _psql(
                    """
                    INSERT INTO events (sport_id, external_id, home_team_name, away_team_name, commence_time, status)
                    SELECT id, repeat('c', 32), 'River Foxes', 'PineBadgers', NOW() + INTERVAL '20 minutes', 'scheduled'
                    FROM sports WHERE key = 'americanfootball_nfl'
                    RETURNING id;
                    """
                )
            )
            _psql(
                f"""
                INSERT INTO odds_snapshots (event_id, bookmaker, captured_at, valid_until, reading_count)
                SELECT {stale_id}, 'book' || g, NOW() - INTERVAL '72 hours', NOW() - INTERVAL '50 hours', 2
                FROM generate_series(1, 10) AS g;
                """
            )

            # 4) Tagged proven duplicate ghost with 0 readings -> EXCLUDED.
            _psql(
                f"""
                INSERT INTO events (sport_id, external_id, home_team_name, away_team_name, commence_time, status, event_tags)
                SELECT id, NULL, 'Harbor Hawks', 'Valley Owls', NOW() + INTERVAL '30 minutes', 'scheduled',
                       '["provenance:duplicate-of:{reconfirmed_id}"]'::jsonb
                FROM sports WHERE key = 'americanfootball_nfl';
                """
            )

            # 5) Untagged Big-4 duplicate with 0 readings alongside covered canonical (#16768 shape) -> STILL FIRES with sibling id.
            untagged_dup_id = int(
                _psql(
                    """
                    INSERT INTO events (sport_id, external_id, home_team_name, away_team_name, commence_time, status)
                    SELECT id, NULL, 'Harbor Hawks', 'Valley Owls', NOW() + INTERVAL '30 minutes', 'scheduled'
                    FROM sports WHERE key = 'americanfootball_nfl'
                    RETURNING id;
                    """
                )
            )

            count = int(_psql(check["query"]))
            assert count == 3, f"expected stopped + stale + untagged_dup (3), got {count}"

            ctx_json = _psql(
                f"SELECT COALESCE(json_agg(t), '[]'::json) FROM ({check['context_query']}) t;"
            )
            rows = {r["event_id"]: r for r in json.loads(ctx_json)}
            assert set(rows) == {stopped_id, stale_id, untagged_dup_id}

            # Reconfirmed game and proven duplicate must not appear.
            assert reconfirmed_id not in rows

            # Stopped polling game: 0 readings, has_feed_id true, no covered sibling.
            assert rows[stopped_id]["readings_in_48h"] == 0
            assert rows[stopped_id]["has_feed_id"] is True
            assert rows[stopped_id]["covered_sibling_id"] is None

            # Stale valid_until game: 0 readings, has_feed_id true, no covered sibling.
            assert rows[stale_id]["readings_in_48h"] == 0
            assert rows[stale_id]["has_feed_id"] is True
            assert rows[stale_id]["covered_sibling_id"] is None

            # Untagged duplicate: 0 readings, has_feed_id false, names covered canonical sibling.
            assert rows[untagged_dup_id]["readings_in_48h"] == 0
            assert rows[untagged_dup_id]["has_feed_id"] is False
            assert rows[untagged_dup_id]["covered_sibling_id"] == reconfirmed_id
        finally:
            if created:
                subprocess.run(["dropdb", db_name], env=env, check=False, capture_output=True)
