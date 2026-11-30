/**
 * Client-side offline queue, 429 retry-after & waiting outbox, duplicate-send
 * protection, and ordered reconnect sync for `/admin/cu-labeling` (#13900, #14009).
 *
 * Server repeat-save rule verified in `backend/app/routes/admin_cu_labeling.py`:
 *   POST `/api/admin/cu-labeling/label` executes PostgreSQL
 *   `INSERT ... ON CONFLICT ON CONSTRAINT uq_cu_fact_labels_split_market_rater_role DO UPDATE`
 *   keyed on `(dataset_split, market_id, rater, role)`.
 *
 * Sealed-set hygiene:
 *   Cached queues strip `own_label`, `practice_feedback`, `pair_complete`,
 *   `peer_labels`, `third_opinion`, and `disagreeing_fact_fields` before writing
 *   to storage. `tiebreak` queues are never written to device storage.
 */

import { isAdminAuthError } from "@/lib/adminFetch";
import {
  normalizeRaterName,
  type CuLabelSubmitResponse,
  type CuPracticeFeedback,
  type CuPracticeStatus,
  type CuQueueItem,
  type CuQueueResponse,
  type CuRole,
  type CuScope,
  type CuSplit,
} from "@/lib/cuLabeling";

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export interface CuPendingSubmission {
  key: string;
  fingerprint: string;
  split: CuSplit;
  role: CuRole;
  rater: string;
  marketId: number;
  title: string;
  payload: Record<string, unknown>;
  queuedAt: string;
  rejectedError?: string | null;
  rejectedAt?: string | null;
}

export interface CuConfirmedSubmission {
  key: string;
  fingerprint: string;
  sentAt: string;
}

export interface CuQueueLoadResult {
  queue: CuQueueResponse | null;
  fromDeviceCache: boolean;
  offline: boolean;
}

export type CuSubmitOutcome =
  | {
      outcome: "sent";
      response: CuLabelSubmitResponse;
      pending: CuPendingSubmission[];
    }
  | {
      outcome: "queued_offline";
      pending: CuPendingSubmission[];
      rateLimited?: boolean;
      retryAfterSeconds?: number | null;
    }
  | {
      outcome: "duplicate_ignored";
      pending: CuPendingSubmission[];
    }
  | {
      outcome: "storage_refused";
      pending: CuPendingSubmission[];
      errorMessage: string;
    };

export interface CuFlushResult {
  sentCount: number;
  skippedDuplicateCount: number;
  remainingCount: number;
  sentMarketIds: number[];
  latestPracticeStatus: CuPracticeStatus | null;
  latestPracticeFeedback: CuPracticeFeedback | null;
  rejectedItems: CuPendingSubmission[];
  stoppedReason: "completed" | "offline" | "auth_required" | "rate_limited";
  retryAfterSeconds?: number | null;
  errorMessage: string | null;
}

export interface CuFlushProgress {
  index: number;
  total: number;
  marketId: number;
}

export interface CuOutboxFlusher {
  flush: (opts?: {
    rater?: string;
    onProgress?: (progress: CuFlushProgress) => void;
  }) => Promise<CuFlushResult>;
  isInFlight: (key: string) => boolean;
}

export const CU_DEVICE_QUEUE_STORAGE_PREFIX = "bainluck_cu_labeling_queue_v1";
export const CU_OUTBOX_STORAGE_KEY = "bainluck_cu_labeling_outbox_v1";
export const CU_SENT_LEDGER_SLOT = "cu_sent_v1";
export const CU_SELECTION_STORAGE_PREFIX = "bainluck_cu_labeling_selection_v1";

const MAX_CONFIRMED_LEDGER_ENTRIES = 500;
const TRANSIENT_HTTP_STATUSES = new Set([408, 429, 502, 503, 504, 522, 524]);
const directSubmitInFlightKeys = new Set<string>();

