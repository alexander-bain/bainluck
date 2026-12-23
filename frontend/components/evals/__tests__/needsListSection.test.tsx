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
  fetchEvalsGroupings: jest.fn(),
  fetchEvalsSearch: jest.fn(),
}));

import EvalsPage from "@/app/evals/page";
import NeedsListSection from "@/components/evals/NeedsListSection";
import { fetchCalibration, fetchEvalsGroupings, fetchEvalsSearch } from "@/lib/api";
import { calibrationFixture } from "@/lib/evals/fixtures/calibration";
import { scanEvalsDom } from "@/lib/evals/scanEvalsDom";
import { CARD_QUALITY_14_NIGHTS } from "@/lib/evals/cardQuality";
import { libraryTruth, loadScoreboard } from "@/lib/evals/scoreboard";
import { loadSiblingFamilyExam } from "@/lib/evals/siblingFamilyExam";
import { KALSHI_NBA_COVERAGE } from "@/lib/evals/sourceCoverage";
import { GROUPS_KEPT_BAR_PCT } from "@/lib/evals/bars";
import { MATCHING_AUDIT } from "@/lib/evals/matchingAudit";
import { buildAdminEvalRows } from "@/lib/evals/programRows";
import { SPEED_LOG_SAMPLE } from "@/lib/evals/speed";
import { loadExam } from "@/lib/evals/twinExam";

const fetchCalibrationMock = fetchCalibration as jest.Mock;
const fetchEvalsGroupingsMock = fetchEvalsGroupings as jest.Mock;
const fetchEvalsSearchMock = fetchEvalsSearch as jest.Mock;

/** Made-up grades: 41 of 50 typed searches had the right result first. */
const SEARCH_GRADES = {
  as_of: "2024-06-16T08:00:00Z",
  weighted_by: "search_count",
  practice: { searches: 12, graded: 11, total_weight: 50, right_first: 41, wrong_first: 6, unclear: 2, nothing_shown: 1 },
  held_back: { searches: 4, graded: 0 },
};

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let host: HTMLElement | null = null;

