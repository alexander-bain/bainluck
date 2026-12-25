/**
 * #9401 — a market whose title names one of its own DATE legs headlines that
 * leg, not the price leader.
 *
 * Production 2026-09-28 16:0xZ, 390px, Discover page one, the Middle East
 * bundle, row 5, verbatim:
 *
 *     Will Iran target an Arab country by September 30, 2026?
 *     October 31 · Resolves within a week                       64%
 *
 * The 64% is the October 31 leg. The September 30 leg (the date the title asks
 * about) traded at 28.5%, served `rendered_percent: 29`.
 *
 * The fixture is that bundle, verbatim (`fixtures/heroTitleDateLeg9401.json`).
 * The render arm goes through the real entry point:
 * `DiscoverCard -> ThemeBundleCard -> FuturesCompactRow`.
 */

import { renderToStaticMarkup } from "react-dom/server";
import React from "react";
import type { FeedBundleData, FeedFuturesData, FeedItem } from "@/lib/types";
import { heroOutcome } from "@/lib/discover/heroOutcome";
import fixture from "../fixtures/heroTitleDateLeg9401.json";

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a>,
}));
jest.mock("next/image", () => ({
  __esModule: true,
  default: ({ alt }: { alt: string }) => <img alt={alt} />,
}));
jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: () => {} }),
}));

import DiscoverCard from "../../components/DiscoverCard";
import { FuturesCompactRow } from "../../components/discover/FuturesCard";

function bundle(): FeedItem {
  const item = JSON.parse(JSON.stringify(fixture.middle_east)) as FeedItem;
  // #9642: a collapsed bundle now seats three rows (selected design A), and the
  // specimen was row 5 — behind "All N markets". Hoist the two rows under test
  // into the peek so the render arms still go through the real entry point; the
  // members themselves stay verbatim.
  const data = item.data as unknown as FeedBundleData;
  const members = data.items as unknown as FeedItem[];
  const underTest = (m: FeedItem) => [ARAB, IRAQ].includes((m.data as FeedFuturesData).name);
  (data as unknown as { items: FeedItem[] }).items = [...members.filter(underTest), ...members.filter((m) => !underTest(m))];
  return item;
}

function member(item: FeedItem, id: number): FeedFuturesData {
  const items = (item.data as unknown as FeedBundleData).items as unknown as FeedItem[];
  const found = items.find((m) => (m.data as FeedFuturesData).id === id);
  if (!found) throw new Error(`member ${id} not in fixture`);
  return found.data as FeedFuturesData;
}

/** The text of the rendered row whose title is `title`, tags stripped. */
function rowText(html: string, title: string): string {
  const text = html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
  const at = text.indexOf(title);
  if (at < 0) throw new Error(`row "${title}" not rendered`);
  return text.slice(at, at + title.length + 80);
}

const ARAB = "Will Iran target an Arab country by September 30, 2026?";
const IRAQ = "Will Iran target Iraq?";

const CAPTURED_AT = new Date("2026-09-28T16:00:00Z");

beforeEach(() => {
  jest.useFakeTimers({ now: CAPTURED_AT });
});

afterEach(() => {
  jest.useRealTimers();
});

describe("#9401 — the hero is the date leg the title names", () => {
  it("the fixture still carries the defect's shape (price leader is NOT the named leg)", () => {
    const data = member(bundle(), 60634731);
    expect(data.name).toBe(ARAB);
    expect(data.top_outcomes?.[0]?.name).toBe("October 31");
    expect(data.top_outcomes?.map((o) => o.name)).toContain("September 30");
  });

  it("heroOutcome picks the September 30 leg when told the title", () => {
    const data = member(bundle(), 60634731);
    expect(heroOutcome(data.top_outcomes, data.name)?.name).toBe("September 30");
    // Strawman: without the title the old answer comes back.
    expect(heroOutcome(data.top_outcomes)?.name).toBe("October 31");
  });

  it("the rendered row prints 29%, not 64%", () => {
    const html = renderToStaticMarkup(<DiscoverCard groupedItem={{ type: "single", item: bundle() }} positionIndex={0} />);
    const row = rowText(html, ARAB);
    expect(row).toMatch(/29%/);
    expect(row).not.toMatch(/64%/);
    expect(row).not.toMatch(/October 31/);
  });

  it("CONTROL: a title with no date keeps the served leader (Iraq row, October 31 · 65%)", () => {
    const html = renderToStaticMarkup(<DiscoverCard groupedItem={{ type: "single", item: bundle() }} positionIndex={0} />);
    const row = rowText(html, IRAQ);
    expect(row).toMatch(/October 31/);
    expect(row).toMatch(/65%/);
  });
});

describe("#9401 — what the title rule refuses", () => {
  const legs = [
    { name: "October 31", probability: 0.635 },
    { name: "September 30", probability: 0.285 },
    { name: "September 15", probability: 0.089 },
  ];

  it("accepts a trailing year on the outcome and an abbreviated month in the title", () => {
    const withYear = [{ name: "October 31", probability: 0.6 }, { name: "Sep 30, 2026", probability: 0.3 }];
    expect(heroOutcome(withYear, "Will X happen before Sept. 30?")?.name).toBe("Sep 30, 2026");
  });

  it("needs a deadline preposition: a date elsewhere in the title does not count", () => {
    expect(heroOutcome(legs, "#1 Free App on September 30?")?.name).toBe("October 31");
  });

  it("the day must match, not just the month", () => {
    expect(heroOutcome(legs, "Will X happen by September 3?")?.name).toBe("October 31");
  });

  it("two legs reading the same date is not resolvable — served leader stays", () => {
    const twin = [...legs, { name: "September 30", probability: 0.3 }];
    expect(heroOutcome(twin, "by September 30?")?.name).toBe("October 31");
  });

  it("an unpriced named leg keeps the served leader", () => {
    const unpriced = [legs[0], { name: "September 30", probability: null }];
    expect(heroOutcome(unpriced, "by September 30?")?.name).toBe("October 31");
  });

  it("an outcome that merely STARTS with the date is not the date", () => {
    const worded = [{ name: "No", probability: 0.88 }, { name: "September 30 or later", probability: 0.12 }];
    expect(heroOutcome(worded, "by September 30?")?.name).toBe("No");
  });

  it("the UX-P238 negation swap still works with a title passed", () => {
    const pair = [{ name: "No", probability: 0.88 }, { name: "Yes", probability: 0.12 }];
    expect(heroOutcome(pair, "Houthis enter Aden by October 31, 2026?")?.name).toBe("Yes");
  });
});

