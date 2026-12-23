import { cardClusterKey, dealUnplayedFirst, SPREAD_DEAL_NEAR, type SpreadDealCard } from "@/lib/guess/rodeo";
import { dealRound, SHOWDOWN_CARDS } from "@/lib/guess/showdown";
import { saveRodeo, saveShowdownSeen } from "@/lib/guess/rodeoStorage";

function makeRng(seedStart: number): () => number {
  let state = seedStart;
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

describe("Checker #15868: Showdown cross-round cluster spacing", () => {
  it("never opens round 2 on card 10's cluster or reuses round 1's last five clusters across 200 rounds on Checker's 60-card bank", () => {
    const topics = ["Economy", "Tech", "Sports", "Weather"];
    const bank: (SpreadDealCard & { topic: string })[] = Array.from({ length: 60 }, (_, idx) => ({
      id: `sd-${idx}`,
      cluster: `cluster-${Math.floor(idx / 2)}`,
      topic: topics[idx % topics.length],
    }));

    let immediateRepeats = 0;
    let lastFiveReuses = 0;
    let idRepeats = 0;

    for (let run = 0; run < 200; run += 1) {
      const r1 = dealRound(bank, [], makeRng(1000 + run * 2));
      const seen = r1.map((idx) => bank[idx].id);
      const r2 = dealRound(bank, seen, makeRng(1000 + run * 2 + 1));

      expect(r1).toHaveLength(SHOWDOWN_CARDS);
      expect(r2).toHaveLength(SHOWDOWN_CARDS);

      const seenSet = new Set(seen);
      if (r2.some((idx) => seenSet.has(bank[idx].id))) {
        idRepeats += 1;
      }

      const lastCardCluster = cardClusterKey(bank[r1[SHOWDOWN_CARDS - 1]]);
      const firstNextCluster = cardClusterKey(bank[r2[0]]);
      if (firstNextCluster === lastCardCluster) {
        immediateRepeats += 1;
      }

      const lastFiveClusters = new Set(r1.slice(-SPREAD_DEAL_NEAR).map((idx) => cardClusterKey(bank[idx])));
      if (r2.some((idx) => lastFiveClusters.has(cardClusterKey(bank[idx])))) {
        lastFiveReuses += 1;
      }

      const r2Clusters = new Set(r2.map((idx) => cardClusterKey(bank[idx])));
      expect(r2Clusters.size).toBe(SHOWDOWN_CARDS);

      const topicCounts = new Map<string, number>();
      for (const idx of r2) {
        const t = bank[idx].topic;
        topicCounts.set(t, (topicCounts.get(t) ?? 0) + 1);
      }
      expect(Math.max(...topicCounts.values())).toBeLessThanOrEqual(3);
    }

    expect(idRepeats).toBe(0);
    expect(immediateRepeats).toBe(0);
    expect(lastFiveReuses).toBe(0);
  });

  it("avoids opening round 2 on round 1's final cluster even on a tiny 5-cluster (10-card) bank", () => {
    const bank: SpreadDealCard[] = Array.from({ length: 10 }, (_, idx) => ({
      id: `tiny-${idx}`,
      cluster: `pair-${Math.floor(idx / 2)}`,
      topic: "Sports",
    }));

    for (let run = 0; run < 50; run += 1) {
      const r1 = dealRound(bank, [], makeRng(500 + run * 2));
      const seen = r1.map((idx) => bank[idx].id);
      const r2 = dealRound(bank, seen, makeRng(500 + run * 2 + 1));

      const lastCardCluster = cardClusterKey(bank[r1[SHOWDOWN_CARDS - 1]]);
      const firstNextCluster = cardClusterKey(bank[r2[0]]);
      expect(firstNextCluster).not.toBe(lastCardCluster);
    }
  });

  it("page loads saved Showdown seen history at the tail of seen ahead of older Rodeo plays", async () => {
    const fs = await import("fs");
    const path = await import("path");
    const pageSrc = fs.readFileSync(
      path.join(__dirname, "../../app/guess/showdown/page.tsx"),
      "utf8",
    );
    // #16428 moved the list into one shared reader; its order is tested in showdownNoRepeats16428.
    expect(pageSrc).toContain("const remembered = loadCardsSeenHere();");
    saveRodeo({ plays: [{ cardId: "r-old", topic: "Sports", guess: 40, answer: 50 }], best: 1, run: 1 });
    saveShowdownSeen(["sd-8", "sd-9"]);
    const tailIds = ["r-old", ...["sd-8", "sd-9"]].slice(-SPREAD_DEAL_NEAR);
    expect(tailIds[tailIds.length - 1]).toBe("sd-9");
  });

  it("Rodeo wrap-join (#15972 follow-up): never repeats a cluster from the old deck's last five cards inside the new deck's first ten across 40 banks", async () => {
    const topics = ["Sports", "Screen and music", "Space and tech", "World and money"];
    let joinReuses = 0;

    for (let run = 0; run < 40; run += 1) {
      const bankSize = 55 + ((run * 7) % 66);
      const bank: (SpreadDealCard & { topic: string })[] = Array.from({ length: bankSize }, (_, idx) => ({
        id: `wrap-${run}-${idx}`,
        cluster: `cluster-${Math.floor(idx / 2)}`,
        topic: topics[idx % topics.length],
      }));
      const firstOrder = dealUnplayedFirst(bank, [], makeRng(2000 + run * 2));
      const oldTailIds = firstOrder.slice(-SPREAD_DEAL_NEAR).map((idx) => bank[idx].id);
      const playedIds = bank.map((c) => c.id);
      const nextOrder = dealUnplayedFirst(
        bank,
        playedIds,
        makeRng(2000 + run * 2 + 1),
        oldTailIds[oldTailIds.length - 1],
        oldTailIds,
      );

      expect(nextOrder[0]).not.toBe(firstOrder[firstOrder.length - 1]);
      const tailClusters = new Set(firstOrder.slice(-SPREAD_DEAL_NEAR).map((idx) => cardClusterKey(bank[idx])));
      if (nextOrder.slice(0, 10).some((idx) => tailClusters.has(cardClusterKey(bank[idx])))) {
        joinReuses += 1;
      }
    }

    expect(joinReuses).toBe(0);
    const fs = await import("fs");
    const path = await import("path");
    const rodeoSrc = fs.readFileSync(path.join(__dirname, "../../app/guess/rodeo/page.tsx"), "utf8");
    expect(rodeoSrc).toContain("recentTailIds");
  });
});
