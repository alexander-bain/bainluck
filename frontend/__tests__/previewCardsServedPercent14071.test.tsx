/**
 * #14071: item 11. The cards nobody gets yet (kernels and Forms Lab sheets) print the whole
 * percent that the server sends, the one on the market's own page. They round by themselves
 * only where none is sent. An open chance never reads 0% or 100%.
 */
import { renderToStaticMarkup } from "react-dom/server";
import type { ReactElement } from "react";

import { renderNflPlayoffsLookSheetDeckItem } from "@/components/discover/forms/NflPlayoffsLookSheet";
import { renderLookSheetCardBySpec } from "@/components/discover/forms/VisualFormLookSheet";
import { ClaimKernel } from "@/components/discover/kernels/ClaimKernel";
import { ContainerKernel } from "@/components/discover/kernels/ContainerKernel";
import { DuelKernel } from "@/components/discover/kernels/DuelKernel";
import { FieldKernel } from "@/components/discover/kernels/FieldKernel";
import { QuantityKernel } from "@/components/discover/kernels/QuantityKernel";
import * as nfl from "@/lib/discover/nflPlayoffsLookSheet";
import {
  VISUAL_FORM_LOOK_SHEET_CARDS,
  VISUAL_FORM_SHEET_2_CARDS,
  PAIRED_METRIC_REGISTER,
  type PairedMetricSet,
  type PairedSubjectEntry,
} from "@/lib/discover/visualForms";

const words = (html: string) =>
  html
    .replace(/<[^>]*>/g, " ")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/\s+/g, " ");
const percents = (html: string) => words(html).match(/[<>]?\d+%/g) ?? [];
const draw = (node: ReactElement) => renderToStaticMarkup(node);

const COMMON = {
  state: "upcoming" as const,
  categorySlug: "culture",
  categoryLabel: "Culture",
  categoryEmoji: "🎭",
};

/** Each kernel with one chance, and the percent sent for it. */
const KERNELS: Record<string, (chance: number, served?: number | null) => ReactElement> = {
  claim: (probability, renderedPercent) => (
    <ClaimKernel {...COMMON} title="Ashfern wins" probability={probability} renderedPercent={renderedPercent} />
  ),
  container: (chance, served) => (
    <ContainerKernel
      {...COMMON}
      title="The Ashfern Cup"
      headlinerLabel="Mara Quill wins"
      headlinerProbability={chance}
      headlinerRenderedPercent={served}
      marketCount={3}
    />
  ),
  field: (probability, renderedPercent) => (
    <FieldKernel {...COMMON} title="Ashfern winner" entrants={[{ name: "Mara Quill", probability, renderedPercent }]} />
  ),
  "the rest of a field": (chance, served) => (
    <FieldKernel {...COMMON} title="Ashfern winner" entrants={[]} moreCount={4} moreProbability={chance} moreRenderedPercent={served} />
  ),
  quantity: (probability, renderedPercent) => (
    <QuantityKernel {...COMMON} title="Ashfern goals" rungs={[{ key: 5, label: "5+", value: 5, probability, renderedPercent }]} />
  ),
};

describe.each(Object.entries(KERNELS))("the %s kernel", (_name, kernel) => {
  test.each([
    [0.52, 50, "50%"],
    [0.52, null, "52%"],
    [0.52, undefined, "52%"],
    [0.285, null, "29%"],
    [0.004, 0, "<1%"],
    [0.004, null, "<1%"],
    [0.996, 100, ">99%"],
    [0.996, null, ">99%"],
  ])("a chance of %p sent as %p reads %p", (chance, served, text) => {
    expect(percents(draw(kernel(chance, served)))).toEqual([text]);
  });
});

test("the bar beside a percent is as long as the percent", () => {
  for (const name of ["claim", "field", "quantity"]) {
    expect(draw(KERNELS[name](0.52, 40))).toContain("width:40%");
    expect(draw(KERNELS[name](0.52))).toContain("width:52%");
  }
});

