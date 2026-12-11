"""Shared test fixtures for the Bain Luck backend test suite."""

import asyncio
import datetime as dt
import gc
import json
import os
import sys
from pathlib import Path
from typing import NamedTuple, Optional

import pytest

from datetime import datetime, timezone, timedelta

from app.utils.pulse import PulseDataPoint


def pytest_collection_finish(session):
    # #11681: keep the import-time heap out of every later full collection. On hosted CI a
    # gen2 pass over it paused ~150 ms, inside 150 ms authority windows. Collection stays on.
    gc.freeze()
    session.stash[_FILE_ASYNC_STATE] = _file_async_state()


_RETRIED_NODEIDS: set[str] = set()


def rerun_annotation(report) -> str | None:
    """Decide 55-A: the GitHub annotation for a test the shared tail re-ran once.

    `pytest-rerunfailures` (installed only in CI's shared-tail group) reports a
    failed first attempt with outcome "rerun". A pass on the retry would
    otherwise read as a clean green, so each retry becomes a ::warning:: on the
    run's summary page: the flake stays visible, and a second failure still fails.
    """
    if getattr(report, "outcome", None) != "rerun":
        return None
    return f"::warning title=Retried once (55-A)::{report.nodeid} failed and was re-run once"


def record_retry_outcome(
    report,
    pending: set[str] | None = None,
    retries_file: str | None = None,
) -> bool:
    """Record a 55-A retry to ``FLAKY_RETRIES_FILE`` ONLY if the retry passes.

    #12252: writing on initial ``outcome == 'rerun'`` logged tests that failed
    twice in a broken/cancelled job as "passed on its 55-A retry". Instead we
    mark ``nodeid`` pending on ``rerun``, clear and ignore it if the retry fails,
    and append it to ``retries_file`` only when the subsequent ``call`` passes.
    """
    tracked = _RETRIED_NODEIDS if pending is None else pending
    outcome = getattr(report, "outcome", None)
    nodeid = getattr(report, "nodeid", None)
    if not nodeid:
        return False
    if outcome == "rerun":
        tracked.add(nodeid)
        return False
    if nodeid not in tracked:
        return False
    when = getattr(report, "when", None)
    if when == "call" and outcome == "passed":
        tracked.discard(nodeid)
        target = os.environ.get("FLAKY_RETRIES_FILE") if retries_file is None else retries_file
        if target:
            with open(target, "a") as fh:
                fh.write(nodeid + "\n")
        return True
    if outcome == "failed":
        tracked.discard(nodeid)
    return False


def pytest_runtest_logreport(report):
    line = rerun_annotation(report)
    if line:
        print("\n" + line, flush=True)
    record_retry_outcome(report)


TIMING_QUARANTINE_FILE = Path(__file__).resolve().parent / "timing_quarantine.json"
MAX_TIMING_QUARANTINE_DAYS = 7


def _parse_iso_date(value: object) -> Optional[dt.date]:
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        return None


def timing_quarantined_tests(
    path: Optional[Path] = None, today: Optional[dt.date] = None
) -> frozenset[str]:
    """Ruling 241: A — timing tests moved off blocking shards by a tests-only PR
    (``backend/tests/timing_quarantine.json``) with an issue and at most 7 days
    to repair or delete. Expired or malformed entries are ignored so every test
    returns to blocking once its window ends."""
    target = TIMING_QUARANTINE_FILE if path is None else path
    if not target.exists():
        return frozenset()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return frozenset()
    if not isinstance(raw, list):
        return frozenset()
    ref_day = dt.date.today() if today is None else today
    active: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        nodeid = entry.get("nodeid")
        issue = entry.get("issue")
        added = _parse_iso_date(entry.get("added"))
        expires = _parse_iso_date(entry.get("expires"))
        reason = entry.get("reason")
        if (
            not isinstance(nodeid, str)
            or "::" not in nodeid
            or not isinstance(issue, int)
            or isinstance(issue, bool)
            or issue <= 0
            or added is None
            or expires is None
            or not isinstance(reason, str)
            or not reason.strip()
        ):
            continue
        span = (expires - added).days
        if 0 <= span <= MAX_TIMING_QUARANTINE_DAYS and ref_day <= expires:
            active.add(nodeid)
    return frozenset(active)


