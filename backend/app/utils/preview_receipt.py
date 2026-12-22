"""#10090 preview receipt — one log line per preview arm per UTC minute.

WHY. The ledger keeps counters (published, revoked, recomposed, superseded,
refusals by status) and the ALARM line names only the first refused event per
key per 10 s; nothing wrote the counters out and nothing timed how long a
committed price took to reach readers as a preview. Speed's 5-minute readout
needs both per minute in production, without a page capture.

WHAT ONE LINE SAYS (``PREVIEW_RECEIPT_FORMAT``):

* counts for the minute: ``published`` blends, ``revoked``, ``recomposed``,
  ``superseded``, ``withdrawn``, ``fenced``, ``authority_refused``,
  ``preview_errors`` (delta of ``publish_errors``), ``no_reading`` — deltas of
  the refresher's cumulative counters, read only when the minute closes;
* ``refused=`` the ledger's refusals by status, plus ``local_*`` drops the
  authority adapter made before any Redis call (``-`` when none);
* ``committed`` — committed input revisions handed to this arm (per event,
  the newest a flush carried); ``measured`` — those a published blend carried;
  ``coalesced`` — replaced by a newer revision of the same event before any
  blend published; ``unpreviewed`` — no blend carried them within
  ``PREVIEW_RECEIPT_AWAIT_S`` (the stamp may still have delivered them);
* recv→publish latency over ``measured``: p50/p90/p99/max in ms, nearest rank.
  ``latency_clock=mono``: the socket's receipt instant (``InputMark.recv_mono``)
  and the publish reply instant are the same process's monotonic clock;
* ``worst=`` up to three ``event:ms`` of the slowest;
* preview capacity passes by ``end`` (``capacity_error`` is ``end=error``).

THE SHIP'S SUBSETS (appended after ``capacity_end``; every field above keeps
its meaning so earlier lines stay comparable):

* ``observation_timeouts`` — observation-preview reads that ran past their
  budget (they preview only unchanged repeats); no longer in ``preview_errors``;
* ``read_required=`` the ``read_required`` refusals by ledger phase
  (``propose``, ``retire``, ``retire_idle``, ...; ``-`` when none);
* ``first`` / ``repeat`` — charged blends with no earlier published blend for
  the event this run, or carrying the same value as the last one: excluded
  from ``moved_*``, still in ``measured`` and the unprefixed percentiles;
* ``live_*`` — the charged blends whose frame said ``status=live``;
  ``moved_*`` — those whose blend value moved from the last published blend
  for that event; ``live_moved_*`` — both, the population a live-game reader
  waits on. Each: ``_measured`` and p50/p90/p99/max in ms; ``live_moved_worst``
  up to three ``event:ms``. Pre-game, suspended, first and repeat blends are
  counted above, never dropped;
* ``live_moved_late`` — live, moved blends whose charge was purged as older
  than ``PREVIEW_RECEIPT_AWAIT_S`` (also in ``unpreviewed``; never timed).
  Marks purged at the minute close had no blend and stay unclassified.
* ``error_at=`` — per-step breakdown of ``preview_errors`` (``admission``,
  ``capacity``, ``claim``, ``compose``, ``ledger_settle``, ``observation``,
  ``publish``, ``retire``, ``settle``; ``-`` when none), so a skipped
  provisional admission read can be told from a real failure at a glance.

ATTRIBUTION. A published blend for an event is charged to the newest committed
revision of that event not yet charged, at most once. A blend composed before
a newer revision was noted is charged to the newer one (understates). A
revision already older than ``PREVIEW_RECEIPT_AWAIT_S`` when a blend would
charge it is purged as ``unpreviewed`` instead, so no charge exceeds it. A
moved value is charged to the newest committed input of the event (any
outcome, repeats included). It understates when an earlier input moved the
value and a newer one replaced it before the blend published; it overstates
only when the move came from an input not yet noted (the other arm). So
``moved_*`` is neither bound on the reader's wait, and it does not identify
the input that moved the blend. A live, moved blend whose charge is purged
counts in ``live_moved_late`` (and ``unpreviewed``), so a wait pushed past
``PREVIEW_RECEIPT_AWAIT_S`` never reads as a lower ``live_moved_max``.
Counters read at the close are those up to the closing flush, at most one
flush past the boundary.

AT RECEIPT (#10090 `preview_at_receipt`). A blend composed from a price still
in the socket's memory publishes BEFORE that price's write commits, so no
committed revision is waiting to be charged when it goes out. The proposal
names its pending entry and the newest input it carries (`carried`); when that
blend publishes, it is remembered, and a committed revision that arrives later
and is no newer than the carried input is charged then, at the blend's own
publish instant, with the blend's own live/moved/first classification. The
stamp's later blend for that revision then finds nothing to charge. Every
field keeps its meaning: recv→publish of the first blend that carried it,
counted in the minute its revision is handed over committed.

VOLUME. One fixed-size line per arm per minute the refresher flushed in — a
ZERO line when nothing happened, so a missing line means nothing rolled it (no
flush), never "no previews". No per-event lists beyond ``worst``.

Pure bookkeeping: nothing awaited, no Redis or database call, every entry
point swallowed by its caller. It cannot change a frame, a send or its order.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from app.utils.heartbeat import ping_heartbeat_fail_async

logger = logging.getLogger(__name__)

PREVIEW_RECEIPT_WINDOW_S = 60.0
#: A committed revision no blend carried within this long is `unpreviewed`;
#: the preview's own uncommitted lifetime (`DEFAULT_MAX_UNCOMMITTED_S`).
PREVIEW_RECEIPT_AWAIT_S = 60.0
#: Latency samples kept per minute; past it only `max` and the count move.
PREVIEW_RECEIPT_MAX_SAMPLES = 8192
PREVIEW_RECEIPT_WORST = 3
#: Events whose last published blend value is remembered; past it the memory
#: restarts and the next blend of each event counts as ``first``.
PREVIEW_RECEIPT_MAX_EVENTS = 50_000
#: The cumulative counters a minute line reports as deltas, in line order.
PREVIEW_RECEIPT_COUNTS = (
    "published", "revoked", "ledger_recomposed", "ledger_superseded", "withdrawn",
    "fenced", "authority_refused", "publish_errors", "no_reading",
)
#: Expiring per-source minute receipt snapshot for out-of-band alerting (#14652 / Call 477).
PREVIEW_RECEIPT_REDIS_KEY_PREFIX = "bainluck:preview_receipt:"
PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX = "bainluck:preview_receipt_failure:"
PREVIEW_RECEIPT_REDIS_TTL_S = 300
PREVIEW_RECEIPT_FAILURE_REDIS_TTL_S = 1800
PREVIEW_RECEIPT_WRITE_TIMEOUT_S = 0.5
UNPERSISTED_FAILURE_HEARTBEAT_ENV_VAR = "HEARTBEAT_URL_DNPL_MONITOR_ERROR"
UNPERSISTED_FAILURE_ALERT_TIMEOUT_S = 0.4
_PREVIEW_RECEIPT_DYNO_RE = re.compile(r"^[a-z][a-z0-9-]{0,39}\.\d{1,8}$")


async def _notify_unpersisted_failure(
    env_var: str = UNPERSISTED_FAILURE_HEARTBEAT_ENV_VAR,
    *,
    timeout_s: float = UNPERSISTED_FAILURE_ALERT_TIMEOUT_S,
) -> bool:
    """Report an unpersisted shutdown failure to the fail-only error heartbeat."""
    try:
        return bool(await ping_heartbeat_fail_async(env_var, timeout_s=timeout_s))
    except Exception as exc:  # noqa: BLE001 — shutdown notification must never raise
        logger.warning(
            "preview_receipt unpersisted failure alert raised %s for %s",
            type(exc).__name__,
            env_var,
        )
        return False

# Atomic compare-and-update so a delayed writer returning after wait_for timeout
# can never overwrite a newer window or erase an equal-time failure. When KEYS[2]
# is provided, failing snapshots also ratchet a bounded per-source unseen-failure
# latch so a subsequent clean window or delayed poll can never erase the failure.
_PREVIEW_RECEIPT_ATOMIC_SET_LUA = """
local cur_raw = redis.call('GET', KEYS[1])
local fail_key = KEYS[2]
local payload = ARGV[1]
local ttl_s = tonumber(ARGV[2])
local new_end = tonumber(ARGV[3]) or 0
local new_emit = tonumber(ARGV[4]) or 0
local new_fail = tonumber(ARGV[5]) or 0
local new_partial = tonumber(ARGV[6]) or 0
local failure_id = ARGV[7] or ''
local fail_ttl_s = tonumber(ARGV[8]) or 1800