function getBrowserStorage(override?: StorageLike | null): StorageLike | null {
  if (override) return override;
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

export function getBrowserOnlineStatus(override?: boolean): boolean {
  if (typeof override === "boolean") return override;
  if (typeof navigator !== "undefined" && typeof navigator.onLine === "boolean") {
    return navigator.onLine;
  }
  return true;
}

function normalizedRaterKey(rater: string): string {
  return normalizeRaterName(rater).toLowerCase();
}

export function extractRetryAfterSeconds(err: unknown): number | null {
  if (!err || typeof err !== "object") return null;
  const status = (err as { status?: unknown }).status;
  if (status !== 429) return null;
  const body = (err as { body?: unknown }).body;
  if (typeof body === "string") {
    try {
      const parsed = JSON.parse(body) as { retry_after?: unknown };
      const val = Number(parsed?.retry_after);
      if (Number.isFinite(val) && val > 0) {
        return Math.min(60, Math.max(1, Math.ceil(val)));
      }
    } catch {
      const m = /"retry_after"\s*:\s*(\d+)/.exec(body);
      if (m) {
        return Math.min(60, Math.max(1, Number(m[1])));
      }
    }
  }
  return 3;
}

export function deviceQueueStorageKey(params: {
  rater: string;
  split: CuSplit;
  role: CuRole;
  scope: CuScope;
}): string {
  const effectiveRole: CuRole = params.split === "practice" ? "helper" : params.role;
  return `${CU_DEVICE_QUEUE_STORAGE_PREFIX}:${normalizedRaterKey(params.rater)}:${params.split}:${effectiveRole}:${params.scope}`;
}

export function cuSubmissionKey(params: {
  split: CuSplit;
  marketId: number;
  rater: string;
  role: CuRole;
}): string {
  const effectiveRole: CuRole = params.split === "practice" ? "helper" : params.role;
  return `${params.split}:${params.marketId}:${normalizedRaterKey(params.rater)}:${effectiveRole}`;
}

function stableJsonValue(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map(stableJsonValue);
  }
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    const sorted: Record<string, unknown> = {};
    for (const k of Object.keys(record).sort()) {
      sorted[k] = stableJsonValue(record[k]);
    }
    return sorted;
  }
  return value;
}

export function cuSubmissionFingerprint(payload: Record<string, unknown>): string {
  return JSON.stringify(stableJsonValue(payload));
}

export function isConnectionError(err: unknown, navigatorOnline = getBrowserOnlineStatus()): boolean {
  if (!navigatorOnline) return true;
  if (!err || typeof err !== "object") return false;

  const status = (err as { status?: unknown }).status;
  if (typeof status === "number") {
    return TRANSIENT_HTTP_STATUSES.has(status);
  }

  const name = (err as { name?: unknown }).name;
  if (name === "AbortError" || name === "TypeError") {
    return true;
  }
  if (err instanceof TypeError) {
    return true;
  }

  const message =
    typeof (err as { message?: unknown }).message === "string"
      ? (err as { message: string }).message.toLowerCase()
      : "";
  return (
    message.includes("failed to fetch") ||
    message.includes("networkerror") ||
    message.includes("network request failed") ||
    message.includes("load failed") ||
    message.includes("offline")
  );
}

/**
 * Strip any server-only / peer-answer fields before persisting a queue slice on
 * the device. Practice feedback is stripped too so right answers are never kept
 * locally before submission reaches the server.
 */
export function sanitizeQueueItemForDeviceCache(item: CuQueueItem): CuQueueItem {
  return {
    market_id: item.market_id,
    title: item.title,
    source: item.source,
    category: item.category,
    draw_bucket: item.draw_bucket ?? null,
    rules_text: item.rules_text,
    linked_start: item.linked_start ?? null,
    resolution_date: item.resolution_date ?? null,
    venue_url: item.venue_url,
    venue_link_label: item.venue_link_label,
    outcomes: Array.isArray(item.outcomes) ? item.outcomes : [],
    outcome_names: Array.isArray(item.outcome_names) ? item.outcome_names : [],
    subject_candidates: Array.isArray(item.subject_candidates) ? item.subject_candidates : [],
    date_candidates: Array.isArray(item.date_candidates) ? item.date_candidates : [],
    own_label: null,
    practice_feedback: null,
    pair_complete: false,
    peer_labels: [],
    third_opinion: null,
    disagreeing_fact_fields: [],
    is_retry: item.is_retry,
  };
}

