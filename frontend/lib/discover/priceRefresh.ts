import type { FeedBundleData, FeedEventData, FeedFuturesData, FeedItem } from '../types';
import type { DiscoverGroupedItem } from '../../components/discover/types';
import { ATLAS_STATE_COPY } from '../../components/atlas/atlasStateCopy';
import { compareFoldRevision, parseFoldRevision } from '../foldRevision';
import { isFinishedStatus } from '../eventState';

export interface DiscoverPriceCards {
  items: FeedItem[];
  dispositions: Record<string, 'updated' | 'withheld' | 'missing' | 'unresolved' | 'refused'>;
  built_at: number;
}
type EventQuote = FeedEventData & { blend_fold_revision?: unknown; hero_probability_observed_at?: string | null;
  hero_probability_source?: string | null; hero_probability_away?: number | null;
  away_rendered_percent?: number | null; home_rendered_percent?: number | null };
type MarketQuote = Omit<FeedFuturesData, 'top_outcomes'> & {
  outcome_observed_at?: Record<string, string | null>;
  external_id?: string | null;
  group_type?: string | null;
  discover_card?: unknown;
  threshold_points?: unknown;
  top_outcomes: (FeedFuturesData['top_outcomes'][number] & { price_observed_at?: string | null })[];
};
interface MarketFence { clocks: Record<string, string | null>; withdrawn: string[] }
export type PriceBook = Map<string, {
  item: FeedItem;
  builtAt: number;
  marketFence?: MarketFence;
  baseItem?: FeedItem;
  withheldByError?: boolean;
}>;
const heldCoverageNotice = Symbol('heldCoverageNotice');
export const ABSENT_WITHHOLD_DISPOSITIONS = new Set<string>([
  'withheld',
  'refused',
  'unresolved',
  'missing',
]);
export const PRICE_WINDOW_AHEAD_LIMIT = 50;

export function isHeldFieldCoverageNotice(item: FeedItem): boolean {
  return (item as FeedItem & { [heldCoverageNotice]?: boolean })[heldCoverageNotice] === true;
}

export function priceKey(item: FeedItem): string | null {
  return item.type === 'event' || item.type === 'futures' ? `${item.type}-${(item.data as { id: number }).id}` : null;
}
export function priceLeaves(items: FeedItem[]): FeedItem[] {
  return items.flatMap(item => item.type === 'bundle' ? priceLeaves((item.data as FeedBundleData).items) : priceKey(item) ? [item] : []);
}
export function groupedLeaves(groups: DiscoverGroupedItem[]): FeedItem[] {
  const seen = new Set<string>();
  return priceLeaves(groups.flatMap(group => group.type === 'single' ? (group.item ? [group.item] : []) : group.items ?? []))
    .filter(item => { const key = priceKey(item)!; if (seen.has(key)) return false; seen.add(key); return true; });
}
export function marketResolved(data: FeedFuturesData): boolean {
  return data.resolved === true || !!data.winner?.trim() || ['resolved', 'closed', 'settled', 'finalized', 'final'].includes(data.status);
}

// Date.parse truncates sub-millisecond stamps. Preserve the stored fractional
// component so one outcome's newer microsecond cannot hide another's rollback.
function clock(raw: string | null | undefined): { seconds: number; fraction: string } | null {
  if (!raw) return null;
  const match = raw.match(/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)$/);
  if (!match) return null;
  const seconds = Date.parse(match[1] + match[3]);
  return Number.isFinite(seconds) ? { seconds, fraction: (match[2] ?? '').padEnd(9, '0').slice(0, 9) } : null;
}
function orderClock(next: ReturnType<typeof clock>, prior: NonNullable<ReturnType<typeof clock>>): number {
  if (!next) return -1;
  return next.seconds === prior.seconds ? (next.fraction > prior.fraction ? 1 : next.fraction < prior.fraction ? -1 : 0)
    : next.seconds > prior.seconds ? 1 : -1;
}
/** #10090: order two observation stamps at sub-millisecond fidelity; null when either is undatable. */
export function observationOrder(next: string | null | undefined, prior: string | null | undefined): number | null {
  const a = clock(next), b = clock(prior);
  return a && b ? orderClock(a, b) : null;
}