local function ratchet_failure()
  if not fail_key or fail_key == '' or new_fail ~= 1 then
    return
  end
  local f_ok, fdoc = pcall(cjson.decode, payload)
  if not f_ok or type(fdoc) ~= 'table' then
    return
  end
  if failure_id ~= '' then
    fdoc.failure_id = failure_id
  end
  local existing_f_raw = redis.call('GET', fail_key)
  if not existing_f_raw then
    redis.call('SET', fail_key, cjson.encode(fdoc), 'EX', fail_ttl_s)
    return
  end
  local ef_ok, ef = pcall(cjson.decode, existing_f_raw)
  if not ef_ok or type(ef) ~= 'table' then
    redis.call('SET', fail_key, cjson.encode(fdoc), 'EX', fail_ttl_s)
    return
  end
  local old_f_end = tonumber(ef.window_end_ms) or 0
  local old_f_emit = tonumber(ef.emitted_at_ms) or 0
  local function is_newer_or_eq(cand, cur)
    local ce = tonumber(cand.window_end_ms) or 0
    local cm = tonumber(cand.emitted_at_ms) or 0
    local oe = tonumber(cur.window_end_ms) or 0
    local om = tonumber(cur.emitted_at_ms) or 0
    return ce > oe or (ce == oe and cm >= om)
  end
  local function strip_later_warning(tbl)
    local out = {}
    for k, v in pairs(tbl) do
      if k ~= 'later_warning' then
        out[k] = v
      end
    end
    return out
  end
  local ef_pub = tonumber(ef.published)
  local ef_com = tonumber(ef.committed) or 0
  local ef_ref = tonumber(ef.authority_refused) or 0
  local ef_committed_only = (ef_pub == 0 and (ef_com > 0 or ef_ref > 0))
  local new_pub = tonumber(fdoc.published)
  local new_com = tonumber(fdoc.committed) or 0
  local new_ref = tonumber(fdoc.authority_refused) or 0
  local new_committed_only = (new_pub == 0 and (new_com > 0 or new_ref > 0))
  -- Never let a lesser warning (preview_errors / authority_refused while publishing)
  -- overwrite an unseen committed_only_fallback failure latch; instead preserve the
  -- newest warning in ef.later_warning so a failed clear cannot hide it.
  if ef_committed_only and not new_committed_only then
    local cand_lw = strip_later_warning(fdoc)
    if type(ef.later_warning) ~= 'table' or is_newer_or_eq(cand_lw, ef.later_warning) then
      ef.later_warning = cand_lw
      redis.call('SET', fail_key, cjson.encode(ef), 'EX', fail_ttl_s)
    end
    return
  end
  -- Symmetric priority: let a committed_only_fallback failure replace a lesser warning
  -- even when the committed_only snapshot is older (e.g. delayed write / shutdown timeout),
  -- preserving the newest warning in fdoc.later_warning.
  if new_committed_only and not ef_committed_only then
    local best_lw = strip_later_warning(ef)
    if type(ef.later_warning) == 'table' and is_newer_or_eq(ef.later_warning, best_lw) then
      best_lw = strip_later_warning(ef.later_warning)
    end
    fdoc.later_warning = best_lw
    redis.call('SET', fail_key, cjson.encode(fdoc), 'EX', fail_ttl_s)
    return
  end
  if new_end > old_f_end or (new_end == old_f_end and new_emit >= old_f_emit) then
    if ef_committed_only and type(ef.later_warning) == 'table' and is_newer_or_eq(ef.later_warning, fdoc) then
      fdoc.later_warning = strip_later_warning(ef.later_warning)
    end
    redis.call('SET', fail_key, cjson.encode(fdoc), 'EX', fail_ttl_s)
  end
