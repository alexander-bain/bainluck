"""Tests for #14562 (604: A) users.label_allowed_categories column & single-head migration."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles

from app.models.models import User


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


def _load_migration():
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "label_allowed_cats_14562.py"
    )
    spec = importlib.util.spec_from_file_location("label_allowed_cats_14562", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_user_model_carries_nullable_label_allowed_categories_jsonb():
    col = User.__table__.c["label_allowed_categories"]
    assert col.nullable is True
    assert isinstance(col.type, JSONB)


def test_alembic_has_single_head_with_label_allowed_cats_14562_in_history():
    mod = _load_migration()
    assert len(mod.revision) <= 32
    assert mod.revision == "label_allowed_cats_14562"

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
    assert "label_allowed_cats_14562" in history_revs


def test_label_allowed_cats_upgrade_and_downgrade_sqlite_round_trip(monkeypatch):
    mod = _load_migration()
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255))"
        )
        conn.exec_driver_sql(
            "INSERT INTO users (id, email) VALUES (1, 'helper@example.com')"
        )
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            monkeypatch.setattr(mod, "op", Operations(ctx))
            mod.upgrade()
            rows = dict(
                conn.exec_driver_sql(
                    "SELECT id, label_allowed_categories FROM users"
                ).fetchall()
            )
            assert rows == {1: None}
            cols_after_up = [c["name"] for c in inspect(conn).get_columns("users")]
            assert "label_allowed_categories" in cols_after_up

            mod.downgrade()
            cols_after_down = [c["name"] for c in inspect(conn).get_columns("users")]
            assert "label_allowed_categories" not in cols_after_down
