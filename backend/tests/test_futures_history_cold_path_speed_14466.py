"""Exact-parity and regression tests for #14466 cold market history optimizations.

Covers:
1. ``expand_folded_snapshot_rows`` parity between ``FoldedSnapshotPoint`` fast path
   and generic ORM-like objects (aligned grid, unaligned, duplicate keys,
   ``reading_count == 1`` continuity rows, ``probability=None``).
2. ``carry_forward_quotes`` fast paths (empty/non-empty ``do_not_carry`` and
   ``carry_until``).
3. ``devig_consensus`` 1-book sportsbook fast path and ``scale_consensus_point``
   floor/non-floor scaling parity (including ``0.01`` venue floor boundary,
   ``incomplete_board_divisor``, and ``omit_over_sum_cap``).
4. ``incomplete_history_times`` fast path parity (zero refused, partial refused,
   duplicate ``(outcome_id, bookmaker, captured_at)`` keys, Kalshi zero-bid).
5. ``ArchiveHistory.unclaimed_windows`` short-circuits without consuming ``claims``
   when ``self.rows`` is empty.
6. ``_measure_history_coverage`` parity with duplicate timestamps across outcomes
   and mixed timezone offsets.
7. PostgreSQL integration parity verifying ``fetch_window_snapshot_points`` and
   ``read_older_live`` match ORM ``FuturesOddsSnapshot`` queries (including
   ``yes_bid``/``yes_ask``/``last_price``, ``valid_until``, ``reading_count``,
   and thinned ``> cap`` reads).
"""

from __future__ import annotations

import asyncio
import getpass
import os
import random
import shutil
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.routes import futures as futures_routes
from app.utils.folded_futures_snapshots import (
    FoldedSnapshotPoint,
    expand_folded_snapshot_rows,
    fetch_window_snapshot_points,
)
from app.utils.full_range_live import read_older_live
from app.utils.futures_history_basis import carry_forward_quotes
from app.utils.kalshi_archive_reader import ArchiveHistory
from app.utils.odds_math import aggregate_probabilities, devig_consensus, remove_vig_nway
from app.utils.outcome_display import (
    is_over_field_sum_cap,
    normalize_display_probs,
    scale_consensus_point,
)

_FROZEN_NOW = datetime(2025, 6, 15, 12, 0, tzinfo=timezone.utc)


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return _FROZEN_NOW if tz is not None else _FROZEN_NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    monkeypatch.setattr(futures_routes, "datetime", _FrozenDatetime)


def _reference_carry_forward_quotes(raw_by_time, *, do_not_carry=frozenset(), carry_until=None):
    completed = {}
    last = {}
    for captured_at in sorted(raw_by_time):
        books = raw_by_time[captured_at]
        column_by_book = {}
        for bookmaker, column in books.items():
            standing = last.setdefault(bookmaker, {})
            if not column:
                continue
            filled = {
                key: value
                for key, value in standing.items()
                if key not in do_not_carry
                and (
                    carry_until is None
                    or key not in carry_until
                    or captured_at <= carry_until[key]
                )
            }
            filled.update(column)
            standing.update(column)
            column_by_book[bookmaker] = filled
        if column_by_book:
            completed[captured_at] = column_by_book
    return completed


def _reference_devig_consensus(book_columns, method="mean", already_normalized=()):
    per_outcome = {}
    for bookmaker, column in book_columns.items():
        if not column:
            continue
        keys = list(column.keys())
        if bookmaker in already_normalized:
            normalized = [column[k] for k in keys]
        else:
            normalized = remove_vig_nway([column[k] for k in keys])
        if normalized is None:
            continue
        for key, value in zip(keys, normalized):
            if value is None:
                continue
            per_outcome.setdefault(key, []).append(value)
    consensus = {}
    for key, values in per_outcome.items():
        aggregated = aggregate_probabilities(values, method=method)
        if aggregated is not None:
            consensus[key] = aggregated
    return consensus


def _pts_signature(rows):
    return [
        (
            int(r.id),
            int(r.outcome_id),
            str(r.bookmaker),
            None if r.probability is None else float(r.probability),
            r.captured_at,
            r.american_odds,
            None if r.yes_bid is None else float(r.yes_bid),
            None if r.yes_ask is None else float(r.yes_ask),
            None if r.last_price is None else float(r.last_price),
            r.valid_until,
            int(r.reading_count),
        )
        for r in rows
    ]