describe("the duel kernel", () => {
  const duel = (away: number, home: number, sent: [number?, number?] = []) =>
    percents(
      draw(
        <DuelKernel
          {...COMMON}
          awayTeam="Dorrin Rams"
          homeTeam="Ashfern Owls"
          awayProb={away}
          homeProb={home}
          awayRenderedPercent={sent[0]}
          homeRenderedPercent={sent[1]}
        />,
      ),
    );

  test("prints the pair that is sent", () => {
    expect(duel(0.44, 0.56, [43, 57])).toEqual(["43%", "57%"]);
  });

  test("rounds the two sides together when a pair is not sent", () => {
    for (let away = 5; away < 1000; away += 5) {
      const sides = duel(away / 1000, 1 - away / 1000).map((text) => Number(text.replace(/\D/g, "")));
      if (away >= 10 && away <= 990) expect([away, sides[0] + sides[1]]).toEqual([away, 100]);
    }
    expect(duel(0.375, 0.625, [40])).toEqual(duel(0.375, 0.625));
    expect(duel(0.003, 0.997)).toEqual(["<1%", ">99%"]);
  });
});

/** Every row of the football sheet that carries a chance, with the names of its chances. */
function chanceRows(): Array<[nfl.ServedPercents, string[]]> {
  const found: Array<[nfl.ServedPercents, string[]]> = [];
  const walk = (value: unknown) => {
    if (Array.isArray(value)) value.forEach(walk);
    else if (value && typeof value === "object") {
      const names = Object.entries(value)
        .filter(([key, v]) => /prob(ability)?$/.test(key) && typeof v === "number")
        .map(([key]) => key);
      if (names.length) found.push([value as nfl.ServedPercents, names]);
      Object.values(value).forEach(walk);
    }
  };
  walk(Object.values(nfl).filter((value) => typeof value === "object"));
  return found;
}

function sendEverywhere<T>(percent: number, read: () => T): T {
  const rows = chanceRows();
  rows.forEach(([row, names]) => {
    row.rendered_percents = Object.fromEntries(names.map((name) => [name, percent]));
  });
  try {
    return read();
  } finally {
    rows.forEach(([row]) => delete row.rendered_percents);
  }
}

/** Every chance 1.1 points lower: enough to change its own rounding, never the order. */
function withLowerChances<T>(read: () => T): T {
  const rows = chanceRows().map(
    ([row, names]) => [row as Record<string, unknown>, names, { ...row } as Record<string, unknown>] as const,
  );
  rows.forEach(([row, names]) => names.forEach((name) => (row[name] = (row[name] as number) - 0.011)));
  try {
    return read();
  } finally {
    rows.forEach(([row, names, before]) => names.forEach((name) => (row[name] = before[name])));
  }
}

