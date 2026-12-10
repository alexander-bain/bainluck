"""Tests for #15370 (Decision 749: A) users Apple-grant and deletion-retry migration."""

from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from app.models.models import User

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_MIGRATION_PATH = _BACKEND_DIR / "alembic" / "versions" / "apple_grant_removal_15370.py"


def _load_migration(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_apple_grant_removal_model_and_alembic_single_head():
    user_cols = {c.name: c for c in User.__table__.columns}
    expected_new = {
        "apple_linked",
        "apple_subject",
        "apple_grants",
        "deletion_retry_at",
    }
    assert expected_new.issubset(user_cols)
    for col_name in expected_new:
        assert user_cols[col_name].nullable is True

    src = _MIGRATION_PATH.read_text(encoding="utf-8")
    assert "CONCURRENTLY" not in src.upper()

    mod = _load_migration(_MIGRATION_PATH)
    assert mod.revision == "apple_grant_removal_15370"
    assert len(mod.revision) <= 32
    assert mod.down_revision == "guess_showdown_rounds_15350"

    cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert heads == ["apple_grant_removal_15370"]
    history_revs = {rev.revision for rev in script.walk_revisions(base="base", head=heads[0])}
    assert "apple_grant_removal_15370" in history_revs
    assert "guess_showdown_rounds_15350" in history_revs
    assert "guess_card_rate_too_hard_691a" in history_revs


def test_apple_grant_removal_upgrade_downgrade_upgrade_legacy_users_sqlite(monkeypatch):
    mod = _load_migration(_MIGRATION_PATH)
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE users ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "firebase_uid VARCHAR(128), "
            "email VARCHAR(255)"
            ")"
        )
        conn.execute(
            text("INSERT INTO users (firebase_uid, email) VALUES ('legacy-uid', 'legacy@example.invalid')")
        )

        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            ops = Operations(ctx)
            monkeypatch.setattr(mod, "op", ops)

            mod.upgrade()
            insp = inspect(conn)
            col_names = {c["name"] for c in insp.get_columns("users")}
            assert {"apple_linked", "apple_subject", "apple_grants", "deletion_retry_at"}.issubset(
                col_names
            )
            idx_names = {ix["name"] for ix in insp.get_indexes("users")}
            assert "ix_users_pending_deletion" in idx_names

            row = conn.execute(
                text(
                    "SELECT apple_linked, apple_subject, apple_grants, deletion_retry_at "
                    "FROM users WHERE firebase_uid = 'legacy-uid'"
                )
            ).one()
            assert tuple(row) == (None, None, None, None)

            now_iso = datetime.now(timezone.utc).isoformat()
            conn.execute(
                text(
                    "INSERT INTO users "
                    "(firebase_uid, email, apple_linked, apple_subject, apple_grants, deletion_retry_at) "
                    "VALUES ('retry-uid', 'retry@example.invalid', 1, 'sub-1', '{\"native\": \"tok\"}', :now)"
                ),
                {"now": now_iso},
            )

            mod.downgrade()
            insp_down = inspect(conn)
            cols_down = {c["name"] for c in insp_down.get_columns("users")}
            assert {"apple_linked", "apple_subject", "apple_grants", "deletion_retry_at"}.isdisjoint(
                cols_down
            )
            idx_down = {ix["name"] for ix in insp_down.get_indexes("users")}
            assert "ix_users_pending_deletion" not in idx_down

            mod.upgrade()
            insp_re = inspect(conn)
            cols_re = {c["name"] for c in insp_re.get_columns("users")}
            assert {"apple_linked", "apple_subject", "apple_grants", "deletion_retry_at"}.issubset(
                cols_re
            )
