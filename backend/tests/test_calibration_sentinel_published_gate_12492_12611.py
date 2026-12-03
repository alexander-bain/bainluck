"""#12492 / #12611 — Calibration Sentinel only files breaks the published curve sees.

Pillar: TRUTH. Ship: the Calibration Sentinel skips cohorts that have no
published cell on `/calibration` (excluded or below the publish bar) and
suppresses unverified (`published_unknown`) cohorts, while genuinely broken
published cohorts (`real_break` / `exclusion_harms`) still file.
"""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace

import pytest

import app.services.durable_snapshots as durable_snapshots
import app.tasks.calibration_sentinel as cs
import app.utils.durable_state as durable_state
from app.tasks.calibration_sentinel import (
    DISP_EXCLUSION_HARMS,
    DISP_EXCLUSION_WORKING,
    DISP_NOT_PROVABLE,
    DISP_PUBLISHED_UNKNOWN,
    DISP_REAL_BREAK,
    DISP_UNPUBLISHED,
    PUBLISHED_BASIS_CANONICAL,
    PUBLISHED_BASIS_LIMITED_MASK,
    PUBLISHED_MIN_N,
    build_canonical_futures_chunk_sql,
    build_canonical_futures_roster_sql,
    build_issue_body,
    build_reobservation_comment,
    fold_canonical_published_rows,
    raw_vs_published,
    should_file_cohort,
)

THRESHOLD = 5.0
PUBLISH_BAR = 1000


def _futures_row(
    *,
    source: str = "kalshi",
    category: str = "energy",
    series_family: str = "KXWTIH",
    structure_class: str = "binary",
    bucket: int = 9,
    n: int = 1500,
    winners: int = 300,
    cp: float = 0.92,
    pub_n: int = 0,
    pub_winners: int = 0,
) -> dict:
    return {
        "provenance": "futures",
        "source": source,
        "category": category,
        "series_family": series_family,
        "structure_class": structure_class,
        "bucket": bucket,
        "price_band": None,
        "n": n,
        "winners": winners,
        "sum_prob": cp * n,
        "malformed_binary_n": 0,
        "esports_bundle_n": 0,
        "mex_norm_n": 0,
        "void_n": 0,
        "heuristic_n": 0,
        "kalshi_prop_threshold_n": 0,
        "golf_round_price_unanchored_n": 0,
        "any_known_n": 0,
        "pub_n": pub_n,
        "pub_winners": pub_winners,
        "pub_sum_prob": cp * pub_n,
        "min_created_at": None,
    }


def _drive(
    monkeypatch,
    *,
    raw_futures_rows: list[dict],
    canonical_rows: list[dict] | None,
    events_rows: list[dict] | None = None,
    publish_bar: int = PUBLISH_BAR,
):
    filed: list[dict] = []

    class _Result:
        def __init__(self, rows):
            self._rows = rows

        def mappings(self):
            return iter(self._rows)

    class _FakeSession:
        async def execute(self, stmt, params=None):
            sql = str(stmt)
            if sql == cs._FUTURES_MINING_SQL:
                return _Result([dict(r) for r in raw_futures_rows])
            if sql == cs._EVENTS_MINING_SQL:
                return _Result([dict(r) for r in (events_rows or [])])
            return _Result([])

        async def rollback(self):
            return None

    @contextlib.asynccontextmanager
    async def _session():
        yield _FakeSession()

    async def _canon(session, flagged_futures):
        if canonical_rows is None:
            raise RuntimeError("canonical query failed")
        return fold_canonical_published_rows(canonical_rows)

    monkeypatch.setattr(cs, "_load_published_calibration_snapshot", lambda: None)

    async def _placeholder(session, dims):
        return None

    async def _samples(session, dims, limit=12):
        return []

    async def _no_capture(session, prev):
        return {"findings": []}

    async def _publish(**kwargs):
        return {"durable": "ok", "volatile": "ok"}

    def _file(cohort, explained_by, coverage):
        filed.append(cohort)
        return {"fingerprint": cohort["fingerprint"], "action": "filed"}

    monkeypatch.setattr(cs, "_load_overrides", lambda: None)
    monkeypatch.setattr(cs, "get_task_session", _session)
    monkeypatch.setattr(cs, "_evaluate_canonical_published_futures", _canon)
    monkeypatch.setattr(cs, "_placeholder_fraction", _placeholder)
    monkeypatch.setattr(cs, "_sample_rows", _samples)
    monkeypatch.setattr(cs, "_read_capture_baseline", lambda: None)
    monkeypatch.setattr(cs, "_write_capture_baseline", lambda snap: None)
    monkeypatch.setattr(cs, "_mine_capture_cohorts", _no_capture)
    monkeypatch.setattr(cs, "file_cohort_issue", _file)
    monkeypatch.setattr(durable_snapshots, "publish_sentinel_evidence", _publish)
    monkeypatch.setattr(
        durable_state,
        "evaluate_publication",
        lambda **kw: SimpleNamespace(raise_if_failed=lambda label: None),
    )

    stats = asyncio.run(cs._run_calibration_sentinel(publish_bar=publish_bar))
    return stats, filed


