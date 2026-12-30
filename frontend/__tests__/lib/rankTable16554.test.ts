/**
 * #16554: a table of "who is #1, #2 and #3" is drawn from several markets, so it can be wrong in
 * ways that one market can't: two weeks side by side, a favorite left out, a number missing. The
 * table is drawn only from a complete board. Each rule is broken here on its own, on a board that
 * is fine without the break. All names are made up.
 */

import { rankBoardGap, rankTable, type RankBoard, type RankBoardGap } from "@/lib/rankTable";

const chance = (probability: number, renderedPercent?: number) => ({ probability, renderedPercent });

/** Three places, three songs of eight, in no particular order. */
function board(): RankBoard {
  return {
    title: "Songs of the week",
    subject: "Song",
    contenders: 8,
    places: [
      { place: 1, period: "This week", marketId: 101, highest: 0.43 },
      { place: 2, period: "This week", marketId: 102, highest: 0.32 },
      { place: 3, period: "This week", marketId: 103, highest: 0.24 },
    ],
    rows: [
      { name: "Night Ferry", detail: "The Calders", chances: [chance(0.31), chance(0.32), chance(0.14)] },
      { name: "Paper Lanterns", detail: "Ines Merrow", chances: [chance(0.43), chance(0.21), chance(0.12)] },
      { name: "Slow Orbit", detail: "Tamsin Row", chances: [chance(0.09), chance(0.18), chance(0.24)] },
    ],
  };
}

function broken(change: (board: RankBoard) => void): RankBoard {
  const copy = board();
  change(copy);
  return copy;
}

describe("a board that may be drawn (#16554)", () => {
  it("lists the contenders by their chance of #1 and keeps each chance under its own place", () => {
    const table = rankTable(board())!;
    expect(table.columns).toEqual([
      { label: "#1", marketId: 101 },
      { label: "#2", marketId: 102 },
      { label: "#3", marketId: 103 },
    ]);
    expect(table.rows.map((row) => [row.name, ...row.cells.map((cell) => cell.label)])).toEqual([
      ["Paper Lanterns", "43%", "21%", "12%"],
      ["Night Ferry", "31%", "32%", "14%"],
      ["Slow Orbit", "9%", "18%", "24%"],
    ]);
    expect(table.period).toBe("This week");
  });

  it("leaves the caller's own rows in their order", () => {
    const mine = board();
    rankTable(mine);
    expect(mine.rows.map((row) => row.name)).toEqual(["Night Ferry", "Paper Lanterns", "Slow Orbit"]);
  });

  it("may have two places", () => {
    const two = broken((b) => {
      b.places.pop();
      b.rows.forEach((row) => row.chances.pop());
    });
    expect(rankTable(two)!.columns.map((column) => column.label)).toEqual(["#1", "#2"]);
  });
});

describe("a board that is not complete is not drawn (#16554)", () => {
  const cases: [string, RankBoardGap, (board: RankBoard) => void][] = [
    ["#2 and #3 without #1", "places", (b) => { b.places.shift(); b.rows.forEach((row) => row.chances.shift()); }],
    ["#1 and #3 without #2", "places", (b) => { b.places.splice(1, 1); b.rows.forEach((row) => row.chances.splice(1, 1)); }],
    ["#1 alone, which has its own card", "places", (b) => { b.places.length = 1; b.rows.forEach((row) => { row.chances.length = 1; }); }],
    ["a fourth place, which a phone has no room for", "places", (b) => { b.places.push({ place: 4, period: "This week", marketId: 104, highest: 0.1 }); b.rows.forEach((row) => row.chances.push(chance(0.1))); }],
    ["#3 of another week", "period", (b) => { b.places[2].period = "Next week"; }],
    ["one contender", "contenders", (b) => { b.rows = [b.rows[1]]; }],
    ["fewer contenders than rows", "contenders", (b) => { b.contenders = 2; }],
    ["the same contender twice", "contenders", (b) => { b.rows[2].name = "  paper lanterns"; b.rows[2].detail = "Ines Merrow"; }],
    ["a chance that nobody sent", "chance", (b) => { b.rows[2].chances[1] = null; }],
    ["a chance that is not a number", "chance", (b) => { b.rows[2].chances[1] = chance(NaN); }],
    ["a contender with one place too few", "chance", (b) => { b.rows[2].chances.pop(); }],
    ["a highest chance that nobody sent", "chance", (b) => { b.places[1].highest = NaN; }],
    ["a place that somebody has already won", "decided", (b) => { b.rows[1].chances = [chance(1), chance(0), chance(0)]; b.places[0].highest = 1; }],
    ["a place that somebody outside the table has already won", "decided", (b) => { b.places[2].highest = 1; }],
    ["the favorite for #1 left out", "favorite", (b) => { b.places[0].highest = 0.47; }],
    ["a place with more than 100% in it", "total", (b) => { b.rows[0].chances[0] = chance(0.43); b.rows[2].chances[0] = chance(0.43); }],
    ["a contender with more than 100% over the places", "total", (b) => { b.rows[0].chances = [chance(0.4), chance(0.32), chance(0.31)]; }],
  ];

  it.each(cases)("%s", (_name, gap, change) => {
    const incomplete = broken(change);
    expect(rankBoardGap(incomplete)).toBe(gap);
    expect(rankTable(incomplete)).toBeNull();
    expect(rankBoardGap(board())).toBeNull();
  });

  it("a point or two of rounding is not a mistake", () => {
    const rounded = broken((b) => { b.rows[1].chances = [chance(0.61), chance(0.3), chance(0.11)]; b.places[0].highest = 0.61; });
    expect(rankBoardGap(rounded)).toBeNull();
  });

  it("two songs may share a name", () => {
    const namesakes = broken((b) => { b.rows[2].name = "Paper Lanterns"; });
    expect(rankBoardGap(namesakes)).toBeNull();
  });
});