def quarantined_tests() -> frozenset[str]:
    """#12252 item 2 + ruling 241: A: test ids with an open `Flaky: <id>` issue
    (handed in by CI's change-scope as JSON) plus active entries in
    `backend/tests/timing_quarantine.json`. Anything unreadable is an empty set
    — the safe side, where every test still blocks."""
    env_ids: set[str] = set()
    try:
        ids = json.loads(os.environ.get("CI_QUARANTINE") or "[]")
        if isinstance(ids, list):
            env_ids = {i for i in ids if isinstance(i, str)}
    except ValueError:
        env_ids = set()
    return frozenset(env_ids) | timing_quarantined_tests()


_QUARANTINED = quarantined_tests()


def quarantine_forgives(report, quarantined=None, mode=None) -> bool:
    """A quarantined test's failure does not fail a REQUIRED job: it is reported as a pass
    with a warning, so the job's own `N passed` count checks still hold. Only the call and
    teardown phases — a setup error still fails (forgiving it would run the test body
    without its fixtures). The `flaky-canary` job sets CI_QUARANTINE_MODE=canary and sees
    every real outcome."""
    quarantined = _QUARANTINED if quarantined is None else quarantined
    mode = os.environ.get("CI_QUARANTINE_MODE") if mode is None else mode
    return (
        mode != "canary"
        and report.failed
        and report.when in ("call", "teardown")
        and report.nodeid in quarantined
    )


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if quarantine_forgives(report) and not item.stash.get(_FILE_ASYNC_LEAK, False):
        print(
            f"\n::warning title=Quarantined flaky test (#12252)::{report.nodeid} failed in "
            f"{report.when}; not blocking while its 'Flaky:' issue is open — flaky-canary reports it",
            flush=True,
        )
        report.outcome = "passed"
        report.longrepr = None


@pytest.fixture
def offline_redis_no_retry_sleep(monkeypatch):
    """Skip Redis jitter only in explicitly opted-in offline route contracts.

    These tests exercise response contracts with a mocked database and absent
    Redis, not retry timing. Keep real attempts, callbacks and exceptions. This
    also removes an async scheduling yield, so cancellation, concurrency,
    deadline, retry/jitter and real-Redis tests must not request this fixture.
    Function-scoped monkeypatch restores the production method after each test.
    """
    from redis.backoff import EqualJitterBackoff

    monkeypatch.setattr(EqualJitterBackoff, "compute", lambda self, failures: 0.0)


# ---------------------------------------------------------------------------
# #4090 — no test file can leak `app.utils.rate_limit`'s module globals
# ---------------------------------------------------------------------------
#: The module-level names in ``app.utils.rate_limit`` that an ASSIGNMENT can
#: move, and that restoring by assignment therefore actually restores. Anything
#: whose import-time value is a scalar, a tuple or ``None`` qualifies; a module,
#: a function, a class, a ``typing`` alias and the module logger do not, and
#: neither would a mutable container (which a test would mutate IN PLACE, where
#: rebinding the name cures nothing). ``test_no_test_file_can_leak_the_rate_limit
#: _globals_4090.py`` pins the excluded set so a new global of that shape has to
#: be a decision rather than a silent gap.
_RATE_LIMIT_RESTORABLE_TYPES = (str, int, float, bool, tuple, type(None))


def _rate_limit_module_state() -> dict:
    """Snapshot every restorable module global in ``app.utils.rate_limit``."""
    import app.utils.rate_limit as _rl

    return {
        name: value
        for name, value in vars(_rl).items()
        if not name.startswith("__")
        and isinstance(value, _RATE_LIMIT_RESTORABLE_TYPES)
    }