function marketClocks(data: MarketQuote): Record<string, string | null> {
  const clocks = { ...data.outcome_observed_at };
  for (const row of data.top_outcomes ?? []) {
    if (!(String(row.id) in clocks) && row.price_observed_at) clocks[String(row.id)] = row.price_observed_at;
  }
  return clocks;
}
function priced(data: MarketQuote, id: string): boolean {
  return data.top_outcomes?.some(row => String(row.id) === id && row.probability !== null) ?? false;
}

export function canAdoptPrice(incoming: FeedItem, held: FeedItem, withheld = false,
  options: { authoritative?: boolean; fence?: MarketFence } = {}): boolean {
  if (priceKey(incoming) !== priceKey(held) || incoming.type !== held.type) return false;
  if (held.type === 'event') {
    const old = held.data as EventQuote, next = incoming.data as EventQuote;
    if (isFinishedStatus(old.status)) {
      if (!isFinishedStatus(next.status)) return false;
      if (old.home_score != null && old.home_score !== next.home_score) return false;
      if (old.away_score != null && old.away_score !== next.away_score) return false;
    }
    if (!isFinishedStatus(old.status) && isFinishedStatus(next.status)) return true;
    const prior = parseFoldRevision(old.blend_fold_revision), revision = parseFoldRevision(next.blend_fold_revision);
    if (prior) {
      if (!revision) return false;
      const order = compareFoldRevision(revision, prior);
      if (order !== 'same' && order !== 'newer') return false;
      if (order === 'newer' || (withheld && !next.current_odds)) return true;
      // One complete fold revision binds one hero. Equal/unknown clocks do
      // not license another value or restore an explicitly withdrawn quote.
      if (!!old.current_odds !== !!next.current_odds ||
          old.current_odds?.home_probability !== next.current_odds?.home_probability ||
          old.current_odds?.away_probability !== next.current_odds?.away_probability ||
          (old.hero_probability_source != null && old.hero_probability_source !== next.hero_probability_source) ||
          (old.hero_probability_away != null && old.hero_probability_away !== next.hero_probability_away)) return false;
    }
    const priorClock = clock(old.hero_probability_observed_at);
    return !priorClock || orderClock(clock(next.hero_probability_observed_at), priorClock) >= 0;
  }
  if (held.type !== 'futures') return false;
  const old = held.data as MarketQuote, next = incoming.data as MarketQuote;
  if (old.source !== next.source || old.group_id !== next.group_id || old.group_type !== next.group_type ||
      old.canonical_market_key !== next.canonical_market_key ||
      (old.external_id && next.external_id && old.external_id !== next.external_id)) return false;
  if (old.winner?.trim() && old.winner.trim() !== next.winner?.trim()) return false;
  if (marketResolved(old) && !marketResolved(next)) return false;
  if (!marketResolved(old) && marketResolved(next)) return true;
  const priorClocks = { ...marketClocks(old), ...options.fence?.clocks };
  const nextClocks = marketClocks(next);
  let advanced = false;
  for (const [id, stamp] of Object.entries(priorClocks)) {
    const prior = clock(stamp);
    if (!prior) continue;
    const nextClock = clock(nextClocks[id]);
    const order = orderClock(nextClock, prior);
    // A fresh projection can withdraw an undatable leg. Keep its previous
    // watermark separately; never attach that clock to the new body.
    if (order < 0 && !(options.authoritative && !nextClock && !priced(next, id) &&
        (priced(old, id) || options.fence?.withdrawn.includes(id)))) return false;
    advanced ||= order > 0;
  }
  const withdrawn = new Set([...(options.fence?.withdrawn ?? []),
    ...(old.top_outcomes ?? []).filter(row => row.probability === null).map(row => String(row.id))]);
  for (const id of withdrawn) {
    if (!priced(next, id)) continue;
    const prior = clock(priorClocks[id]), nextClock = clock(nextClocks[id]);
    if (!nextClock || (prior && orderClock(nextClock, prior) <= 0)) return false;
  }
  if (Object.keys(priorClocks).length && !advanced) {
    const rows = old.top_outcomes ?? [], incomingRows = next.top_outcomes ?? [];
    const withdrawal = options.authoritative && rows.some(row => priced(old, String(row.id)) && !priced(next, String(row.id))) &&
      incomingRows.every(row => rows.some(prior => prior.id === row.id));
    if (!withdrawal && (rows.length !== incomingRows.length || rows.some((row, i) => row.id !== incomingRows[i].id || row.probability !== incomingRows[i].probability))) return false;
  }
  const prior = clock(old.price_observed_at);
  const coverageWithdrawal = options.authoritative &&
    next.field_price_coverage_incomplete === true && next.top_outcomes.length === 0;
  return Object.keys(priorClocks).length > 0 || coverageWithdrawal ||
    !prior || orderClock(clock(next.price_observed_at), prior) >= 0;
}

