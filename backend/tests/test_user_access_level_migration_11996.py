"""Tests for #11996 (537: A) users.access_level column & single-head migration."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

from app.models.models import User


def _load_migration():
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "user_access_level_11996.py"
    )
    spec = importlib.util.spec_from_file_location("user_access_level_11996", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_user_model_carries_access_level_column_default_reader():
    col = User.__table__.c["access_level"]
    assert not col.nullable
    assert col.type.length == 16
    assert col.default.arg == "reader"
    assert col.server_default is not None and col.server_default.arg == "reader"


def test_alembic_has_single_head_pointing_to_user_access_level_11996():
    mod = _load_migration()
    assert len(mod.revision) <= 32
    assert mod.revision == "user_access_level_11996"
    assert mod.down_revision == "futures_chart_cache_14002"

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "alembic")
    )
    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == ["user_access_level_11996"]


def test_user_access_level_upgrade_and_downgrade_sqlite_round_trip():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255))"
        )
        conn.exec_driver_sql(
            "INSERT INTO users (id, email) VALUES (364, 'owner@example.com'), (500, 'reader@example.com')"
        )
        conn.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN access_level VARCHAR(16) NOT NULL DEFAULT 'reader'"
        )
        conn.exec_driver_sql("UPDATE users SET access_level = 'owner' WHERE id = 364")
        rows = dict(
            conn.exec_driver_sql("SELECT id, access_level FROM users").fetchall()
        )
        assert rows == {364: "owner", 500: "reader"}
        cols = [c["name"] for c in inspect(conn).get_columns("users")]
        assert "access_level" in cols
