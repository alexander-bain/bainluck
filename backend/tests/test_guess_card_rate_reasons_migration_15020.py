"""Tests for #15020 (Decision 686: A) guess_card_ratings / guess_card_user_ratings migration."""

from __future__ import annotations

import importlib.util
from datetime import date, datetime, timezone
from pathlib import Path

from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from app.models.models import GuessCardRating, GuessCardUserRating

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_MIGRATION_PATH = _BACKEND_DIR / "alembic" / "versions" / "guess_card_rate_reasons_15020.py"
_BASE_MIGRATION_PATH = _BACKEND_DIR / "alembic" / "versions" / "guess_card_ratings_14482.py"


def _load_migration(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_guess_card_rate_reasons_model_columns_and_privacy_boundary():
    agg_cols = set(GuessCardRating.__table__.c.keys())
    expected_agg = {
        "day_pt",
        "card_id",
        "card_up",
        "card_down",
        "down_unknown_subject",
        "down_too_obvious",
        "down_confusing",
        "down_not_interesting",
        "roast_no",
        "roast_okay",
        "roast_good",
        "roast_funny",
        "roast_too_good",
        "updated_at",
    }
    assert agg_cols == expected_agg
    for col in agg_cols:
        lower = col.lower()
        assert not any(
            tok in lower for tok in ("user", "player", "device", "session", "ip", "address", "email")
        ), f"Unexpected identity column on aggregate table: {col!r}"

    user_cols = set(GuessCardUserRating.__table__.c.keys())
    expected_user = {
        "id",
        "user_id",
        "day_pt",
        "card_id",
        "target",
        "vote",
        "reason",
        "created_at",
    }
    assert user_cols == expected_user
    assert GuessCardUserRating.__table__.c.reason.nullable is True


def test_alembic_single_head_includes_guess_card_rate_reasons_15020():
    src = _MIGRATION_PATH.read_text(encoding="utf-8")
    assert "CONCURRENTLY" not in src.upper()

    mod = _load_migration(_MIGRATION_PATH)
    assert mod.revision == "guess_card_rate_reasons_15020"
    assert len(mod.revision) <= 32
    assert mod.down_revision == "guess_rodeo_card_kinds_14919"

    cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert heads == ["guess_card_rate_reasons_15020"]
    history_revs = {rev.revision for rev in script.walk_revisions(base="base", head=heads[0])}
    assert "guess_card_rate_reasons_15020" in history_revs
    assert "guess_rodeo_card_kinds_14919" in history_revs


def test_guess_card_rate_reasons_upgrade_and_downgrade_sqlite_round_trip(monkeypatch):
    base_mod = _load_migration(_BASE_MIGRATION_PATH)
    mod = _load_migration(_MIGRATION_PATH)
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            ops = Operations(ctx)
            monkeypatch.setattr(base_mod, "op", ops)
            monkeypatch.setattr(mod, "op", ops)

            base_mod.upgrade()
            mod.upgrade()

            insp = inspect(conn)
            agg_cols = {c["name"] for c in insp.get_columns("guess_card_ratings")}
            assert {
                "down_unknown_subject",
                "down_too_obvious",
                "down_confusing",
                "down_not_interesting",
            }.issubset(agg_cols)
            user_cols = {c["name"] for c in insp.get_columns("guess_card_user_ratings")}
            assert "reason" in user_cols

            # Existing composite (day_pt, card_id) works cleanly for both Daily ("e1") and Rodeo ("srv-123").
            now = datetime.now(timezone.utc).isoformat()
            today_str = date.today().isoformat()
            conn.execute(
                text(
                    "INSERT INTO guess_card_ratings (day_pt, card_id, updated_at) "
                    "VALUES (:day_pt, :card_id, :updated_at)"
                ),
                {"day_pt": today_str, "card_id": "srv-123", "updated_at": now},
            )
            row = conn.execute(
                text(
                    "SELECT down_unknown_subject, down_too_obvious, down_confusing, down_not_interesting "
                    "FROM guess_card_ratings WHERE card_id = 'srv-123'"
                )
            ).one()
            assert tuple(row) == (0, 0, 0, 0)

            conn.execute(text("INSERT INTO users (id) VALUES (1)"))
            conn.execute(
                text(
                    "INSERT INTO guess_card_user_ratings "
                    "(user_id, day_pt, card_id, target, vote, reason, created_at) "
                    "VALUES (1, :day_pt, 'srv-123', 'card', 'down', 'unknown_subject', :created_at)"
                ),
                {"day_pt": today_str, "created_at": now},
            )
            reason_val = conn.execute(
                text("SELECT reason FROM guess_card_user_ratings WHERE card_id = 'srv-123'")
            ).scalar()
            assert reason_val == "unknown_subject"

            mod.downgrade()
            insp_down = inspect(conn)
            agg_cols_down = {c["name"] for c in insp_down.get_columns("guess_card_ratings")}
            assert "down_unknown_subject" not in agg_cols_down
            user_cols_down = {c["name"] for c in insp_down.get_columns("guess_card_user_ratings")}
            assert "reason" not in user_cols_down

            mod.upgrade()
            insp_re = inspect(conn)
            assert "down_unknown_subject" in {
                c["name"] for c in insp_re.get_columns("guess_card_ratings")
            }
            assert "reason" in {
                c["name"] for c in insp_re.get_columns("guess_card_user_ratings")
            }