@pytest.mark.parametrize("align_interior_to_grid,step_floor", [(False, None), (True, 3600)])
def test_expand_folded_snapshot_rows_parity_between_dataclass_and_generic(
    align_interior_to_grid, step_floor
):
    base = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    raw_specs = [
        # Multi-reading folded keeper with staggered start/end
        (1, 101, "draftkings", 0.25, base + timedelta(minutes=7), 500, None, None, None, base + timedelta(hours=4, minutes=20), 20),
        # Duplicate (captured_at, id) simulating straddling + window overlap
        (1, 101, "draftkings", 0.25, base + timedelta(minutes=7), 500, None, None, None, base + timedelta(hours=4, minutes=20), 20),
        # Single-reading continuity row (reading_count == 1) must NOT expand
        (2, 101, "draftkings", 0.30, base + timedelta(hours=5), 400, None, None, None, base + timedelta(hours=9), 1),
        # Multi-reading row with None probability preserved as-is
        (3, 102, "kalshi", None, base + timedelta(hours=1), None, 0.0, 0.0, None, base + timedelta(hours=5), 10),
        # Colliding folded row whose valid_until reaches next_row.captured_at
        (4, 103, "fanduel", 0.40, base + timedelta(minutes=12), 250, None, None, None, base + timedelta(hours=6), 15),
        (5, 103, "fanduel", 0.45, base + timedelta(hours=3), 220, None, None, None, base + timedelta(hours=3), 1),
        # Pre-cutoff folded row straddling into window
        (6, 104, "kalshi", 0.55, base - timedelta(hours=2), None, 0.54, 0.56, 0.55, base + timedelta(hours=2, minutes=15), 12),
    ]
    dc_rows = [FoldedSnapshotPoint(*spec) for spec in raw_specs]
    ns_rows = [
        SimpleNamespace(
            id=spec[0],
            outcome_id=spec[1],
            bookmaker=spec[2],
            probability=spec[3],
            captured_at=spec[4],
            american_odds=spec[5],
            yes_bid=spec[6],
            yes_ask=spec[7],
            last_price=spec[8],
            valid_until=spec[9],
            reading_count=spec[10],
        )
        for spec in raw_specs
    ]

    cutoff = base
    upper = base + timedelta(hours=8)
    dc_out = expand_folded_snapshot_rows(
        dc_rows,
        cutoff=cutoff,
        upper_bound=upper,
        step_floor_seconds=step_floor,
        max_points_per_run=50,
        align_interior_to_grid=align_interior_to_grid,
    )
    ns_out = expand_folded_snapshot_rows(
        ns_rows,
        cutoff=cutoff,
        upper_bound=upper,
        step_floor_seconds=step_floor,
        max_points_per_run=50,
        align_interior_to_grid=align_interior_to_grid,
    )

    assert _pts_signature(dc_out) == _pts_signature(ns_out)
    # Single-reading continuity row emits exactly once.
    assert sum(1 for r in dc_out if r.id == 2) == 1
    # None-probability folded row is preserved once without fabricating points.
    assert sum(1 for r in dc_out if r.id == 3) == 1
    # Collision guard never emits id=4 at/after id=5's captured_at.
    assert all(r.captured_at < base + timedelta(hours=3) for r in dc_out if r.id == 4)


def test_expand_folded_snapshot_rows_non_utc_tz_preserved():
    tz_minus_5 = timezone(timedelta(hours=-5))
    start = datetime(2026, 7, 1, 8, 15, tzinfo=tz_minus_5)
    end = start + timedelta(hours=5)
    row = FoldedSnapshotPoint(10, 1, "draftkings", 0.5, start, 100, None, None, None, end, 10)
    out = expand_folded_snapshot_rows(
        [row],
        cutoff=start,
        upper_bound=end,
        step_floor_seconds=3600,
        align_interior_to_grid=True,
    )
    assert len(out) >= 4
    assert all(r.captured_at.utcoffset() == timedelta(hours=-5) for r in out)
    assert out[0].captured_at == start
    assert out[-1].captured_at == end


