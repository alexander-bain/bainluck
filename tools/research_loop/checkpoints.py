"""Durable stage receipts and read-only inspection for the private research warehouse."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .schema import init_warehouse

WAREHOUSE = "research_warehouse.sqlite"
_PREFIX = "research_stage/"
_ROOT = Path(__file__).resolve().parents[2]


class StageError(ValueError):
    """A safe, fixed error message. Never include external text or paths here."""


def outside_git(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if resolved.is_relative_to(_ROOT) or any(
        (p / ".git").exists() for p in (resolved, *resolved.parents)
    ):
        raise StageError("Keep the warehouse and private artifacts outside git")
    return resolved


def warehouse_path(path: Path) -> Path:
    """Guard direct atomizer destinations and CLI targets before SQLite opens them."""
    path = outside_git(path.parent) / path.name
    for suffix in ("", "-wal", "-shm", "-journal"):
        side = Path(str(path) + suffix)
        if side.is_symlink() or (side.exists() and not side.is_file()):
            raise StageError("Unsafe warehouse or journal path")
    if not path.exists() and any(
        Path(str(path) + s).exists() for s in ("-wal", "-shm", "-journal")
    ):
        raise StageError("Missing warehouse with existing journal files")
    if path.exists() and path.stat().st_size:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as check:
            if not check.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='catalog_snapshots'"
            ).fetchone():
                raise StageError("Not a research warehouse")
    return path


@contextmanager
def writer(
    out_dir: Path, *, create: bool = False
) -> Iterator[tuple[Path, sqlite3.Connection]]:
    """Serialize stages spanning multiple SQLite transactions, including provider calls."""
    path = warehouse_path(out_dir / WAREHOUSE)
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists() and not create:
        raise StageError("No warehouse. Run prepare first")
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise StageError("Another research stage is active") from exc
        with closing(init_warehouse(path)) as conn:
            if (
                not create
                and not conn.execute("SELECT 1 FROM market_atoms LIMIT 1").fetchone()
            ):
                raise StageError("No catalog atoms. Complete prepare first")
            yield path, conn
    finally:
        os.close(fd)


def _save(conn: sqlite3.Connection, name: str, record: dict[str, Any]) -> None:
    now = datetime.now(UTC).isoformat()
    with conn:
        conn.execute(
            "INSERT INTO run_metadata(key,value_json,updated_at) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
            (_PREFIX + name, json.dumps(record, sort_keys=True, default=str), now),
        )


def receipt(conn: sqlite3.Connection, name: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT value_json FROM run_metadata WHERE key=?", (_PREFIX + name,)
    ).fetchone()
    return json.loads(row[0]) if row else {}


def bind_publication(conn, name, manifests, pending):
    """Commit the recovery scope in the same transaction as the first forecasts."""
    rec = receipt(conn, name)
    if rec.get("state") != "running" or not manifests:
        return
    rec["publication"] = {"expected": manifests, "recovered": {}, "pending": pending}
    conn.execute(
        "UPDATE run_metadata SET value_json=? WHERE key=?",
        (json.dumps(rec, sort_keys=True), _PREFIX + name),
    )


def recover_publication(conn, name, batch, result):
    """Finish only the interrupted attempt whose artifacts were actually restored."""
    rec = receipt(conn, name)
    scope = rec.get("publication")
    if not scope or rec.get("state") not in ("running", "interrupted"):
        return
    key = f"batch_{batch}"
    if scope["expected"].get(key) != result[key]["manifest_sha256"]:
        return
    scope["recovered"][key] = result[key]
    if scope["expected"].keys() == scope["recovered"].keys():
        restored = {**scope["pending"], **scope["recovered"], "predictions_logged": 0}
        partial = any(r["status"] == "underfilled" for r in scope["pending"].values())
        if partial:
            restored["status"] = "partial_proposal"
        rec.update(state=restored.get("status", "complete"), result=restored)
        rec.pop("error", None)
        rec.pop("publication")
    _save(conn, name, rec)


def stage(
    conn: sqlite3.Connection,
    name: str,
    function: Callable[[], dict[str, Any]],
    *,
    resume_key: str | None = None,
    resume: bool = False,
) -> dict[str, Any]:
    """Cache only replay-safe operations on the exact same inputs and code.

    The provider ledger, frozen manifests and ingestion tables remain authoritative.
    Those operations must revalidate their own records, even on a resume.
    """
    prior = receipt(conn, name)
    if (
        resume
        and resume_key
        and prior.get("input") == resume_key
        and prior["state"] == "complete"
    ):
        return prior["result"]
    rec = {
        "input": resume_key,
        "state": "running",
        "attempts": prior.get("attempts", 0) + 1,
    }
    _save(conn, name, rec)
    try:
        result = function()
        status = result.get("status")
        state = (
            "complete"
            if status in (None, "ok", "complete", "pilot_complete")
            else status
        )
        _save(conn, name, {**rec, "state": state, "result": result})
        return result
    except BaseException as exc:
        conn.rollback()
        # Publication scope may have committed on the proposal writer connection.
        failed = receipt(conn, name)
        _save(conn, name, {**failed, "state": "interrupted", "error": type(exc).__name__})
        raise


def benchmark_signature(conn: sqlite3.Connection) -> str:
    """Invalidate resumed benchmark results on changes to development rows or model code."""
    h = hashlib.sha256()
    for file in sorted(Path(__file__).parent.glob("*.py")):
        h.update(file.name.encode())
        h.update(file.read_bytes())
    # A structural quarantine change may affect admissibility without changing
    # any individual development row. Never use sealed wording in a cache key.
    from .split_guard import excluded_stories

    h.update(json.dumps(sorted(s for s in excluded_stories(conn) if s)).encode())
    for sql in (
        "SELECT * FROM market_atoms WHERE is_sealed_eval=0 ORDER BY atom_id",
        "SELECT s.* FROM atom_semantics s JOIN market_atoms m USING(atom_id) WHERE m.is_sealed_eval=0 ORDER BY atom_id",
        "SELECT * FROM unified_judgments WHERE is_sealed_eval=0 ORDER BY judgment_uid",
    ):
        for row in conn.execute(sql):
            for value in row:
                data = value if isinstance(value, bytes) else repr(value).encode()
                h.update(len(data).to_bytes(8, "big"))
                h.update(data)
    return h.hexdigest()


def status(out_dir: Path) -> dict[str, Any]:
    """Count persisted coverage without initializing a DB or printing grades or row keys."""
    db = warehouse_path(out_dir / WAREHOUSE)
    if not db.exists():
        return {"status": "absent"}
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        counts = dict(
            conn.execute("""SELECT count(*) AS atoms, count(s.atom_id) AS semantic_rows,
            count(CASE WHEN length(s.embedding_f32)>0 THEN 1 END) AS embedding_rows,
            count(CASE WHEN m.book_valid=1 AND m.taste_valid=1
                       AND m.atom_kind IN ('binary_market','field_market') THEN 1 END) AS standalone,
            count(CASE WHEN m.book_valid=1 AND m.taste_valid=1
                       AND m.atom_kind IN ('binary_market','field_market')
                       AND length(s.embedding_f32)>0 THEN 1 END) AS standalone_with_embedding,
            count(CASE WHEN m.book_valid=1 AND m.taste_valid=1
                       AND m.atom_kind='field_outcome_leg' THEN 1 END) AS field_legs
            FROM market_atoms m LEFT JOIN atom_semantics s USING(atom_id)""").fetchone()
        )
        for table in (
            "catalog_snapshots",
            "unified_judgments",
            "prospective_predictions",
            "run_metadata",
        ):
            counts[table] = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        counts["ledger"] = dict(
            conn.execute("SELECT status,count(*) FROM spend_ledger GROUP BY status")
        )

        def tier2_counts(table):
            if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone():
                return {}
            return dict(
                conn.execute(f"SELECT status,count(*) FROM {table} GROUP BY status")
            )

        stages = {}
        for key, payload, updated in conn.execute(
            "SELECT key,value_json,updated_at FROM run_metadata WHERE key GLOB ? ORDER BY key",
            (_PREFIX + "*",),
        ):
            record = json.loads(payload)
            stages[key[len(_PREFIX) :]] = {
                "state": record["state"],
                "attempts": record["attempts"],
                "updated_at": updated,
            }
        from .semantics import semantic_status

        return {
            "tier1": semantic_status(conn, current_scope=True),
            "tier2": tier2_counts("tier2_verdicts"),
            "tier2_development": tier2_counts("tier2_development_verdicts"),
            "status": "ready" if counts["atoms"] else "empty",
            "counts": counts,
            "stages": stages,
        }