describe("the number in a cell (#16554)", () => {
  it("is the whole percent that the server sent, and else the shared rounding", () => {
    const sent = broken((b) => { b.rows[1].chances[1] = chance(0.215, 21); b.rows[2].chances[1] = chance(0.145); });
    const second = rankTable(sent)!.rows.map((row) => row.cells[1].label);
    expect(second).toEqual(["21%", "32%", "15%"]);
  });

  it("never says 0% or 100% while the place is open", () => {
    const ends = broken((b) => {
      b.rows[1].chances = [chance(0.996, 100), chance(0.004, 0), chance(0)];
      b.rows[0].chances = [chance(0.002, 0), chance(0.32), chance(0.14)];
      b.rows[2].chances = [chance(0.002, 0), chance(0.18), chance(0.24)];
      b.places[0].highest = 0.996;
    });
    expect(rankTable(ends)!.rows[0].cells.map((cell) => cell.label)).toEqual([">99%", "<1%", "<1%"]);
  });
});

describe("the mark for the highest chance of a place (#16554)", () => {
  const marked = (b: RankBoard) => rankTable(b)!.rows.map((row) => row.cells.map((cell) => cell.leads));

  it("is on the contender who leads that place, also when another one leads #1", () => {
    expect(marked(board())).toEqual([
      [true, false, false],
      [false, true, false],
      [false, false, true],
    ]);
    expect(rankTable(board())!.elsewhere).toEqual([]);
  });

  it("is on nobody when somebody outside the table leads, and the table says so", () => {
    const outside = broken((b) => { b.places[2].highest = 0.27; });
    expect(marked(outside).map((row) => row[2])).toEqual([false, false, false]);
    expect(rankTable(outside)!.elsewhere).toEqual([{ label: "#3", highest: "27%" }]);
  });

  it("is on both when two print the same highest number", () => {
    const tie = broken((b) => { b.rows[1].chances[1] = chance(0.318); });
    expect(marked(tie).map((row) => row[1])).toEqual([true, true, false]);
  });

  it("survives a highest chance that was kept with fewer digits", () => {
    const short = broken((b) => { b.rows[1].chances[0] = chance(0.42969); b.places[0].highest = 0.43; });
    expect(rankBoardGap(short)).toBeNull();
    expect(marked(short).map((row) => row[0])).toEqual([true, false, false]);
  });

  it("does not trust a highest chance that is lower than one in the table", () => {
    const old = broken((b) => { b.places[1].highest = 0.2; });
    expect(marked(old).map((row) => row[1])).toEqual([false, true, false]);
  });
});

describe("how much of the list the table shows (#16554)", () => {
  it("says how many contenders there are when it knows", () => {
    expect(rankTable(board())!.shown).toBe("3 of 8, by chance of #1");
    expect(rankTable(broken((b) => { b.contenders = 3; }))!.shown).toBe("All 3, by chance of #1");
    expect(rankTable(broken((b) => { b.contenders = undefined; }))!.shown).toBe("Listed by chance of #1");
  });
});