export function strictlyNewerPrice(incoming: FeedItem, held: FeedItem, fence?: MarketFence): boolean {
  if (!canAdoptPrice(incoming, held, false, { fence })) return false;
  if (held.type === 'event') {
    const old = held.data as EventQuote, next = incoming.data as EventQuote;
    const prior = parseFoldRevision(old.blend_fold_revision), revision = parseFoldRevision(next.blend_fold_revision);
    if (prior && revision) return compareFoldRevision(revision, prior) === 'newer' || (!isFinishedStatus(old.status) && isFinishedStatus(next.status));
  }
  return !canAdoptPrice(held, incoming);
}

function retainedMarketFence(incoming: FeedItem, held: FeedItem, previous?: MarketFence): MarketFence | undefined {
  if (incoming.type !== 'futures') return undefined;
  const old = held.data as MarketQuote, next = incoming.data as MarketQuote;
  const priorClocks = { ...marketClocks(old), ...previous?.clocks }, nextClocks = marketClocks(next);
  const clocks = { ...priorClocks }, withdrawn = new Set(previous?.withdrawn ?? []);
  let advanced = false;
  for (const [id, stamp] of Object.entries(nextClocks)) {
    const current = clock(stamp), prior = clock(priorClocks[id]);
    if (current && (!prior || orderClock(current, prior) > 0)) { clocks[id] = stamp; advanced = true; }
    else if (!(id in clocks)) clocks[id] = stamp;
    if (priced(next, id) && current && (!prior || orderClock(current, prior) > 0)) withdrawn.delete(id);
  }
  for (const row of old.top_outcomes ?? []) {
    const id = String(row.id);
    if (priced(old, id) && !priced(next, id) && (!advanced || !clock(nextClocks[id]))) withdrawn.add(id);
  }
  // An explicit null is a withdrawal even while another raw leg advances.
  // Absence alone can instead be a legitimate change to the top-N selection.
  for (const row of next.top_outcomes ?? []) if (row.probability === null) withdrawn.add(String(row.id));
  return { clocks, withdrawn: [...withdrawn] };
}

// An event leaf's sentence is the producer's claim about that leaf's own
// price and score, so it travels with them; holding it beside a newer chance
// paints "91%" next to a "90%" claim (#5439). The percent it states travels
// with it too (#12279), so the preview overlay judges the sentence it is shown.
const PRICE_LEAF_COPY = ['headline', 'reason', 'context_summary', 'live_claim_percent'] as const;

const CARD_PICTURE = ['image_url', 'image_width', 'image_height', 'image_presentation', 'image_monogram',
  'image_credit', 'image_author', 'image_license', 'image_source_page'] as const;
const leader = (data: Record<string, unknown>) => (data as Partial<MarketQuote>).top_outcomes?.[0]?.name;