export function sanitizeQueueForDeviceCache(queue: CuQueueResponse): CuQueueResponse {
  return {
    ...queue,
    items: (queue.items || []).map(sanitizeQueueItemForDeviceCache),
  };
}

export function saveDeviceQueue(
  queue: CuQueueResponse,
  storageOverride?: StorageLike | null
): void {
  const storage = getBrowserStorage(storageOverride);
  if (!storage || !normalizeRaterName(queue.rater)) return;

  const key = deviceQueueStorageKey({
    rater: queue.rater,
    split: queue.split,
    role: queue.role,
    scope: queue.scope,
  });

  if (queue.role === "tiebreak") {
    try {
      storage.removeItem(key);
    } catch {
      // Ignore storage errors cleanly.
    }
    return;
  }

  try {
    storage.setItem(key, JSON.stringify(sanitizeQueueForDeviceCache(queue)));
  } catch {
    // Ignore quota or storage restriction failures cleanly.
  }
}

export function loadDeviceQueue(
  params: {
    rater: string;
    split: CuSplit;
    role: CuRole;
    scope: CuScope;
  },
  storageOverride?: StorageLike | null
): CuQueueResponse | null {
  if (params.role === "tiebreak" && params.split !== "practice") {
    return null;
  }
  const storage = getBrowserStorage(storageOverride);
  if (!storage || !normalizeRaterName(params.rater)) return null;

  try {
    const raw = storage.getItem(deviceQueueStorageKey(params));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as CuQueueResponse;
    if (!parsed || !Array.isArray(parsed.items)) return null;
    return sanitizeQueueForDeviceCache(parsed);
  } catch {
    return null;
  }
}

export function removeMarketFromQueue(
  queue: CuQueueResponse,
  marketId: number,
  opts: { incrementCompletedOnServer: boolean }
): CuQueueResponse {
  const nextItems = (queue.items || []).filter((item) => item.market_id !== marketId);
  const removed = nextItems.length !== (queue.items || []).length;
  const bumped = opts.incrementCompletedOnServer && removed;
  const nextSummary = queue.own_revision_summary
    ? {
        ...queue.own_revision_summary,
        total_finished: bumped
          ? queue.own_revision_summary.total_finished + 1
          : queue.own_revision_summary.total_finished,
      }
    : undefined;
  return {
    ...queue,
    items: nextItems,
    remaining: nextItems.length,
    completed_by_rater: bumped
      ? queue.completed_by_rater + 1
      : queue.completed_by_rater,
    ...(nextSummary ? { own_revision_summary: nextSummary } : {}),
  };
}

export function applyPendingOutboxToQueue(
  queue: CuQueueResponse,
  pending: ReadonlyArray<CuPendingSubmission>
): CuQueueResponse {
  const raterKey = normalizedRaterKey(queue.rater);
  const effectiveRole: CuRole = queue.split === "practice" ? "helper" : queue.role;
  const queuedMarketIds = new Set(
    pending
      .filter(
        (entry) =>
          entry.split === queue.split &&
          entry.role === effectiveRole &&
          normalizedRaterKey(entry.rater) === raterKey
      )
      .map((entry) => entry.marketId)
  );
  if (queuedMarketIds.size === 0) {
    return queue;
  }
  const nextItems = (queue.items || []).filter((item) => !queuedMarketIds.has(item.market_id));
  return {
    ...queue,
    items: nextItems,
    remaining: nextItems.length,
  };
}

export function loadPendingSubmissions(
  storageOverride?: StorageLike | null
): CuPendingSubmission[] {
  const storage = getBrowserStorage(storageOverride);
  if (!storage) return [];
  try {
    const raw = storage.getItem(CU_OUTBOX_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is CuPendingSubmission =>
        Boolean(item) &&
        typeof item.key === "string" &&
        typeof item.fingerprint === "string" &&
        typeof item.marketId === "number" &&
        typeof item.payload === "object" &&
        item.payload !== null
    );
  } catch {
    return [];
  }
}

