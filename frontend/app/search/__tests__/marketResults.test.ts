import type { FuturesFamily, FuturesMarket } from "@/lib/types";
import { marketResults } from "../marketResults";

const now = Date.UTC(2030, 0, 1);
function market(id: number, status = "open", resolution_date: string | null = null) {
  return { id, status, resolution_date } as FuturesMarket;
}
function family(headline: FuturesMarket, ...members: FuturesMarket[]) {
  return { headline, members } as FuturesFamily;
}

test("a stale family cannot displace an active standalone or hide an open sibling", () => {
  const expired = market(1, "open", new Date(now).toISOString());
  const match = market(2);
  const active = market(3, "open", new Date(now + 1).toISOString());
  const rows = marketResults([expired, match], [family(expired, active)], now);
  expect(rows.open.map(r => r.market.id)).toEqual([2, 3]);
  expect(rows.past.map(r => r.market.id)).toEqual([1]);
});

test("preserves server headline order and never duplicates grouped siblings", () => {
  const lead = market(1), child = market(2), flat = market(3);
  const group = family(lead, child);
  expect(marketResults([lead, child, flat], [group], now).open).toEqual([
    { market: lead, family: group }, { market: flat },
  ]);
  expect(marketResults([flat, lead, child], [group], now).open[0].market).toBe(flat);
});

test("closed, withdrawn and unknown dates cannot get the open highlight", () => {
  const rows = marketResults([
    market(1, "resolved"), market(2, "withdrawn"), market(3, "closed"),
    market(4, "open", "invalid"), market(5, "open", "2031-01-01"),
  ], [], now);
  expect(rows.open).toHaveLength(0);
  expect(rows.other.map(r => r.market.id)).toEqual([4, 5]);
  expect(rows.past.map(r => r.market.id)).toEqual([1, 2, 3]);
});

test("conflicting copies fail closed and siblings stay visible once", () => {
  const same = market(1), closed = market(1, "closed"), sibling = market(2);
  const groups = marketResults([same, sibling, sibling], [family(closed, sibling)], now);
  expect(groups.open.map(r => r.market.id)).toEqual([2]);
  expect(groups.past.map(r => r.market.id)).toEqual([1]);
});
