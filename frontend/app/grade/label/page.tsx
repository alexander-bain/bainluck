"use client";

/**
 * #11996 (506: A) — /grade/label: one simple phone-first labeling page for every
 * kind of labeling (`True / False / Can't tell`, `Card A / Tie / Card B`, `Keep / Fix / Drop`).
 * Reuses existing `ranking_grades` storage (no new table, no auth changes).
 */

import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useOptionalAuthContext } from "@/components/AuthProvider";
import Link from "next/link";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import FunProgressPanel from "@/components/admin/FunProgressPanel";
import AdminAuthProvider, { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import UnifiedLabelCard, { formatLabelCardEyebrowDate } from "@/components/admin/UnifiedLabelCard";
import {
  FunChoice, FUN_CHOICE, FUN_SURFACE, validFunChoiceBatch, choiceConsistency,
} from "@/components/admin/FunChoice";
import DiscoverRound, { DiscoverRow } from "@/components/admin/DiscoverRound";
import PlayedCardTask, { isPlayedCard, pastPlay } from "@/components/admin/PlayedCardTask";
import SearchLabelTask, { type SearchPreview } from "@/components/admin/SearchLabelTask";
import { sanitizeSearchEvalItems, type SearchEvalBatchResponse } from "@/lib/searchEval";
import { EarningsStrip, useCardEarnings, validEarning, type EarningsView } from "@/components/admin/LabelEarnings";
import LabelProgress, { FlagUpdates, LocalLabelProgress } from "@/components/admin/LabelProgress";
import { useVisibleLabelTime } from "@/lib/ranking/useVisibleLabelTime";
import { useLocalInbox, type LocalInbox } from "@/lib/ranking/localSearchLabel";
import { adminFetch, adminFetchJSON, isAdminAuthError } from "@/lib/adminFetch";
import { describeLoadFailure } from "@/lib/loadFailure";
import { setDiscoverLearningGate } from "@/lib/discoverInteractions";
import { sha256Hex } from "@/lib/sha256";
import { handleGradeDeckReadError, saveWithOneRetry } from "@/lib/ranking/gradeSession";
import {
  FIX_REASON_OPTIONS,
  MAX_FIX_NOTE_INPUT_LENGTH,
  MAX_OPTIONAL_NOTE_INPUT_LENGTH,
  formatFixReasonNote,
} from "@/lib/ranking/fixReasons";
import {
  OTHER_GRADING_PROBE_TIMEOUT_MS,
  loadWaitingAdminGradingRows,
  type OtherGradingRow,
} from "@/lib/ranking/otherGradingInbox373";
import {
  GRADER_NAME_STORAGE_KEY,
  answerBadgeClass,
  assignedBreakdown,
  batchDetailPath,
  batchFromSearch,
  batchSummaryPath,
  batchesPath,
  formatAnswerLabel,
  formatPeerMatchLine,
  formatPlainCheckResultLines,
  guideSeenStorageKey,
  hasCardWords,
  inboxBreakdown,
  labelRequestInit,
  markExamplesCompleted,
  markGuideSeen,
  normalizeLabelerName,
  readCompletedExamplesMap,
  readSeenGuideMap,
  type AnswerCheckFeedback,
  type CheckScoreSummary,
  type FlaggedChange,
  type InboxSlot,
  type LabelChoiceSpec,
  type UnifiedBatchDetailResponse,
  type UnifiedBatchListResponse,
  type UnifiedBatchSummaryOption,
  type UnifiedLabelAnswerResponse,
  type UnifiedLabelExample,
  type UnifiedLabelSummaryResponse,
} from "@/lib/ranking/unifiedLabelSession";
import { useRetryNotice } from "@/lib/ranking/useRetryNotice";
import { itemLacksCardWords } from "@/lib/ranking/noWordsRule";
import { resolveWhoIsGrading } from "@/lib/ranking/whoIsGrading";

type Stage = "intro" | "guide" | "examples" | "batch" | "summary";

const CHOICE_KEY_HINTS = ["1", "2", "3", "4", "5"];
const PAIR_RETRO_PREFIX = "label-pair-retro-";
const IDEAS_PREFIX = "label-guess-ideas-v1-";

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

function isNonNegSafeInt(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function remainingItemsForBatch(b: {
  total_items: number;
  completed_count: number;
  withdrawn_triples?: number;
}): number {
  const withdrawn =
    typeof b.withdrawn_triples === "number" && b.withdrawn_triples > 0
      ? b.withdrawn_triples
      : 0;
  return Math.max(0, Math.max(0, b.total_items - withdrawn * 3) - b.completed_count);
}

function sumCountMap(value: unknown): number | null {
  if (!isPlainRecord(value)) return null;
  let total = 0;
  for (const v of Object.values(value)) {
    if (!isNonNegSafeInt(v)) return null;
    total += v;
  }
  return Number.isSafeInteger(total) ? total : null;
}

/**
 * Real server ``unified_labeling._summarize_answer_counts`` counts ``great``
 * both inside ``keep`` and in ``great`` (inclusive keep).
 */
function inclusiveAnswerCountTotal(value: unknown): number | null {
  if (!isPlainRecord(value)) return null;
  const total = sumCountMap(value);
  if (total === null) return null;
  const great = value.great === undefined ? 0 : value.great;
  const keep = value.keep === undefined ? 0 : value.keep;
  if (!isNonNegSafeInt(great) || !isNonNegSafeInt(keep)) return null;
  if (great > keep) return null;
  return total - great;
}

function countMapsEqual(
  a: Record<string, unknown>,
  b: Record<string, unknown>,
): boolean {
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
  for (const k of keys) {
    if ((a[k] ?? 0) !== (b[k] ?? 0)) return false;
  }
  return true;
}

function matchesTrustedGrader(
  actual: unknown,
  expectedGrader: string | null,
): boolean {
  if (expectedGrader) {
    return typeof actual === "string" && actual.trim() === expectedGrader;
  }
  return actual === undefined;
}

function maxRetroWithdrawalDrop(
  totalItems: number,
  currentWithdrawn: number,
  refreshedWithdrawn: number,
  baselineCompleted: number,
  pendingPairKeys: ReadonlySet<string> | null,
  pendingSingleKeys: ReadonlySet<string> | null,
  sessionAnswers: ReadonlyMap<string, { role: "single" | "pair"; bucket: string }>,
  confirmedKeys?: ReadonlySet<string>,
): number {
  const totalTriples = Math.floor(totalItems / 3);
  const activeTriplesBefore = Math.max(0, totalTriples - currentWithdrawn);
  const maxNewlyWithdrawn = Math.min(Math.max(0, refreshedWithdrawn), activeTriplesBefore);
  if (maxNewlyWithdrawn <= 0) return 0;
  const isAnswered = (key: string) => sessionAnswers.has(key) || Boolean(confirmedKeys?.has(key));
  if (pendingPairKeys && pendingPairKeys.size > 0) {
    let remainingPairsBefore = 0;
    pendingPairKeys.forEach((key) => {
      if (!isAnswered(key)) remainingPairsBefore += 1;
    });
    const answeredPairsBefore = Math.max(0, activeTriplesBefore - remainingPairsBefore);
    return maxNewlyWithdrawn * 2 + Math.min(maxNewlyWithdrawn, answeredPairsBefore);
  }
  if (pendingSingleKeys && pendingSingleKeys.size > 0) {
    let remainingSinglesBefore = 0;
    pendingSingleKeys.forEach((key) => {
      if (!isAnswered(key)) remainingSinglesBefore += 1;
    });
    const activeSinglesBefore = activeTriplesBefore * 2;
    const maxAnsweredPairsBefore = Math.max(
      0,
      baselineCompleted + remainingSinglesBefore - activeSinglesBefore,
    );
    return maxNewlyWithdrawn * 2 + Math.min(maxNewlyWithdrawn, maxAnsweredPairsBefore);
  }
  return maxNewlyWithdrawn * 3;
}

const RETRO_GUARD_STORAGE_KEY = "bainluck_retro_guard_v1";
const RETRO_GUARD_TTL_MS = 24 * 60 * 60 * 1000;
const RETRO_GUARD_MAX_ENTRIES = 20;
type StoredRetroGuard = {
  exp: number;
  floor: number;
  total: number;
  withdrawn: number;
  pendingPairs: number | null;
  pendingSingles: number | null;
  keyHashes: string[];
};
const retroGuardMemoryFallback = new Map<string, StoredRetroGuard>();

function pruneRetroGuardMap(
  entries: Record<string, StoredRetroGuard>,
  now: number,
): Record<string, StoredRetroGuard> {
  const valid = Object.entries(entries).filter(
    ([, v]) =>
      v &&
      typeof v === "object" &&
      typeof v.exp === "number" &&
      v.exp > now &&
      typeof v.floor === "number" &&
      Number.isSafeInteger(v.floor) &&
      v.floor >= 0 &&
      typeof v.total === "number" &&
      Number.isSafeInteger(v.total) &&
      v.total >= 0 &&
      typeof v.withdrawn === "number" &&
      Number.isSafeInteger(v.withdrawn) &&
      v.withdrawn >= 0 &&
      Array.isArray(v.keyHashes),
  );
  valid.sort((a, b) => b[1].exp - a[1].exp);
  return Object.fromEntries(valid.slice(0, RETRO_GUARD_MAX_ENTRIES));
}

function pruneRetroFallback(now: number): void {
  retroGuardMemoryFallback.forEach((v, k) => {
    if (!v || v.exp <= now) retroGuardMemoryFallback.delete(k);
  });
  if (retroGuardMemoryFallback.size > RETRO_GUARD_MAX_ENTRIES) {
    const ordered = Array.from(retroGuardMemoryFallback.entries()).sort(
      (a, b) => b[1].exp - a[1].exp,
    );
    retroGuardMemoryFallback.clear();
    for (const [k, v] of ordered.slice(0, RETRO_GUARD_MAX_ENTRIES)) {
      retroGuardMemoryFallback.set(k, v);
    }
  }
}

function retroScopeHash(
  graderKey: string | null | undefined,
  batchId: string,
  assignmentSha: string | null | undefined,
): string | null {
  const cleanGrader = typeof graderKey === "string" ? graderKey.trim() : "";
  const cleanSha = typeof assignmentSha === "string" ? assignmentSha.trim() : "";
  if (!cleanGrader || !cleanSha || !batchId.startsWith(PAIR_RETRO_PREFIX)) return null;
  return sha256Hex(`${cleanGrader}\0${batchId}\0${cleanSha}`);
}

function retroKeyHash(scopeHash: string, itemKey: string): string {
  return sha256Hex(`${scopeHash}\0${itemKey}`);
}

function readRetroGuard(
  graderKey: string | null | undefined,
  batchId: string,
  assignmentSha: string | null | undefined,
): {
  scopeHash: string;
  floor: number;
  total: number;
  withdrawn: number;
  pendingPairs: number | null;
  pendingSingles: number | null;
  keyHashes: Set<string>;
} | null {
  const scopeHash = retroScopeHash(graderKey, batchId, assignmentSha);
  if (!scopeHash) return null;
  const now = Date.now();
  let stored: StoredRetroGuard | undefined;
  try {
    const raw = localStorage.getItem(RETRO_GUARD_STORAGE_KEY);
    if (raw) {
      const parsed = pruneRetroGuardMap(JSON.parse(raw) as Record<string, StoredRetroGuard>, now);
      stored = parsed[scopeHash];
    }
  } catch {
    stored = undefined;
  }
  pruneRetroFallback(now);
  const mem = retroGuardMemoryFallback.get(scopeHash);
  if (!stored && !mem) return null;
  const newer =
    mem && (!stored || mem.exp >= stored.exp) ? mem : stored!;
  const keyHashes = new Set<string>([
    ...(stored?.keyHashes ?? []),
    ...(mem?.keyHashes ?? []),
  ]);
  const sameWithdrawn =
    stored && mem && stored.withdrawn === mem.withdrawn;
  return {
    scopeHash,
    floor: sameWithdrawn ? Math.max(stored!.floor, mem!.floor) : newer.floor,
    total: Math.max(stored?.total ?? 0, mem?.total ?? 0),
    withdrawn: newer.withdrawn,
    pendingPairs: newer.pendingPairs,
    pendingSingles: newer.pendingSingles,
    keyHashes,
  };
}

function writeRetroGuard(
  graderKey: string | null | undefined,
  batchId: string,
  assignmentSha: string | null | undefined,
  update: {
    floor: number;
    total: number;
    withdrawn: number;
    pendingPairs: number | null;
    pendingSingles: number | null;
    itemKey?: string;
    replaceBaseline?: boolean;
  },
): boolean {
  const scopeHash = retroScopeHash(graderKey, batchId, assignmentSha);
  if (!scopeHash) return true;
  const now = Date.now();
  const prev = readRetroGuard(graderKey, batchId, assignmentSha);
  const keyHashes = new Set<string>(prev?.keyHashes ?? []);
  if (update.itemKey) {
    keyHashes.add(retroKeyHash(scopeHash, update.itemKey));
  }
  const keepPrevFloor =
    prev && !update.replaceBaseline && prev.withdrawn === update.withdrawn;
  const nextEntry: StoredRetroGuard = {
    exp: now + RETRO_GUARD_TTL_MS,
    floor: keepPrevFloor ? Math.max(prev.floor, update.floor) : update.floor,
    total: Math.max(prev?.total ?? 0, update.total),
    withdrawn: update.withdrawn,
    pendingPairs: update.pendingPairs,
    pendingSingles: update.pendingSingles,
    keyHashes: Array.from(keyHashes).slice(-200),
  };
  try {
    const raw = localStorage.getItem(RETRO_GUARD_STORAGE_KEY);
    const parsed = raw
      ? pruneRetroGuardMap(JSON.parse(raw) as Record<string, StoredRetroGuard>, now)
      : {};
    parsed[scopeHash] = nextEntry;
    localStorage.setItem(
      RETRO_GUARD_STORAGE_KEY,
      JSON.stringify(pruneRetroGuardMap(parsed, now)),
    );
    return true;
  } catch {
    retroGuardMemoryFallback.set(scopeHash, nextEntry);
    pruneRetroFallback(now);
    return false;
  }
}

function maxDropFromRetroCounts(
  totalItems: number,
  currentWithdrawn: number,
  refreshedWithdrawn: number,
  baselineCompleted: number,
  remainingPairsBefore: number | null,
  remainingSinglesBefore: number | null,
): number {
  const totalTriples = Math.floor(totalItems / 3);
  const activeTriplesBefore = Math.max(0, totalTriples - currentWithdrawn);
  const maxNewlyWithdrawn = Math.min(Math.max(0, refreshedWithdrawn), activeTriplesBefore);
  if (maxNewlyWithdrawn <= 0) return 0;
  if (remainingPairsBefore !== null) {
    const answeredPairsBefore = Math.max(0, activeTriplesBefore - remainingPairsBefore);
    return maxNewlyWithdrawn * 2 + Math.min(maxNewlyWithdrawn, answeredPairsBefore);
  }
  if (remainingSinglesBefore !== null) {
    const activeSinglesBefore = activeTriplesBefore * 2;
    const maxAnsweredPairsBefore = Math.max(
      0,
      baselineCompleted + remainingSinglesBefore - activeSinglesBefore,
    );
    return maxNewlyWithdrawn * 2 + Math.min(maxNewlyWithdrawn, maxAnsweredPairsBefore);
  }
  return maxNewlyWithdrawn * 3;
}

function isValidPairRetroDetail(
  detail: UnifiedBatchDetailResponse,
  expectedGrader: string | null,
  listed?: { completed_count: number; total_items: number; withdrawn_triples?: number },
  confirmedKeys?: ReadonlySet<string>,
): boolean {
  const hasValidSha =
    typeof detail.assignment_sha256 === "string" &&
    detail.assignment_sha256.trim().length > 0;
  const hasMatchingGrader =
    expectedGrader !== null &&
    expectedGrader.trim().length > 0 &&
    typeof detail.grader === "string" &&
    detail.grader.trim().length > 0 &&
    matchesTrustedGrader(detail.grader, expectedGrader);
  if (
    listed &&
    (detail.already_completed < listed.completed_count ||
      (listed.completed_count >= listed.total_items && detail.items.length > 0) ||
      (typeof listed.withdrawn_triples === "number" &&
        listed.withdrawn_triples !== (detail.withdrawn_triples ?? 0)))
  ) {
    return false;
  }
  if (confirmedKeys && detail.items.some((it) => confirmedKeys.has(it.item_key))) {
    return false;
  }
  const guard = readRetroGuard(detail.grader, detail.batch_id, detail.assignment_sha256);
  if (guard) {
    if (
      detail.items.some((it) => guard.keyHashes.has(retroKeyHash(guard.scopeHash, it.item_key)))
    ) {
      return false;
    }
    const maxDrop = maxDropFromRetroCounts(
      detail.total_items,
      guard.withdrawn,
      typeof detail.withdrawn_triples === "number" ? detail.withdrawn_triples : 0,
      guard.floor,
      guard.pendingPairs,
      guard.pendingSingles,
    );
    if (detail.already_completed < guard.floor - maxDrop) {
      return false;
    }
  }
  return hasValidSha && hasMatchingGrader;
}

function isValidTrackedSummary(
  res: unknown,
  opts: {
    batchId: string;
    surface: string;
    expectedGrader: string | null;
    expectedBatchTotal: number;
    isPairRetro: boolean;
    minDoneCount?: number;
    expectedDoneCount?: number;
    expectedWithdrawnTriples?: number;
    sessionRoleMinCounts?: {
      single: Record<string, number>;
      pair: Record<string, number>;
    };
  },
): res is UnifiedLabelSummaryResponse {
  if (!isPlainRecord(res)) return false;
  if (res.batch_id !== opts.batchId) return false;
  if (res.surface !== opts.surface) return false;
  if (!matchesTrustedGrader(res.grader, opts.expectedGrader)) return false;
  if (!isNonNegSafeInt(res.total_items) || res.total_items <= 0) return false;
  if (!isNonNegSafeInt(res.done_count)) return false;
  if (res.done_count > res.total_items) return false;
  if (opts.expectedBatchTotal > 0 && res.done_count > opts.expectedBatchTotal) return false;
  const summaryWithdrawn =
    isPlainRecord(res.retro_summary) && isNonNegSafeInt(res.retro_summary.withdrawn_triples)
      ? res.retro_summary.withdrawn_triples
      : 0;
  if (
    opts.minDoneCount !== undefined &&
    res.done_count < opts.minDoneCount &&
    summaryWithdrawn <= (opts.expectedWithdrawnTriples ?? 0)
  ) {
    return false;
  }
  if (
    opts.isPairRetro &&
    opts.expectedWithdrawnTriples !== undefined &&
    opts.expectedWithdrawnTriples > 0
  ) {
    if (!isPlainRecord(res.retro_summary)) return false;
    if (res.retro_summary.withdrawn_triples !== opts.expectedWithdrawnTriples) return false;
    if (opts.expectedDoneCount !== undefined && res.done_count !== opts.expectedDoneCount) {
      return false;
    }
  }
  if (!isPlainRecord(res.check_performance)) return false;

  if (res.answer_counts !== undefined) {
    const distinctTotal = inclusiveAnswerCountTotal(res.answer_counts);
    if (distinctTotal === null || distinctTotal !== res.done_count) return false;
  }
  if (res.great_count !== undefined && !isNonNegSafeInt(res.great_count)) return false;
  if (res.keep_count !== undefined && !isNonNegSafeInt(res.keep_count)) return false;
  if (
    res.great_count !== undefined &&
    res.keep_count !== undefined &&
    res.great_count > res.keep_count
  ) {
    return false;
  }
  if (res.great_count !== undefined && res.great_count > res.done_count) return false;
  if (res.keep_count !== undefined && res.keep_count > res.done_count) return false;
  if (isPlainRecord(res.answer_counts)) {
    const topGreat = isNonNegSafeInt(res.answer_counts.great) ? res.answer_counts.great : 0;
    const topKeep = isNonNegSafeInt(res.answer_counts.keep) ? res.answer_counts.keep : 0;
    if (res.great_count !== undefined && res.great_count !== topGreat) return false;
    if (res.keep_count !== undefined && res.keep_count !== topKeep) return false;
  }

  if (res.answered_count !== undefined || res.skipped_count !== undefined) {
    if (res.answered_count !== undefined && !isNonNegSafeInt(res.answered_count)) return false;
    if (res.skipped_count !== undefined && !isNonNegSafeInt(res.skipped_count)) return false;
    if (res.answered_count !== undefined && res.skipped_count !== undefined) {
      if (res.answered_count + res.skipped_count !== res.done_count) return false;
    } else if (res.answered_count !== undefined && res.answered_count !== res.done_count) {
      return false;
    }
  }

  if (res.labelers !== undefined) {
    if (!Array.isArray(res.labelers) || res.labelers.length > 1) return false;
    if (res.labelers.length === 1) {
      const row = res.labelers[0];
      if (!isPlainRecord(row)) return false;
      if (!matchesTrustedGrader(row.grader, opts.expectedGrader)) return false;
      if (!isNonNegSafeInt(row.done_count) || row.done_count !== res.done_count) return false;
      if (
        row.total_items !== undefined &&
        (!isNonNegSafeInt(row.total_items) || row.total_items !== res.total_items)
      ) {
        return false;
      }
      if (row.batch_id !== undefined && row.batch_id !== opts.batchId) return false;
      if (
        row.expert !== undefined &&
        res.grader_expert !== undefined &&
        row.expert !== res.grader_expert
      ) {
        return false;
      }
      if (
        row.pool !== undefined &&
        res.grader_pool !== undefined &&
        row.pool !== res.grader_pool
      ) {
        return false;
      }
      if (row.answer_counts !== undefined) {
        const rowTotal = inclusiveAnswerCountTotal(row.answer_counts);
        if (rowTotal === null || rowTotal !== res.done_count) return false;
        if (
          isPlainRecord(res.answer_counts) &&
          isPlainRecord(row.answer_counts) &&
          !countMapsEqual(res.answer_counts, row.answer_counts)
        ) {
          return false;
        }
      }
      if (row.great_count !== undefined && !isNonNegSafeInt(row.great_count)) return false;
      if (row.keep_count !== undefined && !isNonNegSafeInt(row.keep_count)) return false;
      if (
        row.great_count !== undefined &&
        row.keep_count !== undefined &&
        row.great_count > row.keep_count
      ) {
        return false;
      }
      if (res.great_count !== undefined && row.great_count !== undefined && row.great_count !== res.great_count) {
        return false;
      }
      if (res.keep_count !== undefined && row.keep_count !== undefined && row.keep_count !== res.keep_count) {
        return false;
      }
      if (isPlainRecord(row.answer_counts)) {
        const rowGreat = isNonNegSafeInt(row.answer_counts.great) ? row.answer_counts.great : 0;
        const rowKeep = isNonNegSafeInt(row.answer_counts.keep) ? row.answer_counts.keep : 0;
        if (row.great_count !== undefined && row.great_count !== rowGreat) return false;
        if (row.keep_count !== undefined && row.keep_count !== rowKeep) return false;
      } else if (isPlainRecord(res.answer_counts)) {
        const topGreat = isNonNegSafeInt(res.answer_counts.great) ? res.answer_counts.great : 0;
        const topKeep = isNonNegSafeInt(res.answer_counts.keep) ? res.answer_counts.keep : 0;
        if (row.great_count !== undefined && row.great_count !== topGreat) return false;
        if (row.keep_count !== undefined && row.keep_count !== topKeep) return false;
      }
    }
  }

  if (opts.isPairRetro && res.retro_summary !== undefined) {
    const retro = res.retro_summary;
    if (!isPlainRecord(retro)) return false;
    if (retro.batch_id !== undefined && retro.batch_id !== opts.batchId) return false;
    if (retro.grader !== undefined && !matchesTrustedGrader(retro.grader, opts.expectedGrader)) {
      return false;
    }
    const {
      total_triples: totalTriples,
      active_triples: activeTriples,
      withdrawn_triples: withdrawnTriples,
      complete_triples: completeTriples,
      incomplete_triples: incompleteTriples,
    } = retro;
    if (
      !isNonNegSafeInt(totalTriples) ||
      !isNonNegSafeInt(activeTriples) ||
      !isNonNegSafeInt(withdrawnTriples) ||
      !isNonNegSafeInt(completeTriples) ||
      !isNonNegSafeInt(incompleteTriples)
    ) {
      return false;
    }
    if (activeTriples + withdrawnTriples !== totalTriples) return false;
    if (completeTriples + incompleteTriples !== totalTriples) return false;
    if (completeTriples > activeTriples) return false;
    if (totalTriples * 3 !== res.total_items) return false;
    if (res.done_count > activeTriples * 3) return false;
    if (res.done_count >= res.total_items && incompleteTriples > 0) return false;
    if (retro.counts !== undefined) {
      const countsSum = sumCountMap(retro.counts);
      if (countsSum === null || countsSum !== res.done_count) return false;
    }
    if (retro.by_role !== undefined) {
      if (!isPlainRecord(retro.by_role)) return false;
      const singleSum = sumCountMap(retro.by_role.single);
      const pairSum = sumCountMap(retro.by_role.pair);
      if (singleSum === null || pairSum === null || singleSum + pairSum !== res.done_count) {
        return false;
      }
      if (singleSum > activeTriples * 2 || pairSum > activeTriples) {
        return false;
      }
      if (isPlainRecord(retro.counts)) {
        const sMap = retro.by_role.single as Record<string, number>;
        const pMap = retro.by_role.pair as Record<string, number>;
        for (const [k, v] of Object.entries(retro.counts)) {
          if ((sMap[k] ?? 0) + (pMap[k] ?? 0) !== v) return false;
        }
      }
      if (opts.sessionRoleMinCounts) {
        const sMap = retro.by_role.single as Record<string, number>;
        const pMap = retro.by_role.pair as Record<string, number>;
        let singleShortfall = 0;
        for (const [bucket, minVal] of Object.entries(opts.sessionRoleMinCounts.single)) {
          singleShortfall += Math.max(0, minVal - (sMap[bucket] ?? 0));
        }
        let pairShortfall = 0;
        for (const [bucket, minVal] of Object.entries(opts.sessionRoleMinCounts.pair)) {
          pairShortfall += Math.max(0, minVal - (pMap[bucket] ?? 0));
        }
        if (singleShortfall > withdrawnTriples * 2 || pairShortfall > withdrawnTriples) {
          return false;
        }
      }
    }
    if (isPlainRecord(res.answer_counts) && isPlainRecord(retro.counts)) {
      // Compare inclusive top-level answer_counts (keep includes great) against
      // exclusive retro_summary.counts (plain_keep excludes great).
      const topMap = res.answer_counts as Record<string, number>;
      const retroMap = retro.counts as Record<string, number>;
      const retroGreat = retroMap.great ?? 0;
      const retroPlainKeep = retroMap.plain_keep ?? 0;
      const topGreat = topMap.great ?? 0;
      const topKeep = topMap.keep ?? 0;
      if (retroGreat !== topGreat) return false;
      if (retroPlainKeep + retroGreat !== topKeep) return false;
      const otherKeys = new Set([
        ...Object.keys(topMap).filter((k) => k !== "great" && k !== "keep"),
        ...Object.keys(retroMap).filter((k) => k !== "great" && k !== "plain_keep"),
      ]);
      for (const k of otherKeys) {
        if ((topMap[k] ?? 0) !== (retroMap[k] ?? 0)) return false;
      }
    }
  }

  if (opts.isPairRetro && opts.sessionRoleMinCounts) {
    const summaryWithdrawn =
      isPlainRecord(res.retro_summary) &&
      isNonNegSafeInt(res.retro_summary.withdrawn_triples)
        ? res.retro_summary.withdrawn_triples
        : 0;
    const maxWithdrawnCards = summaryWithdrawn * 3;
    const minByBucket: Record<string, number> = {};
    for (const map of [opts.sessionRoleMinCounts.single, opts.sessionRoleMinCounts.pair]) {
      for (const [bucket, minVal] of Object.entries(map)) {
        minByBucket[bucket] = (minByBucket[bucket] ?? 0) + minVal;
      }
    }
    const minGreat = minByBucket.great ?? 0;
    const maxLostForBucket = (bucket: string): number =>
      Math.min(opts.sessionRoleMinCounts!.single[bucket] ?? 0, summaryWithdrawn * 2) +
      Math.min(opts.sessionRoleMinCounts!.pair[bucket] ?? 0, summaryWithdrawn);
    if (res.great_count !== undefined && minGreat - res.great_count > maxLostForBucket("great")) {
      return false;
    }
    if (isPlainRecord(res.answer_counts)) {
      const topMap = res.answer_counts as Record<string, number>;
      const topGreat = topMap.great ?? 0;
      const topPlainKeep = (topMap.keep ?? 0) - topGreat;
      let totalShortfall = 0;
      for (const [bucket, minVal] of Object.entries(minByBucket)) {
        const actual =
          bucket === "great"
            ? topGreat
            : bucket === "plain_keep"
              ? topPlainKeep
              : (topMap[bucket] ?? 0);
        const lost = Math.max(0, minVal - actual);
        if (lost > maxLostForBucket(bucket)) return false;
        totalShortfall += lost;
      }
      if (totalShortfall > maxWithdrawnCards) return false;
    }
  }

  return true;
}

export default function UnifiedLabelPage() {
  usePageTracking({ pageType: "admin_grade" });
  useScrollDepth({ pageType: "admin_grade" });
  useEngagementTime({ pageType: "admin_grade" });

  const account = useOptionalAuthContext();
  const local = useLocalInbox(account?.user?.uid);

  useEffect(() => {
    setDiscoverLearningGate(() => false);
    return () => setDiscoverLearningGate(null);
  }, []);

  if (local === "invalid") return <Shell><p role="alert">Practice isn&apos;t available on this device right now.</p></Shell>;
  if (local) return <UnifiedLabelSession key={local.id} local={local} auth={LOCAL_HELPER} />;

  return <RegularInbox uid={account?.user?.uid} />;
}

function RegularInbox({ uid }: { uid?: string }) {
  // Drop the old account immediately while the provider checks the new session.
  return (
    <Fragment key={uid ?? "signed-out"}>
      <AdminAuthProvider minLevel="labeler" allowSecretFallback={false}>
        <InboxSession />
      </AdminAuthProvider>
    </Fragment>
  );
}

function InboxSession() {
  const auth = useAdminAuth();
  return <UnifiedLabelSession key={`${auth.mode}-${auth.accessLevel}`} auth={auth} />;
}

// The local server authenticates every request. No ordinary token, provider
// probe, automatic progress fetch or account-management action is used in this mode.
const LOCAL_HELPER = {
  secret: "", mode: "account", accessLevel: "labeler", email: null, clearSecret: () => {},
} as const;

const IDEAS_GUARD_STORAGE_KEY = "bainluck_ideas_guard_v1";
const IDEAS_GUARD_TTL_MS = 24 * 60 * 60 * 1000;
const IDEAS_GUARD_MAX_ENTRIES = 20;
type StoredIdeasGuard = {
  exp: number;
  floor: number;
  total: number;
  keyHashes: string[];
  digestHashes?: Record<string, string>;
};
const ideasGuardMemoryFallback = new Map<string, StoredIdeasGuard>();

function pruneIdeasGuardMap(entries: Record<string, StoredIdeasGuard>, now: number): Record<string, StoredIdeasGuard> {
  const valid = Object.entries(entries).filter(
    ([, v]) =>
      v &&
      typeof v === "object" &&
      typeof v.exp === "number" &&
      v.exp > now &&
      typeof v.floor === "number" &&
      Number.isSafeInteger(v.floor) &&
      v.floor >= 0 &&
      typeof v.total === "number" &&
      Number.isSafeInteger(v.total) &&
      v.total >= 0 &&
      Array.isArray(v.keyHashes),
  );
  valid.sort((a, b) => b[1].exp - a[1].exp);
  return Object.fromEntries(valid.slice(0, IDEAS_GUARD_MAX_ENTRIES));
}

function pruneIdeasFallback(now: number): void {
  ideasGuardMemoryFallback.forEach((v, k) => {
    if (!v || v.exp <= now) ideasGuardMemoryFallback.delete(k);
  });
  if (ideasGuardMemoryFallback.size > IDEAS_GUARD_MAX_ENTRIES) {
    const ordered = Array.from(ideasGuardMemoryFallback.entries()).sort(
      (a, b) => b[1].exp - a[1].exp,
    );
    ideasGuardMemoryFallback.clear();
    for (const [k, v] of ordered.slice(0, IDEAS_GUARD_MAX_ENTRIES)) {
      ideasGuardMemoryFallback.set(k, v);
    }
  }
}

function ideasScopeHash(graderKey: string | null | undefined, batchId: string): string | null {
  const cleanGrader = typeof graderKey === "string" ? graderKey.trim() : "";
  if (!cleanGrader || !batchId.startsWith("label-guess-ideas-v1-")) return null;
  return sha256Hex(`${cleanGrader}\0${batchId}`);
}

function ideasKeyHash(scopeHash: string, itemKey: string, titleSha?: string | null): string {
  return titleSha
    ? sha256Hex(`${scopeHash}\0${itemKey}\0${titleSha}`)
    : sha256Hex(`${scopeHash}\0${itemKey}`);
}

function resolvePrivateDraftExpectedGrader(
  detail: UnifiedBatchDetailResponse,
  listingGrader: string | null,
  isAccountLabeler: boolean,
  graderName: string,
): string | null {
  const detailGraderRaw = (detail as { grader?: unknown }).grader;
  const detailClean = typeof detailGraderRaw === "string" ? detailGraderRaw.trim() : "";
  const listingClean = typeof listingGrader === "string" ? listingGrader.trim() : "";
  if (isAccountLabeler) {
    // Require a verified server-supplied account identity; fail closed if absent or conflicting.
    if (detailClean && listingClean && detailClean !== listingClean) return null;
    return detailClean || listingClean || null;
  }
  return detailClean || listingClean || (graderName.trim() || null);
}

function isValidPrivateDraftSummary(
  res: UnifiedLabelSummaryResponse | null | undefined,
  detail: UnifiedBatchDetailResponse,
  expectedGrader: string | null,
): res is UnifiedLabelSummaryResponse {
  if (!res) return false;
  if (res.batch_id !== detail.batch_id) return false;
  if (res.surface !== "label_triage") return false;
  if (res.grader_expert !== true) return false;
  if (res.total_items !== detail.total_items) return false;
  if (
    typeof res.done_count !== "number" ||
    !Number.isSafeInteger(res.done_count) ||
    res.done_count !== detail.total_items
  ) {
    return false;
  }
  const summaryGrader =
    typeof res.grader === "string" && res.grader.trim() ? res.grader.trim() : null;
  if (!expectedGrader || !summaryGrader || summaryGrader !== expectedGrader) return false;
  return true;
}

function UnifiedLabelSession({ auth, local }: { auth: ReturnType<typeof useAdminAuth>; local?: LocalInbox }) {
  const { secret, mode, email, displayName, accessLevel, clearSecret: clearAccess } = auth;
  // An earlier request may be rejected after the account has renewed access.
  // Only the credential that made the request can be rejected by its response.
  const activeSecret = useRef<string | null>(secret);
  const listRequest = useRef(0);
  const detailRequest = useRef(0);
  const saveRequest = useRef(0);
  const inFlightDetailBatchIdRef = useRef<string | null>(null);
  const listedProgressByBatchRef = useRef<
    Map<
      string,
      {
        completed_count: number;
        raw_completed_count: number;
        total_items: number;
        withdrawn_triples?: number;
      }
    >
  >(new Map());
  const listedProgressGraderRef = useRef<string | null>(null);
  const verifiedIdeasProgressRef = useRef<
    Map<string, { completed_count: number; total_items: number }>
  >(new Map());
  const recordVerifiedIdeasProgress = (
    graderKey: string | null,
    batchId: string,
    completedCount: number,
    totalItems: number,
  ) => {
    if (!graderKey || !batchId.startsWith("label-guess-ideas-v1-")) return;
    const mapKey = `${graderKey}\0${batchId}`;
    const prev = verifiedIdeasProgressRef.current.get(mapKey);
    const nextCompleted = prev ? Math.max(prev.completed_count, completedCount) : completedCount;
    verifiedIdeasProgressRef.current.set(mapKey, {
      completed_count: Math.min(totalItems, nextCompleted),
      total_items: totalItems,
    });
  };
  const maxPrivateDraftProgressRef = useRef<
    Map<string, { completed_count: number; total_items: number }>
  >(new Map());
  const recordPrivateDraftProgress = (
    graderKey: string | null,
    batchId: string,
    completedCount: number,
    totalItems: number,
  ) => {
    if (!graderKey || !batchId.startsWith("label-drafts-")) return;
    const mapKey = `${graderKey}\0${batchId}`;
    const prev = maxPrivateDraftProgressRef.current.get(mapKey);
    const clampedIncoming = Math.min(totalItems, completedCount);
    const nextCompleted = prev ? Math.max(prev.completed_count, clampedIncoming) : clampedIncoming;
    maxPrivateDraftProgressRef.current.set(mapKey, {
      completed_count: nextCompleted,
      total_items: prev ? Math.max(prev.total_items, totalItems) : totalItems,
    });
  };
  const getMaxPrivateDraftProgress = (graderKey: string | null, batchId: string) => {
    if (!graderKey || !batchId.startsWith("label-drafts-")) return undefined;
    return maxPrivateDraftProgressRef.current.get(`${graderKey}\0${batchId}`);
  };
  const activeDetailRef = useRef<{
    batchId: string;
    grader: string | null;
    alreadyCompleted: number;
    knownCompleted: number;
    totalItems: number;
    withdrawnTriples?: number;
    summaryDoneCount?: number;
  } | null>(null);
  const stageRef = useRef<Stage>("intro");
  useLayoutEffect(() => {
    activeSecret.current = secret;
    if (!secret) {
      pendingIdeasReconcileOptsRef.current = null;
      lastVerifiedIdeasDetailRef.current = null;
      ideasUserSaveSeqRef.current += 1;
    }
    return () => {
      activeSecret.current = null;
      listRequest.current += 1;
    };
  }, [secret]);
  const clearSecret = useCallback<typeof clearAccess>((opts) => {
    retrySummaryRequestRef.current += 1;
    retryingPrivateDraftSummaryRef.current = false;
    setRetryingPrivateDraftSummary(false);
    if (activeSecret.current === secret) clearAccess(opts);
  }, [clearAccess, secret]);
  const read = local ? local.read : adminFetchJSON;
  const isAccountLabeler = mode === "account";
  const canCompare = !local && isAccountLabeler && accessLevel === "owner";
  const showEarnings = !local && isAccountLabeler && accessLevel === "labeler";
  const [earnings, setEarnings] = useState<EarningsView>();
  const accountDisplayName = resolveWhoIsGrading({
    mode: "account",
    displayName,
    email,
    fallbackName: "Helper",
  });
  const [listedBatches, setBatches] = useState<UnifiedBatchSummaryOption[]>([]);
  const heldComparison = listedBatches.find(b => b.batch_id === FUN_CHOICE && b.unavailable_reason);
  const batches = listedBatches.filter(b => b !== heldComparison);
  const [inboxOrder, setInboxOrder] = useState<InboxSlot[]>();
  // These still feed review and historical reports. Keep them available
  // without asking the owner to clear them to finish today's work.
  const secondary = (id: string) => canCompare && !!inboxOrder && (
    id === "label-game-cards-v1" || id === "label-outside-test-100-v1" || id.startsWith("label-triage-daily-")
  );
  const [pickedBatch, setPickedBatch] = useState("");
  const explicitSelection = useRef("");
  const primaryAction = useRef<HTMLButtonElement>(null);
  function pickBatch(id: string) {
    explicitSelection.current = id;
    setPickedBatch(id);
    setSelectedBatchId(id);
  }
  const [selectedBatchId, setSelectedBatchId] = useState<string>("");
  const [batchDetail, setBatchDetail] = useState<UnifiedBatchDetailResponse | null>(null);
  const [summary, setSummary] = useState<UnifiedLabelSummaryResponse | null>(null);
  const [summaryFailed, setSummaryFailed] = useState(false);
  const [summaryLoading, setSummaryLoading] = useState(false);
  const sessionGraderRef = useRef<string | null>(null);
  // Returning to the inbox or opening another set invalidates late totals and errors.
  const summaryRequest = useRef(0);
  useEffect(() => () => { summaryRequest.current += 1; detailRequest.current += 1; saveRequest.current += 1; retrySummaryRequestRef.current += 1; inFlightDetailBatchIdRef.current = null; listedProgressByBatchRef.current.clear(); listedProgressGraderRef.current = null; verifiedIdeasProgressRef.current.clear(); maxPrivateDraftProgressRef.current.clear(); }, []);
  const [nameInput, setNameInput] = useState("");
  const [expert, setExpert] = useState(false);
  const effectiveExpert = isAccountLabeler
    ? accessLevel === "admin" || accessLevel === "owner"
    : expert;
  const [grader, setGrader] = useState<string | null>(null);
  const [stage, setStage] = useState<Stage>("intro");
  stageRef.current = stage;
  useCardEarnings(showEarnings && stage !== "intro" && stage !== "summary", secret, earnings, setEarnings);
  const [exampleIdx, setExampleIdx] = useState(0);
  const [examplePick, setExamplePick] = useState<string | null>(null);
  const [examplesDoneMap, setExamplesDoneMap] = useState<Record<string, boolean>>({});
  const [guideSeenMap, setGuideSeenMap] = useState<Record<string, boolean>>({});
  const [guideNextStage, setGuideNextStage] = useState<"examples" | "batch">("batch");
  const [guideFromCard, setGuideFromCard] = useState(false);
  const [itemIdx, setItemIdx] = useState(0);
  const [comparisonOmit, setComparisonOmit] = useState<number | null>(null);
  const [note, setNote] = useState("");
  const [fixNote, setFixNote] = useState("");
  const [noteOpen, setNoteOpen] = useState(false);
  const [pendingFix, setPendingFix] = useState(false);
  const fixNoteInputRef = useRef<HTMLInputElement | null>(null);
  const comparing = batchDetail?.batch_id === FUN_CHOICE;
  const inInbox = batchDetail?.batch_id.startsWith("label-cu-");
  const isPrivateDraft = batchDetail?.batch_id.startsWith("label-drafts-");
  const [privateDraftIdentityMissing, setPrivateDraftIdentityMissing] = useState(false);
  const [reloadingPrivateDraftIdentity, setReloadingPrivateDraftIdentity] = useState(false);
  const [pendingPrivateDraftSummary, setPendingPrivateDraftSummary] = useState<{
    batchId: string;
    grader: string;
    totalItems: number;
  } | null>(null);
  const [retryingPrivateDraftSummary, setRetryingPrivateDraftSummary] = useState(false);
  const retryingPrivateDraftSummaryRef = useRef(false);
  const retrySummaryRequestRef = useRef(0);
  const reloadingPrivateDraftIdentityRef = useRef(false);
  const [privateDraftBlockedChoice, setPrivateDraftBlockedChoice] = useState<string | null>(null);
  const privateDraftRecoveryBlockedRef = useRef(false);
  const privateDraftBlockGenRef = useRef(0);
  const privateDraftOwnerRef = useRef<{ batchId: string; grader: string } | null>(null);
  const inFlightPrivateDraftSaveRef = useRef<{
    saveId: number;
    batchId: string;
    grader: string;
    totalItems: number;
    expectedAfter: number;
    receiptConfirmed: boolean;
    sawAdvanceListing: boolean;
  } | null>(null);
  const openedSecretRef = useRef<string | null>(null);
  const [staleWordingReload, setStaleWordingReload] = useState(false);
  const staleWordingReloadRef = useRef(staleWordingReload);
  staleWordingReloadRef.current = staleWordingReload;
  const [uncertainIdeasItemKey, setUncertainIdeasItemKey] = useState<string | null>(null);
  const uncertainIdeasItemKeyRef = useRef(uncertainIdeasItemKey);
  uncertainIdeasItemKeyRef.current = uncertainIdeasItemKey;
  const [reconcilingIdeasSave, setReconcilingIdeasSave] = useState(false);
  const reconcilingIdeasSaveRef = useRef(reconcilingIdeasSave);
  reconcilingIdeasSaveRef.current = reconcilingIdeasSave;
  const [reconcileNotice, setReconcileNotice] = useState<string | null>(null);
  const pendingIdeasReconcileOptsRef = useRef<{
    batchId: string;
    grader: string | null;
    itemKey: string;
    answer: string | null;
    titleSha: string | null;
    fromFreshSave: boolean;
    noteNotSaved: boolean;
  } | null>(null);
  const ideasUserSaveSeqRef = useRef(0);
  const lastVerifiedIdeasDetailRef = useRef<{
    batchId: string;
    grader: string;
    pendingKeys: Set<string>;
    countedMap: Record<string, unknown> | undefined;
    digestMap: Record<string, unknown> | undefined;
    choices: UnifiedBatchDetailResponse["choices"];
  } | null>(null);
  const listingGraderRef = useRef<string | null>(null);
  const ideasBatchGraderRef = useRef<{ batchId: string; grader: string } | null>(null);
  const ideasSavedAnswersRef = useRef<{ batchId: string; byKey: Map<string, string> }>({
    batchId: "",
    byKey: new Map(),
  });
  const confirmedIdeasByScopeRef = useRef<
    Map<string, Map<string, { answer: string | null; title_sha256: string | null }>>
  >(new Map());
  const VALID_IDEAS_ANSWERS = new Set(["great", "keep", "fix", "dull", "drop"]);
  const normalizeIdeasAnswer = (value: string): string =>
    value === "plain_keep" ? "keep" : value;
  const itemCardTitleSha256 = (item: { card?: unknown } | undefined): string | null => {
    const card = item?.card as { title?: unknown } | null | undefined;
    const title = card && typeof card.title === "string" ? card.title.trim() : "";
    return title ? sha256Hex(title) : null;
  };
  const readPersistedIdeasScope = (
    graderKey: string | null | undefined,
    batchId: string,
  ): {
    floor: number;
    total: number;
    keyHashes: Set<string>;
    digestHashes: Record<string, string>;
  } | null => {
    const scopeHash = ideasScopeHash(graderKey, batchId);
    if (!scopeHash) return null;
    const now = Date.now();
    let stored: StoredIdeasGuard | undefined;
    try {
      const raw = localStorage.getItem(IDEAS_GUARD_STORAGE_KEY);
      if (raw) {
        const parsed = pruneIdeasGuardMap(JSON.parse(raw) as Record<string, StoredIdeasGuard>, now);
        stored = parsed[scopeHash];
      }
    } catch {
      stored = undefined;
    }
    pruneIdeasFallback(now);
    const mem = ideasGuardMemoryFallback.get(scopeHash);
    if (!stored && !mem) return null;
    const keyHashes = new Set<string>([
      ...(stored?.keyHashes ?? []),
      ...(mem?.keyHashes ?? []),
    ]);
    const digestHashes: Record<string, string> = {};
    if (stored?.digestHashes && typeof stored.digestHashes === "object" && !Array.isArray(stored.digestHashes)) {
      for (const [k, v] of Object.entries(stored.digestHashes)) {
        if (typeof v === "string" && v) digestHashes[k] = v;
      }
    }
    if (mem?.digestHashes && typeof mem.digestHashes === "object" && !Array.isArray(mem.digestHashes)) {
      for (const [k, v] of Object.entries(mem.digestHashes)) {
        if (typeof v === "string" && v) digestHashes[k] = v;
      }
    }
    return {
      floor: Math.max(stored?.floor ?? 0, mem?.floor ?? 0),
      total: Math.max(stored?.total ?? 0, mem?.total ?? 0),
      keyHashes,
      digestHashes,
    };
  };
  const writePersistedIdeasScope = (
    graderKey: string | null | undefined,
    batchId: string,
    update: {
      floor?: number;
      total?: number;
      itemKey?: string;
      titleSha?: string | null;
    },
  ): boolean => {
    const scopeHash = ideasScopeHash(graderKey, batchId);
    if (!scopeHash) return true;
    const now = Date.now();
    const prev = readPersistedIdeasScope(graderKey, batchId) ?? {
      floor: 0,
      total: 0,
      keyHashes: new Set<string>(),
      digestHashes: {},
    };
    const nextHashes = new Set(prev.keyHashes);
    const nextDigestEntries = Object.entries(prev.digestHashes);
    const nextDigestMap: Record<string, string> = Object.fromEntries(nextDigestEntries);
    if (update.itemKey) {
      nextHashes.add(ideasKeyHash(scopeHash, update.itemKey, update.titleSha));
      if (update.titleSha) {
        nextDigestMap[ideasKeyHash(scopeHash, update.itemKey)] = ideasKeyHash(
          scopeHash,
          update.itemKey,
          update.titleSha,
        );
      } else {
        nextHashes.add(ideasKeyHash(scopeHash, update.itemKey));
      }
    }
    const boundedDigestHashes = Object.fromEntries(
      Object.entries(nextDigestMap).slice(-200),
    );
    const nextTotal = Math.max(prev.total, update.total ?? 0);
    const rawNextFloor = Math.max(prev.floor, update.floor ?? 0);
    const nextEntry: StoredIdeasGuard = {
      exp: now + IDEAS_GUARD_TTL_MS,
      floor: nextTotal > 0 ? Math.min(nextTotal, rawNextFloor) : rawNextFloor,
      total: nextTotal,
      keyHashes: Array.from(nextHashes).slice(-200),
      digestHashes: boundedDigestHashes,
    };
    try {
      const raw = localStorage.getItem(IDEAS_GUARD_STORAGE_KEY);
      const parsed = raw
        ? pruneIdeasGuardMap(JSON.parse(raw) as Record<string, StoredIdeasGuard>, now)
        : {};
      parsed[scopeHash] = nextEntry;
      localStorage.setItem(
        IDEAS_GUARD_STORAGE_KEY,
        JSON.stringify(pruneIdeasGuardMap(parsed, now)),
      );
      return true;
    } catch {
      // Storage unavailable or quota exceeded: retain bounded hashed guard in memory
      // so remounts in the same session still enforce reconciliation.
      ideasGuardMemoryFallback.set(scopeHash, nextEntry);
      pruneIdeasFallback(now);
      return false;
    }
  };
  const recordConfirmedIdeasKey = (
    graderKey: string | null | undefined,
    batchId: string,
    itemKey: string,
    answer: string | null = null,
    titleSha: string | null = null,
    floor?: number,
    total?: number,
  ): boolean => {
    const cleanGrader = typeof graderKey === "string" ? graderKey.trim() : "";
    if (!cleanGrader || !batchId.startsWith("label-guess-ideas-v1-")) return true;
    const scopeKey = `${cleanGrader}\0${batchId}`;
    let map = confirmedIdeasByScopeRef.current.get(scopeKey);
    if (!map) {
      map = new Map();
      confirmedIdeasByScopeRef.current.set(scopeKey, map);
    }
    const prev = map.get(itemKey);
    const normAnswer = answer !== null ? normalizeIdeasAnswer(answer) : null;
    map.set(itemKey, {
      answer: normAnswer ?? prev?.answer ?? null,
      title_sha256: titleSha ?? prev?.title_sha256 ?? null,
    });
    return writePersistedIdeasScope(cleanGrader, batchId, {
      floor,
      total,
      itemKey,
      titleSha,
    });
  };
  const getConfirmedIdeasScope = (
    graderKey: string | null | undefined,
    batchId: string,
  ): Map<string, { answer: string | null; title_sha256: string | null }> | undefined => {
    const cleanGrader = typeof graderKey === "string" ? graderKey.trim() : "";
    if (!cleanGrader || !batchId.startsWith("label-guess-ideas-v1-")) return undefined;
    return confirmedIdeasByScopeRef.current.get(`${cleanGrader}\0${batchId}`);
  };
  const visibleItem = stage === "batch" ? batchDetail?.items[itemIdx] : undefined;
  const balance = showEarnings
    ? <EarningsStrip view={earnings} cardKey={visibleItem ? JSON.stringify([batchDetail?.batch_id, visibleItem.item_key]) : undefined} />
    : null;
  const activeItem = inInbox ? visibleItem : undefined;
  const played = isPlayedCard(activeItem);
  const searchTask = activeItem?.choices?.some((choice) => choice.value === "preview");
  const { elapsed, waitForResult } = useVisibleLabelTime(visibleItem ? `${batchDetail?.batch_id}:${visibleItem.item_key}` : null);
  const [sessionSaved, setSessionSaved] = useState(0);
  const activeDetailGraderRaw = (batchDetail as { grader?: unknown } | null)?.grader;
  const activeDetailWithdrawnRaw = (batchDetail as { withdrawn_triples?: unknown } | null)?.withdrawn_triples;
  activeDetailRef.current = batchDetail
    ? {
        batchId: batchDetail.batch_id,
        grader:
          typeof activeDetailGraderRaw === "string" && activeDetailGraderRaw.trim().length > 0
            ? activeDetailGraderRaw.trim()
            : null,
        alreadyCompleted: batchDetail.already_completed,
        knownCompleted: Math.min(batchDetail.total_items, batchDetail.already_completed + itemIdx),
        totalItems: batchDetail.total_items,
        withdrawnTriples:
          typeof activeDetailWithdrawnRaw === "number" ? activeDetailWithdrawnRaw : undefined,
        summaryDoneCount: summary?.done_count,
      }
    : null;
  const [sessionSkipped, setSessionSkipped] = useState(0);
  const sessionRetroAnswersRef = useRef<Map<string, { role: "single" | "pair"; bucket: string }>>(new Map());
  const blockedRetroKeysRef = useRef<
    Map<string, { position: number; withdrawn: number; permanent: boolean }>
  >(new Map());
  const isBlockedRetroItem = (
    it: { item_key: string; position: number },
    refreshedWithdrawn: number,
  ): boolean => {
    const entry = blockedRetroKeysRef.current.get(it.item_key);
    if (!entry) return false;
    if (entry.permanent) return true;
    return it.position === entry.position && refreshedWithdrawn <= entry.withdrawn;
  };
  const maxRetroCompletedRef = useRef<number>(0);
  const pendingRetroPairsRef = useRef<{ batchId: string; keys: Set<string> } | null>(null);
  const pendingRetroSinglesRef = useRef<{ batchId: string; keys: Set<string> } | null>(null);
  const confirmedRetroByScopeRef = useRef<Map<string, Set<string>>>(new Map());
  const recordConfirmedRetroKey = (
    graderKey: string | null | undefined,
    batchId: string,
    assignmentSha: string | null | undefined,
    itemKey: string,
  ) => {
    const cleanGrader = typeof graderKey === "string" ? graderKey.trim() : "";
    const cleanSha = typeof assignmentSha === "string" ? assignmentSha.trim() : "";
    if (!cleanGrader || !cleanSha || !batchId.startsWith(PAIR_RETRO_PREFIX)) return;
    const scopeKey = `${cleanGrader}\0${batchId}\0${cleanSha}`;
    let set = confirmedRetroByScopeRef.current.get(scopeKey);
    if (!set) {
      set = new Set();
      confirmedRetroByScopeRef.current.set(scopeKey, set);
    }
    set.add(itemKey);
  };
  const getConfirmedRetroScope = (
    graderKey: string | null | undefined,
    batchId: string,
    assignmentSha: string | null | undefined,
  ): ReadonlySet<string> | undefined => {
    const cleanGrader = typeof graderKey === "string" ? graderKey.trim() : "";
    const cleanSha = typeof assignmentSha === "string" ? assignmentSha.trim() : "";
    if (!cleanGrader || !cleanSha || !batchId.startsWith(PAIR_RETRO_PREFIX)) return undefined;
    return confirmedRetroByScopeRef.current.get(`${cleanGrader}\0${batchId}\0${cleanSha}`);
  };
  const lastAnswerWasRejectedRef = useRef<boolean>(false);
  const [retroConflictNotice, setRetroConflictNotice] = useState<string | null>(null);
  const [retroRetryNotice, setRetroRetryNotice] = useState<string | null>(null);
  const sessionTally = `${sessionSaved} saved${sessionSkipped ? ` · ${sessionSkipped} skipped` : ""}`;
  const [dailyStatusMessage, setDailyStatusMessage] = useState<string | null>(null);
  const [dailyStreak, setDailyStreak] = useState<number>(0);
  const [changes, setChanges] = useState<FlaggedChange[]>([]);
  const [flaggedResolvedMessage, setFlaggedResolvedMessage] = useState<string | null>(null);
  const [checkScore, setCheckScore] = useState<CheckScoreSummary | null>(null);
  const [lastCheckFeedback, setLastCheckFeedback] = useState<AnswerCheckFeedback | null>(null);
  const [loading, setLoading] = useState(true);
  const [initialBatchesLoaded, setInitialBatchesLoaded] = useState(false);
  const [discoverOpen, setDiscoverOpen] = useState(false);
  // This component is keyed to the signed-in inbox. Closing its dialog keeps skips local.
  const discoverSkips = useRef(new Set<number>());
  const [saving, setSaving] = useState(false);
  const [nextCardsLoading, setNextCardsLoading] = useState(false);
  const [nextCardsError, setNextCardsError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [batchesError, setBatchesError] = useState(false);
  const [batchesErrorStatus, setBatchesErrorStatus] = useState<number | null>(null);
  const [probeAttempt, setProbeAttempt] = useState(0);
  const [searchEvalCounts, setSearchEvalCounts] = useState<{
    total: number;
    graded: number;
    held: number;
  } | null>(null);
  const [searchEvalSettled, setSearchEvalSettled] = useState(
    () => !(accessLevel === "owner" && Boolean(secret)),
  );
  const [searchEvalFailed, setSearchEvalFailed] = useState(false);
  const [otherGradingRows, setOtherGradingRows] = useState<OtherGradingRow[]>([]);
  const [otherGradingSettled, setOtherGradingSettled] = useState(
    () => !((accessLevel === "admin" || accessLevel === "owner") && Boolean(secret)),
  );
  const [otherGradingFailedCount, setOtherGradingFailedCount] = useState(0);
  const { notice, startWait, clearNotice } = useRetryNotice();

  useEffect(() => {
    if (local) return;
    try {
      setNameInput(localStorage.getItem(GRADER_NAME_STORAGE_KEY) || "");
      setExamplesDoneMap(readCompletedExamplesMap());
      setGuideSeenMap(readSeenGuideMap());
    } catch {
      // storage unavailable
    }
    const fromUrl = batchFromSearch(window.location.search);
    if (fromUrl) pickBatch(fromUrl);
  }, [local]);

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [stage, exampleIdx, itemIdx]);

  const searchHeld = accessLevel === "owner" ? searchEvalCounts?.held ?? 0 : 0;
  const searchRemaining = accessLevel === "owner" && searchEvalCounts
    ? Math.max(0, searchEvalCounts.total - searchEvalCounts.graded - searchHeld)
    : null;
  // Only send IDs of linked screens we can actually draw, never their content.
  const links = otherGradingRows.map(({ id, remaining }) => ({ id, remaining }));
  if (searchRemaining !== null && (searchRemaining > 0 || searchHeld === 0)) {
    links.push({ id: "searches", remaining: searchRemaining });
  }
  const query = new URLSearchParams();
  const waiting = links.filter(row => row.remaining !== 0).map(row => row.id);
  const finished = links.filter(row => row.remaining === 0).map(row => row.id);
  if (canCompare) query.set("fun_compare", "1");
  query.set("ideas_wording_digest", "1");
  if (waiting.length) query.set("waiting_links", waiting.join(","));
  if (finished.length) query.set("finished_links", finished.join(","));
  query.set("retro_assignment_digest", "1");
  const listPath = batchesPath(isAccountLabeler) + (isAccountLabeler && query.size ? `&${query}` : "");
  const linksReady = otherGradingSettled && searchEvalSettled;

  const loadBatches = useCallback(
    async (graderName: string | null, opts?: { preserveError?: boolean }) => {
      if (activeSecret.current !== secret) return;
      const request = ++listRequest.current;
      setLoading(true);
      try {
        const res = await read<UnifiedBatchListResponse>(
          listPath,
          secret,
          labelRequestInit(isAccountLabeler ? null : graderName),
        );
        if (request !== listRequest.current) return;
        if (
          !res ||
          !Array.isArray(res.batches) ||
          res.batches.some(
            (b) =>
              !b ||
              typeof b !== "object" ||
              typeof b.batch_id !== "string" ||
              typeof b.total_items !== "number",
          )
        ) {
          throw new Error("Unexpected inbox payload");
        }
        sessionGraderRef.current =
          typeof res.grader === "string" && res.grader.trim().length > 0
            ? res.grader.trim()
            : null;
        const listed = res.batches.filter((b) =>
          (b.total_items > 0 || (b.batch_id === FUN_CHOICE && b.unavailable_reason)) &&
          (!local || b.batch_id.startsWith("label-cu-")) &&
          (b.batch_id === FUN_CHOICE ? canCompare && b.surface === FUN_SURFACE : b.surface !== FUN_SURFACE),
        );
        setInboxOrder(res.inbox_order);
        setBatches(listed);
        const available = listed.filter(b => !(b.batch_id === FUN_CHOICE && b.unavailable_reason));
        if (
          inFlightDetailBatchIdRef.current &&
          !available.some((b) => b.batch_id === inFlightDetailBatchIdRef.current)
        ) {
          detailRequest.current += 1;
          inFlightDetailBatchIdRef.current = null;
        }
        const refreshedListGrader =
          typeof res.grader === "string" && res.grader.trim().length > 0
            ? res.grader.trim()
            : null;
        const sameListedGrader =
          refreshedListGrader !== null &&
          refreshedListGrader === listedProgressGraderRef.current;
        const nextListedProgress = new Map<
          string,
          {
            completed_count: number;
            raw_completed_count: number;
            total_items: number;
            withdrawn_triples?: number;
          }
        >();
        for (const b of available) {
          const withdrawnRaw = (b as { withdrawn_triples?: unknown }).withdrawn_triples;
          let completedCount = b.completed_count;
          if (b.batch_id.startsWith("label-guess-ideas-v1-") && refreshedListGrader) {
            recordVerifiedIdeasProgress(
              refreshedListGrader,
              b.batch_id,
              b.completed_count,
              b.total_items,
            );
            const verifiedEntry = verifiedIdeasProgressRef.current.get(
              `${refreshedListGrader}\0${b.batch_id}`,
            );
            if (verifiedEntry) {
              completedCount = Math.max(verifiedEntry.completed_count, b.completed_count);
            }
          } else if (b.batch_id.startsWith("label-drafts-")) {
            if (refreshedListGrader) {
              recordPrivateDraftProgress(
                refreshedListGrader,
                b.batch_id,
                b.completed_count,
                b.total_items,
              );
              const maxEntry = getMaxPrivateDraftProgress(refreshedListGrader, b.batch_id);
              if (maxEntry) {
                completedCount = Math.max(maxEntry.completed_count, b.completed_count);
              }
            } else {
              const prevEntry = sameListedGrader
                ? listedProgressByBatchRef.current.get(b.batch_id)
                : undefined;
              if (prevEntry) {
                completedCount = Math.max(prevEntry.completed_count, b.completed_count);
              }
            }
          } else {
            const prevEntry = sameListedGrader
              ? listedProgressByBatchRef.current.get(b.batch_id)
              : undefined;
            if (b.batch_id.startsWith("label-guess-ideas-v1-") && prevEntry) {
              completedCount = Math.max(prevEntry.completed_count, b.completed_count);
            }
          }
          nextListedProgress.set(b.batch_id, {
            completed_count: completedCount,
            raw_completed_count: b.completed_count,
            total_items: b.total_items,
            withdrawn_triples: typeof withdrawnRaw === "number" ? withdrawnRaw : undefined,
          });
        }
        listedProgressByBatchRef.current = nextListedProgress;
        listedProgressGraderRef.current = refreshedListGrader;
        let activeDetailInvalidated = false;
        const activeDetail = activeDetailRef.current;
        if (
          activeDetail &&
          (stageRef.current === "guide" ||
            stageRef.current === "examples" ||
            stageRef.current === "batch" ||
            stageRef.current === "summary") &&
          (activeDetail.batchId.startsWith("label-pair-retro-") ||
            activeDetail.batchId.startsWith("label-guess-ideas-v1-"))
        ) {
          const refreshedEntry = nextListedProgress.get(activeDetail.batchId);
          const refreshedGrader =
            typeof res.grader === "string" && res.grader.trim().length > 0
              ? res.grader.trim()
              : null;
          const graderChanged =
            isAccountLabeler &&
            (!refreshedGrader ||
              (activeDetail.grader !== null && refreshedGrader !== activeDetail.grader));
          const withdrawnChanged =
            refreshedEntry !== undefined &&
            typeof refreshedEntry.withdrawn_triples === "number" &&
            refreshedEntry.withdrawn_triples !== (activeDetail.withdrawnTriples ?? 0);
          const progressAhead =
            stageRef.current !== "summary" &&
            refreshedEntry !== undefined &&
            (refreshedEntry.completed_count > activeDetail.knownCompleted ||
              (refreshedEntry.completed_count >= refreshedEntry.total_items &&
                activeDetail.knownCompleted < activeDetail.totalItems));
          const expectedSummaryDone =
            activeDetail.summaryDoneCount ??
            (activeDetail.withdrawnTriples && activeDetail.withdrawnTriples > 0
              ? activeDetail.alreadyCompleted
              : activeDetail.totalItems);
          const summaryRegressed =
            stageRef.current === "summary" &&
            refreshedEntry !== undefined &&
            refreshedEntry.raw_completed_count < expectedSummaryDone;
          if (!refreshedEntry || graderChanged || withdrawnChanged || progressAhead || summaryRegressed) {
            activeDetailInvalidated = true;
            detailRequest.current += 1;
            summaryRequest.current += 1;
            saveRequest.current += 1;
            inFlightDetailBatchIdRef.current = null;
            setSaving(false);
            setBatchDetail(null);
            setStage("intro");
            setError("This set changed. Reopen it from the inbox.");
          }
        } else if (
          activeDetail &&
          (stageRef.current === "guide" ||
            stageRef.current === "examples" ||
            stageRef.current === "batch") &&
          activeDetail.batchId.startsWith("label-drafts-")
        ) {
          const refreshedEntry = nextListedProgress.get(activeDetail.batchId);
          const refreshedGrader =
            typeof res.grader === "string" && res.grader.trim().length > 0
              ? res.grader.trim()
              : null;
          const ownerGrader =
            privateDraftOwnerRef.current?.batchId === activeDetail.batchId
              ? privateDraftOwnerRef.current.grader
              : activeDetail.grader;
          const pdGraderBad =
            isAccountLabeler &&
            (!refreshedGrader || (ownerGrader !== null && refreshedGrader !== ownerGrader));
          const pdTotalChanged =
            refreshedEntry !== undefined &&
            refreshedEntry.total_items !== activeDetail.totalItems;
          const pdFinished =
            refreshedEntry !== undefined &&
            refreshedEntry.completed_count >= refreshedEntry.total_items;
          const pdAhead =
            refreshedEntry !== undefined &&
            refreshedEntry.completed_count > activeDetail.knownCompleted;
          const inf = inFlightPrivateDraftSaveRef.current;
          const matchesInFlightSave =
            inf !== null &&
            refreshedEntry !== undefined &&
            !pdGraderBad &&
            !pdTotalChanged &&
            inf.batchId === activeDetail.batchId &&
            ownerGrader !== null &&
            inf.grader === ownerGrader &&
            refreshedEntry.total_items === inf.totalItems &&
            (refreshedEntry.completed_count === inf.expectedAfter ||
              (inf.receiptConfirmed && refreshedEntry.completed_count === inf.expectedAfter - 1));
          if (matchesInFlightSave && inf) {
            if (refreshedEntry.completed_count === inf.expectedAfter) {
              inf.sawAdvanceListing = true;
            }
          } else if (!refreshedEntry || pdGraderBad || pdTotalChanged || pdFinished || pdAhead) {
            privateDraftRecoveryBlockedRef.current = true;
            privateDraftBlockGenRef.current += 1;
            setPrivateDraftIdentityMissing(true);
            setError("This set changed or is no longer open for this account. Return to Labeling to reload.");
          }
        }
        setChanges(res.flagged_changes ?? []);
        setDailyStatusMessage(res.daily_status_message ?? null);
        const nextListingGrader =
          typeof res.grader === "string" && res.grader.trim().length > 0
            ? res.grader.trim()
            : null;
        if (
          !nextListingGrader ||
          (ideasBatchGraderRef.current &&
            ideasBatchGraderRef.current.grader !== nextListingGrader)
        ) {
          ideasBatchGraderRef.current = null;
        }
        const pendingRef = pendingIdeasReconcileOptsRef.current;
        if (pendingRef) {
          const pendingEntry = nextListedProgress.get(pendingRef.batchId);
          const pendingWithdrawnChanged =
            activeDetailRef.current?.batchId === pendingRef.batchId &&
            typeof pendingEntry?.withdrawn_triples === "number" &&
            pendingEntry.withdrawn_triples !== (activeDetailRef.current.withdrawnTriples ?? 0);
          if (
            !nextListingGrader ||
            pendingRef.grader !== nextListingGrader ||
            !pendingEntry ||
            pendingWithdrawnChanged
          ) {
            pendingIdeasReconcileOptsRef.current = null;
            lastVerifiedIdeasDetailRef.current = null;
            ideasUserSaveSeqRef.current += 1;
          }
        }
        if (
          lastVerifiedIdeasDetailRef.current &&
          (!nextListingGrader ||
            lastVerifiedIdeasDetailRef.current.grader !== nextListingGrader ||
            !nextListedProgress.has(lastVerifiedIdeasDetailRef.current.batchId))
        ) {
          lastVerifiedIdeasDetailRef.current = null;
        }
        listingGraderRef.current = nextListingGrader;
        if (typeof res.daily_streak === "number") {
          setDailyStreak(res.daily_streak);
        }
        if (res.flagged_resolved_message !== undefined) {
          setFlaggedResolvedMessage(res.flagged_resolved_message ?? null);
        }
        setSelectedBatchId((selected) => {
          if (
            explicitSelection.current &&
            available.some((b) => b.batch_id === explicitSelection.current)
          ) {
            return explicitSelection.current;
          }
          if (selected && selected === explicitSelection.current) return selected;
          if (available.some((b) => b.batch_id === selected) &&
              (!res.inbox_order || selected === explicitSelection.current)) return selected;
          if (res.inbox_order) {
            return available.find(b => b.start_here)?.batch_id
              ?? available.find(b => !b.record_only && remainingItemsForBatch(b) > 0)?.batch_id
              ?? available[0]?.batch_id ?? "";
          }
          const assigned = available.find((b) =>
            b.batch_id.startsWith("label-cu-") && remainingItemsForBatch(b) > 0,
          );
          const standard = available.find((b) => remainingItemsForBatch(b) > 0);
          return assigned?.batch_id ?? standard?.batch_id ?? available[0]?.batch_id ?? "";
        });
        if (!activeDetailInvalidated && !opts?.preserveError && stageRef.current === "intro") setError(null);
        setBatchesError(false);
        setBatchesErrorStatus(null);
      } catch (e: unknown) {
        if (request !== listRequest.current) return;
        setBatchesError(true);
        if (isAdminAuthError(e)) {
          setBatchesErrorStatus(null);
          clearSecret({ rejected: true });
        } else {
          const status = (e as { status?: number } | null | undefined)?.status;
          setBatchesErrorStatus(typeof status === "number" ? status : null);
          if (status === 404 || status === 410) {
            const desc = describeLoadFailure({ status }, "labeling set");
            setError(`${desc.title}. ${desc.message}`);
          } else {
            setError("Could not load labeling sets right now.");
          }
        }
      } finally {
        if (request === listRequest.current) {
          if (!inFlightDetailBatchIdRef.current) {
            setLoading(false);
          }
          setInitialBatchesLoaded(true);
        }
      }
    },
    [secret, clearSecret, isAccountLabeler, local, read, listPath, canCompare],
  );

  // Entering a signed-in set changes the display name only. A second list read
  // at that point can race the detail or summary and erase a verification error.
  const listGrader = isAccountLabeler ? null : grader;
  useEffect(() => {
    if (linksReady) void loadBatches(listGrader);
  }, [listGrader, loadBatches, linksReady]);

  const retryPrivateDraftSummary = useCallback(async () => {
    if (!pendingPrivateDraftSummary || !batchDetail || !secret || retryingPrivateDraftSummaryRef.current) return;
    if (batchDetail.batch_id !== pendingPrivateDraftSummary.batchId) return;
    const reqId = ++retrySummaryRequestRef.current;
    retryingPrivateDraftSummaryRef.current = true;
    setRetryingPrivateDraftSummary(true);
    try {
      const expectedGrader = pendingPrivateDraftSummary.grader;
      const expectedSecret = secret;
      if (isAccountLabeler) {
        const listRes = await read<UnifiedBatchListResponse>(
          listPath,
          expectedSecret,
          labelRequestInit(null),
        );
        if (reqId !== retrySummaryRequestRef.current || activeSecret.current !== expectedSecret) return;
        const resolvedGrader =
          typeof listRes?.grader === "string" && listRes.grader.trim()
            ? listRes.grader.trim()
            : null;
        if (resolvedGrader !== expectedGrader) {
          setError(
            resolvedGrader
              ? "Account changed. Reopen this set from your inbox."
              : "Could not verify completion. Try again or reload the inbox.",
          );
          if (resolvedGrader) {
            setPendingPrivateDraftSummary(null);
            setBatchDetail(null);
            setStage("intro");
            void loadBatches(null, { preserveError: true });
          }
          return;
        }
        const entry = (listRes?.batches ?? []).find((b) => b.batch_id === batchDetail.batch_id);
        if (!entry || entry.total_items !== batchDetail.total_items || entry.completed_count < entry.total_items) {
          setError("Could not verify completion. Try again or reload the inbox.");
          return;
        }
        openedSecretRef.current = expectedSecret;
      }
      const summaryRes = await read<UnifiedLabelSummaryResponse>(
        batchSummaryPath(batchDetail.batch_id),
        expectedSecret,
        labelRequestInit(isAccountLabeler ? null : grader),
      );
      if (reqId !== retrySummaryRequestRef.current || activeSecret.current !== expectedSecret) return;
      if (!isValidPrivateDraftSummary(summaryRes, batchDetail, expectedGrader)) {
        setError("Could not verify completion. Try again or reload the inbox.");
        return;
      }
      setPendingPrivateDraftSummary(null);
      setPrivateDraftIdentityMissing(false);
      privateDraftRecoveryBlockedRef.current = false;
      setError(null);
      setBatches((prev) =>
        prev.map((b) =>
          b.batch_id === batchDetail.batch_id
            ? { ...b, completed_count: b.total_items }
            : b,
        ),
      );
      setSummary(summaryRes);
      if (summaryRes.flagged_changes) setChanges(summaryRes.flagged_changes);
      if (summaryRes.check_score) setCheckScore(summaryRes.check_score);
      if (typeof summaryRes.daily_streak === "number") setDailyStreak(summaryRes.daily_streak);
      if (summaryRes.flagged_resolved_message !== undefined) {
        setFlaggedResolvedMessage(summaryRes.flagged_resolved_message ?? null);
      }
      setStage("summary");
    } catch (e: unknown) {
      if (reqId !== retrySummaryRequestRef.current) return;
      if (!local && isAdminAuthError(e)) {
        clearSecret({ rejected: true });
        return;
      }
      setError("Could not verify completion. Try again or reload the inbox.");
    } finally {
      if (reqId === retrySummaryRequestRef.current) {
        retryingPrivateDraftSummaryRef.current = false;
        setRetryingPrivateDraftSummary(false);
      }
    }
  }, [pendingPrivateDraftSummary, batchDetail, secret, isAccountLabeler, read, listPath, grader, local, clearSecret, loadBatches]);

  const reloadPrivateDraftListing = useCallback(async () => {
    if (!batchDetail || !secret || reloadingPrivateDraftIdentityRef.current) return;
    reloadingPrivateDraftIdentityRef.current = true;
    privateDraftRecoveryBlockedRef.current = true;
    const blockGenAtStart = privateDraftBlockGenRef.current;
    setReloadingPrivateDraftIdentity(true);
    try {
      const res = await read<UnifiedBatchListResponse>(
        listPath,
        secret,
        labelRequestInit(isAccountLabeler ? null : grader),
      );
      const nextListingGrader =
        typeof res?.grader === "string" && res.grader.trim().length > 0
          ? res.grader.trim()
          : null;
      listingGraderRef.current = nextListingGrader;
      const nextExpected = resolvePrivateDraftExpectedGrader(
        batchDetail,
        nextListingGrader,
        isAccountLabeler,
        grader ?? "",
      );
      const entry = (res?.batches ?? []).find((b) => b.batch_id === batchDetail.batch_id);
      const expectedCompleted = batchDetail.already_completed + itemIdx;
      const currentItemKey = batchDetail.items[itemIdx]?.item_key;
      const existingOwner =
        privateDraftOwnerRef.current?.batchId === batchDetail.batch_id
          ? privateDraftOwnerRef.current.grader
          : null;
      const priorMaxEntry = getMaxPrivateDraftProgress(nextExpected, batchDetail.batch_id);
      const sameGraderPrevListed =
        nextExpected && listedProgressGraderRef.current === nextExpected
          ? listedProgressByBatchRef.current.get(batchDetail.batch_id)
          : undefined;
      const highestSeen = Math.max(
        expectedCompleted,
        priorMaxEntry?.completed_count ?? 0,
        sameGraderPrevListed?.completed_count ?? 0,
      );
      if (entry && nextExpected) {
        recordPrivateDraftProgress(
          nextExpected,
          batchDetail.batch_id,
          entry.completed_count,
          entry.total_items,
        );
      }
      if (
        !nextExpected ||
        (existingOwner !== null && nextExpected !== existingOwner) ||
        !entry ||
        entry.total_items !== batchDetail.total_items ||
        entry.completed_count >= entry.total_items ||
        entry.completed_count !== expectedCompleted ||
        entry.completed_count < highestSeen ||
        !currentItemKey
      ) {
        privateDraftRecoveryBlockedRef.current = true;
        privateDraftBlockGenRef.current += 1;
        setPrivateDraftIdentityMissing(true);
        setError("This set changed or is no longer open for this account. Return to Labeling to reload.");
        return;
      }
      listedProgressGraderRef.current = nextExpected;
      listedProgressByBatchRef.current.set(batchDetail.batch_id, {
        completed_count: Math.max(highestSeen, entry.completed_count),
        raw_completed_count: entry.completed_count,
        total_items: entry.total_items,
      });
      const freshDetail = await read<UnifiedBatchDetailResponse>(
        batchDetailPath(batchDetail.batch_id),
        secret,
        labelRequestInit(isAccountLabeler ? null : grader),
      );
      const freshItems = freshDetail?.items ?? [];
      const currentPosition = batchDetail.items[itemIdx]?.position;
      const freshMatchesBatch = freshDetail?.batch_id === batchDetail.batch_id;
      const freshMatchesTotal = freshDetail?.total_items === batchDetail.total_items;
      const freshMatchesCompleted =
        freshDetail?.already_completed === expectedCompleted &&
        freshDetail.already_completed >= highestSeen;
      const freshMatchesCurrent =
        freshItems[0]?.item_key === currentItemKey &&
        freshItems[0]?.position === currentPosition;
      const freshExpected = freshDetail
        ? resolvePrivateDraftExpectedGrader(
            freshDetail,
            nextListingGrader,
            isAccountLabeler,
            grader ?? "",
          )
        : null;
      if (freshDetail && freshExpected) {
        recordPrivateDraftProgress(
          freshExpected,
          batchDetail.batch_id,
          freshDetail.already_completed,
          freshDetail.total_items,
        );
      }
      const latestListedAfterDetail = listedProgressByBatchRef.current.get(batchDetail.batch_id);
      const latestGraderAfterDetail = listedProgressGraderRef.current;
      const intervenedDuringDetail =
        privateDraftBlockGenRef.current !== blockGenAtStart ||
        !latestListedAfterDetail ||
        (latestGraderAfterDetail !== null && latestGraderAfterDetail !== nextExpected) ||
        latestListedAfterDetail.total_items !== batchDetail.total_items ||
        latestListedAfterDetail.completed_count >= latestListedAfterDetail.total_items ||
        latestListedAfterDetail.completed_count !== expectedCompleted ||
        latestListedAfterDetail.completed_count < highestSeen;
      if (
        intervenedDuringDetail ||
        !freshMatchesBatch ||
        !freshMatchesTotal ||
        !freshMatchesCompleted ||
        !freshMatchesCurrent ||
        !freshExpected ||
        freshExpected !== nextExpected ||
        (existingOwner !== null && freshExpected !== existingOwner)
      ) {
        privateDraftRecoveryBlockedRef.current = true;
        privateDraftBlockGenRef.current += 1;
        setPrivateDraftIdentityMissing(true);
        setError("This set changed or is no longer open for this account. Return to Labeling to reload.");
        return;
      }
      if (existingOwner === null) {
        privateDraftOwnerRef.current = { batchId: batchDetail.batch_id, grader: nextExpected };
      }
      privateDraftRecoveryBlockedRef.current = false;
      setPrivateDraftIdentityMissing(false);
      setError(null);
    } catch (e: unknown) {
      if (!local && isAdminAuthError(e)) {
        clearSecret({ rejected: true });
        return;
      }
      privateDraftRecoveryBlockedRef.current = true;
      setPrivateDraftIdentityMissing(true);
      setError("Could not verify your account for this set. Reload the inbox before saving.");
    } finally {
      reloadingPrivateDraftIdentityRef.current = false;
      setReloadingPrivateDraftIdentity(false);
    }
  }, [batchDetail, secret, read, listPath, isAccountLabeler, grader, itemIdx, local, clearSecret]);

  useEffect(() => {
    if (accessLevel !== "owner" || !secret) {
      setSearchEvalCounts(null);
      setSearchEvalFailed(false);
      setSearchEvalSettled(true);
      return;
    }
    let cancelled = false;
    let settled = false;
    setSearchEvalSettled(false);
    setSearchEvalFailed(false);
    const timer = setTimeout(() => {
      if (cancelled || settled) return;
      settled = true;
      setSearchEvalFailed(true);
      setSearchEvalSettled(true);
    }, OTHER_GRADING_PROBE_TIMEOUT_MS);

    adminFetchJSON<SearchEvalBatchResponse>(
      "/api/admin/ranking/search-eval",
      secret,
    )
      .then((res) => {
        if (cancelled || settled) return;
        settled = true;
        clearTimeout(timer);
        if (
          Number.isSafeInteger(res?.total) &&
          res.total > 0 &&
          Number.isSafeInteger(res.graded) &&
          res.graded >= 0 && res.graded <= res.total
        ) {
          // Reuse the Search screen's filter. A real zero-result search is still gradable.
          const { items, refusedQueryCount } = sanitizeSearchEvalItems(res.items);
          const held = refusedQueryCount + items.filter(
            (item) => !item.cards.length && (item.refusedCardCount ?? 0) > 0,
          ).length;
          setSearchEvalCounts({ total: res.total, graded: res.graded, held });
        } else {
          setSearchEvalCounts(null);
        }
        setSearchEvalSettled(true);
      })
      .catch(() => {
        if (cancelled || settled) return;
        settled = true;
        clearTimeout(timer);
        setSearchEvalCounts(null);
        setSearchEvalFailed(true);
        setSearchEvalSettled(true);
      });
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [accessLevel, secret, probeAttempt]);

  useEffect(() => {
    if ((accessLevel !== "admin" && accessLevel !== "owner") || !secret) {
      setOtherGradingRows([]);
      setOtherGradingFailedCount(0);
      setOtherGradingSettled(true);
      return;
    }
    let cancelled = false;
    setOtherGradingSettled(false);
    let storedName = "";
    try {
      storedName = localStorage.getItem(GRADER_NAME_STORAGE_KEY) || "";
    } catch {
      storedName = "";
    }
    const probeName = resolveWhoIsGrading({
      mode,
      displayName,
      email,
      storedName,
      fallbackName: "Helper",
    });
    void loadWaitingAdminGradingRows(secret, accessLevel, probeName, undefined, {
      mode,
      accessLevel,
      email,
    }).then((res) => {
      if (cancelled) return;
      setOtherGradingRows(res.rows);
      setOtherGradingFailedCount(res.failedCount);
      setOtherGradingSettled(true);
    });
    return () => {
      cancelled = true;
    };
  }, [accessLevel, secret, mode, displayName, email, probeAttempt]);

  const seedIdeasEvidence = useCallback((detail: UnifiedBatchDetailResponse) => {
    if (!detail.batch_id.startsWith("label-guess-ideas-v1-")) return;
    if (ideasSavedAnswersRef.current.batchId !== detail.batch_id) {
      ideasSavedAnswersRef.current = { batchId: detail.batch_id, byKey: new Map() };
    }
    const seeded = (detail as { counted_answers?: unknown }).counted_answers;
    if (!seeded || typeof seeded !== "object" || Array.isArray(seeded)) return;
    const allowedValues = new Set(detail.choices.map((c) => c.value));
    for (const [key, value] of Object.entries(seeded as Record<string, unknown>)) {
      if (typeof value === "string" && allowedValues.has(value)) {
        ideasSavedAnswersRef.current.byKey.set(key, value);
      }
    }
  }, []);

  const loadSummary = useCallback(
    async (detail: UnifiedBatchDetailResponse, graderName: string) => {
      seedIdeasEvidence(detail);
      const request = ++summaryRequest.current;
      const batchId = detail.batch_id;
      setSummaryLoading(true);
      setSummaryFailed(false);
      setError(null);
      try {
        const res = await read<UnifiedLabelSummaryResponse>(
          batchSummaryPath(batchId),
          secret,
          batchId === FUN_CHOICE ? { cache: "no-store" } : labelRequestInit(isAccountLabeler ? null : graderName),
        );
        if (request !== summaryRequest.current) return;
        if (batchId.startsWith("label-guess-ideas-v1-")) {
          const raw = res as unknown as Record<string, unknown> | null;
          const ideas = raw && typeof raw === "object" ? (raw.ideas_summary as Record<string, unknown> | null | undefined) : null;
          const isObj = (v: unknown): v is Record<string, unknown> => Boolean(v && typeof v === "object" && !Array.isArray(v));
          const isInt = (v: unknown): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
          const detailGraderRaw = (detail as { grader?: unknown }).grader;
          const expectedGrader =
            (typeof detailGraderRaw === "string" && detailGraderRaw.trim()) ||
            listingGraderRef.current ||
            (!isAccountLabeler ? graderName.trim() : null);
          let ok = false;
          if (isObj(raw) && isObj(ideas)) {
            const counts = ideas.counts;
            const topCounts = raw.answer_counts;
            const rawGrader = typeof raw.grader === "string" ? raw.grader.trim() : null;
            ok =
              raw.batch_id === batchId &&
              ideas.batch_id === batchId &&
              (expectedGrader !== null
                ? rawGrader === expectedGrader && ideas.grader === expectedGrader
                : ideas.grader === null || ideas.grader === undefined) &&
              isInt(raw.done_count) &&
              isInt(raw.total_items) &&
              raw.total_items > 0 &&
              raw.total_items === detail.total_items &&
              raw.done_count === detail.total_items &&
              isInt(ideas.answered_items) &&
              isInt(ideas.total_items) &&
              ideas.answered_items === detail.total_items &&
              ideas.total_items === detail.total_items &&
              isObj(counts) &&
              Object.values(counts).every(isInt) &&
              Object.values(counts).reduce((a: number, b) => a + (b as number), 0) === raw.done_count;
            if (ok && isObj(topCounts)) {
              const iGreat = isInt((counts as Record<string, unknown>).great) ? ((counts as Record<string, unknown>).great as number) : 0;
              const iPlainKeep = isInt((counts as Record<string, unknown>).plain_keep) ? ((counts as Record<string, unknown>).plain_keep as number) : 0;
              const tGreat = isInt(topCounts.great) ? topCounts.great : 0;
              const tKeep = isInt(topCounts.keep) ? topCounts.keep : 0;
              ok = iGreat === tGreat && iPlainKeep + iGreat === tKeep;
            }
            if (
              ok &&
              isObj(counts) &&
              ideasSavedAnswersRef.current.batchId === batchId &&
              ideasSavedAnswersRef.current.byKey.size > 0
            ) {
              const evidence: Record<string, number> = {
                great: 0,
                plain_keep: 0,
                fix: 0,
                dull: 0,
                drop: 0,
              };
              ideasSavedAnswersRef.current.byKey.forEach((value) => {
                const bucket = value === "keep" ? "plain_keep" : value;
                evidence[bucket] = (evidence[bucket] ?? 0) + 1;
              });
              const buckets = ["great", "plain_keep", "fix", "dull", "drop"];
              const fullEvidence = ideasSavedAnswersRef.current.byKey.size === detail.total_items;
              ok = buckets.every((bucket) => {
                const got = isInt((counts as Record<string, unknown>)[bucket])
                  ? ((counts as Record<string, unknown>)[bucket] as number)
                  : 0;
                const need = evidence[bucket] ?? 0;
                return fullEvidence ? got === need : got >= need;
              });
            }
          }
          if (!ok) {
            throw new Error("Could not verify these totals. Reopen this set to check your progress.");
          }
          recordVerifiedIdeasProgress(
            expectedGrader,
            batchId,
            Number((raw as Record<string, unknown>).done_count),
            detail.total_items,
          );
        }
        if (batchId === FUN_CHOICE) {
          if (res?.batch_id !== batchId || res.surface !== FUN_SURFACE ||
              res.total_items !== detail.total_items || res.done_count !== detail.total_items) {
            setError("Could not verify these totals. Reopen this set to check your progress.");
            return false;
          }
          setSummary(res);
          return true;
        }
        if (batchId.startsWith("label-drafts-")) {
          const expectedGrader = resolvePrivateDraftExpectedGrader(
            detail,
            listingGraderRef.current,
            isAccountLabeler,
            graderName,
          );
          if (!isValidPrivateDraftSummary(res, detail, expectedGrader)) {
            setError("Could not verify completion. Try again or reload the inbox.");
            return false;
          }
        }
        if (batchId.startsWith("label-cu-") && (res?.batch_id !== batchId ||
            res.total_items !== detail.total_items || res.done_count !== detail.total_items ||
            !assignedBreakdown(res, res.done_count, res.total_items))) {
          setError("Could not verify the totals. Reopen this set to check your progress.");
          return false;
        }
        if (
          batchId.startsWith(PAIR_RETRO_PREFIX) ||
          batchId.startsWith(IDEAS_PREFIX)
        ) {
          const expectedGrader =
            (typeof detail.grader === "string" && detail.grader.trim()) ||
            sessionGraderRef.current ||
            (!isAccountLabeler ? graderName.trim() : null);
          const expectedBatchTotal = Math.max(detail.total_items, 0);
          const sessionRoleMinCounts = batchId.startsWith(PAIR_RETRO_PREFIX)
            ? (() => {
                const single: Record<string, number> = {};
                const pair: Record<string, number> = {};
                sessionRetroAnswersRef.current.forEach(({ role, bucket }) => {
                  const target = role === "pair" ? pair : single;
                  target[bucket] = (target[bucket] ?? 0) + 1;
                });
                return { single, pair };
              })()
            : undefined;
          if (
            !isValidTrackedSummary(res, {
              batchId,
              surface: detail.surface,
              expectedGrader,
              expectedBatchTotal,
              isPairRetro: batchId.startsWith(PAIR_RETRO_PREFIX),
              minDoneCount: detail.already_completed > 0 ? detail.already_completed : undefined,
              expectedWithdrawnTriples:
                typeof detail.withdrawn_triples === "number" ? detail.withdrawn_triples : undefined,
              expectedDoneCount:
                detail.items.length === 0 &&
                typeof detail.withdrawn_triples === "number" &&
                detail.withdrawn_triples > 0
                  ? detail.already_completed
                  : undefined,
              sessionRoleMinCounts,
            })
          ) {
            setSummary(null);
            setSummaryFailed(true);
            setError("Could not verify these totals. Retry to check your progress.");
            return;
          }
        }
        setSummary(res);
        if (res.flagged_changes) setChanges(res.flagged_changes);
        if (res.check_score) {
          setCheckScore(res.check_score);
        }
        if (typeof res.daily_streak === "number") {
          setDailyStreak(res.daily_streak);
        }
        if (res.flagged_resolved_message !== undefined) {
          setFlaggedResolvedMessage(res.flagged_resolved_message ?? null);
        }
        return true;
      } catch (e: unknown) {
        if (request !== summaryRequest.current) return false;
        setSummary(null);
        setSummaryFailed(true);
        if (batchId === FUN_CHOICE && !isAdminAuthError(e)) {
          setError("Could not load your totals. Reopen this set to try again.");
          return false;
        }
        if (batchId.startsWith("label-drafts-") && !isAdminAuthError(e)) {
          setError("Could not verify completion. Try again or reload the inbox.");
          return false;
        }
        handleGradeDeckReadError(e, "Could not load batch summary", {
          clearSecret,
          setError,
        });
        return false;
      } finally {
        if (request === summaryRequest.current) {
          setSummaryLoading(false);
        }
      }
    },
    [secret, clearSecret, isAccountLabeler, read, seedIdeasEvidence],
  );

  const startBatch = useCallback(
    async (
      targetStage: "examples" | "batch",
      overrideBatchId?: string,
      options?: { fromStaleWordingReload?: boolean },
    ) => {
      const fromStaleWordingReload = Boolean(options?.fromStaleWordingReload);
      const cleanName = isAccountLabeler
        ? accountDisplayName
        : normalizeLabelerName(nameInput);
      if (!cleanName) return;
      retrySummaryRequestRef.current += 1;
      retryingPrivateDraftSummaryRef.current = false;
      setRetryingPrivateDraftSummary(false);
      setPendingPrivateDraftSummary(null);
      const targetBatchId = overrideBatchId ?? selectedBatchId;
      const isComparison = targetBatchId === FUN_CHOICE;
      if (isComparison && !canCompare) return;
      if (
        isAccountLabeler &&
        targetBatchId.startsWith("label-guess-ideas-v1-")
      ) {
        const rememberedIdeasGrader =
          ideasBatchGraderRef.current?.batchId === targetBatchId
            ? ideasBatchGraderRef.current.grader
            : null;
        const expectedIdeasEntryGrader = fromStaleWordingReload
          ? listingGraderRef.current &&
            rememberedIdeasGrader &&
            rememberedIdeasGrader !== listingGraderRef.current
            ? null
            : listingGraderRef.current || rememberedIdeasGrader
          : listingGraderRef.current;
        if (!expectedIdeasEntryGrader) {
          if (fromStaleWordingReload) setStaleWordingReload(true);
          setError("Could not verify this set. Reopen the inbox and try again.");
          return;
        }
      }
      if (overrideBatchId) {
        setSelectedBatchId(overrideBatchId);
      }
      const request = ++detailRequest.current;
      inFlightDetailBatchIdRef.current = targetBatchId;
      saveRequest.current += 1;
      setSaving(false);
      if (!isAccountLabeler) {
        try {
          localStorage.setItem(GRADER_NAME_STORAGE_KEY, cleanName);
        } catch {
          // storage unavailable
        }
      }
      setError(null);
      setNextCardsLoading(false);
      setNextCardsError(null);
      setLoading(true);
      setGrader(cleanName);
      setSessionSaved(0);
      setSessionSkipped(0);
      sessionRetroAnswersRef.current.clear();
      blockedRetroKeysRef.current.clear();
      maxRetroCompletedRef.current = 0;
      pendingRetroPairsRef.current = null;
      pendingRetroSinglesRef.current = null;
      lastAnswerWasRejectedRef.current = false;
      setRetroConflictNotice(null);
      setRetroRetryNotice(null);
      setComparisonOmit(null);
      summaryRequest.current += 1;
      setSummary(null);
      setSummaryFailed(false);
      setSummaryLoading(false);
      setLastCheckFeedback(null);
      if (!fromStaleWordingReload) {
        setStaleWordingReload(false);
        setNote("");
      }
      lastVerifiedIdeasDetailRef.current = null;
      try {
        const detail = await read<UnifiedBatchDetailResponse>(
          batchDetailPath(targetBatchId),
          secret,
          isComparison ? { cache: "no-store" } : labelRequestInit(isAccountLabeler ? null : cleanName),
        );
        if (request !== detailRequest.current) return;
        if (detail?.batch_id !== targetBatchId || (local && !targetBatchId.startsWith("label-cu-")) ||
            (isComparison ? !validFunChoiceBatch(detail) : detail.surface === FUN_SURFACE) ||
            (targetBatchId.startsWith(PAIR_RETRO_PREFIX) &&
              !isValidPairRetroDetail(
                detail,
                sessionGraderRef.current || (!isAccountLabeler ? cleanName : null),
                listedProgressByBatchRef.current.get(targetBatchId),
                getConfirmedRetroScope(detail.grader, detail.batch_id, detail.assignment_sha256),
              ))) {
          setError("Could not verify this set. Reopen the inbox and try again.");
          if (fromStaleWordingReload) setStaleWordingReload(true);
          return;
        }
        const isIdeasTarget = targetBatchId.startsWith("label-guess-ideas-v1-");
        const detailGraderRaw = (detail as { grader?: unknown }).grader;
        const detailGrader =
          typeof detailGraderRaw === "string" && detailGraderRaw.trim().length > 0
            ? detailGraderRaw.trim()
            : null;
        let preservedNoteNotSavedNotice: string | null = null;
        if (isIdeasTarget) {
          const rememberedIdeasGrader =
            ideasBatchGraderRef.current?.batchId === targetBatchId
              ? ideasBatchGraderRef.current.grader
              : null;
          const expectedGrader = isAccountLabeler
            ? fromStaleWordingReload
              ? listingGraderRef.current &&
                rememberedIdeasGrader &&
                rememberedIdeasGrader !== listingGraderRef.current
                ? null
                : listingGraderRef.current || rememberedIdeasGrader
              : listingGraderRef.current
            : cleanName;
          const listed = listedProgressByBatchRef.current.get(targetBatchId);
          const verified = expectedGrader
            ? verifiedIdeasProgressRef.current.get(`${expectedGrader}\0${targetBatchId}`)
            : undefined;
          const persistedScope = expectedGrader
            ? readPersistedIdeasScope(expectedGrader, targetBatchId)
            : null;
          const knownFloor = Math.max(
            listed?.completed_count ?? 0,
            verified?.completed_count ?? 0,
            persistedScope?.floor ?? 0,
          );
          const knownTotal =
            verified?.total_items ??
            (persistedScope && persistedScope.total > 0 ? persistedScope.total : undefined) ??
            listed?.total_items ??
            detail.total_items;
          const confirmedIdeasScope = expectedGrader
            ? getConfirmedIdeasScope(expectedGrader, targetBatchId)
            : undefined;
          const detailCountedRaw = (detail as { counted_answers?: unknown }).counted_answers;
          const detailCountedMap =
            detailCountedRaw && typeof detailCountedRaw === "object" && !Array.isArray(detailCountedRaw)
              ? (detailCountedRaw as Record<string, unknown>)
              : undefined;
          const detailDigestRaw = (detail as { counted_title_sha256?: unknown }).counted_title_sha256;
          const detailDigestMap =
            detailDigestRaw && typeof detailDigestRaw === "object" && !Array.isArray(detailDigestRaw)
              ? (detailDigestRaw as Record<string, unknown>)
              : undefined;
          const hasDigestField = Object.prototype.hasOwnProperty.call(detail, "counted_title_sha256");
          const enforceDigestCheck = Boolean(
            detailDigestMap !== undefined ||
              hasDigestField ||
              fromStaleWordingReload ||
              staleWordingReloadRef.current,
          );
          const confirmedKeyConflict = Boolean(
            confirmedIdeasScope &&
              Array.from(confirmedIdeasScope.entries()).some(([k, entry]) => {
                const pendingMatch = detail.items.find((it) => it.item_key === k);
                if (pendingMatch) {
                  const curSha = itemCardTitleSha256(pendingMatch);
                  if (entry.title_sha256 === null || curSha === entry.title_sha256) return true;
                }
                if (detailCountedMap !== undefined) {
                  const got = detailCountedMap[k];
                  if (typeof got !== "string") return true;
                  if (
                    entry.answer !== null &&
                    normalizeIdeasAnswer(got) !== normalizeIdeasAnswer(entry.answer)
                  ) {
                    return true;
                  }
                  if (entry.title_sha256 !== null && enforceDigestCheck) {
                    const gotSha = detailDigestMap?.[k];
                    if (typeof gotSha !== "string" || !gotSha || gotSha !== entry.title_sha256) {
                      return true;
                    }
                  }
                } else if (
                  entry.title_sha256 !== null &&
                  detailDigestMap !== undefined &&
                  k in detailDigestMap
                ) {
                  const gotSha = detailDigestMap[k];
                  if (typeof gotSha !== "string" || !gotSha || gotSha !== entry.title_sha256) {
                    return true;
                  }
                }
                return false;
              }),
          );
          const persistedScopeHash = expectedGrader
            ? ideasScopeHash(expectedGrader, targetBatchId)
            : null;
          const persistedDigestKeys =
            persistedScope && persistedScopeHash
              ? Array.from(
                  new Set([
                    ...(detailCountedMap && enforceDigestCheck ? Object.keys(detailCountedMap) : []),
                    ...(detailDigestMap ? Object.keys(detailDigestMap) : []),
                  ]),
                )
              : [];
          const persistedKeyConflict = Boolean(
            persistedScope &&
              persistedScopeHash &&
              (detail.items.some((it) => {
                const curSha = itemCardTitleSha256(it);
                return (
                  persistedScope.keyHashes.has(ideasKeyHash(persistedScopeHash, it.item_key)) ||
                  (curSha !== null &&
                    persistedScope.keyHashes.has(
                      ideasKeyHash(persistedScopeHash, it.item_key, curSha),
                    ))
                );
              }) ||
                persistedDigestKeys.some((k) => {
                  const expectedDigestHash =
                    persistedScope.digestHashes[ideasKeyHash(persistedScopeHash, k)];
                  if (!expectedDigestHash) return false;
                  const gotSha = detailDigestMap?.[k];
                  const gotDigestHash =
                    typeof gotSha === "string" && gotSha
                      ? ideasKeyHash(persistedScopeHash, k, gotSha)
                      : null;
                  return gotDigestHash !== expectedDigestHash;
                })),
          );
          const staleVsListing = Boolean(
            ((listed || verified || persistedScope) &&
              (detail.already_completed < knownFloor ||
                (knownFloor >= knownTotal && detail.items.length > 0))) ||
              confirmedKeyConflict ||
              persistedKeyConflict,
          );
          if (expectedGrader === null || detailGrader !== expectedGrader || staleVsListing) {
            if (expectedGrader === null || detailGrader !== expectedGrader) {
              pendingIdeasReconcileOptsRef.current = null;
              lastVerifiedIdeasDetailRef.current = null;
              ideasUserSaveSeqRef.current += 1;
            }
            if (fromStaleWordingReload) setStaleWordingReload(true);
            setError("Could not verify this set. Reopen the inbox and try again.");
            return;
          }
          if (detailGrader) {
            ideasBatchGraderRef.current = { batchId: targetBatchId, grader: detailGrader };
            recordVerifiedIdeasProgress(
              detailGrader,
              targetBatchId,
              detail.already_completed,
              detail.total_items,
            );
            writePersistedIdeasScope(detailGrader, targetBatchId, {
              floor: detail.already_completed,
              total: detail.total_items,
            });
          }
          const pendingOpts = pendingIdeasReconcileOptsRef.current;
          pendingIdeasReconcileOptsRef.current = null;
          lastVerifiedIdeasDetailRef.current = detailGrader
            ? {
                batchId: targetBatchId,
                grader: detailGrader,
                pendingKeys: new Set(detail.items.map((it) => it.item_key)),
                countedMap: detailCountedMap,
                digestMap: detailDigestMap,
                choices: detail.choices,
              }
            : null;
          if (
            pendingOpts?.noteNotSaved &&
            pendingOpts.batchId === targetBatchId &&
            pendingOpts.grader !== null &&
            pendingOpts.grader === detailGrader
          ) {
            const stillPending = detail.items.some((it) => it.item_key === pendingOpts.itemKey);
            const countedRaw = detailCountedMap?.[pendingOpts.itemKey];
            const savedSha = detailDigestMap?.[pendingOpts.itemKey];
            const answerMatches =
              typeof countedRaw === "string" &&
              VALID_IDEAS_ANSWERS.has(normalizeIdeasAnswer(countedRaw)) &&
              (pendingOpts.answer === null ||
                normalizeIdeasAnswer(countedRaw) === normalizeIdeasAnswer(pendingOpts.answer));
            const digestMatches =
              pendingOpts.titleSha !== null &&
              detailDigestMap !== undefined &&
              typeof savedSha === "string" &&
              savedSha === pendingOpts.titleSha;
            if (!stillPending && answerMatches && digestMatches) {
              const label =
                detail.choices.find((c) => c.value === countedRaw)?.label ?? countedRaw;
              preservedNoteNotSavedNotice = `Already saved as ${label}. Your new note was not saved.`;
            }
          }
        } else {
          pendingIdeasReconcileOptsRef.current = null;
          lastVerifiedIdeasDetailRef.current = null;
        }
        setStaleWordingReload(false);
        setUncertainIdeasItemKey(null);
        setReconcilingIdeasSave(false);
        setReconcileNotice(preservedNoteNotSavedNotice);
        const openedPrivateDraftOwner = detail.batch_id.startsWith("label-drafts-")
          ? resolvePrivateDraftExpectedGrader(
              detail,
              listingGraderRef.current,
              isAccountLabeler,
              cleanName,
            )
          : null;
        if (detail.batch_id.startsWith("label-drafts-") && detail.items.length > 0) {
          const latestListed = listedProgressByBatchRef.current.get(detail.batch_id);
          const detailCompleted = detail.already_completed ?? 0;
          const priorMax = getMaxPrivateDraftProgress(openedPrivateDraftOwner, detail.batch_id);
          const highestListedOrSeen = Math.max(
            latestListed?.completed_count ?? 0,
            priorMax?.completed_count ?? 0,
          );
          if (
            (latestListed &&
              (latestListed.total_items !== detail.total_items ||
                latestListed.completed_count >= latestListed.total_items)) ||
            highestListedOrSeen > detailCompleted ||
            highestListedOrSeen >= detail.total_items
          ) {
            setBatchDetail(null);
            setStage("intro");
            setError("This set changed. Reopen it from the inbox.");
            return;
          }
          if (openedPrivateDraftOwner) {
            recordPrivateDraftProgress(
              openedPrivateDraftOwner,
              detail.batch_id,
              detailCompleted,
              detail.total_items,
            );
          }
        }
        privateDraftOwnerRef.current = openedPrivateDraftOwner
          ? { batchId: detail.batch_id, grader: openedPrivateDraftOwner }
          : null;
        privateDraftRecoveryBlockedRef.current = false;
        openedSecretRef.current = secret;
        setBatchDetail(detail);
        if (detail.batch_id.startsWith(PAIR_RETRO_PREFIX)) {
          maxRetroCompletedRef.current = detail.already_completed;
          if (detail.items.length > 0) {
            const pairItems = detail.items.filter((it) => it.kind === "compare_pair");
            if (pairItems.length > 0) {
              pendingRetroPairsRef.current = {
                batchId: detail.batch_id,
                keys: new Set(pairItems.map((it) => it.item_key)),
              };
              pendingRetroSinglesRef.current = null;
            } else {
              pendingRetroPairsRef.current = null;
              pendingRetroSinglesRef.current = {
                batchId: detail.batch_id,
                keys: new Set(detail.items.map((it) => it.item_key)),
              };
            }
          }
          writeRetroGuard(detail.grader, detail.batch_id, detail.assignment_sha256, {
            floor: detail.already_completed,
            total: detail.total_items,
            withdrawn:
              typeof detail.withdrawn_triples === "number" ? detail.withdrawn_triples : 0,
            pendingPairs:
              pendingRetroPairsRef.current?.batchId === detail.batch_id
                ? pendingRetroPairsRef.current.keys.size
                : null,
            pendingSingles:
              pendingRetroSinglesRef.current?.batchId === detail.batch_id
                ? pendingRetroSinglesRef.current.keys.size
                : null,
          });
        }
        if (detail.flagged_changes) setChanges(detail.flagged_changes);
        setCheckScore(detail.check_score ?? null);
        if (typeof detail.daily_streak === "number") {
          setDailyStreak(detail.daily_streak);
        }
        if (detail.flagged_resolved_message !== undefined) {
          setFlaggedResolvedMessage(detail.flagged_resolved_message ?? null);
        }
        setExampleIdx(0);
        setExamplePick(null);
        setItemIdx(0);
        setNote("");
        setFixNote("");
        setNoteOpen(false);
        setPendingFix(false);
        setGuideFromCard(false);
        const guideKey = guideSeenStorageKey(detail.batch_id, cleanName);
        const alreadySawGuide = isComparison || Boolean(guideSeenMap[guideKey] || (!local && readSeenGuideMap()[guideKey]));
        const hasPracticeExamples = Boolean(detail.examples && detail.examples.length > 0);
        if (detail.total_items <= 0) {
          setStage("intro");
          setError("This set has no cards ready right now.");
          return;
        }
        if (targetStage === "batch" && detail.items.length === 0) {
          if (
            detail.already_completed < detail.total_items &&
            !(detail.withdrawn_triples && detail.withdrawn_triples > 0)
          ) {
            setNextCardsError(
              "Your saved answers are safe, but the next cards could not load. Try again.",
            );
            setStage("batch");
          } else if (detail.batch_id.startsWith("label-drafts-")) {
            const ok = await loadSummary(detail, cleanName);
            if (!ok) {
              setStage("intro");
              return;
            }
            setStage("summary");
          } else {
            setStage("summary");
            await loadSummary(detail, cleanName);
          }
        } else if (targetStage === "examples" && !hasPracticeExamples) {
          if (detail.items.length === 0) {
            if (
              detail.already_completed < detail.total_items &&
              !(detail.withdrawn_triples && detail.withdrawn_triples > 0)
            ) {
              setNextCardsError(
                "Your saved answers are safe, but the next cards could not load. Try again.",
              );
              setStage("batch");
            } else if (detail.batch_id.startsWith("label-drafts-")) {
              const ok = await loadSummary(detail, cleanName);
              if (!ok) {
                setStage("intro");
                return;
              }
              setStage("summary");
            } else {
              setStage("summary");
              await loadSummary(detail, cleanName);
            }
          } else if (!alreadySawGuide) {
            setGuideNextStage("batch");
            setStage("guide");
          } else {
            setStage("batch");
          }
        } else if (targetStage === "examples") {
          if (!alreadySawGuide) {
            setGuideNextStage("examples");
            setStage("guide");
          } else {
            setStage("examples");
          }
        } else if (!alreadySawGuide) {
          setGuideNextStage("batch");
          setStage("guide");
        } else {
          setStage("batch");
        }
      } catch (e: unknown) {
        if (request !== detailRequest.current) return;
        if (isComparison && !isAdminAuthError(e)) {
          setError("Could not load these comparisons. Reopen this set to try again.");
          return;
        }
        if (fromStaleWordingReload) {
          setStaleWordingReload(true);
        }
        handleGradeDeckReadError(e, "Could not load this batch", {
          clearSecret,
          setError,
        });
      } finally {
        if (request === detailRequest.current) {
          inFlightDetailBatchIdRef.current = null;
          setLoading(false);
          setInitialBatchesLoaded(true);
        }
      }
    },
    [isAccountLabeler, accountDisplayName, nameInput, selectedBatchId, secret, clearSecret, guideSeenMap, loadSummary, read, local, canCompare],
  );

  const reconcileIdeasSave = useCallback(
    async (
      detailSnapshot: UnifiedBatchDetailResponse,
      itemKey: string,
      graderName: string,
      opts?: { fromFreshSave?: boolean; noteNotSaved?: boolean },
    ) => {
      const request = ++detailRequest.current;
      setReconcilingIdeasSave(true);
      try {
        const refreshed = await read<
          UnifiedBatchDetailResponse & {
            counted_answers?: Record<string, string>;
            counted_title_sha256?: Record<string, string>;
            grader?: string | null;
          }
        >(
          batchDetailPath(detailSnapshot.batch_id),
          secret,
          labelRequestInit(isAccountLabeler ? null : graderName),
        );
        if (request !== detailRequest.current) return;
        const snapGraderRaw = (detailSnapshot as { grader?: unknown }).grader;
        const expectedGrader =
          (typeof snapGraderRaw === "string" && snapGraderRaw.trim()) ||
          listingGraderRef.current ||
          (!isAccountLabeler ? graderName.trim() : null);
        const refreshedGrader =
          typeof refreshed?.grader === "string" && refreshed.grader.trim()
            ? refreshed.grader.trim()
            : null;
        if (
          refreshed?.batch_id !== detailSnapshot.batch_id ||
          refreshed.total_items !== detailSnapshot.total_items ||
          expectedGrader === null ||
          refreshedGrader !== expectedGrader
        ) {
          setUncertainIdeasItemKey(itemKey);
          setError("Could not confirm whether your answer saved. Check saved status before trying again.");
          return;
        }
        const allowedValues = new Set(detailSnapshot.choices.map((c) => c.value));
        const countedMap = refreshed.counted_answers && typeof refreshed.counted_answers === "object" && !Array.isArray(refreshed.counted_answers)
          ? refreshed.counted_answers
          : undefined;
        const verifiedEntry = verifiedIdeasProgressRef.current.get(
          `${expectedGrader}\0${detailSnapshot.batch_id}`,
        );
        const persistedScope = readPersistedIdeasScope(expectedGrader, detailSnapshot.batch_id);
        const mergedConfirmed = getConfirmedIdeasScope(expectedGrader, detailSnapshot.batch_id);
        const knownCompletedFloor = Math.max(
          detailSnapshot.already_completed,
          verifiedEntry?.completed_count ?? 0,
          persistedScope?.floor ?? 0,
        );
        const refreshedCompleted = refreshed.already_completed;
        const regressedProgress =
          typeof refreshedCompleted !== "number" ||
          !Number.isSafeInteger(refreshedCompleted) ||
          refreshedCompleted < knownCompletedFloor;
        const priorSavedKeys =
          ideasSavedAnswersRef.current.batchId === detailSnapshot.batch_id
            ? ideasSavedAnswersRef.current.byKey
            : null;
        const reconcileScopeHashForLost = ideasScopeHash(expectedGrader, detailSnapshot.batch_id);
        const lostConfirmedAnswer = Boolean(
          (priorSavedKeys &&
            Array.from(priorSavedKeys.keys()).some(
              (k) =>
                refreshed.items.some((it) => it.item_key === k) ||
                (countedMap !== undefined &&
                  (countedMap[k] === undefined ||
                    normalizeIdeasAnswer(countedMap[k]) !==
                      normalizeIdeasAnswer(priorSavedKeys.get(k) ?? ""))),
            )) ||
            (mergedConfirmed &&
              Array.from(mergedConfirmed.entries()).some(([k, entry]) => {
                const pendingMatch = refreshed.items.find((it) => it.item_key === k);
                if (pendingMatch) {
                  const curSha = itemCardTitleSha256(pendingMatch);
                  if (entry.title_sha256 === null || curSha === entry.title_sha256) return true;
                }
                return false;
              })) ||
            (persistedScope &&
              reconcileScopeHashForLost &&
              refreshed.items.some((it) => {
                const curSha = itemCardTitleSha256(it);
                return (
                  persistedScope.keyHashes.has(
                    ideasKeyHash(reconcileScopeHashForLost, it.item_key),
                  ) ||
                  (curSha !== null &&
                    persistedScope.keyHashes.has(
                      ideasKeyHash(reconcileScopeHashForLost, it.item_key, curSha),
                    ))
                );
              })),
        );
        if (regressedProgress || lostConfirmedAnswer) {
          setUncertainIdeasItemKey(itemKey);
          setError("Could not confirm whether your answer saved. Check saved status before trying again.");
          return;
        }
        const countedRaw = countedMap?.[itemKey];
        const stillPending = refreshed.items.some((it) => it.item_key === itemKey);
        if (countedRaw !== undefined && (typeof countedRaw !== "string" || !allowedValues.has(countedRaw))) {
          setUncertainIdeasItemKey(itemKey);
          setError("Could not confirm whether your answer saved. Check saved status before trying again.");
          return;
        }
        if (!stillPending && !(typeof countedRaw === "string" && allowedValues.has(countedRaw))) {
          setUncertainIdeasItemKey(itemKey);
          setError("Could not confirm whether your answer saved. Check saved status before trying again.");
          return;
        }
        if (typeof countedRaw === "string" && allowedValues.has(countedRaw) && !stillPending) {
          const displayedCard = detailSnapshot.items.find((it) => it.item_key === itemKey)?.card;
          const displayedTitle =
            displayedCard && "title" in displayedCard && typeof displayedCard.title === "string"
              ? displayedCard.title.trim()
              : "";
          const displayedSha = displayedTitle ? sha256Hex(displayedTitle) : "";
          const digestMap =
            refreshed.counted_title_sha256 &&
            typeof refreshed.counted_title_sha256 === "object" &&
            !Array.isArray(refreshed.counted_title_sha256)
              ? refreshed.counted_title_sha256
              : undefined;
          const savedSha = digestMap?.[itemKey];
          if (
            digestMap === undefined ||
            !savedSha ||
            typeof savedSha !== "string" ||
            !displayedSha ||
            savedSha !== displayedSha
          ) {
            setStaleWordingReload(true);
            setUncertainIdeasItemKey(itemKey);
            setError("This card changed since your earlier answer was saved. Reload this set before answering.");
            return;
          }
          const expectedConfirmedAnswer = mergedConfirmed?.get(itemKey)?.answer ?? null;
          if (
            expectedConfirmedAnswer !== null &&
            normalizeIdeasAnswer(countedRaw) !== normalizeIdeasAnswer(expectedConfirmedAnswer)
          ) {
            setUncertainIdeasItemKey(itemKey);
            setError("Could not confirm whether your answer saved. Check saved status before trying again.");
            return;
          }
          if (ideasSavedAnswersRef.current.batchId !== detailSnapshot.batch_id) {
            ideasSavedAnswersRef.current = { batchId: detailSnapshot.batch_id, byKey: new Map() };
          }
          const byKey = ideasSavedAnswersRef.current.byKey;
          if (countedMap) {
            for (const [key, value] of Object.entries(countedMap)) {
              if (typeof value !== "string" || !allowedValues.has(value)) {
                setUncertainIdeasItemKey(itemKey);
                setError("Could not confirm whether your answer saved. Check saved status before trying again.");
                return;
              }
              const existing = byKey.get(key);
              if (
                existing !== undefined &&
                normalizeIdeasAnswer(existing) !== normalizeIdeasAnswer(value)
              ) {
                setUncertainIdeasItemKey(itemKey);
                setError("Could not confirm whether your answer saved. Check saved status before trying again.");
                return;
              }
            }
            for (const [key, value] of Object.entries(countedMap)) {
              byKey.set(key, value);
            }
          }
          byKey.set(itemKey, countedRaw);
          setStaleWordingReload(false);
          setUncertainIdeasItemKey(null);
          setError(null);
          const label = detailSnapshot.choices.find((c) => c.value === countedRaw)?.label ?? countedRaw;
          const pendingCandidate = pendingIdeasReconcileOptsRef.current;
          const pendingOpts =
            pendingCandidate &&
            pendingCandidate.batchId === detailSnapshot.batch_id &&
            pendingCandidate.itemKey === itemKey &&
            pendingCandidate.grader !== null &&
            pendingCandidate.grader === refreshedGrader &&
            (pendingCandidate.answer === null ||
              normalizeIdeasAnswer(pendingCandidate.answer) ===
                normalizeIdeasAnswer(countedRaw)) &&
            pendingCandidate.titleSha !== null &&
            pendingCandidate.titleSha === displayedSha
              ? pendingCandidate
              : null;
          pendingIdeasReconcileOptsRef.current = null;
          const effectiveNoteNotSaved = Boolean(opts?.noteNotSaved ?? pendingOpts?.noteNotSaved);
          const effectiveFromFreshSave = Boolean(opts?.fromFreshSave ?? pendingOpts?.fromFreshSave);
          if (effectiveNoteNotSaved) {
            setReconcileNotice(`Already saved as ${label}. Your new note was not saved.`);
          } else if (effectiveFromFreshSave) {
            setReconcileNotice(null);
          } else {
            setReconcileNotice(`Already saved as ${label}.`);
          }
          const nextFloor =
            refreshed.items.length === 0 ? refreshed.total_items : refreshed.already_completed;
          recordVerifiedIdeasProgress(
            refreshedGrader,
            detailSnapshot.batch_id,
            nextFloor,
            refreshed.total_items,
          );
          recordConfirmedIdeasKey(
            refreshedGrader,
            detailSnapshot.batch_id,
            itemKey,
            countedRaw,
            displayedSha || null,
            nextFloor,
            refreshed.total_items,
          );
          if (
          refreshed.batch_id.startsWith(PAIR_RETRO_PREFIX) &&
          typeof refreshed.grader === "string" &&
          refreshed.grader.trim() &&
          (!listedProgressGraderRef.current ||
            matchesTrustedGrader(refreshed.grader, listedProgressGraderRef.current))
        ) {
          listedProgressByBatchRef.current.set(refreshed.batch_id, {
            completed_count: refreshed.already_completed,
            raw_completed_count: refreshed.already_completed,
            total_items: refreshed.total_items,
            withdrawn_triples:
              typeof refreshed.withdrawn_triples === "number"
                ? refreshed.withdrawn_triples
                : undefined,
          });
        }
        setBatchDetail(refreshed);
          setItemIdx(0);
          setNote("");
          setFixNote("");
          setNoteOpen(false);
          setPendingFix(false);
          if (refreshed.items.length === 0) {
            setBatches((prev) =>
              prev.map((b) =>
                b.batch_id === detailSnapshot.batch_id
                  ? { ...b, completed_count: b.total_items }
                  : b,
              ),
            );
            setStage("summary");
            void loadSummary(refreshed, graderName);
          }
          return;
        }
        const reconcileScopeHash = ideasScopeHash(expectedGrader, detailSnapshot.batch_id);
        const reconcileItemSha = itemCardTitleSha256(
          detailSnapshot.items.find((it) => it.item_key === itemKey),
        );
        const isConfirmedConflictKey = Boolean(
          getConfirmedIdeasScope(expectedGrader, detailSnapshot.batch_id)?.has(itemKey) ||
            (persistedScope &&
              reconcileScopeHash &&
              (persistedScope.keyHashes.has(ideasKeyHash(reconcileScopeHash, itemKey)) ||
                (reconcileItemSha !== null &&
                  persistedScope.keyHashes.has(
                    ideasKeyHash(reconcileScopeHash, itemKey, reconcileItemSha),
                  )))),
        );
        if (stillPending && countedRaw === undefined && !isConfirmedConflictKey) {
          pendingIdeasReconcileOptsRef.current = null;
          setUncertainIdeasItemKey(null);
          setError("Nothing was saved for this card. You can try again.");
          return;
        }
        setUncertainIdeasItemKey(itemKey);
        setError("Could not confirm whether your answer saved. Check saved status before trying again.");
      } catch {
        if (request !== detailRequest.current) return;
        setUncertainIdeasItemKey(itemKey);
        setError("Could not confirm whether your answer saved. Check saved status before trying again.");
      } finally {
        if (request === detailRequest.current) {
          setReconcilingIdeasSave(false);
        }
      }
    },
    [read, secret, isAccountLabeler, loadSummary],
  );
  const reconcileIdeasSaveRef = useRef(reconcileIdeasSave);
  reconcileIdeasSaveRef.current = reconcileIdeasSave;

  const finishExamples = () => {
    if (!batchDetail || !grader) return;
    markExamplesCompleted(batchDetail.batch_id);
    setExamplesDoneMap((prev) => ({ ...prev, [batchDetail.batch_id]: true }));
    if (batchDetail.items.length === 0) {
      setStage("summary");
      void loadSummary(batchDetail, grader);
    } else {
      setItemIdx(0);
      setStage("batch");
    }
  };

  const loadNextStageCards = useCallback(
    async (currentDetail: UnifiedBatchDetailResponse, currentGrader: string) => {
      const request = ++detailRequest.current;
      inFlightDetailBatchIdRef.current = currentDetail.batch_id;
      setNextCardsLoading(true);
      setNextCardsError(null);
      try {
        const refreshed = await read<UnifiedBatchDetailResponse>(
          batchDetailPath(currentDetail.batch_id),
          secret,
          labelRequestInit(isAccountLabeler ? null : currentGrader),
        );
        if (request !== detailRequest.current) return;
        if (refreshed?.batch_id !== currentDetail.batch_id) {
          throw new Error("Unexpected batch response");
        }
        if (currentDetail.batch_id.startsWith(PAIR_RETRO_PREFIX)) {
          const expectedGrader =
            (typeof currentDetail.grader === "string" && currentDetail.grader.trim()) ||
            sessionGraderRef.current ||
            (!isAccountLabeler ? currentGrader.trim() : null);
          const expectedSha = currentDetail.assignment_sha256;
          const currentWithdrawn =
            typeof currentDetail.withdrawn_triples === "number" ? currentDetail.withdrawn_triples : 0;
          const refreshedWithdrawn =
            typeof refreshed.withdrawn_triples === "number" ? refreshed.withdrawn_triples : 0;
          const withdrawalIncreased = refreshedWithdrawn > currentWithdrawn;
          const persistedRetroGuard = readRetroGuard(
            expectedGrader,
            currentDetail.batch_id,
            expectedSha,
          );
          const baselineCompleted = Math.max(
            currentDetail.already_completed,
            maxRetroCompletedRef.current,
            persistedRetroGuard && persistedRetroGuard.withdrawn === currentWithdrawn
              ? persistedRetroGuard.floor
              : 0,
          );
          const confirmedScope = getConfirmedRetroScope(
            refreshed.grader,
            refreshed.batch_id,
            refreshed.assignment_sha256,
          );
          const maxAllowedDrop = maxRetroWithdrawalDrop(
            refreshed.total_items,
            currentWithdrawn,
            refreshedWithdrawn,
            baselineCompleted,
            pendingRetroPairsRef.current?.batchId === currentDetail.batch_id
              ? pendingRetroPairsRef.current.keys
              : null,
            pendingRetroSinglesRef.current?.batchId === currentDetail.batch_id
              ? pendingRetroSinglesRef.current.keys
              : null,
            sessionRetroAnswersRef.current,
            confirmedScope,
          );
          const progressDroppedTooFar =
            refreshed.already_completed < baselineCompleted - maxAllowedDrop;
          const allowBlockedAfterSwap = (it: { item_key: string }) =>
            refreshed.items.length > 0 && refreshed.items[0].item_key !== it.item_key;
          if (
            typeof refreshed.grader !== "string" ||
            !refreshed.grader.trim() ||
            !matchesTrustedGrader(refreshed.grader, expectedGrader) ||
            typeof refreshed.assignment_sha256 !== "string" ||
            !refreshed.assignment_sha256.trim() ||
            !expectedSha ||
            refreshed.assignment_sha256 !== expectedSha ||
            progressDroppedTooFar ||
            refreshed.items.some((it) => {
              if (sessionRetroAnswersRef.current.has(it.item_key)) return true;
              if (confirmedScope?.has(it.item_key)) return true;
              if (
                persistedRetroGuard &&
                persistedRetroGuard.keyHashes.has(
                  retroKeyHash(persistedRetroGuard.scopeHash, it.item_key),
                )
              ) {
                return true;
              }
              const blockedEntry = blockedRetroKeysRef.current.get(it.item_key);
              if (blockedEntry?.permanent) return true;
              if (allowBlockedAfterSwap(it)) return false;
              return isBlockedRetroItem(it, refreshedWithdrawn);
            })
          ) {
            throw new Error("Unexpected batch response");
          }
          blockedRetroKeysRef.current.forEach((entry, key) => {
            if (entry.permanent) return;
            const isPresentBehindFront =
              refreshed.items.length > 0 &&
              refreshed.items[0].item_key !== key &&
              refreshed.items.some((it) => it.item_key === key);
            const allowedByDrop =
              lastAnswerWasRejectedRef.current &&
              refreshedWithdrawn > 0 &&
              refreshed.already_completed < currentDetail.already_completed;
            if (
              withdrawalIncreased ||
              allowedByDrop ||
              isPresentBehindFront ||
              refreshed.items.some((it) => it.item_key === key && it.position !== entry.position)
            ) {
              blockedRetroKeysRef.current.delete(key);
            }
          });
          maxRetroCompletedRef.current =
            maxAllowedDrop > 0 && refreshed.already_completed < baselineCompleted
              ? refreshed.already_completed
              : Math.max(maxRetroCompletedRef.current, refreshed.already_completed);
          if (refreshed.items.length > 0) {
            const pairItems = refreshed.items.filter((it) => it.kind === "compare_pair");
            if (pairItems.length > 0) {
              pendingRetroPairsRef.current = {
                batchId: refreshed.batch_id,
                keys: new Set(pairItems.map((it) => it.item_key)),
              };
              pendingRetroSinglesRef.current = null;
            } else {
              pendingRetroPairsRef.current = null;
              pendingRetroSinglesRef.current = {
                batchId: refreshed.batch_id,
                keys: new Set(refreshed.items.map((it) => it.item_key)),
              };
            }
          }
          writeRetroGuard(refreshed.grader, refreshed.batch_id, refreshed.assignment_sha256, {
            floor: refreshed.already_completed,
            total: refreshed.total_items,
            withdrawn: refreshedWithdrawn,
            pendingPairs:
              pendingRetroPairsRef.current?.batchId === refreshed.batch_id
                ? pendingRetroPairsRef.current.keys.size
                : null,
            pendingSingles:
              pendingRetroSinglesRef.current?.batchId === refreshed.batch_id
                ? pendingRetroSinglesRef.current.keys.size
                : null,
            replaceBaseline: refreshed.already_completed < baselineCompleted,
          });
        }
        if (
          refreshed.batch_id.startsWith(PAIR_RETRO_PREFIX) &&
          typeof refreshed.grader === "string" &&
          refreshed.grader.trim() &&
          (!listedProgressGraderRef.current ||
            matchesTrustedGrader(refreshed.grader, listedProgressGraderRef.current))
        ) {
          listedProgressByBatchRef.current.set(refreshed.batch_id, {
            completed_count: refreshed.already_completed,
            raw_completed_count: refreshed.already_completed,
            total_items: refreshed.total_items,
            withdrawn_triples:
              typeof refreshed.withdrawn_triples === "number"
                ? refreshed.withdrawn_triples
                : undefined,
          });
        }
        setBatchDetail(refreshed);
        setBatches((prev) =>
          prev.map((b) => {
            if (b.batch_id !== refreshed.batch_id) return b;
            const nextRow = {
              ...b,
              completed_count: refreshed.already_completed,
              total_items: refreshed.total_items,
              ...(typeof refreshed.withdrawn_triples === "number"
                ? { withdrawn_triples: refreshed.withdrawn_triples }
                : {}),
            };
            return remainingItemsForBatch(nextRow) === 0
              ? { ...nextRow, start_here: false }
              : nextRow;
          }),
        );
        if (refreshed.items.length > 0) {
          lastAnswerWasRejectedRef.current = false;
          setError(null);
          setNote("");
          setFixNote("");
          setNoteOpen(false);
          setPendingFix(false);
          setItemIdx(0);
          setStage("batch");
        } else if (
          refreshed.already_completed < refreshed.total_items &&
          !(refreshed.withdrawn_triples && refreshed.withdrawn_triples > 0)
        ) {
          setNextCardsError(
            lastAnswerWasRejectedRef.current
              ? "Your last answer was not saved, and fresh cards could not load. Return to the inbox and reopen this set."
              : "Your last answer was saved, but the next cards could not load. Try again.",
          );
        } else {
          lastAnswerWasRejectedRef.current = false;
          setStage("summary");
          void loadSummary(refreshed, currentGrader);
        }
      } catch (e: unknown) {
        if (request !== detailRequest.current) return;
        if (isAdminAuthError(e)) {
          clearSecret({ rejected: true });
          return;
        }
        setNextCardsError(
          lastAnswerWasRejectedRef.current
            ? "Your last answer was not saved, and fresh cards could not load. Return to the inbox and reopen this set."
            : "Your last answer was saved, but the next cards could not load. Try again.",
        );
      } finally {
        if (request === detailRequest.current) {
          inFlightDetailBatchIdRef.current = null;
          setNextCardsLoading(false);
        }
      }
    },
    [secret, isAccountLabeler, read, loadSummary, clearSecret],
  );

  const submitAnswer = useCallback(
    async (
      answer: string,
      { preview, playedReason, fixTag }: {
        preview?: SearchPreview;
        playedReason?: string;
        fixTag?: string;
      } = {},
    ) => {
      if (
        !batchDetail ||
        !grader ||
        saving ||
        staleWordingReloadRef.current ||
        reconcilingIdeasSaveRef.current ||
        Boolean(uncertainIdeasItemKeyRef.current)
      ) return;
      const item = batchDetail.items[itemIdx];
      if (!item || !hasCardWords(item) || itemLacksCardWords(item)) return;
      if (
        batchDetail.batch_id.startsWith(PAIR_RETRO_PREFIX) &&
        isBlockedRetroItem(
          item,
          typeof batchDetail.withdrawn_triples === "number" ? batchDetail.withdrawn_triples : 0,
        )
      ) {
        return;
      }
      const choices = inInbox ? item.choices ?? [] : item.choices ?? batchDetail.choices;
      if (played && (!local || !pastPlay(item))) return;
      if (answer === "preview" || (inInbox && answer === "typed") || (searchTask && !local)) return;
      if (searchTask && answer !== "skip") {
        if (!isAccountLabeler || !preview || !["fits", "nothing", "miss"].includes(answer)) return;
        if (answer === "fits" && !preview.first_title) return;
      } else if (!choices.some((c) => c.value === answer)) return;
      if (answer === "typed" && (!note.trim() || note.length > 150)) {
        setError("Enter a search of up to 150 characters or skip.");
        return;
      }

      const blockPrivateDraft = (
        msg = "Could not verify your account for this set. Reload the inbox before saving.",
        bumpGen = true,
      ) => {
        privateDraftRecoveryBlockedRef.current = true;
        if (bumpGen) privateDraftBlockGenRef.current += 1;
        setPrivateDraftIdentityMissing(true);
        setPrivateDraftBlockedChoice(answer);
        setError(msg);
      };
      if (isPrivateDraft && (privateDraftRecoveryBlockedRef.current || reloadingPrivateDraftIdentityRef.current)) {
        blockPrivateDraft(undefined, false);
        return;
      }
      const existingPrivateDraftOwner =
        isPrivateDraft && privateDraftOwnerRef.current?.batchId === batchDetail.batch_id
          ? privateDraftOwnerRef.current.grader
          : null;
      const originalExpectedGrader = isPrivateDraft
        ? existingPrivateDraftOwner ??
          resolvePrivateDraftExpectedGrader(
            batchDetail,
            listingGraderRef.current,
            isAccountLabeler,
            grader,
          )
        : null;
      if (isPrivateDraft && !existingPrivateDraftOwner && originalExpectedGrader) {
        privateDraftOwnerRef.current = { batchId: batchDetail.batch_id, grader: originalExpectedGrader };
      }
      const matchesOriginalPrivateDraftIdentity = () =>
        !isPrivateDraft ||
        (!privateDraftRecoveryBlockedRef.current &&
          !reloadingPrivateDraftIdentityRef.current &&
          originalExpectedGrader !== null &&
          resolvePrivateDraftExpectedGrader(
            batchDetail,
            listingGraderRef.current,
            isAccountLabeler,
            grader,
          ) === originalExpectedGrader);
      if (!matchesOriginalPrivateDraftIdentity()) {
        blockPrivateDraft();
        return;
      }

      setSaving(true);
      const thisSave = ++saveRequest.current;
      detailRequest.current += 1;
      inFlightDetailBatchIdRef.current = null;
      setError(null);
      setPrivateDraftIdentityMissing(false);
      setPrivateDraftBlockedChoice(null);
      setStaleWordingReload(false);
      setUncertainIdeasItemKey(null);
      setReconcilingIdeasSave(false);
      setReconcileNotice(null);
      pendingIdeasReconcileOptsRef.current = null;
      const thisUserSaveSeq = ++ideasUserSaveSeqRef.current;
      lastVerifiedIdeasDetailRef.current = null;
      const isIdeasBatchEarly = batchDetail.batch_id.startsWith("label-guess-ideas-v1-");
      const earlyDetailGraderRaw = (batchDetail as { grader?: unknown }).grader;
      const earlyIdeasGrader = isIdeasBatchEarly
        ? (typeof earlyDetailGraderRaw === "string" && earlyDetailGraderRaw.trim()) ||
          (ideasBatchGraderRef.current?.batchId === batchDetail.batch_id
            ? ideasBatchGraderRef.current.grader
            : null) ||
          listingGraderRef.current ||
          (!isAccountLabeler ? grader.trim() : null)
        : null;
      const earlyTitleSha = isIdeasBatchEarly ? itemCardTitleSha256(item) : null;
      const matchesIdeasReceiptAttribution = (payload: UnifiedLabelAnswerResponse | null) => {
        const payloadGrader =
          typeof payload?.grader === "string" ? payload.grader.trim() : "";
        return Boolean(
          isIdeasBatchEarly &&
            earlyIdeasGrader &&
            payload?.status === "ok" &&
            payload.batch_id === batchDetail.batch_id &&
            payload.surface === batchDetail.surface &&
            payloadGrader &&
            payloadGrader === earlyIdeasGrader &&
            payload.item_key === item.item_key &&
            payload.position === item.position &&
            payload.answer === answer,
        );
      };
      const recordLateIdeasNoteNotSaved = (payload: UnifiedLabelAnswerResponse | null) => {
        if (
          !isIdeasBatchEarly ||
          thisUserSaveSeq !== ideasUserSaveSeqRef.current ||
          !activeSecret.current ||
          !earlyIdeasGrader ||
          (isAccountLabeler && listingGraderRef.current !== earlyIdeasGrader) ||
          !earlyTitleSha ||
          !matchesIdeasReceiptAttribution(payload) ||
          payload?.note_not_saved !== true
        ) {
          return;
        }
        const verified = lastVerifiedIdeasDetailRef.current;
        if (
          verified &&
          verified.batchId === batchDetail.batch_id &&
          verified.grader === earlyIdeasGrader &&
          !verified.pendingKeys.has(item.item_key)
        ) {
          const countedRaw = verified.countedMap?.[item.item_key];
          const savedSha = verified.digestMap?.[item.item_key];
          if (
            typeof countedRaw === "string" &&
            normalizeIdeasAnswer(countedRaw) === normalizeIdeasAnswer(payload.answer) &&
            typeof savedSha === "string" &&
            savedSha === earlyTitleSha
          ) {
            const label =
              verified.choices.find((c) => c.value === countedRaw)?.label ?? countedRaw;
            setReconcileNotice(`Already saved as ${label}. Your new note was not saved.`);
            return;
          }
        }
        if (
          activeDetailRef.current?.batchId &&
          activeDetailRef.current.batchId !== batchDetail.batch_id &&
          (stageRef.current === "batch" || stageRef.current === "summary")
        ) {
          return;
        }
        pendingIdeasReconcileOptsRef.current = {
          batchId: batchDetail.batch_id,
          grader: earlyIdeasGrader,
          itemKey: item.item_key,
          answer: payload.answer,
          titleSha: earlyTitleSha,
          fromFreshSave: false,
          noteNotSaved: true,
        };
      };
      const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));
      try {
        const outgoingNote = answer === "fix" ? formatFixReasonNote(fixTag, fixNote, note) : note.trim();
        const payloadBody: Record<string, unknown> = {
          batch_id: batchDetail.batch_id,
          expert: effectiveExpert,
          position: item.position,
          item_key: item.item_key,
          answer,
          note: inInbox || comparing || answer === "skip" ? null : outgoingNote || null,
          ...(comparing && comparisonOmit !== null ? { comparison_omit: comparisonOmit } : {}),
          ...(played && playedReason ? { played_reason: playedReason } : {}),
          ...(searchTask && preview && answer !== "skip" ? { preview_receipt: preview.receipt } : {}),
          ...(inInbox || showEarnings ? { elapsed_ms: elapsed() } : {}),
        };
        const isIdeasBatch = batchDetail.batch_id.startsWith("label-guess-ideas-v1-");
        if (isIdeasBatch && item.card && "title" in item.card && typeof item.card.title === "string" && item.card.title.trim()) {
          payloadBody.displayed_title_sha256 = sha256Hex(item.card.title.trim());
        }
        if (!isAccountLabeler) {
          payloadBody.grader = grader;
        }
        let res: Response;
        if (local) {
          res = await local.post("answers", payloadBody);
        } else {
          if (isAccountLabeler && secret !== openedSecretRef.current) {
            const expectedOwner =
              privateDraftOwnerRef.current?.batchId === batchDetail.batch_id
                ? privateDraftOwnerRef.current.grader
                : activeDetailRef.current?.grader ??
                  (ideasBatchGraderRef.current?.batchId === batchDetail.batch_id
                    ? ideasBatchGraderRef.current.grader
                    : null) ??
                  listingGraderRef.current ??
                  sessionGraderRef.current;
            const blockGenAtVerifyStart = privateDraftBlockGenRef.current;
            let verifyRes: UnifiedBatchListResponse | null = null;
            let verifiedGrader: string | null = null;
            if (secret) {
              try {
                verifyRes = await read<UnifiedBatchListResponse>(
                  listPath,
                  secret,
                  labelRequestInit(null),
                );
                if (thisSave !== saveRequest.current) return;
                verifiedGrader =
                  typeof verifyRes?.grader === "string" && verifyRes.grader.trim()
                    ? verifyRes.grader.trim()
                    : null;
              } catch {
                if (thisSave !== saveRequest.current) return;
                verifiedGrader = null;
              }
            }
            const intervenedDuringVerify =
              isPrivateDraft &&
              (privateDraftBlockGenRef.current !== blockGenAtVerifyStart ||
                privateDraftRecoveryBlockedRef.current ||
                !matchesOriginalPrivateDraftIdentity());
            const sessionChangedDuringVerify =
              intervenedDuringVerify ||
              activeSecret.current !== secret ||
              (listingGraderRef.current !== null &&
                expectedOwner !== null &&
                listingGraderRef.current !== expectedOwner);
            if (
              sessionChangedDuringVerify ||
              !verifiedGrader ||
              !expectedOwner ||
              verifiedGrader !== expectedOwner
            ) {
              if (isPrivateDraft && (sessionChangedDuringVerify || !verifiedGrader)) {
                blockPrivateDraft("Could not verify your account for this set. Reload the inbox before saving.");
                return;
              }
              detailRequest.current += 1;
              summaryRequest.current += 1;
              saveRequest.current += 1;
              inFlightDetailBatchIdRef.current = null;
              openedSecretRef.current = null;
              setSaving(false);
              setBatchDetail(null);
              setStage("intro");
              setError("Account changed. Reopen this set from your inbox.");
              void loadBatches(null, { preserveError: true });
              return;
            }
            const verifyEntry = (verifyRes?.batches ?? []).find(
              (b) => b.batch_id === batchDetail.batch_id,
            );
            const expectedCompleted = batchDetail.already_completed + itemIdx;
            if (isPrivateDraft) {
              const latestListedAfterVerify = listedProgressByBatchRef.current.get(
                batchDetail.batch_id,
              );
              const latestGraderAfterVerify = listedProgressGraderRef.current;
              const priorMax = getMaxPrivateDraftProgress(expectedOwner, batchDetail.batch_id);
              const sameGraderListed =
                latestGraderAfterVerify === expectedOwner ? latestListedAfterVerify : undefined;
              const highestSeen = Math.max(
                expectedCompleted,
                priorMax?.completed_count ?? 0,
                sameGraderListed?.completed_count ?? 0,
              );
              if (verifyEntry) {
                recordPrivateDraftProgress(
                  expectedOwner,
                  batchDetail.batch_id,
                  verifyEntry.completed_count,
                  verifyEntry.total_items,
                );
              }
              const latestListingBad =
                !latestListedAfterVerify ||
                latestGraderAfterVerify !== expectedOwner ||
                latestListedAfterVerify.total_items !== batchDetail.total_items ||
                latestListedAfterVerify.completed_count >= latestListedAfterVerify.total_items ||
                latestListedAfterVerify.completed_count !== expectedCompleted ||
                latestListedAfterVerify.completed_count < highestSeen;
              if (
                latestListingBad ||
                !verifyEntry ||
                verifyEntry.total_items !== batchDetail.total_items ||
                verifyEntry.completed_count >= verifyEntry.total_items ||
                verifyEntry.completed_count !== expectedCompleted ||
                verifyEntry.completed_count < highestSeen
              ) {
                blockPrivateDraft();
                return;
              }
            } else if (
              !verifyEntry ||
              verifyEntry.total_items !== batchDetail.total_items ||
              verifyEntry.completed_count >= verifyEntry.total_items ||
              verifyEntry.completed_count > expectedCompleted
            ) {
              detailRequest.current += 1;
              summaryRequest.current += 1;
              saveRequest.current += 1;
              inFlightDetailBatchIdRef.current = null;
              openedSecretRef.current = null;
              setSaving(false);
              setBatchDetail(null);
              setStage("intro");
              setError("This set changed. Reopen it from the inbox.");
              void loadBatches(null, { preserveError: true });
              return;
            }
            openedSecretRef.current = secret;
          }
          const requestBody =
            batchDetail.batch_id.startsWith(PAIR_RETRO_PREFIX) &&
            batchDetail.assignment_sha256
              ? { ...payloadBody, assignment_sha256: batchDetail.assignment_sha256 }
              : payloadBody;
          if (isPrivateDraft && originalExpectedGrader) {
            inFlightPrivateDraftSaveRef.current = {
              saveId: thisSave,
              batchId: batchDetail.batch_id,
              grader: originalExpectedGrader,
              totalItems: batchDetail.total_items,
              expectedAfter: batchDetail.already_completed + itemIdx + 1,
              receiptConfirmed: false,
              sawAdvanceListing: false,
            };
          }
          res = await saveWithOneRetry(
            () =>
              adminFetch("/api/admin/ranking/label/answers", secret, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(requestBody),
              }),
            sleep,
            startWait,
            () =>
              thisSave === saveRequest.current &&
              activeSecret.current === secret &&
              matchesOriginalPrivateDraftIdentity(),
          );
        }
        clearNotice();
        if (thisSave !== saveRequest.current) {
          if (isIdeasBatch && res.ok) {
            const latePayload = (await res.json().catch(() => null)) as UnifiedLabelAnswerResponse | null;
            recordLateIdeasNoteNotSaved(latePayload);
          }
          return;
        }
        if (!matchesOriginalPrivateDraftIdentity()) {
          blockPrivateDraft();
          return;
        }
        if (!res.ok) {
          if (batchDetail.batch_id.startsWith(PAIR_RETRO_PREFIX) && res.status === 409) {
            const retroText = await res.text().catch(() => "");
            if (thisSave !== saveRequest.current) return;
            if (/already saved/i.test(retroText)) {
              let detailMessage = "This card was already saved.";
              try {
                const parsed = JSON.parse(retroText) as { detail?: unknown };
                if (typeof parsed?.detail === "string" && parsed.detail.trim()) {
                  detailMessage = parsed.detail.trim();
                }
              } catch {
                if (retroText.trim()) detailMessage = retroText.trim();
              }
              const currentWithdrawn =
                typeof batchDetail.withdrawn_triples === "number" ? batchDetail.withdrawn_triples : 0;
              blockedRetroKeysRef.current.set(item.item_key, {
                position: item.position,
                withdrawn: currentWithdrawn,
                permanent: true,
              });
              const confirmedGrader =
                (typeof batchDetail.grader === "string" && batchDetail.grader.trim()) ||
                sessionGraderRef.current ||
                (!isAccountLabeler ? grader.trim() : null);
              recordConfirmedRetroKey(
                confirmedGrader,
                batchDetail.batch_id,
                batchDetail.assignment_sha256,
                item.item_key,
              );
              lastAnswerWasRejectedRef.current = false;
              const knownBeforeConflict = Math.max(
                batchDetail.already_completed + itemIdx,
                maxRetroCompletedRef.current,
              );
              const trustedCompleted = Math.min(
                batchDetail.total_items,
                sessionRetroAnswersRef.current.has(item.item_key)
                  ? knownBeforeConflict
                  : knownBeforeConflict + 1,
              );
              maxRetroCompletedRef.current = trustedCompleted;
              const confirmedScopeAfter = getConfirmedRetroScope(
                confirmedGrader,
                batchDetail.batch_id,
                batchDetail.assignment_sha256,
              );
              const countUnanswered = (ref: { batchId: string; keys: Set<string> } | null) => {
                if (!ref || ref.batchId !== batchDetail.batch_id) return null;
                let count = 0;
                ref.keys.forEach((k) => {
                  if (!sessionRetroAnswersRef.current.has(k) && !confirmedScopeAfter?.has(k)) {
                    count += 1;
                  }
                });
                return count;
              };
              writeRetroGuard(confirmedGrader, batchDetail.batch_id, batchDetail.assignment_sha256, {
                floor: trustedCompleted,
                total: batchDetail.total_items,
                withdrawn: currentWithdrawn,
                pendingPairs: countUnanswered(pendingRetroPairsRef.current),
                pendingSingles: countUnanswered(pendingRetroSinglesRef.current),
                itemKey: item.item_key,
              });
              const savedMatch = /already saved as\s+([a-z_]+)/i.exec(detailMessage);
              if (savedMatch) {
                const rawSaved = savedMatch[1].toLowerCase();
                const bucket = rawSaved === "keep" ? "plain_keep" : rawSaved;
                if (["great", "plain_keep", "fix", "dull", "drop"].includes(bucket)) {
                  sessionRetroAnswersRef.current.set(item.item_key, {
                    role: item.kind === "compare_pair" ? "pair" : "single",
                    bucket,
                  });
                }
              }
              try {
                const request = ++detailRequest.current;
                const refreshed = await read<UnifiedBatchDetailResponse>(
                  batchDetailPath(batchDetail.batch_id),
                  secret,
                  labelRequestInit(isAccountLabeler ? null : grader),
                );
                if (thisSave !== saveRequest.current || request !== detailRequest.current) return;
                if (refreshed?.batch_id === batchDetail.batch_id) {
                  const expectedGrader =
                    (typeof batchDetail.grader === "string" && batchDetail.grader.trim()) ||
                    sessionGraderRef.current ||
                    (!isAccountLabeler ? grader.trim() : null);
                  if (
                    typeof refreshed.grader !== "string" ||
                    !refreshed.grader.trim() ||
                    !matchesTrustedGrader(refreshed.grader, expectedGrader)
                  ) {
                    setBatchDetail({
                      ...batchDetail,
                      items: [],
                      already_completed: trustedCompleted,
                    });
                    setItemIdx(0);
                    setNote("");
                    setFixNote("");
                    setNoteOpen(false);
                    setPendingFix(false);
                    setRetroConflictNotice(detailMessage);
                    setNextCardsError("Could not verify this set. Reopen the inbox and try again.");
                    setError("Could not verify this set. Reopen the inbox and try again.");
                    return;
                  }
                  const expectedSha = batchDetail.assignment_sha256;
                  if (
                    typeof refreshed.assignment_sha256 !== "string" ||
                    !refreshed.assignment_sha256.trim() ||
                    !expectedSha ||
                    refreshed.assignment_sha256 !== expectedSha
                  ) {
                    setBatchDetail({
                      ...batchDetail,
                      items: [],
                      already_completed: trustedCompleted,
                    });
                    setItemIdx(0);
                    setNote("");
                    setFixNote("");
                    setNoteOpen(false);
                    setPendingFix(false);
                    setRetroConflictNotice(detailMessage);
                    setNextCardsError("This set changed. Reload the inbox before answering.");
                    setError("This set changed. Reload the inbox before answering.");
                    return;
                  }
                  const refreshedWithdrawn =
                    typeof refreshed.withdrawn_triples === "number" ? refreshed.withdrawn_triples : 0;
                  const confirmedScope409 = getConfirmedRetroScope(
                    refreshed.grader,
                    refreshed.batch_id,
                    refreshed.assignment_sha256,
                  );
                  const maxAllowedDrop409 = maxRetroWithdrawalDrop(
                    refreshed.total_items,
                    currentWithdrawn,
                    refreshedWithdrawn,
                    trustedCompleted,
                    pendingRetroPairsRef.current?.batchId === batchDetail.batch_id
                      ? pendingRetroPairsRef.current.keys
                      : null,
                    pendingRetroSinglesRef.current?.batchId === batchDetail.batch_id
                      ? pendingRetroSinglesRef.current.keys
                      : null,
                    sessionRetroAnswersRef.current,
                    confirmedScope409,
                  );
                  if (
                    refreshed.already_completed < trustedCompleted - maxAllowedDrop409 ||
                    refreshed.items.some(
                      (it) =>
                        it.item_key === item.item_key ||
                        Boolean(confirmedScope409?.has(it.item_key)) ||
                        isBlockedRetroItem(it, refreshedWithdrawn) ||
                        sessionRetroAnswersRef.current.has(it.item_key),
                    )
                  ) {
                    setBatchDetail({
                      ...batchDetail,
                      items: [],
                      already_completed: trustedCompleted,
                    });
                    setItemIdx(0);
                    setNote("");
                    setFixNote("");
                    setNoteOpen(false);
                    setPendingFix(false);
                    setRetroConflictNotice(detailMessage);
                    setNextCardsError(
                      "Your last answer was saved, but the next cards could not load. Try again.",
                    );
                    return;
                  }
                  maxRetroCompletedRef.current =
                    maxAllowedDrop409 > 0 && refreshed.already_completed < trustedCompleted
                      ? refreshed.already_completed
                      : Math.max(maxRetroCompletedRef.current, refreshed.already_completed);
                  if (refreshed.items.length > 0) {
                    const pairItems = refreshed.items.filter((it) => it.kind === "compare_pair");
                    if (pairItems.length > 0) {
                      pendingRetroPairsRef.current = {
                        batchId: refreshed.batch_id,
                        keys: new Set(pairItems.map((it) => it.item_key)),
                      };
                      pendingRetroSinglesRef.current = null;
                    } else {
                      pendingRetroPairsRef.current = null;
                      pendingRetroSinglesRef.current = {
                        batchId: refreshed.batch_id,
                        keys: new Set(refreshed.items.map((it) => it.item_key)),
                      };
                    }
                  }
                  writeRetroGuard(refreshed.grader, refreshed.batch_id, refreshed.assignment_sha256, {
                    floor: refreshed.already_completed,
                    total: refreshed.total_items,
                    withdrawn: refreshedWithdrawn,
                    pendingPairs:
                      pendingRetroPairsRef.current?.batchId === refreshed.batch_id
                        ? pendingRetroPairsRef.current.keys.size
                        : null,
                    pendingSingles:
                      pendingRetroSinglesRef.current?.batchId === refreshed.batch_id
                        ? pendingRetroSinglesRef.current.keys.size
                        : null,
                    replaceBaseline: refreshed.already_completed < trustedCompleted,
                  });
                  lastAnswerWasRejectedRef.current = false;
                  if (
          refreshed.batch_id.startsWith(PAIR_RETRO_PREFIX) &&
          typeof refreshed.grader === "string" &&
          refreshed.grader.trim() &&
          (!listedProgressGraderRef.current ||
            matchesTrustedGrader(refreshed.grader, listedProgressGraderRef.current))
        ) {
          listedProgressByBatchRef.current.set(refreshed.batch_id, {
            completed_count: refreshed.already_completed,
            raw_completed_count: refreshed.already_completed,
            total_items: refreshed.total_items,
            withdrawn_triples:
              typeof refreshed.withdrawn_triples === "number"
                ? refreshed.withdrawn_triples
                : undefined,
          });
        }
        setBatchDetail(refreshed);
        setBatches((prev) =>
          prev.map((b) => {
            if (b.batch_id !== refreshed.batch_id) return b;
            const nextRow = {
              ...b,
              completed_count: refreshed.already_completed,
              total_items: refreshed.total_items,
              ...(typeof refreshed.withdrawn_triples === "number"
                ? { withdrawn_triples: refreshed.withdrawn_triples }
                : {}),
            };
            return remainingItemsForBatch(nextRow) === 0
              ? { ...nextRow, start_here: false }
              : nextRow;
          }),
        );
                  setItemIdx(0);
                  setNote("");
                  setFixNote("");
                  setNoteOpen(false);
                  setPendingFix(false);
                  setRetroConflictNotice(detailMessage);
                  setError(detailMessage);
                  if (refreshed.items.length === 0) {
                    setStage("summary");
                    void loadSummary(refreshed, grader);
                  }
                  return;
                }
              } catch {
                if (thisSave !== saveRequest.current) return;
              }
              setBatchDetail({
                ...batchDetail,
                items: [],
                already_completed: trustedCompleted,
              });
              setItemIdx(0);
              setNote("");
              setFixNote("");
              setNoteOpen(false);
              setPendingFix(false);
              setRetroConflictNotice(detailMessage);
              setNextCardsError(
                "Your last answer was saved, but the next cards could not load. Try again.",
              );
              return;
            }
            setError("This set changed. Reload the inbox before answering.");
            return;
          }
          if (batchDetail.batch_id.startsWith(PAIR_RETRO_PREFIX) && res.status === 422) {
            const retro422Text = await res.text().catch(() => "");
            if (thisSave !== saveRequest.current) return;
            blockedRetroKeysRef.current.set(item.item_key, {
              position: item.position,
              withdrawn:
                typeof batchDetail.withdrawn_triples === "number" ? batchDetail.withdrawn_triples : 0,
              permanent: false,
            });
            lastAnswerWasRejectedRef.current = true;
            setBatchDetail({ ...batchDetail, items: [] });
            setItemIdx(0);
            setNote("");
            setFixNote("");
            setNoteOpen(false);
            setPendingFix(false);
            setError(
              retro422Text.trim() || "This card changed. Load fresh cards or return to the inbox.",
            );
            setNextCardsError(
              "This card is no longer available in this set. Load fresh cards or return to the inbox.",
            );
            return;
          }
          const text = inInbox || comparing ? "" : await res.text().catch(() => "");
          if (thisSave !== saveRequest.current) return;
          if (!local && (res.status === 401 || res.status === 403)) {
            clearSecret({ rejected: true });
            return;
          }
          if (preview && (res.status === 409 || res.status === 422)) return "expired" as const;
          if (comparing && res.status === 409) {
            setError("This pair changed. Return to your inbox and reopen the set.");
            return;
          }
          if (isIdeasBatch && res.status === 404) {
            pendingIdeasReconcileOptsRef.current = null;
            setStaleWordingReload(true);
            setError("This set is no longer available. Reopen the inbox to check your sets.");
            return;
          }
          if (isIdeasBatch && res.status === 409) {
            pendingIdeasReconcileOptsRef.current = null;
            if (/already saved/i.test(text)) {
              const detailGraderRaw = (batchDetail as { grader?: unknown }).grader;
              const effectiveIdeasGrader =
                (typeof detailGraderRaw === "string" && detailGraderRaw.trim()) ||
                (ideasBatchGraderRef.current?.batchId === batchDetail.batch_id
                  ? ideasBatchGraderRef.current.grader
                  : null) ||
                listingGraderRef.current ||
                (!isAccountLabeler ? grader.trim() : null);
              const savedMatch = /already saved as\s+([a-z_]+)/i.exec(text);
              const rawStated = savedMatch ? normalizeIdeasAnswer(savedMatch[1].toLowerCase()) : null;
              const statedAnswer = rawStated && VALID_IDEAS_ANSWERS.has(rawStated) ? rawStated : null;
              const prevFloor = Math.max(
                effectiveIdeasGrader
                  ? verifiedIdeasProgressRef.current.get(
                      `${effectiveIdeasGrader}\0${batchDetail.batch_id}`,
                    )?.completed_count ?? 0
                  : 0,
                readPersistedIdeasScope(effectiveIdeasGrader, batchDetail.batch_id)?.floor ?? 0,
              );
              const nextConflictFloor = Math.min(
                batchDetail.total_items,
                Math.max(batchDetail.already_completed + itemIdx + 1, prevFloor),
              );
              recordConfirmedIdeasKey(
                effectiveIdeasGrader,
                batchDetail.batch_id,
                item.item_key,
                statedAnswer,
                itemCardTitleSha256(item),
                nextConflictFloor,
                batchDetail.total_items,
              );
              recordVerifiedIdeasProgress(
                effectiveIdeasGrader,
                batchDetail.batch_id,
                nextConflictFloor,
                batchDetail.total_items,
              );
              await reconcileIdeasSaveRef.current(batchDetail, item.item_key, grader);
              return;
            }
            setStaleWordingReload(true);
            setError("This card changed. Reload this set before answering.");
            return;
          }
          setError(text || `Could not save (${res.status})`);
          return;
        }
        const answerPayload = (await res.json().catch(() => null)) as UnifiedLabelAnswerResponse | null;
        if (thisSave !== saveRequest.current) {
          recordLateIdeasNoteNotSaved(answerPayload);
          return;
        }
        if (!matchesOriginalPrivateDraftIdentity()) {
          blockPrivateDraft();
          return;
        }
        if ((inInbox || comparing || isPrivateDraft) && (answerPayload?.status !== "ok" || answerPayload.batch_id !== batchDetail.batch_id ||
            (comparing && (answerPayload.surface !== FUN_SURFACE || (answerPayload.comparison_omit ?? null) !== comparisonOmit)) ||
            (isPrivateDraft && (
              answerPayload.surface !== "label_triage" ||
              answerPayload.expert !== true ||
              !originalExpectedGrader ||
              typeof answerPayload.grader !== "string" ||
              answerPayload.grader.trim() !== originalExpectedGrader
            )) ||
            answerPayload.item_key !== item.item_key || answerPayload.position !== item.position ||
            answerPayload.answer !== answer)) {
          setError("Could not verify this answer. Try again or reload the inbox.");
          return;
        }
        const nextIdx = itemIdx + 1;
        if (isPrivateDraft && originalExpectedGrader) {
          if (inFlightPrivateDraftSaveRef.current?.saveId === thisSave) {
            inFlightPrivateDraftSaveRef.current.receiptConfirmed = true;
          }
          const confirmedBefore = batchDetail.already_completed + itemIdx;
          const confirmedAfter = batchDetail.already_completed + nextIdx;
          recordPrivateDraftProgress(
            originalExpectedGrader,
            batchDetail.batch_id,
            confirmedAfter,
            batchDetail.total_items,
          );
          if (listedProgressGraderRef.current === originalExpectedGrader) {
            const prevListed = listedProgressByBatchRef.current.get(batchDetail.batch_id);
            if (
              prevListed &&
              prevListed.total_items === batchDetail.total_items &&
              prevListed.completed_count === confirmedBefore
            ) {
              listedProgressByBatchRef.current.set(batchDetail.batch_id, {
                ...prevListed,
                completed_count: confirmedAfter,
              });
            }
          }
        }
        let verifiedPrivateDraftSummary: UnifiedLabelSummaryResponse | null = null;
        if (isPrivateDraft && nextIdx >= batchDetail.items.length) {
          if (!matchesOriginalPrivateDraftIdentity()) {
            blockPrivateDraft();
            return;
          }
          try {
            const summaryRes = await read<UnifiedLabelSummaryResponse>(
              batchSummaryPath(batchDetail.batch_id),
              secret,
              labelRequestInit(isAccountLabeler ? null : grader),
            );
            if (thisSave !== saveRequest.current) return;
            if (!matchesOriginalPrivateDraftIdentity()) {
              blockPrivateDraft();
              return;
            }
            if (!isValidPrivateDraftSummary(summaryRes, batchDetail, originalExpectedGrader)) {
              if (originalExpectedGrader) {
                setPendingPrivateDraftSummary({
                  batchId: batchDetail.batch_id,
                  grader: originalExpectedGrader,
                  totalItems: batchDetail.total_items,
                });
              }
              setError("Could not verify completion. Try again or reload the inbox.");
              return;
            }
            setPendingPrivateDraftSummary(null);
            verifiedPrivateDraftSummary = summaryRes;
          } catch {
            if (thisSave !== saveRequest.current) return;
            if (originalExpectedGrader) {
              setPendingPrivateDraftSummary({
                batchId: batchDetail.batch_id,
                grader: originalExpectedGrader,
                totalItems: batchDetail.total_items,
              });
            }
            setError("Could not verify completion. Try again or reload the inbox.");
            return;
          }
        }
        if (
          isIdeasBatch &&
          (answerPayload?.status !== "ok" ||
            answerPayload.batch_id !== batchDetail.batch_id ||
            answerPayload.item_key !== item.item_key ||
            answerPayload.position !== item.position ||
            answerPayload.answer !== answer)
        ) {
          await reconcileIdeasSaveRef.current(batchDetail, item.item_key, grader);
          return;
        }
        if (showEarnings && answerPayload?.earning_detail != null) {
          const detail = answerPayload.earning_detail;
          const matches = answerPayload.status === "ok" && answerPayload.batch_id === batchDetail.batch_id &&
            answerPayload.item_key === item.item_key && answerPayload.position === item.position && answerPayload.answer === answer;
          setEarnings(matches && validEarning(detail) ? { detail, amount: detail.since_payment } : null);
        } else if (showEarnings && answer !== "skip") {
          // A receipt without the updated total must not leave a stale estimate on screen.
          setEarnings((current) => current?.detail ? null : current);
        }
        if (answerPayload?.check_feedback?.is_check && answerPayload.check_feedback.line) {
          setLastCheckFeedback(answerPayload.check_feedback);
        } else {
          setLastCheckFeedback(null);
        }
        if (answerPayload?.check_score) {
          setCheckScore(answerPayload.check_score);
        }
        if (typeof answerPayload?.daily_streak === "number") {
          setDailyStreak(answerPayload.daily_streak);
        }
        if (
          batchDetail.batch_id.startsWith(PAIR_RETRO_PREFIX) ||
          batchDetail.batch_id.startsWith(IDEAS_PREFIX)
        ) {
          const expectedReceiptGrader =
            (typeof batchDetail.grader === "string" && batchDetail.grader.trim()) ||
            sessionGraderRef.current ||
            (!isAccountLabeler ? grader.trim() : null);
          if (
            answerPayload?.status !== "ok" ||
            answerPayload.batch_id !== batchDetail.batch_id ||
            (answerPayload.surface !== undefined &&
              answerPayload.surface !== batchDetail.surface) ||
            !matchesTrustedGrader(answerPayload.grader, expectedReceiptGrader) ||
            answerPayload.item_key !== item.item_key ||
            answerPayload.position !== item.position ||
            answerPayload.answer !== answer
          ) {
            setError("Could not verify this answer. Try again or reload the inbox.");
            return;
          }
          if (batchDetail.batch_id.startsWith(PAIR_RETRO_PREFIX)) {
            sessionRetroAnswersRef.current.set(item.item_key, {
              role: item.kind === "compare_pair" ? "pair" : "single",
              bucket: answer === "keep" ? "plain_keep" : answer,
            });
            const confirmedGrader =
              (typeof batchDetail.grader === "string" && batchDetail.grader.trim()) ||
              sessionGraderRef.current ||
              (!isAccountLabeler ? grader.trim() : null);
            const currentWithdrawn200 =
              typeof batchDetail.withdrawn_triples === "number"
                ? batchDetail.withdrawn_triples
                : 0;
            const prevRetroGuardBeforeSave = readRetroGuard(
              confirmedGrader,
              batchDetail.batch_id,
              batchDetail.assignment_sha256,
            );
            const prevRetroFloorBeforeSave =
              prevRetroGuardBeforeSave &&
              prevRetroGuardBeforeSave.withdrawn === currentWithdrawn200
                ? Math.max(maxRetroCompletedRef.current, prevRetroGuardBeforeSave.floor)
                : maxRetroCompletedRef.current;
            recordConfirmedRetroKey(
              confirmedGrader,
              batchDetail.batch_id,
              batchDetail.assignment_sha256,
              item.item_key,
            );
            lastAnswerWasRejectedRef.current = false;
            maxRetroCompletedRef.current = Math.max(
              prevRetroFloorBeforeSave,
              batchDetail.already_completed + itemIdx + 1,
            );
            const confirmedScope200 = getConfirmedRetroScope(
              confirmedGrader,
              batchDetail.batch_id,
              batchDetail.assignment_sha256,
            );
            const countUnanswered200 = (ref: { batchId: string; keys: Set<string> } | null) => {
              if (!ref || ref.batchId !== batchDetail.batch_id) return null;
              let count = 0;
              ref.keys.forEach((k) => {
                if (!sessionRetroAnswersRef.current.has(k) && !confirmedScope200?.has(k)) {
                  count += 1;
                }
              });
              return count;
            };
            writeRetroGuard(
              confirmedGrader,
              batchDetail.batch_id,
              batchDetail.assignment_sha256,
              {
                floor: maxRetroCompletedRef.current,
                total: batchDetail.total_items,
                withdrawn: currentWithdrawn200,
                pendingPairs: countUnanswered200(pendingRetroPairsRef.current),
                pendingSingles: countUnanswered200(pendingRetroSinglesRef.current),
                itemKey: item.item_key,
              },
            );
            const nextIdx200 = itemIdx + 1;
            const localFloorAfterSave200 = batchDetail.already_completed + nextIdx200;
            setNote("");
            setFixNote("");
            setNoteOpen(false);
            setPendingFix(false);
            if (comparing) setComparisonOmit(null);
            if (answerPayload?.already_saved !== true) {
              if (inInbox && answer === "skip") setSessionSkipped((s) => s + 1);
              else setSessionSaved((s) => s + 1);
            }
            if (answerPayload?.note_not_saved === true) {
              setRetroRetryNotice("Already saved. Your new note was not saved.");
            } else {
              setRetroRetryNotice(null);
            }
            setItemIdx(batchDetail.items.length);
            setBatches((prev) =>
              prev.map((b) =>
                b.batch_id === batchDetail.batch_id
                  ? {
                      ...b,
                      completed_count: Math.min(
                        batchDetail.total_items,
                        Math.max(localFloorAfterSave200, prevRetroFloorBeforeSave),
                      ),
                    }
                  : b,
              ),
            );
            void loadNextStageCards(batchDetail, grader);
            return;
          }
        }
        setNote("");
        setFixNote("");
        setNoteOpen(false);
        setPendingFix(false);
        if (comparing) setComparisonOmit(null);
        if (answerPayload?.already_saved !== true) {
          if (inInbox && answer === "skip") setSessionSkipped((s) => s + 1);
          else setSessionSaved((s) => s + 1);
        }
        if (isIdeasBatch && answerPayload?.answer) {
          if (ideasSavedAnswersRef.current.batchId !== batchDetail.batch_id) {
            ideasSavedAnswersRef.current = { batchId: batchDetail.batch_id, byKey: new Map() };
          }
          ideasSavedAnswersRef.current.byKey.set(item.item_key, answerPayload.answer);
        }
        if (isIdeasBatch) {
          const detailGraderRaw = (batchDetail as { grader?: unknown }).grader;
          const effectiveIdeasGrader =
            (typeof detailGraderRaw === "string" && detailGraderRaw.trim()) ||
            (ideasBatchGraderRef.current?.batchId === batchDetail.batch_id
              ? ideasBatchGraderRef.current.grader
              : null) ||
            listingGraderRef.current ||
            (!isAccountLabeler ? grader.trim() : null);
          const prevPersistedIdeasBeforeSave = effectiveIdeasGrader
            ? readPersistedIdeasScope(effectiveIdeasGrader, batchDetail.batch_id)
            : null;
          const prevFloorBeforeSave = Math.max(
            effectiveIdeasGrader
              ? verifiedIdeasProgressRef.current.get(
                  `${effectiveIdeasGrader}\0${batchDetail.batch_id}`,
                )?.completed_count ?? 0
              : 0,
            prevPersistedIdeasBeforeSave?.floor ?? 0,
          );
          const localFloorAfterSave = Math.min(
            batchDetail.total_items,
            batchDetail.already_completed + nextIdx,
          );
          const nextFloor = Math.min(
            batchDetail.total_items,
            Math.max(localFloorAfterSave, prevFloorBeforeSave),
          );
          recordVerifiedIdeasProgress(
            effectiveIdeasGrader,
            batchDetail.batch_id,
            nextFloor,
            batchDetail.total_items,
          );
          if (answerPayload?.answer) {
            recordConfirmedIdeasKey(
              effectiveIdeasGrader,
              batchDetail.batch_id,
              item.item_key,
              answerPayload.answer,
              itemCardTitleSha256(item),
              nextFloor,
              batchDetail.total_items,
            );
          } else {
            writePersistedIdeasScope(effectiveIdeasGrader, batchDetail.batch_id, {
              floor: nextFloor,
              total: batchDetail.total_items,
            });
          }
          const reconcileOpts = {
            fromFreshSave: answerPayload?.already_saved !== true,
            noteNotSaved:
              matchesIdeasReceiptAttribution(answerPayload) &&
              answerPayload?.note_not_saved === true,
          };
          pendingIdeasReconcileOptsRef.current = {
            batchId: batchDetail.batch_id,
            grader: effectiveIdeasGrader,
            itemKey: item.item_key,
            answer: answerPayload?.answer ?? answer,
            titleSha: itemCardTitleSha256(item),
            ...reconcileOpts,
          };
          await reconcileIdeasSaveRef.current(batchDetail, item.item_key, grader, reconcileOpts);
          return;
        }
        if (nextIdx >= batchDetail.items.length) {
          if (
            batchDetail.batch_id.startsWith(PAIR_RETRO_PREFIX) &&
            batchDetail.already_completed + nextIdx < batchDetail.total_items
          ) {
            setItemIdx(nextIdx);
            setBatches((prev) =>
              prev.map((b) =>
                b.batch_id === batchDetail.batch_id
                  ? {
                      ...b,
                      completed_count: Math.min(
                        batchDetail.total_items,
                        batchDetail.already_completed + nextIdx,
                      ),
                    }
                  : b,
              ),
            );
            void loadNextStageCards(batchDetail, grader);
          } else {
            setBatches((prev) =>
              prev.map((b) =>
                b.batch_id === batchDetail.batch_id
                  ? { ...b, completed_count: b.total_items }
                  : b,
              ),
            );
            if (isPrivateDraft && verifiedPrivateDraftSummary) {
              setSummary(verifiedPrivateDraftSummary);
              if (verifiedPrivateDraftSummary.flagged_changes) {
                setChanges(verifiedPrivateDraftSummary.flagged_changes);
              }
              if (verifiedPrivateDraftSummary.check_score) {
                setCheckScore(verifiedPrivateDraftSummary.check_score);
              }
              if (typeof verifiedPrivateDraftSummary.daily_streak === "number") {
                setDailyStreak(verifiedPrivateDraftSummary.daily_streak);
              }
              if (verifiedPrivateDraftSummary.flagged_resolved_message !== undefined) {
                setFlaggedResolvedMessage(verifiedPrivateDraftSummary.flagged_resolved_message ?? null);
              }
              setStage("summary");
            } else {
              setStage("summary");
              void loadSummary(batchDetail, grader);
            }
          }
        } else {
          setItemIdx(nextIdx);
        }
      } catch (e: unknown) {
        if (thisSave !== saveRequest.current) return;
        clearNotice();
        if (batchDetail.batch_id.startsWith("label-guess-ideas-v1-")) {
          await reconcileIdeasSaveRef.current(batchDetail, item.item_key, grader);
          return;
        }
        setError(!inInbox && !comparing && !isPrivateDraft && e instanceof Error ? e.message : "Could not save answer");
      } finally {
        if (inFlightPrivateDraftSaveRef.current?.saveId === thisSave) {
          const inf = inFlightPrivateDraftSaveRef.current;
          inFlightPrivateDraftSaveRef.current = null;
          if (inf.sawAdvanceListing && !inf.receiptConfirmed && thisSave === saveRequest.current) {
            privateDraftRecoveryBlockedRef.current = true;
            privateDraftBlockGenRef.current += 1;
            setPrivateDraftIdentityMissing(true);
            setError("This set changed or is no longer open for this account. Return to Labeling to reload.");
          }
        }
        if (thisSave === saveRequest.current) setSaving(false);
      }
    },
    [batchDetail, grader, isAccountLabeler, saving, itemIdx, effectiveExpert, fixNote, note, secret, startWait, clearNotice, clearSecret, loadSummary, loadNextStageCards, inInbox, comparing, isPrivateDraft, comparisonOmit, elapsed, searchTask, played, local, showEarnings],
  );

  const handleChoiceTrigger = useCallback(
    (choiceValue: string) => {
      // Assigned tasks reject free text. Only ordinary sets can collect a Fix note.
      if (saving || reconcilingIdeasSave || uncertainIdeasItemKey || staleWordingReload) return;
      if (!inInbox && choiceValue === "fix") {
        setPendingFix(true);
        return;
      }
      void submitAnswer(choiceValue);
    },
    [inInbox, saving, reconcilingIdeasSave, uncertainIdeasItemKey, staleWordingReload, submitAnswer],
  );

  useEffect(() => {
    if (!pendingFix) return;
    fixNoteInputRef.current?.focus();
  }, [pendingFix]);

  useEffect(() => {
    if (!batchDetail || !batchDetail.batch_id.startsWith("label-guess-ideas-v1-")) return;
    if (ideasSavedAnswersRef.current.batchId !== batchDetail.batch_id) {
      ideasSavedAnswersRef.current = { batchId: batchDetail.batch_id, byKey: new Map() };
    }
    const seeded = (batchDetail as { counted_answers?: unknown }).counted_answers;
    if (!seeded || typeof seeded !== "object" || Array.isArray(seeded)) return;
    const allowedValues = new Set(batchDetail.choices.map((c) => c.value));
    for (const [key, value] of Object.entries(seeded as Record<string, unknown>)) {
      if (typeof value === "string" && allowedValues.has(value)) {
        ideasSavedAnswersRef.current.byKey.set(key, value);
      }
    }
  }, [batchDetail]);

  useEffect(() => {
    if (stage === "intro") {
      openedSecretRef.current = null;
      privateDraftOwnerRef.current = null;
      retrySummaryRequestRef.current += 1;
      setPendingPrivateDraftSummary(null);
      retryingPrivateDraftSummaryRef.current = false;
      setRetryingPrivateDraftSummary(false);
      privateDraftRecoveryBlockedRef.current = false;
      reloadingPrivateDraftIdentityRef.current = false;
      setReconcilingIdeasSave(false);
      setPrivateDraftIdentityMissing(false);
      setPrivateDraftBlockedChoice(null);
      setUncertainIdeasItemKey(null);
    }
  }, [stage]);

  useEffect(() => {
    if (stage !== "batch" || !batchDetail || searchTask || played) return;
    const currentItem = batchDetail.items[itemIdx];
    if (!currentItem || itemLacksCardWords(currentItem)) return;
    const activeChoices = inInbox
      ? (currentItem.choices ?? []).filter((c) => c.value !== "typed")
      : batchDetail.items[itemIdx]?.choices ?? batchDetail.choices;
    const onKeyDown = (e: KeyboardEvent) => {
      if (pendingFix) return;
      const target = e.target as HTMLElement | null;
      if (e.repeat || e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable)) return;
      const idx = CHOICE_KEY_HINTS.indexOf(e.key);
      if (idx >= 0 && idx < activeChoices.length) {
        e.preventDefault();
        handleChoiceTrigger(activeChoices[idx].value);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [stage, batchDetail, itemIdx, pendingFix, handleChoiceTrigger, inInbox, searchTask, played]);

  const cleanName = isAccountLabeler
    ? accountDisplayName
    : normalizeLabelerName(nameInput);
  const showOwnerResultsLink = accessLevel === "owner";
  const currentBatch =
    batches.find((b) => b.batch_id === selectedBatchId) || batches[0] || null;
  const updates = isAccountLabeler && !local && changes.length > 0
    ? <FlagUpdates changes={changes} /> : null;

  // A resumed inbox may have crossed midnight or been answered on another device.
  // The clock only prompts a refresh. The server decides which section to show.
  useEffect(() => {
    if (stage !== "intro" || !linksReady || discoverOpen || local ||
        !isAccountLabeler || accessLevel !== "owner" || !secret) return;
    const clock = new Intl.DateTimeFormat("en-US", { timeZone: "America/Los_Angeles" });
    let day = clock.format();
    function refresh() {
      if (document.visibilityState !== "visible") return;
      day = clock.format();
      void loadBatches(listGrader);
    }
    const timer = window.setInterval(() => {
      if (day !== clock.format()) refresh();
    }, 60_000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [stage, linksReady, discoverOpen, local, isAccountLabeler, accessLevel, secret, loadBatches, listGrader]);

  // Keep progress in the same position when the set list reloads mid-edit.
  const progress = local ? <LocalLabelProgress local={local} /> : isAccountLabeler &&
    <LabelProgress onEarnings={showEarnings ? setEarnings : undefined} />;
  // Background set probes can temporarily replace the list on token renewal.
  // Keep the active round outside the list, scoped to this owner session.
  const canReviewDiscover = !local && isAccountLabeler && accessLevel === "owner" && Boolean(secret);
  const discover = canReviewDiscover && discoverOpen && <DiscoverRound skips={discoverSkips} close={() => {
    setDiscoverOpen(false);
    void loadBatches(listGrader);
  }} />;
  // A token refresh briefly replaces the list. Keep these siblings mounted
  // in the same order until the signed-in account or its role changes.
  const inboxTools = (
    <>
      {progress}
      {!local && isAccountLabeler && accessLevel === "owner" && <FunProgressPanel />}
      {discover}
    </>
  );
  if (
    stage === "intro" &&
    (!initialBatchesLoaded || !otherGradingSettled || !searchEvalSettled)
  ) {
    return (
      <Shell balance={balance} showOwnerResultsLink={showOwnerResultsLink}>
        {inboxTools}
        <p className="text-sm text-text-secondary-strong">Loading labeling set…</p>
      </Shell>
    );
  }

  if (stage === "intro") {
    const byId = new Map(batches.map(b => [b.batch_id, b]));
    const otherById = new Map(otherGradingRows.map(row => [row.id, row]));
    const remaining = new Map(links.map(row => [row.id, row.remaining]));
    for (const b of batches) remaining.set(b.batch_id, remainingItemsForBatch(b));

    const discoverSlot = canReviewDiscover ? inboxOrder?.find(slot => slot.id === "discover") : undefined;
    if (discoverSlot?.title && typeof discoverSlot.finished === "boolean") {
      remaining.set("discover", discoverSlot.finished ? 0 : 1);
    }

    // Keep the server's order across ordinary sets and independently loaded links.
    // An older server has no marks. Keep its existing rows usable during rollout.
    const order = inboxOrder ?? [
      ...batches.map(b => ({ id: b.batch_id, record_only: b.record_only, start_here: b.start_here })),
      ...links.map(row => ({ id: row.id, record_only: false, start_here: false })),
    ];
    const visible = order.filter(slot => remaining.has(slot.id));
    const unfinished = visible.filter(slot => !slot.record_only && remaining.get(slot.id) !== 0);
    const waitingRows = unfinished.filter(slot => !secondary(slot.id));
    const optionalRows = unfinished.filter(slot => secondary(slot.id));
    const recordRows = visible.filter(slot => slot.record_only);
    const isWithdrawnClosed = (slot: { id: string }) => {
      const b = byId.get(slot.id);
      return Boolean(b && b.withdrawn_triples && b.withdrawn_triples > 0);
    };
    const closedRows = visible.filter(slot => !slot.record_only && remaining.get(slot.id) === 0);
    const withdrawnClosedRows = closedRows.filter(isWithdrawnClosed);
    const finishedRows = closedRows.filter(slot => !isWithdrawnClosed(slot));
    const first = waitingRows[0];
    // The server may have marked a row now folded into Optional grading, or a
    // cached row may still carry start_here after it ran out of actionable cards
    // and a listing refresh failed. Recompute from actionable rows.
    const hasStaleStartMarker = Boolean(
      order.some((slot) => slot.start_here && slot.id !== first?.id && remaining.get(slot.id) === 0),
    );
    const currentExhausted = Boolean(
      currentBatch && remainingItemsForBatch(currentBatch) === 0,
    );
    const startId =
      (canCompare && inboxOrder) || first?.start_here || (first && (hasStaleStartMarker || currentExhausted))
        ? first?.id
        : undefined;
    const missingPickedBatch = Boolean(
      pickedBatch && initialBatchesLoaded && !byId.has(pickedBatch),
    );
    const selectedBatchMeta = missingPickedBatch
      ? undefined
      : (byId.get(pickedBatch) ?? (startId ? byId.get(startId) : currentBatch));
    const directStart = selectedBatchMeta != null &&
      selectedBatchMeta.batch_id.startsWith("label-cu-") && selectedBatchMeta.example_count === 0;
    const alreadyDidExamples = Boolean(selectedBatchMeta && examplesDoneMap[selectedBatchMeta.batch_id]);
    const batchHasPractice = Boolean(selectedBatchMeta && selectedBatchMeta.example_count > 0);
    const optionalSelection = selectedBatchMeta && secondary(selectedBatchMeta.batch_id)
      && pickedBatch !== selectedBatchMeta.batch_id;
    const linkedStart = missingPickedBatch
      ? undefined
      : (startId && !byId.has(startId) && !byId.has(pickedBatch) ? startId : undefined);
    const startMark = (
      <span className="mb-1 block text-xs font-bold text-accent-brand">Start here</span>
    );

    const renderBatchButton = (b: UnifiedBatchSummaryOption) => {
      const active = !missingPickedBatch && !linkedStart && !optionalSelection
        && b.batch_id === (selectedBatchMeta?.batch_id || selectedBatchId);
      const remaining = remainingItemsForBatch(b);
      const breakdown = inboxBreakdown(b);
      const progressBadge =
        b.total_items > 0 && remaining === 0
          ? b.withdrawn_triples && b.withdrawn_triples > 0
            ? "0 left"
            : "Done"
          : `${remaining} left`;
      return (
        <button
          key={b.batch_id}
          type="button"
          onClick={() => {
            pickBatch(b.batch_id);
            if (remaining || !b.total_items) return;
            // The action sits above Past sets. Follow a deliberate selection,
            // including a second tap on the same row, after React commits it.
            requestAnimationFrame(() => {
              const action = primaryAction.current;
              if (!action || action.dataset.summaryFor !== b.batch_id) return;
              action.focus({ preventScroll: true });
              action.scrollIntoView?.({ block: "center" });
            });
          }}
          className={`w-full rounded-lg border p-3 text-left transition-colors ${
            active
              ? "border-accent-brand bg-accent-brand/5"
              : "border-surface-border bg-surface-deep hover:bg-surface-elevated"
          }`}
        >
          {startId === b.batch_id && startMark}
          <div className="flex items-center justify-between gap-2">
            <span className="text-sm font-semibold text-text-primary">
              {formatLabelCardEyebrowDate(b.title)}
            </span>
            <span className="shrink-0 whitespace-nowrap rounded bg-surface-card px-2 py-0.5 text-xs font-medium text-text-secondary-strong border border-surface-border">
              {progressBadge}
            </span>
          </div>
          <p className="mt-1 text-xs text-text-secondary-strong">{b.used_for?.trim() || purposeFor(b.question_kind, b.short_label)}</p>
          {breakdown && <p className="mt-1 text-xs text-text-secondary-strong">{breakdown}</p>}
        </button>
      );
    };

    const renderOtherGradingRow = (row: OtherGradingRow, recordOnly: boolean) => (
      <Link
        key={row.id}
        href={row.href}
        data-testid={`label-inbox-other-${row.id}`}
        className="block w-full rounded-lg border border-surface-border bg-surface-deep p-3 text-left transition-colors hover:bg-surface-elevated"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-sm font-semibold text-text-primary">{startId === row.id && startMark}{row.title}</span>
          <span className="shrink-0 whitespace-nowrap rounded bg-surface-card px-2 py-0.5 text-xs font-medium text-text-secondary-strong border border-surface-border">
            {recordOnly ? "Open" : row.badge}
          </span>
        </div>
        <p className="mt-1 text-xs text-text-secondary-strong">{row.description}</p>
      </Link>
    );

    const renderSearchesRow = () => (
      <Link
        key="searches-eval"
        href="/grade/search"
        data-testid="label-inbox-searches-row"
        className="block w-full rounded-lg border border-surface-border bg-surface-deep p-3 text-left transition-colors hover:bg-surface-elevated"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-sm font-semibold text-text-primary">{startId === "searches" && startMark}Searches</span>
          <span className="shrink-0 whitespace-nowrap rounded bg-surface-card px-2 py-0.5 text-xs font-medium text-text-secondary-strong border border-surface-border">
            {searchRemaining === 0 ? "Done" : `${searchRemaining} left`}
          </span>
        </div>
        <p className="mt-1 text-xs text-text-secondary-strong">
          First result for real searches
          {searchHeld > 0 && <span className="block">{searchHeld} on hold because wording is missing.</span>}
        </p>
      </Link>
    );

    const renderSlot = (slot: { id: string; record_only?: boolean }) => {
      if (slot.id === "discover") return discoverSlot?.title ? (
        <DiscoverRow key={slot.id} title={discoverSlot.title} start={startId === slot.id && startMark}
          open={() => setDiscoverOpen(true)} />
      ) : null;
      const batch = byId.get(slot.id);
      if (batch) return renderBatchButton(batch);
      if (slot.id === "searches") return renderSearchesRow();
      const row = otherById.get(slot.id);
      return row ? renderOtherGradingRow(row, !!slot.record_only) : null;
    };

    return (
      <Shell balance={balance} showOwnerResultsLink={showOwnerResultsLink}>
        {inboxTools}
        <div className="rounded-xl border border-surface-border bg-surface-card p-4 shadow-sm">
          <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
            Labeling
          </p>
          <h1 className="mt-1 text-xl font-semibold text-text-primary">
            {!linkedStart && batchHasPractice
              ? `One card at a time. ${selectedBatchMeta!.example_count === 5 ? "Five" : selectedBatchMeta!.example_count} examples first.`
              : "One card at a time."}
          </h1>
          <p className="mt-2 text-sm leading-relaxed text-text-secondary-strong">
            {linkedStart ? "Open the suggested set or choose another below." : directStart ? selectedBatchMeta.intro : batchHasPractice
              ? `Each card has everything you need. Start with ${selectedBatchMeta!.example_count} quick practice examples that explain the rules as you tap.`
              : "Each card has everything you need."}
          </p>

          {isAccountLabeler ? (
            !local && (
              <div className="mt-4 rounded-lg border border-surface-border bg-surface-elevated px-3 py-2.5 text-xs text-text-secondary-strong">
                Signed in as{" "}
                <strong className="font-semibold text-text-primary">{accountDisplayName}</strong>
                . We save your answers automatically.
              </div>
            )
          ) : (
            <>
              <label className="mt-4 block text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                Your name
              </label>
              <input
                aria-label="Your name"
                className="mt-1.5 w-full rounded-lg border border-surface-border bg-surface-deep px-3 py-2.5 text-base text-text-primary"
                placeholder="First name or handle"
                value={nameInput}
                maxLength={40}
                onChange={(e) => setNameInput(e.target.value)}
              />

              <label className="mt-3 flex items-start gap-2.5 rounded-lg border border-surface-border bg-surface-elevated p-2.5 text-xs text-text-secondary-strong">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={expert}
                  onChange={(e) => setExpert(e.target.checked)}
                />
                <span>
                  <strong className="font-semibold text-text-primary">Owner / gold reviewer</strong>
                  . Leave this unchecked if you’re helping.
                </span>
              </label>
            </>
          )}

          {dailyStatusMessage && (
            <div
              role="status"
              className="mt-4 rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-xs font-medium text-text-secondary-strong"
            >
              {dailyStatusMessage}
            </div>
          )}

          {dailyStreak > 0 && (
            <div className="mt-3 rounded-lg border border-surface-border bg-surface-deep px-3 py-2 text-xs text-text-primary">
              Daily streak:{" "}
              <strong className="font-semibold">
                {dailyStreak} {dailyStreak === 1 ? "day" : "days"} in a row
              </strong>
            </div>
          )}

          {updates ?? (flaggedResolvedMessage && (
            <div
              data-testid="flagged-resolved-banner"
              className="mt-3 rounded-lg border border-accent-success/40 bg-accent-success/10 px-3 py-2 text-xs font-medium text-text-primary"
            >
              {flaggedResolvedMessage}
            </div>
          ))}

          <p className="mt-4 text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
            Waiting for you
          </p>
          <div className="mt-2 space-y-2" data-testid="label-inbox-waiting">
            {waitingRows.map(renderSlot)}
            {heldComparison && (
              <div role="status" data-testid="comparison-unavailable"
                className="rounded-lg border border-surface-border bg-surface-deep p-3 text-sm text-text-primary">
                <p className="font-semibold">Which would you guess?</p>
                <p className="mt-1 text-text-secondary-strong">
                  We couldn’t restore today’s comparisons. Your saved answers are safe.
                </p>
                <button type="button" onClick={() => void loadBatches(listGrader)}
                  className="mt-1 min-h-[44px] font-semibold text-accent-brand">
                  Try again
                </button>
              </div>
            )}
            {!heldComparison && !waitingRows.length && !batchesError && !error && otherGradingFailedCount === 0 && !searchEvalFailed && (
              <p
                role="status"
                data-testid="label-inbox-empty"
                className="rounded-lg border border-surface-border bg-surface-deep p-3 text-xs text-text-secondary-strong"
              >
                {optionalRows.length ? "You’re caught up. Extra grading is optional." : "Nothing waiting right now."}
              </p>
            )}
          </div>
          {optionalRows.length > 0 && (
            <details className="mt-3" data-testid="label-inbox-optional">
              <summary className="min-h-11 cursor-pointer py-3 text-sm font-semibold text-text-secondary-strong">
                Optional grading ({optionalRows.length})
              </summary>
              <div className="space-y-2">{optionalRows.map(renderSlot)}</div>
            </details>
          )}
          {batchesError && (() => {
            const isMissingOrGone = batchesErrorStatus === 404 || batchesErrorStatus === 410;
            return (
              <div
                role={isMissingOrGone ? "status" : "alert"}
                data-testid="label-inbox-error"
                className={`mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-xs text-text-primary ${
                  isMissingOrGone ? "border-surface-border bg-surface-deep" : "border-status-loss/40 bg-surface-elevated"
                }`}
              >
                <span>{error || "Could not load labeling sets right now."}</span>
                {isMissingOrGone ? (
                  <Link
                    href="/grade"
                    className="inline-flex min-h-[44px] items-center rounded-lg border border-surface-border bg-surface-card px-3 font-semibold text-accent-brand"
                  >
                    Back to grading
                  </Link>
                ) : (
                  <button
                    type="button"
                    onClick={() => void loadBatches(listGrader)}
                    data-testid="label-inbox-retry"
                    className="min-h-[44px] rounded-lg border border-surface-border bg-surface-card px-3 font-semibold text-accent-brand"
                  >
                    Try again
                  </button>
                )}
              </div>
            );
          })()}
          {(otherGradingFailedCount > 0 || searchEvalFailed) && (() => {
            const totalProbeFailures = otherGradingFailedCount + (searchEvalFailed ? 1 : 0);
            return (
              <div
                role="alert"
                data-testid="label-inbox-probe-error"
                className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-status-loss/40 bg-surface-elevated p-3 text-xs text-text-primary"
              >
                <span>
                  Couldn&apos;t check {totalProbeFailures} other grading{" "}
                  {totalProbeFailures === 1 ? "screen" : "screens"} right now.
                </span>
                <button
                  type="button"
                  onClick={() => setProbeAttempt((n) => n + 1)}
                  data-testid="label-inbox-probe-retry"
                  className="min-h-[44px] rounded-lg border border-surface-border bg-surface-card px-3 font-semibold text-accent-brand"
                >
                  Try again
                </button>
              </div>
            );
          })()}

          {searchRemaining === 0 && searchHeld > 0 && (
            <p role="status" data-testid="label-inbox-searches-row" className="mt-3 text-sm text-text-secondary-strong">
              Searches · {searchHeld} on hold because wording is missing.
            </p>
          )}
          {(() => {
            if (linkedStart) {
              const style = "mt-5 flex min-h-[52px] w-full items-center justify-center rounded-xl bg-kit-accent px-4 py-3 font-semibold text-text-inverse";
              if (linkedStart === "discover" && discoverSlot) return (
                <button type="button" data-testid="label-linked-start" className={style}
                  onClick={() => setDiscoverOpen(true)}>Start {discoverSlot.title}</button>
              );
              const linked = linkedStart === "searches"
                ? { href: "/grade/search", title: "Searches" }
                : otherById.get(linkedStart);
              if (linked) return <Link data-testid="label-linked-start" className={style}
                href={linked.href}>Start {linked.title}</Link>;
            }
            if (missingPickedBatch) {
              return (
                <p
                  role="alert"
                  data-testid="missing-picked-batch"
                  className="mt-5 rounded-lg border border-status-loss/40 bg-surface-elevated p-3 text-sm text-text-primary"
                >
                  This requested set is not in your inbox right now.
                </p>
              );
            }
            if (optionalSelection) return null;
            if (!selectedBatchMeta) return local ? <p role="status">No local assignments.</p> : null;
            const remainingCount = selectedBatchMeta
              ? remainingItemsForBatch(selectedBatchMeta)
              : 0;
            const batchIsDone = Boolean(
              selectedBatchMeta && selectedBatchMeta.total_items > 0 && remainingCount === 0,
            );
            const skipExamplesFirst = Boolean(
              !batchHasPractice ||
                alreadyDidExamples ||
                (selectedBatchMeta && selectedBatchMeta.completed_count > 0),
            );
            if (selectedBatchMeta.record_only && pickedBatch !== selectedBatchMeta.batch_id) return null;
            if (directStart || skipExamplesFirst) {
              const primaryLabel = batchIsDone
                ? "View summary"
                : selectedBatchMeta && selectedBatchMeta.completed_count > 0
                  ? `Continue (${remainingCount} left)`
                  : batchHasPractice
                    ? "Start real cards"
                    : directStart ? "Start labeling" : "Start cards";
              return (
                <>
                  <button
                    type="button"
                    disabled={!cleanName || loading}
                    ref={primaryAction}
                    data-summary-for={batchIsDone ? selectedBatchMeta.batch_id : undefined}
                    onClick={() => void startBatch("batch", selectedBatchMeta.batch_id)}
                    className="mt-5 w-full min-h-[52px] rounded-xl bg-kit-accent px-4 py-3 text-base font-semibold text-text-inverse disabled:opacity-50"
                  >
                    {primaryLabel}
                  </button>
                  {batchHasPractice && (
                    <button
                      type="button"
                      disabled={!cleanName || loading}
                      onClick={() => void startBatch("examples", selectedBatchMeta.batch_id)}
                      className="mt-2.5 w-full rounded-lg border border-surface-border bg-surface-elevated px-4 py-2.5 text-xs font-semibold text-text-secondary-strong disabled:opacity-50"
                    >
                      Review {selectedBatchMeta?.example_count ?? 5} practice examples
                    </button>
                  )}
                </>
              );
            }
            return (
              <button
                type="button"
                disabled={!cleanName || loading}
                onClick={() => void startBatch("examples", selectedBatchMeta.batch_id)}
                className="mt-5 w-full min-h-[52px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse disabled:opacity-50"
              >
                Start {selectedBatchMeta?.example_count ?? 5} practice examples
              </button>
            );
          })()}

          {(recordRows.length > 0 || withdrawnClosedRows.length > 0 || finishedRows.length > 0) && (
            <details className="mt-4 border-t border-surface-border" data-testid="label-inbox-archive">
              <summary className="cursor-pointer py-3 text-sm font-semibold text-text-secondary-strong">
                Past sets ({recordRows.length + withdrawnClosedRows.length + finishedRows.length})
              </summary>
              {recordRows.length > 0 && (
                <>
                  <p className="mt-5 text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                    Nothing reads these yet
                  </p>
                  <div className="mt-2 space-y-2" data-testid="label-inbox-record-only">
                    {recordRows.map(renderSlot)}
                  </div>
                </>
              )}

              {withdrawnClosedRows.length > 0 && (
                <>
                  <p className="mt-5 text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                    No cards left
                  </p>
                  <div className="mt-2 space-y-2" data-testid="label-inbox-withdrawn-closed">
                    {withdrawnClosedRows.map(renderSlot)}
                  </div>
                </>
              )}

              {finishedRows.length > 0 && (
                <>
                  <p className="mt-5 text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                    Finished
                  </p>
                  <div className="mt-2 space-y-2" data-testid="label-inbox-finished">
                    {finishedRows.map(renderSlot)}
                  </div>
                </>
              )}
            </details>
          )}

          {error && !batchesError && <p className="mt-3 text-sm text-accent-danger">{error}</p>}
        </div>
      </Shell>
    );
  }

  if (stage === "guide" && batchDetail) {
    const activeGrader = grader || cleanName;
    const guideKey = activeGrader ? guideSeenStorageKey(batchDetail.batch_id, activeGrader) : "";
    const activeGuideItem = batchDetail.items[itemIdx] ?? batchDetail.items[0] ?? null;
    const guideChoices = inInbox
      ? (activeGuideItem?.choices ?? []).filter((choice) => choice.value !== "typed")
      : activeGuideItem?.choices ?? batchDetail.choices;
    const answeredCount = batchDetail.already_completed + itemIdx;
    const isPairRetroBatch = batchDetail.batch_id.startsWith(PAIR_RETRO_PREFIX);
    const remainingCount = isPairRetroBatch
      ? remainingItemsForBatch({
          total_items: batchDetail.total_items,
          completed_count: answeredCount,
          withdrawn_triples: batchDetail.withdrawn_triples,
        })
      : batchDetail.items.length > 0
        ? Math.max(0, batchDetail.items.length - itemIdx)
        : batchDetail.total_items;

    return (
      <Shell balance={balance}>
        <div
          data-testid="label-pre-card-guide"
          className="rounded-xl border border-surface-border bg-surface-card p-5 shadow-sm"
        >
          <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
            How to answer
          </p>
          <h1 className="mt-1 text-xl font-semibold text-text-primary">
            {formatLabelCardEyebrowDate(batchDetail.title)}
          </h1>
          <p className="mt-2 text-sm leading-relaxed text-text-primary">
            {formatLabelCardEyebrowDate(batchDetail.intro)}
          </p>
          <p
            data-testid="label-guide-card-count"
            className="mt-2 text-xs font-medium text-text-secondary-strong"
          >
            {remainingCount} {remainingCount === 1 ? "card" : "cards"}
            {answeredCount > 0
              ? ` left (${batchDetail.total_items} total)`
              : " in this set"}
          </p>

          <div className="mt-4 space-y-2" data-testid="label-guide-choices">
            {guideChoices.map((c) => (
              <div
                key={c.value}
                className="rounded-lg border border-surface-border bg-surface-deep px-3 py-2.5"
              >
                <div className="text-sm font-semibold text-text-primary">{c.label}</div>
                <div className="mt-0.5 text-xs text-text-secondary-strong">{c.hint}</div>
              </div>
            ))}
          </div>

          {batchDetail.instructions && batchDetail.instructions.length > 0 && (
            <ul className="mt-4 space-y-1 text-xs text-text-secondary-strong">
              {batchDetail.instructions.map((line) => (
                <li key={line}>• {line}</li>
              ))}
            </ul>
          )}

          <div className="mt-5 space-y-2.5">
            {guideFromCard ? (
              <button
                type="button"
                onClick={() => {
                  setGuideFromCard(false);
                  setStage("batch");
                }}
                className="w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
              >
                Back to card
              </button>
            ) : (
              <>
                <button
                  type="button"
                  onClick={() => {
                    if (activeGrader) {
                      if (!local) markGuideSeen(batchDetail.batch_id, activeGrader);
                      if (guideKey) {
                        setGuideSeenMap((prev) => ({ ...prev, [guideKey]: true }));
                      }
                    }
                    setStage(guideNextStage);
                  }}
                  className="w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
                >
                  {guideNextStage === "examples"
                    ? "Start practice"
                    : batchDetail.already_completed > 0
                      ? "Continue"
                      : "Start cards"}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    detailRequest.current += 1;
                    saveRequest.current += 1;
                    retrySummaryRequestRef.current += 1;
                    retryingPrivateDraftSummaryRef.current = false;
                    setRetryingPrivateDraftSummary(false);
                    inFlightDetailBatchIdRef.current = null;
                    setSaving(false);
                    setStage("intro");
                  }}
                  className="w-full rounded-lg border border-surface-border bg-surface-elevated px-4 py-2.5 text-sm font-semibold text-text-secondary-strong"
                >
                  Back to Labeling
                </button>
              </>
            )}
          </div>
        </div>
      </Shell>
    );
  }

  const displayed = stage === "batch" ? batchDetail?.items[itemIdx]
    : stage === "examples" ? batchDetail?.examples[exampleIdx] : undefined;
  if (displayed && (!hasCardWords(displayed) || itemLacksCardWords(displayed))) {
    return (
      <Shell balance={balance}>
        <p role="alert" className="text-sm text-text-primary">This card is missing its wording. Reopen the set to try again.</p>
        <button type="button" className="mt-2 min-h-11 text-sm font-semibold" onClick={() => setStage("intro")}>Back to inbox</button>
      </Shell>
    );
  }

  if (stage === "examples" && batchDetail && batchDetail.examples.length > 0) {
    const ex: UnifiedLabelExample | undefined = batchDetail.examples[exampleIdx];
    if (!ex) {
      finishExamples();
      return null;
    }
    const answered = examplePick !== null;
    const isRight = examplePick === ex.correct_answer;
    const isLastExample = exampleIdx + 1 >= batchDetail.examples.length;
    const exChoices = ex.choices ?? batchDetail.choices;
    const correctChoice = exChoices.find((c) => c.value === ex.correct_answer);

    return (
      <Shell balance={balance}>
        <div className="mb-3 flex items-center justify-between text-xs text-text-secondary-strong">
          <span>
            Practice {exampleIdx + 1} of {batchDetail.examples.length}
          </span>
          <button
            type="button"
            className="font-semibold text-text-secondary-strong hover:underline"
            onClick={() => setStage("intro")}
          >
            Back
          </button>
        </div>

        <div className="mb-3 rounded-lg border border-surface-border bg-surface-card px-3 py-2 text-xs text-text-secondary-strong">
          <span className="font-semibold text-text-primary">
            {formatLabelCardEyebrowDate(batchDetail.title)}:
          </span>{" "}
          {formatLabelCardEyebrowDate(batchDetail.intro)}
        </div>

        <UnifiedLabelCard kind={ex.kind} prompt={ex.prompt} card={ex.card} />

        {!answered ? (
          <div className="mt-4 space-y-2.5">
            {exChoices.map((c) => (
              <ChoiceButton
                key={c.value}
                choice={c}
                onClick={() => setExamplePick(c.value)}
              />
            ))}
          </div>
        ) : (
          <div
            className={`mt-4 rounded-xl border p-4 ${
              isRight
                ? "border-accent-live bg-accent-live/10"
                : "border-accent-warning bg-accent-warning/10"
            }`}
          >
            <p className="text-sm font-semibold text-text-primary">
              {isRight
                ? `Right! ${correctChoice?.label ?? ex.correct_answer}`
                : `Expected: ${correctChoice?.label ?? ex.correct_answer}`}
            </p>
            <p className="mt-1.5 text-sm leading-relaxed text-text-primary">
              {ex.explanation}
            </p>
            <p className="mt-2 rounded bg-surface-card px-2.5 py-1.5 text-xs font-medium text-text-secondary-strong border border-surface-border">
              Rule: {ex.rule_tip}
            </p>
            <button
              type="button"
              onClick={() => {
                if (isLastExample) {
                  finishExamples();
                } else {
                  setExampleIdx((i) => i + 1);
                  setExamplePick(null);
                }
              }}
              className="mt-3 w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
            >
              {isLastExample ? "Start real cards" : "Next example"}
            </button>
          </div>
        )}
      </Shell>
    );
  }

  if (stage === "batch" && batchDetail) {
    const item = batchDetail.items[itemIdx];
    if (!item) {
      if (nextCardsError && grader) {
        return (
          <Shell balance={balance}>
            <div className="space-y-3">
              <p role="alert" className="text-sm text-text-primary">
                {nextCardsError}
              </p>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={nextCardsLoading}
                  onClick={() => void loadNextStageCards(batchDetail, grader)}
                  className="min-h-11 rounded-lg bg-accent-brand px-4 py-2 text-sm font-semibold text-text-inverse"
                >
                  {nextCardsLoading ? "Loading…" : "Load next cards"}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setNextCardsError(null);
                    setStage("intro");
                    void loadBatches(listGrader);
                  }}
                  className="min-h-11 rounded-lg border border-surface-border bg-surface-elevated px-4 py-2 text-sm font-semibold text-text-secondary-strong"
                >
                  Back to inbox
                </button>
              </div>
            </div>
          </Shell>
        );
      }
      return (
        <Shell balance={balance}>
          <p className="text-sm text-text-secondary-strong">
            {nextCardsLoading ? "Loading next cards…" : "Loading summary…"}
          </p>
        </Shell>
      );
    }

    if (comparing) {
      return (
        <Shell>
          <FunChoice item={item} completed={batchDetail.already_completed + itemIdx}
            total={batchDetail.total_items} submit={handleChoiceTrigger}
            omitted={comparisonOmit} chooseOmission={setComparisonOmit}
            saving={saving} notice={notice} error={error}
            close={() => {
              summaryRequest.current += 1;
              detailRequest.current += 1;
              saveRequest.current += 1;
              retrySummaryRequestRef.current += 1;
              retryingPrivateDraftSummaryRef.current = false;
              setRetryingPrivateDraftSummary(false);
              inFlightDetailBatchIdRef.current = null;
              setSaving(false);
              setBatchDetail(null);
              setComparisonOmit(null);
              setStage("intro");
              void loadBatches(listGrader);
            }}
          />
        </Shell>
      );
    }
    const choices = inInbox ? (item.choices ?? []).filter((c) => c.value !== "typed") : item.choices ?? batchDetail.choices;
    if ((played && (!local || !pastPlay(item))) || (inInbox && choices.length === 0) ||
        (searchTask && (!local || !choices.some((c) => c.value === "skip")))) {
      return (
        <Shell balance={balance}>
          <p role="alert" className="text-sm text-text-primary">These choices are unavailable.</p>
          <button type="button" className="mt-2 min-h-11 text-sm font-semibold" onClick={() => setStage("intro")}>Back to inbox</button>
        </Shell>
      );
    }
    const typing = choices.some((c) => c.value === "typed");
    const useSetWideCounter =
      batchDetail.batch_id.startsWith("label-pair-retro-") ||
      batchDetail.batch_id.startsWith("label-guess-ideas-v1-");
    const total = useSetWideCounter ? batchDetail.total_items : batchDetail.items.length;
    const currentCardNum = useSetWideCounter
      ? Math.min(total, batchDetail.already_completed + itemIdx + 1)
      : itemIdx + 1;
    const progressPct = Math.round((currentCardNum / Math.max(1, total)) * 100);
    const activeChoices = choices;
    const activeItemNoWords = itemLacksCardWords(item);
    const useTwoByTwo = activeChoices.length >= 4;
    const skipIndex = inInbox ? activeChoices.findIndex((opt) => opt.value === "skip") : -1;
    const nonSkipCount = skipIndex >= 0 ? activeChoices.length - 1 : activeChoices.length;
    const oddAnswerFullWidthIdx =
      nonSkipCount % 2 === 1
        ? (skipIndex >= 0 ? skipIndex - 1 : activeChoices.length - 1)
        : -1;
    const ideasSaveBlocked =
      saving || reconcilingIdeasSave || Boolean(uncertainIdeasItemKey) || staleWordingReload;
    const priorAnswer = item.prior_answer ?? item.saved_answer ?? item.owner_answer ?? null;

    return (
      <Shell balance={balance}>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-xs text-text-secondary-strong">
          <span>
            {played ? "Played card" : searchTask ? "Search" : inInbox ? "Search & Discover" : grader} · Card {currentCardNum} of {total}
          </span>
          <span className="text-right">
            {inInbox && sessionTally}
            {checkScore && checkScore.checks_total > 0
              ? `${inInbox ? " · " : ""}Hidden test cards: ${checkScore.checks_correct} of ${checkScore.checks_total} right`
              : !inInbox && `${sessionTally}${isAccountLabeler ? "" : effectiveExpert ? " · gold" : " · helper"}`}
            {dailyStreak > 0
              ? ` · ${dailyStreak} ${dailyStreak === 1 ? "day" : "days"} in a row`
              : ""}
          </span>
        </div>

        <div className="mb-2 h-1.5 w-full overflow-hidden rounded-full bg-surface-elevated">
          <div
            className="h-full rounded-full bg-accent-brand transition-all"
            style={{ width: `${progressPct}%` }}
          />
        </div>

        <div className="mb-3 flex justify-end">
          <button
            type="button"
            data-testid="label-how-to-answer-link"
            onClick={() => {
              setGuideFromCard(true);
              setStage("guide");
            }}
            className="text-xs font-medium text-accent-brand hover:underline"
          >
            How to answer
          </button>
        </div>

        {lastCheckFeedback?.is_check && lastCheckFeedback.line && (
          <div
            role="status"
            className={`mb-3 rounded-lg border px-3 py-2 text-xs font-medium text-text-primary ${
              lastCheckFeedback.caught
                ? "border-accent-live bg-accent-live/10"
                : "border-accent-warning bg-accent-warning/10"
            }`}
          >
            Last card: {lastCheckFeedback.line}
          </div>
        )}

        {retroRetryNotice && batchDetail?.batch_id.startsWith(PAIR_RETRO_PREFIX) && (
          <p className="mb-3 text-sm text-text-secondary-strong" role="status">
            {retroRetryNotice}
          </p>
        )}

        <UnifiedLabelCard kind={item.kind} prompt={item.prompt} card={item.card} />

        {played ? (
          <PlayedCardTask key={item.item_key} saving={saving}
            submit={(choice, playedReason) => void submitAnswer(choice, { playedReason })} />
        ) : searchTask && local ? (
          <SearchLabelTask
            key={`${batchDetail.batch_id}-${item.position}-${item.item_key}`}
            batchId={batchDetail.batch_id}
            item={item}
            saving={saving}
            post={local.post}
            waitForResult={waitForResult}
            submit={(choice, preview) => submitAnswer(choice, { preview })}
          />
        ) : (
          <>
            {!inInbox && !pendingFix && (
              <div className="mt-2.5">
                {!noteOpen && !typing ? (
                  <button
                    type="button"
                    data-testid="label-add-note-link"
                    onClick={() => setNoteOpen(true)}
                    className="text-xs font-medium text-accent-brand hover:underline"
                  >
                    Add a note
                  </button>
                ) : (
                  <input
                    key={item.item_key}
                    aria-label={typing ? "What would you type in Search?" : "Optional note"}
                    className="mt-1 min-h-11 w-full rounded-lg border border-surface-border bg-surface-card px-3 py-2 text-base font-normal text-text-primary"
                    placeholder={typing ? "Use your own words" : "What looks wrong?"}
                    value={note}
                    readOnly={saving}
                    autoComplete="off"
                    maxLength={typing ? 150 : MAX_OPTIONAL_NOTE_INPUT_LENGTH}
                    onChange={(e) => {
                      if (saving || reconcilingIdeasSave || uncertainIdeasItemKey || staleWordingReload) return;
                      setNote(e.target.value);
                      setError(null);
                    }}
                  />
                )}
              </div>
            )}

            {priorAnswer && (
              <p
                data-testid="label-prior-answer"
                className="mt-2.5 flex flex-wrap items-center gap-2 text-xs text-text-secondary-strong"
              >
                <span>Saved answer:</span>
                <span className={`rounded border px-2 py-0.5 font-semibold ${answerBadgeClass(priorAnswer)}`}>
                  {formatAnswerLabel(priorAnswer)}
                </span>
              </p>
            )}

            <div
              data-testid="label-choices-container"
              className={`sticky bottom-16 md:bottom-0 z-10 mt-4 -mx-1 border-t border-surface-border bg-surface-card/95 px-1 pt-3 pb-2 ${
                pendingFix ? "space-y-2.5" : useTwoByTwo ? "grid grid-cols-2 gap-2" : "space-y-2.5"
              }`}
            >
              {pendingFix ? (
                <div data-testid="label-fix-note-panel">
                  <p className="text-xs font-medium text-text-primary">
                    Tap a reason to save, or write your own.
                  </p>
                  <div className="mt-2 flex flex-wrap gap-1.5" data-testid="label-fix-reasons">
                    {FIX_REASON_OPTIONS.map((reason) => (
                      <button
                        key={reason.id}
                        type="button"
                        data-testid={`label-fix-reason-${reason.id}`}
                        disabled={ideasSaveBlocked}
                        onClick={() => {
                          if (!ideasSaveBlocked) void submitAnswer("fix", { fixTag: reason.tag });
                        }}
                        className="min-h-[44px] flex-auto rounded-xl border border-surface-border bg-surface-elevated px-3 py-2 text-center text-xs font-semibold leading-snug text-text-primary transition hover:border-accent-brand disabled:opacity-50"
                      >
                        {reason.label}
                      </button>
                    ))}
                  </div>
                  <input
                    ref={fixNoteInputRef}
                    aria-label="What should change? A few words is enough."
                    placeholder='e.g., name the team instead of "both sides"'
                    className="mt-2 w-full rounded-lg border border-surface-border bg-surface-base px-3 py-2 text-sm text-text-primary read-only:opacity-60"
                    value={fixNote}
                    readOnly={ideasSaveBlocked}
                    maxLength={MAX_FIX_NOTE_INPUT_LENGTH}
                    onChange={(e) => {
                      if (!ideasSaveBlocked) setFixNote(e.target.value);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !ideasSaveBlocked) {
                        e.preventDefault();
                        void submitAnswer("fix");
                      } else if (e.key === "Escape" && !ideasSaveBlocked) {
                        e.preventDefault();
                        setPendingFix(false);
                      }
                    }}
                  />
                  {note.trim() && (
                    <p
                      data-testid="label-fix-optional-note-preview"
                      className="mt-2 rounded-lg border border-surface-border bg-surface-base px-2.5 py-1.5 text-xs text-text-secondary-strong"
                    >
                      Note kept:{" "}
                      <span className="font-medium text-text-primary">{note.trim()}</span>
                    </p>
                  )}
                  <div className="mt-2.5 grid grid-cols-2 gap-2">
                    <button
                      type="button"
                      disabled={ideasSaveBlocked}
                      onClick={() => void submitAnswer("fix")}
                      className="min-h-[44px] rounded-xl bg-accent-brand px-4 py-2.5 text-sm font-semibold text-text-inverse disabled:opacity-50"
                    >
                      Save Fix
                    </button>
                    <button
                      type="button"
                      disabled={ideasSaveBlocked}
                      onClick={() => setPendingFix(false)}
                      className="min-h-[44px] rounded-xl border border-surface-border bg-surface-elevated px-4 py-2.5 text-sm font-semibold text-text-primary disabled:opacity-50"
                    >
                      Back
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  {activeItemNoWords && (
                    <p className="col-span-full mb-1 text-xs font-medium text-accent-danger">
                      This card has no usable words and cannot be answered.
                    </p>
                  )}
                  {activeChoices.map((c, idx) => (
                    <ChoiceButton
                      key={c.value}
                      choice={c}
                      shortcut={CHOICE_KEY_HINTS[idx]}
                      compact={useTwoByTwo}
                      fullWidth={useTwoByTwo && ((inInbox && c.value === "skip") || idx === oddAnswerFullWidthIdx)}
                      disabled={saving || reconcilingIdeasSave || Boolean(uncertainIdeasItemKey) || staleWordingReload || activeItemNoWords || (c.value === "typed" && !note.trim())}
                      onClick={() => handleChoiceTrigger(c.value)}
                    />
                  ))}
                </>
              )}
            </div>
          </>
        )}

        {reconcileNotice && (
          <p className="mt-2.5 text-sm text-text-secondary-strong" role="status">
            {reconcileNotice}
          </p>
        )}
        {notice && (
          <p className="mt-2.5 text-sm text-text-secondary-strong" role="status">
            {notice}
          </p>
        )}
        {error && (
          <div className="mt-2.5 flex flex-wrap items-center gap-2">
            <p className="text-sm text-accent-danger">{error}</p>
            {pendingPrivateDraftSummary && batchDetail && pendingPrivateDraftSummary.batchId === batchDetail.batch_id && (
              <>
                <button
                  type="button"
                  data-testid="private-draft-retry-summary"
                  disabled={retryingPrivateDraftSummary}
                  onClick={() => void retryPrivateDraftSummary()}
                  className="min-h-11 rounded-lg border border-surface-border bg-surface-elevated px-3 py-1.5 text-sm font-semibold text-text-primary disabled:opacity-50"
                >
                  {retryingPrivateDraftSummary ? "Checking…" : "Retry summary"}
                </button>
                <button
                  type="button"
                  data-testid="private-draft-back-to-inbox"
                  onClick={() => {
                    retrySummaryRequestRef.current += 1;
                    retryingPrivateDraftSummaryRef.current = false;
                    setRetryingPrivateDraftSummary(false);
                    setPendingPrivateDraftSummary(null);
                    setBatchDetail(null);
                    setStage("intro");
                    setError(null);
                    void loadBatches(null);
                  }}
                  className="min-h-11 rounded-lg border border-surface-border bg-surface-elevated px-3 py-1.5 text-sm font-semibold text-text-primary"
                >
                  Back to inbox
                </button>
              </>
            )}
            {privateDraftIdentityMissing && batchDetail && (
              <button
                type="button"
                data-testid="private-draft-reload-inbox"
                data-blocked-choice={privateDraftBlockedChoice ?? undefined}
                disabled={reloadingPrivateDraftIdentity}
                onClick={() => void reloadPrivateDraftListing()}
                className="min-h-11 rounded-lg border border-surface-border bg-surface-elevated px-3 py-1.5 text-sm font-semibold text-text-primary disabled:opacity-50"
              >
                {reloadingPrivateDraftIdentity ? "Reloading…" : "Reload inbox"}
              </button>
            )}
            {staleWordingReload && (
              <button
                type="button"
                disabled={loading}
                onClick={() => {
                  void startBatch("batch", batchDetail.batch_id, { fromStaleWordingReload: true });
                }}
                className="min-h-11 rounded-lg border border-surface-border bg-surface-elevated px-3 py-1.5 text-sm font-semibold text-text-primary disabled:opacity-50"
              >
                Reload set
              </button>
            )}
            {uncertainIdeasItemKey && batchDetail && grader && (
              <button
                type="button"
                disabled={reconcilingIdeasSave}
                onClick={() => void reconcileIdeasSave(batchDetail, uncertainIdeasItemKey, grader)}
                className="min-h-11 rounded-lg border border-surface-border bg-surface-elevated px-3 py-1.5 text-sm font-semibold text-text-primary"
              >
                {reconcilingIdeasSave ? "Checking…" : "Check saved status"}
              </button>
            )}
          </div>
        )}
      </Shell>
    );
  }

  const finishedBatchId = summary?.batch_id ?? batchDetail?.batch_id ?? selectedBatchId;
  const isPairRetroSummary = finishedBatchId.startsWith(PAIR_RETRO_PREFIX);
  const finishTotalItems = summary
    ? batchDetail && batchDetail.batch_id === finishedBatchId && batchDetail.total_items > 0
      ? isPairRetroSummary
        ? Math.max(summary.done_count, summary.total_items, batchDetail.total_items)
        : Math.max(summary.done_count, batchDetail.total_items)
      : summary.total_items
    : 0;
  const withdrawnTriples =
    summary?.retro_summary?.withdrawn_triples ?? batchDetail?.withdrawn_triples ?? 0;
  const incompleteTriples = summary?.retro_summary?.incomplete_triples ?? 0;
  const isUnverifiedSummary = Boolean(
    !comparing && !inInbox && !summary && (summaryFailed || summaryLoading),
  );
  const isIncompleteSummary = Boolean(
    !comparing &&
      !inInbox &&
      (withdrawnTriples > 0 ||
        incompleteTriples > 0 ||
        (summary && finishTotalItems > 0 && summary.done_count < finishTotalItems)),
  );
  const nextWaitingBatch =
    batches.find(
      (b) =>
        !b.record_only && !b.unavailable_reason && !secondary(b.batch_id) && b.batch_id !== finishedBatchId &&
        remainingItemsForBatch(b) > 0,
    ) ?? null;
  const wording = inInbox && (batchDetail?.title ?? currentBatch?.title) === "Search wording";
  const cleanPurpose = (value: unknown) => (typeof value === "string" ? value.trim() : "");
  const purpose =
    cleanPurpose(summary?.used_for) ||
    cleanPurpose(batchDetail?.used_for) ||
    cleanPurpose(currentBatch?.used_for) ||
    purposeFor(batchDetail?.question_kind ?? currentBatch?.question_kind, currentBatch?.short_label) +
      " What this set is used for is not listed yet.";
  const usedForText = wording && !summary?.answered_count
    ? "This set tests how people ask for a market." +
      (summary?.answered_count === 0 ? " No wording was submitted." : "")
    : purpose;
  const consistency = comparing && summary ? choiceConsistency(summary) : null;
  const showPeerResults = summary && !inInbox && !comparing;
  const searchesNext = !nextWaitingBatch && secret ? searchRemaining ?? 0 : 0;

  if (batchDetail?.batch_id.startsWith("label-guess-ideas-v1-") && !summary && error) {
    return (
      <Shell balance={balance}>
        <div className="rounded-xl border border-surface-border bg-surface-card p-5 shadow-sm">
          <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
            Could not load summary
          </p>
          <h1 className="mt-1 text-xl font-semibold text-text-primary">
            Could not verify completion.
          </h1>
          <p className="mt-2 text-sm text-text-secondary-strong" role="alert">
            {error}
          </p>
          <div className="mt-4 flex flex-wrap gap-2">
            <button
              type="button"
              data-testid="label-summary-retry"
              onClick={() => {
                setError(null);
                void loadSummary(batchDetail, grader ?? "");
              }}
              className="min-h-11 rounded-lg bg-accent-primary px-4 py-2 text-sm font-semibold text-white"
            >
              Retry summary
            </button>
            <button
              type="button"
              onClick={() => {
                setStage("intro");
                setError(null);
                void loadBatches(isAccountLabeler ? null : grader);
              }}
              className="min-h-11 rounded-lg border border-surface-border bg-surface-elevated px-4 py-2 text-sm font-semibold text-text-primary"
            >
              Back to Labeling
            </button>
          </div>
        </div>
      </Shell>
    );
  }

  return (
    <Shell balance={balance}>
      <div className="rounded-xl border border-surface-border bg-surface-card p-5 shadow-sm">
        <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
          {isIncompleteSummary
            ? "Not finished"
            : summaryLoading && !summary
              ? "Loading summary…"
              : isUnverifiedSummary
                ? "Could not load summary"
                : "Finished"}
        </p>
        <h1 className="mt-1 text-xl font-semibold text-text-primary">
          {comparing
            ? summary ? `${summary.done_count} choice${summary.done_count === 1 ? "" : "s"} saved` : "Choices saved"
            : summary
            ? inInbox && summary.answered_count !== undefined && summary.skipped_count !== undefined
              ? `${summary.answered_count} answered · ${summary.skipped_count} skipped`
              : `${summary.done_count} of ${finishTotalItems} cards finished, ${grader}.`
            : summaryLoading
              ? "Loading summary…"
              : isUnverifiedSummary || isIncompleteSummary
                ? "Could not verify completion."
                : inInbox ? "Set complete" : `All saved, ${grader}.`}
        </h1>

        {reconcileNotice && (
          <p className="mt-2 text-sm text-text-secondary-strong" role="status">
            {reconcileNotice}
          </p>
        )}
        {consistency && <p className="mt-3 text-sm text-text-primary">{consistency}</p>}
        {showPeerResults && ((checkScore && checkScore.checks_total > 0) || dailyStreak > 0) ? (
          <div className="mt-4 rounded-lg border border-surface-border bg-surface-deep p-3">
            <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
              Hidden test cards &amp; streak
            </p>
            <div className="mt-1 flex flex-wrap gap-3 text-sm font-medium text-text-primary">
              {checkScore && checkScore.checks_total > 0 && (
                <span>
                  Hidden test cards: {checkScore.checks_correct} of {checkScore.checks_total} right
                </span>
              )}
              {dailyStreak > 0 && (
                <span>
                  {dailyStreak} {dailyStreak === 1 ? "day" : "days"} in a row
                </span>
              )}
            </div>
          </div>
        ) : null}

        {inInbox && checkScore && checkScore.checks_total > 0 && (
          <p className="mt-3 font-semibold">Fact checks · {checkScore.checks_correct} of {checkScore.checks_total} right</p>
        )}
        {!comparing && lastCheckFeedback?.is_check && lastCheckFeedback.line && (
          <div
            role="status"
            className={`mt-3 rounded-lg border px-3 py-2 text-xs font-medium text-text-primary ${
              lastCheckFeedback.caught
                ? "border-accent-live bg-accent-live/10"
                : "border-accent-warning bg-accent-warning/10"
            }`}
          >
            Last card: {lastCheckFeedback.line}
          </div>
        )}

        {retroConflictNotice && batchDetail?.batch_id.startsWith(PAIR_RETRO_PREFIX) && (
          <p role="status" className="mt-2 text-sm text-text-secondary-strong">
            {retroConflictNotice}
          </p>
        )}
        {retroRetryNotice && batchDetail?.batch_id.startsWith(PAIR_RETRO_PREFIX) && (
          <p role="status" className="mt-2 text-sm text-text-secondary-strong">
            {retroRetryNotice}
          </p>
        )}

        {showPeerResults && (() => {
          const checkLines =
            summary.check_performance && typeof summary.check_performance === "object"
              ? formatPlainCheckResultLines(summary.check_performance)
              : [];
          if (checkLines.length === 0) return null;
          return (
            <div className="mt-3 rounded-lg border border-surface-border bg-surface-deep p-3">
              <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
                Your result
              </p>
              <div className="mt-1 space-y-1">
                {checkLines.map((line) => (
                  <p key={line} className="text-sm font-medium text-text-primary">
                    {line}
                  </p>
                ))}
              </div>
            </div>
          );
        })()}

        {!comparing && (updates ?? (flaggedResolvedMessage && (
          <div
            data-testid="flagged-resolved-banner"
            className="mt-3 rounded-lg border border-accent-success/40 bg-accent-success/10 px-3 py-2 text-xs font-medium text-text-primary"
          >
            {flaggedResolvedMessage}
          </div>
        )))}

        {inInbox && summary?.answered_count === undefined && <p role="status" className="mt-2 text-sm text-text-secondary-strong">
          This session · {sessionTally}.
        </p>}
        {isAccountLabeler && inInbox && <div className="mt-4">{progress}</div>}
        {showPeerResults && (
          <div className="mt-3 rounded-lg border border-surface-border bg-surface-deep p-3">
            <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
              How your answers compare
            </p>
            <p className="mt-1 text-sm text-text-primary">
              {formatPeerMatchLine(summary)}
            </p>
          </div>
        )}

        <div
          data-testid="label-summary-used-for"
          className="mt-3 rounded-lg border border-surface-border bg-surface-deep p-3"
        >
          <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
            What this set is used for
          </p>
          <p className="mt-1 text-sm text-text-primary">{usedForText}</p>
        </div>

        <p
          data-testid="label-summary-saved"
          className="mt-3 text-xs leading-relaxed text-text-secondary-strong"
        >
          {isUnverifiedSummary
            ? summaryLoading
              ? "Your saved answers are safe. Checking completion…"
              : "Your saved answers are safe. Retry to verify completion."
            : wording && summary?.answered_count === 0 ? "Skips saved." : "Saved."}
        </p>

        {withdrawnTriples > 0 && (
          <p
            role="status"
            data-testid="label-withdrawn-notice"
            className="mt-3 rounded-lg border border-accent-warning bg-accent-warning/10 px-3 py-2 text-xs font-medium text-text-primary"
          >
            {withdrawnTriples === 1
              ? "1 pair is currently withdrawn from this set."
              : `${withdrawnTriples} pairs are currently withdrawn from this set.`}
          </p>
        )}

        <div className="mt-5 space-y-2.5">
          {!summaryLoading && isUnverifiedSummary && batchDetail && grader && (
            <button
              type="button"
              data-testid="label-summary-retry"
              onClick={() => void loadSummary(batchDetail, grader)}
              className="w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
            >
              Retry summary
            </button>
          )}
          {!summaryLoading && (isIncompleteSummary || isUnverifiedSummary) && withdrawnTriples === 0 && (
            <button
              type="button"
              data-testid="label-summary-resume"
              onClick={() => void startBatch("batch", finishedBatchId)}
              className="w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
            >
              Resume set
            </button>
          )}
          {nextWaitingBatch && (
            <>
              <button
                type="button"
                data-testid="label-summary-next-waiting"
                onClick={() => {
                  const needsPractice =
                    nextWaitingBatch.example_count > 0 &&
                    !examplesDoneMap[nextWaitingBatch.batch_id] &&
                    nextWaitingBatch.completed_count === 0;
                  void startBatch(needsPractice ? "examples" : "batch", nextWaitingBatch.batch_id);
                }}
                className="w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
              >
                Next set: {formatLabelCardEyebrowDate(nextWaitingBatch.title)}
              </button>
            </>
          )}
          {searchesNext > 0 && (
            <Link
              href="/grade/search"
              className="flex min-h-[50px] w-full items-center justify-center rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"
            >
              Next set: Searches ({searchesNext} left)
            </Link>
          )}
          <button
            type="button"
            onClick={() => {
              summaryRequest.current += 1;
              detailRequest.current += 1;
              saveRequest.current += 1;
              retrySummaryRequestRef.current += 1;
              retryingPrivateDraftSummaryRef.current = false;
              setRetryingPrivateDraftSummary(false);
              inFlightDetailBatchIdRef.current = null;
              setSaving(false);
              // A deliberate choice still opens its summary from Past sets.
              // Leaving that summary ends the choice, so the next action
              // follows the new order even when the old row still exists.
              explicitSelection.current = "";
              setPickedBatch("");
              setStage("intro");
              void loadBatches(grader);
            }}
            className={nextWaitingBatch || searchesNext > 0
              ? "w-full min-h-11 rounded-xl border border-surface-border px-4 py-3 text-sm font-semibold text-text-primary"
              : "w-full min-h-[50px] rounded-xl bg-accent-brand px-4 py-3 text-base font-semibold text-text-inverse"}
          >
            Back to Labeling
          </button>
          {!isAccountLabeler && (
            <button
              type="button"
              onClick={() => {
                summaryRequest.current += 1;
                setGrader(null);
                setStage("intro");
              }}
              className="w-full rounded-lg border border-surface-border bg-surface-elevated px-4 py-2.5 text-sm font-semibold text-text-secondary-strong"
            >
              Switch labeler
            </button>
          )}
        </div>
        {error && <p className="mt-3 text-sm text-accent-danger">{error}</p>}
      </div>
    </Shell>
  );
}

