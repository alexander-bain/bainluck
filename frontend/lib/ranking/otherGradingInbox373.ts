import { AdminApiError, adminFetchJSON } from "@/lib/adminFetch";
import type { AdminAccessLevel } from "@/lib/adminAccountSession";
import { isPostFixFormsJudgmentRow } from "@/lib/ranking/blindDeckGrade363a";
import {
  CONTAINERS_V2_SURFACE,
  restoreContainerV2Grades,
  type SavedContainerV2JudgmentRow,
} from "@/lib/ranking/containersV2Grade12221";
import type { GameNuggetsDeckResponse } from "@/lib/ranking/gameNuggetsSession";
import { drawnOnly, type GradeDeck, type TallyEntry } from "@/lib/ranking/gradeSession";
import type { GroupingGradeDeck } from "@/lib/ranking/groupingGradeSession";
import { isCapturedTodayPt, type PairDeck } from "@/lib/ranking/pairSession";
import {
  SCOUT_DECK_DEFAULT_SURFACE,
  type ScoutMorningDeckResponse,
} from "@/lib/ranking/scoutMorningDeck13102";
import type { ScreenWeek } from "@/lib/ranking/screenSession";
import { sizePairsInit, type SizePairsDeck } from "@/lib/ranking/sizePairSession";
import type { KitContainerPageSpec } from "@/components/collections/KitContainerPageView";

export const RECORD_ONLY_OTHER_GRADING_IDS: ReadonlySet<string> = new Set([
  "containers",
  "containers-v2",
  "forms",
  "game-nuggets",
  "screens",
]);

export interface OtherGradingRow {
  id: string;
  title: string;
  description: string;
  href: string;
  remaining: number | null;
  badge: string;
  recordOnly?: boolean;
}

export interface OtherGradingLoadResult {
  rows: OtherGradingRow[];
  failedCount: number;
}

export const OTHER_GRADING_PROBE_TIMEOUT_MS = 2000;

interface ProbeTask {
  promise: Promise<OtherGradingRow | null>;
  countFailures?: boolean;
}

function allSettledWithinDeadline(
  tasks: readonly ProbeTask[],
  timeoutMs: number,
): Promise<OtherGradingLoadResult> {
  if (tasks.length === 0) {
    return Promise.resolve({ rows: [], failedCount: 0 });
  }
  return new Promise((resolve) => {
    const states: Array<{
      status: "pending" | "fulfilled" | "rejected";
      value?: OtherGradingRow | null;
      reason?: unknown;
      countFailures: boolean;
    }> = tasks.map((t) => ({
      status: "pending",
      countFailures: t.countFailures !== false,
    }));
    let remaining = tasks.length;
    let finished = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const finalize = () => {
      if (finished) return;
      finished = true;
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
      const rows: OtherGradingRow[] = [];
      let failedCount = 0;
      for (const s of states) {
        if (s.status === "fulfilled") {
          if (s.value) rows.push(s.value);
        } else if (!s.countFailures) {
          continue;
        } else if (s.status === "pending") {
          failedCount += 1;
        } else if (!isNotReadyOrNotFoundError(s.reason)) {
          failedCount += 1;
        }
      }
      resolve({ rows, failedCount });
    };

    timer = setTimeout(finalize, timeoutMs);

    tasks.forEach(({ promise }, idx) => {
      promise.then(
        (value) => {
          if (finished) return;
          states[idx].status = "fulfilled";
          states[idx].value = value;
          remaining -= 1;
          if (remaining === 0) finalize();
        },
        (reason: unknown) => {
          if (finished) return;
          states[idx].status = "rejected";
          states[idx].reason = reason;
          remaining -= 1;
          if (remaining === 0) finalize();
        },
      );
    });
  });
}

interface PairPickRow {
  pair?: string;
  grader?: string | null;
}

interface ScreenGradesRow {
  n?: number;
  id?: string;
  grades?: Record<string, string>;
}

function isNotReadyOrNotFoundError(err: unknown): boolean {
  return err instanceof AdminApiError && (err.status === 404 || err.status === 409);
}

