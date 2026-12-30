/**
 * #16555 — opt-in gate, anti-regurgitation check, and live-order freshness
 * verification for 2-sentence plain-English collection explanations on Discover
 * cards and collection pages.
 *
 * Mirrors the server checks in `backend/app/utils/comparison_caption.py` and
 * `backend/app/utils/collection_explanation_cache.py`.
 */
import { FUTURES_STALE_AFTER_MS } from "@/lib/sourceAge";
import { renderedPercent } from "@/lib/renderedPercent";

export const COLLECTION_EXPLANATION_MAX_FACT_AGE_MS = 7 * 24 * 60 * 60 * 1000;

const LIVE_STATUSES = new Set(["", "open", "active", "scheduled", "live", "in_progress"]);

const DIGIT_OR_PERCENT_RE = /[\d%]/;
const SPELLED_NUMBER_WORD =
  "(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|" +
  "thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|" +
  "thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)";
const SPELLED_NUMBER_RE = new RegExp(
  `\\b${SPELLED_NUMBER_WORD}(?:[-\\s]+${SPELLED_NUMBER_WORD})*\\s+(?:percent|pct|percentage\\s+points?|points?)\\b`,
  "i",
);
const NUMBER_TALK_RE =
  /\b(?:percent|percentage\s+points?|pct|pts?\s+(?:ahead|behind|higher|lower|up|down)|points?\s+(?:ahead|behind|higher|lower|above|below|apart))\b/i;
const RANK_ONLY_WORD_RE =
  /\b(?:leads?|leading|ahead|behind|trails?|trailing|first|second|third|fourth|fifth|last|top|bottom|ranks?|ranked|ranking|higher|lower|above|below)\b/i;
const EXPLANATORY_REASON_RE =
  /\b(?:only\s+one|can\s+win|more\s+than\s+half|less\s+than\s+half|nearly\s+all|very\s+little|clears?|stays?\s+under|early\s+date|later\s+one|latest\s+date|earliest|bigger\s+share|smaller\s+share|games?\s+so\s+far|records?|matches?\s+their|because|since|means?|covers?|includes?|every\s+(?:lower|higher|earlier)|leaves?|put\s+together|exclusive|mutually|same\s+time|deadline|threshold|won\s+a|schedule|streak|division|nomination|votes?|margin|outperforms?)\b/i;

export interface FeedCollectionExplanationOrder {
  leaders: readonly (string | number)[];
  last: readonly (string | number)[];
  only?: readonly (string | number)[] | null;
  holds_over?: number | null;
  /** Discover field captions bind every displayed outcome, including the tail. */
  readings?: unknown;
  facts_as_of?: string | null;
}

export interface FeedCollectionExplanation {
  commentary: string;
  no_number_verified: boolean;
  figures?: readonly unknown[];
  order?: FeedCollectionExplanationOrder | null;
  facts_as_of?: string | null;
}

export function isDiscoverCollectionExplanationsEnabled(): boolean {
  return process.env.NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS === "true";
}

/**
 * Returns true if commentary leaks raw/spelled-out numbers or merely restates
 * rank order without giving a structural or factual reason.
 */
export function explanationRepeatsCardNumbers(commentary: string | null | undefined): boolean {
  const text = String(commentary ?? "").replace(/\s+/g, " ").trim();
  if (!text) return true;
  if (DIGIT_OR_PERCENT_RE.test(text)) return true;
  if (SPELLED_NUMBER_RE.test(text) || NUMBER_TALK_RE.test(text)) return true;
  if (RANK_ONLY_WORD_RE.test(text) && !EXPLANATORY_REASON_RE.test(text)) return true;
  return false;
}

