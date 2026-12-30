/**
 * #13772: one film's chance at one award show beside its chance at the Oscars.
 * The card's words and links when its two columns are two shows, the section on
 * the Oscars collection page, and the live refresh for a column with two races.
 */
import React from "react";
import { readFileSync } from "fs";
import path from "path";
import { renderToStaticMarkup } from "react-dom/server";
import AwardCategoryPairedCard from "@/components/discover/forms/AwardCategoryPairedCard";
import { pairedMetricSetMarketIds } from "@/lib/pairedMetricStream";
import type { PairedMetricSet } from "@/lib/discover/visualForms";

jest.mock("next/link", () => {
  const R = jest.requireActual<typeof React>("react");
  return {
    __esModule: true,
    default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) =>
      R.createElement("a", { href, ...rest }, children),
  };
});

const OSCARS = 11;
const DRAMA = 22;
const COMEDY = 33;

const film = (subject: string, s1: Partial<PairedMetricSet["entries"][number]>, s2: number) =>
  ({
    subject_key: `film:${subject}`,
    subject,
    detail: "",
    stage_1_market_id: DRAMA,
    stage_1_probability: null,
    stage_2_market_id: OSCARS,
    stage_2_probability: s2,
    ...s1,
  }) as PairedMetricSet["entries"][number];

const set = (over: Partial<PairedMetricSet> = {}): PairedMetricSet => ({
  set_id: "award-shows-2027-made-up",
  category: "entertainment",
  kicker: "BEST PICTURE · ACROSS THE SHOWS",
  title: "Best Picture: one show beside the Oscars",
  subtitle: "",
  stage_1_label: "Globes",
  stage_2_label: "Oscars",
  stage_1_settled_yes_label: "Won",
  stage_1_settled_no_label: "Did not win",
  stage_1_market: { id: DRAMA, source: "kalshi", name: "Drama" },
  stage_2_market: { id: OSCARS, source: "kalshi", name: "Oscars" },
  market_links: [
    { id: OSCARS, label: "Oscars" },
    { id: DRAMA, label: "Golden Globes: Drama" },
    { id: COMEDY, label: "Golden Globes: Musical or Comedy" },
  ],
  compares_shows: true,
  never_blend: true,
  as_of: new Date().toISOString(),
  entries: [
    film("Harbor Lights", { stage_1_probability: 0.47 }, 0.52),
    film("The Quiet Mill", { stage_1_probability: 0.41 }, 0.08),
  ],
  ...over,
});

const draw = (s: PairedMetricSet, currentMarketId?: number) =>
  renderToStaticMarkup(
    <AwardCategoryPairedCard set={s} surface="category" currentMarketId={currentMarketId} />,
  );
const hrefs = (html: string) => Array.from(html.matchAll(/href="([^"]+)"/g), (m) => m[1]);

it("prints both chances and links every race behind them", () => {
  const html = draw(set());
  for (const text of ["47%", "52%", "41%", "8%", "Globes %", "Oscars %"]) expect(html).toContain(text);
  expect(html).toContain("Each show picks its own winner.");
  expect(html).not.toMatch(/nominat/i);
  expect(hrefs(html)).toEqual([`/futures/${OSCARS}`, `/futures/${DRAMA}`, `/futures/${COMEDY}`]);
});

it("never links a page to itself", () => {
  expect(hrefs(draw(set(), COMEDY))).toEqual([`/futures/${OSCARS}`, `/futures/${DRAMA}`]);
});

it("after the first show: a tick, the words for a loss, and both Oscars chances", () => {
  const html = draw(
    set({
      stage_1_settled: true,
      entries: [
        film("Harbor Lights", { missing_stage_1_reason: "Did not win" }, 0.52),
        film("The Quiet Mill", { stage_1_settled_state: "yes", stage_1_probability: 1 }, 0.08),
      ],
    }),
  );
  expect(html).toContain("✓ Won");
  expect(html).toContain("Did not win");
  expect(html).toContain("52%");
  expect(html).toContain("8%");
  expect(html).not.toContain("Eliminated");
});

it("a nomination card keeps its own words and its two links", () => {
  const html = draw(set({ compares_shows: undefined, market_links: undefined }));
  expect(html).toContain("Several contenders are nominated; one wins.");
  expect(hrefs(html)).toEqual([`/futures/${OSCARS}`, `/futures/${DRAMA}`]);
});

it("a price move in either race of a column refreshes the card, until that show is over", () => {
  expect(pairedMetricSetMarketIds([set()]).sort()).toEqual([OSCARS, DRAMA, COMEDY]);
  expect(pairedMetricSetMarketIds([set({ stage_1_settled: true })])).toEqual([OSCARS]);
});

it("the Oscars collection page draws them under their own heading", () => {
  const hub = readFileSync(
    path.join(process.cwd(), "components/collections/CollectionHub.tsx"),
    "utf8",
  );
  const nominated = hub.indexOf("Nominated &amp; Wins by Category");
  const across = hub.indexOf("Across the Award Shows");
  expect(nominated).toBeGreaterThan(-1);
  expect(across).toBeGreaterThan(nominated);
  expect(hub.slice(hub.lastIndexOf("{!machineryReadIncomplete", across), across)).toContain(
    "acrossShowsSets.length > 0",
  );
});
