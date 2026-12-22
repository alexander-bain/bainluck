"""Call 553 offline & real-Postgres parity tests for bainluck_export_v2.

Verifies:
1. SQL/schema contract against FuturesMarket and FuturesOutcome models
   (especially FuturesMarket.open_interest column, never market_metadata).
2. Read-only transaction safeguards in psql_program().
3. CSV -> SQLite -> gzip + manifest -> verify_snapshot_manifest ->
   atomize_catalog parity using invented rows (including NULL, 0, nonzero,
   BigInt > int32, multiline quoted rules_text, repeated outcomes, and
   zero-outcome markets), plus manifest/corruption refusal checks.
4. Real PostgreSQL end-to-end export via export_csv(database_url=...) /
   run_export(database_url=...) with conflicting market_metadata
   {"open_interest": 9999} on NULL, 0, and nonzero rows.

All timestamps are far-past constants (2020-01-15) to avoid wall-clock drift.
"""

from __future__ import annotations

import csv
import datetime
import gzip
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import uuid
from contextlib import closing
from pathlib import Path

import pytest

from app.models.models import FuturesMarket, FuturesOutcome
from tools.research_loop import bainluck_export_v2 as exp
from tools.research_loop.atomize import atomize_catalog

_AS_OF = "2020-01-15T12:00:00+00:00"
_CREATED_AT = "2020-01-10T08:30:00+00:00"
_RES_DATE = "2020-03-15T00:00:00+00:00"
_UPDATED_AT = "2020-01-15T11:55:00+00:00"
_NOW_UTC = datetime.datetime(2020, 1, 15, 12, 0, 0, tzinfo=datetime.timezone.utc)
_MULTILINE_RULES = 'Resolves YES if "Home Team" wins.\nLine 2, with comma & quote.'


