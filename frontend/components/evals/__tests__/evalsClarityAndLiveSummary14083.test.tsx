/**
 * @jest-environment jsdom
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: unknown }) =>
    React.createElement("a", { href: String(href), ...rest }, children),
}));
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchCalibration: jest.fn(),
  fetchEvalsLiveSummary: jest.fn(),
}));

import EvalsPage from "@/app/evals/page";
import { mergeWatchersWithLiveSummary } from "@/components/evals/useEvalsLiveSummary";
import { fetchCalibration, fetchEvalsLiveSummary, type EvalsLiveSummaryResponse } from "@/lib/api";
import { PROGRAM_TOP_COPY, STORY_COPY } from "@/lib/evals/copy";
import { calibrationFixture } from "@/lib/evals/fixtures/calibration";
import { NORMAL_CADENCE_LINE, isNormalCalibrationCadence } from "@/lib/evals/forwardRecord";
import { evaluateEvalsFreshness } from "@/lib/evals/freshness";
import { GAPS } from "@/lib/evals/gaps";
import { PROGRAM_ROWS } from "@/lib/evals/programRows";
import { loadWatchers } from "@/lib/evals/watchers";

const fetchCalibrationMock = fetchCalibration as jest.Mock;
const fetchLiveSummaryMock = fetchEvalsLiveSummary as jest.Mock;

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let host: HTMLElement | null = null;

async function mountPage(): Promise<HTMLElement> {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => {
    root?.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
        <EvalsPage />
      </SWRConfig>
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return host;
}

beforeEach(() => {
  fetchCalibrationMock.mockReset();
  fetchLiveSummaryMock.mockReset();
  fetchCalibrationMock.mockResolvedValue(calibrationFixture());
  fetchLiveSummaryMock.mockResolvedValue(null);
});

afterEach(async () => {
  await act(async () => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

describe("/evals clarity, study separation, cadence softening, and live-summary wiring (#14082, #14083)", () => {
  it("separates Live Operating Metrics from Versioned Benchmark Studies with zero amber study warnings", async () => {
    // Evaluate 1 year ahead so recurring sources would be overdue while dated_study entries never alarm.
    const report = evaluateEvalsFreshness(new Date(Date.now() + 365 * 86_400_000));
    const byId = Object.fromEntries(report.entries.map((e) => [e.id, e]));
    expect(byId["cu-scorecard"].kind).toBe("dated_study");
    expect(byId["cu-scorecard"].status).toBe("dated_study");
    expect(byId["cu-repeatability"].kind).toBe("dated_study");
    expect(byId["cu-repeatability"].status).toBe("dated_study");

    const page = await mountPage();
    expect(page.querySelector('[data-evals-metric-group="live"]')).not.toBeNull();
    const studiesGroup = page.querySelector('[data-evals-metric-group="studies"]');
    expect(studiesGroup).not.toBeNull();
    expect(studiesGroup?.textContent).toContain(PROGRAM_TOP_COPY.studiesGroupHeading);

    const studyChips = Array.from(studiesGroup?.querySelectorAll("[data-truth-chip]") ?? []);
    expect(studyChips.length).toBeGreaterThanOrEqual(3);
    for (const chip of studyChips) {
      expect(chip.getAttribute("data-evals-study")).toBe("true");
      expect(chip.querySelector('[data-age-amber="true"]')).toBeNull();
    }

    // Completed market-understanding study is labeled honestly as repeatability.
    const cuStudyCard = studiesGroup?.querySelector('[data-evals-study-card="cu-repeatability"]');
    expect(cuStudyCard).not.toBeNull();
    expect(cuStudyCard?.textContent).toContain("Market understanding repeatability");
    expect(cuStudyCard?.textContent).not.toContain("Market understanding exam");

    // Weekly coverage keeps its recurring age / amber overdue warning, while repeatability stays a study.
    const repChip = page.querySelector('[data-testid="evals-cu-repeatability"] [data-truth-chip]');
    expect(repChip?.getAttribute("data-evals-study")).toBe("true");
    const covChip = page.querySelector('[data-testid="evals-cu-coverage"] [data-truth-chip]');
    expect(covChip).not.toBeNull();
    expect(covChip?.hasAttribute("data-evals-study")).toBe(false);
    expect(covChip?.querySelector('[data-age-amber="true"]')).not.toBeNull();
  });

  it("uses plain reader English for game and market coverage", async () => {
    const page = await mountPage();
    const coverageRow = page.querySelector('[data-evals-program-row="at-least-once"]');
    expect(coverageRow?.textContent).toContain("Full game and market coverage");
    expect(coverageRow?.textContent).not.toContain("Everything our sources list");
    expect(PROGRAM_ROWS.find((r) => r.id === "at-least-once")?.promise).toBe("Full game and market coverage");
  });

  it("explains how sources are combined without unmeasured superiority claims or venue jargon, with a methodology footnote linking to /calibration", async () => {
    const page = await mountPage();
    const block = page.querySelector('[data-evals-chapter="combining"] [data-evals-how-combined]');
    expect(block).not.toBeNull();
    expect(block?.textContent).toContain("How we combine sources into one forecast");
    expect(block?.textContent).toContain(STORY_COPY.combining.howWeCombineBody);

    const combinedText = [
      STORY_COPY.combining.howWeCombineHeading,
      STORY_COPY.combining.howWeCombineBody,
      STORY_COPY.combining.methodologySummary,
      STORY_COPY.combining.methodologyBody,
      block?.textContent ?? "",
    ]
      .join(" ")
      .toLowerCase();

    for (const banned of [
      "more accurate",
      "cancels single-venue blind spots",
      "blind spots",
      "odds sites",
      "combining by track record",
      "track-record weighting",
      "single-venue",
      "venue",
      "prediction markets",
      "sportsbooks",
    ]) {
      expect(combinedText).not.toContain(banned);
    }

    const fold = block?.querySelector("details[data-evals-methodology-fold]");
    expect(fold).not.toBeNull();
    expect(fold?.hasAttribute("open")).toBe(false);
    const link = fold?.querySelector('a[href="/calibration"]');
    expect(link?.textContent).toContain("See the calibration scorecard");
  });

  it("hides unscheduled target:null gaps on public /evals while keeping them in GAPS for /admin", async () => {
    const page = await mountPage();
    const renderedIds = Array.from(page.querySelectorAll("[data-gap-id]")).map((el) =>
      el.getAttribute("data-gap-id")
    );
    expect(renderedIds).toEqual(["cu-entity-linking"]);
    expect(GAPS.some((g) => g.target === null)).toBe(true);
    expect(PROGRAM_ROWS.some((r) => r.plannedOnEvals)).toBe(true);
  });

  it("softens normal <48h settlement cadence while keeping honest stale warning for >=48h drift", async () => {
    expect(
      isNormalCalibrationCadence({
        kind: "frozen-inputs",
        reason: "frozen_over_drift",
        generatedAt: "2024-06-01T12:00:00Z",
        ageS: 600,
        stagedAt: "2024-05-31T18:00:00Z",
        stagedAgeS: 18 * 3600,
        unitsDrifted: 1,
        unitsDriftUnknown: 0,
        unitsBanked: 100,
        producerStalled: false,
        beatsMissed: 0,
        producerProvenCurrent: true,
        stagedReason: null,
      })
    ).toBe(true);

    // Normal <48h cadence on page
    fetchCalibrationMock.mockResolvedValue(
      calibrationFixture({
        availability: "stale",
        producer: { stalled: false, beats_missed: 0, age_s: 300 },
        staged: {
          ...(calibrationFixture().staged as Record<string, unknown>),
          measured: true,
          staged_age_s: 12 * 3600,
          frozen_over_drift: true,
        },
      })
    );
    let page = await mountPage();
    const calm = page.querySelector('[data-testid="evals-top-forward-staleness"]');
    expect(calm?.getAttribute("data-staleness-tone")).toBe("normal");
    expect(calm?.textContent).toBe(NORMAL_CADENCE_LINE);
    expect(calm?.textContent?.toLowerCase()).not.toContain("older");
    await act(async () => root?.unmount());

    // Multi-day (>=48h) drift still shows honest warning headline
    fetchCalibrationMock.mockResolvedValue(
      calibrationFixture({
        availability: "stale",
        producer: { stalled: false, beats_missed: 0, age_s: 300 },
        staged: {
          ...(calibrationFixture().staged as Record<string, unknown>),
          measured: true,
          staged_age_s: 72 * 3600,
          frozen_over_drift: true,
        },
      })
    );
    page = await mountPage();
    const stale = page.querySelector('[data-testid="evals-top-forward-staleness"]');
    expect(stale?.getAttribute("data-staleness-tone")).toBe("stale");
    expect(stale?.textContent).toContain("older");
  });

  it("overlays live operational metrics from GET /api/evals/live-summary and falls back cleanly when null", async () => {
    const livePayload: EvalsLiveSummaryResponse = {
      as_of: "2024-07-15T18:00:00Z",
      watchers: {
        total: 12,
        working: 12,
        overdue: 0,
        stopped: 0,
        unknown: 0,
        items: [
          {
            id: "grid-sentinel-daily",
            state: "closed_fixed",
            run_at: "2024-07-15T17:50:00Z",
            issues: [],
            closed: [12345],
          },
        ],
      },
      speed: {
        seven_day: {
          share_pct: 1.2,
          over_two_sec: 12,
          reads: 1000,
          max_day_share_pct: 2.1,
          window_start: "2024-07-08T18:00:00Z",
          window_end: "2024-07-15T18:00:00Z",
        },
        discover: { share_pct: 0.8 },
        search: { share_pct: 0.2 },
        related_markets: { share_pct: 1.5 },
      },
      coverage: {
        shown: 240,
        listed: 240,
        held: 240,
        games: 15,
        as_of: "2024-07-15T18:00:00Z",
      },
      card_quality: {
        as_of: "2024-07-15T18:00:00Z",
        writer: { thumbs_up_pct: 91.5, thumbs_up: 915, ratings: 1000 },
        scheduled: { thumbs_up_pct: 89.0, thumbs_up: 445, ratings: 500 },
      },
    };
    fetchLiveSummaryMock.mockResolvedValue(livePayload);
    const page = await mountPage();

    const codeRow = page.querySelector('[data-evals-program-row="code-checks"]');
    expect(codeRow?.textContent).toContain("12 of 12 site watchers reporting");
    expect(codeRow?.querySelector('[data-truth-chip][data-truth="live"]')).not.toBeNull();

    const coverageRow = page.querySelector('[data-evals-program-row="at-least-once"]');
    expect(coverageRow?.textContent).toContain("240 of 240");
    expect(coverageRow?.querySelector('[data-truth-chip][data-truth="live"]')).not.toBeNull();

    const speedRow = page.querySelector('[data-evals-program-row="pages-open-fast"]');
    expect(speedRow?.textContent).toContain("1.2%");
    expect(speedRow?.querySelector('[data-truth-chip][data-truth="live"]')).not.toBeNull();

    const cardRow = page.querySelector('[data-evals-program-row="card-quality"]');
    expect(cardRow?.textContent).toContain("91.5%");
    expect(cardRow?.querySelector('[data-truth-chip][data-truth="live"]')).not.toBeNull();

    const merged = mergeWatchersWithLiveSummary(loadWatchers(), livePayload);
    const grid = merged?.watchers.find((w) => w.id === "grid-sentinel-daily");
    expect(grid?.verdict?.state).toBe("closed_fixed");
    expect(grid?.verdict?.runAt).toBe("2024-07-15T17:50:00Z");
  });
});
