/**
 * #10090 — Search's futures cards re-price live, the way Discover's do.
 *
 * The transport is the same one Discover and Sports use: `/api/markets/stream`
 * reports that a market moved, and the page re-reads it through
 * `/api/feed/price-cards`. What differs is the card. Search renders
 * `FuturesMarket` (the `/api/events/search` shape), which carries none of the
 * group/listing identity Discover's price book fences on, so this module keeps
 * its own, smaller book: per OUTCOME, the newest price and the row revision it
 * came with.
 *
 * THE RULES ON THE WAY IN AND BACK:
 *
 * * **Patch by outcome id, prices only.** `price-cards` runs the feed scorer,
 *   whose top outcomes can differ from the rows Search chose for this card. A
 *   fresh body never swaps the card's rows; it re-prices the rows the reader is
 *   already looking at, and a row it does not carry keeps its served price.
 * * **Never backwards.** A fresh leg is adopted only when its
 *   `price_revision_at` is no older than the one already adopted for that leg.
 *   A leg with no revision clock is adopted only if nothing dated is held.
 * * **Same listing.** The fresh card must be the same market id and source,
 *   with disposition `updated`.
 * * **Open markets only.** A market that settles while the page is open keeps
 *   its last served price until the next search read, as before this change:
 *   Search's settled rendering needs fields (`resolution_source`,
 *   `settlement_display`) that a price card does not carry.
 * * `prices_updated_at` is left alone. It is a FLOOR over the drawn rows
 *   (#6018), and a floor stays true when some of those rows get newer.
 * * **What the server stamped from the old price goes with it** (#14073). A
 *   search row carries `rendered_percent`, the whole number the server rounded
 *   its price to, and the card may carry `matched_outcome` with the named
 *   option's number and place. Each was true of the served price. A re-priced
 *   card keeps no row's old `rendered_percent`: it prints the whole numbers that
 *   came with the newest answer (`shared`, #14071), or rounds the prices it now
 *   holds. `matchedOutcomeRepriced` brings the named option's number and place in
 *   step.
 *
 * Provisional `market_preview` moves are not shown here yet.
 */
import type { FeedFuturesData, FuturesFamily, FuturesMarket } from '@/lib/types';
import { marketResolved, type DiscoverPriceCards } from '@/lib/discover/priceRefresh';
import type { MarketPreviews } from '@/lib/discover/marketPreview';
import { matchedOutcomeRepriced } from '@/lib/searchMatchedOutcome';

/** One adopted leg: its price (null = withheld by the server) and revision. */
export interface HeldLeg {
  probability: number | null;
  revision: number | null;
  /** The whole percent sent with this price, if the newest answer sent it (#14071). */
  percent?: number | null;
  /**
   * #14073: true when an answer dated this option later than the price held for
   * it and did not send the newer price (the option left the answer's top
   * options). The held price describes an earlier moment: nothing is counted
   * from it. `revision` is the newer date, so only a price at least that new
   * replaces it. For an option the card does not list the price is dropped
   * (null). For a row of the card it is kept, because the row stays on the card
   * and goes on showing the last price it was sent; it places nobody.
   *
   * Also true for a displayed row the book held no date for, when an answer
   * that is the route's ranked top list leaves it out while pricing an option
   * below the price it shows (the first answer after a search, above all).
   */
  unpriced?: boolean;
}
/** market id → outcome id → adopted leg. */
export type SearchPriceBook = Map<number, Map<number, HeldLeg>>;

export function searchFuturesStreamable(market: FuturesMarket): boolean {
  return market.status === 'open' &&
    ['kalshi', 'polymarket'].includes(market.source ?? '') &&
    market.related_game_listing == null;
}

function revisionMs(raw: unknown): number | null {
  if (typeof raw !== 'string' || !raw) return null;
  const ms = Date.parse(raw);
  return Number.isFinite(ms) ? ms : null;
}

/**
 * The book after one `price-cards` answer. Returns `book` itself when nothing
 * was adopted, so a React state update can bail out.
 */
