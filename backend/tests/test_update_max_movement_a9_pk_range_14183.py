"""#14183 — `update_max_movement` phase A9 sweeps contiguous primary-key ranges."""

from __future__ import annotations

import inspect

import app.tasks as tasks_mod


def test_unbank_id_range_handles_empty_and_invalid_bounds():
    assert tasks_mod._unbank_id_range(None, None, 0, 24) is None
    assert tasks_mod._unbank_id_range(None, 100, 0, 24) is None
    assert tasks_mod._unbank_id_range(1, None, 0, 24) is None
    assert tasks_mod._unbank_id_range(20, 10, 0, 24) is None
    assert tasks_mod._unbank_id_range(1, 100, 0, 0) is None
    assert tasks_mod._unbank_id_range(1, 100, 0, -2) is None


def test_unbank_id_range_partitions_dense_and_sparse_ranges_without_gaps():
    assert tasks_mod._unbank_id_range(5, 25, 0, 1) == (5, 25)

    for min_id, max_id, slices in (
        (1, 14, 4),
        (1, 24, 24),
        (100, 102, 24),
        (1, 74_000_000, 24),
    ):
        ranges = [
            tasks_mod._unbank_id_range(min_id, max_id, s, slices)
            for s in range(slices)
        ]
        non_empty = [r for r in ranges if r is not None]
        assert non_empty[0][0] == min_id
        assert non_empty[-1][1] == max_id
        for left, right in zip(non_empty, non_empty[1:]):
            assert left[1] + 1 == right[0], (left, right)


def test_unbank_slice_cycles_all_24_slices():
    assert tasks_mod.MOVEMENT_UNBANK_SLICES == 24
    seen = [tasks_mod._unbank_slice(i * 600) for i in range(24)]
    assert seen == list(range(24))
    assert tasks_mod._unbank_slice(24 * 600) == 0


def test_a9_sql_uses_pk_range_predicates_and_preserves_datagolf_exclusion():
    src = inspect.getsource(tasks_mod.update_max_movement)
    assert "fm_cand.id >= :unbank_lo" in src
    assert "fm_cand.id <= :unbank_hi" in src
    assert "fm_cand.id % :unbank_slices" not in src
    assert "AND fm_cand.source IS DISTINCT FROM 'datagolf'" in src
