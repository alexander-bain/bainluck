"""Read-only Bain Luck PostgreSQL -> compressed SQLite exporter (v2).

Upgrades the v1 snapshot exporter to also capture lifetime volume, rules text,
creation timestamp, Polymarket event ID, and open interest from
FuturesMarket.open_interest.
Strictly read-only (REPEATABLE READ READ ONLY + ROLLBACK, no database writes).
"""

from __future__ import annotations

import argparse
import csv
import datetime
import fcntl
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

SQL = """-- One consistent PostgreSQL SELECT for an approved read-only analytics connection.
-- No dependence on a game, account, grade, assignment or exposure table.
-- Include event-linked contracts and open rows past a posted deadline for reconciliation.
WITH inventory AS (
  SELECT m.id AS market_id, m.source, m.external_id AS market_external_id,
         m.name AS market_title, m.category, m.llm_sport_category, m.market_type,
         m.group_id, m.mutually_exclusive,
         CASE WHEN m.event_id IS NULL THEN 0 ELSE 1 END AS event_linked,
         m.status, m.resolution_date, m.updated_at AS market_row_revision,
         m.volume_24h, m.volume_updated_at,
         m.volume AS lifetime_volume,
         m.description AS rules_text,
         m.created_at,
         m.market_metadata->>'polymarket_event_id' AS polymarket_event_id,
         m.open_interest AS open_interest
    FROM futures_markets m
   WHERE m.status = 'open' AND m.source IN ('kalshi', 'polymarket')
),
bounds AS (
  SELECT count(*) AS all_market_rows,
         sum(event_linked) AS event_linked_rows,
         sum(CASE WHEN lower(category)='prop' THEN 1 ELSE 0 END) AS explicit_prop_rows
    FROM inventory
)
SELECT CURRENT_TIMESTAMP AS read_at, b.all_market_rows, b.event_linked_rows,
       b.explicit_prop_rows, m.*, o.id AS outcome_id, o.external_id AS outcome_external_id,
       o.name AS outcome_title, o.current_probability AS raw_probability,
       o.last_updated AS outcome_row_revision, o.is_winner, o.resolution_source
  FROM inventory m CROSS JOIN bounds b
  LEFT JOIN futures_outcomes o ON o.market_id=m.market_id;
"""

BOUNDARY_FIELDS = (
    "read_at",
    "all_market_rows",
    "event_linked_rows",
    "explicit_prop_rows",
)

MARKET_FIELDS = (
    "market_id",
    "source",
    "market_external_id",
    "market_title",
    "category",
    "llm_sport_category",
    "market_type",
    "group_id",
    "mutually_exclusive",
    "event_linked",
    "status",
    "resolution_date",
    "market_row_revision",
    "volume_24h",
    "volume_updated_at",
    "lifetime_volume",
    "rules_text",
    "created_at",
    "polymarket_event_id",
    "open_interest",
)

OUTCOME_FIELDS = (
    "outcome_id",
    "outcome_external_id",
    "outcome_title",
    "raw_probability",
    "outcome_row_revision",
    "is_winner",
    "resolution_source",
)

FIELDS = list(BOUNDARY_FIELDS + MARKET_FIELDS + OUTCOME_FIELDS)

