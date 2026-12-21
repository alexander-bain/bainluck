"""Independent DNPL live-preview alert monitor (#14652, Ruling 661, Call 477).

Evaluates per-source preview authority health markers plus per-source minute
receipts (`bainluck:preview_receipt:<source>`) independently of ordinary site
health (`/api/health` status/db/redis) and independently of the realtime Celery
heartbeat (`HEARTBEAT_URL_CELERY_REALTIME`).

Also provides a Redis- and Postgres-independent parser/handler for the parent
startup-failure log records emitted by `#14866` (`ws_runner`):
- `DNPL_STARTUP_REBIND_OFF code=<code> reason=<reason> latch=<latch> fallback_mode=<mode>`
  (always alarms; `fallback_mode=committed_only` reports intended mode, NOT
  confirmed committed delivery).
- `DNPL_STARTUP_REBIND_DISABLED reason=<reason> fallback_mode=<mode>`
  (deliberate disabled mode; never alarms).

Alerts via three independent Better Stack heartbeats:
- Poll monitor (`HEARTBEAT_URL_DNPL_PREVIEW`):
  - Healthy ticks send GET `<url>`.
  - Persisted outage ticks write `active_outage=True` to Redis **before**
    sending GET `<url>/fail`, tracking `fail_acknowledged` separately from
    `active_outage` (retrying until HTTP 2xx, then deduplicating until recovery).
    If the source recovers before `/fail` is acknowledged, the unacknowledged
    outage is recorded in `last_unacked_outage`, returned as
    `unacked_fail_delivery`, and logged as a WARNING.
  - Loss of the monitor's own signal is caught by Better Stack's dead-man's
    switch after ``BETTERSTACK_PERIOD_S + BETTERSTACK_GRACE_S`` (240s).
- Unpersisted monitor-error channel (`HEARTBEAT_URL_DNPL_MONITOR_ERROR`):
  - Fail-only channel used whenever an alert cannot be persisted to Redis
    (e.g. Redis unreachable or `SET` raises). Because normal `OK` polls never
    touch this channel, no sibling worker (`A -> B -> A` or `A -> B -> C`) can
    ever clear an unpersisted `/fail`. Configure as fail-only / explicit
    operator acknowledgement (never a short dead-man's switch).
- Startup-rebind failure handler (`HEARTBEAT_URL_DNPL_STARTUP_REBIND`):
  - Separate fail-only heartbeat so a normal poll can NEVER send OK over a
    startup rebind alarm, even if Redis loses all prior monitor state.

Evidence scope is strictly producer and health markers only. Actual reader SSE
delivery verification remains separate (`reader_delivery_verified=False`).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
import weakref
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from app.utils.dnpl_authority_registry import (
    PREVIEW_AUTHORITY_HEALTH_SOURCES,
    PREVIEW_AUTHORITY_LIVE_KEY_PREFIX,
    PREVIEW_AUTHORITY_MAX_FUTURE_SKEW_S,
    read_preview_authority_health,
)
from app.utils.heartbeat import ping_heartbeat, ping_heartbeat_fail
from app.utils.preview_receipt import (
    PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX,
    PREVIEW_RECEIPT_FAILURE_REDIS_TTL_S,
    PREVIEW_RECEIPT_REDIS_KEY_PREFIX,
    _is_committed_only_snapshot,
    _snapshot_fail_flag,
)

logger = logging.getLogger(__name__)

HEARTBEAT_ENV_VAR = "HEARTBEAT_URL_DNPL_PREVIEW"
UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR = "HEARTBEAT_URL_DNPL_MONITOR_ERROR"
STARTUP_REBIND_HEARTBEAT_ENV_VAR = "HEARTBEAT_URL_DNPL_STARTUP_REBIND"
MONITOR_STATE_REDIS_KEY = "bainluck:dnpl_alert_monitor:state"
MONITOR_UNCERTAIN_OK_REDIS_KEY = "bainluck:dnpl_alert_monitor:uncertain_ok"
MONITOR_STATE_REDIS_TTL_S = 86400
_SEEN_FAILURE_IDS_MAX = 32
_OBSERVED_FAILURE_WINDOWS_MAX = 16
_OBSERVED_WINDOW_END_IDS_MAX = 8
_FALLBACK_STATE_MAX_ENTRIES = 64
_FALLBACK_LOCK = threading.Lock()
_LOCAL_STATE_CAS_LOCK = threading.Lock()
_FALLBACK_STATES: "OrderedDict[tuple[int, str], tuple[Optional[weakref.ref[Any]], dict[str, Any]]]" = OrderedDict()
_CLIENT_INSTANCE_IDS: "OrderedDict[int, tuple[Optional[weakref.ref[Any]], str]]" = OrderedDict()
_LOCAL_UNCERTAIN_OK: "OrderedDict[str, str]" = OrderedDict()

_UNCERTAIN_OK_ATOMIC_CLEAR_LUA = """
local cur_raw = redis.call('GET', KEYS[1])
if not cur_raw then
  return 0
end
local ok, cur = pcall(cjson.decode, cur_raw)
if not ok or type(cur) ~= 'table' then
  return 0
end
if tostring(cur.marker_id or '') ~= tostring(ARGV[1] or '') then
  return 0
end
redis.call('DEL', KEYS[1])
return 1
"""

# Atomic CAS-clear for the per-source unseen-failure latch: only deletes KEYS[1]
# when its stored failure_id matches the one durably recorded by the monitor.
_PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA = """
local cur_raw = redis.call('GET', KEYS[1])
local expected_id = ARGV[1] or ''
local expected_lw_id = ARGV[2] or ''
if not cur_raw or expected_id == '' then
  return 0
end
local ok, cur = pcall(cjson.decode, cur_raw)
if not ok or type(cur) ~= 'table' then
  return 0
end
if tostring(cur.failure_id or '') ~= expected_id then
  return 3
end
if type(cur.later_warning) == 'table' then
  local lw_id = tostring(cur.later_warning.failure_id or '')
  if lw_id ~= '' and lw_id ~= expected_lw_id then
    local rem_pttl = redis.call('PTTL', KEYS[1])
    if rem_pttl == -2 then
      return 0
    elseif rem_pttl == -1 then
      redis.call('SET', KEYS[1], cjson.encode(cur.later_warning), 'EX', 900)
      return 2
    elseif rem_pttl ~= nil and rem_pttl > 0 then
      redis.call('SET', KEYS[1], cjson.encode(cur.later_warning), 'PX', rem_pttl)
      return 2
    else
      redis.call('DEL', KEYS[1])
      return 1
    end
  end
end
redis.call('DEL', KEYS[1])
return 1
"""

# Atomic compare-and-set mirroring preview_receipt._PREVIEW_RECEIPT_ATOMIC_SET_LUA
# so an older overlapping poll can never overwrite a newer poll's state or let an
# equal-timestamp OK overwrite an active outage.
_MONITOR_STATE_ATOMIC_SET_LUA = """
local cur_raw = redis.call('GET', KEYS[1])
local payload = ARGV[1]
local ttl_s = tonumber(ARGV[2])
local new_ms = tonumber(ARGV[3]) or 0
local new_active = tonumber(ARGV[4]) or 0
local expected_tok = tostring(ARGV[5] or '')
local new_epoch = tonumber(ARGV[6]) or 0
local new_acked = tonumber(ARGV[7]) or 0
local new_outage_id = tostring(ARGV[8] or '')
local new_fp = tostring(ARGV[9] or '')
local new_seen_raw = ARGV[10] or ''
local has_explicit_new_seen = (new_seen_raw ~= '')
local explicit_new_seen = nil
if has_explicit_new_seen then
  local ok_s, decoded_s = pcall(cjson.decode, new_seen_raw)
  if ok_s and type(decoded_s) == 'table' then
    explicit_new_seen = decoded_s
  end
end
local new_wins_raw = ARGV[11] or ''
local has_explicit_new_wins = (new_wins_raw ~= '')
local explicit_new_wins = nil
if has_explicit_new_wins then
  local ok_w, decoded_w = pcall(cjson.decode, new_wins_raw)
  if ok_w and type(decoded_w) == 'table' then
    explicit_new_wins = decoded_w
  end
end

if not cur_raw then
  redis.call('SET', KEYS[1], payload, 'EX', ttl_s)
  return 1
end

local ok, cur = pcall(cjson.decode, cur_raw)
if not ok or type(cur) ~= 'table' then
  redis.call('SET', KEYS[1], payload, 'EX', ttl_s)
  return 1
end