function withPriceBody(held: FeedItem, fresh: FeedItem, withdrawn = isHeldFieldCoverageNotice(fresh)): FeedItem {
  // Keep editorial identity/copy and image treatment while replacing the whole
  // normalized source/price body. Never manufacture a standalone group price.
  const data = { ...fresh.data } as unknown as Record<string, unknown>;
  const old = held.data as unknown as Record<string, unknown>;
  // A field coverage withdrawal or recovery invalidates its held leader copy.
  const fieldCopyIsPriceBound = fresh.type === 'futures' &&
    (typeof data.field_price_coverage_incomplete === 'boolean' ||
     typeof old.field_price_coverage_incomplete === 'boolean');
  // #14080: the picture stays with the card, and with it how it is shown. Only when another name
  // leads does the card take the new one: a logo belongs to the name with the big number.
  const leads = leader(data);
  const newLeader = Boolean(leads && leads !== leader(old) && (data.image_url || data.image_monogram));
  for (const key of newLeader ? ['name'] : ['name', ...CARD_PICTURE]) {
    if (key in old) data[key] = old[key];
    else delete data[key];
  }
  if (!fieldCopyIsPriceBound && 'hook_description' in old) data.hook_description = old.hook_description;
  const keepsOpenFuturesCoverageNotice = Boolean(
    withdrawn && fresh.type === 'futures' &&
      data.status === 'open' && data.field_price_coverage_incomplete === true &&
      Array.isArray(data.top_outcomes) && data.top_outcomes.length === 0,
  );
  const keepsOpenEventCoverageNotice = Boolean(
    withdrawn && fresh.type === 'event' && !isFinishedStatus(String(data.status || '')) && !data.current_odds,
  );
  const item = {
    ...held,
    data: data as unknown as FeedItem['data'],
    // Only an accepted refresh can keep an empty field or withheld event in its existing seat.
    [heldCoverageNotice]: keepsOpenFuturesCoverageNotice || keepsOpenEventCoverageNotice,
  } as unknown as Record<string, unknown>;
  if (fresh.type === 'event' || fieldCopyIsPriceBound) {
    // Null or absent clears the held text: no fallback to the older claim.
    for (const key of PRICE_LEAF_COPY) {
      if (key in fresh) item[key] = fresh[key];
      else delete item[key];
    }
  }
  if (keepsOpenEventCoverageNotice && !item.context_summary && !item.headline && !item.reason) {
    item.context_summary = ATLAS_STATE_COPY.noRecentPrice;
  }
  return item as unknown as FeedItem;
}

/**
 * Call 328: build a settled/open-preserving withheld replacement for a held card
 * whose fresh price read returned `withheld`, `refused`, `unresolved`, `missing`,
 * timed out at 3s, or failed. Settled cards are never downgraded to withheld.
 */
export function createWithheldFeedItem(held: FeedItem): FeedItem | null {
  if (held.type === 'futures') {
    const data = held.data as MarketQuote;
    if (marketResolved(data)) return null;
    const nextData: MarketQuote = {
      ...data,
      status: 'open',
      top_outcomes: [],
      field_price_coverage_incomplete: true,
      discover_card: null,
      threshold_points: undefined,
    };
    const nextItem: FeedItem = {
      ...held,
      headline: null,
      reason: '',
      context_summary: ATLAS_STATE_COPY.noRecentPrice,
      live_claim_percent: null,
      data: nextData as unknown as FeedItem['data'],
    };
    (nextItem as FeedItem & { [heldCoverageNotice]?: boolean })[heldCoverageNotice] = true;
    return nextItem;
  }
  if (held.type === 'event') {
    const data = held.data as EventQuote;
    if (isFinishedStatus(data.status)) return null;
    const nextData: EventQuote = {
      ...data,
      current_odds: null as unknown as EventQuote['current_odds'],
      hero_probability_observed_at: null,
      hero_probability_away: null,
      hero_probability_source: null,
      away_rendered_percent: null,
      home_rendered_percent: null,
    };
    const nextItem: FeedItem = {
      ...held,
      headline: null,
      reason: '',
      context_summary: ATLAS_STATE_COPY.noRecentPrice,
      live_claim_percent: null,
      data: nextData as unknown as FeedItem['data'],
    };
    (nextItem as FeedItem & { [heldCoverageNotice]?: boolean })[heldCoverageNotice] = true;
    return nextItem;
  }
  return null;
}

/**
 * Call 328: collect `event-id` / `futures-id` keys for cards held in `held`
 * that `freshIncoming` stopped sending (works across `reconcilePage1` and
 * 30-minute snapshot restore, including leaves inside bundle items).
 */