class TestShouldFileCohort:
    @pytest.mark.parametrize(
        ("disposition", "expected"),
        [
            (DISP_REAL_BREAK, True),
            (DISP_EXCLUSION_HARMS, True),
            (DISP_EXCLUSION_WORKING, False),
            (DISP_UNPUBLISHED, False),
            (DISP_PUBLISHED_UNKNOWN, False),
            (DISP_NOT_PROVABLE, False),
        ],
    )
    def test_only_published_breaks_file_when_suppressed(self, disposition, expected):
        cohort = {"disposition": disposition, "explained_by": None}
        assert should_file_cohort(cohort, suppress_known=True) is expected

    def test_explained_cohort_does_not_file_even_if_real_break(self):
        cohort = {"disposition": DISP_REAL_BREAK, "explained_by": "mex_normalization"}
        assert should_file_cohort(cohort, suppress_known=True) is False

    def test_backtest_does_not_suppress_any_disposition(self):
        for disposition in (
            DISP_REAL_BREAK,
            DISP_EXCLUSION_HARMS,
            DISP_EXCLUSION_WORKING,
            DISP_UNPUBLISHED,
            DISP_PUBLISHED_UNKNOWN,
            DISP_NOT_PROVABLE,
        ):
            assert should_file_cohort({"disposition": disposition}, suppress_known=False)


class TestPublishBarBoundary:
    @pytest.mark.parametrize("cell_n", [0, 24, 500, 999])
    def test_cell_below_publish_bar_is_unpublished(self, cell_n):
        pub_n = min(cell_n, 500) if cell_n >= PUBLISHED_MIN_N else cell_n
        pub_mce = 25.0 if pub_n >= PUBLISHED_MIN_N else None
        disp, why = raw_vs_published(
            23.75,
            pub_mce,
            pub_n,
            THRESHOLD,
            basis=PUBLISHED_BASIS_CANONICAL,
            publish_bar=PUBLISH_BAR,
            published_cell_n=cell_n,
        )
        assert disp == DISP_UNPUBLISHED
        assert str(PUBLISH_BAR) in why

    def test_zero_canonical_rows_in_cohort_is_unpublished_even_when_cell_passes_bar(self):
        disp, _ = raw_vs_published(
            23.75,
            None,
            0,
            THRESHOLD,
            basis=PUBLISHED_BASIS_CANONICAL,
            publish_bar=PUBLISH_BAR,
            published_cell_n=5000,
        )
        assert disp == DISP_UNPUBLISHED

    def test_exact_publish_bar_files_as_real_break(self):
        disp, _ = raw_vs_published(
            20.0,
            14.5,
            PUBLISH_BAR,
            THRESHOLD,
            basis=PUBLISHED_BASIS_CANONICAL,
            publish_bar=PUBLISH_BAR,
            published_cell_n=PUBLISH_BAR,
        )
        assert disp == DISP_REAL_BREAK

    def test_sub_series_inside_published_category_vs_unpublished_category(self):
        # Same series (n=300, MCE=14pp) sits inside politics (cell_n=1200 -> files)
        # vs energy (cell_n=324 -> skipped as unpublished).
        pub_disp, _ = raw_vs_published(
            18.0,
            14.0,
            300,
            THRESHOLD,
            basis=PUBLISHED_BASIS_CANONICAL,
            publish_bar=PUBLISH_BAR,
            published_cell_n=1200,
        )
        unpub_disp, _ = raw_vs_published(
            18.0,
            14.0,
            300,
            THRESHOLD,
            basis=PUBLISHED_BASIS_CANONICAL,
            publish_bar=PUBLISH_BAR,
            published_cell_n=324,
        )
        assert pub_disp == DISP_REAL_BREAK
        assert unpub_disp == DISP_UNPUBLISHED

    def test_healthy_published_curve_at_or_above_bar_is_exclusion_working(self):
        disp, _ = raw_vs_published(
            22.0,
            1.8,
            1200,
            THRESHOLD,
            basis=PUBLISHED_BASIS_CANONICAL,
            publish_bar=PUBLISH_BAR,
            published_cell_n=1200,
        )
        assert disp == DISP_EXCLUSION_WORKING

    def test_harms_over_publish_bar_still_fires(self):
        disp, _ = raw_vs_published(
            2.1,
            9.4,
            1500,
            THRESHOLD,
            basis=PUBLISHED_BASIS_CANONICAL,
            publish_bar=PUBLISH_BAR,
            published_cell_n=1500,
        )
        assert disp == DISP_EXCLUSION_HARMS

    def test_limited_mask_stays_published_unknown_and_never_files(self):
        disp, _ = raw_vs_published(
            23.75,
            None,
            0,
            THRESHOLD,
            basis=PUBLISHED_BASIS_LIMITED_MASK,
            mask_mce=23.86,
            mask_n=8919,
            publish_bar=PUBLISH_BAR,
            published_cell_n=0,
        )
        assert disp == DISP_PUBLISHED_UNKNOWN
        assert should_file_cohort({"disposition": disp}, suppress_known=True) is False