export function adoptSearchPriceCards(
  book: SearchPriceBook,
  markets: FuturesMarket[],
  response: DiscoverPriceCards,
  requested: Set<number>,
): SearchPriceBook {
  if (!Array.isArray(response?.items)) return book;
  const byId = new Map(markets.map((m) => [m.id, m]));
  let next = book;
  for (const item of response.items) {
    if (item.type !== 'futures') continue;
    const fresh = item.data as FeedFuturesData;
    const market = byId.get(fresh.id);
    if (!market || !requested.has(fresh.id) || !searchFuturesStreamable(market)) continue;
    if (response.dispositions?.[`futures-${fresh.id}`] !== 'updated') continue;
    if (fresh.source !== market.source || marketResolved(fresh)) continue;
    const held = next.get(fresh.id);
    let legs: Map<number, HeldLeg> | null = null;
    for (const row of fresh.top_outcomes ?? []) {
      const prior = held?.get(row.id);
      const revision = revisionMs((row as { price_revision_at?: unknown }).price_revision_at);
      if (prior) {
        if (prior.revision !== null && (revision === null || revision < prior.revision)) continue;
        if (prior.probability === row.probability && prior.revision === revision &&
          prior.percent === row.rendered_percent && !prior.unpriced) continue;
      }
      legs ??= new Map(held ?? []);
      legs.set(row.id, { probability: row.probability ?? null, revision, percent: row.rendered_percent });
    }
    // #14073: the answer dates EVERY option (`outcome_revision_at`) and prices
    // only its top ones. An option held at a price from an earlier answer, that
    // this answer dates later and does not price, has moved to a price nobody
    // sent: the held price no longer stands. Off the card it is dropped. On the
    // card the row keeps showing it (a row is never removed, and a row with no
    // price is not drawn), marked so that no place and no leader is read from it.
    // (A row the book never priced keeps its served price, as it always has.)
    const raw = (fresh as { outcome_revision_at?: unknown }).outcome_revision_at;
    const clocks = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : null;
    const priced = new Set((fresh.top_outcomes ?? []).map((row) => row.id));
    const shown = shownRows(market);
    // #14071: one answer's whole percents are shares of one hundred. An option it leaves out keeps none.
    for (const [id, leg] of legs ?? []) {
      if (!priced.has(id) && leg.percent != null) legs?.set(id, { ...leg, percent: null });
    }
    if (clocks && (legs ?? held)) {
      for (const [id, leg] of legs ?? held ?? []) {
        if (priced.has(id) || leg.revision === null) continue;
        const revision = revisionMs(clocks[String(id)]);
        if (revision === null || revision <= leg.revision) continue;
        legs ??= new Map(held ?? []);
        legs.set(id, { probability: shown.has(id) ? leg.probability : null, revision, unpriced: true });
      }
    }
    // #14073: a row the book holds no date for has nothing for the check above
    // to compare, and after a fresh search that is every row: the book starts
    // empty. What speaks for such a row is the answer itself. The route sends the
    // board's top options, ranked 1, 2, 3. A displayed row it leaves out, shown
    // at a price above one the answer sends, cannot still be at that price: it
    // would be among them. The row stays, at the price it shows, marked out of
    // date like a row dated later, with the date the answer gives it, so only a
    // price at least that new brings it back. A row level with or below the
    // lowest price sent is contradicted by nothing and is left alone.
    const lowest = lowestOfTopList(fresh.top_outcomes);
    if (lowest !== null) {
      for (const [id, row] of shown) {
        // A graded row prints a result, not a price (#8640): nothing to contradict.
        if (priced.has(id) || row.is_winner === true || (row.resolution_source ?? null) !== null) continue;
        const leg = (legs ?? held)?.get(id);
        if (leg && (leg.unpriced || leg.revision !== null)) continue;
        const price = leg ? leg.probability : row.probability ?? null;
        if (!printable(price) || price <= lowest) continue;
        legs ??= new Map(held ?? []);
        legs.set(id, { probability: price, revision: clocks ? revisionMs(clocks[String(id)]) : null, unpriced: true });
      }
    }
    if (!legs) continue;
    if (next === book) next = new Map(book);
    next.set(fresh.id, legs);
  }
  return next;
}

/** The ids of every option the card lists, in either of its row lists. */
function listedIds(market: FuturesMarket): Set<number> {
  return new Set(shownRows(market).keys());
}

/** Every option the card lists, by id, as its row (the drawn rows first). */
function shownRows(market: FuturesMarket): Map<number, NonNullable<FuturesMarket['outcomes']>[number]> {
  const shown = new Map<number, NonNullable<FuturesMarket['outcomes']>[number]>();
  for (const rows of [market.top_outcomes, market.outcomes]) {
    for (const row of rows ?? []) {
      if (!shown.has(row.id)) shown.set(row.id, row);
    }
  }
  return shown;
}

function printable(probability: unknown): probability is number {
  return typeof probability === 'number' && Number.isFinite(probability) && probability > 0;
}

/**
 * The lowest price in an answer's options, when the answer is the route's top
 * list: its options ranked 1, 2, 3 in the order sent (`rank`, which the route
 * numbers from its own price order). Null for any other list, which says
 * nothing about the options it leaves out, and for one that prices nothing.
 */