export function savePendingSubmissions(
  items: ReadonlyArray<CuPendingSubmission>,
  storageOverride?: StorageLike | null
): boolean {
  const storage = getBrowserStorage(storageOverride);
  if (!storage) return false;
  try {
    if (items.length === 0) {
      storage.removeItem(CU_OUTBOX_STORAGE_KEY);
    } else {
      storage.setItem(CU_OUTBOX_STORAGE_KEY, JSON.stringify(items));
    }
    return true;
  } catch {
    return false;
  }
}

export function getPendingSubmissionsForRater(
  rater: string,
  storageOverride?: StorageLike | null
): CuPendingSubmission[] {
  const raterKey = normalizedRaterKey(rater);
  if (!raterKey) return [];
  return loadPendingSubmissions(storageOverride).filter(
    (entry) => normalizedRaterKey(entry.rater) === raterKey
  );
}

function loadConfirmedSubmissions(
  storageOverride?: StorageLike | null
): CuConfirmedSubmission[] {
  const storage = getBrowserStorage(storageOverride);
  if (!storage) return [];
  try {
    const raw = storage.getItem(CU_SENT_LEDGER_SLOT);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is CuConfirmedSubmission =>
        Boolean(item) &&
        typeof item.key === "string" &&
        typeof item.fingerprint === "string"
    );
  } catch {
    return [];
  }
}

export function hasConfirmedSubmission(
  key: string,
  fingerprint: string,
  storageOverride?: StorageLike | null
): boolean {
  return loadConfirmedSubmissions(storageOverride).some(
    (item) => item.key === key && item.fingerprint === fingerprint
  );
}

export function recordConfirmedSubmission(
  key: string,
  fingerprint: string,
  storageOverride?: StorageLike | null,
  sentAt = new Date().toISOString()
): void {
  const storage = getBrowserStorage(storageOverride);
  if (!storage) return;
  const filtered = loadConfirmedSubmissions(storage).filter((item) => item.key !== key);
  filtered.push({ key, fingerprint, sentAt });
  const bounded =
    filtered.length > MAX_CONFIRMED_LEDGER_ENTRIES
      ? filtered.slice(filtered.length - MAX_CONFIRMED_LEDGER_ENTRIES)
      : filtered;
  try {
    storage.setItem(CU_SENT_LEDGER_SLOT, JSON.stringify(bounded));
  } catch {
    // Ignore storage errors cleanly.
  }
}

export function removePendingSubmissionByKey(
  key: string,
  storageOverride?: StorageLike | null
): CuPendingSubmission[] {
  const next = loadPendingSubmissions(storageOverride).filter((item) => item.key !== key);
  savePendingSubmissions(next, storageOverride);
  return next;
}

export function markPendingSubmissionRejected(
  key: string,
  errorMessage: string,
  storageOverride?: StorageLike | null
): CuPendingSubmission[] {
  const now = new Date().toISOString();
  const next = loadPendingSubmissions(storageOverride).map((item) =>
    item.key === key
      ? { ...item, rejectedError: errorMessage, rejectedAt: now }
      : item
  );
  savePendingSubmissions(next, storageOverride);
  return next;
}

export function clearPendingSubmissionRejection(
  key: string,
  storageOverride?: StorageLike | null
): CuPendingSubmission[] {
  const next = loadPendingSubmissions(storageOverride).map((item) =>
    item.key === key ? { ...item, rejectedError: null, rejectedAt: null } : item
  );
  savePendingSubmissions(next, storageOverride);
  return next;
}

export function enqueuePendingSubmission(
  entry: CuPendingSubmission,
  storageOverride?: StorageLike | null
): {
  enqueued: boolean;
  reason?: "already_sent" | "storage_failed";
  pending: CuPendingSubmission[];
} {
  if (hasConfirmedSubmission(entry.key, entry.fingerprint, storageOverride)) {
    return {
      enqueued: false,
      reason: "already_sent",
      pending: loadPendingSubmissions(storageOverride),
    };
  }
  const existing = loadPendingSubmissions(storageOverride);
  const idx = existing.findIndex((item) => item.key === entry.key);
  const cleanEntry: CuPendingSubmission = {
    ...entry,
    rejectedError: null,
    rejectedAt: null,
  };
  const next =
    idx >= 0
      ? existing.map((item, i) => (i === idx ? cleanEntry : item))
      : [...existing, cleanEntry];
  if (!savePendingSubmissions(next, storageOverride)) {
    return {
      enqueued: false,
      reason: "storage_failed",
      pending: existing,
    };
  }
  return { enqueued: true, pending: next };
}