#: Captured at CONFTEST IMPORT time, which is before collection imports a single
#: test module — so no test file's module-level statement can be inside it. This
#: is the distinction that made the 2026-09-08/09 reds so expensive: both
#: per-file restores capture at FIXTURE SETUP instead, which faithfully restores
#: a PREVIOUS file's pollution and then lets the file's own import-anchored guard
#: fire and accuse itself. A snapshot has to be older than every test to be a
#: pristine one.
_RATE_LIMIT_PRISTINE = _rate_limit_module_state()


def _restore_rate_limit_module_state() -> None:
    """Put every snapshotted global back to the value the module defined it with.

    A plain function rather than fixture-body-only code so the guard file can
    execute the real restore instead of a copy of it.
    """
    import app.utils.rate_limit as _rl

    for name, value in _RATE_LIMIT_PRISTINE.items():
        setattr(_rl, name, value)


@pytest.fixture(autouse=True)
def _reset_rate_limit_module_state():
    """Give every test the rate limiter as the module defined it (#4090).

    ``app/utils/rate_limit.py`` keeps its whole configuration in module globals
    — the four ceiling strings, their four integer twins, the fixed-window
    parameters, the memoised parsed-limit singletons, the shared limiter, the
    trusted-IP cache and the async-redis latch. All of it is process-global and
    none of it was reset between tests, so a file that lowered a ceiling to make
    a limit reachable in five requests handed that ceiling to every test that ran
    after it IN THE SAME WORKER.

    That is not hypothetical and it is not one file's mistake. It reddened CI
    three times on 2026-09-08 (#4053, #4065, #4090) and each red named a file the
    diff never touched, because ``scripts/ci_shard.py`` packs shards LPT-greedy
    over the collected files: ADDING ANY TEST FILE ANYWHERE re-partitions every
    shard and puts a new stranger downstream of the leak. The last one skipped a
    production deploy.

    Two leaks are still live on master as this lands, which is why the cure
    belongs here rather than in one more per-file fixture:

    * ``tests/test_rate_limit.py`` leaves ``_async_rl_unavailable`` **True**
      (measured: ``False`` at import, ``True`` after the file). That latch is
      a ONE-WAY DOOR — ``_get_async_rl_redis`` returns ``None`` forever once it
      is set — so every later test in the worker silently exercises the memory
      fallback instead of the async-redis path it means to be testing, and
      nothing about the failure would say so.
    * the same file assigns ``_RL_CHECK_TIMEOUT`` directly and its own fixture
      never restores it; it currently lands back on the default only because the
      last test that touches it happens to choose ``0.6``.

    Restoring ``_rate_limiter`` to ``None`` also drops the shared in-memory
    budget, so the 60/minute anonymous ceiling can no longer be spent
    cumulatively by earlier files — the mechanism #4090 was originally filed on.

    Ordering composes with the two per-file fixtures rather than fighting them:
    a conftest autouse fixture is set up BEFORE a module's own, so
    ``test_rate_limit.py`` and ``test_rate_limit_trusted_ip_d70.py`` now capture
    a pristine module, lower what they need, and restore it twice.
    """
    _restore_rate_limit_module_state()
    yield
    _restore_rate_limit_module_state()


@pytest.fixture(autouse=True)
def _llm_budget_ledger_in_memory():
    """#11042 slice 3: every LLM call books against a budget ledger before it is
    sent. Production's ledger is Redis, which a unit test does not have — and a
    refused booking falls the call back exactly like a provider outage, so a
    mocked-client test would silently test its fallback. Each test gets a fresh
    in-process ledger instead; nothing carries spend from one test to the next."""
    from app.services import llm_request as _llm_request

    _llm_request.set_ledger(_llm_request.MemoryBudgetLedger())
    yield
    _llm_request.set_ledger(None)


