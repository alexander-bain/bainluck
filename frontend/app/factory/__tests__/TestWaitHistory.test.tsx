import { renderToStaticMarkup } from "react-dom/server";
import { validateSnapshot } from "../data";
import TestWaitHistory from "../TestWaitHistory";
import type { FactoryData, TestWaitDay } from "../types";

const published = "2026-12-02T18:00:00Z";
const days = ["2026-12-02", "2026-12-01", "2026-11-30", "2026-11-29", "2026-11-28",
  "2026-11-27", "2026-11-26", "2026-11-25"];
const history: TestWaitDay[] = days.map(day => ({ day, runs: 4, median_minutes: 1 }));

beforeAll(() => {
  jest.useFakeTimers().setSystemTime(new Date(published));
});

afterAll(() => {
  jest.useRealTimers();
});

test("shows today's middle wait and each of the previous seven days", () => {
  const html = renderToStaticMarkup(<TestWaitHistory history={history} today={days[0]} />);
  expect(html).toContain("Today a change waited 1 minute for its tests.");
  expect(html).toContain("Days use Pacific time.");
  expect((html.match(/<time /g) ?? [])).toHaveLength(7);
  expect(html).toContain("Nov 25");
});

test("uses the date of the reading and distinguishes missing from zero passing runs", () => {
  const rows: TestWaitDay[] = [
    { ...history[0], last_known: true },
    { ...history[1], runs: null, median_minutes: null },
    { ...history[2], runs: 0, median_minutes: null },
    ...history.slice(3),
  ];
  const html = renderToStaticMarkup(<TestWaitHistory history={rows} today="2026-12-03" />);
  expect(html).toContain("On Dec 2 a change waited 1 minute");
  expect(html).toContain("Last recorded");
  expect(html).toContain("Couldn’t read");
  expect(html).toContain("No tests passed");
  expect(html).not.toContain("Today a change waited");
});

test("the optional history passes through only for eight consecutive valid days", () => {
  const snapshot: FactoryData = {
    schema_version: 1, generated_at: published, observed_since: "2026-11-24T18:00:00Z",
    changes: [], jams: [], coverage: [], signals: { tests: "success", testflight: "success" },
  };
  expect(validateSnapshot(snapshot).test_wait).toBeUndefined();
  expect(validateSnapshot({ ...snapshot, test_wait: history }).test_wait).toEqual(history);
  expect(validateSnapshot({ ...snapshot, test_wait: history.slice(1) }).test_wait).toBeUndefined();
  const wrong = [{ ...history[0], runs: 0 }, ...history.slice(1)];
  expect(validateSnapshot({ ...snapshot, test_wait: wrong }).test_wait).toBeUndefined();
});
