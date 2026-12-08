"""Tests for #15020 (Decision 691: A) down_too_hard column migration."""

from __future__ import annotations

import importlib.util
from datetime import date, datetime, timezone
from pathlib import Path

from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from app.models.models import GuessCardRating

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_MIGRATION_PATH = _BACKEND_DIR / "alembic" / "versions" / "guess_card_rate_too_hard_691a.py"
_BASE_MIGRATION_PATH = _BACKEND_DIR / "alembic" / "versions" / "guess_card_ratings_14482.py"
_REASONS_MIGRATION_PATH = _BACKEND_DIR / "alembic" / "versions" / "guess_card_rate_reasons_15020.py"


def _load_migration(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_guess_card_rate_too_hard_model_and_alembic_single_head():
    assert "down_too_hard" in set(GuessCardRating.__table__.c.keys())
    col = GuessCardRating.__table__.c.down_too_hard
    assert col.nullable is False

    src = _MIGRATION_PATH.read_text(encoding="utf-8")
    assert "CONCURRENTLY" not in src.upper()

    mod = _load_migration(_MIGRATION_PATH)
    assert mod.revision == "guess_card_rate_too_hard_691a"
    assert len(mod.revision) <= 32
    assert mod.down_revision == "guess_user_games_answers_15024"

    cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert heads == ["guess_card_rate_too_hard_691a"]
    history_revs = {rev.revision for rev in script.walk_revisions(base="base", head=heads[0])}
    assert "guess_card_rate_too_hard_691a" in history_revs
    assert "guess_user_games_answers_15024" in history_revs


def test_guess_card_rate_too_hard_upgrade_and_downgrade_sqlite_round_trip(monkeypatch):
    base_mod = _load_migration(_BASE_MIGRATION_PATH)
    reasons_mod = _load_migration(_REASONS_MIGRATION_PATH)
    mod = _load_migration(_MIGRATION_PATH)
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            ops = Operations(ctx)
            monkeypatch.setattr(base_mod, "op", ops)
            monkeypatch.setattr(reasons_mod, "op", ops)
            monkeypatch.setattr(mod, "op", ops)

            base_mod.upgrade()
            reasons_mod.upgrade()
            now = datetime.now(timezone.utc).isoformat()
            today_str = date.today().isoformat()
            conn.execute(
                text(
                    "INSERT INTO guess_card_ratings (day_pt, card_id, down_too_obvious, updated_at) "
                    "VALUES (:day_pt, :card_id, 2, :updated_at)"
                ),
                {"day_pt": today_str, "card_id": "srv-123", "updated_at": now},
            )

            mod.upgrade()
            insp = inspect(conn)
            agg_cols = {c["name"] for c in insp.get_columns("guess_card_ratings")}
            assert {"down_too_hard", "down_too_obvious"}.issubset(agg_cols)

            row = conn.execute(
                text(
                    "SELECT down_too_obvious, down_too_hard FROM guess_card_ratings "
                    "WHERE card_id = 'srv-123'"
                )
            ).one()
            assert tuple(row) == (2, 0)

            mod.downgrade()
            insp_after = inspect(conn)
            agg_cols_after = {c["name"] for c in insp_after.get_columns("guess_card_ratings")}
            assert "down_too_hard" not in agg_cols_after
            assert "down_too_obvious" in agg_cols_after