@pytest.fixture(autouse=True)
def _verified_title_cache_off_unless_a_test_sets_it(monkeypatch):
    """#12335 step 2: the verified-title verdict cache is OFF in tests unless a
    test turns it on — rigs reuse market ids with different boards, and a verdict
    kept from one test would be served to the next."""
    monkeypatch.setenv("VERIFIED_TITLE_CACHE_SECONDS", "0")


@pytest.fixture(autouse=True)
def _no_background_verified_title_crosses_tests():
    """#12335 step 4: a Search composition left running in the background is
    single-flight per market id, so one test's task (a 30 s fake, say) would be
    joined by the next test asking for the same id. Each test starts empty."""
    import sys

    def _drop():
        events = sys.modules.get("app.routes.events")
        held = getattr(events, "_VERIFIED_TITLE_BACKGROUND", None)
        if not held:
            return
        for task in list(held.values()):
            try:
                task.cancel()
            except RuntimeError:  # its loop is already closed
                pass
        held.clear()

    _drop()
    yield
    _drop()


@pytest.fixture(autouse=True)
def _prematch_reading_cache_process_tier_only(monkeypatch):
    """#10090: the pre-match reading cache's Redis tier is OFF in tests unless a
    test installs a fake client and turns it on — a developer's local Redis
    would otherwise carry one test's held rows into the next."""
    monkeypatch.setenv("PREMATCH_READING_CACHE_SHARED", "0")


@pytest.fixture(autouse=True)
def _pregame_projection_cache_process_tier_only(monkeypatch):
    """#11931: the settled pregame projection cache's Redis tier is OFF in tests
    unless a test installs a fake client and turns it on."""
    monkeypatch.setenv("PREGAME_PROJECTION_CACHE_SHARED_ENABLED", "0")


@pytest.fixture(autouse=True)
def _feed_fingerprint_redis_lkg_off_unless_a_test_sets_it(monkeypatch):
    """#13350: Redis LKG fallback for Discover fingerprints is OFF in tests
    unless a test installs a fake Redis client and enables it."""
    monkeypatch.setenv("FEED_FINGERPRINT_REDIS_LKG_ENABLED", "0")


@pytest.fixture(autouse=True)
def _golf_tournament_cache_redis_and_warm_off_unless_set(monkeypatch):
    """#13436: isolate golf tournament Redis cache and background warming in tests."""
    monkeypatch.setenv("GOLF_TOURNAMENT_CACHE_REDIS_ENABLED", "0")
    monkeypatch.setenv("GOLF_TOURNAMENT_CACHE_WARM_ENABLED", "0")


@pytest.fixture(autouse=True)
def _sentinel_red_comment_cadence_off_unless_a_test_sets_it(monkeypatch):
    """#12276: the sentinel rail's "Still RED" cadence keeps its last comment in
    Redis. Off in tests unless a test turns it on with a fake client — a
    developer's local Redis would otherwise carry one test's comment into the
    next, and the rail's older tests expect every RED run to comment."""
    monkeypatch.setenv("SENTINEL_RED_COMMENT_CADENCE", "off")


@pytest.fixture(autouse=True)
def _pm_open_scope_all_unless_a_test_sets_it(monkeypatch):
    """#10090 settings freeze: production's open-arm scope is ``slate``
    (docs/live-settings.md). The ~30 consumer rigs predate it and fake none of
    the slate's reader-presence reads, so under it a rig's consumer never
    finishes. They test pricing, not scope: they get ``all``. The slate path's
    own tests (`test_pm_open_scope_*`) set the variable, and a test that
    deletes it reads the code default, ``slate``."""
    monkeypatch.setenv("POLYMARKET_WS_OPEN_SCOPE", "all")