def test_carry_forward_quotes_fast_paths_match_reference():
    t0 = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
    raw = {
        t0: {"dk": {1: 0.30, 2: 0.40, 3: 0.50}, "fd": {1: 0.31, 2: 0.39}},
        t0 + timedelta(hours=1): {"dk": {1: 0.35}, "fd": {2: 0.42, 3: 0.48}},
        t0 + timedelta(hours=2): {"dk": {3: 0.55}},
        t0 + timedelta(hours=3): {"dk": {2: 0.41}, "fd": {1: 0.29}},
    }

    for dnc, until in [
        (frozenset(), None),
        (frozenset({2}), None),
        (frozenset({2}), {3: t0 + timedelta(hours=1)}),
        (frozenset(), {3: t0 + timedelta(hours=1)}),
    ]:
        actual = carry_forward_quotes(raw, do_not_carry=dnc, carry_until=until)
        expected = _reference_carry_forward_quotes(raw, do_not_carry=dnc, carry_until=until)
        assert actual == expected


def test_devig_consensus_single_book_sportsbook_fast_path_parity():
    cases = [
        {"draftkings": {1: 0.55, 2: 0.50}},
        {"draftkings": {1: 0.30, 2: 0.35, 3: 0.45, 4: 0.20}},
        {"draftkings": {}},
        {"draftkings": {1: 0.0, 2: 0.0}},
        {"draftkings": {1: 0.40, 2: None}},
        {"draftkings": {1: 0.40, 2: -0.1}},
        {"draftkings": {1: float("nan"), 2: 0.5}},
        {"kalshi": {1: 0.40, 2: 0.55}},
    ]
    for book_columns in cases:
        already = {"kalshi"} if "kalshi" in book_columns else ()
        actual = devig_consensus(book_columns, method="mean", already_normalized=already)
        expected = _reference_devig_consensus(book_columns, method="mean", already_normalized=already)
        assert actual == expected


def test_scale_consensus_point_floor_and_non_floor_parity():
    no_ladder = lambda _keys: False  # noqa: E731

    # Includes exact 0.01 venue floor boundary, near-floor 0.0099, and normal values
    rng = random.Random(14466)
    for _ in range(200):
        n = rng.randint(2, 12)
        consensus = {}
        for i in range(n):
            if i == 0 and rng.random() < 0.5:
                consensus[i] = 0.01
            elif i == 1 and rng.random() < 0.3:
                consensus[i] = 0.0099
            else:
                consensus[i] = round(rng.uniform(0.02, 0.35), 6)

        for field_complete, omit_cap, inc_div, kb_map in [
            (True, False, None, None),
            (True, True, None, None),
            (True, False, None, {1: False, 2: True}),
            (False, False, 1.25, None),
            (False, False, None, None),
        ]:
            actual = scale_consensus_point(
                consensus,
                kalshi_no_bid_map=kb_map,
                mutually_exclusive=True,
                field_complete=field_complete,
                is_ladder_fn=no_ladder,
                omit_over_sum_cap=omit_cap,
                incomplete_board_divisor=inc_div,
            )
            entries = []
            for key, value in consensus.items():
                row = {"_key": key, "name": "", "probability": value}
                if kb_map and key in kb_map:
                    row["kalshi_no_bid"] = bool(kb_map[key])
                entries.append(row)
            if omit_cap and is_over_field_sum_cap(
                entries,
                mutually_exclusive=True,
                field_complete=field_complete,
                question=None,
            ):
                assert actual is None
                continue
            normalize_display_probs(
                entries,
                mutually_exclusive=True,
                field_complete=field_complete,
                question=None,
                allocate_whole=False,
                cap_over_100=False,
            )
            scale_incomplete = (
                not field_complete
                and inc_div is not None
                and inc_div > 1.0
            )
            expected = {
                row["_key"]: (
                    round(row["probability"] / inc_div, 8)
                    if scale_incomplete
                    else row["probability"]
                )
                for row in entries
                if row["probability"] is not None and not row.get("kalshi_no_bid")
            }
            assert actual == expected