async function mount(node: React.ReactElement): Promise<HTMLElement> {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => {
    root?.render(node);
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return host;
}

describe("/evals eight needs list (#14083)", () => {
  beforeEach(() => {
    fetchCalibrationMock.mockReset();
    fetchCalibrationMock.mockResolvedValue(calibrationFixture());
    fetchEvalsGroupingsMock.mockReset();
    fetchEvalsGroupingsMock.mockResolvedValue({
      as_of: "2024-06-16T08:00:00Z",
      total: 42,
      keep: 18,
      kill: 24,
      keep_rate: 18 / 42,
    });
    fetchEvalsSearchMock.mockReset();
    fetchEvalsSearchMock.mockResolvedValue(SEARCH_GRADES);
  });

  afterEach(async () => {
    await act(async () => root?.unmount());
    host?.remove();
    root = null;
    host = null;
  });

  it("renders all eight areas with plain examples, real dated measures where available, and 'not measured yet' elsewhere", async () => {
    const page = await mount(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
        <EvalsPage />
      </SWRConfig>,
    );

    const section = page.querySelector("[data-evals-needs-list]");
    expect(section).not.toBeNull();
    const rows = Array.from(section?.querySelectorAll("[data-evals-need]") ?? []);
    expect(rows.map((r) => r.getAttribute("data-evals-need"))).toEqual([
      "search",
      "card-quality",
      "visual-variety",
      "discover-order",
      "grouping-creativity",
      "matching",
      "coverage",
      "speed",
    ]);

    expect(section?.textContent).toContain("Card quality");
    expect(section?.textContent).toContain("Grouping creativity");
    expect(section?.textContent).not.toContain("Clear market wording");

    for (const row of rows) {
      const example = row.querySelector("[data-evals-example]");
      expect(example).not.toBeNull();
      expect(example?.textContent).toContain("For example");
    }

    for (const [unmeasuredId, owner] of [["visual-variety", "#14075#14080"], ["discover-order", "#12095"]]) {
      const row = section?.querySelector(`[data-evals-need="${unmeasuredId}"]`);
      expect(row?.textContent).toContain(`not measured yet${owner}`);
      expect(row?.querySelectorAll("[data-evals-figure]")).toHaveLength(0);
    }

    // Search is a weighted share of first places, and says what it does not look at (#14073).
    const search = section?.querySelector('[data-evals-need="search"]');
    expect(search?.textContent).toContain(
      "A person graded the first result for 11 of 12 searches. Weighted by how often each search is typed, the right result was first 82% of the time. Only the first result is graded, so this does not say whether the right one was further down.",
    );
    expect(search?.querySelector('[data-truth-chip][data-truth="live"]')?.getAttribute("data-as-of")).toBe(
      SEARCH_GRADES.as_of,
    );
    expect(search?.textContent).not.toContain("not measured yet");

    const speed = section?.querySelector('[data-evals-need="speed"]');
    expect(speed?.textContent).toContain("3.6% (7,233 of 202,521, highest day 4.7%)");
    expect(speed?.textContent).toContain("clears the five-percent first-step bar");
    expect(speed?.textContent).toContain("3.1% (96 of 3,072)");
    expect(speed?.textContent).toContain("0.7% (6 of 877)");
    expect(speed?.textContent).not.toContain("Sports list");
    expect(speed?.textContent).not.toContain("14 of 174");
    expect(speed?.textContent).toContain("Game page related markets 22.6% (182 of 807) (misses the five-percent bar)");
    expect(speed?.textContent).toContain("leave out streams");
    expect(speed?.textContent).not.toContain("My teams' markets");
    expect(speed?.querySelector('[data-truth-chip][data-truth="last_run"]')?.getAttribute("data-as-of")).toBe(
      SPEED_LOG_SAMPLE.truth.asOf,
    );
    expect(speed?.querySelector("[data-age-days]")).not.toBeNull();
    expect(speed?.textContent).not.toContain("not measured yet");

    const cardQuality = section?.querySelector('[data-evals-need="card-quality"]');
    expect(cardQuality?.textContent).toContain("98.1%");
    expect(cardQuality?.textContent).toContain("53 of 54 ratings");
    expect(cardQuality?.textContent).toContain("98.6%");
    expect(cardQuality?.textContent).toContain("69 of 70 ratings");
    expect(cardQuality?.querySelector('[data-truth-chip][data-truth="last_run"]')?.getAttribute("data-as-of")).toBe(
      CARD_QUALITY_14_NIGHTS.truth.asOf,
    );
    expect(cardQuality?.querySelector("[data-age-days]")).not.toBeNull();
    expect(cardQuality?.textContent).not.toContain("not measured yet");

    const groupings = section?.querySelector('[data-evals-need="grouping-creativity"]');
    expect(groupings?.textContent).toContain("20 of 20");
    expect(groupings?.querySelector('[data-truth-chip][data-truth="last_run"]')?.getAttribute("data-as-of")).toBe(
      loadSiblingFamilyExam()?.asOf,
    );
    expect(groupings?.textContent).not.toContain("not measured yet");

    const exam = loadExam()!;
    const board = loadScoreboard()!;
    const testSplit = exam.perPass["1"].test;
    const matching = section?.querySelector('[data-evals-need="matching"]');
    expect(matching?.textContent).toContain(
      `${testSplit.perRelation.twin.recall.k} of ${testSplit.perRelation.twin.recall.n}`,
    );
    expect(matching?.textContent).toContain(`${board.golden.passing} of ${board.golden.total}`);
    expect(matching?.textContent).toContain("fewest and most across three runs on the same pairs");
    expect(
      Array.from(matching?.querySelectorAll('[data-truth-chip][data-truth="last_run"]') ?? []).map((el) =>
        el.getAttribute("data-as-of"),
      ),
    ).toEqual([exam.recordedAt, libraryTruth(board).asOf, MATCHING_AUDIT.truth.asOf]);
    const audit = matching?.querySelector("[data-evals-matching-audit]");
    expect(Array.from(audit?.querySelectorAll("[data-evals-figure]") ?? []).map((f) => f.textContent)).toEqual([
      "128", "67", "58", "3", "10", "10", "5", "2", "3", "0",
    ]);
    // It reads the page's teams and that a market is there, so it claims no more than that (#12516).
    expect(audit?.querySelector("span")?.textContent).toBe(
      "Check of 128 games on the Sports page: 67 had numbers from two or more sources, 58 from one and 3 from none. " +
        "Of 10 NBA and NHL games, 10 had a page that named the same two teams and held at least one market from the prediction market we check. " +
        "We did not check that each market belongs to its game. " +
        "Of 5 NBA and NHL games, 2 showed every season market we look for. " +
        "Of the next 3 to start, 0 showed every kind of game market we look for: each had player lines, totals and margins, " +
        "but no total or margin from the prediction market we check, which may not have opened them.",
    );
    expect(matching?.textContent).not.toMatch(/linked to the right game|full check/i);
    expect(matching?.textContent).not.toContain("not measured yet");

    const coverage = section?.querySelector('[data-evals-need="coverage"]');
    expect(coverage?.textContent).toContain(
      `${KALSHI_NBA_COVERAGE.shown.toLocaleString("en-US")} of ${KALSHI_NBA_COVERAGE.listed.toLocaleString("en-US")} shown before tip-off`,
    );
    expect(coverage?.querySelector('[data-truth-chip][data-truth="last_run"]')?.getAttribute("data-as-of")).toBe(
      KALSHI_NBA_COVERAGE.truth.asOf,
    );
    expect(coverage?.textContent).not.toContain("not measured yet");

    const scan = scanEvalsDom(page);
    expect(scan.bareNumbers).toEqual([]);
    expect(scan.figuresOutsideScope).toEqual([]);
    expect(scan.figuresInPlanned).toEqual([]);
  });

  it("falls back cleanly to 'not measured yet' if exam records cannot be read, and the dated matching check stays", async () => {
    const page = await mount(<NeedsListSection exam={null} siblingExam={null} board={null} />);
    const groupings = page.querySelector('[data-evals-need="grouping-creativity"]');
    const matching = page.querySelector('[data-evals-need="matching"]');
    expect(groupings?.textContent).toContain("not measured yet");
    expect(groupings?.querySelectorAll("[data-evals-figure]")).toHaveLength(0);
    expect(matching?.querySelectorAll("[data-evals-figure]")).toHaveLength(10);
    expect(matching?.querySelector("[data-evals-matching-audit]")).not.toBeNull();
  });

  it("Search says it is loading, or cannot be read, and only a read with no grades says not measured yet", async () => {
    const states = [
      [{ status: "loading" }, "loading…"],
      [{ status: "unavailable", reason: "error" }, "not available right now"],
      [{ status: "unavailable", reason: "incomplete" }, "not measured yet"],
    ] as const;
    for (const [searchEvalState, words] of states) {
      const page = await mount(
        <NeedsListSection exam={null} siblingExam={null} board={null} searchEvalState={searchEvalState} />,
      );
      const row = page.querySelector('[data-evals-need="search"]');
      expect(row?.textContent).toContain(words);
      expect(row?.querySelectorAll("[data-evals-figure]")).toHaveLength(0);
      await act(async () => root?.unmount());
      host?.remove();
    }
  });

  it("renders live owner Keep/Kill totals when ready and 'not available' when unavailable", async () => {
    const readyPage = await mount(
      <NeedsListSection
        exam={null}
        siblingExam={null}
        board={null}
        groupingsState={{
          status: "ready",
          data: {
            as_of: "2024-06-16T08:00:00Z",
            total: 42,
            keep: 18,
            kill: 24,
            keep_rate: 18 / 42,
          },
        }}
      />,
    );
    const readyRow = readyPage.querySelector('[data-evals-need="grouping-creativity"]');
    expect(readyRow?.textContent).toContain(
      "18 of 42 groups kept (42.9%). Missed: the bar is at least eight in ten kept.",
    );
    expect(readyRow?.querySelector('[data-truth-chip][data-truth="live"]')).not.toBeNull();
    expect(scanEvalsDom(readyPage).bareNumbers).toEqual([]);

    await act(async () => root?.unmount());
    host?.remove();

    const unavailPage = await mount(
      <NeedsListSection
        exam={null}
        siblingExam={null}
        board={null}
        groupingsState={{ status: "unavailable" }}
      />,
    );
    const unavailRow = unavailPage.querySelector('[data-evals-need="grouping-creativity"]');
    expect(unavailRow?.textContent).toContain("not available");
    expect(unavailRow?.querySelectorAll("[data-evals-figure]")).toHaveLength(0);
  });

  it("prints the groups with the owner's page's own number, words and verdict, on both sides of the bar (#14077)", async () => {
    expect(GROUPS_KEPT_BAR_PCT).toBe(80); // the bar's words say eight in ten
    for (const [keep, total, words, verdict] of [
      [39, 49, "39 of 49 groups kept (79.6%)", "Missed"],
      [399, 499, "399 of 499 groups kept (79.96%)", "Missed"],
      [400, 500, "400 of 500 groups kept (80%)", "Met"],
    ] as const) {
      const data = { as_of: "2024-06-16T08:00:00Z", total, keep, kill: total - keep, keep_rate: keep / total };
      const owner = buildAdminEvalRows({
        forward: { status: "unavailable" },
        groupingGrades: { status: "ready", data },
      }).find((r) => r.id === "sets-hold-together")!;
      expect([owner.todayText, owner.statusLabel]).toEqual([words, verdict]);

      const page = await mount(
        <NeedsListSection exam={null} siblingExam={null} board={null} groupingsState={{ status: "ready", data }} />,
      );
      expect(page.querySelector('[data-evals-need="grouping-creativity"]')?.textContent).toContain(
        `${owner.todayText}. ${owner.statusLabel}: the bar is at least eight in ten kept.`,
      );
      await act(async () => root?.unmount());
      host?.remove();
    }
  });
});
