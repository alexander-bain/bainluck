"""Tests for #15024 (688, promises 4a & 3b) guess_user_games / guess_user_answers migration & account deletion."""

from __future__ import annotations

import contextlib
import importlib.util
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.models.activitykit import ActivityKitRegistration
from app.models.models import (
    BugReport,
    DeviceToken,
    DiscoverInteraction,
    DurableStateSnapshot,
    FuturesMarket,
    FuturesOutcome,
    GuessCardUserRating,
    GuessGroupEntry,
    GuessReturnUserForecast,
    GuessUserAnswer,
    GuessUserGame,
    OscarsPoolMember,
    PredictionChallenge,
    RankingGrade,
    SearchQueryLog,
    User,
    UserFavorite,
    UserPin,
    UserPrediction,
    UserPreference,
    UserSeenMarket,
)
from app.models.push_device import PushDevice
from app.routes.auth import erase_account_rows

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_MIGRATION_PATH = _BACKEND_DIR / "alembic" / "versions" / "guess_user_games_answers_15024.py"


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(_type, compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


def _load_migration(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_guess_user_games_answers_models_and_privacy_boundary():
    group_cols = set(GuessGroupEntry.__table__.c.keys())
    assert "user_id" not in group_cols
    assert "email" not in group_cols

    game_cols = set(GuessUserGame.__table__.c.keys())
    assert game_cols == {
        "id",
        "user_id",
        "game_kind",
        "day_pt",
        "client_game_id",
        "edition_code",
        "board_entry_id",
        "score",
        "correct_count",
        "cards_count",
        "avg_miss",
        "step_times",
        "meta_json",
        "completed_at",
    }
    assert "reset_at" not in game_cols
    assert GuessUserGame.__table__.c.client_game_id.nullable is True

    answer_cols = set(GuessUserAnswer.__table__.c.keys())
    assert answer_cols == {
        "id",
        "game_id",
        "user_id",
        "game_kind",
        "day_pt",
        "card_index",
        "card_id",
        "card_kind",
        "market_id",
        "outcome_id",
        "topic",
        "categories_snapshot",
        "guess_value",
        "answer_value",
        "abs_error",
        "signed_bias",
        "is_correct",
        "points",
        "answered_at",
    }
    assert GuessUserAnswer.__table__.c.market_id.nullable is True
    assert GuessUserAnswer.__table__.c.outcome_id.nullable is True
    assert len(GuessUserAnswer.__table__.c.market_id.foreign_keys) == 0
    assert len(GuessUserAnswer.__table__.c.outcome_id.foreign_keys) == 0
    assert {fk.column.table.name for fk in GuessUserGame.__table__.c.board_entry_id.foreign_keys} == {
        "guess_group_entries"
    }
    game_index_names = {idx.name for idx in GuessUserGame.__table__.indexes}
    assert "ix_guess_user_games_board_entry_id" in game_index_names
    assert "ix_guess_user_games_day_board_entry" not in game_index_names
    ans_index_names = {idx.name for idx in GuessUserAnswer.__table__.indexes}
    assert "ix_guess_user_answers_market_id" in ans_index_names


def test_alembic_single_head_includes_guess_user_games_answers_15024():
    src = _MIGRATION_PATH.read_text(encoding="utf-8")
    assert "CONCURRENTLY" not in src.upper()

    mod = _load_migration(_MIGRATION_PATH)
    assert mod.revision == "guess_user_games_answers_15024"
    assert len(mod.revision) <= 32
    assert mod.down_revision == "guess_card_rate_reasons_15020"

    cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1
    history_revs = {rev.revision for rev in script.walk_revisions(base="base", head=heads[0])}
    assert "guess_user_games_answers_15024" in history_revs
    assert "guess_card_rate_reasons_15020" in history_revs


def test_guess_user_games_answers_upgrade_downgrade_and_constraints_sqlite(monkeypatch):
    mod = _load_migration(_MIGRATION_PATH)
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE guess_group_entries (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE futures_markets (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE futures_outcomes (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO users (id) VALUES (7)")
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            ops = Operations(ctx)
            monkeypatch.setattr(mod, "op", ops)
            mod.upgrade()

        insp = inspect(conn)
        assert "guess_user_games" in insp.get_table_names()
        assert "guess_user_answers" in insp.get_table_names()
        ans_fks = {fk["referred_table"] for fk in insp.get_foreign_keys("guess_user_answers")}
        assert ans_fks == {"guess_user_games", "users"}
        assert {idx["name"] for idx in insp.get_indexes("guess_user_games")} >= {
            "ix_guess_user_games_board_entry_id",
            "ix_guess_user_games_user_kind_completed",
            "uq_guess_user_games_user_day_daily",
            "uq_guess_user_games_user_kind_client_id",
        }
        assert {idx["name"] for idx in insp.get_indexes("guess_user_answers")} >= {
            "ix_guess_user_answers_market_id",
            "ix_guess_user_answers_user_answered",
            "ix_guess_user_answers_user_kind_answered",
        }

        # 1. Daily game succeeds; duplicate daily for same (user_id, day_pt) rejected.
        conn.execute(
            text(
                "INSERT INTO guess_user_games (user_id, game_kind, day_pt, client_game_id, score, correct_count, cards_count) "
                "VALUES (7, 'daily', '2025-11-15', 'd-1', 1200, 11, 15)"
            )
        )
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(
                    text(
                        "INSERT INTO guess_user_games (user_id, game_kind, day_pt, client_game_id, score, correct_count, cards_count) "
                        "VALUES (7, 'daily', '2025-11-15', 'd-2', 1300, 12, 15)"
                    )
                )

        # 2. Multiple Rodeo runs on same PT day succeed; duplicate client_game_id rejected; NULL client_game_id allowed twice.
        conn.execute(
            text(
                "INSERT INTO guess_user_games (user_id, game_kind, day_pt, client_game_id, score, correct_count, cards_count, avg_miss, meta_json) "
                "VALUES (7, 'rodeo', '2025-11-15', 'r-1', 4, 4, 5, 7.5, '{\"source\":\"live\"}')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO guess_user_games (user_id, game_kind, day_pt, client_game_id, score, correct_count, cards_count, avg_miss, meta_json) "
                "VALUES (7, 'rodeo', '2025-11-15', 'r-2', 6, 6, 7, 5.2, '{\"source\":\"device\"}')"
            )
        )
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(
                    text(
                        "INSERT INTO guess_user_games (user_id, game_kind, day_pt, client_game_id, score, correct_count, cards_count) "
                        "VALUES (7, 'rodeo', '2025-11-15', 'r-1', 5, 5, 6)"
                    )
                )

        conn.execute(
            text(
                "INSERT INTO guess_user_games (user_id, game_kind, day_pt, client_game_id, score, correct_count, cards_count) "
                "VALUES (7, 'showdown', '2025-11-15', NULL, 900, 3, 5)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO guess_user_games (user_id, game_kind, day_pt, client_game_id, score, correct_count, cards_count) "
                "VALUES (7, 'showdown', '2025-11-15', NULL, 950, 4, 5)"
            )
        )

        # 3. Answers insert + duplicate (game_id, card_index) rejected.
        conn.execute(
            text(
                "INSERT INTO guess_user_answers (game_id, user_id, game_kind, day_pt, card_index, card_id, card_kind, topic, categories_snapshot, guess_value, answer_value, abs_error, signed_bias, is_correct, points) "
                "VALUES (1, 7, 'daily', '2025-11-15', 0, 'e1', 'side', 'Sports', '[\"sports\",\"NBA\"]', 70, 62, 8.0, 8.0, 1, 92)"
            )
        )
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(
                    text(
                        "INSERT INTO guess_user_answers (game_id, user_id, game_kind, day_pt, card_index, card_id, card_kind, topic, categories_snapshot, guess_value, answer_value, points) "
                        "VALUES (1, 7, 'daily', '2025-11-15', 0, 'e1', 'side', 'Sports', '[]', 70, 62, 92)"
                    )
                )

        with Operations.context(ctx):
            mod.downgrade()

        insp_after = inspect(conn)
        assert "guess_user_answers" not in insp_after.get_table_names()
        assert "guess_user_games" not in insp_after.get_table_names()


class _SyncSessionAsyncAdapter:
    def __init__(self, session):
        self._s = session

    def __contains__(self, obj):
        return obj in self._s

    def expunge(self, obj):
        self._s.expunge(obj)

    async def execute(self, stmt, params=None):
        return self._s.execute(stmt, params or {})

    async def scalar(self, stmt):
        return self._s.scalar(stmt)

    async def delete(self, obj):
        self._s.delete(obj)

    async def commit(self):
        self._s.commit()

    async def rollback(self):
        self._s.rollback()

    @contextlib.asynccontextmanager
    async def begin_nested(self):
        nested = self._s.begin_nested()
        try:
            yield nested
            nested.commit()
        except Exception:
            nested.rollback()
            raise


@pytest.mark.asyncio
async def test_delete_account_removes_guess_user_games_and_answers():
    engine = create_engine("sqlite:///:memory:")
    tables = [
        User.__table__,
        ActivityKitRegistration.__table__,
        PushDevice.__table__,
        UserPreference.__table__,
        UserPin.__table__,
        UserFavorite.__table__,
        DeviceToken.__table__,
        OscarsPoolMember.__table__,
        UserPrediction.__table__,
        UserSeenMarket.__table__,
        DiscoverInteraction.__table__,
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
        GuessGroupEntry.__table__,
        GuessCardUserRating.__table__,
        GuessReturnUserForecast.__table__,
        GuessUserGame.__table__,
        GuessUserAnswer.__table__,
        PredictionChallenge.__table__,
        BugReport.__table__,
        SearchQueryLog.__table__,
        RankingGrade.__table__,
        DurableStateSnapshot.__table__,
    ]
    for tbl in tables:
        tbl.create(bind=engine, checkfirst=True)
    session_factory = sessionmaker(engine, expire_on_commit=False)

    with session_factory() as s:
        u1 = User(id=101, firebase_uid="fb-101", email="u101@example.com")
        u2 = User(id=102, firebase_uid="fb-102", email="u102@example.com")
        s.add_all([u1, u2])
        s.flush()

        g1 = GuessUserGame(
            user_id=101,
            game_kind="rodeo",
            day_pt=date(2025, 11, 15),
            client_game_id="run-101",
            score=5,
            correct_count=4,
            cards_count=5,
            avg_miss=6.0,
        )
        g2 = GuessUserGame(
            user_id=102,
            game_kind="daily",
            day_pt=date(2025, 11, 15),
            client_game_id="daily-102",
            score=1100,
            correct_count=10,
            cards_count=15,
        )
        s.add_all([g1, g2])
        s.flush()

        s.add_all(
            [
                GuessUserAnswer(
                    game_id=g1.id,
                    user_id=101,
                    game_kind="rodeo",
                    day_pt=date(2025, 11, 15),
                    card_index=0,
                    card_id="srv-1",
                    card_kind="chance",
                    topic="Sports",
                    categories_snapshot=["basketball"],
                    guess_value=60,
                    answer_value=54,
                    abs_error=6.0,
                    signed_bias=6.0,
                    is_correct=True,
                    points=94,
                ),
                GuessUserAnswer(
                    game_id=g2.id,
                    user_id=102,
                    game_kind="daily",
                    day_pt=date(2025, 11, 15),
                    card_index=0,
                    card_id="e1",
                    card_kind="side",
                    topic="Tech",
                    categories_snapshot=["tech"],
                    guess_value=75,
                    answer_value=70,
                    is_correct=True,
                    points=100,
                ),
            ]
        )
        s.commit()

        res = await erase_account_rows(user=u1, db=_SyncSessionAsyncAdapter(s))
        assert res == {"status": "deleted"}

        assert s.scalars(select(GuessUserGame).where(GuessUserGame.user_id == 101)).all() == []
        assert s.scalars(select(GuessUserAnswer).where(GuessUserAnswer.user_id == 101)).all() == []
        assert len(s.scalars(select(GuessUserGame).where(GuessUserGame.user_id == 102)).all()) == 1
        assert len(s.scalars(select(GuessUserAnswer).where(GuessUserAnswer.user_id == 102)).all()) == 1