def test_incomplete_history_times_fast_path_parity():
    t0 = datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(hours=1)
    t2 = t0 + timedelta(hours=2)
    t3 = t0 + timedelta(hours=3)

    def _ref(field_rows, archive_claims, market_is_open, exempt_ids):
        supported_keys = {(r.outcome_id, r.bookmaker, r.captured_at) for r in archive_claims}
        return {
            r.captured_at
            for r in field_rows
            if (r.outcome_id, r.bookmaker, r.captured_at) not in supported_keys
            and not (
                market_is_open
                and r.bookmaker == "kalshi"
                and r.outcome_id not in exempt_ids
                and getattr(r, "yes_bid", None) is not None
                and float(r.yes_bid) == 0.0
            )
        }

    def _opt(field_rows, archive_claims, market_is_open, exempt_ids):
        if len(archive_claims) == len(field_rows):
            return set()
        supported_obj_ids = {id(r) for r in archive_claims}
        dropped_rows = [r for r in field_rows if id(r) not in supported_obj_ids]
        dropped_ts = {r.captured_at for r in dropped_rows}
        supported_keys_at_dropped = {
            (r.outcome_id, r.bookmaker, r.captured_at)
            for r in archive_claims
            if r.captured_at in dropped_ts
        }
        out = set()
        for r in dropped_rows:
            if (r.outcome_id, r.bookmaker, r.captured_at) in supported_keys_at_dropped:
                continue
            if market_is_open and r.bookmaker == "kalshi" and r.outcome_id not in exempt_ids:
                rbid = r.yes_bid
                if rbid is not None and float(rbid) == 0.0:
                    continue
            out.add(r.captured_at)
        return out

    # (a) Zero refused
    rows_a = [
        FoldedSnapshotPoint(1, 10, "kalshi", 0.3, t0, None, 0.29, 0.31, 0.3, None, 1),
        FoldedSnapshotPoint(2, 11, "kalshi", 0.7, t0, None, 0.69, 0.71, 0.7, None, 1),
    ]
    assert _opt(rows_a, rows_a, True, set()) == _ref(rows_a, rows_a, True, set()) == set()

    # (b) Partial refused, (c) duplicate key where one kept and one refused, (d) open Kalshi zero-bid exempt
    kept_dup = FoldedSnapshotPoint(10, 10, "draftkings", 0.4, t1, 150, None, None, None, None, 1)
    drop_dup = FoldedSnapshotPoint(11, 10, "draftkings", 0.4, t1, 150, None, None, None, None, 1)
    drop_nobid = FoldedSnapshotPoint(12, 12, "kalshi", 0.5, t2, None, 0.0, 1.0, None, None, 1)
    drop_real = FoldedSnapshotPoint(13, 13, "polymarket", 0.5, t3, None, 0.0, 1.0, None, None, 1)
    rows_b = [kept_dup, drop_dup, drop_nobid, drop_real]
    claims_b = [kept_dup]
    assert _opt(rows_b, claims_b, True, set()) == _ref(rows_b, claims_b, True, set()) == {t3}
    # When outcome 12 is exempt (resolved/winner), zero-bid exemption does not apply
    assert _opt(rows_b, claims_b, True, {12}) == _ref(rows_b, claims_b, True, {12}) == {t2, t3}
    # When market is closed, zero-bid exemption does not apply
    assert _opt(rows_b, claims_b, False, set()) == _ref(rows_b, claims_b, False, set()) == {t2, t3}


def test_archive_unclaimed_windows_does_not_consume_claims_when_empty():
    consumed = 0

    def _counting_claims():
        nonlocal consumed
        for i in range(100):
            consumed += 1
            yield SimpleNamespace(outcome_id=i, captured_at=_FROZEN_NOW)

    empty_archive = ArchiveHistory()
    assert empty_archive.unclaimed_windows(_counting_claims(), [1, 2, 3]) == []
    assert consumed == 0


def test_measure_history_coverage_dedupes_and_handles_mixed_offsets():
    outcome_history = {
        1: {
            "history": [
                {"timestamp": "2025-06-10T10:00:00+00:00", "probability": 0.4},
                {"timestamp": "2025-06-10T12:00:00+00:00", "probability": 0.45},
                {"timestamp": "2025-06-10T07:00:00-05:00", "probability": 0.45},  # same instant, different offset
            ]
        },
        2: {
            "history": [
                {"timestamp": "2025-06-10T10:00:00+00:00", "probability": 0.6},
                {"timestamp": "2025-06-10T15:00:00+00:00", "probability": 0.55},
            ]
        },
    }
    cov = futures_routes._measure_history_coverage(outcome_history)
    assert cov == {
        "coverage_start": "2025-06-10T10:00:00+00:00",
        "coverage_end": "2025-06-10T15:00:00+00:00",
        "coverage_hours": 5.0,
        "observation_times": 4,
    }


_LOCAL_PG_HOST = "127.0.0.1"
_LOCAL_PG_PORT = "5432"