export async function loadQueueWithOfflineFallback(params: {
  rater: string;
  split: CuSplit;
  role: CuRole;
  scope: CuScope;
  fetchQueue: () => Promise<CuQueueResponse>;
  storage?: StorageLike | null;
  isOnline?: boolean;
}): Promise<CuQueueLoadResult> {
  const storage = getBrowserStorage(params.storage);
  const online = getBrowserOnlineStatus(params.isOnline);
  const pending = loadPendingSubmissions(storage);

  if (online) {
    try {
      const serverQueue = await params.fetchQueue();
      saveDeviceQueue(serverQueue, storage);
      return {
        queue: applyPendingOutboxToQueue(serverQueue, pending),
        fromDeviceCache: false,
        offline: false,
      };
    } catch (err) {
      if (!isConnectionError(err, getBrowserOnlineStatus(params.isOnline))) {
        throw err;
      }
    }
  }

  const cached = loadDeviceQueue(
    {
      rater: params.rater,
      split: params.split,
      role: params.role,
      scope: params.scope,
    },
    storage
  );
  if (!cached) {
    return { queue: null, fromDeviceCache: false, offline: true };
  }
  return {
    queue: applyPendingOutboxToQueue(cached, pending),
    fromDeviceCache: true,
    offline: true,
  };
}