function lowestOfTopList(rows: FeedFuturesData['top_outcomes'] | undefined): number | null {
  if (!rows || rows.length === 0) return null;
  let lowest: number | null = null;
  for (const [index, row] of rows.entries()) {
    if ((row as { rank?: unknown }).rank !== index + 1) return null;
    if (printable(row.probability) && (lowest === null || row.probability < lowest)) lowest = row.probability;
  }
  return lowest;
}

type Rows = FuturesMarket['outcomes'];

/**
 * Rows without the whole numbers the server rounded from prices since replaced.
 * The field goes, it is not left empty: beside an empty one a two-answer row rounds
 * the side it names first, a point off the market's own card (#14071).
 */
function withoutServedPercents(rows: Rows): Rows {
  if (!rows || !rows.some((row) => row.rendered_percent != null)) return rows;
  return rows.map((row) => {
    if (row.rendered_percent == null) return row;
    const bare = { ...row };
    delete bare.rendered_percent;
    return bare;
  });
}

/**
 * `market` with re-priced rows, and nothing left on it that describes the old prices.
 *
 * `served` is the card as the search answered it, when `market` is not that card
 * (the preview overlay is handed one that committed prices have already moved).
 * The named option's place is read against the served card and never against a
 * step in between: the served place is the only one the server counted, so a
 * preview that puts the served prices back must find the served place again,
 * whatever was committed on the way.
 */
function repricedCard(market: FuturesMarket, top: Rows, all: Rows, served: FuturesMarket = market): FuturesMarket {
  return matchedOutcomeRepriced(served, {
    ...market,
    top_outcomes: withoutServedPercents(top),
    outcomes: withoutServedPercents(all),
  });
}

/**
 * The newest prices the book holds for options of this board that the card does
 * not list, highest first, withheld ones last; and `unknown`, true when any
 * option the book holds, on the card or off it, has moved to a price that was
 * not sent (`HeldLeg.unpriced`).
 *
 * `adoptSearchPriceCards` keeps every leg a fresh answer carries, and the feed
 * scorer's top options need not be rows Search chose. The card's rows are never
 * swapped for them, but a place is counted over the whole board: an option the
 * card never showed that is now priced above a listed row puts that row one
 * place lower. Dropping these is how a runner-up went on reading "#2 of 6" with
 * two options priced above it.
 */
function unlistedPrices(
  market: FuturesMarket, legs: Map<number, HeldLeg>,
): { prices: (number | null)[]; unknown: boolean } {
  const listed = listedIds(market);
  const prices: (number | null)[] = [];
  let unknown = false;
  for (const [id, leg] of legs) {
    if (leg.unpriced) unknown = true;
    else if (!listed.has(id)) prices.push(leg.probability);
  }
  return { prices: prices.sort((a, b) => (b ?? -1) - (a ?? -1)), unknown };
}

/**
 * Re-priced rows with the whole percents of the newest answer, `sent` (#14071): the numbers
 * the market's page prints now. An answer prices the likeliest three, and its percents are
 * shares of one hundred over the whole field. When it leaves out one row, and the prices now
 * on the card add up to one, that row has what is left of one hundred. Any other row left
 * out is rounded from its price, as every row is when no percents came. (An answer nobody
 * bids on has no share: with one on the card, the prices do not add up.)
 */
function shared(rows: NonNullable<Rows>, sent: (number | null)[]): NonNullable<Rows> {
  const total = rows.reduce((sum, row) => sum + (row.probability ?? 0), 0);
  const one = sent.filter((percent) => percent === null).length === 1 && Math.abs(total - 1) < 0.0025;
  const rest = one ? 100 - sent.reduce<number>((sum, percent) => sum + (percent ?? 0), 0) : null;
  return rows.map((row, i) => {
    const next: NonNullable<Rows>[number] = { ...row, rendered_percent: sent[i] ?? rest };
    if (next.rendered_percent === null) delete next.rendered_percent;
    return next;
  });
}

/**
 * The search card with its shown rows re-priced from the book. Returns
 * `market` itself when nothing changed, so memoised children do not re-render.
 */
