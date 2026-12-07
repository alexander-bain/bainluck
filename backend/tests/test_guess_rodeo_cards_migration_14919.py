"""Tests for #14919 (Decision 671: A) guess_rodeo_cards model and migration."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.compiler import compiles

from app.models.models import GuessRodeoCard


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


def _load_migration(filename: str = "guess_rodeo_cards_14919.py"):
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / filename
    )
    spec = importlib.util.spec_from_file_location(Path(filename).stem, path)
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
        "card_kind",
        "market_id",
        "outcome_id",
        "event_id",
        "formula",
        "card_key",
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
    assert "uq_guess_rodeo_cards_card_key" in uq_names
    assert "ck_guess_rodeo_cards_target" in uq_names
    idx_names = {idx.name for idx in table.indexes}
    assert "uq_guess_rodeo_cards_single_market_outcome" in idx_names
    assert "ix_guess_rodeo_cards_active_topic" in idx_names
    assert "ix_guess_rodeo_cards_market_id" in idx_names
    assert "ix_guess_rodeo_cards_event_id" in idx_names
    assert "ix_guess_rodeo_cards_active_kind" in idx_names


def test_alembic_single_head_includes_guess_rodeo_cards_14919():
    mod_v1 = _load_migration("guess_rodeo_cards_14919.py")
    mod_v2 = _load_migration("guess_rodeo_card_kinds_14919.py")
    assert mod_v1.revision == "guess_rodeo_cards_14919"
    assert mod_v2.revision == "guess_rodeo_card_kinds_14919"
    assert mod_v2.down_revision == "guess_rodeo_cards_14919"
    assert len(mod_v1.revision) <= 32
    assert len(mod_v2.revision) <= 32

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "alembic")
    )
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert heads == ["guess_rodeo_card_kinds_14919"]
    history_revs = {
        rev.revision for rev in script.walk_revisions(base="base", head=heads[0])
    }
    assert "guess_rodeo_cards_14919" in history_revs
    assert "guess_rodeo_card_kinds_14919" in history_revs


def test_guess_rodeo_cards_upgrade_and_downgrade_sqlite_round_trip(monkeypatch):
    mod_v1 = _load_migration("guess_rodeo_cards_14919.py")
    mod_v2 = _load_migration("guess_rodeo_card_kinds_14919.py")
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE futures_markets (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE futures_outcomes (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE events (id INTEGER PRIMARY KEY)")
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            ops = Operations(ctx)
            monkeypatch.setattr(mod_v1, "op", ops)
            monkeypatch.setattr(mod_v2, "op", ops)

            mod_v1.upgrade()
            conn.execute(
                text(
                    "INSERT INTO guess_rodeo_cards "
                    "(market_id, outcome_id, prompt, sub, topic) "
                    "VALUES (10, 20, 'Existing single card', 'World · Test', 'world')"
                )
            )

            mod_v2.upgrade()

            inspector = inspect(conn)
            assert "guess_rodeo_cards" in inspector.get_table_names()
            cols = {c["name"] for c in inspector.get_columns("guess_rodeo_cards")}
            assert {
                "id",
                "card_kind",
                "market_id",
                "outcome_id",
                "event_id",
                "formula",
                "card_key",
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
            assert "uq_guess_rodeo_cards_single_market_outcome" in indexes
            assert "ix_guess_rodeo_cards_active_topic" in indexes
            assert "ix_guess_rodeo_cards_market_id" in indexes
            assert "ix_guess_rodeo_cards_event_id" in indexes
            assert "ix_guess_rodeo_cards_active_kind" in indexes

            row = conn.execute(
                text(
                    "SELECT card_kind, event_id, formula, card_key "
                    "FROM guess_rodeo_cards WHERE market_id = 10 AND outcome_id = 20"
                )
            ).mappings().one()
            assert row["card_kind"] == "single_outcome"
            assert row["event_id"] is None
            assert row["formula"] == "{}"
            assert row["card_key"] == "single:10:20"

            # Legacy writer (no card_key, no card_kind) succeeds once, is refused twice,
            # and remains queryable by (market_id, outcome_id).
            conn.execute(
                text(
                    "INSERT INTO guess_rodeo_cards "
                    "(market_id, outcome_id, prompt, sub, topic) "
                    "VALUES (30, 40, 'Legacy scheduler insert', 'World', 'world')"
                )
            )
            legacy_row = conn.execute(
                text(
                    "SELECT card_kind, card_key "
                    "FROM guess_rodeo_cards WHERE market_id = 30 AND outcome_id = 40"
                )
            ).mappings().one()
            assert legacy_row["card_kind"] == "single_outcome"
            assert legacy_row["card_key"] is None

            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO guess_rodeo_cards "
                            "(market_id, outcome_id, prompt, sub, topic) "
                            "VALUES (30, 40, 'Duplicate legacy insert', 'World', 'world')"
                        )
                    )

            # A distinct non-single kind (then_and_now) may share (market_id, outcome_id).
            conn.execute(
                text(
                    "INSERT INTO guess_rodeo_cards "
                    "(card_kind, market_id, outcome_id, formula, card_key, "
                    "prompt, sub, topic) "
                    "VALUES ('then_and_now', 30, 40, :formula, "
                    "'then_now:30:40', 'World Cup host settles', '', 'World and money')"
                ),
                {"formula": '{"outcome_id":40,"window_days":30}'},
            )

            # Event-only cards (tonights_games) insert with NULL market_id/outcome_id.
            conn.execute(
                text(
                    "INSERT INTO guess_rodeo_cards "
                    "(card_kind, market_id, outcome_id, event_id, formula, card_key, "
                    "prompt, sub, topic) "
                    "VALUES ('tonights_games', NULL, NULL, 99, '{\"side\":\"home\"}', "
                    "'game:99:home', 'Boston wins tonight', 'Sports · NBA', 'sports')"
                )
            )
            game_row = conn.execute(
                text(
                    "SELECT market_id, outcome_id, event_id, card_key "
                    "FROM guess_rodeo_cards WHERE card_kind = 'tonights_games'"
                )
            ).mappings().one()
            assert game_row["market_id"] is None
            assert game_row["outcome_id"] is None
            assert game_row["event_id"] == 99
            assert game_row["card_key"] == "game:99:home"

            mod_v2.downgrade()
            cols_after_v2_down = {
                c["name"] for c in inspect(conn).get_columns("guess_rodeo_cards")
            }
            assert "card_kind" not in cols_after_v2_down
            assert "event_id" not in cols_after_v2_down
            assert "formula" not in cols_after_v2_down
            assert "card_key" not in cols_after_v2_down

            mod_v1.downgrade()
            assert "guess_rodeo_cards" not in inspect(conn).get_table_names()