end

ratchet_failure()

if not cur_raw then
  redis.call('SET', KEYS[1], payload, 'EX', ttl_s)
  return 1
end

local ok, cur = pcall(cjson.decode, cur_raw)
if not ok or type(cur) ~= 'table' then
  redis.call('SET', KEYS[1], payload, 'EX', ttl_s)
  return 1
end

local old_end = tonumber(cur.window_end_ms) or 0
local old_emit = tonumber(cur.emitted_at_ms) or 0
local old_err = tonumber(cur.preview_errors) or 0
local old_ref = tonumber(cur.authority_refused) or 0
local old_pub = tonumber(cur.published)
local old_com = tonumber(cur.committed) or 0
local old_committed_only = (old_pub == 0 and (old_com > 0 or old_ref > 0))
local old_fail = (old_err > 0 or old_ref > 0 or old_committed_only) and 1 or 0
local old_partial = (cur.partial == true) and 1 or 0

if new_end < old_end then
  if old_partial == 1 and old_fail == 0 and new_fail == 1 and (old_end - new_end) < 60000 then
    redis.call('SET', KEYS[1], payload, 'EX', ttl_s)
    return 1
  end
  return 0
end
if old_fail == 1 and new_fail == 0 and new_partial == 1 then
  return 0
end
if new_end == old_end then
  if old_fail == 1 and new_fail == 0 then
    return 0
  end
  if new_fail == old_fail and new_emit < old_emit then
    return 0
  end
end