local function iso_key(v)
  if type(v) ~= 'string' or v == '' then
    return nil
  end
  local y, mo, d, h, mi, s = string.match(
    v, '^(%d%d%d%d)%-(%d%d)%-(%d%d)[T ](%d%d):(%d%d):(%d%d)'
  )
  if not y then
    return nil
  end
  local f = string.match(
    v, '^%d%d%d%d%-%d%d%-%d%d[T ]%d%d:%d%d:%d%d%.(%d+)'
  ) or ''
  if #f < 6 then
    f = f .. string.rep('0', 6 - #f)
  elseif #f > 6 then
    f = string.sub(f, 1, 6)
  end
  return y .. mo .. d .. h .. mi .. s .. f
end

local function max_iso(a, b)
  local ka = iso_key(a)
  local kb = iso_key(b)
  if ka and kb then
    if kb > ka then return b else return a end
  end
  if ka then return a end
  if kb then return b end
  if type(a) == 'string' and a ~= '' then return a end
  if type(b) == 'string' and b ~= '' then return b end
  return nil
end

local function merge_seen_ids(first, second)
  local merged = {}
  local present = {}
  local function append_list(seq)
    if type(seq) ~= 'table' then
      return
    end
    for i = 1, #seq do
      local item = seq[i]
      if type(item) == 'string' and item ~= '' and not present[item] then
        present[item] = true
        merged[#merged + 1] = item
      end
    end
  end
  append_list(first)
  append_list(second)
  while #merged > 32 do
    table.remove(merged, 1)
  end
  if #merged == 0 then
    return nil
  end
  return merged
end

local function merge_cur_and_nxt_seen(cur_list, nxt_list)
  if has_explicit_new_seen and type(cur_list) == 'table' and #cur_list > 0 then
    return merge_seen_ids(cur_list, explicit_new_seen)
  end
  return merge_seen_ids(cur_list, nxt_list)
end

local function merge_end_ids(first, second)
  local out = {}
  local seen = {}
  local function append_ids(seq)
    if type(seq) ~= 'table' then
      return
    end
    for i = 1, #seq do
      local v = seq[i]
      if type(v) == 'string' and v ~= '' and not seen[v] then
        seen[v] = true
        out[#out + 1] = v
      end
    end
  end
  append_ids(first)
  append_ids(second)
  while #out > 8 do
    table.remove(out, 1)
  end
  return out
end

local function merge_observed_windows(a, b)
  local intervals = {}
  local function append_list(seq, rank)
    if type(seq) ~= 'table' then
      return
    end
    for i = 1, #seq do
      local iv = seq[i]
      if type(iv) == 'table' and type(iv[1]) == 'string' and type(iv[2]) == 'string' then
        local sk = iso_key(iv[1])
        local ek = iso_key(iv[2])
        if sk ~= nil and ek ~= nil and sk <= ek then
          local eids = {}
          if type(iv[3]) == 'table' then
            eids = merge_end_ids(iv[3], nil)
          end
          intervals[#intervals + 1] = {
            s = iv[1],
            e = iv[2],
            sk = sk,
            ek = ek,
            end_ids = eids,
            rank = rank,
            ord = #intervals + 1,
          }
        end
      end
    end
  end
  append_list(a, 0)
  append_list(b, 1)
  if #intervals == 0 then
    return nil
  end
  table.sort(intervals, function(x, y)
    if x.sk ~= y.sk then
      return x.sk < y.sk
    end
    if x.ek ~= y.ek then
      return x.ek < y.ek
    end
    if x.rank ~= y.rank then
      return x.rank < y.rank
    end
    return x.ord < y.ord
  end)
  local coalesced = { intervals[1] }
  for i = 2, #intervals do
    local cur = intervals[i]
    local last = coalesced[#coalesced]
    if cur.sk <= last.ek then
      if cur.ek > last.ek then
        last.ek = cur.ek
        last.e = cur.e
        last.end_ids = cur.end_ids
        last.rank = cur.rank
      elseif cur.ek == last.ek then
        if cur.rank < last.rank then
          last.end_ids = merge_end_ids(cur.end_ids, last.end_ids)
          last.rank = cur.rank
        else
          last.end_ids = merge_end_ids(last.end_ids, cur.end_ids)
        end
      end
    else
      coalesced[#coalesced + 1] = cur
    end
  end
  while #coalesced > 16 do
    table.remove(coalesced, 1)
  end
  local out = {}
  for i = 1, #coalesced do
    if #coalesced[i].end_ids > 0 then
      out[i] = { coalesced[i].s, coalesced[i].e, coalesced[i].end_ids }
    else
      out[i] = { coalesced[i].s, coalesced[i].e }
    end
  end
  return out
end

local function merge_cur_and_nxt_windows(src, cur_wins, nxt_wins)
  if has_explicit_new_wins and type(cur_wins) == 'table' and #cur_wins > 0 then
    local inc_w = (type(explicit_new_wins) == 'table') and explicit_new_wins[src] or nil
    return merge_observed_windows(cur_wins, inc_w)
  end
  return merge_observed_windows(cur_wins, nxt_wins)
end

local function merge_observed_watermarks(target, donor, cur_is_donor)
  if type(donor.sources) ~= 'table' then
    return
  end
  local t_sources = (type(target.sources) == 'table') and target.sources or {}
  local changed = false
  for src, d_src in pairs(donor.sources) do
    if type(d_src) == 'table' then
      local d_end = d_src.last_observed_failure_end
      local d_id = d_src.last_observed_failure_id
      local d_wins = d_src.observed_failure_windows
      local d_swins = d_src.observed_severe_windows
      local has_d_end = (type(d_end) == 'string' and d_end ~= '')
      local has_d_id = (type(d_id) == 'string' and d_id ~= '')
      local has_d_wins = (type(d_wins) == 'table' and #d_wins > 0)
      local has_d_swins = (type(d_swins) == 'table' and #d_swins > 0)
      if has_d_end or has_d_id or has_d_wins or has_d_swins then
        local t_src = (type(t_sources[src]) == 'table') and t_sources[src] or {}
        local t_end = t_src.last_observed_failure_end
        local t_id = t_src.last_observed_failure_id
        local tk = iso_key(t_end)
        local dk = iso_key(d_end)
        if dk ~= nil and (tk == nil or dk > tk) then
          t_src.last_observed_failure_end = d_end
          if has_d_id then
            t_src.last_observed_failure_id = d_id
          end
        elseif dk ~= nil and tk ~= nil and dk == tk and (type(t_id) ~= 'string' or t_id == '') and has_d_id then
          t_src.last_observed_failure_id = d_id
        elseif dk == nil and tk == nil and (type(t_id) ~= 'string' or t_id == '') and has_d_id then
          t_src.last_observed_failure_id = d_id
        end
        local merged_wins = nil
        local merged_swins = nil
        if cur_is_donor then
          merged_wins = merge_cur_and_nxt_windows(src, d_wins, t_src.observed_failure_windows)
          merged_swins = merge_observed_windows(d_swins, t_src.observed_severe_windows)
        else
          merged_wins = merge_cur_and_nxt_windows(src, t_src.observed_failure_windows, d_wins)
          merged_swins = merge_observed_windows(t_src.observed_severe_windows, d_swins)
        end
        if merged_wins ~= nil then
          t_src.observed_failure_windows = merged_wins
        end
        if merged_swins ~= nil then
          t_src.observed_severe_windows = merged_swins
        end
        t_sources[src] = t_src
        changed = true
      end
    end
  end
  if changed or type(target.sources) == 'table' then
    target.sources = t_sources
  end
end

local function ratchet_evidence(target, donor, cur_is_donor)
  merge_observed_watermarks(target, donor, cur_is_donor)
  local rec = max_iso(target.recovery_after, donor.recovery_after)
  if rec ~= nil then
    target.recovery_after = rec
  end
  if type(donor.sources) == 'table' then
    local t_sources = (type(target.sources) == 'table') and target.sources or {}
    local changed = false
    for src, d_src in pairs(donor.sources) do
      if type(d_src) == 'table' then
        local has_lf = type(d_src.last_failure_at) == 'string' and d_src.last_failure_at ~= ''
        local has_rr = type(d_src.receipt_recovery_after) == 'string' and d_src.receipt_recovery_after ~= ''
        local has_rw = type(d_src.last_receipt_window_end) == 'string' and d_src.last_receipt_window_end ~= ''
        local has_rfl = type(d_src.rejected_future_live_at) == 'string' and d_src.rejected_future_live_at ~= ''
        local has_rfr = type(d_src.rejected_future_receipt_at) == 'string' and d_src.rejected_future_receipt_at ~= ''
        local has_llba = type(d_src.last_live_blend_at) == 'string' and d_src.last_live_blend_at ~= ''
        local has_ams = type(d_src.active_markets_since) == 'string' and d_src.active_markets_since ~= ''
        local has_asf = (d_src.active_silence_failed == true)
        if has_lf or has_rr or has_rw or has_rfl or has_rfr or has_llba or has_ams or has_asf then
          local t_src = (type(t_sources[src]) == 'table') and t_sources[src] or {}
          local best_lf = max_iso(t_src.last_failure_at, d_src.last_failure_at)
          if best_lf ~= nil then
            t_src.last_failure_at = best_lf
          end
          local best_rr = max_iso(t_src.receipt_recovery_after, d_src.receipt_recovery_after)
          if best_rr ~= nil then
            t_src.receipt_recovery_after = best_rr
          end
          local best_rw = max_iso(t_src.last_receipt_window_end, d_src.last_receipt_window_end)
          if best_rw ~= nil then
            t_src.last_receipt_window_end = best_rw
          end
          local best_rfl = max_iso(t_src.rejected_future_live_at, d_src.rejected_future_live_at)
          if best_rfl ~= nil then
            t_src.rejected_future_live_at = best_rfl
          end
          local best_rfr = max_iso(t_src.rejected_future_receipt_at, d_src.rejected_future_receipt_at)
          if best_rfr ~= nil then
            t_src.rejected_future_receipt_at = best_rfr
          end
          local best_llba = max_iso(t_src.last_live_blend_at, d_src.last_live_blend_at)
          if best_llba ~= nil then
            t_src.last_live_blend_at = best_llba
          end
          if (type(t_src.active_markets_since) ~= 'string' or t_src.active_markets_since == '') and has_ams then
            t_src.active_markets_since = d_src.active_markets_since
          end
          if has_asf then
            t_src.active_silence_failed = true
          end
          t_sources[src] = t_src
          changed = true
        end
      end
    end
    if changed or type(target.sources) == 'table' then
      target.sources = t_sources
    end
  end
end

local old_active = (cur.active_outage == true) and 1 or 0
local old_acked = (cur.fail_acknowledged == true) and 1 or 0
local function is_confirmed_stop_category(cat)
  return cat == 'conflict_stop_outlasts_live'
      or cat == 'committed_only_fallback'
      or cat == 'failed_reconnect'
      or cat == 'explicit_stop'
      or cat == 'both_sources_stopped'
      or cat == 'silent_worker'
      or cat == 'single_source_stopped'
      or cat == 'frozen_counter'
end
local function is_non_stop_warning_category(cat)
  return cat == 'preview_errors'
      or cat == 'authority_refused'
      or cat == 'missing_receipt'
      or cat == 'stale_receipt'
      or cat == 'unavailable_evidence'
end
local function is_escalation_over_warning(old_cat, new_cat)
  if not is_non_stop_warning_category(old_cat) then
    return false
  end
  return is_confirmed_stop_category(new_cat)
end
local function preserve_on_superseded()
  if old_active == 1 and new_active == 1 then
    local ok_n, nxt = pcall(cjson.decode, payload)
    if ok_n and type(nxt) == 'table' then
      if new_acked == 0 and is_escalation_over_warning(cur.outage_category, nxt.outage_category) then
        return
      end
      ratchet_evidence(cur, nxt, false)
      local seen = merge_cur_and_nxt_seen(cur.seen_failure_ids, nxt.seen_failure_ids)
      if seen ~= nil then
        cur.seen_failure_ids = seen
      end
      redis.call('SET', KEYS[1], cjson.encode(cur), 'EX', ttl_s)
    end
  end
end

local old_epoch = tonumber(cur.fail_retry_epoch) or 0
if new_epoch < old_epoch then
  preserve_on_superseded()
  return 0
end

local function healthy_proves_post_outage(cur_st, nxt_st)
  local req = nil
  local function consider(v)
    local k = iso_key(v)
    if k ~= nil and (req == nil or k > req) then
      req = k
    end
  end
  consider(nxt_st.outage_opened_at)
  consider(nxt_st.recovery_after)
  consider(nxt_st.state_updated_at)
  if type(nxt_st.sources) == 'table' then
    for _, s_val in pairs(nxt_st.sources) do
      if type(s_val) == 'table' then
        consider(s_val.last_failure_at)
      end
    end
  end
  if req == nil then
    return true
  end
  local rf = iso_key(cur_st.clean_recovery_floor)
  local pf = iso_key(cur_st.clean_published_floor)
  if rf == nil or pf == nil then
    return false
  end
  return rf >= req and pf > req
end

local function healthy_clears_active_outage(cur_st, nxt_st)
  local global_floor = max_iso(cur_st.outage_opened_at, cur_st.recovery_after)
  local has_floor = (iso_key(global_floor) ~= nil)
  local src_set = {}
  if type(cur_st.sources) == 'table' then
    for src, c_src in pairs(cur_st.sources) do
      src_set[src] = true
      if type(c_src) == 'table' and (
        iso_key(c_src.last_failure_at) ~= nil
        or iso_key(c_src.receipt_recovery_after) ~= nil
        or iso_key(c_src.rejected_future_live_at) ~= nil
        or iso_key(c_src.rejected_future_receipt_at) ~= nil
      ) then
        has_floor = true
      end
    end
  end
  if not has_floor then
    return true
  end
  if type(nxt_st.sources) == 'table' then
    for src, _ in pairs(nxt_st.sources) do
      src_set[src] = true
    end
  end
  for src, _ in pairs(src_set) do
    local c_src = (type(cur_st.sources) == 'table' and type(cur_st.sources[src]) == 'table') and cur_st.sources[src] or nil
    local src_floor = global_floor
    local rfl_k = nil
    local rfr_k = nil
    if c_src ~= nil then
      src_floor = max_iso(src_floor, c_src.last_failure_at)
      src_floor = max_iso(src_floor, c_src.receipt_recovery_after)
      rfl_k = iso_key(c_src.rejected_future_live_at)
      rfr_k = iso_key(c_src.rejected_future_receipt_at)
    end
    local fk = iso_key(src_floor)
    if fk ~= nil or rfl_k ~= nil or rfr_k ~= nil then
      local n_src = (type(nxt_st.sources) == 'table' and type(nxt_st.sources[src]) == 'table') and nxt_st.sources[src] or nil
      if n_src == nil then
        return false
      end
      local src_own_floor = (c_src ~= nil) and (
        iso_key(c_src.last_failure_at) ~= nil
        or iso_key(c_src.receipt_recovery_after) ~= nil
      ) or false
      local c_src_silence_failed = (c_src ~= nil and c_src.active_silence_failed == true)
      local quiet_idle_cat = (
        cur_st.outage_category == 'active_market_silence'
        or cur_st.outage_category == 'preview_errors'
        or cur_st.outage_category == 'authority_refused'
      )
      if quiet_idle_cat
         and not c_src_silence_failed
         and not src_own_floor
         and rfl_k == nil
         and rfr_k == nil
         and n_src.quiet_idle_ok == true then
        -- Unaffected idle venue (0 active live markets, quiet_period_ok) need not
        -- publish a post-outage blend to clear another venue's active_market_silence,
        -- preview_errors, or authority_refused outage.
      else
        local ws = iso_key(n_src.clean_window_start)
        local pa = iso_key(n_src.clean_published_at)
        if fk ~= nil and (ws == nil or pa == nil or ws < fk or pa <= fk) then
          return false
        end
        if rfl_k ~= nil and (pa == nil or pa <= rfl_k) then
          return false
        end
        if rfr_k ~= nil and (ws == nil or ws < rfr_k) then
          return false
        end
      end
    end
  end
  return true
end

local old_ms = tonumber(cur.state_updated_at_ms) or 0
local old_outage_id = tostring(cur.outage_id or '')
local old_fp = tostring(cur.outage_fingerprint or '')
local old_tok = tostring(cur.state_token or '')

if old_active == 1 and new_active == 0
   and (expected_tok == '__UNOBSERVED__' or old_tok ~= expected_tok) then
  return 0
end
if old_active == 1 and new_active == 0 then
  local ok_n, nxt = pcall(cjson.decode, payload)
  if not ok_n or type(nxt) ~= 'table' or not healthy_clears_active_outage(cur, nxt) then
    return 0
  end
end

if new_ms < old_ms then
  if old_active == 0 and new_active == 1 then
    local ok_n, nxt = pcall(cjson.decode, payload)
    if ok_n and type(nxt) == 'table' and not healthy_proves_post_outage(cur, nxt) then
      if new_acked == 1 then
        return 2
      end
      nxt.state_updated_at_ms = math.max(old_ms, new_ms)
      local best_ts = max_iso(cur.state_updated_at, nxt.state_updated_at)
      if best_ts ~= nil then
        nxt.state_updated_at = best_ts
      end
      local seen = merge_cur_and_nxt_seen(cur.seen_failure_ids, nxt.seen_failure_ids)
      if seen ~= nil then
        nxt.seen_failure_ids = seen
      end
      redis.call('SET', KEYS[1], cjson.encode(nxt), 'EX', ttl_s)
      return 1
    end
  end
  if old_active == 1 and old_acked == 0 and new_active == 1
     and expected_tok ~= '__UNOBSERVED__' and old_tok == expected_tok
     and (old_outage_id == '' or new_outage_id == old_outage_id) then
    local ok_n, nxt = pcall(cjson.decode, payload)
    if ok_n and type(nxt) == 'table' then
      nxt.state_updated_at_ms = math.max(old_ms, new_ms)
      local best_ts = max_iso(cur.state_updated_at, nxt.state_updated_at)
      if best_ts ~= nil then
        nxt.state_updated_at = best_ts
      end
      ratchet_evidence(nxt, cur, true)
      local seen = merge_cur_and_nxt_seen(cur.seen_failure_ids, nxt.seen_failure_ids)
      if seen ~= nil then
        nxt.seen_failure_ids = seen
      end
      redis.call('SET', KEYS[1], cjson.encode(nxt), 'EX', ttl_s)
      return 1
    end
  end
  if old_active == 1 and new_active == 1 and new_acked == 0 then
    local ok_n, nxt = pcall(cjson.decode, payload)
    if ok_n and type(nxt) == 'table' and is_escalation_over_warning(cur.outage_category, nxt.outage_category) then
      nxt.state_updated_at_ms = math.max(old_ms, new_ms)
      local best_ts = max_iso(cur.state_updated_at, nxt.state_updated_at)
      if best_ts ~= nil then
        nxt.state_updated_at = best_ts
      end
      ratchet_evidence(nxt, cur, true)
      local seen = merge_cur_and_nxt_seen(cur.seen_failure_ids, nxt.seen_failure_ids)
      if seen ~= nil then
        nxt.seen_failure_ids = seen
      end
      redis.call('SET', KEYS[1], cjson.encode(nxt), 'EX', ttl_s)
      return 1
    end
  end
  preserve_on_superseded()
  return 0
end
local same_outage_late_ack = (old_outage_id ~= '' and new_outage_id == old_outage_id
                              and expected_tok ~= '__UNOBSERVED__' and old_tok ~= expected_tok)
local diff_outage_same_fp = (old_outage_id ~= '' and new_outage_id ~= old_outage_id
                             and old_fp ~= '' and new_fp == old_fp)

if new_active == 1 and old_active == 1 and old_acked == 1
   and (same_outage_late_ack or diff_outage_same_fp) then
  local ok_n, nxt = pcall(cjson.decode, payload)
  if ok_n and type(nxt) == 'table' then
    local merged = cur
    merged.active_outage = true
    merged.fail_acknowledged = true
    if type(merged.outage_id) ~= 'string' or merged.outage_id == '' then
      if type(nxt.outage_id) == 'string' and nxt.outage_id ~= '' then
        merged.outage_id = nxt.outage_id
      end
    end
    if type(merged.outage_opened_at) ~= 'string' or merged.outage_opened_at == '' then
      if type(nxt.outage_opened_at) == 'string' and nxt.outage_opened_at ~= '' then
        merged.outage_opened_at = nxt.outage_opened_at
      end
    end
    if type(merged.outage_category) ~= 'string' or merged.outage_category == '' then
      if type(nxt.outage_category) == 'string' and nxt.outage_category ~= '' then
        merged.outage_category = nxt.outage_category
      end
    end
    if type(merged.outage_fingerprint) ~= 'string' or merged.outage_fingerprint == '' then
      if type(nxt.outage_fingerprint) == 'string' and nxt.outage_fingerprint ~= '' then
        merged.outage_fingerprint = nxt.outage_fingerprint
      end
    end
    if type(nxt.alert_category) == 'string' and nxt.alert_category ~= '' and new_ms >= old_ms then
      merged.alert_category = nxt.alert_category
      merged.alert_reason = nxt.alert_reason
      if type(nxt.alert_sources) == 'table' then
        merged.alert_sources = nxt.alert_sources
      end
    end
    merged.fail_attempts = math.max(tonumber(cur.fail_attempts) or 0, tonumber(nxt.fail_attempts) or 0)
    merged.fail_retry_epoch = math.max(old_epoch, tonumber(nxt.fail_retry_epoch) or 0)
    if type(nxt.state_updated_at) == 'string' and nxt.state_updated_at ~= '' then
      merged.state_updated_at = nxt.state_updated_at
    end
    if type(nxt.state_updated_at_ms) == 'number' then
      merged.state_updated_at_ms = nxt.state_updated_at_ms
    end
    if type(nxt.state_token) == 'string' and nxt.state_token ~= '' then
      merged.state_token = nxt.state_token
    end
    if type(nxt.monitor_instance_id) == 'string' and nxt.monitor_instance_id ~= '' then
      merged.monitor_instance_id = nxt.monitor_instance_id
    end
    local rec = max_iso(cur.recovery_after, nxt.recovery_after)
    if rec ~= nil then
      merged.recovery_after = rec
    end
    local seen = merge_cur_and_nxt_seen(cur.seen_failure_ids, nxt.seen_failure_ids)
    if seen ~= nil then
      merged.seen_failure_ids = seen
    end
    local merged_sources = (type(cur.sources) == 'table') and cur.sources or {}
    if type(nxt.sources) == 'table' then
      for src, inc_src in pairs(nxt.sources) do
        if type(inc_src) == 'table' then
          local cur_src = (type(merged_sources[src]) == 'table') and merged_sources[src] or {}
          local old_lf = cur_src.last_failure_at
          local old_rr = cur_src.receipt_recovery_after
          local old_rw = cur_src.last_receipt_window_end
          local old_rfl = cur_src.rejected_future_live_at
          local old_rfr = cur_src.rejected_future_receipt_at
          local old_oe = cur_src.last_observed_failure_end
          local old_oi = cur_src.last_observed_failure_id
          local old_ow = cur_src.observed_failure_windows
          local old_sw = cur_src.observed_severe_windows
          for k, v in pairs(inc_src) do
            cur_src[k] = v
          end
          cur_src.last_failure_at = max_iso(old_lf, inc_src.last_failure_at)
          cur_src.receipt_recovery_after = max_iso(old_rr, inc_src.receipt_recovery_after)
          cur_src.last_receipt_window_end = max_iso(old_rw, inc_src.last_receipt_window_end)
          cur_src.rejected_future_live_at = max_iso(old_rfl, inc_src.rejected_future_live_at)
          cur_src.rejected_future_receipt_at = max_iso(old_rfr, inc_src.rejected_future_receipt_at)
          local merged_ow = merge_cur_and_nxt_windows(src, old_ow, inc_src.observed_failure_windows)
          if merged_ow ~= nil then
            cur_src.observed_failure_windows = merged_ow
          end
          local merged_sw = merge_observed_windows(old_sw, inc_src.observed_severe_windows)
          if merged_sw ~= nil then
            cur_src.observed_severe_windows = merged_sw
          end
          local ok_old = iso_key(old_oe)
          local ok_inc = iso_key(inc_src.last_observed_failure_end)
          if ok_old ~= nil and (ok_inc == nil or ok_old > ok_inc) then
            cur_src.last_observed_failure_end = old_oe
            if type(old_oi) == 'string' and old_oi ~= '' then
              cur_src.last_observed_failure_id = old_oi
            end
          elseif ok_inc ~= nil then
            cur_src.last_observed_failure_end = inc_src.last_observed_failure_end
            if type(inc_src.last_observed_failure_id) == 'string' and inc_src.last_observed_failure_id ~= '' then
              cur_src.last_observed_failure_id = inc_src.last_observed_failure_id
            elseif type(old_oi) == 'string' and old_oi ~= '' then
              cur_src.last_observed_failure_id = old_oi
            end
          elseif (type(cur_src.last_observed_failure_id) ~= 'string' or cur_src.last_observed_failure_id == '')
                 and type(old_oi) == 'string' and old_oi ~= '' then
            cur_src.last_observed_failure_id = old_oi
          end
          merged_sources[src] = cur_src
        end
      end
    end
    if next(merged_sources) ~= nil or type(cur.sources) == 'table' then
      merged.sources = merged_sources
    end
    redis.call('SET', KEYS[1], cjson.encode(merged), 'EX', ttl_s)
  end
  return 3
end
if new_active == 1 and new_acked == 1 then
  if old_active == 0 then
    return 2
  end
  if old_acked == 0 and old_tok ~= expected_tok then
    return 2
  end
  if old_outage_id ~= '' and new_outage_id ~= old_outage_id then
    return 2
  end
end
if old_active == 1 and new_active == 1
   and expected_tok ~= '__UNOBSERVED__' and old_tok ~= expected_tok then
  local ok_d, nxt_d = pcall(cjson.decode, payload)
  if ok_d and type(nxt_d) == 'table'
     and is_confirmed_stop_category(cur.outage_category)
     and is_non_stop_warning_category(nxt_d.outage_category) then
    preserve_on_superseded()
    return 0
  end
end
if new_ms == old_ms then
  local same_ms_escalation = false
  if old_active == 1 and new_active == 1 and new_acked == 0 then
    local ok_e, nxt_e = pcall(cjson.decode, payload)
    if ok_e and type(nxt_e) == 'table' then
      same_ms_escalation = is_escalation_over_warning(cur.outage_category, nxt_e.outage_category)
    end
  end
  if not (old_active == 0 and new_active == 1 and new_acked == 0) and not same_ms_escalation then
    if new_active == 0 and (expected_tok == '__UNOBSERVED__' or old_tok ~= expected_tok) then
      preserve_on_superseded()
      return 0
    end
    if expected_tok ~= '__UNOBSERVED__' and old_tok ~= expected_tok then
      preserve_on_superseded()
      return 0
    end
  end
end

if old_active == 1 and new_active == 1 then
  local ok_n, nxt = pcall(cjson.decode, payload)
  if ok_n and type(nxt) == 'table' then
    local best_ts = max_iso(cur.state_updated_at, nxt.state_updated_at)
    if best_ts ~= nil then
      nxt.state_updated_at = best_ts
    end
    ratchet_evidence(nxt, cur, true)
    local seen = merge_cur_and_nxt_seen(cur.seen_failure_ids, nxt.seen_failure_ids)
    if seen ~= nil then
      nxt.seen_failure_ids = seen
    end
    redis.call('SET', KEYS[1], cjson.encode(nxt), 'EX', ttl_s)
    return 1
  end
end

if (type(cur.seen_failure_ids) == 'table' and #cur.seen_failure_ids > 0) or type(cur.sources) == 'table' then
  local ok_n, nxt = pcall(cjson.decode, payload)
  if ok_n and type(nxt) == 'table' then
    local seen = merge_cur_and_nxt_seen(cur.seen_failure_ids, nxt.seen_failure_ids)
    if seen ~= nil then
      nxt.seen_failure_ids = seen
    end
    merge_observed_watermarks(nxt, cur, true)
    redis.call('SET', KEYS[1], cjson.encode(nxt), 'EX', ttl_s)
    return 1
  end
end

redis.call('SET', KEYS[1], payload, 'EX', ttl_s)
return 1
"""


def _state_timestamp_ms(dt: datetime) -> int:
    return int(round(dt.timestamp() * 1000.0))


def _read_monitor_state_raw(redis_client: Any) -> Any:
    if hasattr(redis_client, "get"):
        return redis_client.get(MONITOR_STATE_REDIS_KEY)
    vals = redis_client.mget([MONITOR_STATE_REDIS_KEY])
    return vals[0] if vals else None


def _is_state_superseded(
    existing: dict[str, Any],
    new_ms: int,
    new_active: bool,
    expected_token: str = "__UNOBSERVED__",
    new_epoch: int = 0,
    new_acked: bool = False,
    new_category: Optional[str] = None,
) -> bool:
    """Pure mirror of ``_MONITOR_STATE_ATOMIC_SET_LUA``."""
    old_epoch = _nonneg_int(existing.get("fail_retry_epoch")) or 0
    if new_epoch < old_epoch:
        return True
    raw_old_ms = existing.get("state_updated_at_ms")
    if isinstance(raw_old_ms, (int, float)) and not isinstance(raw_old_ms, bool):
        old_ms = int(raw_old_ms)
    else:
        parsed = _parse_iso_dt(existing.get("state_updated_at"))
        old_ms = _state_timestamp_ms(parsed) if parsed is not None else 0
    old_active = existing.get("active_outage") is True
    old_tok = str(existing.get("state_token") or "")
    if old_active and not new_active and (expected_token == "__UNOBSERVED__" or old_tok != expected_token):
        return True
    if new_ms < old_ms:
        return True
    if (
        old_active
        and new_active
        and expected_token != "__UNOBSERVED__"
        and old_tok != expected_token
        and existing.get("outage_category") in _ESCALATION_OVER_PREVIEW_ERRORS
        and new_category in _NON_STOP_WARNING_CATEGORIES
    ):
        return True
    if new_ms == old_ms:
        old_cat = existing.get("outage_category")
        same_ms_escalation = (
            old_active
            and new_active
            and not new_acked
            and old_cat in _NON_STOP_WARNING_CATEGORIES
            and new_category in _ESCALATION_OVER_PREVIEW_ERRORS
        )
        if not (not old_active and new_active and not new_acked) and not same_ms_escalation:
            if not new_active and (expected_token == "__UNOBSERVED__" or old_tok != expected_token):
                return True
            if expected_token != "__UNOBSERVED__" and old_tok != expected_token:
                return True
    return False


def _healthy_clears_active_outage(existing: dict[str, Any], incoming: dict[str, Any]) -> bool:
    """True iff healthy ``incoming`` clears every per-source failure/recovery floor in ``existing``."""
    global_floor = _max_iso_str(existing.get("outage_opened_at"), existing.get("recovery_after"))
    has_floor = _parse_iso_dt(global_floor) is not None
    old_sources = existing.get("sources") if isinstance(existing.get("sources"), dict) else {}
    inc_sources = incoming.get("sources") if isinstance(incoming.get("sources"), dict) else {}
    for c_src in old_sources.values():
        if isinstance(c_src, dict) and (
            _parse_iso_dt(c_src.get("last_failure_at")) is not None
            or _parse_iso_dt(c_src.get("receipt_recovery_after")) is not None
            or _parse_iso_dt(c_src.get("rejected_future_live_at")) is not None
            or _parse_iso_dt(c_src.get("rejected_future_receipt_at")) is not None
        ):
            has_floor = True
    if not has_floor:
        return True
    for src in set(old_sources.keys()) | set(inc_sources.keys()):
        c_src = old_sources.get(src) if isinstance(old_sources.get(src), dict) else None
        src_floor_raw = _max_iso_str(
            _max_iso_str(global_floor, c_src.get("last_failure_at") if c_src is not None else None),
            c_src.get("receipt_recovery_after") if c_src is not None else None,
        )
        src_floor = _parse_iso_dt(src_floor_raw)
        rfl_dt = _parse_iso_dt(c_src.get("rejected_future_live_at")) if c_src is not None else None
        rfr_dt = _parse_iso_dt(c_src.get("rejected_future_receipt_at")) if c_src is not None else None
        if src_floor is None and rfl_dt is None and rfr_dt is None:
            continue
        n_src = inc_sources.get(src) if isinstance(inc_sources.get(src), dict) else None
        if n_src is None:
            return False
        src_own_floor = c_src is not None and (
            _parse_iso_dt(c_src.get("last_failure_at")) is not None
            or _parse_iso_dt(c_src.get("receipt_recovery_after")) is not None
        )
        if (
            existing.get("outage_category") in _QUIET_IDLE_CLEARABLE_CATEGORIES
            and not (c_src is not None and c_src.get("active_silence_failed") is True)
            and not src_own_floor
            and rfl_dt is None
            and rfr_dt is None
            and n_src.get("quiet_idle_ok") is True
        ):
            continue
        ws = _parse_iso_dt(n_src.get("clean_window_start"))
        pa = _parse_iso_dt(n_src.get("clean_published_at"))
        if src_floor is not None and (ws is None or pa is None or ws < src_floor or pa <= src_floor):
            return False
        if rfl_dt is not None and (pa is None or pa <= rfl_dt):
            return False
        if rfr_dt is not None and (ws is None or ws < rfr_dt):
            return False
    return True


def _healthy_proves_post_outage(existing: dict[str, Any], incoming: dict[str, Any]) -> bool:
    """True iff healthy ``existing`` has receipt & publish floors proving post-``incoming`` recovery."""
    candidates: list[datetime] = []
    for key in ("outage_opened_at", "recovery_after", "state_updated_at"):
        dt = _parse_iso_dt(incoming.get(key))
        if dt is not None:
            candidates.append(dt)
    inc_sources = incoming.get("sources")
    if isinstance(inc_sources, dict):
        for s_val in inc_sources.values():
            if isinstance(s_val, dict):
                dt = _parse_iso_dt(s_val.get("last_failure_at"))
                if dt is not None:
                    candidates.append(dt)
    if not candidates:
        return True
    req_floor = max(candidates)
    rf = _parse_iso_dt(existing.get("clean_recovery_floor"))
    pf = _parse_iso_dt(existing.get("clean_published_floor"))
    if rf is None or pf is None:
        return False
    return rf >= req_floor and pf > req_floor


def _max_iso_str(a: Any, b: Any) -> Optional[str]:
    dt_a = _parse_iso_dt(a)
    dt_b = _parse_iso_dt(b)
    if dt_a is not None and dt_b is not None:
        return b if dt_b > dt_a else a
    if dt_a is not None:
        return a
    if dt_b is not None:
        return b
    if isinstance(a, str) and a:
        return a
    if isinstance(b, str) and b:
        return b
    return None


def _merge_seen_failure_ids(*lists: Any) -> list[str]:
    """Append unseen non-empty failure IDs preserving existing order, capped at ``_SEEN_FAILURE_IDS_MAX``."""
    merged: list[str] = []
    seen: set[str] = set()
    for seq in lists:
        if not isinstance(seq, (list, tuple)):
            continue
        for item in seq:
            if not isinstance(item, str) or not item or item in seen:
                continue
            seen.add(item)
            merged.append(item)
    if len(merged) > _SEEN_FAILURE_IDS_MAX:
        merged = merged[-_SEEN_FAILURE_IDS_MAX:]
    return merged


def _merge_cur_and_nxt_seen(
    cur_seen: Any,
    nxt_seen: Any,
    incoming_seen_ids: Optional[list[str]] = None,
) -> list[str]:
    if incoming_seen_ids is not None and isinstance(cur_seen, (list, tuple)) and len(cur_seen) > 0:
        return _merge_seen_failure_ids(cur_seen, incoming_seen_ids)
    return _merge_seen_failure_ids(cur_seen, nxt_seen)


def _merge_window_end_ids(first: Any, second: Any = None) -> list[str]:
    """Append-only deduplicated boundary failure IDs capped at ``_OBSERVED_WINDOW_END_IDS_MAX``."""
    out: list[str] = []
    seen: set[str] = set()
    for seq in (first, second):
        if not isinstance(seq, (list, tuple)):
            continue
        for item in seq:
            if isinstance(item, str) and item and item not in seen:
                seen.add(item)
                out.append(item)
    if len(out) > _OBSERVED_WINDOW_END_IDS_MAX:
        out = out[-_OBSERVED_WINDOW_END_IDS_MAX:]
    return out


def _merge_observed_failure_windows(*window_lists: Any) -> list[list[Any]]:
    """Coalesce valid ``[start_iso, end_iso[, end_ids]]`` intervals, capped at ``_OBSERVED_FAILURE_WINDOWS_MAX``."""
    parsed: list[tuple[datetime, datetime, str, str, list[str], int, int]] = []
    ord_idx = 0
    for rank, seq in enumerate(window_lists):
        if not isinstance(seq, (list, tuple)):
            continue
        for iv in seq:
            if not isinstance(iv, (list, tuple)) or len(iv) < 2:
                continue
            s_raw, e_raw = iv[0], iv[1]
            if not isinstance(s_raw, str) or not isinstance(e_raw, str):
                continue
            s_dt = _parse_iso_dt(s_raw)
            e_dt = _parse_iso_dt(e_raw)
            if s_dt is None or e_dt is None or s_dt > e_dt:
                continue
            end_ids = _merge_window_end_ids(iv[2]) if len(iv) >= 3 else []
            parsed.append((s_dt, e_dt, s_raw, e_raw, end_ids, rank, ord_idx))
            ord_idx += 1
    if not parsed:
        return []
    parsed.sort(key=lambda item: (item[0], item[1], item[5], item[6]))
    coalesced: list[tuple[datetime, datetime, str, str, list[str], int]] = [
        (parsed[0][0], parsed[0][1], parsed[0][2], parsed[0][3], list(parsed[0][4]), parsed[0][5])
    ]
    for s_dt, e_dt, s_raw, e_raw, end_ids, rank, _ in parsed[1:]:
        last_s_dt, last_e_dt, last_s_raw, last_e_raw, last_ids, last_rank = coalesced[-1]
        if s_dt <= last_e_dt:
            if e_dt > last_e_dt:
                coalesced[-1] = (last_s_dt, e_dt, last_s_raw, e_raw, list(end_ids), rank)
            elif e_dt == last_e_dt:
                if rank < last_rank:
                    merged_ids = _merge_window_end_ids(end_ids, last_ids)
                    new_rank = rank
                else:
                    merged_ids = _merge_window_end_ids(last_ids, end_ids)
                    new_rank = last_rank
                coalesced[-1] = (last_s_dt, last_e_dt, last_s_raw, last_e_raw, merged_ids, new_rank)
        else:
            coalesced.append((s_dt, e_dt, s_raw, e_raw, list(end_ids), rank))
    if len(coalesced) > _OBSERVED_FAILURE_WINDOWS_MAX:
        coalesced = coalesced[-_OBSERVED_FAILURE_WINDOWS_MAX:]
    out: list[list[Any]] = []
    for _, _, s_raw, e_raw, end_ids, _ in coalesced:
        if end_ids:
            out.append([s_raw, e_raw, end_ids])
        else:
            out.append([s_raw, e_raw])
    return out


def _merge_cur_and_nxt_windows(
    src: str,
    cur_wins: Any,
    nxt_wins: Any,
    incoming_windows: Optional[dict[str, list[list[Any]]]] = None,
) -> list[list[Any]]:
    if incoming_windows is not None and isinstance(cur_wins, (list, tuple)) and len(cur_wins) > 0:
        return _merge_observed_failure_windows(cur_wins, incoming_windows.get(src))
    return _merge_observed_failure_windows(cur_wins, nxt_wins)


def _merge_observed_watermarks(
    target: dict[str, Any],
    donor: dict[str, Any],
    *,
    incoming_windows: Optional[dict[str, list[list[Any]]]] = None,
    cur_is_donor: bool = False,
) -> dict[str, Any]:
    """Monotonically merge per-source observed failure watermark, ID, and coalesced intervals."""
    donor_sources = donor.get("sources")
    if not isinstance(donor_sources, dict):
        return target
    raw_t_sources = target.get("sources")
    t_sources: dict[str, Any] = (
        {k: dict(v) if isinstance(v, dict) else v for k, v in raw_t_sources.items()}
        if isinstance(raw_t_sources, dict)
        else {}
    )
    changed = False
    for src, d_src in donor_sources.items():
        if not isinstance(d_src, dict):
            continue
        d_end = d_src.get("last_observed_failure_end")
        d_id = d_src.get("last_observed_failure_id")
        d_wins = d_src.get("observed_failure_windows")
        d_swins = d_src.get("observed_severe_windows")
        has_d_end = isinstance(d_end, str) and bool(d_end)
        has_d_id = isinstance(d_id, str) and bool(d_id)
        has_d_wins = isinstance(d_wins, list) and bool(d_wins)
        has_d_swins = isinstance(d_swins, list) and bool(d_swins)
        if not (has_d_end or has_d_id or has_d_wins or has_d_swins):
            continue
        t_src = dict(t_sources.get(src)) if isinstance(t_sources.get(src), dict) else {}
        t_end_dt = _parse_iso_dt(t_src.get("last_observed_failure_end"))
        d_end_dt = _parse_iso_dt(d_end)
        t_id = str(t_src.get("last_observed_failure_id") or "")
        if d_end_dt is not None and (t_end_dt is None or d_end_dt > t_end_dt):
            t_src["last_observed_failure_end"] = d_end
            if has_d_id:
                t_src["last_observed_failure_id"] = d_id
        elif d_end_dt is not None and t_end_dt is not None and d_end_dt == t_end_dt and not t_id and has_d_id:
            t_src["last_observed_failure_id"] = d_id
        elif d_end_dt is None and t_end_dt is None and not t_id and has_d_id:
            t_src["last_observed_failure_id"] = d_id
        if cur_is_donor:
            merged_wins = _merge_cur_and_nxt_windows(
                src,
                d_wins,
                t_src.get("observed_failure_windows"),
                incoming_windows,
            )
            merged_swins = _merge_observed_failure_windows(d_swins, t_src.get("observed_severe_windows"))
        else:
            merged_wins = _merge_cur_and_nxt_windows(
                src,
                t_src.get("observed_failure_windows"),
                d_wins,
                incoming_windows,
            )
            merged_swins = _merge_observed_failure_windows(t_src.get("observed_severe_windows"), d_swins)
        if merged_wins:
            t_src["observed_failure_windows"] = merged_wins
        if merged_swins:
            t_src["observed_severe_windows"] = merged_swins
        t_sources[src] = t_src
        changed = True
    if changed or isinstance(raw_t_sources, dict):
        result = dict(target)
        result["sources"] = t_sources
        return result
    return target


def _ratchet_active_outage_evidence(
    target: dict[str, Any],
    donor: dict[str, Any],
    *,
    incoming_seen_ids: Optional[list[str]] = None,
    incoming_windows: Optional[dict[str, list[list[Any]]]] = None,
    cur_is_donor: bool = False,
) -> dict[str, Any]:
    """Monotonically advance recovery_after and per-source failure/receipt timestamps only."""
    result = _merge_observed_watermarks(
        target,
        donor,
        incoming_windows=incoming_windows,
        cur_is_donor=cur_is_donor,
    )
    if cur_is_donor:
        merged_seen = _merge_cur_and_nxt_seen(
            donor.get("seen_failure_ids"),
            result.get("seen_failure_ids"),
            incoming_seen_ids,
        )
    else:
        merged_seen = _merge_cur_and_nxt_seen(
            result.get("seen_failure_ids"),
            donor.get("seen_failure_ids"),
            incoming_seen_ids,
        )
    if merged_seen:
        result["seen_failure_ids"] = merged_seen
    rec = _max_iso_str(result.get("recovery_after"), donor.get("recovery_after"))
    if rec is not None:
        result["recovery_after"] = rec

    donor_sources = donor.get("sources")
    if isinstance(donor_sources, dict):
        raw_t_sources = result.get("sources")
        t_sources: dict[str, Any] = (
            {k: dict(v) if isinstance(v, dict) else v for k, v in raw_t_sources.items()}
            if isinstance(raw_t_sources, dict)
            else {}
        )
        changed = False
        for src, d_src in donor_sources.items():
            if not isinstance(d_src, dict):
                continue
            d_lf = d_src.get("last_failure_at")
            d_rr = d_src.get("receipt_recovery_after")
            d_rw = d_src.get("last_receipt_window_end")
            d_rfl = d_src.get("rejected_future_live_at")
            d_rfr = d_src.get("rejected_future_receipt_at")
            if (
                (isinstance(d_lf, str) and d_lf)
                or (isinstance(d_rr, str) and d_rr)
                or (isinstance(d_rw, str) and d_rw)
                or (isinstance(d_rfl, str) and d_rfl)
                or (isinstance(d_rfr, str) and d_rfr)
            ):
                t_src = dict(t_sources.get(src)) if isinstance(t_sources.get(src), dict) else {}
                best_lf = _max_iso_str(t_src.get("last_failure_at"), d_lf)
                if best_lf is not None:
                    t_src["last_failure_at"] = best_lf
                best_rr = _max_iso_str(t_src.get("receipt_recovery_after"), d_rr)
                if best_rr is not None:
                    t_src["receipt_recovery_after"] = best_rr
                best_rw = _max_iso_str(t_src.get("last_receipt_window_end"), d_rw)
                if best_rw is not None:
                    t_src["last_receipt_window_end"] = best_rw
                best_rfl = _max_iso_str(t_src.get("rejected_future_live_at"), d_rfl)
                if best_rfl is not None:
                    t_src["rejected_future_live_at"] = best_rfl
                best_rfr = _max_iso_str(t_src.get("rejected_future_receipt_at"), d_rfr)
                if best_rfr is not None:
                    t_src["rejected_future_receipt_at"] = best_rfr
                t_sources[src] = t_src
                changed = True
        if changed or isinstance(raw_t_sources, dict):
            result["sources"] = t_sources
    return result


def _merge_acked_outage_state(
    existing: dict[str, Any],
    incoming: dict[str, Any],
    *,
    incoming_seen_ids: Optional[list[str]] = None,
    incoming_windows: Optional[dict[str, list[list[Any]]]] = None,
) -> dict[str, Any]:
    """Merge newer outage evidence into an already-acknowledged outage without dropping ack."""
    merged = dict(existing)
    merged["active_outage"] = True
    merged["fail_acknowledged"] = True
    merged["outage_id"] = existing.get("outage_id") or incoming.get("outage_id")
    merged["outage_opened_at"] = existing.get("outage_opened_at") or incoming.get("outage_opened_at")
    merged["outage_category"] = existing.get("outage_category") or incoming.get("outage_category")
    merged["outage_fingerprint"] = existing.get("outage_fingerprint") or incoming.get("outage_fingerprint")
    inc_ms = _nonneg_int(incoming.get("state_updated_at_ms")) or 0
    old_ms = _nonneg_int(existing.get("state_updated_at_ms")) or 0
    if isinstance(incoming.get("alert_category"), str) and incoming.get("alert_category") and inc_ms >= old_ms:
        merged["alert_category"] = incoming.get("alert_category")
        merged["alert_reason"] = incoming.get("alert_reason")
        if isinstance(incoming.get("alert_sources"), list):
            merged["alert_sources"] = list(incoming.get("alert_sources"))
    merged["fail_attempts"] = max(
        _nonneg_int(existing.get("fail_attempts")) or 0,
        _nonneg_int(incoming.get("fail_attempts")) or 0,
    )
    merged["fail_retry_epoch"] = max(
        _nonneg_int(existing.get("fail_retry_epoch")) or 0,
        _nonneg_int(incoming.get("fail_retry_epoch")) or 0,
    )
    merged["state_updated_at"] = incoming.get("state_updated_at") or existing.get("state_updated_at")
    merged["state_updated_at_ms"] = incoming.get("state_updated_at_ms", existing.get("state_updated_at_ms"))
    merged["state_token"] = incoming.get("state_token") or existing.get("state_token")
    merged["monitor_instance_id"] = incoming.get("monitor_instance_id") or existing.get("monitor_instance_id")
    rec = _max_iso_str(existing.get("recovery_after"), incoming.get("recovery_after"))
    if rec is not None:
        merged["recovery_after"] = rec
    merged_seen = _merge_cur_and_nxt_seen(
        existing.get("seen_failure_ids"),
        incoming.get("seen_failure_ids"),
        incoming_seen_ids,
    )
    if merged_seen:
        merged["seen_failure_ids"] = merged_seen

    old_sources = existing.get("sources") if isinstance(existing.get("sources"), dict) else {}
    inc_sources = incoming.get("sources") if isinstance(incoming.get("sources"), dict) else {}
    merged_sources: dict[str, Any] = {}
    for src, src_val in old_sources.items():
        merged_sources[src] = dict(src_val) if isinstance(src_val, dict) else src_val
    for src, inc_src in inc_sources.items():
        if not isinstance(inc_src, dict):
            continue
        cur_src = dict(merged_sources.get(src)) if isinstance(merged_sources.get(src), dict) else {}
        old_lf = cur_src.get("last_failure_at")
        old_rr = cur_src.get("receipt_recovery_after")
        old_rw = cur_src.get("last_receipt_window_end")
        old_rfl = cur_src.get("rejected_future_live_at")
        old_rfr = cur_src.get("rejected_future_receipt_at")
        old_llba = cur_src.get("last_live_blend_at")
        old_asf = cur_src.get("active_silence_failed") is True
        old_oe = cur_src.get("last_observed_failure_end")
        old_oi = str(cur_src.get("last_observed_failure_id") or "")
        old_ow = cur_src.get("observed_failure_windows")
        cur_src.update(inc_src)
        best_lf = _max_iso_str(old_lf, inc_src.get("last_failure_at"))
        if best_lf is not None:
            cur_src["last_failure_at"] = best_lf
        else:
            cur_src.pop("last_failure_at", None)
        best_rr = _max_iso_str(old_rr, inc_src.get("receipt_recovery_after"))
        if best_rr is not None:
            cur_src["receipt_recovery_after"] = best_rr
        else:
            cur_src.pop("receipt_recovery_after", None)
        best_rw = _max_iso_str(old_rw, inc_src.get("last_receipt_window_end"))
        if best_rw is not None:
            cur_src["last_receipt_window_end"] = best_rw
        else:
            cur_src.pop("last_receipt_window_end", None)
        best_rfl = _max_iso_str(old_rfl, inc_src.get("rejected_future_live_at"))
        if best_rfl is not None:
            cur_src["rejected_future_live_at"] = best_rfl
        else:
            cur_src.pop("rejected_future_live_at", None)
        best_rfr = _max_iso_str(old_rfr, inc_src.get("rejected_future_receipt_at"))
        if best_rfr is not None:
            cur_src["rejected_future_receipt_at"] = best_rfr
        else:
            cur_src.pop("rejected_future_receipt_at", None)
        best_llba = _max_iso_str(old_llba, inc_src.get("last_live_blend_at"))
        if best_llba is not None:
            cur_src["last_live_blend_at"] = best_llba
        else:
            cur_src.pop("last_live_blend_at", None)
        if old_asf or inc_src.get("active_silence_failed") is True:
            cur_src["active_silence_failed"] = True
        merged_ow = _merge_cur_and_nxt_windows(
            src,
            old_ow,
            inc_src.get("observed_failure_windows"),
            incoming_windows,
        )
        if merged_ow:
            cur_src["observed_failure_windows"] = merged_ow
        merged_sw = _merge_observed_failure_windows(
            cur_src.get("observed_severe_windows"),
            inc_src.get("observed_severe_windows"),
        )
        if merged_sw:
            cur_src["observed_severe_windows"] = merged_sw
        ok_old = _parse_iso_dt(old_oe)
        ok_inc = _parse_iso_dt(inc_src.get("last_observed_failure_end"))
        inc_oi = str(inc_src.get("last_observed_failure_id") or "")
        if ok_old is not None and (ok_inc is None or ok_old > ok_inc):
            cur_src["last_observed_failure_end"] = old_oe
            if old_oi:
                cur_src["last_observed_failure_id"] = old_oi
        elif ok_inc is not None:
            cur_src["last_observed_failure_end"] = inc_src.get("last_observed_failure_end")
            if inc_oi:
                cur_src["last_observed_failure_id"] = inc_oi
            elif old_oi:
                cur_src["last_observed_failure_id"] = old_oi
        elif not str(cur_src.get("last_observed_failure_id") or "") and old_oi:
            cur_src["last_observed_failure_id"] = old_oi
        merged_sources[src] = cur_src
    if merged_sources or isinstance(existing.get("sources"), dict):
        merged["sources"] = merged_sources
    return merged


def _persist_monitor_state_monotonic(
    redis_client: Any,
    next_state: dict[str, Any],
    now_dt: datetime,
    *,
    expected_token: str = "__UNOBSERVED__",
    new_failure_ids: Optional[list[str]] = None,
    new_observed_windows: Optional[dict[str, list[list[Any]]]] = None,
) -> tuple[str, str]:
    """Persist ``next_state`` only if it does not regress ``MONITOR_STATE_REDIS_KEY``.

    Returns ``(status, written_token)`` where status is ``"written"``,
    ``"superseded"``, or ``"error"``.
    """
    new_ms = _state_timestamp_ms(now_dt)
    new_active = next_state.get("active_outage") is True
    new_acked = next_state.get("fail_acknowledged") is True
    new_epoch = _nonneg_int(next_state.get("fail_retry_epoch")) or 0
    new_outage_id = str(next_state.get("outage_id") or "")
    new_fp = str(next_state.get("outage_fingerprint") or "")
    written_token = uuid.uuid4().hex
    next_state["state_updated_at"] = now_dt.isoformat()
    next_state["state_updated_at_ms"] = new_ms
    next_state["state_token"] = written_token
    next_state["fail_retry_epoch"] = new_epoch
    payload = json.dumps(next_state)

    if hasattr(redis_client, "eval"):
        try:
            res = redis_client.eval(
                _MONITOR_STATE_ATOMIC_SET_LUA,
                1,
                MONITOR_STATE_REDIS_KEY,
                payload,
                MONITOR_STATE_REDIS_TTL_S,
                new_ms,
                1 if new_active else 0,
                expected_token,
                new_epoch,
                1 if new_acked else 0,
                new_outage_id,
                new_fp,
                json.dumps(new_failure_ids) if new_failure_ids is not None else "",
                json.dumps(new_observed_windows) if new_observed_windows is not None else "",
            )
            res_code = int(res)
            if res_code == 1:
                return ("written", written_token)
            if res_code == 2:
                return ("needs_fresh_fail", "")
            if res_code == 3:
                return ("already_acked", "")
            return ("superseded", "")
        except Exception:
            logger.debug("dnpl_alert_monitor atomic state persist failed", exc_info=True)
            return ("error", "")

    with _LOCAL_STATE_CAS_LOCK:
        try:
            raw = _read_monitor_state_raw(redis_client)
        except Exception:
            logger.debug("dnpl_alert_monitor state pre-read failed", exc_info=True)
            if not new_active:
                return ("error", "")
            try:
                redis_client.set(
                    MONITOR_STATE_REDIS_KEY,
                    payload,
                    ex=MONITOR_STATE_REDIS_TTL_S,
                )
                return ("written", written_token)
            except Exception:
                logger.debug("dnpl_alert_monitor state persist failed", exc_info=True)
                return ("error", "")

        existing = _decode_json_dict(raw)
        if existing is not None:
            old_epoch = _nonneg_int(existing.get("fail_retry_epoch")) or 0
            raw_old_ms = existing.get("state_updated_at_ms")
            if isinstance(raw_old_ms, (int, float)) and not isinstance(raw_old_ms, bool):
                old_ms = int(raw_old_ms)
            else:
                parsed = _parse_iso_dt(existing.get("state_updated_at"))
                old_ms = _state_timestamp_ms(parsed) if parsed is not None else 0
            old_active = existing.get("active_outage") is True
            old_acked = existing.get("fail_acknowledged") is True
            old_outage_id = str(existing.get("outage_id") or "")
            old_fp = str(existing.get("outage_fingerprint") or "")
            old_tok = str(existing.get("state_token") or "")
            if new_epoch >= old_epoch and old_active and not new_active:
                if (
                    expected_token == "__UNOBSERVED__"
                    or old_tok != expected_token
                    or not _healthy_clears_active_outage(existing, next_state)
                ):
                    return ("superseded", "")
            same_outage_late_ack = (
                bool(old_outage_id)
                and new_outage_id == old_outage_id
                and expected_token != "__UNOBSERVED__"
                and old_tok != expected_token
            )
            diff_outage_same_fp = (
                bool(old_outage_id)
                and new_outage_id != old_outage_id
                and bool(old_fp)
                and new_fp == old_fp
            )
            if (
                new_epoch >= old_epoch
                and new_ms >= old_ms
                and new_active
                and old_active
                and old_acked
                and (same_outage_late_ack or diff_outage_same_fp)
            ):
                merged = _merge_acked_outage_state(
                    existing,
                    next_state,
                    incoming_seen_ids=new_failure_ids,
                    incoming_windows=new_observed_windows,
                )
                try:
                    redis_client.set(
                        MONITOR_STATE_REDIS_KEY,
                        json.dumps(merged),
                        ex=MONITOR_STATE_REDIS_TTL_S,
                    )
                except Exception:
                    logger.debug("dnpl_alert_monitor merged ack state persist failed", exc_info=True)
                    return ("error", "")
                return ("already_acked", "")
            if new_epoch >= old_epoch and new_ms >= old_ms and new_active and new_acked:
                if not old_active:
                    return ("needs_fresh_fail", "")
                if not old_acked and old_tok != expected_token:
                    return ("needs_fresh_fail", "")
                if old_outage_id and new_outage_id != old_outage_id:
                    return ("needs_fresh_fail", "")
            if new_ms < old_ms:
                if (
                    new_epoch >= old_epoch
                    and not old_active
                    and new_active
                    and not _healthy_proves_post_outage(existing, next_state)
                ):
                    if new_acked:
                        return ("needs_fresh_fail", "")
                    accepted = dict(next_state)
                    accepted["state_updated_at_ms"] = max(old_ms, new_ms)
                    best_ts = _max_iso_str(existing.get("state_updated_at"), accepted.get("state_updated_at"))
                    if best_ts is not None:
                        accepted["state_updated_at"] = best_ts
                    merged_seen = _merge_cur_and_nxt_seen(
                        existing.get("seen_failure_ids"),
                        accepted.get("seen_failure_ids"),
                        new_failure_ids,
                    )
                    if merged_seen:
                        accepted["seen_failure_ids"] = merged_seen
                    try:
                        redis_client.set(
                            MONITOR_STATE_REDIS_KEY,
                            json.dumps(accepted),
                            ex=MONITOR_STATE_REDIS_TTL_S,
                        )
                        return ("written", written_token)
                    except Exception:
                        logger.debug("dnpl_alert_monitor concurrent outage persist failed", exc_info=True)
                        return ("error", "")
                if (
                    new_epoch >= old_epoch
                    and old_active
                    and not old_acked
                    and new_active
                    and expected_token != "__UNOBSERVED__"
                    and old_tok == expected_token
                    and (not old_outage_id or new_outage_id == old_outage_id)
                ):
                    accepted = _ratchet_active_outage_evidence(
                        next_state,
                        existing,
                        incoming_seen_ids=new_failure_ids,
                        incoming_windows=new_observed_windows,
                        cur_is_donor=True,
                    )
                    accepted["state_updated_at_ms"] = max(old_ms, new_ms)
                    best_ts = _max_iso_str(existing.get("state_updated_at"), accepted.get("state_updated_at"))
                    if best_ts is not None:
                        accepted["state_updated_at"] = best_ts
                    try:
                        redis_client.set(
                            MONITOR_STATE_REDIS_KEY,
                            json.dumps(accepted),
                            ex=MONITOR_STATE_REDIS_TTL_S,
                        )
                        return ("written", written_token)
                    except Exception:
                        logger.debug("dnpl_alert_monitor bumped ack persist failed", exc_info=True)
                        return ("error", "")
                if (
                    new_epoch >= old_epoch
                    and old_active
                    and new_active
                    and not new_acked
                    and existing.get("outage_category") in _NON_STOP_WARNING_CATEGORIES
                    and next_state.get("outage_category") in _ESCALATION_OVER_PREVIEW_ERRORS
                ):
                    accepted = _ratchet_active_outage_evidence(
                        next_state,
                        existing,
                        incoming_seen_ids=new_failure_ids,
                        incoming_windows=new_observed_windows,
                        cur_is_donor=True,
                    )
                    accepted["state_updated_at_ms"] = max(old_ms, new_ms)
                    best_ts = _max_iso_str(existing.get("state_updated_at"), accepted.get("state_updated_at"))
                    if best_ts is not None:
                        accepted["state_updated_at"] = best_ts
                    try:
                        redis_client.set(
                            MONITOR_STATE_REDIS_KEY,
                            json.dumps(accepted),
                            ex=MONITOR_STATE_REDIS_TTL_S,
                        )
                        return ("written", written_token)
                    except Exception:
                        logger.debug("dnpl_alert_monitor escalation persist failed", exc_info=True)
                        return ("error", "")
            if _is_state_superseded(
                existing,
                new_ms,
                new_active,
                expected_token=expected_token,
                new_epoch=new_epoch,
                new_acked=new_acked,
                new_category=next_state.get("outage_category"),
            ):
                if old_active and new_active:
                    skip_escalation_burn = (
                        not new_acked
                        and existing.get("outage_category") in _NON_STOP_WARNING_CATEGORIES
                        and next_state.get("outage_category") in _ESCALATION_OVER_PREVIEW_ERRORS
                    )
                    if not skip_escalation_burn:
                        ratcheted = _ratchet_active_outage_evidence(
                            existing,
                            next_state,
                            incoming_seen_ids=new_failure_ids,
                            incoming_windows=new_observed_windows,
                        )
                        try:
                            redis_client.set(
                                MONITOR_STATE_REDIS_KEY,
                                json.dumps(ratcheted),
                                ex=MONITOR_STATE_REDIS_TTL_S,
                            )
                        except Exception:
                            logger.debug("dnpl_alert_monitor ratcheted state persist failed", exc_info=True)
                            return ("error", "")
                return ("superseded", "")
        try:
            if existing is not None and old_active and new_active:
                ratcheted_next = _ratchet_active_outage_evidence(
                    next_state,
                    existing,
                    incoming_seen_ids=new_failure_ids,
                    incoming_windows=new_observed_windows,
                    cur_is_donor=True,
                )
                best_ts = _max_iso_str(existing.get("state_updated_at"), ratcheted_next.get("state_updated_at"))
                if best_ts is not None:
                    ratcheted_next["state_updated_at"] = best_ts
                write_payload = json.dumps(ratcheted_next)
            elif existing is not None and (existing.get("seen_failure_ids") or isinstance(existing.get("sources"), dict)):
                merged_doc = _merge_observed_watermarks(
                    next_state,
                    existing,
                    incoming_windows=new_observed_windows,
                    cur_is_donor=True,
                )
                merged_seen = _merge_cur_and_nxt_seen(
                    existing.get("seen_failure_ids"),
                    next_state.get("seen_failure_ids"),
                    new_failure_ids,
                )
                if merged_seen:
                    merged_doc["seen_failure_ids"] = merged_seen
                write_payload = json.dumps(merged_doc)
            else:
                write_payload = payload
            redis_client.set(
                MONITOR_STATE_REDIS_KEY,
                write_payload,
                ex=MONITOR_STATE_REDIS_TTL_S,
            )
            return ("written", written_token)
        except Exception:
            logger.debug("dnpl_alert_monitor state persist failed", exc_info=True)
            return ("error", "")
MONITOR_INTERVAL_S = 60
CROSS_WORKER_CONTINUITY_GAP_S = 65.0
STATE_CONTINUITY_GAP_S = 90.0
MAX_LIVE_MARKER_AGE_S = 180.0
MAX_RECEIPT_AGE_S = 180.0
MAX_FUTURE_CLOCK_SKEW_S = PREVIEW_AUTHORITY_MAX_FUTURE_SKEW_S
FROZEN_COUNTER_WINDOW_S = 180.0
ACTIVE_MARKET_SILENCE_THRESHOLD_S = 300.0
BETTERSTACK_PERIOD_S = 180
BETTERSTACK_GRACE_S = 60


def _normalize_active_live_count(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int) and value >= 0:
        return value
    return None


async def _read_active_live_markets_by_venue_async(session=None) -> dict[str, int]:
    """Count distinct live, non-completed events with open markets per venue."""
    from sqlalchemy import func, select

    from app.models.models import Event, FuturesMarket

    counts = {src: 0 for src in PREVIEW_AUTHORITY_HEALTH_SOURCES}
    stmt = (
        select(
            FuturesMarket.source,
            func.count(func.distinct(FuturesMarket.event_id)),
        )
        .join(Event, Event.id == FuturesMarket.event_id)
        .where(
            FuturesMarket.source.in_(PREVIEW_AUTHORITY_HEALTH_SOURCES),
            Event.status == "live",
            Event.completed_at.is_(None),
            FuturesMarket.status == "open",
        )
        .group_by(FuturesMarket.source)
    )
    if session is None:
        from app.tasks.base import get_task_session

        async with get_task_session() as db_session:
            rows = (await db_session.execute(stmt)).all()
    else:
        rows = (await session.execute(stmt)).all()
    for src, cnt in rows:
        if src in counts:
            counts[src] = int(cnt or 0)
    return counts


def read_active_live_markets_by_venue() -> Optional[dict[str, int]]:
    """Best-effort sync wrapper for the independent per-venue live-market count."""
    try:
        from app.tasks.base import run_async

        return run_async(_read_active_live_markets_by_venue_async())
    except Exception:
        logger.debug("dnpl_alert_monitor active live markets query failed", exc_info=True)
        return None

_RECONNECT_FAILURE_REASONS = frozenset(
    {
        "identity_changed",
        "policy_mismatch",
        "guard_refused",
        "guard_lost",
        "dirty_result",
        "lost_admission",
        "lost",
        "rebind_failed",
        "reconnect_failed",
    }
)

STARTUP_REBIND_OFF_CODES = frozenset(
    {
        "missing_config",
        "error",
        "refused",
        "uncertain",
        "unknown_status",
        "timeout",
        "abnormal_exit",
        "missing_output",
        "malformed_output",
        "spawn_error",
    }
)

BETTERSTACK_STARTUP_REBIND_LOG_QUERY = (
    '"DNPL_STARTUP_REBIND_OFF" -"DNPL_STARTUP_REBIND_DISABLED"'
)

_STARTUP_REBIND_OFF_RE = re.compile(
    r"DNPL_STARTUP_REBIND_OFF\s+"
    r"code=(?P<code>[a-z0-9_:-]+)\s+"
    r"reason=(?P<reason>[^\s]+)\s+"
    r"latch=(?P<latch>[a-z0-9_:-]+)\s+"
    r"fallback_mode=(?P<fallback_mode>[a-z0-9_:-]+)"
)
_STARTUP_REBIND_DISABLED_RE = re.compile(
    r"DNPL_STARTUP_REBIND_DISABLED\s+"
    r"reason=(?P<reason>[^\s]+)\s+"
    r"fallback_mode=(?P<fallback_mode>[a-z0-9_:-]+)"
)


def reset_dnpl_alert_monitor_fallback_state() -> None:
    """Clear process-local fallback state and client continuity IDs (test helper)."""
    with _FALLBACK_LOCK:
        _FALLBACK_STATES.clear()
        _CLIENT_INSTANCE_IDS.clear()
        _LOCAL_UNCERTAIN_OK.clear()


def _get_client_instance_id(redis_client: Any) -> str:
    """Stable UUID per live ``redis_client`` object in this process."""
    key = id(redis_client)
    with _FALLBACK_LOCK:
        entry = _CLIENT_INSTANCE_IDS.get(key)
        if entry is not None:
            ref, inst_id = entry
            if ref is None or ref() is redis_client:
                _CLIENT_INSTANCE_IDS.move_to_end(key)
                return inst_id
            _CLIENT_INSTANCE_IDS.pop(key, None)
        try:
            ref_new: Optional[weakref.ref[Any]] = weakref.ref(redis_client)
        except TypeError:
            ref_new = None
        inst_id = uuid.uuid4().hex
        _CLIENT_INSTANCE_IDS[key] = (ref_new, inst_id)
        _CLIENT_INSTANCE_IDS.move_to_end(key)
        while len(_CLIENT_INSTANCE_IDS) > _FALLBACK_STATE_MAX_ENTRIES:
            _CLIENT_INSTANCE_IDS.popitem(last=False)
        return inst_id


def _fallback_key(redis_client: Any, env_var: str) -> tuple[int, str]:
    return (id(redis_client), env_var)


def _get_fallback_state(redis_client: Any, env_var: str) -> Optional[dict[str, Any]]:
    key = _fallback_key(redis_client, env_var)
    with _FALLBACK_LOCK:
        entry = _FALLBACK_STATES.get(key)
        if entry is None:
            return None
        ref, state = entry
        if ref is not None and ref() is not redis_client:
            _FALLBACK_STATES.pop(key, None)
            return None
        _FALLBACK_STATES.move_to_end(key)
        return json.loads(json.dumps(state))


def _set_fallback_state(redis_client: Any, env_var: str, state: dict[str, Any]) -> None:
    key = _fallback_key(redis_client, env_var)
    try:
        ref: Optional[weakref.ref[Any]] = weakref.ref(redis_client)
    except TypeError:
        ref = None
    snapshot = json.loads(json.dumps(state))
    with _FALLBACK_LOCK:
        _FALLBACK_STATES[key] = (ref, snapshot)
        _FALLBACK_STATES.move_to_end(key)
        while len(_FALLBACK_STATES) > _FALLBACK_STATE_MAX_ENTRIES:
            _FALLBACK_STATES.popitem(last=False)


def _clear_fallback_state(redis_client: Any, env_var: str) -> None:
    key = _fallback_key(redis_client, env_var)
    with _FALLBACK_LOCK:
        entry = _FALLBACK_STATES.get(key)
        if entry is not None:
            ref, _ = entry
            if ref is None or ref() is redis_client:
                _FALLBACK_STATES.pop(key, None)


def _receipt_window_after(
    window_start: Optional[datetime],
    window_end: Optional[datetime],
    floor_dt: datetime,
) -> bool:
    return (
        window_start is not None
        and window_end is not None
        and window_start >= floor_dt
        and window_end > floor_dt
        and window_end > window_start
    )


def _parse_iso_dt(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _decode_json_dict(raw: Any) -> Optional[dict[str, Any]]:
    if raw is None:
        return None
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, (str, bytes)):
        return None
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _nonneg_int(value: Any) -> Optional[int]:
    if type(value) is int and value >= 0:
        return value
    return None


def parse_startup_rebind_log_line(line: str) -> Optional[dict[str, Any]]:
    """Parse `#14866` parent startup-rebind log records (zero Redis/PG dependency).

    Returns an alarm record for ``DNPL_STARTUP_REBIND_OFF``, a non-alarming info
    record for ``DNPL_STARTUP_REBIND_DISABLED``, or ``None`` for other lines.
    """
    if not isinstance(line, str) or not line:
        return None
    m_off = _STARTUP_REBIND_OFF_RE.search(line)
    if m_off is not None:
        code = m_off.group("code")
        return {
            "event": "DNPL_STARTUP_REBIND_OFF",
            "alarm": True,
            "code": code,
            "known_code": code in STARTUP_REBIND_OFF_CODES,
            "reason": m_off.group("reason"),
            "latch": m_off.group("latch"),
            "fallback_mode": m_off.group("fallback_mode"),
            "confirmed_committed_delivery": False,
        }
    m_dis = _STARTUP_REBIND_DISABLED_RE.search(line)
    if m_dis is not None:
        return {
            "event": "DNPL_STARTUP_REBIND_DISABLED",
            "alarm": False,
            "reason": m_dis.group("reason"),
            "fallback_mode": m_dis.group("fallback_mode"),
            "confirmed_committed_delivery": False,
        }
    return None


def handle_startup_rebind_log_line(
    line: str,
    *,
    env_var: str = STARTUP_REBIND_HEARTBEAT_ENV_VAR,
    ping_fail: Optional[Callable[[str], bool]] = None,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Consume one parent log line without Redis or Postgres and page on failure."""
    t_start = time.monotonic()
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    parsed = parse_startup_rebind_log_line(line)
    detection_ms = round((time.monotonic() - t_start) * 1000.0, 3)

    base = {
        "evaluated_at": now.isoformat(),
        "reader_delivery_verified": False,
        "ordinary_site_health_coupled": False,
        "evidence_scope": "startup_log_only",
        "confirmed_committed_delivery": False,
        "detection_ms": detection_ms,
    }
    if parsed is None:
        return {
            **base,
            "matched": False,
            "alarm": False,
            "category": "ignored",
            "send_ms": None,
            "confirmed_delivery": False,
        }
    if not parsed["alarm"]:
        return {
            **base,
            "matched": True,
            "alarm": False,
            "category": "startup_rebind_disabled",
            "reason": parsed["reason"],
            "fallback_mode": parsed["fallback_mode"],
            "send_ms": None,
            "confirmed_delivery": False,
        }

    send_fail = ping_fail or ping_heartbeat_fail
    t_send = time.monotonic()
    delivered = bool(send_fail(env_var))
    send_ms = round((time.monotonic() - t_send) * 1000.0, 3)
    return {
        **base,
        "matched": True,
        "alarm": True,
        "category": "startup_rebind_off",
        "code": parsed["code"],
        "known_code": parsed["known_code"],
        "reason": parsed["reason"],
        "latch": parsed["latch"],
        "fallback_mode": parsed["fallback_mode"],
        "send_ms": send_ms,
        "confirmed_delivery": delivered,
    }


def matches_betterstack_startup_rebind_filter(line: str) -> bool:
    """Offline mirror of ``BETTERSTACK_STARTUP_REBIND_LOG_QUERY``."""
    if not isinstance(line, str) or not line:
        return False
    if "DNPL_STARTUP_REBIND_OFF" not in line:
        return False
    if "DNPL_STARTUP_REBIND_DISABLED" in line:
        return False
    parsed = parse_startup_rebind_log_line(line)
    return bool(parsed is not None and parsed["alarm"] is True)


class StartupRebindAlertLogHandler(logging.Handler):
    """Non-blocking logging handler forwarding ``DNPL_STARTUP_REBIND_OFF`` off-thread.

    Attach to ``ws_runner`` (in `#14866`, owned by Speed) so alert delivery or a
    slow/failed endpoint never raises or delays worker startup or committed delivery.
    """

    def __init__(
        self,
        *,
        env_var: str = STARTUP_REBIND_HEARTBEAT_ENV_VAR,
        ping_fail: Optional[Callable[[str], bool]] = None,
        on_result: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> None:
        super().__init__(level=logging.ERROR)
        self._env_var = env_var
        self._ping_fail = ping_fail
        self._on_result = on_result

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = record.getMessage()
            parsed = parse_startup_rebind_log_line(line)
            if parsed is None or not parsed["alarm"]:
                return

            def _deliver() -> None:
                try:
                    result = handle_startup_rebind_log_line(
                        line,
                        env_var=self._env_var,
                        ping_fail=self._ping_fail,
                    )
                    if self._on_result is not None:
                        self._on_result(result)
                except Exception:
                    logger.debug("startup rebind alert delivery failed", exc_info=True)

            threading.Thread(
                target=_deliver,
                name="dnpl-startup-rebind-alert",
                daemon=True,
            ).start()
        except Exception:
            # Never delay or break logging/startup.
            return


def install_startup_rebind_alert_handler(
    logger_name: str = "ws_runner",
    *,
    env_var: str = STARTUP_REBIND_HEARTBEAT_ENV_VAR,
    ping_fail: Optional[Callable[[str], bool]] = None,
    on_result: Optional[Callable[[dict[str, Any]], None]] = None,
) -> StartupRebindAlertLogHandler:
    """Idempotently attach one ``StartupRebindAlertLogHandler`` to ``logger_name``."""
    target = logging.getLogger(logger_name)
    for existing in target.handlers:
        if isinstance(existing, StartupRebindAlertLogHandler):
            return existing
    handler = StartupRebindAlertLogHandler(
        env_var=env_var,
        ping_fail=ping_fail,
        on_result=on_result,
    )
    target.addHandler(handler)
    return handler


def _future_receipt_timestamp(receipt: Any, source_name: str, now: datetime) -> Optional[datetime]:
    """Return the preferred future timestamp (> MAX_FUTURE_CLOCK_SKEW_S ahead of ``now``) from a receipt."""
    if not isinstance(receipt, dict) or receipt.get("source") != source_name:
        return None
    for key in ("window_end", "emitted_at", "window_start"):
        dt = _parse_iso_dt(receipt.get(key))
        if dt is not None and (dt - now).total_seconds() > MAX_FUTURE_CLOCK_SKEW_S:
            return dt
    return None


def _evaluate_source(
    source_name: str,
    src_health: Any,
    receipt: Optional[dict[str, Any]],
    prev_src: dict[str, Any],
    now: datetime,
    *,
    outage_opened_at: Optional[datetime] = None,
    receipt_failure: Optional[dict[str, Any]] = None,
    future_live_marker_at: Optional[datetime] = None,
    active_live_markets: Optional[int] = None,
    outage_category: Optional[str] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(src_health, dict):
        return (
            {
                "source": source_name,
                "ok": False,
                "category": "unavailable_evidence",
                "reason": "missing_source_health",
            },
            dict(prev_src),
        )

    bound = src_health.get("bound") is True
    authority_state = src_health.get("authority_state")
    count = _nonneg_int(src_health.get("frames_published_total"))
    published_at = _parse_iso_dt(src_health.get("last_frame_published_at"))
    reported_at = _parse_iso_dt(src_health.get("reported_at"))
    stop_reason = src_health.get("reason") if isinstance(src_health.get("reason"), str) else None
    raw_age = src_health.get("last_frame_age_s")
    if isinstance(raw_age, (int, float)) and raw_age >= 0:
        live_age_s: Optional[float] = float(raw_age)
    elif published_at is not None:
        live_age_s = max(0.0, (now - published_at).total_seconds())
    else:
        live_age_s = None

    prev_rejected_future_live_at = _parse_iso_dt(prev_src.get("rejected_future_live_at"))
    prev_rejected_future_receipt_at = _parse_iso_dt(prev_src.get("rejected_future_receipt_at"))
    live_future_candidates = [
        dt
        for dt in (published_at, future_live_marker_at)
        if dt is not None and (dt - now).total_seconds() > MAX_FUTURE_CLOCK_SKEW_S
    ]
    rejected_future_live_candidates = [
        dt for dt in (prev_rejected_future_live_at, *live_future_candidates) if dt is not None
    ]
    effective_rejected_future_live_at = (
        max(rejected_future_live_candidates) if rejected_future_live_candidates else None
    )
    live_not_future = (
        published_at is not None
        and (published_at - now).total_seconds() <= MAX_FUTURE_CLOCK_SKEW_S
    )
    live_after_rejected_future = (
        effective_rejected_future_live_at is None
        or (published_at is not None and published_at > effective_rejected_future_live_at)
    )
    live_fresh = (
        bound
        and authority_state == "ready"
        and count is not None
        and count > 0
        and published_at is not None
        and live_not_future
        and live_after_rejected_future
        and live_age_s is not None
        and live_age_s <= MAX_LIVE_MARKER_AGE_S
    )

    # Check per-source minute receipt freshness, completeness, and semantics.
    receipt_present = isinstance(receipt, dict)
    receipt_window_start: Optional[datetime] = None
    receipt_window_end: Optional[datetime] = None
    receipt_emitted_at: Optional[datetime] = None
    receipt_ts: Optional[datetime] = None
    receipt_age_s: Optional[float] = None
    receipt_fresh = False
    receipt_partial = False
    r_published: Optional[int] = None
    r_live_blends: Optional[int] = None
    raw_live_blend_at: Optional[datetime] = None
    r_committed: Optional[int] = None
    r_errors: Optional[int] = None
    r_refused: Optional[int] = None
    receipt_valid = False
    receipt_future = False
    receipt_after_rejected_future = True
    effective_rejected_future_receipt_at = prev_rejected_future_receipt_at
    if receipt_present:
        r_source = receipt.get("source")
        receipt_partial = receipt.get("partial") is True
        receipt_window_start = _parse_iso_dt(receipt.get("window_start"))
        receipt_window_end = _parse_iso_dt(receipt.get("window_end"))
        receipt_emitted_at = _parse_iso_dt(receipt.get("emitted_at"))
        receipt_ts = receipt_window_end or receipt_emitted_at
        r_published = _nonneg_int(receipt.get("published"))
        r_live_blends = _nonneg_int(receipt.get("live_blends_published"))
        raw_live_blend_at = _parse_iso_dt(receipt.get("last_live_blend_published_at"))
        r_committed = _nonneg_int(receipt.get("committed"))
        r_errors = _nonneg_int(receipt.get("preview_errors"))
        r_refused = _nonneg_int(receipt.get("authority_refused"))
        receipt_valid = (
            r_source == source_name
            and receipt_ts is not None
            and r_published is not None
            and r_committed is not None
            and r_errors is not None
            and r_refused is not None
        )
        if receipt_ts is not None:
            future_receipt_dt = _future_receipt_timestamp(receipt, source_name, now)
            receipt_future = future_receipt_dt is not None
            if future_receipt_dt is not None:
                r_cands = [
                    dt for dt in (effective_rejected_future_receipt_at, future_receipt_dt) if dt is not None
                ]
                effective_rejected_future_receipt_at = max(r_cands)
            receipt_after_rejected_future = (
                effective_rejected_future_receipt_at is None
                or _receipt_window_after(
                    receipt_window_start,
                    receipt_window_end,
                    effective_rejected_future_receipt_at,
                )
            )
            receipt_age_s = max(0.0, (now - receipt_ts).total_seconds())
            receipt_fresh = (
                receipt_valid
                and (not receipt_future)
                and receipt_after_rejected_future
                and receipt_age_s <= MAX_RECEIPT_AGE_S
            )

    receipt_missing = (not receipt_present) or (not receipt_valid)
    receipt_stale = receipt_valid and (not receipt_fresh)
    has_preview_errors = receipt_fresh and r_errors is not None and r_errors > 0
    has_authority_refused = receipt_fresh and r_refused is not None and r_refused > 0

    # Check stop marker vs BOTH publication timestamp AND a clean positive receipt window.
    stop_present = (
        authority_state == "stopped"
        or reported_at is not None
        or stop_reason is not None
    )
    source_stop_at = reported_at if stop_present and reported_at is not None else None
    stop_active = False
    stop_superseded_by_recovery = False
    if stop_present:
        receipt_clean_after_stop = (
            reported_at is not None
            and receipt_fresh
            and not has_preview_errors
            and not has_authority_refused
            and r_published is not None
            and r_published > 0
            and not receipt_partial
            and _receipt_window_after(receipt_window_start, receipt_window_end, reported_at)
        )
        if (
            reported_at is not None
            and published_at is not None
            and published_at > reported_at
            and live_fresh
            and receipt_clean_after_stop
        ):
            stop_superseded_by_recovery = True
        else:
            stop_active = True

    quiet_period_ok = (
        receipt_fresh
        and not receipt_partial
        and r_committed == 0
        and r_published == 0
        and r_errors == 0
        and r_refused == 0
        and not stop_active
    )
    # Track per-source latest failure timestamp so a second stop during one outage
    # cannot clear on a clean window from before that source's latest failure.
    prev_last_failure_at = (
        _parse_iso_dt(prev_src.get("last_failure_at"))
        if outage_opened_at is not None
        else None
    )
    prev_receipt_recovery_after = (
        _parse_iso_dt(prev_src.get("receipt_recovery_after"))
        if outage_opened_at is not None
        else None
    )
    committed_only_fallback = (
        receipt_fresh
        and r_published == 0
        and (
            (r_committed is not None and r_committed > 0)
            or (r_refused is not None and r_refused > 0)
        )
    )
    receipt_failure_ts: Optional[datetime] = (
        receipt_window_end
        if (has_preview_errors or has_authority_refused or committed_only_fallback) and receipt_window_end is not None
        else None
    )
    prev_last_live_blend_at = _parse_iso_dt(prev_src.get("last_live_blend_at"))
    prev_active_since = _parse_iso_dt(prev_src.get("active_markets_since"))
    observed_live_blend_at: Optional[datetime] = None
    if receipt_valid and not receipt_future and receipt_after_rejected_future:
        if (
            raw_live_blend_at is not None
            and (raw_live_blend_at - now).total_seconds() <= MAX_FUTURE_CLOCK_SKEW_S
        ):
            observed_live_blend_at = raw_live_blend_at
        elif (
            receipt_fresh
            and r_live_blends is not None
            and r_live_blends > 0
            and receipt_ts is not None
        ):
            observed_live_blend_at = receipt_ts
    live_blend_candidates = [
        dt for dt in (prev_last_live_blend_at, observed_live_blend_at) if dt is not None
    ]
    effective_last_live_blend_at = (
        max(live_blend_candidates) if live_blend_candidates else None
    )
    if active_live_markets is not None:
        if active_live_markets > 0:
            effective_active_since = prev_active_since or now
        else:
            effective_active_since = None
    else:
        effective_active_since = prev_active_since
    has_active_live_markets = active_live_markets is not None and active_live_markets > 0
    active_silence_s: Optional[float] = None
    active_market_silence = False
    if has_active_live_markets and effective_active_since is not None:
        silence_anchor = (
            max(effective_active_since, effective_last_live_blend_at)
            if effective_last_live_blend_at is not None
            else effective_active_since
        )
        active_silence_s = max(0.0, (now - silence_anchor).total_seconds())
        active_market_silence = active_silence_s > ACTIVE_MARKET_SILENCE_THRESHOLD_S

    prev_active_silence = (
        outage_opened_at is not None
        and prev_src.get("active_silence_failed") is True
    )
    new_failure_ts: Optional[datetime] = None
    if source_stop_at is not None and stop_active:
        new_failure_ts = source_stop_at
    elif receipt_failure_ts is not None:
        new_failure_ts = receipt_failure_ts
    elif active_market_silence:
        # Keep the first observation timestamp while continuous active silence persists
        # so subsequent deduplicated retry ticks do not push last_failure_at past the
        # start of the first post-outage recovery minute.
        new_failure_ts = (
            prev_last_failure_at
            if prev_active_silence and prev_last_failure_at is not None
            else now
        )

    unseen_failure_at: Optional[datetime] = None
    unseen_failure_cat: Optional[str] = None
    if (
        isinstance(receipt_failure, dict)
        and receipt_failure.get("source") == source_name
        and _snapshot_fail_flag(receipt_failure) == 1
    ):
        f_end = _parse_iso_dt(receipt_failure.get("window_end"))
        if f_end is not None:
            unseen_failure_at = f_end
            f_errors = _nonneg_int(receipt_failure.get("preview_errors")) or 0
            f_refused = _nonneg_int(receipt_failure.get("authority_refused")) or 0
            f_published = _nonneg_int(receipt_failure.get("published"))
            f_committed = _nonneg_int(receipt_failure.get("committed"))
            if f_published == 0 and ((f_committed is not None and f_committed > 0) or f_refused > 0):
                unseen_failure_cat = "committed_only_fallback"
            elif f_refused > 0:
                unseen_failure_cat = "authority_refused"
            elif f_errors > 0:
                unseen_failure_cat = "preview_errors"
            else:
                unseen_failure_cat = "committed_only_fallback"

    receipt_failure_candidates = [dt for dt in (receipt_failure_ts, unseen_failure_at) if dt is not None]
    latest_receipt_failure_at = max(receipt_failure_candidates) if receipt_failure_candidates else None

    failure_candidates = [
        dt for dt in (prev_last_failure_at, new_failure_ts, unseen_failure_at) if dt is not None
    ]
    latest_source_failure_at = max(failure_candidates) if failure_candidates else None

    # Track baseline for frozen-counter vs counter-reset detection.
    prev_count = _nonneg_int(prev_src.get("last_count"))
    prev_published_at = _parse_iso_dt(prev_src.get("last_published_at"))
    prev_advanced_at = _parse_iso_dt(prev_src.get("last_advanced_at"))

    next_src = dict(prev_src)
    if effective_rejected_future_live_at is not None:
        next_src["rejected_future_live_at"] = effective_rejected_future_live_at.isoformat()
    else:
        next_src.pop("rejected_future_live_at", None)
    if effective_rejected_future_receipt_at is not None:
        next_src["rejected_future_receipt_at"] = effective_rejected_future_receipt_at.isoformat()
    else:
        next_src.pop("rejected_future_receipt_at", None)
    if active_market_silence:
        next_src["active_silence_failed"] = True
    if effective_last_live_blend_at is not None:
        next_src["last_live_blend_at"] = effective_last_live_blend_at.isoformat()
    else:
        next_src.pop("last_live_blend_at", None)
    if active_live_markets is not None:
        if effective_active_since is not None:
            next_src["active_markets_since"] = effective_active_since.isoformat()
        else:
            next_src.pop("active_markets_since", None)
    elif effective_active_since is not None:
        next_src["active_markets_since"] = effective_active_since.isoformat()
    if receipt_valid and receipt_window_end is not None:
        next_src["last_receipt_window_end"] = receipt_window_end.isoformat()
    if latest_source_failure_at is not None:
        next_src["last_failure_at"] = latest_source_failure_at.isoformat()
    else:
        next_src.pop("last_failure_at", None)
    if outage_opened_at is not None:
        new_receipt_recovery_after = (
            latest_receipt_failure_at + timedelta(milliseconds=1)
            if latest_receipt_failure_at is not None
            else None
        )
        rec_floor_candidates = [
            dt for dt in (prev_receipt_recovery_after, new_receipt_recovery_after) if dt is not None
        ]
        if rec_floor_candidates:
            next_src["receipt_recovery_after"] = max(rec_floor_candidates).isoformat()
        else:
            next_src.pop("receipt_recovery_after", None)
    else:
        next_src.pop("receipt_recovery_after", None)
    counter_reset = False
    counter_advanced = False
    frozen_counter = False

    if live_fresh and count is not None and published_at is not None:
        if prev_count is None or prev_published_at is None or prev_advanced_at is None:
            next_src = {
                **next_src,
                "last_count": count,
                "last_published_at": published_at.isoformat(),
                "last_advanced_at": now.isoformat(),
            }
            counter_advanced = True
        elif count < prev_count and published_at > prev_published_at:
            counter_reset = True
            next_src = {
                **next_src,
                "last_count": count,
                "last_published_at": published_at.isoformat(),
                "last_advanced_at": now.isoformat(),
            }
        elif count > prev_count:
            counter_advanced = True
            next_src = {
                **next_src,
                "last_count": count,
                "last_published_at": published_at.isoformat(),
                "last_advanced_at": now.isoformat(),
            }
        else:
            stalled_for_s = max(0.0, (now - prev_advanced_at).total_seconds())
            if stalled_for_s > FROZEN_COUNTER_WINDOW_S and not quiet_period_ok:
                frozen_counter = True
    elif (
        bound
        and authority_state == "ready"
        and count is not None
        and count > 0
        and published_at is not None
        and live_age_s is not None
        and live_age_s > MAX_LIVE_MARKER_AGE_S
        and not quiet_period_ok
    ):
        frozen_counter = True

    base_info = {
        "source": source_name,
        "bound": bound,
        "authority_state": authority_state,
        "live_age_s": round(live_age_s, 3) if live_age_s is not None else None,
        "receipt_present": receipt_present,
        "receipt_valid": receipt_valid,
        "receipt_fresh": receipt_fresh,
        "quiet_period_ok": quiet_period_ok,
        "receipt_age_s": round(receipt_age_s, 3) if receipt_age_s is not None else None,
        "stop_superseded_by_recovery": stop_superseded_by_recovery,
        "counter_reset": counter_reset,
        "counter_advanced": counter_advanced,
        "preview_errors": r_errors if receipt_fresh else None,
        "authority_refused": r_refused if receipt_fresh else None,
        "published": r_published if receipt_fresh else None,
        "live_blends_published": r_live_blends if receipt_fresh else None,
        "committed": r_committed if receipt_fresh else None,
        "active_live_markets": active_live_markets,
        "last_live_blend_at": (
            effective_last_live_blend_at.isoformat()
            if effective_last_live_blend_at is not None
            else None
        ),
        "active_markets_since": (
            effective_active_since.isoformat()
            if effective_active_since is not None
            else None
        ),
        "active_silence_s": round(active_silence_s, 3) if active_silence_s is not None else None,
        "unseen_failure_at": unseen_failure_at.isoformat() if unseen_failure_at is not None else None,
        "receipt_failure_at": latest_receipt_failure_at.isoformat() if latest_receipt_failure_at is not None else None,
    }

    if stop_active:
        if bound and authority_state == "ready":
            cat = "conflict_stop_outlasts_live"
        elif stop_reason in _RECONNECT_FAILURE_REASONS:
            cat = "failed_reconnect"
        else:
            cat = "explicit_stop"
        return ({**base_info, "ok": False, "category": cat, "reason": stop_reason or "authority_stopped"}, next_src)

    if committed_only_fallback:
        return ({**base_info, "ok": False, "category": "committed_only_fallback", "reason": "committed_without_preview"}, next_src)

    if unseen_failure_at is not None and unseen_failure_cat == "committed_only_fallback":
        return ({**base_info, "ok": False, "category": "committed_only_fallback", "reason": "unseen_receipt_failure"}, next_src)

    if frozen_counter:
        return ({**base_info, "ok": False, "category": "frozen_counter", "reason": "counter_or_marker_stale"}, next_src)

    if not live_fresh and (not quiet_period_ok or unseen_failure_at is not None):
        reason = "no_fresh_live_marker_or_receipt" if (receipt_missing or receipt_stale) else "no_fresh_live_marker"
        return ({**base_info, "ok": False, "category": "silent_source", "reason": reason}, next_src)

    if has_authority_refused:
        return ({**base_info, "ok": False, "category": "authority_refused", "reason": "fresh_receipt_authority_refused"}, next_src)

    if has_preview_errors:
        return ({**base_info, "ok": False, "category": "preview_errors", "reason": "fresh_receipt_preview_errors"}, next_src)

    if unseen_failure_at is not None and unseen_failure_cat is not None:
        return ({**base_info, "ok": False, "category": unseen_failure_cat, "reason": "unseen_receipt_failure"}, next_src)

    if active_market_silence:
        next_src["active_silence_failed"] = True
        return (
            {
                **base_info,
                "ok": False,
                "category": "active_market_silence",
                "reason": "active_markets_without_live_blend",
            },
            next_src,
        )

    if receipt_missing:
        if not live_fresh:
            return ({**base_info, "ok": False, "category": "silent_source", "reason": "no_fresh_live_marker_or_receipt"}, next_src)
        return ({**base_info, "ok": False, "category": "missing_receipt", "reason": "minute_receipt_missing_or_invalid"}, next_src)

    if receipt_stale:
        if not live_fresh:
            return ({**base_info, "ok": False, "category": "silent_source", "reason": "no_fresh_live_marker_or_receipt"}, next_src)
        return ({**base_info, "ok": False, "category": "stale_receipt", "reason": "minute_receipt_stale"}, next_src)

    # An active outage may only be cleared by fresh, bound, positive post-outage
    # publishing evidence with zero preview errors and zero authority refusals,
    # strictly after both the outage start AND this source's own latest failure.
    floor_candidates = [
        dt
        for dt in (outage_opened_at, prev_last_failure_at, prev_receipt_recovery_after, source_stop_at)
        if dt is not None
    ]
    required_after = max(floor_candidates) if floor_candidates else None
    if (
        outage_category in _QUIET_IDLE_CLEARABLE_CATEGORIES
        and not prev_active_silence
        and quiet_period_ok
        and active_live_markets == 0
        and prev_last_failure_at is None
        and prev_receipt_recovery_after is None
        and source_stop_at is None
        and effective_rejected_future_live_at is None
        and effective_rejected_future_receipt_at is None
    ):
        required_after = None
    if required_after is not None:
        receipt_is_post_outage = (not receipt_partial) and _receipt_window_after(
            receipt_window_start, receipt_window_end, required_after
        )
        live_is_post_outage = published_at is not None and published_at > required_after
        if not live_fresh or r_published is None or r_published <= 0:
            return (
                {
                    **base_info,
                    "ok": False,
                    "category": "unconfirmed_recovery",
                    "reason": "recovery_requires_bound_positive_publish",
                },
                next_src,
            )
        if not receipt_is_post_outage or not live_is_post_outage:
            return (
                {
                    **base_info,
                    "ok": False,
                    "category": "stale_recovery_marker",
                    "reason": "no_post_outage_evidence",
                },
                next_src,
            )
        if (
            prev_active_silence
            and (
                has_active_live_markets
                or (
                    active_live_markets is None
                    and (effective_active_since is not None or prev_last_failure_at is not None)
                )
            )
            and (
                effective_last_live_blend_at is None
                or effective_last_live_blend_at <= required_after
            )
        ):
            next_src["active_silence_failed"] = True
            return (
                {
                    **base_info,
                    "ok": False,
                    "category": "active_market_silence",
                    "reason": "recovery_requires_post_outage_live_blend",
                },
                next_src,
            )
        next_src.pop("active_silence_failed", None)

    if quiet_period_ok and not live_fresh:
        return ({**base_info, "ok": True, "category": "quiet_period_ok", "reason": None}, next_src)

    if not live_fresh:
        return ({**base_info, "ok": False, "category": "silent_source", "reason": "no_fresh_live_marker"}, next_src)

    if counter_reset:
        return ({**base_info, "ok": True, "category": "counter_reset_ok", "reason": None}, next_src)

    return ({**base_info, "ok": True, "category": "healthy", "reason": None}, next_src)


def evaluate_dnpl_alert(
    health: Optional[dict[str, Any]],
    receipts: Optional[dict[str, Optional[dict[str, Any]]]],
    previous_state: Optional[dict[str, Any]],
    *,
    now: Optional[datetime] = None,
    receipt_failures: Optional[dict[str, Optional[dict[str, Any]]]] = None,
    future_live_markers: Optional[dict[str, datetime]] = None,
    active_live_markets: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Pure evaluation of DNPL preview health + per-source minute receipts."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    prev = previous_state if isinstance(previous_state, dict) else {}
    prev_sources = prev.get("sources") if isinstance(prev.get("sources"), dict) else {}
    prev_active = prev.get("active_outage") is True
    outage_opened_at = _parse_iso_dt(prev.get("outage_opened_at")) if prev_active else None
    recovery_after = _parse_iso_dt(prev.get("recovery_after")) if prev_active else None
    outage_floor_candidates = [dt for dt in (outage_opened_at, recovery_after) if dt is not None]
    effective_outage_floor = max(outage_floor_candidates) if outage_floor_candidates else None
    receipts_map = receipts if isinstance(receipts, dict) else {}
    receipt_failures_map = receipt_failures if isinstance(receipt_failures, dict) else {}

    base = {
        "evaluated_at": now.isoformat(),
        "reader_delivery_verified": False,
        "evidence_scope": "producer_and_health_only",
        "ordinary_site_health_coupled": False,
    }

    if not isinstance(health, dict) or not isinstance(health.get("sources"), dict):
        fallback_sources = {
            k: dict(v) if isinstance(v, dict) else v for k, v in prev_sources.items()
        }
        for src in PREVIEW_AUTHORITY_HEALTH_SOURCES:
            f_live = (future_live_markers or {}).get(src)
            if f_live is not None and (f_live - now).total_seconds() > MAX_FUTURE_CLOCK_SKEW_S:
                cur_s = dict(fallback_sources.get(src)) if isinstance(fallback_sources.get(src), dict) else {}
                best_rfl = _max_iso_str(cur_s.get("rejected_future_live_at"), f_live.isoformat())
                if best_rfl is not None:
                    cur_s["rejected_future_live_at"] = best_rfl
                fallback_sources[src] = cur_s
            f_rcpt = _future_receipt_timestamp(_decode_json_dict(receipts_map.get(src)), src, now)
            if f_rcpt is not None:
                cur_s = dict(fallback_sources.get(src)) if isinstance(fallback_sources.get(src), dict) else {}
                best_rfr = _max_iso_str(cur_s.get("rejected_future_receipt_at"), f_rcpt.isoformat())
                if best_rfr is not None:
                    cur_s["rejected_future_receipt_at"] = best_rfr
                fallback_sources[src] = cur_s
        next_state = {
            "sources": fallback_sources,
            "active_outage": prev_active,
            "outage_opened_at": prev.get("outage_opened_at"),
            "recovery_after": prev.get("recovery_after"),
            "outage_category": prev.get("outage_category"),
            "outage_reason": prev.get("outage_reason") or "missing_source_health",
            "outage_fingerprint": "unavailable_evidence",
            "alert_category": "unavailable_evidence",
            "alert_reason": "missing_source_health",
            "alert_sources": [],
            "clean_recovery_floor": None,
            "clean_published_floor": None,
            "fail_acknowledged": prev.get("fail_acknowledged") is True,
            "fail_attempts": _nonneg_int(prev.get("fail_attempts")) or 0,
            "last_unacked_outage": prev.get("last_unacked_outage"),
            "seen_failure_ids": _merge_seen_failure_ids(prev.get("seen_failure_ids")),
        }
        return {
            **base,
            "status": "alert",
            "category": "unavailable_evidence",
            "immediate_page": True,
            "sources": {},
            "next_state": next_state,
        }

    active_markets_map = active_live_markets if isinstance(active_live_markets, dict) else {}
    prev_outage_cat = prev.get("outage_category") if prev_active else None
    src_results: dict[str, dict[str, Any]] = {}
    next_sources: dict[str, dict[str, Any]] = {}
    for src in PREVIEW_AUTHORITY_HEALTH_SOURCES:
        res, ns = _evaluate_source(
            src,
            health["sources"].get(src),
            _decode_json_dict(receipts_map.get(src)),
            prev_sources.get(src) if isinstance(prev_sources.get(src), dict) else {},
            now,
            outage_opened_at=effective_outage_floor,
            receipt_failure=_decode_json_dict(receipt_failures_map.get(src)),
            future_live_marker_at=(future_live_markers or {}).get(src),
            active_live_markets=_normalize_active_live_count(active_markets_map.get(src)),
            outage_category=prev_outage_cat if isinstance(prev_outage_cat, str) else None,
        )
        src_results[src] = res
        next_sources[src] = ns

    failing = [src for src in PREVIEW_AUTHORITY_HEALTH_SOURCES if not src_results[src]["ok"]]
    if not failing:
        for ns in next_sources.values():
            ns.pop("last_failure_at", None)
            ns.pop("receipt_recovery_after", None)
            ns.pop("active_silence_failed", None)
        w_starts: list[datetime] = []
        pub_dts: list[datetime] = []
        for src in PREVIEW_AUTHORITY_HEALTH_SOURCES:
            s_res = src_results[src]
            rcpt = _decode_json_dict(receipts_map.get(src))
            ws = _parse_iso_dt(rcpt.get("window_start")) if isinstance(rcpt, dict) else None
            we = _parse_iso_dt(rcpt.get("window_end")) if isinstance(rcpt, dict) else None
            if (
                s_res.get("quiet_period_ok") is True
                and s_res.get("active_live_markets") == 0
            ):
                next_sources[src]["quiet_idle_ok"] = True
            else:
                next_sources[src].pop("quiet_idle_ok", None)
            if (
                s_res.get("bound") is True
                and s_res.get("category") != "quiet_period_ok"
                and (s_res.get("published") or 0) > 0
                and not (isinstance(rcpt, dict) and rcpt.get("partial") is True)
                and ws is not None
                and we is not None
                and ws < we
            ):
                w_starts.append(ws)
                next_sources[src]["clean_window_start"] = ws.isoformat()
            else:
                next_sources[src].pop("clean_window_start", None)
            s_health = health["sources"].get(src)
            p_dt = _parse_iso_dt(s_health.get("last_frame_published_at")) if isinstance(s_health, dict) else None
            if p_dt is not None and (p_dt - now).total_seconds() <= MAX_FUTURE_CLOCK_SKEW_S:
                pub_dts.append(p_dt)
                next_sources[src]["clean_published_at"] = p_dt.isoformat()
            else:
                next_sources[src].pop("clean_published_at", None)
            rfl_dt = _parse_iso_dt(next_sources[src].get("rejected_future_live_at"))
            if (
                rfl_dt is not None
                and s_res.get("category") != "quiet_period_ok"
                and s_res.get("bound") is True
                and p_dt is not None
                and (p_dt - now).total_seconds() <= MAX_FUTURE_CLOCK_SKEW_S
                and p_dt > rfl_dt
            ):
                next_sources[src].pop("rejected_future_live_at", None)
            rfr_dt = _parse_iso_dt(next_sources[src].get("rejected_future_receipt_at"))
            if (
                rfr_dt is not None
                and rcpt is not None
                and _future_receipt_timestamp(rcpt, src, now) is None
                and _receipt_window_after(ws, we, rfr_dt)
            ):
                next_sources[src].pop("rejected_future_receipt_at", None)
        clean_recovery_floor = (
            min(w_starts).isoformat() if len(w_starts) == len(PREVIEW_AUTHORITY_HEALTH_SOURCES) else None
        )
        clean_published_floor = (
            min(pub_dts).isoformat() if len(pub_dts) == len(PREVIEW_AUTHORITY_HEALTH_SOURCES) else None
        )
        cats = {src_results[src]["category"] for src in PREVIEW_AUTHORITY_HEALTH_SOURCES}
        if "counter_reset_ok" in cats:
            overall = "counter_reset_ok"
        elif cats == {"quiet_period_ok"}:
            overall = "quiet_period_ok"
        else:
            overall = "healthy"
        next_state = {
            "sources": next_sources,
            "active_outage": False,
            "outage_opened_at": None,
            "recovery_after": None,
            "outage_category": None,
            "outage_reason": None,
            "outage_fingerprint": None,
            "alert_category": None,
            "alert_reason": None,
            "alert_sources": [],
            "clean_recovery_floor": clean_recovery_floor,
            "clean_published_floor": clean_published_floor,
            "fail_acknowledged": False,
            "fail_attempts": 0,
            "baseline_pending": False,
            "baseline_observed_at": None,
            "last_unacked_outage": prev.get("last_unacked_outage"),
            "seen_failure_ids": _merge_seen_failure_ids(prev.get("seen_failure_ids")),
        }
        return {
            **base,
            "status": "ok",
            "category": overall,
            "immediate_page": False,
            "sources": src_results,
            "next_state": next_state,
        }

    fail_cats = [src_results[src]["category"] for src in failing]
    if "conflict_stop_outlasts_live" in fail_cats:
        overall = "conflict_stop_outlasts_live"
    elif "committed_only_fallback" in fail_cats:
        overall = "committed_only_fallback"
    elif "failed_reconnect" in fail_cats:
        overall = "failed_reconnect"
    elif "explicit_stop" in fail_cats:
        overall = "explicit_stop" if len(failing) == 1 else "both_sources_stopped"
    elif "frozen_counter" in fail_cats:
        overall = "frozen_counter"
    elif len(failing) == len(PREVIEW_AUTHORITY_HEALTH_SOURCES) and all(c == "silent_source" for c in fail_cats):
        overall = "silent_worker"
    elif "silent_source" in fail_cats:
        overall = "single_source_stopped"
    elif "authority_refused" in fail_cats:
        overall = "authority_refused"
    elif "unconfirmed_recovery" in fail_cats:
        overall = "unconfirmed_recovery"
    elif "stale_recovery_marker" in fail_cats:
        overall = "stale_recovery_marker"
    elif "missing_receipt" in fail_cats:
        overall = "missing_receipt"
    elif "stale_receipt" in fail_cats:
        overall = "stale_receipt"
    elif "preview_errors" in fail_cats:
        overall = "preview_errors"
    elif "active_market_silence" in fail_cats:
        overall = "active_market_silence"
    elif len(failing) == len(PREVIEW_AUTHORITY_HEALTH_SOURCES):
        overall = "both_sources_stopped"
    else:
        overall = "single_source_stopped"

    for ns in next_sources.values():
        ns.pop("clean_window_start", None)
        ns.pop("clean_published_at", None)
        ns.pop("quiet_idle_ok", None)

    prev_cat = prev.get("outage_category")
    escalation_cat = (
        _escalation_category_over_warning(overall, fail_cats)
        if prev_cat in _NON_STOP_WARNING_CATEGORIES
        else None
    )
    next_cat = escalation_cat or prev_cat or overall
    primary_reason = next(
        (
            src_results[src].get("reason")
            for src in failing
            if src_results[src].get("category") == overall and src_results[src].get("reason")
        ),
        None,
    ) or next(
        (src_results[src].get("reason") for src in failing if src_results[src].get("reason")),
        None,
    )
    next_reason = (
        primary_reason
        if (not prev_active or escalation_cat is not None)
        else (prev.get("outage_reason") or primary_reason)
    )
    fingerprint = f"{escalation_cat if escalation_cat is not None else overall}:{','.join(sorted(failing))}"
    next_state = {
        "sources": next_sources,
        "active_outage": prev_active,
        "outage_opened_at": prev.get("outage_opened_at"),
        "recovery_after": prev.get("recovery_after"),
        "outage_category": next_cat,
        "outage_reason": next_reason,
        "outage_fingerprint": fingerprint,
        "alert_category": overall,
        "alert_reason": primary_reason,
        "alert_sources": sorted(failing),
        "clean_recovery_floor": None,
        "clean_published_floor": None,
        "fail_acknowledged": prev.get("fail_acknowledged") is True,
        "fail_attempts": _nonneg_int(prev.get("fail_attempts")) or 0,
        "last_unacked_outage": prev.get("last_unacked_outage"),
        "seen_failure_ids": _merge_seen_failure_ids(prev.get("seen_failure_ids")),
    }
    return {
        **base,
        "status": "alert",
        "category": overall,
        "immediate_page": True,
        "sources": src_results,
        "next_state": next_state,
    }


_NON_STOP_WARNING_CATEGORIES = frozenset({
    "preview_errors",
    "authority_refused",
    "missing_receipt",
    "stale_receipt",
    "unavailable_evidence",
    "active_market_silence",
})
_QUIET_IDLE_CLEARABLE_CATEGORIES = frozenset({
    "active_market_silence",
    "preview_errors",
    "authority_refused",
})
_ESCALATION_OVER_PREVIEW_ERRORS_ORDER = (
    "conflict_stop_outlasts_live",
    "committed_only_fallback",
    "failed_reconnect",
    "explicit_stop",
    "both_sources_stopped",
    "silent_worker",
    "single_source_stopped",
    "frozen_counter",
)
_ESCALATION_OVER_PREVIEW_ERRORS = frozenset(_ESCALATION_OVER_PREVIEW_ERRORS_ORDER)


def _escalation_category_over_warning(
    overall: object,
    fail_cats: list[object],
) -> Optional[str]:
    """Highest-priority stop/committed-only category across overall and failing sources."""
    if overall in _ESCALATION_OVER_PREVIEW_ERRORS:
        return str(overall)
    candidates = set(fail_cats)
    for cat in _ESCALATION_OVER_PREVIEW_ERRORS_ORDER:
        if cat in candidates:
            return cat
    if "silent_source" in candidates:
        return "single_source_stopped"
    return None


def _get_local_uncertain_ok(env_var: str) -> str:
    with _FALLBACK_LOCK:
        val = _LOCAL_UNCERTAIN_OK.get(env_var, "")
        if val:
            _LOCAL_UNCERTAIN_OK.move_to_end(env_var)
        return val


def _clear_local_uncertain_ok(env_var: str, expected_marker_id: str) -> None:
    if not expected_marker_id:
        return
    with _FALLBACK_LOCK:
        if _LOCAL_UNCERTAIN_OK.get(env_var) == expected_marker_id:
            _LOCAL_UNCERTAIN_OK.pop(env_var, None)


def _mark_uncertain_ok(redis_client: Any, env_var: str, now: datetime, written_token: str) -> str:
    """Write-only marker flagging that a post-OK re-check could not verify/clear Redis state."""
    marker_id = uuid.uuid4().hex
    try:
        redis_client.set(
            MONITOR_UNCERTAIN_OK_REDIS_KEY,
            json.dumps(
                {
                    "active": True,
                    "marker_id": marker_id,
                    "uncertain_at": now.isoformat(),
                    "written_token": written_token,
                }
            ),
            ex=MONITOR_STATE_REDIS_TTL_S,
        )
    except Exception:
        logger.debug("dnpl_alert_monitor uncertain_ok marker write failed", exc_info=True)
        with _FALLBACK_LOCK:
            _LOCAL_UNCERTAIN_OK[env_var] = marker_id
            _LOCAL_UNCERTAIN_OK.move_to_end(env_var)
            while len(_LOCAL_UNCERTAIN_OK) > _FALLBACK_STATE_MAX_ENTRIES:
                _LOCAL_UNCERTAIN_OK.popitem(last=False)
    return marker_id


def _clear_uncertain_ok(redis_client: Any, expected_marker_id: str) -> None:
    """Clear ``MONITOR_UNCERTAIN_OK_REDIS_KEY`` only if ``marker_id`` still matches."""
    if not expected_marker_id:
        return
    if hasattr(redis_client, "eval"):
        try:
            redis_client.eval(
                _UNCERTAIN_OK_ATOMIC_CLEAR_LUA,
                1,
                MONITOR_UNCERTAIN_OK_REDIS_KEY,
                expected_marker_id,
            )
        except Exception:
            logger.debug("dnpl_alert_monitor atomic uncertain_ok marker clear failed", exc_info=True)
        return
    with _LOCAL_STATE_CAS_LOCK:
        try:
            if hasattr(redis_client, "get"):
                raw = redis_client.get(MONITOR_UNCERTAIN_OK_REDIS_KEY)
            else:
                vals = redis_client.mget([MONITOR_UNCERTAIN_OK_REDIS_KEY])
                raw = vals[0] if vals else None
            doc = _decode_json_dict(raw)
            if not isinstance(doc, dict) or str(doc.get("marker_id") or "") != expected_marker_id:
                return
            if hasattr(redis_client, "delete"):
                redis_client.delete(MONITOR_UNCERTAIN_OK_REDIS_KEY)
            else:
                redis_client.set(
                    MONITOR_UNCERTAIN_OK_REDIS_KEY,
                    json.dumps({"active": False, "marker_id": expected_marker_id}),
                    ex=1,
                )
        except Exception:
            logger.debug("dnpl_alert_monitor uncertain_ok marker clear failed", exc_info=True)


def _clear_preview_receipt_failure(
    redis_client: Any,
    source_name: str,
    expected_failure_id: str,
    expected_later_warning_id: str = "",
    *,
    now: Optional[datetime] = None,
) -> str:
    """Clear a source's unseen-failure latch if ``failure_id`` matches, promoting any unseen ``later_warning``.

    Returns one of ``"deleted"``, ``"promoted"``, ``"replaced"``, ``"missing"``, or ``"error"``.
    """
    if not source_name or not expected_failure_id:
        return "missing"
    key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{source_name}"
    if hasattr(redis_client, "eval"):
        try:
            rc = int(
                redis_client.eval(
                    _PREVIEW_RECEIPT_FAILURE_ATOMIC_CLEAR_LUA,
                    1,
                    key,
                    expected_failure_id,
                    expected_later_warning_id,
                )
            )
            if rc == 1:
                return "deleted"
            if rc == 2:
                return "promoted"
            if rc == 3:
                return "replaced"
            return "missing"
        except Exception:
            logger.debug("dnpl_alert_monitor atomic preview_receipt_failure clear failed", exc_info=True)
            return "error"
    with _LOCAL_STATE_CAS_LOCK:
        try:
            def _read_raw() -> Any:
                if hasattr(redis_client, "get"):
                    return redis_client.get(key)
                vals = redis_client.mget([key])
                return vals[0] if vals else None

            raw = _read_raw()
            doc = _decode_json_dict(raw)
            if not isinstance(doc, dict):
                return "missing"
            if str(doc.get("failure_id") or "") != expected_failure_id:
                return "replaced"
            lw = doc.get("later_warning")
            lw_id = str(lw.get("failure_id") or "") if isinstance(lw, dict) else ""
            if isinstance(lw, dict) and lw_id and lw_id != expected_later_warning_id:
                def _ts_bounded_ttl() -> int:
                    ts_ms = (
                        lw.get("emitted_at_ms")
                        or lw.get("window_end_ms")
                        or doc.get("emitted_at_ms")
                        or doc.get("window_end_ms")
                    )
                    if isinstance(ts_ms, (int, float)) and not isinstance(ts_ms, bool) and ts_ms > 0:
                        ref_now = now or datetime.now(timezone.utc)
                        age_s = max(0.0, ref_now.timestamp() - float(ts_ms) / 1000.0)
                        return min(
                            PREVIEW_RECEIPT_FAILURE_REDIS_TTL_S,
                            int(PREVIEW_RECEIPT_FAILURE_REDIS_TTL_S - age_s),
                        )
                    return PREVIEW_RECEIPT_FAILURE_REDIS_TTL_S

                rem_ttl = _ts_bounded_ttl()
                if hasattr(redis_client, "ttl"):
                    try:
                        raw_ttl = redis_client.ttl(key)
                    except Exception:
                        logger.debug(
                            "dnpl_alert_monitor preview_receipt_failure ttl lookup failed; "
                            "falling back to timestamp-bounded remaining TTL",
                            exc_info=True,
                        )
                        raw_ttl = None
                    if isinstance(raw_ttl, int) and not isinstance(raw_ttl, bool) and raw_ttl == -2:
                        return "missing"
                    if isinstance(raw_ttl, int) and not isinstance(raw_ttl, bool) and raw_ttl > 0:
                        rem_ttl = raw_ttl
                    # Re-read immediately after ttl() before writing or deleting so a
                    # concurrent newer stop or vanished key during ttl() is never clobbered
                    # or resurrected (even when ttl() succeeded or raised TimeoutError).
                    cur_doc = _decode_json_dict(_read_raw())
                    if not isinstance(cur_doc, dict):
                        return "missing"
                    if str(cur_doc.get("failure_id") or "") != expected_failure_id:
                        return "replaced"
                    cur_lw = cur_doc.get("later_warning")
                    cur_lw_id = str(cur_lw.get("failure_id") or "") if isinstance(cur_lw, dict) else ""
                    if cur_lw_id != lw_id:
                        return "replaced"
                if rem_ttl <= 0:
                    if hasattr(redis_client, "delete"):
                        redis_client.delete(key)
                    else:
                        redis_client.set(
                            key,
                            json.dumps({"cleared": True, "failure_id": expected_failure_id}),
                            ex=1,
                        )
                    return "deleted"
                redis_client.set(key, json.dumps(lw), ex=rem_ttl)
                return "promoted"
            if hasattr(redis_client, "delete"):
                redis_client.delete(key)
            else:
                redis_client.set(
                    key,
                    json.dumps({"cleared": True, "failure_id": expected_failure_id}),
                    ex=1,
                )
            return "deleted"
        except Exception:
            logger.debug("dnpl_alert_monitor preview_receipt_failure clear failed", exc_info=True)
            return "error"


def _is_valid_post_ok_state(state: Optional[dict[str, Any]]) -> bool:
    """True iff post-OK monitor state is structurally complete enough to trust."""
    if not isinstance(state, dict):
        return False
    if not isinstance(state.get("active_outage"), bool):
        return False
    tok = state.get("state_token")
    return isinstance(tok, str) and bool(tok)


def _clear_active_outage_ack(
    redis_client: Any,
    env_var: str,
    error_env_var: str,
    now: datetime,
    *,
    initial_latest: Optional[dict[str, Any]] = None,
    send_fail_fn: Callable[[str], bool] = ping_heartbeat_fail,
    send_error_on_failure: bool = True,
) -> tuple[bool, str]:
    """Bounded 3-attempt CAS clearing ``fail_acknowledged`` on an intact active outage."""
    alert_channel = env_var
    cur_latest: Optional[dict[str, Any]] = initial_latest
    if cur_latest is None:
        try:
            cur_latest = _decode_json_dict(_read_monitor_state_raw(redis_client))
        except Exception:
            logger.debug("dnpl_alert_monitor ack-clear pre-read failed", exc_info=True)
            if send_error_on_failure:
                alert_channel = error_env_var
                try:
                    send_fail_fn(error_env_var)
                except Exception:
                    logger.debug("dnpl_alert_monitor error channel /fail failed", exc_info=True)
            return (False, alert_channel)
        if not isinstance(cur_latest, dict) or cur_latest.get("active_outage") is not True:
            return (False, alert_channel)

    cleared_written = False
    for _attempt in range(3):
        if cur_latest is None or cur_latest.get("active_outage") is not True:
            cleared_written = True
            break
        cleared = dict(cur_latest)
        cleared["fail_acknowledged"] = False
        cleared["fail_retry_epoch"] = (_nonneg_int(cur_latest.get("fail_retry_epoch")) or 0) + 1
        cur_dt = _parse_iso_dt(cur_latest.get("state_updated_at")) or now
        cur_tok = str(cur_latest.get("state_token") or "")
        clear_status, _ = _persist_monitor_state_monotonic(
            redis_client,
            cleared,
            cur_dt,
            expected_token=cur_tok,
            new_failure_ids=[],
            new_observed_windows={},
        )
        if clear_status == "written":
            cleared_written = True
            _set_fallback_state(redis_client, env_var, cleared)
            break
        if clear_status == "error":
            if send_error_on_failure:
                alert_channel = error_env_var
                try:
                    send_fail_fn(error_env_var)
                except Exception:
                    logger.debug("dnpl_alert_monitor error channel /fail failed", exc_info=True)
            _set_fallback_state(redis_client, env_var, cleared)
            break
        try:
            cur_latest = _decode_json_dict(_read_monitor_state_raw(redis_client))
        except Exception:
            if send_error_on_failure:
                alert_channel = error_env_var
                try:
                    send_fail_fn(error_env_var)
                except Exception:
                    logger.debug("dnpl_alert_monitor error channel /fail failed", exc_info=True)
            _set_fallback_state(redis_client, env_var, cleared)
            break
    if not cleared_written and send_error_on_failure and alert_channel == env_var:
        alert_channel = error_env_var
        try:
            send_fail_fn(error_env_var)
        except Exception:
            logger.debug("dnpl_alert_monitor error channel /fail failed", exc_info=True)
    return (cleared_written, alert_channel)


def _select_newer_monitor_state(
    redis_state: dict[str, Any],
    fallback: dict[str, Any],
) -> dict[str, Any]:
    """Choose the authoritative monitor state between Redis and local fallback."""
    r_epoch = _nonneg_int(redis_state.get("fail_retry_epoch")) or 0
    f_epoch = _nonneg_int(fallback.get("fail_retry_epoch")) or 0
    if r_epoch > f_epoch:
        return redis_state
    if f_epoch > r_epoch:
        return fallback

    r_ts = _parse_iso_dt(redis_state.get("state_updated_at"))
    f_ts = _parse_iso_dt(fallback.get("state_updated_at"))
    r_active = redis_state.get("active_outage") is True
    f_active = fallback.get("active_outage") is True
    r_cat = redis_state.get("outage_category")
    f_cat = fallback.get("outage_category")
    r_opened = _parse_iso_dt(redis_state.get("outage_opened_at"))
    f_opened = _parse_iso_dt(fallback.get("outage_opened_at"))

    if f_ts is not None and r_ts is not None:
        if r_ts > f_ts:
            return redis_state
        if f_ts > r_ts:
            if (
                r_active
                and f_active
                and r_cat in _ESCALATION_OVER_PREVIEW_ERRORS
                and f_cat in _NON_STOP_WARNING_CATEGORIES
                and r_opened is not None
                and r_opened == f_opened
            ):
                return redis_state
            return fallback
    elif f_ts is not None:
        return fallback
    elif r_ts is not None:
        return redis_state

    r_ms = _nonneg_int(redis_state.get("state_updated_at_ms"))
    f_ms = _nonneg_int(fallback.get("state_updated_at_ms"))
    if f_ms is not None and r_ms is not None:
        if f_ms > r_ms:
            return fallback
        if r_ms > f_ms:
            return redis_state

    if f_active and not r_active:
        return fallback
    if r_active and not f_active:
        return redis_state

    if r_active and f_active:
        if r_cat in _ESCALATION_OVER_PREVIEW_ERRORS and f_cat in _NON_STOP_WARNING_CATEGORIES:
            return redis_state
        if f_cat in _ESCALATION_OVER_PREVIEW_ERRORS and r_cat in _NON_STOP_WARNING_CATEGORIES:
            return fallback
        if redis_state.get("fail_acknowledged") is not True:
            return redis_state
        if fallback.get("fail_acknowledged") is not True:
            return fallback

    return redis_state


def run_dnpl_alert_check(
    redis_client=None,
    *,
    env_var: str = HEARTBEAT_ENV_VAR,
    error_env_var: str = UNPERSISTED_ALERT_HEARTBEAT_ENV_VAR,
    now: Optional[datetime] = None,
    ping_ok: Optional[Callable[[str], bool]] = None,
    ping_fail: Optional[Callable[[str], bool]] = None,
    active_live_markets: Optional[dict[str, Any]] = None,
    read_active_live_markets: Optional[Callable[[], Optional[dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """Read markers + receipts + monitor state, evaluate, retry until acked, and ping."""
    t_start = time.monotonic()
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    send_ok = ping_ok or ping_heartbeat
    send_fail = ping_fail or ping_heartbeat_fail

    if redis_client is None:
        try:
            from app.tasks.redis_state import get_redis_client

            redis_client = get_redis_client()
        except Exception:
            redis_client = None

    future_live_markers: dict[str, datetime] = {}
    health = (
        read_preview_authority_health(
            redis_client,
            now=now,
            future_live_out=future_live_markers,
            include_monitor_alert=False,
        )
        if redis_client is not None
        else None
    )
    receipts: dict[str, Optional[dict[str, Any]]] = {}
    receipt_failures: dict[str, Optional[dict[str, Any]]] = {}
    redis_state: Optional[dict[str, Any]] = None
    expected_token = "__UNOBSERVED__"
    redis_uncertain_marker_id = ""
    local_uncertain_marker_id = _get_local_uncertain_ok(env_var)
    if redis_client is not None:
        try:
            extra_keys = [
                *(f"{PREVIEW_RECEIPT_REDIS_KEY_PREFIX}{src}" for src in PREVIEW_AUTHORITY_HEALTH_SOURCES),
                *(f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}" for src in PREVIEW_AUTHORITY_HEALTH_SOURCES),
                MONITOR_STATE_REDIS_KEY,
                MONITOR_UNCERTAIN_OK_REDIS_KEY,
                *(f"{PREVIEW_AUTHORITY_LIVE_KEY_PREFIX}{src}" for src in PREVIEW_AUTHORITY_HEALTH_SOURCES),
            ]
            raw_extras = redis_client.mget(extra_keys)
            n = len(PREVIEW_AUTHORITY_HEALTH_SOURCES)
            for src, raw in zip(PREVIEW_AUTHORITY_HEALTH_SOURCES, raw_extras[:n], strict=True):
                receipts[src] = _decode_json_dict(raw)
            for src, raw in zip(PREVIEW_AUTHORITY_HEALTH_SOURCES, raw_extras[n : 2 * n], strict=True):
                receipt_failures[src] = _decode_json_dict(raw)
            redis_state = _decode_json_dict(raw_extras[2 * n])
            expected_token = str(redis_state.get("state_token") or "") if isinstance(redis_state, dict) else ""
            uncertain_ok_doc = _decode_json_dict(raw_extras[2 * n + 1]) if len(raw_extras) > 2 * n + 1 else None
            if isinstance(uncertain_ok_doc, dict) and uncertain_ok_doc.get("active") is True:
                redis_uncertain_marker_id = str(uncertain_ok_doc.get("marker_id") or "")
            if len(raw_extras) >= 3 * n + 2:
                for src, raw in zip(
                    PREVIEW_AUTHORITY_HEALTH_SOURCES,
                    raw_extras[2 * n + 2 : 3 * n + 2],
                    strict=True,
                ):
                    doc = _decode_json_dict(raw)
                    if doc is None:
                        continue
                    dt = _parse_iso_dt(doc.get("last_frame_published_at"))
                    if dt is not None and (dt - now).total_seconds() > MAX_FUTURE_CLOCK_SKEW_S:
                        prev_dt = future_live_markers.get(src)
                        future_live_markers[src] = dt if prev_dt is None else max(prev_dt, dt)
        except Exception:
            receipts = {}
            receipt_failures = {}
            redis_state = None
            expected_token = "__UNOBSERVED__"
            redis_uncertain_marker_id = ""
    uncertain_ok_active = bool(redis_uncertain_marker_id or local_uncertain_marker_id)

    fallback = _get_fallback_state(redis_client, env_var) if redis_client is not None else None
    previous_state: dict[str, Any] = {}
    state_record_missing = False
    if redis_state is not None and fallback is not None:
        previous_state = _select_newer_monitor_state(redis_state, fallback)
    elif fallback is not None:
        previous_state = fallback
    elif redis_state is not None:
        previous_state = redis_state
    else:
        state_record_missing = True

    instance_id = _get_client_instance_id(redis_client) if redis_client is not None else uuid.uuid4().hex
    state_continuity_broken = False
    if not state_record_missing:
        prev_instance_id = previous_state.get("monitor_instance_id")
        prev_updated_at = _parse_iso_dt(previous_state.get("state_updated_at"))
        if prev_updated_at is None:
            state_continuity_broken = True
        else:
            gap_s = (now - prev_updated_at).total_seconds()
            if gap_s >= STATE_CONTINUITY_GAP_S:
                state_continuity_broken = True
            elif (
                previous_state.get("active_outage") is not True
                and previous_state.get("baseline_pending") is not True
            ):
                instance_changed = not isinstance(prev_instance_id, str) or prev_instance_id != instance_id
                if instance_changed and gap_s > CROSS_WORKER_CONTINUITY_GAP_S:
                    # A different healthy worker arriving past the normal 60s cadence
                    # (+5s jitter) cannot rule out a missed write on the prior worker.
                    state_continuity_broken = True
                elif gap_s > float(MONITOR_INTERVAL_S):
                    # Delayed preceding healthy tick + missed write can fit inside 90s; if
                    # >60s elapsed and no new minute receipt rolled for >75s on a source, treat
                    # continuity as broken rather than re-approving unchanged evidence.
                    prev_sources_map = (
                        previous_state.get("sources")
                        if isinstance(previous_state.get("sources"), dict)
                        else {}
                    )
                    for src in PREVIEW_AUTHORITY_HEALTH_SOURCES:
                        prev_src_entry = prev_sources_map.get(src)
                        if not isinstance(prev_src_entry, dict):
                            continue
                        prev_w_end = _parse_iso_dt(prev_src_entry.get("last_receipt_window_end"))
                        if prev_w_end is None:
                            continue
                        rcpt = receipts.get(src)
                        cur_w_end = (
                            _parse_iso_dt(rcpt.get("window_end"))
                            if isinstance(rcpt, dict) and rcpt.get("source") == src
                            else None
                        )
                        if cur_w_end is not None and cur_w_end <= prev_w_end and (now - cur_w_end).total_seconds() > float(MONITOR_INTERVAL_S) + 15.0:
                            state_continuity_broken = True
                            break

    if state_continuity_broken:
        previous_state = dict(previous_state)
        if previous_state.get("active_outage") is True:
            previous_state["recovery_after"] = now.isoformat()
        elif previous_state.get("baseline_pending") is True:
            previous_state["baseline_observed_at"] = now.isoformat()

    seen_failure_ids = _merge_seen_failure_ids(
        previous_state.get("seen_failure_ids"),
        (redis_state or {}).get("seen_failure_ids") if isinstance(redis_state, dict) else None,
    )
    seen_failure_set = set(seen_failure_ids)
    prev_sources_map = previous_state.get("sources") if isinstance(previous_state.get("sources"), dict) else {}
    effective_receipt_failures: dict[str, Optional[dict[str, Any]]] = {}
    new_observed_failure_ids: dict[str, str] = {}
    new_observed_failure_meta: dict[str, tuple[str, Optional[datetime], Optional[datetime], bool]] = {}
    clear_failure_targets: dict[str, tuple[str, str]] = {}

    def _is_failure_doc_seen(
        cand: dict[str, Any],
        prev_src_doc: dict[str, Any],
    ) -> bool:
        c_fid = str(cand.get("failure_id") or "")
        c_start = _parse_iso_dt(cand.get("window_start"))
        c_end = _parse_iso_dt(cand.get("window_end"))
        prev_obs_id = str(prev_src_doc.get("last_observed_failure_id") or "")
        if c_fid and c_fid in seen_failure_set:
            return True
        if c_fid and prev_obs_id and c_fid == prev_obs_id:
            return True
        if c_start is not None and c_end is not None:
            win_field = (
                "observed_severe_windows"
                if _is_committed_only_snapshot(cand)
                else "observed_failure_windows"
            )
            obs_wins = prev_src_doc.get(win_field)
            if isinstance(obs_wins, list):
                for iv in obs_wins:
                    if not isinstance(iv, (list, tuple)) or len(iv) < 2:
                        continue
                    iv_s = _parse_iso_dt(iv[0])
                    iv_e = _parse_iso_dt(iv[1])
                    if iv_s is None or iv_e is None:
                        continue
                    if iv_s <= c_start and c_end < iv_e:
                        return True
                    if iv_s <= c_start and c_end == iv_e and c_fid and len(iv) >= 3:
                        raw_end_ids = iv[2]
                        if isinstance(raw_end_ids, (list, tuple)) and c_fid in raw_end_ids:
                            return True
        return False

    def _select_unseen_failure(
        cand: dict[str, Any],
        prev_src_doc: dict[str, Any],
    ) -> tuple[Optional[dict[str, Any]], str, str]:
        outer_fid = str(cand.get("failure_id") or "")
        if not _is_failure_doc_seen(cand, prev_src_doc):
            return (cand, outer_fid, "")
        lw = cand.get("later_warning")
        lw_fid = str(lw.get("failure_id") or "") if isinstance(lw, dict) else ""
        if (
            isinstance(lw, dict)
            and _snapshot_fail_flag(lw) == 1
            and not _is_failure_doc_seen(lw, prev_src_doc)
        ):
            return (lw, outer_fid, lw_fid)
        return (None, outer_fid, lw_fid)

    def _record_unseen_failure(
        src_key: str,
        chosen_doc: dict[str, Any],
        outer_fid: str,
        lw_fid: str,
    ) -> None:
        chosen_fid = str(chosen_doc.get("failure_id") or "")
        chosen_start = _parse_iso_dt(chosen_doc.get("window_start"))
        chosen_end = _parse_iso_dt(chosen_doc.get("window_end"))
        if chosen_fid:
            new_observed_failure_ids[src_key] = chosen_fid
        if outer_fid:
            clear_failure_targets[src_key] = (outer_fid, lw_fid)
        if chosen_fid or chosen_end is not None:
            new_observed_failure_meta[src_key] = (
                chosen_fid,
                chosen_start,
                chosen_end,
                _is_committed_only_snapshot(chosen_doc),
            )
        effective_receipt_failures[src_key] = chosen_doc

    for src, doc in receipt_failures.items():
        if isinstance(doc, dict):
            prev_src = prev_sources_map.get(src) if isinstance(prev_sources_map.get(src), dict) else {}
            chosen, fid, lw_fid = _select_unseen_failure(doc, prev_src)
            if chosen is not None:
                _record_unseen_failure(src, chosen, fid, lw_fid)
                continue
            effective_receipt_failures[src] = None
            if redis_client is not None and fid:
                clear_res = _clear_preview_receipt_failure(
                    redis_client,
                    src,
                    fid,
                    expected_later_warning_id=lw_fid,
                    now=now,
                )
                if clear_res in ("promoted", "replaced", "error"):
                    fail_key = f"{PREVIEW_RECEIPT_FAILURE_REDIS_KEY_PREFIX}{src}"
                    try:
                        if hasattr(redis_client, "get"):
                            raw_fresh = redis_client.get(fail_key)
                        else:
                            vals_fresh = redis_client.mget([fail_key])
                            raw_fresh = vals_fresh[0] if vals_fresh else None
                    except Exception:
                        logger.debug(
                            "dnpl_alert_monitor re-read after %s clear failed",
                            clear_res,
                            exc_info=True,
                        )
                        health = None
                        continue
                    fresh_doc = _decode_json_dict(raw_fresh)
                    if isinstance(fresh_doc, dict) and _snapshot_fail_flag(fresh_doc) == 1:
                        fresh_chosen, fresh_outer_fid, fresh_lw_fid = _select_unseen_failure(
                            fresh_doc,
                            prev_src,
                        )
                        if fresh_chosen is not None:
                            _record_unseen_failure(
                                src,
                                fresh_chosen,
                                fresh_outer_fid,
                                fresh_lw_fid,
                            )
            continue
        effective_receipt_failures[src] = doc

    resolved_active_live_markets = active_live_markets
    if resolved_active_live_markets is None and read_active_live_markets is not None:
        try:
            candidate = read_active_live_markets()
            if isinstance(candidate, dict):
                resolved_active_live_markets = candidate
        except Exception:
            logger.debug("dnpl_alert_monitor active live markets reader raised", exc_info=True)
            resolved_active_live_markets = None

    result = evaluate_dnpl_alert(
        health,
        receipts,
        previous_state,
        now=now,
        receipt_failures=effective_receipt_failures,
        future_live_markers=future_live_markers,
        active_live_markets=resolved_active_live_markets,
    )
    evaluated_sources = result.get("sources") if isinstance(result.get("sources"), dict) else {}
    if result.get("category") == "unavailable_evidence" or not evaluated_sources:
        new_observed_failure_ids.clear()
        new_observed_failure_meta.clear()
        clear_failure_targets.clear()
    else:
        for src in list(new_observed_failure_ids):
            if src not in evaluated_sources:
                new_observed_failure_ids.pop(src, None)
        for src in list(new_observed_failure_meta):
            if src not in evaluated_sources:
                new_observed_failure_meta.pop(src, None)
        for src in list(clear_failure_targets):
            if src not in evaluated_sources:
                clear_failure_targets.pop(src, None)
    detection_ms = round((time.monotonic() - t_start) * 1000.0, 3)

    prev_active = previous_state.get("active_outage") is True
    prev_acked = (
        previous_state.get("fail_acknowledged") is True
        and redis_state is not None
        and redis_state.get("active_outage") is True
        and redis_state.get("fail_acknowledged") is True
        and not uncertain_ok_active
    )
    prev_opened_at = previous_state.get("outage_opened_at")
    prev_recovery_after = previous_state.get("recovery_after")
    prev_category = previous_state.get("outage_category")
    prev_attempts = _nonneg_int(previous_state.get("fail_attempts")) or 0
    prev_retry_epoch = _nonneg_int(previous_state.get("fail_retry_epoch")) or 0
    prev_outage_id = str(previous_state.get("outage_id") or "")
    prev_baseline_pending = previous_state.get("baseline_pending") is True
    prev_baseline_at = _parse_iso_dt(previous_state.get("baseline_observed_at")) if prev_baseline_pending else None
    next_state = result["next_state"]
    next_state["fail_retry_epoch"] = prev_retry_epoch

    # Cross-process / missing- or stale-record fail-closed guard: when no continuous
    # healthy/outage record exists (or baseline_pending has not yet observed bound,
    # positive, clean post-baseline publishing across all sources), withhold OK instead
    # of clearing an open alarm on old evidence or quiet 0/0 receipts.
    baseline_hold = False
    baseline_category = "missing_monitor_state"
    if result["status"] == "ok":
        if state_record_missing or (state_continuity_broken and not prev_baseline_pending):
            baseline_hold = True
            baseline_category = "missing_monitor_state" if state_record_missing else "stale_monitor_state"
            next_state["baseline_pending"] = True
            next_state["baseline_observed_at"] = now.isoformat()
        elif prev_baseline_pending and prev_baseline_at is not None:
            baseline_category = "stale_monitor_state" if state_continuity_broken else "missing_monitor_state"
            all_post_baseline = True
            for src in PREVIEW_AUTHORITY_HEALTH_SOURCES:
                rcpt = receipts.get(src)
                if not isinstance(rcpt, dict) or rcpt.get("partial") is True:
                    all_post_baseline = False
                    break
                w_start = _parse_iso_dt(rcpt.get("window_start"))
                w_end = _parse_iso_dt(rcpt.get("window_end"))
                if not _receipt_window_after(w_start, w_end, prev_baseline_at):
                    all_post_baseline = False
                    break
                src_info = result["sources"].get(src, {})
                r_pub = src_info.get("published")
                if (
                    src_info.get("bound") is not True
                    or src_info.get("category") == "quiet_period_ok"
                    or r_pub is None
                    or r_pub <= 0
                ):
                    all_post_baseline = False
                    break
                src_health = (health or {}).get("sources", {}).get(src) if isinstance(health, dict) else None
                pub_at = _parse_iso_dt(src_health.get("last_frame_published_at")) if isinstance(src_health, dict) else None
                if pub_at is None or pub_at <= prev_baseline_at:
                    all_post_baseline = False
                    break
            if not all_post_baseline:
                baseline_hold = True
                next_state["baseline_pending"] = True
                next_state["baseline_observed_at"] = prev_baseline_at.isoformat()

    ok_ping_sent = False
    fail_ping_attempted = False
    fail_ping_delivered = False
    deduplicated = False
    superseded = False
    late_ok_reasserted_fail = False
    send_ms: Optional[float] = None
    confirmed_delivery = False
    unacked_fail_delivery: Optional[dict[str, Any]] = None
    alert_channel = env_var
    redis_write_ok = False

    if baseline_hold:
        result = {
            **result,
            "status": "baseline_pending",
            "category": baseline_category,
            "immediate_page": False,
            "next_state": next_state,
        }
        next_state["monitor_instance_id"] = instance_id
        if redis_client is not None:
            persist_status, _ = _persist_monitor_state_monotonic(
                redis_client,
                next_state,
                now,
                expected_token=expected_token,
                new_failure_ids=[],
                new_observed_windows={},
            )
            if persist_status == "written":
                redis_write_ok = True
            elif persist_status == "superseded":
                superseded = True
            if persist_status != "superseded":
                _set_fallback_state(redis_client, env_var, next_state)
    elif result["status"] == "ok":
        if prev_active and not prev_acked:
            unacked_fail_delivery = {
                "opened_at": prev_opened_at,
                "recovered_at": now.isoformat(),
                "category": prev_category,
                "fail_attempts": prev_attempts,
                "fail_acknowledged": False,
            }
            next_state["last_unacked_outage"] = unacked_fail_delivery
            logger.warning(
                "dnpl_alert_monitor: outage recovered before /fail delivery was acknowledged "
                "(category=%s attempts=%d opened_at=%s recovered_at=%s)",
                prev_category,
                prev_attempts,
                prev_opened_at,
                now.isoformat(),
            )
        next_state["active_outage"] = False
        next_state["outage_id"] = None
        next_state["outage_opened_at"] = None
        next_state["recovery_after"] = None
        next_state["outage_category"] = None
        next_state["outage_reason"] = None
        next_state["outage_fingerprint"] = None
        next_state["alert_category"] = None
        next_state["alert_reason"] = None
        next_state["alert_sources"] = []
        next_state["fail_acknowledged"] = False
        next_state["fail_attempts"] = 0
        next_state["baseline_pending"] = False
        next_state["baseline_observed_at"] = None
        next_state["monitor_instance_id"] = instance_id

        if redis_client is not None:
            persist_status, written_token = _persist_monitor_state_monotonic(
                redis_client,
                next_state,
                now,
                expected_token=expected_token,
                new_failure_ids=[],
                new_observed_windows={},
            )
            if persist_status == "superseded":
                superseded = True
                result = {
                    **result,
                    "status": "superseded",
                    "category": "superseded_by_newer_poll",
                    "immediate_page": False,
                    "next_state": next_state,
                }
            elif persist_status == "error":
                result = {
                    **result,
                    "status": "baseline_pending",
                    "category": "state_persist_failed",
                    "immediate_page": False,
                    "next_state": next_state,
                }
            else:
                redis_write_ok = True
                _clear_fallback_state(redis_client, env_var)
                t_send = time.monotonic()
                try:
                    ok_ping_sent = bool(send_ok(env_var))
                    send_ms = round((time.monotonic() - t_send) * 1000.0, 3)
                    confirmed_delivery = ok_ping_sent
                finally:
                    # Re-check unconditionally (even when ping_ok returns False or
                    # raises after sending) so an uncertain late OK can never leave
                    # a concurrent outage cleared or suppressed by an old ack bit.
                    try:
                        latest_raw = _read_monitor_state_raw(redis_client)
                        latest = _decode_json_dict(latest_raw)
                        if not _is_valid_post_ok_state(latest):
                            raise ValueError("post-ok monitor state missing or malformed")
                        if (
                            latest.get("active_outage") is True
                            and str(latest.get("state_token") or "") != written_token
                        ):
                            late_ok_reasserted_fail = True
                            fail_ping_attempted = True
                            superseded = True
                            try:
                                fail_ping_delivered = bool(send_fail(env_var))
                            except Exception:
                                logger.debug("dnpl_alert_monitor compensating /fail failed", exc_info=True)
                                fail_ping_delivered = False
                            confirmed_delivery = fail_ping_delivered
                            if not fail_ping_delivered:
                                cleared_written, alert_channel = _clear_active_outage_ack(
                                    redis_client,
                                    env_var,
                                    error_env_var,
                                    now,
                                    initial_latest=latest,
                                    send_fail_fn=send_fail,
                                    send_error_on_failure=True,
                                )
                                if not cleared_written:
                                    _mark_uncertain_ok(redis_client, env_var, now, written_token)
                        elif uncertain_ok_active:
                            if redis_uncertain_marker_id:
                                _clear_uncertain_ok(redis_client, redis_uncertain_marker_id)
                            if local_uncertain_marker_id:
                                _clear_local_uncertain_ok(env_var, local_uncertain_marker_id)
                    except Exception:
                        logger.debug("dnpl_alert_monitor post-ok re-check failed", exc_info=True)
                        alert_channel = error_env_var
                        fail_ping_attempted = True
                        try:
                            fail_ping_delivered = bool(send_fail(error_env_var))
                        except Exception:
                            logger.debug("dnpl_alert_monitor error channel /fail failed", exc_info=True)
                            fail_ping_delivered = False
                        confirmed_delivery = False
                        cleared_written, _ = _clear_active_outage_ack(
                            redis_client,
                            env_var,
                            error_env_var,
                            now,
                            initial_latest=None,
                            send_fail_fn=send_fail,
                            send_error_on_failure=False,
                        )
                        if not cleared_written:
                            _mark_uncertain_ok(redis_client, env_var, now, written_token)
        else:
            t_send = time.monotonic()
            ok_ping_sent = bool(send_ok(env_var))
            send_ms = round((time.monotonic() - t_send) * 1000.0, 3)
            confirmed_delivery = ok_ping_sent
    else:
        next_state["baseline_pending"] = False
        next_state["baseline_observed_at"] = None
        failing_entries = [
            src_info
            for src_info in result.get("sources", {}).values()
            if isinstance(src_info, dict) and src_info.get("ok") is False
        ]
        unseen_failure_dts = [
            _parse_iso_dt(src_info.get("unseen_failure_at"))
            for src_info in failing_entries
        ]
        unseen_only_floor: Optional[datetime] = None
        if (
            failing_entries
            and all(src_info.get("reason") == "unseen_receipt_failure" for src_info in failing_entries)
            and all(dt is not None and dt <= now for dt in unseen_failure_dts)
        ):
            unseen_only_floor = max(dt for dt in unseen_failure_dts if dt is not None)
        # Advance by 1 ms so a clean minute already underway at an unseen failure's
        # exact end boundary (window_start == f_end) cannot clear it, while subsequent
        # receipt failures during an active outage enforce the strict boundary per source.
        outage_anchor = (
            unseen_only_floor + timedelta(milliseconds=1)
            if unseen_only_floor is not None
            else now
        )
        if not prev_active:
            next_state["active_outage"] = True
            next_state["outage_id"] = uuid.uuid4().hex
            next_state["outage_opened_at"] = outage_anchor.isoformat()
            next_state["recovery_after"] = outage_anchor.isoformat()
            next_state["outage_category"] = result["category"]
            next_state["outage_reason"] = result["next_state"].get("outage_reason")
            next_state["fail_acknowledged"] = False
            next_state["fail_attempts"] = 0
        else:
            escalation_cat = (
                _escalation_category_over_warning(
                    result.get("category"),
                    [src_info.get("category") for src_info in failing_entries],
                )
                if prev_category in _NON_STOP_WARNING_CATEGORIES
                else None
            )
            next_state["active_outage"] = True
            next_state["outage_opened_at"] = prev_opened_at or now.isoformat()
            if escalation_cat is not None:
                prev_rec_dt = _parse_iso_dt(prev_recovery_after or prev_opened_at)
                next_state["outage_id"] = uuid.uuid4().hex
                next_state["recovery_after"] = (
                    prev_rec_dt.isoformat()
                    if prev_rec_dt is not None and prev_rec_dt > outage_anchor
                    else outage_anchor.isoformat()
                )
                next_state["outage_category"] = escalation_cat
                next_state["outage_reason"] = result["next_state"].get("outage_reason")
                next_state["fail_acknowledged"] = False
                next_state["fail_attempts"] = 0
            else:
                next_state["outage_id"] = prev_outage_id or uuid.uuid4().hex
                if result["category"] == "unavailable_evidence" or state_continuity_broken:
                    next_state["recovery_after"] = now.isoformat()
                else:
                    next_state["recovery_after"] = prev_recovery_after or prev_opened_at or now.isoformat()
                next_state["outage_category"] = prev_category or result["category"]
                next_state["outage_reason"] = (
                    previous_state.get("outage_reason")
                    or result["next_state"].get("outage_reason")
                )
                next_state["fail_acknowledged"] = prev_acked
                next_state["fail_attempts"] = prev_attempts
            if uncertain_ok_active:
                next_state["fail_retry_epoch"] = prev_retry_epoch + 1
        next_state["alert_category"] = result["next_state"].get("alert_category")
        next_state["alert_reason"] = result["next_state"].get("alert_reason")
        next_state["alert_sources"] = result["next_state"].get("alert_sources")

        # Persist active_outage monotonically BEFORE sending /fail so no sibling
        # worker can send OK against a stale pre-outage record.
        if new_observed_failure_ids:
            next_state["seen_failure_ids"] = _merge_seen_failure_ids(
                seen_failure_ids,
                list(new_observed_failure_ids.values()),
            )
        new_observed_windows: dict[str, list[list[Any]]] = {}
        if new_observed_failure_meta:
            ns_sources = (
                {k: dict(v) if isinstance(v, dict) else v for k, v in next_state.get("sources", {}).items()}
                if isinstance(next_state.get("sources"), dict)
                else {}
            )
            for f_src, (f_id, f_start, f_end, f_is_severe) in new_observed_failure_meta.items():
                if f_end is None:
                    continue
                cur_ns = dict(ns_sources.get(f_src)) if isinstance(ns_sources.get(f_src), dict) else {}
                prev_end_dt = _parse_iso_dt(cur_ns.get("last_observed_failure_end"))
                if prev_end_dt is None or f_end >= prev_end_dt:
                    cur_ns["last_observed_failure_end"] = f_end.isoformat()
                    if f_id:
                        cur_ns["last_observed_failure_id"] = f_id
                if f_start is not None and f_start <= f_end:
                    win_entry: list[Any] = [f_start.isoformat(), f_end.isoformat()]
                    if f_id:
                        win_entry.append([f_id])
                    new_observed_windows[f_src] = [win_entry]
                    cur_ns["observed_failure_windows"] = _merge_observed_failure_windows(
                        cur_ns.get("observed_failure_windows"),
                        [win_entry],
                    )
                    if f_is_severe:
                        cur_ns["observed_severe_windows"] = _merge_observed_failure_windows(
                            cur_ns.get("observed_severe_windows"),
                            [win_entry],
                        )
                ns_sources[f_src] = cur_ns
            next_state["sources"] = ns_sources
        next_state["monitor_instance_id"] = instance_id
        written_token = ""
        if redis_client is not None:
            persist_status, written_token = _persist_monitor_state_monotonic(
                redis_client,
                next_state,
                now,
                expected_token=expected_token,
                new_failure_ids=list(new_observed_failure_ids.values()),
                new_observed_windows=new_observed_windows,
            )
            if persist_status == "needs_fresh_fail":
                # Current Redis state is healthy, unacknowledged under another token,
                # or belongs to a different outage_id: drop the stale ack and persist
                # a fresh unacked outage so retries are never suppressed.
                next_state["outage_id"] = uuid.uuid4().hex
                next_state["fail_acknowledged"] = False
                next_state["outage_opened_at"] = outage_anchor.isoformat()
                next_state["recovery_after"] = outage_anchor.isoformat()
                next_state["outage_category"] = result["category"]
                next_state["fail_attempts"] = 0
                if new_observed_failure_ids:
                    next_state["seen_failure_ids"] = _merge_seen_failure_ids(
                        seen_failure_ids,
                        list(new_observed_failure_ids.values()),
                    )
                persist_status, written_token = _persist_monitor_state_monotonic(
                    redis_client,
                    next_state,
                    now,
                    expected_token=expected_token,
                    new_failure_ids=list(new_observed_failure_ids.values()),
                    new_observed_windows=new_observed_windows,
                )
            if persist_status in ("written", "already_acked") and clear_failure_targets:
                for f_src, (f_id, lw_id) in clear_failure_targets.items():
                    _clear_preview_receipt_failure(
                        redis_client,
                        f_src,
                        f_id,
                        expected_later_warning_id=lw_id,
                        now=now,
                    )
            if persist_status == "written":
                redis_write_ok = True
            elif persist_status == "already_acked":
                superseded = True
                deduplicated = True
                confirmed_delivery = True
                _clear_fallback_state(redis_client, env_var)
            elif persist_status == "superseded":
                if expected_token == "__UNOBSERVED__":
                    # Unread Redis hit a higher epoch/timestamp: never silently drop
                    # the alert; fail closed to the independent error channel.
                    redis_write_ok = False
                else:
                    superseded = True
                    deduplicated = False
                    confirmed_delivery = False
                    _clear_fallback_state(redis_client, env_var)

        if not superseded:
            # Unpersisted outages route strictly to the fail-only error channel so
            # normal OK polls on `env_var` can never clear them.
            alert_channel = env_var if redis_write_ok else error_env_var
            if not next_state["fail_acknowledged"] or not redis_write_ok:
                fail_ping_attempted = True
                next_state["fail_attempts"] = int(next_state["fail_attempts"]) + 1
                t_send = time.monotonic()
                fail_ping_delivered = bool(send_fail(alert_channel))
                send_ms = round((time.monotonic() - t_send) * 1000.0, 3)
                if redis_write_ok:
                    next_state["fail_acknowledged"] = fail_ping_delivered
                    ack_status, _ = _persist_monitor_state_monotonic(
                        redis_client,
                        next_state,
                        now,
                        expected_token=written_token,
                        new_failure_ids=[],
                        new_observed_windows={},
                    )
                    if ack_status in ("superseded", "needs_fresh_fail", "already_acked"):
                        superseded = True
                        confirmed_delivery = False
                    else:
                        confirmed_delivery = fail_ping_delivered
                        if uncertain_ok_active and fail_ping_delivered and ack_status == "written":
                            if redis_uncertain_marker_id:
                                _clear_uncertain_ok(redis_client, redis_uncertain_marker_id)
                            if local_uncertain_marker_id:
                                _clear_local_uncertain_ok(env_var, local_uncertain_marker_id)
                else:
                    confirmed_delivery = fail_ping_delivered
            else:
                deduplicated = True
                confirmed_delivery = True

        if redis_client is not None and not superseded:
            _set_fallback_state(redis_client, env_var, next_state)

    return {
        **result,
        "ok_ping_sent": ok_ping_sent,
        "fail_ping_attempted": fail_ping_attempted,
        "fail_ping_delivered": fail_ping_delivered,
        "fail_ping_sent": fail_ping_delivered,
        "deduplicated": deduplicated,
        "superseded": superseded,
        "late_ok_reasserted_fail": late_ok_reasserted_fail,
        "unacked_fail_delivery": unacked_fail_delivery,
        "alert_channel": alert_channel,
        "state_persisted": redis_write_ok,
        "detection_ms": detection_ms,
        "send_ms": send_ms,
        "confirmed_delivery": confirmed_delivery,
    }
