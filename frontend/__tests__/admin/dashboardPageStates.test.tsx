// /admin used to print "Load failed" and "Loading dashboard..." together, for ever, and one
// slow count could take the page down. Each state of the detailed half has its own page now.
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("@/hooks", () => ({ usePageTracking: () => {}, useScrollDepth: () => {}, useEngagementTime: () => {} }));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  useAdminAuth: () => ({ secret: "s", clearSecret: () => {} }),
}));
jest.mock("next/navigation", () => ({ usePathname: () => "/admin", useRouter: () => ({}), useSearchParams: () => new URLSearchParams() }));
// Sections start folded. Open them, so what is inside is checked too.
jest.mock("@/components/admin/MetricSection", () => ({
  __esModule: true,
  default: ({ summary, children }: { summary: string; children: React.ReactNode }) => (
    <section>{summary}{children}</section>
  ),
}));
jest.mock("recharts", () => new Proxy({ __esModule: true }, { get: (t, k) => (k in t ? Reflect.get(t, k) : () => null) }));

let answer: { data?: unknown; error?: unknown; isLoading?: boolean };
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) =>
    Array.isArray(key) && key[0] === "admin-dashboard"
      ? { ...answer, mutate: async () => undefined }
      : { data: undefined, error: undefined, isLoading: true, mutate: async () => undefined },
}));

import AdminDashboard from "@/app/admin/page";
import { AdminApiError } from "@/lib/adminFetch";

const NAMES = ["database", "source_coverage", "futures_coverage", "coverage_trend", "game_state_coverage"];
const items = (state: string, note: string | null, as_of: string | null) =>
  Object.fromEntries(NAMES.map((name) => [name, { state, note, as_of }]));
const marker = { error: "Not counted yet." };
const base = {
  generated_at: "2026-01-05T12:00:00Z",
  quota: {
    current: { used: 10, remaining: 90, total: 100, pct_used: 10, health: "healthy" },
    budget: { total: 100, days_in_month: 31, day_of_month: 5, days_remaining: 26, projected_surplus: 5,
      pace_48h_daily: 1, linear_daily_budget: 2, projected_eom: 3 },
    daily_usage: [],
  },
  worker: {
    worker_status: "healthy", overall_health: "critical",
    critical_tasks: ["backfill_combat_wps"], degraded_tasks: [],
    critical_words: ["Filling in fight charts has failed 4 times in a row"], degraded_words: [],
    tasks: [],
  },
  matching: {},
};
const waiting = {
  ...base,
  database: marker, source_coverage: [marker], futures_coverage: [marker], coverage_trend: [marker],
  game_state_coverage: [marker],
  panels: { status: "building", refreshing: true, items: items("waiting", "Not counted yet.", null) },
};
const failed = {
  ...waiting,
  panels: { status: "ready", refreshing: false, items: items("failed", "It took too long to count.", null) },
};
const counted = {
  ...base,
  database: { active_events: 1, live_events: 0, snapshots_last_hour: 2, winprob_last_hour: 3, db_size_mb: 1,
    growth_rate_mb_per_day: 0, days_until_full: null, table_sizes: [] },
  source_coverage: [
    { sport: "curling_cup", total: 4, live: 0, odds_api: 4, espn: 0, statpal: 0, espn_wp: 0, model: 0, mlb: 0,
      kalshi: 0, polymarket: 0, expected_sources: {}, snapshots_24h: null },
  ],
  futures_coverage: [], coverage_trend: [], game_state_coverage: [],
  panels: { status: "ready", refreshing: false, items: items("ready", null, "2026-01-05T12:00:00Z") },
};
const render = (a: typeof answer) => {
  answer = a;
  return renderToStaticMarkup(<AdminDashboard />);
};

it("waiting for the first answer: loading, and no error", () => {
  const html = render({ isLoading: true });
  expect(html).toContain("Loading the detailed numbers");
  expect(html).not.toContain("could not be loaded");
});

it("no answer: an error with a way to try again, and nothing still loading", () => {
  // isLoading is what SWR reports during its own retry.
  const html = render({ error: new TypeError("Load failed"), isLoading: true });
  expect(html).toContain("The detailed numbers could not be loaded. The server did not answer in time.");
  expect(html).toContain("Try again");
  expect(html).not.toMatch(/Loading the detailed numbers|Loading the numbers|Loading dashboard|Load failed/);
});

it("a rejected sign-in shows the way back in, not a broken system", () => {
  const html = render({ error: new AdminApiError(403, "no") });
  expect(html).not.toMatch(/could not be loaded|Loading the detailed numbers/);
});

it("a failed refresh keeps the numbers that were there", () => {
  const html = render({ data: counted, error: new TypeError("Load failed") });
  expect(html).toContain("The latest try failed. Showing");
  expect(html).not.toContain("could not be loaded");
  expect(html).toContain("curling_cup");
});

it("while panels are being counted, each one says so and the rest of the page works", () => {
  const html = render({ data: waiting });
  expect(html.split("Being counted now. This can take a few minutes.").length - 1).toBe(NAMES.length);
  expect(html).toContain("Filling in fight charts has failed 4 times in a row.");
});

it("a panel that could not be counted says why, in its own place", () => {
  const html = render({ data: failed });
  expect(html.split("It took too long to count. It will be tried again soon.").length - 1).toBe(NAMES.length);
});

it("counted panels show their numbers, and an unknown count is not printed as zero", () => {
  const html = render({ data: counted });
  expect(html).toContain("This could not be counted in time");
  expect(html).not.toMatch(/Being counted now|NaN|undefined/);
});