redis.call('SET', KEYS[1], payload, 'EX', ttl_s)
return 1
"""


def _safe_dyno(value: Any) -> Optional[str]:
    if isinstance(value, str) and _PREVIEW_RECEIPT_DYNO_RE.fullmatch(value):
        return value
    return None


def _snapshot_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _is_committed_only_snapshot(snapshot: dict[str, Any]) -> bool:
    pub = _snapshot_int(snapshot.get("published"))
    com = _snapshot_int(snapshot.get("committed")) or 0
    ref = _snapshot_int(snapshot.get("authority_refused")) or 0
    return pub == 0 and (com > 0 or ref > 0)


def _snapshot_fail_flag(snapshot: dict[str, Any]) -> int:
    err = _snapshot_int(snapshot.get("preview_errors")) or 0
    ref = _snapshot_int(snapshot.get("authority_refused")) or 0
    return 1 if (err > 0 or ref > 0 or _is_committed_only_snapshot(snapshot)) else 0


def should_replace_preview_receipt(
    existing_raw: Any,
    candidate: dict[str, Any],
) -> bool:
    """Pure mirror of ``_PREVIEW_RECEIPT_ATOMIC_SET_LUA``."""
    if existing_raw is None:
        return True
    if isinstance(existing_raw, dict):
        cur = existing_raw
    elif isinstance(existing_raw, (str, bytes)):
        try:
            cur = json.loads(existing_raw)
        except (ValueError, TypeError):
            return True
    else:
        return True
    if not isinstance(cur, dict):
        return True

    new_end = int(candidate.get("window_end_ms") or 0)
    new_emit = int(candidate.get("emitted_at_ms") or 0)
    new_fail = _snapshot_fail_flag(candidate)
    new_partial = 1 if candidate.get("partial") is True else 0

    old_end = int(cur.get("window_end_ms") or 0)
    old_emit = int(cur.get("emitted_at_ms") or 0)
    old_fail = _snapshot_fail_flag(cur)
    old_partial = 1 if cur.get("partial") is True else 0

    if new_end < old_end:
        return (
            old_partial == 1
            and old_fail == 0
            and new_fail == 1
            and (old_end - new_end) < 60000
        )
    if old_fail == 1 and new_fail == 0 and new_partial == 1:
        return False
    if new_end == old_end:
        if old_fail == 1 and new_fail == 0:
            return False
        if new_fail == old_fail and new_emit < old_emit:
            return False
    return True


def should_replace_preview_receipt_failure(
    existing_raw: Any,
    candidate: dict[str, Any],
) -> bool:
    """Pure mirror of ``ratchet_failure()`` in ``_PREVIEW_RECEIPT_ATOMIC_SET_LUA``."""
    if _snapshot_fail_flag(candidate) != 1:
        return False
    if existing_raw is None:
        return True
    if isinstance(existing_raw, dict):
        cur = existing_raw
    elif isinstance(existing_raw, (str, bytes)):
        try:
            cur = json.loads(existing_raw)
        except (ValueError, TypeError):
            return True
    else:
        return True
    if not isinstance(cur, dict):
        return True

    if _is_committed_only_snapshot(cur) and not _is_committed_only_snapshot(candidate):
        return False
    if _is_committed_only_snapshot(candidate) and not _is_committed_only_snapshot(cur):
        return True

    new_end = int(candidate.get("window_end_ms") or 0)
    new_emit = int(candidate.get("emitted_at_ms") or 0)
    old_end = int(cur.get("window_end_ms") or 0)
    old_emit = int(cur.get("emitted_at_ms") or 0)
    return new_end > old_end or (new_end == old_end and new_emit >= old_emit)


def _is_newer_or_eq_snapshot(cand: dict[str, Any], other: dict[str, Any]) -> bool:
    ce = int(cand.get("window_end_ms") or 0)
    cm = int(cand.get("emitted_at_ms") or 0)
    oe = int(other.get("window_end_ms") or 0)
    om = int(other.get("emitted_at_ms") or 0)
    return ce > oe or (ce == oe and cm >= om)


def merge_preview_receipt_failure(
    existing_raw: Any,
    candidate: dict[str, Any],
) -> Optional[dict[str, Any]]:
    """Pure mirror of ``ratchet_failure()`` including ``later_warning`` preservation."""
    if _snapshot_fail_flag(candidate) != 1:
        return None
    fdoc = {k: v for k, v in candidate.items() if k != "later_warning"}
    if existing_raw is None:
        return fdoc
    if isinstance(existing_raw, dict):
        cur = existing_raw
    elif isinstance(existing_raw, (str, bytes)):
        try:
            cur = json.loads(existing_raw)
        except (ValueError, TypeError):
            return fdoc
    else:
        return fdoc
    if not isinstance(cur, dict):
        return fdoc

    def _is_newer_or_eq(cand: dict[str, Any], other: dict[str, Any]) -> bool:
        ce = int(cand.get("window_end_ms") or 0)
        cm = int(cand.get("emitted_at_ms") or 0)
        oe = int(other.get("window_end_ms") or 0)
        om = int(other.get("emitted_at_ms") or 0)
        return ce > oe or (ce == oe and cm >= om)

    def _strip_lw(doc: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in doc.items() if k != "later_warning"}

    ef_co = _is_committed_only_snapshot(cur)
    new_co = _is_committed_only_snapshot(fdoc)
    if ef_co and not new_co:
        updated = dict(cur)
        existing_lw = cur.get("later_warning")
        if not isinstance(existing_lw, dict) or _is_newer_or_eq(fdoc, existing_lw):
            updated["later_warning"] = fdoc
            return updated
        return None
    if new_co and not ef_co:
        best_lw = _strip_lw(cur)
        existing_lw = cur.get("later_warning")
        if isinstance(existing_lw, dict) and _is_newer_or_eq(existing_lw, best_lw):
            best_lw = _strip_lw(existing_lw)
        fdoc["later_warning"] = best_lw
        return fdoc
    if _is_newer_or_eq(fdoc, cur):
        existing_lw = cur.get("later_warning")
        if ef_co and isinstance(existing_lw, dict) and _is_newer_or_eq(existing_lw, fdoc):
            fdoc["later_warning"] = _strip_lw(existing_lw)
        return fdoc
    return None


def _write_preview_receipt_snapshot_sync(
    key: str,
    payload: str,
    window_end_ms: int,
    emitted_at_ms: int,
    fail_flag: int,
    partial_flag: int = 0,
    failure_key: str = "",
    failure_id: str = "",
    failure_ttl_s: int = PREVIEW_RECEIPT_FAILURE_REDIS_TTL_S,
) -> int:
    from app.tasks.redis_state import get_redis_client

    client = get_redis_client()
    return int(
        client.eval(
            _PREVIEW_RECEIPT_ATOMIC_SET_LUA,
            2,
            key,
            failure_key,
            payload,
            PREVIEW_RECEIPT_REDIS_TTL_S,
            window_end_ms,
            emitted_at_ms,
            fail_flag,
            partial_flag,
            failure_id,
            failure_ttl_s,
        )
    )


async def _write_preview_receipt_snapshot(
    snapshot: dict[str, Any],
    *,
    timeout_s: float = PREVIEW_RECEIPT_WRITE_TIMEOUT_S,
) -> bool:
    try:
        source = snapshot.get("source")
        if not isinstance(source, str) or not source:
            return False
        fail_flag = _snapshot_fail_flag(snapshot)
        failure_id = str(snapshot.get("failure_id") or "")
        if fail_flag == 1 and not failure_id:
            failure_id = uuid.uuid4().hex
        await asyncio.wait_for(
            asyncio.to_thread(
                _write_preview_receipt_snapshot_sync,
                f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{source}",
                json.dumps(snapshot),
                int(snapshot.get("window_end_ms") or 0),
                int(snapshot.get("emitted_at_ms") or 0),
                fail_flag,
                1 if snapshot.get("partial") is True else 0,
                f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{source}",
                failure_id,
                PREVIEW_RECEIPT_FAILURE_REDIS_TTL_S,
            ),
            timeout=timeout_s,
        )
        return True
    except Exception:
        logger.debug("preview_receipt snapshot write failed", exc_info=True)
        return False

#: The 5-minute readout's matcher keys on this shape.
PREVIEW_RECEIPT_FORMAT = (
    "blend_preview[%s]: preview-receipt run=%s window_start=%s window_s=%.3f "
    "published=%d revoked=%d recomposed=%d superseded=%d withdrawn=%d fenced=%d "
    "authority_refused=%d preview_errors=%d no_reading=%d refused=%s "
    "committed=%d measured=%d coalesced=%d unpreviewed=%d latency_clock=mono "
    "p50_ms=%s p90_ms=%s p99_ms=%s max_ms=%s latency_dropped=%d worst=%s "
    "capacity_passes=%d capacity_error=%d capacity_end=%s "
    "observation_timeouts=%d read_required=%s first=%d repeat=%d "
    "live_measured=%d live_p50_ms=%s live_p90_ms=%s live_p99_ms=%s live_max_ms=%s "
    "moved_measured=%d moved_p50_ms=%s moved_p90_ms=%s moved_p99_ms=%s moved_max_ms=%s "
    "live_moved_measured=%d live_moved_p50_ms=%s live_moved_p90_ms=%s "
    "live_moved_p99_ms=%s live_moved_max_ms=%s live_moved_worst=%s live_moved_late=%d "
    "error_at=%s"
)


def _iso(wall: float) -> str:
    return datetime.fromtimestamp(wall, tz=timezone.utc).isoformat(timespec="milliseconds")


def _pairs(counts: dict) -> str:
    return ",".join(f"{k}:{v}" for k, v in sorted(counts.items()) if v) or "-"


def _rank(ordered: list, p: float) -> str:
    if not ordered:
        return "-"
    return str(int(round(ordered[max(0, math.ceil(p * len(ordered)) - 1)] * 1000)))


def _ms(latency: Optional[float]) -> str:
    return "-" if latency is None else str(int(round(latency * 1000)))


def _worst(samples: list, top: Optional[tuple]) -> str:
    worst = sorted(samples, key=lambda s: (-s[0], s[1]))[:PREVIEW_RECEIPT_WORST]
    if top is not None and top not in worst:
        worst = [top, *worst][:PREVIEW_RECEIPT_WORST]
    return ",".join(f"{eid}:{int(round(lat * 1000))}" for lat, eid in worst) or "-"


class _Subset:
    """One charged population's latencies for the minute (capped like the
    unprefixed samples; ``top`` stays exact past the cap)."""

    def __init__(self) -> None:
        self.count = 0
        self.samples: list[tuple[float, int]] = []
        self.top: Optional[tuple[float, int]] = None

    def add(self, latency: float, event_id: int) -> None:
        self.count += 1
        if self.top is None or latency > self.top[0]:
            self.top = (latency, event_id)
        if len(self.samples) < PREVIEW_RECEIPT_MAX_SAMPLES:
            self.samples.append((latency, event_id))

    def fields(self) -> tuple:
        ordered = sorted(latency for latency, _eid in self.samples)
        return (self.count, _rank(ordered, 0.50), _rank(ordered, 0.90),
                _rank(ordered, 0.99), _ms(None if self.top is None else self.top[0]))


def _value(p: Any) -> Optional[float]:
    """A blend frame's value, rounded past float noise; ``None`` if absent."""
    try:
        return None if p is None else round(float(p), 6)
    except (TypeError, ValueError):
        return None