interface LiveRow {
  id: string;
  shown: number;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function extractRowId(row: Record<string, unknown>): string {
  for (const key of ["outcome_id", "market_id", "event_id", "id"] as const) {
    const val = row[key];
    if (val != null && String(val).trim() !== "") return String(val).trim();
  }
  return "";
}

function extractShownPercent(row: Record<string, unknown>): number | null {
  if (typeof row.rendered_percent === "number" && Number.isInteger(row.rendered_percent)) {
    return row.rendered_percent;
  }
  if (typeof row.probability === "number" && Number.isFinite(row.probability)) {
    return renderedPercent(row.probability);
  }
  return null;
}

function rowHasResult(row: Record<string, unknown>): boolean {
  const card = asRecord(row.card);
  const sourceMark = asRecord(row.source_mark);
  const statusA = String(row.status ?? "").trim().toLowerCase();
  const statusB = String(card?.status ?? "").trim().toLowerCase();
  return Boolean(
    row.is_winner ||
      row.resolution_source ||
      row.is_settled ||
      row.settled ||
      sourceMark?.state === "settled" ||
      !LIVE_STATUSES.has(statusA) ||
      !LIVE_STATUSES.has(statusB),
  );
}

// A card timestamp can be a fallback. Never use it to overrule an
// explicit missing or older observation on a contributing quote.
function freshReading(value: unknown, now: number): boolean {
  if (typeof value !== "string" || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(value)) return false;
  const age = now - Date.parse(value);
  return age >= 0 && age < FUTURES_STALE_AFTER_MS;
}

// Compare the displayed bars and the accepted quotes against the same snapshot.
function matchesReadings(snapshot: unknown, rows: readonly unknown[], nowMs: number): boolean {
  if (!Array.isArray(snapshot) || snapshot.length !== rows.length ||
      rows.length < 3 || rows.length > 8 || !Number.isFinite(nowMs)) return false;
  const remaining = new Map<number, Record<string, unknown>>();
  for (const raw of snapshot) {
    const saved = asRecord(raw);
    const id = saved?.outcome_id;
    if (!saved || typeof id !== "number" || !Number.isSafeInteger(id) || id <= 0 ||
        remaining.has(id)) return false;
    remaining.set(id, saved);
  }
  for (const raw of rows) {
    const row = asRecord(raw);
    const id = row?.outcome_id;
    const saved = typeof id === "number" ? remaining.get(id) : undefined;
    if (!saved || !row || typeof id !== "number" || rowHasResult(row) ||
        row.is_out || row.field_price_coverage_incomplete || row.event_id != null ||
        row.market_id !== saved.market_id || (row.label ?? row.name) !== saved.label ||
        row.secondary_probability != null) return false;
    remaining.delete(id);
    const p = row.probability;
    const shown = typeof p === "number" ? renderedPercent(p) : null;
    if (shown == null || shown <= 0 || shown >= 100 || shown !== saved.shown ||
        (row.rendered_percent != null && row.rendered_percent !== shown) ||
        (row.unfloored_percent != null && row.unfloored_percent !== shown)) return false;
    const stamp = row.observed_at;
    if (stamp !== saved.observed_at || !freshReading(stamp, nowMs)) return false;
    const mark = asRecord(row.source_mark);
    if (mark?.state === "single" && (
        !Array.isArray(mark.sources) || mark.sources.length !== 1 ||
        asRecord(mark.sources[0])?.observed_at !== stamp ||
        (mark.market_id != null && mark.market_id !== row.market_id) ||
        (mark.outcome_id != null && mark.outcome_id !== id))) return false;
    if (row.source_mark != null && (!mark || !["single", "blend"].includes(String(mark.state)) ||
        !Array.isArray(mark.sources) || !mark.sources.length ||
        !mark.sources.every(s => freshReading(asRecord(s)?.observed_at, nowMs)))) return false;
  }
  return remaining.size === 0;
}

function toLiveRows(rows: readonly unknown[]): LiveRow[] {
  const live: LiveRow[] = [];
  for (const raw of rows) {
    const row = asRecord(raw);
    if (!row || rowHasResult(row)) continue;
    const id = extractRowId(row);
    const shown = extractShownPercent(row);
    if (id && shown !== null) {
      live.push({ id, shown });
    }
  }
  return live;
}

function parentSettlementOverlay(parent: Record<string, unknown>): Record<string, unknown> {
  const overlay: Record<string, unknown> = {};
  if (parent.status != null && !LIVE_STATUSES.has(String(parent.status).trim().toLowerCase())) {
    overlay.status = parent.status;
  }
  if (parent.is_settled) overlay.is_settled = parent.is_settled;
  if (parent.settled) overlay.settled = parent.settled;
  if (parent.resolution_source) overlay.resolution_source = parent.resolution_source;
  const sourceMark = asRecord(parent.source_mark);
  if (sourceMark?.state === "settled") overlay.source_mark = sourceMark;
  return overlay;
}

function boundFieldRows(contractRows: readonly unknown[], liveItems: readonly unknown[]): unknown[] {
  const marketId = asRecord(contractRows[0])?.market_id;
  // No partial overlay: a different parent or an empty field must never
  // quietly fall back to the original contract rows.
  if (liveItems.length !== 1) return [];
  const item = asRecord(liveItems[0]);
  const data = asRecord(item?.data);
  const outcomes = data?.top_outcomes ?? data?.outcomes;
  if (!item || item.type !== "futures" || !data || data.id !== marketId ||
      (item.id != null && item.id !== marketId) || rowHasResult(data) ||
      data.status !== "open" || data.mutually_exclusive === false ||
      data.field_price_coverage_incomplete || !Array.isArray(outcomes) ||
      data.outcome_count !== contractRows.length) return [];
  const rows: Record<string, unknown>[] = [];
  for (const raw of outcomes) {
    const outcome = asRecord(raw);
    if (!outcome || (outcome.market_id != null && outcome.market_id !== marketId) ||
        (outcome.id != null && outcome.outcome_id != null && outcome.id !== outcome.outcome_id)) return [];
    rows.push({ ...outcome, market_id: marketId, outcome_id: outcome.id ?? outcome.outcome_id });
  }
  if (rows.length === contractRows.length) return rows;

  // Ordinary feed leaves print three leaders. Require the complete priced
  // distribution and verify the overlap before accepting any tail members.
  const card = asRecord(data.discover_card);
  const board = card?.distribution_outcomes;
  if (rows.length !== 3 || contractRows.length <= 3 || !Array.isArray(board) ||
      board.length !== contractRows.length || card?.remaining_outcome_count !== 0 ||
      card.field_is_a_race !== true) return [];
  for (const [i, raw] of board.entries()) {
    const leg = asRecord(raw);
    const mark = asRecord(leg?.source_mark);
    if (!leg || rowHasResult(leg) || leg.is_out || mark?.state !== "single" ||
        mark.market_id !== marketId || !Array.isArray(mark.sources) || mark.sources.length !== 1) return [];
    const stamp = asRecord(mark.sources[0])?.observed_at;
    if ((leg.market_id != null && leg.market_id !== marketId) ||
        (leg.outcome_id != null && leg.outcome_id !== mark.outcome_id) ||
        (leg.id != null && leg.id !== mark.outcome_id) ||
        (leg.observed_at != null && leg.observed_at !== stamp)) return [];
    if (i < 3) {
      const top = rows[i];
      if (top.outcome_id !== mark.outcome_id || top.observed_at !== stamp ||
          top.name !== leg.label || top.probability !== leg.probability ||
          extractShownPercent(top) !== extractShownPercent(leg)) return [];
    } else {
      rows.push({ ...leg, market_id: marketId, outcome_id: mark.outcome_id, observed_at: stamp });
    }
  }
  return rows;
}

/**
 * Overlay accepted live quotes from `bundle.items` (updated by `projectPriceGroups`)
 * onto static roundup / machinery contract rows before checking freshness.
 */
export function mergeLiveItemsIntoExplanationRows(
  contractRows: readonly unknown[],
  liveItems?: readonly unknown[],
  boundField = false,
): unknown[] {
  if (boundField && liveItems != null) return boundFieldRows(contractRows, liveItems);
  if (!Array.isArray(liveItems) || liveItems.length === 0) return [...contractRows];
  const outcomeById = new Map<string, Record<string, unknown>>();
  const marketById = new Map<string, Record<string, unknown>>();
  const eventById = new Map<string, Record<string, unknown>>();
  const fieldMarkets = new Map<
    string,
    { canonicalKey: string; rows: Record<string, unknown>[] }
  >();
  const uniqueFieldKeys = new Set<string>();

  for (const rawItem of liveItems) {
    const item = asRecord(rawItem);
    if (!item) continue;
    const data = asRecord(item.data);
    if (!data) continue;
    const type = String(item.type ?? "").trim().toLowerCase();
    const itemId = item.id != null ? String(item.id).trim() : "";
    const dataId = data.id != null ? String(data.id).trim() : "";
    const parentSettlement = parentSettlementOverlay(data);

    if (type === "event") {
      if (itemId) eventById.set(itemId, data);
      if (dataId) eventById.set(dataId, data);
    } else if (type === "futures" || type === "market") {
      if (itemId) marketById.set(itemId, data);
      if (dataId) marketById.set(dataId, data);
    }

    const chosenList = Array.isArray(data.top_outcomes)
      ? data.top_outcomes
      : Array.isArray(data.outcomes)
        ? data.outcomes
        : null;
    const marketKey = itemId || dataId;
    if (
      chosenList !== null &&
      marketKey &&
      (chosenList.length > 0 || data.field_price_coverage_incomplete === true)
    ) {
      const normalizedRows: Record<string, unknown>[] = [];
      for (const rawOutcome of chosenList) {
        const outcome = asRecord(rawOutcome);
        if (!outcome) continue;
        const oid = outcome.id ?? outcome.outcome_id;
        if (oid == null || String(oid).trim() === "") continue;
        normalizedRows.push({
          ...outcome,
          outcome_id: oid,
          market_id: item.id ?? data.id,
          ...parentSettlement,
        });
      }
      const entry = { canonicalKey: marketKey, rows: normalizedRows };
      uniqueFieldKeys.add(marketKey);
      if (itemId) fieldMarkets.set(itemId, entry);
      if (dataId) fieldMarkets.set(dataId, entry);
    }

    for (const listKey of ["top_outcomes", "outcomes"] as const) {
      const list = data[listKey];
      if (!Array.isArray(list)) continue;
      for (const rawOutcome of list) {
        const outcome = asRecord(rawOutcome);
        if (!outcome) continue;
        const oid = outcome.id ?? outcome.outcome_id;
        if (oid == null || String(oid).trim() === "") continue;
        outcomeById.set(String(oid).trim(), {
          ...outcome,
          ...parentSettlement,
        });
      }
    }
  }

  const singleFieldKey =
    uniqueFieldKeys.size === 1 ? [...uniqueFieldKeys][0] : null;
  const emittedFieldMarkets = new Set<string>();
  const result: unknown[] = [];

  for (const rawRow of contractRows) {
    const row = asRecord(rawRow);
    if (!row) {
      result.push(rawRow);
      continue;
    }
    const oid = row.outcome_id != null ? String(row.outcome_id).trim() : "";
    const mid = row.market_id != null ? String(row.market_id).trim() : "";
    const eid = row.event_id != null ? String(row.event_id).trim() : "";

    // For a field market whose live payload supplies refreshed top_outcomes
    // (or explicitly withdraws coverage), replace that market's static outcome
    // rows with the live outcome list so a dropped former leader cannot linger
    // with its stale contract percent.
    if (oid !== "") {
      const fieldEntry =
        (mid ? fieldMarkets.get(mid) : undefined) ??
        (!mid && singleFieldKey ? fieldMarkets.get(singleFieldKey) : undefined);
      if (fieldEntry) {
        if (!emittedFieldMarkets.has(fieldEntry.canonicalKey)) {
          emittedFieldMarkets.add(fieldEntry.canonicalKey);
          for (const liveFieldRow of fieldEntry.rows) {
            result.push(liveFieldRow);
          }
        }
        continue;
      }
    }

    const liveOutcome = oid ? outcomeById.get(oid) : undefined;
    const liveMarket = mid ? marketById.get(mid) : undefined;
    const liveEvent = eid ? eventById.get(eid) : undefined;
    const primary = liveOutcome ?? liveMarket ?? liveEvent;
    if (!primary) {
      result.push(rawRow);
      continue;
    }

    const merged: Record<string, unknown> = {
      ...row,
      ...primary,
      ...(liveMarket ? parentSettlementOverlay(liveMarket) : {}),
      ...(liveEvent ? parentSettlementOverlay(liveEvent) : {}),
    };
    // Preserve contract identity keys when live payload uses generic `id`.
    if (row.outcome_id != null) merged.outcome_id = row.outcome_id;
    if (row.market_id != null) merged.market_id = row.market_id;
    if (row.event_id != null) merged.event_id = row.event_id;
    // Never let a stale contract rendered_percent mask a newer live probability.
    if (primary.rendered_percent === undefined && typeof primary.probability === "number") {
      delete merged.rendered_percent;
    }
    result.push(merged);
  }

  return result;
}

function toIdList(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null;
  return value.map((item) => String(item));
}

/**
 * Client-side mirror of `backend/app/utils/comparison_caption.py:why_hidden`.
 * Returns `false` if the explanation is unreadable, aged past 7 days, or no
 * longer matches the live rows on screen.
 */
export function isComparisonOrderStillTrue(
  order: FeedCollectionExplanationOrder | null | undefined,
  rows: readonly unknown[],
  nowMs: number = Date.now(),
  factsAsOfOverride?: string | null,
): boolean {
  if (!order || typeof order !== "object") return false;
  if ("readings" in order && !matchesReadings(order.readings, rows, nowMs)) return false;
  const leaders = toIdList(order.leaders);
  const last = toIdList(order.last);
  const only = order.only == null ? [] : toIdList(order.only);
  const holdsOver = order.holds_over;

  if (!leaders || leaders.length === 0 || !last || only === null) return false;
  if (holdsOver != null && (typeof holdsOver !== "number" || !Number.isInteger(holdsOver))) {
    return false;
  }

  const factsAsOf = order.facts_as_of ?? factsAsOfOverride ?? null;
  if (factsAsOf != null) {
    const asOfMs = Date.parse(String(factsAsOf));
    if (!Number.isFinite(asOfMs)) return false;
    const ageMs = nowMs - asOfMs;
    if (ageMs < 0 || ageMs > COLLECTION_EXPLANATION_MAX_FACT_AGE_MS) return false;
  }

  const live = toLiveRows(rows);
  const shown = new Map<string, number>();
  for (const row of live) {
    if (shown.has(row.id)) return false;
    shown.set(row.id, row.shown);
  }

  for (const id of leaders) {
    if (!shown.has(id)) return false;
  }
  for (const id of last) {
    if (!shown.has(id)) return false;
  }
  if (only.length > 0) {
    const allowed = new Set(only);
    for (const id of shown.keys()) {
      if (!allowed.has(id)) return false;
    }
  }

  const leaderSet = new Set(leaders);
  const top = leaders.map((id) => shown.get(id) as number);
  const underTop: number[] = [];
  for (const [id, pct] of shown.entries()) {
    if (!leaderSet.has(id)) underTop.push(pct);
  }
  const steps = underTop.length > 0 ? [...top, Math.max(...underTop)] : top;
  for (let i = 0; i < steps.length - 1; i++) {
    if (steps[i] <= steps[i + 1]) return false;
  }

  if (last.length > 0) {
    const lastSet = new Set(last);
    const bottom = last.map((id) => shown.get(id) as number);
    const overBottom: number[] = [];
    for (const [id, pct] of shown.entries()) {
      if (!lastSet.has(id)) overBottom.push(pct);
    }
    if (overBottom.length > 0 && Math.min(...overBottom) <= Math.max(...bottom)) {
      return false;
    }
  }

  if (holdsOver == null) return true;
  const topSum = top.reduce((acc, v) => acc + v, 0);
  const restSum = underTop.reduce((acc, v) => acc + v, 0);
  return topSum > holdsOver && restSum < 100 - holdsOver;
}

/**
 * Admit a Discover card collection explanation only when opted in, server-marked
 * verified, free of number/rank regurgitation, and still true of `rows`.
 */
export function admitDiscoverCollectionExplanation(
  caption: FeedCollectionExplanation | null | undefined,
  rows: readonly unknown[],
  opts?: { enabled?: boolean; nowMs?: number; displayed?: readonly unknown[] },
): string | null {
  const enabled = opts?.enabled ?? isDiscoverCollectionExplanationsEnabled();
  if (!enabled) return null;
  if (!caption || typeof caption !== "object") return null;
  if (caption.no_number_verified !== true) return null;
  const commentary = typeof caption.commentary === "string" ? caption.commentary.trim() : "";
  if (!commentary) return null;
  if (explanationRepeatsCardNumbers(commentary)) return null;
  // Only a surface that supplies its actual bars may show a field explanation.
  if (caption.order && typeof caption.order === "object" && "readings" in caption.order &&
      (!opts?.displayed || !matchesReadings(caption.order.readings, opts.displayed, opts.nowMs ?? Date.now()))) {
    return null;
  }
  if (
    caption.order &&
    !isComparisonOrderStillTrue(caption.order, rows, opts?.nowMs ?? Date.now(), caption.facts_as_of)
  ) {
    return null;
  }
  return commentary;
}