export function collectAbsentPriceKeys<T extends FeedItem>(
  held: readonly T[],
  freshIncoming: readonly T[],
  getId?: (item: T) => string,
): Set<string> {
  const incomingTopIds = new Set(freshIncoming.map((item) => (getId ? getId(item) : priceKey(item) ?? '')));
  const incomingLeafKeys = new Set(
    priceLeaves(freshIncoming as unknown as FeedItem[])
      .map(priceKey)
      .filter((k): k is string => k !== null),
  );
  const absent = new Set<string>();
  for (const item of held) {
    const id = getId ? getId(item) : priceKey(item) ?? '';
    if (incomingTopIds.has(id)) continue;
    for (const leaf of priceLeaves([item])) {
      const k = priceKey(leaf);
      if (k && !incomingLeafKeys.has(k)) absent.add(k);
    }
  }
  return absent;
}

/**
 * Call 328 rule 4 & 6: poll only the cards currently on screen plus the next
 * `aheadLimit` (50) cards in feed display order — including cards the server
 * marked as lacking coverage (`field_price_coverage_incomplete`) so they keep
 * recovering if fresh data returns.
 */
export function selectPriceWindow(
  leaves: readonly FeedItem[],
  visibleKeys: ReadonlySet<string>,
  priorityKeys?: ReadonlySet<string>,
  aheadLimit: number = PRICE_WINDOW_AHEAD_LIMIT,
): FeedItem[] {
  if (leaves.length === 0) return [];
  const cap = Math.max(0, aheadLimit);
  const selectedKeys = new Set<string>();
  const priorityItems: FeedItem[] = [];
  if (priorityKeys && priorityKeys.size > 0) {
    for (const item of leaves) {
      const k = priceKey(item);
      if (!k || !priorityKeys.has(k) || selectedKeys.has(k)) continue;
      selectedKeys.add(k);
      priorityItems.push(item);
    }
  }
  if (visibleKeys.size === 0) {
    return priorityItems.slice(0, cap);
  }

  let lastVisibleIdx = -1;
  const visibleItems: FeedItem[] = [];
  for (let i = 0; i < leaves.length; i++) {
    const key = priceKey(leaves[i]);
    if (!key) continue;
    if (visibleKeys.has(key)) {
      lastVisibleIdx = i;
      if (!selectedKeys.has(key)) {
        selectedKeys.add(key);
        visibleItems.push(leaves[i]);
      }
    }
  }
  if (lastVisibleIdx === -1 && priorityItems.length === 0) return [];

  const aheadItems: FeedItem[] = [];
  if (lastVisibleIdx !== -1) {
    for (let i = lastVisibleIdx + 1; i < leaves.length && aheadItems.length < cap; i++) {
      const key = priceKey(leaves[i]);
      if (!key || selectedKeys.has(key)) continue;
      selectedKeys.add(key);
      aheadItems.push(leaves[i]);
    }
  }
  return [...priorityItems, ...visibleItems, ...aheadItems];
}

export function projectPriceGroups(groups: DiscoverGroupedItem[], book: PriceBook): DiscoverGroupedItem[] {
  const project = (item: FeedItem): FeedItem => {
    if (item.type === 'bundle') {
      const bundle = item.data as FeedBundleData;
      return { ...item, data: { ...bundle, items: bundle.items.map(project) } };
    }
    const held = book.get(priceKey(item) ?? '');
    return held ? withPriceBody(item, held.item) : item;
  };
  return groups.map(group => group.type === 'single' ? { ...group, item: group.item && project(group.item) }
    : { ...group, items: group.items?.map(project) });
}

/** Advance the retained fence when an ordinary feed genuinely has newer data. */
export function reconcilePriceBook(groups: DiscoverGroupedItem[], book: PriceBook): PriceBook {
  let next = book;
  for (const item of groupedLeaves(groups)) {
    const key = priceKey(item)!, held = book.get(key);
    if (held && strictlyNewerPrice(item, held.item, held.marketFence)) {
      if (next === book) next = new Map(book);
      next.set(key, { ...held, item, marketFence: retainedMarketFence(item, held.item, held.marketFence) });
    }
  }
  return next;
}