export function createCuOutboxFlusher(deps: {
  sendLabel: (payload: Record<string, unknown>) => Promise<CuLabelSubmitResponse>;
  storage?: StorageLike | null;
  isOnline?: () => boolean;
}): CuOutboxFlusher {
  let activePromise: Promise<CuFlushResult> | null = null;
  const inFlightKeys = new Set<string>();

  const runFlush = async (opts?: {
    rater?: string;
    onProgress?: (progress: CuFlushProgress) => void;
  }): Promise<CuFlushResult> => {
    const storage = getBrowserStorage(deps.storage);
    const targetRaterKey = opts?.rater ? normalizedRaterKey(opts.rater) : null;
    const allPending = loadPendingSubmissions(storage);
    const scopedPending = targetRaterKey
      ? allPending.filter((item) => normalizedRaterKey(item.rater) === targetRaterKey)
      : allPending;
    const queue = scopedPending.filter((item) => !item.rejectedError);
    const rejectedItems: CuPendingSubmission[] = scopedPending.filter((item) => Boolean(item.rejectedError));

    if (queue.length === 0) {
      return {
        sentCount: 0,
        skippedDuplicateCount: 0,
        remainingCount: rejectedItems.length,
        sentMarketIds: [],
        latestPracticeStatus: null,
        latestPracticeFeedback: null,
        rejectedItems,
        stoppedReason: "completed",
        errorMessage: null,
      };
    }

    const checkOnline = () => getBrowserOnlineStatus(deps.isOnline ? deps.isOnline() : undefined);
    if (!checkOnline()) {
      return {
        sentCount: 0,
        skippedDuplicateCount: 0,
        remainingCount: queue.length + rejectedItems.length,
        sentMarketIds: [],
        latestPracticeStatus: null,
        latestPracticeFeedback: null,
        rejectedItems,
        stoppedReason: "offline",
        errorMessage: null,
      };
    }

    let sentCount = 0;
    let skippedDuplicateCount = 0;
    const sentMarketIds: number[] = [];
    let latestPracticeStatus: CuPracticeStatus | null = null;
    let latestPracticeFeedback: CuPracticeFeedback | null = null;

    for (let idx = 0; idx < queue.length; idx += 1) {
      const item = queue[idx];
      if (!checkOnline()) {
        return {
          sentCount,
          skippedDuplicateCount,
          remainingCount: queue.length - idx + rejectedItems.length,
          sentMarketIds,
          latestPracticeStatus,
          latestPracticeFeedback,
          rejectedItems,
          stoppedReason: "offline",
          errorMessage: null,
        };
      }

      if (hasConfirmedSubmission(item.key, item.fingerprint, storage)) {
        removePendingSubmissionByKey(item.key, storage);
        skippedDuplicateCount += 1;
        continue;
      }

      if (inFlightKeys.has(item.key)) {
        continue;
      }

      opts?.onProgress?.({
        index: idx + 1,
        total: queue.length,
        marketId: item.marketId,
      });

      inFlightKeys.add(item.key);
      try {
        const resp = await deps.sendLabel(item.payload);
        recordConfirmedSubmission(item.key, item.fingerprint, storage);
        removePendingSubmissionByKey(item.key, storage);
        sentCount += 1;
        sentMarketIds.push(item.marketId);
        if (resp.practice_status) {
          latestPracticeStatus = resp.practice_status;
        }
        if (item.split === "practice" && resp.practice_feedback) {
          latestPracticeFeedback = resp.practice_feedback;
        }
      } catch (err) {
        if (isAdminAuthError(err)) {
          return {
            sentCount,
            skippedDuplicateCount,
            remainingCount: queue.length - idx + rejectedItems.length,
            sentMarketIds,
            latestPracticeStatus,
            latestPracticeFeedback,
            rejectedItems,
            stoppedReason: "auth_required",
            errorMessage:
              "Your admin session needs to be renewed before sending waiting answers. Nothing was lost.",
          };
        }
        const retryAfter = extractRetryAfterSeconds(err);
        if (retryAfter !== null) {
          return {
            sentCount,
            skippedDuplicateCount,
            remainingCount: queue.length - idx + rejectedItems.length,
            sentMarketIds,
            latestPracticeStatus,
            latestPracticeFeedback,
            rejectedItems,
            stoppedReason: "rate_limited",
            retryAfterSeconds: retryAfter,
            errorMessage: null,
          };
        }
        if (isConnectionError(err, checkOnline())) {
          return {
            sentCount,
            skippedDuplicateCount,
            remainingCount: queue.length - idx + rejectedItems.length,
            sentMarketIds,
            latestPracticeStatus,
            latestPracticeFeedback,
            rejectedItems,
            stoppedReason: "offline",
            errorMessage: null,
          };
        }
        const reason =
          err instanceof Error
            ? err.message
            : "The server refused this answer.";
        markPendingSubmissionRejected(item.key, reason, storage);
        rejectedItems.push({
          ...item,
          rejectedError: reason,
          rejectedAt: new Date().toISOString(),
        });
      } finally {
        inFlightKeys.delete(item.key);
      }
    }

    const remainingAfter = targetRaterKey
      ? getPendingSubmissionsForRater(targetRaterKey, storage).length
      : loadPendingSubmissions(storage).length;

    return {
      sentCount,
      skippedDuplicateCount,
      remainingCount: remainingAfter,
      sentMarketIds,
      latestPracticeStatus,
      latestPracticeFeedback,
      rejectedItems,
      stoppedReason: "completed",
      errorMessage: null,
    };
  };

  return {
    flush: (opts) => {
      if (activePromise) return activePromise;
      activePromise = runFlush(opts).finally(() => {
        activePromise = null;
      });
      return activePromise;
    },
    isInFlight: (key: string) => inFlightKeys.has(key),
  };
}