function formatProgressRow({
  id,
  title,
  description,
  href,
  remaining,
}: {
  id: string;
  title: string;
  description: string;
  href: string;
  remaining: number;
}): OtherGradingRow {
  if (RECORD_ONLY_OTHER_GRADING_IDS.has(id)) {
    return {
      id,
      title,
      description,
      href,
      remaining: null,
      badge: "Open",
      recordOnly: true,
    };
  }
  const safeRemaining = Math.max(0, remaining);
  return {
    id,
    title,
    description,
    href,
    remaining: safeRemaining,
    badge: safeRemaining === 0 ? "Done" : `${safeRemaining} left`,
    recordOnly: false,
  };
}

interface JudgmentRowLike {
  market_name?: string;
  reviewer?: string | null;
  card_fingerprint?: string | null;
  created_at?: string;
  label?: string;
  notes?: string | null;
  label_metadata?: {
    ui_version?: number;
    timestamp?: string;
    piles?: Array<{ item_ids?: unknown }>;
    deck_id?: string;
    deck_date?: string | null;
    void?: boolean;
    sort_state?: string;
    grade?: string;
  } | null;
}

const CONTAINERS_BLIND_DECK_ID = "containers-blind-20-2026-11-23";
const CONTAINERS_BLIND_TOTAL = 20;
const FORMS_BLIND_DECK_ID = "forms-blind-deck-2026-11-27";
const FORMS_BLIND_TOTAL = 11;
const SETS_V2_BLIND_DECK_ID = "discover-blind-40-v2-2026-11-23";
const SETS_V2_BLIND_TOTAL = 40;

function extractJudgmentRows(res: unknown): JudgmentRowLike[] | null {
  if (Array.isArray(res)) return res as JudgmentRowLike[];
  if (res && typeof res === "object") {
    const rec = res as Record<string, unknown>;
    if (Array.isArray(rec.judgments)) return rec.judgments as JudgmentRowLike[];
    if (Array.isArray(rec.rows)) return rec.rows as JudgmentRowLike[];
    if (Array.isArray(rec.items)) return rec.items as JudgmentRowLike[];
  }
  return null;
}

function tallyCountForGrader(tally: readonly TallyEntry[] | undefined, graderName: string): number {
  if (!Array.isArray(tally) || !graderName.trim()) return 0;
  const target = graderName.trim().toLowerCase();
  const entry = tally.find((t) => (t.grader || "").trim().toLowerCase() === target);
  return entry && typeof entry.today === "number" ? entry.today : 0;
}

async function probeMorningRoutine(secret: string, graderName: string): Promise<OtherGradingRow | null> {
  const raw = await adminFetchJSON<GradeDeck>("/api/admin/ranking/grade-deck", secret).catch((err) => {
    if (isNotReadyOrNotFoundError(err)) return null;
    throw err;
  });
  if (!raw || !Array.isArray(raw.items)) return null;
  if (!isCapturedTodayPt(raw.captured_at)) return null;
  const drawn = drawnOnly(raw);
  if (drawn.items.length === 0) return null;
  let done = typeof raw.already_graded === "number" ? raw.already_graded : 0;
  if (done === 0 && raw.slate_id && graderName.trim()) {
    try {
      const g = await adminFetchJSON<{ tally?: TallyEntry[] }>(
        `/api/admin/ranking/grades?slate_id=${encodeURIComponent(raw.slate_id)}&days=2`,
        secret,
      );
      done = tallyCountForGrader(g?.tally, graderName);
    } catch (err) {
      if (!isNotReadyOrNotFoundError(err)) throw err;
      done = 0;
    }
  }
  const remaining = Math.max(0, drawn.items.length - done);
  return formatProgressRow({
    id: "morning",
    title: "Morning card grade",
    description: "Discover's top ten cards",
    href: "/grade?morning=1",
    remaining,
  });
}

