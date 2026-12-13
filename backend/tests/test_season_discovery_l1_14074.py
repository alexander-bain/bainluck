"""Guard tests for #14074: bounded per-client L1 shield in season_market_discovery."""

from __future__ import annotations

from app.utils import season_market_discovery as smd
from tests.test_season_market_discovery_lat_p144 import _Boom, _FakeRedis


def test_l1_absorbs_redis_eviction_and_expires_at_exact_ttl(monkeypatch):
    smd._reset_l1_for_tests()
    now = [1_000.0]
    monkeypatch.setattr(smd.time, "monotonic", lambda: now[0])

    rc = _FakeRedis()
    assert smd.write("basketball_wncaab", True, [11, 12], rc=rc) is True
    assert smd.write("boxing_boxing", False, [], rc=rc) is True

    # Simulate Redis LRU eviction right after write: L1 still serves within TTL.
    rc.store.clear()
    assert smd.read("basketball_wncaab", True, rc=rc) == [11, 12]
    assert smd.read("boxing_boxing", False, rc=rc) == []

    # Returned list must be a defensive copy so caller mutation cannot corrupt L1.
    got = smd.read("basketball_wncaab", True, rc=rc)
    got.append(999)
    assert smd.read("basketball_wncaab", True, rc=rc) == [11, 12]

    # Empty discovery expires at TTL_EMPTY (60s), while populated lives to TTL_FOUND (300s).
    now[0] += smd.TTL_EMPTY + 1
    assert smd.read("boxing_boxing", False, rc=rc) is None
    assert smd.read("basketball_wncaab", True, rc=rc) == [11, 12]

    now[0] += smd.TTL_FOUND
    assert smd.read("basketball_wncaab", True, rc=rc) is None
    smd._reset_l1_for_tests()


def test_l1_isolates_distinct_clients_and_never_caches_on_failed_write():
    smd._reset_l1_for_tests()
    boom = _Boom()
    assert smd.write("basketball_nba", False, [1], rc=boom) is False
    assert smd.read("basketball_nba", False, rc=boom) is None

    rc_a = _FakeRedis()
    rc_b = _FakeRedis()
    smd.write("basketball_nba", False, [5, 6], rc=rc_a)
    assert smd.read("basketball_nba", False, rc=rc_b) is None
    smd._reset_l1_for_tests()


def test_l1_bounds_entries_at_l1_max_entries(monkeypatch):
    smd._reset_l1_for_tests()
    rc = _FakeRedis()
    for i in range(smd.L1_MAX_ENTRIES + 10):
        smd.write(f"sport_{i}", False, [i], rc=rc)
    rc.store.clear()
    assert smd.read("sport_0", False, rc=rc) is None
    assert smd.read(f"sport_{smd.L1_MAX_ENTRIES + 9}", False, rc=rc) == [smd.L1_MAX_ENTRIES + 9]
    smd._reset_l1_for_tests()