class TestSentinelEndToEndPublishFiltering:
    def test_kxwtih_zero_published_and_energy_24_outcomes_file_nothing(self, monkeypatch):
        raw_rows = [
            _futures_row(
                source="kalshi",
                category="energy",
                series_family="KXWTIH",
                structure_class="binary",
                bucket=9,
                n=2000,
                winners=1200,
                cp=0.92,
            )
        ]
        # Canonical /calibration carries 0 KXWTIH rows and only 24 healthy energy rows.
        canonical_rows = [
            _futures_row(
                source="kalshi",
                category="energy",
                series_family="KXOTHERENERGY",
                structure_class="binary",
                bucket=5,
                n=24,
                winners=12,
                cp=0.5,
                pub_n=24,
                pub_winners=12,
            )
        ]
        stats, filed = _drive(
            monkeypatch, raw_futures_rows=raw_rows, canonical_rows=canonical_rows
        )
        assert stats["flagged"] > 0
        assert filed == []
        assert all(f["disposition"] == DISP_UNPUBLISHED for f in stats["findings"])
        assert all(f["published_basis"] == PUBLISHED_BASIS_CANONICAL for f in stats["findings"])

    def test_published_politics_break_above_publish_bar_files(self, monkeypatch):
        raw_rows = [
            _futures_row(
                source="polymarket",
                category="politics",
                series_family="politics",
                structure_class="binary",
                bucket=8,
                n=1500,
                winners=600,
                cp=0.80,
                pub_n=1200,
                pub_winners=540,
            )
        ]
        stats, filed = _drive(
            monkeypatch, raw_futures_rows=raw_rows, canonical_rows=raw_rows
        )
        assert filed
        assert all(c["disposition"] == DISP_REAL_BREAK for c in filed)
        assert all(c["published_n"] == 1200 for c in filed)
        assert stats["terminal"] == "complete"

        from app.utils.task_verdict import COMPLETE, verdict_for

        assert verdict_for("calibration_sentinel", stats).verdict == COMPLETE

    def test_canonical_query_failure_fails_closed_without_filing(self, monkeypatch):
        raw_rows = [
            _futures_row(
                source="kalshi",
                category="energy",
                series_family="KXWTIH",
                structure_class="binary",
                bucket=9,
                n=2000,
                winners=1200,
                cp=0.92,
            )
        ]
        stats, filed = _drive(
            monkeypatch, raw_futures_rows=raw_rows, canonical_rows=None
        )
        assert stats["flagged"] > 0
        assert filed == []
        assert any(e.get("scan") == "canonical_futures" for e in stats["errors"])
        assert all(f["disposition"] == DISP_PUBLISHED_UNKNOWN for f in stats["findings"])
        assert stats["terminal"] == "failed"

        from app.utils.task_verdict import ENFORCED_TASKS, FAILED, verdict_for

        assert "calibration_sentinel" in ENFORCED_TASKS
        assert verdict_for("calibration_sentinel", stats).verdict == FAILED

    def test_canonical_wall_deadline_fails_loudly_without_filing(self, monkeypatch):
        from app.tasks.precompute_calibration import VM_ROSTER_MARKET_IDS_PARAM

        raw_rows = [
            _futures_row(
                source="kalshi",
                category="energy",
                series_family="KXWTIH",
                structure_class="binary",
                bucket=9,
                n=2000,
                winners=1200,
                cp=0.92,
            )
        ]
        roster_rows = [
            {
                "market_id": 101,
                "source": "kalshi",
                "vm_id": "vm-k-1",
                "is_grouped": False,
                "category": "energy",
                "ext_prefix": "KXWTIH",
            },
            {
                "market_id": 102,
                "source": "kalshi",
                "vm_id": "vm-k-2",
                "is_grouped": False,
                "category": "energy",
                "ext_prefix": "KXWTIH",
            },
        ]

        class _MapResult:
            def __init__(self, rows):
                self._rows = rows

            def mappings(self):
                return iter(self._rows)

        chunk_calls = 0
        now = [0.0]

        def _clock() -> float:
            return now[0]

        class _SlowSession:
            async def execute(self, stmt, params=None):
                nonlocal chunk_calls
                sql = str(stmt)
                if sql == cs._FUTURES_MINING_SQL:
                    return _MapResult([dict(r) for r in raw_rows])
                if sql == cs._EVENTS_MINING_SQL:
                    return _MapResult([])
                if VM_ROSTER_MARKET_IDS_PARAM in (params or {}):
                    chunk_calls += 1
                    return _MapResult([])
                # Exhaust canonical budget deterministically before chunk 1 executes.
                now[0] += 11.0
                return _MapResult(roster_rows)

            async def rollback(self):
                return None

        @contextlib.asynccontextmanager
        async def _session():
            yield _SlowSession()

        filed: list[dict] = []

        async def _placeholder(session, dims):
            return None

        async def _samples(session, dims, limit=12):
            return []

        async def _no_capture(session, prev):
            return {"findings": []}

        async def _publish(**kwargs):
            return {"durable": "ok", "volatile": "ok"}

        def _file(cohort, explained_by, coverage):
            filed.append(cohort)
            return {"fingerprint": cohort["fingerprint"], "action": "filed"}

        monkeypatch.setattr(cs, "_load_overrides", lambda: None)
        monkeypatch.setattr(cs, "get_task_session", _session)
        monkeypatch.setattr(cs, "CANONICAL_CHUNK_MARKETS", 1)
        monkeypatch.setattr(cs, "_placeholder_fraction", _placeholder)
        monkeypatch.setattr(cs, "_sample_rows", _samples)
        monkeypatch.setattr(cs, "_read_capture_baseline", lambda: None)
        monkeypatch.setattr(cs, "_write_capture_baseline", lambda snap: None)
        monkeypatch.setattr(cs, "_mine_capture_cohorts", _no_capture)
        monkeypatch.setattr(cs, "file_cohort_issue", _file)
        import app.services.durable_snapshots as ds_mod
        import app.utils.durable_state as dst_mod

        monkeypatch.setattr(ds_mod, "publish_sentinel_evidence", _publish)
        monkeypatch.setattr(
            dst_mod,
            "evaluate_publication",
            lambda **kw: SimpleNamespace(raise_if_failed=lambda label: None),
        )

        stats = asyncio.run(
            cs._run_calibration_sentinel(
                canonical_deadline_seconds=10.0,
                monotonic=_clock,
            )
        )
        assert chunk_calls == 0
        assert filed == []
        assert stats["terminal"] == "failed"
        assert any(
            e.get("scan") == "canonical_futures" and "deadline" in e
            for e in stats["errors"]
        )
        assert all(f["disposition"] == DISP_PUBLISHED_UNKNOWN for f in stats["findings"])

        from app.utils.task_verdict import FAILED, verdict_for

        assert verdict_for("calibration_sentinel", stats).verdict == FAILED

    def _run_partial_stop_scenario(
        self, monkeypatch, *, in_flight_timeout: bool
    ):
        from app.tasks.precompute_calibration import VM_ROSTER_MARKET_IDS_PARAM

        raw_rows = [
            _futures_row(
                source="kalshi",
                category="energy",
                series_family="KXWTIH",
                structure_class="binary",
                bucket=9,
                n=2000,
                winners=1200,
                cp=0.92,
            ),
            _futures_row(
                source="kalshi",
                category="politics",
                series_family="KXPRES",
                structure_class="binary",
                bucket=8,
                n=2000,
                winners=1100,
                cp=0.80,
            ),
        ]
        roster_rows = [
            {
                "market_id": 101,
                "source": "kalshi",
                "vm_id": "vm-e-1",
                "is_grouped": False,
                "category": "energy",
                "ext_prefix": "KXWTIH",
            },
            {
                "market_id": 201,
                "source": "kalshi",
                "vm_id": "vm-p-1",
                "is_grouped": False,
                "category": "politics",
                "ext_prefix": "KXPRES",
            },
            {
                "market_id": 202,
                "source": "kalshi",
                "vm_id": "vm-p-2",
                "is_grouped": False,
                "category": "politics",
                "ext_prefix": "KXPRES",
            },
            {
                "market_id": 203,
                "source": "kalshi",
                "vm_id": "vm-p-3",
                "is_grouped": False,
                "category": "politics",
                "ext_prefix": "KXPRES",
            },
        ]
        energy_chunk_rows = [
            _futures_row(
                source="kalshi",
                category="energy",
                series_family="KXWTIH",
                structure_class="binary",
                bucket=9,
                n=24,
                winners=12,
                cp=0.5,
                pub_n=24,
                pub_winners=12,
            )
        ]

        class _MapResult:
            def __init__(self, rows):
                self._rows = rows

            def mappings(self):
                return iter(self._rows)

        chunk_calls = 0
        now = [0.0]

        def _clock() -> float:
            return now[0]

        class _PartialSlowSession:
            async def execute(self, stmt, params=None):
                nonlocal chunk_calls
                sql = str(stmt)
                if sql == cs._FUTURES_MINING_SQL:
                    return _MapResult([dict(r) for r in raw_rows])
                if sql == cs._EVENTS_MINING_SQL:
                    return _MapResult([])
                if VM_ROSTER_MARKET_IDS_PARAM in (params or {}):
                    chunk_calls += 1
                    mids = list(params[VM_ROSTER_MARKET_IDS_PARAM])
                    if mids == [101]:
                        if not in_flight_timeout:
                            # Step the controlled clock past canonical_deadline after chunk 1 completes.
                            now[0] += 11.0
                        return _MapResult(energy_chunk_rows)
                    if in_flight_timeout:
                        raise asyncio.TimeoutError()
                    return _MapResult([])
                return _MapResult(roster_rows)

            async def rollback(self):
                return None

        @contextlib.asynccontextmanager
        async def _session():
            yield _PartialSlowSession()

        filed: list[dict] = []

        async def _placeholder(session, dims):
            return None

        async def _samples(session, dims, limit=12):
            return []

        async def _no_capture(session, prev):
            return {"findings": []}

        async def _publish(**kwargs):
            return {"durable": "ok", "volatile": "ok"}

        def _file(cohort, explained_by, coverage):
            filed.append(cohort)
            return {"fingerprint": cohort["fingerprint"], "action": "filed"}

        import app.services.durable_snapshots as ds_mod
        import app.utils.durable_state as dst_mod

        monkeypatch.setattr(cs, "_load_overrides", lambda: None)
        monkeypatch.setattr(cs, "get_task_session", _session)
        monkeypatch.setattr(cs, "CANONICAL_CHUNK_MARKETS", 1)
        monkeypatch.setattr(cs, "_placeholder_fraction", _placeholder)
        monkeypatch.setattr(cs, "_sample_rows", _samples)
        monkeypatch.setattr(cs, "_read_capture_baseline", lambda: None)
        monkeypatch.setattr(cs, "_write_capture_baseline", lambda snap: None)
        monkeypatch.setattr(cs, "_mine_capture_cohorts", _no_capture)
        monkeypatch.setattr(cs, "file_cohort_issue", _file)
        monkeypatch.setattr(ds_mod, "publish_sentinel_evidence", _publish)
        monkeypatch.setattr(
            dst_mod,
            "evaluate_publication",
            lambda **kw: SimpleNamespace(raise_if_failed=lambda label: None),
        )

        run_kwargs: dict[str, object] = {}
        if not in_flight_timeout:
            run_kwargs["canonical_deadline_seconds"] = 10.0
            run_kwargs["monotonic"] = _clock

        stats = asyncio.run(cs._run_calibration_sentinel(**run_kwargs))
        assert filed == []
        assert stats["terminal"] == "partial"
        assert stats["canonical_unread_markets"] == 3
        assert stats["canonical_unread_chunks"] == 3
        assert any(
            e.get("scan") == "canonical_futures" and "partial" in e
            for e in stats["errors"]
        )

        energy_findings = [
            f for f in stats["findings"] if f["dims"].get("category") == "energy"
        ]
        politics_findings = [
            f for f in stats["findings"] if f["dims"].get("category") == "politics"
        ]
        assert energy_findings
        assert politics_findings
        assert all(f["disposition"] == DISP_UNPUBLISHED for f in energy_findings)
        assert all(f["disposition"] == DISP_PUBLISHED_UNKNOWN for f in politics_findings)

        from app.utils.task_verdict import PARTIAL, verdict_for

        assert verdict_for("calibration_sentinel", stats).verdict == PARTIAL
        return chunk_calls

    def test_large_flagged_population_hits_wall_cleanly_as_partial(self, monkeypatch):
        chunk_calls = self._run_partial_stop_scenario(
            monkeypatch, in_flight_timeout=False
        )
        assert chunk_calls == 1

    def test_in_flight_canonical_chunk_timeout_stops_cleanly_as_partial(
        self, monkeypatch
    ):
        chunk_calls = self._run_partial_stop_scenario(
            monkeypatch, in_flight_timeout=True
        )
        assert chunk_calls == 2

    def test_cross_source_category_counts_toward_publish_bar_when_one_source_flagged(
        self, monkeypatch
    ):
        from app.tasks.precompute_calibration import VM_ROSTER_MARKET_IDS_PARAM

        executed: list[tuple[str, dict]] = []
        roster_rows = [
            {
                "market_id": 101,
                "source": "kalshi",
                "vm_id": "vm-k-1",
                "is_grouped": False,
                "category": "energy",
                "ext_prefix": "KXWTIH",
            },
            {
                "market_id": 201,
                "source": "polymarket",
                "vm_id": "vm-p-1",
                "is_grouped": False,
                "category": "energy",
                "ext_prefix": "energy",
            },
            {
                "market_id": 301,
                "source": "polymarket",
                "vm_id": "vm-p-weather",
                "is_grouped": False,
                "category": "weather",
                "ext_prefix": "weather",
            },
        ]
        chunk_rows = [
            _futures_row(
                source="kalshi",
                category="energy",
                series_family="KXWTIH",
                structure_class="binary",
                bucket=8,
                n=400,
                winners=160,
                cp=0.80,
                pub_n=400,
                pub_winners=160,
            ),
            _futures_row(
                source="polymarket",
                category="energy",
                series_family="energy",
                structure_class="binary",
                bucket=8,
                n=800,
                winners=640,
                cp=0.80,
                pub_n=800,
                pub_winners=640,
            ),
        ]

        class _MapResult:
            def __init__(self, rows):
                self._rows = rows

            def mappings(self):
                return iter(self._rows)

        class _StubSession:
            async def execute(self, stmt, params=None):
                sql = str(stmt)
                executed.append((sql, dict(params or {})))
                if len(executed) == 1:
                    return _MapResult(roster_rows)
                return _MapResult(chunk_rows)

        flagged_kalshi_energy = {
            "dims": {"provenance": "futures", "source": "kalshi", "category": "energy"},
            "provenance": "futures",
        }
        canon = asyncio.run(
            cs._evaluate_canonical_published_futures(
                _StubSession(), [flagged_kalshi_energy]
            )
        )
        assert len(executed) == 2
        assert "WHERE vm.source = ANY" not in executed[0][0]
        assert executed[0][1] == {}
        assert set(executed[1][1][VM_ROSTER_MARKET_IDS_PARAM]) == {101, 201}
        assert canon is not None
        assert canon["category_n"]["energy"] == 1200

        raw_rows = [
            _futures_row(
                source="kalshi",
                category="energy",
                series_family="KXWTIH",
                structure_class="binary",
                bucket=8,
                n=1000,
                winners=400,
                cp=0.80,
                pub_n=400,
                pub_winners=160,
            ),
            _futures_row(
                source="polymarket",
                category="energy",
                series_family="energy",
                structure_class="binary",
                bucket=8,
                n=800,
                winners=640,
                cp=0.80,
                pub_n=800,
                pub_winners=640,
            ),
        ]
        _, filed = _drive(
            monkeypatch, raw_futures_rows=raw_rows, canonical_rows=chunk_rows
        )
        kalshi_energy_filed = [
            f
            for f in filed
            if f["dims"] == {"provenance": "futures", "source": "kalshi", "category": "energy"}
        ]
        assert len(kalshi_energy_filed) == 1
        assert kalshi_energy_filed[0]["disposition"] == DISP_REAL_BREAK
        assert kalshi_energy_filed[0]["published_cell_n"] == 1200


