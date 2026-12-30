/**
 * #16554 / #12288: from what the server sends to the table that a reader sees. The file of cases is
 * written by the server's own test (`backend/tests/test_rank_table_payload_16554.py`), so the two
 * sides cannot keep different rules. All names and numbers are made up.
 */
import { readFileSync } from "fs";
import { join } from "path";
import { renderToStaticMarkup } from "react-dom/server";

import RankTableFromPayload from "@/components/RankTableFromPayload";
import { rankBoardGap, rankTable } from "@/lib/rankTable";
import { rankBoardFromPayload, type RankPayload, type RankTablePayload } from "@/lib/rankTablePayload";

type Pair = [number, number];
const FILE = JSON.parse(
  readFileSync(join(__dirname, "../../backend/tests/fixtures/rank_table_16554.json"), "utf8"),
) as { payload: RankTablePayload; cases: { rows: Pair[][]; highest: Pair[]; outside: number; everybody: number[]; gap: string | null }[] };

const PAYLOAD = FILE.payload;
const UNTIL = Date.parse(PAYLOAD.good_until);
const NOW = UNTIL - 60_000;
const FIRST = "The card for #1";

const html = (payload: RankPayload | null | undefined, now = NOW, art?: (key: string) => string) =>
  renderToStaticMarkup(
    <RankTableFromPayload payload={payload} now={now} otherwise={<p>{FIRST}</p>} art={art} />,
  );
const isTable = (markup: string) => {
  // Either the whole table or the whole other card, never both and never nothing.
  expect(markup.includes("<table")).toBe(!markup.includes(FIRST));
  return markup.includes("<table");
};

const before = process.env.NEXT_PUBLIC_RANK_TABLE;
beforeEach(() => {
  process.env.NEXT_PUBLIC_RANK_TABLE = "1";
});
afterAll(() => {
  if (before === undefined) delete process.env.NEXT_PUBLIC_RANK_TABLE;
  else process.env.NEXT_PUBLIC_RANK_TABLE = before;
});

test("the switch is off until it is set to 1", () => {
  expect(isTable(html(PAYLOAD))).toBe(true);
  for (const value of [undefined, "", "0", "true", "false"]) {
    if (value === undefined) delete process.env.NEXT_PUBLIC_RANK_TABLE;
    else process.env.NEXT_PUBLIC_RANK_TABLE = value;
    expect(isTable(html(PAYLOAD))).toBe(false);
  }
});

test("every number in the table is the whole percent that was sent, under its own place", () => {
  const table = rankTable(rankBoardFromPayload(PAYLOAD, NOW)!)!;
  expect(table.columns.map(({ marketId }) => marketId)).toEqual(PAYLOAD.places.map((p) => p.market_id));
  const sent = [...PAYLOAD.rows].sort((a, b) => b.chances[0].probability - a.chances[0].probability);
  expect(table.rows.map((row) => [row.name, ...row.cells.map((cell) => cell.label)])).toEqual(
    sent.map((row) => [row.name, ...row.chances.map((chance) => `${chance.rendered_percent}%`)]),
  );
  // The example is one where rounding here would print something else.
  const sentPercents = PAYLOAD.rows.flatMap((row) => row.chances);
  expect(sentPercents.some((c) => Math.round(c.probability * 100) !== c.rendered_percent)).toBe(true);
  const markup = html(PAYLOAD);
  PAYLOAD.places.forEach(({ market_id }) => expect(markup).toContain(`href="/futures/${market_id}"`));
  expect(markup).toContain(PAYLOAD.period);
});

test("the server and the website decide the same about every case", () => {
  const decide = ({ rows, highest, outside, everybody }: (typeof FILE.cases)[number]) => {
    const chance = ([probability, rendered_percent]: Pair) => ({ probability, rendered_percent });
    const payload: RankTablePayload = {
      ...PAYLOAD,
      most_outside: outside,
      places: highest.map((top, i) => ({ place: i + 1, market_id: `${i + 1}`, highest: chance(top), total: everybody[i] })),
      rows: rows.map((row, i) => ({ name: `Song ${i}`, detail: null, art_key: null, chances: row.map(chance) })),
    };
    const gap = rankBoardGap(rankBoardFromPayload(payload, NOW)!);
    expect(isTable(html(payload))).toBe(gap === null);
    return gap;
  };
  expect(FILE.cases.length).toBeGreaterThan(200);
  expect(FILE.cases.map(decide)).toEqual(FILE.cases.map(({ gap }) => gap));
});

test("somebody who is not in the table can't have more than one place either", () => {
  // Leads #2 and #3 with 60% each and has 5% for #1: 125% in all. With 30% for #3 it is 95%.
  expect(isTable(html({ ...PAYLOAD, most_outside: 1.25 }))).toBe(false);
  expect(isTable(html({ ...PAYLOAD, most_outside: 0.95 }))).toBe(true);
});

test("a place whose whole list is over 102% gives no table, however little the rows have", () => {
  const withTotal = (total: number) => {
    const payload = structuredClone(PAYLOAD);
    payload.places[1].total = total;
    return payload;
  };
  expect(isTable(html(withTotal(1.64)))).toBe(false);
  expect(isTable(html(withTotal(1)))).toBe(true);
});

test("a table that is kept open or cached is dropped when its readings are too old", () => {
  expect(isTable(html(PAYLOAD, UNTIL - 1))).toBe(true);
  expect(isTable(html(PAYLOAD, UNTIL))).toBe(false);
  expect(isTable(html({ ...PAYLOAD, good_until: "soon" }))).toBe(false);
  expect(isTable(html(PAYLOAD, Number.NaN))).toBe(false);
});

test("no payload, or the server's own no, gives the card for #1", () => {
  const no: RankPayload = { kind: "ranked_fallback", market_id: "101", reason: "stale" };
  for (const payload of [no, null, undefined]) {
    expect(html(payload)).toBe(`<p>${FIRST}</p>`);
  }
});

describe("a payload that lost something on the way", () => {
  const cases: Record<string, (p: RankTablePayload) => void> = {
    "a chance": (p) => { p.rows[1].chances[1] = null as never; },
    "the last chance of a row": (p) => { p.rows[2].chances.pop(); },
    "the highest chance of a place": (p) => { p.places[2].highest = null as never; },
    "the place #2": (p) => { p.places.splice(1, 1); },
    "the favorite": (p) => { p.rows.shift(); },
    "the total of a place": (p) => { delete (p.places[2] as Partial<RankTablePayload["places"][number]>).total; },
    "what somebody outside the table has": (p) => { delete (p as Partial<RankTablePayload>).most_outside; },
  };
  test.each(Object.entries(cases))("%s", (_name, change) => {
    const payload = structuredClone(PAYLOAD);
    change(payload);
    expect(isTable(html(payload))).toBe(false);
  });
});

test("a picture and a second line are drawn only where they are sent", () => {
  const payload = structuredClone(PAYLOAD);
  payload.rows[0].art_key = "cover-1";
  payload.rows[0].detail = "The Calders";
  const markup = html(payload, NOW, (key) => `[${key}]`);
  expect(markup.match(/\[cover-1\]/g)).toHaveLength(1);
  expect(markup.match(/The Calders/g)).toHaveLength(1);
  expect(html(payload)).not.toContain("cover-1");
});