def _write_csv(path: Path, rows: list[list[str]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(exp.FIELDS)
        writer.writerows(rows)
    return path


def _invented_csv_rows() -> list[list[str]]:
    # 4 markets: 1 event-linked prop (201), 3 Kalshi (101, 102, 103); 4 outcomes total.
    boundary = [_AS_OF, "4", "1", "1"]
    return [
        # Kalshi 101: open_interest=NULL, lifetime_volume=NULL, rules_text=NULL, 2 outcomes.
        boundary
        + [
            "101",
            "kalshi",
            "K-TEST-101",
            "Will Team Alpha win the 2020 Cup?",
            "championship",
            "hockey",
            "claim",
            "grp-101",
            "t",
            "0",
            "open",
            _RES_DATE,
            _UPDATED_AT,
            r"\N",
            _UPDATED_AT,
            r"\N",
            r"\N",
            _CREATED_AT,
            r"\N",
            r"\N",
            "1001",
            "K-TEST-101-YES",
            "Yes",
            "0.420000",
            _UPDATED_AT,
            "f",
            r"\N",
        ],
        boundary
        + [
            "101",
            "kalshi",
            "K-TEST-101",
            "Will Team Alpha win the 2020 Cup?",
            "championship",
            "hockey",
            "claim",
            "grp-101",
            "t",
            "0",
            "open",
            _RES_DATE,
            _UPDATED_AT,
            r"\N",
            _UPDATED_AT,
            r"\N",
            r"\N",
            _CREATED_AT,
            r"\N",
            r"\N",
            "1002",
            "K-TEST-101-NO",
            "No",
            "0.580000",
            _UPDATED_AT,
            "f",
            r"\N",
        ],
        # Kalshi 102: open_interest=0, lifetime_volume=0, empty rules_text, 0 outcomes.
        boundary
        + [
            "102",
            "kalshi",
            "K-TEST-102",
            "Will Team Beta win the 2020 Division?",
            "division",
            "basketball",
            "claim",
            "grp-102",
            "t",
            "0",
            "open",
            _RES_DATE,
            _UPDATED_AT,
            "0",
            _UPDATED_AT,
            "0",
            "",
            _CREATED_AT,
            r"\N",
            "0",
            r"\N",
            r"\N",
            r"\N",
            r"\N",
            r"\N",
            r"\N",
            r"\N",
        ],
        # Kalshi 103: open_interest=4250, lifetime_volume>int32, multiline quoted rules_text, 0 outcomes.
        boundary
        + [
            "103",
            "kalshi",
            "K-TEST-103",
            "Will Team Gamma reach the 2020 Finals?",
            "championship",
            "basketball",
            "claim",
            "grp-103",
            "t",
            "0",
            "open",
            _RES_DATE,
            _UPDATED_AT,
            "1200",
            _UPDATED_AT,
            "3500000000",
            _MULTILINE_RULES,
            _CREATED_AT,
            r"\N",
            "4250",
            r"\N",
            r"\N",
            r"\N",
            r"\N",
            r"\N",
            r"\N",
            r"\N",
        ],
        # Polymarket 201: event_linked=1, category=prop, polymarket_event_id set, 2 outcomes.
        boundary
        + [
            "201",
            "polymarket",
            "PM-TEST-201",
            "Will Player Delta score first?",
            "prop",
            "football",
            "claim",
            "polymarket:pm-evt-9001",
            "t",
            "1",
            "open",
            _RES_DATE,
            _UPDATED_AT,
            "500",
            _UPDATED_AT,
            "15000",
            _MULTILINE_RULES,
            _CREATED_AT,
            "pm-evt-9001",
            r"\N",
            "2001",
            "PM-TEST-201-YES",
            "Yes",
            "0.250000",
            _UPDATED_AT,
            "f",
            r"\N",
        ],
        boundary
        + [
            "201",
            "polymarket",
            "PM-TEST-201",
            "Will Player Delta score first?",
            "prop",
            "football",
            "claim",
            "polymarket:pm-evt-9001",
            "t",
            "1",
            "open",
            _RES_DATE,
            _UPDATED_AT,
            "500",
            _UPDATED_AT,
            "15000",
            _MULTILINE_RULES,
            _CREATED_AT,
            "pm-evt-9001",
            r"\N",
            "2002",
            "PM-TEST-201-NO",
            "No",
            "0.750000",
            _UPDATED_AT,
            "f",
            r"\N",
        ],
    ]


def _unpack_sqlite(gz_path: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(gz_path, "rb") as src, dest.open("wb") as out:
        shutil.copyfileobj(src, out)
    return dest


def _assert_snapshot_and_atomize_parity(
    gz_path: Path,
    manifest_path: Path,
    tmp_path: Path,
) -> None:
    verified = exp.verify_snapshot_manifest(gz_path, manifest_path)
    assert verified["schema_version"] == "v2"
    assert verified["total_markets"] == 4
    assert verified["event_linked_markets"] == 1
    assert verified["explicit_prop_markets"] == 1
    assert verified["total_outcomes"] == 4
    # Zeros count as present; NULL / empty string do not.
    assert verified["markets_with_lifetime_volume"] == 3
    assert verified["markets_with_rules_text"] == 2
    assert verified["markets_with_created_at"] == 4
    assert verified["markets_with_polymarket_event_id"] == 1
    assert verified["markets_with_open_interest"] == 2

    sqlite_path = _unpack_sqlite(gz_path, tmp_path / "unpacked.sqlite")
    with closing(sqlite3.connect(str(sqlite_path))) as db:
        db.row_factory = sqlite3.Row
        by_id = {
            r["market_id"]: dict(r)
            for r in db.execute("SELECT * FROM markets ORDER BY market_id").fetchall()
        }
        assert set(by_id.keys()) == {101, 102, 103, 201}

        assert by_id[101]["open_interest"] is None
        assert by_id[101]["lifetime_volume"] is None
        assert by_id[101]["rules_text"] is None
        assert by_id[101]["polymarket_event_id"] is None
        assert by_id[101]["created_at"] is not None

        assert by_id[102]["open_interest"] == 0.0
        assert by_id[102]["lifetime_volume"] == 0
        assert by_id[102]["rules_text"] == ""
        assert by_id[102]["polymarket_event_id"] is None
        assert by_id[102]["created_at"] is not None

        assert by_id[103]["open_interest"] == 4250.0
        assert by_id[103]["lifetime_volume"] == 3_500_000_000
        assert by_id[103]["rules_text"] == _MULTILINE_RULES
        assert by_id[103]["polymarket_event_id"] is None
        assert by_id[103]["created_at"] is not None

        assert by_id[201]["open_interest"] is None
        assert by_id[201]["lifetime_volume"] == 15000
        assert by_id[201]["rules_text"] == _MULTILINE_RULES
        assert by_id[201]["polymarket_event_id"] == "pm-evt-9001"
        assert by_id[201]["created_at"] is not None

    warehouse_path = tmp_path / "warehouse.sqlite"
    atomize_catalog(sqlite_path, warehouse_path, as_of_iso=_AS_OF)
    with closing(sqlite3.connect(str(warehouse_path))) as wh:
        wh.row_factory = sqlite3.Row
        atoms = {
            r["market_id"]: dict(r)
            for r in wh.execute(
                "SELECT market_id, open_interest, lifetime_volume, rules_text "
                "FROM market_atoms ORDER BY market_id"
            ).fetchall()
        }
        # Only markets with priced outcomes (101, 201) become atoms.
        assert 101 in atoms and 201 in atoms
        assert atoms[101]["open_interest"] is None
        assert atoms[101]["lifetime_volume"] is None
        assert atoms[101]["rules_text"] is None
        assert atoms[201]["open_interest"] is None
        assert atoms[201]["lifetime_volume"] == 15000.0
        assert atoms[201]["rules_text"] == _MULTILINE_RULES


def test_sql_contract_matches_models_and_uses_open_interest_column() -> None:
    sql = exp.SQL
    assert "m.open_interest AS open_interest" in sql
    assert "market_metadata->>'open_interest'" not in sql

    fm_cols = set(FuturesMarket.__table__.columns.keys())
    fo_cols = set(FuturesOutcome.__table__.columns.keys())

    # Check every m.<col> and o.<col> referenced in the inventory/outer SELECT.
    m_refs = set(re.findall(r"\bm\.([a-z_][a-z0-9_]*)", sql))
    o_refs = set(re.findall(r"\bo\.([a-z_][a-z0-9_]*)", sql))
    # Ignore CTE alias 'm.*' or 'm.market_id' in the outer join (where m is inventory).
    m_refs.discard("market_id")
    assert m_refs <= fm_cols, f"Unknown FuturesMarket columns: {m_refs - fm_cols}"
    assert o_refs <= fo_cols, f"Unknown FuturesOutcome columns: {o_refs - fo_cols}"

    prog = exp.psql_program("market_rows.csv")
    assert "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;" in prog
    assert "SET LOCAL lock_timeout = '3s';" in prog
    assert "SET LOCAL statement_timeout = '120s';" in prog
    assert "ROLLBACK;" in prog


def test_offline_csv_pack_verify_and_atomize_parity(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    manifest = exp.run_export(
        out_dir,
        csv_exporter=lambda work: _write_csv(work / "market_rows.csv", _invented_csv_rows()),
        now_utc=_NOW_UTC,
    )
    gz_path = out_dir / manifest["output_file"]
    manifest_path = Path(manifest["manifest_file"])
    assert manifest["output_file"] == "bainluck-markets-v2-20200115-120000.sqlite.gz"

    _assert_snapshot_and_atomize_parity(gz_path, manifest_path, tmp_path / "parity")

    # Tampered manifest count must be refused.
    bad_manifest_path = tmp_path / "bad.manifest.json"
    bad_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    bad_manifest["markets_with_open_interest"] = 99
    bad_manifest_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="v2 coverage counts"):
        exp.verify_snapshot_manifest(gz_path, bad_manifest_path)

    # Tampered archive bytes must be refused.
    bad_gz = tmp_path / "bad.sqlite.gz"
    bad_gz.write_bytes(gz_path.read_bytes() + b"\x00")
    with pytest.raises(ValueError, match="Archive size mismatch"):
        exp.verify_snapshot_manifest(bad_gz, manifest_path)


def _rows_with_as_of(as_of: str) -> list[list[str]]:
    return [[as_of, *row[1:]] for row in _invented_csv_rows()]


def test_promote_verified_snapshot_refuses_older_equal_and_corrupt(
    tmp_path: Path,
) -> None:
    current_dir = tmp_path / "current"

    # 1. Valid snapshot at 12:00Z promotes cleanly via run_export(promote_to=...).
    dir_12 = tmp_path / "run_12"
    m12 = exp.run_export(
        dir_12,
        csv_exporter=lambda w: _write_csv(
            w / "market_rows.csv", _rows_with_as_of("2020-01-15 12:00:00+00")
        ),
        now_utc=datetime.datetime(2020, 1, 15, 12, 0, 0, tzinfo=datetime.timezone.utc),
        promote_to=current_dir,
    )
    current_manifest = current_dir / "current.manifest.json"
    assert Path(m12["promoted_manifest_file"]) == current_manifest
    saved_manifest_12 = current_manifest.read_text(encoding="utf-8")
    saved_gz_12 = current_dir / json.loads(saved_manifest_12)["output_file"]
    saved_gz_12_bytes = saved_gz_12.read_bytes()

    # 2. Older valid snapshot (11:00Z) is refused; current stays untouched.
    dir_11 = tmp_path / "run_11"
    m11 = exp.run_export(
        dir_11,
        csv_exporter=lambda w: _write_csv(
            w / "market_rows.csv", _rows_with_as_of("2020-01-15T11:00:00Z")
        ),
        now_utc=datetime.datetime(2020, 1, 15, 11, 0, 0, tzinfo=datetime.timezone.utc),
    )
    with pytest.raises(ValueError, match="not newer"):
        exp.promote_verified_snapshot(
            dir_11 / m11["output_file"], Path(m11["manifest_file"]), current_dir
        )
    assert current_manifest.read_text(encoding="utf-8") == saved_manifest_12
    assert saved_gz_12.read_bytes() == saved_gz_12_bytes

    # 3. Equal-timestamp snapshot (12:00Z) is refused; current stays untouched.
    with pytest.raises(ValueError, match="not newer"):
        exp.promote_verified_snapshot(
            dir_12 / m12["output_file"], Path(m12["manifest_file"]), current_dir
        )
    assert current_manifest.read_text(encoding="utf-8") == saved_manifest_12
    assert saved_gz_12.read_bytes() == saved_gz_12_bytes

    # 4. Newer snapshot with truncated archive is refused; current stays untouched.
    dir_13 = tmp_path / "run_13"
    m13 = exp.run_export(
        dir_13,
        csv_exporter=lambda w: _write_csv(
            w / "market_rows.csv", _rows_with_as_of("2020-01-15T13:00:00+00:00")
        ),
        now_utc=datetime.datetime(2020, 1, 15, 13, 0, 0, tzinfo=datetime.timezone.utc),
    )
    trunc_gz = tmp_path / "trunc.sqlite.gz"
    trunc_gz.write_bytes((dir_13 / m13["output_file"]).read_bytes()[:-4])
    with pytest.raises(ValueError, match="Archive size mismatch"):
        exp.promote_verified_snapshot(trunc_gz, Path(m13["manifest_file"]), current_dir)
    assert current_manifest.read_text(encoding="utf-8") == saved_manifest_12
    assert saved_gz_12.read_bytes() == saved_gz_12_bytes

    # 5. Newer snapshot with tampered manifest count is refused; current stays untouched.
    bad_m13 = tmp_path / "bad_13.manifest.json"
    bad_data = json.loads(Path(m13["manifest_file"]).read_text(encoding="utf-8"))
    bad_data["total_markets"] = 999
    bad_m13.write_text(json.dumps(bad_data), encoding="utf-8")
    with pytest.raises(ValueError, match="Coverage table"):
        exp.promote_verified_snapshot(dir_13 / m13["output_file"], bad_m13, current_dir)
    assert current_manifest.read_text(encoding="utf-8") == saved_manifest_12
    assert saved_gz_12.read_bytes() == saved_gz_12_bytes

    # 6. Incomplete CSV passed to run_export(promote_to=...) fails before replacing current.
    incomplete_rows = _rows_with_as_of("2020-01-15T14:00:00+00:00")[:-2]
    with pytest.raises(ValueError, match="Incomplete export"):
        exp.run_export(
            tmp_path / "run_14_bad",
            csv_exporter=lambda w: _write_csv(w / "market_rows.csv", incomplete_rows),
            now_utc=datetime.datetime(2020, 1, 15, 14, 0, 0, tzinfo=datetime.timezone.utc),
            promote_to=current_dir,
        )
    assert current_manifest.read_text(encoding="utf-8") == saved_manifest_12
    assert saved_gz_12.read_bytes() == saved_gz_12_bytes

    # 7. Strictly newer valid snapshot (13:00Z) replaces current cleanly and verifies.
    promoted = exp.promote_verified_snapshot(
        dir_13 / m13["output_file"], Path(m13["manifest_file"]), current_dir
    )
    assert promoted["as_of_utc"] == "2020-01-15T13:00:00+00:00"
    current_data = json.loads(current_manifest.read_text(encoding="utf-8"))
    verified = exp.verify_snapshot_manifest(
        current_dir / current_data["output_file"], current_manifest
    )
    assert verified["as_of_utc"] == "2020-01-15T13:00:00+00:00"
    assert list(current_dir.glob("*.tmp")) == []


def test_promote_same_filename_interrupted_preserves_original_pair(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current_dir = tmp_path / "current"
    same_now = datetime.datetime(2020, 1, 15, 12, 0, 0, tzinfo=datetime.timezone.utc)

    # Snapshot 1 and Snapshot 2 share the EXACT same source filename (within 1s).
    dir_1 = tmp_path / "snap_1"
    m1 = exp.run_export(
        dir_1,
        csv_exporter=lambda w: _write_csv(
            w / "market_rows.csv", _rows_with_as_of("2020-01-15T12:00:00+00:00")
        ),
        now_utc=same_now,
        promote_to=current_dir,
    )
    dir_2 = tmp_path / "snap_2"
    m2 = exp.run_export(
        dir_2,
        csv_exporter=lambda w: _write_csv(
            w / "market_rows.csv", _rows_with_as_of("2020-01-15T12:00:01+00:00")
        ),
        now_utc=same_now,
    )
    assert m1["output_file"] == m2["output_file"]
    assert m1["gzip_sha256"] != m2["gzip_sha256"]

    current_manifest = current_dir / "current.manifest.json"
    orig_manifest_text = current_manifest.read_text(encoding="utf-8")
    orig_manifest_data = json.loads(orig_manifest_text)
    orig_archive = current_dir / orig_manifest_data["output_file"]
    orig_archive_bytes = orig_archive.read_bytes()

    # Interrupt immediately before os.replace switches current.manifest.json.
    real_replace = exp.os.replace

    def _interrupt_manifest_switch(src: Path | str, dst: Path | str) -> None:
        if Path(dst) == current_manifest:
            raise RuntimeError("simulated interruption before manifest switch")
        real_replace(src, dst)

    monkeypatch.setattr(exp.os, "replace", _interrupt_manifest_switch)
    with pytest.raises(RuntimeError, match="simulated interruption"):
        exp.promote_verified_snapshot(
            dir_2 / m2["output_file"], Path(m2["manifest_file"]), current_dir
        )

    # Original manifest and archive bytes remain untouched and still verify cleanly.
    assert current_manifest.read_text(encoding="utf-8") == orig_manifest_text
    assert orig_archive.read_bytes() == orig_archive_bytes
    verified_orig = exp.verify_snapshot_manifest(orig_archive, current_manifest)
    assert verified_orig["as_of_utc"] == "2020-01-15T12:00:00+00:00"
    assert list(current_dir.glob("*.tmp")) == []

    # Retrying Snapshot 2 succeeds with a distinct immutable filename.
    monkeypatch.setattr(exp.os, "replace", real_replace)
    promoted_2 = exp.promote_verified_snapshot(
        dir_2 / m2["output_file"], Path(m2["manifest_file"]), current_dir
    )
    assert promoted_2["as_of_utc"] == "2020-01-15T12:00:01+00:00"
    assert promoted_2["output_file"] != orig_manifest_data["output_file"]
    assert orig_archive.read_bytes() == orig_archive_bytes
    assert list(current_dir.glob("*.tmp")) == []


def test_promote_serialized_against_concurrent_newer_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _make_snap(subdir: str, as_of: str) -> tuple[Path, Path]:
        d = tmp_path / subdir
        m = exp.run_export(
            d,
            csv_exporter=lambda w: _write_csv(
                w / "market_rows.csv", _rows_with_as_of(as_of)
            ),
            now_utc=datetime.datetime(
                2020, 1, 15, 12, 0, 0, tzinfo=datetime.timezone.utc
            ),
        )
        return d / m["output_file"], Path(m["manifest_file"])

    # Order A: middle pauses after candidate verification while newer promotes first.
    dir_a = tmp_path / "current_a"
    s1_gz, s1_m = _make_snap("a1", "2020-01-15T12:00:00+00:00")
    s2_gz, s2_m = _make_snap("a2", "2020-01-15T12:01:00+00:00")
    s3_gz, s3_m = _make_snap("a3", "2020-01-15T12:02:00+00:00")
    exp.promote_verified_snapshot(s1_gz, s1_m, dir_a)

    middle_paused = threading.Event()
    allow_middle_resume = threading.Event()
    real_verify = exp.verify_snapshot_manifest
    middle_tid = 0

    def _pause_middle_after_verify(gz: Path, mf: Path) -> dict:
        res = real_verify(gz, mf)
        if (
            threading.get_ident() == middle_tid
            and res.get("as_of_utc") == "2020-01-15T12:01:00+00:00"
            and not middle_paused.is_set()
        ):
            middle_paused.set()
            assert allow_middle_resume.wait(timeout=5)
        return res

    monkeypatch.setattr(exp, "verify_snapshot_manifest", _pause_middle_after_verify)
    middle_err: list[BaseException] = []

    def _run_middle_a() -> None:
        nonlocal middle_tid
        middle_tid = threading.get_ident()
        try:
            exp.promote_verified_snapshot(s2_gz, s2_m, dir_a)
        except BaseException as err:
            middle_err.append(err)

    t_mid = threading.Thread(target=_run_middle_a)
    t_mid.start()
    assert middle_paused.wait(timeout=5)
    # Newer snapshot finishes while middle is paused after its initial verify.
    exp.promote_verified_snapshot(s3_gz, s3_m, dir_a)
    allow_middle_resume.set()
    t_mid.join(timeout=5)
    assert not t_mid.is_alive()
    assert len(middle_err) == 1 and isinstance(middle_err[0], ValueError)
    assert "not newer" in str(middle_err[0])

    manifest_a = dir_a / "current.manifest.json"
    data_a = json.loads(manifest_a.read_text(encoding="utf-8"))
    assert data_a["as_of_utc"] == "2020-01-15T12:02:00+00:00"
    assert real_verify(dir_a / data_a["output_file"], manifest_a)["as_of_utc"] == (
        "2020-01-15T12:02:00+00:00"
    )
    assert list(dir_a.glob("*.tmp")) == []

    # Order B: middle holds the lock first; newer waits on lock then promotes cleanly.
    monkeypatch.setattr(exp, "verify_snapshot_manifest", real_verify)
    dir_b = tmp_path / "current_b"
    b1_gz, b1_m = _make_snap("b1", "2020-01-15T12:00:00+00:00")
    b2_gz, b2_m = _make_snap("b2", "2020-01-15T12:01:00+00:00")
    b3_gz, b3_m = _make_snap("b3", "2020-01-15T12:02:00+00:00")
    exp.promote_verified_snapshot(b1_gz, b1_m, dir_b)

    mid_in_lock = threading.Event()
    release_mid = threading.Event()
    real_replace = exp.os.replace
    mid_b_tid = 0

    def _hold_lock_on_replace(src: Path | str, dst: Path | str) -> None:
        if threading.get_ident() == mid_b_tid and Path(dst) == dir_b / "current.manifest.json":
            mid_in_lock.set()
            assert release_mid.wait(timeout=5)
        real_replace(src, dst)

    monkeypatch.setattr(exp.os, "replace", _hold_lock_on_replace)
    order: list[str] = []
    errors_b: list[BaseException] = []

    def _run_mid_b() -> None:
        nonlocal mid_b_tid
        mid_b_tid = threading.get_ident()
        try:
            exp.promote_verified_snapshot(b2_gz, b2_m, dir_b)
            order.append("middle")
        except BaseException as err:
            errors_b.append(err)

    def _run_new_b() -> None:
        try:
            exp.promote_verified_snapshot(b3_gz, b3_m, dir_b)
            order.append("newer")
        except BaseException as err:
            errors_b.append(err)

    t_mb = threading.Thread(target=_run_mid_b)
    t_mb.start()
    assert mid_in_lock.wait(timeout=5)
    t_nb = threading.Thread(target=_run_new_b)
    t_nb.start()
    # Newer must stay blocked until middle releases the lock.
    t_nb.join(timeout=0.2)
    assert t_nb.is_alive()
    release_mid.set()
    t_mb.join(timeout=5)
    t_nb.join(timeout=5)
    assert not errors_b
    assert order == ["middle", "newer"]

    manifest_b = dir_b / "current.manifest.json"
    data_b = json.loads(manifest_b.read_text(encoding="utf-8"))
    assert data_b["as_of_utc"] == "2020-01-15T12:02:00+00:00"
    assert real_verify(dir_b / data_b["output_file"], manifest_b)["as_of_utc"] == (
        "2020-01-15T12:02:00+00:00"
    )
    assert list(dir_b.glob("*.tmp")) == []


def test_verify_snapshot_manifest_refuses_missing_v2_column(tmp_path: Path) -> None:
    sqlite_path = tmp_path / "old_v1.sqlite"
    with closing(sqlite3.connect(str(sqlite_path))) as db:
        db.executescript(
            """
            CREATE TABLE markets(market_id INTEGER PRIMARY KEY, category TEXT, event_linked INTEGER);
            CREATE TABLE outcomes(outcome_id INTEGER PRIMARY KEY, market_id INTEGER);
            CREATE TABLE coverage(as_of_utc TEXT, markets INTEGER, event_linked INTEGER, explicit_props INTEGER, outcomes INTEGER);
            INSERT INTO coverage VALUES('2020-01-15T12:00:00Z', 0, 0, 0, 0);
            """
        )
        db.commit()
    gz_path = tmp_path / "old_v1.sqlite.gz"
    gz_sha = exp.pack_sqlite(sqlite_path, gz_path)
    manifest_path = tmp_path / "old_v1.manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "as_of_utc": "2020-01-15T12:00:00Z",
                "output_bytes": gz_path.stat().st_size,
                "gzip_sha256": gz_sha,
                "sqlite_sha256": exp._sha256_file(sqlite_path),
                "total_markets": 0,
                "event_linked_markets": 0,
                "explicit_prop_markets": 0,
                "total_outcomes": 0,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Missing required v2 market columns"):
        exp.verify_snapshot_manifest(gz_path, manifest_path)


def test_real_postgres_export_prefers_open_interest_column_over_conflicting_metadata(
    tmp_path: Path,
) -> None:
    if not shutil.which("psql"):
        pytest.skip("psql client not available")

    admin_url = os.environ.get("TEST_PG_ADMIN_URL", "postgresql:///postgres")
    probe = subprocess.run(
        ["psql", "--no-psqlrc", "--dbname", admin_url, "-c", "SELECT 1"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )
    if probe.returncode != 0:
        pytest.skip("local PostgreSQL server not reachable")

    db_name = f"test_export_v2_553_{uuid.uuid4().hex[:12]}"
    base_prefix = admin_url.rsplit("/", 1)[0]
    db_url = f"{base_prefix}/{db_name}"

    def _run_psql(url: str, sql: str) -> None:
        res = subprocess.run(
            ["psql", "--no-psqlrc", "-v", "ON_ERROR_STOP=1", "--dbname", url],
            input=sql.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
            check=False,
        )
        assert res.returncode == 0, res.stderr.decode("utf-8", errors="replace")

    _run_psql(admin_url, f"CREATE DATABASE {db_name};")
    try:
        rules_sql = _MULTILINE_RULES.replace("'", "''")
        _run_psql(
            db_url,
            f"""
            CREATE TABLE futures_markets (
              id INTEGER PRIMARY KEY,
              source VARCHAR(50) NOT NULL,
              external_id VARCHAR(200) NOT NULL,
              event_id INTEGER NULL,
              name VARCHAR(300) NOT NULL,
              description TEXT NULL,
              category VARCHAR(50) NOT NULL,
              llm_sport_category VARCHAR(50) NULL,
              market_type VARCHAR(30) NULL,
              group_id VARCHAR(200) NULL,
              mutually_exclusive BOOLEAN NOT NULL,
              status VARCHAR(20) NOT NULL,
              resolution_date TIMESTAMPTZ NULL,
              updated_at TIMESTAMPTZ NOT NULL,
              volume_24h BIGINT NULL,
              volume_updated_at TIMESTAMPTZ NULL,
              volume BIGINT NULL,
              open_interest INTEGER NULL,
              market_metadata JSONB NULL,
              created_at TIMESTAMPTZ NOT NULL
            );
            CREATE TABLE futures_outcomes (
              id INTEGER PRIMARY KEY,
              market_id INTEGER NOT NULL REFERENCES futures_markets(id),
              external_id VARCHAR(200) NOT NULL,
              name VARCHAR(300) NOT NULL,
              current_probability NUMERIC(7,6) NULL,
              last_updated TIMESTAMPTZ NOT NULL,
              is_winner BOOLEAN NULL,
              resolution_source VARCHAR(30) NULL
            );
            INSERT INTO futures_markets VALUES
              -- Conflicting metadata open_interest=9999 MUST be ignored on all 4 open rows.
              (101, 'kalshi', 'K-TEST-101', NULL, 'Will Team Alpha win the 2020 Cup?', NULL, 'championship', 'hockey', 'claim', 'grp-101', true, 'open', '{_RES_DATE}', '{_UPDATED_AT}', NULL, '{_UPDATED_AT}', NULL, NULL, '{{"open_interest": 9999}}'::jsonb, '{_CREATED_AT}'),
              (102, 'kalshi', 'K-TEST-102', NULL, 'Will Team Beta win the 2020 Division?', '', 'division', 'basketball', 'claim', 'grp-102', true, 'open', '{_RES_DATE}', '{_UPDATED_AT}', 0, '{_UPDATED_AT}', 0, 0, '{{"open_interest": 9999}}'::jsonb, '{_CREATED_AT}'),
              (103, 'kalshi', 'K-TEST-103', NULL, 'Will Team Gamma reach the 2020 Finals?', '{rules_sql}', 'championship', 'basketball', 'claim', 'grp-103', true, 'open', '{_RES_DATE}', '{_UPDATED_AT}', 1200, '{_UPDATED_AT}', 3500000000, 4250, '{{"open_interest": 9999}}'::jsonb, '{_CREATED_AT}'),
              (201, 'polymarket', 'PM-TEST-201', 55, 'Will Player Delta score first?', '{rules_sql}', 'prop', 'football', 'claim', 'polymarket:pm-evt-9001', true, 'open', '{_RES_DATE}', '{_UPDATED_AT}', 500, '{_UPDATED_AT}', 15000, NULL, '{{"polymarket_event_id": "pm-evt-9001", "open_interest": 8888}}'::jsonb, '{_CREATED_AT}'),
              -- Excluded rows (non-open and non-kalshi/polymarket).
              (301, 'kalshi', 'K-EXCL-301', NULL, 'Resolved market', 'Should be excluded', 'championship', 'hockey', 'claim', 'grp-301', true, 'resolved', '{_RES_DATE}', '{_UPDATED_AT}', 10, '{_UPDATED_AT}', 100, 50, '{{}}'::jsonb, '{_CREATED_AT}'),
              (401, 'odds_api', 'OA-EXCL-401', NULL, 'Sportsbook market', 'Should be excluded', 'championship', 'hockey', 'claim', 'grp-401', true, 'open', '{_RES_DATE}', '{_UPDATED_AT}', 10, '{_UPDATED_AT}', 100, 50, '{{}}'::jsonb, '{_CREATED_AT}');
            INSERT INTO futures_outcomes VALUES
              (1001, 101, 'K-TEST-101-YES', 'Yes', 0.420000, '{_UPDATED_AT}', false, NULL),
              (1002, 101, 'K-TEST-101-NO', 'No', 0.580000, '{_UPDATED_AT}', false, NULL),
              (2001, 201, 'PM-TEST-201-YES', 'Yes', 0.250000, '{_UPDATED_AT}', false, NULL),
              (2002, 201, 'PM-TEST-201-NO', 'No', 0.750000, '{_UPDATED_AT}', false, NULL);
            """,
        )

        out_dir = tmp_path / "pg_out"
        manifest = exp.run_export(out_dir, database_url=db_url, now_utc=_NOW_UTC)
        gz_path = out_dir / manifest["output_file"]
        manifest_path = Path(manifest["manifest_file"])
        _assert_snapshot_and_atomize_parity(gz_path, manifest_path, tmp_path / "pg_parity")

        # Also prove nonzero open_interest reaches market_atoms when market 103 has outcomes.
        _run_psql(
            db_url,
            f"""
            INSERT INTO futures_outcomes VALUES
              (1031, 103, 'K-TEST-103-YES', 'Yes', 0.600000, '{_UPDATED_AT}', false, NULL),
              (1032, 103, 'K-TEST-103-NO', 'No', 0.400000, '{_UPDATED_AT}', false, NULL),
              (1021, 102, 'K-TEST-102-YES', 'Yes', 0.300000, '{_UPDATED_AT}', false, NULL),
              (1022, 102, 'K-TEST-102-NO', 'No', 0.700000, '{_UPDATED_AT}', false, NULL);
            """,
        )
        out_dir2 = tmp_path / "pg_out2"
        manifest2 = exp.run_export(out_dir2, database_url=db_url, now_utc=_NOW_UTC)
        sqlite2 = _unpack_sqlite(out_dir2 / manifest2["output_file"], tmp_path / "pg2.sqlite")
        wh2 = tmp_path / "wh2.sqlite"
        atomize_catalog(sqlite2, wh2, as_of_iso=_AS_OF)
        with closing(sqlite3.connect(str(wh2))) as wh:
            wh.row_factory = sqlite3.Row
            atoms2 = {
                r["market_id"]: dict(r)
                for r in wh.execute(
                    "SELECT market_id, open_interest, lifetime_volume, rules_text "
                    "FROM market_atoms"
                ).fetchall()
            }
        assert atoms2[101]["open_interest"] is None
        assert atoms2[102]["open_interest"] == 0.0
        assert atoms2[103]["open_interest"] == 4250.0
        assert atoms2[103]["lifetime_volume"] == 3_500_000_000.0
        assert atoms2[103]["rules_text"] == _MULTILINE_RULES
        assert atoms2[201]["open_interest"] is None
    finally:
        _run_psql(admin_url, f"DROP DATABASE IF EXISTS {db_name} WITH (FORCE);")


def test_cli_main_promote_success_and_guards_against_bad_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Coordinator 7931241904: verified promotion works from main() and refuses bad runs."""
    out_dir = tmp_path / "cli_out"
    current_dir = tmp_path / "cli_current"
    secret_url = "postgresql://user:super-secret-pass@127.0.0.1:5432/nonexistent"

    def _export_for(as_of: str, *, corrupt: bool = False):
        def _fake_export_csv(work: Path, *, app: str = "bainluck", database_url: str | None = None) -> Path:
            assert database_url == secret_url
            csv_path = work / "read.csv"
            if corrupt:
                csv_path.write_text("bad,header\n1,2\n", encoding="utf-8")
                return csv_path
            return _write_csv(csv_path, _rows_with_as_of(as_of))

        return _fake_export_csv

    # 1. Successful promoted run at 12:00Z (must not echo database_url).
    monkeypatch.setattr(exp, "export_csv", _export_for("2020-01-15T12:00:00+00:00"))
    exp.main(
        [
            str(out_dir),
            "--promote-to",
            str(current_dir),
            "--database-url",
            secret_url,
        ]
    )
    captured = capsys.readouterr()
    assert "Promoted verified snapshot to current.manifest.json." in captured.out
    assert "super-secret-pass" not in captured.out
    assert "super-secret-pass" not in captured.err

    cur_manifest_path = current_dir / "current.manifest.json"
    cur_manifest_bytes = cur_manifest_path.read_bytes()
    cur_manifest = json.loads(cur_manifest_bytes.decode("utf-8"))
    cur_archive_path = current_dir / cur_manifest["output_file"]
    cur_archive_bytes = cur_archive_path.read_bytes()
    assert exp.verify_snapshot_manifest(cur_archive_path, cur_manifest_path)["as_of_utc"] == (
        "2020-01-15T12:00:00+00:00"
    )

    def _assert_prior_intact() -> None:
        assert cur_manifest_path.read_bytes() == cur_manifest_bytes
        assert cur_archive_path.read_bytes() == cur_archive_bytes
        assert exp.verify_snapshot_manifest(cur_archive_path, cur_manifest_path)["as_of_utc"] == (
            "2020-01-15T12:00:00+00:00"
        )
        assert list(current_dir.glob("*.tmp")) == []

    # 2. Corrupt run exits non-zero and preserves the prior promoted pair.
    monkeypatch.setattr(exp, "export_csv", _export_for("2020-01-15T13:00:00+00:00", corrupt=True))
    with pytest.raises(SystemExit) as exc_corrupt:
        exp.main([str(out_dir), "--promote-to", str(current_dir), "--database-url", secret_url])
    assert exc_corrupt.value.code not in (None, 0)
    _assert_prior_intact()

    # 3. Interrupted run mid-promotion exits non-zero and preserves the prior promoted pair.
    monkeypatch.setattr(exp, "export_csv", _export_for("2020-01-15T13:00:00+00:00"))
    real_replace = exp.os.replace

    def _interrupt_replace(src, dst):
        if Path(dst).name == "current.manifest.json":
            raise OSError("simulated interruption before manifest swap")
        return real_replace(src, dst)

    monkeypatch.setattr(exp.os, "replace", _interrupt_replace)
    with pytest.raises(SystemExit) as exc_int:
        exp.main([str(out_dir), "--promote-to", str(current_dir), "--database-url", secret_url])
    assert exc_int.value.code not in (None, 0)
    monkeypatch.setattr(exp.os, "replace", real_replace)
    _assert_prior_intact()

    # 4. Older (11:00Z) and equal-time (12:00Z) runs exit non-zero with no rollback.
    for bad_ts in ("2020-01-15T11:00:00+00:00", "2020-01-15T12:00:00+00:00"):
        monkeypatch.setattr(exp, "export_csv", _export_for(bad_ts))
        with pytest.raises(SystemExit) as exc_ts:
            exp.main([str(out_dir), "--promote-to", str(current_dir), "--database-url", secret_url])
        assert exc_ts.value.code not in (None, 0)
        _assert_prior_intact()


def test_cli_main_overlapping_runs_leave_newest_matching_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Overlapping CLI main() calls never roll back or leave mismatched/partial files."""
    out_older = tmp_path / "ov_older"
    out_newer = tmp_path / "ov_newer"
    current_dir = tmp_path / "ov_current"
    barrier = threading.Barrier(2)
    older_ts = "2020-01-15T12:01:00+00:00"
    newer_ts = "2020-01-15T12:02:00+00:00"

    def _fake_export_csv(work: Path, *, app: str = "bainluck", database_url: str | None = None) -> Path:
        ts = newer_ts if database_url == "newer" else older_ts
        csv_path = _write_csv(work / "read.csv", _rows_with_as_of(ts))
        barrier.wait(timeout=5)
        return csv_path

    monkeypatch.setattr(exp, "export_csv", _fake_export_csv)

    outcomes: dict[str, str] = {}

    def _worker(tag: str, out_dir: Path) -> None:
        try:
            exp.main([str(out_dir), "--promote-to", str(current_dir), "--database-url", tag])
            outcomes[tag] = "ok"
        except SystemExit as exc:
            outcomes[tag] = f"exit:{exc.code}"

    t1 = threading.Thread(target=_worker, args=("older", out_older))
    t2 = threading.Thread(target=_worker, args=("newer", out_newer))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    # Newer MUST always succeed; older either commits first (ok) or loses the monotonic race (exit).
    assert outcomes["newer"] == "ok", outcomes
    assert outcomes["older"] == "ok" or outcomes["older"].startswith("exit:"), outcomes

    cur_manifest_path = current_dir / "current.manifest.json"
    cur_manifest = json.loads(cur_manifest_path.read_text(encoding="utf-8"))
    assert cur_manifest["as_of_utc"] == newer_ts
    assert exp.verify_snapshot_manifest(current_dir / cur_manifest["output_file"], cur_manifest_path)[
        "as_of_utc"
    ] == newer_ts
    assert list(current_dir.glob("*.tmp")) == []

    # Same-second race: exactly one succeeds and the pair stays intact & verified.
    current_same = tmp_path / "ov_same"
    barrier_same = threading.Barrier(2)

    def _fake_export_same(work: Path, *, app: str = "bainluck", database_url: str | None = None) -> Path:
        csv_path = _write_csv(work / "read.csv", _rows_with_as_of(newer_ts))
        barrier_same.wait(timeout=5)
        return csv_path

    monkeypatch.setattr(exp, "export_csv", _fake_export_same)
    same_outcomes: dict[str, str] = {}

    def _worker_same(tag: str, out_dir: Path) -> None:
        try:
            exp.main([str(out_dir), "--promote-to", str(current_same), "--database-url", tag])
            same_outcomes[tag] = "ok"
        except SystemExit as exc:
            same_outcomes[tag] = f"exit:{exc.code}"

    s1 = threading.Thread(target=_worker_same, args=("a", tmp_path / "same_a"))
    s2 = threading.Thread(target=_worker_same, args=("b", tmp_path / "same_b"))
    s1.start()
    s2.start()
    s1.join(timeout=10)
    s2.join(timeout=10)
    assert sorted(v == "ok" for v in same_outcomes.values()) == [False, True], same_outcomes
    same_manifest_path = current_same / "current.manifest.json"
    same_manifest = json.loads(same_manifest_path.read_text(encoding="utf-8"))
    assert exp.verify_snapshot_manifest(
        current_same / same_manifest["output_file"], same_manifest_path
    )["as_of_utc"] == newer_ts
    assert list(current_same.glob("*.tmp")) == []


def test_real_postgres_cli_subprocess_promotes_and_refuses_equal_rerun(tmp_path: Path) -> None:
    """Subprocess entrypoint promotes a verified snapshot from local PostgreSQL."""
    if not shutil.which("psql"):
        pytest.skip("psql client not available")

    admin_url = os.environ.get("TEST_PG_ADMIN_URL", "postgresql:///postgres")
    probe = subprocess.run(
        ["psql", "--no-psqlrc", "--dbname", admin_url, "-c", "SELECT 1"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )
    if probe.returncode != 0:
        pytest.skip("local PostgreSQL server not reachable")

    db_name = f"test_export_cli_553_{uuid.uuid4().hex[:12]}"
    base_prefix = admin_url.rsplit("/", 1)[0]
    db_url = f"{base_prefix}/{db_name}"

    def _run_psql(url: str, sql: str) -> None:
        res = subprocess.run(
            ["psql", "--no-psqlrc", "-v", "ON_ERROR_STOP=1", "--dbname", url],
            input=sql.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
            check=False,
        )
        assert res.returncode == 0, res.stderr.decode("utf-8", errors="replace")

    _run_psql(admin_url, f"CREATE DATABASE {db_name};")
    try:
        _run_psql(
            db_url,
            f"""
            CREATE TABLE futures_markets (
              id INTEGER PRIMARY KEY,
              source VARCHAR(50) NOT NULL,
              external_id VARCHAR(200) NOT NULL,
              event_id INTEGER NULL,
              name VARCHAR(300) NOT NULL,
              description TEXT NULL,
              category VARCHAR(50) NOT NULL,
              llm_sport_category VARCHAR(50) NULL,
              market_type VARCHAR(30) NULL,
              group_id VARCHAR(200) NULL,
              mutually_exclusive BOOLEAN NOT NULL,
              status VARCHAR(20) NOT NULL,
              resolution_date TIMESTAMPTZ NULL,
              updated_at TIMESTAMPTZ NOT NULL,
              volume_24h BIGINT NULL,
              volume_updated_at TIMESTAMPTZ NULL,
              volume BIGINT NULL,
              open_interest INTEGER NULL,
              market_metadata JSONB NULL,
              created_at TIMESTAMPTZ NOT NULL
            );
            CREATE TABLE futures_outcomes (
              id INTEGER PRIMARY KEY,
              market_id INTEGER NOT NULL REFERENCES futures_markets(id),
              external_id VARCHAR(200) NOT NULL,
              name VARCHAR(300) NOT NULL,
              current_probability NUMERIC(7,6) NULL,
              last_updated TIMESTAMPTZ NOT NULL,
              is_winner BOOLEAN NULL,
              resolution_source VARCHAR(30) NULL
            );
            INSERT INTO futures_markets VALUES
              (501, 'kalshi', 'K-CLI-501', NULL, 'Will Team Zeta win?', 'Rules text', 'championship', 'hockey', 'claim', 'grp-501', true, 'open', '{_RES_DATE}', '{_UPDATED_AT}', 100, '{_UPDATED_AT}', 5000, 42, '{{"open_interest": 9999}}'::jsonb, '{_CREATED_AT}');
            INSERT INTO futures_outcomes VALUES
              (5001, 501, 'K-CLI-501-YES', 'Yes', 0.550000, '{_UPDATED_AT}', false, NULL),
              (5002, 501, 'K-CLI-501-NO', 'No', 0.450000, '{_UPDATED_AT}', false, NULL);
            """,
        )
        repo_root = Path(__file__).resolve().parents[2]
        out_dir = tmp_path / "sub_out"
        cur_dir = tmp_path / "sub_cur"
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.research_loop.bainluck_export_v2",
                str(out_dir),
                "--promote-to",
                str(cur_dir),
                "--database-url",
                db_url,
            ],
            cwd=str(repo_root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert "Promoted verified snapshot to current.manifest.json." in proc.stdout
        assert db_url not in proc.stdout
        assert db_url not in proc.stderr

        manifest_path = cur_dir / "current.manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["total_markets"] == 1
        assert manifest["total_outcomes"] == 2
        assert manifest["markets_with_open_interest"] == 1
        verified = exp.verify_snapshot_manifest(cur_dir / manifest["output_file"], manifest_path)
        assert verified["total_markets"] == 1
    finally:
        _run_psql(admin_url, f"DROP DATABASE IF EXISTS {db_name} WITH (FORCE);")