class TestCanonicalSqlReuseAndCopy:
    def test_canonical_sql_reuses_calibration_population_ctes_verbatim(self):
        from app.tasks.precompute_calibration import _calibration_population_ctes

        canonical_body = _calibration_population_ctes()
        roster_sql = build_canonical_futures_roster_sql()
        chunk_sql = build_canonical_futures_chunk_sql()
        assert canonical_body in roster_sql
        assert "FROM deduped d" in chunk_sql
        assert "KALSHI_WRITER_BAR_MET" not in cs_source_without_comments()

    def test_unpublished_body_and_recurrence_say_not_published(self):
        cohort = {
            "dims": {"provenance": "futures", "source": "kalshi", "series": "KXWTIH"},
            "cohort_key": (("provenance", "futures"), ("source", "kalshi"), ("series", "KXWTIH")),
            "fingerprint": "ed4aee2efccc",
            "mce": 23.75,
            "total_n": 9034,
            "published_mce": None,
            "published_n": 0,
            "published_cell_n": 24,
            "publish_bar": 1000,
            "published_basis": PUBLISHED_BASIS_CANONICAL,
            "disposition": DISP_UNPUBLISHED,
            "disposition_why": "no published cell clears the 1000-outcome publish bar",
            "provenance": "futures",
            "category": None,
            "is_new_format": False,
            "hook_signature": True,
            "buckets": [{"bucket": i, "n": 0, "winners": 0, "sum_prob": 0.0} for i in range(10)],
            "overlap_fractions": {},
        }
        body = build_issue_body(cohort, None, 0.0)
        comment = build_reobservation_comment(cohort)
        assert "not published on /calibration" in body
        assert "publish bar 1000" in body
        assert "not published on /calibration" in comment
        assert "ABSENT" in comment

    def test_partition_vm_chunks_keeps_vm_groups_whole(self):
        roster = [
            {"market_id": 1, "vm_id": "vm-b"},
            {"market_id": 2, "vm_id": "vm-b"},
            {"market_id": 3, "vm_id": "vm-b"},
            {"market_id": 4, "vm_id": "vm-a"},
            {"market_id": 5, "vm_id": "vm-c"},
        ]
        chunks = cs._partition_vm_chunks(roster, chunk_markets=2)
        assert [sorted(r["market_id"] for r in c) for c in chunks] == [
            [4],
            [1, 2, 3],
            [5],
        ]


