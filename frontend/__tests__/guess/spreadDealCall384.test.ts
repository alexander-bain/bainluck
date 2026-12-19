import fs from "node:fs";
import path from "node:path";

import {
  cardClusterKey,
  dealUnplayedFirst,
  resumeRodeo,
  spreadDeal,
  type RodeoCard,
  type SpreadDealCard,
} from "@/lib/guess/rodeo";
import { decodeServedDeck } from "@/lib/guess/rodeoServed";
import { dealRound } from "@/lib/guess/showdown";

interface SharedCase {
  name: string;
  description: string;
  first: SpreadDealCard[];
  rest: SpreadDealCard[];
  expected_ids: string[];
}

describe("Call 384 (#15868): website spreadDeal parity with shared/guess/deal_cases_call384.json", () => {
  const casesPath = path.resolve(__dirname, "../../../shared/guess/deal_cases_call384.json");
  const payload = JSON.parse(fs.readFileSync(casesPath, "utf8")) as { cases: SharedCase[] };

  it("matches every case in shared/guess/deal_cases_call384.json", () => {
    expect(payload.cases.length).toBeGreaterThanOrEqual(12);
    for (const c of payload.cases) {
      const dealt = spreadDeal(c.first, c.rest);
      expect(dealt.map((card) => card.id)).toEqual(c.expected_ids);
    }
  });

  it("falls back to market id then card id when cluster is absent", () => {
    expect(cardClusterKey({ id: "srv-1", cluster: "event:10", marketId: 99 })).toBe("event:10");
    expect(cardClusterKey({ id: "srv-1b", cluster: " event:10 ", marketId: 99 })).toBe(" event:10 ");
    expect(cardClusterKey({ id: "srv-2", cluster: "  ", marketId: 99 })).toBe("99");
    expect(cardClusterKey({ id: "srv-3", market_id: "105" })).toBe("105");
    expect(cardClusterKey({ id: "srv-4" })).toBe("srv-4");
  });

  it("preserves cluster and market_id in decodeServedDeck when provided", () => {
    const rawCards = Array.from({ length: 20 }, (_, i) => ({
      id: `srv-${i + 1}`,
      market_id: 200 + i,
      topic: ["Sports", "Screen and music", "Space and tech", "World and money"][i % 4],
      cluster: i === 0 ? " event:500 " : i === 1 ? "event:500" : `market:${200 + i}`,
      prompt: `Owls finish ahead of Stags in fixture ${i + 1}.`,
      sub: "Conference standings",
      answer: 52,
    }));
    const deck = decodeServedDeck({ read_at: "2025-12-10T12:00:00Z", cards: rawCards });
    expect(deck).not.toBeNull();
    expect(deck!.cards[0].cluster).toBe(" event:500 ");
    expect(deck!.cards[1].cluster).toBe("event:500");
    expect(deck!.cards[0].marketId).toBe("200");
  });

  it("dealUnplayedFirst, dealRound, and resumeRodeo enforce cluster uniqueness and <=3 per topic in a 10-card block", () => {
    const bank: RodeoCard[] = [];
    // Front-load 10 same-cluster Sports cards and mix 12 distinct cards so naive shuffle/filter would clump.
    for (let i = 0; i < 6; i += 1) {
      bank.push({
        id: `clu-a-${i}`,
        topic: "Sports",
        cluster: "event:1",
        prompt: `Owls score mark ${i + 1}.`,
        sub: "Title race",
        answer: 45 + i,
      });
    }
    const topics = ["Sports", "Screen and music", "Space and tech", "World and money"] as const;
    for (let i = 0; i < 16; i += 1) {
      bank.push({
        id: `uniq-${i}`,
        topic: topics[i % topics.length],
        cluster: `market:${300 + i}`,
        prompt: `Cedar team reaches milestone ${i + 1}.`,
        sub: "Season total",
        answer: 40 + (i % 20),
      });
    }

    // Deterministic RNG returning 0.99... leaves `dealOrder` in identity order (`0..n-1`).
    const firstTenIndices = dealRound(bank, [], () => 0.9999);
    expect(firstTenIndices).toHaveLength(10);
    const firstTen = firstTenIndices.map((idx) => bank[idx]);
    const clusterCounts = new Map<string, number>();
    const topicCounts = new Map<string, number>();
    for (const c of firstTen) {
      const k = cardClusterKey(c);
      clusterCounts.set(k, (clusterCounts.get(k) ?? 0) + 1);
      topicCounts.set(c.topic, (topicCounts.get(c.topic) ?? 0) + 1);
    }
    expect(Math.max(...clusterCounts.values())).toBe(1);
    expect(Math.max(...topicCounts.values())).toBeLessThanOrEqual(3);

    const resumed = resumeRodeo([], 0, bank, () => 0.9999);
    const rodeoTen = resumed.order.slice(0, 10).map((idx) => bank[idx]);
    expect(new Set(rodeoTen.map(cardClusterKey)).size).toBe(10);

    // Unplayed cards still always precede played cards across `dealUnplayedFirst`.
    const playedIds = bank.slice(0, 5).map((c) => c.id);
    const ordered = dealUnplayedFirst(bank, playedIds, () => 0.9999).map((idx) => bank[idx].id);
    expect(new Set(ordered.slice(-5))).toEqual(new Set(playedIds));
  });

  test("Checker #15868: wrapping full Rodeo bank uses dealUnplayedFirst spacing and avoids repeating the last card", () => {
    const topics = ["Economy", "Tech", "Sports", "Weather"];
    const bank = Array.from({ length: 60 }, (_, idx) => ({
      id: `rodeo-${idx}`,
      cluster: `cluster-${Math.floor(idx / 2)}`,
      topic: topics[idx % topics.length],
    }));

    const playedIds = bank.map((c) => c.id);
    const pageSrc = fs.readFileSync(
      path.join(__dirname, "../../app/guess/rodeo/page.tsx"),
      "utf8",
    );
    expect(pageSrc).not.toContain("dealOrder(");
    expect(pageSrc).toContain("dealUnplayedFirst(");

    let seed = 1337;
    const rng = () => {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      return seed / 4294967296;
    };

    for (let trial = 0; trial < 200; trial += 1) {
      const avoiding = bank[trial % bank.length].id;
      const order = dealUnplayedFirst(bank, playedIds, rng, avoiding);
      const firstTen = order.slice(0, 10).map((idx) => bank[idx]);
      expect(firstTen[0].id).not.toBe(avoiding);
      expect(new Set(firstTen.map(cardClusterKey)).size).toBe(10);
      const topicCounts = new Map<string, number>();
      for (const c of firstTen) {
        topicCounts.set(c.topic, (topicCounts.get(c.topic) ?? 0) + 1);
      }
      expect(Math.max(...topicCounts.values())).toBeLessThanOrEqual(3);
    }
  });
});