@pytest.fixture(autouse=True)
def _thaw_gc_freeze(monkeypatch):
    """#10090: a real Polymarket consumer run freezes the process's heap at its
    catalog installs (`app/utils/ws_gc.py`), after one full collection on the
    event loop. In a test worker that heap is every earlier test's too: on a CI
    runner the collection blocked the loop long enough that q491's flush never
    got its turn (reproduced by a 2 s refreeze: the same 4 tests fail). So the
    freeze is OFF in tests unless a test turns it on (`delenv`), and each test
    starts and ends with nothing frozen."""
    import gc

    monkeypatch.setenv("PM_WS_GC_FREEZE", "0")
    # Same reason: a venue child's young-generation threshold (run_kalshi_ws)
    # stays the interpreter's in tests unless a test turns it on.
    monkeypatch.setenv("WS_GC_GEN0", "0")
    gc.unfreeze()
    yield
    gc.unfreeze()


@pytest.fixture(autouse=True)
def _reset_live_blend_pending_handoff():
    """#9462 review: a WS consumer run leaves its owed blend stamps for the next
    run of its source in a process-global hand-off. In a suite the "next run"
    is the next test's consumer, which would adopt events it never seeded."""
    retained = _reset_loaded_live_blend_handoff()
    yield
    _reset_loaded_live_blend_handoff(retained)


def _loaded_cache_modules(name, retained=()):
    """Retain all live identities without importing application packages.

    A cached parent attribute can differ from sys.modules during test patching.
    Keep both, plus setup identities which the test might evict before teardown.
    Reading the package dictionary avoids dynamic __getattr__ execution.
    """
    parent, _, leaf = name.rpartition(".")
    package = sys.modules.get(parent)
    candidates = (
        *retained,
        sys.modules.get(name),
        vars(package).get(leaf) if package is not None else None,
    )
    modules = []
    for module in candidates:
        if module is not None and all(module is not old for old in modules):
            modules.append(module)
    return tuple(modules)


class _FileAsyncState(NamedTuple):
    loop: asyncio.AbstractEventLoop | None
    engines: dict[str, object]
    factory_cache: tuple[object, int, int] | None


_FILE_ASYNC_STATE = pytest.StashKey[_FileAsyncState]()
_FILE_ASYNC_LEAK = pytest.StashKey[bool]()


def _file_async_state() -> _FileAsyncState:
    # get_event_loop() can create a loop on Python 3.11/3.12. Inspect the
    # installed policy's thread-local slot so the check never supplies a loop.
    policy = asyncio.get_event_loop_policy()
    loop = getattr(getattr(policy, "_local", None), "_loop", None)
    if loop is not None and loop.is_closed():
        loop = None

    # Do not import the Celery task package in a worker that has not used it.
    engine_type = getattr(sys.modules.get("sqlalchemy.ext.asyncio"), "AsyncEngine", ())
    task_base = sys.modules.get("app.tasks.base")
    bindings = vars(task_base) if task_base is not None else {}
    engines = {
        name: value for name, value in bindings.items() if isinstance(value, engine_type)
    }
    factory = bindings.get("_get_task_engine")
    cache_info = getattr(factory, "cache_info", None)
    factory_cache = None
    if callable(cache_info):
        info = cache_info()
        if type(info.currsize) is int and info.currsize:
            factory_cache = (factory, info.currsize, info.misses)
    return _FileAsyncState(loop, engines, factory_cache)


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_teardown(item: pytest.Item, nextitem: pytest.Item | None):
    # Inspect after pytest and pytest-asyncio have unwound the file's fixtures.
    outcome = yield
    if nextitem is not None and nextitem.path == item.path:
        return

    previous = item.session.stash[_FILE_ASYNC_STATE]
    current = _file_async_state()
    item.session.stash[_FILE_ASYNC_STATE] = current
    # Compare identities at adjacent file boundaries. A leftover from one file
    # should never be reported again for an unrelated file that inherited it.
    leaked = []
    if current.loop is not None and current.loop is not previous.loop:
        leaked.append("an installed event loop still open")
    for name, engine in current.engines.items():
        if engine is not previous.engines.get(name):
            leaked.append(f"app.tasks.base.{name} still holds a task engine")
    if (
        current.factory_cache is not None
        and current.factory_cache != previous.factory_cache
    ):
        leaked.append("app.tasks.base._get_task_engine still has cached engines")
    if leaked:
        message = f"Shared async state leaked by {item.path.name}: " + "; ".join(leaked)
        item.stash[_FILE_ASYNC_LEAK] = True
        if outcome.excinfo is not None:
            outcome.excinfo[1].add_note(message)
        else:
            outcome.force_exception(pytest.fail.Exception(message, pytrace=False))