async function probePair(secret: string, graderName: string): Promise<OtherGradingRow | null> {
  const deck = await adminFetchJSON<PairDeck>("/api/admin/ranking/pair", secret).catch((err) => {
    if (isNotReadyOrNotFoundError(err)) return null;
    throw err;
  });
  if (!deck) return null;
  if (!Array.isArray(deck.left) || !Array.isArray(deck.right)) {
    throw new Error("Unexpected /api/admin/ranking/pair payload");
  }
  if (deck.left.length === 0 || deck.right.length === 0) return null;
  if (!isCapturedTodayPt(deck.captured_at)) return null;
  const picksRes = await adminFetchJSON<{ picks?: PairPickRow[] }>(
    `/api/admin/ranking/pair-picks?slate_id=${encodeURIComponent(deck.slate_id)}&days=7`,
    secret,
  );
  if (!picksRes || !Array.isArray(picksRes.picks)) {
    throw new Error("Unexpected /api/admin/ranking/pair-picks payload");
  }
  const targetGrader = graderName.trim().toLowerCase();
  const alreadyPicked = picksRes.picks.some(
    (p) =>
      p.pair === deck.pair &&
      (!targetGrader || (p.grader || "").trim().toLowerCase() === targetGrader),
  );
  return formatProgressRow({
    id: "pair",
    title: "Side-by-side pairs",
    description: "Pick the better morning first ten",
    href: "/grade/pair",
    remaining: alreadyPicked ? 0 : 1,
  });
}

async function probeGroupings(secret: string, graderName: string): Promise<OtherGradingRow | null> {
  const deck = await adminFetchJSON<GroupingGradeDeck>("/api/admin/ranking/grouping-deck", secret).catch((err) => {
    if (isNotReadyOrNotFoundError(err)) return null;
    throw err;
  });
  if (!deck || !Array.isArray(deck.items) || deck.items.length === 0) return null;
  let done = 0;
  if (deck.slate_id && graderName.trim()) {
    try {
      const g = await adminFetchJSON<{ tally?: TallyEntry[] }>(
        `/api/admin/ranking/grouping-grades?slate_id=${encodeURIComponent(deck.slate_id)}&days=30`,
        secret,
      );
      done = tallyCountForGrader(g?.tally, graderName);
    } catch (err) {
      if (!isNotReadyOrNotFoundError(err)) throw err;
      done = 0;
    }
  }
  const remaining = Math.max(0, deck.items.length - done);
  return formatProgressRow({
    id: "groupings",
    title: "Groupings",
    description: "Proposed cards beside best single member",
    href: "/grade/groupings",
    remaining,
  });
}

async function probeContainersV2(secret: string, graderName: string): Promise<OtherGradingRow | null> {
  const [previewRes, judgmentsRaw] = await Promise.all([
    adminFetchJSON<{
      status?: string;
      deck_id?: string | null;
      pages?: KitContainerPageSpec[];
    }>("/api/containers/preview/kit-pages", secret).catch((err) => {
      if (isNotReadyOrNotFoundError(err)) return null;
      throw err;
    }),
    adminFetchJSON<unknown>(
      `/api/admin/ranking-judgments?surface=${CONTAINERS_V2_SURFACE}&limit=100`,
      secret,
    ).catch((err) => {
      if (isNotReadyOrNotFoundError(err)) return [];
      throw err;
    }),
  ]);
  const pages = Array.isArray(previewRes?.pages) ? previewRes.pages : [];
  if (!previewRes || (previewRes.status && previewRes.status !== "ready") || pages.length === 0) {
    return null;
  }
  const rows = extractJudgmentRows(judgmentsRaw) ?? [];
  const restored = restoreContainerV2Grades(rows as SavedContainerV2JudgmentRow[], {
    deckId: previewRes?.deck_id ?? null,
    pages,
    reviewer: graderName.trim() || null,
  });
  const remaining = Math.max(0, pages.length - Object.keys(restored).length);
  return formatProgressRow({
    id: "containers-v2",
    title: "Collections v2",
    description: "Collection pages in the kit layout",
    href: "/grade/containers-v2",
    remaining,
  });
}

async function probeStaticBlindDeck({
  id,
  title,
  description,
  href,
  surface,
  deckId,
  total,
  secret,
  limit = 100,
}: {
  id: string;
  title: string;
  description: string;
  href: string;
  surface: string;
  deckId: string;
  total: number;
  secret: string;
  limit?: number;
}): Promise<OtherGradingRow | null> {
  if (total <= 0) return null;
  const raw = await adminFetchJSON<unknown>(
    `/api/admin/ranking-judgments?surface=${encodeURIComponent(surface)}&limit=${limit}`,
    secret,
  );
  const rows = extractJudgmentRows(raw);
  if (!rows) {
    throw new Error(`Unexpected judgments payload for ${surface}`);
  }
  const gradedIds = new Set<string>();
  for (const r of rows) {
    const rowDeck = r.label_metadata?.deck_id;
    if ((!rowDeck || rowDeck === deckId) && r.market_name) {
      gradedIds.add(r.market_name);
    }
  }
  const remaining = Math.max(0, total - gradedIds.size);
  return formatProgressRow({
    id,
    title,
    description,
    href,
    remaining,
  });
}