export async function submitOrQueueLabel(params: {
  split: CuSplit;
  role: CuRole;
  rater: string;
  marketId: number;
  title: string;
  payload: Record<string, unknown>;
  sendLabel: (payload: Record<string, unknown>) => Promise<CuLabelSubmitResponse>;
  storage?: StorageLike | null;
  isOnline?: boolean;
  flusher?: CuOutboxFlusher;
}): Promise<CuSubmitOutcome> {
  const storage = getBrowserStorage(params.storage);
  const online = getBrowserOnlineStatus(params.isOnline);
  const key = cuSubmissionKey({
    split: params.split,
    marketId: params.marketId,
    rater: params.rater,
    role: params.role,
  });
  const fingerprint = cuSubmissionFingerprint(params.payload);

  if (
    directSubmitInFlightKeys.has(key) ||
    params.flusher?.isInFlight(key) ||
    hasConfirmedSubmission(key, fingerprint, storage)
  ) {
    return {
      outcome: "duplicate_ignored",
      pending: loadPendingSubmissions(storage),
    };
  }

  const entry: CuPendingSubmission = {
    key,
    fingerprint,
    split: params.split,
    role: params.split === "practice" ? "helper" : params.role,
    rater: normalizeRaterName(params.rater),
    marketId: params.marketId,
    title: params.title,
    payload: params.payload,
    queuedAt: new Date().toISOString(),
  };

  if (!online) {
    const queued = enqueuePendingSubmission(entry, storage);
    if (!queued.enqueued) {
      if (queued.reason === "already_sent") {
        return { outcome: "duplicate_ignored", pending: queued.pending };
      }
      return {
        outcome: "storage_refused",
        pending: queued.pending,
        errorMessage:
          "This device refused to save your answer locally. Stay on this card and reconnect before moving on.",
      };
    }
    return { outcome: "queued_offline", pending: queued.pending };
  }

  directSubmitInFlightKeys.add(key);
  try {
    const response = await params.sendLabel(params.payload);
    recordConfirmedSubmission(key, fingerprint, storage);
    const remaining = removePendingSubmissionByKey(key, storage);
    return { outcome: "sent", response, pending: remaining };
  } catch (err) {
    const retryAfter = extractRetryAfterSeconds(err);
    if (isConnectionError(err, getBrowserOnlineStatus(params.isOnline))) {
      const queued = enqueuePendingSubmission(entry, storage);
      if (!queued.enqueued) {
        if (queued.reason === "already_sent") {
          return { outcome: "duplicate_ignored", pending: queued.pending };
        }
        return {
          outcome: "storage_refused",
          pending: queued.pending,
          errorMessage:
            "Could not reach the server, and this device refused to store the answer locally. Nothing was saved; stay on this card and try again.",
        };
      }
      return {
        outcome: "queued_offline",
        pending: queued.pending,
        rateLimited: retryAfter !== null,
        retryAfterSeconds: retryAfter,
      };
    }
    throw err;
  } finally {
    directSubmitInFlightKeys.delete(key);
  }
}

export function formatPendingCountLabel(count: number): string {
  if (count === 1) return "1 answer waiting to send";
  return `${count} answers waiting to send`;
}

export function formatSyncCompleteMessage(sentCount: number): string {
  if (sentCount === 1) {
    return "All waiting answers are in (1 sent to the server).";
  }
  return `All waiting answers are in (${sentCount} sent to the server).`;
}

export function saveLastSelection(
  params: { rater: string; split: CuSplit; role: CuRole; scope: CuScope },
  storageOverride?: StorageLike | null
): void {
  const storage = getBrowserStorage(storageOverride);
  const raterKey = normalizedRaterKey(params.rater);
  if (!storage || !raterKey || params.role === "tiebreak") return;
  try {
    storage.setItem(
      `${CU_SELECTION_STORAGE_PREFIX}:${raterKey}`,
      JSON.stringify({ split: params.split, role: params.role, scope: params.scope })
    );
  } catch {
    // Ignore storage restriction errors.
  }
}

export function loadLastSelection(
  rater: string,
  storageOverride?: StorageLike | null
): { split: CuSplit; role: CuRole; scope: CuScope } | null {
  const storage = getBrowserStorage(storageOverride);
  const raterKey = normalizedRaterKey(rater);
  if (!storage || !raterKey) return null;
  try {
    const raw = storage.getItem(`${CU_SELECTION_STORAGE_PREFIX}:${raterKey}`);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { split?: unknown; role?: unknown; scope?: unknown };
    if (
      (parsed.split === "practice" || parsed.split === "sealed" || parsed.split === "dev") &&
      (parsed.role === "helper" || parsed.role === "primary" || parsed.role === "second") &&
      (parsed.scope === "shared_100" || parsed.scope === "all")
    ) {
      return { split: parsed.split, role: parsed.role, scope: parsed.scope };
    }
    return null;
  } catch {
    return null;
  }
}