MARKET_SCHEMA_SQL = """
PRAGMA foreign_keys=ON;
CREATE TABLE markets(
  market_id INTEGER PRIMARY KEY,
  source TEXT NOT NULL,
  market_external_id TEXT NOT NULL,
  market_title TEXT NOT NULL,
  category TEXT,
  llm_sport_category TEXT,
  market_type TEXT,
  group_id TEXT,
  mutually_exclusive TEXT,
  event_linked INTEGER NOT NULL,
  status TEXT NOT NULL,
  resolution_date TEXT,
  market_row_revision TEXT,
  volume_24h INTEGER,
  volume_updated_at TEXT,
  lifetime_volume INTEGER,
  rules_text TEXT,
  created_at TEXT,
  polymarket_event_id TEXT,
  open_interest REAL,
  UNIQUE(source, market_external_id)
);
CREATE TABLE outcomes(
  market_id INTEGER NOT NULL REFERENCES markets(market_id),
  outcome_id INTEGER PRIMARY KEY,
  outcome_external_id TEXT NOT NULL,
  outcome_title TEXT NOT NULL,
  raw_probability REAL,
  outcome_row_revision TEXT,
  is_winner TEXT,
  resolution_source TEXT,
  UNIQUE(market_id, outcome_external_id)
);
CREATE INDEX market_topic ON markets(llm_sport_category, category);
CREATE INDEX market_poly_event ON markets(polymarket_event_id);
CREATE TABLE coverage(
  as_of_utc TEXT,
  markets INTEGER,
  event_linked INTEGER,
  explicit_props INTEGER,
  outcomes INTEGER
);
"""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_float(value: str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _parse_int(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except ValueError:
        try:
            return int(float(value))
        except ValueError:
            return None


def psql_program(output_csv_name: str = "market_rows.csv") -> str:
    query = " ".join(
        line.strip() for line in SQL.splitlines() if not line.startswith("--")
    ).strip().rstrip(";")
    return (
        "\\set ON_ERROR_STOP on\n"
        "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
        "SET LOCAL lock_timeout = '3s';\n"
        "SET LOCAL statement_timeout = '120s';\n"
        "SET LOCAL TIME ZONE 'UTC';\n"
        "SET LOCAL client_encoding='UTF8';\n"
        f"\\copy ({query}) TO '{output_csv_name}' WITH (FORMAT csv, HEADER true, NULL '\\N')\n"
        "ROLLBACK;\n"
    )


def export_csv(
    work: Path,
    *,
    app: str = "bainluck",
    database_url: str | None = None,
) -> Path:
    sql_file = work / "read.sql"
    csv_file = work / "market_rows.csv"
    sql_file.write_text(psql_program(csv_file.name), encoding="utf-8")

    if database_url is not None:
        if not shutil.which("psql"):
            raise RuntimeError("Install the PostgreSQL client (psql) first.")
        result = subprocess.run(
            [
                "psql",
                "--no-psqlrc",
                "--dbname",
                database_url,
                "--file",
                str(sql_file.name),
            ],
            cwd=work,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=240,
            check=False,
        )
        if result.returncode or not csv_file.exists():
            msg = (result.stdout + result.stderr).lower()
            if b"timeout" in msg or b"timed out" in msg:
                raise RuntimeError(
                    "The query or connection timed out. No finished file was created."
                )
            raise RuntimeError(
                "PostgreSQL could not finish the read. Check local connection settings. "
                "Keep connection details private."
            )
        return csv_file

    if not shutil.which("heroku") or not shutil.which("psql"):
        raise RuntimeError(
            "Install the Heroku CLI and PostgreSQL client (psql) first. "
            "Neither needs a local database server."
        )
    print(
        f"Reading open Kalshi and Polymarket listings from {app} (v2 read-only). "
        "No database changes.",
        flush=True,
    )
    result = subprocess.run(
        ["heroku", "pg:psql", "--app", app, "--file", str(sql_file.name)],
        cwd=work,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=240,
        check=False,
    )
    if result.returncode or not csv_file.exists():
        msg = (result.stdout + result.stderr).lower()
        if b"login" in msg or b"logged in" in msg:
            raise RuntimeError("Run `heroku login` in Terminal, then retry.")
        if b"permission" in msg or b"access" in msg:
            raise RuntimeError(
                "Heroku denied access. Check the signed-in account's Bain Luck database access."
            )
        if b"timeout" in msg or b"timed out" in msg:
            raise RuntimeError(
                "The query or connection timed out. No finished file was created."
            )
        raise RuntimeError(
            "Heroku could not finish the read. Check `heroku auth:whoami` and `psql --version` locally. "
            "Keep connection details private."
        )
    return csv_file


def build_sqlite_from_csv(csv_path: Path, sqlite_path: Path) -> dict[str, Any]:
    csv.field_size_limit(32 * 1024 * 1024)
    n_boundary = len(BOUNDARY_FIELDS)
    n_market = len(MARKET_FIELDS)
    idx_source = n_boundary + 1
    idx_status = n_boundary + 10
    idx_lifetime_vol = n_boundary + MARKET_FIELDS.index("lifetime_volume")
    idx_open_interest = n_boundary + MARKET_FIELDS.index("open_interest")
    idx_outcome_start = n_boundary + n_market

    placeholders_m = ",".join("?" for _ in MARKET_FIELDS)
    placeholders_o = ",".join("?" for _ in range(1 + len(OUTCOME_FIELDS)))

    with closing(sqlite3.connect(str(sqlite_path))) as db:
        db.executescript(MARKET_SCHEMA_SQL)
        boundary: list[str] | None = None
        markets_with_lifetime_vol = 0
        markets_with_rules_text = 0
        markets_with_created_at = 0
        markets_with_poly_event_id = 0
        markets_with_open_interest = 0
        seen_markets: set[int] = set()

        with csv_path.open(encoding="utf-8", newline="") as f:
            rows = csv.reader(f, strict=True)
            header = next(rows, None)
            if header != FIELDS:
                raise ValueError(f"Unexpected export columns: {header!r}")
            for raw_row in rows:
                if len(raw_row) != len(FIELDS):
                    raise ValueError(
                        f"Unexpected row length {len(raw_row)} != {len(FIELDS)}"
                    )
                if boundary is None:
                    boundary = raw_row[:n_boundary]
                elif boundary != raw_row[:n_boundary]:
                    raise ValueError("Inconsistent snapshot boundary across rows.")
                row: list[Any] = [None if x == r"\N" else x for x in raw_row]
                if row[idx_source] not in ("kalshi", "polymarket") or row[idx_status] != "open":
                    raise ValueError(
                        f"Unexpected market source/status: {row[idx_source]!r}/{row[idx_status]!r}"
                    )
                market_id = int(row[n_boundary])
                if market_id not in seen_markets:
                    seen_markets.add(market_id)
                    mvals = list(row[n_boundary:idx_outcome_start])
                    mvals[0] = market_id
                    mvals[9] = int(mvals[9])
                    mvals[13] = _parse_int(mvals[13])
                    mvals[15] = _parse_int(row[idx_lifetime_vol])
                    mvals[19] = _parse_float(row[idx_open_interest])
                    if mvals[15] is not None:
                        markets_with_lifetime_vol += 1
                    if mvals[16]:
                        markets_with_rules_text += 1
                    if mvals[17]:
                        markets_with_created_at += 1
                    if mvals[18]:
                        markets_with_poly_event_id += 1
                    if mvals[19] is not None:
                        markets_with_open_interest += 1
                    db.execute(
                        f"INSERT INTO markets VALUES({placeholders_m}) ON CONFLICT(market_id) DO NOTHING",
                        mvals,
                    )
                if row[idx_outcome_start] is not None:
                    ovals = [market_id] + row[idx_outcome_start:]
                    ovals[1] = int(ovals[1])
                    ovals[4] = _parse_float(ovals[4])
                    db.execute(
                        f"INSERT INTO outcomes VALUES({placeholders_o})",
                        ovals,
                    )

        if not boundary:
            raise ValueError("Empty snapshot.")
        totals = db.execute(
            "SELECT count(*), coalesce(sum(event_linked), 0), "
            "coalesce(sum(CASE WHEN lower(category)='prop' THEN 1 ELSE 0 END), 0) "
            "FROM markets"
        ).fetchone()
        if totals != tuple(map(int, boundary[1:])):
            raise ValueError(
                f"Incomplete export: SQLite {totals} != boundary {boundary[1:]}"
            )
        outcome_count = db.execute("SELECT count(*) FROM outcomes").fetchone()[0]
        db.execute(
            "INSERT INTO coverage VALUES(?,?,?,?,?)",
            [boundary[0], *totals, outcome_count],
        )
        db.commit()
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("SQLite integrity_check failed.")
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("SQLite foreign_key_check failed.")

    return {
        "schema_version": "v2",
        "as_of_utc": boundary[0],
        "total_markets": totals[0],
        "event_linked_markets": totals[1],
        "explicit_prop_markets": totals[2],
        "total_outcomes": outcome_count,
        "markets_with_lifetime_volume": markets_with_lifetime_vol,
        "markets_with_rules_text": markets_with_rules_text,
        "markets_with_created_at": markets_with_created_at,
        "markets_with_polymarket_event_id": markets_with_poly_event_id,
        "markets_with_open_interest": markets_with_open_interest,
        "market_columns": list(MARKET_FIELDS),
        "outcome_columns": list(OUTCOME_FIELDS),
    }


def pack_sqlite(sqlite_path: Path, dest_gz: Path) -> str:
    tmp_gz = dest_gz.with_suffix(dest_gz.suffix + ".tmp")
    if dest_gz.exists():
        raise FileExistsError(f"Output already exists: {dest_gz}")
    with sqlite_path.open("rb") as src, gzip.open(tmp_gz, "xb", compresslevel=4) as out:
        shutil.copyfileobj(src, out)
    os.link(tmp_gz, dest_gz)
    tmp_gz.unlink()
    return _sha256_file(dest_gz)


def write_manifest(dest_gz: Path, manifest_data: dict[str, Any]) -> Path:
    manifest_path = dest_gz.with_name(dest_gz.name.replace(".sqlite.gz", ".manifest.json"))
    if manifest_path == dest_gz:
        manifest_path = dest_gz.with_suffix(".manifest.json")
    manifest_path.write_text(
        json.dumps(manifest_data, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest_path


REQUIRED_V2_MARKET_COLUMNS = (
    "lifetime_volume",
    "rules_text",
    "created_at",
    "polymarket_event_id",
    "open_interest",
)


def verify_snapshot_manifest(gz_path: Path, manifest_path: Path) -> dict[str, Any]:
    """Read-only verification of a packed v2 snapshot against its manifest."""
    if not gz_path.exists():
        raise ValueError(f"Snapshot archive not found: {gz_path}")
    if not manifest_path.exists():
        raise ValueError(f"Snapshot manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Snapshot manifest must be a JSON object.")

    actual_bytes = gz_path.stat().st_size
    if actual_bytes != manifest.get("output_bytes"):
        raise ValueError(
            f"Archive size mismatch: {actual_bytes} != {manifest.get('output_bytes')}"
        )
    actual_gz_sha = _sha256_file(gz_path)
    if actual_gz_sha != manifest.get("gzip_sha256"):
        raise ValueError("Archive gzip_sha256 mismatch.")

    with tempfile.TemporaryDirectory(prefix=".verify-v2-") as tmp:
        sqlite_path = Path(tmp) / "catalog.sqlite"
        with gzip.open(gz_path, "rb") as src, sqlite_path.open("wb") as out:
            shutil.copyfileobj(src, out)
        actual_sqlite_sha = _sha256_file(sqlite_path)
        if actual_sqlite_sha != manifest.get("sqlite_sha256"):
            raise ValueError("Decompressed sqlite_sha256 mismatch.")

        uri = f"file:{sqlite_path}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("SQLite integrity_check failed.")
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValueError("SQLite foreign_key_check failed.")

            market_cols = {
                row[1] for row in db.execute("PRAGMA table_info(markets)").fetchall()
            }
            missing_v2 = [c for c in REQUIRED_V2_MARKET_COLUMNS if c not in market_cols]
            if missing_v2:
                raise ValueError(f"Missing required v2 market columns: {missing_v2}")
            missing_markets = [c for c in MARKET_FIELDS if c not in market_cols]
            if missing_markets:
                raise ValueError(f"Missing market columns: {missing_markets}")

            outcome_cols = {
                row[1] for row in db.execute("PRAGMA table_info(outcomes)").fetchall()
            }
            expected_outcome_cols = ("market_id",) + OUTCOME_FIELDS
            missing_outcomes = [
                c for c in expected_outcome_cols if c not in outcome_cols
            ]
            if missing_outcomes:
                raise ValueError(f"Missing outcome columns: {missing_outcomes}")

            coverage_rows = db.execute(
                "SELECT as_of_utc, markets, event_linked, explicit_props, outcomes "
                "FROM coverage"
            ).fetchall()
            if len(coverage_rows) != 1:
                raise ValueError(
                    f"Expected exactly 1 coverage row, found {len(coverage_rows)}."
                )
            cov = coverage_rows[0]

            actual_totals = db.execute(
                "SELECT count(*), coalesce(sum(event_linked), 0), "
                "coalesce(sum(CASE WHEN lower(category)='prop' THEN 1 ELSE 0 END), 0) "
                "FROM markets"
            ).fetchone()
            actual_outcomes = db.execute("SELECT count(*) FROM outcomes").fetchone()[0]
            if (cov[1], cov[2], cov[3], cov[4]) != (*actual_totals, actual_outcomes):
                raise ValueError(
                    f"Coverage table {cov[1:]} does not match SQLite counts "
                    f"{(*actual_totals, actual_outcomes)}."
                )
            expected_manifest_tuple = (
                manifest.get("as_of_utc"),
                manifest.get("total_markets"),
                manifest.get("event_linked_markets"),
                manifest.get("explicit_prop_markets"),
                manifest.get("total_outcomes"),
            )
            if cov != expected_manifest_tuple:
                raise ValueError(
                    f"Coverage table {cov} does not match manifest {expected_manifest_tuple}."
                )

            v2_counts = db.execute(
                "SELECT "
                "coalesce(sum(CASE WHEN lifetime_volume IS NOT NULL THEN 1 ELSE 0 END), 0), "
                "coalesce(sum(CASE WHEN rules_text IS NOT NULL AND rules_text != '' THEN 1 ELSE 0 END), 0), "
                "coalesce(sum(CASE WHEN created_at IS NOT NULL AND created_at != '' THEN 1 ELSE 0 END), 0), "
                "coalesce(sum(CASE WHEN polymarket_event_id IS NOT NULL AND polymarket_event_id != '' THEN 1 ELSE 0 END), 0), "
                "coalesce(sum(CASE WHEN open_interest IS NOT NULL THEN 1 ELSE 0 END), 0) "
                "FROM markets"
            ).fetchone()
            expected_v2_counts = (
                manifest.get("markets_with_lifetime_volume"),
                manifest.get("markets_with_rules_text"),
                manifest.get("markets_with_created_at"),
                manifest.get("markets_with_polymarket_event_id"),
                manifest.get("markets_with_open_interest"),
            )
            if v2_counts != expected_v2_counts:
                raise ValueError(
                    f"v2 coverage counts {v2_counts} do not match manifest "
                    f"{expected_v2_counts}."
                )

    return manifest


def _parse_iso_utc(raw: str | None) -> datetime.datetime:
    if not raw or not isinstance(raw, str):
        raise ValueError(f"Missing or invalid as_of_utc timestamp: {raw!r}")
    text = raw.strip().replace(" ", "T", 1)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    # PostgreSQL CURRENT_TIMESTAMP formats UTC offset as '+00' instead of '+00:00'.
    text = re.sub(r"([+-]\d{2})$", r"\1:00", text)
    try:
        dt = datetime.datetime.fromisoformat(text)
    except ValueError as parse_err:
        raise ValueError(f"Invalid as_of_utc timestamp: {raw!r}") from parse_err
    if dt.tzinfo is None:
        raise ValueError(f"Naive as_of_utc timestamp is not allowed: {raw!r}")
    return dt.astimezone(datetime.timezone.utc)


def _immutable_archive_name(source_name: str, gzip_sha256: str) -> str:
    digest_tag = gzip_sha256[:12]
    if source_name.endswith(".sqlite.gz"):
        stem = source_name[: -len(".sqlite.gz")]
        if stem.endswith(f"-{digest_tag}"):
            return source_name
        return f"{stem}-{digest_tag}.sqlite.gz"
    if source_name.endswith(f"-{digest_tag}"):
        return source_name
    return f"{source_name}-{digest_tag}"


def promote_verified_snapshot(
    gz_path: Path,
    manifest_path: Path,
    current_dir: Path,
) -> dict[str, Any]:
    """Verify a candidate snapshot and atomically promote it if strictly newer.

    Committed archives are immutable (content-addressed filenames linked via
    ``os.link`` without overwrite). Distinct per-call staging files are used,
    and freshness comparison + archive commit + manifest switch + verification
    are serialized under an advisory file lock on ``current_dir/.promote.lock``.
    """
    candidate = verify_snapshot_manifest(gz_path, manifest_path)
    candidate_as_of = _parse_iso_utc(candidate.get("as_of_utc"))

    current_dir.mkdir(parents=True, exist_ok=True)
    lock_path = current_dir / ".promote.lock"
    current_manifest_path = current_dir / "current.manifest.json"
    dest_name = _immutable_archive_name(gz_path.name, candidate["gzip_sha256"])
    dest_gz = current_dir / dest_name

    with lock_path.open("a+b") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            if current_manifest_path.exists():
                existing_raw = json.loads(
                    current_manifest_path.read_text(encoding="utf-8")
                )
                if not isinstance(existing_raw, dict) or not existing_raw.get(
                    "output_file"
                ):
                    raise ValueError("Existing current.manifest.json is invalid.")
                existing_gz_path = current_dir / str(existing_raw["output_file"])
                existing = verify_snapshot_manifest(
                    existing_gz_path, current_manifest_path
                )
                existing_as_of = _parse_iso_utc(existing.get("as_of_utc"))
                if candidate_as_of <= existing_as_of:
                    raise ValueError(
                        f"Candidate snapshot ({candidate_as_of.isoformat()}) is not newer "
                        f"than current promoted snapshot ({existing_as_of.isoformat()})."
                    )

            tmp_gz: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    dir=current_dir,
                    prefix=f".{dest_name}.",
                    suffix=".tmp",
                    delete=False,
                ) as tf_gz:
                    tmp_gz = Path(tf_gz.name)
                    with gz_path.open("rb") as src_gz:
                        shutil.copyfileobj(src_gz, tf_gz)
                    tf_gz.flush()
                    os.fsync(tf_gz.fileno())
                try:
                    os.link(tmp_gz, dest_gz)
                except FileExistsError:
                    if (
                        dest_gz.stat().st_size != candidate["output_bytes"]
                        or _sha256_file(dest_gz) != candidate["gzip_sha256"]
                    ):
                        raise ValueError(
                            f"Immutable archive path collision for {dest_name}."
                        )
            finally:
                if tmp_gz is not None:
                    tmp_gz.unlink(missing_ok=True)

            promoted_manifest = {**candidate, "output_file": dest_name}
            tmp_manifest: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=current_dir,
                    prefix=".current.manifest.",
                    suffix=".tmp",
                    delete=False,
                ) as tf_manifest:
                    tmp_manifest = Path(tf_manifest.name)
                    tf_manifest.write(
                        json.dumps(promoted_manifest, indent=2, sort_keys=True) + "\n"
                    )
                    tf_manifest.flush()
                    os.fsync(tf_manifest.fileno())
                os.replace(tmp_manifest, current_manifest_path)
            except BaseException:
                if tmp_manifest is not None:
                    tmp_manifest.unlink(missing_ok=True)
                raise

            promoted = verify_snapshot_manifest(dest_gz, current_manifest_path)
            return {**promoted, "promoted_manifest_file": str(current_manifest_path)}
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def run_export(
    output_dir: Path | None = None,
    *,
    app: str = "bainluck",
    database_url: str | None = None,
    csv_exporter: Callable[[Path], Path] | None = None,
    now_utc: datetime.datetime | None = None,
    promote_to: Path | None = None,
) -> dict[str, Any]:
    os.umask(0o077)
    folder = (output_dir or Path(__file__).resolve().parent).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = (now_utc or datetime.datetime.now(datetime.timezone.utc)).astimezone(
        datetime.timezone.utc
    )
    ts = stamp.strftime("%Y%m%d-%H%M%S")
    dest_gz = folder / f"bainluck-markets-v2-{ts}.sqlite.gz"

    with tempfile.TemporaryDirectory(prefix=".catalog-v2-", dir=folder) as tmp:
        work = Path(tmp)
        csv_path = (
            csv_exporter(work)
            if csv_exporter is not None
            else export_csv(work, app=app, database_url=database_url)
        )
        sqlite_path = work / "catalog.sqlite"
        summary = build_sqlite_from_csv(csv_path, sqlite_path)
        sqlite_sha256 = _sha256_file(sqlite_path)
        gz_sha256 = pack_sqlite(sqlite_path, dest_gz)

    manifest = {
        **summary,
        "output_file": dest_gz.name,
        "output_bytes": dest_gz.stat().st_size,
        "gzip_sha256": gz_sha256,
        "sqlite_sha256": sqlite_sha256,
    }
    manifest_path = write_manifest(dest_gz, manifest)
    try:
        verify_snapshot_manifest(dest_gz, manifest_path)
    except BaseException:
        dest_gz.unlink(missing_ok=True)
        manifest_path.unlink(missing_ok=True)
        raise

    result = {**manifest, "manifest_file": str(manifest_path)}
    if promote_to is not None:
        promoted = promote_verified_snapshot(dest_gz, manifest_path, promote_to)
        result["promoted_manifest_file"] = promoted["promoted_manifest_file"]
    return result


def _parse_cli_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only Bain Luck PostgreSQL -> compressed SQLite exporter (v2)."
    )
    parser.add_argument(
        "output_dir",
        nargs="?",
        type=Path,
        default=None,
        help="Directory to write the snapshot archive and manifest.",
    )
    parser.add_argument(
        "--promote-to",
        type=Path,
        default=None,
        help="Directory to atomically promote verified current.manifest.json and archive.",
    )
    parser.add_argument(
        "--app",
        default="bainluck",
        help="Heroku app name when --database-url is not provided.",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="Explicit PostgreSQL connection URL (read-only session enforced).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_cli_args(argv)
    try:
        manifest = run_export(
            args.output_dir,
            app=args.app,
            database_url=args.database_url,
            promote_to=args.promote_to,
        )
    except (RuntimeError, ValueError) as exc:
        msg = (
            str(exc)
            if isinstance(exc, RuntimeError)
            else f"The data did not pass the export checks ({exc}). No valid file was created."
        )
        sys.exit(msg)
    except (OSError, sqlite3.Error, csv.Error, subprocess.SubprocessError) as exc:
        sys.exit(
            f"Export stopped ({type(exc).__name__}). Do not share credentials or terminal logs."
        )
    print(f"Saved {manifest['output_file']} and manifest.")
    if manifest.get("promoted_manifest_file"):
        print("Promoted verified snapshot to current.manifest.json.")
    print(
        f"{manifest['total_markets']:,} open markets, "
        f"{manifest['event_linked_markets']:,} linked to events, "
        f"{manifest['total_outcomes']:,} outcomes."
    )
    print(
        f"v2 coverage: lifetime_volume={manifest['markets_with_lifetime_volume']:,}, "
        f"rules_text={manifest['markets_with_rules_text']:,}, "
        f"created_at={manifest['markets_with_created_at']:,}, "
        f"polymarket_event_id={manifest['markets_with_polymarket_event_id']:,}, "
        f"open_interest={manifest['markets_with_open_interest']:,}."
    )


if __name__ == "__main__":
    main()