class TestSnapshotFastPathForBigCategories12492:
    def test_published_category_cohort_with_real_break_files_with_zero_canonical_chunks(
        self, monkeypatch
    ):
        import json

        # Big published `economics` category (`n=2000 >= publish_bar=1000`) with a
        # real 20.0 pp break in `calibration:main["buckets"]` (expected 0.80, win 0.60).
        snapshot_payload = {
            "buckets": [
                {
                    "bucket_idx": 8,
                    "source": "kalshi",
                    "category": "economics",
                    "price_moved": False,
                    "n": 800,
                    "winners": 480,
                    "sum_prob": 640.0,
                },
                {
                    "bucket_idx": 8,
                    "source": "polymarket",
                    "category": "economics",
                    "price_moved": False,
                    "n": 800,
                    "winners": 480,
                    "sum_prob": 640.0,
                },
                {
                    "bucket_idx": 8,
                    "source": "datagolf",
                    "category": "economics",
                    "price_moved": False,
                    "n": 400,
                    "winners": 240,
                    "sum_prob": 320.0,
                },
            ]
        }

        class _StubRedis:
            def get(self, key: str):
                if key == "bainluck:calibration:main":
                    return json.dumps(snapshot_payload)
                return None

        # Only `("provenance", "futures"), ("category", "economics")` clears n>=1000
        # (`800` per source, `<=800` per structure, `400` per series), exercising the
        # real `_cohort_needs_canonical_db` partition with zero monkeypatching.
        raw_economics = [
            _futures_row(
                source="kalshi",
                category="economics",
                series_family="KXEC1",
                structure_class="binary",
                bucket=8,
                n=400,
                winners=240,
                cp=0.80,
                pub_n=400,
                pub_winners=240,
            ),
            _futures_row(
                source="kalshi",
                category="economics",
                series_family="KXEC2",
                structure_class="mex_multi",
                bucket=8,
                n=400,
                winners=240,
                cp=0.80,
                pub_n=400,
                pub_winners=240,
            ),
            _futures_row(
                source="polymarket",
                category="economics",
                series_family="econ-bin",
                structure_class="binary",
                bucket=8,
                n=400,
                winners=240,
                cp=0.80,
                pub_n=400,
                pub_winners=240,
            ),
            _futures_row(
                source="polymarket",
                category="economics",
                series_family="econ-multi",
                structure_class="multi_nonmex",
                bucket=8,
                n=400,
                winners=240,
                cp=0.80,
                pub_n=400,
                pub_winners=240,
            ),
            _futures_row(
                source="datagolf",
                category="economics",
                series_family="DGEC",
                structure_class="mex_multi",
                bucket=8,
                n=400,
                winners=240,
                cp=0.80,
                pub_n=400,
                pub_winners=240,
            ),
        ]

        canonical_calls: list[list[dict]] = []

        async def _forbid_canonical(*_args, **_kwargs):
            canonical_calls.append(list(_args))
            raise AssertionError(
                "category-level cohort must be answered from calibration:main without canonical DB chunks"
            )

        filed: list[dict] = []

        class _Result:
            def __init__(self, rows):
                self._rows = rows

            def mappings(self):
                return iter(self._rows)

        class _Session:
            async def execute(self, stmt, params=None):
                sql = str(stmt)
                if sql == cs._FUTURES_MINING_SQL:
                    return _Result([dict(r) for r in raw_economics])
                if sql == cs._EVENTS_MINING_SQL:
                    return _Result([])
                raise AssertionError(f"unexpected SQL executed: {sql[:80]}")

            async def rollback(self):
                return None

        @contextlib.asynccontextmanager
        async def _session():
            yield _Session()

        async def _placeholder(_session, _dims):
            return None

        async def _samples(_session, _dims, limit=12):
            return []

        async def _capture(_session, _prev):
            return {"findings": [], "_findings_objs": [], "snapshot": {}}

        async def _publish_noop(**kwargs):
            return {"durable": "ok", "volatile": "ok"}

        def _capture_file(cohort, explained_by, coverage):
            filed.append(cohort)
            return {"status": "created", "number": len(filed)}

        monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda: _StubRedis())
        monkeypatch.setattr(cs, "get_task_session", _session)
        monkeypatch.setattr(cs, "_evaluate_canonical_published_futures", _forbid_canonical)
        monkeypatch.setattr(cs, "_placeholder_fraction", _placeholder)
        monkeypatch.setattr(cs, "_sample_rows", _samples)
        monkeypatch.setattr(cs, "_mine_capture_cohorts", _capture)
        monkeypatch.setattr(cs, "_read_capture_baseline", lambda: None)
        monkeypatch.setattr(cs, "_write_capture_baseline", lambda snap: None)
        monkeypatch.setattr(cs, "file_cohort_issue", _capture_file)
        monkeypatch.setattr(cs, "_load_overrides", lambda: None)
        monkeypatch.setattr(durable_snapshots, "publish_sentinel_evidence", _publish_noop)
        monkeypatch.setattr(
            durable_state,
            "evaluate_publication",
            lambda **_kw: SimpleNamespace(raise_if_failed=lambda _w: None),
        )

        stats = asyncio.run(cs._run_calibration_sentinel(publish_bar=1000))
        assert canonical_calls == []
        assert stats["terminal"] == "complete"
        assert len(filed) >= 1
        cat_findings = [
            f
            for f in stats["findings"]
            if f["dims"] == {"provenance": "futures", "category": "economics"}
        ]
        assert len(cat_findings) == 1
        assert cat_findings[0]["disposition"] == DISP_REAL_BREAK
        assert cat_findings[0]["published_n"] == 2000
        assert cat_findings[0]["published_cell_n"] == 2000

    def test_series_cohort_in_economics_scans_only_its_own_vm_ids_not_whole_category(
        self, monkeypatch
    ):
        import json
        from app.tasks.precompute_calibration import VM_ROSTER_MARKET_IDS_PARAM

        # `economics` already clears publish bar in `calibration:main`; `kalshi × KXWTIH`
        # has 0 published rows in canonical DB while unrelated `economics` series sit beside it.
        snapshot_payload = {
            "buckets": [
                {
                    "bucket_idx": 5,
                    "source": "polymarket",
                    "category": "economics",
                    "price_moved": False,
                    "n": 37742,
                    "winners": 18871,
                    "sum_prob": 18871.0,
                }
            ]
        }

        class _StubRedis:
            def get(self, key: str):
                if key == "bainluck:calibration:main":
                    return json.dumps(snapshot_payload)
                return None

        roster_rows = [
            {
                "market_id": 101,
                "source": "kalshi",
                "vm_id": "vm-kxwtih",
                "is_grouped": False,
                "category": "economics",
                "ext_prefix": "KXWTIH",
            },
            {
                "market_id": 999,
                "source": "kalshi",
                "vm_id": "vm-other-econ-1",
                "is_grouped": False,
                "category": "economics",
                "ext_prefix": "KXCPI",
            },
            {
                "market_id": 998,
                "source": "polymarket",
                "vm_id": "vm-poly-econ",
                "is_grouped": False,
                "category": "economics",
                "ext_prefix": "economics",
            },
        ]
        executed_chunk_market_ids: list[list[int]] = []

        class _Result:
            def __init__(self, rows):
                self._rows = rows

            def mappings(self):
                return iter(self._rows)

        class _StubSession:
            async def execute(self, stmt, params=None):
                params = params or {}
                if VM_ROSTER_MARKET_IDS_PARAM in params:
                    executed_chunk_market_ids.append(list(params[VM_ROSTER_MARKET_IDS_PARAM]))
                    return _Result([])  # KXWTIH has 0 published rows
                return _Result(roster_rows)

        monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda: _StubRedis())
        flagged_series = {
            "dims": {"provenance": "futures", "source": "kalshi", "series": "KXWTIH"},
            "provenance": "futures",
        }
        canon = asyncio.run(
            cs._evaluate_canonical_published_futures(
                _StubSession(),
                [flagged_series],
                use_snapshot_category_totals=True,
            )
        )
        assert executed_chunk_market_ids == [[101]]
        assert canon is not None
        assert canon["evaluated_markets"] == 1
        assert ("kalshi", "KXWTIH") in canon["complete_series"]
        assert canon["partial"] is False

    def test_run_calibration_sentinel_uses_snapshot_to_scope_series_reads_to_own_chunks(
        self, monkeypatch
    ):
        import json
        from app.tasks.precompute_calibration import VM_ROSTER_MARKET_IDS_PARAM

        # Snapshot holds calibrated futures history for `economics` well above
        # publish_bar=1000 so category/source/source+category resolve in memory
        # while only `kalshi × KXWTIH` enters `_evaluate_canonical_published_futures`.
        snapshot_payload = {
            "buckets": [
                {
                    "bucket_idx": 5,
                    "source": "polymarket",
                    "category": "economics",
                    "price_moved": False,
                    "n": 37742,
                    "winners": 18871,
                    "sum_prob": 18871.0,
                }
            ]
        }

        class _StubRedis:
            def get(self, key: str):
                if key == "bainluck:calibration:main":
                    return json.dumps(snapshot_payload)
                return None

        # Split KXWTIH across two structures (500 each < SENTINEL_N_FLOOR=1000) so
        # no structure cohort flags alongside the `kalshi × KXWTIH` series cohort.
        raw_economics = [
            _futures_row(
                source="kalshi",
                category="economics",
                series_family="KXWTIH",
                structure_class="binary",
                bucket=8,
                n=500,
                winners=250,
                cp=0.80,
                pub_n=0,
                pub_winners=0,
            ),
            _futures_row(
                source="kalshi",
                category="economics",
                series_family="KXWTIH",
                structure_class="mex_multi",
                bucket=8,
                n=500,
                winners=250,
                cp=0.80,
                pub_n=0,
                pub_winners=0,
            ),
        ]

        # Canonical roster has 1 KXWTIH market (101) surrounded by unrelated
        # `economics` rows representing a category far larger than the wall.
        roster_rows = [
            {
                "market_id": 101,
                "source": "kalshi",
                "vm_id": "vm-kxwtih",
                "is_grouped": False,
                "category": "economics",
                "ext_prefix": "KXWTIH",
            },
            *[
                {
                    "market_id": 2000 + i,
                    "source": "polymarket" if i % 2 == 0 else "kalshi",
                    "vm_id": f"vm-econ-other-{i}",
                    "is_grouped": False,
                    "category": "economics",
                    "ext_prefix": "economics" if i % 2 == 0 else "KXCPI",
                }
                for i in range(500)
            ],
        ]

        executed_chunk_market_ids: list[list[int]] = []

        class _Result:
            def __init__(self, rows):
                self._rows = rows

            def mappings(self):
                return iter(self._rows)

        class _Session:
            async def execute(self, stmt, params=None):
                sql = str(stmt)
                params = params or {}
                if sql == cs._FUTURES_MINING_SQL:
                    return _Result([dict(r) for r in raw_economics])
                if sql == cs._EVENTS_MINING_SQL:
                    return _Result([])
                if VM_ROSTER_MARKET_IDS_PARAM in params:
                    chunk_ids = list(params[VM_ROSTER_MARKET_IDS_PARAM])
                    executed_chunk_market_ids.append(chunk_ids)
                    # Unscoped reads touching the huge non-series `economics` chunks
                    # hit the canonical deadline wall -> partial run.
                    if any(mid != 101 for mid in chunk_ids):
                        raise cs.CanonicalDeadlineError(
                            "unscoped economics category chunks exceeded wall"
                        )
                    return _Result([])
                return _Result(roster_rows)

            async def rollback(self):
                return None

        @contextlib.asynccontextmanager
        async def _session():
            yield _Session()

        async def _placeholder(_session, _dims):
            return None

        async def _samples(_session, _dims, limit=12):
            return []

        async def _capture(_session, _prev):
            return {"findings": [], "_findings_objs": [], "snapshot": {}}

        async def _publish_noop(**kwargs):
            return {"durable": "ok", "volatile": "ok"}

        monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda: _StubRedis())
        monkeypatch.setattr(cs, "get_task_session", _session)
        monkeypatch.setattr(cs, "_placeholder_fraction", _placeholder)
        monkeypatch.setattr(cs, "_sample_rows", _samples)
        monkeypatch.setattr(cs, "_mine_capture_cohorts", _capture)
        monkeypatch.setattr(cs, "_read_capture_baseline", lambda: None)
        monkeypatch.setattr(cs, "_write_capture_baseline", lambda snap: None)
        monkeypatch.setattr(
            cs, "file_cohort_issue", lambda c, e, cov: {"status": "created", "number": 1}
        )
        monkeypatch.setattr(cs, "_load_overrides", lambda: None)
        monkeypatch.setattr(durable_snapshots, "publish_sentinel_evidence", _publish_noop)
        monkeypatch.setattr(
            durable_state,
            "evaluate_publication",
            lambda **_kw: SimpleNamespace(raise_if_failed=lambda _w: None),
        )

        stats = asyncio.run(cs._run_calibration_sentinel(publish_bar=1000))
        assert executed_chunk_market_ids == [[101]]
        assert stats["terminal"] == "complete"
        kxwtih_findings = [
            f
            for f in stats["findings"]
            if f["dims"] == {"provenance": "futures", "source": "kalshi", "series": "KXWTIH"}
        ]
        assert len(kxwtih_findings) == 1
        assert kxwtih_findings[0]["disposition"] == DISP_UNPUBLISHED

    def test_fold_snapshot_published_futures_ignores_game_source_buckets_in_same_category(
        self,
    ):
        futures_bucket = {
            "bucket_idx": 5,
            "source": "kalshi",
            "category": "sports",
            "price_moved": False,
            "n": 1000,
            "winners": 500,
            "sum_prob": 500.0,
        }
        mixed_snapshot = {
            "buckets": [
                futures_bucket,
                {
                    "bucket_idx": 5,
                    "source": "betting",
                    "category": "sports",
                    "price_moved": True,
                    "n": 5000,
                    "winners": 4900,
                    "sum_prob": 2500.0,
                },
                {
                    "bucket_idx": 5,
                    "source": "espn",
                    "category": "sports",
                    "price_moved": True,
                    "n": 2000,
                    "winners": 100,
                    "sum_prob": 1000.0,
                },
            ]
        }

        baseline = cs.fold_snapshot_published_futures({"buckets": [futures_bucket]})
        mixed = cs.fold_snapshot_published_futures(mixed_snapshot)

        sports_cat_key = (("provenance", "futures"), ("category", "sports"))
        assert mixed["by_cohort_key"][sports_cat_key] == baseline["by_cohort_key"][sports_cat_key]
        entry = mixed["by_cohort_key"][sports_cat_key]
        assert entry["pub_n"] == 1000
        assert entry["buckets"][5]["n"] == 1000
        assert entry["buckets"][5]["winners"] == 500
        assert entry["buckets"][5]["winners"] / entry["buckets"][5]["n"] == 0.5
        assert (("provenance", "futures"), ("source", "betting")) not in mixed["by_cohort_key"]
        assert (("provenance", "futures"), ("source", "espn")) not in mixed["by_cohort_key"]


def cs_source_without_comments() -> str:
    import inspect

    return "\n".join(
        ln
        for ln in inspect.getsource(cs).splitlines()
        if not ln.lstrip().startswith("#")
    )
