"""Tests for #15350 (Decision 745: A, Call 272) Showdown rounds and seats migration."""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.models.models import GuessShowdownRound, GuessShowdownSeat

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_MIGRATION_PATH = (
    _BACKEND_DIR / "alembic" / "versions" / "guess_showdown_rounds_15350.py"
)


def _load_migration(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_guess_showdown_models_and_alembic_single_head():
    round_cols = {c.name: c for c in GuessShowdownRound.__table__.columns}
    assert set(round_cols) == {
        "id",
        "round_code",
        "parent_round_id",
        "create_key_hash",
        "cards_json",
        "luck_guesses",
        "created_at",
        "expires_at",
        "last_submitted_at",
    }
    assert round_cols["round_code"].nullable is False
    assert round_cols["parent_round_id"].nullable is True
    assert round_cols["create_key_hash"].nullable is True
    assert round_cols["cards_json"].nullable is False
    assert round_cols["luck_guesses"].nullable is False
    assert round_cols["created_at"].nullable is False
    assert round_cols["expires_at"].nullable is False
    assert round_cols["last_submitted_at"].nullable is True

    seat_cols = {c.name: c for c in GuessShowdownSeat.__table__.columns}
    assert set(seat_cols) == {
        "id",
        "round_id",
        "seat_number",
        "nickname",
        "guesses_json",
        "token_hash",
        "submitted_at",
        "hidden_at",
    }
    for name in ("round_id", "seat_number", "nickname", "guesses_json", "token_hash", "submitted_at"):
        assert seat_cols[name].nullable is False
    assert seat_cols["hidden_at"].nullable is True

    # Zero PII and zero plaintext tokens stored in either table.
    forbidden = {
        "user_id",
        "email",
        "ip",
        "ip_address",
        "device_id",
        "session_id",
        "token",
        "create_key",
    }
    assert forbidden.isdisjoint(round_cols)
    assert forbidden.isdisjoint(seat_cols)

    src = _MIGRATION_PATH.read_text(encoding="utf-8")
    assert "CONCURRENTLY" not in src.upper()

    mod = _load_migration(_MIGRATION_PATH)
    assert mod.revision == "guess_showdown_rounds_15350"
    assert len(mod.revision) <= 32
    assert mod.down_revision == "guess_card_rate_too_hard_691a"

    cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert heads == ["guess_showdown_rounds_15350"]
    history_revs = {rev.revision for rev in script.walk_revisions(base="base", head=heads[0])}
    assert "guess_showdown_rounds_15350" in history_revs
    assert "guess_card_rate_too_hard_691a" in history_revs


def test_guess_showdown_upgrade_constraints_cascade_and_downgrade_sqlite(monkeypatch):
    mod = _load_migration(_MIGRATION_PATH)
    engine = create_engine("sqlite:///:memory:")
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=7)
    cards = json.dumps([{"id": f"c{i}", "answer": 50} for i in range(10)])
    luck = json.dumps([50] * 10)
    guesses = json.dumps([42] * 10)

    def _tok(label: str) -> str:
        return hashlib.sha256(label.encode("utf-8")).hexdigest()

    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys = ON")
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            ops = Operations(ctx)
            monkeypatch.setattr(mod, "op", ops)

            mod.upgrade()
            insp = inspect(conn)
            assert "guess_showdown_rounds" in insp.get_table_names()
            assert "guess_showdown_seats" in insp.get_table_names()

            # Insert two parent rounds with NULL parent_round_id (allowed by partial unique index).
            r1 = conn.execute(
                text(
                    "INSERT INTO guess_showdown_rounds "
                    "(round_code, parent_round_id, cards_json, luck_guesses, created_at, expires_at, last_submitted_at) "
                    "VALUES ('CODE11111111', NULL, :cards, :luck, :now, :exp, :now) RETURNING id"
                ),
                {"cards": cards, "luck": luck, "now": now.isoformat(), "exp": expires.isoformat()},
            ).scalar_one()
            r2 = conn.execute(
                text(
                    "INSERT INTO guess_showdown_rounds "
                    "(round_code, parent_round_id, cards_json, luck_guesses, created_at, expires_at, last_submitted_at) "
                    "VALUES ('CODE22222222', NULL, :cards, :luck, :now, :exp, NULL) RETURNING id"
                ),
                {"cards": cards, "luck": luck, "now": now.isoformat(), "exp": expires.isoformat()},
            ).scalar_one()
            assert r1 != r2

            # Duplicate round_code rejected.
            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO guess_showdown_rounds "
                            "(round_code, cards_json, luck_guesses, expires_at) "
                            "VALUES ('CODE11111111', :cards, :luck, :exp)"
                        ),
                        {"cards": cards, "luck": luck, "exp": expires.isoformat()},
                    )

            # Multiple NULL create_key_hash values allowed (rematches); duplicate non-NULL rejected.
            conn.execute(
                text(
                    "INSERT INTO guess_showdown_rounds "
                    "(round_code, parent_round_id, create_key_hash, cards_json, luck_guesses, expires_at) "
                    "VALUES ('REMATCH11111', :pid, NULL, :cards, :luck, :exp)"
                ),
                {"pid": r1, "cards": cards, "luck": luck, "exp": expires.isoformat()},
            )
            child_id = conn.execute(
                text("SELECT id FROM guess_showdown_rounds WHERE round_code = 'REMATCH11111'")
            ).scalar_one()
            conn.execute(
                text(
                    "UPDATE guess_showdown_rounds SET create_key_hash = :ck WHERE id = :rid"
                ),
                {"ck": _tok("create-1"), "rid": r1},
            )
            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO guess_showdown_rounds "
                            "(round_code, create_key_hash, cards_json, luck_guesses, expires_at) "
                            "VALUES ('DUPCREATE111', :ck, :cards, :luck, :exp)"
                        ),
                        {"ck": _tok("create-1"), "cards": cards, "luck": luck, "exp": expires.isoformat()},
                    )

            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO guess_showdown_rounds "
                            "(round_code, parent_round_id, cards_json, luck_guesses, expires_at) "
                            "VALUES ('REMATCH22222', :pid, :cards, :luck, :exp)"
                        ),
                        {"pid": r1, "cards": cards, "luck": luck, "exp": expires.isoformat()},
                    )

            # Seats 1..6 allowed; seat 0 and seat 7 rejected by CHECK constraint.
            for seat_num in range(1, 7):
                conn.execute(
                    text(
                        "INSERT INTO guess_showdown_seats "
                        "(round_id, seat_number, nickname, guesses_json, token_hash) "
                        "VALUES (:rid, :sn, :nick, :guesses, :th)"
                    ),
                    {
                        "rid": r1,
                        "sn": seat_num,
                        "nick": f"P{seat_num}",
                        "guesses": guesses,
                        "th": _tok(f"seat-{seat_num}"),
                    },
                )
            for bad_seat in (0, 7):
                with pytest.raises(IntegrityError):
                    with conn.begin_nested():
                        conn.execute(
                            text(
                                "INSERT INTO guess_showdown_seats "
                                "(round_id, seat_number, nickname, guesses_json, token_hash) "
                                "VALUES (:rid, :sn, 'Bad', :guesses, :th)"
                            ),
                            {
                                "rid": r2,
                                "sn": bad_seat,
                                "guesses": guesses,
                                "th": _tok(f"bad-{bad_seat}"),
                            },
                        )

            # Duplicate (round_id, seat_number) or (round_id, token_hash) rejected.
            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO guess_showdown_seats "
                            "(round_id, seat_number, nickname, guesses_json, token_hash) "
                            "VALUES (:rid, 1, 'Dup', :guesses, :th)"
                        ),
                        {"rid": r1, "guesses": guesses, "th": _tok("other-tok")},
                    )

            # hidden_at defaults NULL and can be stamped without altering guesses_json.
            seat1_hidden = conn.execute(
                text("SELECT hidden_at FROM guess_showdown_seats WHERE round_id = :rid AND seat_number = 1"),
                {"rid": r1},
            ).scalar_one()
            assert seat1_hidden is None
            conn.execute(
                text(
                    "UPDATE guess_showdown_seats SET hidden_at = :now "
                    "WHERE round_id = :rid AND seat_number = 1"
                ),
                {"now": now.isoformat(), "rid": r1},
            )
            hidden_row = conn.execute(
                text(
                    "SELECT hidden_at, guesses_json FROM guess_showdown_seats "
                    "WHERE round_id = :rid AND seat_number = 1"
                ),
                {"rid": r1},
            ).one()
            assert hidden_row[0] is not None
            assert hidden_row[1] == json.loads(guesses) if isinstance(hidden_row[1], list) else json.loads(hidden_row[1]) == json.loads(guesses)
            # Same token_hash is allowed on a different round, then rejected twice on same round.
            conn.execute(
                text(
                    "INSERT INTO guess_showdown_seats "
                    "(round_id, seat_number, nickname, guesses_json, token_hash) "
                    "VALUES (:rid, 1, 'OtherRnd', :guesses, :th)"
                ),
                {"rid": r2, "guesses": guesses, "th": _tok("seat-1")},
            )
            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO guess_showdown_seats "
                            "(round_id, seat_number, nickname, guesses_json, token_hash) "
                            "VALUES (:rid, 2, 'DupTok', :guesses, :th)"
                        ),
                        {"rid": r2, "guesses": guesses, "th": _tok("seat-1")},
                    )

            # Deleting r1 sets child's parent_round_id NULL and cascades r1's 6 seats.
            conn.execute(text("DELETE FROM guess_showdown_rounds WHERE id = :rid"), {"rid": r1})
            parent_after = conn.execute(
                text("SELECT parent_round_id FROM guess_showdown_rounds WHERE id = :cid"),
                {"cid": child_id},
            ).scalar_one()
            assert parent_after is None
            r1_seats = conn.execute(
                text("SELECT COUNT(*) FROM guess_showdown_seats WHERE round_id = :rid"),
                {"rid": r1},
            ).scalar_one()
            assert r1_seats == 0

            mod.downgrade()
            insp_after = inspect(conn)
            assert "guess_showdown_seats" not in insp_after.get_table_names()
            assert "guess_showdown_rounds" not in insp_after.get_table_names()

            # Re-upgrade cleanly succeeds.
            mod.upgrade()
            insp_re = inspect(conn)
            assert "guess_showdown_rounds" in insp_re.get_table_names()
            assert "guess_showdown_seats" in insp_re.get_table_names()
