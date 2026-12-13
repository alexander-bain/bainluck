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


def test_l1_read_tolerates_key_removed_between_get_and_move_to_end(monkeypatch):
    from collections import OrderedDict
    import concurrent.futures

    smd._reset_l1_for_tests()
    monkeypatch.setattr(smd.time, "monotonic", lambda: 1_000.0)
    rc = _FakeRedis()
    key = smd.cache_key("hockey_nhl", False)

    class _DroppingOrderedDict(OrderedDict):
        def get(self, k, default=None):
            val = super().get(k, default)
            if k == key and k in self:
                super().pop(k, None)
            return val

    bucket = _DroppingOrderedDict({key: (1_300.0, [42, 43])})
    with smd._L1_LOCK:
        smd._L1_BY_CLIENT[rc] = bucket

    # Even if the key vanishes between `get` and `move_to_end`, `read()` must not raise KeyError.
    assert smd._l1_read(rc, key) == [42, 43]
    smd._reset_l1_for_tests()

    # Concurrent multi-threaded read/write calls under _L1_LOCK never raise.
    assert smd.write("basketball_nba", False, [1, 2, 3], rc=rc) is True

    def _worker(idx: int) -> list[int] | None:
        if idx % 3 == 0:
            smd.write("basketball_nba", False, [1, 2, 3], rc=rc)
        return smd.read("basketball_nba", False, rc=rc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_worker, range(48)))
    assert all(r == [1, 2, 3] for r in results)
    smd._reset_l1_for_tests()


def test_l1_read_seed_honors_redis_remaining_pttl(monkeypatch):
    smd._reset_l1_for_tests()
    now = [2_000.0]
    monkeypatch.setattr(smd.time, "monotonic", lambda: now[0])

    class _FakeRedisWithPttl(_FakeRedis):
        def __init__(self, pttl_ms: int):
            super().__init__()
            self._pttl_ms = pttl_ms

        def pttl(self, _key: str) -> int:
            return self._pttl_ms

    rc = _FakeRedisWithPttl(5_000)  # 5 seconds left on Redis key
    key = smd.cache_key("soccer_epl", True)
    rc.store[key] = "[7, 8]"

    assert smd.read("soccer_epl", True, rc=rc) == [7, 8]
    rc.store.clear()

    # Still warm at +4s, expired at +6s (never extended to 120s).
    now[0] += 4.0
    assert smd.read("soccer_epl", True, rc=rc) == [7, 8]
    now[0] += 2.0
    assert smd.read("soccer_epl", True, rc=rc) is None
    smd._reset_l1_for_tests()
