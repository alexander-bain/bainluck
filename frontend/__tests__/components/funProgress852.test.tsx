/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import FunProgressPanel from "@/components/admin/FunProgressPanel";
import { parseFunProgress } from "@/lib/ranking/funProgress";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const lesson = { field: "conversation", great: 3, judgments: 10, other_great: 1, other_judgments: 8 };
const report = {
  version: 1, week_start: "2024-02-26", as_of: "2024-03-01", great: 11, judgments: 45, lessons: [lesson],
  comparison: { previous_great_20: 4, current_great_20: 6 },
};

let host: HTMLElement;
let root: Root;

const toggle = () => act(() => host.querySelector("button")!.click());
function select(text: () => Promise<string>, size = 1024) {
  const input = host.querySelector("input")!;
  Object.defineProperty(input, "files", { configurable: true, value: [{ name: "hidden", text, size }] });
  return act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
}
const open = (data: unknown) => select(async () => JSON.stringify(data));
beforeEach(() => {
  host = document.createElement("main");
  root = createRoot(host);
  act(() => root.render(<FunProgressPanel />));
  toggle();
});
afterEach(() => {
  act(() => root.unmount());
  jest.restoreAllMocks();
});

test("the device displays weekly aggregates and both sides of the association without storing them", async () => {
  const storage = jest.spyOn(Storage.prototype, "setItem");
  const transport = jest.spyOn(globalThis, "fetch");
  await open(report);
  expect(host.textContent).toContain("Feb 26, 2024 through Mar 1, 2024");
  expect(host.textContent).toContain("11 Great");
  expect(host.textContent).toContain("This report covers 45 markets");
  expect(host.textContent).toContain("set aside for testing");
  expect(host.textContent).toContain("still count as finished");
  expect(host.textContent).not.toContain("You graded 45 markets");
  expect(host.textContent).toContain("same set of markets");
  expect(host.textContent).toContain("Good conversation starters");
  expect(host.textContent).toContain("30%");
  expect(host.textContent).toContain("12.5%");
  expect(host.textContent).toContain("3 of 10");
  expect(host.textContent).toContain("1 of 8");
  expect(host.textContent).toContain("2 more Great picks");
  expect(host.textContent).not.toContain("hidden");
  expect(host.querySelector("table")?.closest(".sentry-block")).not.toBeNull();
  expect(host.querySelector("form")).toBeNull();
  expect(host.querySelector("input")!.value).toBe("");
  expect(storage).not.toHaveBeenCalled();
  expect(transport).not.toHaveBeenCalled();
  toggle();
  toggle();
  expect(host.textContent).not.toContain("11 Great");
});

test("no grades, lessons or comparison leaves an honest empty state", async () => {
  await open({ ...report, great: 0, judgments: 0, lessons: [], comparison: null });
  expect(host.textContent).toContain("0 Great");
  expect(host.textContent).toContain("Waiting for two comparable sets");
  expect(host.textContent).toContain("No patterns");
  expect(host.textContent).not.toMatch(/NaN|Infinity|%|more Great/);
});

test("negative and flat results stay visible, and leaving the page clears the report", async () => {
  await open({ ...report, comparison: { previous_great_20: 7, current_great_20: 6 } });
  expect(host.textContent).toContain("1 fewer Great pick");
  await open({ ...report, comparison: { previous_great_20: 5, current_great_20: 5 } });
  expect(host.textContent).toContain("No change");
  act(() => { window.dispatchEvent(new Event("pagehide")); });
  expect(host.querySelector("input")).toBeNull();
  expect(host.textContent).not.toContain("11 Great");
});

test("a bad file clears old totals and raw details stay private", async () => {
  await open(report);
  await select(async () => { throw Error("hidden"); });
  expect(host.querySelector("[role=alert]")).not.toBeNull();
  expect(host.textContent).not.toMatch(/11 Great|hidden/);
  await select(async () => "hidden");
  expect(host.textContent).not.toContain("hidden");
  const text = jest.fn();
  await select(text, 100000);
  expect(text).not.toHaveBeenCalled();
});

test("late file reads cannot replace the most recent report", async () => {
  let resolve!: (text: string) => void;
  await select(() => new Promise<string>(done => { resolve = done; }));
  await open({ ...report, great: 15 });
  await act(async () => resolve(JSON.stringify(report)));
  expect(host.textContent).toContain("15 Great");
  expect(host.textContent).not.toContain("11 Great");
});

test.each([
  { version: 2 }, { week_start: "2024-02-20" }, { week_start: "2024-03-02" },
  { as_of: "2024-02-30" }, { great: 46 }, { judgments: 22.5 }, { rows: [] },
  { lessons: [{ ...lesson, field: "hidden" }] }, { lessons: [{ ...lesson, field: "__proto__" }] },
  { lessons: [{ ...lesson, other_judgments: 0 }] }, { lessons: [{ ...lesson, extra: "hidden" }] },
  { lessons: [lesson, lesson] }, { comparison: { ...report.comparison, current_great_20: 21 } },
  { comparison: { ...report.comparison, rows: [] } },
])("rejects invalid or extra weekly fields %#", extra => {
  expect(parseFunProgress({ ...report, ...extra })).toBeNull();
});
