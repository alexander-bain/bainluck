/**
 * #16554: a table of "who is #1, #2 and #3" is drawn from several markets, so it can be wrong in
 * ways that one market can't: two weeks side by side, a favorite left out, a number missing. The
 * table is drawn only from a complete board. Each rule is broken here on its own, on a board that
 * is fine without the break. All names are made up.
 */

import { rankBoardGap, rankTable, type RankBoard, type RankBoardGap } from "@/lib/rankTable";

const chance = (probability: number, renderedPercent?: number) => ({ probability, renderedPercent });

/** Three places and three songs, in no particular order. */
function board(): RankBoard {
  return {
    title: "Songs of the week",
    subject: "Song",
    places: [
      { place: 1, period: "This week", marketId: 101, highest: chance(0.43) },
      { place: 2, period: "This week", marketId: 102, highest: chance(0.32) },
      { place: 3, period: "This week", marketId: 103, highest: chance(0.24) },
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

  it("lists the one whose page reads higher first when two are level for #1", () => {
    const level = broken((b) => { b.rows[0].chances[0] = chance(0.365, 36); b.rows[1].chances[0] = chance(0.365, 37); b.places[0].highest = chance(0.365, 37); });
    expect(rankTable(level)!.rows.map((row) => row.cells[0].label)).toEqual(["37%", "36%", "9%"]);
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
    ["a fourth place, which a phone has no room for", "places", (b) => { b.places.push({ place: 4, period: "This week", marketId: 104, highest: chance(0.1) }); b.rows.forEach((row) => row.chances.push(chance(0.1))); }],
    ["#3 of another week", "period", (b) => { b.places[2].period = "Next week"; }],
    ["one contender", "contenders", (b) => { b.rows = [b.rows[1]]; }],
    ["the same contender twice", "contenders", (b) => { b.rows[2].name = "  paper lanterns"; b.rows[2].detail = "Ines Merrow"; }],
    ["a chance that nobody sent", "chance", (b) => { b.rows[2].chances[1] = null; }],
    ["a chance that is not a number", "chance", (b) => { b.rows[2].chances[1] = chance(NaN); }],
    ["a contender with one place too few", "chance", (b) => { b.rows[2].chances.pop(); }],
    ["a highest chance that nobody sent", "chance", (b) => { b.places[1].highest = null; }],
    ["a highest chance that is not a number", "chance", (b) => { b.places[1].highest = chance(NaN); }],
    ["a place that somebody has already won", "decided", (b) => { b.rows[1].chances = [chance(1), chance(0), chance(0)]; b.places[0].highest = chance(1); }],
    ["a place that somebody outside the table has already won", "decided", (b) => { b.places[2].highest = chance(1); }],
    ["one of two level favorites for #1 left out, whose page reads higher", "favorite", (b) => { b.rows[1].chances[0] = chance(0.435, 43); b.places[0].highest = chance(0.435, 44); }],
    ["the favorite for #1 left out", "favorite", (b) => { b.places[0].highest = chance(0.47); }],
    ["a place with more than 100% in it", "total", (b) => { b.rows[0].chances[0] = chance(0.43); b.rows[2].chances[0] = chance(0.43); }],
    ["a place with more than 100% in it, once the one who leads it from outside the table counts", "total", (b) => { b.rows[0].chances[2] = chance(0.3); b.rows[1].chances[2] = chance(0.29); b.places[2].highest = chance(0.31); }],
    ["a place where every chance came as 0", "chance", (b) => { b.places[2].highest = chance(0); b.rows.forEach((row) => { row.chances[2] = chance(0); }); }],
    ["a contender with more than 100% over the places", "total", (b) => { b.rows[0].chances = [chance(0.4), chance(0.32), chance(0.31)]; }],
  ];

  it.each(cases)("%s", (_name, gap, change) => {
    const incomplete = broken(change);
    expect(rankBoardGap(incomplete)).toBe(gap);
    expect(rankTable(incomplete)).toBeNull();
    expect(rankBoardGap(board())).toBeNull();
  });

  it("a point or two of rounding is not a mistake", () => {
    const rounded = broken((b) => { b.rows[1].chances = [chance(0.61), chance(0.3), chance(0.11)]; b.places[0].highest = chance(0.61); });
    expect(rankBoardGap(rounded)).toBeNull();
  });

  // Somebody who is not in the table has the highest chance of #3, and so a part of #3 too.
  it.each([
    [0.21, null],
    [0.22, null],
    [0.23, null],
    [0.24, "total"],
    [0.26, "total"],
    [0.3, "total"],
  ])("#3 has 79%% in the table and %d outside it: %s", (outside, gap) => {
    const first = [0.28, 0.22, 0.17, 0.12, 0.1, 0.07];
    const second = [0.1, 0.24, 0.18, 0.12, 0.16, 0.12];
    const third = [0.1, 0.12, 0.14, 0.16, 0.13, 0.14];
    const six = broken((b) => {
      b.places.forEach((place, i) => { place.highest = chance([0.28, 0.24, outside][i]); });
      b.rows = first.map((_, i) => ({ name: `Song ${"ABCDEF"[i]}`, chances: [chance(first[i]), chance(second[i]), chance(third[i])] }));
    });
    expect(rankBoardGap(six)).toBe(gap);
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
      b.places[0].highest = chance(0.996);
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
    const outside = broken((b) => { b.places[2].highest = chance(0.27); });
    expect(marked(outside).map((row) => row[2])).toEqual([false, false, false]);
    expect(rankTable(outside)!.elsewhere).toEqual([{ label: "#3", highest: "27%" }]);
    // The server sent 23 for 23.6% in the table, so 24.49% outside it reads higher.
    const byAPoint = broken((b) => { b.places[2].highest = chance(0.2449); b.rows[2].chances[2] = chance(0.236, 23); });
    expect(marked(byAPoint).map((row) => row[2])).toEqual([false, false, false]);
    expect(rankTable(byAPoint)!.elsewhere).toEqual([{ label: "#3", highest: "24%" }]);
  });

  it("goes by the number that the server sent for the one outside the table", () => {
    // 24.5% rounds to 25. That contender's own page says 24.
    const sent = broken((b) => { b.places[2].highest = chance(0.245, 24); });
    expect(marked(sent).map((row) => row[2])).toEqual([false, false, true]);
    expect(rankTable(sent)!.elsewhere).toEqual([]);
    const higher = broken((b) => { b.places[2].highest = chance(0.265, 26); });
    expect(rankTable(higher)!.elsewhere).toEqual([{ label: "#3", highest: "26%" }]);
  });

  it("tells two level contenders apart by the numbers that their pages read", () => {
    // Both have 29.5%. A market shares out 100 whole points, so one page reads 29 and the other 30.
    const level = broken((b) => { b.rows[2].chances[2] = chance(0.295, 29); b.places[2].highest = chance(0.295, 30); });
    expect(marked(level).map((row) => row[2])).toEqual([false, false, false]);
    expect(rankTable(level)!.elsewhere).toEqual([{ label: "#3", highest: "30%" }]);
    // The one outside has a part of the place too: 24 + 21 + 29.5 + 29.5 is more than one place.
    const tooMuch = broken((b) => { b.rows[0].chances[2] = chance(0.24); b.rows[1].chances[2] = chance(0.21); b.rows[2].chances[2] = chance(0.295, 29); b.places[2].highest = chance(0.295, 30); });
    expect(rankBoardGap(tooMuch)).toBe("total");
  });

  it("is on the highest number in the table when the one outside does not print a higher one", () => {
    const sameNumber = broken((b) => { b.places[2].highest = chance(0.244); });
    expect(marked(sameNumber).map((row) => row[2])).toEqual([false, false, true]);
    expect(rankTable(sameNumber)!.elsewhere).toEqual([]);
    // The server sent 25 for the one in the table. The one outside reads 24.
    const lowerNumber = broken((b) => { b.places[2].highest = chance(0.2449); b.rows[2].chances[2] = chance(0.24, 25); });
    expect(marked(lowerNumber).map((row) => row[2])).toEqual([false, false, true]);
    expect(rankTable(lowerNumber)!.elsewhere).toEqual([]);
  });

  it("is on both when two print the same highest number", () => {
    const tie = broken((b) => { b.rows[1].chances[1] = chance(0.318); });
    expect(marked(tie).map((row) => row[1])).toEqual([true, true, false]);
  });

  it("is on nobody when the one outside is ahead by a hundredth of a point and reads higher", () => {
    const close = broken((b) => { b.rows[2].chances[2] = chance(0.1649); b.places[2].highest = chance(0.165); });
    expect(rankTable(close)!.rows.map((row) => row.cells[2].label)).toEqual(["12%", "14%", "16%"]);
    expect(marked(close).map((row) => row[2])).toEqual([false, false, false]);
    expect(rankTable(close)!.elsewhere).toEqual([{ label: "#3", highest: "17%" }]);
  });

  it("survives a server that sent a lower number than the shared rounding gives", () => {
    const sent = broken((b) => { b.rows[1].chances[0] = chance(0.435, 43); b.places[0].highest = chance(0.435); });
    expect(marked(sent).map((row) => row[0])).toEqual([true, false, false]);
    expect(rankTable(sent)!.elsewhere).toEqual([]);
  });

  it("does not trust a highest chance that is lower than one in the table", () => {
    const old = broken((b) => { b.places[1].highest = chance(0.2); });
    expect(marked(old).map((row) => row[1])).toEqual([false, true, false]);
  });
});