async function probeFormsDeck(secret: string): Promise<OtherGradingRow | null> {
  if (FORMS_BLIND_TOTAL <= 0) return null;
  const raw = await adminFetchJSON<unknown>(
    `/api/admin/ranking-judgments?surface=grade_forms_deck&limit=20`,
    secret,
  );
  const rows = extractJudgmentRows(raw);
  if (!rows) {
    throw new Error("Unexpected judgments payload for grade_forms_deck");
  }
  let maxSorted = 0;
  for (const r of rows) {
    if (!isPostFixFormsJudgmentRow(r, null, FORMS_BLIND_DECK_ID)) continue;
    const piles = r.label_metadata?.piles ?? [];
    const ids = new Set<string>();
    for (const p of piles) {
      if (Array.isArray(p?.item_ids)) {
        for (const item of p.item_ids) {
          if (typeof item === "string") ids.add(item);
        }
      }
    }
    maxSorted = Math.max(maxSorted, ids.size);
  }
  const remaining = Math.max(0, FORMS_BLIND_TOTAL - maxSorted);
  return formatProgressRow({
    id: "forms",
    title: "Forms pile sort",
    description: "Visual forms pile sort",
    href: "/grade/forms",
    remaining,
  });
}

async function probeGameNuggets(secret: string, graderName: string): Promise<OtherGradingRow | null> {
  const cleanGrader = graderName.trim();
  const init = cleanGrader
    ? { headers: { "X-Grader-Name": encodeURIComponent(cleanGrader) } }
    : undefined;
  const deck = await adminFetchJSON<GameNuggetsDeckResponse>(
    "/api/admin/ranking/game-nuggets/deck?limit=20",
    secret,
    init,
  ).catch((err) => {
    if (isNotReadyOrNotFoundError(err)) return null;
    throw err;
  });
  if (!deck || !Array.isArray(deck.games) || deck.games.length === 0) return null;
  let totalCount = 0;
  let remaining = 0;
  let hasUnknownCount = false;
  for (const g of deck.games) {
    if (typeof g.nugget_count === "number") {
      totalCount += g.nugget_count;
      const done = typeof g.graded_count === "number" ? g.graded_count : 0;
      remaining += Math.max(0, g.nugget_count - done);
    } else {
      hasUnknownCount = true;
    }
  }
  if (totalCount === 0 && hasUnknownCount) {
    remaining = (deck.summary?.graded_count ?? 0) === 0 ? deck.games.length : 0;
    totalCount = deck.games.length;
  }
  if (totalCount === 0) return null;
  return formatProgressRow({
    id: "game-nuggets",
    title: "Game nuggets",
    description: "Facts beneath live game charts",
    href: "/grade/game-nuggets",
    remaining,
  });
}

async function probeScout(secret: string): Promise<OtherGradingRow | null> {
  const deck = await adminFetchJSON<ScoutMorningDeckResponse>(
    "/api/admin/ranking/scout-deck",
    secret,
  ).catch((err) => {
    if (isNotReadyOrNotFoundError(err)) return null;
    throw err;
  });
  if (!deck || deck.status !== "ready" || !Array.isArray(deck.items) || deck.items.length === 0) {
    return null;
  }
  const judgmentsRaw = await adminFetchJSON<unknown>(
    `/api/admin/ranking-judgments?surface=${SCOUT_DECK_DEFAULT_SURFACE}&limit=100`,
    secret,
  ).catch((err) => {
    if (isNotReadyOrNotFoundError(err)) return [];
    throw err;
  });
  const rows = extractJudgmentRows(judgmentsRaw) ?? [];
  const itemIds = new Set(deck.items.map((it) => it.item_id));
  const gradedIds = new Set<string>();
  for (const r of rows) {
    const rowDate = r.label_metadata?.deck_date;
    if (r.market_name && itemIds.has(r.market_name) && (!rowDate || rowDate === deck.deck_date)) {
      gradedIds.add(r.market_name);
    }
  }
  const remaining = Math.max(0, deck.items.length - gradedIds.size);
  return formatProgressRow({
    id: "scout",
    title: "Scout",
    description: "Morning blind theme check",
    href: "/grade/scout",
    remaining,
  });
}