def _carries_at_receipt(frame: dict, source: str, stamped_at: str) -> bool:
    """Whether a published blend carries the at-receipt pending entry dated
    ``stamped_at`` for ``source`` (`carried`)."""
    entry = ((frame.get("preview") or {}).get("pending_entries") or {}).get(source)
    if not isinstance(entry, dict):
        return False
    try:
        return datetime.fromisoformat(entry.get("updated_at")) == datetime.fromisoformat(stamped_at)
    except (TypeError, ValueError):
        return False


class PreviewReceipt:
    """The per-minute preview receipt of one refresher arm (module doc).

    ``counters`` returns this arm's CUMULATIVE counts — the
    ``PREVIEW_RECEIPT_COUNTS`` keys plus ``refused:<status>``, ``read_required:<phase>``,
    ``capacity:<end>``, and ``error_at:<step>`` — and is called only when a minute
    opens or closes.
    """

    def __init__(self, source: str, counters: Callable[[], dict], *,
                 mono: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time,
                 on_emit: Optional[Callable[[dict[str, Any]], None]] = None) -> None:
        self.source = source
        self.run = uuid.uuid4().hex[:8]
        self._counters = counters
        self._mono = mono
        self._wall = wall
        self._on_emit = on_emit
        self._snapshot_task: Optional[Any] = None
        self._pending_snapshot: Optional[dict[str, Any]] = None
        self._pending_failure_snapshot: Optional[dict[str, Any]] = None
        self._pending_warning_snapshot: Optional[dict[str, Any]] = None
        self._inflight_failure_done: Optional[asyncio.Event] = None
        self._inflight_failure_id: Optional[str] = None
        self._unpersisted_alerted_failure_ids: set[str] = set()
        self._flushing_pending_failure: bool = False
        self._start: Optional[float] = None
        self._from = 0.0
        self._base: dict = {}
        #: event id -> the newest committed input mark no blend carried yet.
        self._awaiting: dict[int, Any] = {}
        #: event id -> the value of the last blend this arm published for it.
        self._last_value: dict[int, Optional[float]] = {}
        #: #10090 at receipt: event id -> (its pending entry's ``updated_at``,
        #: the newest input mark it carries) for a proposal not yet published.
        self._carrying: dict[int, tuple] = {}
        #: event id -> (publish mono, carried mark, live, moved, first) of a
        #: published at-receipt blend whose revision has not committed yet.
        self._early: dict[int, tuple] = {}
        self._last_live_blend_published_wall: Optional[float] = None
        self.lines = 0
        self._reset()

    def _reset(self) -> None:
        self._committed = self._measured = self._coalesced = 0
        self._samples: list[tuple[float, int]] = []
        self._dropped = 0
        self._max: Optional[tuple[float, int]] = None
        self._purged = self._first = self._repeat = self._live_moved_late = 0
        self._live_blends_published = 0
        self._live, self._moved, self._live_moved = _Subset(), _Subset(), _Subset()

    # ── the refresher's side ─────────────────────────────────────────────────

    def carried(self, event_id: int, stamped_at: str, mark: Any) -> None:
        """#10090 at receipt: the blend about to publish for ``event_id`` is
        the one whose pending entry is dated ``stamped_at``; it carries every
        input of the event up to ``mark``."""
        self._carrying[event_id] = (stamped_at, mark)

    def committed(self, staged: dict) -> None:
        """Input marks a flush committed, per event the newest (`TailReceipts.
        observe`'s ``staged``). The same mark twice counts once."""
        self._roll(self._wall())
        for event_id, mark in staged.items():
            early = self._early.get(event_id)
            if early is not None and mark.recv_mono <= early[1].recv_mono:
                # Already on screen at receipt: charged at that publish.
                del self._early[event_id]
                self._committed += 1
                self._charge(early[0] - mark.recv_mono, event_id, *early[2:])
                continue
            held = self._awaiting.get(event_id)
            if held is not None:
                if mark.recv_mono <= held.recv_mono:
                    continue
                self._coalesced += 1
            self._awaiting[event_id] = mark
            self._committed += 1

    def published(self, frame: dict, meta: Any, reply: tuple) -> None:
        """The ledger send's observer (`observe_publication`): called after the
        send it describes; only a blend Redis published is charged."""
        if not reply or reply[0] != "published":
            return
        preview = frame.get("preview") or {}
        if preview.get("kind") != "blend":
            return
        now = self._mono()
        self._roll(self._wall())
        event_id = frame.get("event_id")
        value = _value(frame.get("p"))
        known = event_id in self._last_value
        before = self._last_value.get(event_id)
        if not known and len(self._last_value) >= PREVIEW_RECEIPT_MAX_EVENTS:
            self._last_value.clear()
        self._last_value[event_id] = value
        live = frame.get("status") == "live"
        if live and value is not None:
            self._live_blends_published += 1
            wall_now = self._wall()
            if (
                self._last_live_blend_published_wall is None
                or wall_now > self._last_live_blend_published_wall
            ):
                self._last_live_blend_published_wall = wall_now
        moved = known and value is not None and before is not None and value != before
        carrying = self._carrying.get(event_id)
        if carrying is not None and _carries_at_receipt(frame, self.source, carrying[0]):
            del self._carrying[event_id]
            held = self._awaiting.get(event_id)
            if held is None or held.recv_mono < carrying[1].recv_mono:
                self._early[event_id] = (now, carrying[1], live, moved, not known)
        mark = self._awaiting.pop(event_id, None)
        if mark is None:
            return
        self._charge(now - mark.recv_mono, event_id, live, moved, not known)

    def _charge(self, latency: float, event_id: Any, live: bool, moved: bool,
                first: bool) -> None:
        latency = max(0.0, latency)
        known = not first
        if latency > PREVIEW_RECEIPT_AWAIT_S:
            self._purged += 1  # no blend carried it in time: unpreviewed
            self._live_moved_late += live and moved
            return
        self._measured += 1
        if self._max is None or latency > self._max[0]:
            self._max = (latency, event_id)
        if len(self._samples) < PREVIEW_RECEIPT_MAX_SAMPLES:
            self._samples.append((latency, event_id))
        else:
            self._dropped += 1
        if not known:
            self._first += 1
        elif not moved:
            self._repeat += 1
        if live:
            self._live.add(latency, event_id)
        if moved:
            self._moved.add(latency, event_id)
            if live:
                self._live_moved.add(latency, event_id)

    def roll(self) -> None:
        """Close the minute if the clock has left it; every flush calls this."""
        self._roll(self._wall())

    def close(self) -> None:
        """Flush the open partial minute when the consumer shuts down."""
        self._roll(self._wall(), final=True)

    # ── the minute ───────────────────────────────────────────────────────────

    def _roll(self, wall: float, *, final: bool = False) -> None:
        size = PREVIEW_RECEIPT_WINDOW_S
        if self._start is None:
            if final:
                return
            self._start = math.floor(wall / size) * size
            self._from = wall  # never claim seconds before the arm watched
            self._base = dict(self._counters())
            return
        if not final and wall < self._start + size:
            return
        if final and wall >= self._start + size:
            # Close the completed minute first so the trailing slice never exceeds 60 s.
            self._emit(self._start + size, final=False)
            self._start = math.floor(wall / size) * size
            self._from = self._start
        window_end = wall if final else self._start + size
        self._emit(window_end, final=final)
        if final:
            self._start = None
            return
        self._start = math.floor(wall / size) * size
        self._from = self._start

    def _emit(self, window_end: float, *, final: bool = False) -> None:
        now = self._mono()
        unpreviewed = [eid for eid, mark in self._awaiting.items()
                       if now - mark.recv_mono > PREVIEW_RECEIPT_AWAIT_S]
        for event_id in unpreviewed:
            del self._awaiting[event_id]
        for memo, at in ((self._early, lambda e: e[0]),
                         (self._carrying, lambda c: c[1].recv_mono)):
            for event_id in [eid for eid, entry in memo.items()
                             if now - at(entry) > PREVIEW_RECEIPT_AWAIT_S]:
                del memo[event_id]
        current = dict(self._counters())
        delta = {}
        for key, value in current.items():
            before = self._base.get(key, 0)
            # A replaced counter (a new registry) restarts from zero.
            delta[key] = value - before if value >= before else value
        self._base = current
        refused = {k.split(":", 1)[1]: v for k, v in delta.items() if k.startswith("refused:")}
        capacity = {k.split(":", 1)[1]: v for k, v in delta.items() if k.startswith("capacity:")}
        read_required = {k.split(":", 1)[1]: v for k, v in delta.items()
                         if k.startswith("read_required:")}
        error_at = {k.split(":", 1)[1]: v for k, v in delta.items()
                    if k.startswith("error_at:")}
        ordered = sorted(latency for latency, _eid in self._samples)
        worst = sorted(self._samples, key=lambda s: (-s[0], s[1]))[:PREVIEW_RECEIPT_WORST]
        if self._max is not None and self._dropped and self._max not in worst:
            worst = [self._max, *worst][:PREVIEW_RECEIPT_WORST]
        logger.info(
            PREVIEW_RECEIPT_FORMAT, self.source, self.run, _iso(self._from),
            max(0.0, window_end - self._from),
            *(delta.get(key, 0) for key in PREVIEW_RECEIPT_COUNTS), _pairs(refused),
            self._committed, self._measured, self._coalesced, len(unpreviewed) + self._purged,
            _rank(ordered, 0.50), _rank(ordered, 0.90), _rank(ordered, 0.99),
            "-" if self._max is None else str(int(round(self._max[0] * 1000))),
            self._dropped,
            ",".join(f"{eid}:{int(round(lat * 1000))}" for lat, eid in worst) or "-",
            sum(capacity.values()), capacity.get("error", 0), _pairs(capacity),
            delta.get("observation_timeouts", 0), _pairs(read_required),
            self._first, self._repeat,
            *self._live.fields(), *self._moved.fields(), *self._live_moved.fields(),
            _worst(self._live_moved.samples, self._live_moved.top),
            self._live_moved_late, _pairs(error_at),
        )
        emitted_wall = self._wall()
        is_partial = bool(final) or (
            self._start is not None and self._from > self._start + 1e-6
        )
        snapshot = {
            "source": self.source,
            "window_start": _iso(self._from),
            "window_end": _iso(window_end),
            "window_end_ms": int(round(window_end * 1000)),
            "window_s": round(max(0.0, window_end - self._from), 3),
            "published": int(delta.get("published", 0)),
            "live_blends_published": int(self._live_blends_published),
            "last_live_blend_published_at": (
                _iso(self._last_live_blend_published_wall)
                if self._last_live_blend_published_wall is not None
                else None
            ),
            "committed": int(self._committed),
            "preview_errors": int(delta.get("publish_errors", 0)),
            "authority_refused": int(delta.get("authority_refused", 0)),
            "revoked": int(delta.get("revoked", 0)),
            "unpreviewed": int(len(unpreviewed) + self._purged),
            "emitted_at": _iso(emitted_wall),
            "emitted_at_ms": int(round(emitted_wall * 1000)),
            "dyno": _safe_dyno(os.getenv("DYNO")),
            "partial": is_partial,
        }
        self._emit_snapshot(snapshot)
        self.lines += 1
        self._reset()

    def _emit_snapshot(self, snapshot: dict[str, Any]) -> None:
        if self._on_emit is not None:
            try:
                self._on_emit(snapshot)
            except Exception:
                logger.debug("preview_receipt on_emit hook failed", exc_info=True)
            return
        self._schedule_preview_receipt_snapshot(snapshot)

    def _restash_pending_failure(self, snapshot: dict[str, Any]) -> None:
        if _snapshot_fail_flag(snapshot) != 1:
            return
        if not _is_committed_only_snapshot(snapshot):
            if self._pending_failure_snapshot is None:
                if (
                    self._pending_warning_snapshot is not None
                    and not should_replace_preview_receipt_failure(
                        self._pending_warning_snapshot, snapshot
                    )
                ):
                    self._pending_failure_snapshot = self._pending_warning_snapshot
                else:
                    self._pending_failure_snapshot = snapshot
                self._pending_warning_snapshot = None
            elif _is_committed_only_snapshot(self._pending_failure_snapshot):
                if (
                    self._pending_warning_snapshot is None
                    or should_replace_preview_receipt_failure(
                        self._pending_warning_snapshot, snapshot
                    )
                ):
                    self._pending_warning_snapshot = snapshot
            elif should_replace_preview_receipt_failure(
                self._pending_failure_snapshot, snapshot
            ):
                self._pending_failure_snapshot = snapshot
            return

        # Committed-only (stronger) failure: preserve any displaced warning in
        # the bounded secondary slot so a later clean window cannot overwrite it.
        cur_primary = self._pending_failure_snapshot
        if cur_primary is not None and not _is_committed_only_snapshot(cur_primary):
            if (
                self._pending_warning_snapshot is None
                or should_replace_preview_receipt_failure(
                    self._pending_warning_snapshot, cur_primary
                )
            ):
                self._pending_warning_snapshot = cur_primary
            self._pending_failure_snapshot = snapshot
        elif cur_primary is None or should_replace_preview_receipt_failure(
            cur_primary, snapshot
        ):
            self._pending_failure_snapshot = snapshot
            if (
                self._pending_warning_snapshot is not None
                and not _is_newer_or_eq_snapshot(
                    self._pending_warning_snapshot, snapshot
                )
            ):
                self._pending_warning_snapshot = None

    async def _write_tracked_snapshot(
        self,
        snapshot: dict[str, Any],
        *,
        timeout_s: float = PREVIEW_RECEIPT_WRITE_TIMEOUT_S,
    ) -> bool:
        if _snapshot_fail_flag(snapshot) != 1:
            return await _write_preview_receipt_snapshot(snapshot, timeout_s=timeout_s)
        done_evt = asyncio.Event()
        self._inflight_failure_done = done_evt
        self._inflight_failure_id = str(snapshot.get("failure_id") or "") or None
        ok = False
        try:
            ok = await _write_preview_receipt_snapshot(snapshot, timeout_s=timeout_s)
        finally:
            if self._inflight_failure_done is done_evt:
                self._inflight_failure_done = None
                self._inflight_failure_id = None
            if not ok:
                self._restash_pending_failure(snapshot)
            done_evt.set()
        return ok

    async def flush_pending_failure(
        self,
        timeout_s: float = PREVIEW_RECEIPT_WRITE_TIMEOUT_S,
        *,
        max_attempts: int = 3,
        notify_on_unpersisted: bool = True,
        alert_timeout_s: float = UNPERSISTED_FAILURE_ALERT_TIMEOUT_S,
    ) -> bool:
        """Wait for any in-flight failing write and flush pending failures within ``timeout_s``."""
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        attempts = 0
        persisted = False
        self._flushing_pending_failure = True
        try:
            while True:
                if self._inflight_failure_done is not None:
                    done_evt = self._inflight_failure_done
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        persisted = False
                        break
                    try:
                        await asyncio.wait_for(done_evt.wait(), timeout=remaining)
                    except asyncio.TimeoutError:
                        persisted = False
                        break
                    continue
                snap = self._pending_failure_snapshot
                if snap is not None:
                    self._pending_failure_snapshot = None
                else:
                    snap = self._pending_warning_snapshot
                    if snap is None:
                        persisted = True
                        break
                    self._pending_warning_snapshot = None
                if self._pending_snapshot is snap:
                    self._pending_snapshot = None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._restash_pending_failure(snap)
                    persisted = False
                    break
                attempts += 1
                ok = await self._write_tracked_snapshot(snap, timeout_s=remaining)
                if ok:
                    attempts = 0
                else:
                    remaining = deadline - time.monotonic()
                    if attempts >= max_attempts or remaining <= 0:
                        persisted = False
                        break
                    backoff = min(0.025, remaining * 0.25)
                    if backoff > 0:
                        await asyncio.sleep(backoff)
            if (
                not persisted
                and notify_on_unpersisted
                and (
                    self._pending_failure_snapshot is not None
                    or self._pending_warning_snapshot is not None
                    or self._inflight_failure_done is not None
                )
            ):
                snap_ref = self._pending_failure_snapshot or self._pending_warning_snapshot
                unpersisted_fid = (
                    str(snap_ref.get("failure_id") or "")
                    if isinstance(snap_ref, dict)
                    else (self._inflight_failure_id or "")
                )
                if not (unpersisted_fid and unpersisted_fid in self._unpersisted_alerted_failure_ids):
                    bounded_alert_timeout = max(0.05, min(float(alert_timeout_s), 0.45))
                    delivered = await _notify_unpersisted_failure(
                        UNPERSISTED_FAILURE_HEARTBEAT_ENV_VAR,
                        timeout_s=bounded_alert_timeout,
                    )
                    if delivered and unpersisted_fid:
                        if len(self._unpersisted_alerted_failure_ids) >= 32:
                            self._unpersisted_alerted_failure_ids.pop()
                        self._unpersisted_alerted_failure_ids.add(unpersisted_fid)
                    elif not delivered:
                        logger.warning(
                            "preview_receipt unpersisted failure alert not delivered for source=%s failure_id=%s",
                            self.source,
                            unpersisted_fid or "-",
                        )
            return persisted
        finally:
            self._flushing_pending_failure = False

    async def _drain_preview_receipt_snapshots(self) -> None:
        while (
            not self._flushing_pending_failure
            and (
                self._inflight_failure_done is not None
                or self._pending_failure_snapshot is not None
                or self._pending_warning_snapshot is not None
                or self._pending_snapshot is not None
            )
        ):
            if self._inflight_failure_done is not None:
                await self._inflight_failure_done.wait()
                continue
            if self._flushing_pending_failure:
                break
            fail_snap = self._pending_failure_snapshot
            if fail_snap is not None:
                self._pending_failure_snapshot = None
                if self._pending_snapshot is fail_snap:
                    self._pending_snapshot = None
                ok = await self._write_tracked_snapshot(fail_snap)
                if not ok:
                    break
            warn_snap = self._pending_warning_snapshot
            if warn_snap is not None:
                self._pending_warning_snapshot = None
                if self._pending_snapshot is warn_snap:
                    self._pending_snapshot = None
                ok = await self._write_tracked_snapshot(warn_snap)
                if not ok:
                    break
            if self._pending_snapshot is not None:
                snap = self._pending_snapshot
                self._pending_snapshot = None
                ok = await self._write_tracked_snapshot(snap)
                if not ok and _snapshot_fail_flag(snap) == 1:
                    break

    def _schedule_preview_receipt_snapshot(self, snapshot: dict[str, Any]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if _snapshot_fail_flag(snapshot) == 1 and not snapshot.get("failure_id"):
            snapshot = {**snapshot, "failure_id": uuid.uuid4().hex}
        if _snapshot_fail_flag(snapshot) == 1:
            self._restash_pending_failure(snapshot)
        if self._pending_snapshot is None or should_replace_preview_receipt(
            self._pending_snapshot, snapshot
        ):
            self._pending_snapshot = snapshot
        if self._snapshot_task is not None and not self._snapshot_task.done():
            return
        self._snapshot_task = loop.create_task(
            self._drain_preview_receipt_snapshots(),
            name=f"preview-receipt-snapshot-{self.source}",
        )
