/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import FunScoreboard from "@/components/evals/FunScoreboard";
import { loadFunBoard } from "@/lib/evals/funScoreboard";
import { scanEvalsDom } from "@/lib/evals/scanEvalsDom";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const targetSource = "https://github.com/alexander-bain/bainluck/issues/11852";
const baseline = {
  as_of: "2024-03-01",
  great_20: 4, great_or_keep_20: 13, subjects_20: 14,
  great: 22, judgments: 110,
};
const current = {
  as_of: "2024-03-02",
  great_20: 5, great_or_keep_20: 17, subjects_20: 15,
  great: 37, judgments: 125,
};

function render(record: unknown) {
  const host = document.createElement("main");
  const root = createRoot(host);
  act(() => root.render(<FunScoreboard board={loadFunBoard(record)} />));
  const copy = host.cloneNode(true) as HTMLElement;
  act(() => root.unmount());
  expect(scanEvalsDom(copy)).toEqual({ bareNumbers: [], figuresInPlanned: [], figuresOutsideScope: [] });
  return copy;
}

test("the published record contains only validated totals", () => {
  expect(loadFunBoard()).not.toBeNull();
});

test("before the first complete blind review only the four dated targets have figures", () => {
  const page = render({ baseline: null, current: null });
  expect(page.textContent).toContain("Waiting for the first blind review");
  expect(page.querySelector('[data-truth="last_run"]')).toBeNull();
  const goals = Array.from(page.querySelectorAll("[data-evals-figure]"));
  expect(goals.map(node => node.textContent)).toEqual(["6 of 20", "18 of 20", "16 of 20", "30 per 100"]);
  for (const goal of goals) {
    expect(goal.getAttribute("data-truth")).toBe("reviewed");
    expect(goal.getAttribute("data-source")).toBe(targetSource);
    expect(goal.getAttribute("data-as-of")).toBeTruthy();
  }
});

test("the targets link to the owner’s decision and blind reviews link to the recorded totals", () => {
  const page = render({ baseline, current });
  const targets = page.querySelector('[data-truth-chip][data-truth="reviewed"] a');
  expect(targets?.getAttribute("href")).toBe(targetSource);
  expect(targets?.getAttribute("title")).toContain("owner’s targets");
  const reviews = Array.from(page.querySelectorAll('[data-truth-chip][data-truth="last_run"] a'));
  expect(reviews).toHaveLength(2);
  for (const review of reviews) expect(review.getAttribute("href")).toMatch(/\/fun852\.json$/);
});

test("a baseline alone never claims a gain, and the full batch has its own denominator", () => {
  const page = render({ baseline, current: null });
  expect(page.textContent).toContain("First blind review");
  expect(page.textContent).not.toContain("Latest review");
  expect(page.textContent).toContain("20 per 100");
  expect(page.textContent).toContain("22 of 110 eligible grades were Great");
  expect(page.textContent).not.toContain("whole batch");
  expect(page.textContent).not.toContain("Great across all grades");
});

test("the two readings retain their own stamps and totals even for a decline", () => {
  const page = render({ baseline, current: { ...current, great_20: 0 } });
  const latest = Array.from(page.querySelectorAll('[data-as-of="2024-03-02"][data-evals-figure]'));
  expect(latest.map(node => node.textContent)).toEqual(["0 of 20", "17 of 20", "15 of 20", "29.6 per 100", "37", "125"]);
  expect(latest.every(node => node.getAttribute("data-source")?.endsWith("fun852.json"))).toBe(true);
  expect(page.textContent).toContain("4 of 20");
  expect(page.textContent).toContain("Latest review");
});

test.each([
  { baseline: null, current },
  { baseline, current: { ...current, as_of: "2024-02-29" } },
  { baseline, current: { ...current, as_of: "2024-02-31" } },
  { baseline, current: { ...current, great: -1 } },
  { baseline, current: { ...current, judgments: 99 } },
  { baseline, current: { ...current, great: 2 } },
  { baseline, current: { ...current, great_or_keep_20: 3 } },
  { baseline, current: { ...current, subjects_20: 21 } },
  { baseline, current: { ...current, great_20: 2.5 } },
  { baseline, current: { ...current, great: 124 } },
  { baseline, current: { ...current, rows: ["discarded"] } },
  { baseline, current, comments: ["discarded"] },
])("missing, contradictory and nonaggregate totals fail closed %#", record => {
  const page = render(record);
  expect(page.textContent).toContain("totals are unavailable");
  expect(page.textContent).not.toContain("discarded");
  expect(page.querySelector('[data-truth="last_run"]')).toBeNull();
});