def _local_pg_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("PG") and k != "DATABASE_URL"
    }
    env["PGHOST"] = _LOCAL_PG_HOST
    env["PGPORT"] = _LOCAL_PG_PORT
    env["PGUSER"] = getpass.getuser()
    env["PGDATABASE"] = "postgres"
    return env


def _pg_tools_available() -> bool:
    return all(shutil.which(tool) is not None for tool in ("pg_isready", "createdb", "dropdb"))


def _local_pg_available() -> bool:
    if not _pg_tools_available():
        return False
    res = subprocess.run(
        ["pg_isready"],
        env=_local_pg_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    return res.returncode == 0


def test_local_pg_probe_never_inherits_external_pghost_or_drops_before_create(monkeypatch):
    monkeypatch.setenv("PGHOST", "prod.example.invalid")
    monkeypatch.setenv("PGPORT", "6432")
    monkeypatch.setenv("PGUSER", "remote_user")
    monkeypatch.setenv("PGPASSWORD", "not-real")
    monkeypatch.setenv("DATABASE_URL", "postgresql://remote@prod.example.invalid/prod")

    env = _local_pg_env()
    assert env["PGHOST"] == _LOCAL_PG_HOST
    assert env["PGPORT"] == _LOCAL_PG_PORT
    assert env["PGUSER"] == getpass.getuser()
    assert env["PGDATABASE"] == "postgres"
    assert "PGPASSWORD" not in env
    assert "DATABASE_URL" not in env

    # Absent PostgreSQL CLI tools report unavailable without probing or throwing.
    monkeypatch.setattr(shutil, "which", lambda _tool: None)
    assert _local_pg_available() is False

    # Even with an external PGHOST set, createdb runs first on 127.0.0.1 and
    # dropdb is never called before create (nor at all when createdb fails).
    monkeypatch.setattr(shutil, "which", lambda tool: f"/usr/bin/{tool}")
    calls: list[tuple[list[str], dict[str, str]]] = []

    def _fake_run(cmd, env=None, **_kwargs):
        calls.append((list(cmd), dict(env or {})))
        if cmd[0] == "pg_isready":
            return SimpleNamespace(returncode=0, stderr="", stdout="")
        return SimpleNamespace(returncode=1, stderr="mock create failure", stdout="")

    monkeypatch.setattr(subprocess, "run", _fake_run)
    with pytest.raises(pytest.skip.Exception):
        test_postgres_fetch_window_and_read_older_live_match_orm()

    assert [cmd[0] for cmd, _ in calls] == ["pg_isready", "createdb"]
    for _cmd, call_env in calls:
        assert call_env["PGHOST"] == _LOCAL_PG_HOST
        assert call_env["PGPORT"] == _LOCAL_PG_PORT
        assert "PGPASSWORD" not in call_env
        assert "DATABASE_URL" not in call_env


def test_postgres_fetch_window_and_read_older_live_match_orm():
    if not _local_pg_available():
        pytest.skip("local PostgreSQL is unavailable")

    async def _run():
        pg_env = _local_pg_env()
        pg_user = pg_env["PGUSER"]
        db_name = f"bl_14466_parity_{os.getpid()}_{uuid.uuid4().hex[:12]}"
        db_created = False
        created = subprocess.run(
            ["createdb", db_name],
            env=pg_env,
            capture_output=True,
            text=True,
            check=False,
        )
        if created.returncode != 0:
            pytest.skip(f"createdb unavailable in this environment: {created.stderr.strip()}")
        db_created = True
        engine = create_async_engine(
            f"postgresql+asyncpg://{pg_user}@{_LOCAL_PG_HOST}:{_LOCAL_PG_PORT}/{db_name}",
            echo=False,
        )
        try:
            from app.models.models import Base, FuturesMarket, FuturesOddsSnapshot, FuturesOutcome

            tables = [
                t for name, t in Base.metadata.tables.items() if name != "container_provider_anchors"
            ]
            async with engine.begin() as conn:
                await conn.run_sync(lambda sc: Base.metadata.create_all(sc, tables=tables))
                await conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS idx_fos_outcome_captured "
                        "ON futures_odds_snapshots (outcome_id, captured_at)"
                    )
                )

            Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
            cutoff = _FROZEN_NOW - timedelta(hours=24)
            async with Session() as db:
                market = FuturesMarket(
                    id=770001,
                    external_id="TEST-PARITY-14466",
                    name="Parity Test Market",
                    source="kalshi",
                    status="open",
                    mutually_exclusive=True,
                )
                db.add(market)
                await db.flush()
                o1 = FuturesOutcome(
                    id=770101, market_id=market.id, name="Alpha", external_id="A", current_probability=0.55
                )
                o2 = FuturesOutcome(
                    id=770102, market_id=market.id, name="Beta", external_id="B", current_probability=0.45
                )
                db.add_all([o1, o2])
                await db.flush()

                snaps = []
                # 6 older instants before cutoff (so cap=3 tests thinned path too)
                for i in range(6):
                    ts = cutoff - timedelta(hours=12 - i * 2)
                    snaps.append(
                        FuturesOddsSnapshot(
                            outcome_id=o1.id,
                            bookmaker="kalshi",
                            probability=round(0.50 + i * 0.01, 4),
                            yes_bid=round(0.49 + i * 0.01, 4),
                            yes_ask=round(0.51 + i * 0.01, 4),
                            last_price=round(0.50 + i * 0.01, 4),
                            captured_at=ts,
                            reading_count=3 if i == 0 else 1,
                            valid_until=ts + timedelta(hours=1),
                        )
                    )
                # 2 rows inside window
                snaps.append(
                    FuturesOddsSnapshot(
                        outcome_id=o1.id,
                        bookmaker="kalshi",
                        probability=0.56,
                        yes_bid=0.55,
                        yes_ask=0.57,
                        last_price=0.56,
                        captured_at=cutoff + timedelta(hours=1),
                        reading_count=1,
                        valid_until=cutoff + timedelta(hours=2),
                    )
                )
                snaps.append(
                    FuturesOddsSnapshot(
                        outcome_id=o2.id,
                        bookmaker="draftkings",
                        probability=0.44,
                        american_odds=125,
                        captured_at=cutoff + timedelta(hours=2),
                        reading_count=2,
                        valid_until=cutoff + timedelta(hours=4),
                    )
                )
                db.add_all(snaps)
                await db.commit()

            async with Session() as db:
                # 1. fetch_window_snapshot_points (by oids and by market_id)
                fast_oids = await fetch_window_snapshot_points(db, [770101, 770102], cutoff)
                fast_mkt = await fetch_window_snapshot_points(db, [], cutoff, market_id=770001)
                orm_rows = sorted(
                    (
                        await db.execute(
                            select(FuturesOddsSnapshot).where(
                                FuturesOddsSnapshot.outcome_id.in_([770101, 770102]),
                                FuturesOddsSnapshot.captured_at >= cutoff,
                            )
                        )
                    ).scalars().all(),
                    key=lambda r: (r.captured_at, r.id),
                )
                assert all(type(r) is FoldedSnapshotPoint for r in fast_oids)
                assert _pts_signature(fast_oids) == _pts_signature(orm_rows)
                assert _pts_signature(fast_mkt) == _pts_signature(orm_rows)

                # 2. read_older_live unthinned (cap=10)
                older_all = await read_older_live(db, [770101, 770102], before=cutoff, cap=10)
                orm_older = (
                    await db.execute(
                        select(FuturesOddsSnapshot)
                        .where(
                            FuturesOddsSnapshot.outcome_id.in_([770101, 770102]),
                            FuturesOddsSnapshot.captured_at < cutoff,
                        )
                        .order_by(FuturesOddsSnapshot.captured_at, FuturesOddsSnapshot.id)
                    )
                ).scalars().all()
                assert older_all.thinned is False
                assert older_all.instants == 6
                assert all(type(r) is FoldedSnapshotPoint for r in older_all.rows)
                assert _pts_signature(older_all.rows) == _pts_signature(orm_older)

                # 3. read_older_live thinned (cap=3) keeps first and last instant
                older_thin = await read_older_live(db, [770101, 770102], before=cutoff, cap=3)
                assert older_thin.thinned is True
                assert older_thin.instants == 6
                assert older_thin.rows[0].captured_at == orm_older[0].captured_at
                assert older_thin.rows[-1].captured_at == orm_older[-1].captured_at
                assert len(older_thin.rows) < len(orm_older)
        finally:
            await engine.dispose()
            if db_created:
                subprocess.run(
                    ["dropdb", "--force", "--if-exists", db_name],
                    env=pg_env,
                    check=False,
                )

    asyncio.run(_run())