def _reset_loaded_live_blend_handoff(retained=()):
    modules = _loaded_cache_modules("app.tasks.live_blend_refresh", retained)
    for module in modules:
        module._pending_handoff.clear()
    return modules


def _reset_loaded_request_caches(retained=None):
    retained = retained or {}
    resets = (
        (
            "app.utils.request_cache",
            (
                "_reset_last_good_for_tests",
                "_reset_inflight_for_tests",
                "_reset_shared_client_for_tests",
            ),
        ),
        ("app.utils.candidate_base", ("_reset_l0_for_tests",)),
        ("app.utils.feed_collections", ("_reset_fingerprint_cache_for_tests",)),
        ("app.utils.theme_collection_ref", ("_reset_published_cache_for_tests",)),
        ("app.utils.principal_independent_cache", ("clear_shared_builds",)),
        ("app.utils.event_history_cache", ("_reset_for_tests",)),
        ("app.utils.futures_page_cache", ("_reset_for_tests",)),
        ("app.utils.golf_tournament_cache", ("_reset_for_tests",)),
        ("app.utils.roundup_containers", ("_reset_roundup_swr_state_for_tests",)),
        ("app.utils.prematch_reading", ("_reset_prematch_cache_for_tests",)),
        ("app.utils.pregame_projection", ("clear_pregame_projection_cache",)),
        ("app.routes.calibration", ()),
    )
    found = {}
    for name, methods in resets:
        found[name] = _loaded_cache_modules(name, retained.get(name, ()))
        for module in found[name]:
            for method in methods:
                getattr(module, method)()
            if name == "app.routes.calibration":
                module._staged_cache["data"] = None
                module._staged_cache["timestamp"] = 0.0
    return found


@pytest.fixture(autouse=True)
def _reset_request_cache_state():
    """Isolate the process-local request-cache primitives (Queue 271).

    ``app.utils.request_cache`` keeps a process-global last-good store + in-flight
    singleflight registry. Without a reset they leak across tests (e.g. one
    calibration/feed test's last-good bleeding into the next). Cheap and safe.

    Also resets the Discover candidate-ID base process cache (Queue 285): the feed
    publishes a candidate base from the request path on a cold build, which stores
    it in ``candidate_base._l0``. Without a reset, one seeded feed test's base
    (its market IDs) would be served to the next test's differently-seeded DB.

    CAL-P076 adds ``calibration._staged_cache`` (#2007), which is the same class
    of hazard one file over: it is a process-global memo of the staged bank's
    as-of, it decides whether ``/api/calibration`` may say ``fresh``, and its TTL
    outlives a test. Leaked, one test's healthy bank makes the next test's frozen
    one invisible — and that direction is the reassuring one.

    LAT-P174 adds ``principal_independent_cache``'s process-local store, for the
    same reason as the candidate base one paragraph up and now with teeth: since
    the hydrated candidate ROWS are shared there, and its key is a digest of the
    candidate ID set, two tests that seed markets with the same IDs and different
    CONTENT are one cache entry. ``test_feed_fused_broaden_pass.py`` reuses IDs
    1-6 across tests with different ``updated_at`` and went red on exactly that.
    In production the TTL bounds this (the IDs really do identify the rows, and
    60s is tighter than the response cache above it); in a test suite nothing
    bounds it, because nothing takes 60 seconds.
    """
    retained = _reset_loaded_request_caches()
    yield
    _reset_loaded_request_caches(retained)


