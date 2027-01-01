import {
  dealOrder,
  dealUnplayedFirst,
  resumeRodeo,
  SPREAD_DEAL_BLOCK,
} from "@/lib/guess/rodeo";

const bank = Array.from({ length: 48 }, (_, i) => ({
  id: `synthetic-${i}`,
  topic: `topic-${i % 4}`,
  cluster: `cluster-${i}`,
}));
const indices = bank.map((_, i) => i);
const block = SPREAD_DEAL_BLOCK;

function expectBands(order: number[], ranked: number[]) {
  expect(order).toHaveLength(ranked.length);
  for (let i = 0; i < ranked.length; i += block) {
    expect(order.slice(i, i + block).sort((a, b) => a - b)).toEqual(ranked.slice(i, i + block));
  }
}

test("Rodeo shuffles each ten and the short last band independently on replay", () => {
  const one = resumeRodeo([], 0, bank, () => 0.1).order;
  const two = resumeRodeo([], 0, bank, () => 0.8).order;
  expectBands(one, indices);
  expectBands(two, indices);
  expect(one.slice(0, block)).not.toEqual(two.slice(0, block));
  expect(dealOrder(bank.length, () => 0.1).slice(0, block)).not.toEqual(one.slice(0, block));
});

test("seen and voted-down cards leave no holes in the highest unplayed band", () => {
  const seen = bank.slice(0, 4).map((card) => card.id);
  const down = bank.slice(4, 8).map((card) => card.id);
  const order = dealUnplayedFirst(bank, seen, () => 0.2, undefined, [], down);
  expectBands(order.slice(0, -seen.length), indices.slice(8));
  expectBands(order.slice(-seen.length), indices.slice(0, 4));
});

test("a wrap keeps the best eligible replay band and avoids the previous closer", () => {
  const order = dealUnplayedFirst(bank, bank.map((c) => c.id), () => 0.9999, bank[0].id);
  expectBands(order, indices);
  expect(order[0]).not.toBe(0);
});

test("spacing can replace a duplicate cluster with a card from the next band", () => {
  const collision = bank.map((card, i) => i === 1 ? { ...card, cluster: bank[0].cluster } : card);
  const order = dealUnplayedFirst(collision, [], () => 0.9999);
  expect(order.slice(0, block)).toEqual([0, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
  expect([...order].sort((a, b) => a - b)).toEqual(indices);
});
