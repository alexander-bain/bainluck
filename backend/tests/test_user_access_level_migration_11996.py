"""Tests for #11996 (537: A) users.access_level column & single-head migration."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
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


def test_alembic_has_single_head_with_user_access_level_11996_in_history():
    mod = _load_migration()
    assert len(mod.revision) <= 32
    assert mod.revision == "user_access_level_11996"

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "alembic")
    )
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1
    history_revs = {
        rev.revision for rev in script.walk_revisions(base="base", head=heads[0])
    }
    assert "user_access_level_11996" in history_revs


def test_user_access_level_upgrade_and_downgrade_sqlite_round_trip(monkeypatch):
    mod = _load_migration()
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255))"
        )
        conn.exec_driver_sql(
            "INSERT INTO users (id, email) VALUES (364, 'owner@example.com'), (500, 'reader@example.com')"
        )
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            monkeypatch.setattr(mod, "op", Operations(ctx))
            mod.upgrade()
            rows = dict(
                conn.exec_driver_sql("SELECT id, access_level FROM users").fetchall()
            )
            assert rows == {364: "reader", 500: "reader"}
            cols_after_up = [c["name"] for c in inspect(conn).get_columns("users")]
            assert "access_level" in cols_after_up

            mod.downgrade()
            cols_after_down = [c["name"] for c in inspect(conn).get_columns("users")]
            assert "access_level" not in cols_after_down