@pytest.fixture(autouse=True)
def _restore_roundup_producers_registry():
    """Restore ``app.utils.roundup_containers.ROUNDUP_PRODUCERS`` after every test.

    ``ensure_optional_roundup_candidates()`` registers flag-gated
    ``machinery-*`` producers into the process-global ``ROUNDUP_PRODUCERS``
    dict whenever ``CONTAINER_MACHINERY_SLICE1_ENABLED`` is enabled. Leaving
    them behind poisons later tests in the same CI shard (e.g.
    ``test_turn_on_packet_13_candidates_12288.py`` on master run 46293431430).
    Uses ``_loaded_cache_modules`` so this fixture never eagerly imports
    ``app.utils.roundup_containers`` when a worker has not loaded it.
    """
    snapshots = [
        (mod, mod.ROUNDUP_PRODUCERS, dict(mod.ROUNDUP_PRODUCERS))
        for mod in _loaded_cache_modules("app.utils.roundup_containers")
        if isinstance(getattr(mod, "ROUNDUP_PRODUCERS", None), dict)
    ]
    yield
    for mod, orig_dict, orig_items in snapshots:
        if getattr(mod, "ROUNDUP_PRODUCERS", None) is not orig_dict:
            mod.ROUNDUP_PRODUCERS = orig_dict
        if orig_dict != orig_items:
            orig_dict.clear()
            orig_dict.update(orig_items)


@pytest.fixture
def opening_seating_off(monkeypatch):
    """#5105: the served Discover opening-seating switch OFF for one legacy test.

    ``routes/feed.py::_DISCOVER_OPENING_SEATING_SERVED`` is ``True`` on the
    enabled candidate. A seated request deliberately admits no per-offset tier
    (fresh, stale, last-good, the LAT-P089 shared page), keys its cache under the
    seated shape and abandons display capture. Tests of those legacy tiers state
    the OFF value they test, so the rollback path stays covered on every branch;
    the seated contract is pinned in ``test_route_feed_opening_seating_5105.py``
    and the ``*_seated_*`` controls beside each legacy test.
    """
    from app.routes import feed as _feed

    monkeypatch.setattr(_feed, "_DISCOVER_OPENING_SEATING_SERVED", False)


@pytest.fixture
def opening_seating_on(monkeypatch):
    """#5105: the served switch ON, stated rather than inherited from the
    branch default, so these controls keep testing the seated route after a
    rollback flips the constant."""
    from app.routes import feed as _feed

    monkeypatch.setattr(_feed, "_DISCOVER_OPENING_SEATING_SERVED", True)


@pytest.fixture
def healthy_staged_bank():
    """#2007 / CAL-P076 — declare that the staged futures bank is fine.

    ``/api/calibration`` may not answer ``fresh`` unless the payload discloses
    when its futures bank was last staged and how far the roster has drifted
    under it (ruling (b): *"'fresh' may not render while drift is undisclosed"*).
    A route test that mocks the database with one row therefore gets an
    UNMEASURED disclosure and a ``stale`` answer — correct behaviour, and nothing
    to do with what most of those tests are about.

    So a test asserting ``fresh`` for some other reason declares this. It seeds
    the memo rather than the rows, deliberately: the read is exercised by
    ``test_calibration_staged_disclosure_p076.py`` and re-mocking it in every
    sibling suite would spread the disclosure's shape across files that do not
    care about it.
    """
    import time as _time

    from app.routes import calibration as _cal

    _cal._staged_cache["data"] = {
        "measured": True,
        "staged_at": datetime.now(timezone.utc).isoformat(),
        "staged_age_s": 120,
        "units_banked": 128,
        "units_this_beat": 9,
        "units_drifted": 0,
        "units_drift_checkable": 128,
        "units_drift_unknown": 0,
        "units_drifted_as_of": datetime.now(timezone.utc).isoformat(),
        "bank_advanced_this_beat": True,
        "frozen_over_drift": False,
    }
    _cal._staged_cache["timestamp"] = _time.time()
    yield
    _cal._staged_cache["data"] = None
    _cal._staged_cache["timestamp"] = 0.0