export function adoptPriceCards(
  book: PriceBook,
  painted: FeedItem[],
  response: DiscoverPriceCards,
  allowed: Set<string>,
  options: { absentKeys?: ReadonlySet<string> } = {},
): PriceBook {
  if (!Number.isFinite(response.built_at) || !Array.isArray(response.items)) return book;
  const current = new Map(painted.map(item => [priceKey(item), item]));
  const absentKeys = options.absentKeys;
  const handled = new Set<string>();
  let next = book;

  const ensureNext = () => {
    if (next === book) next = new Map(book);
    return next;
  };

  for (const item of response.items) {
    const key = priceKey(item), old = key && current.get(key), disposition = key ? response.dispositions?.[key] : undefined;
    if (!key || !old || !allowed.has(key) || !disposition) continue;
    const prevEntry = book.get(key);
    const prevBuiltAt = prevEntry?.builtAt ?? -Infinity;
    if (response.built_at < prevBuiltAt) continue;

    const isAbsent = Boolean(absentKeys?.has(key));
    if (disposition === 'updated' || disposition === 'withheld') {
      const compareTarget = prevEntry?.withheldByError && prevEntry.baseItem ? prevEntry.baseItem : old;
      if (!canAdoptPrice(item, compareTarget, disposition === 'withheld', { authoritative: true, fence: prevEntry?.marketFence })) {
        continue;
      }
      handled.add(key);
      ensureNext().set(key, {
        item: withPriceBody(compareTarget, item, disposition === 'withheld'),
        builtAt: response.built_at,
        marketFence: retainedMarketFence(item, compareTarget, prevEntry?.marketFence),
        baseItem: compareTarget,
        withheldByError: false,
      });
    } else if (isAbsent && ABSENT_WITHHOLD_DISPOSITIONS.has(disposition)) {
      const base = prevEntry?.baseItem ?? old;
      const withheld = createWithheldFeedItem(base);
      if (!withheld) continue;
      handled.add(key);
      ensureNext().set(key, {
        item: withheld,
        builtAt: response.built_at,
        marketFence: prevEntry?.marketFence,
        baseItem: base,
        withheldByError: false,
      });
    }
  }

  // Call 328 rules 2 & 3: for absent held cards, backend returns `missing`,
  // `unresolved`, `refused`, or `withheld` in `dispositions` even when `items`
  // omits a body for that id. Do NOT drop/ignore those cards.
  if (absentKeys && absentKeys.size > 0 && response.dispositions) {
    for (const key of allowed) {
      if (handled.has(key) || !absentKeys.has(key)) continue;
      const disposition = response.dispositions[key];
      if (!disposition || !ABSENT_WITHHOLD_DISPOSITIONS.has(disposition)) continue;
      const old = current.get(key);
      if (!old) continue;
      const prevEntry = book.get(key);
      if (response.built_at < (prevEntry?.builtAt ?? -Infinity)) continue;
      const base = prevEntry?.baseItem ?? old;
      const withheld = createWithheldFeedItem(base);
      if (!withheld) continue;
      handled.add(key);
      ensureNext().set(key, {
        item: withheld,
        builtAt: response.built_at,
        marketFence: prevEntry?.marketFence,
        baseItem: base,
        withheldByError: false,
      });
    }
  }
  return next;
}

/**
 * Call 328 rule 3: when a price-cards fetch fails or hits the 3-second timeout,
 * withhold held absent cards immediately (`builtAt: -Infinity`, `withheldByError: true`)
 * so the next poll can recover cleanly without fighting a newer watermark.
 */
export function withholdFailedPriceCards(
  book: PriceBook,
  painted: readonly FeedItem[],
  failedKeys: ReadonlySet<string>,
  absentKeys: ReadonlySet<string>,
): PriceBook {
  if (failedKeys.size === 0 || absentKeys.size === 0) return book;
  const current = new Map(painted.map(item => [priceKey(item), item]));
  let next = book;
  for (const key of failedKeys) {
    if (!absentKeys.has(key)) continue;
    const old = current.get(key);
    if (!old) continue;
    const prevEntry = book.get(key);
    if (prevEntry?.withheldByError) continue;
    const base = prevEntry?.baseItem ?? old;
    const withheld = createWithheldFeedItem(base);
    if (!withheld) continue;
    if (next === book) next = new Map(book);
    next.set(key, {
      item: withheld,
      builtAt: -Infinity,
      marketFence: prevEntry?.marketFence,
      baseItem: base,
      withheldByError: true,
    });
  }
  return next;
}
