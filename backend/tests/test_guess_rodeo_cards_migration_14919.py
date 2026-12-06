"""Tests for #14919 (Decision 671: A) guess_rodeo_cards model and migration."""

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

from app.models.models import GuessRodeoCard


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


def _load_migration():
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "guess_rodeo_cards_14919.py"
    )
    spec = importlib.util.spec_from_file_location("guess_rodeo_cards_14919", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_guess_rodeo_card_model_columns_and_privacy_boundary():
    table = GuessRodeoCard.__table__
    assert table.name == "guess_rodeo_cards"
    col_names = set(table.c.keys())
    expected = {
        "id",
        "market_id",
        "outcome_id",
        "prompt",
        "sub",
        "topic",
        "tags",
        "active",
        "version",
        "created_at",
        "updated_at",
    }
    assert expected == col_names

    # Never store probability/answer numbers or any player/device/IP identity.
    forbidden = (
        "probability",
        "percent",
        "answer",
        "guess",
        "user",
        "player",
        "device",
        "session",
        "ip",
        "address",
        "email",
    )
    for col in col_names:
        lower = col.lower()
        assert not any(tok in lower for tok in forbidden), f"Unexpected column {col!r}"

    uq_names = {c.name for c in table.constraints if getattr(c, "name", None)}
    assert "uq_guess_rodeo_cards_market_outcome" in uq_names
    idx_names = {idx.name for idx in table.indexes}
    assert "ix_guess_rodeo_cards_active_topic" in idx_names
    assert "ix_guess_rodeo_cards_market_id" in idx_names


def test_alembic_single_head_includes_guess_rodeo_cards_14919():
    mod = _load_migration()
    assert mod.revision == "guess_rodeo_cards_14919"
    assert len(mod.revision) <= 32

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "alembic")
    )
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert heads == ["guess_rodeo_cards_14919"]
    history_revs = {
        rev.revision for rev in script.walk_revisions(base="base", head=heads[0])
    }
    assert "guess_rodeo_cards_14919" in history_revs


def test_guess_rodeo_cards_upgrade_and_downgrade_sqlite_round_trip(monkeypatch):
    mod = _load_migration()
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE futures_markets (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE futures_outcomes (id INTEGER PRIMARY KEY)")
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            monkeypatch.setattr(mod, "op", Operations(ctx))
            mod.upgrade()

            inspector = inspect(conn)
            assert "guess_rodeo_cards" in inspector.get_table_names()
            cols = {c["name"] for c in inspector.get_columns("guess_rodeo_cards")}
            assert {
                "id",
                "market_id",
                "outcome_id",
                "prompt",
                "sub",
                "topic",
                "tags",
                "active",
                "version",
                "created_at",
                "updated_at",
            } <= cols
            indexes = {
                idx["name"] for idx in inspector.get_indexes("guess_rodeo_cards")
            }
            assert "ix_guess_rodeo_cards_active_topic" in indexes
            assert "ix_guess_rodeo_cards_market_id" in indexes

            mod.downgrade()
            assert "guess_rodeo_cards" not in inspect(conn).get_table_names()