@pytest.fixture
def game_start():
    """A game start time for testing."""
    return datetime(2026, 2, 1, 19, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def current_time(game_start):
    """A current time 2 hours after game start."""
    return game_start + timedelta(hours=2)


@pytest.fixture
def make_snapshots(game_start):
    """Factory for creating PulseDataPoint lists.

    Usage:
        snapshots = make_snapshots([0.50, 0.55, 0.48, 0.52], interval_seconds=60)
    """
    def _make(probabilities, interval_seconds=60, bookmaker="consensus"):
        return [
            PulseDataPoint(
                captured_at=game_start + timedelta(seconds=i * interval_seconds),
                home_win_probability=p,
                bookmaker=bookmaker,
            )
            for i, p in enumerate(probabilities)
        ]
    return _make


@pytest.fixture
def make_multi_bookmaker_snapshots(game_start):
    """Factory for creating multi-bookmaker snapshots at same timestamps.

    Usage:
        snapshots = make_multi_bookmaker_snapshots([
            [0.50, 0.51, 0.49],  # 3 bookmakers at t=0
            [0.55, 0.56, 0.54],  # 3 bookmakers at t=60s
        ])
    """
    def _make(prob_groups, interval_seconds=60):
        bookmakers = ["fanduel", "draftkings", "betmgm", "caesars", "pointsbet"]
        snapshots = []
        for i, probs in enumerate(prob_groups):
            t = game_start + timedelta(seconds=i * interval_seconds)
            for j, p in enumerate(probs):
                snapshots.append(PulseDataPoint(
                    captured_at=t,
                    home_win_probability=p,
                    bookmaker=bookmakers[j % len(bookmakers)],
                ))
        return snapshots
    return _make


# ---------------------------------------------------------------------------
# Queue 330 — reading the unavailable answer at the boundary it is served on
# ---------------------------------------------------------------------------


def unavailable_body(result) -> dict:
    """Assert ``result`` is the typed 503 and return its SERIALIZED body.

    ``/api/calibration`` used to signal "nothing to serve" by raising
    ``HTTPException(detail={...})``, and the suite read ``exc.value.detail`` — a
    Python attribute on an exception object, one layer above anything a client
    can see. That boundary is why B1's audit of Queue 324 found a defect the
    branch's own 112 green tests could not: FastAPI nests ``detail`` on the wire,
    so ``availability`` sat at ``detail.availability`` on the refusal and at the
    top level on all four served answers, and no test that stops at the exception
    could observe the difference. A suite that only calls the code the way the
    code expects to be called cannot audit a wire contract.

    The route now composes the response, so the honest read is the JSON body it
    will actually put on the socket. This decodes exactly that.
    """
    from fastapi.responses import JSONResponse

    assert isinstance(result, JSONResponse), (
        f"expected the typed unavailable response, got {type(result).__name__}"
    )
    assert result.status_code == 503
    return json.loads(bytes(result.body))


@pytest.fixture(autouse=True)
def isolated_dnpl_process_registry():
    """Each test has its own worker state and asyncio-lock lifetime.

    DNPL stays enabled by default; reset only process-local observations and
    claims so a prior test's event loop cannot own the next test's lock.
    """
    from app.utils.blend_preview import reset_registry_for_tests
    reset_registry_for_tests()
    yield
    reset_registry_for_tests()


@pytest.fixture(autouse=True)
def _pm_cpu_sampler_off(monkeypatch):
    """#10090: the PM venue process starts a SIGPROF stack sampler
    (`app/utils/loop_cpu_sampler.py`). A test that runs the venue in-process
    would leave its handler installed in the worker for every later test, so
    it is OFF in tests; `test_loop_cpu_sampler_10090` turns it on per sampler."""
    monkeypatch.setenv("PM_CPU_SAMPLER", "0")
