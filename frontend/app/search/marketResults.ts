import type { FuturesFamily, FuturesMarket } from "@/lib/types";

function marketPeriod(market: FuturesMarket, now: number) {
  if (["closed", "resolved", "withdrawn"].includes(market.status)) return "past";
  if (market.status !== "open") return "other";
  if (market.resolution_date == null) return "open";
  const end = Date.parse(market.resolution_date);
  if (!Number.isFinite(end) || !/(Z|[+-]\d\d:\d\d)$/i.test(market.resolution_date)) return "other";
  return end > now ? "open" : "past";
}

type Result = { market: FuturesMarket; family?: FuturesFamily };

// Consume the server's headline order. A mixed family cannot be labeled open
// as a whole. Keep each of its rows once, including family-only siblings.
export function marketResults(flat: FuturesMarket[], families: FuturesFamily[], now: number) {
  const open: Result[] = [];
  const other: Result[] = [];
  const past: Result[] = [];
  const groups = { open, other, past };
  const grouped = new Map<number, FuturesFamily>();
  const nested = new Set<number>();
  const markets = new Map<number, FuturesMarket>();
  const priority = { open: 0, other: 1, past: 2 };
  function include(row: FuturesMarket) {
    // Keep the first position but fail closed on disagreeing copies.
    const prior = markets.get(row.id);
    if (!prior || priority[marketPeriod(row, now)] > priority[marketPeriod(prior, now)]) {
      markets.set(row.id, row);
    }
  }
  flat.forEach(include);
  for (const family of families) {
    include(family.headline);
    family.members.forEach(include);
  }
  for (const family of families) {
    const rows = [family.headline, ...family.members];
    if (new Set(rows.map(m => m.id)).size !== rows.length) continue;
    if (rows.some(m => grouped.has(m.id) || nested.has(m.id) ||
        marketPeriod(markets.get(m.id)!, now) !== "open")) continue;
    grouped.set(family.headline.id, family);
    for (const m of family.members) nested.add(m.id);
  }
  for (const market of markets.values()) {
    if (nested.has(market.id)) continue;
    groups[marketPeriod(market, now)].push({ market, family: grouped.get(market.id) });
  }
  return groups;
}