describe("the football look sheet", () => {
  const sections = nfl.NFL_PLAYOFFS_LOOK_SHEET_ITEMS.map((item) => item.item_key);
  const section = (key: string) =>
    draw(<>{renderNflPlayoffsLookSheetDeckItem(key, { defaultDrawerOpen: true })}</>);

  test.each(sections)("%s prints every percent as it is sent", (key) => {
    const count = (html: string, text: string) => percents(html).filter((p) => p === text).length;
    const at37 = sendEverywhere(37, () => section(key));
    const at41 = sendEverywhere(41, () => section(key));
    expect(count(at37, "37%")).toBeGreaterThan(3);
    // Whatever else is printed is typed out in the sheet, so it does not follow the percent
    // that is sent, and it does not follow the chance itself either.
    const others = (html: string, sent: string) => percents(html).filter((p) => p !== sent);
    expect(others(at41, "41%")).toEqual(others(at37, "37%"));
    const lower = withLowerChances(() => sendEverywhere(37, () => section(key)));
    expect(percents(lower)).toEqual(percents(at37));
  });

  test("a row without sent percents uses the shared rounding, two sides together", () => {
    const row = { left: 0.625, right: 0.375, small: 0.003, large: 0.998, none: null };
    expect(nfl.shownPair(row, "left", "right").map(({ text }) => text)).toEqual(["63%", "37%"]);
    expect(nfl.shownPercent(row, "small")).toEqual({ pct: 0, text: "<1%" });
    expect(nfl.shownPercent(row, "large").text).toBe(">99%");
    expect(nfl.shownPercent(row, "none").text).toBe("Not listed");
    const half = { ...row, rendered_percents: { left: 70 } };
    expect(nfl.shownPair(half, "left", "right").map(({ pct }) => pct)).toEqual([63, 37]);
  });

  test("a club that missed the playoffs reads Out, not 0%", () => {
    const club = nfl.NFL_PLAYOFFS_TO_SUPER_BOWL_CLUBS[0];
    const chance = club.make_playoffs_probability;
    club.make_playoffs_probability = 0.2;
    let html: string;
    try {
      html = draw(<>{renderNflPlayoffsLookSheetDeckItem(sections[0], { simulateSettled: true })}</>);
    } finally {
      club.make_playoffs_probability = chance;
    }
    expect(words(html)).toContain(" Out ");
    expect(percents(html)).not.toContain("0%");
  });
});

describe("the paired-bar look sheet", () => {
  const entry = (place: number, first: number, second: number, sent: [number, number]): PairedSubjectEntry => ({
    subject_key: `film-${place}`,
    subject: ["Paper Harbor", "The Long Ferry", "Ashfern", "Lantern", "Dorrin", "Varn"][place],
    detail: "Made up",
    stage_1_market_id: 100 + place,
    stage_1_outcome: "Yes",
    stage_1_probability: first,
    stage_1_rendered_percent: sent[0],
    stage_1_settled_state: null,
    stage_2_market_id: 200,
    stage_2_outcome: "Yes",
    stage_2_probability: second,
    stage_2_rendered_percent: sent[1],
    art: null,
  });
  const specs = [...VISUAL_FORM_LOOK_SHEET_CARDS, ...VISUAL_FORM_SHEET_2_CARDS];
  const model: PairedMetricSet = PAIRED_METRIC_REGISTER["oscars-2027-best-picture"];
  const card = (form: string, entries: PairedSubjectEntry[]) =>
    draw(
      <>
        {renderLookSheetCardBySpec(specs.find((spec) => spec.form.form_id === form)!, {
          pairedMetricSet: { ...model, entries },
        })}
      </>,
    );

  test("the lead is the difference of the two percents on the card", () => {
    // 52 and 29.6 are 22 apart. The page prints 48 and 28, which are 20 apart.
    const html = card("leader_and_chasers_split", [
      entry(0, 0.9, 0.52, [90, 48]),
      entry(1, 0.8, 0.296, [80, 28]),
      entry(2, 0.7, 0.2, [70, 19]),
    ]);
    expect(words(html)).toContain("+20 pts ahead of #2");
    expect(percents(html)).toEqual(expect.arrayContaining(["48%", "28%"]));
  });

  test("a film is put in the group that its printed percent belongs to", () => {
    // 74.6 is printed as 74, below the cut-off of 75, and 9.6 as 9, below 10.
    const html = card("ballot_quadrant_map", [
      entry(0, 0.9, 0.5, [90, 50]),
      entry(1, 0.746, 0.2, [74, 20]),
      entry(2, 0.8, 0.096, [80, 9]),
    ]);
    const group = (name: string) => words(html.split('data-testid="quadrant-').find((part) => part.startsWith(name)) ?? "");
    expect(group("favorites")).toContain("Paper Harbor");
    expect(group("likely-nominees")).toContain("The Long Ferry");
    expect(group("safe-nominees")).toContain("Ashfern");
    expect(group("favorites")).not.toMatch(/The Long Ferry|Ashfern/);
  });
});