test("a blind review can appear only once its Pacific day has begun", () => {
  jest.useFakeTimers();
  try {
    jest.setSystemTime(new Date("2024-03-02T07:59:59Z"));
    expect(loadFunBoard({ baseline, current: null })).toEqual({ baseline, current: null });
    expect(loadFunBoard({ baseline: current, current: null })).toBeNull();
    expect(loadFunBoard({ baseline, current })).toBeNull();
    jest.setSystemTime(new Date("2024-03-02T08:00:00Z"));
    expect(loadFunBoard({ baseline, current })).toEqual({ baseline, current });
  } finally {
    jest.useRealTimers();
  }
});

const incomplete = { baseline: null, current: null };
const shortReview = { as_of: "2024-03-01", judgments: 81, minimum: 100 };

test("a finished batch below the scoring minimum reports coverage only", () => {
  const page = render({ ...incomplete, unscored: shortReview });
  expect(page.textContent).toContain("Review complete");
  expect(page.textContent).toContain("81 eligible grades");
  expect(page.textContent).toContain("set aside for future tests");
  expect(page.textContent).not.toContain("whole batch");
  expect(page.textContent).toContain("100 to score a batch");
  expect(page.textContent).not.toContain("Waiting for the first");
  expect(page.textContent).not.toContain("First blind review");
  expect(page.querySelectorAll('[data-evals-figure][data-truth="last_run"]')).toHaveLength(2);
  expect(page.querySelector('[data-evals-figure][data-truth="last_run"]')?.getAttribute("data-as-of")).toBe("2024-03-01");
});

test.each([
  { ...incomplete, unscored: { ...shortReview, rows: ["discarded"] } },
  { ...incomplete, unscored: { ...shortReview, great: 2 } },
  { ...incomplete, unscored: { ...shortReview, minimum: 50 } },
  { ...incomplete, unscored: { ...shortReview, judgments: 100 } },
  { ...incomplete, unscored: { ...shortReview, judgments: 0 } },
  { ...incomplete, unscored: { ...shortReview, judgments: 8.5 } },
  { ...incomplete, unscored: { ...shortReview, as_of: "2024-02-30" } },
  { baseline, current: null, unscored: shortReview },
  { baseline: null, current, unscored: shortReview },
  { ...incomplete, unscored: shortReview, extra: "discarded" },
])("a short review cannot disclose rows or masquerade as a score %#", record => {
  const page = render(record);
  expect(page.textContent).toContain("totals are unavailable");
  expect(page.textContent).not.toContain("discarded");
});

test("short reviews also respect Pacific midnight", () => {
  jest.useFakeTimers();
  try {
    jest.setSystemTime(new Date("2024-03-01T07:59:59Z"));
    const row = { ...incomplete, unscored: shortReview };
    expect(loadFunBoard(row)).toBeNull();
    jest.setSystemTime(new Date("2024-03-01T08:00:00Z"));
    expect(loadFunBoard(row)).toEqual(row);
  } finally {
    jest.useRealTimers();
  }
});


test("the source list includes the same dated record as an unscored review", () => {
  jest.useFakeTimers();
  try {
    jest.setSystemTime(new Date("2026-12-17T08:00:00Z"));
    jest.isolateModules(() => {
      jest.doMock("@/lib/evals/fun852.json", () => ({
        ...incomplete, unscored: { ...shortReview, as_of: "2026-12-17" },
      }));
      // Rebuild the registry with a fixed unscored batch, even after a later score ships.
      const { EVALS_SOURCES, FUN_TOTALS_SOURCE } = jest.requireActual<typeof import("@/lib/evals/sources")>("@/lib/evals/sources");
      expect(EVALS_SOURCES.filter(s => s.id === "fun-totals")).toEqual([{
        ...FUN_TOTALS_SOURCE, id: "fun-totals", date: "2026-12-17", usedBy: ["fun-picks"],
      }]);
    });
  } finally {
    jest.dontMock("@/lib/evals/fun852.json");
    jest.useRealTimers();
  }
});
