"""#14515 Call 131: keep 2h Pass-2 empty-cache TTL while removing parallel Pass-2 chunking."""

from __future__ import annotations

from app.utils import feed_snapshot_fallback as fsf


def test_pass2_empty_cache_ttl_is_2h_and_strictly_within_recent_window():
    assert fsf.SNAPSHOT_FALLBACK_EMPTY_CACHE_TTL_SECONDS == 7200
    assert (
        fsf.SNAPSHOT_FALLBACK_EMPTY_CACHE_TTL_SECONDS
        < fsf.SNAPSHOT_FALLBACK_RECENT_WINDOW.total_seconds()
    )


def test_parallel_pass2_removed_per_call_131():
    assert not hasattr(fsf, "_fetch_pass2_parallel")
    assert not hasattr(fsf, "_open_pass2_extra_session")
    assert not hasattr(fsf, "_run_pass2_chunk")
    assert not hasattr(fsf, "SNAPSHOT_FALLBACK_PARALLEL_CHUNKS_ENV")
    assert not hasattr(fsf, "snapshot_fallback_parallel_chunks_enabled")