export function patchSearchFutures(market: FuturesMarket, book: SearchPriceBook): FuturesMarket {
  const legs = book.get(market.id);
  if (!legs || !searchFuturesStreamable(market)) return market;
  const unlisted = unlistedPrices(market, legs);
  const counted: FuturesMarket = unlisted.unknown
    ? { ...market, live_unlisted_prices: unlisted.prices, live_place_unknown: true }
    : unlisted.prices.length ? { ...market, live_unlisted_prices: unlisted.prices } : market;
  const patchRows = (rows: FuturesMarket['outcomes']) => {
    if (!rows) return rows;
    let changed = false;
    // A row that was served no percent is not given one.
    const sent = rows.map((row) => (row.rendered_percent == null ? null : legs.get(row.id)?.percent ?? null));
    const next = rows.map((row, i) => {
      const leg = legs.get(row.id);
      if (sent[i] !== null && sent[i] !== row.rendered_percent) changed = true;
      if (!leg || leg.probability === row.probability) return row;
      changed = true;
      return { ...row, probability: leg.probability };
    });
    return changed ? shared(next, sent) : rows;
  };
  const top = patchRows(market.top_outcomes);
  const all = patchRows(market.outcomes);
  if (top === market.top_outcomes && all === market.outcomes) {
    // No listed row moved. An unlisted option may still have moved past the
    // named one, or an option's price may have gone out of date, so its place is
    // recounted; the rows keep everything they hold.
    return counted === market ? market : matchedOutcomeRepriced(market, counted);
  }
  return matchedOutcomeRepriced(market, { ...counted, top_outcomes: top, outcomes: all });
}

/**
 * #10090: overlay provisional `market_preview` SSE prices onto a Search market card
 * (flat cards and family rows) immediately upon receipt, only when newer than any
 * committed `price-cards` revision held for each outcome.
 *
 * `served` (#14073) is the card as the search answered it, when `market` already
 * carries committed prices: see `repricedCard`. The page does not call this
 * directly; it calls `liveSearchMarket`, which passes it.
 */
export function overlaySearchMarketPreview(
  market: FuturesMarket,
  previews: MarketPreviews,
  now: number,
  book?: SearchPriceBook,
  served: FuturesMarket = market,
): FuturesMarket {
  if (!searchFuturesStreamable(market)) return market;
  const state = previews[market.id];
  if (!state || state.source !== market.source) return market;
  const heldLegs = book?.get(market.id);

  const patchRows = (rows: FuturesMarket['outcomes']) => {
    if (!rows) return rows;
    let changed = false;
    const next = rows.map((row) => {
      if (row.probability === null) return row;
      const leg = state.legs[String(row.id)];
      if (!leg || leg.expiresAt <= now) return row;
      const observedMs = Date.parse(leg.observedAt);
      const committedRev = heldLegs?.get(row.id)?.revision ?? null;
      if (committedRev !== null && Number.isFinite(observedMs) && observedMs <= committedRev) {
        return row;
      }
      if (leg.p === row.probability) return row;
      changed = true;
      return { ...row, probability: leg.p };
    });
    return changed ? next : rows;
  };

  const top = patchRows(market.top_outcomes);
  const all = patchRows(market.outcomes);
  if (top === market.top_outcomes && all === market.outcomes) return market;
  return repricedCard(market, top, all, served);
}

/**
 * A served Search card as the page draws it right now: the committed prices from
 * the book, then any provisional preview over them.
 *
 * One function for the two steps (#14073) because the second needs the card the
 * first started from. Handed only the committed card, the overlay read the named
 * option's place against it: a row committed from fourth to third and then
 * previewed back at its served price read as "a fall from third", a place it
 * could not vouch for, and the card dropped a fourth place whose ids, prices and
 * order were the served board's again.
 */
export function liveSearchMarket(
  market: FuturesMarket,
  book: SearchPriceBook,
  previews: MarketPreviews,
  now: number,
): FuturesMarket {
  const committed = book.size ? patchSearchFutures(market, book) : market;
  return overlaySearchMarketPreview(committed, previews, now, book, market);
}

/** Every market a search answer draws: the flat cards and each family's rows. */
export function searchAnswerMarkets(futures: FuturesMarket[], families: FuturesFamily[]): FuturesMarket[] {
  return [...futures, ...families.flatMap((f) => [f.headline, ...f.members])];
}

/**
 * The families with their headline and member rows re-priced. Returns
 * `families` itself, and each unchanged family itself, when nothing moved.
 */
export function patchSearchFamilies(
  families: FuturesFamily[], patch: (market: FuturesMarket) => FuturesMarket,
): FuturesFamily[] {
  let changed = false;
  const next = families.map((family) => {
    const headline = patch(family.headline);
    const members = family.members.map(patch);
    if (headline === family.headline && members.every((m, i) => m === family.members[i])) return family;
    changed = true;
    return { ...family, headline, members };
  });
  return changed ? next : families;
}