async function probeScreens(secret: string, graderName: string): Promise<OtherGradingRow | null> {
  const week = await adminFetchJSON<ScreenWeek>("/api/admin/ranking/screens", secret).catch((err) => {
    if (isNotReadyOrNotFoundError(err)) return null;
    throw err;
  });
  if (!week) return null;
  if (!Array.isArray(week.screens)) {
    throw new Error("Unexpected /api/admin/ranking/screens payload");
  }
  if (week.screens.length === 0) return null;
  const gradesRes = await adminFetchJSON<{ screens?: ScreenGradesRow[] }>(
    `/api/admin/ranking/screen-grades?week=${encodeURIComponent(week.week)}`,
    secret,
  );
  if (!gradesRes || !Array.isArray(gradesRes.screens)) {
    throw new Error("Unexpected /api/admin/ranking/screen-grades payload");
  }
  const targetGrader = graderName.trim().toLowerCase();
  let remaining = 0;
  for (const s of gradesRes.screens) {
    const keys = Object.keys(s.grades ?? {});
    const doneByGrader = targetGrader
      ? keys.some((k) => k.trim().toLowerCase() === targetGrader)
      : keys.length > 0;
    if (!doneByGrader) remaining += 1;
  }
  return formatProgressRow({
    id: "screens",
    title: "Screens",
    description: "Weekly phone screen feel check",
    href: "/grade/screens",
    remaining,
  });
}

async function probeSizePairs(secret: string, graderName: string): Promise<OtherGradingRow | null> {
  const deck = await adminFetchJSON<SizePairsDeck>(
    "/api/admin/ranking/size-pairs",
    secret,
    sizePairsInit(graderName || null),
  ).catch((err) => {
    if (isNotReadyOrNotFoundError(err)) return null;
    throw err;
  });
  if (!deck || typeof deck.total_pairs !== "number" || deck.total_pairs <= 0) return null;
  const done = Array.isArray(deck.graded_ids) ? deck.graded_ids.length : 0;
  const remaining = Math.max(0, deck.total_pairs - done);
  return formatProgressRow({
    id: "size-pairs",
    title: "Size pairs",
    description: "Pick the bigger game, team, or market",
    href: "/grade/size-pairs",
    remaining,
  });
}

/**
 * Call 373 item 2: load inbox rows for every admin grading screen that currently
 * has work waiting. Helper accounts (`labeler`) never probe or see these rows.
 */
export async function loadWaitingAdminGradingRows(
  secret: string,
  accessLevel: AdminAccessLevel | null | undefined,
  graderName: string,
  timeoutMs: number = OTHER_GRADING_PROBE_TIMEOUT_MS,
): Promise<OtherGradingLoadResult> {
  if (!secret || (accessLevel !== "admin" && accessLevel !== "owner")) {
    return { rows: [], failedCount: 0 };
  }
  return allSettledWithinDeadline(
    [
      { promise: probeMorningRoutine(secret, graderName) },
      { promise: probePair(secret, graderName) },
      { promise: probeGroupings(secret, graderName) },
      { promise: probeScout(secret) },
      {
        promise: probeStaticBlindDeck({
          id: "sets-v2",
          title: "Sets blind 40",
          description: "Forty Discover cards blind check",
          href: "/grade/sets-v2",
          surface: "grade_sets_v2_deck",
          deckId: SETS_V2_BLIND_DECK_ID,
          total: SETS_V2_BLIND_TOTAL,
          secret,
        }),
      },
      { promise: probeSizePairs(secret, graderName) },
      { promise: probeContainersV2(secret, graderName), countFailures: false },
      {
        promise: probeStaticBlindDeck({
          id: "containers",
          title: "Collections blind 20",
          description: "Collection pairs check",
          href: "/grade/containers",
          surface: "grade_containers_deck",
          deckId: CONTAINERS_BLIND_DECK_ID,
          total: CONTAINERS_BLIND_TOTAL,
          secret,
        }),
        countFailures: false,
      },
      { promise: probeFormsDeck(secret), countFailures: false },
      { promise: probeGameNuggets(secret, graderName), countFailures: false },
      { promise: probeScreens(secret, graderName), countFailures: false },
    ],
    timeoutMs,
  );
}