describe("#16628 — FuturesCompactRow keeps named first and fourth deadlines", () => {
  function makeDateRow(title: string, pFirst: number, pSecond: number): FeedFuturesData {
    const rungs = [
      { label: "March 31, 2027", value: 20270331, probability: pFirst, source: "date_bucket" },
      { label: "June 30, 2027", value: 20270630, probability: pSecond, source: "date_bucket" },
      { label: "September 30, 2027", value: 20270930, probability: 0.71, source: "date_bucket" },
      { label: "December 31, 2027", value: 20271231, probability: 0.86, source: "date_bucket" },
    ];
    const top_outcomes = [...rungs]
      .sort((a, b) => b.probability - a.probability)
      .slice(0, 3)
      .map((r) => ({ name: r.label, probability: r.probability }));
    return {
      id: 99001,
      name: title,
      source: "kalshi",
      sources: ["kalshi"],
      source_count: 1,
      status: "open",
      top_outcomes,
      outcome_count: 4,
      discover_card: {
        suggested_format: "threshold_heatmap",
        threshold_points: rungs,
      },
    } as unknown as FeedFuturesData;
  }

  function renderCompact(data: FeedFuturesData): string {
    const item = { type: "futures", score: 10, data } as unknown as FeedItem;
    const html = renderToStaticMarkup(<FuturesCompactRow item={item} data={data} />);
    return html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
  }

  it.each(["by", "before", "through"])("keeps 1st-position named deadline (%s December 31) at 86%", (prep) => {
    const lo = renderCompact(makeDateRow(`Will Harbor Film release ${prep} December 31?`, 0.18, 0.42));
    const hi = renderCompact(makeDateRow(`Will Harbor Film release ${prep} December 31?`, 0.18, 0.54));
    expect(lo).toContain("86%");
    expect(lo).not.toContain("71%");
    expect(hi).toContain("86%");
    expect(hi).not.toContain("54%");
  });

  it.each(["by", "before", "through"])("selects 4th-position named deadline (%s March 31) outside top_outcomes", (prep) => {
    const lo = renderCompact(makeDateRow(`Will Beacon Film release ${prep} March 31?`, 0.18, 0.42));
    const hi = renderCompact(makeDateRow(`Will Beacon Film release ${prep} March 31?`, 0.32, 0.42));
    expect(lo).toContain("18%");
    expect(lo).not.toContain("71%");
    expect(hi).toContain("32%");
    expect(hi).not.toContain("71%");
  });

  it("keeps middle named deadline and unnamed ladder controls", () => {
    const middle = renderCompact(makeDateRow("Will Cedar Film release by June 30?", 0.18, 0.42));
    expect(middle).toContain("42%");
    const unnamedLo = renderCompact(makeDateRow("When will Cedar Film release?", 0.18, 0.42));
    const unnamedHi = renderCompact(makeDateRow("When will Cedar Film release?", 0.18, 0.54));
    expect(unnamedLo).toContain("71%");
    expect(unnamedHi).toContain("54%");
  });

  it("matches explicit year when same month/day appears in two years", () => {
    const rungs = [
      { label: "March 31, 2027", value: 20270331, probability: 0.32, source: "date_bucket" },
      { label: "June 30, 2027", value: 20270630, probability: 0.55, source: "date_bucket" },
      { label: "September 30, 2027", value: 20270930, probability: 0.71, source: "date_bucket" },
      { label: "March 31, 2028", value: 20280331, probability: 0.86, source: "date_bucket" },
    ];
    const data = {
      id: 99002,
      name: "Will Harbor Film release by March 31, 2027?",
      source: "kalshi",
      sources: ["kalshi"],
      source_count: 1,
      status: "open",
      top_outcomes: [...rungs]
        .sort((a, b) => b.probability - a.probability)
        .slice(0, 3)
        .map((r) => ({ name: r.label, probability: r.probability })),
      outcome_count: 4,
      discover_card: {
        suggested_format: "threshold_heatmap",
        threshold_points: rungs,
      },
    } as unknown as FeedFuturesData;
    const html = renderCompact(data);
    expect(html).toContain("32%");
    expect(html).not.toContain("86%");
  });

  it("matches ordinal date suffixes and compatible 'By' prefix on outcome", () => {
    const rungs = [
      { label: "By October 15th, 2027", value: 20271015, probability: 0.32, source: "date_bucket" },
      { label: "November 15, 2027", value: 20271115, probability: 0.71, source: "date_bucket" },
      { label: "December 15, 2027", value: 20271215, probability: 0.86, source: "date_bucket" },
    ];
    const data = {
      id: 99003,
      name: "Will Harbor Film release by October 15th, 2027?",
      source: "kalshi",
      sources: ["kalshi"],
      source_count: 1,
      status: "open",
      top_outcomes: rungs.slice().reverse().map((r) => ({ name: r.label, probability: r.probability })),
      outcome_count: 3,
      discover_card: { suggested_format: "threshold_heatmap", threshold_points: rungs },
    } as unknown as FeedFuturesData;
    const html = renderCompact(data);
    expect(html).toContain("32%");
    expect(html).not.toContain("71%");
    // Incompatible qualifier ("before" vs "By") must not match or substitute another deadline's chance.
    const incompatible = { ...data, name: "Will Harbor Film release before October 15th, 2027?" } as unknown as FeedFuturesData;
    const incompatibleHtml = renderCompact(incompatible);
    expect(incompatibleHtml).not.toContain("71%");
    expect(incompatibleHtml).not.toContain("32%");
  });

  it("withholds substitute chance for unavailable explicit year and colliding yearless deadlines", () => {
    const rungs = [
      { label: "March 31, 2027", value: 20270331, probability: 0.18, source: "date_bucket" },
      { label: "June 30, 2027", value: 20270630, probability: 0.32, source: "date_bucket" },
      { label: "October 15, 2027", value: 20271015, probability: 0.71, source: "date_bucket" },
      { label: "December 31, 2027", value: 20271231, probability: 0.86, source: "date_bucket" },
    ];
    const missingYear = {
      id: 99004,
      name: "Will Ashfern premiere by June 30, 2029?",
      source: "kalshi",
      sources: ["kalshi"],
      source_count: 1,
      status: "open",
      top_outcomes: rungs.slice().reverse().slice(0, 3).map((r) => ({ name: r.label, probability: r.probability })),
      outcome_count: 4,
      discover_card: { suggested_format: "threshold_heatmap", threshold_points: rungs },
    } as unknown as FeedFuturesData;
    expect(heroOutcome(missingYear.top_outcomes, missingYear.name)).toBeUndefined();
    const missingHtml = renderCompact(missingYear);
    expect(missingHtml).not.toContain("71%");
    expect(missingHtml).not.toContain("86%");
    expect(missingHtml).not.toContain("32%");

    const collidingRungs = [
      { label: "March 31, 2027", value: 20270331, probability: 0.18, source: "date_bucket" },
      { label: "June 30, 2027", value: 20270630, probability: 0.32, source: "date_bucket" },
      { label: "June 30, 2028", value: 20280630, probability: 0.71, source: "date_bucket" },
      { label: "December 31, 2028", value: 20281231, probability: 0.86, source: "date_bucket" },
    ];
    const colliding = {
      ...missingYear,
      id: 99005,
      name: "Will Ashfern premiere by June 30?",
      top_outcomes: collidingRungs.slice().reverse().slice(0, 3).map((r) => ({ name: r.label, probability: r.probability })),
      discover_card: { suggested_format: "threshold_heatmap", threshold_points: collidingRungs },
    } as unknown as FeedFuturesData;
    const collidingHtml = renderCompact(colliding);
    expect(collidingHtml).not.toContain("71%");
    expect(collidingHtml).not.toContain("32%");
    expect(collidingHtml).not.toContain("86%");
  });

  it("handles 'On or before' / 'Prior to' qualifiers and pre-truncation duplicateDateMonthDays", () => {
    const makePrefixed = (title: string, prefix: string) => {
      const rungs = [
        { label: `${prefix} March 31, 2030`, value: 20300331, probability: 0.16, source: "date_bucket" },
        { label: `${prefix} June 30, 2030`, value: 20300630, probability: 0.32, source: "date_bucket" },
        { label: `${prefix} October 15, 2030`, value: 20301015, probability: 0.71, source: "date_bucket" },
        { label: `${prefix} December 31, 2030`, value: 20301231, probability: 0.86, source: "date_bucket" },
      ];
      return {
        id: 99006,
        name: title,
        source: "kalshi",
        sources: ["kalshi"],
        source_count: 1,
        status: "open",
        top_outcomes: rungs.slice().reverse().slice(0, 3).map((r) => ({ name: r.label, probability: r.probability })),
        outcome_count: 4,
        discover_card: { suggested_format: "threshold_heatmap", threshold_points: rungs },
      } as unknown as FeedFuturesData;
    };
    expect(renderCompact(makePrefixed("Will Harbor open by June 30, 2030?", "On or before"))).toContain("32%");
    expect(renderCompact(makePrefixed("Will Harbor open before June 30, 2030?", "Prior to"))).toContain("32%");
    expect(renderCompact(makePrefixed("Will Harbor open on or before June 30, 2030?", "On or before"))).toContain("32%");
    expect(renderCompact(makePrefixed("Will Harbor open on or before June 30, 2030?", "By"))).toContain("32%");
    expect(renderCompact(makePrefixed("Will Harbor open on or before June 30, 2030?", "Before"))).not.toContain("32%");
    expect(renderCompact(makePrefixed("Will Harbor open prior to June 30, 2030?", "Prior to"))).toContain("32%");
    expect(renderCompact(makePrefixed("Will Harbor open prior to June 30, 2031?", "Prior to"))).not.toContain("71%");
    expect(renderCompact(makePrefixed("Will Harbor open by June 30, 2030?", "Prior to"))).not.toContain("71%");
    expect(renderCompact(makePrefixed("Will Harbor open by June 30, 2035?", "On or before"))).not.toContain("71%");

    // Pre-truncation metadata hides no second year across the 12-point cut.
    const truncated = {
      id: 99007,
      name: "Will Harbor open by Jan 15?",
      source: "kalshi",
      sources: ["kalshi"],
      source_count: 1,
      status: "open",
      top_outcomes: [
        { name: "Apr 15, 2031", probability: 0.70 },
        { name: "Mar 15, 2031", probability: 0.66 },
        { name: "Feb 15, 2031", probability: 0.62 },
      ],
      outcome_count: 16,
      discover_card: {
        suggested_format: "threshold_heatmap",
        threshold_points: [{ label: "Jan 15, 2030", value: 20300115, probability: 0.10, source: "date_bucket" }],
        threshold_points_truncated: true,
        duplicate_date_month_days: ["jan 15"],
      },
    } as unknown as FeedFuturesData;
    const truncHtml = renderCompact(truncated);
    expect(truncHtml).not.toContain("10%");
    expect(truncHtml).not.toContain("70%");

    // "or earlier" / "or before" inclusive outcome suffixes match inclusive titles and withhold strict/absent years.
    for (const suf of ["or earlier", "or before"]) {
      const sRungs = [
        { label: `March 31, 2030 ${suf}`, value: 20300331, probability: 0.16, source: "date_bucket" },
        { label: `June 30, 2030 ${suf}`, value: 20300630, probability: 0.32, source: "date_bucket" },
        { label: `October 15, 2030 ${suf}`, value: 20301015, probability: 0.71, source: "date_bucket" },
        { label: `December 31, 2030 ${suf}`, value: 20301231, probability: 0.86, source: "date_bucket" },
      ];
      const sData = {
        ...truncated,
        id: 99008,
        name: "Will Harbor open by June 30, 2030?",
        outcome_count: 4,
        top_outcomes: sRungs.slice().reverse().slice(0, 3).map((r) => ({ name: r.label, probability: r.probability })),
        discover_card: { suggested_format: "threshold_heatmap", threshold_points: sRungs },
      } as unknown as FeedFuturesData;
      expect(renderCompact(sData)).toContain("32%");
      expect(renderCompact({ ...sData, name: "Will Harbor open before June 30, 2030?" } as unknown as FeedFuturesData)).not.toContain("71%");
      expect(renderCompact({ ...sData, name: "Will Harbor open by June 30, 2031?" } as unknown as FeedFuturesData)).not.toContain("71%");
    }

    // Older pre-fix capture lacking duplicate_date_month_days with outcome_count > served rungs -> withhold yearless.
    const oldCapture = {
      ...truncated,
      id: 99009,
      discover_card: {
        suggested_format: "threshold_heatmap",
        threshold_points: [
          { label: "Jan 15, 2030", value: 20300115, probability: 0.10, source: "date_bucket" },
          { label: "Feb 15, 2030", value: 20300215, probability: 0.14, source: "date_bucket" },
        ],
      },
    } as unknown as FeedFuturesData;
    expect(renderCompact(oldCapture)).not.toContain("10%");
    expect(renderCompact(oldCapture)).not.toContain("70%");

    // Absent yearless day (July 1 vs June 30), truncated missing week, and null-quoted matched deadline -> withhold.
    const fourDates = [
      { label: "March 31, 2030", value: 20300331, probability: 0.16, source: "date_bucket" },
      { label: "June 30, 2030", value: 20300630, probability: 0.30, source: "date_bucket" },
      { label: "October 15, 2030", value: 20301015, probability: 0.50, source: "date_bucket" },
      { label: "December 31, 2030", value: 20301231, probability: 0.86, source: "date_bucket" },
    ];
    const absentDay = {
      ...truncated,
      id: 99010,
      name: "Will Harbor open by July 1?",
      outcome_count: 4,
      top_outcomes: fourDates.slice().reverse().slice(0, 3).map((r) => ({ name: r.label, probability: r.probability })),
      discover_card: { suggested_format: "threshold_heatmap", threshold_points: fourDates },
    } as unknown as FeedFuturesData;
    expect(renderCompact(absentDay)).not.toContain("50%");
    expect(renderCompact(absentDay)).not.toContain("86%");

    const nullDates = fourDates.map((r, i) => (i === 1 ? { ...r, probability: null } : r));
    const nullQuoted = {
      ...absentDay,
      id: 99011,
      name: "Will Harbor open by June 30, 2030?",
      top_outcomes: nullDates.filter((r) => r.probability !== null).reverse().map((r) => ({ name: r.label, probability: r.probability })),
      discover_card: { suggested_format: "threshold_heatmap", threshold_points: nullDates },
    } as unknown as FeedFuturesData;
    expect(heroOutcome(nullDates.map((r) => ({ name: r.label, probability: r.probability })), nullQuoted.name)).toBeUndefined();
    expect(renderCompact(nullQuoted)).not.toContain("50%");
    expect(renderCompact({ ...nullQuoted, name: "Will Harbor open by June 30?" } as unknown as FeedFuturesData)).not.toContain("50%");

    // Month-only date_bucket ladder (0 explicit days) with requested day filtered out -> withhold.
    const monthOnly = {
      ...absentDay,
      id: 99012,
      name: "Will Ashfern premiere before April 15, 2030?",
      outcome_count: 5,
      top_outcomes: [
        { name: "Before October 2030", probability: 0.82 },
        { name: "Before July 2030", probability: 0.55 },
        { name: "Before June 2030", probability: 0.40 },
      ],
      discover_card: {
        suggested_format: "threshold_heatmap",
        threshold_points: [
          { label: "Before January 2030", value: 20300100, probability: 0.15, source: "date_bucket" },
          { label: "Before April 2030", value: 20300400, probability: 0.25, source: "date_bucket" },
          { label: "Before June 2030", value: 20300600, probability: 0.40, source: "date_bucket" },
          { label: "Before July 2030", value: 20300700, probability: 0.55, source: "date_bucket" },
          { label: "Before October 2030", value: 20301000, probability: 0.82, source: "date_bucket" },
        ],
      },
    } as unknown as FeedFuturesData;
    expect(renderCompact(monthOnly)).not.toContain("55%");
    expect(renderCompact(monthOnly)).not.toContain("82%");
    expect(renderCompact({ ...monthOnly, name: "Will Ashfern premiere before April 15?" } as unknown as FeedFuturesData)).not.toContain("55%");
  });

  test("month-only and year-only questions match exact rung or withhold, and numeric ladders stay clear", () => {
    const monthPriced = {
      id: 99020,
      name: "Will Ashfern premiere before April 2030?",
      category: "entertainment",
      outcome_count: 5,
      top_outcomes: [
        { name: "Before October 2030", probability: 0.82 },
        { name: "Before July 2030", probability: 0.55 },
        { name: "Before June 2030", probability: 0.40 },
      ],
      discover_card: {
        suggested_format: "threshold_heatmap",
        threshold_points: [
          { label: "Before January 2030", value: 20300100, probability: 0.15, source: "date_bucket" },
          { label: "Before April 2030", value: 20300400, probability: 0.30, source: "date_bucket" },
          { label: "Before June 2030", value: 20300600, probability: 0.40, source: "date_bucket" },
          { label: "Before July 2030", value: 20300700, probability: 0.55, source: "date_bucket" },
          { label: "Before October 2030", value: 20301000, probability: 0.82, source: "date_bucket" },
        ],
      },
    } as unknown as FeedFuturesData;
    expect(renderCompact(monthPriced)).toContain("30%");
    expect(renderCompact(monthPriced)).not.toContain("55%");

    const monthMissing = {
      ...monthPriced,
      id: 99021,
      outcome_count: 4,
      discover_card: {
        suggested_format: "threshold_heatmap",
        threshold_points: [
          { label: "Before January 2030", value: 20300100, probability: 0.15, source: "date_bucket" },
          { label: "Before June 2030", value: 20300600, probability: 0.40, source: "date_bucket" },
          { label: "Before July 2030", value: 20300700, probability: 0.55, source: "date_bucket" },
          { label: "Before October 2030", value: 20301000, probability: 0.82, source: "date_bucket" },
        ],
      },
    } as unknown as FeedFuturesData;
    expect(renderCompact(monthMissing)).not.toContain("55%");
    expect(renderCompact(monthMissing)).not.toContain("82%");

    const monthNull = {
      ...monthPriced,
      id: 99022,
      discover_card: {
        suggested_format: "threshold_heatmap",
        threshold_points: [
          { label: "Before January 2030", value: 20300100, probability: 0.15, source: "date_bucket" },
          { label: "Before April 2030", value: 20300400, probability: null, source: "date_bucket" },
          { label: "Before June 2030", value: 20300600, probability: 0.40, source: "date_bucket" },
          { label: "Before July 2030", value: 20300700, probability: 0.55, source: "date_bucket" },
          { label: "Before October 2030", value: 20301000, probability: 0.82, source: "date_bucket" },
        ],
      },
    } as unknown as FeedFuturesData;
    expect(renderCompact(monthNull)).not.toContain("55%");
    expect(renderCompact(monthNull)).not.toContain("82%");

    for (const prefix of ["Before ", ""]) {
      const yrPts = [
        { label: `${prefix}2029`, value: 20290100, probability: 0.15, source: "date_bucket" },
        { label: `${prefix}2030`, value: 20300100, probability: 0.30, source: "date_bucket" },
        { label: `${prefix}2031`, value: 20310100, probability: 0.40, source: "date_bucket" },
        { label: `${prefix}2032`, value: 20320100, probability: 0.55, source: "date_bucket" },
        { label: `${prefix}2033`, value: 20330100, probability: 0.82, source: "date_bucket" },
      ];
      const yrData = {
        ...monthPriced,
        id: 99023,
        name: "Will Ashfern premiere before 2030?",
        top_outcomes: yrPts.slice().reverse().slice(0, 3).map((r) => ({ name: r.label, probability: r.probability })),
        discover_card: { suggested_format: "threshold_heatmap", threshold_points: yrPts },
      } as unknown as FeedFuturesData;
      expect(renderCompact(yrData)).toContain("30%");
      const yrMissing = {
        ...yrData,
        outcome_count: 4,
        discover_card: { suggested_format: "threshold_heatmap", threshold_points: yrPts.filter((r) => !r.label.includes("2030")) },
      } as unknown as FeedFuturesData;
      expect(renderCompact(yrMissing)).not.toContain("55%");
      const yrNull = {
        ...yrData,
        discover_card: { suggested_format: "threshold_heatmap", threshold_points: yrPts.map((r) => (r.label.includes("2030") ? { ...r, probability: null } : r)) },
      } as unknown as FeedFuturesData;
      expect(renderCompact(yrNull)).not.toContain("55%");
    }

    // >12 numeric ladder mentioning "by 2030" must NOT withhold.
    const numericPts = Array.from({ length: 13 }, (_, i) => ({
      label: `Above ${(i + 1) * 10}`,
      value: (i + 1) * 10,
      probability: 0.5,
      source: "threshold",
    }));
    const numericData = {
      id: 99024,
      name: "Will Harbor hit a record by 2030?",
      category: "entertainment",
      outcome_count: 13,
      top_outcomes: [{ name: "Above 100", probability: 0.6 }],
      discover_card: { suggested_format: "threshold_heatmap", threshold_points: numericPts, threshold_points_truncated: true },
    } as unknown as FeedFuturesData;
    expect(renderCompact(numericData)).toContain("50%");
    expect(renderCompact(numericData)).toContain("Above 80");
  });

  test("yearless rung placed outside requested year is withheld on compact row", () => {
    const basePts = [
      { label: "March 10", value: 20300310, probability: 0.12, source: "date_bucket" },
      { label: "January 15, 2031", value: 20310115, probability: 0.35, source: "date_bucket" },
      { label: "June 1, 2031", value: 20310601, probability: 0.53, source: "date_bucket" },
      { label: "August 1, 2031", value: 20310801, probability: 0.69, source: "date_bucket" },
      { label: "December 1, 2031", value: 20311201, probability: 0.77, source: "date_bucket" },
    ];
    const mk = (pts: typeof basePts) =>
      ({
        id: 99030,
        name: "Will Northern Clock premiere by March 10, 2031?",
        category: "entertainment",
        outcome_count: pts.length,
        top_outcomes: pts.slice().reverse().slice(0, 3).map((r) => ({ name: r.label, probability: r.probability })),
        discover_card: { suggested_format: "threshold_heatmap", threshold_points: pts },
      }) as unknown as FeedFuturesData;

    // Absent 2031 target -> withhold (never show March 10 at 12%)
    expect(renderCompact(mk(basePts))).not.toContain("12%");
    expect(renderCompact(mk(basePts))).not.toContain("77%");

    // Chronological order check even when `value` is omitted
    const noValPts = basePts.map(({ value: _v, ...rest }) => rest);
    expect(renderCompact(mk(noValPts as typeof basePts))).not.toContain("12%");

    // Incompatible strict 2031 option -> still withhold
    const incompatPts = [
      ...basePts.slice(0, 2),
      { label: "Before March 10, 2031", value: 20310310, probability: 0.44, source: "date_bucket" },
      ...basePts.slice(2),
    ];
    expect(renderCompact(mk(incompatPts))).not.toContain("12%");
    expect(renderCompact(mk(incompatPts))).not.toContain("44%");

    // Exact compatible 2031 option -> wins
    const exactPts = [
      ...basePts.slice(0, 2),
      { label: "By March 10, 2031", value: 20310310, probability: 0.44, source: "date_bucket" },
      ...basePts.slice(2),
    ];
    expect(renderCompact(mk(exactPts))).toContain("44%");
  });

  test("ISO, day-first, and slash date notations match exact target or withhold", () => {
    for (const [prep, outPrefix] of [
      ["before", "Before"],
      ["prior to", "Before"],
      ["by", "By"],
      ["through", "By"],
      ["on or before", "By"],
    ] as const) {
      const pts = [
        { label: `${outPrefix} 2031`, value: 20310100, probability: 0.12, source: "date_bucket" },
        { label: `${outPrefix} April 2031`, value: 20310400, probability: 0.25, source: "date_bucket" },
        { label: `${outPrefix} April 15, 2031`, value: 20310415, probability: 0.33, source: "date_bucket" },
        { label: `${outPrefix} June 2031`, value: 20310600, probability: 0.45, source: "date_bucket" },
        { label: `${outPrefix} September 2031`, value: 20310900, probability: 0.63, source: "date_bucket" },
        { label: `${outPrefix} 2032`, value: 20320100, probability: 0.82, source: "date_bucket" },
      ];
      const mk = (title: string, p: Array<{ label: string; value: number; probability: number | null; source: string }>) =>
        ({
          id: 99040,
          name: title,
          category: "entertainment",
          outcome_count: p.length,
          top_outcomes: p.filter((r) => r.probability !== null).slice().reverse().slice(0, 3).map((r) => ({ name: r.label, probability: r.probability })),
          discover_card: { suggested_format: "threshold_heatmap", threshold_points: p },
        }) as unknown as FeedFuturesData;

      for (const dateStr of ["April 15, 2031", "2031-04-15", "15 April 2031", "15th April 2031", "4/15/2031", "04/15/2031", "4/15/31", "04/15/31", "15/4/31", "4-15-31"]) {
        const title = `Will Northern Clock premiere ${prep} ${dateStr}?`;
        const priced = renderCompact(mk(title, pts));
        expect(priced).toContain("33%");
        expect(priced).not.toContain("12%");
        expect(priced).not.toContain("63%");

        const updated = renderCompact(mk(title, pts.map((r) => (r.label.includes("April 15, 2031") ? { ...r, probability: 0.39 } : r))));
        expect(updated).toContain("39%");

        const missing = renderCompact(mk(title, pts.filter((r) => !r.label.includes("April 15, 2031"))));
        expect(missing).not.toContain("12%");
        expect(missing).not.toContain("63%");

        const nullQuoted = renderCompact(mk(title, pts.map((r) => (r.label.includes("April 15, 2031") ? { ...r, probability: null } : r))));
        expect(nullQuoted).not.toContain("12%");
        expect(nullQuoted).not.toContain("63%");
      }
    }

    // Outcome-side ISO / day-first / slash labels
    const altPts = [
      { label: "Before 2031-04-15", value: 20310415, probability: 0.33, source: "date_bucket" },
      { label: "Before 15 June 2031", value: 20310615, probability: 0.45, source: "date_bucket" },
      { label: "Before 9/30/2031", value: 20310930, probability: 0.63, source: "date_bucket" },
    ];
    const mkAlt = (title: string) =>
      ({
        id: 99041,
        name: title,
        category: "entertainment",
        outcome_count: 3,
        top_outcomes: altPts.slice().reverse().map((r) => ({ name: r.label, probability: r.probability })),
        discover_card: { suggested_format: "threshold_heatmap", threshold_points: altPts },
      }) as unknown as FeedFuturesData;
    expect(renderCompact(mkAlt("Will Northern Clock premiere before April 15, 2031?"))).toContain("33%");
    expect(renderCompact(mkAlt("Will Northern Clock premiere before June 15, 2031?"))).toContain("45%");
    expect(renderCompact(mkAlt("Will Northern Clock premiere before September 30, 2031?"))).toContain("63%");

    const shortOutPts = [
      { label: "Before 4/15/31", value: 20310415, probability: 0.33, source: "date_bucket" },
      { label: "Before 15/6/31", value: 20310615, probability: 0.45, source: "date_bucket" },
    ];
    const mkShortAlt = (title: string) =>
      ({
        id: 99043,
        name: title,
        category: "entertainment",
        outcome_count: 2,
        top_outcomes: shortOutPts.slice().reverse().map((r) => ({ name: r.label, probability: r.probability })),
        discover_card: { suggested_format: "threshold_heatmap", threshold_points: shortOutPts },
      }) as unknown as FeedFuturesData;
    expect(renderCompact(mkShortAlt("Will Northern Clock premiere before April 15, 2031?"))).toContain("33%");
    expect(renderCompact(mkShortAlt("Will Northern Clock premiere before June 15, 2031?"))).toContain("45%");

    // Malformed ISO must NOT partially match "Before 2031" (12%).
    const badIso = {
      id: 99042,
      name: "Will Northern Clock premiere before 2031-99-99?",
      category: "entertainment",
      outcome_count: 2,
      top_outcomes: [
        { name: "Before 2032", probability: 0.82 },
        { name: "Before 2031", probability: 0.12 },
      ],
      discover_card: {
        suggested_format: "threshold_heatmap",
        threshold_points: [
          { label: "Before 2031", value: 20310100, probability: 0.12, source: "date_bucket" },
          { label: "Before 2032", value: 20320100, probability: 0.82, source: "date_bucket" },
        ],
      },
    } as unknown as FeedFuturesData;
    expect(renderCompact(badIso)).not.toContain("12%");
  });

  test("unrelated duplicate marker does not hide filtered year collision", () => {
    const fullPts = [
      { label: "By April 15, 2030", value: 20300415, probability: 0.12, source: "date_bucket" },
      { label: "By June 22, 2030", value: 20300622, probability: 0.25, source: "date_bucket" },
      { label: "By April 15, 2031", value: 20310415, probability: 0.44, source: "date_bucket" },
      { label: "By June 22, 2031", value: 20310622, probability: 0.61, source: "date_bucket" },
      { label: "By August 30, 2031", value: 20310830, probability: 0.70, source: "date_bucket" },
      { label: "By December 15, 2031", value: 20311215, probability: 0.80, source: "date_bucket" },
    ];
    const top3 = fullPts.slice().reverse().slice(0, 3).map((r) => ({ name: r.label, probability: r.probability }));
    const mk = (title: string, pts: typeof fullPts, dup: string[]) =>
      ({
        id: 99050,
        name: title,
        category: "entertainment",
        outcome_count: 6,
        top_outcomes: top3,
        discover_card: { suggested_format: "threshold_heatmap", threshold_points: pts, duplicate_date_month_days: dup },
      }) as unknown as FeedFuturesData;

    for (const [droppedYear, expYear, expPct] of [
      [2030, 2031, "44%"],
      [2031, 2030, "12%"],
    ] as const) {
      const filtered = fullPts.filter((p) => !p.label.includes(`April 15, ${droppedYear}`));
      const yearless = renderCompact(mk("Will Northern Clock premiere by April 15?", filtered, ["jun 22"]));
      expect(yearless).not.toContain("44%");
      expect(yearless).not.toContain("12%");
      expect(yearless).not.toContain("61%");
      expect(renderCompact(mk(`Will Northern Clock premiere by April 15, ${expYear}?`, filtered, ["jun 22"]))).toContain(expPct);
    }
  });

  test("long truncated+filtered lists withhold yearless titles and omitted 13th yearless rung", () => {
    const base6 = [
      { label: "By April 15, 2030", value: 20300415, probability: 0.12, source: "date_bucket" },
      { label: "By June 22, 2030", value: 20300622, probability: 0.25, source: "date_bucket" },
      { label: "By April 15, 2031", value: 20310415, probability: 0.44, source: "date_bucket" },
      { label: "By June 22, 2031", value: 20310622, probability: 0.61, source: "date_bucket" },
      { label: "By August 30, 2031", value: 20310830, probability: 0.70, source: "date_bucket" },
      { label: "By December 15, 2031", value: 20311215, probability: 0.80, source: "date_bucket" },
    ];
    const months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October"];
    const thirdYear = months.map((m, i) => ({
      label: `By ${m} 10, 2032`,
      value: 20320110 + i * 100,
      probability: Math.min(0.95, 0.81 + i * 0.01),
      source: "date_bucket",
    }));

    for (const total of [13, 14, 16]) {
      const full = [...base6, ...thirdYear.slice(0, total - 6)];
      for (const [droppedYear, expYear, expPct] of [
        [2030, 2031, "44%"],
        [2031, 2030, "12%"],
      ] as const) {
        const filtered = full.filter((p) => !p.label.includes(`April 15, ${droppedYear}`));
        const pts12 = filtered.slice(0, 12);
        const top3 = filtered.slice().reverse().slice(0, 3).map((r) => ({ name: r.label, probability: r.probability }));
        const dc = {
          suggested_format: "threshold_heatmap",
          threshold_points: pts12,
          threshold_points_truncated: filtered.length > 12,
          duplicate_date_month_days: ["jun 22"],
        };
        const yearlessData = {
          id: 99060,
          name: "Will Northern Clock premiere by April 15?",
          category: "entertainment",
          outcome_count: total,
          top_outcomes: top3,
          discover_card: dc,
        } as unknown as FeedFuturesData;
        const out = renderCompact(yearlessData);
        expect(out).not.toContain("44%");
        expect(out).not.toContain("12%");

        const explicitData = {
          ...yearlessData,
          name: `Will Northern Clock premiere by April 15, ${expYear}?`,
          top_outcomes: [
            ...top3,
            ...filtered.filter((p) => p.label.includes(`April 15, ${expYear}`)).map((r) => ({ name: r.label, probability: r.probability })),
          ],
        } as unknown as FeedFuturesData;
        expect(renderCompact(explicitData)).toContain(expPct);
      }
    }

    // Cloud B #14077#8035742678: omitted 13th yearless rung "By August 15" (68%) in mixed-year ladder
    const first12 = ["January", "February", "March", "April", "May", "June"].flatMap((m, i) => [
      { label: `By ${m} 10`, value: 20300000 + (i + 1) * 100 + 10, probability: 0.10 + i * 0.08, source: "date_bucket" },
      { label: `By ${m} 20`, value: 20300000 + (i + 1) * 100 + 20, probability: 0.14 + i * 0.08, source: "date_bucket" },
    ]);
    const omittedData = {
      id: 99061,
      name: "Will Northern Clock premiere by 15/8/2031?",
      category: "entertainment",
      outcome_count: 15,
      top_outcomes: [
        { name: "By December 31, 2031", probability: 0.87 },
        { name: "By January 15, 2031", probability: 0.79 },
        { name: "By August 15", probability: 0.68 },
      ],
      discover_card: {
        suggested_format: "threshold_heatmap",
        threshold_points: first12,
        threshold_points_truncated: true,
        duplicate_date_month_days: [],
      },
    } as unknown as FeedFuturesData;
    expect(renderCompact(omittedData)).not.toContain("68%");
    expect(renderCompact(omittedData)).not.toContain("87%");

    const exactData = {
      ...omittedData,
      top_outcomes: [
        { name: "By December 31, 2031", probability: 0.87 },
        { name: "By January 15, 2031", probability: 0.79 },
        { name: "By August 15, 2031", probability: 0.68 },
      ],
    } as unknown as FeedFuturesData;
    expect(renderCompact(exactData)).toContain("68%");
  });

  test("end-of, parenthesized year, distribution_outcomes year evidence, and open-ended interval", () => {
    const pts = [
      { label: "By April 15, 2030", value: 20300415, probability: 0.12, source: "date_bucket" },
      { label: "By April 15, 2031", value: 20310415, probability: 0.33, source: "date_bucket" },
      { label: "By April 2030", value: 20300400, probability: 0.25, source: "date_bucket" },
      { label: "By 2030", value: 20300100, probability: 0.18, source: "date_bucket" },
      { label: "By December 31, 2031", value: 20311231, probability: 0.85, source: "date_bucket" },
    ];
    const mk = (title: string, p: typeof pts, extra?: Record<string, unknown>) =>
      ({
        id: 99070,
        name: title,
        category: "entertainment",
        outcome_count: p.length,
        top_outcomes: [
          { name: p[p.length - 1].label, probability: p[p.length - 1].probability },
          { name: p[1]?.label ?? p[0].label, probability: p[1]?.probability ?? p[0].probability },
        ],
        discover_card: { suggested_format: "threshold_heatmap", threshold_points: p, ...(extra ?? {}) },
      }) as unknown as FeedFuturesData;

    expect(renderCompact(mk("Will Harbor open by the end of April 2030?", pts))).toContain("25%");
    expect(renderCompact(mk("Will Harbor open by the end of 2030?", pts))).toContain("18%");
    expect(renderCompact(mk("Will Harbor open by end of April 15, 2031?", pts))).toContain("33%");
    expect(renderCompact(mk("Will Harbor open by April 15 (2031)?", pts))).toContain("33%");
    expect(renderCompact(mk("Will Harbor open by April 15 (2030)?", pts))).toContain("12%");

    const missing2031 = pts.filter((p) => !p.label.includes("April 15, 2031"));
    expect(renderCompact(mk("Will Harbor open by April 15 (2031)?", missing2031))).not.toContain("12%");

    // Tied 3rd/4th 17-rung ladder: only explicit year in distribution_outcomes
    const first12 = ["January", "February", "March", "April", "May", "June"].flatMap((m, i) => [
      { label: `By ${m} 10`, value: 20300000 + (i + 1) * 100 + 10, probability: 0.10 + i * 0.08, source: "date_bucket" },
      { label: `By ${m} 20`, value: 20300000 + (i + 1) * 100 + 20, probability: 0.14 + i * 0.08, source: "date_bucket" },
    ]);
    const tiedData = {
      id: 99071,
      name: "Will Northern Clock premiere by March 20, 2031?",
      category: "entertainment",
      outcome_count: 17,
      top_outcomes: [
        { name: "By December 20", probability: 0.74 },
        { name: "By November 20", probability: 0.74 },
        { name: "By October 20", probability: 0.74 },
      ],
      discover_card: {
        suggested_format: "threshold_heatmap",
        threshold_points: first12,
        threshold_points_truncated: true,
        duplicate_date_month_days: [],
        distribution_outcomes: [
          { name: "By December 20" },
          { name: "By November 20" },
          { name: "By October 20" },
          { name: "By January 15, 2031" },
        ],
      },
    } as unknown as FeedFuturesData;
    expect(renderCompact(tiedData)).not.toContain("30%");
    expect(renderCompact(tiedData)).not.toContain("74%");
    expect(renderCompact({ ...tiedData, name: "Will Northern Clock premiere by March 20, 2030?" } as unknown as FeedFuturesData)).toContain("30%");

    // Open-ended final interval anchors earlier yearless rungs to 2030
    const openPts = [
      { label: "By March 20", value: 20300320, probability: 0.25, source: "date_bucket" },
      { label: "By June 20", value: 20300620, probability: 0.45, source: "date_bucket" },
      { label: "After December 2030", value: 20310100, probability: 0.75, source: "date_bucket" },
    ];
    const openData = {
      id: 99072,
      name: "Will Northern Clock premiere by March 20, 2031?",
      category: "entertainment",
      outcome_count: 3,
      top_outcomes: openPts.slice().reverse().map((r) => ({ name: r.label, probability: r.probability })),
      discover_card: { suggested_format: "threshold_heatmap", threshold_points: openPts },
    } as unknown as FeedFuturesData;
    expect(renderCompact(openData)).not.toContain("25%");
    expect(renderCompact(openData)).not.toContain("75%");
  });

  test("written ordinal with leading 'the' ('by the 15th of February, 2031?') matches or withholds", () => {
    const baseDates = [
      ["February 15, 2031", 20310215, 0.12],
      ["March 15, 2031", 20310315, 0.25],
      ["April 15, 2031", 20310415, 0.33],
      ["May 15, 2031", 20310515, 0.50],
      ["June 15, 2031", 20310615, 0.63],
      ["July 15, 2031", 20310715, 0.80],
    ] as const;
    for (const [prep, outPrefix] of [
      ["by", "By"],
      ["through", "By"],
      ["on or before", "By"],
      ["before", "Before"],
      ["prior to", "Before"],
    ] as const) {
      const pts = baseDates.map(([d, v, p]) => ({ label: `${outPrefix} ${d}`, value: v, probability: p, source: "date_bucket" }));
      const top3 = pts.slice().reverse().slice(0, 3).map((r) => ({ name: r.label, probability: r.probability }));
      for (const article of ["the ", ""]) {
        const title = `Will Harbor open ${prep} ${article}15th of February, 2031?`;
        const priced = {
          id: 99080,
          name: title,
          category: "entertainment",
          outcome_count: 6,
          top_outcomes: top3,
          discover_card: { suggested_format: "threshold_heatmap", threshold_points: pts },
        } as unknown as FeedFuturesData;
        const html = renderCompact(priced);
        expect(html).toContain("12%");
        expect(html).not.toContain("50%");
        expect(html).not.toContain("63%");

        const missing = {
          ...priced,
          discover_card: { suggested_format: "threshold_heatmap", threshold_points: pts.slice(1) },
        } as unknown as FeedFuturesData;
        expect(renderCompact(missing)).not.toContain("50%");
        expect(renderCompact(missing)).not.toContain("63%");

        const nullPriced = {
          ...priced,
          discover_card: {
            suggested_format: "threshold_heatmap",
            threshold_points: [{ ...pts[0], probability: null }, ...pts.slice(1)],
          },
        } as unknown as FeedFuturesData;
        expect(renderCompact(nullPriced)).not.toContain("50%");
        expect(renderCompact(nullPriced)).not.toContain("63%");
      }
    }
  });
});
