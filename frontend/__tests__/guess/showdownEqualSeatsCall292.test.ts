import {
  PURE_LUCK,
  SHOWDOWN_CARDS,
  boardChances,
  placeChancesByCards,
  seededShowdownChanceRandom,
  type Seat,
} from "@/lib/guess/showdown";

describe("#12538 Call 292 — Showdown equal seats show the same integer number", () => {
  it("matches the three Call 292 rounding cases on boardChances", () => {
    // 47.5 / 47.5 / 5.0 -> 48 / 48 / 5 (sum 101; equal seats never split 47/48)
    expect(boardChances([47.5, 47.5, 5.0])).toEqual([48, 48, 5]);
    // 33.4 / 33.4 / 33.2 -> 33 / 33 / 33 (sum 99; equal seats never split 34/33)
    expect(boardChances([33.4, 33.4, 33.2])).toEqual([33, 33, 33]);
    // 61.3 / 30.3 / 8.4 -> 61 / 30 / 9 (unchanged, unique furthest candidate takes +1)
    expect(boardChances([61.3, 30.3, 8.4])).toEqual([61, 30, 9]);
  });

  it("keeps equal human seats identical before card 1 across seeds even if column total is 99 or 101", () => {
    const seats: Seat[] = [
      { name: "Maya", misses: [], isLuck: false },
      { name: "Devon", misses: [], isLuck: false },
      { name: PURE_LUCK, misses: [], isLuck: true },
    ];
    const answers = [18, 29, 37, 44, 52, 58, 63, 71, 77, 84];
    for (let s = 1; s <= 12; s += 1) {
      const out = placeChancesByCards(
        seats,
        SHOWDOWN_CARDS,
        answers,
        seededShowdownChanceRandom(`round-tie-${s}`, 0),
        1000,
      );
      const first = boardChances(out.first);
      const second = boardChances(out.second);
      expect(first[0]).toBe(first[1]);
      expect(second[0]).toBe(second[1]);
      const firstSum = first.reduce((sum, v) => sum + v, 0);
      const secondSum = second.reduce((sum, v) => sum + v, 0);
      expect(firstSum).toBeGreaterThanOrEqual(99);
      expect(firstSum).toBeLessThanOrEqual(101);
      expect(secondSum).toBeGreaterThanOrEqual(99);
      expect(secondSum).toBeLessThanOrEqual(101);
    }
  });
});