function purposeFor(kind?: string, short?: string) {
  if (kind === "claim_truth") return "Your answers help us check which claims match the market.";
  if (kind === "compare_pair") return "Your choices help us see which card is easier to understand.";
  if (kind === "keep_fix_drop") return "Your answers help us decide which cards to show, fix or leave out.";
  return short?.trim() || "We use your answers to review which cards need work.";
}

function ChoiceButton({
  choice,
  shortcut,
  fullWidth,
  compact = false,
  disabled,
  onClick,
}: {
  choice: LabelChoiceSpec;
  shortcut?: string;
  fullWidth?: boolean;
  compact?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={false}
      disabled={disabled}
      onClick={onClick}
      className={`flex w-full min-w-0 justify-between rounded-xl border border-surface-border bg-surface-card text-left shadow-sm transition-colors [@media(hover:hover)]:hover:bg-surface-elevated active:bg-surface-elevated disabled:opacity-50 ${
        compact
          ? "h-full min-h-[56px] items-start gap-2 px-3 py-2.5"
          : "min-h-[56px] items-center gap-3 px-4 py-3"
      } ${fullWidth ? "col-span-2" : ""}`}
    >
      <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
        <div
          className={`whitespace-normal font-semibold text-text-primary [overflow-wrap:anywhere] ${
            compact ? "text-sm leading-tight" : "text-base leading-snug"
          }`}
        >
          {choice.label}
        </div>
        <div
          className={`whitespace-normal text-xs text-text-secondary-strong [overflow-wrap:anywhere] ${
            compact ? "mt-0.5 leading-snug" : "mt-0.5 leading-snug"
          }`}
        >
          {choice.hint}
        </div>
      </div>
      {shortcut && (
        <span className="hidden sm:inline-flex h-6 w-6 shrink-0 items-center justify-center rounded border border-surface-border bg-surface-elevated text-xs font-mono text-text-secondary-strong">
          {shortcut}
        </span>
      )}
    </button>
  );
}

function Shell({
  children,
  balance,
  showOwnerResultsLink = false,
}: {
  children: React.ReactNode;
  balance?: React.ReactNode;
  showOwnerResultsLink?: boolean;
}) {
  return (
    <div className="min-h-screen bg-surface-deep px-4 pt-5 pb-24">
      <div className="mx-auto max-w-md">
        {balance}
        {showOwnerResultsLink && (
          <div className="mb-3 flex justify-end">
            <Link
              href="/grade/label/results"
              className="text-xs font-medium text-accent-brand hover:underline"
            >
              Helper results
            </Link>
          </div>
        )}
        {children}
      </div>
    </div>
  );
}
